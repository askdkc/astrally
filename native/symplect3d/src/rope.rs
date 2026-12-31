//! Ropes made of [Strands]: contact between strands, twist, and a laid initial shape.
//!
//! [Strands::step_with_contacts] keeps the axes of any two segments one diameter apart and
//! applies Coulomb friction between them. [Strands::step_twisted] also carries a [Twist].
//! [Lay] places strands as the helices of a laid rope.
//!
//! Contacts are solved by Jacobi iteration. Every correction is computed from the same
//! positions and then added in the order of the segment pairs, so neither the thread count
//! nor the search grid can change the result. A correction is divided by the largest number
//! of contacts at one of its vertices. Both sides of a pair share that divisor, so contacts
//! conserve momentum, and the several segment pairs that report one touching point do not
//! add up to several times the push.
//!
//! Twist follows the discrete elastic rods of Bergou et al. (2008). A reference frame is
//! carried from the root by parallel transport, and each segment has one angle against it.
//! An isotropic rod reaches its twist equilibrium much faster than it bends, so the angles
//! are set to that equilibrium in every substep. The twist is then uniform and the torque
//! is `GJ * angle / length`. Its force on the centerline is the gradient of the angle by
//! which the transported frame turns. A Cosserat rod with quaternions would have needed
//! another stretch and bending solver.

use std::f64::consts::{PI, TAU};

#[cfg(test)]
use glam::DVec3;
use glam::Vec3;

use crate::backend::ComputeBackend;
use crate::math::portable;
use crate::sdf::{checked_normal, SdfSample};
use crate::strand::Strands;

/// Jacobi iterations of the contacts in one substep.
const ITERATIONS: usize = 4;
/// Segments or pairs handled by one task.
const CHUNK: usize = 256;
/// Average number of neighbours of a segment above which the search gives up. Strands that
/// lie on top of each other would otherwise need memory for every pair of segments.
const MAX_NEIGHBOURS: usize = 128;
/// Largest cell index along one axis of the search grid, 21 bits.
const CELLS: f32 = 2_000_000.0;
/// Marks a segment pair that does not push.
const IDLE: [f32; 4] = [0.0; 4];

/// What the contact solver needs to know about the strands.
pub(crate) struct Touch<'a> {
    pub nodes: usize,
    pub diameter: f32,
    pub friction: f32,
    pub inv_mass: &'a [f32],
    /// Rest length of the segments of each strand.
    pub spacing: &'a [f32],
}

impl Touch<'_> {
    fn segments(&self) -> usize {
        self.spacing.len() * (self.nodes - 1)
    }

    /// First vertex of a segment.
    fn vertex(&self, segment: usize) -> usize {
        segment + segment / (self.nodes - 1)
    }

    /// Whether two segments can touch. Close neighbours along one strand always are near
    /// each other. A loop tight enough to touch itself needs half a circle of arc.
    fn apart(&self, a: usize, b: usize) -> bool {
        let per_strand = self.nodes - 1;
        if a / per_strand != b / per_strand {
            return true;
        }
        let bend = 1.6 * self.diameter / self.spacing[a / per_strand];
        // The cast saturates, so very fine sampling only skips more.
        a.abs_diff(b) > (bend.min(CELLS) as usize + 1).max(2)
    }

    /// Moves the vertices `now` out of each other. `old` holds the start of the substep.
    ///
    /// The collider acts after this. So that it does not push strands back into each other,
    /// contacts may move a vertex towards it only until it touches.
    pub fn resolve<B: ComputeBackend + ?Sized>(
        &self,
        backend: &B,
        now: &mut [Vec3],
        old: &[Vec3],
        collider: &(impl Fn(Vec3) -> SdfSample + Send + Sync),
    ) -> Result<(), &'static str> {
        let pairs = self.near_pairs(backend, now)?;
        if pairs.is_empty() {
            return Ok(());
        }
        let mut corrections = vec![(IDLE, Vec3::ZERO); pairs.len()];
        let mut count = vec![0_u32; now.len()];
        let walls = self.walls(&pairs, now, collider);
        for _ in 0..ITERATIONS {
            let mut chunks: Vec<_> = corrections.chunks_mut(CHUNK).collect();
            let positions: &[Vec3] = now;
            backend.try_for_each_mut(&mut chunks, |c, chunk| {
                for (i, out) in chunk.iter_mut().enumerate() {
                    *out = self.correct(pairs[c * CHUNK + i], positions, old);
                }
                Ok::<_, &'static str>(())
            })?;
            count.fill(0);
            for (&[a, b], (share, _)) in pairs.iter().zip(&corrections) {
                for (v, &share) in self.vertices(a, b).into_iter().zip(share) {
                    count[v] += u32::from(share != 0.0);
                }
            }
            for (&[a, b], &(share, push)) in pairs.iter().zip(&corrections) {
                if share == IDLE {
                    continue;
                }
                let vertices = self.vertices(a, b);
                let most = vertices
                    .into_iter()
                    .zip(share)
                    .filter(|&(_, share)| share != 0.0)
                    .fold(1, |most, (v, _)| most.max(count[v]));
                let push = push / most as f32;
                for (v, share) in vertices.into_iter().zip(share) {
                    now[v] += push * share;
                }
            }
            for &(v, normal, start, room) in &walls {
                let sunk = -room - (now[v] - start).dot(normal);
                if sunk > 0.0 {
                    now[v] += normal * sunk;
                }
            }
        }
        Ok(())
    }

    /// Vertices in contact that are close to the collider: index, its normal, the position
    /// and the distance left to it.
    fn walls(
        &self,
        pairs: &[[u32; 2]],
        now: &[Vec3],
        collider: &impl Fn(Vec3) -> SdfSample,
    ) -> Vec<(usize, Vec3, Vec3, f32)> {
        let mut near = vec![false; now.len()];
        for &[a, b] in pairs {
            for v in self.vertices(a, b) {
                near[v] = self.inv_mass[v] > 0.0;
            }
        }
        (0..now.len())
            .filter(|&v| near[v])
            .filter_map(|v| {
                let room = collider(now[v]).dist - 0.5 * self.diameter;
                if room.is_nan() || room >= self.diameter {
                    return None;
                }
                // Invalid samples fail the step in the collision that follows.
                let normal = checked_normal(now[v], 5e-4, collider)?;
                Some((v, normal, now[v], room.max(0.0)))
            })
            .collect()
    }

    fn vertices(&self, a: u32, b: u32) -> [usize; 4] {
        let (a, b) = (self.vertex(a as usize), self.vertex(b as usize));
        [a, a + 1, b, b + 1]
    }

    /// The correction of one pair: the signed inverse mass of each vertex times its lever,
    /// and the common impulse.
    fn correct(&self, [a, b]: [u32; 2], now: &[Vec3], old: &[Vec3]) -> ([f32; 4], Vec3) {
        let v = self.vertices(a, b);
        let p = v.map(|v| now[v]);
        let (s, t) = closest(p[0], p[1], p[2], p[3]);
        let lever = [1.0 - s, s, 1.0 - t, t];
        let between = |p: [Vec3; 4]| p[0].lerp(p[1], s) - p[2].lerp(p[3], t);
        let apart = between(p);
        let distance = apart.length();
        let before = between(v.map(|v| old[v]));
        // Axes that passed each other within the substep are pushed back, not through.
        let crossed = apart.dot(before) < 0.0;
        if distance >= self.diameter && !crossed {
            return (IDLE, Vec3::ZERO);
        }
        let normal = if crossed || distance < 1e-3 * self.diameter {
            before.try_normalize().unwrap_or_else(|| {
                let across = (p[1] - p[0]).cross(p[3] - p[2]);
                across
                    .try_normalize()
                    .unwrap_or_else(|| (p[1] - p[0]).any_orthonormal_vector())
            })
        } else {
            apart / distance
        };
        let depth = self.diameter - apart.dot(normal);
        let w = v.map(|v| self.inv_mass[v]);
        let weight: f32 = (0..4).map(|i| w[i] * lever[i] * lever[i]).sum();
        if !(depth > 0.0 && weight > 0.0) {
            return (IDLE, Vec3::ZERO);
        }
        let slip = apart - before;
        let slip = slip - normal * slip.dot(normal);
        let grip = self.friction * depth;
        let length = slip.length();
        let held = slip * if length > grip { grip / length } else { 1.0 };
        let share = [0, 1, 2, 3].map(|i| w[i] * lever[i] * if i < 2 { 1.0 } else { -1.0 });
        (share, (normal * depth - held) / weight)
    }

    /// Pairs of segments whose axes are within two diameters, sorted by their indices. A
    /// grid with sorted cells finds them.
    fn near_pairs<B: ComputeBackend + ?Sized>(
        &self,
        backend: &B,
        now: &[Vec3],
    ) -> Result<Vec<[u32; 2]>, &'static str> {
        let count = self.segments();
        if count == 0 {
            return Ok(Vec::new());
        }
        let ends = |s: usize| (now[self.vertex(s)], now[self.vertex(s) + 1]);
        let (mut low, mut high, mut longest) = (Vec3::INFINITY, Vec3::NEG_INFINITY, 0.0_f32);
        for s in 0..count {
            let (a, b) = ends(s);
            if !(a.is_finite() && b.is_finite()) {
                return Err("non-finite strand update");
            }
            (low, high) = (low.min(a).min(b), high.max(a).max(b));
            longest = longest.max(a.distance(b));
        }
        // Midpoints of segments within `reach` of each other lie in neighbouring cells.
        let reach = 2.0 * self.diameter;
        let cell = longest + reach;
        if !(cell.is_finite() && ((high - low) / cell).max_element() < CELLS) {
            return Err("strands spread too far for the contact search");
        }
        let cell_of = |s: usize| {
            let (a, b) = ends(s);
            let c = ((0.5 * (a + b) - low) / cell).to_array();
            c.map(|c| c as u64 + 1)
        };
        let key = |[x, y, z]: [u64; 3]| (z << 42) | (y << 21) | x;
        let mut grid: Vec<(u64, u32)> = (0..count).map(|s| (key(cell_of(s)), s as u32)).collect();
        grid.sort_unstable();

        let mut found: Vec<Vec<[u32; 2]>> = vec![Vec::new(); count.div_ceil(CHUNK)];
        backend.try_for_each_mut(&mut found, |c, pairs| {
            for a in c * CHUNK..((c + 1) * CHUNK).min(count) {
                let first = pairs.len();
                let (p0, p1) = ends(a);
                let [x, y, z] = cell_of(a);
                for (dy, dz) in [0, 1, 2].into_iter().flat_map(|z| [(0, z), (1, z), (2, z)]) {
                    let row = [x - 1, y + dy - 1, z + dz - 1];
                    let (from, to) = (key(row), key(row) + 2);
                    let start = grid.partition_point(|&(k, _)| k < from);
                    for &(_, b) in grid[start..].iter().take_while(|&&(k, _)| k <= to) {
                        let other = b as usize;
                        if other <= a || !self.apart(a, other) {
                            continue;
                        }
                        let (q0, q1) = ends(other);
                        let bound = 0.5 * (p0.distance(p1) + q0.distance(q1)) + reach;
                        if (p0 + p1 - q0 - q1).length_squared() > 4.0 * bound * bound {
                            continue;
                        }
                        let (s, t) = closest(p0, p1, q0, q1);
                        if p0.lerp(p1, s).distance_squared(q0.lerp(q1, t)) < reach * reach {
                            pairs.push([a as u32, b]);
                        }
                    }
                }
                pairs[first..].sort_unstable();
                if pairs.len() > MAX_NEIGHBOURS * CHUNK {
                    return Err("too many strand segments within reach of each other");
                }
            }
            Ok(())
        })?;
        Ok(found.concat())
    }
}

/// Parameters of the closest points of the segments `a0 a1` and `b0 b1`.
fn closest(a0: Vec3, a1: Vec3, b0: Vec3, b1: Vec3) -> (f32, f32) {
    let (u, v, w) = (a1 - a0, b1 - b0, a0 - b0);
    let (uu, uv, vv) = (u.length_squared(), u.dot(v), v.length_squared());
    let (uw, vw) = (u.dot(w), v.dot(w));
    let unit = |x: f32| x.clamp(0.0, 1.0);
    if uu <= 0.0 {
        return (0.0, if vv > 0.0 { unit(vw / vv) } else { 0.0 });
    }
    if vv <= 0.0 {
        return (unit(-uw / uu), 0.0);
    }
    let cross = uu * vv - uv * uv;
    // Parallel segments have a range of closest pairs. Any start within it will do.
    let s = if cross > 1e-6 * uu * vv {
        unit((uv * vw - uw * vv) / cross)
    } else {
        0.0
    };
    let t = (uv * s + vw) / vv;
    if t < 0.0 {
        (unit(-uw / uu), 0.0)
    } else if t > 1.0 {
        (unit((uv - uw) / uu), 1.0)
    } else {
        (s, t)
    }
}

/// Twist of the strands of one bundle, for [Strands::step_twisted].
///
/// Each strand holds a material frame at its root and at its tip. The angle between them,
/// measured along the strand, is its twist in radians. A new twist is zero and both frames
/// are held, so bending a strand out of its plane already builds up torque. The frames turn
/// with the end segments. Pin two vertices at an end to clamp its direction as well.
///
/// The angle is followed from substep to substep and must change by less than half a turn
/// in each. The force of the torque is explicit in time, which stays stable while the
/// torque times the segment length is well below the bending rigidity.
///
/// ```
/// use symplect3d::glam::Vec3;
/// use symplect3d::rope::Twist;
/// use symplect3d::strand::{Fiber, Strands};
///
/// let wire = Strands::new(1, 11, Fiber::NYLON, |_| 0.2, |_, s| Vec3::X * s)?;
/// let mut twist = Twist::new(&wire, 0.4)?;
/// twist.turn(0, 3.0).unwrap();
/// let torsion = Fiber::NYLON.bending_rigidity / 1.4;
/// assert!((twist.torque(0) - torsion * 3.0 / 0.2).abs() < 1e-3 * twist.torque(0));
/// # Ok::<(), &'static str>(())
/// ```
#[derive(Debug, Clone)]
pub struct Twist {
    nodes: usize,
    /// Torsional rigidity divided by the length of each strand, in N·m.
    stiffness: Vec<f32>,
    ends: Vec<Ends>,
}

/// The frames at both ends of one strand.
#[derive(Debug, Clone, Copy)]
struct Ends {
    /// Tangent and director of the root and the tip.
    tangent: [Vec3; 2],
    director: [Vec3; 2],
    angle: f32,
    /// The angle modulo a full turn, as last measured. `None` after a release: the next
    /// step takes the tip frame from the shape it finds then.
    measured: Option<f32>,
    held: bool,
}

impl Twist {
    /// Takes the shape of `strands` as free of twist. `poisson` is the Poisson ratio of the
    /// material, from above -1 to 0.5. A round section has the torsional rigidity
    /// `bending_rigidity / (1 + poisson)`.
    pub fn new(strands: &Strands, poisson: f32) -> Result<Self, &'static str> {
        if !(poisson > -1.0 && poisson <= 0.5) {
            return Err("Poisson ratio must be above -1 and at most 0.5");
        }
        let torsion = strands.fiber().bending_rigidity / (1.0 + poisson);
        let nodes = strands.nodes();
        let stiffness: Vec<f32> = (0..strands.count())
            .map(|s| torsion / strands.length(s))
            .collect();
        if !stiffness.iter().all(|k| k.is_finite()) {
            return Err("torsional rigidity out of range");
        }
        let ends = (0..strands.count())
            .map(|strand| {
                let points = points(strands, strand);
                let [root, tip] = [0, nodes - 2]
                    .map(|i| (points[i + 1] - points[i]).try_normalize())
                    .map(|t| t.ok_or("strand has a degenerate end segment"));
                let (root, tip) = (root?, tip?);
                let director = root.any_orthonormal_vector();
                Ok(Ends {
                    tangent: [root, tip],
                    director: [director, carry(&points, director)],
                    angle: 0.0,
                    measured: Some(0.0),
                    held: true,
                })
            })
            .collect::<Result<_, &'static str>>()?;
        Ok(Self {
            nodes,
            stiffness,
            ends,
        })
    }

    /// Turns the tip frame against the root frame by `angle` radians, right-handed about
    /// the direction from root to tip. A released tip is held again first, without twist in
    /// the shape it has at the next step. An angle that is
    /// not finite, or that would make the total twist overflow, is an error and changes
    /// nothing. Panics outside the bundle.
    pub fn turn(&mut self, strand: usize, angle: f32) -> Result<(), &'static str> {
        let ends = &mut self.ends[strand];
        if !(ends.angle + angle).is_finite() {
            return Err("twist angle must be finite");
        }
        ends.held = true;
        let (sin, cos) = (portable::sin(angle), portable::cos(angle));
        let [_, tangent] = ends.tangent;
        let director = ends.director[1];
        ends.director[1] = director * cos + tangent.cross(director) * sin;
        ends.angle += angle;
        ends.measured = ends.measured.map(|m| wrap(f64::from(m) + f64::from(angle)));
        Ok(())
    }

    /// Lets the tip spin freely, which takes all twist and torque out of the strand.
    pub fn release(&mut self, strand: usize) {
        let ends = &mut self.ends[strand];
        ends.held = false;
        ends.angle = 0.0;
        ends.measured = None;
    }

    /// Twist from root to tip in radians.
    pub fn angle(&self, strand: usize) -> f32 {
        self.ends[strand].angle
    }

    /// Torsional moment in N·m.
    pub fn torque(&self, strand: usize) -> f32 {
        self.stiffness[strand] * self.ends[strand].angle
    }

    /// Angle of the material frame in the middle of a segment against the frame carried
    /// from the root without twist.
    pub fn segment_angle(&self, strand: usize, segment: usize) -> f32 {
        assert!(segment + 1 < self.nodes, "outside the strand");
        self.ends[strand].angle * (segment as f32 + 0.5) / (self.nodes - 1) as f32
    }

    pub(crate) fn fits(&self, strands: &Strands) -> bool {
        self.ends.len() == strands.count() && self.nodes == strands.nodes()
    }

    /// Measures the twist of one strand in its current shape and writes the force of its
    /// torque on every vertex to `force`.
    pub(crate) fn force(
        &mut self,
        strand: usize,
        points: &[Vec3],
        force: &mut [Vec3],
    ) -> Result<(), &'static str> {
        force.fill(Vec3::ZERO);
        let ends = &mut self.ends[strand];
        if !ends.held {
            return Ok(());
        }
        let last = points.len() - 2;
        for (end, i) in [0, last].into_iter().enumerate() {
            let tangent = (points[i + 1] - points[i])
                .try_normalize()
                .ok_or("twisted strand has a degenerate segment")?;
            ends.director[end] = upright(
                transport(ends.director[end], ends.tangent[end], tangent),
                tangent,
            );
            ends.tangent[end] = tangent;
        }
        let carried = carry(points, ends.director[0]);
        let across = ends.tangent[1].cross(carried);
        let last_measured = match ends.measured {
            Some(measured) => measured,
            None => {
                let (sin, cos) = (portable::sin(ends.angle), portable::cos(ends.angle));
                ends.director[1] = carried * cos + across * sin;
                wrap(f64::from(ends.angle))
            }
        };
        let measured = atan2(
            f64::from(across.dot(ends.director[1])),
            f64::from(carried.dot(ends.director[1])),
        ) as f32;
        ends.angle += wrap(f64::from(measured) - f64::from(last_measured));
        ends.measured = Some(measured);
        let torque = self.stiffness[strand] * ends.angle;
        // The carried frame turns by the solid angle that the tangent sweeps. Its gradient
        // at a bend is the curvature binormal over twice each segment length.
        for i in 1..=last {
            let (e, f) = (points[i] - points[i - 1], points[i + 1] - points[i]);
            let (a, b) = (e.length(), f.length());
            let denominator = a * b + e.dot(f);
            if denominator.is_nan() || denominator <= 1e-6 * a * b {
                return Err("twisted strand folds back on itself");
            }
            let binormal = e.cross(f) * (2.0 / denominator);
            let before = binormal * (torque / (2.0 * a));
            let after = binormal * (torque / (2.0 * b));
            force[i - 1] += before;
            force[i] += after - before;
            force[i + 1] -= after;
        }
        Ok(())
    }
}

fn points(strands: &Strands, strand: usize) -> Vec<Vec3> {
    (0..strands.nodes())
        .map(|node| strands.positions.get(strands.index(strand, node)))
        .collect()
}

/// Rotates `v` by the smallest rotation that takes the unit vector `from` to `to`.
fn transport(v: Vec3, from: Vec3, to: Vec3) -> Vec3 {
    let axis = from.cross(to);
    let cos = from.dot(to);
    if cos < -0.999 {
        return v;
    }
    v * cos + axis.cross(v) + axis * (axis.dot(v) / (1.0 + cos))
}

/// The unit vector across `tangent` next to `v`.
fn upright(v: Vec3, tangent: Vec3) -> Vec3 {
    (v - tangent * v.dot(tangent)).normalize_or(tangent.any_orthonormal_vector())
}

/// Carries a director of the first segment to the last one without twist.
fn carry(points: &[Vec3], director: Vec3) -> Vec3 {
    let mut tangent = (points[1] - points[0]).normalize_or_zero();
    let mut director = director;
    for pair in points[1..].windows(2) {
        // Keep the previous direction across a segment of no length.
        let next = (pair[1] - pair[0]).normalize_or(tangent);
        director = upright(transport(director, tangent, next), next);
        tangent = next;
    }
    director
}

/// The angle in `(-pi, pi]` that differs from `angle` by whole turns.
fn wrap(angle: f64) -> f32 {
    (angle - TAU * (angle / TAU).round()) as f32
}

/// Arc tangent of `y / x` in the right quadrant, from exactly rounded operations only.
fn atan2(y: f64, x: f64) -> f64 {
    let (ax, ay) = (x.abs(), y.abs());
    if ax == 0.0 && ay == 0.0 {
        return 0.0;
    }
    let mut t = ax.min(ay) / ax.max(ay);
    // Halve the angle three times, so that the series converges quickly.
    for _ in 0..3 {
        t /= 1.0 + (1.0 + t * t).sqrt();
    }
    let z = t * t;
    let series = (0..8).rev().fold(0.0, |sum, k| {
        let term = 1.0 / f64::from(2 * k + 1);
        term - z * sum
    });
    let mut angle = 8.0 * t * series;
    if ay > ax {
        angle = 0.5 * PI - angle;
    }
    if x < 0.0 {
        angle = PI - angle;
    }
    angle.copysign(y)
}

/// Strands laid as helices around the X axis, as in a rope before it is loaded.
///
/// Up to six strands form one ring. Seven or more have one strand in the middle and rings
/// of 6, 12, 18 and so on around it. All strands share the pitch, so strands of different
/// rings stay as far apart as their radii differ. No two axes come closer than the
/// diameter, also when sampled as straight segments of the given length or less.
///
/// The rest shape of [Strands] is straight, so a laid rope unlays unless its ends are held.
///
/// ```
/// use symplect3d::rope::Lay;
/// use symplect3d::strand::{Fiber, Strands};
///
/// let diameter = Fiber::COTTON.diameter;
/// let lay = Lay::new(7, diameter, 0.01, 0.001).unwrap();
/// let rope = Strands::new(7, 101, Fiber::COTTON, |_| 0.1, |strand, s| lay.position(strand, s))?;
/// assert!(lay.radius(1) >= diameter);
/// # Ok::<(), &'static str>(())
/// ```
#[derive(Debug, Clone)]
pub struct Lay {
    pitch: f32,
    /// Radius and starting angle of each strand.
    helices: Vec<[f32; 2]>,
}

impl Lay {
    /// Lays `count` strands of `diameter` in m that turn once per `pitch` in m along the
    /// axis. A negative pitch turns left. `segment` is the longest segment that will sample
    /// the strands, at most an eighth of the pitch. Returns `None` for more than 4096
    /// strands, for values that are not finite and positive, or if the pitch is too short
    /// for the strands to pass each other.
    pub fn new(count: usize, diameter: f32, pitch: f32, segment: f32) -> Option<Self> {
        let valid = |v: f32| v.is_finite() && v > 0.0;
        if count > 4096
            || !(valid(diameter) && valid(pitch.abs()) && valid(segment))
            || segment > 0.125 * pitch.abs()
        {
            return None;
        }
        let mut helices = Vec::with_capacity(count);
        let core = usize::from(count == 1 || count > 6);
        helices.resize(core.min(count), [0.0, 0.0]);
        let (mut inner, mut ring) = (0.0_f32, 1);
        while helices.len() < count {
            let left = count - helices.len();
            let size = if count <= 6 { left } else { left.min(6 * ring) };
            // Leave room for rounding.
            let gap = diameter * 1.001;
            let mut radius = ring_radius(size, gap, pitch.abs())?;
            if core == 1 {
                radius = radius.max(inner + gap);
            }
            // Straight segments cut inside their helix.
            let half_turn = std::f32::consts::PI * segment / pitch.abs();
            radius /= portable::cos(half_turn);
            if !radius.is_finite() {
                return None;
            }
            for i in 0..size {
                let phase = std::f32::consts::TAU * i as f32 / size as f32;
                helices.push([radius, phase]);
            }
            (inner, ring) = (radius, ring + 1);
        }
        Some(Self { pitch, helices })
    }

    /// Radius of the helix of a strand in m. Panics outside the lay.
    pub fn radius(&self, strand: usize) -> f32 {
        self.helices[strand][0]
    }

    /// Point of a strand at the distance `s` in m along it from the start. Panics outside
    /// the lay.
    pub fn position(&self, strand: usize, s: f32) -> Vec3 {
        let [radius, phase] = self.helices[strand];
        let around = std::f32::consts::TAU * radius;
        let x = s * (self.pitch.abs() / (self.pitch * self.pitch + around * around).sqrt());
        let angle = phase + std::f32::consts::TAU * x / self.pitch;
        Vec3::new(
            x,
            radius * portable::cos(angle),
            radius * portable::sin(angle),
        )
    }
}

/// Smallest radius at which `count` equally spaced helices stay `gap` apart.
fn ring_radius(count: usize, gap: f32, pitch: f32) -> Option<f32> {
    if count < 2 {
        return Some(0.0);
    }
    // Distance between a point of one helix and the point of its neighbour that is `x`
    // further along the axis.
    let distance = |radius: f32, x: f32| {
        let turn = std::f32::consts::TAU * (1.0 / count as f32 + x / pitch);
        let radius = f64::from(radius);
        let across = 2.0 * radius * radius * (1.0 - f64::from(portable::cos(turn)));
        (across + f64::from(x) * f64::from(x)).sqrt()
    };
    let closest = |radius: f32| {
        // Only offsets below the gap can bring the helices within it.
        (-512..=512)
            .map(|i| distance(radius, gap * i as f32 / 512.0))
            .fold(f64::from(gap), f64::min)
    };
    let clear = |radius: f32| closest(radius) >= f64::from(gap) * (1.0 - 1e-6);
    let (mut low, mut high) = (0.0_f32, gap);
    for _ in 0..24 {
        if clear(high) {
            break;
        }
        high *= 2.0;
    }
    if !clear(high) {
        return None;
    }
    for _ in 0..30 {
        let middle = 0.5 * (low + high);
        if clear(middle) {
            high = middle;
        } else {
            low = middle;
        }
    }
    Some(high)
}

/// The exact gradient of the twist angle, checked in the tests against finite differences.
#[cfg(test)]
fn holonomy(points: &[DVec3], director: DVec3) -> DVec3 {
    let turn = |v: DVec3, a: DVec3, b: DVec3| {
        let (axis, cos) = (a.cross(b), a.dot(b));
        v * cos + axis.cross(v) + axis * (axis.dot(v) / (1.0 + cos))
    };
    let mut director = director;
    for triple in points.windows(3) {
        let a = (triple[1] - triple[0]).normalize();
        let b = (triple[2] - triple[1]).normalize();
        director = turn(director, a, b);
    }
    director
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::strand::Fiber;

    #[test]
    fn arc_tangent_matches_the_math_library() {
        for i in 0..2000 {
            let angle = f64::from(i) * 0.003_141_6 - PI;
            let (y, x) = angle.sin_cos();
            assert!((atan2(y, x) - y.atan2(x)).abs() < 1e-14, "{angle}");
        }
        assert_eq!(atan2(0.0, 0.0), 0.0);
    }

    #[test]
    fn the_twist_force_is_the_gradient_of_the_twist_energy() {
        // A crooked open curve with fixed end tangents and directors.
        let points: Vec<Vec3> = (0..9)
            .map(|i| {
                let x = i as f32 * 0.02;
                Vec3::new(x, 0.02 * (30.0 * x).sin(), 0.015 * (50.0 * x).cos())
            })
            .collect();
        let place = |_, s: f32| points[(s / 0.02).round() as usize];
        let mut twist = Twist::new(
            &Strands::new(1, 9, Fiber::NYLON, |_| 0.16, place).unwrap(),
            0.0,
        )
        .unwrap();
        twist.turn(0, 2.0).unwrap();
        let mut force = vec![Vec3::ZERO; 9];
        twist.clone().force(0, &points, &mut force).unwrap();
        let exact: Vec<DVec3> = points.iter().map(|p| p.as_dvec3()).collect();
        let tip = (exact[8] - exact[7]).normalize();
        let start = DVec3::from(twist.ends[0].director[0]);
        let reference = holonomy(&exact, start);
        // Interior vertices only, so that the end tangents stay put.
        for i in 2..7 {
            for c in 0..3 {
                let carried = |h: f64| {
                    let mut moved = exact.clone();
                    moved[i][c] += h;
                    holonomy(&moved, start)
                };
                let (a, b) = (carried(-1e-6), carried(1e-6));
                // The twist angle falls as the carried frame turns towards the tip frame.
                let turned = tip.dot(a.cross(b)) / reference.length_squared() / 2e-6;
                let expected = f64::from(twist.torque(0)) * turned;
                let actual = f64::from(force[i][c]);
                assert!(
                    (actual - expected).abs() < 1e-3 * f64::from(force[i].length()),
                    "vertex {i} axis {c}: {actual} instead of {expected}"
                );
            }
        }
    }
}
