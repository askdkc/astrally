// SPDX-License-Identifier: MIT
// Copyright (c) 2026 tuzumi minami
//
// Design inspiration: the three states of whitewater (bubbles, foam, spray) and the memory
// of wet rock in "Intertidal: real-time water simulation with WebGPU" by Yong Su
// (jeantimex), MIT, https://github.com/jeantimex/Intertidal. The equations, constants and
// code here were written for symplect3d. No upstream code, shader, mesh or palette is used.

//! Whitewater where the sea meets rock: spray, foam and bubbles, and how wet the rock is.
//!
//! [Whitewater] follows a bounded number of tracers over a water surface that something else
//! computes, such as `sea::Sea` or a `heightmap::HeightMap`, next to a rock given as a signed
//! distance field. The tracers are for the picture. They carry no mass, do not push the water
//! and measure no volume. Breaking waves, run-up and the flow around the rock are not
//! simulated either: they are there only if the water passed to a step has them.
//!
//! Units are SI and +Y points up. The rock does not move.
//!
//! # A step
//!
//! 1. **Impact.** The region is divided into cubic cells, and those that the surface of the
//!    rock passes through each hold one [RockSite]. A site is a candidate if the water stands
//!    within [WhitewaterConfig::impact_band] of it. The water hits it with the speed
//!    `I = max(0, -v · n)`, for the velocity `v` of the water and the normal `n` of the rock.
//!    Between the threshold and the speed of full strength, `G` rises from 0 to 1, and the
//!    site sends out `emission_rate * cell² * dt * G` tracers, rounded up or down at random.
//!    Water that does not run against rock faster than the threshold sends out none.
//! 2. **Motion.** The state of a tracer decides how it moves and what it can become, and it
//!    changes at most once per step:
//!
//!    | State | Moves | Becomes |
//!    |---|---|---|
//!    | [Kind::Bubble] | towards the flow, which fades with the depth, and upwards | foam at the surface, or spray if the water drops away below it |
//!    | [Kind::Foam] | with the surface | a bubble or spray when the surface moves away from it by more than twice the band |
//!    | [Kind::Spray] | on a ballistic path with linear drag | a bubble if it falls fast into the water, else foam; it ends on rock |
//!
//!    A bubble turns into foam within one band of the surface, and foam lets go only at two,
//!    so tracers do not flicker between states.
//! 3. **Life.** A tracer starts with a full life and spends it at the rate of its current
//!    state. It ends when nothing is left, when it leaves the region and when it gets stuck
//!    in the rock. Without new impacts all are gone after the longest of the three lifetimes.
//! 4. **Wetness.** Each site dries by the factor `exp(-dt / dry_time)`, is raised by impacts
//!    and by the spray that lands on it, and is 1 under water.
//!
//! # Limits on numbers and identity
//!
//! There are never more than [WhitewaterConfig::max_particles] tracers. Those that end make
//! room first. Then the sites are served in the order of their cells, and what does not fit is
//! counted in [WhitewaterState::rejected_count] and gets no id. The ids count the tracers that
//! did start, from 0 without gaps, and are never used again, so `next_id - expired_count` is
//! always the number of live tracers. A cap that is reached often favors the first cells, so
//! lower the emission rate then.
//!
//! # Same bits
//!
//! A step is a pure function of the state, the configuration and the two closures. Random
//! numbers depend on the seed, the tick, the cell and the number within the cell, never on the
//! order in which threads finish, so the state has the same bits at any thread count. A step
//! that fails leaves the state as it was.
//!
//! # Drawing
//!
//! [Whitewater::frame] gives a [ShoreFrame] that does not change. What alters the shape of the
//! picture, [ShoreFrame::foam_bump] and [ShoreFrame::spray_hit], belongs to the primary hit
//! that Beauty and Clay share. [ShoreFrame::foam_cover] and [ShoreFrame::wetness] only alter
//! the material, so Clay ignores them.

use std::io;

use glam::{Vec2, Vec3};

use crate::backend::{ComputeBackend, CpuRayonBackend};
use crate::bvh::{capsule_box, ray_capsule, Bvh};
use crate::heightmap::HeightMap;
use crate::math::portable::exp;
use crate::math::{hash_u32, max, min, Ray};
use crate::sdf::{checked_normal, Hit, SdfSample};
use crate::sea::SeaFrame;

/// Largest numbers of cells in a region, of sites on the rock and of tracers.
const MOST_CELLS: u64 = 1 << 26;
/// Largest numbers of cells along one axis and between a region and the origin of the
/// coordinates. A step through the region as short as a part of a cell would otherwise get
/// lost in the rounding, and the search for rock would not end.
const MOST_ALONG: u64 = 1 << 16;
const MOST_AWAY: f32 = 1048576.0;
const MOST_SITES: usize = 1 << 22;
const MOST_PARTICLES: usize = 1 << 22;
/// Coordinates, speeds and distances beyond this, in SI units, count as errors.
const REACH: f32 = 1e6;
/// Items per parallel task.
const TASK: usize = 1024;
/// Offset of the samples for a normal of the rock, as a share of a cell.
const PROBE: f32 = 0.05;
/// How far outside the rock the middle of the layer of its sites lies, as a share of a cell.
const LAYER: f32 = 1.0 / 64.0;
/// Attempts to push a tracer out of the rock.
const PUSHES: usize = 4;
/// Smallest steps that look for rock along the way of a tracer, as shares of the way and of
/// a cell. The smaller one counts, so that a long way does not skip a wall.
const STEP_OF_WAY: f32 = 1.0 / 32.0;
const STEP_OF_CELL: f32 = 0.25;
/// Wetness below this counts as dry. It is less than a step of an 8-bit image, and without
/// it the smallest numbers would never reach zero.
const DRY: f32 = 1.0 / 1024.0;
/// Foam lets go of the surface at this many bands.
const RELEASE: f32 = 2.0;
/// A tracer of foam stands for a raft of this many of its radii.
const RAFT: f32 = 4.0;
/// Seconds over which foam grows to its full size after it has formed, and the share of its
/// life over which it shrinks at the end.
const GROW: f32 = 0.1;
const SHRINK: f32 = 0.3;
/// Bins of foam along an edge of a [ShoreFrame] at most.
const MOST_BINS: f32 = 512.0;

const BAD_WATER: &str = "the water must have a finite height and velocity within 1e6";
const BAD_ROCK: &str = "the distance to the rock must be finite";

/// State of a tracer.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum Kind {
    /// Air under water.
    Bubble,
    /// Air on the surface.
    Foam,
    /// Water in the air.
    Spray,
}

impl Kind {
    /// All states, in the order of [ShoreFrame].
    pub const ALL: [Self; 3] = [Self::Bubble, Self::Foam, Self::Spray];
}

/// The box that is simulated, divided into cubic cells.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct ShoreRegion {
    /// Corner with the smallest coordinates, in m. The region must lie within 1e6 m and 2^20
    /// cells of the origin of the coordinates.
    pub origin: Vec3,
    /// Edge of a cell in m, from 1e-3 to 10. Wetness and impacts are resolved to this. Rock
    /// that is thinner than a cell can slip through.
    pub cell: f32,
    /// Number of cells along x, y and z, each at most 2^16 and at most 2^26 in total.
    pub cells: [u32; 3],
}

impl ShoreRegion {
    /// Corner with the largest coordinates, in m.
    pub fn end(&self) -> Vec3 {
        self.origin + self.extent()
    }

    fn extent(&self) -> Vec3 {
        Vec3::from_array(self.cells.map(|n| n as f32)) * self.cell
    }

    fn contains(&self, p: Vec3) -> bool {
        p.cmpge(self.origin).all() && p.cmple(self.end()).all()
    }

    /// The share of the straight way `way` from a point inside that lies in the region, from
    /// 0 to 1.
    fn share_inside(&self, from: Vec3, way: Vec3) -> f32 {
        let end = self.end();
        (0..3).fold(1.0, |share, axis| {
            let border = if way[axis] > 0.0 {
                end[axis]
            } else if way[axis] < 0.0 {
                self.origin[axis]
            } else {
                return share;
            };
            max(min((border - from[axis]) / way[axis], share), 0.0)
        })
    }

    /// The nearest point in the region.
    fn nearest(&self, p: Vec3) -> Vec3 {
        let end = self.end();
        Vec3::from([0, 1, 2].map(|axis| max(min(p[axis], end[axis]), self.origin[axis])))
    }

    /// Number of a cell, which also numbers its site.
    fn index(&self, [i, j, k]: [u32; 3]) -> u32 {
        (k * self.cells[1] + j) * self.cells[0] + i
    }

    fn validate(&self) -> Result<(), &'static str> {
        if !(1e-3..=10.0).contains(&self.cell) {
            return Err("shore cells must measure between 1e-3 and 10 m");
        }
        let cells = self.cells.map(u64::from);
        if !cells.iter().all(|n| (1..=MOST_ALONG).contains(n))
            || cells.iter().product::<u64>() > MOST_CELLS
        {
            return Err("a shore region needs from 1 to 2^16 cells per axis and 2^26 in total");
        }
        let reach = Vec3::splat(min(REACH, MOST_AWAY * self.cell));
        // False for NaN.
        let near = |p: Vec3| p.abs().cmple(reach).all();
        if !near(self.origin) || !near(self.end()) {
            return Err("a shore region must lie within 1e6 m and 2^20 cells of the origin");
        }
        Ok(())
    }
}

/// Seconds that a tracer lasts if it stays in one state, each from 0.01 to 120.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Lifetimes {
    pub bubble: f32,
    pub foam: f32,
    pub spray: f32,
}

impl Lifetimes {
    fn of(&self, kind: Kind) -> f32 {
        match kind {
            Kind::Bubble => self.bubble,
            Kind::Foam => self.foam,
            Kind::Spray => self.spray,
        }
    }
}

/// Settings of [Whitewater], fixed for its whole life. The defaults are plausible values for
/// waves of some decimeters, not measurements.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct WhitewaterConfig {
    /// Start of all random numbers.
    pub seed: u64,
    /// Seconds per tick, from 1e-4 to 0.1.
    pub dt: f32,
    /// Largest number of live tracers, up to 2^22.
    pub max_particles: usize,
    /// Where tracers live and rock gets wet.
    pub region: ShoreRegion,
    /// Downward acceleration of spray in m/s².
    pub gravity: f32,
    /// Velocity of the air in m/s.
    pub wind: Vec3,
    /// Largest difference in height, in m, between a site and the water that can hit it.
    pub impact_band: f32,
    /// Speed against the rock in m/s from which the water sends out tracers. Not zero, so
    /// that still water sends out none.
    pub impact_threshold: f32,
    /// Speed against the rock in m/s of the full emission rate, above the threshold.
    pub impact_full: f32,
    /// Tracers per m² of rock and second at full strength.
    pub emission_rate: f32,
    /// Share of the impact speed with which spray leaves the rock, from 0 to 4.
    pub throw: f32,
    /// Drag of the air on spray in 1/s.
    pub spray_drag: f32,
    /// Speed in m/s at which the largest bubbles rise. Smaller ones rise in proportion.
    pub bubble_rise: f32,
    /// Rate in 1/s at which bubbles take on the velocity of the water.
    pub bubble_response: f32,
    /// Depth in m over which the flow below the surface fades to 1/e.
    pub flow_depth: f32,
    /// Distance from the surface in m within which a tracer belongs to it.
    pub surface_band: f32,
    /// Speed in m/s, relative to the water, above which falling spray dives as a bubble.
    pub plunge_speed: f32,
    /// How long each state lasts.
    pub lifetimes: Lifetimes,
    /// Smallest and largest radius of a tracer in m. The largest must fit twice into a cell.
    pub radius: [f32; 2],
    /// Share of the dry part of a site that one landing drop of spray wets, from 0 to 1.
    pub splash_wetting: f32,
    /// Seconds in which wetness falls to 1/e, from 0.01 to 600.
    pub dry_time: f32,
}

impl Default for WhitewaterConfig {
    fn default() -> Self {
        Self {
            seed: 0,
            dt: 1.0 / 60.0,
            max_particles: 1 << 16,
            region: ShoreRegion {
                origin: Vec3::new(-1.6, -0.8, -1.6),
                cell: 0.05,
                cells: [64, 40, 64],
            },
            gravity: 9.81,
            wind: Vec3::ZERO,
            impact_band: 0.1,
            impact_threshold: 0.3,
            impact_full: 1.5,
            emission_rate: 2e4,
            throw: 1.0,
            spray_drag: 0.6,
            bubble_rise: 0.22,
            bubble_response: 8.0,
            flow_depth: 0.3,
            surface_band: 0.01,
            plunge_speed: 1.2,
            lifetimes: Lifetimes {
                bubble: 2.0,
                foam: 4.0,
                spray: 3.0,
            },
            radius: [1e-3, 4e-3],
            splash_wetting: 0.35,
            dry_time: 20.0,
        }
    }
}

impl WhitewaterConfig {
    fn validate(&self) -> Result<(), &'static str> {
        if !(1e-4..=0.1).contains(&self.dt) {
            return Err("dt must lie between 1e-4 and 0.1 s");
        }
        if self.max_particles > MOST_PARTICLES {
            return Err("whitewater holds at most 2^22 particles");
        }
        self.region.validate()?;
        let speeds = [self.gravity, self.bubble_rise, self.plunge_speed];
        let rates = [self.spray_drag, self.bubble_response];
        let sound = speeds.iter().all(|v| (0.0..=1e3).contains(v))
            && rates.iter().all(|v| (0.0..=1e4).contains(v))
            && (0.0..=1e9).contains(&self.emission_rate)
            && (0.0..=4.0).contains(&self.throw)
            && self.wind.is_finite()
            && self.wind.length() <= 1e3;
        if !sound {
            return Err("whitewater speeds and rates must be finite and nonnegative");
        }
        let lengths = [self.impact_band, self.flow_depth, self.surface_band];
        if !lengths.iter().all(|v| (1e-5..=1e3).contains(v)) {
            return Err("whitewater bands and depths must lie between 1e-5 and 1e3 m");
        }
        let sound = (1e-3..=1e3).contains(&self.impact_threshold)
            && self.impact_full > self.impact_threshold
            && self.impact_full <= 1e4;
        if !sound {
            return Err("the impact threshold must be positive and below the full speed");
        }
        let [small, large] = self.radius;
        if !(small >= 1e-5 && small <= large && large <= 0.5 * self.region.cell) {
            return Err("particle radii must ascend from 1e-5 m to at most half a cell");
        }
        if !Kind::ALL
            .iter()
            .all(|&kind| (0.01..=120.0).contains(&self.lifetimes.of(kind)))
        {
            return Err("lifetimes must lie between 0.01 and 120 s");
        }
        if !(0.0..=1.0).contains(&self.splash_wetting) || !(0.01..=600.0).contains(&self.dry_time) {
            return Err("splash wetting must lie in 0..=1 and the drying time in 0.01..=600 s");
        }
        Ok(())
    }
}

/// The water surface at one point.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct WaterSample {
    /// Height in m.
    pub height: f32,
    /// Velocity of the water at the surface in m/s.
    pub velocity: Vec3,
}

impl WaterSample {
    /// Water at rest.
    pub fn still(height: f32) -> Self {
        Self {
            height,
            velocity: Vec3::ZERO,
        }
    }

    /// The velocity of the surface itself, for water known only by its height: the height
    /// `before` and `now` at the same point, `dt` seconds apart, and the `slope` now.
    ///
    /// This is the speed of the surface along its normal. The front of a wave moves forward
    /// and hits a wall, and flat water that rises does not. A current along the surface
    /// leaves no trace in the height, so add it to [Self::velocity]. If `dt` is not
    /// finite and positive, the velocity is NaN, which a step rejects.
    pub fn from_motion(before: f32, now: f32, slope: Vec2, dt: f32) -> Self {
        let rise = if dt.is_finite() && dt > 0.0 {
            (now - before) / dt
        } else {
            f32::NAN
        };
        let steepness = 1.0 + slope.x * slope.x + slope.y * slope.y;
        Self {
            height: now,
            velocity: Vec3::new(-slope.x, 1.0, -slope.y) * (rise / steepness),
        }
    }

    /// [Self::from_motion] between two moments of a sea, `dt` seconds apart.
    pub fn from_sea(before: &SeaFrame, now: &SeaFrame, xz: Vec2, dt: f32) -> Self {
        Self::from_motion(before.height(xz), now.height(xz), now.slope(xz), dt)
    }

    /// [Self::from_motion] between two maps of the water, `dt` seconds apart.
    pub fn from_maps(before: &HeightMap, now: &HeightMap, xz: Vec2, dt: f32) -> Self {
        let n = now.normal(xz);
        let slope = Vec2::new(-n.x / n.y, -n.z / n.y);
        Self::from_motion(before.height(xz), now.height(xz), slope, dt)
    }

    fn checked(self) -> Result<Self, &'static str> {
        if within_reach(self.velocity) && self.height.abs() <= REACH {
            Ok(self)
        } else {
            Err(BAD_WATER)
        }
    }
}

/// One tracer of whitewater.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Particle {
    /// Number that no other tracer of the run has or had.
    pub id: u64,
    /// Cell of the [RockSite] that sent it out.
    pub source: u32,
    pub kind: Kind,
    /// Tick at the end of which it started.
    pub born: u64,
    /// Tick of its last change of state, at first the same as `born`.
    pub changed: u64,
    /// Center in m.
    pub position: Vec3,
    /// Velocity in m/s.
    pub velocity: Vec3,
    /// Radius in m.
    pub radius: f32,
    /// Share of its life that is left, from 1 down to 0.
    pub remaining: f32,
}

/// A piece of the surface of the rock, about as large as the side of a cell. It sends out
/// tracers and has one value of wetness.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct RockSite {
    /// Number of the cell, counted along x first, then y, then z.
    pub cell: u32,
    /// Point on the rock in m.
    pub position: Vec3,
    /// Unit normal that points out of the rock.
    pub normal: Vec3,
    /// Where tracers start, clear of the rock and inside the region, or `None` if there is no
    /// room for them, as in a narrow crack or right at the end of the region.
    pub outlet: Option<Vec3>,
}

/// Everything that changes from step to step. With the same configuration and rock,
/// [Whitewater::restore] continues from it with the same bits.
#[derive(Debug, Clone, PartialEq, Default)]
pub struct WhitewaterState {
    /// Steps since the start.
    pub tick: u64,
    /// Id of the next tracer, which is also the number of tracers that have started.
    pub next_id: u64,
    /// Tracers that found no room under [WhitewaterConfig::max_particles].
    pub rejected_count: u64,
    /// Tracers that have ended.
    pub expired_count: u64,
    /// Live tracers in the order of their ids.
    pub particles: Vec<Particle>,
    /// Wetness from 0 to 1 of each of [Whitewater::sites].
    pub wetness: Vec<f32>,
}

/// What happened in one step.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct StepReport {
    /// Tracers that started.
    pub emitted: u64,
    /// Tracers that found no room.
    pub rejected: u64,
    /// Tracers that ended.
    pub expired: u64,
    /// Drops of spray among them that landed on rock.
    pub landed: u64,
}

/// Bounded whitewater around a rock. See the module documentation for the model.
///
/// ```
/// use symplect3d::glam::{Vec2, Vec3};
/// use symplect3d::sdf::SdfSample;
/// use symplect3d::sea::{Sea, SeaTile, WaveBand};
/// use symplect3d::shore::{WaterSample, Whitewater, WhitewaterConfig};
///
/// let tile = SeaTile { texels: 64, edge: 8.0 };
/// let swell = WaveBand {
///     wavelength: 2.0,
///     rms: 0.06,
///     width: 0.3,
///     direction: Vec2::X,
///     spread: 8.0,
/// };
/// let sea = Sea::new(&[tile], &[swell], 2.0, 7)?;
/// let rock = |p: Vec3| SdfSample::new(p.length() - 0.5, 1);
///
/// let config = WhitewaterConfig::default();
/// let mut water = Whitewater::new(config, rock)?;
/// let mut before = sea.at_time(0.0)?;
/// for tick in 1..=30 {
///     let now = sea.at_time(tick as f32 * config.dt)?;
///     let current = Vec3::X * 0.8;
///     let surface = |xz: Vec2| {
///         let mut sample = WaterSample::from_sea(&before, &now, xz, config.dt);
///         sample.velocity += current;
///         sample
///     };
///     water.step(surface, rock)?;
///     before = now;
/// }
/// assert!(water.state().next_id > 0);
/// assert_eq!(water.wetness(Vec3::new(0.0, -0.5, 0.0)), 1.0);
/// # Ok::<(), Box<dyn std::error::Error>>(())
/// ```
#[derive(Debug, Clone)]
pub struct Whitewater {
    config: WhitewaterConfig,
    sites: Vec<RockSite>,
    state: WhitewaterState,
}

/// What the water does to a site in one step.
#[derive(Debug, Clone, Copy, Default)]
struct Impact {
    water: Vec3,
    height: f32,
    /// Speed against the rock, and `G` of the module documentation.
    speed: f32,
    strength: f32,
    immersed: bool,
    count: u64,
}

/// A tracer after its motion.
#[derive(Debug, Clone, Copy)]
enum Moved {
    Alive(Particle),
    Ended,
    /// Ended on the rock at this place.
    Landed(Vec3),
}

fn within_reach(v: Vec3) -> bool {
    // False for NaN.
    v.abs().cmple(Vec3::splat(REACH)).all()
}

/// Random number in [0, 1) that belongs to one use of one tracer.
fn unit(seed: u64, tick: u64, cell: u32, number: u64, channel: u32) -> f32 {
    let words = [
        seed as u32,
        (seed >> 32) as u32,
        tick as u32,
        (tick >> 32) as u32,
        cell,
        number as u32,
        (number >> 32) as u32,
        channel,
    ];
    let hash = words.iter().fold(0, |h, &word| hash_u32(h ^ word));
    (hash >> 8) as f32 / 16_777_216.0
}

/// Two unit vectors across `n`, which must have unit length.
fn tangents(n: Vec3) -> [Vec3; 2] {
    let aside = if n.x.abs() < 0.7 { Vec3::X } else { Vec3::Z };
    let a = n.cross(aside).normalize_or_zero();
    [a, n.cross(a)]
}

/// Raises a value in 0..=1 by a share of what is missing to 1.
fn raise(wetness: f32, share: f32) -> f32 {
    min(wetness + (1.0 - wetness) * share, 1.0)
}

/// Maps `0..len` on the threads of a backend, in order. The first error by index wins.
fn collect<B, T>(
    backend: &B,
    len: usize,
    item: impl Fn(usize) -> Result<T, &'static str> + Sync + Send,
) -> Result<Vec<T>, &'static str>
where
    B: ComputeBackend + ?Sized,
    T: Send,
{
    let parts = backend.par_rows(len.div_ceil(TASK) as u32, |part| {
        let start = part as usize * TASK;
        (start..len.min(start + TASK))
            .map(&item)
            .collect::<Result<Vec<_>, _>>()
    });
    let mut all = Vec::with_capacity(len);
    for part in parts {
        all.append(&mut part?);
    }
    Ok(all)
}

/// The rock with checks on what it returns.
struct Rock<'a, R> {
    sdf: &'a R,
    region: &'a ShoreRegion,
}

impl<R: Fn(Vec3) -> SdfSample> Rock<'_, R> {
    fn distance(&self, p: Vec3) -> Result<f32, &'static str> {
        let d = (self.sdf)(p).dist;
        if d.is_finite() {
            Ok(d)
        } else {
            Err(BAD_ROCK)
        }
    }

    fn normal(&self, p: Vec3) -> Result<Vec3, &'static str> {
        checked_normal(p, PROBE * self.region.cell, self.sdf).ok_or(BAD_ROCK)
    }

    /// Moves a sphere out of the rock. `None` if it does not get free.
    fn clear(&self, mut p: Vec3, radius: f32) -> Result<Option<Vec3>, &'static str> {
        for _ in 0..PUSHES {
            let d = self.distance(p)?;
            if d >= radius {
                return Ok(Some(p));
            }
            // A little more than needed, so that rounding does not ask for another push.
            p += self.normal(p)? * ((radius - d) * 1.001);
        }
        Ok((self.distance(p)? >= 0.0).then_some(p))
    }

    /// Where a sphere on its way from `from` to `to` first touches rock that it moves
    /// towards, with the normal there. The search ends where the way leaves the region,
    /// so the place always lies inside.
    fn touch(
        &self,
        from: Vec3,
        to: Vec3,
        radius: f32,
    ) -> Result<Option<(Vec3, Vec3)>, &'static str> {
        if !self.region.contains(from) {
            return Ok(None);
        }
        let way = to - from;
        let length = way.length();
        let share = self.region.share_inside(from, way);
        let last = length * share;
        let shortest = min(length * STEP_OF_WAY, self.region.cell * STEP_OF_CELL);
        let shortest = max(shortest, 0.5 * radius);
        let mut along = 0.0;
        loop {
            let p = if along < last {
                from + way * (along / length)
            } else if share < 1.0 {
                from + way * share
            } else {
                to
            };
            // Rounding may put the end of the way a little outside.
            let p = self.region.nearest(p);
            let d = self.distance(p)?;
            if d < radius {
                let n = self.normal(p)?;
                if way.dot(n) < 0.0 {
                    return Ok(Some((p, n)));
                }
            }
            if along >= last {
                return Ok(None);
            }
            along = min(along + max(d - radius, shortest), last);
        }
    }
}

/// Factors of a step that depend only on the configuration.
struct Rates {
    dry: f32,
    follow: f32,
}

impl Whitewater {
    /// Finds the surface of the rock in the region. It starts dry and without tracers. Every
    /// step needs the same `rock`: the distance to it in m, negative inside, and finite
    /// everywhere, also where there is no rock near.
    pub fn new(
        config: WhitewaterConfig,
        rock: impl Fn(Vec3) -> SdfSample + Send + Sync,
    ) -> Result<Self, &'static str> {
        Self::new_with(&CpuRayonBackend, config, rock)
    }

    /// Like [Self::new] on a chosen backend. The result does not depend on it.
    pub fn new_with<B: ComputeBackend + ?Sized>(
        backend: &B,
        config: WhitewaterConfig,
        rock: impl Fn(Vec3) -> SdfSample + Send + Sync,
    ) -> Result<Self, &'static str> {
        config.validate()?;
        let sites = find_sites(backend, &config, &rock)?;
        let state = WhitewaterState {
            wetness: vec![0.0; sites.len()],
            ..Default::default()
        };
        Ok(Self {
            config,
            sites,
            state,
        })
    }

    /// Continues from a state of a run with the same configuration and rock. Fails if the
    /// state contradicts itself, the configuration or the number of sites. A different rock
    /// with as many sites goes unnoticed.
    pub fn restore(
        config: WhitewaterConfig,
        rock: impl Fn(Vec3) -> SdfSample + Send + Sync,
        state: WhitewaterState,
    ) -> Result<Self, &'static str> {
        let mut restored = Self::new(config, rock)?;
        if state.wetness.len() != restored.sites.len()
            || !state.wetness.iter().all(|w| (0.0..=1.0).contains(w))
        {
            return Err("the state needs one wetness from 0 to 1 per site of the rock");
        }
        let live = state.particles.len();
        if live > config.max_particles
            || state.next_id.checked_sub(state.expired_count) != Some(live as u64)
            || !state.particles.windows(2).all(|w| w[0].id < w[1].id)
            || state
                .particles
                .last()
                .is_some_and(|p| p.id >= state.next_id)
        {
            return Err("the particle ids of the state do not match its counters");
        }
        let [small, large] = config.radius;
        let sound = |p: &Particle| {
            within_reach(p.position)
                && within_reach(p.velocity)
                && (small..=large).contains(&p.radius)
                && p.remaining > 0.0
                && p.remaining <= 1.0
                && p.born <= p.changed
                && p.changed <= state.tick
                && restored
                    .sites
                    .binary_search_by_key(&p.source, |site| site.cell)
                    .is_ok()
        };
        if !state.particles.iter().all(sound) {
            return Err("a particle of the state is out of range");
        }
        restored.state = state;
        Ok(restored)
    }

    pub fn config(&self) -> &WhitewaterConfig {
        &self.config
    }

    /// The pieces of the surface of the rock, in the order of their cells.
    pub fn sites(&self) -> &[RockSite] {
        &self.sites
    }

    pub fn state(&self) -> &WhitewaterState {
        &self.state
    }

    /// Live tracers of one state, in the order of their ids. [Self::frame] has them as
    /// slices.
    pub fn of_kind(&self, kind: Kind) -> impl Iterator<Item = &Particle> {
        self.state.particles.iter().filter(move |p| p.kind == kind)
    }

    /// Wetness from 0 to 1 at a point on the rock, blended between the sites in the eight
    /// cells around it. Zero away from the surface and for a point that is not finite.
    pub fn wetness(&self, p: Vec3) -> f32 {
        blend(&self.config.region, &self.sites, &self.state.wetness, p)
    }

    /// Advances by [WhitewaterConfig::dt] on all CPU cores. See [Self::step_with].
    pub fn step<W, R>(&mut self, water: W, rock: R) -> Result<StepReport, &'static str>
    where
        W: Fn(Vec2) -> WaterSample + Send + Sync,
        R: Fn(Vec3) -> SdfSample + Send + Sync,
    {
        self.step_with(&CpuRayonBackend, water, rock)
    }

    /// Advances by [WhitewaterConfig::dt]. `water` gives the surface over a point `(x, z)` at
    /// the end of the step, and `rock` is that of [Self::new].
    ///
    /// New tracers start at the end of the step and move from the next one on. The state does
    /// not depend on the backend. It is replaced only when all of the next one is known, so
    /// it stays as it was if water or rock are not finite somewhere, a tracer leaves the
    /// range of 1e6 m or m/s along an axis, or a counter overflows.
    pub fn step_with<B, W, R>(
        &mut self,
        backend: &B,
        water: W,
        rock: R,
    ) -> Result<StepReport, &'static str>
    where
        B: ComputeBackend + ?Sized,
        W: Fn(Vec2) -> WaterSample + Send + Sync,
        R: Fn(Vec3) -> SdfSample + Send + Sync,
    {
        const FULL: &str = "a whitewater counter overflowed";
        let config = &self.config;
        let old = &self.state;
        let tick = old.tick.checked_add(1).ok_or(FULL)?;
        let rates = Rates {
            dry: exp(-config.dt / config.dry_time),
            follow: 1.0 - exp(-config.bubble_response * config.dt),
        };
        let rock = Rock {
            sdf: &rock,
            region: &config.region,
        };
        let water = |xz: Vec2| water(xz).checked();

        let impacts = collect(backend, self.sites.len(), |i| {
            let site = &self.sites[i];
            let at = site.outlet.unwrap_or(site.position);
            Ok(impact(config, site, tick, water(Vec2::new(at.x, at.z))?))
        })?;
        let moved = collect(backend, old.particles.len(), |i| {
            advance(config, &rates, tick, &old.particles[i], &water, &rock)
        })?;

        let mut wetness: Vec<f32> = old
            .wetness
            .iter()
            .zip(&impacts)
            .map(|(&w, impact)| {
                let dried = w * rates.dry;
                let dried = if dried < DRY { 0.0 } else { dried };
                if impact.immersed {
                    1.0
                } else {
                    raise(dried, impact.strength)
                }
            })
            .collect();
        let mut report = StepReport::default();
        let mut particles = Vec::with_capacity(moved.len());
        // In the order of the ids, because the order of the drops decides the rounding.
        for next in moved {
            match next {
                Moved::Alive(particle) => particles.push(particle),
                Moved::Ended => report.expired += 1,
                Moved::Landed(at) => {
                    report.expired += 1;
                    report.landed += 1;
                    if let Some(site) = nearest(&config.region, &self.sites, at) {
                        wetness[site] = raise(wetness[site], config.splash_wetting);
                    }
                }
            }
        }

        // One entry per new tracer: its site and its number there.
        let mut room = config.max_particles.saturating_sub(particles.len()) as u64;
        let mut starts = Vec::new();
        for (i, impact) in impacts.iter().enumerate() {
            let taken = impact.count.min(room);
            room -= taken;
            starts.extend((0..taken).map(|number| (i, number)));
            let rejected = report.rejected.checked_add(impact.count - taken);
            report.rejected = rejected.ok_or(FULL)?;
        }
        report.emitted = starts.len() as u64;
        let next_id = old.next_id.checked_add(report.emitted).ok_or(FULL)?;
        particles.append(&mut collect(backend, starts.len(), |k| {
            let (i, number) = starts[k];
            let id = old.next_id + k as u64;
            start(
                config,
                &self.sites[i],
                &impacts[i],
                [tick, id, number],
                &rock,
            )
        })?);

        let rejected_count = old.rejected_count.checked_add(report.rejected);
        self.state = WhitewaterState {
            tick,
            next_id,
            rejected_count: rejected_count.ok_or(FULL)?,
            // No more can end than have started.
            expired_count: old.expired_count + report.expired,
            particles,
            wetness,
        };
        Ok(report)
    }

    /// Arranges the current state for drawing. An error would be one of [Bvh::new], and the
    /// limits on the state rule those out.
    pub fn frame(&self) -> io::Result<ShoreFrame> {
        ShoreFrame::new(self)
    }
}

/// The sites of the rock in the order of the cells.
fn find_sites<B: ComputeBackend + ?Sized>(
    backend: &B,
    config: &WhitewaterConfig,
    rock: &(impl Fn(Vec3) -> SdfSample + Send + Sync),
) -> Result<Vec<RockSite>, &'static str> {
    let region = &config.region;
    let half = 0.5 * region.cell;
    let rock = Rock { sdf: rock, region };
    let large = config.radius[1];
    let [nx, ny, nz] = region.cells;
    let rows = backend.par_rows(ny * nz, |row| {
        let mut sites = Vec::new();
        let (j, k) = (row % ny, row / ny);
        for i in 0..nx {
            let index = [i, j, k];
            let center = Vec3::from_array(index.map(|n| n as f32 + 0.5)) * region.cell;
            let center = region.origin + center;
            let d = rock.distance(center)?;
            // A layer as thick as a cell. A flat rock therefore has one site per area of a
            // side of a cell in every direction, and two cells that share a side cannot lie
            // on different sides of the layer. It lies a little off the surface, because a
            // rock along a border of cells would leave the choice of the cell to rounding,
            // which may take both or none.
            let off = d - LAYER * region.cell;
            if !(off > -half && off <= half) {
                continue;
            }
            let normal = rock.normal(center)?;
            let position = center - normal * d;
            let outlet = position + normal * (1.5 * large);
            let open = region.contains(outlet) && rock.distance(outlet)? >= large;
            sites.push(RockSite {
                cell: region.index(index),
                position,
                normal,
                outlet: open.then_some(outlet),
            });
        }
        Ok(sites)
    });
    let mut sites = Vec::new();
    for row in rows {
        sites.append(&mut row?);
        if sites.len() > MOST_SITES {
            return Err("the rock has more than 2^22 sites, use larger cells");
        }
    }
    Ok(sites)
}

/// What the water at a site does to it.
fn impact(config: &WhitewaterConfig, site: &RockSite, tick: u64, water: WaterSample) -> Impact {
    let mut impact = Impact {
        water: water.velocity,
        height: water.height,
        immersed: water.height >= site.position.y,
        ..Default::default()
    };
    let near = (water.height - site.position.y).abs() <= config.impact_band;
    impact.speed = max(-water.velocity.dot(site.normal), 0.0);
    if !near || impact.speed <= config.impact_threshold {
        return impact;
    }
    let range = config.impact_full - config.impact_threshold;
    impact.strength = min((impact.speed - config.impact_threshold) / range, 1.0);
    if site.outlet.is_some() {
        let edge = f64::from(config.region.cell);
        let most = f64::from(config.emission_rate) * edge * edge * f64::from(config.dt);
        let chance = unit(config.seed, tick, site.cell, 0, 0);
        impact.count = (most * f64::from(impact.strength) + f64::from(chance)).floor() as u64;
    }
    impact
}

/// A new tracer at a site, with the numbers of its tick, of itself and within the site.
fn start(
    config: &WhitewaterConfig,
    site: &RockSite,
    impact: &Impact,
    [tick, id, number]: [u64; 3],
    rock: &Rock<impl Fn(Vec3) -> SdfSample>,
) -> Result<Particle, &'static str> {
    // Channel 0 has rounded the number of tracers.
    let random = |channel: u32| unit(config.seed, tick, site.cell, number, 1 + channel);
    let centered = |channel: u32| 2.0 * random(channel) - 1.0;
    let [small, large] = config.radius;
    // Few large ones and many small ones.
    let size = random(0);
    let radius = min(small + (large - small) * (size * size), large);
    let [a, b] = tangents(site.normal);
    // Only sites with an outlet count tracers.
    let outlet = site.outlet.unwrap_or(site.position);
    let half = 0.5 * config.region.cell;
    let spread = outlet + a * (centered(1) * half) + b * (centered(2) * half);
    // A push may end on the far side of a thin rock, and a site at the end of the region
    // reaches over it.
    let region = &config.region;
    let fits = |p: &Vec3| p.distance(outlet) <= 2.0 * region.cell && region.contains(*p);
    let position = rock.clear(spread, radius)?.filter(fits).unwrap_or(outlet);
    let depth = impact.height - position.y;
    let kind = if depth > config.surface_band {
        Kind::Bubble
    } else if depth < -config.surface_band || random(3) < 0.5 {
        Kind::Spray
    } else {
        Kind::Foam
    };
    let along = impact.water + site.normal * impact.speed;
    let velocity = match kind {
        Kind::Foam => along,
        Kind::Bubble => {
            let stir = site.normal * random(4) + a * centered(5) + b * centered(6);
            along + stir * (0.25 * impact.speed)
        }
        Kind::Spray => {
            let out = site.normal * (0.3 + 0.7 * random(4));
            let aside = a * (0.4 * centered(5)) + b * (0.4 * centered(6));
            let up = Vec3::Y * random(7);
            along * 0.5 + (out + aside + up) * (impact.speed * config.throw)
        }
    };
    if !within_reach(position) || !within_reach(velocity) {
        return Err("a new particle is out of range");
    }
    Ok(Particle {
        id,
        source: site.cell,
        kind,
        born: tick,
        changed: tick,
        position,
        velocity,
        radius,
        remaining: 1.0,
    })
}

/// Moves one tracer to the end of the tick.
fn advance(
    config: &WhitewaterConfig,
    rates: &Rates,
    tick: u64,
    old: &Particle,
    water: &impl Fn(Vec2) -> Result<WaterSample, &'static str>,
    rock: &Rock<impl Fn(Vec3) -> SdfSample>,
) -> Result<Moved, &'static str> {
    const TOO_FAR: &str = "a particle left the range of 1e6 m or m/s";
    let dt = config.dt;
    let band = config.surface_band;
    let mut next = *old;
    next.remaining -= dt / config.lifetimes.of(old.kind);
    if next.remaining <= 0.0 {
        return Ok(Moved::Ended);
    }
    let p = old.position;
    let over = |p: Vec3| water(Vec2::new(p.x, p.z));
    let mut v = match old.kind {
        Kind::Spray => {
            // Implicit in the drag, so that no drag is too strong for the step.
            let push = config.wind * config.spray_drag - Vec3::Y * config.gravity;
            (old.velocity + push * dt) / (1.0 + config.spray_drag * dt)
        }
        Kind::Foam => over(p)?.velocity,
        Kind::Bubble => {
            let surface = over(p)?;
            let depth = max(surface.height - p.y, 0.0);
            let rise = config.bubble_rise * (old.radius / config.radius[1]);
            let flow = surface.velocity * exp(-depth / config.flow_depth) + Vec3::Y * rise;
            old.velocity + (flow - old.velocity) * rates.follow
        }
    };
    let mut to = p + v * dt;
    if !within_reach(to) || !within_reach(v) {
        return Err(TOO_FAR);
    }
    if let Some((at, normal)) = rock.touch(p, to, old.radius)? {
        if old.kind == Kind::Spray {
            return Ok(Moved::Landed(at));
        }
        to = at;
        v -= normal * min(v.dot(normal), 0.0);
    }
    if old.kind != Kind::Spray {
        match rock.clear(to, old.radius)? {
            Some(free) => to = free,
            None => return Ok(Moved::Ended),
        }
    }
    let surface = over(to)?;
    let depth = surface.height - to.y;
    // How fast the tracer moves down through the water.
    let sinking = surface.velocity.y - v.y;
    next.kind = match old.kind {
        Kind::Spray if depth >= 0.0 && sinking > 0.0 => {
            if sinking > config.plunge_speed {
                Kind::Bubble
            } else {
                Kind::Foam
            }
        }
        Kind::Foam if depth > RELEASE * band => Kind::Bubble,
        Kind::Foam | Kind::Bubble if depth < -RELEASE * band => Kind::Spray,
        Kind::Bubble if depth < 0.0 || (depth <= band && sinking <= 0.0) => Kind::Foam,
        same => same,
    };
    if next.kind != old.kind {
        next.changed = tick;
    }
    if next.kind == Kind::Foam {
        to.y = surface.height;
        v = surface.velocity;
        // The surface may meet the rock here.
        match rock.clear(to, old.radius)? {
            Some(free) => to = free,
            None => return Ok(Moved::Ended),
        }
    }
    if !config.region.contains(to) {
        return Ok(Moved::Ended);
    }
    // The rock may have turned the velocity towards an axis, which makes that part larger.
    if !within_reach(to) || !within_reach(v) {
        return Err(TOO_FAR);
    }
    next.position = to;
    next.velocity = v;
    Ok(Moved::Alive(next))
}

/// The sites in the eight cells around a point, with their trilinear weights.
fn around<'a>(
    region: &'a ShoreRegion,
    sites: &'a [RockSite],
    p: Vec3,
) -> impl Iterator<Item = (usize, f32)> + 'a {
    let at = (p - region.origin) / region.cell - 0.5;
    let low = at.floor();
    let t = at - low;
    let corners = if p.is_finite() { 0..8 } else { 0..0 };
    corners.filter_map(move |corner: usize| {
        let mut cell = [0; 3];
        let mut weight = 1.0;
        for axis in 0..3 {
            let upper = (corner >> axis) & 1 == 1;
            let index = low[axis] + if upper { 1.0 } else { 0.0 };
            if !(index >= 0.0 && index < region.cells[axis] as f32) {
                return None;
            }
            cell[axis] = index as u32;
            weight *= if upper { t[axis] } else { 1.0 - t[axis] };
        }
        let cell = region.index(cell);
        let site = sites.binary_search_by_key(&cell, |site| site.cell).ok()?;
        Some((site, weight))
    })
}

/// The site with the largest weight around a point. The first cell wins a tie.
fn nearest(region: &ShoreRegion, sites: &[RockSite], p: Vec3) -> Option<usize> {
    let mut best: Option<(usize, f32)> = None;
    for (site, weight) in around(region, sites, p) {
        if best.is_none_or(|(_, most)| weight > most) {
            best = Some((site, weight));
        }
    }
    best.map(|(site, _)| site)
}

/// Mean of the values around a point by weight.
fn blend(region: &ShoreRegion, sites: &[RockSite], values: &[f32], p: Vec3) -> f32 {
    let (mut sum, mut weights) = (0.0, 0.0);
    for (site, weight) in around(region, sites, p) {
        sum += values[site] * weight;
        weights += weight;
    }
    if weights > 0.0 {
        min(sum / weights, 1.0)
    } else {
        0.0
    }
}

/// The state of one tick, arranged for drawing. It can be shared between threads, and every
/// query has the same bits wherever and however often it is made.
///
/// Trace the primary ray once and give both passes the same result:
///
/// - the water surface at `height + foam_bump(xz)`,
/// - the nearer of that hit and [Self::spray_hit].
///
/// Then let only Beauty read [Self::foam_cover] and [Self::wetness].
#[derive(Debug, Clone)]
pub struct ShoreFrame {
    tick: u64,
    dt: f32,
    region: ShoreRegion,
    sites: Vec<RockSite>,
    wetness: Vec<f32>,
    /// By state in the order of [Kind::ALL], then by id.
    particles: Vec<Particle>,
    /// Where the particles of each state end.
    ends: [usize; 3],
    spray: Bvh,
    /// Largest possible radius in m.
    largest: f32,
    /// Size of the bins of foam in m, their numbers along x and z, where each begins in
    /// `rafts`, and the rafts.
    bin: f32,
    bins: [usize; 2],
    first: Vec<u32>,
    rafts: Vec<Raft>,
}

/// Foam around one tracer.
#[derive(Debug, Clone, Copy)]
struct Raft {
    center: Vec2,
    /// Reach in m, and height in m at the center.
    reach: f32,
    height: f32,
}

impl ShoreFrame {
    fn new(water: &Whitewater) -> io::Result<Self> {
        let Whitewater {
            config,
            sites,
            state,
        } = water;
        let mut particles = Vec::with_capacity(state.particles.len());
        let ends = Kind::ALL.map(|kind| {
            particles.extend(water.of_kind(kind).copied());
            particles.len()
        });
        let boxes: Vec<_> = particles[ends[1]..]
            .iter()
            .map(|p| capsule_box(p.position, p.position, p.radius))
            .collect();
        let extent = config.region.extent();
        let bin = max(RAFT * config.radius[1], max(extent.x, extent.z) / MOST_BINS);
        let mut frame = Self {
            tick: state.tick,
            dt: config.dt,
            region: config.region,
            sites: sites.clone(),
            wetness: state.wetness.clone(),
            spray: Bvh::new(&boxes)?,
            largest: config.radius[1],
            bin,
            bins: [extent.x, extent.z].map(|edge| (edge / bin) as usize + 1),
            first: Vec::new(),
            rafts: Vec::new(),
            particles,
            ends,
        };
        frame.lay_foam();
        Ok(frame)
    }

    /// Sorts the rafts into their bins, in the order of the ids within each.
    fn lay_foam(&mut self) {
        let mut rafts: Vec<(usize, Raft)> = self
            .particles(Kind::Foam)
            .iter()
            .map(|p| {
                // Foam that appears or vanishes at once would flicker.
                let age = (self.tick - p.changed).saturating_add(1) as f32 * self.dt;
                let size = min(age / GROW, 1.0) * min(p.remaining / SHRINK, 1.0);
                let raft = Raft {
                    center: Vec2::new(p.position.x, p.position.z),
                    reach: RAFT * p.radius,
                    height: p.radius * size,
                };
                let [i, j] = self.bin_of(raft.center).map(|b| b as usize);
                (j * self.bins[0] + i, raft)
            })
            .collect();
        rafts.sort_by_key(|&(bin, _)| bin);
        let mut first = vec![0; self.bins[0] * self.bins[1] + 1];
        for &(bin, _) in &rafts {
            first[bin + 1] += 1;
        }
        for i in 1..first.len() {
            first[i] += first[i - 1];
        }
        self.first = first;
        self.rafts = rafts.into_iter().map(|(_, raft)| raft).collect();
    }

    /// Column and row of the nearest bin, for a finite point.
    fn bin_of(&self, xz: Vec2) -> [i64; 2] {
        let origin = Vec2::new(self.region.origin.x, self.region.origin.z);
        let at = (xz - origin) / self.bin;
        [0, 1].map(|axis| (at[axis] as i64).clamp(0, self.bins[axis] as i64 - 1))
    }

    /// Steps since the start.
    pub fn tick(&self) -> u64 {
        self.tick
    }

    /// The tracers of one state, in the order of their ids.
    pub fn particles(&self, kind: Kind) -> &[Particle] {
        let [bubble, foam, spray] = self.ends;
        match kind {
            Kind::Bubble => &self.particles[..bubble],
            Kind::Foam => &self.particles[bubble..foam],
            Kind::Spray => &self.particles[foam..spray],
        }
    }

    /// The pieces of the surface of the rock and the wetness of each, for diagnostic views.
    pub fn sites(&self) -> (&[RockSite], &[f32]) {
        (&self.sites, &self.wetness)
    }

    /// See [Whitewater::wetness].
    pub fn wetness(&self, p: Vec3) -> f32 {
        blend(&self.region, &self.sites, &self.wetness, p)
    }

    /// Sum over the rafts at a point of what `value` makes of the raft and its profile,
    /// which falls smoothly from 1 at the center to 0 at the edge.
    fn over_rafts(&self, xz: Vec2, value: impl Fn(&Raft, f32) -> f32) -> f32 {
        if !xz.is_finite() {
            return 0.0;
        }
        let [i, j] = self.bin_of(xz);
        let [columns, rows] = self.bins.map(|n| n as i64);
        let mut sum = 0.0;
        for row in max_i(j - 1)..(j + 2).min(rows) {
            // Neighbors in a row lie next to each other in memory.
            let start = (row * columns + max_i(i - 1)) as usize;
            let end = (row * columns + (i + 2).min(columns)) as usize;
            for raft in &self.rafts[self.first[start] as usize..self.first[end] as usize] {
                let away = xz - raft.center;
                let inside = 1.0 - away.length_squared() / (raft.reach * raft.reach);
                if inside > 0.0 {
                    sum += value(raft, inside * inside);
                }
            }
        }
        sum
    }

    /// Height in m that foam adds to the water, for the shape that both passes share.
    ///
    /// It is smooth, never negative, zero without foam and never exceeds twice the
    /// largest radius, however much foam there is. The surface can be steeper than the water, so
    /// include it in the height that the ray meets, not only in the normal.
    pub fn foam_bump(&self, xz: Vec2) -> f32 {
        let sum = self.over_rafts(xz, |raft, profile| raft.height * profile);
        // Half of the limit is reached where the sum equals it.
        let most = self.bump_limit();
        min(sum * (most / (sum + most)), most)
    }

    /// Upper bound of [Self::foam_bump] in m, to widen the bounds of the water.
    pub fn bump_limit(&self) -> f32 {
        2.0 * self.largest
    }

    /// Share from 0 to 1 of the surface that foam covers, for the material of Beauty.
    pub fn foam_cover(&self, xz: Vec2) -> f32 {
        let thickness = self.over_rafts(xz, |raft, profile| {
            raft.height * RAFT / raft.reach * profile
        });
        1.0 - exp(-1.5 * thickness)
    }

    /// The nearest drop of spray with `0 < t < t_max`, for the primary hit that both passes
    /// share and for shadows. Drops are spheres. A ray that starts inside one meets its far
    /// side.
    pub fn spray_hit(&self, ray: &Ray, t_max: f32, surface_id: u16) -> Option<Hit> {
        let drops = self.particles(Kind::Spray);
        let (t, _, normal) = self.spray.closest_with(ray, t_max, |i, limit| {
            let drop = &drops[i as usize];
            ray_capsule(ray, limit, drop.position, drop.position, drop.radius)
        })?;
        Some(Hit {
            t,
            position: ray.at(t),
            normal,
            surface_id,
        })
    }
}

fn max_i(i: i64) -> i64 {
    i.max(0)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn ball(p: Vec3) -> SdfSample {
        SdfSample::new(p.length() - 0.5, 1)
    }

    fn floor(p: Vec3) -> SdfSample {
        SdfSample::new(p.y, 1)
    }

    fn particle(kind: Kind, position: Vec3, velocity: Vec3) -> Particle {
        Particle {
            id: 0,
            source: 0,
            kind,
            born: 0,
            changed: 0,
            position,
            velocity,
            radius: 2e-3,
            remaining: 1.0,
        }
    }

    /// One tick of a tracer over water with the given surface, far above a flat floor.
    fn moved(config: &WhitewaterConfig, old: &Particle, water: WaterSample) -> Moved {
        let rates = Rates {
            dry: 1.0,
            follow: 1.0 - exp(-config.bubble_response * config.dt),
        };
        let deep = |p: Vec3| SdfSample::new(p.y + 0.7, 1);
        let rock = Rock {
            sdf: &deep,
            region: &config.region,
        };
        advance(config, &rates, 9, old, &|_| Ok(water), &rock).unwrap()
    }

    fn alive(moved: Moved) -> Particle {
        match moved {
            Moved::Alive(particle) => particle,
            other => panic!("{other:?}"),
        }
    }

    #[test]
    fn random_numbers_depend_on_every_word_and_are_pinned() {
        let base = unit(1, 2, 3, 4, 5);
        assert_eq!(base, unit(1, 2, 3, 4, 5));
        for other in [
            unit(9, 2, 3, 4, 5),
            unit(1 | (1 << 40), 2, 3, 4, 5),
            unit(1, 9, 3, 4, 5),
            unit(1, 2 | (1 << 40), 3, 4, 5),
            unit(1, 2, 9, 4, 5),
            unit(1, 2, 3, 9, 5),
            unit(1, 2, 3, 4 | (1 << 40), 5),
            unit(1, 2, 3, 4, 9),
        ] {
            assert_ne!(base, other);
        }
        let mean = (0..4096).map(|n| unit(0, 0, 0, n, 0)).sum::<f32>() / 4096.0;
        assert!((mean - 0.5).abs() < 0.02, "{mean}");
        assert!((0..4096).all(|n| (0.0..1.0).contains(&unit(7, n, 1, 0, 0))));
    }

    #[test]
    fn a_touch_at_the_end_of_the_region_lies_inside() {
        let region = WhitewaterConfig::default().region;
        let end = region.end();
        // A wall that a tracer reaches just before it would leave. It comes from far away,
        // so that rounding may put the place beyond the end.
        let wall = |p: Vec3| SdfSample::new(end.x - p.x, 1);
        let rock = Rock {
            sdf: &wall,
            region: &region,
        };
        for n in 0..2000 {
            let [x, y, z] = [0, 1, 2].map(|channel| unit(3, 0, 0, n, channel) - 0.5);
            let from = Vec3::new(end.x - 2.5 - x, 0.1 * y, 0.1 * z);
            let to = from + Vec3::new(4.0 + x, 0.1 * z, 0.1 * y);
            // So small that only the last place of the search is near enough.
            let (at, normal) = rock.touch(from, to, 1e-6).unwrap().unwrap();
            assert!(region.contains(at), "{n}: {at:?}");
            assert!(normal.x < -0.99);
        }
    }

    #[test]
    fn sites_lie_on_the_rock_and_cover_its_area() {
        let config = WhitewaterConfig::default();
        let water = Whitewater::new(config, ball).unwrap();
        let sites = water.sites();
        assert!(sites.windows(2).all(|w| w[0].cell < w[1].cell));
        for site in sites {
            assert!((site.position.length() - 0.5).abs() < 1e-3);
            assert!(site.normal.dot(site.position.normalize()) > 0.999);
            assert!(ball(site.outlet.unwrap()).dist >= config.radius[1]);
        }
        // A layer as thick as a cell holds the area times the edge.
        let area = sites.len() as f32 * config.region.cell * config.region.cell;
        let exact = 4.0 * std::f32::consts::PI * 0.25;
        assert!((area / exact - 1.0).abs() < 0.05, "{area} {exact}");
    }

    #[test]
    fn narrow_cracks_have_no_outlet() {
        // Two walls 4 mm apart, narrower than the largest tracer needs.
        let crack = |p: Vec3| SdfSample::new(0.002 - p.x.abs(), 1);
        let config = WhitewaterConfig::default();
        let water = Whitewater::new(config, crack).unwrap();
        assert!(!water.sites().is_empty());
        assert!(water.sites().iter().all(|site| site.outlet.is_none()));
        let flood = |_: Vec2| WaterSample {
            height: 0.0,
            velocity: Vec3::new(5.0, -5.0, 5.0),
        };
        let mut water = water;
        assert_eq!(water.step(flood, crack).unwrap().emitted, 0);
    }

    #[test]
    fn spray_falls_like_a_ball_with_linear_drag() {
        let mut config = WhitewaterConfig {
            dt: 1e-3,
            ..Default::default()
        };
        let water = WaterSample::still(-0.6);
        for drag in [0.0, 2.0] {
            config.spray_drag = drag;
            let mut p = particle(Kind::Spray, Vec3::ZERO, Vec3::new(1.0, 2.0, 0.0));
            for _ in 0..200 {
                p = alive(moved(&config, &p, water));
            }
            let (t, g) = (0.2, config.gravity);
            let exact = if drag == 0.0 {
                Vec3::new(t, 2.0 * t - 0.5 * g * t * t, 0.0)
            } else {
                let fade = (1.0 - exp(-drag * t)) / drag;
                Vec3::new(fade, (2.0 + g / drag) * fade - g / drag * t, 0.0)
            };
            assert!(p.position.distance(exact) < 2e-3, "{} {exact}", p.position);
        }
        // Without gravity, strong drag ends at the wind.
        config.gravity = 0.0;
        config.spray_drag = 1e4;
        config.wind = Vec3::new(0.0, 0.0, 3.0);
        let p = particle(Kind::Spray, Vec3::ZERO, Vec3::X * 50.0);
        let p = alive(moved(&config, &p, water));
        assert!((p.velocity - config.wind).length() < 5.0);
    }

    #[test]
    fn tracers_change_state_by_depth_and_speed() {
        let config = WhitewaterConfig::default();
        let still = WaterSample::still(0.0);
        let after = |kind, y: f32, speed: f32| {
            let old = particle(kind, Vec3::Y * y, Vec3::Y * speed);
            alive(moved(&config, &old, still))
        };
        // Slow spray floats and fast spray dives.
        assert_eq!(after(Kind::Spray, 5e-3, -0.5).kind, Kind::Foam);
        assert_eq!(after(Kind::Spray, 5e-3, -4.0).kind, Kind::Bubble);
        assert_eq!(after(Kind::Spray, 0.3, -0.5).kind, Kind::Spray);
        // Spray that starts below the surface may leave it.
        assert_eq!(after(Kind::Spray, -0.04, 1.0).kind, Kind::Spray);
        // A bubble has to come up into the band.
        assert_eq!(after(Kind::Bubble, -0.2, 0.0).kind, Kind::Bubble);
        assert_eq!(after(Kind::Bubble, -5e-3, 0.0).kind, Kind::Foam);
        assert_eq!(after(Kind::Bubble, 0.1, 0.0).kind, Kind::Spray);
        // Foam holds on for two bands and then lies on the surface.
        for y in [-0.015, 0.015] {
            let foam = after(Kind::Foam, y, 0.0);
            assert_eq!((foam.kind, foam.position.y), (Kind::Foam, 0.0));
            assert_eq!(foam.changed, 0);
        }
        assert_eq!(after(Kind::Foam, -0.03, 0.0).kind, Kind::Bubble);
        let thrown = after(Kind::Foam, 0.03, 0.0);
        assert_eq!((thrown.kind, thrown.changed), (Kind::Spray, 9));
    }

    #[test]
    fn fast_spray_does_not_pass_through_rock() {
        let config = WhitewaterConfig::default();
        // 5 m in one tick, against a wall as thick as a cell.
        let wall = |p: Vec3| SdfSample::new((p.x - 0.3).abs() - 0.025, 1);
        let rock = Rock {
            sdf: &wall,
            region: &config.region,
        };
        let from = Vec3::new(-0.2, 0.1, 0.0);
        let to = from + Vec3::X * 5.0;
        let (at, normal) = rock.touch(from, to, 2e-3).unwrap().unwrap();
        // Found within the smallest step after the touch.
        let depth = at.x - 0.273;
        assert!(
            (-1e-4..=0.0126).contains(&depth) && normal.x < -0.99,
            "{at}"
        );
        // It may leave rock that it touches.
        let away = Vec3::new(0.2735, 0.0, 0.0);
        assert!(rock.touch(away, away - Vec3::X, 2e-3).unwrap().is_none());
    }

    #[test]
    fn spray_that_lands_ends_and_wets_the_rock() {
        let config = WhitewaterConfig::default();
        let mut water = Whitewater::new(config, ball).unwrap();
        let top = Vec3::Y * 0.5;
        let mut drop = particle(Kind::Spray, Vec3::Y * 0.52, Vec3::Y * -3.0);
        drop.source = water.sites[0].cell;
        water.state.particles = vec![drop, Particle { id: 1, ..drop }];
        water.state.next_id = 2;
        let away = |_: Vec2| WaterSample::still(-2.0);
        let report = water.step(away, ball).unwrap();
        assert_eq!((report.expired, report.landed), (2, 2));
        assert_eq!(water.state.expired_count, 2);
        // The second drop wets a share of what the first one left dry.
        let site = nearest(&config.region, &water.sites, top).unwrap();
        let share = config.splash_wetting;
        let expected = 1.0 - (1.0 - share) * (1.0 - share);
        assert!((water.state.wetness[site] - expected).abs() < 1e-6);
        assert_eq!(water.state.wetness.iter().filter(|&&w| w > 0.0).count(), 1);
    }

    #[test]
    fn only_water_that_runs_against_rock_hits_it() {
        let config = WhitewaterConfig::default();
        let site = RockSite {
            cell: 0,
            position: Vec3::ZERO,
            normal: Vec3::X,
            outlet: Some(Vec3::X * 0.006),
        };
        let hit = |height: f32, velocity: Vec3| {
            impact(&config, &site, 1, WaterSample { height, velocity })
        };
        let full = hit(0.0, Vec3::X * -2.0);
        // 2e4 per m² and second on 25 cm² for a sixtieth of a second.
        assert_eq!((full.speed, full.strength, full.count), (2.0, 1.0, 1));
        assert_eq!(hit(0.0, Vec3::X * 2.0).count, 0);
        assert_eq!(hit(0.0, Vec3::new(0.0, 5.0, 5.0)).strength, 0.0);
        assert_eq!(hit(0.0, Vec3::X * -0.3).strength, 0.0);
        assert_eq!(hit(0.11, Vec3::X * -2.0).strength, 0.0);
        assert!(hit(0.11, Vec3::ZERO).immersed && !hit(-0.01, Vec3::ZERO).immersed);
        // The mean over many ticks is the rate, also where it is a fraction.
        let mut fine = config;
        fine.emission_rate = 0.3 / (0.05 * 0.05 * fine.dt);
        let water = WaterSample {
            height: 0.0,
            velocity: Vec3::X * -2.0,
        };
        let count: u64 = (0..10_000)
            .map(|t| impact(&fine, &site, t, water).count)
            .sum();
        assert!((2850..3150).contains(&count), "{count}");
    }

    #[test]
    fn a_moving_front_has_the_speed_of_its_surface() {
        // A slope of 45 degrees that moves along +x at 2 m/s rises at 2 m/s everywhere.
        let v = WaterSample::from_motion(1.0, 1.02, Vec2::new(-1.0, 0.0), 0.01).velocity;
        assert!((v - Vec3::new(1.0, 1.0, 0.0)).length() < 1e-4, "{v}");
        let map =
            |t: f32| HeightMap::from_fn(Vec2::splat(-1.0), 0.0625, 33, 33, |p: Vec2| 2.0 * t - p.x);
        if let (Ok(before), Ok(now)) = (map(0.0), map(0.01)) {
            let sample = WaterSample::from_maps(&before, &now, Vec2::new(0.1, 0.2), 0.01);
            assert!((sample.velocity - v).length() < 1e-3, "{}", sample.velocity);
        } else {
            panic!("the maps are valid");
        }
        assert!(WaterSample::from_motion(0.0, 0.0, Vec2::ZERO, 0.0)
            .checked()
            .is_err());
    }

    #[test]
    fn wetness_blends_between_sites_and_vanishes_away_from_rock() {
        let config = WhitewaterConfig::default();
        let mut water = Whitewater::new(config, floor).unwrap();
        let sites = water.sites.clone();
        for (w, site) in water.state.wetness.iter_mut().zip(&sites) {
            *w = if site.position.x < 0.0 { 1.0 } else { 0.0 };
        }
        assert_eq!(water.wetness(Vec3::new(-0.5, 0.0, 0.1)), 1.0);
        assert_eq!(water.wetness(Vec3::new(0.5, 0.0, 0.1)), 0.0);
        let middle = water.wetness(Vec3::new(0.0, 0.0, 0.1));
        assert!((middle - 0.5).abs() < 1e-3, "{middle}");
        assert_eq!(water.wetness(Vec3::new(-0.5, 0.4, 0.1)), 0.0);
        assert_eq!(water.wetness(Vec3::splat(f32::NAN)), 0.0);
        assert_eq!(water.wetness(Vec3::splat(1e30)), 0.0);
    }

    #[test]
    fn foam_is_bounded_and_smooth_and_spray_is_hit() {
        let config = WhitewaterConfig::default();
        let mut water = Whitewater::new(config, floor).unwrap();
        water.state.tick = 100;
        let empty = water.frame().unwrap();
        assert_eq!(empty.foam_bump(Vec2::ZERO), 0.0);
        assert_eq!(empty.foam_cover(Vec2::ZERO), 0.0);
        let down = Ray::new(Vec3::new(0.0, 1.0, 0.0), Vec3::NEG_Y);
        assert!(empty.spray_hit(&down, 9.0, 3).is_none());

        for id in 0..500 {
            let mut foam = particle(Kind::Foam, Vec3::new(-0.8, 0.0, 0.3), Vec3::ZERO);
            foam.radius = config.radius[1];
            water.state.particles.push(Particle { id, ..foam });
        }
        for (id, y) in [(500, 0.2), (501, 0.4), (502, 0.3)] {
            let spray = particle(Kind::Spray, Vec3::Y * y, Vec3::ZERO);
            water.state.particles.push(Particle { id, ..spray });
        }
        let frame = water.frame().unwrap();
        let ids: Vec<_> = frame.particles(Kind::Spray).iter().map(|p| p.id).collect();
        assert_eq!(ids, [500, 501, 502]);
        assert_eq!(frame.particles(Kind::Foam).len(), 500);
        assert!(frame.particles(Kind::Bubble).is_empty());

        let hit = frame.spray_hit(&down, 9.0, 3).unwrap();
        assert!(
            (hit.t - 0.598).abs() < 1e-5 && hit.normal.y > 0.999,
            "{hit:?}"
        );
        assert_eq!(hit.surface_id, 3);
        assert!(frame.spray_hit(&down, 0.5, 3).is_none());

        let center = Vec2::new(-0.8, 0.3);
        let (most, reach) = (frame.bump_limit(), RAFT * config.radius[1]);
        assert_eq!(most, 2.0 * config.radius[1]);
        let mut last = frame.foam_bump(center);
        assert!(last > 0.9 * most && last <= most);
        assert!(frame.foam_cover(center) > 0.99 && frame.foam_cover(center) <= 1.0);
        for i in 1..=2000 {
            let bump = frame.foam_bump(center + Vec2::X * (reach * i as f32 / 2000.0));
            assert!(
                bump <= last + 1e-8 && last - bump < 0.02 * most,
                "{i}: {last} {bump}"
            );
            last = bump;
        }
        assert_eq!(frame.foam_bump(center + Vec2::X * (1.001 * reach)), 0.0);
        assert_eq!(frame.foam_bump(Vec2::splat(f32::NAN)), 0.0);
        assert_eq!(frame.foam_cover(Vec2::splat(1e30)), 0.0);
    }
}
