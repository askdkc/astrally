//! Renders two liquids as Beauty and Clay: water that drips from the flat end of a glass
//! rod, and a sticky, elastic thread between two rods that move apart. The liquid and the
//! glass are clear bodies that bend the rays to a studio wall behind them. Lengths of the
//! scene are in millimetres. Prints the timings and the QA report.
//!
//! One picture shows the moment just after the drop broke off. With `FRAMES` of 8 the run
//! renders a short slow-motion sequence around that moment instead, in the order of time.
//! A fallen drop is removed where it reaches the stone, and no splash is simulated.
//!
//! ```bash
//! cargo run --release --example liquid_threads -- [WIDTH] [HEIGHT] [SAMPLES] [DIR] [1|8]
//! ```
use std::io;
use std::path::PathBuf;
use std::time::Instant;

use symplect3d::backend::CpuRayonBackend;
use symplect3d::camera::Camera;
use symplect3d::drip::{Drip, DripShape, Elasticity};
use symplect3d::film::Liquid;
use symplect3d::glam::{Vec2, Vec3};
use symplect3d::material::{LightingRig, Material};
use symplect3d::math::{fbm3, portable, smoothstep, Ray};
use symplect3d::qa::QaReport;
use symplect3d::refraction::ClearMedium;
use symplect3d::render::{try_render_dual, RenderConfig, Scene, SceneFrame};
use symplect3d::sdf::{soft_shadow, sphere_trace, Hit, SdfSample};

const STONE: u16 = 1;
const LIQUID: u16 = 2;
const GLASS: u16 = 3;

const GRAVITY: f32 = 9.81;
/// Radius of the rod that drips, and of the rods that hold the thread, in metres.
const DRIP_ROD: f32 = 2e-3;
const THREAD_ROD: f32 = 1.5e-3;
/// Upper contacts of the two liquids in the scene.
const DRIP_AT: Vec3 = Vec3::new(-7.0, 7.0, 0.0);
const THREAD_AT: Vec3 = Vec3::new(6.0, 7.0, 0.0);
/// The wall behind and the top of the stone below.
const WALL: f32 = -16.0;
const FLOOR: f32 = -15.0;
/// Time step of the simulation in seconds.
const STEP: f32 = 0.001;

/// The liquid at one moment.
struct Moment {
    drip: DripShape,
    thread: DripShape,
    /// Depth of the lower rod below the upper one in mm.
    gap: f32,
}

/// Water on the dripping rod and the thread, `time` seconds after their start.
struct Simulation {
    drip: Drip,
    thread: Drip,
    /// When the rods of the thread start to move.
    pull_from: f32,
    time: f32,
}

impl Simulation {
    fn new(pull_from: f32) -> Result<Self, &'static str> {
        let water = Liquid::WATER;
        let drip = Drip::new(water, DRIP_ROD)?;
        // A thick saliva-like liquid: most of its viscosity is that of long molecules.
        let sticky = Liquid {
            viscosity: 0.12,
            thinned_viscosity: 0.12,
            ..Liquid::SALIVA
        };
        let volume =
            0.9 * std::f64::consts::PI * f64::from(THREAD_ROD) * f64::from(THREAD_ROD) * 3e-3;
        let thread = Drip::bridge(sticky, THREAD_ROD, THREAD_ROD, 3e-3, volume)?.with_elasticity(
            Elasticity {
                relaxation_time: 0.04,
                polymer_viscosity: 0.1,
            },
        )?;
        Ok(Self {
            drip,
            thread,
            pull_from,
            time: 0.0,
        })
    }

    fn step(&mut self) -> Result<(), &'static str> {
        self.drip.step(2.5e-8, GRAVITY, STEP)?;
        // The lower rod eases from 3 mm to 17 mm below the upper one while the drop grows.
        let pull = smoothstep(self.pull_from, self.pull_from + 0.25, self.time + STEP);
        self.thread.stretch(3e-3 + 14e-3 * pull, GRAVITY, STEP)?;
        self.time += STEP;
        // The stone takes the drop.
        self.drip
            .discard_below((DRIP_AT.y - FLOOR) / 1000.0 - 1.5e-3);
        Ok(())
    }

    fn broke(&self) -> bool {
        self.drip.profiles().any(|p| !p.attached_above())
    }

    fn moment(&self) -> Moment {
        Moment {
            drip: self.drip.shape(),
            thread: self.thread.shape(),
            gap: 1000.0 * self.thread.gap().unwrap_or(0.0),
        }
    }
}

/// The rods of the thread start to move this long before the drop falls, so that both
/// liquids are near their break in the still.
const PULL_LEAD: f32 = 0.31;

/// Distance in mm to a shape hung at `at`, whose own lengths are metres.
fn liquid(shape: &DripShape, at: Vec3, p: Vec3) -> f32 {
    let q = p - at;
    // The box is cheaper than the outline, and never farther than the liquid in it.
    let Some(bounds) = shape.bounds() else {
        return f32::MAX;
    };
    let away = (bounds.min * 1000.0 - q)
        .max(q - bounds.max * 1000.0)
        .max(Vec3::ZERO)
        .length();
    if away > 0.5 {
        away
    } else {
        1000.0 * shape.distance(q / 1000.0)
    }
}

/// A rod along the Y axis from `y0` to `y1` with flat ends.
fn rod(p: Vec3, centre: Vec3, radius: f32, y0: f32, y1: f32) -> f32 {
    let across = Vec2::new(p.x - centre.x, p.z - centre.z).length();
    let q = Vec2::new(
        across - radius + 0.15,
        (p.y - 0.5 * (y0 + y1)).abs() - 0.5 * (y1 - y0) + 0.15,
    );
    q.max(Vec2::ZERO).length() + q.x.max(q.y).min(0.0) - 0.15
}

/// The stone: a flat top with soft bumps.
fn stone(p: Vec3) -> f32 {
    let slab = Vec3::new(
        p.x.abs() - 15.0,
        (p.y - (FLOOR - 3.0)).abs() - 2.2,
        p.z.abs() - 7.0,
    );
    let d = slab.max(Vec3::ZERO).length() + slab.max_element().min(0.0) - 0.8;
    if d > 1.0 {
        d - 0.5
    } else {
        (d + 0.8 * (fbm3(p * 0.35, 4) - 0.5)) * 0.8
    }
}

fn glass(m: &Moment, p: Vec3) -> f32 {
    let r = 1000.0 * THREAD_ROD;
    rod(p, DRIP_AT, 1000.0 * DRIP_ROD, DRIP_AT.y, 40.0)
        .min(rod(p, THREAD_AT, r, THREAD_AT.y, 40.0))
        .min(rod(p, THREAD_AT, r, FLOOR - 2.0, THREAD_AT.y - m.gap))
}

fn water(m: &Moment, p: Vec3) -> f32 {
    liquid(&m.drip, DRIP_AT, p).min(liquid(&m.thread, THREAD_AT, p))
}

fn solids(m: &Moment, p: Vec3) -> SdfSample {
    SdfSample::new(water(m, p), LIQUID)
        .union(SdfSample::new(glass(m, p), GLASS))
        .union(SdfSample::new(stone(p), STONE))
}

fn trace(m: &Moment, ray: &Ray) -> Option<Hit> {
    sphere_trace(ray, 0.0, 120.0, 400, 2e-3, |p| solids(m, p))
}

struct Studio<'a> {
    lighting: LightingRig,
    moments: &'a [Moment],
}

struct StudioFrame<'a> {
    lighting: &'a LightingRig,
    moment: &'a Moment,
}

impl StudioFrame<'_> {
    /// Radiance of the room along a ray that leaves the objects: a wall with a soft light
    /// and dark bars, which show how the liquid bends the view.
    fn room(&self, ray: &Ray) -> Vec3 {
        if ray.dir.z < -0.05 {
            let p = ray.at((WALL - ray.origin.z) / ray.dir.z);
            let glow = portable::exp(
                -(Vec2::new(p.x + 4.0, p.y - 2.0) / Vec2::new(26.0, 17.0)).length_squared(),
            );
            let bars = smoothstep(0.55, 0.9, portable::sin(p.x * 0.55).abs());
            let base = Vec3::new(0.025, 0.045, 0.06).lerp(Vec3::new(0.46, 0.55, 0.62), glow);
            base * (1.0 - 0.35 * bars * smoothstep(-13.0, -6.0, p.y))
        } else {
            // Softboxes on the sides and above, seen in mirrored light.
            let side = smoothstep(0.55, 0.75, ray.dir.x.abs()) * smoothstep(-0.2, 0.3, ray.dir.y);
            let top = smoothstep(0.7, 0.9, ray.dir.y);
            Vec3::splat(0.05) + Vec3::new(2.2, 2.1, 2.0) * side + Vec3::splat(1.4) * top
        }
    }

    fn stone_shade(&self, hit: &Hit, view: Vec3) -> (Vec3, f32) {
        let start = hit.position + hit.normal * 0.02;
        let shadow = soft_shadow(start, self.lighting.sun_dir, 0.05, 40.0, 16.0, 64, |p| {
            SdfSample::new(solids(self.moment, p).dist, STONE)
        });
        let ao = 0.4 + 0.6 * (solids(self.moment, hit.position + hit.normal).dist).clamp(0.0, 1.0);
        let grain = fbm3(hit.position * 0.8, 4);
        let albedo = Vec3::new(0.10, 0.095, 0.085) * (0.5 + grain);
        let material = Material::matte(albedo, 0.6);
        (
            self.lighting
                .shade_beauty(&material, hit.normal, view, shadow, ao),
            self.lighting.shade_clay(hit.normal, view, shadow, ao),
        )
    }

    /// What a ray sees, through at most `depth` more clear bodies.
    fn radiance(&self, ray: &Ray, hit: Option<&Hit>, depth: u32) -> Vec3 {
        let Some(hit) = hit else {
            return self.room(ray);
        };
        if hit.surface_id == STONE {
            return self.stone_shade(hit, -ray.dir).0;
        }
        if depth == 0 {
            return self.room(ray);
        }
        let m = self.moment;
        let medium = if hit.surface_id == LIQUID {
            ClearMedium::WATER
        } else {
            ClearMedium {
                ior: 1.47,
                absorption: Vec3::new(14.0, 6.0, 9.0),
            }
        };
        let body = |p: Vec3| {
            if hit.surface_id == LIQUID {
                water(m, p)
            } else {
                glass(m, p)
            }
        };
        let normal = gradient(&body, hit.position);
        let split = medium.split(ray.dir, normal);
        let mirrored = Ray::new(hit.position + normal * 0.01, split.reflected);
        let mirror = self.radiance(&mirrored, trace(m, &mirrored).as_ref(), 0);
        let mut beauty = mirror * split.reflectance;
        let Some(mut dir) = split.refracted else {
            return beauty;
        };
        let mut p = hit.position - normal * 0.006;
        let (mut share, mut length) = (1.0 - split.reflectance, 0.0);
        // Walk to the far side of the body, and turn back on total reflection.
        for _ in 0..3 {
            let mut walked = 0.0;
            for _ in 0..200 {
                let d = -body(p + dir * walked);
                if d < 1e-3 {
                    break;
                }
                walked += d.max(3e-3);
            }
            p += dir * walked;
            length += walked;
            let normal = gradient(&body, p);
            let out = medium.split(dir, normal);
            if let Some(refracted) = out.refracted {
                let next = Ray::new(p + normal * 0.012, refracted);
                let seen = self.radiance(&next, trace(m, &next).as_ref(), depth - 1);
                // Absorption is per metre.
                beauty += seen
                    * medium.transmittance(length / 1000.0)
                    * (share * (1.0 - out.reflectance));
                share *= out.reflectance;
            }
            dir = out.reflected;
            p -= normal * 0.006;
            if share < 0.03 {
                break;
            }
        }
        beauty
    }
}

/// Outward normal of the body with the distance `d`.
fn gradient(d: &impl Fn(Vec3) -> f32, p: Vec3) -> Vec3 {
    let e = 4e-3;
    Vec3::new(
        d(p + Vec3::X * e) - d(p - Vec3::X * e),
        d(p + Vec3::Y * e) - d(p - Vec3::Y * e),
        d(p + Vec3::Z * e) - d(p - Vec3::Z * e),
    )
    .normalize_or_zero()
}

impl SceneFrame for StudioFrame<'_> {
    fn trace_primary(&self, ray: &Ray) -> Option<Hit> {
        trace(self.moment, ray)
    }

    fn shade_pair(&self, ray: &Ray, hit: Option<&Hit>) -> (Vec3, f32) {
        let beauty = self.radiance(ray, hit, 3);
        let clay = match hit {
            None => 0.16,
            Some(hit) if hit.surface_id == STONE => self.stone_shade(hit, -ray.dir).1,
            Some(hit) => {
                let grey = self.lighting.shade_clay(hit.normal, -ray.dir, 1.0, 1.0);
                // Glass is a shade darker than the liquid on it.
                if hit.surface_id == GLASS {
                    0.6 * grey
                } else {
                    grey
                }
            }
        };
        (beauty, clay)
    }
}

impl Scene for Studio<'_> {
    fn name(&self) -> &'static str {
        "liquid_threads"
    }

    fn description(&self) -> &'static str {
        "a dripping glass rod and a sticky thread between two rods"
    }

    fn camera(&self, _: f32) -> Camera {
        let target = Vec3::new(-0.3, -3.6, 0.0);
        Camera::look_at(Vec3::new(-0.3, -1.0, 52.0), target, Vec3::Y, 30.0)
    }

    fn prepare_frame(&self, cfg: RenderConfig) -> io::Result<Box<dyn SceneFrame + '_>> {
        let moment = self
            .moments
            .get(cfg.frame as usize)
            .ok_or_else(|| io::Error::other("no such frame"))?;
        Ok(Box::new(StudioFrame {
            lighting: &self.lighting,
            moment,
        }))
    }

    fn trace_primary(&self, ray: &Ray, _: f32) -> Option<Hit> {
        trace(&self.moments[0], ray)
    }

    fn shade_beauty(&self, ray: &Ray, hit: Option<&Hit>, _: f32) -> Vec3 {
        self.still().shade_pair(ray, hit).0
    }

    fn shade_clay(&self, ray: &Ray, hit: Option<&Hit>, _: f32) -> f32 {
        self.still().shade_pair(ray, hit).1
    }
}

impl Studio<'_> {
    fn still(&self) -> StudioFrame<'_> {
        StudioFrame {
            lighting: &self.lighting,
            moment: &self.moments[0],
        }
    }
}

/// Moments of the sequence in seconds from the break of the drop.
const SEQUENCE: [f32; 8] = [-0.06, -0.02, -0.006, 0.004, 0.012, 0.03, 0.08, 0.22];
/// The moment of the single picture.
const STILL: [f32; 1] = [0.004];

fn simulate(offsets: &[f32]) -> Result<Vec<Moment>, &'static str> {
    // A first run finds the break, a second one stops at the wanted moments.
    let mut probe = Drip::new(Liquid::WATER, DRIP_ROD)?;
    let mut broke = 0.0;
    while probe.profiles().all(|p| p.attached_above()) {
        probe.step(2.5e-8, GRAVITY, STEP)?;
        broke += STEP;
        if broke > 20.0 {
            return Err("no drop fell");
        }
    }
    let mut run = Simulation::new(broke - PULL_LEAD)?;
    let mut moments = Vec::with_capacity(offsets.len());
    for offset in offsets {
        while run.time < broke + offset {
            run.step()?;
        }
        println!(
            "moment {}: t = {:.3} s, drop {}, thread pieces {}",
            moments.len(),
            run.time,
            if run.broke() { "off" } else { "hanging" },
            run.thread.profiles().count()
        );
        moments.push(run.moment());
    }
    Ok(moments)
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let mut args = std::env::args().skip(1);
    let mut number = |default: u32| args.next().map_or(Ok(default), |v| v.parse());
    let (width, height, samples) = (number(640)?, number(360)?, number(4)?);
    let out = args.next().map(PathBuf::from);
    let offsets: &[f32] = match args.next().as_deref() {
        None | Some("1") => &STILL,
        Some("8") => &SEQUENCE,
        _ => return Err("FRAMES must be 1 or 8".into()),
    };
    if args.next().is_some() {
        return Err("usage: liquid_threads [WIDTH] [HEIGHT] [SAMPLES] [DIR] [1|8]".into());
    }
    let start = Instant::now();
    let moments = simulate(offsets)?;
    println!("simulation: {:.1} s", start.elapsed().as_secs_f64());
    let scene = Studio {
        lighting: LightingRig {
            sun_dir: Vec3::new(-0.4, 0.75, 0.55).normalize(),
            sun_color: Vec3::new(3.0, 2.85, 2.6),
            sky_zenith: Vec3::new(0.18, 0.26, 0.40),
            sky_horizon: Vec3::new(0.45, 0.52, 0.60),
            ground_bounce: Vec3::new(0.12, 0.11, 0.10),
            fog_density: 0.0,
        },
        moments: &moments,
    };
    if let Some(dir) = &out {
        std::fs::create_dir_all(dir)?;
    }
    let mut passed = true;
    for frame in 0..moments.len() {
        let cfg = RenderConfig {
            width,
            height,
            frame: frame as u32,
            fps: 30,
            samples,
        };
        let start = Instant::now();
        let pair = try_render_dual(&scene, &CpuRayonBackend::new(), cfg)?;
        println!(
            "render {frame} at {width}x{height}, {samples} spp: {:.1} s",
            start.elapsed().as_secs_f64()
        );
        let qa = QaReport::evaluate(scene.name(), cfg.frame, &pair);
        println!("{}", qa.to_json());
        passed &= qa.pass;
        if let Some(dir) = &out {
            let name = if moments.len() == 1 {
                String::new()
            } else {
                format!("_{frame}")
            };
            pair.beauty
                .save_png(dir.join(format!("beauty{name}.png")))?;
            pair.clay.save_png(dir.join(format!("clay{name}.png")))?;
            if frame == 0 {
                qa.save_json(dir.join("qa.json"))?;
            }
        }
    }
    if passed {
        Ok(())
    } else {
        Err("QA failed".into())
    }
}
