//! Water balloons: a closed rubber membrane around an incompressible fluid.
//!
//! The membrane is a subdivided icosahedron of linear triangles. Each triangle stores the
//! plane stress energy of an incompressible neo-Hookean sheet,
//! `μ h₀ / 2 · (λ₁² + λ₂² + 1/(λ₁λ₂)² − 3)` per natural area, with the principal
//! stretches `λ₁`, `λ₂`. A thin sheet cannot carry compression, so where one direction
//! would be compressed the energy is that of uniaxial tension, which is zero for a slack
//! triangle (tension field theory). There is no bending stiffness and no strain
//! stiffening. A uniformly inflated sphere therefore follows
//! `P = 2 μ (h₀/r₀) (λ⁻¹ − λ⁻⁷)`, with its pressure peak at `λ = 7^(1/6)`.
//!
//! # The water
//!
//! The water has no degrees of freedom of its own. Its volume is held at the filled value
//! and its mass is lumped on the vertices in proportion to their natural area, like the
//! mass of the membrane. Its weight reaches the membrane as a pressure that grows with
//! depth below the centre, `ρ (g − a)` per metre, where `a` is the acceleration of the
//! balloon as a whole. A balloon in free fall therefore has no pressure gradient and a
//! resting one has the hydrostatic one. This cannot show eddies, sloshing or surface waves
//! inside, spray, or the lag of the water behind the skin. The lumped mass also has the
//! moment of inertia of a shell, not of a full ball.
//!
//! # Time stepping
//!
//! Symplectic Euler substeps with a projection of the volume along its gradient at the
//! start of the substep. Elastic forces, damping and the volume constraint keep the linear
//! and the angular momentum, up to rounding. [Balloon::step_with] takes as many substeps
//! as the stiffest free vertex needs. While the balloon is intact that includes its
//! damping. The skin alone is so light that its damping is capped per substep instead, so
//! a ruptured skin is damped less than [Membrane::damping] says.
//!
//! # Rupture
//!
//! When the larger principal stretch of a triangle exceeds [Membrane::break_stretch], four
//! cracks start at a corner of the most stretched triangle, ties going to the lowest
//! index. They run along edges, roughly on two great circles at right angles, the first
//! one across the direction of the largest stretch, and stop short of the opposite side,
//! so the skin stays in one piece. The pressure is lost at once, the water is no longer
//! part of the balloon (see [Balloon::water_points]) and the membrane retracts alone.
//! There is no second seed, no branching and no air.
//!
//! The solver uses only `+ - * /` and `sqrt` apart from the initial mesh, which IEEE 754
//! rounds exactly. Its output bits do not depend on the thread count.

use std::collections::HashMap;

use glam::{DVec3, Vec3};

use crate::backend::ComputeBackend;
use crate::math::Vec3SoA;
use crate::sdf::{checked_normal, SdfSample};

/// Density of the water in kg/m³.
const WATER_DENSITY: f32 = 1000.0;
/// Finest mesh, with 40,962 vertices.
const MAX_SUBDIVISIONS: u32 = 6;
/// Smaller meshes run on the calling thread, where waking workers costs more than it saves.
const PARALLEL_TRIANGLES: usize = 4096;
const BLOCK: usize = 512;
const MAX_SUBSTEPS: u64 = 1 << 20;
const MAX_POINTS: usize = 1 << 24;
/// Time over which the acceleration used for the pressure gradient is averaged, in s.
/// Without it, one hard contact would feed back into the next substep.
const ACCELERATION_TIME: f32 = 2e-3;
/// A crack arm stops where it gets this close to the point opposite the seed, as a cosine.
const ARM_END: f32 = -0.8;

/// Physical properties of a balloon skin in SI units, independent of the mesh.
///
/// ```
/// use symplect3d::balloon::Membrane;
///
/// let weak = Membrane { break_stretch: 3.0, ..Membrane::NATURAL_RUBBER };
/// assert!(weak.shear_modulus == Membrane::NATURAL_RUBBER.shear_modulus);
/// ```
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Membrane {
    /// Radius of the unstretched sphere in m.
    pub radius: f32,
    /// Unstretched thickness in m.
    pub thickness: f32,
    /// Shear modulus `μ` in Pa.
    pub shear_modulus: f32,
    /// Density of the skin in kg/m³.
    pub density: f32,
    /// Largest principal stretch that the skin survives.
    pub break_stretch: f32,
    /// Internal friction as a time in seconds. It damps the change of edge lengths.
    pub damping: f32,
    /// Coulomb friction coefficient against colliders.
    pub friction: f32,
}

impl Membrane {
    /// A small natural latex balloon. Representative values, not measurements of a
    /// particular product.
    pub const NATURAL_RUBBER: Self = Self {
        radius: 0.025,
        thickness: 0.25e-3,
        shear_modulus: 0.4e6,
        density: 930.0,
        break_stretch: 6.0,
        damping: 1e-3,
        friction: 0.6,
    };

    fn validate(&self) -> Result<(), &'static str> {
        let positive = [
            self.radius,
            self.thickness,
            self.shear_modulus,
            self.density,
            self.break_stretch,
        ];
        let nonnegative = [self.damping, self.friction];
        if positive.iter().all(|v| v.is_finite() && *v > 0.0)
            && nonnegative.iter().all(|v| v.is_finite() && *v >= 0.0)
        {
            Ok(())
        } else {
            Err("membrane needs finite positive size, stiffness, density and break stretch")
        }
    }
}

/// Time step and environment of [Balloon::step_with]. The default is one frame at 30 fps.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct BalloonStep {
    /// Duration of the whole step in seconds.
    pub dt: f32,
    /// Least number of substeps within `dt`. The solver takes more where stability asks
    /// for it.
    pub substeps: u32,
    /// Gravity in m/s².
    pub gravity: Vec3,
    /// Speed of a crack tip along the stretched skin in m/s. The default, 50 m/s, is about
    /// the speed of transverse waves `λ √(μ/ρ · (1 − λ⁻⁶))` in [Membrane::NATURAL_RUBBER]
    /// at a stretch of 2.5, the natural limit for a crack in a sheet under tension. Dry
    /// latex balloons stretched far enough to harden reach about 570 m/s (Moulinet and
    /// Adda-Bedia, Phys. Rev. Lett. 115, 184301, 2015), which a neo-Hookean skin cannot
    /// describe.
    pub crack_speed: f32,
}

impl Default for BalloonStep {
    fn default() -> Self {
        Self {
            dt: 1.0 / 30.0,
            substeps: 1,
            gravity: Vec3::NEG_Y * 9.81,
            crack_speed: 50.0,
        }
    }
}

/// A parcel of the released water. See [Balloon::water_points].
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct WaterPoint {
    /// In m.
    pub position: Vec3,
    /// In m/s.
    pub velocity: Vec3,
    /// In m³.
    pub volume: f32,
}

/// Natural shape of a triangle.
#[derive(Debug, Clone, Copy)]
struct Rest {
    /// Entries 00, 01 and 11 of the inverse of its two edges in its own plane.
    inverse: [f32; 3],
    area: f32,
}

#[derive(Debug, Clone, Copy, Default)]
struct Element {
    force: [Vec3; 3],
    /// Cross product of two edges, twice the area times the outward normal.
    cross: Vec3,
    /// Square of the larger principal stretch.
    stretch2: f32,
}

/// The mesh and water at the moment of rupture.
#[derive(Debug, Clone)]
struct Released {
    positions: Vec<Vec3>,
    velocities: Vec<Vec3>,
    water_mass: Vec<f32>,
    triangles: Vec<[u32; 3]>,
}

#[derive(Debug, Clone)]
struct Tear {
    released: Released,
    /// Edges to cut as a triangle, its local edge and the time after the rupture, in
    /// order of time.
    cuts: Vec<(usize, usize, f32)>,
    next: usize,
    age: f32,
}

/// A closed membrane filled with water.
///
/// ```
/// use symplect3d::backend::CpuRayonBackend;
/// use symplect3d::balloon::{Balloon, BalloonStep, Membrane};
/// use symplect3d::glam::Vec3;
/// use symplect3d::sdf::SdfSample;
///
/// // Drop a water balloon on the floor.
/// let skin = Membrane::NATURAL_RUBBER;
/// let mut balloon = Balloon::new(skin, 2, Vec3::Y * 0.1, 2.0)?;
/// let floor = |p: Vec3| SdfSample::new(p.y, 1);
/// for _ in 0..3 {
///     balloon.step_with(&CpuRayonBackend::new(), BalloonStep::default(), floor)?;
/// }
/// assert!((balloon.volume() / balloon.water_volume() - 1.0).abs() < 0.005);
/// assert!(!balloon.is_ruptured());
/// # Ok::<(), &'static str>(())
/// ```
#[derive(Debug, Clone)]
pub struct Balloon {
    /// Vertex positions in m. Keep them within about 10 m of the origin, where `f32` still
    /// resolves the motion of one substep. A rupture appends vertices.
    pub positions: Vec3SoA,
    pub velocities: Vec3SoA,
    membrane: Membrane,
    triangles: Vec<[u32; 3]>,
    rest: Vec<Rest>,
    skin_mass: Vec<f32>,
    water_mass: Vec<f32>,
    pinned: Vec<bool>,
    /// Vertices on the natural unit sphere, to lay out cracks.
    unit: Vec<Vec3>,
    /// Flags of the edges opposite each corner.
    cut: Vec<[bool; 3]>,
    water_volume: f64,
    pressure: f32,
    contact_force: Vec3,
    acceleration: Option<Vec3>,
    tear: Option<Tear>,
}

impl Balloon {
    /// A spherical balloon of radius `stretch * membrane.radius` around `centre`, filled
    /// with water at that size and at rest. The mesh is an icosahedron split `subdivisions`
    /// times, at most 6: 12, 42, 162, 642, 2562, 10242 or 40962 vertices.
    pub fn new(
        membrane: Membrane,
        subdivisions: u32,
        centre: Vec3,
        stretch: f32,
    ) -> Result<Self, &'static str> {
        membrane.validate()?;
        if subdivisions > MAX_SUBDIVISIONS {
            return Err("balloon takes at most 6 subdivisions");
        }
        if !centre.is_finite() || !stretch.is_finite() || stretch <= 0.0 {
            return Err("balloon centre must be finite and stretch positive");
        }
        let (unit, triangles) = icosphere(subdivisions);
        let mut rest = Vec::with_capacity(triangles.len());
        let mut skin_mass = vec![0.0_f32; unit.len()];
        let mut area_share = vec![0.0_f32; unit.len()];
        for t in &triangles {
            let [a, b, c] = t.map(|i| unit[i as usize] * membrane.radius);
            let (e1, e2) = (b - a, c - a);
            let x1 = e1.length();
            let x2 = e2.dot(e1) / x1;
            let y2 = e1.cross(e2).length() / x1;
            let area = 0.5 * x1 * y2;
            let inverse = [1.0 / x1, -x2 / (x1 * y2), 1.0 / y2];
            if !(area > 0.0 && inverse.iter().all(|v| v.is_finite())) {
                return Err("balloon triangles out of range");
            }
            rest.push(Rest { inverse, area });
            for &i in t {
                area_share[i as usize] += area / 3.0;
            }
        }
        let mut positions = Vec3SoA::with_capacity(unit.len());
        let mut velocities = Vec3SoA::with_capacity(unit.len());
        for (i, &u) in unit.iter().enumerate() {
            let p = centre + u * (membrane.radius * stretch);
            if !p.is_finite() {
                return Err("balloon placement must be finite");
            }
            positions.push(p);
            velocities.push(Vec3::ZERO);
            skin_mass[i] = membrane.density * membrane.thickness * area_share[i];
        }
        let mut balloon = Self {
            cut: vec![[false; 3]; triangles.len()],
            pinned: vec![false; unit.len()],
            water_mass: Vec::new(),
            positions,
            velocities,
            membrane,
            triangles,
            rest,
            skin_mass,
            unit,
            water_volume: 0.0,
            pressure: 0.0,
            contact_force: Vec3::ZERO,
            acceleration: None,
            tear: None,
        };
        balloon.water_volume = balloon.signed_volume(&balloon.positions);
        let water = f64::from(WATER_DENSITY) * balloon.water_volume;
        let total: f64 = area_share.iter().map(|&a| f64::from(a)).sum();
        balloon.water_mass = area_share
            .iter()
            .map(|&a| (water * f64::from(a) / total) as f32)
            .collect();
        let usable = |m: f32| m > 0.0 && m.is_finite() && (1.0 / m).is_finite();
        if !(balloon.water_volume > 0.0
            && balloon.skin_mass.iter().all(|&m| usable(m))
            && balloon.water_mass.iter().all(|&m| usable(m)))
        {
            return Err("balloon masses out of range");
        }
        Ok(balloon)
    }

    pub fn membrane(&self) -> &Membrane {
        &self.membrane
    }

    /// Triangles wound so that their normals point outward.
    pub fn triangles(&self) -> &[[u32; 3]] {
        &self.triangles
    }

    /// Signed volume enclosed by the triangles in m³. It means nothing once ruptured.
    pub fn volume(&self) -> f32 {
        self.signed_volume(&self.positions) as f32
    }

    /// Volume of the water in m³, as filled.
    pub fn water_volume(&self) -> f32 {
        self.water_volume as f32
    }

    /// Mass carried by a vertex in kg: its skin, and its share of the water until the
    /// rupture. Panics outside the mesh.
    pub fn vertex_mass(&self, vertex: usize) -> f32 {
        if self.tear.is_some() {
            self.skin_mass[vertex]
        } else {
            self.skin_mass[vertex] + self.water_mass[vertex]
        }
    }

    /// Water pressure at the centre in Pa, averaged over the last step. Zero once ruptured.
    pub fn pressure(&self) -> f32 {
        self.pressure
    }

    /// Sum of the normal forces that the colliders exerted, in N, averaged over the last
    /// step. Friction is not included.
    pub fn contact_force(&self) -> Vec3 {
        self.contact_force
    }

    pub fn is_ruptured(&self) -> bool {
        self.tear.is_some()
    }

    /// Stops a vertex, for example the knot. It then moves at whatever value its entry in
    /// [Self::velocities] is given and drags the skin along. Panics outside the mesh.
    pub fn pin(&mut self, vertex: usize) {
        self.pinned[vertex] = true;
        self.velocities.set(vertex, Vec3::ZERO);
    }

    /// Lets a pinned vertex move freely again. Panics outside the mesh.
    pub fn unpin(&mut self, vertex: usize) {
        self.pinned[vertex] = false;
    }

    /// The water as points on a grid with `spacing` metres, each with the same share of
    /// [Self::water_volume]. Once ruptured these are the points at the moment of rupture,
    /// otherwise those of the present state.
    ///
    /// Velocities are interpolated from the vertices along the vertical line through each
    /// point, between where it enters and leaves the skin, which reproduces rigid motion.
    /// One shift common to all points then makes their momentum that of the lumped water.
    ///
    /// Fails for a spacing that is not positive, that puts no point inside or that needs
    /// more than 16777216 grid points, and where a velocity or the volume of a point is
    /// out of the range of `f32`.
    pub fn water_points(&self, spacing: f32) -> Result<Vec<WaterPoint>, &'static str> {
        if !spacing.is_finite() || spacing <= 0.0 {
            return Err("water spacing must be finite and positive");
        }
        let present;
        let state = match &self.tear {
            Some(tear) => &tear.released,
            None => {
                self.check_lengths()?;
                present = self.snapshot(&self.positions, &self.velocities);
                &present
            }
        };
        fill(state, self.water_volume, spacing)
    }

    /// FNV-1a hash of the raw position and velocity bits, for reproducibility checks.
    pub fn state_hash(&self) -> u64 {
        [&self.positions, &self.velocities]
            .into_iter()
            .flat_map(|v| [&v.x, &v.y, &v.z])
            .flatten()
            .flat_map(|v| v.to_bits().to_le_bytes())
            .fold(0xcbf2_9ce4_8422_2325, |hash, byte| {
                (hash ^ u64::from(byte)).wrapping_mul(0x100_0000_01b3)
            })
    }

    /// Advances the balloon by `step.dt`.
    ///
    /// `collider` is a static SDF in world space, evaluated twice per free vertex per
    /// substep, plus four nearby samples for each contact normal. The middle of the skin
    /// stays half its unstretched thickness away. Use a distance of `f32::INFINITY` for
    /// open space. A NaN or negative infinity fails the step. Colliders thinner than the
    /// distance travelled in one substep can be missed, and the skin does not collide with
    /// itself. The closure must be pure to keep the result reproducible.
    ///
    /// Meshes of 4,096 triangles or more use the workers of `backend`. The state stays
    /// unchanged if the input is invalid, if more than 1048576 substeps would be needed or
    /// if a result, including the pressure and the contact force, is not finite.
    pub fn step_with<B, C>(
        &mut self,
        backend: &B,
        step: BalloonStep,
        collider: C,
    ) -> Result<(), &'static str>
    where
        B: ComputeBackend + ?Sized,
        C: Fn(Vec3) -> SdfSample + Send + Sync,
    {
        if !step.dt.is_finite() || step.dt < 0.0 || step.substeps == 0 {
            return Err("dt must be finite and nonnegative, with one or more substeps");
        }
        if !step.gravity.is_finite() || !step.crack_speed.is_finite() || step.crack_speed <= 0.0 {
            return Err("gravity must be finite and crack speed positive");
        }
        self.check_lengths()?;
        let mut next = self.clone();
        next.advance(backend, &step, &collider)?;
        *self = next;
        Ok(())
    }

    fn check_lengths(&self) -> Result<(), &'static str> {
        for field in [&self.positions, &self.velocities] {
            if [field.x.len(), field.y.len(), field.z.len()] != [self.unit.len(); 3] {
                return Err("balloon component lengths differ from the mesh");
            }
        }
        let finite = |v: &Vec3SoA| (0..v.len()).all(|i| v.get(i).is_finite());
        if finite(&self.positions) && finite(&self.velocities) {
            Ok(())
        } else {
            Err("non-finite balloon state")
        }
    }

    /// The largest stable substep, or infinity if nothing is free.
    fn stable_substep(&self) -> f32 {
        let m = &self.membrane;
        let stiffness = m.shear_modulus * m.thickness;
        let mut spring = vec![0.0_f32; self.unit.len()];
        let mut dashpot = vec![0.0_f32; self.unit.len()];
        for (t, rest) in self.triangles.iter().zip(&self.rest) {
            let [a, b, c] = t.map(|i| self.unit[i as usize] * m.radius);
            let opposite = [(b - c), (c - a), (a - b)];
            for (&i, edge) in t.iter().zip(opposite) {
                spring[i as usize] += stiffness * edge.length_squared() / rest.area;
                dashpot[i as usize] += 2.0 * stiffness * m.damping;
            }
        }
        let mut h = f32::INFINITY;
        for i in 0..self.unit.len() {
            if self.pinned[i] {
                continue;
            }
            let mass = self.vertex_mass(i);
            h = h.min(0.7 * (mass / spring[i]).sqrt());
            // The skin alone would need microseconds for this, so after the rupture the
            // damping is capped instead. See `evaluate`.
            if self.tear.is_none() && dashpot[i] > 0.0 {
                h = h.min(0.5 * mass / dashpot[i]);
            }
        }
        h
    }

    fn advance<B, C>(
        &mut self,
        backend: &B,
        step: &BalloonStep,
        collider: &C,
    ) -> Result<(), &'static str>
    where
        B: ComputeBackend + ?Sized,
        C: Fn(Vec3) -> SdfSample + Send + Sync,
    {
        if step.dt == 0.0 {
            return Ok(());
        }
        let count = |time: f32, longest: f32| -> Result<u64, &'static str> {
            let n = f64::from(time) / f64::from(longest);
            if n.is_finite() && n <= MAX_SUBSTEPS as f64 {
                Ok((n.ceil() as u64).max(1))
            } else {
                Err("balloon needs too many substeps")
            }
        };
        let mut limit = self.stable_substep();
        let mut left = count(step.dt, limit)?.max(u64::from(step.substeps));
        if left > MAX_SUBSTEPS {
            return Err("balloon needs too many substeps");
        }
        let mut h = step.dt / left as f32;
        let mut time = 0.0_f32;
        let mut elements = vec![Element::default(); self.triangles.len()];
        let mut acceleration = self.acceleration.unwrap_or(step.gravity);
        let (mut pressure_impulse, mut contact_impulse) = (0.0_f64, DVec3::ZERO);
        while left > 0 {
            let gradient_field = if self.tear.is_none() {
                step.gravity - acceleration
            } else {
                Vec3::ZERO
            };
            self.evaluate(backend, &mut elements, gradient_field, h)?;
            if self.tear.is_none() {
                if let Some(seed) = most_stretched(&elements, self.membrane.break_stretch) {
                    self.rupture(seed, step.crack_speed);
                    // The skin alone is far lighter and needs shorter substeps.
                    let time_left = h * left as f32;
                    limit = self.stable_substep();
                    left = count(time_left, limit)?;
                    h = time_left / left as f32;
                    continue;
                }
            }
            if self.tear.is_some() && self.open_cracks(h) {
                elements.resize(self.triangles.len(), Element::default());
                let time_left = h * left as f32;
                limit = limit.min(self.stable_substep());
                left = count(time_left, limit)?;
                h = time_left / left as f32;
                self.evaluate(backend, &mut elements, Vec3::ZERO, h)?;
            }
            let (momentum, lambda, normal) =
                self.substep(&elements, h, step.gravity, gradient_field, collider)?;
            pressure_impulse += lambda;
            contact_impulse += normal;
            let blend = (h / ACCELERATION_TIME).min(1.0);
            acceleration += (momentum / h - acceleration) * blend;
            time += h;
            left -= 1;
        }
        self.acceleration = Some(acceleration);
        self.pressure = if self.tear.is_some() {
            0.0
        } else {
            (pressure_impulse / f64::from(time)) as f32
        };
        self.contact_force = (contact_impulse / f64::from(time)).as_vec3();
        // A very short step can push these out of range while the vertices stay finite.
        if !(acceleration.is_finite()
            && self.pressure.is_finite()
            && self.contact_force.is_finite())
        {
            return Err("non-finite balloon update");
        }
        self.check_lengths()
    }

    /// Elastic, damping and pressure gradient forces of every triangle, for a substep of
    /// `h` seconds.
    fn evaluate<B: ComputeBackend + ?Sized>(
        &self,
        backend: &B,
        elements: &mut [Element],
        gradient_field: Vec3,
        h: f32,
    ) -> Result<(), &'static str> {
        let n = self.unit.len();
        let mut centre = Vec3::ZERO;
        for i in 0..n {
            centre += self.positions.get(i);
        }
        centre /= n as f32;
        // Density that gives the pressure gradient exactly the weight of the water.
        let density = if gradient_field == Vec3::ZERO {
            0.0
        } else {
            WATER_DENSITY * (self.water_volume / self.signed_volume(&self.positions)) as f32
        };
        let per_metre = gradient_field * density;
        let m = &self.membrane;
        let sheet = m.shear_modulus * m.thickness;
        // Share of the damping that each vertex can take explicitly. Scaling an edge by
        // the smaller share of its ends keeps its two forces opposite.
        let mut incident = vec![0.0_f32; n];
        for t in &self.triangles {
            for &i in t {
                incident[i as usize] += 2.0 * sheet * m.damping;
            }
        }
        let share: Vec<f32> = (0..n)
            .map(|i| (0.5 * self.vertex_mass(i) / (incident[i] * h)).min(1.0))
            .collect();
        let kernel = |block: usize, out: &mut &mut [Element]| -> Result<(), &'static str> {
            for (k, element) in out.iter_mut().enumerate() {
                let i = block * BLOCK + k;
                let t = self.triangles[i].map(|v| v as usize);
                let x = t.map(|v| self.positions.get(v));
                let v = t.map(|v| self.velocities.get(v));
                *element = membrane_element(&self.rest[i], x, sheet);
                for (a, b) in [(0, 1), (1, 2), (2, 0)] {
                    let d = x[b] - x[a];
                    let length2 = d.length_squared();
                    if length2 > 0.0 {
                        // Each edge belongs to two triangles.
                        let damping = m.damping * share[t[a]].min(share[t[b]]);
                        let pull = d * (sheet * damping * (v[b] - v[a]).dot(d) / length2);
                        element.force[a] += pull * 0.5;
                        element.force[b] -= pull * 0.5;
                    }
                }
                let p = x.map(|x| per_metre.dot(x - centre));
                let sum = p[0] + p[1] + p[2];
                for (force, p) in element.force.iter_mut().zip(p) {
                    *force += element.cross * ((sum + p) / 24.0);
                }
            }
            Ok(())
        };
        let mut blocks: Vec<&mut [Element]> = elements.chunks_mut(BLOCK).collect();
        if self.triangles.len() >= PARALLEL_TRIANGLES {
            backend.try_for_each_mut(&mut blocks, kernel)
        } else {
            blocks
                .iter_mut()
                .enumerate()
                .try_for_each(|(i, block)| kernel(i, block))
        }
    }

    /// One substep. Returns the change of velocity averaged over the mass, the multiplier
    /// of the volume constraint over `h`, and the normal impulse of the contacts.
    fn substep(
        &mut self,
        elements: &[Element],
        h: f32,
        gravity: Vec3,
        gradient_field: Vec3,
        collider: &impl Fn(Vec3) -> SdfSample,
    ) -> Result<(Vec3, f64, DVec3), &'static str> {
        let n = self.unit.len();
        let intact = self.tear.is_none();
        let mut force = vec![Vec3::ZERO; n];
        let mut gradient = vec![Vec3::ZERO; n];
        for (t, element) in self.triangles.iter().zip(elements) {
            for (c, &i) in t.iter().enumerate() {
                force[i as usize] += element.force[c];
                gradient[i as usize] += element.cross / 6.0;
            }
        }
        let mass: Vec<f32> = (0..n).map(|i| self.vertex_mass(i)).collect();
        let inverse: Vec<f32> = (0..n)
            .map(|i| if self.pinned[i] { 0.0 } else { 1.0 / mass[i] })
            .collect();
        let old: Vec<Vec3> = (0..n).map(|i| self.positions.get(i)).collect();
        let before: Vec<Vec3> = (0..n).map(|i| self.velocities.get(i)).collect();
        let mut velocity = before.clone();
        let mut now = old.clone();
        for i in 0..n {
            if inverse[i] > 0.0 {
                let mut a = gravity + force[i] * inverse[i];
                if intact {
                    // The pressure gradient replaces the weight that the lumped water
                    // would have in the accelerating balloon.
                    a -= gradient_field * (self.water_mass[i] * inverse[i]);
                }
                velocity[i] += a * h;
            }
            now[i] += velocity[i] * h;
        }
        let denominator: f64 = if intact {
            (0..n)
                .map(|i| f64::from(inverse[i] * gradient[i].length_squared()))
                .sum()
        } else {
            0.0
        };
        let mut multiplier = 0.0_f64;
        let mut normal = DVec3::ZERO;
        let clearance = 0.5 * self.membrane.thickness;
        for _ in 0..2 {
            if denominator > 0.0 {
                let error = self.volume_of(|i| now[i]) - self.water_volume;
                let lambda = -error / denominator;
                multiplier += lambda / f64::from(h);
                for i in 0..n {
                    let shift = gradient[i] * (lambda as f32 * inverse[i]);
                    now[i] += shift;
                    velocity[i] += shift / h;
                }
            }
            for i in 0..n {
                if inverse[i] == 0.0 {
                    continue;
                }
                if !now[i].is_finite() {
                    return Err("non-finite balloon update");
                }
                let distance = collider(now[i]).dist;
                // Positive infinity is open space. NaN must reach the error check.
                if distance >= clearance {
                    continue;
                }
                let out = checked_normal(now[i], 0.5 * clearance.max(1e-5), &collider)
                    .ok_or("non-finite balloon contact")?;
                let depth = clearance - distance;
                let mut shift = out * depth;
                if !shift.is_finite() {
                    return Err("non-finite balloon contact");
                }
                normal += (shift * (mass[i] / h)).as_dvec3();
                let moved = now[i] + shift - old[i];
                let along = moved - out * moved.dot(out);
                let length = along.length();
                if length > 0.0 {
                    shift -= along * (self.membrane.friction * depth / length).min(1.0);
                }
                now[i] += shift;
                velocity[i] += shift / h;
            }
        }
        let (mut change, mut total) = (DVec3::ZERO, 0.0_f64);
        for i in 0..n {
            if !now[i].is_finite() || !velocity[i].is_finite() {
                return Err("non-finite balloon update");
            }
            self.positions.set(i, now[i]);
            self.velocities.set(i, velocity[i]);
            change += ((velocity[i] - before[i]) * mass[i]).as_dvec3();
            total += f64::from(mass[i]);
        }
        Ok(((change / total).as_vec3(), multiplier, normal))
    }

    fn signed_volume(&self, positions: &Vec3SoA) -> f64 {
        self.volume_of(|i| positions.get(i))
    }

    /// Sum of signed tetrahedra over the triangles, from the first vertex to lose less to
    /// rounding far from the origin.
    fn volume_of(&self, at: impl Fn(usize) -> Vec3) -> f64 {
        let origin = at(0).as_dvec3();
        let mut six = 0.0;
        for t in &self.triangles {
            let [a, b, c] = t.map(|i| at(i as usize).as_dvec3() - origin);
            six += a.dot(b.cross(c));
        }
        six / 6.0
    }

    fn snapshot(&self, positions: &Vec3SoA, velocities: &Vec3SoA) -> Released {
        Released {
            positions: (0..positions.len()).map(|i| positions.get(i)).collect(),
            velocities: (0..velocities.len()).map(|i| velocities.get(i)).collect(),
            water_mass: self.water_mass.clone(),
            triangles: self.triangles.clone(),
        }
    }

    fn rupture(&mut self, seed: usize, crack_speed: f32) {
        let released = self.snapshot(&self.positions, &self.velocities);
        let cuts = self.plan_cracks(seed, crack_speed);
        self.tear = Some(Tear {
            released,
            cuts,
            next: 0,
            age: 0.0,
        });
    }

    /// Edges of the four cracks with the times at which their tips pass.
    fn plan_cracks(&self, seed: usize, speed: f32) -> Vec<(usize, usize, f32)> {
        let t = self.triangles[seed].map(|i| i as usize);
        let x = t.map(|i| self.positions.get(i));
        // The material direction of the largest stretch, carried into space.
        let [f1, f2] = deformation(&self.rest[seed], x);
        let (e, k) = principal(f1, f2);
        let stretched = f1 * e.0 + f2 * e.1;
        let face = (x[1] - x[0]).cross(x[2] - x[0]);
        let mut along = face.cross(stretched).normalize_or_zero();
        if k <= 0.0 || along == Vec3::ZERO {
            along = (x[1] - x[0]).normalize_or(Vec3::X);
        }
        let start = t[0];
        let centre = self.unit[start];
        // The same direction on the natural sphere, from the edges of the seed triangle.
        let (d1, d2) = (x[1] - x[0], x[2] - x[0]);
        let (g11, g12, g22) = (d1.dot(d1), d1.dot(d2), d2.dot(d2));
        let det = g11 * g22 - g12 * g12;
        let (p1, p2) = (along.dot(d1), along.dot(d2));
        let material = (self.unit[t[1]] - centre) * ((g22 * p1 - g12 * p2) / det)
            + (self.unit[t[2]] - centre) * ((g11 * p2 - g12 * p1) / det);
        let first = (material - centre * material.dot(centre))
            .normalize_or(centre.any_orthonormal_vector());
        let second = centre.cross(first);

        let mut neighbours = vec![Vec::new(); self.unit.len()];
        let mut edges = HashMap::new();
        for (i, t) in self.triangles.iter().enumerate() {
            for c in 0..3 {
                let (a, b) = (t[(c + 1) % 3] as usize, t[(c + 2) % 3] as usize);
                neighbours[a].push(b);
                edges
                    .entry((a.min(b), a.max(b)))
                    .or_insert_with(Vec::new)
                    .push((i, c));
            }
        }
        let mut cuts = Vec::new();
        let mut taken = vec![false; self.unit.len()];
        taken[start] = true;
        for heading in [first, -first, second, -second] {
            let plane = centre.cross(heading).normalize_or_zero();
            let (mut at, mut time) = (start, 0.0_f32);
            loop {
                let ahead = plane.cross(self.unit[at]);
                let next = neighbours[at]
                    .iter()
                    .copied()
                    .filter(|&j| !taken[j] && (self.unit[j] - self.unit[at]).dot(ahead) > 0.0)
                    .map(|j| {
                        let step = (self.unit[j] - self.unit[at]).normalize_or_zero();
                        // Stay near the circle and keep going forward.
                        let score = step.dot(ahead) - 4.0 * self.unit[j].dot(plane).abs();
                        (j, score)
                    })
                    .max_by(|a, b| a.1.total_cmp(&b.1).then(b.0.cmp(&a.0)));
                let Some((j, _)) = next else { break };
                if self.unit[j].dot(centre) < ARM_END {
                    break;
                }
                time += self.positions.get(j).distance(self.positions.get(at)) / speed;
                for &(triangle, edge) in &edges[&(at.min(j), at.max(j))] {
                    cuts.push((triangle, edge, time));
                }
                taken[j] = true;
                at = j;
            }
        }
        cuts.sort_by(|a, b| a.2.total_cmp(&b.2).then((a.0, a.1).cmp(&(b.0, b.1))));
        cuts
    }

    /// Cuts the edges that the crack tips pass within the next `h` seconds. Returns true
    /// if vertices were added.
    fn open_cracks(&mut self, h: f32) -> bool {
        let Some(tear) = &mut self.tear else {
            return false;
        };
        tear.age += h;
        let mut touched = Vec::new();
        while let Some(&(triangle, edge, time)) = tear.cuts.get(tear.next) {
            if time > tear.age {
                break;
            }
            tear.next += 1;
            self.cut[triangle][edge] = true;
            for k in [1, 2] {
                touched.push(self.triangles[triangle][(edge + k) % 3]);
            }
        }
        touched.sort_unstable();
        touched.dedup();
        let before = self.unit.len();
        for vertex in touched {
            self.split(vertex);
        }
        self.unit.len() > before
    }

    /// Gives each fan of triangles that cuts separate around `vertex` its own vertex.
    fn split(&mut self, vertex: u32) {
        let around: Vec<usize> = (0..self.triangles.len())
            .filter(|&i| self.triangles[i].contains(&vertex))
            .collect();
        let joined = |a: usize, b: usize| {
            (0..3).any(|c| {
                let t = self.triangles[a];
                let (p, q) = (t[(c + 1) % 3], t[(c + 2) % 3]);
                !self.cut[a][c]
                    && (p == vertex || q == vertex)
                    && self.triangles[b].contains(&p)
                    && self.triangles[b].contains(&q)
            })
        };
        let mut fan = vec![usize::MAX; around.len()];
        let mut fans = 0;
        for first in 0..around.len() {
            if fan[first] != usize::MAX {
                continue;
            }
            fan[first] = fans;
            let mut stack = vec![first];
            while let Some(a) = stack.pop() {
                for b in 0..around.len() {
                    if fan[b] == usize::MAX && joined(around[a], around[b]) {
                        fan[b] = fans;
                        stack.push(b);
                    }
                }
            }
            fans += 1;
        }
        if fans < 2 {
            return;
        }
        let v = vertex as usize;
        let area = |i: usize| self.rest[around[i]].area;
        let total: f32 = (0..around.len()).map(area).sum();
        let shares: Vec<f32> = (0..fans)
            .map(|f| {
                (0..around.len())
                    .filter(|&i| fan[i] == f)
                    .map(area)
                    .sum::<f32>()
                    / total
            })
            .collect();
        let (skin, water) = (self.skin_mass[v], self.water_mass[v]);
        for (f, &share) in shares.iter().enumerate().skip(1) {
            let new = self.unit.len() as u32;
            self.unit.push(self.unit[v]);
            self.positions.push(self.positions.get(v));
            self.velocities.push(self.velocities.get(v));
            self.pinned.push(self.pinned[v]);
            self.skin_mass.push(skin * share);
            self.water_mass.push(water * share);
            for (i, &triangle) in around.iter().enumerate() {
                if fan[i] == f {
                    for corner in &mut self.triangles[triangle] {
                        if *corner == vertex {
                            *corner = new;
                        }
                    }
                }
            }
        }
        self.skin_mass[v] = skin * shares[0];
        self.water_mass[v] = water * shares[0];
    }
}

/// The two columns of the deformation gradient, from the natural plane into space.
fn deformation(rest: &Rest, x: [Vec3; 3]) -> [Vec3; 2] {
    let [i00, i01, i11] = rest.inverse;
    let (d1, d2) = (x[1] - x[0], x[2] - x[0]);
    [d1 * i00, d1 * i01 + d2 * i11]
}

/// Unit eigenvector of the larger eigenvalue of `FᵀF`, and that eigenvalue.
fn principal(f1: Vec3, f2: Vec3) -> ((f32, f32), f32) {
    let (a, b, d) = (f1.dot(f1), f1.dot(f2), f2.dot(f2));
    let half = 0.5 * (a - d);
    let value = 0.5 * (a + d) + (half * half + b * b).sqrt();
    // Two forms of the vector. The longer one is accurate.
    let (p, q) = ((b, value - a), (value - d, b));
    let v = if p.0 * p.0 + p.1 * p.1 > q.0 * q.0 + q.1 * q.1 {
        p
    } else {
        q
    };
    let length = (v.0 * v.0 + v.1 * v.1).sqrt();
    if length > 0.0 {
        ((v.0 / length, v.1 / length), value)
    } else {
        ((1.0, 0.0), value)
    }
}

/// Elastic nodal forces of one triangle. `sheet` is `μ h₀`.
fn membrane_element(rest: &Rest, x: [Vec3; 3], sheet: f32) -> Element {
    let [f1, f2] = deformation(rest, x);
    let cross = (x[1] - x[0]).cross(x[2] - x[0]);
    let (a, b, d) = (f1.dot(f1), f1.dot(f2), f2.dot(f2));
    let (direction, large) = principal(f1, f2);
    let area2 = f1.cross(f2).length_squared();
    let mut element = Element {
        force: [Vec3::ZERO; 3],
        cross,
        stretch2: large,
    };
    // At most one direction is taut.
    if large <= 1.0 && area2 <= 1.0 {
        return element;
    }
    let small = area2 / large;
    let root = large.sqrt();
    // First Piola-Kirchhoff stress over `μ h₀`, as two columns.
    let (p1, p2) = if small * root < 1.0 {
        if large <= 1.0 {
            return element;
        }
        // Wrinkled: uniaxial tension along the direction of the larger stretch.
        let n = f1 * direction.0 + f2 * direction.1;
        let tension = 1.0 - 1.0 / (large * root);
        (n * (tension * direction.0), n * (tension * direction.1))
    } else {
        let s = 1.0 / (area2 * area2);
        (f1 - (f1 * d - f2 * b) * s, f2 - (f2 * a - f1 * b) * s)
    };
    let [i00, i01, i11] = rest.inverse;
    let scale = -sheet * rest.area;
    let fb = (p1 * i00 + p2 * i01) * scale;
    let fc = p2 * (i11 * scale);
    element.force = [-(fb + fc), fb, fc];
    element
}

/// The triangle with the largest stretch above the limit. The first one wins a tie.
fn most_stretched(elements: &[Element], limit: f32) -> Option<usize> {
    let mut best = (limit * limit, None);
    for (i, element) in elements.iter().enumerate() {
        if element.stretch2 > best.0 {
            best = (element.stretch2, Some(i));
        }
    }
    best.1
}

/// Points of a grid inside the closed mesh, found along vertical columns.
fn fill(state: &Released, volume: f64, spacing: f32) -> Result<Vec<WaterPoint>, &'static str> {
    let mut low = Vec3::INFINITY;
    let mut high = Vec3::NEG_INFINITY;
    for &p in &state.positions {
        low = low.min(p);
        high = high.max(p);
    }
    let cells = ((high - low) / spacing).ceil();
    if !(cells.is_finite() && cells.max_element() <= 1e6) {
        return Err("water spacing too fine");
    }
    let [nx, ny, nz] = cells.to_array().map(|v| (v as usize).max(1));
    if nx
        .checked_mul(ny)
        .and_then(|n| n.checked_mul(nz))
        .is_none_or(|n| n > MAX_POINTS)
    {
        return Err("water spacing too fine");
    }
    // Where each column crosses the skin: height, winding and velocity.
    let mut crossings: Vec<Vec<(f64, i32, DVec3)>> = vec![Vec::new(); nx * nz];
    // Off the middle of the cell, so that columns do not run through mesh vertices.
    let at = |start: f32, i: usize, shift: f64| {
        f64::from(start) + (i as f64 + shift) * f64::from(spacing)
    };
    for t in &state.triangles {
        let p = t.map(|i| state.positions[i as usize].as_dvec3());
        let area = (p[1].z - p[0].z) * (p[2].x - p[0].x) - (p[1].x - p[0].x) * (p[2].z - p[0].z);
        if area == 0.0 {
            continue;
        }
        let range = |a: f64, b: f64, c: f64, start: f32, n: usize| {
            let cell = |v: f64| (v - f64::from(start)) / f64::from(spacing);
            let first = (cell(a.min(b).min(c)) - 1.0).floor().max(0.0) as usize;
            let last = (cell(a.max(b).max(c)) + 1.0).ceil().max(0.0) as usize;
            first..last.min(n)
        };
        for k in range(p[0].z, p[1].z, p[2].z, low.z, nz) {
            for i in range(p[0].x, p[1].x, p[2].x, low.x, nx) {
                let (x, z) = (at(low.x, i, 0.503), at(low.z, k, 0.497));
                // Signed areas opposite each corner. Both triangles of an edge compute
                // the same value with opposite signs, so ties go to exactly one of them.
                let mut weight = [0.0_f64; 3];
                let mut inside = true;
                for (c, w) in weight.iter_mut().enumerate() {
                    let (a, b) = (t[(c + 1) % 3], t[(c + 2) % 3]);
                    let (first, second) = (a.min(b), a.max(b));
                    let u = state.positions[first as usize].as_dvec3();
                    let v = state.positions[second as usize].as_dvec3();
                    let e = (v.z - u.z) * (x - u.x) - (v.x - u.x) * (z - u.z);
                    *w = if a == first { e } else { -e };
                    let side = *w * area.signum();
                    inside &= side > 0.0 || (side == 0.0 && (a == first) == (area > 0.0));
                }
                if !inside {
                    continue;
                }
                let sum = weight[0] + weight[1] + weight[2];
                let mut y = 0.0;
                let mut velocity = DVec3::ZERO;
                for c in 0..3 {
                    let w = weight[c] / sum;
                    y += p[c].y * w;
                    velocity += state.velocities[t[c] as usize].as_dvec3() * w;
                }
                let winding = if area > 0.0 { 1 } else { -1 };
                crossings[k * nx + i].push((y, winding, velocity));
            }
        }
    }
    let mut points = Vec::new();
    for (column, hits) in crossings.iter_mut().enumerate() {
        hits.sort_by(|a, b| a.0.total_cmp(&b.0));
        let (x, z) = (at(low.x, column % nx, 0.503), at(low.z, column / nx, 0.497));
        let mut winding = 0;
        for pair in hits.windows(2) {
            winding += pair[0].1;
            if winding == 0 {
                continue;
            }
            let (bottom, top) = (pair[0].0, pair[1].0);
            let first = (bottom - f64::from(low.y)) / f64::from(spacing) - 0.5;
            let mut j = first.ceil().max(0.0) as usize;
            while j < ny && at(low.y, j, 0.5) < top {
                let y = at(low.y, j, 0.5);
                let s = if top > bottom {
                    (y - bottom) / (top - bottom)
                } else {
                    0.5
                };
                points.push((
                    Vec3::new(x as f32, y as f32, z as f32),
                    pair[0].2 + (pair[1].2 - pair[0].2) * s,
                ));
                j += 1;
            }
        }
    }
    if points.is_empty() {
        return Err("water spacing too coarse");
    }
    let share = (volume / points.len() as f64) as f32;
    if !(share > 0.0 && share.is_finite()) {
        return Err("water volume per point out of range");
    }
    let (mut momentum, mut mass) = (DVec3::ZERO, 0.0_f64);
    for (v, &m) in state.velocities.iter().zip(&state.water_mass) {
        momentum += v.as_dvec3() * f64::from(m);
        mass += f64::from(m);
    }
    let mean = points.iter().map(|p| p.1).sum::<DVec3>() / points.len() as f64;
    let shift = momentum / mass - mean;
    points
        .into_iter()
        .map(|(position, velocity)| {
            let velocity = (velocity + shift).as_vec3();
            if velocity.is_finite() {
                Ok(WaterPoint {
                    position,
                    velocity,
                    volume: share,
                })
            } else {
                Err("water velocity out of range")
            }
        })
        .collect()
}

/// The unit sphere as a subdivided icosahedron with outward triangles.
fn icosphere(subdivisions: u32) -> (Vec<Vec3>, Vec<[u32; 3]>) {
    let g = (1.0 + 5.0_f32.sqrt()) / 2.0;
    let mut positions: Vec<Vec3> = [
        (-1.0, g, 0.0),
        (1.0, g, 0.0),
        (-1.0, -g, 0.0),
        (1.0, -g, 0.0),
        (0.0, -1.0, g),
        (0.0, 1.0, g),
        (0.0, -1.0, -g),
        (0.0, 1.0, -g),
        (g, 0.0, -1.0),
        (g, 0.0, 1.0),
        (-g, 0.0, -1.0),
        (-g, 0.0, 1.0),
    ]
    .iter()
    .map(|&(x, y, z)| Vec3::new(x, y, z).normalize())
    .collect();
    let mut triangles: Vec<[u32; 3]> = vec![
        [0, 11, 5],
        [0, 5, 1],
        [0, 1, 7],
        [0, 7, 10],
        [0, 10, 11],
        [1, 5, 9],
        [5, 11, 4],
        [11, 10, 2],
        [10, 7, 6],
        [7, 1, 8],
        [3, 9, 4],
        [3, 4, 2],
        [3, 2, 6],
        [3, 6, 8],
        [3, 8, 9],
        [4, 9, 5],
        [2, 4, 11],
        [6, 2, 10],
        [8, 6, 7],
        [9, 8, 1],
    ];
    for _ in 0..subdivisions {
        let mut middles = HashMap::new();
        let mut finer = Vec::with_capacity(triangles.len() * 4);
        for [a, b, c] in triangles {
            let mut middle = |p: u32, q: u32| {
                *middles.entry((p.min(q), p.max(q))).or_insert_with(|| {
                    let m = (positions[p as usize] + positions[q as usize]).normalize();
                    positions.push(m);
                    positions.len() as u32 - 1
                })
            };
            let [ab, bc, ca] = [middle(a, b), middle(b, c), middle(c, a)];
            finer.extend([[a, ab, ca], [b, bc, ab], [c, ca, bc], [ab, bc, ca]]);
        }
        triangles = finer;
    }
    (positions, triangles)
}
