//! Threads, hair and other fibers that hang, bend, swing in the wind and wrap around bodies.
//!
//! A [Fiber] holds physical properties in SI units, independent of the sampling. [Strands]
//! is a bundle of them. [Strands::step_with] takes any air velocity field and any SDF as
//! closures, so the same wind and geometry can drive strands, cloth, leaves and renders.
//!
//! Each substep solves stretch and bending along the whole strand with the direct solvers
//! of the cloth kernel, so tension reaches the far end at once at any resolution. The air
//! acts through the drag of a round cylinder, which depends on the Reynolds number. That
//! matters for fibers: the finer one is, the more it simply follows the air.
//!
//! [Strands::step_with] ignores contact between strands and twist. See [crate::rope] for
//! [Strands::step_with_contacts] and [Strands::step_twisted].
//!
//! The solver works on fixed groups of eight strands and uses only `+ - * /` and `sqrt`,
//! which IEEE 754 rounds exactly. Its output bits do not depend on the thread count.

use std::array::from_fn;
use std::f32::consts::PI;

use glam::Vec3;

use crate::backend::ComputeBackend;
use crate::math::Vec3SoA;
use crate::rope::{Touch, Twist};
use crate::sdf::SdfSample;
use crate::yarn::{
    dot, lane3, Contact, Lane, Lane3, YarnProperties, Yarns, LANES, MIN_COMPLIANCE, MIN_LENGTH,
};

/// Drag coefficient of a cylinder across the flow, `a + b / sqrt(Re) + c / Re`. The three
/// numbers are fitted to the correlation of Sucker and Brauer (1975) and stay within 6% of
/// it for Reynolds numbers from 0.1 to 300. They need no power function, whose last bits
/// would depend on the platform.
const DRAG: [f32; 3] = [1.05, 3.5, 5.0];

/// Physical properties of a round fiber or thread in SI units.
///
/// The presets are representative values for telling fibers apart, not measurements of a
/// particular product. Use struct update syntax to adjust them, or [Self::solid] for a
/// filament of known material.
///
/// ```
/// use symplect3d::strand::Fiber;
///
/// let steel_wire = Fiber::solid(0.2e-3, 7850.0, 200e9);
/// assert!(steel_wire.bending_rigidity > 10.0 * Fiber::NYLON.bending_rigidity);
/// let coarse_hair = Fiber { friction: 0.4, ..Fiber::solid(0.1e-3, 1320.0, 4e9) };
/// assert!(coarse_hair.linear_density > Fiber::HAIR.linear_density);
/// ```
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Fiber {
    /// Outer diameter in m. It sets the drag, and colliders keep the axis half of it away.
    pub diameter: f32,
    /// Mass per length in kg/m. One tex is 1e-6 kg/m.
    pub linear_density: f32,
    /// Force per strain in N.
    pub stretch_stiffness: f32,
    /// Moment per curvature in N·m².
    pub bending_rigidity: f32,
    /// Internal friction as a time in seconds. A mode of angular frequency ω is damped
    /// by the ratio `damping * ω / 2`.
    pub damping: f32,
    /// Coulomb friction coefficient against colliders.
    pub friction: f32,
}

impl Fiber {
    /// Human hair, 0.07 mm thick.
    pub const HAIR: Self = Self::solid(0.07e-3, 1320.0, 4e9);
    /// Silk sewing thread of 25 tex. Fine, limp and smooth.
    pub const SILK: Self = Self {
        diameter: 0.2e-3,
        linear_density: 25e-6,
        stretch_stiffness: 200.0,
        bending_rigidity: 2e-9,
        damping: 0.5e-3,
        friction: 0.2,
    };
    /// Cotton sewing thread of 30 tex.
    pub const COTTON: Self = Self {
        diameter: 0.25e-3,
        linear_density: 30e-6,
        stretch_stiffness: 100.0,
        bending_rigidity: 4e-9,
        damping: 2e-3,
        friction: 0.3,
    };
    /// Wool knitting yarn of 440 tex. Thick, elastic and rough.
    pub const WOOL: Self = Self {
        diameter: 2.5e-3,
        linear_density: 440e-6,
        stretch_stiffness: 30.0,
        bending_rigidity: 6e-8,
        damping: 4e-3,
        friction: 0.45,
    };
    /// Nylon fishing line, 0.3 mm thick. Springs back into a straight line.
    pub const NYLON: Self = Self::solid(0.3e-3, 1140.0, 2e9);

    /// A solid round filament from its diameter in m, density in kg/m³ and Young's modulus
    /// in Pa. Twisted threads are far more limp than that.
    pub const fn solid(diameter: f32, density: f32, youngs_modulus: f32) -> Self {
        let area = 0.25 * PI * diameter * diameter;
        Self {
            diameter,
            linear_density: density * area,
            stretch_stiffness: youngs_modulus * area,
            bending_rigidity: youngs_modulus * area * diameter * diameter / 16.0,
            damping: 1e-3,
            friction: 0.3,
        }
    }

    fn validate(&self) -> Result<(), &'static str> {
        let positive = [
            self.diameter,
            self.linear_density,
            self.stretch_stiffness,
            self.bending_rigidity,
        ];
        if positive.iter().all(|v| v.is_finite() && *v > 0.0)
            && [self.damping, self.friction]
                .iter()
                .all(|v| v.is_finite() && *v >= 0.0)
        {
            Ok(())
        } else {
            Err("fiber needs finite positive size, density and stiffness, and no negative values")
        }
    }
}

/// Time step and environment of [Strands::step_with]. The default is one frame at 30 fps
/// in air.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct StrandStep {
    /// Duration of the whole step in seconds.
    pub dt: f32,
    /// Solver substeps within `dt`. More of them leave less error in the springs.
    pub substeps: u32,
    /// Gravity in m/s².
    pub gravity: Vec3,
    /// Air density in kg/m³. Zero density and viscosity give a vacuum.
    pub air_density: f32,
    /// Air viscosity in Pa·s.
    pub air_viscosity: f32,
}

impl Default for StrandStep {
    fn default() -> Self {
        Self {
            dt: 1.0 / 30.0,
            substeps: 16,
            gravity: Vec3::NEG_Y * 9.81,
            air_density: 1.2,
            air_viscosity: 1.8e-5,
        }
    }
}

/// Strands of one [Fiber], each sampled at the same number of vertices, strand by strand.
/// They may differ in length.
///
/// ```
/// use symplect3d::backend::CpuRayonBackend;
/// use symplect3d::glam::Vec3;
/// use symplect3d::sdf::{sd_sphere, SdfSample};
/// use symplect3d::strand::{Fiber, StrandStep, Strands};
///
/// // Hang five threads next to a ball and let a breeze blow them against it.
/// let place = |strand: usize, s: f32| Vec3::new(-0.15, 1.0 - s, strand as f32 * 0.01);
/// let mut threads = Strands::new(5, 33, Fiber::COTTON, |_| 0.8, place)?;
/// for strand in 0..threads.count() {
///     threads.pin(strand, 0);
/// }
/// let ball = |p: Vec3| SdfSample::new(sd_sphere(p - Vec3::Y * 0.4, 0.1), 1);
/// for _ in 0..20 {
///     threads.step_with(&CpuRayonBackend::new(), StrandStep::default(), |_| Vec3::X * 2.0, ball)?;
/// }
/// let end = threads.positions.get(threads.index(0, 32));
/// assert!(end.x > -0.1 && ball(end).dist > 0.0);
/// # Ok::<(), &'static str>(())
/// ```
#[derive(Debug, Clone)]
pub struct Strands {
    /// Vertex positions in m. Keep them within about 10 m of the origin. By default gravity
    /// moves a vertex by only 0.04 mm per substep, which `f32` rounds off farther out.
    pub positions: Vec3SoA,
    pub velocities: Vec3SoA,
    nodes: usize,
    fiber: Fiber,
    /// Rest length of the segments of each strand.
    spacing: Vec<f32>,
    /// Zero for pinned vertices.
    inv_mass: Vec<f32>,
}

impl Strands {
    /// Builds `count` strands at rest with `nodes` vertices each. `length` gives the rest
    /// length of a strand in m. `place` maps a strand and the distance from its root to
    /// world space. The rest shape is always straight, so a curved placement springs back
    /// and one that stretches a strand starts under tension.
    /// There may be no strands. Each needs at least two vertices, with at most 4,194,304
    /// in total. All vertex masses and inverse masses must be finite and positive in `f32`.
    pub fn new(
        count: usize,
        nodes: usize,
        fiber: Fiber,
        length: impl Fn(usize) -> f32,
        place: impl Fn(usize, f32) -> Vec3,
    ) -> Result<Self, &'static str> {
        const MAX_VERTICES: usize = 1 << 22;
        let vertices = count.saturating_mul(nodes);
        if !(2..=MAX_VERTICES).contains(&nodes) || vertices > MAX_VERTICES {
            return Err("strands need 2 or more vertices each, and at most 4194304 in total");
        }
        fiber.validate()?;
        let mut strands = Self {
            positions: Vec3SoA::with_capacity(vertices),
            velocities: Vec3SoA::with_capacity(vertices),
            nodes,
            fiber,
            spacing: Vec::with_capacity(count),
            inv_mass: Vec::with_capacity(vertices),
        };
        for strand in 0..count {
            let spacing = length(strand) / (nodes - 1) as f32;
            if !spacing.is_finite() || spacing <= 0.0 {
                return Err("strand length must be finite and positive");
            }
            strands.spacing.push(spacing);
            for node in 0..nodes {
                let p = place(strand, node as f32 * spacing);
                if !p.is_finite() {
                    return Err("strand placement must be finite");
                }
                // An overflowing mass would silently pin the vertex.
                let inverse = 1.0 / strands.vertex_mass(strand, node);
                if !inverse.is_finite() || inverse == 0.0 {
                    return Err("strand masses and inverse masses must be finite and positive");
                }
                strands.positions.push(p);
                strands.velocities.push(Vec3::ZERO);
                strands.inv_mass.push(inverse);
            }
        }
        Ok(strands)
    }

    /// Number of strands.
    pub fn count(&self) -> usize {
        self.spacing.len()
    }

    /// Vertices per strand.
    pub fn nodes(&self) -> usize {
        self.nodes
    }

    pub fn fiber(&self) -> &Fiber {
        &self.fiber
    }

    /// Rest length of a strand in m.
    pub fn length(&self, strand: usize) -> f32 {
        self.spacing[strand] * (self.nodes - 1) as f32
    }

    /// Index of a vertex in the position and velocity buffers. Panics outside the bundle.
    #[inline]
    pub fn index(&self, strand: usize, node: usize) -> usize {
        assert!(
            strand < self.count() && node < self.nodes,
            "outside the bundle"
        );
        strand * self.nodes + node
    }

    /// Each vertex carries the fiber around it, so both ends weigh half.
    fn vertex_mass(&self, strand: usize, node: usize) -> f32 {
        let end = node == 0 || node + 1 == self.nodes;
        self.fiber.linear_density * self.spacing[strand] * if end { 0.5 } else { 1.0 }
    }

    /// Stops a vertex and detaches it from all forces. It then moves at whatever value its
    /// entry in [Self::velocities] is given and drags the strand along. Pin two neighbours
    /// to hold the direction as well.
    pub fn pin(&mut self, strand: usize, node: usize) {
        let i = self.index(strand, node);
        self.inv_mass[i] = 0.0;
        self.velocities.set(i, Vec3::ZERO);
    }

    /// Lets a pinned vertex move freely again, starting at its current velocity.
    pub fn unpin(&mut self, strand: usize, node: usize) {
        let i = self.index(strand, node);
        self.inv_mass[i] = 1.0 / self.vertex_mass(strand, node);
    }

    /// Unit direction from root to tip, or zero where the strand is degenerate.
    pub fn tangent(&self, strand: usize, node: usize) -> Vec3 {
        let after = self.index(strand, (node + 1).min(self.nodes - 1));
        let before = self.index(strand, node.max(1) - 1);
        (self.positions.get(after) - self.positions.get(before)).normalize_or_zero()
    }

    /// Both ends of every segment, strand by strand. Use them to draw the strands as
    /// capsules with [crate::sdf::CapsuleTree], or to write a line mesh.
    pub fn segments(&self) -> impl Iterator<Item = (Vec3, Vec3)> + '_ {
        (0..self.positions.len())
            .filter(|i| (i + 1) % self.nodes != 0)
            .map(|i| (self.positions.get(i), self.positions.get(i + 1)))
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

    /// Advances the strands by `step.dt`.
    ///
    /// `air` returns the air velocity in m/s. Unless the step describes a vacuum, it is
    /// sampled once per free vertex per step. Drag follows the direction and the velocity
    /// of the strand in every substep. `collider` is a static SDF in world space, evaluated
    /// once per free vertex per substep, plus four nearby samples for each contact normal.
    /// Use a distance of `f32::INFINITY` for open space. Contact normals require finite
    /// samples. A NaN or negative infinity fails the step. Only vertices collide, so keep
    /// the segments shorter than the curves they wrap around. Strands do not collide with
    /// each other. Both closures must be pure to keep the result reproducible.
    ///
    /// The state stays unchanged if the input is invalid or a result is not finite.
    pub fn step_with<B, A, C>(
        &mut self,
        backend: &B,
        step: StrandStep,
        air: A,
        collider: C,
    ) -> Result<(), &'static str>
    where
        B: ComputeBackend + ?Sized,
        A: Fn(Vec3) -> Vec3 + Send + Sync,
        C: Fn(Vec3) -> SdfSample + Send + Sync,
    {
        self.check(&step)?;
        if step.dt == 0.0 {
            return Ok(());
        }
        let solver = Solver::new(&self.fiber, &step)?;
        let (mut positions, mut velocities) = (self.positions.clone(), self.velocities.clone());
        let band = LANES * self.nodes;
        let mut blocks: Vec<_> = positions
            .chunks_mut(0, band)
            .zip(velocities.chunks_mut(0, band))
            .collect();
        // A group of strands needs nothing from the others, so it runs through all
        // substeps in one task.
        backend.try_for_each_mut(&mut blocks, |b, (positions, velocities)| {
            let mut bundle = Bundle::load(self, b * LANES, &solver, &air)?;
            bundle.yarns.factor_bending(solver.damping);
            for _ in 0..step.substeps {
                bundle.predict(&solver);
                bundle.yarns.settle(solver.damping);
                bundle
                    .yarns
                    .finish(&mut bundle.velocity, &solver.contact, &collider)?;
            }
            bundle.store(self.nodes, positions, velocities)
        })?;
        self.positions = positions;
        self.velocities = velocities;
        Ok(())
    }

    fn check(&self, step: &StrandStep) -> Result<(), &'static str> {
        if !step.dt.is_finite() || step.dt < 0.0 || step.substeps == 0 {
            return Err("dt must be finite and nonnegative, with one or more substeps");
        }
        let medium = [step.air_density, step.air_viscosity];
        if !step.gravity.is_finite() || !medium.iter().all(|v| v.is_finite() && *v >= 0.0) {
            return Err("gravity and air must be finite, and density and viscosity nonnegative");
        }
        for field in [&self.positions, &self.velocities] {
            if [field.x.len(), field.y.len(), field.z.len()] != [self.inv_mass.len(); 3] {
                return Err("strand component lengths differ from the bundle");
            }
        }
        Ok(())
    }

    /// Like [Self::step_with], but the strands also push each other apart and rub against
    /// each other with the friction of the [Fiber].
    ///
    /// The axes of two segments are kept one diameter apart, within one strand as well
    /// except for close neighbours. Contacts are found after each substep's prediction and
    /// never between substeps, so a strand may tunnel through another one if it moves
    /// farther than the diameter past it in one substep. See [Self::contact_substeps].
    /// Strands that already overlap are pushed apart at once, which can be violent.
    ///
    /// Strands under tension or compression against each other or their own bends need
    /// short substeps. [Fiber::damping] that is long against a substep makes compressed
    /// or tightly pressed strands kink and overlap; set it to zero or well below it.
    pub fn step_with_contacts<B, A, C>(
        &mut self,
        backend: &B,
        step: StrandStep,
        air: A,
        collider: C,
    ) -> Result<(), &'static str>
    where
        B: ComputeBackend + ?Sized,
        A: Fn(Vec3) -> Vec3 + Send + Sync,
        C: Fn(Vec3) -> SdfSample + Send + Sync,
    {
        self.step_coupled(backend, None, step, air, collider)
    }

    /// Like [Self::step_with_contacts], with the torque of `twist` acting on the shape of
    /// each strand. `twist` must have been made for a bundle of the same size.
    pub fn step_twisted<B, A, C>(
        &mut self,
        backend: &B,
        twist: &mut Twist,
        step: StrandStep,
        air: A,
        collider: C,
    ) -> Result<(), &'static str>
    where
        B: ComputeBackend + ?Sized,
        A: Fn(Vec3) -> Vec3 + Send + Sync,
        C: Fn(Vec3) -> SdfSample + Send + Sync,
    {
        if !twist.fits(self) {
            return Err("twist was made for a bundle of another size");
        }
        self.step_coupled(backend, Some(twist), step, air, collider)
    }

    /// Fewest substeps of a step of `dt` seconds in which a strand that passes another one
    /// at `speed` m/s moves at most one diameter per substep, or `None` if that needs more
    /// than `u32::MAX` or an argument is negative or not finite. It is
    /// `ceil(dt * speed / diameter)`, at least 1. Take twice as many to be safe.
    pub fn contact_substeps(&self, dt: f32, speed: f32) -> Option<u32> {
        let valid = |v: f32| v.is_finite() && v >= 0.0;
        let substeps = (dt * speed / self.fiber.diameter).ceil().max(1.0);
        (valid(dt) && valid(speed) && substeps < u32::MAX as f32).then_some(substeps as u32)
    }

    /// Advances all groups together, one substep at a time, so that they can act on each
    /// other in between.
    fn step_coupled<B, A, C>(
        &mut self,
        backend: &B,
        twist: Option<&mut Twist>,
        step: StrandStep,
        air: A,
        collider: C,
    ) -> Result<(), &'static str>
    where
        B: ComputeBackend + ?Sized,
        A: Fn(Vec3) -> Vec3 + Send + Sync,
        C: Fn(Vec3) -> SdfSample + Send + Sync,
    {
        self.check(&step)?;
        if step.dt == 0.0 {
            return Ok(());
        }
        let solver = Solver::new(&self.fiber, &step)?;
        let nodes = self.nodes;
        let mut groups: Vec<Option<Bundle>> = Vec::new();
        groups.resize_with(self.count().div_ceil(LANES), || None);
        backend.try_for_each_mut(&mut groups, |b, group| {
            let mut bundle = Bundle::load(self, b * LANES, &solver, &air)?;
            bundle.yarns.factor_bending(solver.damping);
            *group = Some(bundle);
            Ok::<_, &'static str>(())
        })?;
        let mut groups: Vec<Bundle> = groups.into_iter().flatten().collect();
        let touch = Touch {
            nodes,
            diameter: self.fiber.diameter,
            friction: self.fiber.friction,
            inv_mass: &self.inv_mass,
            spacing: &self.spacing,
        };
        let vertices = self.inv_mass.len();
        let mut now = vec![Vec3::ZERO; vertices];
        let mut old = vec![Vec3::ZERO; vertices];
        // Displacement by the torque within one substep.
        let mut kick = vec![Vec3::ZERO; vertices];
        let mut held = twist.as_deref().cloned();
        let h2 = solver.contact.substep * solver.contact.substep;
        for _ in 0..step.substeps {
            if let Some(twist) = held.as_mut() {
                gather(&groups, nodes, &mut now, |bundle| &bundle.yarns.now);
                for (s, (points, kick)) in now
                    .chunks_exact(nodes)
                    .zip(kick.chunks_exact_mut(nodes))
                    .enumerate()
                {
                    twist.force(s, points, kick)?;
                }
                for (kick, &w) in kick.iter_mut().zip(&self.inv_mass) {
                    *kick *= w * h2;
                }
            }
            backend.try_for_each_mut(&mut groups, |b, bundle| {
                bundle.predict(&solver);
                for (node, position) in bundle.yarns.now.iter_mut().enumerate() {
                    for l in 0..LANES.min(self.count() - b * LANES) {
                        let kick = kick[(b * LANES + l) * nodes + node];
                        for c in 0..3 {
                            position[c][l] += kick[c];
                        }
                    }
                }
                bundle.yarns.settle(solver.damping);
                Ok::<_, &'static str>(())
            })?;
            gather(&groups, nodes, &mut now, |bundle| &bundle.yarns.now);
            gather(&groups, nodes, &mut old, |bundle| &bundle.yarns.old);
            touch.resolve(backend, &mut now, &old, &collider)?;
            backend.try_for_each_mut(&mut groups, |b, bundle| {
                for (node, position) in bundle.yarns.now.iter_mut().enumerate() {
                    for l in 0..LANES.min(self.count() - b * LANES) {
                        let p = now[(b * LANES + l) * nodes + node];
                        for c in 0..3 {
                            position[c][l] = p[c];
                        }
                    }
                }
                bundle
                    .yarns
                    .finish(&mut bundle.velocity, &solver.contact, &collider)
            })?;
        }
        let (mut positions, mut velocities) = (self.positions.clone(), self.velocities.clone());
        let band = LANES * nodes;
        for (bundle, (mut positions, mut velocities)) in groups.iter().zip(
            positions
                .chunks_mut(0, band)
                .zip(velocities.chunks_mut(0, band)),
        ) {
            bundle.store(nodes, &mut positions, &mut velocities)?;
        }
        self.positions = positions;
        self.velocities = velocities;
        if let (Some(twist), Some(held)) = (twist, held) {
            *twist = held;
        }
        Ok(())
    }
}

/// Copies one vertex buffer of all groups into `out`, strand by strand.
fn gather(groups: &[Bundle], nodes: usize, out: &mut [Vec3], field: impl Fn(&Bundle) -> &[Lane3]) {
    for (strand, out) in out.chunks_exact_mut(nodes).enumerate() {
        let (from, l) = (field(&groups[strand / LANES]), strand % LANES);
        for (out, from) in out.iter_mut().zip(from) {
            *out = Vec3::new(from[0][l], from[1][l], from[2][l]);
        }
    }
}

/// Constants of one step.
struct Solver {
    /// Compliances of a segment of 1 m, divided by the substep squared.
    stretch: f32,
    bend: f32,
    /// Smallest compliance of a segment of 1 m.
    stiffest: f32,
    /// Damping time in substeps.
    damping: f32,
    /// Velocity gained from gravity per substep.
    fall: [f32; 3],
    /// Share of the relative air speed gained per substep. The first factor multiplies the
    /// speed across the strand and the second its square root.
    drag: [f32; 3],
    contact: Contact,
}

impl Solver {
    fn new(fiber: &Fiber, step: &StrandStep) -> Result<Self, &'static str> {
        let h = step.dt / step.substeps as f32;
        let h2 = h * h;
        // Drag per length is density * diameter * speed² * coefficient / 2. Written out per
        // term of the coefficient it does not divide by the viscosity.
        let inertia = step.air_density * fiber.diameter;
        let per_mass = 0.5 * h / fiber.linear_density;
        let [square, root, linear] = DRAG;
        let solver = Self {
            stretch: 1.0 / (fiber.stretch_stiffness * h2),
            bend: 1.0 / (fiber.bending_rigidity * h2),
            stiffest: MIN_COMPLIANCE / fiber.linear_density,
            damping: fiber.damping / h,
            fall: (step.gravity * h).to_array(),
            drag: [
                square * inertia * per_mass,
                root * (inertia * step.air_viscosity).sqrt() * per_mass,
                linear * step.air_viscosity * per_mass,
            ],
            contact: Contact {
                substep: h,
                friction: fiber.friction,
                clearance: 0.5 * fiber.diameter,
            },
        };
        let positive = [solver.stretch, solver.bend, solver.stiffest];
        if positive.iter().all(|c| c.is_finite() && *c > 0.0)
            && solver.damping.is_finite()
            && solver
                .drag
                .iter()
                .chain(&solver.fall)
                .all(|v| v.is_finite())
        {
            Ok(solver)
        } else {
            Err("strand solver coefficients out of range")
        }
    }

    fn yarn(&self, spacing: f32) -> Result<YarnProperties, &'static str> {
        let stiffest = self.stiffest / spacing;
        let yarn = YarnProperties {
            rest: spacing,
            stretch: (spacing * self.stretch).max(stiffest),
            bend: (spacing * spacing * spacing * self.bend).max(stiffest),
        };
        if yarn.stretch.is_finite() && yarn.bend.is_finite() {
            Ok(yarn)
        } else {
            Err("strand solver coefficients out of range")
        }
    }
}

/// Eight strands with the velocity of their vertices and the air around them.
struct Bundle {
    yarns: Yarns,
    velocity: Vec<Lane3>,
    air: Vec<Lane3>,
}

impl Bundle {
    /// Takes the strands from `first`. Lanes beyond the last strand stay at rest.
    fn load(
        strands: &Strands,
        first: usize,
        solver: &Solver,
        air: &impl Fn(Vec3) -> Vec3,
    ) -> Result<Self, &'static str> {
        let nodes = strands.nodes;
        let mut bundle = Self {
            yarns: Yarns::new(nodes),
            velocity: vec![Lane3::default(); nodes],
            air: vec![Lane3::default(); nodes],
        };
        let windy = solver.drag.iter().any(|&d| d > 0.0);
        for l in 0..LANES.min(strands.count() - first) {
            let yarn = solver.yarn(strands.spacing[first + l])?;
            bundle.yarns.set_lane(l, &yarn, 1.0);
            for node in 0..nodes {
                let i = strands.index(first + l, node);
                let position = strands.positions.get(i);
                let velocity = strands.velocities.get(i);
                if !position.is_finite() || !velocity.is_finite() {
                    return Err("non-finite strand state");
                }
                let w = strands.inv_mass[i];
                bundle.yarns.inv_mass[node][l] = w;
                for c in 0..3 {
                    bundle.yarns.now[node][c][l] = position[c];
                    bundle.velocity[node][c][l] = velocity[c];
                }
                if windy && w > 0.0 {
                    let wind = air(position);
                    if !wind.is_finite() {
                        return Err("non-finite air velocity");
                    }
                    for c in 0..3 {
                        bundle.air[node][c][l] = wind[c];
                    }
                }
            }
        }
        Ok(bundle)
    }

    /// Applies gravity and drag, then moves every vertex along its velocity. The drag is
    /// implicit in the relative velocity, so fine fibers stay stable in strong wind.
    fn predict(&mut self, solver: &Solver) {
        let last = self.velocity.len() - 1;
        let [square, root, linear] = solver.drag;
        for i in 0..=last {
            let (v, w, here) = (self.velocity[i], self.yarns.inv_mass[i], self.yarns.now[i]);
            // The vertex before this one has already moved.
            let before = if i > 0 { self.yarns.old[i - 1] } else { here };
            let after = self.yarns.now[(i + 1).min(last)];
            let along = lane3(|c, l| after[c][l] - before[c][l]);
            let square_length = dot(&along, &along);
            let relative = lane3(|c, l| self.air[i][c][l] - v[c][l]);
            let share: Lane = {
                let projection = dot(&relative, &along);
                from_fn(|l| projection[l] / square_length[l].max(MIN_LENGTH * MIN_LENGTH))
            };
            let across = lane3(|c, l| relative[c][l] - along[c][l] * share[l]);
            let speed: Lane = {
                let square = dot(&across, &across);
                from_fn(|l| square[l].sqrt())
            };
            // Skin friction acts half as strongly along a slender rod as across it.
            let viscous: Lane = from_fn(|l| root * speed[l].sqrt() + linear);
            let grip: Lane = from_fn(|l| square * speed[l] + viscous[l]);
            let slide: Lane = from_fn(|l| 0.5 * viscous[l]);
            // Take the gains from the current speed and apply them after gravity, so that
            // a falling strand settles at its exact terminal speed.
            let share: Lane = {
                let fall = solver.fall;
                let drop: Lane = from_fn(|l| {
                    fall[0] * along[0][l] + fall[1] * along[1][l] + fall[2] * along[2][l]
                });
                from_fn(|l| share[l] - drop[l] / square_length[l].max(MIN_LENGTH * MIN_LENGTH))
            };
            let v = lane3(|c, l| {
                if w[l] > 0.0 {
                    let relative = relative[c][l] - solver.fall[c];
                    let along = along[c][l] * share[l];
                    let gain = (relative - along) * (grip[l] / (1.0 + grip[l]))
                        + along * (slide[l] / (1.0 + slide[l]));
                    v[c][l] + solver.fall[c] + gain
                } else {
                    v[c][l]
                }
            });
            self.velocity[i] = v;
            self.yarns.old[i] = here;
            self.yarns.now[i] = lane3(|c, l| here[c][l] + v[c][l] * solver.contact.substep);
        }
    }

    /// Writes the lanes back, strand by strand.
    fn store<'a>(
        &self,
        nodes: usize,
        positions: &mut [&'a mut [f32]; 3],
        velocities: &mut [&'a mut [f32]; 3],
    ) -> Result<(), &'static str> {
        let mut finite = true;
        for (from, to) in [(&self.yarns.now, positions), (&self.velocity, velocities)] {
            for (c, to) in to.iter_mut().enumerate() {
                for (l, strand) in to.chunks_exact_mut(nodes).enumerate() {
                    for (to, from) in strand.iter_mut().zip(from) {
                        *to = from[c][l];
                        finite &= to.is_finite();
                    }
                }
            }
        }
        if finite {
            Ok(())
        } else {
            Err("non-finite strand update")
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::backend::CpuRayonBackend;
    use crate::sdf::sd_cylinder_y;

    const VACUUM: StrandStep = StrandStep {
        dt: 1.0 / 30.0,
        substeps: 16,
        gravity: Vec3::new(0.0, -9.81, 0.0),
        air_density: 0.0,
        air_viscosity: 0.0,
    };

    fn open_space(_: Vec3) -> SdfSample {
        SdfSample::new(f32::INFINITY, 0)
    }

    fn still_air(_: Vec3) -> Vec3 {
        Vec3::ZERO
    }

    fn advance(strands: &mut Strands, step: StrandStep, steps: u32) {
        for _ in 0..steps {
            strands
                .step_with(&CpuRayonBackend, step, still_air, open_space)
                .unwrap();
        }
    }

    #[track_caller]
    fn close(actual: f32, expected: f32, tolerance: f32) {
        assert!(
            (actual / expected - 1.0).abs() < tolerance,
            "{actual} instead of {expected}"
        );
    }

    #[test]
    fn drag_fit_follows_the_published_cylinder_drag() {
        let fit = |re: f32| DRAG[0] + DRAG[1] / re.sqrt() + DRAG[2] / re;
        for i in 0..=70 {
            // Reynolds numbers from 0.1 to 316.
            let re = 10_f32.powf(i as f32 * 0.05 - 1.0);
            let measured = 1.18 + 6.8 / re.powf(0.89) + 1.96 / re.sqrt()
                - 0.0004 * re / (1.0 + 3.64e-7 * re * re);
            close(fit(re), measured, 0.06);
        }
        // Lamb's solution for slow flow is independent of that correlation.
        let lamb = |re: f32| 8.0 * PI / (re * (0.5 - 0.577_215_7 + (8.0 / re).ln()));
        close(fit(0.1), lamb(0.1), 0.07);
    }

    #[test]
    fn falling_strands_reach_the_speed_at_which_drag_carries_the_weight() {
        for fiber in [Fiber::HAIR, Fiber::SILK, Fiber::WOOL] {
            // The first strand falls flat, the second one upright.
            let place = |strand, s| {
                if strand == 0 {
                    Vec3::X * s
                } else {
                    Vec3::Y * s
                }
            };
            let mut strands = Strands::new(2, 9, fiber, |_| 0.1, place).unwrap();
            let step = StrandStep::default();
            advance(&mut strands, step, 90);
            let weight = fiber.linear_density * 9.81;
            let flat = -strands.velocities.get(4).y;
            let re = step.air_density * flat * fiber.diameter / step.air_viscosity;
            let coefficient = DRAG[0] + DRAG[1] / re.sqrt() + DRAG[2] / re;
            let lift = 0.5 * step.air_density * fiber.diameter * flat * flat * coefficient;
            close(lift, weight, 0.01);
            // Upright only the viscous part at zero cross flow holds it back.
            let upright = -strands.velocities.get(9 + 4).y;
            let limit = weight / (0.25 * DRAG[2] * step.air_viscosity);
            if fiber == Fiber::HAIR {
                close(upright, limit, 0.02);
            } else {
                assert!(upright > flat && upright < limit);
            }
        }
    }

    #[test]
    fn hanging_strands_stretch_by_the_analytic_amount_for_any_length_and_sampling() {
        // Under its own weight a strand grows by density * g * length² / (2 * stiffness).
        let fiber = Fiber {
            stretch_stiffness: 0.05,
            damping: 0.02,
            ..Fiber::COTTON
        };
        let length = |strand| 0.5 + 0.1 * strand as f32;
        for nodes in [2, 9, 40] {
            let place = |_, s| Vec3::NEG_Y * s;
            let mut strands = Strands::new(11, nodes, fiber, length, place).unwrap();
            for strand in 0..11 {
                strands.pin(strand, 0);
            }
            advance(&mut strands, VACUUM, 60);
            for strand in 0..11 {
                let rest = length(strand);
                let tip = strands.positions.get(strands.index(strand, nodes - 1));
                close(
                    -tip.y - rest,
                    fiber.linear_density * 9.81 * rest * rest / 0.1,
                    0.03,
                );
                assert!((strands.length(strand) - rest).abs() < 1e-6);
            }
        }
    }

    #[test]
    fn clamped_filament_sags_like_a_cantilever() {
        let fiber = Fiber {
            damping: 0.02,
            ..Fiber::NYLON
        };
        for segments in [10, 20] {
            // Two pinned vertices clamp the slope. Bending starts halfway between them.
            let spacing = 0.08 / segments as f32;
            let free = 0.08 + 0.5 * spacing;
            let rest = 0.08 + spacing;
            let mut strands =
                Strands::new(1, segments + 2, fiber, |_| rest, |_, s| Vec3::X * s).unwrap();
            strands.pin(0, 0);
            strands.pin(0, 1);
            advance(&mut strands, VACUUM, 60);
            // The tip drops by density * g * length⁴ / (8 * rigidity).
            let expected =
                fiber.linear_density * 9.81 * free.powi(4) / (8.0 * fiber.bending_rigidity);
            close(-strands.positions.get(segments + 1).y, expected, 0.03);
        }
    }

    #[test]
    fn slack_thread_hangs_in_a_catenary() {
        let (span, rest) = (0.6_f32, 1.0_f32);
        // Start as a V between both ends.
        let depth = (0.25 * (rest * rest - span * span)).sqrt();
        let place = |_, s: f32| {
            let t = s / rest;
            Vec3::new(span * t, -depth * (1.0 - (2.0 * t - 1.0).abs()), 0.0)
        };
        let fiber = Fiber {
            bending_rigidity: 1e-11,
            damping: 0.02,
            ..Fiber::SILK
        };
        let mut strands = Strands::new(1, 65, fiber, |_| rest, place).unwrap();
        strands.pin(0, 0);
        strands.pin(0, 64);
        // Thick air stops the swinging.
        let step = StrandStep {
            air_viscosity: 3e-4,
            ..StrandStep::default()
        };
        advance(&mut strands, step, 240);
        // The scale a of y = a * cosh(x / a) follows from 2 a * sinh(span / 2a) = rest.
        let (mut low, mut high) = (0.05_f32, 1.0_f32);
        for _ in 0..40 {
            let a = 0.5 * (low + high);
            if 2.0 * a * (span / (2.0 * a)).sinh() > rest {
                low = a;
            } else {
                high = a;
            }
        }
        let height = |x: f32| low * ((x - 0.5 * span) / low).cosh();
        for node in 0..65 {
            let p = strands.positions.get(node);
            let expected = height(p.x) - height(0.0);
            assert!((p.y - expected).abs() < 1e-3, "{p} instead of {expected}");
        }
    }

    #[test]
    fn hanging_thread_swings_at_the_frequency_of_a_heavy_chain() {
        // The slowest mode of a chain follows the Bessel function J0. Its first zero gives
        // a period of 4 pi / 2.4048 * sqrt(length / g).
        let fiber = Fiber {
            bending_rigidity: 1e-11,
            damping: 0.0,
            ..Fiber::COTTON
        };
        let lean = 0.02_f32;
        let place = |_, s: f32| Vec3::new(lean * s, -s, 0.0);
        let mut strands = Strands::new(1, 33, fiber, |_| 0.5, place).unwrap();
        strands.pin(0, 0);
        let step = StrandStep {
            dt: 1.0 / 240.0,
            substeps: 8,
            ..VACUUM
        };
        // A straight chain also excites faster modes. Averaging the strand with the weights
        // of the slowest one hides them.
        let mode = |s: f32| {
            let x2 = 0.25 * 2.4048 * 2.4048 * (1.0 - s);
            // Series of J0.
            1.0 - x2 + x2 * x2 / 4.0 - x2.powi(3) / 36.0 + x2.powi(4) / 576.0
        };
        let sway = |strands: &Strands| {
            (0..33)
                .map(|i| strands.positions.get(i).x * mode(i as f32 / 32.0))
                .sum::<f32>()
        };
        let (mut before, mut crossings) = (sway(&strands), Vec::new());
        for i in 1..=600 {
            advance(&mut strands, step, 1);
            let now = sway(&strands);
            if (before > 0.0) != (now > 0.0) {
                crossings.push(i as f32 - now / (now - before));
            }
            before = now;
        }
        assert!(crossings.len() >= 3, "{crossings:?}");
        let half = (crossings[crossings.len() - 1] - crossings[0]) / (crossings.len() - 1) as f32;
        let expected = 4.0 * PI / 2.4048 * (0.5_f32 / 9.81).sqrt();
        close(2.0 * half / 240.0, expected, 0.01);
    }

    #[test]
    fn thread_in_steady_wind_leans_until_drag_and_weight_balance() {
        let (fiber, wind) = (Fiber::COTTON, 1.5);
        let place = |_, s| Vec3::NEG_Y * s;
        let mut strands = Strands::new(1, 33, fiber, |_| 0.4, place).unwrap();
        strands.pin(0, 0);
        for _ in 0..180 {
            strands
                .step_with(
                    &CpuRayonBackend,
                    StrandStep::default(),
                    |_| Vec3::X * wind,
                    open_space,
                )
                .unwrap();
        }
        // The whole strand hangs straight at the angle where both cancel across it.
        let lean = strands.positions.get(32).normalize();
        let (sin, cos) = (lean.x, -lean.y);
        let across = wind * cos;
        let re = 1.2 * across * fiber.diameter / 1.8e-5;
        let coefficient = DRAG[0] + DRAG[1] / re.sqrt() + DRAG[2] / re;
        let push = 0.5 * 1.2 * fiber.diameter * across * across * coefficient;
        assert!(sin > 0.3);
        close(push, fiber.linear_density * 9.81 * sin, 0.02);
    }

    #[test]
    fn a_thread_over_a_rod_slips_beyond_the_capstan_limit_as_fast_as_predicted() {
        let (friction, gravity) = (0.3_f32, 9.81);
        let fiber = Fiber {
            friction,
            bending_rigidity: 1e-11,
            ..Fiber::COTTON
        };
        let radius = 0.05 + 0.5 * fiber.diameter;
        // The rod lies along Z.
        let rod = |p: Vec3| SdfSample::new(sd_cylinder_y(Vec3::new(p.x, p.z, p.y), 0.05, 9.0), 1);
        // Over half a turn friction multiplies the tension by up to exp(friction * pi). The
        // weight of the thread on the rod adds to its grip.
        let grip = (friction * PI).exp();
        let lying = 2.0 * friction * radius / (1.0 + friction * friction);
        let short = 0.1;
        let limit = (short + lying) * grip + lying;
        for (share, seconds) in [(0.9, 0.5), (1.3, 0.25)] {
            let (wrap, long) = (PI * radius, share * limit);
            let place = |_, s: f32| {
                if s < short {
                    Vec3::new(-radius, s - short, 0.0)
                } else if s < short + wrap {
                    let angle = (s - short) / radius;
                    Vec3::new(-angle.cos(), angle.sin(), 0.0) * radius
                } else {
                    Vec3::new(radius, short + wrap - s, 0.0)
                }
            };
            let rest = short + wrap + long;
            let mut strands = Strands::new(1, 161, fiber, |_| rest, place).unwrap();
            let start = strands.positions.get(0).y;
            let step = StrandStep {
                dt: seconds / 10.0,
                substeps: 100,
                ..VACUUM
            };
            for _ in 0..10 {
                strands
                    .step_with(&CpuRayonBackend, step, still_air, rod)
                    .unwrap();
            }
            let climbed = strands.positions.get(0).y - start;
            // Integrate the motion of the whole thread.
            let (mut x, mut v, h) = (0.0_f32, 0.0_f32, seconds / 1000.0);
            for _ in 0..1000 {
                let (up, down) = (short - x, long + x);
                let drive = gravity * (down - (up + lying) * grip - lying) + v * v * (grip - 1.0);
                let inertia = down + up * grip + radius / friction * (grip - 1.0);
                v = (v + drive / inertia * h).max(0.0);
                x += v * h;
            }
            if share < 1.0 {
                assert!(climbed.abs() < 5e-4, "{climbed}");
            } else {
                close(climbed, x, 0.15);
            }
        }
    }

    #[test]
    fn a_storm_whips_threads_around_but_does_not_stretch_them() {
        // One linear solve per substep let these threads grow to many times their length.
        // The wind carries them up to four segments far in a substep.
        let wind = |p: Vec3, t: f32| {
            let gust = (3.0 * t + p.x).fract() - 0.5;
            Vec3::new(9.0 * gust, 12.0 * (p.z + gust), 20.0 + 16.0 * gust)
        };
        for fiber in [Fiber::SILK, Fiber::HAIR, Fiber::NYLON] {
            // The second thread starts as a slack V.
            let place = |strand, s: f32| match strand {
                1 => Vec3::new(0.6 * s.min(0.7 - s), -0.8 * s, 0.1),
                _ => Vec3::new(0.0, -s, 0.2 * strand as f32),
            };
            let mut strands = Strands::new(3, 71, fiber, |_| 0.7, place).unwrap();
            let mut strains = [0.0_f32; 3];
            // The first thread is held at one end, the second at both, the third flies away.
            for (strand, node) in [(0, 0), (1, 0), (1, 70)] {
                strands.pin(strand, node);
            }
            for frame in 0..12 {
                let t = frame as f32 / 30.0;
                strands
                    .step_with(
                        &CpuRayonBackend,
                        StrandStep::default(),
                        |p| wind(p, t),
                        open_space,
                    )
                    .unwrap();
                for (i, (a, b)) in strands.segments().enumerate() {
                    let strain = &mut strains[i / 70];
                    *strain = strain.max(a.distance(b) / 0.01 - 1.0);
                }
            }
            assert!(strains.iter().all(|&s| s < 0.05), "{strains:?}");
            for node in [0, 70] {
                let held = strands.positions.get(strands.index(1, node));
                assert!(held.distance(place(1, 0.01 * node as f32)) < 1e-6);
            }
        }
    }

    #[test]
    fn a_moving_pin_drags_the_strand_and_unpinning_restores_the_mass() {
        let mut strands = Strands::new(1, 17, Fiber::WOOL, |_| 0.4, |_, s| Vec3::X * s).unwrap();
        strands.pin(0, 0);
        strands.velocities.set(0, Vec3::NEG_X * 0.5);
        let floating = StrandStep {
            gravity: Vec3::ZERO,
            ..VACUUM
        };
        advance(&mut strands, floating, 60);
        assert!((strands.positions.get(0).x + 1.0).abs() < 1e-3);
        assert!((strands.positions.get(16).x + 0.6).abs() < 0.02);
        assert_eq!(strands.tangent(0, 8), Vec3::X);
        strands.unpin(0, 0);
        assert_eq!(strands.inv_mass[0], strands.inv_mass[16]);
    }

    #[test]
    fn each_strand_moves_as_if_it_were_alone() {
        // Different lengths share a group of eight, and 11 strands leave lanes unused.
        let length = |strand: usize| 0.2 + 0.05 * strand as f32;
        let place = |strand: usize, s: f32| Vec3::new(0.6 * s, 0.3 - 0.8 * s, strand as f32 * 0.1);
        let ground = |p: Vec3| SdfSample::new(p.y + 0.1, 1);
        let wind = |p: Vec3| Vec3::new(3.0 + p.z, 0.0, 2.0 * p.x);
        let run = |mut strands: Strands| {
            for strand in 0..strands.count() {
                strands.pin(strand, 0);
            }
            for _ in 0..5 {
                strands
                    .step_with(&CpuRayonBackend, StrandStep::default(), wind, ground)
                    .unwrap();
            }
            strands
        };
        let all = run(Strands::new(11, 13, Fiber::SILK, length, place).unwrap());
        for strand in 0..11 {
            let one = Strands::new(
                1,
                13,
                Fiber::SILK,
                |_| length(strand),
                |_, s| place(strand, s),
            );
            let one = run(one.unwrap());
            for node in 0..13 {
                let i = all.index(strand, node);
                assert_eq!(all.positions.get(i), one.positions.get(node));
                assert_eq!(all.velocities.get(i), one.velocities.get(node));
            }
        }
    }

    #[test]
    fn segments_join_the_vertices_of_each_strand_only() {
        let place = |strand: usize, s: f32| Vec3::new(s, strand as f32, 0.0);
        let strands = Strands::new(2, 3, Fiber::HAIR, |_| 2.0, place).unwrap();
        let expected = [(0.0, 0.0), (1.0, 0.0), (0.0, 1.0), (1.0, 1.0)]
            .map(|(x, y)| (Vec3::new(x, y, 0.0), Vec3::new(x + 1.0, y, 0.0)));
        assert_eq!(strands.segments().collect::<Vec<_>>(), expected);
        let none = Strands::new(0, 3, Fiber::HAIR, |_| 1.0, place).unwrap();
        assert_eq!(none.segments().count(), 0);
    }

    #[test]
    fn invalid_input_and_failed_steps_leave_the_state_unchanged() {
        let place = |strand: usize, s: f32| Vec3::new(s, 0.0, strand as f32);
        let new = |count, nodes, length: f32, fiber| {
            Strands::new(count, nodes, fiber, move |_| length, place)
        };
        assert!(new(3, 1, 1.0, Fiber::SILK).is_err());
        assert!(new(usize::MAX, 3, 1.0, Fiber::SILK).is_err());
        assert!(new(0, usize::MAX, 1.0, Fiber::SILK).is_err());
        for length in [0.0, -1.0, f32::NAN, f32::INFINITY, 1e-37] {
            assert!(new(3, 3, length, Fiber::SILK).is_err(), "{length}");
        }
        for bad in [0.0, -1.0, f32::NAN, f32::INFINITY] {
            for fiber in [
                Fiber {
                    bending_rigidity: bad,
                    ..Fiber::SILK
                },
                Fiber {
                    diameter: bad,
                    ..Fiber::SILK
                },
            ] {
                assert!(new(3, 3, 1.0, fiber).is_err());
            }
        }
        assert!(Strands::new(1, 3, Fiber::SILK, |_| 1.0, |_, _| Vec3::NAN).is_err());

        for count in [1, 8, 13] {
            let mut strands = new(count, 6, 0.5, Fiber::SILK).unwrap();
            advance(&mut strands, StrandStep::default(), 1);
            let before = strands.state_hash();
            let step = StrandStep::default();
            for bad in [
                StrandStep { dt: -1.0, ..step },
                StrandStep {
                    dt: f32::MIN_POSITIVE,
                    ..step
                },
                StrandStep {
                    substeps: 0,
                    ..step
                },
                StrandStep {
                    gravity: Vec3::NAN,
                    ..step
                },
                StrandStep {
                    air_density: -1.0,
                    ..step
                },
                StrandStep {
                    air_viscosity: f32::NAN,
                    ..step
                },
                StrandStep {
                    gravity: Vec3::splat(f32::MAX),
                    ..step
                },
            ] {
                assert!(strands
                    .step_with(&CpuRayonBackend, bad, still_air, open_space)
                    .is_err());
            }
            // One bad sample at the last vertex must not advance the others.
            let last = strands.positions.get(strands.positions.len() - 1);
            let gust = |p: Vec3| if p == last { Vec3::NAN } else { Vec3::Y };
            assert!(strands
                .step_with(&CpuRayonBackend, step, gust, open_space)
                .is_err());
            for bad in [f32::NAN, f32::NEG_INFINITY] {
                let hole = |p: Vec3| {
                    let far = p.z > last.z - 0.5 && p.x > last.x - 0.01;
                    SdfSample::new(if far { bad } else { f32::INFINITY }, 1)
                };
                assert!(strands
                    .step_with(&CpuRayonBackend, step, still_air, hole)
                    .is_err());
            }
            let still = StrandStep { dt: 0.0, ..step };
            advance(&mut strands, still, 1);
            assert_eq!(strands.state_hash(), before);
            strands.velocities.y.pop();
            assert!(strands
                .step_with(&CpuRayonBackend, step, still_air, open_space)
                .is_err());
        }
    }
}
