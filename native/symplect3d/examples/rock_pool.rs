// SPDX-License-Identifier: MIT
//! A wave breaks into a carved rock pool, as matching Beauty and Clay images.
//!
//! The water strikes the rim, throws up spray and leaves foam, bubbles and wet rock behind
//! while it drains. One [Whitewater] run drives all of it. Rock, water with the relief of its
//! foam, and drops of spray are shared primary hits, so Clay shows the shape of the
//! whitewater that Beauty shades. The white of the foam, bubbles and wetness change Beauty only.
//!
//! The water follows a prescribed timeline: a `Sea` for the ripples and a formula for the
//! wave. It is not a fluid solver, and the whitewater does not push back.
//!
//! ```bash
//! cargo run --release --example rock_pool -- [--width N] [--height N] [--samples N] \
//!     [--start FRAME] [--frames N] [--fps N] [--diagnostics] [--out DIR]
//! ```
//!
//! Writes `beauty_NNNN.png`, `clay_NNNN.png` and `qa_NNNN.json` per frame to `out/rock_pool`.
//! `--diagnostics` adds two views that are not part of the pair or its QA:
//! `particles_NNNN.png` shows bubbles in blue, foam in yellow and spray in red, and
//! `wetness_NNNN.png` the wetness of the rock, from orange for dry to blue for wet.
//!
//! The files of a frame get their names when all of them are complete. They replace older
//! files, but before anything is rendered the example refuses to replace a symbolic link or a
//! file that it cannot write and, on Unix, a hard link or a file of another owner or group.
//!
//! Design inspiration (INT): Yong Su (jeantimex), "Intertidal: real-time water simulation
//! with WebGPU", 2026, MIT,
//! <https://github.com/jeantimex/Intertidal/blob/1f149474b9d802c7f72f9b7e1da2d8980dde6c02/README.md>.
//! The idea of bubbles, foam and spray that turn into each other at a rocky shore comes from
//! there. This file is original and holds no code, constants or assets of that work. See
//! `THIRD_PARTY_NOTICES.md`.
use std::error::Error;
use std::fs::{self, File, Metadata, OpenOptions, Permissions};
use std::io::{self, BufWriter, ErrorKind, Write};
use std::ops::Range;
#[cfg(unix)]
use std::os::unix::fs::{MetadataExt, OpenOptionsExt, PermissionsExt};
use std::path::{Path, PathBuf};
use std::process::ExitCode;
use std::time::Instant;

use symplect3d::backend::{ComputeBackend, CpuRayonBackend};
use symplect3d::camera::Camera;
use symplect3d::caustics::{caustics, FloorGrid};
use symplect3d::color::ToneMapper;
use symplect3d::foam::FilmReflectance;
use symplect3d::glam::{Vec2, Vec3, Vec3Swizzles};
use symplect3d::heightmap::HeightMap;
use symplect3d::material::{LightingRig, Material};
use symplect3d::math::portable::{exp, powf};
use symplect3d::math::{
    fbm2, fbm3, hash3, lerp, smoothstep, value_noise2, value_noise3, Aabb, Ray,
};
use symplect3d::post::{BloomConfig, ExposureSettings};
use symplect3d::qa::QaReport;
use symplect3d::refraction::ClearMedium;
use symplect3d::render::{
    try_render_with, DualRenderOutput, ImageBuffer, RenderConfig, RenderOptions, Scene, SceneFrame,
};
use symplect3d::sdf::{op_smooth_union, sd_box, sd_sphere, soft_shadow, sphere_trace};
use symplect3d::sdf::{Hit, SdfSample};
use symplect3d::sea::{Sea, SeaFrame, SeaTile, WaveBand};
use symplect3d::shore::{
    Kind, Lifetimes, ShoreFrame, ShoreRegion, WaterSample, Whitewater, WhitewaterConfig,
};

pub const ROCK: u16 = 1;
pub const COBBLE: u16 = 2;
pub const WATER: u16 = 3;
pub const SPRAY: u16 = 4;

const MEDIUM: ClearMedium = ClearMedium::WATER;
/// Whitewater steps per second. The frame rate must divide it.
const TICKS: u32 = 60;
/// Seconds between two waves.
const PERIOD: f32 = 4.5;
/// Seconds that foam lasts.
const FOAM_LIFE: f32 = 3.4;
/// Where the wave enters the pool, in x and z.
const GAP: Vec2 = Vec2::new(0.52, -0.95);
/// Corner and size in x and z of the water that carries whitewater.
const NEAR: (Vec2, Vec2) = (Vec2::new(-2.4, -2.4), Vec2::new(4.8, 4.3));
/// The sea around it, up to the haze.
const FAR: (Vec2, Vec2) = (Vec2::new(-11.0, -16.0), Vec2::new(22.0, 18.4));
/// Corner and size of the terrain.
const LAND: (Vec2, Vec2) = (Vec2::new(-4.0, -2.7), Vec2::new(8.0, 5.1));
/// The part of the pool that receives a net of light.
const LIT: (Vec2, Vec2) = (Vec2::new(-1.5, -1.3), Vec2::new(3.2, 2.7));

/// Height in m where the net of light is computed, about that of the floor of the pool.
const BED_LEVEL: f32 = -0.36;

/// Resolutions. Coarse ones suit tests. [RockPool::new] checks them.
#[derive(Debug, Clone, Copy)]
pub struct Detail {
    /// Cell in m of the water that carries whitewater.
    pub water: f32,
    /// Cell in m of the terrain.
    pub land: f32,
    /// Cell in m of the light on the floor of the pool.
    pub light: f32,
    /// Samples along an edge of each tile of the sea, a power of two.
    pub sea: usize,
    /// Cell in m of the whitewater.
    pub shore: f32,
    /// Tracers per m² of struck rock and second.
    pub emission: f32,
    /// Whitewater steps before frame 0. After 210 of them, the wave before has left its foam
    /// and wet rock.
    pub warm_up: u32,
}

impl Detail {
    pub const FINE: Self = Self {
        water: 0.007,
        land: 0.02,
        light: 0.008,
        sea: 128,
        shore: 0.06,
        emission: 3.0e6,
        warm_up: 210,
    };
    pub const COARSE: Self = Self {
        water: 0.05,
        land: 0.08,
        light: 0.05,
        sea: 32,
        shore: 0.20,
        emission: 8.0e3,
        warm_up: 36,
    };

    /// Refuses cells that ask for too much memory or leave a map without two cells per axis.
    /// `Sea` and `Whitewater` check the other fields.
    fn validate(&self) -> Result<(), String> {
        for (name, cell, least) in [
            ("water", self.water, 0.002),
            ("land", self.land, 0.002),
            ("light", self.light, 0.002),
            ("shore", self.shore, 0.02),
        ] {
            // False for NaN.
            if !(least..=0.5).contains(&cell) {
                return Err(format!("{name} cells must measure from {least} to 0.5 m"));
            }
        }
        Ok(())
    }
}

/// Samples of a map with cells of `cell` that covers a rectangle.
fn map_of(
    (corner, size): (Vec2, Vec2),
    cell: f32,
    height: impl Fn(Vec2) -> f32 + Sync,
) -> Result<HeightMap, &'static str> {
    let count = |length: f32| (length / cell).ceil() as usize + 1;
    HeightMap::from_fn(corner, cell, count(size.x), count(size.y), height)
}

fn flat(p: Vec3) -> Vec2 {
    Vec2::new(p.x, p.z)
}

/// Random number from 0 to 1 for a cell with whole coordinates, one per `salt`.
fn random(cell: Vec3, salt: i32) -> f32 {
    hash3(cell.x as i32, cell.y as i32 + 4096 * salt, cell.z as i32)
}

fn noise(p: Vec3) -> f32 {
    value_noise3(p) - 0.5
}

// ---------------------------------------------------------------------------------------
// Rock

/// A slab with round edges, turned about the vertical and then leaning along its length.
struct Slab {
    centre: Vec3,
    half: Vec3,
    round: f32,
    /// Direction of the length in x and z, unit.
    along: Vec2,
    /// Rise over run of the lean.
    lean: f32,
}

impl Slab {
    fn distance(&self, p: Vec3) -> f32 {
        let d = p - self.centre;
        let x = d.x * self.along.x + d.z * self.along.y;
        let z = d.z * self.along.x - d.x * self.along.y;
        let q = Vec3::new(x, d.y - self.lean * x, z);
        (sd_box(q, self.half - self.round) - self.round) * (1.0 - 0.4 * self.lean.abs())
    }
}

const SLABS: [Slab; 5] = [
    // The stack to the left of the gap takes the wave on its face.
    Slab {
        centre: Vec3::new(-0.62, 0.06, -1.18),
        half: Vec3::new(0.52, 0.30, 0.33),
        round: 0.11,
        along: Vec2::new(0.96, 0.28),
        lean: 0.14,
    },
    Slab {
        centre: Vec3::new(-0.88, 0.40, -1.10),
        half: Vec3::new(0.34, 0.15, 0.24),
        round: 0.09,
        along: Vec2::new(0.8, -0.6),
        lean: 0.2,
    },
    // To the right of it.
    Slab {
        centre: Vec3::new(1.42, 0.10, -1.02),
        half: Vec3::new(0.40, 0.27, 0.36),
        round: 0.12,
        along: Vec2::new(0.936, -0.352),
        lean: -0.1,
    },
    // A block in the pool that the wave runs into.
    Slab {
        centre: Vec3::new(0.30, -0.17, 0.02),
        half: Vec3::new(0.24, 0.25, 0.17),
        round: 0.10,
        along: Vec2::new(0.8, 0.6),
        lean: 0.16,
    },
    Slab {
        centre: Vec3::new(-0.52, -0.36, 0.42),
        half: Vec3::new(0.20, 0.13, 0.15),
        round: 0.09,
        along: Vec2::new(0.6, -0.8),
        lean: -0.1,
    },
];

/// 1 on the floor of the pool and 0 on its rim.
fn basin(p: Vec2) -> f32 {
    let q = Vec2::new((p.x - 0.05) / 1.22, (p.y - 0.22) / 0.92);
    let ragged = 0.34 * (value_noise2(p * 2.3 + 5.0) - 0.5) + 0.2 * (value_noise2(p * 5.1) - 0.5);
    smoothstep(1.12, 0.74, q.length() + ragged)
}

/// Height of the ground before the layers are carved.
fn ground(p: Vec2) -> f32 {
    let rough = fbm2(p * 1.1 + 3.0, 3) - 0.5;
    // The rim rises to the left and falls to the right.
    let rim = 0.23 - 0.05 * p.x + 0.34 * rough;
    let cliff = smoothstep(-1.05, -1.9, p.y + 0.5 * rough);
    let mut h = lerp(rim, -1.1, cliff);
    // The gap, a worn channel.
    let (a, b) = (Vec2::new(0.58, -0.35), Vec2::new(0.42, -2.0));
    let t = ((p - a).dot(b - a) / (b - a).length_squared()).clamp(0.0, 1.0);
    let across = (p - a - (b - a) * t).length() + 0.12 * (value_noise2(p * 4.0) - 0.5);
    h = lerp(h, h.min(-0.10), smoothstep(0.46, 0.20, across));
    let floor = -0.40 + 0.10 * (fbm2(p * 2.1 + 9.0, 2) - 0.5);
    lerp(h, h.min(floor), basin(p))
}

/// Normal of the layers in the rock, which tilt to the left and toward the sea.
const BED: Vec3 = Vec3::new(0.232, 0.956, 0.18);

/// Which layer a point lies in and where between its lower and upper face, from 0 to 1.
fn layer(p: Vec3) -> (f32, f32) {
    let s = (p.dot(BED) + 0.16 * noise(p * 1.6) + 0.022 * noise(p * 6.0)) * 9.5;
    (s.floor(), s - s.floor())
}

struct Rocks {
    land: HeightMap,
    /// What turns a height above the land into a distance that no steep place nearby cuts
    /// short: the least vertical part of its normals around a point.
    steep: HeightMap,
}

impl Rocks {
    fn new(cell: f32) -> Result<Self, &'static str> {
        let land = map_of(LAND, cell, ground)?;
        let steep = map_of(LAND, 0.06, |p| {
            let mut least = 1.0_f32;
            for j in -2..=2 {
                for i in -2..=2 {
                    let normal = land.normal(p + Vec2::new(i as f32, j as f32) * 0.06);
                    least = least.min(normal.y);
                }
            }
            least
        })?;
        Ok(Self { land, steep })
    }

    /// Distance to the rock before the layers and pits are carved.
    fn mass(&self, p: Vec3) -> (f32, f32) {
        let land = self.land.height(flat(p));
        let mut d = (p.y - land) * self.steep.height(flat(p));
        for slab in &SLABS {
            // The bound skips slabs that cannot blend in here.
            if (p - slab.centre).length() - slab.half.length() < d + 0.1 {
                d = op_smooth_union(d, slab.distance(p), 0.06);
            }
        }
        (d, land)
    }

    fn sample(&self, p: Vec3) -> SdfSample {
        /// Farther away the carving does not matter.
        const SHELL: f32 = 0.10;
        let (mass, land) = self.mass(p);
        if mass > SHELL {
            // Steep places farther away can be nearer than the height suggests.
            return SdfSample::new(0.6 * SHELL + 0.45 * (mass - SHELL), ROCK);
        }
        // Soft layers are worn back, with a sharp lip above and a slow run out below.
        let (bed, f) = layer(p);
        let soft = 0.35 + 0.65 * random(Vec3::splat(bed), 0);
        let groove = smoothstep(0.30, 0.72, f) * smoothstep(1.0, 0.80, f);
        let mut d = mass + 0.034 * soft * groove;
        // Pits where stones have ground the rock.
        d += 0.030 * smoothstep(0.60, 0.78, fbm3(p * 5.3 + 2.0, 2));
        if d < 0.03 {
            d += 0.010 * (fbm3(p * 19.0, 2) - 0.5) + 0.004 * noise(p * 71.0);
            // Weathered pores.
            d += 0.0035 * smoothstep(0.58, 0.82, fbm3(p * 41.0 + 1.0, 2));
            d -= barnacle(p);
        }
        let rock = SdfSample::new(d * 0.6, ROCK);
        if land > -0.2 || p.y > land + 0.09 {
            return rock;
        }
        rock.union(SdfSample::new(cobbles(p, land).0, COBBLE))
    }

    fn trace(&self, ray: &Ray) -> Option<Hit> {
        let bounds = Aabb::new(Vec3::new(-4.0, -1.25, -2.7), Vec3::new(4.0, 0.75, 2.4));
        let (near, far) = bounds.intersect(ray, 0.0, 40.0)?;
        sphere_trace(ray, near, far, 260, 3e-4, |p| self.sample(p))
    }

    fn shadow(&self, from: Vec3, dir: Vec3, far: f32) -> f32 {
        soft_shadow(from, dir, 0.006, far, 18.0, 72, |p| self.sample(p))
    }

    /// Share of the sky that a point sees, from three distances along its normal.
    fn open(&self, p: Vec3, normal: Vec3) -> f32 {
        let mut dark = 0.0;
        for (reach, weight) in [(0.025, 0.34), (0.08, 0.36), (0.20, 0.30)] {
            let free = self.sample(p + normal * reach).dist / (reach * 0.62);
            dark += weight * (1.0 - free.clamp(0.0, 1.0));
        }
        1.0 - 0.88 * dark
    }
}

/// How dense the barnacles grow, highest a little above the water.
fn barnacle_bed(p: Vec3) -> f32 {
    smoothstep(-0.06, 0.03, p.y)
        * smoothstep(0.26, 0.12, p.y)
        * smoothstep(0.54, 0.62, value_noise3(p * 3.1 + 11.0))
}

/// Height in m of the barnacles over the rock at a point near its surface.
fn barnacle(p: Vec3) -> f32 {
    let bed = barnacle_bed(p);
    if bed <= 0.0 {
        return 0.0;
    }
    // Two sizes on grids that are bent, so that no rows show.
    let bent = p + 0.03
        * Vec3::new(
            noise(p * 23.0),
            noise(p * 23.0 + 5.0),
            noise(p * 23.0 + 9.0),
        );
    let of_size = |q: Vec3, size: f32| {
        let cell = (q / size).floor();
        if random(cell, 5) > 0.92 * bed {
            return 0.0;
        }
        let jitter = Vec3::from([6, 7, 8].map(|salt| random(cell, salt)));
        let centre = (cell + 0.32 + 0.36 * jitter) * size;
        let width = (0.23 + 0.09 * random(cell, 9)) * size;
        // A cone with a small crater.
        let cone = (1.0 - (q - centre).length() / width).max(0.0);
        size * 0.22 * (cone - 1.6 * (cone - 0.62).max(0.0))
    };
    of_size(bent, 0.034).max(of_size(bent.zxy() + 0.4, 0.019))
}

/// Size of the cells that hold one cobble each.
const COBBLES: f32 = 0.082;

/// Distance to the nearest of the stones on the floor of the pool, and its cell.
fn cobbles(p: Vec3, land: f32) -> (f32, Vec3) {
    let home = (flat(p) / COBBLES).floor();
    let (mut nearest, mut owner) = (f32::MAX, Vec3::ZERO);
    for j in -1..=1 {
        for i in -1..=1 {
            let cell = home + Vec2::new(i as f32, j as f32);
            let cell = Vec3::new(cell.x, 0.0, cell.y);
            let [a, b, c] = [1, 2, 3].map(|salt| random(cell, salt));
            let centre = (flat(cell) + 0.2 + 0.6 * Vec2::new(a, b)) * COBBLES;
            let r = 0.013 + 0.036 * c * c;
            let q = p - Vec3::new(centre.x, land + 0.25 * r, centre.y);
            // Turned and flattened, by factors that keep the distance a lower bound.
            let turn = Vec2::new(a - 0.5, b - 0.5).normalize_or(Vec2::X);
            let q = Vec3::new(
                q.x * turn.x + q.z * turn.y,
                q.y * (1.3 + 0.5 * b),
                (q.z * turn.x - q.x * turn.y) * (1.0 + 0.5 * a),
            );
            let d = sd_sphere(q, r) * 0.55;
            if d < nearest {
                (nearest, owner) = (d, cell);
            }
        }
    }
    (nearest, owner)
}

// ---------------------------------------------------------------------------------------
// Water

/// Height and flow in x and z of the wave alone.
fn wave(p: Vec2, time: f32) -> (f32, Vec2) {
    let from_gap = p - GAP;
    let r = from_gap.length();
    // The sea comes straight in. Past the rim the wave spreads from the gap.
    let inside = smoothstep(-1.45, -0.80, p.y);
    let ragged = 0.16 * (value_noise2(p * 1.7 + 4.0) - 0.5) + 0.05 * (value_noise2(p * 6.3) - 0.5);
    let arrival = lerp((p.y - GAP.y) / 2.0, r / 1.25, inside) + ragged;
    let since = time - arrival + 0.5;
    let phase = since - PERIOD * (since / PERIOD).floor() - 0.5;

    let size = lerp(0.33, 0.17 * exp(-r / 1.6), inside);
    let fade = lerp(0.62, 1.1, inside);
    let crest = smoothstep(-0.14, 0.16, phase)
        * exp(-(phase - 0.12).max(0.0) / fade)
        * smoothstep(3.9, 2.8, phase);
    let ebb = smoothstep(0.6, 1.3, phase) * smoothstep(3.2, 1.7, phase);
    // Broken water behind the front.
    let q = Vec2::new(p.x * 5.5, p.y * 5.5 - 7.0 * time);
    let broken = 0.30 * (value_noise2(q) - 0.5) + 0.14 * (value_noise2(q * 2.3 + 8.0) - 0.5);

    let toward = Vec2::Y.lerp(from_gap / r.max(0.05), inside);
    let speed = lerp(2.7, 1.7 * exp(-r / 1.8), inside);
    (
        size * (crest * (1.0 + broken) - 0.30 * ebb),
        toward * (speed * (crest - 0.42 * ebb)),
    )
}

/// The water at one moment.
struct Water {
    time: f32,
    sea: SeaFrame,
}

impl Water {
    fn height(&self, p: Vec2) -> f32 {
        // The rim shelters the pool.
        let calm = smoothstep(-1.6, -0.6, p.y);
        self.sea.height(p) * lerp(1.0, 0.42, calm) + wave(p, self.time).0
    }

    /// The surface as the whitewater sees it, with the current of the wave.
    fn sample(&self, before: &Self, p: Vec2, dt: f32) -> WaterSample {
        const STEP: f32 = 0.02;
        let now = self.height(p);
        let slope = Vec2::new(
            self.height(p + Vec2::new(STEP, 0.0)) - self.height(p - Vec2::new(STEP, 0.0)),
            self.height(p + Vec2::new(0.0, STEP)) - self.height(p - Vec2::new(0.0, STEP)),
        ) / (2.0 * STEP);
        let mut sample = WaterSample::from_motion(before.height(p), now, slope, dt);
        let flow = wave(p, self.time).1;
        // Eddies of three sizes draw the foam into threads and spread it.
        let eddies = |q: Vec2| {
            let at = |q: Vec2| value_noise2(q + 0.35 * self.time);
            Vec2::new(
                at(q + Vec2::new(0.0, 0.3)) - at(q - Vec2::new(0.0, 0.3)),
                at(q - Vec2::new(0.3, 0.0)) - at(q + Vec2::new(0.3, 0.0)),
            )
        };
        let eddy = eddies(p * 2.6) + 0.6 * eddies(p * 7.1 + 3.0) + 0.5 * eddies(p * 19.0 + 6.0);
        let flow = flow + eddy * (0.34 + 1.1 * flow.length());
        sample.velocity += Vec3::new(flow.x, slope.dot(flow), flow.y);
        sample
    }
}

fn swell(texels: usize) -> io::Result<Sea> {
    let band = |wavelength: f32, rms: f32, direction: Vec2| WaveBand {
        wavelength,
        rms,
        width: 0.35,
        direction,
        spread: 3.0,
    };
    let toward = Vec2::new(0.25, 1.0);
    let tiles = [6.1, 1.3].map(|edge| SeaTile { texels, edge });
    let bands = [
        band(2.1, 0.012, toward),
        band(0.75, 0.0055, Vec2::new(-0.4, 1.0)),
        band(0.27, 0.0021, toward),
        band(0.12, 0.0004, Vec2::new(0.7, 0.7)),
    ];
    Sea::new(&tiles, &bands, 1.0, 11)
}

// ---------------------------------------------------------------------------------------
// The scene

/// The pool and its whitewater, which advances from frame to frame.
pub struct RockPool {
    detail: Detail,
    fps: u32,
    lighting: LightingRig,
    rocks: Rocks,
    swell: Sea,
    film: FilmReflectance,
    shore: Whitewater,
    water: Water,
    ticks: u32,
}

impl RockPool {
    /// The pool before frame 0. The frame rate must divide 60.
    pub fn new(detail: Detail, fps: u32) -> Result<Self, Box<dyn Error>> {
        detail.validate()?;
        if fps == 0 || TICKS % fps != 0 {
            return Err("the frame rate must divide 60".into());
        }
        let rocks = Rocks::new(detail.land)?;
        let swell = swell(detail.sea)?;
        let cells = [NEAR.1.x, 1.8, NEAR.1.y].map(|l| (l / detail.shore).ceil() as u32);
        let config = WhitewaterConfig {
            seed: 7,
            dt: 1.0 / TICKS as f32,
            max_particles: 1 << 18,
            region: ShoreRegion {
                origin: Vec3::new(NEAR.0.x, -0.8, NEAR.0.y),
                cell: detail.shore,
                cells,
            },
            wind: Vec3::new(0.4, 0.0, 0.9),
            impact_band: 0.09,
            impact_threshold: 0.55,
            impact_full: 2.4,
            emission_rate: detail.emission,
            throw: 1.5,
            spray_drag: 3.6,
            lifetimes: Lifetimes {
                bubble: 1.6,
                foam: FOAM_LIFE,
                spray: 1.1,
            },
            radius: [0.6e-3, 3.4e-3],
            dry_time: 9.0,
            ..WhitewaterConfig::default()
        };
        let shore = Whitewater::new(config, |p| rocks.sample(p))?;
        Ok(Self {
            detail,
            fps,
            lighting: LightingRig {
                sun_dir: Vec3::new(-0.60, 0.80, -0.16).normalize(),
                sun_color: Vec3::new(4.3, 3.75, 2.95),
                sky_zenith: Vec3::new(0.17, 0.33, 0.62),
                sky_horizon: Vec3::new(0.66, 0.74, 0.82),
                ground_bounce: Vec3::new(0.20, 0.17, 0.13),
                fog_density: 0.035,
            },
            water: Water {
                time: Self::time(0, detail.warm_up),
                sea: swell.at_time(Self::time(0, detail.warm_up))?,
            },
            rocks,
            swell,
            film: FilmReflectance::new(1.34)?,
            shore,
            ticks: 0,
        })
    }

    /// Seconds from frame 0 to a step.
    fn time(ticks: u32, warm_up: u32) -> f32 {
        ((f64::from(ticks) - f64::from(warm_up)) / f64::from(TICKS)) as f32
    }

    /// Runs the whitewater up to a frame, which must not lie before the current one, and
    /// prepares what both passes share at that moment.
    pub fn moment(&mut self, frame: u32) -> Result<Moment<'_>, Box<dyn Error>> {
        let goal = frame
            .checked_mul(TICKS / self.fps)
            .and_then(|ticks| ticks.checked_add(self.detail.warm_up))
            .filter(|&goal| goal >= self.ticks)
            .ok_or("frames must ascend")?;
        while self.ticks < goal {
            let time = Self::time(self.ticks + 1, self.detail.warm_up);
            let now = Water {
                time,
                sea: self.swell.at_time(time)?,
            };
            let (before, rocks) = (&self.water, &self.rocks);
            let dt = 1.0 / TICKS as f32;
            self.shore
                .step(|p| now.sample(before, p, dt), |p| rocks.sample(p))?;
            self.water = now;
            self.ticks += 1;
        }
        Moment::new(self, frame)
    }
}

/// The pool at one frame.
pub struct Moment<'a> {
    pool: &'a RockPool,
    frame: u32,
    /// The whitewater of this frame.
    pub shore: ShoreFrame,
    lace: Lace,
    /// The water without foam.
    level: HeightMap,
    /// The water with the relief of its foam.
    near: HeightMap,
    far: HeightMap,
    clouds: BubbleClouds,
    grid: FloorGrid,
    /// Sunlight on the floor relative to that below flat water.
    light: Vec<f32>,
    /// Direction toward the sun below flat water.
    sun_below: Vec3,
}

/// Density of the bubbles below the surface, on the cells of the whitewater.
struct BubbleClouds {
    region: ShoreRegion,
    /// Cross section of the bubbles per volume in 1/m.
    density: Vec<f32>,
}

impl BubbleClouds {
    /// A tracer stands for a burst of this many bubbles of its size.
    const BURST: f32 = 6.0;

    fn new(region: ShoreRegion, shore: &ShoreFrame) -> Self {
        let [nx, ny, nz] = region.cells.map(|n| n as usize);
        let mut density = vec![0.0; nx * ny * nz];
        let scale = Self::BURST * std::f32::consts::PI / (region.cell * region.cell * region.cell);
        for bubble in shore.particles(Kind::Bubble) {
            // Shared between the eight nearest cell centres.
            let ([x, y, z], f) = Self::locate(&region, bubble.position);
            for corner in 0..8 {
                let [i, j, k] = [corner & 1, (corner >> 1) & 1, corner >> 2];
                let weight = share(i, f.x) * share(j, f.y) * share(k, f.z);
                density[((z + k) * ny + y + j) * nx + x + i] +=
                    weight * scale * bubble.radius * bubble.radius;
            }
        }
        // Spreads each cell to its neighbors, so that no cell shows as a box.
        for (stride, count) in [(1, nx), (nx, ny), (nx * ny, nz)] {
            density = (0..density.len())
                .map(|i| {
                    let at = i / stride % count;
                    let below = if at > 0 { density[i - stride] } else { 0.0 };
                    let above = if at + 1 < count {
                        density[i + stride]
                    } else {
                        0.0
                    };
                    0.25 * below + 0.5 * density[i] + 0.25 * above
                })
                .collect();
        }
        Self { region, density }
    }

    /// The lowest of the eight cells around a point and the way to the highest. Needs two
    /// cells per axis, which [Detail::validate] ensures.
    fn locate(region: &ShoreRegion, p: Vec3) -> ([usize; 3], Vec3) {
        let q = (p - region.origin) / region.cell - 0.5;
        let mut cell = [0; 3];
        let mut f = Vec3::ZERO;
        for axis in 0..3 {
            let last = region.cells[axis] as f32 - 1.0;
            let at = q[axis].clamp(0.0, last);
            cell[axis] = (at as usize).min(region.cells[axis] as usize - 2);
            f[axis] = at - cell[axis] as f32;
        }
        (cell, f)
    }

    fn at(&self, p: Vec3) -> f32 {
        let [nx, ny, _] = self.region.cells.map(|n| n as usize);
        let ([x, y, z], f) = Self::locate(&self.region, p);
        let mut sum = 0.0;
        for corner in 0..8 {
            let [i, j, k] = [corner & 1, (corner >> 1) & 1, corner >> 2];
            let weight = share(i, f.x) * share(j, f.y) * share(k, f.z);
            sum += weight * self.density[((z + k) * ny + y + j) * nx + x + i];
        }
        sum
    }

    /// Optical depth along a ray up to `length`.
    fn along(&self, ray: &Ray, length: f32) -> f32 {
        const STEPS: u32 = 14;
        let bounds = Aabb::new(self.region.origin, self.region.end());
        let Some((near, far)) = bounds.intersect(ray, 0.0, length) else {
            return 0.0;
        };
        let step = (far - near) / STEPS as f32;
        let mut sum = 0.0;
        for i in 0..STEPS {
            let p = ray.at(near + (i as f32 + 0.5) * step);
            // Bubbles rise in billows that the cells are too coarse for.
            sum += self.at(p) * (0.3 + 1.4 * value_noise3(p * 17.0));
        }
        sum * step
    }
}

/// The foam as a sheet with holes. Old bubbles burst and open holes, which leaves threads.
///
/// [Lace::cover] serves twice. It raises the water that both passes hit, and it whitens the
/// water in Beauty. `ShoreFrame::foam_cover` is a different, softer measure without holes. Only
/// Beauty uses it, for the shade of the foam on the floor.
struct Lace {
    /// Foam per area, about 1 where the tracers just cover the water.
    thick: Raster,
    /// Depth of the holes from 0 to 1.
    holes: Raster,
}

/// Values on a grid over the water near the pool.
struct Raster {
    cell: f32,
    size: [usize; 2],
    values: Vec<f32>,
}

impl Raster {
    fn new(cell: f32) -> Self {
        let size = [NEAR.1.x, NEAR.1.y].map(|length| (length / cell).ceil() as usize + 1);
        Self {
            cell,
            size,
            values: vec![0.0; size[0] * size[1]],
        }
    }

    /// Calls `change` with each value within `reach` of a point and its squared distance
    /// relative to `reach`.
    fn stamp(&mut self, p: Vec2, reach: f32, change: impl Fn(&mut f32, f32)) {
        let q = (p - NEAR.0) / self.cell;
        let r = reach / self.cell;
        let span = |at: f32, count: usize| {
            let first = (at - r).ceil().max(0.0) as usize;
            first..((at + r).floor().max(-1.0) + 1.0).min(count as f32) as usize
        };
        for z in span(q.y, self.size[1]) {
            for x in span(q.x, self.size[0]) {
                let d = (Vec2::new(x as f32, z as f32) - q).length_squared() / (r * r);
                if d < 1.0 {
                    change(&mut self.values[z * self.size[0] + x], d);
                }
            }
        }
    }

    /// Bilinear, 0 outside.
    fn at(&self, p: Vec2) -> f32 {
        let q = (p - NEAR.0) / self.cell;
        let last = Vec2::new((self.size[0] - 1) as f32, (self.size[1] - 1) as f32);
        if !(q.cmpge(Vec2::ZERO).all() && q.cmplt(last).all()) {
            return 0.0;
        }
        let (x, z) = (q.x as usize, q.y as usize);
        let f = q - Vec2::new(x as f32, z as f32);
        let value = |x: usize, z: usize| self.values[z * self.size[0] + x];
        lerp(
            lerp(value(x, z), value(x + 1, z), f.x),
            lerp(value(x, z + 1), value(x + 1, z + 1), f.x),
            f.y,
        )
    }
}

impl Lace {
    /// Height in m of the sheet over the water.
    const RELIEF: f32 = 0.007;

    fn new(cell: f32, shore: &ShoreFrame) -> Self {
        const REACH: f32 = 0.07;
        /// A tracer stands for this many rafts.
        const RAFTS: f32 = 5.0;
        let mut thick = Raster::new((3.0 * cell).min(0.05));
        let mut holes = Raster::new(cell);
        for foam in shore.particles(Kind::Foam) {
            let p = flat(foam.position);
            let left = (foam.remaining / FOAM_LIFE).clamp(0.0, 1.0);
            let pick = |salt| hash3(foam.id as i32, (foam.id >> 32) as i32, salt);
            // The kernel holds a third of the area of its disk.
            let raft = 4.0 * foam.radius;
            let weight = RAFTS * 3.0 * raft * raft / (REACH * REACH) * smoothstep(0.0, 0.5, left);
            thick.stamp(p, REACH, |sum, d| *sum += weight * (1.0 - d) * (1.0 - d));
            if pick(0) < 0.16 {
                // A hole grows as its bubbles burst and closes with the last of the foam.
                let grown = smoothstep(1.0, 0.35, left) * smoothstep(0.0, 0.1, left);
                let reach = (0.010 + 0.024 * pick(1)) * grown;
                if reach > 1e-3 {
                    holes.stamp(p, reach, |hole, d| {
                        *hole = hole.max(smoothstep(1.0, 0.45, d));
                    });
                }
            }
        }
        Self { thick, holes }
    }

    /// Share of the surface that foam hides. Times [Lace::RELIEF], it is also the height of the
    /// sheet in the geometry that both passes share.
    fn cover(&self, p: Vec2) -> f32 {
        let thick = self.thick.at(p);
        if thick <= 0.0 {
            return 0.0;
        }
        let grain = 0.6 * value_noise2(p * 61.0) + 0.4 * value_noise2(p * 170.0) - 0.5;
        let sheet = 1.0 - exp(-1.1 * thick);
        // Thick foam closes over its holes.
        let hole = self.holes.at(p) * lerp(1.0, 0.35, smoothstep(1.5, 5.0, thick));
        smoothstep(
            0.22,
            0.72,
            sheet * (1.0 + 0.5 * grain) - 0.85 * hole + 0.25 * grain,
        )
    }
}

/// Weight of the lower (0) or upper (1) of two neighbors.
fn share(upper: usize, f: f32) -> f32 {
    if upper == 1 {
        f
    } else {
        1.0 - f
    }
}

/// Colors and light that a point of the rock needs.
struct Surface {
    albedo: Vec3,
    roughness: f32,
}

impl<'a> Moment<'a> {
    fn new(pool: &'a RockPool, frame: u32) -> Result<Self, Box<dyn Error>> {
        let shore = pool.shore.frame()?;
        let detail = &pool.detail;
        let water = &pool.water;
        let level = map_of(NEAR, detail.water, |p| water.height(p))?;
        let lace = Lace::new(detail.water, &shore);
        // The shared geometry of the foam: its rafts and the sheet between them.
        let near = map_of(NEAR, detail.water, |p| {
            level.height(p) + shore.foam_bump(p) + Lace::RELIEF * lace.cover(p)
        })?;
        let far = map_of(FAR, detail.water * 7.0, |p| water.height(p))?;
        let count = |length: f32| (length / detail.light).ceil() as usize;
        let grid = FloorGrid {
            origin: LIT.0,
            cell: detail.light,
            nx: count(LIT.1.x),
            nz: count(LIT.1.y),
        };
        let light = caustics(
            grid,
            pool.lighting.sun_dir,
            MEDIUM.ior,
            |p| {
                let n = level.normal(p);
                let slope = Vec2::new(-n.x / n.y, -n.z / n.y);
                // Broken water scatters the light instead of throwing it far to the side.
                (level.height(p), slope.clamp_length_max(0.6))
            },
            |_| BED_LEVEL,
            &CpuRayonBackend::new(),
        )?;
        let sun_below = -MEDIUM
            .split(-pool.lighting.sun_dir, Vec3::Y)
            .refracted
            .ok_or("no sunlight enters the water")?;
        Ok(Self {
            pool,
            frame,
            clouds: BubbleClouds::new(pool.shore.config().region, &shore),
            shore,
            lace,
            level,
            near,
            far,
            grid,
            light,
            sun_below,
        })
    }

    /// The first water along a ray, without a gap where the two maps meet.
    fn water_hit(&self, ray: &Ray, limit: f32) -> Option<Hit> {
        let near = self.near.intersect(ray, 0.0, limit, WATER);
        let far = self.far.intersect(ray, 0.0, limit, WATER).filter(|hit| {
            // Inside the fine map this one only fills cracks at the edge.
            let q = flat(hit.position) - NEAR.0;
            let covered = q.cmpge(Vec2::ZERO).all() && q.cmple(NEAR.1).all();
            near.is_none_or(|n| !covered && hit.t < n.t)
        });
        far.or(near).or_else(|| {
            // Past the maps the sea is flat up to the horizon.
            let t = -ray.origin.y / ray.dir.y;
            // From below it, a ray that goes down left it behind.
            (ray.dir.y < 0.0 && t > 0.0 && t < limit).then(|| Hit {
                t,
                position: ray.at(t),
                normal: Vec3::Y,
                surface_id: WATER,
            })
        })
    }

    /// The first surface along a ray, for both passes.
    pub fn first_hit(&self, ray: &Ray) -> Option<Hit> {
        const REACH: f32 = 400.0;
        let solid = self.pool.rocks.trace(ray);
        let reach = |hit: &Option<Hit>| hit.map_or(REACH, |h| h.t);
        let mut first = self.water_hit(ray, reach(&solid)).or(solid);
        if let Some(drop) = self.shore.spray_hit(ray, reach(&first), SPRAY) {
            first = Some(drop);
        }
        first
    }

    /// Wetness of the rock from 0 to 1. Beside the whitewater, the height decides.
    pub fn wetness(&self, p: Vec3) -> f32 {
        let q = flat(p) - NEAR.0;
        let edge = q.min(NEAR.1 - q).min_element();
        let tide = smoothstep(0.24, 0.05, p.y);
        lerp(tide, self.shore.wetness(p), smoothstep(0.0, 0.3, edge))
    }

    /// The light on the floor of the pool, bilinear between cell centres.
    fn focus(&self, p: Vec2) -> f32 {
        let q = (p - self.grid.origin) / self.grid.cell - 0.5;
        let last = Vec2::new((self.grid.nx - 1) as f32, (self.grid.nz - 1) as f32);
        if !(q.cmpge(Vec2::ZERO).all() && q.cmplt(last).all()) {
            return 1.0;
        }
        let (x, z) = (q.x as usize, q.y as usize);
        let f = q - Vec2::new(x as f32, z as f32);
        let at = |x: usize, z: usize| self.light[z * self.grid.nx + x];
        let near = lerp(at(x, z), at(x + 1, z), f.x);
        let far = lerp(at(x, z + 1), at(x + 1, z + 1), f.x);
        // Fades to the even light around the map.
        let edge = q.min(last - q).min_element() * self.grid.cell;
        lerp(1.0, lerp(near, far, f.y), smoothstep(0.0, 0.25, edge))
    }

    fn surface_of(&self, hit: &Hit, wet: f32) -> Surface {
        let p = hit.position;
        if hit.surface_id == COBBLE {
            let (_, cell) = cobbles(p, self.pool.rocks.land.height(flat(p)));
            let pick = random(cell, 4);
            let tone = Vec3::new(0.40, 0.36, 0.30)
                .lerp(Vec3::new(0.21, 0.24, 0.24), smoothstep(0.35, 0.6, pick))
                .lerp(Vec3::new(0.52, 0.27, 0.17), smoothstep(0.82, 0.95, pick));
            return Surface {
                albedo: tone * (0.6 + 0.8 * fbm3(p * 60.0, 2)),
                roughness: 0.5,
            };
        }
        let (bed, f) = layer(p);
        let pick = random(Vec3::splat(bed), 0);
        let grain = fbm3(p * 90.0, 2);
        let stain = value_noise3(p * 4.2);
        let mut dry = Vec3::new(0.52, 0.40, 0.27)
            .lerp(Vec3::new(0.38, 0.345, 0.30), pick)
            .lerp(
                Vec3::new(0.42, 0.22, 0.12),
                0.55 * smoothstep(0.55, 0.8, stain),
            );
        dry *= (0.72 + 0.56 * grain) * (1.0 - 0.25 * smoothstep(0.35, 0.75, f));
        // Life sorts by height: pink crusts below the water, algae at it, barnacles above.
        let patch = fbm3(p * 8.0 + 3.0, 3);
        let crust = smoothstep(-0.02, -0.12, p.y) * smoothstep(0.48, 0.60, patch);
        dry = dry.lerp(Vec3::new(0.40, 0.17, 0.18), 0.75 * crust);
        let algae = smoothstep(0.13, 0.0, p.y + 0.12 * (patch - 0.5))
            * smoothstep(0.30, 0.52, value_noise3(p * 6.0 + 7.0) * 0.6 + patch * 0.4);
        dry = dry.lerp(Vec3::new(0.115, 0.125, 0.045), 0.72 * algae);
        let shell = smoothstep(0.0008, 0.003, barnacle(p));
        dry = dry.lerp(Vec3::new(0.62, 0.59, 0.52), 0.85 * shell);
        // A film of water darkens the pores and evens out the surface.
        let soaked = dry * Vec3::new(0.36, 0.33, 0.30);
        Surface {
            albedo: dry.lerp(soaked, wet),
            roughness: lerp(0.92, 0.27 + 0.18 * grain, wet),
        }
    }

    /// Beauty radiance and Clay grey of rock in the air.
    fn rock(&self, hit: &Hit, view: Vec3) -> (Vec3, f32) {
        let light = &self.pool.lighting;
        let (p, n) = (hit.position, hit.normal);
        let shadow = self.pool.rocks.shadow(p + n * 2e-3, light.sun_dir, 1.8);
        let open = self.pool.rocks.open(p, n);
        let wet = self.wetness(p);
        let surface = self.surface_of(hit, wet);
        let material = Material::matte(surface.albedo, surface.roughness);
        let mut beauty = light.shade_beauty(&material, n, view, shadow, open);
        // Light that sunlit rock and water send into the hollows.
        beauty += surface.albedo * Vec3::new(0.16, 0.14, 0.11) * open;
        // The film mirrors the sky.
        let film = MEDIUM.split(-view, n);
        // Edges that turn away from the eye would shine like wires.
        let gloss = film.reflectance.min(0.3) * smoothstep(0.02, 0.3, n.dot(view));
        beauty += self.sky(film.reflected) * (gloss * wet * open);
        (beauty, light.shade_clay(n, view, shadow, open))
    }

    /// The sky with thin clouds, for mirrored rays.
    fn sky(&self, dir: Vec3) -> Vec3 {
        let light = &self.pool.lighting;
        let clear = light.sample_sky(dir);
        let q = Vec2::new(dir.x, dir.z) / (dir.y.max(0.0) + 0.25);
        let cloud = smoothstep(0.46, 0.72, fbm2(q * 1.3 + 6.0, 4));
        clear.lerp(Vec3::new(1.05, 1.02, 0.98), 0.6 * cloud)
    }

    /// Radiance inside the water below a point of its surface.
    fn below(&self, ray: &Ray) -> Vec3 {
        let light = &self.pool.lighting;
        let enter = 1.0 - MEDIUM.split(-light.sun_dir, Vec3::Y).reflectance;
        let daylight = light.sun_color * (enter * light.sun_dir.y / std::f32::consts::PI)
            + light.sky_horizon.lerp(light.sky_zenith, 0.6) * 0.45;
        let solid = self.pool.rocks.trace(ray);
        let length = solid.map_or(30.0, |hit| hit.t);
        let seen = solid.map_or(Vec3::ZERO, |hit| self.sunken(&hit, enter));

        // Fine matter scatters a little green light on the way, bubbles all colors.
        let murk = 1.0 - exp(-0.42 * length);
        let mut radiance = seen * MEDIUM.transmittance(length) * (1.0 - murk)
            + daylight * Vec3::new(0.022, 0.105, 0.108) * murk;
        let milk = 1.0 - exp(-self.clouds.along(ray, length.min(2.5)));
        radiance = radiance.lerp(daylight * Vec3::new(0.52, 0.72, 0.70), 0.92 * milk);
        radiance
    }

    /// Light from a solid below the water, before the way to the eye.
    fn sunken(&self, hit: &Hit, enter: f32) -> Vec3 {
        let light = &self.pool.lighting;
        let rocks = &self.pool.rocks;
        let (p, n) = (hit.position, hit.normal);
        let depth = (self.level.height(flat(p)) - p.y).max(0.0);
        // The way of the sunlight from the surface to this point.
        let to_sun = self.sun_below;
        let way = depth / to_sun.y;
        let mut shadow = rocks.shadow(p + n * 2e-3, to_sun, way.max(0.01));
        if shadow > 0.0 {
            shadow *= rocks.shadow(p + to_sun * way, light.sun_dir, 1.6);
        }
        // Where the light through this point meets the level of the map. Close to the surface
        // the waves have not focused it yet.
        let on_map = flat(p) - flat(to_sun) * ((p.y - BED_LEVEL) / to_sun.y);
        let focus = lerp(1.0, self.focus(on_map), smoothstep(0.02, 0.22, depth));
        let bubbles = self.clouds.along(&Ray::new(p, to_sun), way);
        // Material only: the shade of the foam above. Its relief is in the water map.
        let foam = self.shore.foam_cover(flat(p + to_sun * way));
        let facing = n.dot(to_sun).max(0.0) / to_sun.y;
        let sun = light.sun_color
            * (enter * light.sun_dir.y * facing * shadow * focus)
            * (exp(-0.6 * bubbles) * (1.0 - 0.6 * foam))
            * MEDIUM.transmittance(way);
        let sky = light.sky_horizon.lerp(light.sky_zenith, 0.6)
            * ((0.6 + 0.4 * n.y) * rocks.open(p, n))
            * MEDIUM.transmittance(depth);
        self.surface_of(hit, 0.45).albedo * (sun / std::f32::consts::PI + sky * 0.42)
    }

    /// The water: mirrored sky and rock, what comes from below, and foam in Beauty. An
    /// opaque grey with the shape of the waves and the foam in Clay.
    fn water(&self, ray: &Ray, hit: &Hit) -> (Vec3, f32) {
        let light = &self.pool.lighting;
        let rocks = &self.pool.rocks;
        let (p, n) = (hit.position, hit.normal);
        let shadow = rocks.shadow(p + n * 2e-3, light.sun_dir, 1.6);
        let open = rocks.open(p, n);
        let split = MEDIUM.split(ray.dir, n);
        let mirrored = Ray::new(p + n * 1e-3, split.reflected);
        let mirror = match rocks.trace(&mirrored) {
            Some(seen) => self.rock(&seen, -mirrored.dir).0,
            None => self.sky(mirrored.dir),
        };
        let below = split
            .refracted
            .map_or(Vec3::ZERO, |dir| self.below(&Ray::new(p + dir * 1e-3, dir)));
        let r = split.reflectance;
        let glint = powf(split.reflected.dot(light.sun_dir).max(0.0), 700.0) * shadow;
        let mut beauty = mirror * r
            + below * ((1.0 - r) / (MEDIUM.ior * MEDIUM.ior))
            + light.sun_color * (glint * r * 34.0);

        // The sheet that raised this hit in both passes also whitens it, in Beauty only.
        let cover = self.lace.cover(flat(p));
        if cover > 0.0 {
            beauty = beauty.lerp(self.froth(p, n, -ray.dir, shadow, open), 0.94 * cover);
        }
        if hit.t > 4.0 {
            beauty = light.apply_aerial_perspective(beauty, ray.dir, hit.t - 4.0);
        }
        (beauty, light.shade_clay(n, -ray.dir, shadow, open))
    }

    /// White foam. Light passes between its bubbles, so its shaded side stays bright, and
    /// their films shimmer.
    fn froth(&self, p: Vec3, n: Vec3, view: Vec3, shadow: f32, open: f32) -> Vec3 {
        let light = &self.pool.lighting;
        let wrap = ((n.dot(light.sun_dir) + 0.35) / 1.35).max(0.0);
        let sky = light.sky_horizon.lerp(light.sky_zenith, 0.35);
        let white = Vec3::new(0.86, 0.88, 0.87)
            * (light.sun_color * (wrap * shadow / std::f32::consts::PI) + sky * (0.46 * open));
        let film = 2.0e-7 + 3.5e-7 * value_noise3(p * 160.0);
        let shimmer = self.pool.film.at(film, n.dot(view));
        white * (0.86 + 0.24 * fbm3(p * 210.0, 2)) + shimmer * sky * 0.22
    }

    /// A drop of spray, or a clump of droplets too small to tell apart.
    fn drop(&self, ray: &Ray, hit: &Hit) -> (Vec3, f32) {
        let light = &self.pool.lighting;
        let (p, n) = (hit.position, hit.normal);
        let shadow = self.pool.rocks.shadow(p + n * 2e-3, light.sun_dir, 1.6);
        let wrap = ((n.dot(light.sun_dir) + 0.6) / 1.6).max(0.0);
        // Water in the air sends most of the light on past itself.
        let through = powf(ray.dir.dot(light.sun_dir).max(0.0), 5.0);
        let sun = light.sun_color * (shadow * (0.27 * wrap + 0.75 * through));
        let sky = light.sky_horizon.lerp(light.sky_zenith, 0.4) * (0.42 + 0.2 * n.y);
        (sun + sky, light.shade_clay(n, -ray.dir, shadow, 1.0))
    }
}

impl SceneFrame for &Moment<'_> {
    fn trace_primary(&self, ray: &Ray) -> Option<Hit> {
        self.first_hit(ray)
    }

    fn shade_pair(&self, ray: &Ray, hit: Option<&Hit>) -> (Vec3, f32) {
        match hit {
            None => (self.sky(ray.dir), 0.5),
            Some(hit) if hit.surface_id == WATER => self.water(ray, hit),
            Some(hit) if hit.surface_id == SPRAY => self.drop(ray, hit),
            Some(hit) => self.rock(hit, -ray.dir),
        }
    }
}

impl Scene for Moment<'_> {
    fn name(&self) -> &'static str {
        "rock_pool"
    }

    fn description(&self) -> &'static str {
        "a wave breaks into a carved rock pool with foam, bubbles, spray and wet rock"
    }

    fn camera(&self, _: f32) -> Camera {
        Camera::look_at(
            Vec3::new(0.62, 1.22, 2.45),
            Vec3::new(0.10, -0.04, -0.42),
            Vec3::Y,
            37.0,
        )
    }

    fn prepare_frame(&self, cfg: RenderConfig) -> io::Result<Box<dyn SceneFrame + '_>> {
        if cfg.frame != self.frame {
            return Err(io::Error::other("this moment belongs to another frame"));
        }
        Ok(Box::new(self))
    }

    fn trace_primary(&self, ray: &Ray, _: f32) -> Option<Hit> {
        self.first_hit(ray)
    }

    fn shade_beauty(&self, ray: &Ray, hit: Option<&Hit>, _: f32) -> Vec3 {
        SceneFrame::shade_pair(&self, ray, hit).0
    }

    fn shade_clay(&self, ray: &Ray, hit: Option<&Hit>, _: f32) -> f32 {
        SceneFrame::shade_pair(&self, ray, hit).1
    }
}

/// Beauty, Clay and their report.
pub fn render_pair(
    moment: &Moment<'_>,
    cfg: RenderConfig,
) -> io::Result<(DualRenderOutput, QaReport)> {
    let options = RenderOptions::default()
        .tone_mapper(ToneMapper::AgxPunchy)
        .exposure(ExposureSettings::NEUTRAL.brighter(0.65))
        .bloom(BloomConfig::default());
    let pair = try_render_with(moment, &CpuRayonBackend::new(), cfg, options)?;
    let qa = QaReport::evaluate(moment.name(), cfg.frame, &pair);
    Ok((pair, qa))
}

// ---------------------------------------------------------------------------------------
// Diagnostic views, which never touch the pair

/// Colors of bubbles, foam and spray.
pub const STATES: [(Kind, [u8; 3]); 3] = [
    (Kind::Bubble, [46, 134, 255]),
    (Kind::Foam, [255, 214, 64]),
    (Kind::Spray, [255, 72, 56]),
];

/// The tracers as dots over a dark copy of Clay. Bubbles show through the water, and rock
/// hides what lies behind it.
pub fn particle_view(moment: &Moment<'_>, cfg: RenderConfig, clay: &ImageBuffer) -> ImageBuffer {
    let mut view = clay.clone();
    for byte in &mut view.rgb {
        *byte = (*byte as u16 * 2 / 5) as u8;
    }
    let camera = moment.camera(cfg.time_sec());
    for (kind, color) in STATES {
        for tracer in moment.shore.particles(kind) {
            let to = tracer.position - camera.position;
            let Some(at) = camera.project(tracer.position, cfg.width, cfg.height) else {
                continue;
            };
            let ray = Ray::new(camera.position, to.normalize());
            let hidden = moment.pool.rocks.trace(&ray);
            if hidden.is_some_and(|rock| rock.t < to.length() - 0.02) {
                continue;
            }
            let size = 1 + (cfg.height / 720) as i64;
            for y in at.y as i64..at.y as i64 + size {
                for x in at.x as i64..at.x as i64 + size {
                    if (0..i64::from(cfg.width)).contains(&x)
                        && (0..i64::from(cfg.height)).contains(&y)
                    {
                        let i = 3 * (y as usize * cfg.width as usize + x as usize);
                        view.rgb[i..i + 3].copy_from_slice(&color);
                    }
                }
            }
        }
    }
    view
}

/// Wetness of the rock in false color, with water and spray in dark grey.
pub fn wetness_view(moment: &Moment<'_>, cfg: RenderConfig) -> io::Result<ImageBuffer> {
    let camera = moment.camera(cfg.time_sec());
    let rows = CpuRayonBackend::new().par_rows(cfg.height, |y| {
        let mut row = Vec::with_capacity(3 * cfg.width as usize);
        for x in 0..cfg.width {
            let ray = camera.ray(x, y, cfg.width, cfg.height, (0.5, 0.5));
            let color = moment.first_hit(&ray).map_or(Vec3::splat(0.05), |hit| {
                let shape = 0.35 + 0.65 * hit.normal.dot(-ray.dir).max(0.0);
                if hit.surface_id == WATER || hit.surface_id == SPRAY {
                    return Vec3::splat(0.20 * shape);
                }
                let wet = moment.wetness(hit.position);
                let middle = Vec3::new(0.86, 0.84, 0.78);
                shape
                    * if wet < 0.5 {
                        Vec3::new(0.93, 0.48, 0.13).lerp(middle, 2.0 * wet)
                    } else {
                        middle.lerp(Vec3::new(0.05, 0.28, 0.78), 2.0 * wet - 1.0)
                    }
            });
            row.extend(color.to_array().map(|c| (c * 255.0 + 0.5) as u8));
        }
        row
    });
    let mut view = ImageBuffer::try_new(cfg.width, cfg.height)?;
    view.rgb = rows.concat();
    Ok(view)
}

// ---------------------------------------------------------------------------------------
// Files

/// Refuses a destination that a rename must not replace: a link, a file that this process
/// cannot write, or one whose owner or group differs from that of the file `ours`. Returns
/// the permissions of a file that is there to be replaced. The file stays as it is.
fn check_destination(path: &Path, ours: &Metadata) -> io::Result<Option<Permissions>> {
    let refuse = |why: &str| {
        let message = format!("cannot write {}: {why}", path.display());
        Err(io::Error::new(ErrorKind::InvalidInput, message))
    };
    let found = match fs::symlink_metadata(path) {
        Ok(found) => found,
        Err(e) if e.kind() == ErrorKind::NotFound => return Ok(None),
        Err(e) => return refuse(&e.to_string()),
    };
    if found.is_symlink() {
        return refuse("it is a symbolic link");
    }
    if !found.is_file() {
        return refuse("it is not a regular file");
    }
    // Elsewhere the standard library cannot tell, but a rename leaves the other name alone.
    #[cfg(unix)]
    if found.nlink() > 1 {
        return refuse("it is a hard link to a file with another name");
    }
    if found.permissions().readonly() {
        return refuse("it is write-protected");
    }
    #[cfg(unix)]
    if (found.uid(), found.gid()) != (ours.uid(), ours.gid()) {
        return refuse("a new file would have another owner or group");
    }
    #[cfg(not(unix))]
    let _ = ours;
    // The permission bits do not tell whether they apply to this process. Opening the file
    // does, and does not change it.
    let opened = match OpenOptions::new().write(true).open(path) {
        Ok(opened) => opened,
        Err(e) => return refuse(&e.to_string()),
    };
    if !is_file(&opened, &found)? {
        return refuse("another file took its place");
    }
    Ok(Some(plain_permissions(&found)))
}

/// Whether both are the same file, so that no link was followed between them.
#[cfg(unix)]
fn is_file(file: &File, found: &Metadata) -> io::Result<bool> {
    let file = file.metadata()?;
    Ok((file.dev(), file.ino()) == (found.dev(), found.ino()))
}

/// The standard library cannot tell on this platform.
#[cfg(not(unix))]
fn is_file(_: &File, _: &Metadata) -> io::Result<bool> {
    Ok(true)
}

/// Who may read, write and execute a file, without its set-user-ID, set-group-ID and sticky
/// bits: new contents must not inherit those.
fn plain_permissions(file: &Metadata) -> Permissions {
    #[cfg(unix)]
    return Permissions::from_mode(file.mode() & 0o777);
    #[cfg(not(unix))]
    file.permissions()
}

/// A new file beside its destination, removed unless it gets the name of the destination.
struct Part {
    path: PathBuf,
    /// All access goes through this handle, whatever happens to the name.
    file: File,
}

impl Part {
    /// Only this user can open the file, because nobody knows yet who may read the output.
    fn private(path: &Path) -> io::Result<Self> {
        Self::beside(path, 0o600)
    }

    /// The owner, group and permissions that new files get in the directory of `path`. The
    /// standard library can only tell by creating one.
    fn usual(path: &Path) -> io::Result<Metadata> {
        Self::beside(path, 0o666)?.file.metadata()
    }

    /// Takes a name that nothing has yet, so that it cannot follow a link. The umask limits
    /// `mode`, which only Unix has.
    fn beside(path: &Path, mode: u32) -> io::Result<Self> {
        let mut options = OpenOptions::new();
        options.write(true).create_new(true);
        #[cfg(unix)]
        options.mode(mode);
        #[cfg(not(unix))]
        let _ = mode;
        let name = path.file_name().unwrap_or_default().to_string_lossy();
        let mut number = 0;
        loop {
            let path = path.with_file_name(format!(".{name}.{}-{number}.part", std::process::id()));
            match options.open(&path) {
                Err(e) if e.kind() == ErrorKind::AlreadyExists => number += 1,
                Err(e) => {
                    let message = format!("cannot create {}: {e}", path.display());
                    return Err(io::Error::new(e.kind(), message));
                }
                Ok(file) => return Ok(Self { path, file }),
            }
        }
    }

    fn write(&self, save: &Save<'_>) -> io::Result<()> {
        let mut writer = BufWriter::new(&self.file);
        save(&mut writer)?;
        writer.flush()
    }

    /// Gives the file the permissions of the one it replaces, or those of any new file.
    fn prepare(&self, path: &Path) -> io::Result<()> {
        let permissions = match check_destination(path, &self.file.metadata()?)? {
            Some(permissions) => permissions,
            None => plain_permissions(&Self::usual(path)?),
        };
        // A rename takes whatever has the name.
        if !is_file(&self.file, &fs::symlink_metadata(&self.path)?)? {
            let message = format!("another file took the place of {}", self.path.display());
            return Err(io::Error::other(message));
        }
        self.file.set_permissions(permissions)
    }
}

impl Drop for Part {
    fn drop(&mut self) {
        // After the rename nothing has this name.
        let _ = fs::remove_file(&self.path);
    }
}

/// Writes the contents of one file.
pub type Save<'a> = Box<dyn Fn(&mut dyn Write) -> io::Result<()> + 'a>;

fn write_png(image: &ImageBuffer, writer: &mut dyn Write) -> io::Result<()> {
    let mut encoder = png::Encoder::new(writer, image.width, image.height);
    encoder.set_color(png::ColorType::Rgb);
    encoder.set_depth(png::BitDepth::Eight);
    let mut writer = encoder.write_header().map_err(io::Error::other)?;
    writer
        .write_image_data(&image.rgb)
        .map_err(io::Error::other)?;
    writer.finish().map_err(io::Error::other)
}

/// Writes files under temporary names beside their destinations and renames them when all are
/// complete. An error before the first rename leaves every destination as it was. A rename
/// replaces a name and never writes through a link, even one that appeared since the check.
///
/// On Unix only this user can open a file before it is complete. It then gets the read, write
/// and execute permissions of the file it replaces.
pub fn publish(files: &[(PathBuf, Save<'_>)]) -> io::Result<()> {
    let fail = |path: &Path, e: io::Error| {
        io::Error::new(e.kind(), format!("cannot write {}: {e}", path.display()))
    };
    let mut parts = Vec::new();
    for (path, save) in files {
        let part = Part::private(path)?;
        part.write(save).map_err(|e| fail(path, e))?;
        parts.push((part, path));
    }
    for (part, path) in &parts {
        part.prepare(path)?;
    }
    for (part, path) in &parts {
        fs::rename(&part.path, path).map_err(|e| fail(path, e))?;
    }
    Ok(())
}

// ---------------------------------------------------------------------------------------
// Command line

struct Args {
    width: u32,
    height: u32,
    samples: u32,
    start: u32,
    frames: u32,
    fps: u32,
    diagnostics: bool,
    out: PathBuf,
}

impl Args {
    /// Most frames of one run, whose destinations are all checked before the first is rendered.
    const MOST_FRAMES: u32 = 1 << 16;

    fn config(&self, frame: u32) -> RenderConfig {
        RenderConfig {
            width: self.width,
            height: self.height,
            frame,
            fps: self.fps,
            samples: self.samples,
        }
    }

    /// Checks all numbers and returns the frames to render.
    fn frames(&self, detail: &Detail) -> Result<Range<u32>, Box<dyn Error>> {
        for (flag, number) in [
            ("--width", self.width),
            ("--height", self.height),
            ("--samples", self.samples),
            ("--frames", self.frames),
            ("--fps", self.fps),
        ] {
            if number == 0 {
                return Err(format!("{flag} must be at least 1").into());
            }
        }
        if self.frames > Self::MOST_FRAMES {
            return Err(format!("--frames must be at most {}", Self::MOST_FRAMES).into());
        }
        if TICKS % self.fps != 0 {
            return Err(format!("--fps must divide {TICKS}").into());
        }
        self.config(self.start).validate()?;
        // The whitewater counts its steps in 32 bits.
        let last = u32::MAX.saturating_sub(detail.warm_up) / (TICKS / self.fps);
        self.start
            .checked_add(self.frames)
            .filter(|&end| end - 1 <= last)
            .map(|end| self.start..end)
            .ok_or_else(|| format!("--start and --frames must end by frame {last}").into())
    }

    /// The files of a frame: Beauty, Clay, the report, and the views if they are asked for.
    fn files(&self, frame: u32) -> impl Iterator<Item = PathBuf> + '_ {
        let names = [
            ("beauty", "png"),
            ("clay", "png"),
            ("qa", "json"),
            ("particles", "png"),
            ("wetness", "png"),
        ];
        let count = if self.diagnostics { 5 } else { 3 };
        let names = names.into_iter().take(count);
        names.map(move |(name, kind)| self.out.join(format!("{name}_{frame:04}.{kind}")))
    }
}

fn parse(mut args: impl Iterator<Item = String>) -> Result<Args, Box<dyn Error>> {
    let mut parsed = Args {
        width: 640,
        height: 360,
        samples: 4,
        start: 8,
        frames: 1,
        fps: 30,
        diagnostics: false,
        out: Path::new("out").join("rock_pool"),
    };
    while let Some(flag) = args.next() {
        if flag == "--diagnostics" {
            parsed.diagnostics = true;
            continue;
        }
        let value = args.next().ok_or(format!("{flag} needs a value"))?;
        let number = match flag.as_str() {
            "--out" => {
                parsed.out = PathBuf::from(value);
                continue;
            }
            "--width" => &mut parsed.width,
            "--height" => &mut parsed.height,
            "--samples" => &mut parsed.samples,
            "--start" => &mut parsed.start,
            "--frames" => &mut parsed.frames,
            "--fps" => &mut parsed.fps,
            _ => return Err(format!("unknown option {flag}").into()),
        };
        *number = value.parse().map_err(|e| format!("{flag} {value}: {e}"))?;
    }
    Ok(parsed)
}

/// The command line with a choice of resolutions. Nothing is rendered or written before all
/// options and destinations have been checked.
pub fn run(args: impl Iterator<Item = String>, detail: Detail) -> Result<(), Box<dyn Error>> {
    let args = parse(args)?;
    let frames = args.frames(&detail)?;
    fs::create_dir_all(&args.out)
        .map_err(|e| format!("cannot create {}: {e}", args.out.display()))?;
    let ours = Part::usual(&args.out.join("rock_pool"))?;
    for path in frames.clone().flat_map(|frame| args.files(frame)) {
        check_destination(&path, &ours)?;
    }
    let mut pool = RockPool::new(detail, args.fps)?;
    let mut passed = true;
    for frame in frames {
        let start = Instant::now();
        let moment = pool.moment(frame)?;
        let ready = start.elapsed().as_secs_f64();
        let cfg = args.config(frame);
        let (pair, qa) = render_pair(&moment, cfg)?;
        let mut saves: Vec<Save<'_>> = vec![
            Box::new(|writer| write_png(&pair.beauty, writer)),
            Box::new(|writer| write_png(&pair.clay, writer)),
            Box::new(|writer| writer.write_all(qa.to_json().as_bytes())),
        ];
        if args.diagnostics {
            let particles = particle_view(&moment, cfg, &pair.clay);
            let wetness = wetness_view(&moment, cfg)?;
            saves.push(Box::new(move |writer| write_png(&particles, writer)));
            saves.push(Box::new(move |writer| write_png(&wetness, writer)));
        }
        publish(&args.files(frame).zip(saves).collect::<Vec<_>>())?;
        passed &= qa.pass;
        let [bubbles, foam, spray] = Kind::ALL.map(|kind| moment.shore.particles(kind).len());
        println!(
            "frame {frame}: {} | {bubbles} bubbles, {foam} foam, {spray} spray | \
             {ready:.1} s water, {:.1} s in total | geometry {}",
            if qa.pass { "QA pass" } else { "QA FAILED" },
            start.elapsed().as_secs_f64(),
            qa.geometry_hash_hex,
        );
    }
    if passed {
        Ok(())
    } else {
        Err("QA failed".into())
    }
}

fn main() -> ExitCode {
    match run(std::env::args().skip(1), Detail::FINE) {
        Ok(()) => ExitCode::SUCCESS,
        Err(e) => {
            eprintln!("rock_pool: {e}");
            ExitCode::FAILURE
        }
    }
}
