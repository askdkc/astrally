//! Hangs wool, silk, cotton, nylon and hair from a rail and blows them against a ball in a
//! gusty wind. Prints the median and the fastest time per frame and a hash of the raw state,
//! which must not depend on RAYON_NUM_THREADS. With a directory it also renders the last
//! frame as Beauty and Clay.
//!
//! ```bash
//! cargo run --release --example thread_curtain -- [STRANDS] [FRAMES] [PNG_DIR] [WIDTH] [HEIGHT] [SAMPLES]
//! ```
use std::path::Path;
use std::time::Instant;

use symplect3d::backend::CpuRayonBackend;
use symplect3d::camera::Camera;
use symplect3d::field::WindField;
use symplect3d::glam::Vec3;
use symplect3d::material::{weathered_concrete, LightingRig, Material};
use symplect3d::math::{hash3, portable::tan, Ray};
use symplect3d::qa::QaReport;
use symplect3d::render::{try_render_dual, RenderConfig, Scene};
use symplect3d::sdf::{sd_capsule, sd_sphere, sphere_trace, CapsuleTree, Hit, SdfSample};
use symplect3d::strand::{Fiber, StrandStep, Strands};

/// Name, fiber, color and roughness, from left to right.
const KINDS: [(&str, Fiber, Vec3, f32); 5] = [
    ("wool", Fiber::WOOL, Vec3::new(0.55, 0.07, 0.05), 0.95),
    ("silk", Fiber::SILK, Vec3::new(0.80, 0.50, 0.10), 0.30),
    ("cotton", Fiber::COTTON, Vec3::new(0.78, 0.75, 0.68), 0.85),
    ("nylon", Fiber::NYLON, Vec3::new(0.20, 0.45, 0.60), 0.20),
    ("hair", Fiber::HAIR, Vec3::new(0.07, 0.04, 0.02), 0.35),
];
const WALL: u16 = 1;
const RAIL: u16 = 2;
const BALL: u16 = 3;
/// Surface ID of the first kind of fiber.
const FIRST_FIBER: u16 = 4;
const RAIL_HEIGHT: f32 = 0.52;
/// Width of the curtain in m.
const WIDTH: f32 = 0.5;
/// Position and vertical field of view of the camera.
const EYE: Vec3 = Vec3::new(0.20, 0.40, 0.88);
const FIELD_OF_VIEW: f32 = 34.0;

fn obstacles(p: Vec3) -> SdfSample {
    let ball = sd_sphere(p - Vec3::new(0.02, 0.21, -0.10), 0.085);
    SdfSample::new(p.y.min(p.z + 0.4), WALL).union(SdfSample::new(ball, BALL))
}

/// Hangs strands of random length next to each other in their part of the curtain.
fn hang(fiber: Fiber, count: usize, kind: usize) -> Result<Strands, &'static str> {
    let r = |strand: usize, k| hash3(strand as i32, k, kind as i32) - 0.5;
    let part = WIDTH / KINDS.len() as f32;
    let place = |strand, s| {
        let x = (strand as f32 + 0.5 + 0.4 * r(strand, 0)) / count as f32 + kind as f32;
        Vec3::new(
            x * part - 0.5 * WIDTH,
            RAIL_HEIGHT - s,
            0.008 * r(strand, 1),
        )
    };
    let length = |strand| 0.42 + 0.06 * r(strand, 2);
    let mut strands = Strands::new(count, 49, fiber, length, place)?;
    for strand in 0..count {
        strands.pin(strand, 0);
    }
    Ok(strands)
}

/// The last frame, with one tree of segments per kind of fiber.
struct Curtain {
    trees: Vec<CapsuleTree>,
    lighting: LightingRig,
}

impl Curtain {
    fn new(bundles: &[Strands], height: u32) -> Self {
        // Draw finer fibers one pixel wide, or most rays would miss them.
        let pixel = 2.0 * EYE.z * tan((0.5 * FIELD_OF_VIEW).to_radians()) / height as f32;
        let trees = bundles.iter().map(|strands| {
            let segments: Vec<_> = strands.segments().collect();
            CapsuleTree::new(&segments, 0.5 * strands.fiber().diameter.max(pixel))
        });
        Self {
            trees: trees.collect(),
            lighting: LightingRig {
                sun_dir: Vec3::new(-0.55, 0.62, 0.56).normalize(),
                sun_color: Vec3::new(4.2, 3.8, 3.2),
                sky_zenith: Vec3::new(0.10, 0.13, 0.18),
                sky_horizon: Vec3::new(0.32, 0.33, 0.34),
                ground_bounce: Vec3::new(0.12, 0.11, 0.10),
                fog_density: 0.0,
            },
        }
    }

    fn sample(&self, p: Vec3) -> SdfSample {
        let end = Vec3::new(0.5 * WIDTH + 0.02, RAIL_HEIGHT, 0.0);
        let rail = sd_capsule(p, end * Vec3::new(-1.0, 1.0, 1.0), end, 0.006);
        let solid = obstacles(p).union(SdfSample::new(rail, RAIL));
        (FIRST_FIBER..)
            .zip(&self.trees)
            .fold(solid, |nearest, (id, tree)| {
                let distance = tree.distance_below(p, nearest.dist);
                nearest.union(SdfSample::new(distance, id))
            })
    }

    fn trace(&self, ray: &Ray, far: f32) -> Option<Hit> {
        sphere_trace(ray, 0.0, far, 384, 4e-5, |p| self.sample(p))
    }
}

impl Scene for Curtain {
    fn name(&self) -> &'static str {
        "thread_curtain"
    }

    fn description(&self) -> &'static str {
        "threads of five fibers blown against a ball"
    }

    fn camera(&self, _: f32) -> Camera {
        Camera::look_at(EYE, Vec3::new(0.01, 0.29, 0.0), Vec3::Y, FIELD_OF_VIEW)
    }

    fn trace_primary(&self, ray: &Ray, _: f32) -> Option<Hit> {
        self.trace(ray, 20.0)
    }

    fn shade_beauty(&self, ray: &Ray, hit: Option<&Hit>, time: f32) -> Vec3 {
        self.shade_pair(ray, hit, time).0
    }

    fn shade_clay(&self, ray: &Ray, hit: Option<&Hit>, time: f32) -> f32 {
        self.shade_pair(ray, hit, time).1
    }

    fn shade_pair(&self, ray: &Ray, hit: Option<&Hit>, _: f32) -> (Vec3, f32) {
        let light = &self.lighting;
        let Some(hit) = hit else {
            return (light.sample_sky(ray.dir), 0.30);
        };
        let start = hit.position + hit.normal * 4e-4;
        let lit = hit.normal.dot(light.sun_dir) > 0.0
            && self.trace(&Ray::new(start, light.sun_dir), 4.0).is_none();
        let shadow = if lit { 1.0 } else { 0.0 };
        let clay = light.shade_clay(hit.normal, -ray.dir, shadow, 1.0);
        let material = match hit.surface_id {
            WALL => weathered_concrete(hit.position * 2.0),
            RAIL => Material::matte(Vec3::new(0.20, 0.13, 0.08), 0.5),
            BALL => Material::matte(Vec3::new(0.62, 0.60, 0.56), 0.35),
            id => {
                let (.., color, roughness) = KINDS[usize::from(id - FIRST_FIBER)];
                Material::matte(color, roughness)
            }
        };
        let color = light.shade_beauty(&material, hit.normal, -ray.dir, shadow, 1.0);
        (color, clay)
    }
}

fn render(
    bundles: &[Strands],
    out: &Path,
    cfg: RenderConfig,
) -> Result<(), Box<dyn std::error::Error>> {
    let start = Instant::now();
    let scene = Curtain::new(bundles, cfg.height);
    let pair = try_render_dual(&scene, &CpuRayonBackend::new(), cfg)?;
    let time = start.elapsed().as_secs_f64() * 1e3;
    let qa = QaReport::evaluate(scene.name(), cfg.frame, &pair);
    println!(
        "render {}x{} at {} spp {time:.1} ms",
        cfg.width, cfg.height, cfg.samples
    );
    println!("{}", qa.to_json());
    std::fs::create_dir_all(out)?;
    pair.beauty.save_png(out.join("beauty.png"))?;
    pair.clay.save_png(out.join("clay.png"))?;
    qa.save_json(out.join("qa.json"))?;
    // Two empty images also agree at 0 px, so check that every kind of fiber is there.
    for (id, (name, ..)) in (FIRST_FIBER..).zip(KINDS) {
        if !pair.geometry.iter().any(|g| g.surface_id == id) {
            return Err(format!("no {name} is visible").into());
        }
    }
    if qa.pass {
        Ok(())
    } else {
        Err("QA failed".into())
    }
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let args: Vec<_> = std::env::args().skip(1).collect();
    let number = |i: usize, default: u32| args.get(i).map_or(Ok(default), |v| v.parse());
    let (count, frames) = (number(0, 200)? as usize, number(1, 45)?);
    if args.len() > 6 || count < KINDS.len() || frames == 0 {
        return Err(
            "usage: thread_curtain [STRANDS] [FRAMES] [PNG_DIR] [WIDTH] [HEIGHT] [SAMPLES], \
             with 5 or more strands"
                .into(),
        );
    }

    let backend = CpuRayonBackend::new();
    let wind = WindField {
        base_velocity: Vec3::new(0.10, 0.0, -0.55),
        gust_amplitude: 0.35,
        gust_frequency_hz: 0.6,
        turbulence_scale: 3.0,
    };
    let mut bundles = Vec::new();
    for (kind, (name, fiber, ..)) in KINDS.into_iter().enumerate() {
        let count = (count + kind) / KINDS.len();
        let mut strands = hang(fiber, count, kind)?;
        let mut times = Vec::new();
        for frame in 0..frames {
            let start = Instant::now();
            let t = frame as f32 / 30.0;
            strands.step_with(&backend, StrandStep::default(), wind.at_time(t), obstacles)?;
            times.push(start.elapsed().as_secs_f64() * 1e3);
        }
        times.sort_by(f64::total_cmp);
        println!(
            "{name:<6} {count} strands  median {:7.3} ms  min {:7.3} ms  state {:016x}",
            (times[(times.len() - 1) / 2] + times[times.len() / 2]) * 0.5,
            times[0],
            strands.state_hash()
        );
        bundles.push(strands);
    }
    if let Some(out) = args.get(2) {
        let cfg = RenderConfig {
            width: number(3, 640)?,
            height: number(4, 360)?,
            frame: frames - 1,
            fps: 30,
            samples: number(5, 4)?,
        };
        render(&bundles, Path::new(out), cfg)?;
    }
    Ok(())
}
