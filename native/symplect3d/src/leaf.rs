//! Leaves and other thin plates that flutter, tumble and fly in the wind.
//!
//! A [Leaf] holds the physical properties of a species in SI units. [Leaves] is a swarm of
//! them, each a rigid elliptical plate with six degrees of freedom. [Leaves::step_with]
//! takes any air velocity field and any SDF as closures, so the same wind and geometry can
//! drive leaves, cloth, particles and renders.
//!
//! The air acts through the quasi-steady model of falling plates by Andersen, Pesavento and
//! Wang (J. Fluid Mech. 541, 2005), extended here to three dimensions:
//! - The air that a blade pushes aside moves with it. This added mass follows from the
//!   potential flow around an elliptical disc, and it turns the blade broadside to the wind.
//! - Drag acts strongly through the blade and weakly along it, so an inclined blade glides.
//! - Rotation adds lift, so a tumbling blade drifts sideways. Drag slows the rotation.
//!
//! Light blades flutter and heavy ones tumble, as in the experiments. The model knows no
//! vortices, so expect mean speeds of the right size rather than the exact path of a leaf.
//!
//! [Leaves::step_with_contacts] also keeps the leaves apart, so that they can pile up.
//!
//! The solver works on fixed groups of eight leaves and uses only `+ - * /` and `sqrt`,
//! which IEEE 754 rounds exactly. Its output bits do not depend on the thread count.

use std::array::from_fn;
use std::f64::consts::{FRAC_PI_2, PI};
use std::ops::Range;

use glam::{Quat, Vec3};

use crate::backend::ComputeBackend;
use crate::math::Vec3SoA;
use crate::sdf::{checked_normal, SdfSample};

/// Leaves solved in lockstep. Fixed, so that no host property can change the result.
const LANES: usize = 8;
type Lane = [f32; LANES];

/// Mean of |s|³ over an ellipse of half-width 1, divided by the mean of s², where s is the
/// distance from the axis of rotation. Drag grows with the square of the speed, so its
/// torque follows |s|³. The value is 32 / (15 π).
const RIM_SPEED: f32 = 0.679_061_1;

/// Share of the wind speed that adds to the damping of the spin. The paper gives no value,
/// so this one is fitted. At 0.1 the measured plates move at about the right speed and heavy
/// discs tumble. At 0.25 some heavy discs only swing.
const WAKE_DAMPING: f32 = 0.1;

/// Leaves per parallel task.
const BLOCK: usize = 8 * LANES;

/// Values that one SSE or NEON instruction takes.
const WIDTH: usize = 4;

/// The points of a blade that contacts test, in shares of half its length and half its width.
const POINTS: [[f32; 2]; 5] = [[0.0, 0.0], [1.0, 0.0], [-1.0, 0.0], [0.0, 1.0], [0.0, -1.0]];

/// Spheres that stand for one blade in contacts between leaves.
const SPHERES: usize = 7;

// Settings of the contacts between leaves, chosen so that a hundred leaves in a tray come
// to rest with their middle spheres less than a fifth of a radius inside each other.

/// Passes over the contacts in each substep.
const ITERATIONS: u32 = 8;
/// How many contacts of one leaf may act with their full impulse. With more of them, each
/// gives the same smaller share to both of its leaves.
const RELAXATION: f32 = 8.0;
/// Share of an overlap that a substep undoes by moving the two leaves.
const PUSH: f32 = 0.5;
/// Share of an overlap that sets the speed at which the leaves part.
const BIAS: f32 = 0.2;
/// Fastest speed, in m/s, that an overlap asks two leaves to part with.
const MAX_PARTING: f32 = 0.1;

/// Physical properties of a leaf of size 1 in SI units. Its outline is an ellipse.
///
/// The presets are representative values for telling species apart, not measurements. Use
/// struct update syntax to adjust them, for example to add the weight of rain.
///
/// ```
/// use symplect3d::leaf::Leaf;
///
/// let soaked = Leaf { area_density: 0.12, ..Leaf::MAPLE };
/// assert!(soaked.terminal_speed(9.81, 1.2) > Leaf::MAPLE.terminal_speed(9.81, 1.2));
/// ```
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Leaf {
    /// Length from the base to the tip in m, along the X axis of the blade.
    pub length: f32,
    /// Width in m, along the Z axis of the blade.
    pub width: f32,
    /// Thickness in m. Colliders keep the middle of the blade half of this away.
    pub thickness: f32,
    /// Mass per area in kg/m².
    pub area_density: f32,
    /// Drag coefficient for air moving through the blade, along its Y axis. The lift of an
    /// inclined blade follows from it.
    pub normal_drag: f32,
    /// Drag coefficient for air moving along the blade.
    pub edge_drag: f32,
    /// Lift coefficient of the rotation about an axis within the blade. Fits to measured
    /// plates range from 1.0 to 1.4.
    pub spin_lift: f32,
    /// Coulomb friction coefficient against colliders.
    pub friction: f32,
}

impl Leaf {
    /// Small, light and dry, like the Japanese maple in autumn.
    pub const MAPLE: Self = Self {
        length: 0.055,
        width: 0.050,
        thickness: 0.15e-3,
        area_density: 0.05,
        normal_drag: 1.2,
        edge_drag: 0.12,
        spin_lift: 1.1,
        friction: 0.5,
    };
    /// A broad, fleshy fan.
    pub const GINKGO: Self = Self {
        length: 0.055,
        width: 0.075,
        thickness: 0.3e-3,
        area_density: 0.11,
        ..Self::MAPLE
    };
    /// Green, glossy and heavy, torn from an evergreen camphor tree.
    pub const CAMPHOR: Self = Self {
        length: 0.09,
        width: 0.042,
        thickness: 0.25e-3,
        area_density: 0.14,
        friction: 0.4,
        ..Self::MAPLE
    };
    /// Long and narrow, so it spins quickly about its length.
    pub const BAMBOO: Self = Self {
        length: 0.12,
        width: 0.014,
        thickness: 0.12e-3,
        area_density: 0.06,
        ..Self::MAPLE
    };

    /// Speed in m/s at which a blade sinks flat through still air.
    pub fn terminal_speed(&self, gravity: f32, air_density: f32) -> f32 {
        (2.0 * self.area_density * gravity / (air_density * self.normal_drag)).sqrt()
    }

    fn validate(&self) -> Result<(), &'static str> {
        let positive = [self.length, self.width, self.area_density];
        let nonnegative = [
            self.thickness,
            self.normal_drag,
            self.edge_drag,
            self.spin_lift,
            self.friction,
        ];
        if positive.iter().all(|v| v.is_finite() && *v > 0.0)
            && nonnegative.iter().all(|v| v.is_finite() && *v >= 0.0)
        {
            Ok(())
        } else {
            Err("leaf needs a finite positive outline and density, and no negative values")
        }
    }
}

/// Time step and environment of [Leaves::step_with]. The default is one frame at 30 fps.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct LeafStep {
    /// Duration of the whole step in seconds.
    pub dt: f32,
    /// Solver substeps within `dt`. The default of 2 ms each suits winds up to about 10 m/s.
    /// In a storm light leaves then tumble too slowly, so use 0.5 ms at 30 m/s. Against
    /// 0.13 ms the mean speed of the blade tips was within 15% in both cases.
    pub substeps: u32,
    /// Gravity in m/s².
    pub gravity: Vec3,
    /// Air density in kg/m³. Zero gives a vacuum.
    pub air_density: f32,
}

impl Default for LeafStep {
    fn default() -> Self {
        Self {
            dt: 1.0 / 30.0,
            substeps: 16,
            gravity: Vec3::NEG_Y * 9.81,
            air_density: 1.2,
        }
    }
}

/// A swarm of leaves of one species, each with its own size.
///
/// ```
/// use symplect3d::backend::CpuRayonBackend;
/// use symplect3d::glam::{Quat, Vec3};
/// use symplect3d::leaf::{Leaf, LeafStep, Leaves};
/// use symplect3d::sdf::SdfSample;
///
/// // Drop a maple leaf, tilted by a tenth of a radian, onto the ground in a light breeze.
/// // Quat::from_rotation_z would round differently on other platforms. push normalizes.
/// let mut leaves = Leaves::new(Leaf::MAPLE)?;
/// leaves.push(Vec3::Y, Vec3::ZERO, Quat::from_xyzw(0.0, 0.0, 0.05, 1.0), 1.0)?;
/// let ground = |p: Vec3| SdfSample::new(p.y, 0);
/// for _ in 0..180 {
///     leaves.step_with(&CpuRayonBackend::new(), LeafStep::default(), |_| Vec3::X, ground)?;
/// }
/// // It has landed downwind.
/// assert!(leaves.positions.get(0).y < 0.04, "{}", leaves.positions.get(0));
/// assert!(leaves.positions.get(0).x > 1.0, "{}", leaves.positions.get(0));
/// # Ok::<(), &'static str>(())
/// ```
#[derive(Debug, Clone)]
pub struct Leaves {
    /// Centers of the blades in m.
    pub positions: Vec3SoA,
    pub velocities: Vec3SoA,
    /// Angular velocities in rad/s along the axes of the world.
    pub spins: Vec3SoA,
    /// Unit quaternions as `[x, y, z, w]`, from the axes of the blade to the world.
    orientations: Vec<[f32; 4]>,
    sizes: Vec<f32>,
    leaf: Leaf,
}

impl Leaves {
    /// An empty swarm.
    pub fn new(leaf: Leaf) -> Result<Self, &'static str> {
        leaf.validate()?;
        Ok(Self {
            positions: Vec3SoA::default(),
            velocities: Vec3SoA::default(),
            spins: Vec3SoA::default(),
            orientations: Vec::new(),
            sizes: Vec::new(),
            leaf,
        })
    }

    /// Adds a leaf without spin. `size` between 0.01 and 100 scales its outline but not its
    /// thickness or mass per area. `orientation` turns the blade out of the XZ plane.
    pub fn push(
        &mut self,
        position: Vec3,
        velocity: Vec3,
        orientation: Quat,
        size: f32,
    ) -> Result<(), &'static str> {
        let turn = orientation.to_array();
        let length = turn.iter().map(|v| v * v).sum::<f32>().sqrt();
        if !position.is_finite() || !velocity.is_finite() {
            return Err("leaf position and velocity must be finite");
        }
        if !length.is_finite() || length < 1e-6 || !(0.01..=100.0).contains(&size) {
            return Err("leaf needs a valid orientation and a size between 0.01 and 100");
        }
        self.positions.push(position);
        self.velocities.push(velocity);
        self.spins.push(Vec3::ZERO);
        self.orientations.push(turn.map(|v| v / length));
        self.sizes.push(size);
        Ok(())
    }

    pub fn len(&self) -> usize {
        self.sizes.len()
    }

    pub fn is_empty(&self) -> bool {
        self.sizes.is_empty()
    }

    pub fn leaf(&self) -> &Leaf {
        &self.leaf
    }

    pub fn size(&self, i: usize) -> f32 {
        self.sizes[i]
    }

    /// Rotation from the axes of the blade to the world.
    pub fn orientation(&self, i: usize) -> Quat {
        Quat::from_array(self.orientations[i])
    }

    /// Turns a leaf. Unlike [Leaves::push], which divides by the length, this keeps every bit
    /// of `orientation`, so that a swarm saved with [Leaves::orientation] resumes exactly.
    /// Its length must lie within 0.0001 of 1.
    ///
    /// # Panics
    ///
    /// Panics if the orientation is valid and there is no leaf `i`.
    pub fn set_orientation(&mut self, i: usize, orientation: Quat) -> Result<(), &'static str> {
        let turn = orientation.to_array();
        let length = turn.iter().map(|v| v * v).sum::<f32>().sqrt();
        // False for NaN and infinity.
        if !(0.9999..=1.0001).contains(&length) {
            return Err("leaf orientation must have unit length");
        }
        self.orientations[i] = turn;
        Ok(())
    }

    /// Unit normal of the upper side of the blade.
    pub fn normal(&self, i: usize) -> Vec3 {
        rotate(self.orientations[i], [0.0, 1.0, 0.0]).into()
    }

    /// Maps a world position into the frame of a blade, with its center at the origin, its
    /// tip along X and its normal along Y. Lengths stay in m, so an SDF in this frame is
    /// also a distance in the world.
    #[inline]
    pub fn to_blade(&self, i: usize, p: Vec3) -> Vec3 {
        let q = self.orientations[i];
        rotate(inverse(q), (p - self.positions.get(i)).to_array()).into()
    }

    /// FNV-1a hash of the raw state bits, for reproducibility checks.
    pub fn state_hash(&self) -> u64 {
        [&self.positions, &self.velocities, &self.spins]
            .into_iter()
            .flat_map(|v| [&v.x, &v.y, &v.z])
            .flatten()
            .chain(self.orientations.iter().flatten())
            .flat_map(|v| v.to_bits().to_le_bytes())
            .fold(0xcbf2_9ce4_8422_2325, |hash, byte| {
                (hash ^ u64::from(byte)).wrapping_mul(0x100_0000_01b3)
            })
    }

    /// Centers in world space and the common radius of the seven spheres that stand for
    /// leaf `i` in [Leaves::step_with_contacts]. They lie within the elliptical blade and
    /// are a quarter of its narrower width across, or a twelfth of its longer one if that
    /// is more.
    ///
    /// # Panics
    ///
    /// Panics if there is no leaf `i`.
    pub fn contact_spheres(&self, i: usize) -> ([Vec3; 7], f32) {
        let (offsets, radius) = sphere_layout(&self.leaf);
        let (size, turn, center) = (self.sizes[i], self.orientations[i], self.positions.get(i));
        let centers = offsets.map(|o| center + Vec3::from_array(rotate(turn, o.map(|v| v * size))));
        (centers, radius * size)
    }

    /// Advances all leaves by `step.dt`.
    ///
    /// `air` returns the air velocity in m/s. It is sampled once per leaf per step at the
    /// center of the blade. Leaves are scattered, so pass
    /// [WindField::sample](crate::field::WindField::sample) rather than `at_time`.
    ///
    /// `collider` is a static SDF in world space that never overestimates the distance.
    /// Leaves far from it need one evaluation per step. Near a surface each substep tests
    /// the center and the four ends of the blade, so the rim between them can dip in. Leaves
    /// do not bounce, and friction holds them back. Use a distance of `f32::INFINITY` for
    /// open space. A NaN or negative infinity fails the step. Colliders thinner than the
    /// distance travelled in one substep can be missed, and leaves pass through each other.
    /// Use [Leaves::step_with_contacts] to keep them apart. Both closures must be pure to
    /// keep the result reproducible.
    ///
    /// The state stays unchanged if the input is invalid or a result is not finite.
    pub fn step_with<B, A, C>(
        &mut self,
        backend: &B,
        step: LeafStep,
        air: A,
        collider: C,
    ) -> Result<(), &'static str>
    where
        B: ComputeBackend + ?Sized,
        A: Fn(Vec3) -> Vec3 + Send + Sync,
        C: Fn(Vec3) -> SdfSample + Send + Sync,
    {
        self.check(&step)?;
        if step.dt == 0.0 || self.is_empty() {
            return Ok(());
        }
        let solver = Solver::new(&self.leaf, &step)?;
        let mut next = self.clone();
        let mut blocks: Vec<_> = next
            .positions
            .chunks_mut(0, BLOCK)
            .zip(next.velocities.chunks_mut(0, BLOCK))
            .zip(next.spins.chunks_mut(0, BLOCK))
            .zip(next.orientations.chunks_mut(BLOCK))
            .map(|(((p, v), w), q)| (p, v, w, q))
            .collect();
        backend.try_for_each_mut(&mut blocks, |b, (p, v, w, q)| {
            let first = b * BLOCK;
            let last = first + q.len();
            // A second attempt must not sample the air again.
            let mut winds = [None; BLOCK];
            let mut solve = |own: Range<usize>| -> Result<(), &'static str> {
                let mut flights = [Flight::default(); BLOCK / LANES];
                let flights = &mut flights[..own.len().div_ceil(LANES)];
                let wind = |i: usize, center| *winds[i - first].get_or_insert_with(|| air(center));
                self.load(&solver, own.clone(), wind, flights)?;
                let mut landed = Landed::EMPTY;
                for _ in 0..step.substeps {
                    for flight in flights.iter_mut() {
                        solver.advance(flight);
                    }
                    solver.touch(flights, own.len(), &mut landed, &collider)?;
                }
                for (k, i) in own.enumerate() {
                    let (position, velocity, spin, turn) = flights[k / LANES].finish(k % LANES)?;
                    let i = i - first;
                    for c in 0..3 {
                        p[c][i] = position[c];
                        v[c][i] = velocity[c];
                        w[c][i] = spin[c];
                    }
                    q[i] = turn;
                }
                Ok(())
            };
            // Which error comes first must not depend on the size of a block, so look for it
            // in groups of eight leaves.
            solve(first..last).or_else(|_| {
                (first..last)
                    .step_by(LANES)
                    .try_for_each(|i| solve(i..last.min(i + LANES)))
            })
        })?;
        *self = next;
        Ok(())
    }

    /// [Leaves::step_with] with contacts between the leaves of this swarm.
    ///
    /// Each blade counts as the spheres of [Leaves::contact_spheres]. In every substep the
    /// overlapping spheres of two leaves make one contact, at their mean place and as deep
    /// as the deepest of them. The contact moves the leaves apart, shared by their masses,
    /// stops their approach, makes them part at up to 0.1 m/s and, with [Leaf::friction],
    /// opposes their slip. Eight passes each solve all contacts from the velocities of the
    /// pass before and add the results in the order of the leaves. A leaf with more than
    /// eight contacts takes a smaller share of each, as does its partner, so without
    /// gravity, air and colliders the total momentum stays. Colliders act after the
    /// contacts.
    ///
    /// The spheres leave gaps, so blades can cross at their rims and between spheres, and a
    /// leaf that moves farther than a sphere in one substep can pass through another.
    /// Leaves in a pile keep twitching by a few cm/s. Leaves of another swarm are not seen.
    /// The search uses a grid as wide as the largest leaf, so one much larger leaf or many
    /// leaves in one place make it slow: the number of pairs has no limit.
    pub fn step_with_contacts<B, A, C>(
        &mut self,
        backend: &B,
        step: LeafStep,
        air: A,
        collider: C,
    ) -> Result<(), &'static str>
    where
        B: ComputeBackend + ?Sized,
        A: Fn(Vec3) -> Vec3 + Send + Sync,
        C: Fn(Vec3) -> SdfSample + Send + Sync,
    {
        self.check(&step)?;
        if step.dt == 0.0 || self.is_empty() {
            return Ok(());
        }
        let count = self.len();
        if u32::try_from(count).is_err() {
            return Err("too many leaves for contacts");
        }
        let solver = Solver::new(&self.leaf, &step)?;
        let (offsets, radius) = sphere_layout(&self.leaf);
        let extent = offsets
            .iter()
            .map(|&o| dot(o, o).sqrt() + radius)
            .fold(0.0, f32::max);
        let largest = self.sizes.iter().copied().fold(0.0, f32::max);
        let shapes = Shapes {
            offsets,
            radius,
            extent,
            cell: 2.0 * extent * largest,
            friction: self.leaf.friction,
            substep: solver.substep,
        };

        let mut flights = vec![Flight::default(); count.div_ceil(LANES)];
        backend.try_for_each_mut(&mut flights, |f, flight| {
            let own = f * LANES..count.min((f + 1) * LANES);
            self.load(&solver, own, |_, p| air(p), std::slice::from_mut(flight))
        })?;

        let mut bodies = vec![Body::default(); count];
        let mut grid = vec![([0; 3], 0_u32); count];
        let mut blocks: Vec<Neighbors> = Vec::new();
        blocks.resize_with(count.div_ceil(BLOCK), Neighbors::default);
        let mut landed: Vec<Landed> = Vec::new();
        landed.resize_with(count.div_ceil(BLOCK), || Landed::EMPTY);
        let mut touches = vec![0_u32; count];
        let mut changes = vec![Change::default(); count];
        for _ in 0..step.substeps {
            backend.try_for_each_mut(&mut flights, |_, flight| {
                solver.advance(flight);
                Ok::<(), &'static str>(())
            })?;
            backend.try_for_each_mut(&mut bodies, |i, body| {
                *body = shapes.body(&flights[i / LANES], i % LANES);
                Ok::<(), &'static str>(())
            })?;
            for (i, (entry, body)) in grid.iter_mut().zip(&bodies).enumerate() {
                *entry = (shapes.cell_of(body.center), i as u32);
            }
            // The keys are unique, so the order does not depend on the sort.
            grid.sort_unstable();

            backend.try_for_each_mut(&mut blocks, |b, block| {
                let first = b * BLOCK;
                shapes.find(&bodies, &grid, first..count.min(first + BLOCK), block);
                Ok::<(), &'static str>(())
            })?;
            for (touches, found) in touches
                .iter_mut()
                .zip(blocks.iter().flat_map(|block| &block.counts))
            {
                *touches = *found;
            }
            changes.fill(Change::default());
            // Each pass starts from the velocities that the one before it left, so that
            // the weight of a pile reaches through more than one layer.
            for pass in 0..ITERATIONS {
                let mut parts: Vec<_> = changes.chunks_mut(BLOCK).collect();
                backend.try_for_each_mut(&mut parts, |b, part| {
                    let mut rest = blocks[b].contacts.as_slice();
                    for (k, change) in part.iter_mut().enumerate() {
                        let i = b * BLOCK + k;
                        let (own, others) = rest.split_at(touches[i] as usize);
                        rest = others;
                        change.velocity_step = [0.0; 3];
                        change.spin_step = [0.0; 3];
                        for contact in own {
                            let j = contact.other as usize;
                            let many = touches[i].max(touches[j]) as f32;
                            let share = (RELAXATION / many).min(1.0);
                            // Solve from the leaf with the lower number, so that both
                            // leaves of a pair get exactly opposite impulses.
                            let (pair, side) = if i < j {
                                ([&bodies[i], &bodies[j]], 0)
                            } else {
                                ([&bodies[j], &bodies[i]], 1)
                            };
                            shapes.solve(pair, contact, side, share, pass == 0, change);
                        }
                    }
                    Ok::<(), &'static str>(())
                })?;
                backend.try_for_each_mut(&mut bodies, |i, body| {
                    let change = &changes[i];
                    let velocity = rotate(body.turn, change.velocity_step);
                    body.velocity = from_fn(|c| body.velocity[c] + velocity[c]);
                    body.spin = from_fn(|c| body.spin[c] + change.spin_step[c]);
                    Ok::<(), &'static str>(())
                })?;
            }

            let mut parts: Vec<_> = flights.chunks_mut(BLOCK / LANES).zip(&mut landed).collect();
            backend.try_for_each_mut(&mut parts, |b, (flights, landed)| {
                let first = b * BLOCK;
                let own = BLOCK.min(count - first);
                for k in 0..own {
                    let (flight, l) = (&mut flights[k / LANES], k % LANES);
                    let change = &changes[first + k];
                    if touches[first + k] > 0 {
                        for c in 0..3 {
                            flight.velocity[c][l] += change.velocity[c];
                            flight.spin[c][l] += change.spin[c];
                            flight.moved[c][l] += change.moved[c];
                        }
                        flight.gap[l] -= dot(change.moved, change.moved).sqrt();
                    }
                }
                solver.touch(flights, own, landed, &collider)
            })?;
        }

        let mut next = self.clone();
        for i in 0..count {
            let (position, velocity, spin, turn) = flights[i / LANES].finish(i % LANES)?;
            next.positions.set(i, position.into());
            next.velocities.set(i, velocity.into());
            next.spins.set(i, spin.into());
            next.orientations[i] = turn;
        }
        *self = next;
        Ok(())
    }

    /// Loads some leaves into lanes one after another. `air` gets the number and the center
    /// of each and returns the air velocity there.
    fn load(
        &self,
        solver: &Solver,
        leaves: Range<usize>,
        mut air: impl FnMut(usize, Vec3) -> Vec3,
        flights: &mut [Flight],
    ) -> Result<(), &'static str> {
        for (k, i) in leaves.enumerate() {
            let center = self.positions.get(i);
            let wind = air(i, center);
            if !wind.is_finite() {
                return Err("non-finite air velocity");
            }
            let (velocity, spin) = (self.velocities.get(i), self.spins.get(i).to_array());
            let (turn, size) = (self.orientations[i], self.sizes[i]);
            let flight = &mut flights[k / LANES];
            solver.load(flight, k % LANES, center, velocity, spin, turn, size, wind)?;
        }
        Ok(())
    }

    fn check(&self, step: &LeafStep) -> Result<(), &'static str> {
        if !step.dt.is_finite() || step.dt < 0.0 || step.substeps == 0 {
            return Err("dt must be finite and nonnegative, with one or more substeps");
        }
        if !step.gravity.is_finite() || !step.air_density.is_finite() || step.air_density < 0.0 {
            return Err("gravity and air density must be finite, and air density nonnegative");
        }
        for field in [&self.positions, &self.velocities, &self.spins] {
            if [field.x.len(), field.y.len(), field.z.len()] != [self.len(); 3] {
                return Err("leaf component lengths differ");
            }
        }
        Ok(())
    }
}

type V3 = [f32; 3];

#[inline(always)]
fn dot(a: V3, b: V3) -> f32 {
    a[0] * b[0] + a[1] * b[1] + a[2] * b[2]
}

#[inline(always)]
fn cross(a: V3, b: V3) -> V3 {
    [
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    ]
}

/// Rotates by a unit quaternion. Written out, because glam uses different instructions
/// and rounding on different platforms.
#[inline(always)]
fn rotate([x, y, z, w]: [f32; 4], v: V3) -> V3 {
    let axis = [x, y, z];
    let t = cross(axis, v).map(|c| c + c);
    let u = cross(axis, t);
    from_fn(|c| v[c] + w * t[c] + u[c])
}

#[inline(always)]
fn inverse([x, y, z, w]: [f32; 4]) -> [f32; 4] {
    [-x, -y, -z, w]
}

/// Added mass of an elliptical disc with semi-axes `a` and `b` in a fluid of unit density,
/// for broadside motion and for rotation about the `a` and the `b` axis. These are the
/// flat limits of the potential flow around an ellipsoid (Lamb, Hydrodynamics, ch. 5).
fn added_mass(a: f64, b: f64) -> [f64; 3] {
    let (long, short) = (a.max(b), a.min(b));
    let ratio = short / long;
    let k2 = 1.0 - ratio * ratio;
    // Complete elliptic integrals K and E from the arithmetic-geometric mean.
    let (mut x, mut y, mut sum, mut weight) = (1.0, ratio, 0.5 * k2, 0.5);
    for _ in 0..12 {
        let c = 0.5 * (x - y);
        weight *= 2.0;
        sum += weight * c * c;
        (x, y) = (0.5 * (x + y), (x * y).sqrt());
    }
    let k = FRAC_PI_2 / x;
    let e = k * (1.0 - sum);
    // (K - E) / k², which tends to K / 2 for a circle.
    let share = if k2 > 1e-12 { k * sum / k2 } else { 0.5 * k };
    let along_long = 2.0 * short * share / (long * long);
    let along_short = 2.0 * e / short - along_long;
    let broadside = 4.0 / 3.0 * PI * long * short * short / e;
    let turning = 8.0 / 15.0 * PI * long * short;
    let about_long = turning * short * short / (along_long + 2.0 * along_short);
    let about_short = turning * long * long / (along_short + 2.0 * along_long);
    if a >= b {
        [broadside, about_long, about_short]
    } else {
        [broadside, about_short, about_long]
    }
}

/// Eight leaves in the axes of their blades. Unused lanes stay at zero mass and hold NaN
/// that no result depends on.
#[derive(Clone, Copy, Default)]
struct Flight {
    /// Relative to the air.
    velocity: [Lane; 3],
    spin: [Lane; 3],
    turn: [Lane; 4],
    start: [Lane; 3],
    /// Way since the start of the step in world space. Adding it up apart from the
    /// position loses fewer bits far from the origin.
    moved: [Lane; 3],
    wind: [Lane; 3],
    size: Lane,
    /// Mass for motion through the blade and moments of inertia, with the added mass of
    /// the air. Everything is per mass of the leaf.
    mass: Lane,
    inertia: [Lane; 3],
    /// No collider is closer to the center than this.
    gap: Lane,
    reach: Lane,
}

/// One value for each leaf of a block.
type Row = [f32; BLOCK];

/// Pads a number of values to whole vectors, so that no loop is left with single values.
/// One or two values stay single, because a vector has to wait for values that were just
/// written one by one.
fn padded(count: usize) -> usize {
    if count > WIDTH / 2 {
        count.next_multiple_of(WIDTH)
    } else {
        count
    }
}

/// The leaves of a block that have reached the collider, side by side.
struct Landed {
    /// Their places in the block.
    leaf: [usize; BLOCK],
    turn: [Row; 4],
    /// Half the length and half the width.
    half: [Row; 2],
    start: [Row; 3],
    moved: [Row; 3],
    /// The ways from the center to the ends of the length and of the width in world space.
    ends: [[Row; 3]; 2],
    /// One point of each blade in world space and its distance to the collider.
    point: [Row; 3],
    distance: Row,
    sunk: Sunk,
}

impl Landed {
    const EMPTY: Self = {
        let row = [0.0; BLOCK];
        Self {
            leaf: [0; BLOCK],
            turn: [row; 4],
            half: [row; 2],
            start: [row; 3],
            moved: [row; 3],
            ends: [[row; 3]; 2],
            point: [row; 3],
            distance: row,
            sunk: Sunk::EMPTY,
        }
    };

    fn find_ends(&mut self, count: usize) {
        for n in 0..count.min(BLOCK) {
            let turn: [f32; 4] = from_fn(|c| self.turn[c][n]);
            let along = rotate(turn, [self.half[0][n], 0.0, 0.0]);
            let across = rotate(turn, [0.0, 0.0, self.half[1][n]]);
            for c in 0..3 {
                self.ends[0][c][n] = along[c];
                self.ends[1][c][n] = across[c];
            }
        }
    }

    /// Goes to one of [POINTS] on every blade.
    fn aim(&mut self, count: usize, [x, z]: [f32; 2]) {
        for n in 0..count.min(BLOCK) {
            for c in 0..3 {
                let arm = x * self.ends[0][c][n] + z * self.ends[1][c][n];
                self.point[c][n] = self.start[c][n] + (self.moved[c][n] + arm);
            }
        }
    }

    /// Measures the distance of the current points. The loop vectorizes if the collider has
    /// no branches or calls.
    fn measure(&mut self, count: usize, collider: &impl Fn(Vec3) -> SdfSample) {
        for n in 0..count.min(BLOCK) {
            let point = Vec3::from_array(from_fn(|c| self.point[c][n]));
            self.distance[n] = collider(point).dist;
        }
    }
}

/// The points of those leaves that have sunk into the collider, side by side.
struct Sunk {
    /// Their places among the leaves of [Landed].
    from: [usize; BLOCK],
    turn: [Row; 4],
    velocity: [Row; 3],
    spin: [Row; 3],
    wind: [Row; 3],
    moved: [Row; 3],
    mass: Row,
    inertia: [Row; 3],
    size: Row,
    point: [Row; 3],
    /// Unit vector out of the collider, or zero if there is none.
    normal: [Row; 3],
    depth: Row,
}

impl Sunk {
    const EMPTY: Self = {
        let row = [0.0; BLOCK];
        Self {
            from: [0; BLOCK],
            turn: [row; 4],
            velocity: [row; 3],
            spin: [row; 3],
            wind: [row; 3],
            moved: [row; 3],
            mass: row,
            inertia: [row; 3],
            size: row,
            point: [row; 3],
            normal: [row; 3],
            depth: row,
        }
    };

    /// Finds the ways out. The loop vectorizes if the collider has no branches or calls.
    fn find_normals(&mut self, count: usize, collider: &impl Fn(Vec3) -> SdfSample) {
        for n in 0..count.min(BLOCK) {
            let point = Vec3::from_array(from_fn(|c| self.point[c][n]));
            let normal = checked_normal(point, 5e-4, collider).unwrap_or(Vec3::ZERO);
            for (row, v) in self.normal.iter_mut().zip(normal.to_array()) {
                row[n] = v;
            }
        }
    }
}

impl Flight {
    /// Whether all of its leaves are out of reach of the collider. Never true for NaN, which
    /// the contacts turn into an error.
    fn is_clear(&self) -> bool {
        let mut clear = true;
        for l in 0..LANES {
            clear &= self.gap[l] > self.reach[l];
        }
        clear
    }

    /// Position, velocity, spin and orientation of one lane in world space.
    fn finish(&self, l: usize) -> Result<(V3, V3, V3, [f32; 4]), &'static str> {
        let turn: [f32; 4] = from_fn(|c| self.turn[c][l]);
        let velocity = rotate(turn, from_fn(|c| self.velocity[c][l]));
        let spin = rotate(turn, from_fn(|c| self.spin[c][l]));
        let position: V3 = from_fn(|c| self.start[c][l] + self.moved[c][l]);
        let velocity: V3 = from_fn(|c| velocity[c] + self.wind[c][l]);
        let finite = turn
            .iter()
            .chain(&position)
            .chain(&velocity)
            .chain(&spin)
            .all(|v| v.is_finite());
        if finite {
            Ok((position, velocity, spin, turn))
        } else {
            Err("non-finite leaf update")
        }
    }
}

/// Spheres of a leaf of size 1 in the axes of its blade, and their radius.
fn sphere_layout(leaf: &Leaf) -> ([V3; SPHERES], f32) {
    let half = [0.5 * leaf.length, 0.5 * leaf.width];
    let (long, short) = (half[0].max(half[1]), half[0].min(half[1]));
    let radius = (0.25 * short).max(long / 12.0).min(short);
    let end = long - radius;
    // Positions along the longer and the shorter axis of the ellipse.
    let places: [[f32; 2]; SPHERES] = if short > 0.3 * long {
        let (x, z) = (0.5 * end, 0.8 * (short - radius));
        [
            [0.0, 0.0],
            [end, 0.0],
            [-end, 0.0],
            [x, z],
            [-x, z],
            [x, -z],
            [-x, -z],
        ]
    } else {
        // A narrow blade is one row.
        [-3.0, -2.0, -1.0, 0.0, 1.0, 2.0, 3.0].map(|k| [k / 3.0 * end, 0.0])
    };
    let along_x = half[0] >= half[1];
    let offsets = places.map(|[l, s]| if along_x { [l, 0.0, s] } else { [s, 0.0, l] });
    (offsets, radius)
}

/// State of one leaf as the contacts of a substep see it.
#[derive(Clone, Copy, Default)]
struct Body {
    center: V3,
    turn: [f32; 4],
    /// Of the center in world space.
    velocity: V3,
    /// In the axes of the blade.
    spin: V3,
    size: f32,
    /// Centers of the spheres relative to `center`, in world space.
    arms: [V3; SPHERES],
    /// Area of the blade, which is proportional to its mass.
    weight: f32,
    /// Velocity and spin gained per impulse in the axes of the blade.
    inverse_mass: V3,
    inverse_inertia: V3,
}

impl Body {
    fn new(f: &Flight, l: usize, offsets: &[V3; SPHERES]) -> Self {
        let turn: [f32; 4] = from_fn(|c| f.turn[c][l]);
        let velocity = rotate(turn, from_fn(|c| f.velocity[c][l]));
        let weight = f.size[l] * f.size[l];
        Self {
            center: from_fn(|c| f.start[c][l] + f.moved[c][l]),
            turn,
            velocity: from_fn(|c| velocity[c] + f.wind[c][l]),
            spin: from_fn(|c| f.spin[c][l]),
            size: f.size[l],
            arms: from_fn(|s| rotate(turn, offsets[s].map(|v| v * f.size[l]))),
            weight,
            inverse_mass: [1.0, 1.0 / f.mass[l], 1.0].map(|v| v / weight),
            inverse_inertia: from_fn(|c| 1.0 / (f.inertia[c][l] * weight)),
        }
    }

    /// Change of velocity and spin from an impulse at `arm`, both in the axes of the blade.
    fn response(&self, arm: V3, impulse: V3) -> (V3, V3) {
        let turning = cross(arm, impulse);
        (
            from_fn(|c| impulse[c] * self.inverse_mass[c]),
            from_fn(|c| turning[c] * self.inverse_inertia[c]),
        )
    }
}

/// What the contacts of a substep do to one leaf, in the axes of its blade except `moved`.
#[derive(Clone, Copy, Default)]
struct Change {
    velocity: V3,
    spin: V3,
    moved: V3,
    /// Parts of `velocity` and `spin` from the last pass.
    velocity_step: V3,
    spin_step: V3,
}

/// Where leaf `other` touches a leaf, seen from the leaf of the pair with the lower number.
#[derive(Clone, Copy)]
struct Contact {
    other: u32,
    /// From the centers to the contact, in the axes of each blade.
    levers: [V3; 2],
    /// From the higher leaf to the lower.
    normal: V3,
    depth: f32,
}

/// Contacts of a block of leaves, those of one leaf after another.
#[derive(Default)]
struct Neighbors {
    contacts: Vec<Contact>,
    counts: Vec<u32>,
    near: Vec<u32>,
}

/// What all leaves of a swarm share in contacts.
struct Shapes {
    offsets: [V3; SPHERES],
    radius: f32,
    /// Radius around a leaf of size 1 that holds all its spheres.
    extent: f32,
    /// Edge of the cells of the grid, so that a leaf only meets the 27 cells around it.
    cell: f32,
    friction: f32,
    substep: f32,
}

impl Shapes {
    fn cell_of(&self, p: V3) -> [i32; 3] {
        p.map(|v| (v / self.cell).floor() as i32)
    }

    fn body(&self, f: &Flight, l: usize) -> Body {
        Body::new(f, l, &self.offsets)
    }

    /// Lists the leaves that touch each leaf of `leaves`, in the order of their numbers.
    fn find(
        &self,
        bodies: &[Body],
        grid: &[([i32; 3], u32)],
        leaves: Range<usize>,
        found: &mut Neighbors,
    ) {
        found.contacts.clear();
        found.counts.clear();
        for i in leaves {
            let body = &bodies[i];
            let [x, y, z] = self.cell_of(body.center);
            let near = &mut found.near;
            near.clear();
            for dx in -1..=1 {
                for dy in -1..=1 {
                    let (x, y) = (x.saturating_add(dx), y.saturating_add(dy));
                    let low = [x, y, z.saturating_sub(1)];
                    let high = [x, y, z.saturating_add(1)];
                    let first = grid.partition_point(|entry| entry.0 < low);
                    for &(_, j) in grid[first..].iter().take_while(|entry| entry.0 <= high) {
                        let other = &bodies[j as usize];
                        let d: V3 = from_fn(|c| body.center[c] - other.center[c]);
                        let reach = self.extent * (body.size + other.size);
                        if j as usize != i && dot(d, d) < reach * reach {
                            near.push(j);
                        }
                    }
                }
            }
            // Cells that saturate at the edge of i32 would list a leaf twice.
            near.sort_unstable();
            near.dedup();
            let before = found.contacts.len();
            for &j in near.iter() {
                let other = &bodies[j as usize];
                let pair = if i < j as usize {
                    [body, other]
                } else {
                    [other, body]
                };
                if let Some(contact) = self.contact(pair, j) {
                    found.contacts.push(contact);
                }
            }
            found.counts.push(
                (found.contacts.len() - before)
                    .try_into()
                    .unwrap_or(u32::MAX),
            );
        }
    }

    /// One contact for all overlapping spheres of two leaves: their mean place and normal,
    /// weighted by the overlap, and the deepest overlap. A contact per pair of spheres
    /// would make each of them too weak to carry a pile.
    fn contact(&self, [a, b]: [&Body; 2], other: u32) -> Option<Contact> {
        let (radius_a, radius_b) = (self.radius * a.size, self.radius * b.size);
        let reach = radius_a + radius_b;
        let between: V3 = from_fn(|c| a.center[c] - b.center[c]);
        let (mut mean_a, mut mean_b, mut normal) = ([0.0; 3], [0.0; 3], [0.0; 3]);
        let (mut total, mut depth) = (0.0_f32, 0.0_f32);
        for p in &a.arms {
            for q in &b.arms {
                let d: V3 = from_fn(|c| between[c] + (p[c] - q[c]));
                let square = dot(d, d);
                if square < reach * reach {
                    let distance = square.sqrt();
                    let overlap = reach - distance;
                    let per = overlap / distance.max(1e-9);
                    for c in 0..3 {
                        mean_a[c] += p[c] * overlap;
                        mean_b[c] += q[c] * overlap;
                        normal[c] += d[c] * per;
                    }
                    total += overlap;
                    depth = depth.max(overlap);
                }
            }
        }
        if total <= 0.0 {
            return None;
        }
        // Opposite normals cancel when two blades cross; then push the centers apart.
        let mut length = dot(normal, normal).sqrt();
        if length <= 0.1 * total {
            normal = between;
            length = dot(normal, normal).sqrt();
        }
        let normal = if length > 0.0 {
            normal.map(|v| v / length)
        } else {
            [0.0, 1.0, 0.0]
        };
        let lever = |mean: V3, radius: f32, sign: f32, turn| {
            let out = sign * (radius - 0.5 * depth);
            rotate(
                inverse(turn),
                from_fn(|c| mean[c] / total + normal[c] * out),
            )
        };
        Some(Contact {
            other,
            levers: [
                lever(mean_a, radius_a, -1.0, a.turn),
                lever(mean_b, radius_b, 1.0, b.turn),
            ],
            normal,
            depth,
        })
    }

    /// Adds to the change of the leaf on side `side` its `share` of one pass over a
    /// contact. The first pass also pushes the leaves apart.
    fn solve(
        &self,
        bodies: [&Body; 2],
        contact: &Contact,
        side: usize,
        share: f32,
        push_apart: bool,
        change: &mut Change,
    ) {
        let Contact {
            levers,
            normal,
            depth,
            ..
        } = *contact;
        // Velocity of the contact on `a` relative to `b` that an impulse on `a` adds.
        let gain = |impulse: V3| -> V3 {
            let [first, second] = [0, 1].map(|k| {
                let body = bodies[k];
                let local = rotate(inverse(body.turn), impulse);
                let (velocity, spin) = body.response(levers[k], local);
                let swing = cross(spin, levers[k]);
                rotate(body.turn, from_fn(|c| velocity[c] + swing[c]))
            });
            from_fn(|c| first[c] + second[c])
        };
        let [at_a, at_b] = [0, 1].map(|k| {
            let body = bodies[k];
            let swing = rotate(body.turn, cross(body.spin, levers[k]));
            from_fn::<f32, 3, _>(|c| body.velocity[c] + swing[c])
        });
        let relative: V3 = from_fn(|c| at_a[c] - at_b[c]);
        // Stop the approach, and part as fast as the overlap asks for, which undoes what
        // the passes could not stop in earlier substeps.
        let parting = (BIAS * depth / self.substep).min(MAX_PARTING);
        let change_of_speed = parting - dot(relative, normal);
        let (mut push, mut grip) = ([0.0; 3], [0.0; 3]);
        if change_of_speed > 0.0 {
            let impulse = change_of_speed / dot(gain(normal), normal);
            push = normal.map(|v| v * impulse);
            let response = gain(push);
            let after: V3 = from_fn(|c| relative[c] + response[c]);
            let along = dot(after, normal);
            let slip: V3 = from_fn(|c| after[c] - normal[c] * along);
            let speed = dot(slip, slip).sqrt();
            if speed > 0.0 {
                let direction = slip.map(|v| v / speed);
                let stop = speed / dot(gain(direction), direction);
                grip = direction.map(|v| -v * stop.min(self.friction * impulse));
            }
        }

        let body = bodies[side];
        let sign = if side == 0 { share } else { -share };
        let lever = levers[side];
        let impulse: V3 = from_fn(|c| (push[c] + grip[c]) * sign);
        let (velocity, spin) = body.response(lever, rotate(inverse(body.turn), impulse));
        // What the friction changes has not moved the leaf yet.
        let slide = rotate(
            body.turn,
            body.response(lever, rotate(inverse(body.turn), grip)).0,
        );
        // The heavier leaf gives way less.
        let heavier = if push_apart {
            bodies[1 - side].weight / (bodies[0].weight + bodies[1].weight)
        } else {
            0.0
        };
        for c in 0..3 {
            change.velocity[c] += velocity[c];
            change.spin[c] += spin[c];
            change.velocity_step[c] += velocity[c];
            change.spin_step[c] += spin[c];
            change.moved[c] +=
                normal[c] * (PUSH * depth * heavier * sign) + slide[c] * sign * self.substep;
        }
    }
}

/// Constants of one step for a leaf of size 1, per mass of the leaf.
struct Solver {
    substep: f32,
    /// Velocity gained from gravity per substep.
    fall: V3,
    /// Half the length and half the width.
    half: [f32; 2],
    clearance: f32,
    friction: f32,
    /// Moments of inertia of the leaf alone.
    inertia: V3,
    /// Mean speed of the blade per spin, weighted by the torque of the drag.
    rim: V3,
    /// Added mass and added moments of inertia about the length and the width.
    added: [f32; 3],
    /// Momentum lost per substep, speed and velocity.
    normal_drag: f32,
    edge_drag: f32,
    /// Lift per substep, velocity and spin about the length and the width.
    lift: [f32; 2],
}

impl Solver {
    fn new(leaf: &Leaf, step: &LeafStep) -> Result<Self, &'static str> {
        let substep = step.dt / step.substeps as f32;
        let half = [0.5 * leaf.length, 0.5 * leaf.width];
        let [a, b] = half.map(f64::from);
        // Mass of the air over the blade up to unit height, per mass of the leaf.
        let air = f64::from(step.air_density) / f64::from(leaf.area_density);
        let added = added_mass(a, b).map(|m| (m * air / (PI * a * b)) as f32);
        let drag = 0.5 * air as f32 * substep;
        let about = |x: f32, y: f32| 0.25 * (x * x + y * y);
        let lift = leaf.spin_lift * air as f32 * substep;
        let solver = Self {
            substep,
            fall: (step.gravity * substep).to_array(),
            half,
            clearance: 0.5 * leaf.thickness,
            friction: leaf.friction,
            inertia: [
                about(half[1], 0.0),
                about(half[0], half[1]),
                about(half[0], 0.0),
            ],
            rim: [half[1], half[0].max(half[1]), half[0]].map(|r| RIM_SPEED * r),
            added,
            normal_drag: drag * leaf.normal_drag,
            edge_drag: drag * leaf.edge_drag,
            lift: [lift * half[1], lift * half[0]],
        };
        let coefficients = [solver.normal_drag, solver.edge_drag];
        let finite = |v: &[f32]| v.iter().all(|v| v.is_finite());
        if finite(&coefficients)
            && finite(&solver.fall)
            && finite(&solver.added)
            && finite(&solver.lift)
        {
            Ok(solver)
        } else {
            Err("leaf solver coefficients out of range")
        }
    }

    /// Places a leaf into one lane.
    #[allow(clippy::too_many_arguments)]
    fn load(
        &self,
        flight: &mut Flight,
        l: usize,
        center: Vec3,
        velocity: Vec3,
        spin: V3,
        turn: [f32; 4],
        size: f32,
        wind: Vec3,
    ) -> Result<(), &'static str> {
        let area = size * size;
        let about_length = area * (self.inertia[0] + size * self.added[1]);
        let about_width = area * (self.inertia[2] + size * self.added[2]);
        let inertia = [about_length, area * self.inertia[1], about_width];
        if inertia.iter().any(|v| !v.is_normal()) {
            return Err("leaf moments of inertia out of range");
        }
        let velocity = rotate(inverse(turn), (velocity - wind).to_array());
        let spin = rotate(inverse(turn), spin);
        for c in 0..3 {
            flight.velocity[c][l] = velocity[c];
            flight.spin[c][l] = spin[c];
            flight.start[c][l] = center[c];
            flight.wind[c][l] = wind[c];
            flight.inertia[c][l] = inertia[c];
        }
        for (lane, turn) in flight.turn.iter_mut().zip(turn) {
            lane[l] = turn;
        }
        flight.size[l] = size;
        flight.mass[l] = 1.0 + size * self.added[0];
        flight.reach[l] = size * self.half[0].max(self.half[1]) + self.clearance;
        Ok(())
    }

    /// One substep in open air. The loop has no branches or calls, so it vectorizes.
    fn advance(&self, f: &mut Flight) {
        let h = self.substep;
        for l in 0..LANES {
            let turn: [f32; 4] = from_fn(|c| f.turn[c][l]);
            let u: V3 = from_fn(|c| f.velocity[c][l]);
            let w: V3 = from_fn(|c| f.spin[c][l]);
            let (size, mass) = (f.size[l], f.mass[l]);
            let inertia: V3 = from_fn(|c| f.inertia[c][l]);

            let fall = rotate(inverse(turn), self.fall);
            let v = [u[0] + fall[0], u[1] + fall[1] / mass, u[2] + fall[2]];

            // The lift of the rotation stands at right angles to the motion and does no work.
            // The implicit midpoint rule keeps that exact, even at an extreme spin.
            let tx = 0.5 * self.lift[0] * size * w[0];
            let tz = 0.5 * self.lift[1] * size * w[2];
            let r = [
                v[0] - tz * v[1],
                mass * v[1] + tz * v[0] - tx * v[2],
                v[2] + tx * v[1],
            ];
            let d = 1.0 / (mass + tx * tx + tz * tz);
            let ux = ((mass + tx * tx) * r[0] - tz * r[1] + tx * tz * r[2]) * d;
            let uy = (tz * r[0] + r[1] - tx * r[2]) * d;
            let uz = (tx * tz * r[0] + tx * r[1] + (mass + tz * tz) * r[2]) * d;

            // The moment of the added mass turns the blade broadside to its motion.
            let moment = h * size * self.added[0] * u[1];
            let ax = inertia[0] * w[0] + moment * u[2];
            let ay = inertia[1] * w[1];
            let az = inertia[2] * w[2] - moment * u[0];

            // Implicit drag, which only ever takes energy from the motion.
            let speed = (u[0] * u[0] + u[1] * u[1] + u[2] * u[2]).sqrt();
            let (through, along) = (self.normal_drag, self.edge_drag);
            let slide = 1.0 / (1.0 + along * speed);
            let (ux, uz) = (ux * slide, uz * slide);
            let uy = mass * uy / (mass + through * speed);
            let area = size * size;
            let calm = WAKE_DAMPING * speed;
            let arms: V3 = from_fn(|c| self.inertia[c] * area);
            let rims: V3 = from_fn(|c| self.rim[c] * size * w[c].abs());
            let wx = ax / (inertia[0] + through * arms[0] * (calm + rims[0]));
            let wy = ay / (inertia[1] + along * arms[1] * (speed + rims[1]));
            let wz = az / (inertia[2] + through * arms[2] * (calm + rims[2]));

            // Turn the blade about its spin at the middle of the substep. Both momenta keep
            // their direction in the world, so they turn the other way in its axes.
            let w = [wx, wy, wz];
            let p = [ux, mass * uy, uz];
            let a: V3 = from_fn(|c| inertia[c] * w[c]);
            let gyro = cross(a, w);
            let half: V3 = from_fn(|c| 0.5 * h * (w[c] + 0.5 * h * gyro[c] / inertia[c]));
            let k = 2.0 / (1.0 + dot(half, half));
            let back = |v: V3| -> V3 {
                let t = cross(v, half);
                let u = cross(t, half);
                from_fn(|c| v[c] + k * (t[c] + u[c]))
            };
            let (p, a) = (back(p), back(a));
            let u = [p[0], p[1] / mass, p[2]];
            let axis = [turn[0], turn[1], turn[2]];
            let side = cross(axis, half);
            let next = [
                turn[3] * half[0] + axis[0] + side[0],
                turn[3] * half[1] + axis[1] + side[1],
                turn[3] * half[2] + axis[2] + side[2],
                turn[3] - dot(axis, half),
            ];
            let norm = next[0] * next[0] + next[1] * next[1] + next[2] * next[2];
            let scale = 1.0 / (norm + next[3] * next[3]).sqrt();
            let turn = [
                next[0] * scale,
                next[1] * scale,
                next[2] * scale,
                next[3] * scale,
            ];

            let world = rotate(turn, u);
            let way: V3 = from_fn(|c| h * (f.wind[c][l] + world[c]));
            for c in 0..3 {
                f.velocity[c][l] = u[c];
                f.spin[c][l] = a[c] / inertia[c];
                f.moved[c][l] += way[c];
            }
            for (lane, turn) in f.turn.iter_mut().zip(turn) {
                lane[l] = turn;
            }
            f.gap[l] -= dot(way, way).sqrt();
        }
    }

    /// Measures the distance to the collider again for those of the first `count` leaves that
    /// may have reached it. Pushes the center and the four ends of their blades out of it,
    /// stops their approach and applies Coulomb friction. The error is that of the first
    /// leaf that fails.
    ///
    /// Whether a point has sunk in is hard to predict. So these loops list the leaves and the
    /// points that go on without branches, and work on one point of all blades after another.
    fn touch(
        &self,
        flights: &mut [Flight],
        count: usize,
        t: &mut Landed,
        collider: &impl Fn(Vec3) -> SdfSample,
    ) -> Result<(), &'static str> {
        let mut near = 0;
        for (f, flight) in flights.iter().enumerate() {
            if flight.is_clear() {
                continue;
            }
            for l in 0..LANES.min(count - f * LANES) {
                let clear = flight.gap[l] > flight.reach[l];
                t.leaf[near] = f * LANES + l;
                near += usize::from(!clear);
            }
        }
        for n in 0..near {
            let (flight, l) = (&flights[t.leaf[n] / LANES], t.leaf[n] % LANES);
            for c in 0..3 {
                t.point[c][n] = flight.start[c][l] + flight.moved[c][l];
            }
        }
        t.measure(near, collider);
        // The lists end before a leaf that fails, so nothing pushes or measures it again. Only
        // leaves before it are left, so the last error is that of the first leaf.
        let mut failed = Ok(());
        let mut landed = 0;
        for n in 0..near {
            let (leaf, distance) = (t.leaf[n], t.distance[n]);
            if distance.is_nan() || distance == f32::NEG_INFINITY {
                failed = Err("invalid leaf collider distance");
                break;
            }
            let (flight, l) = (&mut flights[leaf / LANES], leaf % LANES);
            flight.gap[l] = distance;
            t.leaf[landed] = leaf;
            t.distance[landed] = distance;
            landed += usize::from(distance <= flight.reach[l]);
        }

        for n in 0..landed {
            let (flight, l) = (&flights[t.leaf[n] / LANES], t.leaf[n] % LANES);
            for c in 0..3 {
                t.start[c][n] = flight.start[c][l];
                t.moved[c][n] = flight.moved[c][l];
            }
            for c in 0..4 {
                t.turn[c][n] = flight.turn[c][l];
            }
            for c in 0..2 {
                t.half[c][n] = flight.size[l] * self.half[c];
            }
        }
        // What the padding holds is never read.
        let lanes = padded(landed);
        t.find_ends(lanes);
        for (k, place) in POINTS.into_iter().enumerate() {
            t.aim(lanes, place);
            // The distance of the center is known.
            if k > 0 {
                t.measure(landed, collider);
            }
            let s = &mut t.sunk;
            let mut deep = 0;
            for (n, distance) in t.distance[..landed].iter().enumerate() {
                if !distance.is_finite() {
                    failed = Err("invalid leaf collider distance");
                    landed = n;
                    break;
                }
                let depth = self.clearance - distance;
                s.from[deep] = n;
                s.depth[deep] = depth;
                deep += usize::from(depth > 0.0);
            }
            if deep == 0 {
                continue;
            }
            for m in 0..deep {
                let n = s.from[m];
                let (flight, l) = (&flights[t.leaf[n] / LANES], t.leaf[n] % LANES);
                for c in 0..3 {
                    s.velocity[c][m] = flight.velocity[c][l];
                    s.spin[c][m] = flight.spin[c][l];
                    s.wind[c][m] = flight.wind[c][l];
                    s.inertia[c][m] = flight.inertia[c][l];
                    s.moved[c][m] = t.moved[c][n];
                    s.point[c][m] = t.point[c][n];
                }
                for c in 0..4 {
                    s.turn[c][m] = flight.turn[c][l];
                }
                s.mass[m] = flight.mass[l];
                s.size[m] = flight.size[l];
            }
            s.find_normals(deep, collider);
            for m in 0..deep {
                if (0..3).all(|c| s.normal[c][m] == 0.0) {
                    failed = Err("non-finite leaf contact normal");
                    landed = s.from[m];
                    deep = m;
                    break;
                }
            }
            self.push_out(s, padded(deep), place);
            for m in 0..deep {
                let n = s.from[m];
                let (flight, l) = (&mut flights[t.leaf[n] / LANES], t.leaf[n] % LANES);
                for c in 0..3 {
                    flight.velocity[c][l] = s.velocity[c][m];
                    flight.spin[c][l] = s.spin[c][m];
                    flight.moved[c][l] = s.moved[c][m];
                    t.moved[c][n] = s.moved[c][m];
                }
            }
        }
        failed
    }

    /// Moves the first `count` points out of the collider, stops their approach and applies
    /// Coulomb friction. The loop has no branches or calls, so it vectorizes.
    fn push_out(&self, s: &mut Sunk, count: usize, [x, z]: [f32; 2]) {
        for n in 0..count.min(BLOCK) {
            let turn: [f32; 4] = from_fn(|c| s.turn[c][n]);
            let out: V3 = from_fn(|c| s.normal[c][n]);
            let normal = rotate(inverse(turn), out);
            let wind = rotate(inverse(turn), from_fn(|c| s.wind[c][n]));
            let half = self.half.map(|half| s.size[n] * half);
            let r = [x * half[0], 0.0, z * half[1]];
            let inverse_mass = [1.0, 1.0 / s.mass[n], 1.0];
            let inverse_inertia: V3 = from_fn(|c| 1.0 / s.inertia[c][n]);
            // Velocity gained per impulse along a direction, and an impulse at this point.
            let gain = |d: V3| -> f32 {
                let arm = cross(r, d);
                (0..3)
                    .map(|c| d[c] * d[c] * inverse_mass[c] + arm[c] * arm[c] * inverse_inertia[c])
                    .sum()
            };
            let push = |[u, w]: [V3; 2], d: V3, impulse: f32| -> [V3; 2] {
                let arm = cross(r, d);
                [
                    from_fn(|c| u[c] + d[c] * impulse * inverse_mass[c]),
                    from_fn(|c| w[c] + arm[c] * impulse * inverse_inertia[c]),
                ]
            };
            let velocity = |[u, w]: [V3; 2]| -> V3 {
                let swing = cross(w, r);
                from_fn(|c| wind[c] + u[c] + swing[c])
            };

            let (u, w) = (from_fn(|c| s.velocity[c][n]), from_fn(|c| s.spin[c][n]));
            // Adding zero turns -0.0 into 0.0. Keep that, or a sign could change.
            let free = push([u, w], normal, 0.0);
            let approach = -dot(velocity(free), normal);
            let impulse = approach / gain(normal);
            let stopped = push(free, normal, impulse);
            let slip = velocity(stopped);
            let along = dot(slip, normal);
            let slip: V3 = from_fn(|c| slip[c] - normal[c] * along);
            let speed = dot(slip, slip).sqrt();
            let direction = slip.map(|v| v / speed);
            let stop = speed / gain(direction);
            let grip = -stop.min(self.friction * impulse);
            let held = push(stopped, direction, grip);
            // The blade has already moved at its old speed. Take that slip back, or a
            // resting leaf would creep downhill.
            let slip = from_fn(|c| direction[c] * grip * inverse_mass[c] * self.substep);
            let slip = rotate(turn, slip);

            let (leaves, slides) = (approach <= 0.0, speed > 0.0);
            // Takes one array as a whole. A choice for each of its values would keep the loop
            // from vectorizing.
            let pick = |free: V3, stopped: V3, held: V3| -> V3 {
                if leaves {
                    free
                } else if slides {
                    held
                } else {
                    stopped
                }
            };
            let velocity = pick(free[0], stopped[0], held[0]);
            let spin = pick(free[1], stopped[1], held[1]);
            let moved: V3 = from_fn(|c| s.moved[c][n] + out[c] * s.depth[n]);
            let moved = pick(moved, moved, from_fn(|c| moved[c] + slip[c]));
            for c in 0..3 {
                s.velocity[c][n] = velocity[c];
                s.spin[c][n] = spin[c];
                s.moved[c][n] = moved[c];
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::backend::CpuRayonBackend;
    use crate::sdf::sd_cylinder_y;

    const STILL: fn(Vec3) -> Vec3 = |_| Vec3::ZERO;
    const OPEN: fn(Vec3) -> SdfSample = |_| SdfSample::new(f32::INFINITY, 0);

    fn one(leaf: Leaf, orientation: Quat) -> Leaves {
        let mut leaves = Leaves::new(leaf).unwrap();
        leaves
            .push(Vec3::ZERO, Vec3::ZERO, orientation, 1.0)
            .unwrap();
        leaves
    }

    fn run(leaves: &mut Leaves, step: LeafStep, steps: usize) {
        for _ in 0..steps {
            leaves
                .step_with(&CpuRayonBackend, step, STILL, OPEN)
                .unwrap();
        }
    }

    fn close(actual: impl Into<f64>, expected: impl Into<f64>, tolerance: f64) {
        let (actual, expected) = (actual.into(), expected.into());
        assert!(
            (actual / expected - 1.0).abs() < tolerance,
            "{actual} instead of {expected}"
        );
    }

    #[test]
    fn added_mass_matches_the_disc_and_the_long_strip() {
        // Lamb gives 8/3 and 16/45 for a circular disc.
        for radius in [0.02, 1.0, 3.0] {
            for b in [radius, radius * (1.0 - 1e-9), radius * (1.0 + 1e-7)] {
                let [push, about_a, about_b] = added_mass(radius, b);
                close(push, 8.0 / 3.0 * radius.powi(3), 1e-6);
                close(about_a, 16.0 / 45.0 * radius.powi(5), 1e-6);
                close(about_b, 16.0 / 45.0 * radius.powi(5), 1e-6);
            }
        }
        // Integrate the plane flow around each chord of a very long ellipse.
        let (a, b) = (1.0_f64, 1e-4_f64);
        let [push, about_a, about_b] = added_mass(a, b);
        close(push, 4.0 / 3.0 * PI * a * b * b, 1e-5);
        close(about_a, 2.0 / 15.0 * PI * a * b.powi(4), 1e-5);
        close(about_b, 4.0 / 15.0 * PI * a.powi(3) * b * b, 1e-5);
        assert_eq!(added_mass(b, a), [push, about_b, about_a]);
    }

    #[test]
    fn flat_and_upright_blades_reach_their_terminal_speed() {
        let leaf = Leaf::CAMPHOR;
        let edge = Leaf {
            normal_drag: leaf.edge_drag,
            ..leaf
        };
        for (down, sinking) in [(Vec3::NEG_Y, leaf), (Vec3::X, edge), (Vec3::NEG_Z, edge)] {
            let mut leaves = one(leaf, Quat::IDENTITY);
            let step = LeafStep {
                gravity: down * 9.81,
                ..LeafStep::default()
            };
            run(&mut leaves, step, 90);
            let speed = leaves.velocities.get(0).dot(down);
            close(speed, sinking.terminal_speed(9.81, 1.2), 2e-3);
            // Edge-on flight is unstable, but here nothing disturbs the blade.
            assert_eq!(leaves.spins.get(0), Vec3::ZERO);
        }
        // At rest only the added mass of the air slows the start.
        let mut leaves = one(leaf, Quat::IDENTITY);
        let step = LeafStep {
            dt: 1e-4,
            ..LeafStep::default()
        };
        run(&mut leaves, step, 1);
        let [a, b] = [0.045_f64, 0.021];
        let mass = 1.0 + 1.2 / 0.14 * added_mass(a, b)[0] / (PI * a * b);
        close(-leaves.velocities.y[0], 9.81e-4 / mass, 2e-3);
    }

    /// Energy of the motion relative to the wind per mass, with the added mass of the air.
    fn energy(leaves: &Leaves, step: &LeafStep, wind: Vec3) -> f32 {
        let solver = Solver::new(&leaves.leaf, step).unwrap();
        (0..leaves.len())
            .map(|i| {
                let mut f = Flight::default();
                let (p, v) = (leaves.positions.get(i), leaves.velocities.get(i));
                let (w, q) = (leaves.spins.get(i).to_array(), leaves.orientations[i]);
                solver
                    .load(&mut f, 0, p, v, w, q, leaves.sizes[i], wind)
                    .unwrap();
                let u: V3 = from_fn(|c| f.velocity[c][0]);
                let turning: f32 = (0..3).map(|c| f.inertia[c][0] * f.spin[c][0].powi(2)).sum();
                0.5 * (u[0] * u[0] + f.mass[0] * u[1] * u[1] + u[2] * u[2] + turning)
            })
            .sum()
    }

    #[test]
    fn a_spinning_blade_in_a_vacuum_keeps_its_energy_and_angular_momentum() {
        let mut leaves = one(Leaf::CAMPHOR, Quat::from_xyzw(0.3, -0.2, 0.5, 0.8));
        leaves.velocities.set(0, Vec3::new(3.0, 4.0, -1.0));
        leaves.spins.set(0, Vec3::new(9.0, 14.0, -6.0));
        let step = LeafStep {
            air_density: 0.0,
            ..LeafStep::default()
        };
        let momentum = |leaves: &Leaves| {
            let q = leaves.orientations[0];
            let [x, y, z] = rotate(inverse(q), leaves.spins.get(0).to_array());
            let (a2, b2) = (0.045_f32.powi(2), 0.021_f32.powi(2));
            Vec3::from_array(rotate(q, [b2 * x, (a2 + b2) * y, a2 * z]))
        };
        let before = momentum(&leaves);
        let spin_energy = |leaves: &Leaves| {
            energy(leaves, &step, Vec3::ZERO) - 0.5 * leaves.velocities.get(0).length_squared()
        };
        let start = spin_energy(&leaves);
        run(&mut leaves, step, 60);
        assert!((momentum(&leaves) - before).length() < 2e-4 * before.length());
        close(spin_energy(&leaves), start, 0.01);
        // The center follows the parabola of a thrown stone.
        let expected = Vec3::new(6.0, 8.0 - 0.5 * 9.81 * 4.0, -2.0);
        assert!((leaves.positions.get(0) - expected).length() < 0.03);
    }

    #[test]
    fn steady_wind_never_feeds_energy_into_the_relative_motion() {
        let mut leaves = Leaves::new(Leaf::MAPLE).unwrap();
        for i in 0..24 {
            let s = i as f32;
            let turn = Quat::from_xyzw(0.3 - 0.1 * s, 0.7, 0.05 * s, 0.4);
            leaves
                .push(Vec3::X * s, Vec3::ZERO, turn, 0.6 + 0.05 * s)
                .unwrap();
            leaves.spins.set(i, Vec3::new(30.0 - 3.0 * s, 5.0, 2.0 * s));
        }
        // From a breeze to twice the wind of a strong typhoon.
        for speed in [3.0, 30.0, 100.0] {
            let step = LeafStep {
                gravity: Vec3::ZERO,
                ..LeafStep::default()
            };
            let wind = Vec3::new(0.8, 0.0, 0.6) * speed;
            let mut leaves = leaves.clone();
            let start = energy(&leaves, &step, wind);
            let mut last = start;
            for _ in 0..30 {
                leaves
                    .step_with(&CpuRayonBackend, step, |_| wind, OPEN)
                    .unwrap();
                let now = energy(&leaves, &step, wind);
                assert!(now < last, "{now} after {last} at {speed} m/s");
                last = now;
            }
            // The leaves now drift with the wind.
            assert!(last < 0.1 * start, "{last} of {start}");
        }
    }

    #[test]
    fn a_uniform_wind_only_carries_the_flight_along() {
        let turn = Quat::from_xyzw(0.1, 0.0, 0.05, 1.0);
        let mut still = one(Leaf::GINKGO, turn);
        let mut carried = still.clone();
        let wind = Vec3::new(8.0, 0.0, -4.0);
        carried.velocities.set(0, wind);
        for _ in 0..15 {
            let step = LeafStep::default();
            still
                .step_with(&CpuRayonBackend, step, STILL, OPEN)
                .unwrap();
            carried
                .step_with(&CpuRayonBackend, step, |_| wind, OPEN)
                .unwrap();
        }
        let drift = carried.positions.get(0) - still.positions.get(0);
        assert!((drift - wind * 0.5).length() < 1e-3, "{drift}");
        assert!((carried.normal(0) - still.normal(0)).length() < 1e-2);
    }

    #[test]
    fn light_discs_flutter_and_heavy_discs_tumble() {
        // Field et al. (Nature 388, 1997) found this order with rising moment of inertia.
        for (inertia, tumbles) in [(0.003, false), (0.04, true), (0.3, true)] {
            let disc = Leaf {
                length: 0.05,
                width: 0.05,
                // The ratio of the moment of inertia to air density and diameter⁵.
                area_density: inertia * 64.0 / std::f32::consts::PI * 1.2 * 0.05,
                ..Leaf::MAPLE
            };
            let mut leaves = one(disc, Quat::from_rotation_z(0.2));
            let (mut flips, mut up, mut tilted) = (0, true, false);
            for _ in 0..240 {
                run(&mut leaves, LeafStep::default(), 1);
                let y = leaves.normal(0).y;
                flips += usize::from((y > 0.0) != up);
                up = y > 0.0;
                tilted |= y < 0.9;
            }
            assert!(tilted, "{inertia}: falls flat");
            assert_eq!(flips > 20, tumbles, "{inertia}: {flips} flips");
            assert!(tumbles || flips == 0, "{inertia}: {flips} flips");
        }
    }

    #[test]
    fn plates_in_water_move_about_as_fast_as_measured() {
        // Tables 1 and 4 of Andersen et al.: thickness in mm, width per thickness, lift and
        // drag coefficients, then speed across and down in cm/s and spin in rad/s.
        for [thickness, ratio, spin_lift, edge_drag, across, down, spin] in [
            [1.62, 5.0, 1.4, 0.28, 14.2, 8.1, 25.5],
            [0.81, 8.0, 1.0, 0.13, 15.9, 11.5, 14.5],
            [0.81, 14.0, 1.1, 0.08, 19.8, 9.0, 6.8],
        ] {
            let thickness = thickness * 1e-3_f32;
            let plate = Leaf {
                // A long ellipse with the same radius of gyration as the rectangle.
                length: thickness * ratio * 40.0,
                width: thickness * ratio * 2.0 / 3.0_f32.sqrt(),
                thickness,
                area_density: 2700.0 * thickness,
                normal_drag: 2.0,
                edge_drag,
                spin_lift,
                friction: 0.0,
            };
            let step = LeafStep {
                dt: 0.01,
                gravity: Vec3::NEG_Y * 9.81 * (1.0 - 1.0 / 2.7),
                air_density: 1000.0,
                ..LeafStep::default()
            };
            let mut leaves = one(plate, Quat::from_rotation_x(0.7));
            run(&mut leaves, step, 200);
            let mut mean = [0.0_f64; 3];
            for _ in 0..400 {
                run(&mut leaves, step, 1);
                let (v, w) = (leaves.velocities.get(0), leaves.spins.get(0));
                for (mean, v) in mean.iter_mut().zip([v.z.abs(), -v.y, w.x.abs()]) {
                    *mean += f64::from(v) / 400.0;
                }
            }
            close(100.0 * mean[0], across, 0.2);
            for (value, measured) in [(100.0 * mean[1], down), (mean[2], spin)] {
                let factor = value / f64::from(measured);
                assert!((0.5..2.0).contains(&factor), "{value} against {measured}");
            }
        }
    }

    #[test]
    fn friction_holds_a_leaf_on_a_gentle_slope_only() {
        for (slope, holds) in [(0.35_f32, true), (0.7, false)] {
            let turn = Quat::from_rotation_z(-slope);
            let up = turn * Vec3::Y;
            let mut leaves = one(Leaf::MAPLE, turn);
            leaves.positions.set(0, up * 0.5 * Leaf::MAPLE.thickness);
            let step = LeafStep {
                air_density: 0.0,
                ..LeafStep::default()
            };
            for _ in 0..30 {
                leaves
                    .step_with(&CpuRayonBackend, step, STILL, |p| {
                        SdfSample::new(p.dot(up), 0)
                    })
                    .unwrap();
            }
            let speed = leaves.velocities.get(0).length();
            if holds {
                assert!(speed < 1e-3, "{speed}");
                assert!(leaves.positions.get(0).length() < 2e-3);
            } else {
                close(speed, 9.81 * (slope.sin() - 0.5 * slope.cos()), 0.02);
            }
            assert!(leaves.normal(0).dot(up) > 0.999);
        }
    }

    #[test]
    fn leaves_blown_against_a_post_stay_outside_and_settle_on_the_ground() {
        let mut leaves = Leaves::new(Leaf::GINKGO).unwrap();
        for i in 0..20 {
            let s = i as f32;
            let turn = Quat::from_xyzw(0.2 * s - 1.0, 0.3, 0.1, 0.5);
            let start = Vec3::new(-0.5, 0.3 + 0.03 * s, 0.01 * (s - 10.0));
            leaves.push(start, Vec3::X * 4.0, turn, 1.0).unwrap();
        }
        let scene = |p: Vec3| {
            let post = sd_cylinder_y(p, 0.12, 2.0);
            SdfSample::new(p.y, 0).union(SdfSample::new(post, 1))
        };
        let mut hits = 0;
        for frame in 0..240 {
            // The wind dies down after a second.
            let air = |_| Vec3::X * if frame < 30 { 8.0 } else { 0.0 };
            leaves
                .step_with(&CpuRayonBackend, LeafStep::default(), air, scene)
                .unwrap();
            for i in 0..leaves.len() {
                let center = leaves.positions.get(i);
                let turn = leaves.orientation(i);
                for end in [Vec3::ZERO, Vec3::X * 0.0275, Vec3::Z * 0.0375] {
                    for p in [center + turn * end, center - turn * end] {
                        assert!(scene(p).dist > -2e-3, "{p} in frame {frame}");
                    }
                }
                hits += usize::from(sd_cylinder_y(center, 0.12, 2.0) < 0.03);
            }
        }
        assert!(hits > 10);
        for i in 0..leaves.len() {
            assert!(leaves.positions.y[i] < 0.01, "{}", leaves.positions.y[i]);
            assert!(leaves.velocities.get(i).length() < 0.02);
        }
    }

    #[test]
    fn invalid_input_leaves_the_state_unchanged() {
        for leaf in [
            Leaf {
                length: 0.0,
                ..Leaf::MAPLE
            },
            Leaf {
                area_density: f32::NAN,
                ..Leaf::MAPLE
            },
            Leaf {
                friction: -0.1,
                ..Leaf::MAPLE
            },
        ] {
            assert!(Leaves::new(leaf).is_err());
        }
        let mut leaves = Leaves::new(Leaf::MAPLE).unwrap();
        let (up, zero) = (Quat::IDENTITY, Vec3::ZERO);
        assert!(leaves.push(Vec3::NAN, zero, up, 1.0).is_err());
        assert!(leaves
            .push(zero, zero, Quat::from_array([0.0; 4]), 1.0)
            .is_err());
        assert!(leaves.push(zero, zero, up, 0.0).is_err());
        assert!(leaves.is_empty());
        for i in 0..150 {
            leaves.push(Vec3::X * i as f32, zero, up, 1.0).unwrap();
        }
        let before = leaves.state_hash();
        let step = LeafStep::default();
        for bad in [
            LeafStep { dt: -1.0, ..step },
            LeafStep {
                substeps: 0,
                ..step
            },
            LeafStep {
                air_density: f32::INFINITY,
                ..step
            },
        ] {
            assert!(leaves
                .step_with(&CpuRayonBackend, bad, STILL, OPEN)
                .is_err());
        }
        let gap = |p: Vec3| if p.x > 120.0 { Vec3::NAN } else { Vec3::X };
        assert!(leaves.step_with(&CpuRayonBackend, step, gap, OPEN).is_err());
        for distance in [f32::NAN, f32::NEG_INFINITY] {
            let hole = |p: Vec3| SdfSample::new(if p.x > 120.0 { distance } else { 1.0 }, 0);
            assert!(leaves
                .step_with(&CpuRayonBackend, step, STILL, hole)
                .is_err());
        }
        assert_eq!(leaves.state_hash(), before);
        leaves
            .step_with(&CpuRayonBackend, LeafStep { dt: 0.0, ..step }, STILL, OPEN)
            .unwrap();
        assert_eq!(leaves.state_hash(), before);
        leaves.spins.y.pop();
        assert!(leaves
            .step_with(&CpuRayonBackend, step, STILL, OPEN)
            .is_err());
    }
}
