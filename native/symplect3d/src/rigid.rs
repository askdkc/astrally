//! Rigid bodies that roll, bounce and collide on a height field, and the contacts they make.
//! Units are metres, kilograms and seconds, with gravity along any direction.
//!
//! A [RigidShape] takes mass properties from a closed triangle mesh and collides as the
//! convex hull of its vertices. A [RigidWorld] owns the [RigidBody] list and advances it by
//! one step of the caller's choice, about 1/960 s for falling rocks. Each step reports a
//! [ContactEvent] for every point that pushed, so that dust, tracks and sound can follow.
//!
//! # Contacts
//! - Against the ground, only hull vertices are tested, so a sharp crest can enter a face.
//! - Between bodies, the separating axis test covers face normals and edge pairs, and one
//!   face is clipped against the other.
//! - Detection is discrete. A body that moves farther than its size in one step can pass
//!   through another or through a thin ridge.
//! - Every pair of bodies is tried and most are rejected by their bounding spheres. The cost
//!   grows with the square of the body count, which suits tens to a few hundred bodies.
//!
//! # Solver
//! Contacts are solved one after another, 16 times, with restitution, a Coulomb friction cone
//! and rolling resistance. The restitution of two materials is the larger one, the friction
//! is their geometric mean and the rolling resistance the larger one. Contacts slower than
//! [BOUNCE_SPEED] do not bounce. Overlap beyond 0.5 mm is removed by shifting bodies apart,
//! a fifth per step and at most 1 m/s, which adds no velocity.
//!
//! **Rolling resistance** is a couple against the relative spin of at most `rolling * N`,
//! where `N` is the normal load in newtons and `rolling` is a length in metres, the lever arm
//! of the load. For gravel a tenth of the radius of the rock is a reasonable start.
//!
//! **Rest.** No body is put to sleep. A resting body is held by its contacts in every step,
//! so its events keep coming and add up to its weight.
//!
//! # Energy
//! The impulses of a step never raise the kinetic energy: if restitution or friction would,
//! the connected bodies are solved again without restitution and then without friction.
//! Without gravity, a step raises the total kinetic energy by less than one part in 10^5 while
//! no body turns by more than 0.05 rad in it. The remainder comes from the free rotation.
//! With gravity, shifting overlapping bodies apart can add potential energy, at most
//! `mass * g * 1 m/s * dt` per body and step.
//!
//! # Limits
//! Stacks are not a goal: tall piles sag and creep. The shift that removes overlap moves
//! bodies without changing their velocities, which alters the angular momentum of a pair
//! slightly. Non-convex bodies collide as their hulls.
//!
//! The solver runs on one thread in a fixed order and takes sines from [math::portable], so
//! its bits depend on neither the thread count nor the platform. The `ground` function must
//! do the same.
//!
//! [math::portable]: crate::math::portable

use std::f64::consts::{PI, TAU};
use std::io::{self, Error, ErrorKind};

use glam::{DMat3, DQuat, DVec3, Mat3, Quat, Vec2, Vec3};

use crate::audio::Blow;
use crate::math::{portable::powf, sin_cos};

/// Approach speed in m/s below which a contact does not bounce.
pub const BOUNCE_SPEED: f32 = 0.5;

/// Hull vertices that a [RigidShape] keeps at most. The cost of a close pair grows with the
/// product of their edge counts.
const MAX_HULL: usize = 64;
const MAX_MESH: usize = 1 << 20;
/// Largest coordinate of a mesh, in m.
const MAX_SIZE: f32 = 1e4;
const ITERATIONS: usize = 16;
/// Overlap in m that stays, so that resting contacts persist.
const SLOP: f64 = 5e-4;
/// Share of the remaining overlap removed per step, and the fastest shift in m/s.
const SHIFT: f64 = 0.2;
const SHIFT_SPEED: f64 = 1.0;

/// Mass properties of a closed mesh and the convex hull that collides.
#[derive(Debug, Clone)]
pub struct RigidShape {
    /// Relative to the centre of mass, as are the faces.
    vertices: Vec<DVec3>,
    faces: Vec<Face>,
    edges: Vec<Edge>,
    centre: DVec3,
    volume: f64,
    /// Inertia tensor for density 1.
    inertia: DMat3,
    radius: f64,
    tolerance: f64,
}

#[derive(Debug, Clone)]
struct Face {
    normal: DVec3,
    offset: f64,
    /// Corners, counterclockwise seen from outside.
    corners: Vec<u32>,
}

#[derive(Debug, Clone, Copy)]
struct Edge {
    ends: [usize; 2],
    faces: [usize; 2],
}

fn invalid(message: &'static str) -> Error {
    Error::new(ErrorKind::InvalidInput, message)
}

impl RigidShape {
    /// Centre of mass, volume and inertia from a closed triangle mesh, whose triangles turn
    /// counterclockwise seen from outside. Every edge must join exactly two triangles that
    /// run along it in opposite directions, by vertex index: duplicate vertices along a seam
    /// count as a hole. Errors also cover non-finite or huge coordinates, indices out of range
    /// and a volume that is zero or negative.
    ///
    /// The mass properties are those of the mesh, convex or not. Contacts use its convex
    /// hull. A hull of more than 64 vertices keeps the ones that stick out the most, and
    /// [Self::tolerance] tells how far the rest can reach beyond it.
    pub fn from_mesh(positions: &[Vec3], triangles: &[[u32; 3]]) -> io::Result<Self> {
        if positions.len() > MAX_MESH || triangles.len() > MAX_MESH || triangles.len() < 4 {
            return Err(invalid("mesh needs 4 to 2^20 triangles and vertices"));
        }
        // max_element drops a NaN, so finiteness is its own test.
        if !positions
            .iter()
            .all(|p| p.is_finite() && p.abs().max_element() <= MAX_SIZE)
        {
            return Err(invalid("mesh coordinates must be finite, within 10 km"));
        }
        let mut edges = Vec::with_capacity(3 * triangles.len());
        for t in triangles {
            if t.iter().any(|&i| i as usize >= positions.len())
                || t[0] == t[1]
                || t[1] == t[2]
                || t[2] == t[0]
            {
                return Err(invalid(
                    "triangle needs three distinct vertices of the mesh",
                ));
            }
            edges.extend([(t[0], t[1]), (t[1], t[2]), (t[2], t[0])]);
        }
        edges.sort_unstable();
        if edges.windows(2).any(|w| w[0] == w[1]) {
            return Err(invalid("triangles of the mesh disagree on the outside"));
        }
        if edges
            .iter()
            .any(|&(a, b)| edges.binary_search(&(b, a)).is_err())
        {
            return Err(invalid("mesh is not closed"));
        }

        let used: Vec<DVec3> = triangles
            .iter()
            .flatten()
            .map(|&i| positions[i as usize].as_dvec3())
            .collect();
        let (low, high) = used.iter().fold(
            (DVec3::splat(f64::INFINITY), DVec3::splat(f64::NEG_INFINITY)),
            |(l, h), &p| (l.min(p), h.max(p)),
        );
        let origin = 0.5 * (low + high);
        let size = (high - low).max_element();

        // Sums over the tetrahedra between the origin and each triangle.
        let (mut six, mut first, mut second) = (0.0, DVec3::ZERO, DMat3::ZERO);
        for t in used.chunks_exact(3) {
            let [a, b, c] = [t[0] - origin, t[1] - origin, t[2] - origin];
            let det = a.dot(b.cross(c));
            let sum = a + b + c;
            six += det;
            first += det * sum;
            second += (outer(a) + outer(b) + outer(c) + outer(sum)) * det;
        }
        let volume = six / 6.0;
        if volume <= 1e-9 * size * size * size {
            return Err(invalid(
                "mesh needs a positive volume, with outward triangles",
            ));
        }
        let middle = first / (24.0 * volume);
        let covariance = second * (1.0 / 120.0) - outer(middle) * volume;
        let trace = covariance.x_axis.x + covariance.y_axis.y + covariance.z_axis.z;
        let inertia = DMat3::from_diagonal(DVec3::splat(trace)) - covariance;
        let centre = origin + middle;
        // A positive definite tensor has positive leading minors.
        let minor = inertia.x_axis.x * inertia.y_axis.y - inertia.x_axis.y * inertia.y_axis.x;
        if inertia.x_axis.x <= 0.0 || minor <= 0.0 || inertia.determinant() <= 0.0 {
            return Err(invalid("mesh has no positive inertia"));
        }

        let points: Vec<DVec3> = used.iter().map(|&p| p - centre).collect();
        let (vertices, faces, edges) = hull(&points, size)?;
        let radius = vertices.iter().fold(0.0_f64, |r, v| r.max(v.length()));
        let tolerance = points.iter().fold(0.0_f64, |most, &p| {
            let out = faces
                .iter()
                .fold(0.0_f64, |d, f| d.max(f.normal.dot(p) - f.offset));
            most.max(out)
        });
        Ok(Self {
            vertices,
            faces,
            edges,
            centre,
            volume,
            inertia,
            radius,
            tolerance,
        })
    }

    /// Volume of the mesh in m³.
    pub fn volume(&self) -> f32 {
        self.volume as f32
    }

    /// Centre of mass in the coordinates of the mesh. The body frame has it as its origin.
    pub fn centre_of_mass(&self) -> Vec3 {
        self.centre.as_vec3()
    }

    /// Inertia tensor about the centre of mass for a density of 1 kg/m³, in kg·m².
    pub fn inertia(&self) -> Mat3 {
        self.inertia.as_mat3()
    }

    /// Largest distance of a hull vertex from the centre of mass.
    pub fn radius(&self) -> f32 {
        self.radius as f32
    }

    /// Largest distance by which a mesh vertex lies outside the contact hull, in m.
    pub fn tolerance(&self) -> f32 {
        self.tolerance as f32
    }

    /// Vertices of the contact hull in the body frame.
    pub fn vertices(&self) -> impl ExactSizeIterator<Item = Vec3> + '_ {
        self.vertices.iter().map(|v| v.as_vec3())
    }

    /// Outward normals and offsets of the hull in the body frame: the inside has
    /// `normal.dot(p) <= offset` for all of them.
    pub fn planes(&self) -> impl ExactSizeIterator<Item = (Vec3, f32)> + '_ {
        self.faces
            .iter()
            .map(|f| (f.normal.as_vec3(), f.offset as f32))
    }
}

fn outer(v: DVec3) -> DMat3 {
    DMat3::from_cols(v * v.x, v * v.y, v * v.z)
}

type Hull = (Vec<DVec3>, Vec<Face>, Vec<Edge>);

/// Quickhull that always adds the point farthest outside, up to [MAX_HULL] vertices.
/// Which faces see a point is decided on an integer grid, without rounding: the triangles
/// stay a closed convex surface and no point is added twice.
fn hull(points: &[DVec3], size: f64) -> io::Result<Hull> {
    let flat = || invalid("mesh is too flat for a convex hull");
    let near = 1e-6 * size;
    let farthest = |distance: &dyn Fn(DVec3) -> f64| {
        points.iter().fold((0.0, DVec3::ZERO), |best, &p| {
            let d = distance(p);
            if d > best.0 {
                (d, p)
            } else {
                best
            }
        })
    };
    let a = points
        .iter()
        .fold(points[0], |a, &p| if p.x < a.x { p } else { a });
    let (ab, b) = farthest(&|p| (p - a).length());
    let line = (b - a).normalize_or_zero();
    let (off, c) = farthest(&|p| (p - a).cross(line).length());
    let normal = (b - a).cross(c - a).normalize_or_zero();
    let (height, d) = farthest(&|p| (p - a).dot(normal).abs());
    if ab <= near || off <= near || height <= near {
        return Err(flat());
    }
    let mut corners = vec![a, b, c, d];
    let side = (d - a).dot(normal);
    let start = if side < 0.0 {
        [[0, 1, 2], [0, 3, 1], [1, 3, 2], [2, 3, 0]]
    } else {
        [[0, 2, 1], [0, 1, 3], [1, 2, 3], [2, 0, 3]]
    };
    let plane = |corners: &[DVec3], t: [usize; 3]| {
        let n = (corners[t[1]] - corners[t[0]])
            .cross(corners[t[2]] - corners[t[0]])
            .normalize_or_zero();
        (t, n, n.dot(corners[t[0]]))
    };
    let mut triangles: Vec<_> = start.iter().map(|&t| plane(&corners, t)).collect();
    // Grid of 2^-30 of the size, far finer than `near`; the products below fit in i128.
    let snap = |p: DVec3| {
        (p / size * f64::from(1 << 30))
            .round()
            .to_array()
            .map(|x| x as i128)
    };
    let mut exact: Vec<[i128; 3]> = corners.iter().map(|&p| snap(p)).collect();

    // Every pass takes another point, so the number of points bounds the loop.
    let mut taken = vec![false; points.len()];
    for _ in 0..points.len() {
        let mut used: Vec<usize> = triangles.iter().flat_map(|t| t.0).collect();
        used.sort_unstable();
        used.dedup();
        if used.len() >= MAX_HULL {
            break;
        }
        let mut best = (near, usize::MAX);
        for (at, &p) in points.iter().enumerate().filter(|&(at, _)| !taken[at]) {
            for t in &triangles {
                let d = t.1.dot(p) - t.2;
                if d > best.0 {
                    best = (d, at);
                }
            }
        }
        let at = best.1;
        if at == usize::MAX {
            break;
        }
        taken[at] = true;
        let q = snap(points[at]);
        let seen: Vec<bool> = triangles
            .iter()
            .map(|t| sees(t.0.map(|v| exact[v]), q))
            .collect();
        let new = corners.len();
        corners.push(points[at]);
        exact.push(q);
        let mut added = Vec::new();
        for (i, t) in triangles.iter().enumerate().filter(|(i, _)| seen[*i]) {
            for k in 0..3 {
                let (u, v) = (t.0[k], t.0[(k + 1) % 3]);
                let inner = triangles
                    .iter()
                    .enumerate()
                    .any(|(j, o)| j != i && seen[j] && has_edge(o.0, v, u));
                if !inner {
                    added.push(plane(&corners, [u, v, new]));
                }
            }
        }
        let mut i = 0;
        triangles.retain(|_| {
            i += 1;
            !seen[i - 1]
        });
        triangles.extend(added);
    }

    // Join triangles into flat polygons, the largest first since its plane is the most
    // reliable. A triangle joins only where the polygon stays a disk with one outline.
    let area = |t: [usize; 3]| {
        (corners[t[1]] - corners[t[0]])
            .cross(corners[t[2]] - corners[t[0]])
            .length_squared()
    };
    let mut order: Vec<usize> = (0..triangles.len()).collect();
    order.sort_by(|&i, &j| area(triangles[j].0).total_cmp(&area(triangles[i].0)));
    let mut group = vec![usize::MAX; triangles.len()];
    let mut seeds = Vec::new();
    for &seed in &order {
        if group[seed] != usize::MAX {
            continue;
        }
        let g = seeds.len();
        seeds.push(seed);
        group[seed] = g;
        let (_, normal, offset) = triangles[seed];
        let mut grew = true;
        while grew {
            grew = false;
            for (j, &(t, n, _)) in triangles.iter().enumerate() {
                if group[j] != usize::MAX
                    || n.dot(normal) < 0.0
                    || t.iter()
                        .any(|&v| (normal.dot(corners[v]) - offset).abs() > near)
                {
                    continue;
                }
                let joined = |k: usize| {
                    triangles
                        .iter()
                        .enumerate()
                        .any(|(i, o)| group[i] == g && has_edge(o.0, t[(k + 1) % 3], t[k]))
                };
                let shared = [joined(0), joined(1), joined(2)];
                let fits = match shared.iter().filter(|&&s| s).count() {
                    1 => {
                        let across = t[(shared.iter().position(|&s| s).unwrap_or(0) + 2) % 3];
                        !triangles
                            .iter()
                            .enumerate()
                            .any(|(i, o)| group[i] == g && o.0.contains(&across))
                    }
                    count => count == 2,
                };
                if fits {
                    group[j] = g;
                    grew = true;
                }
            }
        }
    }
    // Number the polygons in the order of their first triangles.
    let mut firsts: Vec<usize> = (0..seeds.len()).collect();
    firsts.sort_by_key(|&g| group.iter().position(|&x| x == g));

    // Outline of each polygon.
    let mut rings: Vec<Vec<usize>> = Vec::with_capacity(seeds.len());
    for &g in &firsts {
        // Directed edges of the group that border another group.
        let mut border = Vec::new();
        for (i, t) in triangles.iter().enumerate().filter(|(i, _)| group[*i] == g) {
            for k in 0..3 {
                let (u, v) = (t.0[k], t.0[(k + 1) % 3]);
                let Some(j) = triangles.iter().position(|o| has_edge(o.0, v, u)) else {
                    return Err(flat());
                };
                if group[j] != group[i] {
                    border.push((u, v));
                }
            }
        }
        let Some(&(first, mut next)) = border.first() else {
            return Err(flat());
        };
        let mut ring = vec![first];
        while next != first && ring.len() <= border.len() {
            ring.push(next);
            next = border.iter().find(|e| e.0 == next).ok_or_else(flat)?.1;
        }
        rings.push(ring);
    }

    let mut used: Vec<usize> = triangles.iter().flat_map(|t| t.0).collect();
    used.sort_unstable();
    used.dedup();
    // A vertex between only two polygons, on the straight line between its neighbours,
    // is a point of one edge and not a corner.
    for &w in &used {
        let around: Vec<usize> = (0..rings.len())
            .filter(|&f| rings[f].contains(&w))
            .collect();
        if around.len() != 2 || around.iter().any(|&f| rings[f].len() <= 3) {
            continue;
        }
        let ring = &rings[around[0]];
        let i = ring.iter().position(|&v| v == w).unwrap_or(0);
        let (u, v) = (
            ring[(i + ring.len() - 1) % ring.len()],
            ring[(i + 1) % ring.len()],
        );
        let line = (corners[v] - corners[u]).normalize_or_zero();
        let joined = rings.iter().any(|r| {
            (0..r.len()).any(|k| {
                let e = (r[k], r[(k + 1) % r.len()]);
                e == (u, v) || e == (v, u)
            })
        });
        if !joined && (corners[w] - corners[u]).cross(line).length() <= near {
            for &f in &around {
                rings[f].retain(|&x| x != w);
            }
        }
    }

    let mut kept: Vec<usize> = rings.iter().flatten().copied().collect();
    kept.sort_unstable();
    kept.dedup();
    let id = |v: usize| kept.binary_search(&v).unwrap_or(0);
    let mut faces = Vec::with_capacity(rings.len());
    let mut edges = Vec::new();
    for (f, ring) in rings.iter().enumerate() {
        for k in 0..ring.len() {
            let (u, v) = (ring[k], ring[(k + 1) % ring.len()]);
            let other = rings
                .iter()
                .position(|r| (0..r.len()).any(|k| r[k] == v && r[(k + 1) % r.len()] == u))
                .ok_or_else(flat)?;
            if f < other {
                edges.push(Edge {
                    ends: [id(u), id(v)],
                    faces: [f, other],
                });
            }
        }
        let normal = triangles[seeds[firsts[f]]].1;
        // The farthest corner bounds the face, so that no vertex lies outside it.
        let offset = used
            .iter()
            .fold(f64::NEG_INFINITY, |m, &v| m.max(normal.dot(corners[v])));
        faces.push(Face {
            normal,
            offset,
            corners: ring.iter().map(|&v| id(v) as u32).collect(),
        });
    }
    let vertices: Vec<DVec3> = kept.iter().map(|&v| corners[v]).collect();
    // Euler's formula of a closed surface without holes.
    debug_assert_eq!(vertices.len() + faces.len(), edges.len() + 2);
    Ok((vertices, faces, edges))
}

/// Whether `p` lies strictly on the outer side of the triangle.
fn sees(t: [[i128; 3]; 3], p: [i128; 3]) -> bool {
    let [a, b, c] = [t[1], t[2], p].map(|v| [v[0] - t[0][0], v[1] - t[0][1], v[2] - t[0][2]]);
    c[0] * (a[1] * b[2] - a[2] * b[1])
        + c[1] * (a[2] * b[0] - a[0] * b[2])
        + c[2] * (a[0] * b[1] - a[1] * b[0])
        > 0
}

fn has_edge(t: [usize; 3], u: usize, v: usize) -> bool {
    (0..3).any(|k| t[k] == u && t[(k + 1) % 3] == v)
}

/// Surface of a body or of the ground.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct ContactMaterial {
    /// Share of the approach speed that returns, from 0 to 1.
    pub restitution: f32,
    /// Coulomb friction coefficient, 0 or more.
    pub friction: f32,
    /// Lever arm of the rolling resistance in m, 0 or more.
    pub rolling: f32,
}

impl Default for ContactMaterial {
    fn default() -> Self {
        Self {
            restitution: 0.2,
            friction: 0.5,
            rolling: 0.0,
        }
    }
}

impl ContactMaterial {
    fn validate(&self) -> Result<(), &'static str> {
        if (0.0..=1.0).contains(&self.restitution)
            && self.friction >= 0.0
            && self.friction.is_finite()
            && self.rolling >= 0.0
            && self.rolling.is_finite()
        {
            Ok(())
        } else {
            Err("contact material needs restitution from 0 to 1 and finite, nonnegative friction and rolling")
        }
    }

    fn with(&self, other: &Self) -> (f64, f64, f64) {
        (
            f64::from(self.restitution.max(other.restitution)),
            (f64::from(self.friction) * f64::from(other.friction)).sqrt(),
            f64::from(self.rolling.max(other.rolling)),
        )
    }
}

/// One moving body. Its position is that of the centre of mass.
#[derive(Debug, Clone)]
pub struct RigidBody {
    shape: RigidShape,
    material: ContactMaterial,
    mass: f64,
    inverse: DMat3,
    state: State,
}

#[derive(Debug, Clone, Copy)]
struct State {
    position: DVec3,
    orientation: DQuat,
    velocity: DVec3,
    /// Angular momentum about the centre of mass, in world coordinates.
    momentum: DVec3,
}

/// Inverse inertia in world coordinates.
fn turned(inverse: DMat3, q: DQuat) -> DMat3 {
    let r = DMat3::from_quat(q);
    r * inverse * r.transpose()
}

fn normalized(q: DQuat) -> DQuat {
    let n = (q.x * q.x + q.y * q.y + q.z * q.z + q.w * q.w).sqrt();
    DQuat::from_xyzw(q.x / n, q.y / n, q.z / n, q.w / n)
}

/// [sin_cos] of any finite angle. Angles up to 2, where its series holds, keep their bits.
fn sin_cos_any(x: f64) -> (f64, f64) {
    if x.abs() <= 2.0 {
        return sin_cos(x);
    }
    // `%` is exact, so it gives the same bits on every platform.
    let mut rest = x % TAU;
    if rest.abs() > PI {
        rest -= TAU.copysign(rest);
    }
    // Half of the rest is at most π/2.
    let (sin, cos) = sin_cos(0.5 * rest);
    (2.0 * sin * cos, (cos - sin) * (cos + sin))
}

/// `q` turned by the angular velocity `w` during `dt`.
fn spun(q: DQuat, w: DVec3, dt: f64) -> DQuat {
    let angle = w.length() * dt;
    if angle <= 0.0 {
        return q;
    }
    let (sin, cos) = sin_cos_any(0.5 * angle);
    let axis = w.normalize_or_zero() * sin;
    normalized(DQuat::from_xyzw(axis.x, axis.y, axis.z, cos) * q)
}

impl RigidBody {
    /// A body at rest with its centre of mass at `position` and the mesh axes along the
    /// world axes. `density` is in kg/m³.
    pub fn new(shape: &RigidShape, density: f32, position: Vec3) -> Result<Self, &'static str> {
        let sound = density > 0.0 && density <= 1e6;
        if !sound || !position.is_finite() {
            return Err("body needs a density up to 10^6 and a finite position");
        }
        let density = f64::from(density);
        Ok(Self {
            shape: shape.clone(),
            material: ContactMaterial::default(),
            mass: density * shape.volume,
            inverse: (shape.inertia * density).inverse(),
            state: State {
                position: position.as_dvec3(),
                orientation: DQuat::IDENTITY,
                velocity: DVec3::ZERO,
                momentum: DVec3::ZERO,
            },
        })
    }

    /// Turns the body. Call it before [Self::with_velocity], which reads the attitude.
    pub fn with_orientation(mut self, orientation: Quat) -> Result<Self, &'static str> {
        let q = orientation.as_dquat();
        let length = q.x * q.x + q.y * q.y + q.z * q.z + q.w * q.w;
        if !(length > 1e-12 && length.is_finite()) {
            return Err("orientation must be a finite, nonzero quaternion");
        }
        self.state.orientation = normalized(q);
        Ok(self)
    }

    /// Velocity of the centre of mass in m/s and angular velocity in rad/s.
    pub fn with_velocity(mut self, linear: Vec3, angular: Vec3) -> Result<Self, &'static str> {
        if !linear.is_finite() || !angular.is_finite() {
            return Err("velocities must be finite");
        }
        self.state.velocity = linear.as_dvec3();
        let inertia = turned(self.inverse.inverse(), self.state.orientation);
        self.state.momentum = inertia * angular.as_dvec3();
        Ok(self)
    }

    pub fn with_material(mut self, material: ContactMaterial) -> Result<Self, &'static str> {
        material.validate()?;
        self.material = material;
        Ok(self)
    }

    pub fn shape(&self) -> &RigidShape {
        &self.shape
    }

    pub fn material(&self) -> ContactMaterial {
        self.material
    }

    pub fn mass(&self) -> f32 {
        self.mass as f32
    }

    pub fn position(&self) -> Vec3 {
        self.state.position.as_vec3()
    }

    /// Rotation from the body frame to the world.
    pub fn orientation(&self) -> Quat {
        self.state.orientation.as_quat()
    }

    pub fn velocity(&self) -> Vec3 {
        self.state.velocity.as_vec3()
    }

    /// Angular velocity in rad/s.
    pub fn angular_velocity(&self) -> Vec3 {
        let inverse = turned(self.inverse, self.state.orientation);
        (inverse * self.state.momentum).as_vec3()
    }

    /// Angular momentum about the centre of mass, in kg·m²/s.
    pub fn angular_momentum(&self) -> Vec3 {
        self.state.momentum.as_vec3()
    }

    /// Kinetic energy of translation and rotation in J.
    pub fn kinetic_energy(&self) -> f64 {
        let spin = turned(self.inverse, self.state.orientation) * self.state.momentum;
        0.5 * (self.mass * self.state.velocity.length_squared() + self.state.momentum.dot(spin))
    }
}

/// One point that pushed during a step.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct ContactEvent {
    /// Indices of the bodies. `None` is the ground.
    pub bodies: (u32, Option<u32>),
    pub position: Vec3,
    /// Unit normal toward the first body.
    pub normal: Vec3,
    /// Velocity of the first body's surface relative to the second, before the contacts of
    /// this step acted, in m/s.
    pub slip: Vec3,
    /// Impulse along the normal in N·s.
    pub impulse: f32,
    /// Friction impulse on the first body in N·s.
    pub friction_impulse: Vec3,
}

impl ContactEvent {
    /// The push of an impact for [audio::ring](crate::audio::ring), with the length of a
    /// Hertz contact of stiffness `stiffness` in N/m^1.5 (about 1e9 for rock). `time` is in s.
    /// `None` for contacts slower than [BOUNCE_SPEED], such as resting and rolling ones,
    /// and for a stiffness that is not finite and positive.
    pub fn blow(&self, time: f64, stiffness: f32) -> Option<Blow> {
        let speed = -self.slip.dot(self.normal);
        if !(speed > BOUNCE_SPEED && stiffness > 0.0 && stiffness.is_finite()) {
            return None;
        }
        // The mass that would give this impulse at this speed, and the depth at which the
        // contact has stored its energy.
        let mass = self.impulse / speed;
        let depth = powf(1.25 * mass * speed * speed / stiffness, 0.4);
        Some(Blow {
            time,
            impulse: self.impulse,
            duration: (2.943_275 * depth / speed).min(1.0),
        })
    }
}

/// Bodies on a ground, stepped together.
///
/// ```
/// use symplect3d::glam::{Vec2, Vec3};
/// use symplect3d::rigid::{RigidBody, RigidShape, RigidWorld};
///
/// // A tetrahedron of 1 m edges along the axes, dropped on flat ground.
/// let corners = [Vec3::ZERO, Vec3::X, Vec3::Y, Vec3::Z];
/// let triangles = [[0, 2, 1], [0, 1, 3], [0, 3, 2], [1, 2, 3]];
/// let shape = RigidShape::from_mesh(&corners, &triangles)?;
/// let mut world = RigidWorld::default();
/// world.add(RigidBody::new(&shape, 2600.0, Vec3::Y)?)?;
/// let flat = |_: Vec2| (0.0, Vec3::Y);
/// let mut events = Vec::new();
/// for _ in 0..960 {
///     world.step(&flat, 1.0 / 960.0, &mut events)?;
/// }
/// assert!(!events.is_empty() && world.bodies()[0].position().y < 0.5);
/// # Ok::<(), Box<dyn std::error::Error>>(())
/// ```
#[derive(Debug, Clone)]
pub struct RigidWorld {
    /// Acceleration in m/s².
    pub gravity: Vec3,
    pub ground: ContactMaterial,
    bodies: Vec<RigidBody>,
}

impl Default for RigidWorld {
    fn default() -> Self {
        Self {
            gravity: Vec3::new(0.0, -9.81, 0.0),
            ground: ContactMaterial::default(),
            bodies: Vec::new(),
        }
    }
}

/// Contacts between one body and another or the ground.
struct Manifold {
    a: usize,
    b: Option<usize>,
    points: Vec<Point>,
    restitution: f64,
    friction: f64,
    rolling: f64,
    /// Accumulated couple of the rolling resistance on `a`.
    couple: DVec3,
}

#[derive(Clone, Copy)]
struct Point {
    x: DVec3,
    normal: DVec3,
    depth: f64,
    slip: DVec3,
    push: f64,
    drag: DVec3,
}

impl Point {
    fn new(x: DVec3, normal: DVec3, depth: f64) -> Self {
        Self {
            x,
            normal,
            depth,
            slip: DVec3::ZERO,
            push: 0.0,
            drag: DVec3::ZERO,
        }
    }
}

/// A body during a step.
#[derive(Clone, Copy)]
struct Moving {
    state: State,
    mass: f64,
    inverse: DMat3,
    spin: DVec3,
}

impl Moving {
    fn kick(&mut self, at: DVec3, impulse: DVec3) {
        self.state.velocity += impulse / self.mass;
        self.state.momentum += (at - self.state.position).cross(impulse);
        self.spin = self.inverse * self.state.momentum;
    }

    fn velocity_at(&self, x: DVec3) -> DVec3 {
        self.state.velocity + self.spin.cross(x - self.state.position)
    }

    /// `u · K v`, where `K` maps an impulse at `x` to the change of velocity there.
    fn mobility(&self, x: DVec3, u: DVec3, v: DVec3) -> f64 {
        let r = x - self.state.position;
        u.dot(v) / self.mass + r.cross(u).dot(self.inverse * r.cross(v))
    }

    fn energy(&self) -> f64 {
        0.5 * (self.mass * self.state.velocity.length_squared()
            + self.state.momentum.dot(self.spin))
    }
}

fn relative(moving: &[Moving], a: usize, b: Option<usize>, x: DVec3) -> DVec3 {
    let v = moving[a].velocity_at(x);
    b.map_or(v, |b| v - moving[b].velocity_at(x))
}

fn mobility(moving: &[Moving], a: usize, b: Option<usize>, x: DVec3, u: DVec3, v: DVec3) -> f64 {
    moving[a].mobility(x, u, v) + b.map_or(0.0, |b| moving[b].mobility(x, u, v))
}

fn apply(moving: &mut [Moving], a: usize, b: Option<usize>, x: DVec3, impulse: DVec3) {
    moving[a].kick(x, impulse);
    if let Some(b) = b {
        moving[b].kick(x, -impulse);
    }
}

/// Sequential impulses on the manifolds of one island. Each update is a projected descent on
/// the kinetic energy when `bounce` is false.
fn solve(moving: &mut [Moving], island: &mut [&mut Manifold], bounce: bool, friction: bool) {
    let mut aims = Vec::new();
    for m in island.iter_mut() {
        m.couple = DVec3::ZERO;
        for p in &mut m.points {
            (p.push, p.drag) = (0.0, DVec3::ZERO);
            let speed = p.slip.dot(p.normal);
            aims.push(if bounce && speed < -f64::from(BOUNCE_SPEED) {
                -m.restitution * speed
            } else {
                0.0
            });
        }
    }
    for _ in 0..ITERATIONS {
        let mut k = 0;
        for m in island.iter_mut() {
            let (a, b) = (m.a, m.b);
            let mu = if friction { m.friction } else { 0.0 };
            for p in &mut m.points {
                let (x, n) = (p.x, p.normal);
                let speed = relative(moving, a, b, x).dot(n);
                let along = mobility(moving, a, b, x, n, n);
                let push = (p.push + (aims[k] - speed) / along).max(0.0);
                k += 1;
                apply(moving, a, b, x, n * (push - p.push));
                p.push = push;
                if mu == 0.0 {
                    continue;
                }
                let t = n.any_orthonormal_vector();
                let s = n.cross(t);
                let [tt, ts, ss] =
                    [(t, t), (t, s), (s, s)].map(|(u, v)| mobility(moving, a, b, x, u, v));
                // A step by the larger eigenvalue cannot overshoot.
                let half = 0.5 * (tt - ss);
                let largest = 0.5 * (tt + ss) + (half * half + ts * ts).sqrt();
                let v = relative(moving, a, b, x);
                let slide = v - n * v.dot(n);
                let mut drag = p.drag - slide / largest;
                let (length, limit) = (drag.length(), mu * p.push);
                if length > limit {
                    drag *= limit / length;
                }
                apply(moving, a, b, x, drag - p.drag);
                p.drag = drag;
            }
            if friction && m.rolling > 0.0 {
                let limit = m.rolling * m.points.iter().map(|p| p.push).sum::<f64>();
                let both = moving[a].inverse + b.map_or(DMat3::ZERO, |b| moving[b].inverse);
                let largest = both.x_axis.x + both.y_axis.y + both.z_axis.z;
                let spin = moving[a].spin - b.map_or(DVec3::ZERO, |b| moving[b].spin);
                let mut couple = m.couple - spin / largest;
                let length = couple.length();
                if length > limit {
                    couple *= limit / length;
                }
                let delta = couple - m.couple;
                m.couple = couple;
                moving[a].state.momentum += delta;
                moving[a].spin = moving[a].inverse * moving[a].state.momentum;
                if let Some(b) = b {
                    moving[b].state.momentum -= delta;
                    moving[b].spin = moving[b].inverse * moving[b].state.momentum;
                }
            }
        }
    }
}

/// A shape placed in the world.
struct Placed {
    vertices: Vec<DVec3>,
    normals: Vec<DVec3>,
    centre: DVec3,
}

impl Placed {
    fn new(shape: &RigidShape, state: &State) -> Self {
        let r = DMat3::from_quat(state.orientation);
        Self {
            vertices: shape
                .vertices
                .iter()
                .map(|&v| state.position + r * v)
                .collect(),
            normals: shape.faces.iter().map(|f| r * f.normal).collect(),
            centre: state.position,
        }
    }
}

/// The face of `a` that separates the two the most, and by how much.
fn faces(shape: &RigidShape, a: &Placed, b: &Placed) -> (f64, usize) {
    let mut best = (f64::NEG_INFINITY, 0);
    for (i, (face, &n)) in shape.faces.iter().zip(&a.normals).enumerate() {
        let on = a.vertices[face.corners[0] as usize];
        let gap = b
            .vertices
            .iter()
            .fold(f64::INFINITY, |m, &v| m.min(n.dot(v - on)));
        if gap > best.0 {
            best = (gap, i);
            if gap > 0.0 {
                break;
            }
        }
    }
    best
}

/// The pair of edges whose common normal separates the two the most. Only edges that span a
/// face of the Minkowski difference count, after Gregorius.
fn edges(sa: &RigidShape, a: &Placed, sb: &RigidShape, b: &Placed) -> (f64, DVec3, Edge, Edge) {
    let none = Edge {
        ends: [0; 2],
        faces: [0; 2],
    };
    let mut best = (f64::NEG_INFINITY, DVec3::ZERO, none, none);
    for &e in &sa.edges {
        let (na, nb) = (a.normals[e.faces[0]], a.normals[e.faces[1]]);
        let cross_a = nb.cross(na);
        let p = a.vertices[e.ends[0]];
        let along = a.vertices[e.ends[1]] - p;
        for &f in &sb.edges {
            let (nc, nd) = (b.normals[f.faces[0]], b.normals[f.faces[1]]);
            let (cba, dba) = (-nc.dot(cross_a), -nd.dot(cross_a));
            if cba * dba >= 0.0 {
                continue;
            }
            let cross_b = nd.cross(nc);
            let (adc, bdc) = (na.dot(cross_b), nb.dot(cross_b));
            if adc * bdc >= 0.0 || cba * bdc <= 0.0 {
                continue;
            }
            let q = b.vertices[f.ends[0]];
            let other = b.vertices[f.ends[1]] - q;
            let axis = along.cross(other);
            let length = axis.length();
            if length <= 1e-6 * along.length() * other.length() {
                continue;
            }
            let mut axis = axis / length;
            if axis.dot(p - a.centre) < 0.0 {
                axis = -axis;
            }
            let gap = axis.dot(q - p);
            if gap > best.0 {
                best = (gap, axis, e, f);
                if gap > 0.0 {
                    return best;
                }
            }
        }
    }
    best
}

/// Points where the two hulls overlap. The normals point toward `a`.
fn collide(sa: &RigidShape, a: &Placed, sb: &RigidShape, b: &Placed) -> Vec<Point> {
    let first = faces(sa, a, b);
    if first.0 > 0.0 {
        return Vec::new();
    }
    let second = faces(sb, b, a);
    if second.0 > 0.0 {
        return Vec::new();
    }
    let edge = edges(sa, a, sb, b);
    if edge.0 > 0.0 {
        return Vec::new();
    }
    // Faces give several points and steadier contacts, so an edge pair has to win clearly.
    let margin = 1e-3 * sa.radius.min(sb.radius);
    if edge.0 > first.0.max(second.0) + margin {
        let (gap, axis, e, f) = edge;
        let [p, p1] = e.ends.map(|i| a.vertices[i]);
        let [q, q1] = f.ends.map(|i| b.vertices[i]);
        let (s, t) = closest(p, p1, q, q1);
        let middle = 0.5 * (p + (p1 - p) * s + q + (q1 - q) * t);
        return vec![Point::new(middle, -axis, -gap)];
    }
    // The reference face stays with `a` on a tie.
    let flip = second.0 > first.0 + 0.1 * margin;
    let (reference, rs, ss, incident, face) = if flip {
        (b, sb, sa, a, second.1)
    } else {
        (a, sa, sb, b, first.1)
    };
    let n = reference.normals[face];
    let corners = &rs.faces[face].corners;
    let on = reference.vertices[corners[0] as usize];
    let against = incident
        .normals
        .iter()
        .enumerate()
        .fold((f64::INFINITY, 0), |m, (i, &v)| {
            let d = n.dot(v);
            if d < m.0 {
                (d, i)
            } else {
                m
            }
        });
    let mut polygon: Vec<DVec3> = ss.faces[against.1]
        .corners
        .iter()
        .map(|&i| incident.vertices[i as usize])
        .collect();
    for k in 0..corners.len() {
        let p = reference.vertices[corners[k] as usize];
        let q = reference.vertices[corners[(k + 1) % corners.len()] as usize];
        let out = (q - p).cross(n);
        let mut kept = Vec::with_capacity(polygon.len() + 1);
        for i in 0..polygon.len() {
            let (u, v) = (polygon[i], polygon[(i + 1) % polygon.len()]);
            let (du, dv) = (out.dot(u - p), out.dot(v - p));
            if du <= 0.0 {
                kept.push(u);
            }
            if du * dv < 0.0 {
                kept.push(u + (v - u) * (du / (du - dv)));
            }
        }
        polygon = kept;
    }
    let normal = if flip { n } else { -n };
    let mut points: Vec<Point> = polygon
        .iter()
        .filter_map(|&x| {
            let d = n.dot(x - on);
            (d <= 0.0).then(|| Point::new(x - n * (0.5 * d), normal, -d))
        })
        .collect();
    if points.is_empty() {
        // Clipping can leave nothing when the faces barely touch at a rim.
        let deepest = incident
            .vertices
            .iter()
            .fold((f64::INFINITY, DVec3::ZERO), |m, &v| {
                let d = n.dot(v - on);
                if d < m.0 {
                    (d, v)
                } else {
                    m
                }
            });
        let (d, x) = deepest;
        points.push(Point::new(x - n * (0.5 * d), normal, -d));
    }
    points
}

/// Parameters of the closest points of two segments that are not parallel.
fn closest(p: DVec3, p1: DVec3, q: DVec3, q1: DVec3) -> (f64, f64) {
    let (d, e, r) = (p1 - p, q1 - q, p - q);
    let (a, b, c) = (d.length_squared(), d.dot(e), e.length_squared());
    let (f, g) = (d.dot(r), e.dot(r));
    let det = a * c - b * b;
    let s = ((b * g - c * f) / det).clamp(0.0, 1.0);
    let t = ((b * s + g) / c).clamp(0.0, 1.0);
    (((b * t - f) / a).clamp(0.0, 1.0), t)
}

fn root(parent: &mut [usize], mut i: usize) -> usize {
    while parent[i] != i {
        parent[i] = parent[parent[i]];
        i = parent[i];
    }
    i
}

impl RigidWorld {
    /// Adds a body and returns its index. The order of bodies fixes the order of contacts.
    pub fn add(&mut self, body: RigidBody) -> Result<u32, &'static str> {
        if self.bodies.len() >= 1 << 16 {
            return Err("a world holds at most 65536 bodies");
        }
        self.bodies.push(body);
        Ok(self.bodies.len() as u32 - 1)
    }

    pub fn bodies(&self) -> &[RigidBody] {
        &self.bodies
    }

    /// Advances all bodies by `dt` seconds, at most 0.1, and appends one event for every
    /// point that pushed. `ground` returns the height (y) and the upward unit normal at
    /// `(x, z)`. It is read once per hull vertex of the bodies.
    ///
    /// On an error neither the bodies nor `events` change.
    pub fn step(
        &mut self,
        ground: &(impl Fn(Vec2) -> (f32, Vec3) + Sync),
        dt: f32,
        events: &mut Vec<ContactEvent>,
    ) -> Result<(), &'static str> {
        if !(0.0..=0.1).contains(&dt) {
            return Err("dt must lie between 0 and 0.1 s");
        }
        if !self.gravity.is_finite() {
            return Err("gravity must be finite");
        }
        self.ground.validate()?;
        if dt == 0.0 {
            return Ok(());
        }
        let dt = f64::from(dt);
        let gravity = self.gravity.as_dvec3();
        let mut moving: Vec<Moving> = self
            .bodies
            .iter()
            .map(|b| {
                let mut state = b.state;
                state.velocity += gravity * dt;
                let inverse = turned(b.inverse, state.orientation);
                Moving {
                    state,
                    mass: b.mass,
                    inverse,
                    spin: inverse * state.momentum,
                }
            })
            .collect();
        let placed: Vec<Placed> = self
            .bodies
            .iter()
            .map(|b| Placed::new(&b.shape, &b.state))
            .collect();

        let mut manifolds = Vec::new();
        for (a, body) in self.bodies.iter().enumerate() {
            let mut points = Vec::new();
            for &x in &placed[a].vertices {
                let (height, normal) = ground(Vec2::new(x.x as f32, x.z as f32));
                let n = normal.as_dvec3().normalize_or_zero();
                if !height.is_finite() || !normal.is_finite() || n.y <= 0.0 {
                    return Err("ground needs a finite height and an upward normal");
                }
                // Distance to the tangent plane below the vertex.
                let gap = (x.y - f64::from(height)) * n.y;
                if gap < 0.0 {
                    points.push(Point::new(x, n, -gap));
                }
            }
            if !points.is_empty() {
                let (restitution, friction, rolling) = body.material.with(&self.ground);
                manifolds.push(Manifold {
                    a,
                    b: None,
                    points,
                    restitution,
                    friction,
                    rolling,
                    couple: DVec3::ZERO,
                });
            }
        }
        for (a, body) in self.bodies.iter().enumerate() {
            for (b, other) in self.bodies.iter().enumerate().skip(a + 1) {
                let reach = body.shape.radius + other.shape.radius;
                if placed[a].centre.distance_squared(placed[b].centre) > reach * reach {
                    continue;
                }
                let points = collide(&body.shape, &placed[a], &other.shape, &placed[b]);
                if !points.is_empty() {
                    let (restitution, friction, rolling) = body.material.with(&other.material);
                    manifolds.push(Manifold {
                        a,
                        b: Some(b),
                        points,
                        restitution,
                        friction,
                        rolling,
                        couple: DVec3::ZERO,
                    });
                }
            }
        }
        for m in &mut manifolds {
            for p in &mut m.points {
                p.slip = relative(&moving, m.a, m.b, p.x);
            }
        }

        // Bodies that touch each other are solved together.
        let mut parent: Vec<usize> = (0..self.bodies.len()).collect();
        for m in &manifolds {
            if let Some(b) = m.b {
                let (i, j) = (root(&mut parent, m.a), root(&mut parent, b));
                parent[i.max(j)] = i.min(j);
            }
        }
        for island in 0..self.bodies.len() {
            let members: Vec<usize> = (0..self.bodies.len())
                .filter(|&i| root(&mut parent, i) == island)
                .collect();
            if members.is_empty() {
                continue;
            }
            let mut contacts: Vec<&mut Manifold> = manifolds
                .iter_mut()
                .filter(|m| root(&mut parent, m.a) == island)
                .collect();
            if contacts.is_empty() {
                continue;
            }
            let start: Vec<Moving> = members.iter().map(|&i| moving[i]).collect();
            let before: f64 = start.iter().map(Moving::energy).sum();
            for (bounce, friction) in [(true, true), (false, true), (false, false)] {
                for (&i, &s) in members.iter().zip(&start) {
                    moving[i] = s;
                }
                solve(&mut moving, &mut contacts, bounce, friction);
                let after: f64 = members.iter().map(|&i| moving[i].energy()).sum();
                if after <= before * (1.0 + 1e-9) {
                    break;
                }
            }
        }

        // Shift overlapping bodies apart, without touching velocities.
        let mut shift = vec![DVec3::ZERO; moving.len()];
        for m in &manifolds {
            let own = 1.0 / moving[m.a].mass;
            let other = m.b.map_or(0.0, |b| 1.0 / moving[b].mass);
            for p in &m.points {
                // Points that already part fast enough need no help.
                let parting = relative(&moving, m.a, m.b, p.x).dot(p.normal).max(0.0);
                let done = (shift[m.a] - m.b.map_or(DVec3::ZERO, |b| shift[b])).dot(p.normal);
                let left = (p.depth - SLOP - 4.0 * parting * dt).max(0.0) * SHIFT - done * SHIFT;
                let left = left.max(0.0) / (own + other);
                shift[m.a] += p.normal * (left * own);
                if let Some(b) = m.b {
                    shift[b] -= p.normal * (left * other);
                }
            }
        }
        let limit = SHIFT_SPEED * dt;
        let mut scale = vec![1.0_f64; moving.len()];
        for (i, s) in shift.iter().enumerate() {
            let length = s.length();
            if length > limit {
                let island = root(&mut parent, i);
                scale[island] = scale[island].min(limit / length);
            }
        }

        let mut next = Vec::with_capacity(moving.len());
        for (i, (body, m)) in self.bodies.iter().zip(&moving).enumerate() {
            let mut s = m.state;
            s.position += s.velocity * dt + shift[i] * scale[root(&mut parent, i)];
            // Midpoint rule, which keeps the energy of a free tumble.
            let half = spun(s.orientation, m.spin, 0.5 * dt);
            let spin = turned(body.inverse, half) * s.momentum;
            s.orientation = spun(s.orientation, spin, dt);
            let fits = |v: DVec3| v.is_finite() && v.abs().max_element() <= f64::from(f32::MAX);
            let finite = [s.position, s.velocity, s.momentum].into_iter().all(fits);
            if !finite || !s.orientation.is_finite() {
                return Err("state left the finite range of f32");
            }
            next.push(s);
        }
        for (body, state) in self.bodies.iter_mut().zip(next) {
            body.state = state;
        }
        for m in &manifolds {
            events.extend(
                m.points
                    .iter()
                    .filter(|p| p.push > 0.0)
                    .map(|p| ContactEvent {
                        bodies: (m.a as u32, m.b.map(|b| b as u32)),
                        position: p.x.as_vec3(),
                        normal: p.normal.as_vec3(),
                        slip: p.slip.as_vec3(),
                        impulse: p.push as f32,
                        friction_impulse: p.drag.as_vec3(),
                    }),
            );
        }
        Ok(())
    }

    /// FNV-1a hash of the raw state bits of all bodies, for reproducibility checks.
    pub fn state_hash(&self) -> u64 {
        self.bodies
            .iter()
            .flat_map(|b| {
                let s = b.state;
                let q = s.orientation;
                let [p, v, l] = [s.position, s.velocity, s.momentum].map(|v| v.to_array());
                p.into_iter().chain([q.x, q.y, q.z, q.w]).chain(v).chain(l)
            })
            .flat_map(|v| v.to_bits().to_le_bytes())
            .fold(0xcbf2_9ce4_8422_2325, |hash, byte| {
                (hash ^ u64::from(byte)).wrapping_mul(0x100_0000_01b3)
            })
    }
}
