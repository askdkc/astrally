//! Pours water, mucus and shampoo down three strips of wet skin and renders Beauty and Clay.
//! Prints timings and state hashes, which must not depend on RAYON_NUM_THREADS.
//!
//! ```bash
//! cargo run --release --example shower_film -- [FRAMES] [WIDTH] [HEIGHT] [SAMPLES] [PNG_DIR]
//! ```
use std::path::PathBuf;
use std::time::Instant;

use symplect3d::backend::CpuRayonBackend;
use symplect3d::camera::Camera;
use symplect3d::film::{Drains, Film, FilmStep, Liquid};
use symplect3d::glam::{Vec2, Vec3};
use symplect3d::material::{LightingRig, Material};
use symplect3d::math::portable::{exp, sin};
use symplect3d::math::{fbm2, smoothstep, Aabb, Ray};
use symplect3d::qa::QaReport;
use symplect3d::render::{try_render_dual, RenderConfig, Scene};
use symplect3d::sdf::{soft_shadow, sphere_trace, Hit, SdfSample};
use symplect3d::subsurface::{Skin, Subsurface, TranslucentPoint};

/// Cells of each strip and their size in m.
const COLUMNS: usize = 72;
const ROWS: usize = 144;
const CELL: f32 = 0.5e-3;
/// Width and height of a strip, and the distance between two strips, in m.
const SIZE: Vec2 = Vec2::new(COLUMNS as f32 * CELL, ROWS as f32 * CELL);
const PITCH: f32 = SIZE.x + 0.004;

/// Name, liquid, absorption per m of depth and milky whiteness.
const LIQUIDS: [(&str, Liquid, [f32; 3], f32); 3] = [
    ("water", Liquid::WATER, [12.0, 4.0, 2.0], 0.0),
    ("mucus", Liquid::MUCUS, [60.0, 40.0, 130.0], 0.25),
    ("shampoo", Liquid::SHAMPOO, [420.0, 130.0, 60.0], 0.55),
];

/// Bumps and creases of the skin in m, the same for every strip.
fn relief(p: Vec2) -> f32 {
    let bump = |x: f32, y: f32, r: f32| {
        let height = (1.0 - p.distance_squared(Vec2::new(x, y)) / (r * r)).max(0.0);
        height * height
    };
    let moles = 1.6 * bump(0.017, 0.043, 0.0065) + 1.2 * bump(0.026, 0.024, 0.005);
    1e-3 * (moles + 1.2 * bump(0.008, 0.021, 0.0045) + 0.5 * fbm2(p * 160.0, 3))
}

struct Strips {
    films: Vec<Film>,
    skin: Subsurface,
    lighting: LightingRig,
    bounds: Aabb,
}

impl Strips {
    /// The strip at a world position, and the position in the frame of its patch.
    fn locate(&self, p: Vec3) -> (usize, Vec2) {
        let strip = ((p.x + 1.5 * PITCH) / PITCH).clamp(0.0, 2.0) as usize;
        let left = (strip as f32 - 1.5) * PITCH + 0.5 * (PITCH - SIZE.x);
        (strip, Vec2::new(p.x - left, p.y + 0.5 * SIZE.y))
    }

    /// Height of the wet surface in m. The strips end in grooves.
    fn height(&self, p: Vec3) -> f32 {
        let (strip, q) = self.locate(p);
        let film = self.films[strip].sample(q).0;
        let edge = q.x.min(SIZE.x - q.x);
        relief(q) + film - 0.004 * smoothstep(0.0, -0.0015, edge)
    }

    fn sdf(&self, p: Vec3) -> SdfSample {
        // The films have edges as steep as 60 degrees, so steps must be short.
        SdfSample::new((p.z - self.height(p)) * 0.5, self.locate(p).0 as u16 + 1)
    }

    fn normal(&self, p: Vec3, height: impl Fn(Vec3) -> f32) -> Vec3 {
        let e = 0.25e-3;
        let slope = |d: Vec3| (height(p + d) - height(p - d)) / (2.0 * e);
        Vec3::new(-slope(Vec3::X * e), -slope(Vec3::Y * e), 1.0).normalize()
    }

    fn shadow(&self, p: Vec3, normal: Vec3) -> f32 {
        let start = p + normal * 1e-4;
        let sun = self.lighting.sun_dir;
        soft_shadow(start, sun, 2e-4, 0.025, 12.0, 64, |q| self.sdf(q))
    }
}

impl Scene for Strips {
    fn name(&self) -> &'static str {
        "shower_film"
    }

    fn description(&self) -> &'static str {
        "water, mucus and shampoo running down skin"
    }

    fn camera(&self, _: f32) -> Camera {
        Camera::look_at(Vec3::new(0.0, -0.05, 0.19), Vec3::ZERO, Vec3::Y, 22.0)
    }

    fn trace_primary(&self, ray: &Ray, _: f32) -> Option<Hit> {
        let (near, far) = self.bounds.intersect(ray, 0.0, 10.0)?;
        let mut hit = sphere_trace(ray, near, far, 256, 1e-5, |p| self.sdf(p))?;
        hit.normal = self.normal(hit.position, |p| self.height(p));
        Some(hit)
    }

    fn shade_beauty(&self, ray: &Ray, hit: Option<&Hit>, time: f32) -> Vec3 {
        self.shade_pair(ray, hit, time).0
    }

    fn shade_clay(&self, ray: &Ray, hit: Option<&Hit>, time: f32) -> f32 {
        self.shade_pair(ray, hit, time).1
    }

    fn shade_pair(&self, ray: &Ray, hit: Option<&Hit>, _: f32) -> (Vec3, f32) {
        let Some(hit) = hit else {
            return (self.lighting.sample_sky(ray.dir) * 0.3, 0.30);
        };
        let light = &self.lighting;
        let (strip, q) = self.locate(hit.position);
        let shadow = self.shadow(hit.position, hit.normal);
        let clay = light.shade_clay(hit.normal, -ray.dir, shadow, 1.0);

        // The skin below the liquid keeps its own normal and loses light on the way.
        let depth = self.films[strip].sample(q).0;
        let (_, _, absorption, milk) = LIQUIDS[strip];
        let point = TranslucentPoint {
            normal: self.normal(hit.position, |p| relief(self.locate(p).1)),
            curvature: 20.0,
            thickness: f32::INFINITY,
            roughness: 0.5,
            specular: 0.0,
            shadow,
            ao: 1.0,
        };
        let path = (Vec3::from(absorption) * -2.5 * depth).to_array().map(exp);
        let below = self.skin.shade(light, -ray.dir, &point) * Vec3::from(path);
        // Milky liquids scatter light themselves.
        let cover = milk * (1.0 - exp(-2500.0 * depth));
        let body = Material {
            albedo: Vec3::from(path) * 0.85,
            roughness: 1.0,
            metallic: 0.0,
            specular: 0.0,
        };
        let above = light.shade_beauty(&body, hit.normal, -ray.dir, shadow, 1.0);
        let gloss = Material {
            albedo: Vec3::ZERO,
            roughness: 0.09,
            metallic: 0.0,
            specular: 0.025,
        };
        let shine = light.shade_beauty(&gloss, hit.normal, -ray.dir, shadow, 1.0);
        (below.lerp(above, cover) + shine, clay)
    }
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let mut args = std::env::args().skip(1);
    let mut number = |default: u32| args.next().map_or(Ok(default), |v| v.parse());
    let (frames, width, height) = (number(30)?, number(640)?, number(360)?);
    let samples = number(4)?;
    let out = args.next().map(PathBuf::from);
    if frames == 0 || args.next().is_some() {
        return Err("usage: shower_film [FRAMES] [WIDTH] [HEIGHT] [SAMPLES] [PNG_DIR]".into());
    }

    let backend = CpuRayonBackend::new();
    // The skin leans back by 20 degrees.
    let step = FilmStep {
        gravity: Vec3::new(0.0, -9.22, -3.36),
        ..FilmStep::default()
    };
    let drains = Drains {
        bottom: true,
        ..Drains::default()
    };
    let mut films = Vec::new();
    for (name, liquid, ..) in LIQUIDS {
        let mut film = Film::new(liquid, COLUMNS, ROWS, CELL, drains)?;
        film.set_relief(relief)?;
        film.pour(|_| 0.03e-3)?;
        let mut times = Vec::new();
        for frame in 0..frames {
            // Two jets sway a little and pour for the first second.
            let sway = 0.002 * sin(frame as f32 * 0.4);
            let open = if frame < 30 { 0.022 } else { 0.0 };
            let jets = |p: Vec2| {
                let near = |x: f32, y: f32| {
                    let d = p.distance(Vec2::new(x + sway, y));
                    1.0 - smoothstep(0.002, 0.0045, d)
                };
                open * (near(0.011, 0.060) + near(0.025, 0.064))
            };
            let start = Instant::now();
            film.step_with(&backend, step, jets)?;
            times.push(start.elapsed().as_secs_f64() * 1e3);
        }
        times.sort_by(f64::total_cmp);
        println!(
            "{name:8} {COLUMNS}x{ROWS} cells  {:.2} ms/frame (median, min {:.2})  \
             {:.2} ml  state hash {:016x}",
            times[times.len() / 2],
            times[0],
            film.volume() * 1e6,
            film.state_hash()
        );
        films.push(film);
    }

    let half = Vec3::new(1.5 * PITCH, 0.5 * SIZE.y, 0.0);
    let scene = Strips {
        films,
        skin: Skin::MEDIUM.subsurface()?,
        lighting: LightingRig {
            sun_dir: Vec3::new(-0.42, 0.56, 0.71).normalize(),
            sun_color: Vec3::new(3.6, 3.4, 3.1),
            sky_zenith: Vec3::new(0.42, 0.50, 0.62),
            sky_horizon: Vec3::new(0.62, 0.64, 0.66),
            ground_bounce: Vec3::new(0.30, 0.27, 0.25),
            fog_density: 0.0,
        },
        bounds: Aabb::new(-half - Vec3::Z * 0.005, half + Vec3::Z * 0.012),
    };
    let cfg = RenderConfig {
        width,
        height,
        frame: 0,
        fps: 30,
        samples,
    };
    let start = Instant::now();
    let pair = try_render_dual(&scene, &backend, cfg)?;
    let render = start.elapsed().as_secs_f64() * 1e3;
    let qa = QaReport::evaluate(scene.name(), cfg.frame, &pair);
    println!("render {width}x{height} at {samples} spp {render:.1} ms");
    println!("{}", qa.to_json());
    if let Some(dir) = out {
        std::fs::create_dir_all(&dir)?;
        pair.beauty.save_png(dir.join("beauty.png"))?;
        pair.clay.save_png(dir.join("clay.png"))?;
        qa.save_json(dir.join("qa.json"))?;
    }
    // Two empty images also agree at 0 px, so check that all strips are there.
    let visible = (1..=3).all(|id| pair.geometry.iter().any(|g| g.surface_id == id));
    if qa.pass && visible {
        Ok(())
    } else {
        Err("QA failed or a strip is missing".into())
    }
}
