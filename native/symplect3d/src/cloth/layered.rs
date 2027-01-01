// SPDX-License-Identifier: MIT
//! Several sheets of cloth over one moving body, without any triangle crossing another.
//!
//! The idea of cutting every update short of a contact inside the iterations of the solver,
//! instead of repairing the result afterwards, is inspired by "penetration truncation" in
//! Jingyu Zhou, Chenyang Zhou, Junjie Cao, Miles Macklin and Anka He Chen, *Neural
//! Deformable Optimizer* (NeDO), arXiv:2612.31513v2. This is a design credit. The solver
//! here has no learned part and was written for this project. It contains no code, weights
//! or data of NeDO.
//!
//! # Method
//!
//! Every substep keeps two sets of positions. The *goal* is an ordinary iterate of extended
//! position-based dynamics (XPBD): inertia, stretch, bending, contact and friction act on
//! it, and it may cross anything. The *shape* never does. Each iteration measures the gaps
//! of the shape, moves the goal, and then moves the shape towards the goal as far as it can:
//!
//! 1. For every nearby vertex and triangle and for every two nearby edges, the closest
//!    points give a direction in which the two are apart. A plane across the gap is given
//!    to each side, so that the one that needs less room gets it.
//! 2. The move of a vertex loses the part that would pass one of its planes, and is then
//!    shortened until it passes none. Sliding along a contact is not held back.
//! 3. No vertex moves so far that a pair outside the list could meet. When one wants to,
//!    the list is made again.
//!
//! Both sides of a pair are convex and stay beyond their planes all the way, so this is a
//! continuous test: nothing can tunnel, however large the step. The distances that decide
//! which pairs need no plane are widths of such gaps between two planes too. They are never
//! above the true ones, so rounding in the closest points cannot hide a pair.
//!
//! The body moves in the same way. Its mean motion first carries the sheets near its path
//! along rigidly, which changes no gap. It does not if that takes a pin farther from its
//! place, and sheets out of reach stay where they are. The rest of the motion advances only
//! as far as the sheets have made room. The step fails if the body or, for want of
//! iterations, a pin does not arrive.
//!
//! Pins and the body are told where to go, but the iterations do not move them at an even
//! speed. At the end of a step, a continuous test of all pins and the body therefore looks at
//! straight and even ways to where they are now. The step fails if two of them meet.

use std::io;
use std::ops::Range;

use glam::{DVec3, Vec2, Vec3};

use super::contact::{
    self, blend, edges_of, is_closed, map, meet, slab_ends, Bounds, Gap, Pair, Tree,
};
use super::Fabric;
use crate::backend::ComputeBackend;
use crate::mesh::TriangleMesh;

/// Largest coordinate in m. `f32` still resolves the smallest gap there.
const MAX_COORDINATE: f64 = 64.0;
const MAX_VERTICES: usize = 1 << 22;
/// Smallest distance in m that two surfaces may be told to keep.
const MIN_CONTACT: f64 = 2e-4;
/// Speed in m/s at which surfaces that are too close are pushed apart.
const RECOVERY: f64 = 0.25;
/// Passes over all contacts for each move while the sheets make room for the body.
const CLEARING_SWEEPS: usize = 8;
/// Most rounds of corrections that bend one move around the planes in its way.
const PASSES: usize = 32;
/// Rounding in m allowed at a plane, far below the smallest gap.
const SLACK: f64 = 1e-10 * MIN_CONTACT;

/// A heavy denim. Representative values, not measurements.
pub const DENIM: Fabric = Fabric {
    area_density: 0.38,
    weft_stiffness: 9000.0,
    warp_stiffness: 14000.0,
    shear_stiffness: 180.0,
    bending_rigidity: 8e-5,
    damping: 3e-3,
    friction: 0.5,
    drag: 1.0,
    thickness: 0.85e-3,
};

/// Settings of a [LayeredClothWorld].
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct LayeredClothConfig {
    /// Substeps within one step. More of them leave less error in the springs.
    pub substeps: u32,
    /// Solver iterations in every substep.
    pub iterations: u32,
    /// Most iterations of a substep. Those beyond [Self::iterations] only run while the
    /// sheets have not made room for the body, or while a vertex is so fast that it has not
    /// come to the end of its way. If they do not suffice, the step fails for the body and
    /// for pins, and a free vertex goes on in the next substep.
    pub max_iterations: u32,
    /// Gravity in m/s².
    pub gravity: Vec3,
    /// Air density in kg/m³. Zero gives a vacuum.
    pub air_density: f32,
    /// Velocity of the air in m/s, the same everywhere.
    pub air_velocity: Vec3,
    /// Additional room in m between sheets, including self contact.
    pub clearance: f32,
    /// Additional room in m between a sheet and the solid body.
    pub body_clearance: f32,
}

impl Default for LayeredClothConfig {
    fn default() -> Self {
        Self {
            substeps: 8,
            iterations: 12,
            max_iterations: 400,
            gravity: Vec3::NEG_Y * 9.81,
            air_density: 1.2,
            air_velocity: Vec3::ZERO,
            clearance: 0.2e-3,
            body_clearance: 0.2e-3,
        }
    }
}

impl LayeredClothConfig {
    fn validate(&self) -> Result<(), &'static str> {
        if self.substeps == 0 || self.iterations == 0 || self.max_iterations < self.iterations {
            return Err("layered cloth needs substeps and iterations, and max_iterations no lower");
        }
        let numbers = [self.air_density, self.clearance, self.body_clearance];
        let finite = self.gravity.is_finite() && self.air_velocity.is_finite();
        if !(finite && numbers.iter().all(|v| v.is_finite() && *v >= 0.0)) {
            return Err("gravity and air must be finite, air density and clearance nonnegative");
        }
        Ok(())
    }
}

/// Keeps two vertices at a distance.
#[derive(Debug, Clone, Copy)]
struct Spring {
    ends: [u32; 2],
    rest: f64,
    /// In N/m.
    stiffness: f64,
}

/// Keeps two triangles that share an edge flat.
#[derive(Debug, Clone, Copy)]
struct Hinge {
    /// The shared edge, then the two corners opposite to it.
    vertices: [u32; 4],
    weights: [f64; 4],
    /// In N/m.
    stiffness: f64,
}

/// One sheet for a [LayeredClothWorld]: triangles of one [Fabric], open or closed.
#[derive(Debug, Clone)]
pub struct ClothLayer {
    fabric: Fabric,
    triangles: Vec<[u32; 3]>,
    uvs: Vec<Vec2>,
    positions: Vec<DVec3>,
    /// Never zero, unlike the inverse mass of a pin in the solver.
    inverse_mass: Vec<f64>,
    pinned: Vec<bool>,
    springs: Vec<Spring>,
    hinges: Vec<Hinge>,
    self_contact: bool,
    /// The smallest height of a triangle at rest.
    finest: f64,
}

impl ClothLayer {
    /// A rectangular sheet of `columns * rows` vertices, row by row, like
    /// [Cloth::new](super::Cloth::new). `size` is its extent in m along the columns and the
    /// rows, and `place` maps each flat position within `size` to world space. The rest
    /// shape is always the flat sheet.
    pub fn grid(
        columns: usize,
        rows: usize,
        size: Vec2,
        fabric: Fabric,
        place: impl Fn(Vec2) -> Vec3,
    ) -> Result<Self, &'static str> {
        if columns < 2 || rows < 2 || columns.saturating_mul(rows) > MAX_VERTICES {
            return Err("a layer needs 2 or more columns and rows, and at most 4194304 vertices");
        }
        if !size.is_finite() || size.min_element() <= 0.0 {
            return Err("cloth size must be finite and positive");
        }
        let cells = Vec2::new((columns - 1) as f32, (rows - 1) as f32);
        let uvs: Vec<Vec2> = (0..rows * columns)
            .map(|i| Vec2::new((i % columns) as f32, (i / columns) as f32) / cells)
            .collect();
        let flat: Vec<Vec3> = uvs.iter().map(|&uv| (uv * size).extend(0.0)).collect();
        let positions: Vec<Vec3> = uvs.iter().map(|&uv| place(uv * size)).collect();
        let mut triangles = Vec::with_capacity(2 * (columns - 1) * (rows - 1));
        for row in 1..rows {
            for column in 1..columns {
                let d = (row * columns + column) as u32;
                let [a, b, c] = [d - columns as u32 - 1, d - columns as u32, d - 1];
                triangles.push([a, c, b]);
                triangles.push([b, c, d]);
            }
        }
        let mut layer = Self::from_mesh(&flat, &positions, triangles, fabric)?;

        // The yarns run along the columns and the rows. Both diagonals of a cell resist
        // shear, so that the sheet has no preferred side.
        layer.springs.clear();
        let cell = size.as_dvec2() / cells.as_dvec2();
        let [weft, warp, shear] = [
            fabric.weft_stiffness,
            fabric.warp_stiffness,
            fabric.shear_stiffness,
        ]
        .map(f64::from);
        let share = |i: usize, count: usize| if i == 0 || i + 1 == count { 0.5 } else { 1.0 };
        let mut spring = |a: usize, b: usize, rest: f64, stiffness: f64| {
            layer.springs.push(Spring {
                ends: [a as u32, b as u32],
                rest,
                stiffness,
            });
        };
        for row in 0..rows {
            for column in 0..columns {
                let i = row * columns + column;
                let (right, down) = (column + 1 < columns, row + 1 < rows);
                if right {
                    let width = cell.y * share(row, rows);
                    spring(i, i + 1, cell.x, weft * width / cell.x);
                }
                if down {
                    let width = cell.x * share(column, columns);
                    spring(i, i + columns, cell.y, warp * width / cell.y);
                }
                if right && down {
                    let diagonal = cell.length();
                    // A shear by the angle g changes both diagonals by g x y / diagonal.
                    // Together they store the energy of the cell, shear g² x y / 2.
                    let stiffness = shear * diagonal * diagonal / (2.0 * cell.x * cell.y);
                    spring(i, i + columns + 1, diagonal, stiffness);
                    spring(i + 1, i + columns, diagonal, stiffness);
                }
            }
        }
        layer.uvs = uvs;
        Ok(layer)
    }

    /// A sheet of any shape, for example a tube. `rest` gives the lengths without tension
    /// and `positions` the place of every vertex at the start. The sheet is always flat
    /// without load, so a tube made of it pushes outwards a little. A triangle holds three
    /// indices and has an area in both places, and an edge has at most two triangles.
    ///
    /// The threads have no direction here: all edges take the mean of the two stiffnesses
    /// along the yarns, and the shear stiffness is not used.
    pub fn from_mesh(
        rest: &[Vec3],
        positions: &[Vec3],
        triangles: Vec<[u32; 3]>,
        fabric: Fabric,
    ) -> Result<Self, &'static str> {
        fabric.validate()?;
        let count = positions.len();
        if rest.len() != count || count > MAX_VERTICES || triangles.len() > 4 * MAX_VERTICES {
            return Err("a layer needs one rest position per vertex and at most 4194304 vertices");
        }
        if !rest.iter().all(|&p| usable(p.as_dvec3())) {
            return Err("rest positions must be finite and within 64 m");
        }
        if !positions.iter().all(|&p| usable(p.as_dvec3())) {
            return Err("cloth placement must be finite and within 64 m");
        }
        let rest: Vec<DVec3> = rest.iter().map(|p| p.as_dvec3()).collect();
        let mut mass = vec![0.0; count];
        let mut finest = f64::INFINITY;
        // An edge, the corner opposite to it and the area of the triangle.
        let mut sides = Vec::with_capacity(3 * triangles.len());
        for triangle in &triangles {
            if !triangle.iter().all(|&i| (i as usize) < count) {
                return Err("a cloth triangle has an index out of range");
            }
            let [a, b, c] = triangle.map(|i| rest[i as usize]);
            let area = 0.5 * (b - a).cross(c - a).length();
            let placed = triangle.map(|i| positions[i as usize].as_dvec3());
            let (Some(height), Some(_)) = (height([a, b, c]), height(placed)) else {
                return Err("a cloth triangle has no area");
            };
            finest = finest.min(height);
            for turn in 0..3 {
                let [a, b, c] = [0, 1, 2].map(|i| triangle[(i + turn) % 3]);
                mass[a as usize] += f64::from(fabric.area_density) * area / 3.0;
                sides.push(([a.min(b), a.max(b)], c, area));
            }
        }
        let inverse_mass: Vec<f64> = mass.iter().map(|m| 1.0 / m).collect();
        if inverse_mass.is_empty() || !inverse_mass.iter().all(|w| w.is_finite() && *w > 0.0) {
            return Err("every cloth vertex needs a triangle and a finite, positive mass");
        }

        sides.sort_unstable_by_key(|&(edge, corner, _)| (edge, corner));
        let stretch = 0.5 * (f64::from(fabric.weft_stiffness) + f64::from(fabric.warp_stiffness));
        let (mut springs, mut hinges) = (Vec::new(), Vec::new());
        for sides in sides.chunk_by(|a, b| a.0 == b.0) {
            let (edge, area) = (sides[0].0, sides.iter().map(|s| s.2).sum::<f64>());
            let [a, b] = edge.map(|i| rest[i as usize]);
            let length = (b - a).length_squared();
            springs.push(Spring {
                ends: edge,
                rest: length.sqrt(),
                stiffness: stretch * area / length,
            });
            match sides {
                [_] => {}
                [one, two] => {
                    // The cotangents of the angles at both ends of the edge. The weighted sum
                    // of the four corners is then the length of the edge times twice the sine
                    // of half the angle of the fold.
                    let cotangents = |corner: u32| {
                        let c = rest[corner as usize];
                        let cot = |u: DVec3, v: DVec3| u.dot(v) / u.cross(v).length();
                        [cot(b - a, c - a), cot(a - b, c - b)]
                    };
                    let ([a1, b1], [a2, b2]) = (cotangents(one.1), cotangents(two.1));
                    hinges.push(Hinge {
                        vertices: [edge[0], edge[1], one.1, two.1],
                        weights: [b1 + b2, a1 + a2, -a1 - b1, -a2 - b2],
                        stiffness: f64::from(fabric.bending_rigidity) / area,
                    });
                }
                _ => return Err("an edge of a cloth has more than two triangles"),
            }
        }
        Ok(Self {
            fabric,
            triangles,
            uvs: Vec::new(),
            positions: positions.iter().map(|p| p.as_dvec3()).collect(),
            pinned: vec![false; count],
            inverse_mass,
            springs,
            hinges,
            self_contact: true,
            finest,
        })
    }

    /// Whether the sheet collides with itself. It does by default. Without it a step is
    /// cheaper, and folds of the sheet can cross each other.
    pub fn with_self_contact(mut self, on: bool) -> Self {
        self.self_contact = on;
        self
    }

    /// Holds a vertex. It keeps its place until a [PinTarget] moves it. Panics if there is
    /// no such vertex.
    pub fn pin(&mut self, vertex: usize) {
        self.pinned[vertex] = true;
    }

    /// Number of vertices.
    pub fn vertices(&self) -> usize {
        self.positions.len()
    }

    /// Corners of every triangle.
    pub fn triangles(&self) -> &[[u32; 3]] {
        &self.triangles
    }

    /// The fabric of the sheet.
    pub fn fabric(&self) -> &Fabric {
        &self.fabric
    }
}

/// The surface of a moving body as a triangle mesh. It pushes the sheets and does not feel
/// them. Every step gives it new positions, and it moves in straight lines in between.
#[derive(Debug, Clone)]
pub struct BodyCollider {
    positions: Vec<DVec3>,
    triangles: Vec<[u32; 3]>,
    friction: f32,
    closed: bool,
}

impl BodyCollider {
    /// A body of one or more parts. An open surface also stops the sheets, from both sides.
    /// Every triangle needs an area, here and at the end of every substep.
    pub fn new(positions: &[Vec3], triangles: Vec<[u32; 3]>) -> Result<Self, &'static str> {
        if positions.len() > MAX_VERTICES || triangles.len() > 4 * MAX_VERTICES {
            return Err("a body has at most 4194304 vertices");
        }
        if !positions.iter().all(|&p| usable(p.as_dvec3())) {
            return Err("body positions must be finite and within 64 m");
        }
        let in_range = |&i: &u32| (i as usize) < positions.len();
        if triangles.is_empty() || !triangles.iter().flatten().all(in_range) {
            return Err("a body needs triangles with indices in range");
        }
        let positions: Vec<DVec3> = positions.iter().map(|p| p.as_dvec3()).collect();
        if !all_have_areas(&positions, &triangles) {
            return Err(FLAT_BODY);
        }
        Ok(Self {
            positions,
            closed: is_closed(&triangles),
            triangles,
            friction: f32::INFINITY,
        })
    }

    /// A ball stretched to three radii, with triangles that face outwards. It has `rings`
    /// bands from pole to pole along Y and twice as many sectors around it. Its corners lie
    /// on the ellipsoid.
    pub fn ellipsoid(center: Vec3, radii: Vec3, rings: usize) -> Result<Self, &'static str> {
        if !(3..=512).contains(&rings) || !radii.is_finite() || radii.min_element() <= 0.0 {
            return Err("an ellipsoid needs 3 to 512 rings and positive radii");
        }
        let turn = |i: usize| {
            let angle = std::f64::consts::PI * i as f64 / rings as f64;
            // The series is for small angles, so fold this one into a quarter turn.
            let (sin, cos) = crate::math::sin_cos(0.25 * angle);
            let (sin, cos) = (2.0 * sin * cos, cos * cos - sin * sin);
            (2.0 * sin * cos, cos * cos - sin * sin)
        };
        let sectors = 2 * rings;
        let at = |p: DVec3| center + radii * p.as_vec3();
        let mut positions = vec![at(DVec3::Y)];
        for ring in 1..rings {
            let (sin, cos) = turn(ring);
            positions.extend((0..sectors).map(|sector| {
                let (z, x) = turn(sector);
                at(DVec3::new(sin * x, cos, sin * z))
            }));
        }
        positions.push(at(DVec3::NEG_Y));
        let last = positions.len() as u32 - 1;
        let vertex = |ring: usize, sector: usize| match ring {
            0 => 0,
            _ if ring == rings => last,
            _ => (1 + (ring - 1) * sectors + sector % sectors) as u32,
        };
        let mut triangles = Vec::with_capacity(2 * sectors * (rings - 1));
        for ring in 0..rings {
            for sector in 0..sectors {
                let [a, b] = [0, 1].map(|s| vertex(ring, sector + s));
                let [c, d] = [0, 1].map(|s| vertex(ring + 1, sector + s));
                if a != b {
                    triangles.push([a, b, c]);
                }
                if c != d {
                    triangles.push([b, d, c]);
                }
            }
        }
        Self::new(&positions, triangles)
    }

    /// Limits the Coulomb friction against the body. A contact uses the smaller value of its
    /// two sides, and without this call the one of the fabric.
    pub fn with_friction(mut self, friction: f32) -> Result<Self, &'static str> {
        if friction.is_nan() || friction < 0.0 {
            return Err("friction must not be negative");
        }
        self.friction = friction;
        Ok(self)
    }

    /// Vertex positions in m, rounded to `f32`.
    pub fn positions(&self) -> Vec<Vec3> {
        rounded(&self.positions)
    }

    /// Corners of every triangle.
    pub fn triangles(&self) -> &[[u32; 3]] {
        &self.triangles
    }

    /// Whether the surface has an inside, so that points can be tested against it.
    pub fn is_closed(&self) -> bool {
        self.closed
    }
}

/// Where a pinned vertex is at the end of a step. It moves there in a straight line.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct PinTarget {
    pub layer: usize,
    pub vertex: usize,
    /// In m.
    pub position: Vec3,
}

/// Input of [LayeredClothWorld::step].
#[derive(Debug, Clone, Copy, Default)]
pub struct LayeredClothStep<'a> {
    /// Duration in seconds.
    pub dt: f32,
    /// Positions of all vertices of the body at the end of the step. `None` holds it still.
    pub body: Option<&'a [Vec3]>,
    /// Pinned vertices that move. Of two targets for one vertex the later one counts.
    /// Pins without a target follow their attachment or stay where they are.
    pub pins: &'a [PinTarget],
}

/// What a step did.
#[derive(Debug, Clone, Copy, Default, PartialEq)]
pub struct LayeredClothReport {
    /// Iterations of all substeps together.
    pub iterations: u32,
    /// How often the list of nearby pairs was made.
    pub searches: u32,
    /// The longest such list.
    pub pairs: usize,
    /// Moves of vertices that were bent or shortened to keep surfaces apart.
    pub truncated_moves: usize,
    /// The largest distance in m between a pin and its target at the end. More than rounding
    /// means that a surface is in the way and the step fails.
    pub pin_error: f32,
}

/// Ties a vertex to a point above a triangle of the body.
#[derive(Debug, Clone, Copy)]
struct Attachment {
    vertex: u32,
    triangle: [u32; 3],
    weights: [f64; 3],
    height: f64,
}

impl Attachment {
    fn position(&self, body: &[DVec3]) -> DVec3 {
        let [a, b, c] = self.triangle.map(|i| body[i as usize]);
        let normal = (b - a).cross(c - a).normalize_or_zero();
        a * self.weights[0] + b * self.weights[1] + c * self.weights[2] + normal * self.height
    }
}

/// A layer in the shared buffers of the world.
#[derive(Debug, Clone)]
struct Sheet {
    layer: ClothLayer,
    range: Range<usize>,
}

/// How two owners of surfaces meet.
#[derive(Debug, Clone, Copy)]
struct Contact {
    /// The distance that the solver keeps.
    distance: f64,
    /// The distance that no move goes below.
    floor: f64,
    friction: f64,
}

/// Sheets of cloth over a moving body. The sheets push and rub each other both ways.
///
/// Surfaces must be apart at the start. From then on no sheet crosses the body, another
/// sheet or, unless [ClothLayer::with_self_contact] turns it off, itself, at any time
/// within a step. The order of the layers does not matter: the outer one is the one that
/// starts outside. The distance kept is half the thickness of both fabrics plus
/// [LayeredClothConfig::clearance]. Only the clearance can be compressed.
///
/// The state is held in `f64`. Rounding it to `f32` for drawing keeps the surfaces apart
/// within the 64 m around the origin that the world accepts. The bits of a step depend
/// neither on the number of threads nor on the platform.
///
/// ```
/// use symplect3d::backend::CpuRayonBackend;
/// use symplect3d::cloth::{BodyCollider, ClothLayer, Fabric, LayeredClothConfig};
/// use symplect3d::cloth::{LayeredClothStep, LayeredClothWorld, DENIM};
/// use symplect3d::glam::{Vec2, Vec3};
///
/// let ball = BodyCollider::ellipsoid(Vec3::ZERO, Vec3::splat(0.1), 8)?;
/// let sheet = |fabric, height| {
///     let place = |uv: Vec2| Vec3::new(uv.x - 0.1, height, uv.y - 0.1);
///     ClothLayer::grid(9, 9, Vec2::splat(0.2), fabric, place)
/// };
/// let layers = vec![sheet(Fabric::COTTON, 0.102)?, sheet(DENIM, 0.104)?];
/// let mut world = LayeredClothWorld::new(LayeredClothConfig::default(), layers, Some(ball))?;
///
/// // Lift the ball by 5 cm within a tenth of a second.
/// let start = world.body().ok_or("no body")?.positions();
/// for frame in 1..=3 {
///     let up = Vec3::Y * 0.05 * frame as f32 / 3.0;
///     let body: Vec<Vec3> = start.iter().map(|&p| p + up).collect();
///     let step = LayeredClothStep { dt: 1.0 / 30.0, body: Some(&body), pins: &[] };
///     world.step(&CpuRayonBackend::new(), step)?;
/// }
/// assert_eq!(world.count_body_penetrations(), 0);
/// assert_eq!(world.count_layer_intersections(0, 1), 0);
/// assert!(world.layer_mesh(1, 2).is_ok());
/// # Ok::<(), &'static str>(())
/// ```
#[derive(Debug, Clone)]
pub struct LayeredClothWorld {
    config: LayeredClothConfig,
    sheets: Vec<Sheet>,
    body: Option<BodyCollider>,
    attachments: Vec<Attachment>,
    /// Of all sheets, one after another.
    positions: Vec<DVec3>,
    velocities: Vec<DVec3>,
    /// Zero for pins, and for the vertices of the body at the end.
    inverse_mass: Vec<f64>,
    surfaces: Surfaces,
}

/// All triangles and edges with indices into the shared buffers. The body comes last.
#[derive(Debug, Clone)]
struct Surfaces {
    /// Vertices and triangles of the sheets. The rest belongs to the body.
    cloth_vertices: usize,
    cloth_triangles: Vec<[u32; 3]>,
    cloth_edges: Vec<[u32; 2]>,
    body_triangles: Vec<[u32; 3]>,
    body_edges: Vec<[u32; 2]>,
    /// The layer of every vertex, or the number of layers for the body.
    owner: Vec<u32>,
    /// Number of layers, and one more with a body.
    sides: usize,
    /// By owner and owner, row by row. `None` if the two do not collide.
    contacts: Vec<Option<Contact>>,
    /// The least distance up to which pairs are listed.
    reach: f64,
}

impl LayeredClothWorld {
    /// Puts the sheets and the body together, at rest.
    ///
    /// Reject crossings and infeasible thickness constraints. Separate close
    /// surfaces at rest, without changing pin positions or rest lengths.
    pub fn new(
        config: LayeredClothConfig,
        layers: Vec<ClothLayer>,
        body: Option<BodyCollider>,
    ) -> Result<Self, &'static str> {
        config.validate()?;
        let body_vertices = body.as_ref().map_or(0, |b| b.positions.len());
        let total = layers
            .iter()
            .fold(body_vertices, |n, l| n.saturating_add(l.vertices()));
        if layers.is_empty() || total > MAX_VERTICES {
            return Err("a world needs a layer and at most 4194304 vertices");
        }
        let (mut positions, mut inverse_mass) = (Vec::new(), Vec::new());
        let (mut sheets, mut owner) = (Vec::<Sheet>::new(), Vec::new());
        let mut cloth_triangles = Vec::new();
        for layer in layers {
            let first = positions.len();
            positions.extend_from_slice(&layer.positions);
            let masses = layer.inverse_mass.iter().zip(&layer.pinned);
            inverse_mass.extend(masses.map(|(&w, &pinned)| if pinned { 0.0 } else { w }));
            owner.resize(positions.len(), sheets.len() as u32);
            let shifted = layer.triangles.iter();
            cloth_triangles.extend(shifted.map(|t| t.map(|i| i + first as u32)));
            sheets.push(Sheet {
                range: first..positions.len(),
                layer,
            });
        }
        let cloth_vertices = positions.len();
        inverse_mass.resize(total, 0.0);
        owner.resize(total, sheets.len() as u32);
        let body_triangles: Vec<[u32; 3]> = body.as_ref().map_or(Vec::new(), |b| {
            let triangles = b.triangles.iter();
            triangles
                .map(|t| t.map(|i| i + cloth_vertices as u32))
                .collect()
        });

        let mut contacts = Vec::new();
        let sides = sheets.len() + usize::from(body.is_some());
        for (a, b) in (0..sides).flat_map(|a| (0..sides).map(move |b| (a, b))) {
            let friction = |i: usize| {
                let of_body = body.as_ref().map_or(f32::INFINITY, |b| b.friction);
                let of_sheet = sheets.get(i).map(|s| s.layer.fabric.friction);
                f64::from(of_sheet.unwrap_or(of_body))
            };
            if a == b {
                let Some(sheet) = sheets.get(a).filter(|s| s.layer.self_contact) else {
                    contacts.push(None);
                    continue;
                };
                if 0.25 * sheet.layer.finest < MIN_CONTACT {
                    return Err("triangles are too small for self contact");
                }
            }
            // The body is always the final owner. Body/body was skipped above.
            let (floor, distance) = contact::contact_distances(
                f64::from(sheets[a.min(b)].layer.fabric.thickness),
                sheets
                    .get(a.max(b))
                    .map(|s| f64::from(s.layer.fabric.thickness)),
                f64::from(config.clearance),
                f64::from(config.body_clearance),
            );
            if distance < MIN_CONTACT {
                return Err("thickness, clearance or triangles are too small to keep 0.2 mm");
            }
            contacts.push(Some(Contact {
                distance,
                floor,
                friction: friction(a).min(friction(b)),
            }));
        }

        let cloth_edges = edges_of(&cloth_triangles);
        let length = |e: &[u32; 2]| (positions[e[0] as usize] - positions[e[1] as usize]).length();
        let mean = cloth_edges.iter().map(length).sum::<f64>() / cloth_edges.len() as f64;
        let widest = contacts.iter().flatten().map(|c| c.distance);
        let reach = widest.fold(0.0, f64::max) + 0.25 * mean;
        let mut world = Self {
            velocities: vec![DVec3::ZERO; cloth_vertices],
            surfaces: Surfaces {
                cloth_vertices,
                cloth_triangles,
                cloth_edges,
                body_edges: edges_of(&body_triangles),
                body_triangles,
                owner,
                sides,
                contacts,
                reach,
            },
            config,
            sheets,
            body,
            attachments: Vec::new(),
            positions,
            inverse_mass,
        };
        world.check_start()?;
        world.separate_at_rest()?;
        Ok(world)
    }

    /// Refuses sheets that start where a step can never bring them.
    fn check_start(&self) -> Result<(), &'static str> {
        let layers = self.sheets.len();
        let crossed = self.count_body_penetrations() > 0
            || (0..layers).any(|a| {
                (a..layers).any(|b| {
                    self.surfaces.contacts[a * self.surfaces.sides + b].is_some()
                        && self.count_layer_intersections(a, b) > 0
                })
            });
        if crossed {
            return Err("cloth layers and body must not cross each other at the start");
        }
        Ok(())
    }

    /// Apply the existing mass-weighted contact solver before the first
    /// sample, without gravity, velocity or elapsed time. Slabs and the search
    /// leash protect other pairs while the active ones move apart.
    fn separate_at_rest(&mut self) -> Result<(), &'static str> {
        let body = self.body_positions();
        let input = LayeredClothStep {
            dt: 0.0,
            body: None,
            pins: &[],
        };
        let mut run = Run::new(self, &crate::backend::CpuRayonBackend, &input, body);
        let clearing = (CLEARING_SWEEPS as u32).min(self.config.max_iterations);
        for pass in 0..=self.config.max_iterations {
            if run.stale {
                run.search(&run.shape.clone());
            }
            let mut penetrates = false;
            let gaps: Vec<_> = run
                .pairs
                .iter()
                .map(|p| {
                    let gap = p.gap(&run.shape);
                    let contact = self.surfaces.contact(p);
                    penetrates |= gap.distance < contact.floor;
                    (gap.distance < contact.distance).then_some(gap)
                })
                .collect();
            // Clearance is a target, not a reason to reject a valid tight fit.
            // Leave already valid placements alone. After a repair, allow up
            // to CLEARING_SWEEPS passes to recover the extra clearance.
            if !penetrates && (pass == 0 || pass >= clearing || gaps.iter().all(Option::is_none)) {
                if pass != 0 {
                    // No motion is prescribed during initialization. Check
                    // every zero-mass vertex, including all body vertices.
                    if run
                        .shape
                        .iter()
                        .zip(self.positions.iter().chain(body))
                        .zip(&self.inverse_mass)
                        .any(|((p, original), &mass)| mass == 0.0 && p != original)
                    {
                        return Err("initial separation moved a pin or body vertex");
                    }
                    run.shape.truncate(self.positions.len());
                    if !run.shape.iter().all(|&p| usable(p)) {
                        return Err("invalid thickness projection");
                    }
                    self.positions = run.shape;
                    self.check_start()?;
                }
                return Ok(());
            }
            if pass == self.config.max_iterations {
                break;
            }
            let mut goal = run.shape.clone();
            run.impulses.fill(DVec3::ZERO);
            run.touch(&gaps, &mut goal, None);
            if penetrates && goal == run.shape {
                break;
            }
            let mut progress = 1.0;
            run.follow(&gaps, &goal, (body, body), &mut progress);
        }
        Err("cannot resolve initial cloth thickness with fixed pins and body")
    }

    fn body_positions(&self) -> &[DVec3] {
        self.body.as_ref().map_or(&[], |b| &b.positions)
    }

    fn with_body(&self, body: &[DVec3]) -> Vec<DVec3> {
        [&self.positions, body].concat()
    }

    /// Settings of the solver.
    pub fn config(&self) -> &LayeredClothConfig {
        &self.config
    }

    /// Number of layers.
    pub fn layers(&self) -> usize {
        self.sheets.len()
    }

    /// The fabric, triangles and size of a layer. Its positions are those at the start.
    pub fn layer(&self, layer: usize) -> &ClothLayer {
        &self.sheets[layer].layer
    }

    /// The body where the last step has left it.
    pub fn body(&self) -> Option<&BodyCollider> {
        self.body.as_ref()
    }

    /// Positions of the vertices of a layer in m. Panics if there is no such layer, like
    /// all functions that take the index of one.
    pub fn positions(&self, layer: usize) -> &[DVec3] {
        &self.positions[self.sheets[layer].range.clone()]
    }

    /// Velocities of the vertices of a layer in m/s.
    pub fn velocities(&self, layer: usize) -> &[DVec3] {
        &self.velocities[self.sheets[layer].range.clone()]
    }

    /// Gives a vertex a velocity in m/s, for example at the start.
    pub fn set_velocity(
        &mut self,
        layer: usize,
        vertex: usize,
        velocity: DVec3,
    ) -> Result<(), &'static str> {
        let i = self.vertex(layer, vertex)?;
        if !velocity.is_finite() {
            return Err("a velocity must be finite");
        }
        self.velocities[i] = velocity;
        Ok(())
    }

    fn vertex(&self, layer: usize, vertex: usize) -> Result<usize, &'static str> {
        self.sheets
            .get(layer)
            .filter(|s| vertex < s.range.len())
            .map(|s| s.range.start + vertex)
            .ok_or("no such layer or cloth vertex")
    }

    /// Holds a vertex where it is, until a [PinTarget] moves it.
    pub fn pin(&mut self, layer: usize, vertex: usize) -> Result<(), &'static str> {
        let i = self.vertex(layer, vertex)?;
        self.inverse_mass[i] = 0.0;
        self.velocities[i] = DVec3::ZERO;
        self.attachments.retain(|a| a.vertex as usize != i);
        Ok(())
    }

    /// Lets a pinned or attached vertex go, with its current velocity.
    pub fn unpin(&mut self, layer: usize, vertex: usize) -> Result<(), &'static str> {
        let i = self.vertex(layer, vertex)?;
        self.inverse_mass[i] = self.sheets[layer].layer.inverse_mass[vertex];
        self.attachments.retain(|a| a.vertex as usize != i);
        Ok(())
    }

    /// Pins a vertex to the closest place of the body. From then on it keeps its height
    /// over that triangle while the body moves and changes its shape, as the end of a strap
    /// does. The sheet stays on its side of the body.
    pub fn attach_to_body(&mut self, layer: usize, vertex: usize) -> Result<(), &'static str> {
        let i = self.vertex(layer, vertex)?;
        let body = self.body.as_ref().ok_or("there is no body to attach to")?;
        let p = self.positions[i];
        let mut best = (f64::INFINITY, None);
        for triangle in &body.triangles {
            let [a, b, c] = triangle.map(|i| body.positions[i as usize]);
            let pair = Pair {
                vertices: [0, 1, 2, 3],
                split: 1,
            };
            let gap = pair.gap(&[p, a, b, c]);
            let normal = (b - a).cross(c - a).normalize_or_zero();
            if gap.distance < best.0 && normal != DVec3::ZERO {
                // The foot of the perpendicular, which may lie beside the triangle.
                let height = normal.dot(p - a);
                let foot = p - normal * height;
                let area = (b - a).cross(c - a);
                let part =
                    |u: DVec3, v: DVec3| area.dot((u - foot).cross(v - foot)) / area.dot(area);
                let weights = [part(b, c), part(c, a), part(a, b)];
                let attachment = Attachment {
                    vertex: i as u32,
                    triangle: *triangle,
                    weights,
                    height,
                };
                best = (gap.distance, Some(attachment));
            }
        }
        let attachment = best.1.ok_or("the body has no triangle with an area")?;
        self.pin(layer, vertex)?;
        self.attachments.push(attachment);
        Ok(())
    }

    /// FNV-1a hash of the raw bits of all positions and velocities, for reproducibility
    /// checks.
    pub fn state_hash(&self) -> u64 {
        [&self.positions[..], &self.velocities, self.body_positions()]
            .into_iter()
            .flatten()
            .flat_map(|p| p.to_array())
            .flat_map(|v| v.to_bits().to_le_bytes())
            .fold(0xcbf2_9ce4_8422_2325, |hash, byte| {
                (hash ^ u64::from(byte)).wrapping_mul(0x100_0000_01b3)
            })
    }

    fn drawn(&self, layer: usize) -> (Vec<Vec3>, &[[u32; 3]]) {
        let triangles = &self.sheets[layer].layer.triangles;
        (rounded(self.positions(layer)), triangles)
    }

    /// Number of places where sheets are in the body: pairs of triangles that touch or cross,
    /// and for a closed body also the vertices inside it. It looks at the `f32` positions
    /// that are drawn. 0 is a proof, see [count_mesh_intersections]. A step never leaves
    /// anything else, so this is for tests and reports.
    ///
    /// [count_mesh_intersections]: super::count_mesh_intersections
    pub fn count_body_penetrations(&self) -> usize {
        let Some(body) = &self.body else { return 0 };
        let surface = (&body.positions()[..], body.triangles());
        (0..self.layers())
            .map(|layer| {
                let (positions, triangles) = self.drawn(layer);
                let crossed = contact::count_mesh_intersections((&positions, triangles), surface);
                let inside = if body.closed {
                    contact::count_points_inside(&positions, surface)
                } else {
                    Ok(0)
                };
                // Both only refuse meshes that the world does not accept either.
                crossed.unwrap_or(usize::MAX / 4) + inside.unwrap_or(usize::MAX / 4)
            })
            .fold(0, usize::saturating_add)
    }

    /// Number of pairs of triangles of two layers that touch or cross, or of one layer with
    /// itself. It looks at the `f32` positions that are drawn, and 0 is a proof as in
    /// [Self::count_body_penetrations].
    pub fn count_layer_intersections(&self, layer: usize, other: usize) -> usize {
        let (positions, triangles) = self.drawn(layer);
        let count = if layer == other {
            contact::count_self_intersections(&positions, triangles)
        } else {
            let (others, other_triangles) = self.drawn(other);
            contact::count_mesh_intersections((&positions, triangles), (&others, other_triangles))
        };
        count.unwrap_or(usize::MAX)
    }

    /// The triangles of a layer with smooth normals, ready to draw. Give the same mesh to
    /// Beauty and Clay. A sheet from [ClothLayer::grid] has texture coordinates from 0 to 1.
    /// The mesh is the middle of the sheet, and shadows may start up to half its thickness
    /// away from it. Fails for a triangle that is folded to a line.
    pub fn layer_mesh(&self, layer: usize, surface_id: u16) -> io::Result<TriangleMesh> {
        let (positions, triangles) = self.drawn(layer);
        let sheet = &self.sheets[layer].layer;
        let mesh = TriangleMesh::new(positions, triangles.to_vec(), surface_id)?
            .with_smooth_normals()
            .with_shadow_offset_limit(0.5 * sheet.fabric.thickness)?;
        if sheet.uvs.is_empty() {
            Ok(mesh)
        } else {
            mesh.with_uvs(sheet.uvs.clone())
        }
    }

    /// The triangles of the body with smooth normals, or `None` without a body.
    pub fn body_mesh(&self, surface_id: u16) -> Option<io::Result<TriangleMesh>> {
        self.body.as_ref().map(|body| {
            let mesh = TriangleMesh::new(body.positions(), body.triangles.clone(), surface_id)?;
            Ok(mesh.with_smooth_normals())
        })
    }

    /// Moves the body to its new place and the sheets with it, by `input.dt`.
    ///
    /// The state stays unchanged to the last bit if the step fails: if a number is not
    /// finite or out of range, if a triangle of the body loses its area, if a target names no
    /// pin, or if the body cannot reach its place within
    /// [LayeredClothConfig::max_iterations], because pins hold a sheet in its way or because
    /// it moves too far for the substeps. It also fails if the iterations end while vertices
    /// are still on their way and a pin is not in its place, and if pins and the body, or
    /// pins and other pins, would meet when all of them move straight and evenly from their
    /// start to where they end. Pins must reach their targets at every substep.
    pub fn step<B: ComputeBackend + ?Sized>(
        &mut self,
        backend: &B,
        input: LayeredClothStep,
    ) -> Result<LayeredClothReport, &'static str> {
        if !input.dt.is_finite() || input.dt < 0.0 {
            return Err("dt must be finite and nonnegative");
        }
        let body_start = self.body_positions();
        let body_end: Vec<DVec3> = match input.body {
            Some(body) => body.iter().map(|p| p.as_dvec3()).collect(),
            None => body_start.to_vec(),
        };
        if body_end.len() != body_start.len() {
            return Err("the body needs one new position per vertex");
        }
        if !body_end.iter().all(|&p| usable(p)) {
            return Err("body positions must be finite and within 64 m");
        }
        if let Some(body) = self.body.as_ref().filter(|_| input.body.is_some()) {
            if !all_have_areas(&body_end, &body.triangles) {
                return Err(FLAT_BODY);
            }
        }
        // Where every pin starts and ends.
        let attached = self.attachments.iter();
        let mut goals: Vec<Option<DVec3>> = vec![None; self.positions.len()];
        for attachment in attached {
            goals[attachment.vertex as usize] = Some(attachment.position(&body_end));
        }
        for target in input.pins {
            let i = self.vertex(target.layer, target.vertex)?;
            if self.inverse_mass[i] != 0.0 {
                return Err("a pin target names a vertex that is not pinned");
            }
            goals[i] = Some(target.position.as_dvec3());
        }
        if !goals.iter().flatten().all(|&p| usable(p)) {
            return Err("pin targets must be finite and within 64 m");
        }
        if input.dt == 0.0 {
            return Ok(LayeredClothReport::default());
        }

        let mut run = Run::new(self, backend, &input, &body_end);
        for substep in 1..=self.config.substeps {
            run.substep(substep, &goals)?;
        }
        run.check_pins()?;
        let finite = |v: &DVec3| v.is_finite();
        if !run.shape.iter().all(|&p| usable(p)) || !run.velocities.iter().all(finite) {
            return Err("the cloth has left the 64 m around the origin");
        }
        let (mut positions, velocities, report) = (run.shape, run.velocities, run.report);
        positions.truncate(velocities.len());
        self.positions = positions;
        self.velocities = velocities;
        if let Some(body) = &mut self.body {
            body.positions = body_end;
        }
        Ok(report)
    }
}

fn usable(p: DVec3) -> bool {
    // Comparisons with NaN are false.
    p.x.abs() <= MAX_COORDINATE && p.y.abs() <= MAX_COORDINATE && p.z.abs() <= MAX_COORDINATE
}

const FLAT_BODY: &str = "a body triangle has no area";

/// The smallest height of a triangle, or `None` if it is a line or a point up to rounding.
fn height([a, b, c]: [DVec3; 3]) -> Option<f64> {
    let longest = (b - a).length().max((c - b).length()).max((a - c).length());
    let height = (b - a).cross(c - a).length() / longest;
    // With repeated corners the height is not a number, and the comparison is false.
    (height > 1e-6 * longest).then_some(height)
}

fn all_have_areas(at: &[DVec3], triangles: &[[u32; 3]]) -> bool {
    let corners = |t: &[u32; 3]| t.map(|i| at[i as usize]);
    triangles.iter().all(|t| height(corners(t)).is_some())
}

/// The mean way of some points, or zero without any.
fn mean_motion(from: &[DVec3], to: &[DVec3]) -> DVec3 {
    let moves = to.iter().zip(from).map(|(&a, &b)| a - b);
    moves.fold(DVec3::ZERO, |sum, m| sum + m) / from.len().max(1) as f64
}

fn rounded(positions: &[DVec3]) -> Vec<Vec3> {
    positions.iter().map(|p| p.as_vec3()).collect()
}

impl Surfaces {
    fn contact_of(&self, a: u32, b: u32) -> Option<&Contact> {
        let owner = |v: u32| self.owner[v as usize] as usize;
        self.contacts[owner(a) * self.sides + owner(b)].as_ref()
    }

    /// The contact of a listed pair.
    fn contact(&self, pair: &Pair) -> Contact {
        let [a, _, _, d] = pair.vertices;
        *self
            .contact_of(a, d)
            .expect("listed pairs belong to surfaces that collide")
    }

    /// The largest gap that a contact keeps free of moves.
    fn widest_floor(&self) -> f64 {
        let floors = self.contacts.iter().flatten().map(|c| c.floor);
        floors.fold(0.0, f64::max)
    }

    /// All pairs that are not proven to be `reach` apart, in a fixed order, each with a
    /// distance that is proven. A distance between points that are only thought to be the
    /// closest ones could be too large, and the pair would be missed.
    fn pairs<B: ComputeBackend + ?Sized>(
        &self,
        backend: &B,
        at: &[DVec3],
        reach: f64,
    ) -> Vec<(Pair, f64)> {
        let bounds = |part: &[u32]| Some(Bounds::of(part.iter().map(|&v| at[v as usize])));
        self.listed(backend, bounds, reach, |pair| {
            let apart = pair.gap(at).apart;
            (apart < reach).then_some(apart)
        })
    }

    /// What `check` finds for the pairs whose boxes are within `reach`, in the order of the
    /// pairs. Vertices, edges and triangles without a box take no part.
    fn listed<B: ComputeBackend + ?Sized, T: Send>(
        &self,
        backend: &B,
        bounds: impl Fn(&[u32]) -> Option<Bounds> + Sync,
        reach: f64,
        check: impl Fn(&Pair) -> Option<T> + Sync,
    ) -> Vec<(Pair, T)> {
        fn tree<const N: usize>(
            parts: &[[u32; N]],
            bounds: impl Fn(&[u32]) -> Option<Bounds>,
        ) -> Tree {
            Tree::new(parts.iter().map(|part| bounds(part)))
        }
        let cloth = (
            tree(&self.cloth_triangles, &bounds),
            tree(&self.cloth_edges, &bounds),
        );
        let body = (
            tree(&self.body_triangles, &bounds),
            tree(&self.body_edges, &bounds),
        );
        let near = |pair: Pair| check(&pair).map(|found| (pair, found));
        // Vertices of the body only look for cloth, because the body ignores itself.
        let faces = map(backend, self.owner.len(), |v| {
            let (mut hits, mut pairs) = (Vec::new(), Vec::new());
            let v = v as u32;
            let Some(query) = bounds(&[v]).map(|b| b.grown(reach)) else {
                return pairs;
            };
            let mut list = |tree: &Tree, triangles: &[[u32; 3]]| {
                tree.query(&query, &mut hits);
                let faces = hits.iter().map(|&i| triangles[i as usize]);
                let faces = faces
                    .filter(|t| !t.contains(&v) && self.contact_of(v, t[0]).is_some())
                    .map(|[a, b, c]| Pair {
                        vertices: [v, a, b, c],
                        split: 1,
                    });
                pairs.extend(faces.filter_map(near));
            };
            list(&cloth.0, &self.cloth_triangles);
            if (v as usize) < self.cloth_vertices {
                list(&body.0, &self.body_triangles);
            }
            pairs
        });
        let edges = map(backend, self.cloth_edges.len(), |i| {
            let (mut hits, mut pairs) = (Vec::new(), Vec::new());
            let edge @ [a, b] = self.cloth_edges[i];
            let Some(query) = bounds(&edge).map(|b| b.grown(reach)) else {
                return pairs;
            };
            let mut list = |tree: &Tree, others: &[[u32; 2]], first: usize| {
                tree.query(&query, &mut hits);
                let later = hits.iter().filter(|&&j| j as usize >= first);
                let found = later
                    .map(|&j| others[j as usize])
                    .filter(|o| !o.contains(&a) && !o.contains(&b))
                    .filter(|o| self.contact_of(a, o[0]).is_some())
                    .map(|[c, d]| Pair {
                        vertices: [a, b, c, d],
                        split: 2,
                    });
                pairs.extend(found.filter_map(near));
            };
            list(&cloth.1, &self.cloth_edges, i + 1);
            list(&body.1, &self.body_edges, 0);
            pairs
        });
        let mut pairs: Vec<_> = faces.into_iter().chain(edges).flatten().collect();
        pairs.sort_unstable_by_key(|&(pair, _)| pair);
        pairs
    }
}

/// How far the four corners of a pair may move against the gap.
#[derive(Debug, Clone, Copy)]
struct Slab {
    /// Unit vector, or zero if no plane was found and the corners have to stay.
    normal: DVec3,
    /// By corner, never negative.
    room: [f64; 4],
}

impl Slab {
    /// For two sides that are too far apart to meet.
    const FREE: Self = Self {
        normal: DVec3::X,
        room: [f64::INFINITY; 4],
    };

    /// Divides the gap of the shape between two sides that want to move by `moves`.
    fn new(pair: &Pair, gap: &Gap, floor: f64, shape: &[DVec3], moves: [DVec3; 4]) -> Self {
        let along = pair.corners(shape).map(|p| gap.normal.dot(p));
        let split = pair.split as usize;
        let (low, high) = slab_ends(&along, pair.split);
        // The slab proves itself, so a poor direction only costs room.
        if gap.normal == DVec3::ZERO || low <= high {
            return Self {
                normal: DVec3::ZERO,
                room: [0.0; 4],
            };
        }
        let free = (low - high - floor).max(0.0);
        // What each corner has before it reaches the gap, and what its side needs of it.
        let mut room = [0.0; 4];
        let mut need = [0.0_f64; 2];
        for i in 0..4 {
            let side = usize::from(i >= split);
            let towards = if side == 0 { -1.0 } else { 1.0 } * gap.normal.dot(moves[i]);
            room[i] = if side == 0 {
                along[i] - low
            } else {
                high - along[i]
            };
            need[side] = need[side].max(towards - room[i]);
        }
        // The side that needs less gets it, up to half. Sharing by need instead would stop a
        // body that has almost arrived in front of a sheet that pushes against it.
        let half = 0.5 * free;
        let first = if need[0] <= need[1] {
            need[0].min(half)
        } else {
            free - need[1].min(half)
        };
        for (i, room) in room.iter_mut().enumerate() {
            *room += if i < split { first } else { free - first };
        }
        Self {
            normal: gap.normal,
            room,
        }
    }

    /// The direction in which a corner approaches the other side, and its room there.
    fn limit(&self, pair: &Pair, corner: usize) -> (DVec3, f64) {
        let sign = if corner < pair.split as usize {
            -1.0
        } else {
            1.0
        };
        (self.normal * sign, self.room[corner])
    }
}

/// The working state of one step.
struct Run<'a, B: ?Sized> {
    world: &'a LayeredClothWorld,
    backend: &'a B,
    /// Duration of a substep.
    h: f64,
    body_start: &'a [DVec3],
    body_end: &'a [DVec3],
    /// Positions of the sheets, then of the body. Nothing crosses in here.
    shape: Vec<DVec3>,
    velocities: Vec<DVec3>,
    /// Pairs near each other when the shape was at `anchors`. Each vertex may move by
    /// `leash` from its anchor before another pair could meet.
    pairs: Vec<Pair>,
    /// A proven lower bound for the distance of each pair at the anchors.
    distances: Vec<f64>,
    anchors: Vec<DVec3>,
    leash: f64,
    /// The pairs of every vertex of the sheets, as `4 * pair + corner`.
    uses: Vec<u32>,
    first_use: Vec<u32>,
    /// Mass times the displacement that each contact gave the first side.
    impulses: Vec<DVec3>,
    stale: bool,
    report: LayeredClothReport,
}

/// The part of the goal that belongs to one sheet.
struct Elastic<'a> {
    sheet: &'a Sheet,
    goal: &'a mut [DVec3],
    start: &'a [DVec3],
    inverse_mass: &'a [f64],
    springs: Vec<f64>,
    hinges: Vec<DVec3>,
}

impl Elastic<'_> {
    /// One sweep over all springs and hinges, there or back.
    fn sweep(&mut self, h: f64, back: bool) {
        let damping = f64::from(self.sheet.layer.fabric.damping) / h;
        let (springs, hinges) = (self.springs.len(), self.hinges.len());
        for k in 0..hinges {
            self.hinge(if back { hinges - 1 - k } else { k }, h, damping);
        }
        for k in 0..springs {
            self.spring(if back { springs - 1 - k } else { k }, h, damping);
        }
    }

    fn spring(&mut self, k: usize, h: f64, damping: f64) {
        let spring = &self.sheet.layer.springs[k];
        let [a, b] = spring.ends.map(|i| i as usize);
        let (wa, wb) = (self.inverse_mass[a], self.inverse_mass[b]);
        let between = self.goal[a] - self.goal[b];
        let length = between.length();
        if wa + wb == 0.0 || length == 0.0 {
            return;
        }
        let normal = between / length;
        let compliance = 1.0 / (spring.stiffness * h * h);
        let moved = normal.dot(between - (self.start[a] - self.start[b]));
        let change = -(length - spring.rest + compliance * self.springs[k] + damping * moved)
            / ((1.0 + damping) * (wa + wb) + compliance);
        self.springs[k] += change;
        self.goal[a] += normal * (wa * change);
        self.goal[b] -= normal * (wb * change);
    }

    fn hinge(&mut self, k: usize, h: f64, damping: f64) {
        let hinge = &self.sheet.layer.hinges[k];
        let vertices = hinge.vertices.map(|i| i as usize);
        let weight: f64 = (0..4)
            .map(|i| self.inverse_mass[vertices[i]] * hinge.weights[i] * hinge.weights[i])
            .sum();
        if weight == 0.0 {
            return;
        }
        let bend = blend(&vertices.map(|i| self.goal[i]), &hinge.weights);
        let before = blend(&vertices.map(|i| self.start[i]), &hinge.weights);
        let compliance = 1.0 / (hinge.stiffness * h * h);
        let change = -(bend + self.hinges[k] * compliance + (bend - before) * damping)
            / ((1.0 + damping) * weight + compliance);
        self.hinges[k] += change;
        for (i, c) in vertices.into_iter().zip(hinge.weights) {
            self.goal[i] += change * (self.inverse_mass[i] * c);
        }
    }
}

impl<'a, B: ComputeBackend + ?Sized> Run<'a, B> {
    fn new(
        world: &'a LayeredClothWorld,
        backend: &'a B,
        input: &LayeredClothStep,
        body_end: &'a [DVec3],
    ) -> Self {
        Self {
            world,
            backend,
            h: f64::from(input.dt) / f64::from(world.config.substeps),
            body_start: world.body_positions(),
            body_end,
            shape: world.with_body(world.body_positions()),
            velocities: world.velocities.clone(),
            pairs: Vec::new(),
            distances: Vec::new(),
            anchors: Vec::new(),
            leash: 0.0,
            uses: Vec::new(),
            first_use: Vec::new(),
            impulses: Vec::new(),
            stale: true,
            report: LayeredClothReport::default(),
        }
    }

    /// Positions of the body after a part of the step.
    fn body_at(&self, substep: u32) -> Vec<DVec3> {
        if substep == self.world.config.substeps {
            return self.body_end.to_vec();
        }
        let part = f64::from(substep) / f64::from(self.world.config.substeps);
        let ends = self.body_start.iter().zip(self.body_end);
        ends.map(|(&a, &b)| a + (b - a) * part).collect()
    }

    fn substep(&mut self, substep: u32, goals: &[Option<DVec3>]) -> Result<(), &'static str> {
        let world = self.world;
        let cloth = world.positions.len();
        let start = self.shape.clone();
        let body = self.body_at(substep);
        let collider = world.body.as_ref();
        if collider.is_some_and(|b| !all_have_areas(&body, &b.triangles)) {
            return Err(FLAT_BODY);
        }
        let mut goal = self.predict(&start[..cloth]);
        let part = f64::from(substep) / f64::from(world.config.substeps);
        for (i, target) in goals.iter().enumerate() {
            if world.inverse_mass[i] == 0.0 {
                let from = world.positions[i];
                goal[i] = match *target {
                    // The sum below would only come close to it.
                    Some(to) if substep == world.config.substeps => to,
                    Some(to) => from + (to - from) * part,
                    None => from,
                };
            }
        }
        if !goal.iter().all(|&p| usable(p)) {
            return Err("the cloth has left the 64 m around the origin");
        }
        goal.extend_from_slice(&body);

        self.carry(&goal);
        let body_from = self.shape[cloth..].to_vec();
        let mut progress = if body_from == body { 1.0 } else { 0.0 };

        let mut multipliers: Vec<_> = world
            .sheets
            .iter()
            .map(|s| {
                let (springs, hinges) = (s.layer.springs.len(), s.layer.hinges.len());
                (vec![0.0; springs], vec![DVec3::ZERO; hinges])
            })
            .collect();
        self.impulses.fill(DVec3::ZERO);
        for iteration in 0.. {
            if iteration >= world.config.iterations && progress == 1.0 && !self.stale {
                break;
            }
            if iteration >= world.config.max_iterations {
                if progress < 1.0 {
                    return Err("the cloth left no room for the motion of the body");
                }
                // Some vertices are still on their way. A free one may arrive later, but a
                // pin has to be where it was told to be.
                let mut pins = (0..cloth).filter(|&v| world.inverse_mass[v] == 0.0);
                if pins.any(|v| self.shape[v] != goal[v]) {
                    return Err("a pin did not reach its place within the iterations");
                }
                break;
            }
            self.report.iterations += 1;
            if self.stale {
                self.search(&goal);
            }
            // While the sheets are in the way of the body, tension and inertia wait and only
            // contact acts, so that nothing pulls against the way out.
            let clearing = iteration >= world.config.iterations && progress < 1.0;
            if clearing {
                for v in (0..cloth).filter(|&v| world.inverse_mass[v] > 0.0) {
                    goal[v] = self.shape[v];
                }
                self.impulses.fill(DVec3::ZERO);
            }
            // Most pairs are far apart and need no closest points.
            let travel = self.travel(|v| {
                if clearing {
                    (goal[v] - self.shape[v]).length()
                } else {
                    0.0
                }
            });
            let gaps = map(self.backend, self.pairs.len(), |i| {
                let distance = self.world.surfaces.contact(&self.pairs[i]).distance;
                let near = self.impulses[i] != DVec3::ZERO || self.least(i, &travel) < distance;
                near.then(|| self.pairs[i].gap(&self.shape))
            });
            if clearing {
                for _ in 0..CLEARING_SWEEPS {
                    self.touch(&gaps, &mut goal, None);
                }
            } else {
                self.sweep(&mut goal, &start, &mut multipliers, iteration % 2 == 1);
                self.touch(&gaps, &mut goal, Some(&start));
            }
            self.follow(&gaps, &goal, (&body_from, &body), &mut progress);
        }

        let ends = self.shape.iter().zip(&start);
        for (v, (&now, &before)) in self.velocities.iter_mut().zip(ends) {
            *v = (now - before) / self.h;
        }
        let lag = |i: usize| (self.shape[i] - goal[i]).length();
        let pins = (0..cloth).filter(|&i| world.inverse_mass[i] == 0.0);
        self.report.pin_error = pins.map(lag).fold(0.0, f64::max) as f32;
        if f64::from(self.report.pin_error) > SLACK {
            return Err("cloth contact prevented a pin from reaching its target");
        }
        Ok(())
    }

    /// Fails if pins have passed through the body or through other pins. The iterations move
    /// the shape without crossings, but not at an even speed: a pin could wait until the
    /// body has gone by. So the straight and even way of each pin, from its start to where it
    /// is now, has to be clear while the body and the other pins are on theirs.
    fn check_pins(&self) -> Result<(), &'static str> {
        let world = self.world;
        let cloth = world.positions.len();
        let prescribed = |v: usize| v >= cloth || world.inverse_mass[v] == 0.0;
        let from = world.with_body(self.body_start);
        if !(0..cloth).any(prescribed)
            || (0..from.len()).all(|v| !prescribed(v) || from[v] == self.shape[v])
        {
            return Ok(());
        }
        // Seen from the body, pins that go along with it have short ways and small boxes.
        let mean = mean_motion(self.body_start, self.body_end);
        let to: Vec<_> = self.shape.iter().map(|&p| p - mean).collect();
        let bounds = |part: &[u32]| {
            let part = || part.iter().map(|&v| v as usize);
            let ends = part().flat_map(|v| [from[v], to[v]]);
            part().all(prescribed).then(|| Bounds::of(ends))
        };
        let met = world.surfaces.listed(
            self.backend,
            bounds,
            world.surfaces.widest_floor(),
            |pair| {
                let (a, b) = (pair.corners(&from), pair.corners(&to));
                (meet(&a, &b, pair.split)
                    || contact::breaches(a, b, pair.split, world.surfaces.contact(pair).floor))
                .then_some(())
            },
        );
        if met.is_empty() {
            Ok(())
        } else {
            Err("the way of a pin leads through the body or through other pins")
        }
    }

    /// Moves the body and the sheets near its path by the mean motion of the body, so that
    /// only the rest of it has to be resolved.
    fn carry(&mut self, goal: &[DVec3]) {
        let world = self.world;
        let cloth = world.positions.len();
        let (sheets, body) = self.shape.split_at(cloth);
        let ends = &goal[cloth..];
        if body == ends {
            return;
        }
        let carry = mean_motion(body, ends);

        // Whatever moves stays within the box around its start and its end. A sheet that no
        // such box meets can stay behind, and one that is met comes along with its own box.
        // The ways of the pins count as well, because a body that is at its end at once would
        // never meet a pin that crosses its path.
        let reach = world.surfaces.reach;
        let bounds = |points: &[DVec3]| Bounds::of(points.iter().copied());
        let along = |points: &[DVec3]| {
            let shifted = points.iter().map(|&p| p + carry);
            bounds(points).union(Bounds::of(shifted))
        };
        let path = along(body).union(bounds(ends));
        let mut paths = vec![path.grown(reach)];
        let mut taken = vec![false; world.sheets.len()];
        let mut next = 0;
        while let Some(&path) = paths.get(next) {
            for (sheet, taken) in world.sheets.iter().zip(&mut taken) {
                let here = &sheets[sheet.range.clone()];
                let pins = sheet.range.clone();
                let pins = pins.filter(|&v| world.inverse_mass[v] == 0.0);
                let pins = Bounds::of(pins.map(|v| goal[v]));
                if !*taken && bounds(here).union(pins).meets(&path) {
                    *taken = true;
                    paths.push(along(here).union(pins).grown(reach));
                }
            }
            next += 1;
        }
        if !taken.contains(&true) {
            // Nothing is in the way, so the body arrives at once.
            self.shape[cloth..].copy_from_slice(ends);
            self.stale = true;
            return;
        }

        let ranges = || {
            let sheets = world.sheets.iter().zip(&taken);
            sheets.filter(|s| *s.1).map(|s| s.0.range.clone())
        };
        // A pin that does not follow the body would have to come all the way back, and could
        // be kept from it.
        let mut pins = ranges().flatten().filter(|&v| world.inverse_mass[v] == 0.0);
        if pins.any(|v| {
            let way = goal[v] - self.shape[v];
            (way - carry).length_squared() > way.length_squared()
        }) {
            return;
        }
        for i in ranges().flatten().chain(cloth..self.shape.len()) {
            self.shape[i] += carry;
        }
        if taken.contains(&false) {
            self.stale = true;
        } else {
            self.anchors.iter_mut().for_each(|p| *p += carry);
        }
    }

    /// How far every vertex may be from its anchor after another move of a given length.
    fn travel(&self, more: impl Fn(usize) -> f64) -> Vec<f64> {
        let ways = self.shape.iter().zip(&self.anchors).enumerate();
        ways.map(|(v, (&now, &anchor))| (now - anchor).length() + more(v))
            .collect()
    }

    /// A lower bound for the distance of a pair on all of the way. A point of a side moves no
    /// farther than the corner of that side that moves most.
    fn least(&self, pair: usize, travel: &[f64]) -> f64 {
        let Pair { vertices, split } = self.pairs[pair];
        let most = |side: &[u32]| side.iter().fold(0.0_f64, |m, &v| m.max(travel[v as usize]));
        let (a, b) = vertices.split_at(split as usize);
        self.distances[pair] - most(a) - most(b)
    }

    /// Where the free vertices would go without any contact or tension.
    fn predict(&self, start: &[DVec3]) -> Vec<DVec3> {
        let config = &self.world.config;
        let gravity = config.gravity.as_dvec3();
        let air = config.air_velocity.as_dvec3();
        let mut goal = Vec::with_capacity(self.shape.len());
        for sheet in &self.world.sheets {
            let drag = f64::from(config.air_density) * f64::from(sheet.layer.fabric.drag);
            // A third of the area of the triangles around each vertex, with its direction.
            let mut areas = vec![DVec3::ZERO; sheet.range.len()];
            let here = &start[sheet.range.clone()];
            if drag > 0.0 {
                for triangle in &sheet.layer.triangles {
                    let [a, b, c] = triangle.map(|i| here[i as usize]);
                    let area = (b - a).cross(c - a) / 6.0;
                    triangle.iter().for_each(|&i| areas[i as usize] += area);
                }
            }
            for (i, area) in sheet.range.clone().zip(areas) {
                let mut v = self.velocities[i];
                let size = area.length();
                if size > 0.0 {
                    let normal = area / size;
                    let speed = normal.dot(v - air);
                    let rate =
                        0.5 * drag * size * speed.abs() * self.h * self.world.inverse_mass[i];
                    v -= normal * (speed * rate / (1.0 + rate));
                }
                goal.push(start[i] + (v + gravity * self.h) * self.h);
            }
        }
        goal
    }

    /// Lists the pairs near the shape again and keeps the impulses of those listed before.
    fn search(&mut self, goal: &[DVec3]) {
        let surfaces = &self.world.surfaces;
        let ways = goal.iter().zip(&self.shape);
        let longest = ways
            .map(|(a, b)| (*a - *b).length_squared())
            .fold(0.0, f64::max)
            .sqrt();
        let reach = (surfaces.reach + 2.0 * longest).min(2.0 * surfaces.reach);
        let found = surfaces.pairs(self.backend, &self.shape, reach);
        let (pairs, distances): (Vec<_>, Vec<_>) = found.into_iter().unzip();
        let impulse = |pair: &Pair| match self.pairs.binary_search(pair) {
            Ok(i) => self.impulses[i],
            Err(_) => DVec3::ZERO,
        };
        self.impulses = pairs.iter().map(impulse).collect();
        self.pairs = pairs;
        self.distances = distances;
        self.anchors.clone_from(&self.shape);
        self.leash = 0.5 * (reach - surfaces.widest_floor());
        self.stale = false;

        // Sort the corners of all pairs by vertex.
        let cloth = self.velocities.len();
        self.first_use.clear();
        self.first_use.resize(cloth + 1, 0);
        for &v in self.pairs.iter().flat_map(|p| &p.vertices) {
            if (v as usize) < cloth {
                self.first_use[v as usize + 1] += 1;
            }
        }
        for v in 0..cloth {
            self.first_use[v + 1] += self.first_use[v];
        }
        let mut next = self.first_use.clone();
        self.uses.clear();
        self.uses.resize(self.first_use[cloth] as usize, 0);
        for (i, &v) in (0_u32..).zip(self.pairs.iter().flat_map(|p| &p.vertices)) {
            if (v as usize) < cloth {
                self.uses[next[v as usize] as usize] = i;
                next[v as usize] += 1;
            }
        }
        self.report.searches += 1;
        self.report.pairs = self.report.pairs.max(self.pairs.len());
    }

    /// Stretch and bending of all sheets. They do not share vertices.
    fn sweep(
        &self,
        goal: &mut [DVec3],
        start: &[DVec3],
        multipliers: &mut [(Vec<f64>, Vec<DVec3>)],
        back: bool,
    ) {
        let mut rest = goal;
        let mut parts = Vec::with_capacity(multipliers.len());
        for (sheet, (springs, hinges)) in self.world.sheets.iter().zip(multipliers.iter_mut()) {
            let (own, others) = rest.split_at_mut(sheet.range.len());
            rest = others;
            parts.push(Elastic {
                sheet,
                goal: own,
                start: &start[sheet.range.clone()],
                inverse_mass: &self.world.inverse_mass[sheet.range.clone()],
                springs: std::mem::take(springs),
                hinges: std::mem::take(hinges),
            });
        }
        let kernel = |_: usize, part: &mut Elastic| {
            part.sweep(self.h, back);
            Ok::<_, std::convert::Infallible>(())
        };
        let Ok(()) = if self.velocities.len() < 1024 {
            parts
                .iter_mut()
                .enumerate()
                .try_for_each(|(i, part)| kernel(i, part))
        } else {
            self.backend.try_for_each_mut(&mut parts, kernel)
        };
        for (part, to) in parts.into_iter().zip(multipliers) {
            *to = (part.springs, part.hinges);
        }
    }

    /// Contact and friction between the goals, along the gaps of the shape, pair by pair.
    /// Without the positions at the start, surfaces part at once and without friction.
    fn touch(&mut self, gaps: &[Option<Gap>], goal: &mut [DVec3], start: Option<&[DVec3]>) {
        let masses = &self.world.inverse_mass;
        for ((pair, gap), impulse) in self.pairs.iter().zip(gaps).zip(&mut self.impulses) {
            let Some(gap) = gap else { continue };
            let n = gap.normal;
            let contact = self.world.surfaces.contact(pair);
            let along = n.dot(blend(&pair.corners(goal), &gap.weights));
            if *impulse == DVec3::ZERO && along >= contact.distance {
                continue;
            }
            let weight: f64 = pair
                .vertices
                .iter()
                .zip(gap.weights)
                .map(|(&v, c)| masses[v as usize] * c * c)
                .sum();
            if weight == 0.0 {
                continue;
            }
            let old = *impulse;
            let push = |distance: f64| (old.dot(n).max(0.0) + (distance - along) / weight).max(0.0);
            let new = if let Some(start) = start {
                // Surfaces that start too close separate at a limited speed.
                let before = blend(&pair.corners(start), &gap.weights);
                let least = n.dot(before).max(contact.floor) + RECOVERY * self.h;
                let push = push(contact.distance.min(least));
                // Stop all sliding if friction can, otherwise use what it has.
                let moved = blend(&pair.corners(goal), &gap.weights) - before;
                let slip = moved - n * n.dot(moved);
                let drag = old - n * old.dot(n) - slip / weight;
                let (size, most) = (drag.length(), contact.friction * push);
                let drag = if size > most {
                    drag * (most / size)
                } else {
                    drag
                };
                n * push + drag
            } else {
                n * push(contact.distance)
            };
            let change = new - old;
            *impulse = new;
            for (&v, c) in pair.vertices.iter().zip(gap.weights) {
                goal[v as usize] += change * (masses[v as usize] * c);
            }
        }
    }

    /// Moves the shape towards the goal and the body towards its place without letting any
    /// two surfaces meet.
    fn follow(
        &mut self,
        gaps: &[Option<Gap>],
        goal: &[DVec3],
        (body_from, body_to): (&[DVec3], &[DVec3]),
        progress: &mut f64,
    ) {
        let cloth = self.velocities.len();
        let moves: Vec<DVec3> = (goal.iter().zip(&self.shape))
            .map(|(&to, &from)| to - from)
            .collect();
        let travel = self.travel(|v| moves[v].length());
        let slabs = map(self.backend, self.pairs.len(), |i| {
            let pair = &self.pairs[i];
            let floor = self.world.surfaces.contact(pair).floor;
            if self.least(i, &travel) > 2.0 * floor {
                return Slab::FREE;
            }
            let gap = gaps[i].unwrap_or_else(|| pair.gap(&self.shape));
            Slab::new(pair, &gap, floor, &self.shape, pair.corners(&moves))
        });

        let moved = map(self.backend, cloth, |v| {
            let uses = self.first_use[v] as usize..self.first_use[v + 1] as usize;
            let limits = self.uses[uses].iter().map(|&i| {
                let i = i as usize;
                slabs[i / 4].limit(&self.pairs[i / 4], i % 4)
            });
            let step = truncate(moves[v], limits);
            let (step, short) = on_leash(self.shape[v] - self.anchors[v], step, self.leash);
            (step, short, short || step != moves[v])
        });
        let mut stale = moved.iter().any(|m| m.1);
        self.report.truncated_moves += moved.iter().filter(|m| m.2).count();

        if *progress < 1.0 {
            // One factor for the whole body, so that it keeps to its path.
            let mut part = 1.0_f64;
            for (pair, slab) in self.pairs.iter().zip(&slabs) {
                for corner in 0..4 {
                    let v = pair.vertices[corner] as usize;
                    if v >= cloth {
                        let (towards, room) = slab.limit(pair, corner);
                        let way = towards.dot(moves[v]);
                        if towards == DVec3::ZERO && moves[v] != DVec3::ZERO {
                            part = 0.0;
                        } else if way > room + SLACK {
                            part = part.min(room / way);
                        }
                    }
                }
            }
            for ((&way, &now), &anchor) in
                moves.iter().zip(&self.shape).zip(&self.anchors).skip(cloth)
            {
                let (step, short) = on_leash(now - anchor, way, self.leash);
                if short {
                    stale = true;
                    part = part.min(step.length() / way.length());
                }
            }
            *progress = if part >= 1.0 {
                1.0
            } else {
                // Rounding must not end the motion early.
                (*progress + part * (1.0 - *progress)).min(1.0 - f64::EPSILON)
            };
            let body = body_from.iter().zip(body_to);
            for (p, (&from, &to)) in self.shape[cloth..].iter_mut().zip(body) {
                *p = if *progress == 1.0 {
                    to
                } else {
                    from + (to - from) * *progress
                };
            }
        }
        for ((p, (step, _, cut)), &to) in self.shape.iter_mut().zip(moved).zip(goal) {
            // Exactly there, so that a pin does not drift by rounding.
            *p = if cut { *p + step } else { to };
        }
        self.stale = stale;
    }
}

/// Bends and shortens a move until it keeps to all its limits.
fn truncate(mut step: DVec3, limits: impl Iterator<Item = (DVec3, f64)> + Clone) -> DVec3 {
    for pass in 0..PASSES {
        // Where planes meet at an angle, exact corrections only come closer to the answer. Going
        // past each plane after the first passes reaches it.
        let reach = if pass < 4 { 1.0 } else { 1.8 };
        let mut clear = true;
        for (towards, room) in limits.clone() {
            if towards == DVec3::ZERO {
                return DVec3::ZERO;
            }
            let over = towards.dot(step) - room;
            if over > SLACK {
                step -= towards * (reach * over);
                clear = false;
            }
        }
        if clear {
            return step;
        }
    }
    // No way out was found, so stay on the line to the last try.
    let mut part = 1.0_f64;
    for (towards, room) in limits {
        let way = towards.dot(step);
        if way > room + SLACK {
            part = part.min(room / way);
        }
    }
    step * part
}

/// Shortens a step so that it ends within `leash` of the anchor. Also tells whether it did.
fn on_leash(offset: DVec3, step: DVec3, leash: f64) -> (DVec3, bool) {
    if (offset + step).length_squared() <= leash * leash {
        return (step, false);
    }
    // The positive root of |offset + t step| = leash. The offset is within the leash, up to
    // rounding.
    let (a, b) = (step.length_squared(), offset.dot(step));
    let c = (offset.length_squared() - leash * leash).min(0.0);
    let root = (b * b - a * c).sqrt();
    let t = if b > 0.0 {
        -c / (b + root)
    } else {
        (root - b) / a
    };
    (step * t.clamp(0.0, 1.0), true)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_body_only_jumps_to_its_end_if_no_pin_goes_through_its_way() {
        let body = [DVec3::ZERO, DVec3::X, DVec3::Z];
        let sheet = body.map(|p| (p + DVec3::X + DVec3::Z) / 8.0 - DVec3::Y);
        let drawn = sheet.map(|p| p.as_vec3());
        let mut layer =
            ClothLayer::from_mesh(&drawn, &drawn, vec![[0, 1, 2]], Fabric::COTTON).unwrap();
        (0..3).for_each(|vertex| layer.pin(vertex));
        let start = rounded(&body.map(|p| p - DVec3::X));
        let collider = BodyCollider::new(&start, vec![[0, 1, 2]]).unwrap();
        let config = LayeredClothConfig::default();
        let world = LayeredClothWorld::new(config, vec![layer], Some(collider)).unwrap();
        let end = body.map(|p| p + DVec3::X);
        let input = LayeredClothStep {
            dt: 0.1,
            body: None,
            pins: &[],
        };
        for (rise, jumps) in [(0.0, true), (0.5, true), (2.0, false)] {
            let mut run = Run::new(&world, &crate::backend::CpuRayonBackend, &input, &end);
            let goal = [sheet.map(|p| p + DVec3::Y * rise), end].concat();
            run.carry(&goal);
            assert_eq!(run.shape[..3], sheet);
            assert_eq!(run.shape[3..] == end, jumps, "{rise}");
        }
    }

    #[test]
    fn a_move_bends_around_planes_that_meet_at_a_sharp_angle() {
        // Both planes are in reach at once and leave a narrow wedge that opens along x.
        let tilt = DVec3::new(-0.1, 1.0, 0.0).normalize();
        let limits = [(tilt, 0.0), (DVec3::new(tilt.x, -tilt.y, 0.0), 0.0)];
        for step in [
            DVec3::new(0.02, 1.0, 0.3),
            DVec3::new(0.02, -1.0, 0.3),
            DVec3::new(-0.05, 0.4, 0.3),
        ] {
            let kept = truncate(step, limits.into_iter());
            for (towards, room) in limits {
                assert!(towards.dot(kept) <= room + SLACK, "{step} {kept}");
            }
            // The way along both planes stays open.
            assert!((kept.z - 0.3).abs() < 1e-12, "{step} {kept}");
        }
        let free = DVec3::new(1.0, 0.05, 0.0);
        assert_eq!(truncate(free, limits.into_iter()), free);
    }

    #[test]
    fn a_move_without_a_way_out_stops_short() {
        let limits = [(DVec3::Y, 0.25), (DVec3::NEG_Y, -0.5)];
        let kept = truncate(DVec3::new(1.0, 2.0, 0.0), limits.into_iter());
        assert!(kept.y <= 0.25 + SLACK, "{kept}");
        let shut = [(DVec3::ZERO, 0.0)];
        assert_eq!(truncate(DVec3::X, shut.into_iter()), DVec3::ZERO);
    }

    #[test]
    fn a_leash_ends_a_move_on_its_sphere() {
        let (offset, leash) = (DVec3::new(0.6, 0.0, 0.0), 1.0);
        for step in [DVec3::X, DVec3::NEG_X * 4.0, DVec3::new(-0.1, 3.0, 0.5)] {
            let (kept, short) = on_leash(offset, step, leash);
            assert!(short);
            assert!(((offset + kept).length() - leash).abs() < 1e-12);
            assert!(kept.cross(step).length() < 1e-12 && kept.dot(step) > 0.0);
        }
        assert!(!on_leash(offset, DVec3::Y * 0.5, leash).1);
    }
}
