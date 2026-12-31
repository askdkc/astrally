//! Wet snow in the air, on surfaces and under light.
//!
//! Three parts that work together or alone:
//!
//! - [Snowfall] places the clustered flakes of *botan-yuki* (牡丹雪), the large wet
//!   aggregates that fall a little above freezing. [Snowfall::frame] gives the flakes at any
//!   time without stepping through the time before it.
//! - [SnowCover] tells how much of an upward-facing surface, such as a wall top, a pole or a
//!   leaf, those flakes have covered.
//! - [SnowSurface] shades lying snow and flakes: light that scatters inside a [Snowpack],
//!   and the glints of single crystals.
//!
//! All lengths are in m, +Y is up, and the scene must use the same units. The result has the
//! same bits at any thread count and on any platform. No built-in scene uses this module.
//!
//! ```
//! use symplect3d::glam::Vec3;
//! use symplect3d::math::Ray;
//! use symplect3d::snow::{SnowLayer, Snowfall, SnowfallConfig};
//!
//! let eye = Vec3::new(0.0, 1.6, 0.0);
//! let layers = SnowLayer::depth_layers(eye, Vec3::NEG_Z);
//! let snowfall = Snowfall::new(SnowfallConfig::botan_yuki(7), &layers[..1])?;
//! // Frame 90 at 30 frames per second. Do this once per frame, not per pixel.
//! let frame = snowfall.frame(90.0 / 30.0)?;
//! let flake = &frame.flakes()[0];
//! let ray = Ray::new(eye, flake.position - eye);
//! assert!(frame.hit(&ray, 100.0).is_some());
//!
//! // How far has the same snow covered a level wall top after a minute, and a wall?
//! let cover = snowfall.cover();
//! assert!(cover.covered(Vec3::Y, 1.0, 60.0) > cover.covered(Vec3::X, 1.0, 60.0));
//! # Ok::<(), &'static str>(())
//! ```

use std::array::from_fn;

use glam::{Vec2, Vec3};

use crate::backend::{ComputeBackend, CpuRayonBackend};
use crate::bvh::{capsule_box, ray_capsule, Bvh};
use crate::material::LightingRig;
use crate::math::portable::{cos, exp, ln, sin};
use crate::math::{hash_u32, lerp, max, min, pow5, smoothstep, value_noise3, Aabb, Ray};
use crate::refraction::ClearMedium;
use crate::subsurface::{Layer, Subsurface, TranslucentPoint};

const GRAVITY: f64 = 9.81;
/// Density of air near freezing in kg/m³.
const AIR: f64 = 1.29;
/// Drag coefficient of a flake, a plausible value for a rough aggregate.
const DRAG: f64 = 1.3;
/// Density of ice in kg/m³.
const ICE: f64 = 917.0;

/// Balls that make up a flake.
const LOBES: usize = 20;
/// Different arrangements of these balls. Each flake turns one of them its own way.
const SHAPES: usize = 32;
/// Largest number of flakes of all layers.
const MAX_FLAKES: usize = 1 << 22;
/// Flakes computed by one task.
const CHUNK: usize = 1024;

/// Period in s, wavelength in m and share of the speed of the two eddies along each axis.
const EDDIES: [[(f64, f64, f64); 2]; 2] = [
    [(4.3, 7.1, 0.65), (1.9, 2.9, 0.35)],
    [(5.1, 8.3, 0.65), (2.3, 3.7, 0.35)],
];

/// A box of air with its own number and size of flakes.
///
/// Flakes that leave through the floor come back at the top at another place, and those that
/// drift out at one side come back at the other. Make the box larger than the picture, so
/// that nobody sees this. Layers may overlap, and their flakes then add up.
#[derive(Debug, Clone, Copy)]
pub struct SnowLayer {
    /// Where the centers of the flakes are.
    pub region: Aabb,
    /// Number of flakes.
    pub count: u32,
    /// Smallest and largest diameter in m. Small flakes are more frequent.
    pub diameter: [f32; 2],
}

impl SnowLayer {
    /// Three layers for a camera at `eye`: few large flakes from 0.5 to 3.5 m ahead, medium
    /// ones up to 14 m and many small ones up to 50 m. In nature the sizes do not depend on
    /// the distance. This order saves flakes that a picture cannot resolve and keeps the
    /// near ones distinct.
    ///
    /// Only the horizontal direction of `forward` counts. The boxes follow the axes of the
    /// world, and flakes belong to their box. For a moving camera, call this once per shot,
    /// or the snow moves along with the camera.
    pub fn depth_layers(eye: Vec3, forward: Vec3) -> [Self; 3] {
        let ahead = Vec3::new(forward.x, 0.0, forward.z).normalize_or_zero();
        [
            (2.0, Vec3::new(3.0, 3.0, 3.0), 160, [0.012, 0.030]),
            (8.0, Vec3::new(12.0, 8.0, 12.0), 5_000, [0.008, 0.022]),
            (30.0, Vec3::new(40.0, 18.0, 40.0), 30_000, [0.006, 0.016]),
        ]
        .map(|(distance, size, count, diameter)| {
            let center = eye + ahead * distance;
            Self {
                region: Aabb::new(center - size * 0.5, center + size * 0.5),
                count,
                diameter,
            }
        })
    }

    fn valid(&self) -> bool {
        let Aabb { min, max } = self.region;
        let extent = max - min;
        let [small, large] = self.diameter;
        min.is_finite()
            && max.is_finite()
            && min.abs().max_element() <= 1e5
            && max.abs().max_element() <= 1e5
            && extent.min_element() >= 0.01
            && small >= 1e-4
            && small <= large
            && large <= 0.2
    }
}

/// How the flakes of a [Snowfall] move.
///
/// A flake falls at the speed at which drag carries its weight, `sqrt(2 g load / (ρ c))`,
/// with 1.29 kg/m³ for the density ρ of the air and a drag coefficient c of 1.3. It follows
/// the air sideways with the delay that the same drag implies, `speed / g`.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct SnowfallConfig {
    /// Start of all random numbers.
    pub seed: u64,
    /// Mean wind along x and z in m/s, up to 50 each.
    pub wind: Vec2,
    /// Largest speed of the eddies in m/s along each horizontal axis, from 0 to 10. They
    /// drift with the wind, so flakes that were released near each other swing together.
    pub eddy: f32,
    /// Radius of the small circles that a flake flutters in, in diameters of the flake, from
    /// 0 to 10.
    pub flutter: f32,
    /// Smallest and largest mass of a flake over the area that it shows from below, in
    /// kg/m², from 1e-3 to 10. Each flake draws its own.
    pub load: [f32; 2],
}

impl SnowfallConfig {
    /// Large wet flakes in nearly still air, which fall at 1.2 to 1.9 m/s. The values are
    /// plausible and not fitted to a measurement.
    pub const fn botan_yuki(seed: u64) -> Self {
        Self {
            seed,
            wind: Vec2::new(0.25, 0.08),
            eddy: 0.22,
            flutter: 0.6,
            load: [0.12, 0.30],
        }
    }

    fn valid(&self) -> bool {
        let [light, heavy] = self.load;
        self.wind.is_finite()
            && self.wind.abs().max_element() <= 50.0
            && (0.0..=10.0).contains(&self.eddy)
            && (0.0..=10.0).contains(&self.flutter)
            && light >= 1e-3
            && light <= heavy
            && heavy <= 10.0
    }
}

/// One flake, a cluster of balls.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Flake {
    /// Center of the ball that encloses the cluster.
    pub position: Vec3,
    /// Velocity in m/s, for example for motion blur.
    pub velocity: Vec3,
    /// Diameter of the enclosing ball in m.
    pub diameter: f32,
    /// Index of its [SnowLayer].
    pub layer: u32,
    /// Axes of the cluster. The second is its short one.
    axes: [Vec3; 3],
    shape: u32,
}

/// Where a ray meets a flake.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct FlakeHit {
    /// Distance along the ray.
    pub t: f32,
    /// Unit normal, which points out of the flake.
    pub normal: Vec3,
    /// Curvature of the surface in 1/m, for [SnowPoint::curvature].
    pub curvature: f32,
    /// Index into [SnowFrame::flakes].
    pub flake: u32,
}

/// Center and radius of a ball, in radii of the flake.
type Shape = [(Vec3, f32); LOBES];

/// A field of falling flakes as a function of time.
///
/// Every flake follows a formula, so frames can be computed in any order, also on different
/// machines. Flakes do not collide, melt or notice obstacles. For the snow that they leave on
/// a surface see [Self::cover].
#[derive(Debug, Clone)]
pub struct Snowfall {
    config: SnowfallConfig,
    layers: Vec<SnowLayer>,
    /// Index of the first flake of each layer, and the number of all.
    first: Vec<usize>,
    shapes: Vec<Shape>,
    cover: SnowCover,
}

/// Folds a number into a hash.
fn fold(hash: u32, number: u32) -> u32 {
    hash_u32(hash ^ number)
}

fn fold64(hash: u32, number: u64) -> u32 {
    fold(fold(hash, number as u32), (number >> 32) as u32)
}

/// Random number from 0 to below 1.
fn random(key: u32, channel: u32) -> f32 {
    (fold(key, channel) >> 8) as f32 / 16_777_216.0
}

/// Sine and cosine of an angle in turns, which may be large.
fn turn(turns: f64) -> (f32, f32) {
    let angle = ((turns - turns.floor()) * std::f64::consts::TAU) as f32;
    (sin(angle), cos(angle))
}

/// A direction for two random numbers, evenly spread over the sphere.
fn direction(u: f32, v: f32) -> Vec3 {
    let y = 2.0 * u - 1.0;
    let r = max(1.0 - y * y, 0.0).sqrt();
    let (s, c) = turn(f64::from(v));
    Vec3::new(r * c, y, r * s)
}

/// The balls of a cluster. It grows as flakes do in the air: each ball sticks to one that is
/// already there, mostly sideways, since the cluster falls flat. The unit ball encloses it.
fn shape(key: u32) -> Shape {
    let mut balls = [(Vec3::ZERO, 0.0); LOBES];
    for i in 0..LOBES {
        let key = fold(key, i as u32);
        let radius = lerp(0.35, 1.0, random(key, 0));
        let center = if i == 0 {
            Vec3::ZERO
        } else {
            let (other, reach) = balls[(random(key, 1) * i as f32) as usize];
            let side = direction(random(key, 2), random(key, 3)) * Vec3::new(1.0, 0.5, 1.0);
            other + side.normalize_or(Vec3::X) * (reach + 0.45 * radius)
        };
        balls[i] = (center, radius);
    }
    let middle = balls.iter().map(|b| b.0).sum::<Vec3>() / LOBES as f32;
    let reach = |&(center, radius): &(Vec3, f32)| (center - middle).length() + radius;
    let size = balls.iter().map(reach).fold(0.0, max);
    balls.map(|(center, radius)| ((center - middle) / size, radius / size))
}

/// Number of flakes after a layer of `count` more. `None` above [MAX_FLAKES], also where the
/// sum does not fit in a `usize` of 32 bits.
fn flakes_after(before: usize, count: u32) -> Option<usize> {
    let sum = before.checked_add(count as usize)?;
    (sum <= MAX_FLAKES).then_some(sum)
}

impl Snowfall {
    /// Checks the settings and prepares the flakes. The error names the setting that is
    /// outside its range. All layers together may hold up to 2^22 flakes.
    pub fn new(config: SnowfallConfig, layers: &[SnowLayer]) -> Result<Self, &'static str> {
        if !config.valid() {
            return Err("snowfall settings outside their documented range");
        }
        if layers.is_empty() {
            return Err("snowfall needs at least one layer");
        }
        if !layers.iter().all(SnowLayer::valid) {
            return Err(
                "snow layers need finite boxes of 0.01 m or more and diameters from 1e-4 to 0.2 m",
            );
        }
        let mut first = vec![0];
        for layer in layers {
            let next = flakes_after(first[first.len() - 1], layer.count);
            first.push(next.ok_or("snowfall allows at most 2^22 flakes")?);
        }
        let seed = fold64(0x534e_4f57, config.seed);
        let mut snowfall = Self {
            config,
            layers: layers.to_vec(),
            first,
            shapes: (0..SHAPES as u32).map(|i| shape(fold(seed, i))).collect(),
            cover: SnowCover {
                toward_sky: Vec3::Y,
                landing: 0.0,
                mass: 0.0,
                density: 150.0,
                hold: [0.26, 0.64],
                grain: 0.01,
            },
        };
        snowfall.cover = snowfall.measure();
        Ok(snowfall)
    }

    /// Layer, key of the random numbers, diameter in m, load in kg/m² and speed in m/s.
    fn traits(&self, index: usize) -> (usize, u32, f32, f32, f64) {
        let layer = self.first.partition_point(|&first| first <= index) - 1;
        let number = (index - self.first[layer]) as u32;
        let key = fold(fold(fold64(0, self.config.seed), layer as u32), number);
        // Exponential between the limits, so large flakes are rare. e^-3 = 0.0498.
        let [small, large] = self.layers[layer].diameter;
        let share = -ln(1.0 - random(key, 0) * (1.0 - 0.049_787_07)) / 3.0;
        let diameter = lerp(small, large, min(max(share, 0.0), 1.0));
        let [light, heavy] = self.config.load;
        let load = lerp(light, heavy, random(key, 1));
        let speed = (2.0 * GRAVITY * f64::from(load) / (AIR * DRAG)).sqrt();
        (layer, key, diameter, load, speed)
    }

    /// What the flakes bring to the ground, summed in the order of the flakes.
    fn measure(&self) -> SnowCover {
        let (mut landing, mut mass, mut grain, mut through) = (0.0, 0.0, 0.0, 0.0);
        for index in 0..self.first[self.layers.len()] {
            let (layer, _, diameter, load, speed) = self.traits(index);
            let extent = (self.layers[layer].region.max - self.layers[layer].region.min).as_dvec3();
            // Flakes that pass a level square metre each second.
            let rate = speed / (extent.x * extent.y * extent.z);
            let diameter = f64::from(diameter);
            let area = std::f64::consts::PI * 0.25 * diameter * diameter;
            landing += rate * area;
            mass += rate * area * f64::from(load);
            grain += rate * diameter;
            through += rate;
        }
        let [light, heavy] = self.config.load.map(f64::from);
        let speed = (GRAVITY * (light + heavy) / (AIR * DRAG)).sqrt() as f32;
        let Vec2 { x, y } = self.config.wind;
        SnowCover {
            toward_sky: Vec3::new(-x, speed, -y).normalize(),
            landing: landing as f32,
            mass: mass as f32,
            grain: if through > 0.0 {
                (grain / through) as f32
            } else {
                self.cover.grain
            },
            ..self.cover
        }
    }

    /// How this snowfall covers surfaces, as if all layers filled the air above them.
    pub fn cover(&self) -> SnowCover {
        self.cover
    }

    /// The flakes at `time` in s, which may be negative. An error if its size is above 1e7.
    pub fn frame(&self, time: f64) -> Result<SnowFrame, &'static str> {
        self.frame_with(&CpuRayonBackend, time)
    }

    /// [Self::frame] on the threads of a backend.
    pub fn frame_with<B: ComputeBackend + ?Sized>(
        &self,
        backend: &B,
        time: f64,
    ) -> Result<SnowFrame, &'static str> {
        // Also false for NaN.
        if !(-1e7..=1e7).contains(&time) {
            return Err("time must lie within 1e7 s of 0");
        }
        let count = self.first[self.layers.len()];
        let flakes = backend
            .par_rows(count.div_ceil(CHUNK) as u32, |chunk| {
                let start = chunk as usize * CHUNK;
                (start..count.min(start + CHUNK))
                    .map(|index| self.flake(index, time))
                    .collect::<Vec<_>>()
            })
            .concat();
        let boxes: Vec<_> = flakes
            .iter()
            .map(|f| capsule_box(f.position, f.position, 0.5 * f.diameter))
            .collect();
        let bvh = Bvh::new_with(backend, &boxes).map_err(|_| "flakes outside finite space")?;
        Ok(SnowFrame {
            flakes,
            shapes: self.shapes.clone(),
            bvh,
        })
    }

    fn flake(&self, index: usize, time: f64) -> Flake {
        let (layer, key, diameter, _, speed) = self.traits(index);
        let region = self.layers[layer].region;
        let (corner, extent) = (region.min.as_dvec3(), (region.max - region.min).as_dvec3());

        // Each fall through the box starts at a new random place at its top.
        let fallen = f64::from(random(key, 2)) * extent.y + speed * time;
        let falls = (fallen / extent.y).floor();
        let below_top = fallen - falls * extent.y;
        let age = below_top / speed;
        let fall = fold64(key, falls as i64 as u64);
        let start = [0, 1].map(|axis| f64::from(random(fall, axis)));
        let edge = [extent.x, extent.z];
        let wind = [self.config.wind.x, self.config.wind.y].map(f64::from);
        // Where the air around the flake was at time 0. It stays the same during a fall.
        let parcel: [f64; 2] =
            from_fn(|a| [corner.x, corner.z][a] + start[a] * edge[a] - wind[a] * (time - age));

        let delay = speed / GRAVITY;
        let rate = f64::from(lerp(0.5, 1.2, random(key, 3)));
        let hand = if random(key, 4) < 0.5 { -1.0 } else { 1.0 };
        let circle = f64::from(self.config.flutter * diameter);
        let (round_sin, round_cos) = turn(hand * rate * time + f64::from(random(key, 5)));
        let round = [round_cos, round_sin].map(f64::from);

        let mut place = [0.0; 2];
        let mut velocity = [0.0; 2];
        for a in 0..2 {
            let mut offset = start[a] * edge[a] + wind[a] * age + circle * round[a];
            let omega = std::f64::consts::TAU * hand * rate;
            velocity[a] = wind[a] + circle * omega * [-round[1], round[0]][a];
            for (period, wavelength, share) in EDDIES[a] {
                let peak = f64::from(self.config.eddy) * share;
                let omega = std::f64::consts::TAU / period;
                // An eddy varies across its own direction, like a shear wave.
                let (s, c) = turn(time / period + parcel[1 - a] / wavelength);
                let (s, c) = (f64::from(s), f64::from(c));
                // The flake follows the air with a first-order lag.
                let lag = omega * delay;
                let gain = peak / (1.0 + lag * lag);
                offset += gain / omega * (s - lag * c);
                velocity[a] += gain * (c + lag * s);
            }
            place[a] = offset - (offset / edge[a]).floor() * edge[a];
        }

        // The cluster falls flat side down, wobbles with its circles and spins slowly.
        let tilt = lerp(0.1, 0.7, random(key, 6));
        let up = Vec3::new(tilt * round_cos, 1.0, tilt * round_sin).normalize();
        let spin = f64::from(lerp(-0.5, 0.5, random(key, 7)));
        let (s, c) = turn(spin * time + f64::from(random(key, 8)));
        let side = Vec3::new(up.y, -up.x, 0.0).normalize();
        let other = side.cross(up);
        Flake {
            position: Vec3::new(
                (corner.x + place[0]) as f32,
                (corner.y + extent.y - below_top) as f32,
                (corner.z + place[1]) as f32,
            ),
            velocity: Vec3::new(velocity[0] as f32, -speed as f32, velocity[1] as f32),
            diameter,
            layer: layer as u32,
            axes: [side * c + other * s, up, other * c - side * s],
            shape: fold(key, 9) % SHAPES as u32,
        }
    }
}

/// The flakes of a [Snowfall] at one moment, ready for rays from any thread.
///
/// Trace the primary ray once and give the same [FlakeHit] to Beauty and Clay.
#[derive(Debug, Clone)]
pub struct SnowFrame {
    flakes: Vec<Flake>,
    shapes: Vec<Shape>,
    bvh: Bvh,
}

impl SnowFrame {
    /// All flakes, layer by layer. A flake keeps its index over time.
    pub fn flakes(&self) -> &[Flake] {
        &self.flakes
    }

    /// The balls of a flake as centers and radii in m, for renderers of their own.
    pub fn lobes(&self, flake: &Flake) -> [(Vec3, f32); LOBES] {
        let radius = 0.5 * flake.diameter;
        let [x, y, z] = flake.axes;
        self.shapes[flake.shape as usize % SHAPES].map(|(c, r)| {
            (
                flake.position + (x * c.x + y * c.y + z * c.z) * radius,
                r * radius,
            )
        })
    }

    /// The nearest flake with `0 < t < t_max`. A ray that starts inside a ball meets the far
    /// side of it, so start camera rays at a near plane to keep flakes off the lens.
    pub fn hit(&self, ray: &Ray, t_max: f32) -> Option<FlakeHit> {
        let (t, flake, (normal, curvature)) = self.bvh.closest_with(ray, t_max, |i, limit| {
            let mut best: Option<(f32, (Vec3, f32))> = None;
            for (center, radius) in self.lobes(&self.flakes[i as usize]) {
                let limit = best.map_or(limit, |(t, _)| t);
                if let Some((t, normal)) = ray_capsule(ray, limit, center, center, radius) {
                    best = Some((t, (normal, 1.0 / radius)));
                }
            }
            best
        })?;
        Some(FlakeHit {
            t,
            normal,
            curvature,
            flake,
        })
    }

    /// True if any flake lies on the ray with `0 < t < t_max`, for shadows.
    pub fn blocks(&self, ray: &Ray, t_max: f32) -> bool {
        self.bvh.any(ray, t_max, |i, limit| {
            self.lobes(&self.flakes[i as usize])
                .iter()
                .any(|&(center, radius)| ray_capsule(ray, limit, center, center, radius).is_some())
        })
    }
}

/// How falling snow covers surfaces. [Snowfall::cover] derives one from its flakes, and every
/// field can be changed.
///
/// Flakes land at random, so the share of a surface that `a` layers of them cover is
/// `1 - exp(-a)`. Nothing melts or slides later. The functions take
///
/// - `normal`, the unit normal of the side that is lit and seen. The underside of a leaf has
///   a normal that points down and stays free, while its upper side gets covered.
/// - `exposure`, the share from 0 to 1 of the snow that reaches the point past other things,
///   for example the visibility along [Self::toward_sky].
/// - `seconds` since the snowfall began.
///
/// An exposure or a time that is negative or NaN counts as 0.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct SnowCover {
    /// Unit vector from the ground to where the flakes come from.
    pub toward_sky: Vec3,
    /// Area of the flakes that land each second on a level surface, over its own area.
    pub landing: f32,
    /// Mass that lands on a level surface in kg/m² each second.
    pub mass: f32,
    /// Density of the snow once it lies, in kg/m³.
    pub density: f32,
    /// Vertical part of the normal below which no snow holds, and that above which all does.
    /// Wet snow sticks to steeper slopes than dry snow.
    pub hold: [f32; 2],
    /// Size in m of the clumps in [Self::mask], the mean diameter of the flakes that land.
    pub grain: f32,
}

impl SnowCover {
    /// Snow that lands and stays on a surface with this normal, over that of a level one.
    fn catch(&self, normal: Vec3, exposure: f32) -> f32 {
        let toward = max(normal.dot(self.toward_sky), 0.0) / max(self.toward_sky.y, 1e-3);
        let holds = smoothstep(self.hold[0], self.hold[1], normal.y);
        max(toward * holds * min(max(exposure, 0.0), 1.0), 0.0)
    }

    /// Mean share of the surface that snow covers, from 0 to 1.
    pub fn covered(&self, normal: Vec3, exposure: f32, seconds: f32) -> f32 {
        let rate = self.landing * self.catch(normal, exposure);
        // Zero times infinity is NaN.
        if rate > 0.0 && seconds > 0.0 {
            1.0 - exp(-rate * seconds)
        } else {
            0.0
        }
    }

    /// Whether snow lies at the point `p`, from 0 to 1, for blending materials. The clumps
    /// grow with [Self::covered] and never shrink over time: all is free where that is 0, and
    /// all is white where it is 1. The mean over a surface stays within 0.05 of `covered`.
    pub fn mask(&self, p: Vec3, normal: Vec3, exposure: f32, seconds: f32) -> f32 {
        /// Width of the soft edge of a clump, as a share of the noise.
        const EDGE: f32 = 0.2;
        let covered = self.covered(normal, exposure, seconds);
        // Noise favours middle values. This spreads them almost evenly from 0 to 1.
        let noise = smoothstep(0.15, 0.85, value_noise3(p / max(self.grain, 1e-5)));
        smoothstep(0.0, EDGE, covered * (1.0 + EDGE) - noise)
    }

    /// Thickness of the snow in m, measured along `normal`, as a distance field needs it. On
    /// a slope the vertical thickness is larger, by `1 / normal.y`. Use it in the distance
    /// field that both passes share, not only in Beauty.
    pub fn depth(&self, normal: Vec3, exposure: f32, seconds: f32) -> f32 {
        let rate = self.mass * self.catch(normal, exposure) / max(self.density, 1e-3);
        if rate > 0.0 && seconds > 0.0 {
            rate * seconds
        } else {
            0.0
        }
    }
}

/// What lying snow is made of, for the light inside it.
///
/// Grains much larger than the wavelength scatter in proportion to their surface, so the
/// scattering coefficient is `3 density / (2 ρ_ice grain_radius)`, of which a share of
/// `1 - 0.86` is left after forward scattering. Ice absorbs along the way, 1.6 times as much
/// as its volume suggests, because light stays longer in the grains. The factors 0.86 and 1.6
/// stand for grains without a regular shape. The absorption of ice comes from the table of
/// Warren and Brandt (2008) and that of water from [ClearMedium::WATER], both near 615, 545
/// and 460 nm. Soot, dust and other dirt are left out, so the snow is as white as fresh snow
/// far from a road.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Snowpack {
    /// Density of the ice in kg/m³, from 10 to 900.
    pub density: f64,
    /// Radius of the grains in m, from 1e-5 to 1e-2. Snow that melts and refreezes grows
    /// coarser, which lets light go deeper and makes it less bright.
    pub grain_radius: f64,
    /// Share of the volume that is liquid water, from 0 to 0.2. Ice, `density / 917`, and
    /// water together fill at most the whole volume.
    pub water: f64,
}

impl Snowpack {
    /// Wet snow that has just settled.
    pub const WET: Self = Self {
        density: 150.0,
        grain_radius: 4e-4,
        water: 0.03,
    };
    /// Fresh dry snow with fine grains.
    pub const FRESH: Self = Self {
        density: 90.0,
        grain_radius: 1e-4,
        water: 0.0,
    };

    /// Imaginary part of the refractive index of ice for red, green and blue. Green is the
    /// mean of the neighbours at 540 and 550 nm, and red that of 610 and 620 nm.
    const ICE_INDEX: [(f64, f64); 3] = [
        (615e-9, 0.5 * (6.890e-9 + 8.580e-9)),
        (545e-9, 0.5 * (1.813e-9 + 2.289e-9)),
        (460e-9, 1.325e-10),
    ];

    /// Solves the light transport in a deep layer of this snow. An error for values outside
    /// their ranges.
    ///
    /// The solver assumes a smooth film of refractive index 1.4 on every medium. Snow has
    /// none, so its albedo comes out somewhat too low.
    pub fn subsurface(&self) -> Result<Subsurface, &'static str> {
        if !(10.0..=900.0).contains(&self.density)
            || !(1e-5..=1e-2).contains(&self.grain_radius)
            || !(0.0..=0.2).contains(&self.water)
        {
            return Err("snowpack values outside their documented range");
        }
        let ice = self.density / ICE;
        if ice + self.water > 1.0 {
            return Err("snowpack ice and water exceed the whole volume");
        }
        let scattering = 1.5 * ice / self.grain_radius * (1.0 - 0.86);
        let water = ClearMedium::WATER.absorption.to_array();
        let stacks: [[[Layer; 1]; 1]; 3] = from_fn(|channel| {
            let (wavelength, index) = Self::ICE_INDEX[channel];
            let of_ice = 4.0 * std::f64::consts::PI * index / wavelength;
            let of_water = f64::from(water[channel]);
            [[Layer {
                thickness: 1.0,
                absorption: 1.6 * (ice * of_ice + self.water * of_water),
                scattering,
            }]]
        });
        Subsurface::new([&stacks[0], &stacks[1], &stacks[2]])
    }
}

/// The glints of single crystals.
///
/// Flat facets lie in a grid of cells, each turned in a random direction that belongs to its
/// place. One that mirrors the sun to the viewer outshines its surroundings. [Self::glint]
/// has a mean of 1, so glints only move the light of the highlight and add none.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Sparkle {
    /// Size of a cell in m, positive.
    pub crystal: f32,
    /// Largest angle in radians between a facet and the mirror direction at which it still
    /// lights up, from 1e-3 to 1. Smaller angles make glints rarer and brighter.
    pub spread: f32,
}

impl Default for Sparkle {
    /// Crystals of 1 mm that light up within 4°.
    fn default() -> Self {
        Self {
            crystal: 1e-3,
            spread: 0.07,
        }
    }
}

impl Sparkle {
    /// Brightness of the highlight at `position` over its mean, for the unit vector `half`
    /// between the directions to the sun and to the viewer.
    ///
    /// `footprint` is the width in m that a pixel covers there. Where it is larger than a
    /// crystal, one cell stands for all crystals in it: glints get more frequent and dimmer by
    /// the same factor and end at the mean, instead of flickering. Values of `crystal` and
    /// `spread` outside their ranges count as the nearest valid ones.
    pub fn glint(&self, position: Vec3, half: Vec3, footprint: f32) -> f32 {
        // The dot product with a random direction is evenly spread, so this is the share of
        // facets, of either side, that light up.
        let share = 1.0 - cos(min(max(self.spread, 1e-3), 1.0));
        let crystal = max(self.crystal, 1e-6);
        let ratio = min(max(footprint / crystal, 0.0), 1e9);
        let (mut size, mut level) = (1.0, 0);
        while size < ratio {
            size *= 2.0;
            level += 1;
        }
        let at = |size: f32, level: u32| {
            let share = share * size * size;
            if share >= 1.0 {
                return 1.0;
            }
            let facet = facet(position / (crystal * size), level);
            let c = facet.dot(half).abs();
            // The ramp has a mean of share / 2 over all facets.
            max(c - (1.0 - share), 0.0) / share * (2.0 / share)
        };
        let coarse = at(size, level);
        if level == 0 {
            return coarse;
        }
        let fine = 0.5 * size;
        lerp(at(fine, level - 1), coarse, ratio / fine - 1.0)
    }
}

/// The direction of the facet in the cell that holds a point.
fn facet(p: Vec3, level: u32) -> Vec3 {
    // An orthogonal matrix turns the grid, so level ground does not show its rows.
    let turned = Vec3::new(
        p.dot(Vec3::new(2.0, -1.0, 2.0)),
        p.dot(Vec3::new(2.0, 2.0, -1.0)),
        p.dot(Vec3::new(-1.0, 2.0, 2.0)),
    ) / 3.0;
    let cell = turned.floor().to_array().map(|x| x as i32 as u32);
    let key = cell
        .iter()
        .fold(fold(0x4943_4521, level), |k, &x| fold(k, x));
    direction(random(key, 0), random(key, 1))
}

/// Geometry and light at a shaded point of snow.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct SnowPoint {
    /// Place in m that the glints belong to. For snow that moves, use the place on the body.
    pub position: Vec3,
    pub normal: Vec3,
    /// Mean curvature in 1/m, such as [FlakeHit::curvature]. 0 is flat.
    pub curvature: f32,
    /// Thickness of the snow below the point in m, for light that shines through.
    /// `f32::INFINITY` disables it.
    pub thickness: f32,
    /// Sun visibility from other bodies only, as in [TranslucentPoint::shadow].
    pub shadow: f32,
    /// Ambient occlusion.
    pub ao: f32,
    /// Width in m that a pixel covers at the point.
    pub footprint: f32,
}

/// Snow for the Beauty pass: soft light from below the surface and the glints on it.
///
/// ```
/// use symplect3d::glam::Vec3;
/// use symplect3d::snow::{SnowPoint, SnowSurface, Snowpack, Sparkle};
///
/// let snow = SnowSurface::new(&Snowpack::WET, Sparkle::default())?;
/// # let rig = symplect3d::material::LightingRig {
/// #     sun_dir: Vec3::new(0.3, 0.5, 0.2).normalize(),
/// #     sun_color: Vec3::splat(3.0),
/// #     sky_zenith: Vec3::splat(0.4),
/// #     sky_horizon: Vec3::splat(0.6),
/// #     ground_bounce: Vec3::splat(0.2),
/// #     fog_density: 0.0,
/// # };
/// let point = SnowPoint {
///     position: Vec3::ZERO,
///     normal: Vec3::Y,
///     curvature: 0.0,
///     thickness: f32::INFINITY,
///     shadow: 1.0,
///     ao: 1.0,
///     footprint: 1e-3,
/// };
/// let color = snow.shade(&rig, Vec3::new(0.0, 0.6, 0.8), &point);
/// assert!(color.min_element() > 0.5);
/// # Ok::<(), &'static str>(())
/// ```
#[derive(Debug, Clone)]
pub struct SnowSurface {
    body: Subsurface,
    /// How the crystals glint.
    pub sparkle: Sparkle,
}

impl SnowSurface {
    /// Reflectance of ice at normal incidence, for a refractive index of 1.31.
    const SPECULAR: f32 = 0.018;

    /// Solves the light in the snow once, see [Snowpack::subsurface].
    pub fn new(pack: &Snowpack, sparkle: Sparkle) -> Result<Self, &'static str> {
        Ok(Self {
            body: pack.subsurface()?,
            sparkle,
        })
    }

    /// The light inside the snow without glints.
    pub fn body(&self) -> &Subsurface {
        &self.body
    }

    /// Radiance towards the viewer. Facets that point in every direction equally are the GGX
    /// distribution of roughness 1, whose highlight [Sparkle::glint] redistributes.
    pub fn shade(&self, rig: &LightingRig, view_dir: Vec3, point: &SnowPoint) -> Vec3 {
        let smooth = self.body.shade(
            rig,
            view_dir,
            &TranslucentPoint {
                normal: point.normal,
                curvature: point.curvature,
                thickness: point.thickness,
                roughness: 1.0,
                specular: Self::SPECULAR,
                shadow: point.shadow,
                ao: point.ao,
            },
        );
        let n = point.normal.normalize_or(Vec3::Y);
        let l = rig.sun_dir.normalize_or_zero();
        let v = view_dir.normalize_or_zero();
        let half = (l + v).normalize_or_zero();
        let ndl = n.dot(l);
        if ndl <= 0.0 || n.dot(half) <= 0.0 {
            return smooth;
        }
        let ndv = max(n.dot(v), 1e-4);
        let fresnel = Self::SPECULAR + (1.0 - Self::SPECULAR) * pow5(1.0 - max(v.dot(half), 0.0));
        let highlight =
            fresnel * std::f32::consts::FRAC_1_PI * 0.5 / (ndl + ndv) * ndl * point.shadow;
        let glint = self.sparkle.glint(point.position, half, point.footprint);
        // `smooth` holds the mean highlight, so the sum stays positive but for rounding.
        (smooth + rig.sun_color * (highlight * (glint - 1.0))).max(Vec3::ZERO)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_number_of_flakes_never_wraps() {
        assert_eq!(flakes_after(1, 2), Some(3));
        assert_eq!(flakes_after(MAX_FLAKES - 1, 1), Some(MAX_FLAKES));
        assert_eq!(flakes_after(MAX_FLAKES, 1), None);
        assert_eq!(flakes_after(1, u32::MAX), None);
        // A usize of 32 bits wraps here for the sizes that callers can give.
        assert_eq!(flakes_after(usize::MAX, 2), None);
    }
}
