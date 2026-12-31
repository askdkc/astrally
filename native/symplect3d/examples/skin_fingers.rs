//! Lights four fingers of different skin from the side and renders Beauty and Clay.
//! Light leaks past the terminator of each finger and glows through the webs of skin between
//! them. Prints the build and render times and hashes, which must not depend on
//! RAYON_NUM_THREADS.
//!
//! ```bash
//! cargo run --release --example skin_fingers -- [WIDTH] [HEIGHT] [SAMPLES] [PNG_DIR]
//! ```
use std::path::PathBuf;
use std::time::Instant;

use symplect3d::backend::CpuRayonBackend;
use symplect3d::camera::Camera;
use symplect3d::glam::Vec3;
use symplect3d::material::LightingRig;
use symplect3d::math::{Aabb, Ray};
use symplect3d::qa::QaReport;
use symplect3d::render::{try_render_dual, RenderConfig, Scene};
use symplect3d::sdf::{
    normal_and_curvature, op_smooth_union, path_inside, sd_box, sd_capsule, sphere_trace, Hit,
    SdfSample,
};
use symplect3d::subsurface::{Skin, Subsurface, TranslucentPoint};

/// Radius of the fingers and the distance between them in m.
const RADIUS: f32 = 0.008;
const SPACING: f32 = 0.0225;
const HEIGHTS: [f32; 4] = [0.029, 0.038, 0.034, 0.022];

struct Fingers {
    skins: [Subsurface; 4],
    lighting: LightingRig,
    bounds: Aabb,
}

impl Fingers {
    fn new() -> Result<Self, &'static str> {
        let blushing = Skin {
            plexus_blood: 0.10,
            ..Skin::LIGHT
        };
        let [a, b, c, d] = [Skin::LIGHT, blushing, Skin::MEDIUM, Skin::DARK];
        Ok(Self {
            skins: [
                a.subsurface()?,
                b.subsurface()?,
                c.subsurface()?,
                d.subsurface()?,
            ],
            lighting: LightingRig {
                sun_dir: Vec3::new(-0.80, 0.36, -0.30).normalize(),
                sun_color: Vec3::new(7.0, 6.3, 5.4),
                sky_zenith: Vec3::new(0.16, 0.20, 0.28),
                sky_horizon: Vec3::new(0.42, 0.42, 0.44),
                ground_bounce: Vec3::new(0.30, 0.27, 0.25),
                fog_density: 0.0,
            },
            bounds: Aabb::new(Vec3::new(-0.05, -0.07, -0.02), Vec3::new(0.05, 0.05, 0.02)),
        })
    }

    /// All lengths are in m. The surface ID is the number of the nearest finger.
    fn sdf(&self, p: Vec3) -> SdfSample {
        let mut body = f32::INFINITY;
        let mut nearest = SdfSample::new(f32::INFINITY, 0);
        for (i, top) in HEIGHTS.into_iter().enumerate() {
            let x = (i as f32 - 1.5) * SPACING;
            let (tip, knuckle) = (Vec3::new(x, top, 0.0), Vec3::new(x, top - 0.026, 0.0));
            let palm = Vec3::new(x * 0.94, -0.065, 0.0);
            let upper = sd_capsule(p, tip, knuckle, RADIUS * 0.92);
            let lower = sd_capsule(p, knuckle, palm, RADIUS);
            let finger = op_smooth_union(upper, lower, 0.002);
            nearest = nearest.union(SdfSample::new(finger, i as u16 + 1));
            body = op_smooth_union(body, finger, 0.004);
        }
        // Webs of skin, 2.4 mm thin.
        let web = sd_box(p + Vec3::Y * 0.045, Vec3::new(0.034, 0.0255, 0.0004)) - 0.0008;
        SdfSample::new(op_smooth_union(body, web, 0.005), nearest.surface_id)
    }
}

impl Scene for Fingers {
    fn name(&self) -> &'static str {
        "skin_fingers"
    }

    fn description(&self) -> &'static str {
        "four fingers of different skin in low side light"
    }

    fn camera(&self, _: f32) -> Camera {
        let target = Vec3::new(0.0, 0.001, 0.0);
        Camera::look_at(Vec3::new(-0.05, 0.02, 0.26), target, Vec3::Y, 23.0)
    }

    fn trace_primary(&self, ray: &Ray, _: f32) -> Option<Hit> {
        let (near, far) = self.bounds.intersect(ray, 0.0, 10.0)?;
        sphere_trace(ray, near, far, 128, 2e-5, |p| self.sdf(p))
    }

    fn shade_beauty(&self, ray: &Ray, hit: Option<&Hit>, _: f32) -> Vec3 {
        let Some(hit) = hit else {
            return self.lighting.sample_sky(ray.dir) * 0.25;
        };
        let sdf = |p| self.sdf(p);
        let (normal, curvature) = normal_and_curvature(hit.position, 5e-4, &sdf);
        let point = TranslucentPoint {
            normal,
            curvature,
            thickness: path_inside(hit.position, -normal, 0.03, 2e-4, sdf),
            roughness: 0.42,
            specular: 0.028,
            shadow: 1.0,
            ao: 1.0,
        };
        let skin = &self.skins[usize::from(hit.surface_id - 1)];
        skin.shade(&self.lighting, -ray.dir, &point)
    }

    fn shade_clay(&self, ray: &Ray, hit: Option<&Hit>, _: f32) -> f32 {
        let shade = |hit: &Hit| self.lighting.shade_clay(hit.normal, -ray.dir, 1.0, 1.0);
        hit.map_or(0.30, shade)
    }
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let mut args = std::env::args().skip(1);
    let mut number = |default: u32| args.next().map_or(Ok(default), |v| v.parse());
    let (width, height, samples) = (number(640)?, number(360)?, number(4)?);
    let out = args.next().map(PathBuf::from);
    if args.next().is_some() {
        return Err("usage: skin_fingers [WIDTH] [HEIGHT] [SAMPLES] [PNG_DIR]".into());
    }

    let start = Instant::now();
    let scene = Fingers::new()?;
    let build = start.elapsed().as_secs_f64() * 1e3;
    let cfg = RenderConfig {
        width,
        height,
        frame: 0,
        fps: 30,
        samples,
    };
    let start = Instant::now();
    let pair = try_render_dual(&scene, &CpuRayonBackend::new(), cfg)?;
    let render = start.elapsed().as_secs_f64() * 1e3;
    let qa = QaReport::evaluate(scene.name(), cfg.frame, &pair);
    // Two empty images also agree at 0 px, so check that the fingers are there.
    let covered = pair.geometry.iter().filter(|g| g.surface_id > 0).count();
    println!(
        "tables for 4 skins {build:.1} ms  render {width}x{height} at {samples} spp {render:.1} ms"
    );
    println!("{}", qa.to_json());
    if let Some(dir) = out {
        std::fs::create_dir_all(&dir)?;
        pair.beauty.save_png(dir.join("beauty.png"))?;
        pair.clay.save_png(dir.join("clay.png"))?;
        qa.save_json(dir.join("qa.json"))?;
    }
    if qa.pass && covered > 0 {
        Ok(())
    } else {
        Err(format!("QA failed with {covered} pixels of skin").into())
    }
}
