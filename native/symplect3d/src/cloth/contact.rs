// SPDX-License-Identifier: MIT
//! Geometry of layered cloth: closest features, separating slabs, a box tree for pairs and
//! the inspection of finished meshes.
//!
//! A pair is a vertex and a triangle or two edges. Both sides are convex, so the direction
//! between their closest points gives two parallel planes with one side beyond each. While
//! every corner stays beyond its plane, the two cannot touch, at any time of a straight
//! motion. This is what the solver uses to shorten moves, and what the inspection uses to
//! prove that two triangles are apart.

use glam::{DVec3, Vec3};

use crate::backend::ComputeBackend;

/// Fewer items than this stay on the calling thread.
const PARALLEL_ITEMS: usize = 4096;
const RUN: usize = 256;

/// `kernel(i)` for every `i` below `count`, in order. The threads only share out the work.
pub(super) fn map<B, T, F>(backend: &B, count: usize, kernel: F) -> Vec<T>
where
    B: ComputeBackend + ?Sized,
    T: Send,
    F: Fn(usize) -> T + Sync + Send,
{
    if count < PARALLEL_ITEMS {
        return (0..count).map(kernel).collect();
    }
    // Fewer than 2^32 runs, because all callers have `u32` indices.
    let runs = backend.par_rows(count.div_ceil(RUN) as u32, |run| {
        let first = run as usize * RUN;
        let run: Vec<T> = (first..(first + RUN).min(count)).map(&kernel).collect();
        run
    });
    runs.into_iter().flatten().collect()
}

/// Physical offset and desired separation in metres. A body contributes no
/// cloth thickness and has its own allowance. Only the allowance can compress.
pub(super) fn contact_distances(
    sheet: f64,
    other: Option<f64>,
    clearance: f64,
    body_clearance: f64,
) -> (f64, f64) {
    // The hard offset always uses the actual Fabric (f32) values. Keep
    // authored precision for the soft target until both offsets are added.
    let fabric = |v: f64| f64::from(v as f32);
    let floor = 0.5 * (fabric(sheet) + fabric(other.unwrap_or(0.0)));
    let extra = if other.is_some() {
        clearance
    } else {
        body_clearance
    };
    (floor, 0.5 * (sheet + other.unwrap_or(0.0)) + extra)
}

/// A vertex and a triangle, or two edges. Side A is the first one or two vertices.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub(super) struct Pair {
    pub vertices: [u32; 4],
    /// 1 for a vertex and a triangle, 2 for two edges.
    pub split: u8,
}

/// The closest points of a pair, `sum(weight * corner)`, seen as a vector from side B to
/// side A, with the slab between the two sides.
#[derive(Debug, Clone, Copy)]
pub(super) struct Gap {
    /// Positive and summing to 1 on side A, negative and summing to -1 on side B.
    pub weights: [f64; 4],
    /// Unit vector towards side A, or zero if the closest points coincide.
    pub normal: DVec3,
    /// Between the two points. Rounding can miss the closest ones, so the sides may be
    /// nearer to each other than this, but never farther apart.
    pub distance: f64,
    /// The width of the slab across `normal` that has the two sides on its two sides, or 0
    /// without one. They are never nearer to each other than this.
    pub apart: f64,
}

/// Where on the segment from `a` to `b` the point closest to `p` lies.
fn on_segment(p: DVec3, a: DVec3, b: DVec3) -> f64 {
    let ab = b - a;
    let length = ab.length_squared();
    if length > 0.0 {
        ((p - a).dot(ab) / length).clamp(0.0, 1.0)
    } else {
        0.0
    }
}

fn point_triangle([p, a, b, c]: [DVec3; 4]) -> [f64; 4] {
    let normal = (b - a).cross(c - a);
    let area = normal.length_squared();
    if area > 0.0 {
        let v = normal.dot((p - a).cross(c - a)) / area;
        let w = normal.dot((b - a).cross(p - a)) / area;
        if v >= 0.0 && w >= 0.0 && v + w <= 1.0 {
            return [1.0, v + w - 1.0, -v, -w];
        }
    }
    // Outside the prism over the triangle, the closest point is on its border. Trying all
    // three edges also covers needles, where the signs above are mostly rounding.
    let ab = on_segment(p, a, b);
    let bc = on_segment(p, b, c);
    let ca = on_segment(p, c, a);
    closest_of(
        [p, a, b, c],
        [
            [1.0, ab - 1.0, -ab, 0.0],
            [1.0, 0.0, bc - 1.0, -bc],
            [1.0, -ca, 0.0, ca - 1.0],
        ],
    )
}

fn edge_edge([a, b, c, d]: [DVec3; 4]) -> [f64; 4] {
    let (u, v, w) = (b - a, d - c, a - c);
    let (uu, uv, vv) = (u.dot(u), u.dot(v), v.dot(v));
    let (uw, vw) = (u.dot(w), v.dot(w));
    let det = uu * vv - uv * uv;
    let mut inside = None;
    if det > 1e-8 * uu * vv {
        let s = (uv * vw - vv * uw) / det;
        let t = (uu * vw - uv * uw) / det;
        if (0.0..=1.0).contains(&s) && (0.0..=1.0).contains(&t) {
            return [1.0 - s, s, t - 1.0, -t];
        }
    } else {
        // The difference above is mostly rounding for edges that are almost parallel. The
        // cross product keeps its digits, and such edges can still pass each other closely
        // with all four ends far away.
        let normal = u.cross(v);
        let det = normal.length_squared();
        if det > 0.0 {
            let s = (v.cross(w).dot(normal) / det).clamp(0.0, 1.0);
            let t = on_segment(a + u * s, c, d);
            inside = Some([1.0 - s, s, t - 1.0, -t]);
        }
    }
    // The squared distance is convex, so without a minimum inside, an end takes part.
    let (ta, tb) = (on_segment(a, c, d), on_segment(b, c, d));
    let (sc, sd) = (on_segment(c, a, b), on_segment(d, a, b));
    let first = [1.0, 0.0, ta - 1.0, -ta];
    closest_of(
        [a, b, c, d],
        [
            inside.unwrap_or(first),
            first,
            [0.0, 1.0, tb - 1.0, -tb],
            [1.0 - sc, sc, -1.0, 0.0],
            [1.0 - sd, sd, 0.0, -1.0],
        ],
    )
}

pub(super) fn blend(corners: &[DVec3; 4], weights: &[f64; 4]) -> DVec3 {
    corners[0] * weights[0]
        + corners[1] * weights[1]
        + corners[2] * weights[2]
        + corners[3] * weights[3]
}

/// The first of the candidates with the smallest distance.
fn closest_of<const N: usize>(corners: [DVec3; 4], candidates: [[f64; 4]; N]) -> [f64; 4] {
    let mut best = candidates[0];
    let mut least = blend(&corners, &best).length_squared();
    for candidate in &candidates[1..] {
        let distance = blend(&corners, candidate).length_squared();
        if distance < least {
            (best, least) = (*candidate, distance);
        }
    }
    best
}

impl Pair {
    pub fn corners(&self, at: &[DVec3]) -> [DVec3; 4] {
        self.vertices.map(|v| at[v as usize])
    }

    pub fn gap(&self, at: &[DVec3]) -> Gap {
        gap(self.corners(at), self.split)
    }
}

pub(super) fn gap(corners: [DVec3; 4], split: u8) -> Gap {
    let weights = if split == 1 {
        point_triangle(corners)
    } else {
        edge_edge(corners)
    };
    let between = blend(&corners, &weights);
    let distance = between.length();
    let mut normal = if distance > 0.0 {
        between / distance
    } else {
        DVec3::ZERO
    };
    let mut apart = slab(&corners, split, normal);
    // The slab is as wide as the distance, unless rounding has missed the closest points or
    // turned the short way between them. The normal of both edges or of the triangle has
    // more digits then.
    if apart < 0.999 * distance {
        let [a, b, c, d] = corners;
        let across = if split == 1 {
            (c - b).cross(d - b)
        } else {
            (b - a).cross(d - c)
        };
        let across = across.normalize_or_zero();
        for direction in [across, -across] {
            let width = slab(&corners, split, direction);
            if width > apart {
                (normal, apart) = (direction, width);
            }
        }
    }
    Gap {
        weights,
        normal,
        distance,
        apart,
    }
}

/// The ends of the slab across `normal` between the two sides: the lowest corner of side A
/// and the highest one of side B. There is a slab if the first is greater.
pub(super) fn slab_ends(along: &[f64; 4], split: u8) -> (f64, f64) {
    let (a, b) = along.split_at(split as usize);
    (
        a.iter().fold(f64::INFINITY, |m, &v| m.min(v)),
        b.iter().fold(f64::NEG_INFINITY, |m, &v| m.max(v)),
    )
}

/// How far a unit vector proves the two sides to be apart. Every point of a side is a mean
/// of its corners, so this holds for any direction, however it was found.
fn slab(corners: &[DVec3; 4], split: u8, normal: DVec3) -> f64 {
    let (low, high) = slab_ends(&corners.map(|c| normal.dot(c)), split);
    (low - high).max(0.0)
}

/// Whether the two sides of a pair meet while every corner moves straight and evenly from its
/// start to its end, all at the same time. `false` is a proof. Sides that come within about
/// 1e-9 of the longest way of each other may count as meeting.
pub(super) fn meet(from: &[DVec3; 4], to: &[DVec3; 4], split: u8) -> bool {
    let at = |t: f64| [0, 1, 2, 3].map(|i| from[i] + (to[i] - from[i]) * t);
    meet_between(&at, split, 0.0, 1.0)
}

/// Conservative CCD for a positive offset. For any fixed unit normal each
/// projected corner difference is affine in time. If all of them clear the
/// offset at both ends, the entire interval is safe, even if the identity of
/// the closest features changes. Non-coplanarity alone cannot prove this.
pub(super) fn breaches(from: [DVec3; 4], to: [DVec3; 4], split: u8, floor: f64) -> bool {
    fn visit(
        a: [DVec3; 4],
        b: [DVec3; 4],
        split: u8,
        floor: f64,
        depth: u32,
        budget: &mut usize,
    ) -> bool {
        let mid = [0, 1, 2, 3].map(|i| (a[i] + b[i]) * 0.5);
        let g = gap(mid, split);
        if g.distance < floor {
            return true;
        }
        if slab(&a, split, g.normal) >= floor && slab(&b, split, g.normal) >= floor {
            return false;
        }
        // Never accept an uncertified interval, including near tangencies.
        if depth == 0 || *budget == 0 {
            return true;
        }
        *budget -= 1;
        visit(a, mid, split, floor, depth - 1, budget)
            || visit(mid, b, split, floor, depth - 1, budget)
    }
    // Work relative to one moving corner to avoid cancellation in the slabs.
    let relative = |p: [DVec3; 4]| p.map(|v| v - p[0]);
    let mut budget = 4096;
    visit(relative(from), relative(to), split, floor, 48, &mut budget)
}

fn meet_between(at: &impl Fn(f64) -> [DVec3; 4], split: u8, start: f64, end: f64) -> bool {
    let ends = [at(start), at(end)];
    let half = 0.5 * (start + end);
    let normal = gap(at(half), split).normal;
    // The width of a fixed slab between two corners changes evenly, so one that is open at
    // both ends is open all the time.
    if ends.iter().all(|c| slab(c, split, normal) > 1e-12) || never_flat(&ends, split) {
        return false;
    }
    end - start < 1e-9 || meet_between(at, split, start, half) || meet_between(at, split, half, end)
}

/// Whether the four corners are proven to lie in no common plane at any time between the two
/// ends. Two sides that are apart cannot meet before they do.
fn never_flat(ends: &[[DVec3; 4]; 2], split: u8) -> bool {
    let sides = ends.map(|[a, b, c, d]| {
        if split == 1 {
            [c - b, d - b, a - b]
        } else {
            [b - a, d - c, c - a]
        }
    });
    let volume = |i: usize, j: usize, k: usize| sides[i][0].cross(sides[j][1]).dot(sides[k][2]);
    // The volume is a cubic polynomial of time and lies between its Bernstein coefficients.
    let coefficients = [
        volume(0, 0, 0),
        (volume(1, 0, 0) + volume(0, 1, 0) + volume(0, 0, 1)) / 3.0,
        (volume(0, 1, 1) + volume(1, 0, 1) + volume(1, 1, 0)) / 3.0,
        volume(1, 1, 1),
    ];
    let longest = sides.iter().flatten().map(|s| s.length());
    let size = longest.fold(0.0, f64::max);
    // Far above the rounding for coordinates of up to 64 m.
    let margin = 1e-12 * size * size * (1.0 + size);
    coefficients.iter().all(|&v| v > margin) || coefficients.iter().all(|&v| v < -margin)
}

/// The closed box of some points.
#[derive(Debug, Clone, Copy)]
pub(super) struct Bounds {
    min: DVec3,
    max: DVec3,
}

impl Bounds {
    const EMPTY: Self = Self {
        min: DVec3::INFINITY,
        max: DVec3::NEG_INFINITY,
    };

    /// Finite points only, so the order of the arguments of `min` does not matter.
    pub fn of(points: impl IntoIterator<Item = DVec3>) -> Self {
        points.into_iter().fold(Self::EMPTY, |b, p| Self {
            min: b.min.min(p),
            max: b.max.max(p),
        })
    }

    pub fn grown(self, by: f64) -> Self {
        Self {
            min: self.min - DVec3::splat(by),
            max: self.max + DVec3::splat(by),
        }
    }

    pub fn union(self, other: Self) -> Self {
        Self {
            min: self.min.min(other.min),
            max: self.max.max(other.max),
        }
    }

    fn distance_squared(&self, other: &Self) -> f64 {
        (self.min - other.max)
            .max(other.min - self.max)
            .max(DVec3::ZERO)
            .length_squared()
    }

    pub fn meets(&self, other: &Self) -> bool {
        self.min.cmple(other.max).all() && other.min.cmple(self.max).all()
    }
}

/// A binary tree over boxes for overlap queries.
pub(super) struct Tree {
    /// In depth-first order: the first child of an inner node directly follows it.
    nodes: Vec<Node>,
    /// Boxes with their indices, in the order of the leaves.
    leaves: Vec<(Bounds, u32)>,
}

struct Node {
    bounds: Bounds,
    /// The second child, or 0 for a leaf.
    second: u32,
    first_leaf: u32,
    leaves: u32,
}

impl Tree {
    /// Items without a box count for the indices but are never found.
    pub fn new(boxes: impl Iterator<Item = Option<Bounds>>) -> Self {
        let mut tree = Self {
            nodes: Vec::new(),
            leaves: boxes
                .zip(0..)
                .filter_map(|(bounds, i)| Some((bounds?, i)))
                .collect(),
        };
        if !tree.leaves.is_empty() {
            tree.split(0, tree.leaves.len());
        }
        tree
    }

    pub fn over<const N: usize>(at: &[DVec3], primitives: &[[u32; N]]) -> Self {
        Self::new(primitives.iter().map(|p| Some(bounds_of(at, p))))
    }

    fn split(&mut self, first: usize, end: usize) {
        let range = &mut self.leaves[first..end];
        let bounds = range.iter().fold(Bounds::EMPTY, |b, l| b.union(l.0));
        let node = self.nodes.len();
        self.nodes.push(Node {
            bounds,
            second: 0,
            first_leaf: first as u32,
            leaves: (end - first) as u32,
        });
        if range.len() <= 4 {
            return;
        }
        let centers = Bounds::of(range.iter().map(|l| l.0.min + l.0.max));
        let size = centers.max - centers.min;
        let axis = if size.x >= size.y && size.x >= size.z {
            0
        } else if size.y >= size.z {
            1
        } else {
            2
        };
        // The index breaks ties, so the two halves are the same sets on every platform.
        let half = range.len() / 2;
        range.select_nth_unstable_by(half, |a, b| {
            let center = |l: &(Bounds, u32)| l.0.min[axis] + l.0.max[axis];
            center(a).total_cmp(&center(b)).then(a.1.cmp(&b.1))
        });
        self.split(first, first + half);
        self.nodes[node].second = self.nodes.len() as u32;
        self.split(first + half, end);
    }

    /// Keep the partition and leaf IDs for a fixed-topology animation.
    #[allow(dead_code)] // Used by the garment replay adapter.
    pub fn refit(&mut self, bounds: impl Fn(usize) -> Bounds) {
        for (b, id) in &mut self.leaves {
            *b = bounds(*id as usize);
        }
        for i in (0..self.nodes.len()).rev() {
            let n = &self.nodes[i];
            self.nodes[i].bounds = if n.second == 0 {
                let start = n.first_leaf as usize;
                self.leaves[start..start + n.leaves as usize]
                    .iter()
                    .fold(Bounds::EMPTY, |b, l| b.union(l.0))
            } else {
                self.nodes[i + 1]
                    .bounds
                    .union(self.nodes[n.second as usize].bounds)
            };
        }
    }

    /// Replaces `hits` by the indices of all boxes that meet `query`, in rising order.
    pub fn query(&self, query: &Bounds, hits: &mut Vec<u32>) {
        self.collect(|b| b.meets(query), hits);
        hits.sort_unstable();
    }

    /// Prune by Euclidean distance as well as per-axis overlap. A large
    /// normal separation must not cause a full scan of two parallel sheets.
    #[allow(dead_code)] // Used by the garment replay adapter.
    pub fn within(&self, query: &Bounds, radius: f64, hits: &mut Vec<u32>) {
        let expanded = query.grown(radius);
        self.collect(
            |b| b.meets(&expanded) && b.distance_squared(query) <= radius * radius,
            hits,
        );
    }

    fn collect(&self, overlaps: impl Fn(&Bounds) -> bool, hits: &mut Vec<u32>) {
        hits.clear();
        let mut stack = [0_u32; 64];
        let mut waiting = usize::from(!self.nodes.is_empty());
        while waiting > 0 {
            waiting -= 1;
            let index = stack[waiting];
            let node = &self.nodes[index as usize];
            if !overlaps(&node.bounds) {
                continue;
            }
            if node.second == 0 {
                let first = node.first_leaf as usize;
                let leaves = &self.leaves[first..first + node.leaves as usize];
                hits.extend(leaves.iter().filter(|l| overlaps(&l.0)).map(|l| l.1));
            } else {
                // The halves differ by at most one, so 2^32 boxes have under 32 levels.
                stack[waiting] = node.second;
                stack[waiting + 1] = index + 1;
                waiting += 2;
            }
        }
    }
}

pub(super) fn bounds_of<const N: usize>(at: &[DVec3], primitive: &[u32; N]) -> Bounds {
    Bounds::of(primitive.iter().map(|&v| at[v as usize]))
}

/// The three edges of every triangle without repeats, smaller index first, sorted.
pub(super) fn edges_of(triangles: &[[u32; 3]]) -> Vec<[u32; 2]> {
    let mut edges: Vec<_> = triangles
        .iter()
        .flat_map(|&[a, b, c]| [[a, b], [b, c], [c, a]])
        .map(|[a, b]| [a.min(b), a.max(b)])
        .collect();
    edges.sort_unstable();
    edges.dedup();
    edges
}

/// Whether every edge has one triangle on either side with the same orientation.
pub(super) fn is_closed(triangles: &[[u32; 3]]) -> bool {
    let mut edges: Vec<_> = triangles
        .iter()
        .flat_map(|&[a, b, c]| [[a, b], [b, c], [c, a]])
        .map(|[a, b]| ([a.min(b), a.max(b)], a < b))
        .collect();
    edges.sort_unstable();
    !edges.is_empty()
        && edges.len() % 2 == 0
        && edges
            .chunks(2)
            .all(|e| e[0].0 == e[1].0 && e[0].1 != e[1].1)
        && edges.windows(3).all(|e| e[0].0 != e[2].0)
}

/// Proves that two convex sets of two or three corners are apart: some pair of features has
/// a slab with all corners of one set beyond one plane and all of the other beyond the
/// other, by more than the rounding of the test itself.
fn separated(a: &[DVec3], b: &[DVec3]) -> bool {
    let largest = |set: &[DVec3]| {
        set.iter().fold(0.0_f64, |m, p| {
            m.max(p.x.abs().max(p.y.abs()).max(p.z.abs()))
        })
    };
    let margin = 16.0 * f64::EPSILON * largest(a).max(largest(b));
    let apart = |corners: [DVec3; 4], split: u8| {
        let n = gap(corners, split).normal;
        let low = |set: &[DVec3]| set.iter().fold(f64::INFINITY, |m, p| m.min(n.dot(*p)));
        let high = |set: &[DVec3]| set.iter().fold(f64::NEG_INFINITY, |m, p| m.max(n.dot(*p)));
        low(a) - high(b) > margin || low(b) - high(a) > margin
    };
    let sides = |set: &[DVec3]| if set.len() == 3 { 3 } else { 1 };
    let vertices = |points: &[DVec3], face: &[DVec3]| {
        face.len() == 3
            && points
                .iter()
                .any(|&p| apart([p, face[0], face[1], face[2]], 1))
    };
    vertices(a, b)
        || vertices(b, a)
        || (0..sides(a)).any(|i| {
            let (p, q) = (a[i], a[(i + 1) % a.len()]);
            (0..sides(b)).any(|j| apart([p, q, b[j], b[(j + 1) % b.len()]], 2))
        })
}

fn checked(positions: &[Vec3], triangles: &[[u32; 3]]) -> Result<Vec<DVec3>, &'static str> {
    if !positions.iter().all(|p| p.is_finite()) {
        return Err("mesh positions must be finite");
    }
    let in_range = |&i: &u32| (i as usize) < positions.len();
    if triangles.len() >= 1 << 31 || !triangles.iter().flatten().all(in_range) {
        return Err("a mesh triangle has an index out of range");
    }
    Ok(positions.iter().map(|p| p.as_dvec3()).collect())
}

/// Number of pairs of a triangle of the first and a triangle of the second mesh that are
/// not proven to be apart, for checks of finished frames.
///
/// Two triangles are apart if a plane lies between them. The test looks for one between
/// each pair of features in `f64` and asks for more room than its own rounding, so a result
/// of 0 means that no triangles touch or cross. Triangles that only touch, or come within
/// about 1e-15 of their coordinates, are counted.
///
/// Fails for positions that are not finite and for indices out of range.
pub fn count_mesh_intersections(
    (positions, triangles): (&[Vec3], &[[u32; 3]]),
    (other_positions, other_triangles): (&[Vec3], &[[u32; 3]]),
) -> Result<usize, &'static str> {
    let a = checked(positions, triangles)?;
    let b = checked(other_positions, other_triangles)?;
    let tree = Tree::over(&b, other_triangles);
    Ok(mesh_hits(&a, triangles, &b, other_triangles, &tree))
}

pub(super) fn mesh_hits(
    a: &[DVec3],
    triangles: &[[u32; 3]],
    b: &[DVec3],
    other_triangles: &[[u32; 3]],
    tree: &Tree,
) -> usize {
    let mut hits = Vec::new();
    let mut count = 0;
    for triangle in triangles {
        tree.query(&bounds_of(a, triangle), &mut hits);
        let corners = triangle.map(|i| a[i as usize]);
        count += hits
            .iter()
            .filter(|&&j| {
                !separated(
                    &corners,
                    &other_triangles[j as usize].map(|i| b[i as usize]),
                )
            })
            .count();
    }
    count
}

/// Number of pairs of triangles of one mesh that cross each other, in the way of
/// [count_mesh_intersections]. For triangles that share a corner, the two sides opposite to
/// it are tested. Triangles that share two corners can only fold flat onto each other,
/// which does not count.
pub fn count_self_intersections(
    positions: &[Vec3],
    triangles: &[[u32; 3]],
) -> Result<usize, &'static str> {
    let at = checked(positions, triangles)?;
    let tree = Tree::over(&at, triangles);
    Ok(self_hits(&at, triangles, &tree))
}

pub(super) fn self_hits(at: &[DVec3], triangles: &[[u32; 3]], tree: &Tree) -> usize {
    let mut hits = Vec::new();
    let mut count = 0;
    for (i, triangle) in (0_u32..).zip(triangles) {
        tree.query(&bounds_of(at, triangle), &mut hits);
        for other in hits.iter().filter(|&&j| j > i) {
            let other = &triangles[*other as usize];
            let rest = |of: &[u32; 3], without: &[u32; 3]| -> Vec<DVec3> {
                let own = of.iter().filter(|v| !without.contains(v));
                own.map(|&v| at[v as usize]).collect()
            };
            let (a, b) = (rest(triangle, other), rest(other, triangle));
            let whole = |t: &[u32; 3]| t.map(|v| at[v as usize]);
            let apart = match (a.len(), b.len()) {
                (3, 3) => separated(&a, &b),
                (2, 2) => separated(&a, &whole(other)) && separated(&b, &whole(triangle)),
                _ => true,
            };
            count += usize::from(!apart);
        }
    }
    count
}

/// Number of points inside a closed mesh, by the winding number of the mesh around each.
/// The mesh may consist of several closed parts. The result means nothing for open ones.
/// A point on the surface may count either way.
///
/// Fails for positions that are not finite and for indices out of range.
pub fn count_points_inside(
    points: &[Vec3],
    (positions, triangles): (&[Vec3], &[[u32; 3]]),
) -> Result<usize, &'static str> {
    let at = checked(positions, triangles)?;
    let points = checked(points, &[])?;
    let tree = Tree::over(&at, triangles);
    Ok(inside_hits(&points, &at, triangles, &tree))
}

pub(super) fn inside_hits(
    points: &[DVec3],
    at: &[DVec3],
    triangles: &[[u32; 3]],
    tree: &Tree,
) -> usize {
    let mut hits = Vec::new();
    let inside = |&&p: &&DVec3| {
        // Everything that a ray towards +X can reach.
        let ray = Bounds {
            min: p,
            max: DVec3::new(f64::INFINITY, p.y, p.z),
        };
        tree.query(&ray, &mut hits);
        let turns: i64 = hits
            .iter()
            .map(|&i| crossing(p, triangles[i as usize], at))
            .sum();
        turns != 0
    };
    points.iter().filter(inside).count()
}

/// 1 if the ray from `p` towards +X leaves through the triangle, -1 if it enters, or 0.
fn crossing(p: DVec3, triangle: [u32; 3], at: &[DVec3]) -> i64 {
    // The side of an edge on which `p` lies, seen along X. Both triangles at an edge get
    // opposite signs, since they evaluate the same terms. On the edge itself, `p` counts as
    // moved by a tiny step along Y and a far smaller one along Z.
    let side = |i: u32, j: u32| {
        let (a, b) = (at[i.min(j) as usize], at[i.max(j) as usize]);
        let (dy, dz) = (b.y - a.y, b.z - a.z);
        let area = dy * (p.z - a.z) - dz * (p.y - a.y);
        let sign = [area, -dz, dy]
            .into_iter()
            .find(|&v| v != 0.0)
            .map_or(0, |v| if v > 0.0 { 1 } else { -1 });
        if i < j {
            sign
        } else {
            -sign
        }
    };
    let [a, b, c] = triangle;
    let sign = side(a, b);
    if sign == 0 || side(b, c) != sign || side(c, a) != sign {
        return 0;
    }
    let [a, b, c] = triangle.map(|i| at[i as usize]);
    let ahead = (b - a).cross(c - a).dot(a - p);
    if (sign > 0 && ahead > 0.0) || (sign < 0 && ahead < 0.0) {
        sign
    } else {
        0
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Numbers from -1 to 1.
    fn noise() -> impl FnMut() -> f64 {
        let mut state = 0x9e37_79b9_7f4a_7c15_u64;
        move || {
            state ^= state << 13;
            state ^= state >> 7;
            state ^= state << 17;
            (state >> 11) as f64 / (1_u64 << 52) as f64 - 1.0
        }
    }

    #[test]
    fn closest_points_beat_a_dense_search_and_give_a_slab() {
        let mut next = noise();
        for round in 0..400 {
            let mut corners = [DVec3::ZERO; 4].map(|_| DVec3::new(next(), next(), next()));
            match round % 4 {
                // Needles, parallel edges and points in the plane of the triangle.
                1 => corners[3] = corners[2] + (corners[2] - corners[1]) * 1e-9,
                2 => corners[3] = corners[2] + (corners[1] - corners[0]),
                3 => corners.iter_mut().for_each(|c| c.z = 0.0),
                _ => {}
            }
            for split in [1, 2] {
                let found = gap(corners, split);
                let (a, b) = found.weights.split_at(split as usize);
                assert!(a.iter().all(|&w| (0.0..=1.0).contains(&w)));
                assert!(b.iter().all(|&w| (-1.0..=0.0).contains(&w)));
                assert!((a.iter().sum::<f64>() - 1.0).abs() < 1e-12);
                assert!((b.iter().sum::<f64>() + 1.0).abs() < 1e-12);
                for i in 0..=24 {
                    for j in 0..=24 {
                        let (s, t) = (f64::from(i) / 24.0, f64::from(j) / 24.0);
                        let weights = if split == 1 {
                            [1.0, s - 1.0, -s * (1.0 - t), -s * t]
                        } else {
                            [1.0 - s, s, t - 1.0, -t]
                        };
                        let distance = blend(&corners, &weights).length();
                        assert!(found.distance <= distance + 1e-9, "round {round}");
                    }
                }
                // Every corner lies beyond the plane of its side. The proof is exactly what the
                // corners give, because the distance of the points may be too large for one.
                let along = corners.map(|c| found.normal.dot(c));
                let (low, high) = slab_ends(&along, split);
                assert_eq!(found.apart, (low - high).max(0.0), "round {round}");
                assert!(found.apart <= found.distance + 1e-15, "round {round}");
                if found.distance > 1e-6 {
                    assert!(found.apart > found.distance - 1e-7, "round {round}");
                }
            }
        }
    }

    #[test]
    fn edges_that_are_almost_parallel_get_a_proven_distance() {
        // Two edges of 128 m that cross at an angle, one above the other. The distance is
        // the height, and all four ends are farther apart.
        for angle in [1e-3, 1e-5, 1e-6, 1e-7, 1e-8] {
            for height in [1e-5, 1e-3] {
                for shift in [0.0, 7.0, -40.0] {
                    let corners = [
                        DVec3::new(-64.0, 0.0, height),
                        DVec3::new(64.0, 0.0, height),
                        DVec3::new(-64.0, (-64.0 - shift) * angle, 0.0),
                        DVec3::new(64.0, (64.0 - shift) * angle, 0.0),
                    ];
                    let found = gap(corners, 2);
                    let case = (angle, height, shift, found);
                    assert!(found.apart <= height * (1.0 + 1e-9), "{case:?}");
                    assert!(found.apart >= height * 0.99, "{case:?}");
                    assert!(found.distance <= height * 1.01, "{case:?}");
                }
            }
        }
    }

    #[test]
    fn straight_motions_meet_exactly_when_they_should() {
        let (x, y, z) = (DVec3::X, DVec3::Y, DVec3::Z);
        let still = [y, -x - z, x - z, z];
        let to = |a: DVec3| [a, still[1], still[2], still[3]];
        // Through the triangle, up to it, past its corner and close to its corner.
        assert!(meet(&still, &to(-y), 1));
        assert!(!meet(&still, &to(y * 1e-6), 1));
        assert!(!meet(&still, &to(z * 4.0 - y), 1));
        assert!(meet(&still, &to(z * 1.99 - y), 1));
        assert!(!meet(&still, &to(z * 2.01 - y), 1));
        // Both sides move, and are at the same place at the same time or at different times.
        let shifted = |p: DVec3, by: DVec3| [p, still[1] + by, still[2] + by, still[3] + by];
        let from = shifted(y, -x * 4.0);
        assert!(meet(&from, &shifted(-y, x * 4.0), 1));
        assert!(!meet(&from, &shifted(-y, x * 0.5), 1));
        // Edges that cross, stop short of it, pass side by side and collide in one plane.
        let edges = |h: f64| [-x + y * h, x + y * h, -z, z];
        assert!(meet(&edges(1.0), &edges(-1.0), 2));
        assert!(!meet(&edges(1.0), &edges(1e-6), 2));
        let level = |a: f64, h: f64| [x * a, x * (a + 1.0), -x + z * h, z * h];
        assert!(!meet(&level(-9.0, 1e-4), &level(9.0, 1e-4), 2));
        assert!(meet(&level(1.0, 0.0), &level(-3.0, 0.0), 2));
    }

    #[test]
    fn straight_motions_agree_with_a_dense_search() {
        let mut next = noise();
        let (mut met, mut clear) = (0, 0);
        for round in 0..2000 {
            let split = 1 + (round % 2) as u8;
            let mut corners = || [DVec3::ZERO; 4].map(|_| DVec3::new(next(), next(), next()));
            let (from, to) = (corners(), corners());
            let at = |t: f64| [0, 1, 2, 3].map(|i| from[i] + (to[i] - from[i]) * t);
            let least = (0..=400)
                .map(|i| gap(at(f64::from(i) / 400.0), split).distance)
                .fold(f64::INFINITY, f64::min);
            // No corner moves by more than 4 in all, so none by more than 0.01 per sample.
            if meet(&from, &to, split) {
                assert!(least < 0.01, "round {round}: {least}");
                met += 1;
            } else {
                assert!(least > 0.0, "round {round}");
                clear += 1;
            }
            // Something that turns and stretches as one never meets itself.
            let turned = from.map(|p| DVec3::new(-p.z, 1.5 * p.y, p.x) + DVec3::X * 3.0);
            assert!(!meet(&from, &turned, split), "round {round}");
        }
        assert!(met > 200 && clear > 200, "{met} {clear}");
    }

    #[test]
    fn offset_ccd_finds_a_short_vertex_face_encounter() {
        let at = |x, z| {
            [
                DVec3::new(x, 0.0, z),
                -DVec3::X - DVec3::Y,
                DVec3::X - DVec3::Y,
                DVec3::Y,
            ]
        };
        let h = 0.0005;
        assert!(breaches(at(-11.0, h * 0.99), at(35.0, h * 0.99), 1, h));
        assert!(!breaches(at(-11.0, h * 1.01), at(35.0, h * 1.01), 1, h));
    }

    #[test]
    fn refitted_tree_finds_nearby_boxes_after_reordering() {
        let point = |x| Bounds::of([DVec3::X * x]);
        let mut tree = Tree::new((0..100).map(|i| Some(point(i as f64))));
        tree.refit(|i| point((i * 37 % 100) as f64));
        let mut hits = Vec::new();
        for i in 0..100 {
            tree.within(&point((i * 37 % 100) as f64 + 0.1), 0.2, &mut hits);
            assert_eq!(hits, [i as u32]);
        }
    }

    #[test]
    fn the_tree_finds_the_same_boxes_as_a_search_of_all() {
        let mut next = noise();
        let boxes: Vec<_> = (0..300)
            .map(|_| Bounds::of([DVec3::new(next(), next(), next())]).grown(0.1 * next().abs()))
            .collect();
        let tree = Tree::new(boxes.iter().copied().map(Some));
        let mut hits = Vec::new();
        for query in &boxes {
            tree.query(query, &mut hits);
            let all: Vec<u32> = (0..300)
                .filter(|&i| boxes[i as usize].meets(query))
                .collect();
            assert_eq!(hits, all);
        }
        Tree::new(std::iter::empty()).query(&boxes[0], &mut hits);
        assert!(hits.is_empty());
    }

    #[test]
    fn inspection_tells_crossing_touching_and_separate_triangles_apart() {
        let flat = [Vec3::ZERO, Vec3::X, Vec3::Z];
        let one = [[0, 1, 2]];
        let count = |other: [Vec3; 3]| {
            let forward = count_mesh_intersections((&flat, &one), (&other, &one)).unwrap();
            let back = count_mesh_intersections((&other, &one), (&flat, &one)).unwrap();
            assert_eq!(forward, back);
            forward
        };
        let raised = |y: f32| flat.map(|p| p + Vec3::Y * y);
        assert_eq!(count(raised(1e-6)), 0);
        assert_eq!(count(raised(0.0)), 1);
        // An edge through the interior, with every corner far from the other triangle.
        let (low, high) = (Vec3::new(0.2, -1.0, 0.2), Vec3::new(0.2, 1.0, 0.2));
        assert_eq!(count([low, high, Vec3::new(0.2, 1.0, 0.9)]), 1);
        assert_eq!(count([low, high, high * 2.0].map(|p| p + Vec3::X)), 0);
        // In one plane, with boxes that overlap.
        assert_eq!(count(flat.map(|p| Vec3::new(1.0 - p.x, 0.0, 1.1 - p.z))), 0);
        assert_eq!(count(flat.map(|p| Vec3::new(1.0 - p.x, 0.0, 0.9 - p.z))), 1);

        assert!(count_mesh_intersections((&[Vec3::NAN; 3], &one), (&flat, &one)).is_err());
        assert!(count_mesh_intersections((&flat, &one), (&flat, &[[0, 1, 3]])).is_err());
    }

    #[test]
    fn self_inspection_sees_triangles_that_share_a_corner() {
        let mut fan = [
            Vec3::ZERO,
            Vec3::new(1.0, 0.0, -0.5),
            Vec3::new(1.0, 0.0, 0.5),
            Vec3::new(1.0, 1.0, 0.0),
            Vec3::new(1.0, 0.1, 0.0),
        ];
        let triangles = [[0, 1, 2], [0, 3, 4]];
        assert_eq!(count_self_intersections(&fan, &triangles), Ok(0));
        fan[4].y = -0.1;
        assert_eq!(count_self_intersections(&fan, &triangles), Ok(1));
        // A shared edge is no intersection.
        assert_eq!(
            count_self_intersections(&fan, &[[0, 1, 2], [2, 1, 3]]),
            Ok(0)
        );
    }

    #[test]
    fn the_winding_number_counts_points_level_with_corners_and_edges() {
        let corner = |i: u32| Vec3::new((i & 1) as f32, ((i >> 1) & 1) as f32, (i >> 2) as f32);
        let cube: Vec<Vec3> = (0..8).map(corner).collect();
        let triangles = [
            [0, 2, 1],
            [1, 2, 3],
            [4, 5, 6],
            [5, 7, 6],
            [0, 1, 4],
            [1, 5, 4],
            [2, 6, 3],
            [3, 6, 7],
            [0, 4, 2],
            [2, 4, 6],
            [1, 3, 5],
            [3, 7, 5],
        ];
        assert!(is_closed(&triangles));
        assert!(!is_closed(&triangles[1..]));
        assert!(!is_closed(&[]));
        let steps = [-0.5_f32, 0.25, 0.5, 0.75, 1.5];
        for x in steps {
            for y in steps {
                for z in steps {
                    let p = Vec3::new(x, y, z);
                    let inside = p.min_element() > 0.0 && p.max_element() < 1.0;
                    let count = count_points_inside(&[p], (&cube, &triangles));
                    assert_eq!(count, Ok(usize::from(inside)), "{p}");
                }
            }
        }
        // Level with two edges and four corners, but outside.
        let beside = [Vec3::new(-1.0, 0.0, 0.0), Vec3::new(-1.0, 1.0, 1.0)];
        assert_eq!(count_points_inside(&beside, (&cube, &triangles)), Ok(0));
    }
}
