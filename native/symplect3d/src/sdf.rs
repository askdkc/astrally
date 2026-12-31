//! Composable Signed Distance Field (SDF) primitives, boolean operations, and sphere tracing.

use glam::{Vec3, Vec4};

use crate::math::{any, max, min, Ray};

/// Evaluation of an SDF at a 3D point: signed distance plus material/surface identifier.
#[derive(Debug, Clone, Copy)]
pub struct SdfSample {
    pub dist: f32,
    pub surface_id: u16,
}

impl SdfSample {
    #[inline]
    pub fn new(dist: f32, surface_id: u16) -> Self {
        Self { dist, surface_id }
    }

    #[inline]
    pub fn union(self, other: Self) -> Self {
        if self.dist <= other.dist {
            self
        } else {
            other
        }
    }

    /// Union with an expensive field whose distance is at least `lower_bound`
    /// at this point. Supply a conservative bound including any displacement.
    /// Like [Self::union], this keeps the first surface on a tie.
    #[inline]
    pub fn union_bounded(self, lower_bound: f32, sample: impl FnOnce() -> Self) -> Self {
        if self.dist <= lower_bound {
            self
        } else {
            self.union(sample())
        }
    }
}

/// Evaluation of an SDF at four points together.
#[derive(Clone, Copy)]
pub(crate) struct SdfBatch {
    pub(crate) dist: Vec4,
    /// Identifiers from [Self::id], so that lanes can select them like distances.
    pub(crate) surface_id: Vec4,
}

impl SdfBatch {
    /// A surface identifier in all four lanes. `f32` has every `u16`.
    pub(crate) const fn id(surface_id: u16) -> Vec4 {
        Vec4::splat(surface_id as f32)
    }
}

/// An SDF for [sphere_trace_batch].
pub(crate) trait SdfLanes {
    /// Work that nearby points share, such as [crate::math::Fbm2Batch], or `()`. Consecutive
    /// calls with the same cache follow the same rays or their neighbors.
    type Cache: Default;

    /// Takes the X, Y and Z coordinates of four points, which may not be finite. Each lane of
    /// the result depends only on the point in that lane.
    ///
    /// Mark it `#[inline(always)]`, because a call would move all the rays in the marching
    /// loop from the registers to memory and back.
    fn sample(&self, p: [Vec4; 3], cache: &mut Self::Cache) -> SdfBatch;
}

/// Ray-geometry intersection record shared identically by Beauty and Clay passes.
#[derive(Debug, Clone, Copy)]
pub struct Hit {
    pub t: f32,
    pub position: Vec3,
    pub normal: Vec3,
    pub surface_id: u16,
}

/// Distance to a sphere of radius r centered at origin.
#[inline]
pub fn sd_sphere(p: Vec3, r: f32) -> f32 {
    p.length() - r
}

/// Distance to an axis-aligned box with half-extents b.
#[inline]
pub fn sd_box(p: Vec3, b: Vec3) -> f32 {
    let q = p.abs() - b;
    q.max(Vec3::ZERO).length() + min(max(q.x, max(q.y, q.z)), 0.0)
}

/// Distance to a vertical cylinder of radius r and half-height h along Y.
#[inline]
pub fn sd_cylinder_y(p: Vec3, r: f32, h: f32) -> f32 {
    let dx = (p.x * p.x + p.z * p.z).sqrt() - r;
    let dy = p.y.abs() - h;
    min(max(dx, dy), 0.0) + Vec3::new(max(dx, 0.0), max(dy, 0.0), 0.0).length()
}

/// Distance to a tapered vertical pole (frustum) from y = 0 to y = height.
/// Near the rims this is a lower bound, so sphere tracing never steps through.
#[inline]
pub fn sd_tapered_cylinder_y(p: Vec3, r_bottom: f32, r_top: f32, height: f32) -> f32 {
    if height <= 0.0 {
        return sd_cylinder_y(p, r_bottom.max(r_top), 0.0);
    }
    let t = (p.y / height).clamp(0.0, 1.0);
    let taper = r_top - r_bottom;
    // The horizontal gap is longer than the perpendicular to a slanted wall.
    let cos_slope = height / (height * height + taper * taper).sqrt();
    let radial = ((p.x * p.x + p.z * p.z).sqrt() - (r_bottom + taper * t)) * cos_slope;
    let vert = (p.y - 0.5 * height).abs() - 0.5 * height;
    min(max(radial, vert), 0.0) + Vec3::new(max(radial, 0.0), max(vert, 0.0), 0.0).length()
}

// Keep both the scalar and batched projections defined on zero-length segments.
const MIN_AXIS_LENGTH_SQUARED: f32 = 1e-8;

/// Distance to a capsule (line segment from a to b with radius r).
#[inline]
pub fn sd_capsule(p: Vec3, a: Vec3, b: Vec3, r: f32) -> f32 {
    let pa = p - a;
    let ba = b - a;
    let h = (pa.dot(ba) / ba.dot(ba).max(MIN_AXIS_LENGTH_SQUARED)).clamp(0.0, 1.0);
    (pa - ba * h).length() - r
}

/// Four line segments with a common radius, stored by component so one point
/// can be tested against all four capsules with portable vector arithmetic.
/// Build once per frame for a wire or strand with many distance queries.
/// Use coordinates that keep the dot products and squared lengths finite.
/// A segment without a finite squared length makes every distance NaN.
#[derive(Debug, Clone)]
pub struct CapsuleBatch {
    start: [Vec4; 3],
    axis: [Vec4; 3],
    length_squared: Vec4,
    radius: f32,
}

impl CapsuleBatch {
    pub fn new(segments: [(Vec3, Vec3); 4], radius: f32) -> Self {
        let pack = |points: [Vec3; 4]| [0, 1, 2].map(|i| Vec4::from_array(points.map(|p| p[i])));
        let axes = segments.map(|(a, b)| b - a);
        let length_squared = axes.map(Vec3::length_squared);
        // Vector minimums handle NaN differently on each CPU, and one invalid lane
        // can hide a valid neighbor. Reject the whole batch instead.
        let valid = length_squared.iter().all(|l| l.is_finite());
        Self {
            start: pack(segments.map(|(a, _)| a)),
            axis: pack(axes),
            length_squared: Vec4::from_array(
                length_squared.map(|l| l.max(MIN_AXIS_LENGTH_SQUARED)),
            ),
            radius: if valid { radius } else { f32::NAN },
        }
    }

    /// Signed distance to the union. Preserve the operation order of [sd_capsule],
    /// including division by the squared length. The square root and subtraction
    /// are monotone so we only need them once, after taking the minimum.
    #[inline]
    pub fn distance(&self, p: Vec3) -> f32 {
        let [ax, ay, az] = self.axis;
        let x = Vec4::splat(p.x) - self.start[0];
        let y = Vec4::splat(p.y) - self.start[1];
        let z = Vec4::splat(p.z) - self.start[2];
        let h = ((x * ax + y * ay + z * az) / self.length_squared).clamp(Vec4::ZERO, Vec4::ONE);
        let x = x - ax * h;
        let y = y - ay * h;
        let z = z - az * h;
        (x * x + y * y + z * z).min_element().sqrt() - self.radius
    }
}

/// A box around part of a [CapsuleTree]. The boxes form a binary tree in depth-first order.
#[derive(Debug, Clone, Copy)]
struct TreeNode {
    min: Vec3,
    /// Second child of an inner node, whose first child comes right after it. A leaf holds
    /// its batch instead, counted down from `u32::MAX`.
    link: u32,
    max: Vec3,
}

/// Nearest distance to thousands of capsules with a common radius, such as threads or hair.
///
/// A tree of bounding boxes finds the few segments that matter. The result has the bits of
/// the minimum of [sd_capsule] over all of them, whatever their order. Build the tree once
/// per frame. Without segments every distance is `f32::INFINITY`, and a segment without a
/// finite squared length makes every distance NaN.
///
/// ```
/// use symplect3d::glam::Vec3;
/// use symplect3d::sdf::CapsuleTree;
///
/// let bars: Vec<_> = (0..500)
///     .map(|i| Vec3::X * i as f32)
///     .map(|p| (p, p + Vec3::Y))
///     .collect();
/// let fence = CapsuleTree::new(&bars, 0.1);
/// assert!((fence.distance(Vec3::new(250.5, 0.5, 0.0)) - 0.4).abs() < 1e-6);
/// ```
#[derive(Debug, Clone)]
pub struct CapsuleTree {
    nodes: Vec<TreeNode>,
    batches: Vec<CapsuleBatch>,
    radius: f32,
}

impl CapsuleTree {
    /// Accepts up to 2^30 segments.
    pub fn new(segments: &[(Vec3, Vec3)], radius: f32) -> Self {
        let valid = segments.len() <= 1 << 30
            && segments
                .iter()
                .all(|(a, b)| (*b - *a).length_squared().is_finite());
        let mut tree = Self {
            nodes: Vec::with_capacity(segments.len()),
            batches: Vec::with_capacity(segments.len().div_ceil(2)),
            radius: if valid { radius } else { f32::NAN },
        };
        if valid && !segments.is_empty() {
            tree.split(&mut segments.to_vec());
        }
        tree
    }

    fn split(&mut self, segments: &mut [(Vec3, Vec3)]) {
        let (min, max) = segments.iter().fold(
            (Vec3::INFINITY, Vec3::NEG_INFINITY),
            |(min, max), (a, b)| (min.min(*a).min(*b), max.max(*a).max(*b)),
        );
        let node = self.nodes.len();
        self.nodes.push(TreeNode {
            min,
            link: u32::MAX - self.batches.len() as u32,
            max,
        });
        if segments.len() <= 4 {
            // Fill the batch by repeating the last segment.
            let batch = [0, 1, 2, 3].map(|i| segments[i.min(segments.len() - 1)]);
            self.batches.push(CapsuleBatch::new(batch, 0.0));
            return;
        }
        // Halve the longest side of the box at the median, in whole batches.
        let size = max - min;
        let axis = usize::from(size.y > size.x);
        let axis = if size.z > size[axis] { 2 } else { axis };
        let half = (segments.len() / 2).next_multiple_of(4);
        let middle = |(a, b): &(Vec3, Vec3)| a[axis] + b[axis];
        segments.select_nth_unstable_by(half, |a, b| middle(a).total_cmp(&middle(b)));
        let (low, high) = segments.split_at_mut(half);
        self.split(low);
        self.nodes[node].link = self.nodes.len() as u32;
        self.split(high);
    }

    /// Signed distance to the nearest capsule.
    #[inline]
    pub fn distance(&self, p: Vec3) -> f32 {
        self.distance_below(p, f32::INFINITY)
    }

    /// The distance if it is less than `limit`, or else `limit`. Pass the distance to the
    /// nearest other surface to skip most of the tree.
    pub fn distance_below(&self, p: Vec3, limit: f32) -> f32 {
        if self.radius.is_nan() || p.is_nan() {
            return f32::NAN;
        }
        if self.nodes.is_empty() {
            return limit;
        }
        let gap = |node: usize| {
            let TreeNode { min, max, .. } = self.nodes[node];
            (min - p).max(p - max).max(Vec3::ZERO).length_squared()
        };
        // Compare squared distances to the axes. Rounding shifts each one by a few units in
        // the last place of the farthest coordinates. Allow for that, or a box could hide
        // the segment whose rounded distance is the smallest.
        let TreeNode { min, max, .. } = self.nodes[0];
        let slack = 2e-6 * (p - min).abs().max((max - p).abs()).length();
        let square = |distance: f32| (distance.max(0.0) + slack) * (distance.max(0.0) + slack);
        let mut best = f32::INFINITY;
        // No capsule beats a limit below -radius.
        let mut bound = square(limit + self.radius);
        // Halving up to 2^30 segments takes fewer than 32 levels.
        let mut stack = [(0.0_f32, 0_u32); 32];
        let mut depth = 0;
        let mut node = 0;
        loop {
            let link = self.nodes[node].link;
            let batch = (u32::MAX - link) as usize;
            if batch < self.batches.len() {
                let axis = self.batches[batch].distance(p);
                best = best.min(axis);
                bound = bound.min(square(axis));
            } else {
                // Visit the nearer child first.
                let (mut near, mut far) = (node + 1, link as usize);
                let (mut near_gap, mut far_gap) = (gap(near), gap(far));
                if far_gap < near_gap {
                    (near, far) = (far, near);
                    (near_gap, far_gap) = (far_gap, near_gap);
                }
                if far_gap <= bound {
                    stack[depth] = (far_gap, far as u32);
                    depth += 1;
                }
                if near_gap <= bound {
                    node = near;
                    continue;
                }
            }
            // Return to the last box that can still hold a nearer segment.
            loop {
                if depth == 0 {
                    return limit.min(best - self.radius);
                }
                depth -= 1;
                if stack[depth].0 <= bound {
                    node = stack[depth].1 as usize;
                    break;
                }
            }
        }
    }
}

/// Distance to a horizontal torus in the XZ plane with major radius r_major and tube radius r_minor.
#[inline]
pub fn sd_torus_y(p: Vec3, r_major: f32, r_minor: f32) -> f32 {
    let qx = (p.x * p.x + p.z * p.z).sqrt() - r_major;
    (qx * qx + p.y * p.y).sqrt() - r_minor
}

/// Distance to a thin leaf in the XZ plane. Two arcs meet in a point at `half_length` on
/// either side of the X axis and are `half_width` away from it in the middle. The width
/// must not exceed the length.
#[inline]
pub fn sd_leaf_y(p: Vec3, half_length: f32, half_width: f32, half_thickness: f32) -> f32 {
    let (x, z) = (p.x.abs(), p.z.abs());
    // The center of each arc lies this far behind the axis.
    let behind = (half_length - half_width) * (half_length + half_width) / (2.0 * half_width);
    let outline = if (x - half_length) * behind > z * half_length {
        let past = x - half_length;
        (past * past + z * z).sqrt()
    } else {
        let across = z + behind;
        (x * x + across * across).sqrt() - (behind + half_width)
    };
    let side = p.y.abs() - half_thickness;
    let (out, up) = (max(outline, 0.0), max(side, 0.0));
    min(max(outline, side), 0.0) + (out * out + up * up).sqrt()
}

/// Polynomial smooth minimum for organic blends (snow drifts, rock seams).
#[inline]
pub fn op_smooth_union(d1: f32, d2: f32, k: f32) -> f32 {
    // Surfaces farther apart than k do not blend. This includes open space, whose infinite
    // distance would turn the blend into NaN.
    let gap = d2 - d1;
    let blends = gap.abs() < k && k.is_finite();
    if !blends {
        return if d1 <= d2 {
            d1
        } else if d2 < d1 {
            d2
        } else {
            f32::NAN
        };
    }
    // smooth_union4 repeats this formula in vector lanes. Change both.
    let h = 0.5 + 0.5 * gap / k;
    d2 * (1.0 - h) + d1 * h - k * h * (1.0 - h)
}

/// [op_smooth_union] in four lanes, for a positive, finite `k` and distances that are not NaN.
#[inline]
pub(crate) fn smooth_union4(d1: Vec4, d2: Vec4, k: f32) -> Vec4 {
    let gap = d2 - d1;
    let h = 0.5 + 0.5 * gap / k;
    let blend = d2 * (1.0 - h) + d1 * h - k * h * (1.0 - h);
    Vec4::select(gap.abs().cmplt(Vec4::from_array([k; 4])), blend, d1.min(d2))
}

fn is_valid_march(t_min: f32, t_max: f32, epsilon: f32) -> bool {
    t_min.is_finite() && t_min >= 0.0 && t_max >= t_min && epsilon.is_finite() && epsilon > 0.0
}

/// Sphere-traces a scene SDF along ray from t_min to t_max.
///
/// A ray that runs out of `max_steps` also returns `None`, so raise it if thin gaps show at
/// grazing angles.
pub fn sphere_trace<F>(
    ray: &Ray,
    t_min: f32,
    t_max: f32,
    max_steps: u32,
    epsilon: f32,
    sdf: F,
) -> Option<Hit>
where
    F: Fn(Vec3) -> SdfSample,
{
    if !is_valid_march(t_min, t_max, epsilon) {
        return None;
    }
    let mut t = t_min;
    for _ in 0..max_steps {
        let p = ray.at(t);
        if !p.is_finite() {
            return None;
        }
        let sample = sdf(p);
        // sphere_trace_batch repeats this formula in vector lanes. Change both.
        let tol = epsilon * (1.0 + 0.015 * t);
        if !sample.dist.is_finite() || !tol.is_finite() {
            return None;
        }
        if sample.dist < tol {
            let normal = estimate_normal(p, normal_offset(p, tol), &sdf);
            return Some(Hit {
                t,
                position: p,
                normal,
                surface_id: sample.surface_id,
            });
        }
        t += max(sample.dist, tol * 0.5);
        if t > t_max {
            break;
        }
    }
    None
}

/// Distance of the samples for the normal at `p` if the surface is nearer than `tol`.
#[inline]
fn normal_offset(p: Vec3, tol: f32) -> f32 {
    // Offsets near the rounding of the coordinates would turn the normal into noise.
    // Far from the origin, a wider minimum than 0.1 mm would blur thin shapes instead.
    let rounding = f32::EPSILON * p.abs().max_element();
    tol.max((64.0 * rounding).min(1e-4))
}

/// Groups of four rays that [sphere_trace_batch] advances in turns. A step cannot start
/// before the distance of the last one is known, so the processor works on the other group.
const GROUPS: usize = 2;

/// Four rays on their way through [sphere_trace_batch].
#[derive(Clone, Copy)]
struct RayGroup<Mask> {
    origin: [Vec4; 3],
    dir: [Vec4; 3],
    /// The distance of the next step, or of the last one if the ray has ended.
    t: Vec4,
    marching: Mask,
    /// The samples of the last step.
    sample: SdfBatch,
}

/// Sphere-traces `rays[i]` into `hits[i]`, four rays at a time in vector lanes. The hits have
/// the bits of [sphere_trace].
///
/// A ray that is done waits for the others, so this pays off for rays that take about as
/// many steps, such as neighbors in an image.
pub(crate) fn sphere_trace_batch<S: SdfLanes>(
    rays: &[Ray],
    hits: &mut [Option<Hit>],
    t_min: f32,
    t_max: f32,
    max_steps: u32,
    epsilon: f32,
    sdf: &S,
) {
    assert_eq!(rays.len(), hits.len(), "one hit per ray");
    hits.fill(None);
    if !is_valid_march(t_min, t_max, epsilon) {
        return;
    }
    let end = Vec4::splat(t_max);
    let mut caches: [S::Cache; GROUPS] = std::array::from_fn(|_| S::Cache::default());
    for (rays, hits) in rays.chunks(4 * GROUPS).zip(hits.chunks_mut(4 * GROUPS)) {
        let mut groups: [RayGroup<_>; GROUPS] = std::array::from_fn(|g| {
            // Unused lanes repeat the last ray.
            let rays = [0, 1, 2, 3].map(|lane| rays[(4 * g + lane).min(rays.len() - 1)]);
            let t = Vec4::splat(t_min);
            RayGroup {
                origin: lanes_of(rays.map(|r| r.origin)),
                dir: lanes_of(rays.map(|r| r.dir)),
                t,
                marching: t.cmpeq(t),
                sample: SdfBatch {
                    dist: Vec4::NAN,
                    surface_id: Vec4::NAN,
                },
            }
        });
        let mut active: [bool; GROUPS] = std::array::from_fn(|g| 4 * g < rays.len());
        for _ in 0..max_steps {
            for g in 0..GROUPS {
                if !active[g] {
                    continue;
                }
                let RayGroup { origin, dir, t, .. } = groups[g];
                let p = [0, 1, 2].map(|axis| origin[axis] + dir[axis] * t);
                let sample = sdf.sample(p, &mut caches[g]);
                let tol = epsilon * (1.0 + 0.015 * t);
                // [sphere_trace] also ends a ray where the point, the distance or the
                // tolerance is not finite. That can wait until the ray ends for another
                // reason: NaN fails these comparisons, an infinite distance leaves the range
                // or the finite points, and a point or a tolerance that has overflowed stays
                // that way farther along the ray. The minimum step of half the tolerance
                // never matters, since rays go on only from distances above it.
                let next = t + sample.dist;
                let marching = sample.dist.cmpge(tol) & next.cmple(end);
                active[g] = any!(marching);
                // A ray that has ended stays in its place and repeats its last sample.
                groups[g].t = Vec4::select(marching, next, t);
                groups[g].marching = marching;
                groups[g].sample = sample;
            }
            if active == [false; GROUPS] {
                break;
            }
        }
        for (i, hit) in hits.iter_mut().enumerate() {
            let (g, lane) = (i / 4, i % 4);
            let RayGroup {
                t,
                marching,
                sample,
                ..
            } = &groups[g];
            let (t, dist) = (t[lane], sample.dist[lane]);
            let position = rays[i].at(t);
            let tol = epsilon * (1.0 + 0.015 * t);
            // A ray that is still marching has run out of steps.
            if !marching.test(lane)
                && dist < tol
                && [dist, tol].iter().all(|x| x.is_finite())
                && position.is_finite()
            {
                let offset = normal_offset(position, tol);
                *hit = Some(Hit {
                    t,
                    position,
                    normal: estimate_normal_batch(position, offset, sdf, &mut caches[g]),
                    surface_id: sample.surface_id[lane] as u16,
                });
            }
        }
    }
}

/// The X, Y and Z coordinates of four points, each in one vector.
#[inline]
pub(crate) fn lanes_of(points: [Vec3; 4]) -> [Vec4; 3] {
    [0, 1, 2].map(|axis| Vec4::from_array(points.map(|p| p[axis])))
}

/// Tetrahedral central-difference normal estimation (4 SDF evaluations).
#[inline]
pub fn estimate_normal<F>(p: Vec3, eps: f32, sdf: &F) -> Vec3
where
    F: Fn(Vec3) -> SdfSample,
{
    checked_normal(p, eps, sdf).unwrap_or(Vec3::Y)
}

/// Like [estimate_normal], but let physics kernels reject a non-finite gradient
/// instead of resolving contact against an arbitrary plane.
#[inline]
pub(crate) fn checked_normal<F>(p: Vec3, eps: f32, sdf: &F) -> Option<Vec3>
where
    F: Fn(Vec3) -> SdfSample,
{
    unit_gradient(TETRAHEDRON.map(|k| sdf(p + k * eps).dist))
}

/// Offsets of the four samples for a gradient.
const TETRAHEDRON: [Vec3; 4] = [
    Vec3::new(1.0, -1.0, -1.0),
    Vec3::new(-1.0, -1.0, 1.0),
    Vec3::new(-1.0, 1.0, -1.0),
    Vec3::new(1.0, 1.0, 1.0),
];

/// Direction of the gradient from the distances at the corners of [TETRAHEDRON].
#[inline]
fn unit_gradient(dist: [f32; 4]) -> Option<Vec3> {
    let [a, b, c, d] = dist;
    let [k0, k1, k2, k3] = TETRAHEDRON;
    let n = k0 * a + k1 * b + k2 * c + k3 * d;
    let len = n.length();
    if !len.is_finite() {
        None
    } else if len > 1e-8 {
        Some(n / len)
    } else {
        Some(Vec3::Y)
    }
}

/// [estimate_normal] with all four samples in one evaluation.
// Not inlined, to leave the registers to the marching loop.
#[inline(never)]
fn estimate_normal_batch<S: SdfLanes>(p: Vec3, eps: f32, sdf: &S, cache: &mut S::Cache) -> Vec3 {
    let corners = lanes_of(TETRAHEDRON.map(|k| p + k * eps));
    unit_gradient(sdf.sample(corners, cache).dist.to_array()).unwrap_or(Vec3::Y)
}

/// Unit normal and mean curvature at `p` from five SDF evaluations. The curvature is `1/r`
/// on a sphere and `1/(2r)` on a cylinder of radius `r`, and negative in hollows. It needs a
/// true distance field. With an `eps` of 5% of the radius the error is about 3%.
#[inline]
pub fn normal_and_curvature<F>(p: Vec3, eps: f32, sdf: &F) -> (Vec3, f32)
where
    F: Fn(Vec3) -> SdfSample,
{
    let corners = [
        Vec3::new(1.0, -1.0, -1.0),
        Vec3::new(-1.0, -1.0, 1.0),
        Vec3::new(-1.0, 1.0, -1.0),
        Vec3::new(1.0, 1.0, 1.0),
    ];
    let center = sdf(p).dist;
    let mut gradient = Vec3::ZERO;
    let mut excess = 0.0;
    for corner in corners {
        let dist = sdf(p + corner * eps).dist;
        gradient += corner * dist;
        excess += dist - center;
    }
    // The gradient cancels in this sum and leaves 2 eps² times the Laplacian, which is
    // twice the mean curvature.
    (gradient.normalize_or(Vec3::Y), excess / (4.0 * eps * eps))
}

/// Length of the straight path from the surface point `p` along the unit vector `dir` to the
/// far side of the body, at most `max_length`. It is zero if `dir` points outward.
/// Steps are at least `min_step` long, so thinner gaps can be missed. The path also ends where
/// the surface is nearer than the rounding of the distance in `f32`.
pub fn path_inside<F>(p: Vec3, dir: Vec3, max_length: f32, min_step: f32, sdf: F) -> f32
where
    F: Fn(Vec3) -> SdfSample,
{
    let (mut start, mut depth, mut t) = (0.0, 0.0, min_step);
    while t < max_length {
        let dist = sdf(p + dir * t).dist;
        if dist >= 0.0 {
            // Interpolate the crossing, or thin parts would show the steps as bands.
            let share = depth / (depth + dist).max(f32::MIN_POSITIVE);
            return start + (t - start) * share;
        }
        (start, depth) = (t, -dist);
        t += max(depth, min_step);
        if t <= start {
            // The surface is nearer than the rounding of `t`, so this is the far side.
            return start;
        }
    }
    max_length
}

/// Soft shadow visibility factor in [0, 1] using cone-marching against an SDF.
///
/// The visibility is the least `k * distance / t` along the ray from `t_min` to `t_max`, and 0
/// if the ray comes within `t_max / 50_000`, at most 1e-4, of a surface. `dir` must be a unit
/// vector.
///
/// No step is longer than the distance to the scene, so a ray cannot jump over an occluder,
/// however thin, if the distance field never exceeds the true distance. Steps are at most
/// 3/10 of `t_max`. Where the ray passes something between two steps, one more distance is
/// read at the nearest point that the two steps allow (after Aaltonen), to keep the
/// penumbra free of rings. A step reads the field at most twice.
///
/// A ray that skims a surface takes short steps. If `max_steps` run out before `t_max`, the
/// rest of the ray is not looked at and counts as clear, so raise `max_steps` if distant
/// occluders go missing, or see [soft_shadow_with]. Shadows of a mesh or a
/// [HeightMap](crate::heightmap::HeightMap) are not part of the field: see
/// [soft_shadow_occluded].
pub fn soft_shadow<F>(
    origin: Vec3,
    dir: Vec3,
    t_min: f32,
    t_max: f32,
    k: f32,
    max_steps: u32,
    sdf: F,
) -> f32
where
    F: Fn(Vec3) -> SdfSample,
{
    let config = ShadowConfig {
        t_min,
        t_max,
        k,
        max_steps,
        min_step: 0.0,
        min_step_per_distance: 0.0,
    };
    soft_shadow_with(origin, dir, config, sdf)
}

/// Settings of [soft_shadow_with].
///
/// The least step is the larger of `min_step` and `t * min_step_per_distance` at the distance
/// `t` along the ray. Both are 0 by default, so that no step is longer than the distance to
/// the scene. A least step saves steps where a ray skims a surface, but **the ray can then
/// jump over parts thinner than the step**: `min_step_per_distance: 0.002` steps 2 mm at
/// 1 m and 1 cm at 5 m, too long for a 2 mm wire. A value of either that is negative or not
/// finite counts as 0.
///
/// ```
/// use symplect3d::sdf::ShadowConfig;
///
/// let config = ShadowConfig {
///     max_steps: 64,
///     min_step: 1e-4,
///     ..ShadowConfig::default()
/// };
/// assert_eq!(config.min_step_per_distance, 0.0);
/// ```
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct ShadowConfig {
    /// Distance along the ray where the march starts. It keeps the ray off the surface that
    /// it leaves. The default is 1 mm.
    pub t_min: f32,
    /// Distance where the march ends. The default is 10 m.
    pub t_max: f32,
    /// Hardness: a ray that passes `d` from a surface at the distance `t` sees `k * d / t`.
    /// The default is 16.
    pub k: f32,
    /// Most steps of the march. The default is 128.
    pub max_steps: u32,
    /// Least step in metres. The default is 0.
    pub min_step: f32,
    /// Least step for each metre along the ray. The default is 0.
    pub min_step_per_distance: f32,
}

impl Default for ShadowConfig {
    fn default() -> Self {
        Self {
            t_min: 1e-3,
            t_max: 10.0,
            k: 16.0,
            max_steps: 128,
            min_step: 0.0,
            min_step_per_distance: 0.0,
        }
    }
}

/// [soft_shadow] with the settings in a [ShadowConfig], which can also set a least step.
/// Without one, the two give the same bits.
///
/// The penumbra follows Sebastian Aaltonen's use of the previous step: where the distance
/// stops growing, the nearest point that two steps allow is read as well. `dir` must be a
/// unit vector.
pub fn soft_shadow_with<F>(origin: Vec3, dir: Vec3, config: ShadowConfig, sdf: F) -> f32
where
    F: Fn(Vec3) -> SdfSample,
{
    let ShadowConfig {
        t_min,
        t_max,
        k,
        max_steps,
        min_step,
        min_step_per_distance,
    } = config;
    let mut res = 1.0f32;
    let mut t = t_min.max(1e-6);
    if t > t_max {
        return res;
    }
    // A fixed length would not fit both small and large scenes.
    let contact = (t_max / 50_000.0).min(1e-4);
    let longest = t_max * 3.0 / 10.0;
    // A NaN or endless least step would make every step the longest one.
    let length = |least: f32| {
        if least.is_finite() && least > 0.0 {
            least
        } else {
            0.0
        }
    };
    let (min_step, min_step_per_distance) = (length(min_step), length(min_step_per_distance));
    // The distances at the last two points and the step from the last one, 0 before the first.
    let (mut before, mut last, mut step) = (0.0f32, 0.0f32, 0.0f32);
    for _ in 0..max_steps {
        let h = sdf(origin + dir * t).dist;
        if h < contact {
            return 0.0;
        }
        if !h.is_finite() {
            break;
        }
        res = min(k * h / t, res);
        // The distance fell just now or one step before, so the ray is passing something.
        if step > 0.0 && (h <= last || last <= before) {
            // The empty balls around this point and the last one cross in a circle, `back`
            // behind this point and `off` from the ray. A surface can come no closer.
            let back = (h * h + step * step - last * last) / (2.0 * step);
            let off_squared = h * h - back * back;
            let at = t - back;
            // Read the distance there only if it can darken the result. It decides, as the
            // circle alone would draw penumbras that no surface casts.
            if back > 0.0
                && back <= step
                && off_squared > 0.0
                && at > 0.0
                && k * off_squared.sqrt() / at < res
            {
                let between = sdf(origin + dir * at).dist;
                if between < contact {
                    return 0.0;
                }
                res = min(k * between / at, res);
            }
        }
        // The floor is 0 unless the caller asks for one, and then `h` is the step.
        let floor = max(min_step, t * min_step_per_distance);
        let next = t + max(h, floor).min(longest);
        if next <= t {
            // The surface is nearer than the rounding of `t`.
            return 0.0;
        }
        (before, last, step) = (last, h, next - t);
        t = next;
        if t > t_max {
            break;
        }
    }
    res.clamp(0.0, 1.0)
}

/// [soft_shadow_with] for a scene that also has occluders outside the distance field, such as
/// a [TriangleBvh](crate::bvh::TriangleBvh), a [Bvh](crate::bvh::Bvh) or a
/// [HeightMap](crate::heightmap::HeightMap).
///
/// `occluded` gets the ray from `t_min` on and its length up to `t_max`, and returns true if
/// anything blocks it. The result is then 0 and the field is not read. These occluders cast
/// hard shadows, and only the field has a penumbra. It is not called if `t_min` is beyond
/// `t_max`.
///
/// ```
/// use symplect3d::bvh::TriangleBvh;
/// use symplect3d::glam::{Vec2, Vec3};
/// use symplect3d::heightmap::HeightMap;
/// use symplect3d::sdf::{sd_sphere, soft_shadow_occluded, SdfSample, ShadowConfig};
///
/// let mesh = TriangleBvh::new(
///     &[Vec3::new(-1.0, 2.0, -1.0), Vec3::new(1.0, 2.0, -1.0), Vec3::new(0.0, 2.0, 1.0)],
///     &[[0, 1, 2]],
/// )?;
/// let ground = HeightMap::from_fn(Vec2::splat(-4.0), 0.5, 17, 17, |_| 0.0)?;
/// let ball = |p: Vec3| SdfSample::new(sd_sphere(p - Vec3::new(3.0, 1.0, 0.0), 0.5), 1);
/// let shadow = |from: Vec3| {
///     let blocked = |ray: &symplect3d::math::Ray, length| {
///         mesh.any(ray, length) || ground.intersect(ray, 0.0, length, 0).is_some()
///     };
///     soft_shadow_occluded(from, Vec3::Y, ShadowConfig::default(), blocked, ball)
/// };
/// // Below the triangle, and in the open.
/// assert_eq!(shadow(Vec3::new(0.0, 0.01, 0.0)), 0.0);
/// assert_eq!(shadow(Vec3::new(-2.0, 0.01, 0.0)), 1.0);
/// # Ok::<(), Box<dyn std::error::Error>>(())
/// ```
pub fn soft_shadow_occluded<O, F>(
    origin: Vec3,
    dir: Vec3,
    config: ShadowConfig,
    occluded: O,
    sdf: F,
) -> f32
where
    O: FnOnce(&Ray, f32) -> bool,
    F: Fn(Vec3) -> SdfSample,
{
    let start = config.t_min.max(0.0);
    if start <= config.t_max && occluded(&Ray::new(origin + dir * start, dir), config.t_max - start)
    {
        return 0.0;
    }
    soft_shadow_with(origin, dir, config, sdf)
}

#[cfg(test)]
mod tests {
    use glam::Vec2;

    use super::*;

    #[test]
    fn primitives_keep_the_bits_of_the_standard_minimum_and_maximum() {
        use crate::math::hash2;

        let rim = |a: f32, b: f32| a.max(b).min(0.0);
        for i in 0..20_000 {
            // Halves land on faces and edges, where one side of a comparison is zero.
            let axis = |k| ((hash2(i, k) - 0.5) * 9.0 * 32.0).round() / 32.0;
            let p = Vec3::new(axis(0), axis(1), axis(2));
            let q = p.abs() - Vec3::new(1.0, 0.5, 2.0);
            let expected = q.max(Vec3::ZERO).length() + q.x.max(q.y.max(q.z)).min(0.0);
            let actual = sd_box(p, Vec3::new(1.0, 0.5, 2.0));
            assert_eq!(actual.to_bits(), expected.to_bits(), "box {p}");

            let (dx, dy) = ((p.x * p.x + p.z * p.z).sqrt() - 1.5, p.y.abs() - 2.0);
            let expected = rim(dx, dy) + Vec3::new(dx.max(0.0), dy.max(0.0), 0.0).length();
            let actual = sd_cylinder_y(p, 1.5, 2.0);
            assert_eq!(actual.to_bits(), expected.to_bits(), "cylinder {p}");
        }
    }

    #[test]
    fn capsule_batch_matches_four_scalar_distances_bit_for_bit() {
        use crate::math::hash2;

        let radius = 0.011;
        let point = |i| Vec3::new(hash2(i, 0), hash2(i, 1), hash2(i, 2)) * 20.0 - Vec3::splat(10.0);
        for i in 0..1024 {
            let a = point(i);
            let segments = [
                (a, a),
                (Vec3::ZERO, Vec3::new(1e-5, -2e-5, 0.0)),
                (point(i + 1), point(i + 2)),
                (point(i + 2), point(i + 3)),
            ];
            let batch = CapsuleBatch::new(segments, radius);
            let check = |p| {
                let expected = segments
                    .map(|(a, b)| sd_capsule(p, a, b, radius))
                    .into_iter()
                    .reduce(f32::min)
                    .unwrap();
                assert_eq!(
                    batch.distance(p).to_bits(),
                    expected.to_bits(),
                    "{i} at {p}"
                );
            };
            for (a, b) in segments {
                check(a);
                check(b);
                check((a + b) * 0.5 + Vec3::X * radius);
            }
            check(point(i + 4));
        }
    }

    #[test]
    fn an_invalid_segment_never_hides_a_valid_one_in_the_same_batch() {
        let segment = |y| (Vec3::new(-1.0, y, 0.0), Vec3::new(1.0, y, 0.0));
        let p = Vec3::new(0.0, 0.5, 0.0);
        for bad in [f32::NAN, f32::INFINITY, 3e19] {
            for i in 0..4 {
                for near in (0..4).filter(|&near| near != i) {
                    let mut segments = [segment(50.0); 4];
                    segments[near] = segment(0.0);
                    assert_eq!(CapsuleBatch::new(segments, 0.1).distance(p), 0.4);
                    for broken in [(Vec3::X * bad, Vec3::Y), (Vec3::Y, Vec3::X * bad)] {
                        segments[i] = broken;
                        let dist = CapsuleBatch::new(segments, 0.1).distance(p);
                        assert!(dist.is_nan(), "{bad} in {i}, near {near}: {dist}");
                    }
                }
            }
        }
    }

    #[test]
    fn capsule_tree_matches_a_search_through_all_segments_bit_for_bit() {
        use crate::math::hash2;

        let point = |i| Vec3::new(hash2(i, 0), hash2(i, 1), hash2(i, 2)) * 2.0 - Vec3::ONE;
        for count in [0, 1, 3, 4, 5, 8, 9, 100, 777] {
            // A few long segments cross many boxes. Equal ones cannot be separated.
            let segments: Vec<_> = (0..count)
                .map(|i| match i % 7 {
                    0 => (point(i), point(i + 5000)),
                    1 => (Vec3::ONE * 0.3, Vec3::ONE * 0.3),
                    _ => (point(i), point(i) + point(i + 9000) * 0.05),
                })
                .collect();
            let radius = 0.01;
            let tree = CapsuleTree::new(&segments, radius);
            for i in 0..400 {
                let p = point(i + 20_000) * if i % 2 == 0 { 1.0 } else { 9.0 };
                let expected = segments
                    .iter()
                    .map(|&(a, b)| sd_capsule(p, a, b, radius))
                    .fold(f32::INFINITY, f32::min);
                assert_eq!(tree.distance(p).to_bits(), expected.to_bits(), "{count}");
                for limit in [-1.0, -0.005, 0.02, 0.3, 20.0] {
                    let below = tree.distance_below(p, limit);
                    assert_eq!(below.to_bits(), limit.min(expected).to_bits(), "{limit}");
                }
            }
            // Rounding matters most close to the axis of a long segment.
            for (i, &(a, b)) in (0..).zip(&segments) {
                for t in [0.0, 0.37, 0.81, 1.0] {
                    let p = a.lerp(b, t) + point(i + 30_000) * 1e-4 * t;
                    let expected = segments
                        .iter()
                        .map(|&(a, b)| sd_capsule(p, a, b, radius))
                        .fold(f32::INFINITY, f32::min);
                    assert_eq!(tree.distance(p).to_bits(), expected.to_bits(), "{p}");
                }
            }
        }
        for bad in [f32::NAN, f32::INFINITY] {
            let mut segments = vec![(Vec3::ZERO, Vec3::Y); 20];
            assert!(CapsuleTree::new(&segments, 0.1)
                .distance(Vec3::splat(f32::NAN))
                .is_nan());
            segments[11].1.z = bad;
            assert!(CapsuleTree::new(&segments, 0.1).distance(Vec3::X).is_nan());
        }
    }

    #[test]
    fn bounded_union_skips_only_fields_that_cannot_win() {
        let first = SdfSample::new(-0.25, 1);
        for bound in [first.dist, 0.0] {
            let kept = first.union_bounded(bound, || panic!("unnecessary SDF evaluation"));
            assert_eq!(kept.surface_id, first.surface_id);
            assert_eq!(kept.dist.to_bits(), first.dist.to_bits());
        }
        // A loose or unknown bound requires an exact comparison, including ties.
        for bound in [-1.0, f32::NAN] {
            for distance in [-0.5, -0.25, 0.25] {
                let other = SdfSample::new(distance, 2);
                let expected = first.union(other);
                let actual = first.union_bounded(bound, || other);
                assert_eq!(actual.surface_id, expected.surface_id);
                assert_eq!(actual.dist.to_bits(), expected.dist.to_bits());
            }
        }
    }

    #[test]
    fn smooth_union_lanes_have_the_bits_of_the_single_union() {
        for k in [0.18, 0.1, 2.5] {
            // Gaps on both sides of k, far beyond it and in between.
            let edge = [1.0 - f32::EPSILON, 1.0, 1.0 + f32::EPSILON].map(|x| x * k);
            let near = [0.0, 0.01 * k, 0.3 * k, 0.9 * k, 7.0, f32::INFINITY];
            let gaps: Vec<_> = near.into_iter().chain(edge).flat_map(|x| [x, -x]).collect();
            for d1 in [-3.0, -0.07, 0.0, 0.3, 11.0, f32::INFINITY] {
                for gaps in gaps.windows(4) {
                    let d2 = [0, 1, 2, 3].map(|i| d1 + gaps[i]).map(|d2| max(d2, -9.0));
                    let actual = smooth_union4(Vec4::from_array([d1; 4]), Vec4::from_array(d2), k);
                    let expected = d2.map(|d2| op_smooth_union(d1, d2, k).to_bits());
                    assert_eq!(actual.to_array().map(f32::to_bits), expected, "{d1} {d2:?}");
                }
            }
        }
    }

    #[test]
    fn degenerate_blends_and_invalid_trace_ranges() {
        assert_eq!(op_smooth_union(0.1, 0.1, 0.0), 0.1);
        assert_eq!(op_smooth_union(0.1, -0.2, -1.0), -0.2);
        assert_eq!(op_smooth_union(f32::INFINITY, 0.3, 0.1), 0.3);
        assert_eq!(op_smooth_union(0.3, f32::INFINITY, 0.1), 0.3);
        assert_eq!(
            op_smooth_union(f32::INFINITY, f32::INFINITY, 0.1),
            f32::INFINITY
        );
        assert!(op_smooth_union(f32::NAN, 0.3, 0.1).is_nan());
        assert!(op_smooth_union(0.3, f32::NAN, 0.1).is_nan());
        assert_eq!(sd_tapered_cylinder_y(Vec3::ZERO, 1.0, 0.5, 0.0), 0.0);
        let ray = Ray::new(Vec3::ZERO, Vec3::Z);
        let misses = |range, epsilon, d| {
            trace(&[ray; 5], range, 8, epsilon, |_| SdfSample::new(d, 3))
                .iter()
                .all(Option::is_none)
        };
        assert!(!misses((0.0, 1.0), 0.001, -1.0));
        assert!(misses((3.0, 1.0), 0.001, -1.0));
        assert!(misses((0.0, 1.0), 0.0, -1.0));
        // The distance equals the tolerance at first, and is a hit one step later.
        assert!(!misses((0.0, 1.0), 0.001, 0.001));
        // The tolerance overflows.
        assert!(misses((100.0, 200.0), f32::MAX, -1.0));
        for d in [f32::NAN, f32::NEG_INFINITY, f32::INFINITY] {
            assert!(misses((0.0, 1.0), 0.001, d));
        }
    }

    #[test]
    fn tapered_cylinder_never_overestimates_the_distance() {
        let to_edge = |q: Vec2, a: Vec2, b: Vec2| {
            let t = (q - a).dot(b - a) / (b - a).length_squared();
            q.distance(a.lerp(b, t.clamp(0.0, 1.0)))
        };
        for (bottom, top, height) in [(2.0, 0.1, 1.0), (0.1, 1.5, 0.8), (0.18, 0.115, 10.2)] {
            let corners = [
                Vec2::ZERO,
                Vec2::new(bottom, 0.0),
                Vec2::new(top, height),
                Vec2::Y * height,
            ];
            for (i, j) in (0..40).flat_map(|i| (0..40).map(move |j| (i, j))) {
                let q = Vec2::new(i as f32 * 0.1, (j as f32 * 0.05 - 0.5) * height);
                let exact = corners
                    .windows(2)
                    .map(|e| to_edge(q, e[0], e[1]))
                    .fold(f32::INFINITY, f32::min);
                let d = sd_tapered_cylinder_y(Vec3::new(q.x, q.y, 0.0), bottom, top, height);
                assert!(d.abs() <= exact + 1e-5, "{q}: {d} exceeds {exact}");
            }
        }
        // Beside the wall the perpendicular distance is exact.
        let d = sd_tapered_cylinder_y(Vec3::new(1.0, 0.5, 0.0), 1.0, 0.0, 1.0);
        assert!((d - 0.5 * std::f32::consts::FRAC_1_SQRT_2).abs() < 1e-6);
    }

    #[test]
    fn leaf_distance_matches_the_nearest_point_of_its_outline() {
        for (length, width) in [(0.06_f32, 0.007), (0.05, 0.03), (1.0, 1.0)] {
            // Walk along the arc from the middle to the tip.
            let radius = (length * length + width * width) / (2.0 * width);
            let arc: Vec<_> = (0..=4000)
                .map(|i| {
                    let x = length * i as f32 / 4000.0;
                    Vec2::new(x, (radius * radius - x * x).sqrt() - (radius - width))
                })
                .collect();
            for (i, j) in (0..25).flat_map(|i| (0..25).map(move |j| (i, j))) {
                let q = Vec2::new(i as f32 * length, j as f32 * width) / 12.0;
                let nearest = arc.iter().map(|p| p.distance(q)).fold(f32::MAX, f32::min);
                let inside =
                    q.x < length && q.y < (radius * radius - q.x * q.x).sqrt() - (radius - width);
                let expected = if inside { -nearest } else { nearest };
                // A thick slab leaves only the outline.
                for (sx, sz) in [(1.0, 1.0), (-1.0, 1.0), (1.0, -1.0)] {
                    let p = Vec3::new(q.x * sx, 0.0, q.y * sz);
                    let d = sd_leaf_y(p, length, width, 9.0);
                    assert!((d - expected).abs() < 2e-3 * length, "{p}: {d}, {expected}");
                }
            }
            // Above the blade the distance is exact as well.
            let above = Vec3::new(0.0, 0.3 * length, 0.0);
            let d = sd_leaf_y(above, length, width, 0.1 * length);
            assert!((d - 0.2 * length).abs() < 1e-6);
        }
    }

    #[test]
    fn smooth_union_keeps_the_bits_of_the_plain_formula() {
        for k in [0.02_f32, 0.1, 0.35, 3.0] {
            for i in 0..=4000 {
                let d1 = (i % 37) as f32 * 0.013 - 0.2;
                let d2 = d1 + (i as f32 / 2000.0 - 1.0) * 1.5 * k;
                let h = (0.5 + 0.5 * (d2 - d1) / k).clamp(0.0, 1.0);
                let expected = d2 * (1.0 - h) + d1 * h - k * h * (1.0 - h);
                let actual = op_smooth_union(d1, d2, k);
                assert_eq!(actual.to_bits(), expected.to_bits(), "{d1} {d2} {k}");
            }
        }
    }

    #[test]
    fn path_inside_stops_when_steps_no_longer_change_the_distance() {
        // One long step reaches a layer where steps of 1e-9 vanish in the rounding of 1.0.
        let calls = std::cell::Cell::new(0);
        let body = |p: Vec3| {
            calls.set(calls.get() + 1);
            assert!(calls.get() < 10, "no progress");
            SdfSample::new(if p.z < 0.5 { -1.0 } else { -1e-9 }, 1)
        };
        assert_eq!(path_inside(Vec3::ZERO, Vec3::Z, 2.0, 1e-9, body), 1.0);
    }

    #[test]
    fn curvature_and_inner_path_of_simple_bodies() {
        let direction = Vec3::new(0.48, 0.6, 0.64);
        for radius in [0.004, 0.05, 2.0] {
            let ball = |p| SdfSample::new(sd_sphere(p, radius), 1);
            let (normal, curvature) =
                normal_and_curvature(direction * radius, 0.05 * radius, &ball);
            assert!((normal - direction).length() < 1e-2);
            assert!(
                (curvature * radius - 1.0).abs() < 0.04,
                "{}",
                curvature * radius
            );
            let hollow = |p| SdfSample::new(-sd_sphere(p, radius), 1);
            let (_, inward) = normal_and_curvature(direction * radius, 0.05 * radius, &hollow);
            assert!((inward + curvature).abs() * radius < 1e-3);

            let tube = |p| SdfSample::new(sd_cylinder_y(p, radius, 10.0 * radius), 1);
            let side = Vec3::new(0.6, 0.0, 0.8) * radius;
            let (_, curvature) = normal_and_curvature(side, 0.05 * radius, &tube);
            assert!(
                (curvature * radius - 0.5).abs() < 0.02,
                "{}",
                curvature * radius
            );

            for cosine in [0.1_f32, 0.5, 1.0] {
                let inward = Vec3::new((1.0 - cosine * cosine).sqrt(), 0.0, -cosine);
                let limit = 10.0 * radius;
                let top = Vec3::Z * radius;
                let path = path_inside(top, inward, limit, 0.02 * radius, ball);
                assert!(
                    (path / radius - 2.0 * cosine).abs() < 0.01,
                    "{}",
                    path / radius
                );
                assert_eq!(path_inside(top, -inward, limit, 0.02 * radius, ball), 0.0);
                let capped = path_inside(top, inward, 0.1 * radius, 0.02 * radius, ball);
                assert_eq!(capped, 0.1 * radius);
            }
        }
    }

    struct OneByOne<F>(F);

    impl<F: Fn(Vec3) -> SdfSample> SdfLanes for OneByOne<F> {
        type Cache = ();

        fn sample(&self, [x, y, z]: [Vec4; 3], _: &mut ()) -> SdfBatch {
            let samples = [0, 1, 2, 3].map(|i| (self.0)(Vec3::new(x[i], y[i], z[i])));
            SdfBatch {
                dist: Vec4::from_array(samples.map(|s| s.dist)),
                surface_id: Vec4::from_array(samples.map(|s| f32::from(s.surface_id))),
            }
        }
    }

    /// The hits of [sphere_trace], checked to be those of [sphere_trace_batch] bit for bit.
    fn trace(
        rays: &[Ray],
        (t_min, t_max): (f32, f32),
        max_steps: u32,
        epsilon: f32,
        sdf: impl Fn(Vec3) -> SdfSample,
    ) -> Vec<Option<Hit>> {
        let single = |ray| sphere_trace(ray, t_min, t_max, max_steps, epsilon, &sdf);
        let hits: Vec<_> = rays.iter().map(single).collect();
        let stale = Hit {
            t: 0.0,
            position: Vec3::ZERO,
            normal: Vec3::Y,
            surface_id: 99,
        };
        let mut batch = vec![Some(stale); rays.len()];
        sphere_trace_batch(
            rays,
            &mut batch,
            t_min,
            t_max,
            max_steps,
            epsilon,
            &OneByOne(&sdf),
        );
        for (i, (hit, expected)) in batch.iter().zip(&hits).enumerate() {
            let bits = |hit: Hit| {
                let vectors = [hit.position, hit.normal].map(|v| v.to_array().map(f32::to_bits));
                (hit.t.to_bits(), vectors, hit.surface_id)
            };
            assert_eq!(
                hit.map(bits),
                expected.map(bits),
                "ray {i} of {}",
                rays.len()
            );
        }
        hits
    }

    #[test]
    fn each_ray_of_a_batch_ends_on_its_own() {
        // The X coordinate picks how the distance changes along a ray.
        let sdf = |p: Vec3| {
            let beyond = |dist| if p.z > 1.0 { dist } else { 0.3 };
            let kind = p.x.round() as u16;
            let dist = match kind {
                0 => 4.0 - p.z,
                // Hundreds of steps.
                1 => (4.0 - p.z) * 0.02,
                2 => 0.3,
                3 => beyond(f32::NAN),
                4 => beyond(f32::INFINITY),
                5 => beyond(f32::NEG_INFINITY),
                // Nothing is near until the coordinates overflow.
                _ if p.z.is_finite() => 1e9,
                _ => -1.0,
            };
            SdfSample::new(dist, kind)
        };
        let ray = |kind: u16| Ray {
            origin: Vec3::X * f32::from(kind),
            dir: Vec3::Z * if kind == 6 { 1e30 } else { 1.0 },
        };
        for (usual, other) in (0..7).flat_map(|i| (0..7).map(move |j| (i, j))) {
            for place in 0..9 {
                let kinds: [_; 9] = std::array::from_fn(|i| if i == place { other } else { usual });
                let rays = kinds.map(ray);
                for (t_max, max_steps, arriving) in [(9.0, 999, 0..2), (f32::INFINITY, 40, 0..1)] {
                    let hits = trace(&rays, (0.0, t_max), max_steps, 1e-3, sdf);
                    let arrived = hits.iter().map(Option::is_some);
                    assert!(arrived.eq(kinds.iter().map(|kind| arriving.contains(kind))));
                }
            }
        }
        // The distance is below the tolerance of the second step, but not of the first.
        let near = |max_steps| {
            trace(&[ray(0)], (0.0, 1.0), max_steps, 1e-3, |_| {
                SdfSample::new(1e-3, 1)
            })
        };
        assert!(near(1)[0].is_none() && near(2)[0].is_some());
        // The tolerance overflows on the way.
        let far = trace(&[ray(0)], (0.0, f32::INFINITY), 9, 1e30, |_| {
            SdfSample::new(2e30, 1)
        });
        assert!(far[0].is_none());
    }

    #[test]
    fn soft_shadows_do_not_depend_on_the_unit_of_length() {
        let sun = Vec3::new(0.48, 0.64, 0.6);
        let ball = |p: Vec3, r: f32| sd_sphere(p - Vec3::Y * r, r);
        // The shadow of a ball with the radius `scale` on the floor.
        let shadow = |floor: Vec3, scale: f32| {
            let (near, far) = (0.03 * scale, 5.0 * scale);
            soft_shadow(floor * scale, sun, near, far, 10.0, 96, |p| {
                SdfSample::new(ball(p, scale), 1)
            })
        };
        let (mut dark, mut lit) = (0, 0);
        for (i, j) in (0..32).flat_map(|i| (0..32).map(move |j| (i, j))) {
            let floor = Vec3::new(i as f32 * 0.15 - 3.1, 1e-3, j as f32 * 0.15 - 3.1);
            let expected = shadow(floor, 1.0);
            dark += u32::from(expected == 0.0);
            lit += u32::from(expected == 1.0);
            // Powers of two scale every length without rounding.
            for exponent in 1..=14 {
                let actual = shadow(floor, 0.5_f32.powi(exponent));
                assert_eq!(
                    actual.to_bits(),
                    expected.to_bits(),
                    "{floor} 2^-{exponent}"
                );
            }
            // The distance that counts as contact does not grow beyond 1e-4.
            for scale in [30.0, 1000.0] {
                let actual = shadow(floor, scale);
                assert!(
                    (actual - expected).abs() < 0.05,
                    "{floor} {scale}: {actual}"
                );
            }
        }
        assert!(dark > 100 && lit > 100, "{dark} {lit}");
    }

    #[test]
    fn soft_shadows_stop_at_a_plate_thinner_than_the_old_least_step() {
        let slab = |p: Vec3, x: f32| SdfSample::new((p.x - x).abs() - 0.001, 1);
        // A 2 mm plate just ahead: steps of at least 2 cm went from 1 mm to 21 mm.
        for center in [0.0035, 0.01, 0.015, 0.5, 1.0, 4.9] {
            let shadow = soft_shadow(Vec3::ZERO, Vec3::X, 0.001, 5.0, 16.0, 64, |p| {
                slab(p, center)
            });
            assert_eq!(shadow, 0.0, "{center}");
        }

        // The same plate, 1 m above a floor, casts a shadow without holes.
        let half = Vec3::new(0.3, 0.001, 0.3);
        let plate = |p: Vec3| SdfSample::new(sd_box(p - Vec3::Y, half), 1);
        let suns = [
            Vec3::Y,
            Vec3::new(0.6, 0.8, 0.0),
            Vec3::new(0.8, 0.36, 0.48),
            Vec3::new(0.96, 0.28, 0.0),
        ];
        for sun in suns {
            // Where the ray from the floor crosses the plate, well inside its rim.
            for (i, j) in (0..41).flat_map(|i| (0..41).map(move |j| (i, j))) {
                let cross = Vec3::new(i as f32 * 0.014 - 0.28, 1.0, j as f32 * 0.014 - 0.28);
                let floor = cross - sun / sun.y;
                let shadow = soft_shadow(floor, sun, 0.001, 5.0, 16.0, 64, plate);
                assert_eq!(shadow, 0.0, "{sun} {floor}");
            }
        }
    }

    #[test]
    fn soft_shadows_are_close_to_the_least_value_along_the_ray() {
        let ball = |p: Vec3| sd_sphere(p - Vec3::new(0.0, 0.5, 0.0), 0.5);
        let cube = |p: Vec3| sd_box(p - Vec3::new(0.0, 0.5, 0.0), Vec3::splat(0.4));
        let thin = |p: Vec3| sd_box(p - Vec3::Y, Vec3::new(0.3, 0.001, 0.3));
        let flat = |_: Vec3| f32::MAX;
        let scenes: [&dyn Fn(Vec3) -> f32; 4] = [&ball, &cube, &thin, &flat];
        let suns = [Vec3::new(0.48, 0.64, 0.6), Vec3::new(0.96, 0.28, 0.0)];
        for (scene, sdf) in scenes.into_iter().enumerate() {
            // Each scene stands on a floor.
            let field = |p: Vec3| sdf(p).min(p.y);
            for (sun, k) in suns.into_iter().flat_map(|s| [(s, 8.0), (s, 32.0)]) {
                for (i, j) in (0..12).flat_map(|i| (0..12).map(move |j| (i, j))) {
                    let floor = Vec3::new(i as f32 * 0.21 - 2.1, 2e-3, j as f32 * 0.21 - 1.4);
                    let actual = soft_shadow(floor, sun, 0.01, 5.0, k, 256, |p| {
                        SdfSample::new(field(p), 1)
                    });
                    let mut least = 1.0f32;
                    for step in 0..=10_000 {
                        let t = 0.01 + step as f32 * (4.99 / 10_000.0);
                        least = least.min((k * field(floor + sun * t) / t).max(0.0));
                    }
                    // Every value the march reads lies on the ray, so it cannot be darker.
                    let message = format!("{scene} {sun} {k} {floor}: {actual} {least}");
                    assert!(actual >= least - 2e-3, "{message}");
                    assert!(actual <= least + 0.04, "{message}");
                }
            }
        }
    }

    #[test]
    fn soft_shadows_stay_between_0_and_1() {
        let shadow = |dir: Vec3, range: (f32, f32), k: f32, steps: u32, sdf: fn(Vec3) -> f32| {
            soft_shadow(Vec3::ZERO, dir, range.0, range.1, k, steps, |p| {
                SdfSample::new(sdf(p), 1)
            })
        };
        let fields: [fn(Vec3) -> f32; 9] = [
            |_| 0.0,
            |_| -1.0,
            |_| 1e-3,
            |_| f32::NAN,
            |_| f32::INFINITY,
            |_| f32::NEG_INFINITY,
            |_| f32::MAX,
            // A distance that grows or falls faster than the ray moves.
            |p| 1e-3 + p.x * p.x * 100.0,
            |p| (1.0 - p.x * 100.0).abs() + 1e-3,
        ];
        let ranges = [
            (0.0, 0.0),
            (0.0, 5.0),
            (0.001, 5.0),
            (5.0, 1.0),
            (1.0, f32::MAX),
            (0.001, f32::INFINITY),
            (f32::NAN, 5.0),
            (0.001, f32::NAN),
            (-1.0, -0.5),
        ];
        for (field, sdf) in fields.into_iter().enumerate() {
            for range in ranges {
                for k in [0.0, 16.0, f32::INFINITY, f32::NAN] {
                    for steps in [0, 1, 2, 64] {
                        for dir in [Vec3::X, Vec3::ZERO] {
                            let value = shadow(dir, range, k, steps, sdf);
                            assert!(
                                (0.0..=1.0).contains(&value),
                                "{field} {range:?} {k} {steps} {dir}: {value}"
                            );
                        }
                    }
                }
            }
        }
        // A step too small to move the ray ends it, rather than running out of steps.
        assert_eq!(shadow(Vec3::X, (1e6, 2e6), 16.0, u32::MAX, |_| 2e-4), 0.0);
    }

    #[test]
    fn traced_normals_fit_thin_fibers() {
        use crate::math::hash2;

        let axis = Vec3::new(0.48, 0.6, 0.64);
        // The last two are a hair, and a thread 170 m from the origin.
        for (center, radius, limit) in [
            (Vec3::ZERO, 1.0, 0.9999),
            (Vec3::ZERO, 1e-2, 0.9999),
            (Vec3::ZERO, 1e-3, 0.9999),
            (Vec3::ZERO, 35e-6, 0.9999),
            (Vec3::splat(100.0), 35e-5, 0.98),
        ] {
            let end = axis * 100.0 * radius;
            for i in 0..64 {
                let direction = Vec3::from_array([0, 1, 2].map(|k| hash2(i, k) - 0.5));
                let side = direction.cross(axis).normalize();
                let ray = Ray::new(center + side * 9.0 * radius, -side);
                let hits = trace(&[ray], (0.0, 20.0 * radius), 64, 1e-2 * radius, |p| {
                    SdfSample::new(sd_capsule(p, center - end, center + end, radius), 1)
                });
                let normal = hits[0].expect("the ray crosses the axis").normal;
                assert!(normal.dot(side) > limit, "{radius} m: {normal}, {side}");
            }
        }
    }

    #[test]
    fn sphere_trace_hits_unit_sphere() {
        let ray = Ray::new(Vec3::new(0.0, 0.0, -4.0), Vec3::Z);
        let hits = trace(&[ray], (0.0, 20.0), 96, 1e-4, |p| {
            SdfSample::new(sd_sphere(p, 1.0), 7)
        });
        let hit = hits[0].expect("should hit sphere");
        assert_eq!(hit.surface_id, 7);
        assert!((hit.t - 3.0).abs() < 1e-2);
        assert!((hit.normal - Vec3::new(0.0, 0.0, -1.0)).length() < 1e-2);

        // Neighbors hit the sphere or the wall after different numbers of steps, graze the
        // sphere, start at an invalid point or meet an invalid distance. Every number of
        // rays leaves other lanes unused.
        let sdf = |p: Vec3| {
            let (sphere, wall) = (sd_sphere(p, 1.0), 4.0 - p.z);
            let dist = if p.y > 1.3 {
                f32::NAN
            } else {
                sphere.min(wall)
            };
            SdfSample::new(dist, if sphere < wall { 7 } else { 8 })
        };
        let rays: Vec<_> = (0..21)
            .map(|i| match i {
                9 => Ray::new(Vec3::new(f32::INFINITY, 0.0, -4.0), Vec3::Z),
                _ => Ray::new(
                    Vec3::new(0.0, i as f32 * 0.1 - 0.3, -4.0),
                    Vec3::new(0.0, (i % 3) as f32 * 0.05, 1.0),
                ),
            })
            .collect();
        for count in 0..=rays.len() {
            // The wall is at the very end of the second range, and out of reach in the last two.
            for (t_max, max_steps, epsilon, walls) in [
                (20.0, 96, 1e-4, true),
                (8.0, 96, 1e-3, true),
                (7.9, 96, 1e-4, false),
                (20.0, 6, 1e-4, false),
            ] {
                let hits = trace(&rays[..count], (0.0, t_max), max_steps, epsilon, sdf);
                let ids: Vec<_> = hits
                    .iter()
                    .map(|hit| hit.map(|hit| hit.surface_id))
                    .collect();
                if count == rays.len() {
                    assert_eq!(ids.contains(&Some(8)), walls, "{ids:?}");
                    assert!(ids.contains(&Some(7)) && ids.contains(&None), "{ids:?}");
                }
            }
            // Some rays arrive at the very last step.
            for max_steps in 0..12 {
                trace(&rays[..count], (0.0, 20.0), max_steps, 1e-4, sdf);
            }
        }
    }

    /// A wire of 2 mm along z, 1 m above the origin.
    fn wire(p: Vec3) -> SdfSample {
        let (a, b) = (Vec3::new(0.0, 1.0, -0.5), Vec3::new(0.0, 1.0, 0.5));
        SdfSample::new(sd_capsule(p, a, b, 0.001), 1)
    }

    #[test]
    fn soft_shadow_with_keeps_the_shadow_of_a_wire_of_2_mm_whole() {
        let suns = [
            Vec3::Y,
            Vec3::new(0.6, 0.8, 0.0),
            Vec3::new(0.96, 0.28, 0.0),
        ];
        // Least steps of 2 cm, and of 2 mm for each metre along the ray.
        let coarse =
            [(0.02, 0.0), (0.0, 0.002)].map(|(min_step, min_step_per_distance)| ShadowConfig {
                min_step,
                min_step_per_distance,
                ..ShadowConfig::default()
            });
        let mut missed = [0, 0];
        for sun in suns {
            // Floor points whose rays pass up to 0.8 mm beside the axis of the wire.
            for (i, j) in (0..81).flat_map(|i| (0..17).map(move |j| (i, j))) {
                let cross = Vec3::new((j - 8) as f32 * 1e-4, 1.0, i as f32 * 0.01 - 0.4);
                let floor = cross - sun / sun.y;
                let shadow = soft_shadow_with(floor, sun, ShadowConfig::default(), wire);
                assert_eq!(shadow, 0.0, "{sun} {floor}");
                for (config, missed) in coarse.into_iter().zip(&mut missed) {
                    *missed += u32::from(soft_shadow_with(floor, sun, config, wire) > 0.0);
                }
            }
        }
        assert!(missed.iter().all(|&n| n > 500), "{missed:?}");
    }

    #[test]
    fn a_least_step_takes_a_skimming_ray_past_the_steps_that_ran_out() {
        // A ray 1 mm above a floor toward a ball 2 m away.
        let field = |p: Vec3| {
            let ball = sd_sphere(p - Vec3::new(2.0, 0.0, 0.0), 0.3);
            SdfSample::new(ball.min(p.y), 1)
        };
        let origin = Vec3::new(0.0, 1e-3, 0.0);
        let config = ShadowConfig {
            k: 1000.0,
            max_steps: 64,
            ..ShadowConfig::default()
        };
        assert_eq!(soft_shadow_with(origin, Vec3::X, config, field), 1.0);
        for least in [
            ShadowConfig {
                min_step: 0.05,
                ..config
            },
            ShadowConfig {
                min_step_per_distance: 0.1,
                ..config
            },
        ] {
            let shadow = soft_shadow_with(origin, Vec3::X, least, field);
            assert_eq!(shadow, 0.0, "{least:?}");
        }
    }

    #[test]
    fn soft_shadow_with_draws_a_grazing_penumbra_without_rings() {
        let ball = |p: Vec3| sd_sphere(p - Vec3::new(0.0, 0.5, 0.0), 0.5).min(p.y);
        let sun = Vec3::new(0.96, 0.28, 0.0);
        for min_step in [0.0, 1e-4] {
            let config = ShadowConfig {
                t_min: 0.01,
                t_max: 6.0,
                k: 32.0,
                max_steps: 256,
                min_step,
                ..ShadowConfig::default()
            };
            // Across the edge of the long shadow, in steps of 2 mm.
            for i in 0..600 {
                let floor = Vec3::new(-1.8, 2e-3, i as f32 * 0.002);
                let actual = soft_shadow_with(floor, sun, config, |p| SdfSample::new(ball(p), 1));
                let least = (0..=20_000).fold(1.0f32, |least, step| {
                    let t = 0.01 + step as f32 * (5.99 / 20_000.0);
                    least.min((32.0 * ball(floor + sun * t) / t).max(0.0))
                });
                assert!(
                    (actual - least).abs() < 0.005,
                    "{min_step} {floor}: {actual} {least}"
                );
            }
        }
    }

    #[test]
    fn a_least_step_that_is_no_length_counts_as_none() {
        let ball = |p: Vec3| SdfSample::new(sd_sphere(p - Vec3::X, 0.25), 1);
        let config = ShadowConfig::default();
        for bad in [f32::NAN, f32::INFINITY, f32::NEG_INFINITY, -1.0] {
            for least in [
                ShadowConfig {
                    min_step: bad,
                    ..config
                },
                ShadowConfig {
                    min_step_per_distance: bad,
                    ..config
                },
            ] {
                let shadow = soft_shadow_with(Vec3::ZERO, Vec3::X, least, ball);
                assert_eq!(shadow, 0.0, "{least:?}");
            }
        }
    }

    #[test]
    fn soft_shadow_with_does_not_depend_on_the_number_of_threads() {
        use rayon::prelude::*;
        let sun = Vec3::new(0.96, 0.28, 0.0);
        let config = ShadowConfig {
            min_step: 1e-4,
            min_step_per_distance: 2e-4,
            ..ShadowConfig::default()
        };
        let run = |threads| {
            rayon::ThreadPoolBuilder::new()
                .num_threads(threads)
                .build()
                .unwrap()
                .install(|| {
                    (0..4096)
                        .into_par_iter()
                        .map(|i| {
                            let cross = Vec3::new(
                                (i % 64) as f32 * 4e-2 - 1.28,
                                1.0,
                                (i / 64) as f32 * 0.02 - 0.64,
                            );
                            soft_shadow_with(cross - sun / sun.y, sun, config, wire).to_bits()
                        })
                        .collect::<Vec<_>>()
                })
        };
        let one = run(1);
        assert!(one.contains(&0) && one.contains(&1.0f32.to_bits()));
        for threads in [2, 5] {
            assert_eq!(one, run(threads), "{threads} threads");
        }
    }

    #[test]
    fn soft_shadow_occluded_adds_hard_shadows_to_those_of_the_field() {
        let config = ShadowConfig::default();
        let origin = Vec3::new(0.01, 1e-3, 0.0);
        let sun = Vec3::new(0.02, 1.0, 0.0).normalize();
        let near = |p: Vec3| SdfSample::new(sd_sphere(p - Vec3::new(0.17, 1.0, 0.0), 0.1), 1);
        let lit = soft_shadow_with(origin, sun, config, near);
        assert!(lit > 0.0 && lit < 1.0, "{lit}");
        let open = soft_shadow_occluded(
            origin,
            sun,
            config,
            |ray, length| {
                assert_eq!(ray.origin, origin + sun * config.t_min);
                assert_eq!(length, config.t_max - config.t_min);
                false
            },
            near,
        );
        assert_eq!(open.to_bits(), lit.to_bits());
        let blocked = soft_shadow_occluded(
            origin,
            sun,
            config,
            |_, _| true,
            |_| panic!("the field is not read"),
        );
        assert_eq!(blocked, 0.0);
        // Nothing lies between a start beyond the end and the end.
        let empty = ShadowConfig {
            t_min: 2.0,
            t_max: 1.0,
            ..config
        };
        let shadow = soft_shadow_occluded(origin, sun, empty, |_, _| panic!("no ray"), near);
        assert_eq!(shadow, 1.0);
    }
}
