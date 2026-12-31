//! Runs one small, fixed setup of each simulation and times every step. Prints one JSON object
//! per kernel. `hash` covers the raw bits of the result. It must not depend on the number of
//! threads, and only a change of the output may change it from one build to the next.
//!
//! ```bash
//! cargo run --release --example kernel_bench
//! cargo run --release --example kernel_bench -- --items cloth,sea --steps 10 --threads 4
//! ```
//!
//! `scripts/bench.py --kernels` runs the kernels of two builds in turn and compares them.
use std::error::Error;
use std::num::{NonZeroU32, NonZeroUsize};
use std::time::Instant;

use symplect3d::backend::{ComputeBackend, CpuRayonBackend};
use symplect3d::camera::Camera;
use symplect3d::cloth::{Cloth, ClothStep, Fabric};
use symplect3d::field::{ParticleField, WindField};
use symplect3d::film::{Drains, Film, FilmStep, Liquid};
use symplect3d::fluid::{FluidConfig, FluidGrid, FluidSource, Side};
use symplect3d::glam::{Quat, Vec2, Vec3};
use symplect3d::leaf::{Leaf, LeafStep, Leaves};
use symplect3d::material::LightingRig;
use symplect3d::math::{fbm2, fbm3, hash3, smoothstep, value_noise2};
use symplect3d::medium::{optical_depth, pixel_jitter, DensityGrid, Medium};
use symplect3d::rigid::{RigidBody, RigidShape, RigidWorld};
use symplect3d::sdf::{sd_cylinder_y, sd_sphere, SdfSample};
use symplect3d::sea::{Sea, SeaTile, WaveBand};
use symplect3d::strand::{Fiber, StrandStep, Strands};

const USAGE: &str =
    "usage: kernel_bench [--list] [--items NAME,NAME,...] [--steps N] [--threads N]";
const BACKEND: CpuRayonBackend = CpuRayonBackend;
/// Frame time of the kernels that advance by one frame per step.
const FRAME: f32 = 1.0 / 30.0;

struct Kernel {
    name: &'static str,
    /// What the updates count.
    unit: &'static str,
    /// Default number of steps, 1 to 3 s on one core of an Apple M3 Pro.
    steps: u32,
    /// Returns the hash of the result.
    run: fn(&mut Clock) -> Result<u64, Box<dyn Error>>,
}

const KERNELS: [Kernel; 9] = [
    Kernel {
        name: "cloth",
        unit: "vertex",
        steps: 50,
        run: cloth,
    },
    Kernel {
        name: "strands",
        unit: "vertex",
        steps: 90,
        run: strands,
    },
    Kernel {
        name: "leaves",
        unit: "leaf",
        steps: 100,
        run: leaves,
    },
    Kernel {
        name: "film",
        unit: "cell",
        steps: 80,
        run: film,
    },
    Kernel {
        name: "particles",
        unit: "particle",
        steps: 180,
        run: particles,
    },
    Kernel {
        name: "fluid",
        unit: "cell",
        steps: 30,
        run: fluid,
    },
    Kernel {
        name: "rigid",
        unit: "body",
        steps: 1500,
        run: rigid,
    },
    Kernel {
        name: "sea",
        unit: "texel",
        steps: 80,
        run: sea,
    },
    Kernel {
        name: "medium",
        unit: "ray",
        steps: 28,
        run: medium,
    },
];

/// Times the steps of one kernel, without its preparation.
struct Clock {
    steps: u32,
    /// Updates in one step.
    updates: usize,
    /// Duration of each step in ms.
    times: Vec<f64>,
}

impl Clock {
    fn run<E>(
        &mut self,
        updates: usize,
        mut step: impl FnMut(u32) -> Result<(), E>,
    ) -> Result<(), E> {
        self.updates = updates;
        for i in 0..self.steps {
            let start = Instant::now();
            step(i)?;
            self.times.push(start.elapsed().as_secs_f64() * 1e3);
        }
        Ok(())
    }
}

/// FNV-1a hash of raw bits, like the `state_hash` of the simulations.
fn hash(values: impl IntoIterator<Item = f32>) -> u64 {
    values
        .into_iter()
        .flat_map(|v| v.to_bits().to_le_bytes())
        .fold(0xcbf2_9ce4_8422_2325, |hash, byte| {
            (hash ^ u64::from(byte)).wrapping_mul(0x100_0000_01b3)
        })
}

/// A sheet of silk falls onto a ball in a gusty wind. The solver uses more than one thread
/// from 65,536 vertices on.
fn cloth(clock: &mut Clock) -> Result<u64, Box<dyn Error>> {
    let wind = WindField {
        base_velocity: Vec3::new(1.5, 0.0, 0.4),
        gust_amplitude: 0.8,
        gust_frequency_hz: 0.5,
        turbulence_scale: 1.5,
    };
    let ball = |p: Vec3| {
        SdfSample::new(p.y, 0).union(SdfSample::new(sd_sphere(p - Vec3::Y * 0.6, 0.3), 1))
    };
    let place = |uv: Vec2| Vec3::new(uv.x - 0.5, 0.91, uv.y - 0.5);
    let mut cloth = Cloth::new(256, 256, Vec2::ONE, Fabric::SILK, place)?;
    clock.run(cloth.positions.len(), |i| {
        let air = wind.at_time(i as f32 * FRAME);
        cloth.step_with(&BACKEND, ClothStep::default(), air, ball)
    })?;
    Ok(cloth.state_hash())
}

/// Woollen threads hang from a rod, and a draught blows them against a ball.
fn strands(clock: &mut Clock) -> Result<u64, Box<dyn Error>> {
    const COUNT: usize = 1000;
    let wind = WindField {
        base_velocity: Vec3::new(0.10, 0.0, -0.55),
        gust_amplitude: 0.35,
        gust_frequency_hz: 0.6,
        turbulence_scale: 3.0,
    };
    let ball = |p: Vec3| SdfSample::new(sd_sphere(p - Vec3::new(0.02, 0.21, -0.10), 0.085), 1);
    let uneven = |strand: usize, k| hash3(strand as i32, k, 0) - 0.5;
    let place = |strand: usize, s: f32| {
        let x = 0.5 * (strand as f32 + 0.5) / COUNT as f32 - 0.25;
        Vec3::new(x, 0.52 - s, 0.008 * uneven(strand, 1))
    };
    let length = |strand| 0.42 + 0.06 * uneven(strand, 2);
    let mut threads = Strands::new(COUNT, 49, Fiber::WOOL, length, place)?;
    for strand in 0..COUNT {
        threads.pin(strand, 0);
    }
    clock.run(threads.positions.len(), |i| {
        let air = wind.at_time(i as f32 * FRAME);
        threads.step_with(&BACKEND, StrandStep::default(), air, ball)
    })?;
    Ok(threads.state_hash())
}

/// Maple leaves blow past a pole in a storm. Those that leave on one side return on the other.
fn leaves(clock: &mut Clock) -> Result<u64, Box<dyn Error>> {
    let wind = WindField {
        base_velocity: Vec3::new(18.0, 0.0, 2.0),
        gust_amplitude: 9.0,
        gust_frequency_hz: 0.4,
        turbulence_scale: 0.9,
    };
    let pole = |p: Vec3| {
        let pole = sd_cylinder_y(p - Vec3::new(0.75, 0.0, -0.5), 0.09, 2.3);
        SdfSample::new(p.y, 0).union(SdfSample::new(pole, 1))
    };
    let mut leaves = Leaves::new(Leaf::MAPLE)?;
    for i in 0..5000 {
        let r = |k| 2.0 * hash3(i, k, 0) - 1.0;
        leaves.push(
            Vec3::new(4.0 * r(0), 1.35 + 1.3 * r(1), 2.4 * r(2) - 0.6),
            Vec3::X * 12.0,
            Quat::from_xyzw(r(3), r(4), r(5), r(6)),
            1.0 + 0.3 * r(7),
        )?;
    }
    let step = LeafStep {
        substeps: 64,
        ..LeafStep::default()
    };
    clock.run(leaves.len(), |i| {
        // The wind is slower near the ground.
        let air = |p: Vec3| {
            let y = p.y.max(0.0);
            wind.sample(p, i as f32 * FRAME) * (y / (y + 0.1))
        };
        leaves.step_with(&BACKEND, step, air, pole)?;
        for x in leaves.positions.x.iter_mut().filter(|x| **x > 4.0) {
            *x -= 8.0;
        }
        Ok::<_, &str>(())
    })?;
    Ok(leaves.state_hash())
}

/// Water from two jets runs down uneven skin, 36 by 72 mm.
fn film(clock: &mut Clock) -> Result<u64, Box<dyn Error>> {
    let mut film = Film::new(
        Liquid::WATER,
        72,
        144,
        0.5e-3,
        Drains {
            bottom: true,
            ..Drains::default()
        },
    )?;
    film.set_relief(|p| {
        let bump = |x, y, r: f32| {
            let near = (1.0 - p.distance_squared(Vec2::new(x, y)) / (r * r)).max(0.0);
            near * near
        };
        let folds = 0.5 * fbm2(p * 160.0, 3);
        1e-3 * (1.6 * bump(0.017, 0.043, 0.0065) + 1.2 * bump(0.026, 0.024, 0.005) + folds)
    })?;
    let step = FilmStep {
        gravity: Vec3::new(0.0, -9.22, -3.36),
        ..FilmStep::default()
    };
    let jets = |p: Vec2| {
        let near = |x, y| 1.0 - smoothstep(0.002, 0.0045, p.distance(Vec2::new(x, y)));
        0.022 * (near(0.011, 0.060) + near(0.025, 0.064))
    };
    clock.run(film.columns() * film.rows(), |_| {
        film.step_with(&BACKEND, step, jets)
    })?;
    Ok(film.state_hash())
}

/// Snowflakes in a turbulent wind.
fn particles(clock: &mut Clock) -> Result<u64, Box<dyn Error>> {
    const COUNT: usize = 100_000;
    let wind = WindField {
        base_velocity: Vec3::new(9.5, 0.0, 2.5),
        gust_amplitude: 3.5,
        gust_frequency_hz: 0.28,
        turbulence_scale: 0.08,
    };
    let mut snow = ParticleField::with_capacity(COUNT);
    for i in 0..COUNT as i32 {
        let place = Vec3::new(hash3(i, 0, 0), hash3(i, 1, 0), hash3(i, 2, 0));
        snow.push(place * Vec3::new(80.0, 30.0, 80.0), Vec3::NEG_Y, 0.004);
    }
    clock.run(COUNT, |i| {
        const DT: f32 = 1.0 / 60.0;
        snow.step(&wind, Vec3::NEG_Y * 9.81, 6.0, DT, i as f32 * DT);
        Ok::<_, &str>(())
    })?;
    Ok(hash(
        [&snow.positions, &snow.velocities]
            .into_iter()
            .flat_map(|v| [&v.x, &v.y, &v.z])
            .flatten()
            .copied(),
    ))
}

/// A powder avalanche runs down a slope of 30 degrees. The box is tilted with the slope.
fn fluid(clock: &mut Clock) -> Result<u64, Box<dyn Error>> {
    let cells = [96, 40, 24];
    let mut air = FluidGrid::new(FluidConfig {
        cells,
        cell_size: 1.0,
        origin: Vec3::ZERO,
        sides: [
            Side::Open,
            Side::Open,
            Side::Open,
            Side::Open,
            Side::Wall,
            Side::Open,
        ],
    })?;
    let release = FluidSource {
        position: Vec3::new(12.0, 20.0, 3.0),
        velocity: Vec3::new(4.0, 0.0, 0.5),
        radius: 6.0,
        rate: 6.0,
    };
    let weight = |_, _, grains: f32| {
        let heavy = 0.6 * grains;
        Vec3::new(4.905, 0.0, -8.495_709) * (heavy / (1.0 + heavy))
    };
    clock.run(cells.iter().product(), |_| {
        air.step_with(&BACKEND, &[release], weight, 0.05)
    })?;
    Ok(air.state_hash())
}

/// Bricks fall in a heap onto uneven ground. This solver runs on one thread.
fn rigid(clock: &mut Clock) -> Result<u64, Box<dyn Error>> {
    // Bit k of the index of a corner tells its side along axis k.
    let corners: Vec<Vec3> = (0..8)
        .map(|i| Vec3::new((i & 1) as f32, ((i >> 1) & 1) as f32, (i >> 2) as f32) - 0.5)
        .map(|p| p * Vec3::new(0.21, 0.06, 0.10))
        .collect();
    let faces = [
        [0, 2, 3],
        [0, 3, 1],
        [4, 5, 7],
        [4, 7, 6],
        [0, 1, 5],
        [0, 5, 4],
        [2, 6, 7],
        [2, 7, 3],
        [0, 4, 6],
        [0, 6, 2],
        [1, 3, 7],
        [1, 7, 5],
    ];
    let brick = RigidShape::from_mesh(&corners, &faces)?;
    let mut world = RigidWorld::default();
    for i in 0..100 {
        let r = |k| hash3(i, k, 0) - 0.5;
        let place = Vec3::new((i % 4) as f32, (i / 20) as f32, (i / 4 % 5) as f32);
        let tilt = Quat::from_xyzw(r(0), r(1), r(2), 1.5);
        world.add(
            RigidBody::new(
                &brick,
                1900.0,
                place * Vec3::new(0.24, 0.16, 0.20) + Vec3::Y * 0.15,
            )?
            .with_orientation(tilt)?,
        )?;
    }
    let height = |p: Vec2| 0.08 * value_noise2(p * 4.0);
    let ground = |p: Vec2| {
        const E: f32 = 0.01;
        let dx = height(p + Vec2::X * E) - height(p - Vec2::X * E);
        let dz = height(p + Vec2::Y * E) - height(p - Vec2::Y * E);
        (height(p), Vec3::new(-dx, 2.0 * E, -dz).normalize())
    };
    let mut events = Vec::new();
    clock.run(world.bodies().len(), |_| {
        events.clear();
        world.step(&ground, 1.0 / 960.0, &mut events)
    })?;
    Ok(world.state_hash())
}

/// The height and slope maps of an open sea at successive times.
fn sea(clock: &mut Clock) -> Result<u64, Box<dyn Error>> {
    let tiles = [(512, 251.0), (128, 23.0)].map(|(texels, edge)| SeaTile { texels, edge });
    let swell = WaveBand {
        wavelength: 17.0,
        rms: 0.17,
        width: 0.25,
        direction: Vec2::new(-0.35, -1.0),
        spread: 12.0,
    };
    let chop = WaveBand {
        wavelength: 1.4,
        rms: 0.028,
        width: 0.6,
        spread: 2.0,
        ..swell
    };
    let sea = Sea::new(&tiles, &[swell, chop], f32::INFINITY, 1)?;
    let mut surface = sea.at_time(0.0)?;
    let texels = tiles.iter().map(|t| t.texels * t.texels).sum();
    clock.run(texels, |i| {
        surface = sea.at_time_with(&BACKEND, i as f32 * FRAME)?;
        Ok::<_, std::io::Error>(())
    })?;
    // Steps of 0.37 m meet the texels of both tiles at changing places.
    Ok(hash((0..1 << 16).flat_map(|i| {
        let p = Vec2::new((i % 256) as f32, (i / 256) as f32) * 0.37;
        let slope = surface.slope(p);
        [surface.height(p), slope.x, slope.y]
    })))
}

/// A bank of dust under a turning sun. Each step integrates the optical depth of every cell
/// towards the sun and then marches one ray per pixel.
fn medium(clock: &mut Clock) -> Result<u64, Box<dyn Error>> {
    const CELL: f32 = 0.15;
    const DIMS: [usize; 3] = [64, 16, 64];
    const SIZE: [u32; 2] = [192, 108];
    let origin = Vec3::new(-0.5 * DIMS[0] as f32, 0.0, -0.5 * DIMS[2] as f32) * CELL;
    let dust = |i: usize| {
        let [nx, ny, _] = DIMS;
        let cell = Vec3::new((i % nx) as f32, (i / nx % ny) as f32, (i / nx / ny) as f32);
        let p = origin + (cell + 0.5) * CELL;
        let flat = Vec2::new(p.x, p.z);
        let edge = 1.0 - smoothstep(2.0, 4.4, flat.length());
        let top = 0.1 + 1.6 * fbm2(flat * 0.85, 4) * edge;
        3.2 * edge * smoothstep(0.0, 0.4, top - p.y)
    };
    let data = (0..DIMS.iter().product()).map(dust).collect();
    let density = DensityGrid::new(origin, CELL, DIMS, data)?;
    let to_sky = optical_depth(&density, Vec3::Y, |_| 0.0, &BACKEND)?;
    let camera = Camera::look_at(
        Vec3::new(0.5, 4.3, -8.0),
        Vec3::new(-0.15, 0.4, 0.0),
        Vec3::Y,
        34.0,
    );
    let mut image = Vec::new();
    clock.run((SIZE[0] * SIZE[1]) as usize, |i| {
        let light = LightingRig {
            sun_dir: Vec3::new(-0.80, 0.40, 0.01 * i as f32 - 0.16).normalize(),
            sun_color: Vec3::new(5.8, 5.0, 4.0),
            sky_zenith: Vec3::new(0.20, 0.32, 0.56),
            sky_horizon: Vec3::new(0.66, 0.70, 0.76),
            ground_bounce: Vec3::new(0.34, 0.28, 0.22),
            fog_density: 0.006,
        };
        let to_sun = optical_depth(&density, light.sun_dir, |_| 0.0, &BACKEND)?;
        let dust = Medium {
            density: &density,
            to_sun: &to_sun,
            to_sky: Some(&to_sky),
            albedo: Vec3::new(0.97, 0.95, 0.91),
            phase: 0.3,
        };
        let billows = |p: Vec3, density| density * (0.35 + 1.3 * fbm3(p * 7.0, 2));
        let [width, height] = SIZE;
        image = BACKEND.par_rows(height, |y| {
            (0..width)
                .map(|x| {
                    let ray = camera.ray(x, y, width, height, (0.5, 0.5));
                    // Every ray of this camera meets the ground.
                    let far = -ray.origin.y / ray.dir.y;
                    dust.march(&ray, far, 0.07, pixel_jitter(x, y), &light, billows)
                })
                .collect::<Option<Vec<_>>>()
        });
        Ok::<_, &str>(())
    })?;
    let rows: Option<Vec<_>> = image.into_iter().collect();
    Ok(hash(
        rows.ok_or("invalid march")?
            .into_iter()
            .flatten()
            .flat_map(|(light, through)| [light.x, light.y, light.z, through]),
    ))
}

/// Step counts are nonzero. Average the middle pair for an even count.
fn median(sorted: &[f64]) -> f64 {
    (sorted[(sorted.len() - 1) / 2] + sorted[sorted.len() / 2]) * 0.5
}

fn main() -> Result<(), Box<dyn Error>> {
    let mut chosen: Vec<&Kernel> = KERNELS.iter().collect();
    let mut steps = None;
    let mut threads = 0;
    let mut args = std::env::args().skip(1);
    while let Some(arg) = args.next() {
        if arg == "--list" {
            for kernel in &KERNELS {
                println!("{}", kernel.name);
            }
            return Ok(());
        }
        let value = args.next().ok_or(USAGE)?;
        match arg.as_str() {
            "--items" => {
                chosen = value
                    .split(',')
                    .map(|name| {
                        let kernel = KERNELS.iter().find(|k| k.name == name);
                        kernel.ok_or_else(|| format!("no kernel is called {name:?}"))
                    })
                    .collect::<Result<_, _>>()?;
            }
            "--steps" => steps = Some(value.parse::<NonZeroU32>()?.get()),
            "--threads" => threads = value.parse::<NonZeroUsize>()?.get(),
            _ => return Err(USAGE.into()),
        }
    }
    // 0 leaves the choice to RAYON_NUM_THREADS or the number of cores.
    rayon::ThreadPoolBuilder::new()
        .num_threads(threads)
        .build_global()?;

    for kernel in chosen {
        let mut clock = Clock {
            steps: steps.unwrap_or(kernel.steps),
            updates: 0,
            times: Vec::new(),
        };
        let hash = (kernel.run)(&mut clock)?;
        let Clock { updates, times, .. } = &mut clock;
        times.sort_by(f64::total_cmp);
        let median = median(times);
        println!(
            "{{\"kernel\":\"{}\",\"unit\":\"{}\",\"updates\":{updates},\"steps\":{},\
             \"threads\":{},\"median_ms\":{median:.4},\"min_ms\":{:.4},\
             \"updates_per_second\":{:.0},\"hash\":\"{hash:016x}\"}}",
            kernel.name,
            kernel.unit,
            times.len(),
            rayon::current_num_threads(),
            times[0],
            *updates as f64 / median * 1e3,
        );
    }
    Ok(())
}
