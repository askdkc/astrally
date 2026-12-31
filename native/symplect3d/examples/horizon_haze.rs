//! A grey plane that runs to the horizon, with the default haze and with
//! [AerialPerspective::horizon].
//!
//! `cargo run --release --example horizon_haze -- [WIDTH] [HEIGHT] [PNG_DIR]`
//!
//! Prints the mean colour of the rows on both sides of the horizon and fails if the
//! horizon haze leaves a step of one level or more.

use std::path::PathBuf;

use symplect3d::backend::CpuRayonBackend;
use symplect3d::camera::Camera;
use symplect3d::glam::Vec3;
use symplect3d::material::{AerialPerspective, LightingRig, Material};
use symplect3d::math::Ray;
use symplect3d::render::{try_render_dual, RenderConfig, Scene};
use symplect3d::sdf::Hit;

/// Height of the eye above the plane in m.
const EYE: f32 = 2.0;

struct Plane {
    lighting: LightingRig,
    /// The new haze, or none for [LightingRig::apply_aerial_perspective].
    haze: Option<AerialPerspective>,
}

impl Scene for Plane {
    fn name(&self) -> &'static str {
        "horizon_haze"
    }

    fn description(&self) -> &'static str {
        "a grey plane under a plain sky"
    }

    fn camera(&self, _: f32) -> Camera {
        let eye = Vec3::Y * EYE;
        Camera::look_at(eye, eye + Vec3::Z, Vec3::Y, 40.0)
    }

    fn trace_primary(&self, ray: &Ray, _: f32) -> Option<Hit> {
        (ray.dir.y < 0.0).then(|| {
            let t = -ray.origin.y / ray.dir.y;
            Hit {
                t,
                position: ray.at(t),
                normal: Vec3::Y,
                surface_id: 1,
            }
        })
    }

    fn shade_beauty(&self, ray: &Ray, hit: Option<&Hit>, _: f32) -> Vec3 {
        let light = &self.lighting;
        let Some(hit) = hit else {
            return light.sample_sky(ray.dir);
        };
        let grey = Material::matte(Vec3::splat(0.3), 0.9);
        let color = light.shade_beauty(&grey, hit.normal, -ray.dir, 1.0, 1.0);
        match &self.haze {
            Some(haze) => light
                .apply_aerial_perspective_with(haze, color, ray.dir, hit.t)
                .unwrap_or(color),
            None => light.apply_aerial_perspective(color, ray.dir, hit.t),
        }
    }

    fn shade_clay(&self, ray: &Ray, hit: Option<&Hit>, _: f32) -> f32 {
        let shade = |hit: &Hit| self.lighting.shade_clay(hit.normal, -ray.dir, 1.0, 1.0);
        hit.map_or(0.30, shade)
    }
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let mut args = std::env::args().skip(1);
    let mut number = |default: u32| args.next().map_or(Ok(default), |v| v.parse());
    let (width, height) = (number(640)?, number(360)?);
    let out = args.next().map(PathBuf::from);
    if args.next().is_some() || height < 4 {
        return Err("usage: horizon_haze [WIDTH] [HEIGHT of 4 or more] [PNG_DIR]".into());
    }
    let cfg = RenderConfig {
        width,
        height,
        frame: 0,
        fps: 30,
        samples: 4,
    };
    let lighting = LightingRig {
        sun_dir: Vec3::new(-0.6, 0.5, 0.6).normalize(),
        sun_color: Vec3::ZERO,
        sky_zenith: Vec3::new(0.30, 0.42, 0.62),
        sky_horizon: Vec3::new(0.66, 0.70, 0.74),
        ground_bounce: Vec3::new(0.24, 0.26, 0.30),
        fog_density: 0.02,
    };
    let mut step = 0.0;
    for (name, haze) in [
        ("default", None),
        (
            "horizon",
            Some(AerialPerspective::horizon(lighting.fog_density)),
        ),
    ] {
        let scene = Plane { lighting, haze };
        let pair = try_render_dual(&scene, &CpuRayonBackend::new(), cfg)?;
        // The mean over a row removes the dither.
        let row = |y: u32| {
            let width = width as usize;
            let bytes = &pair.beauty.rgb[y as usize * width * 3..][..width * 3];
            let mut sum = [0u64; 3];
            for pixel in bytes.chunks_exact(3) {
                for (sum, &byte) in sum.iter_mut().zip(pixel) {
                    *sum += u64::from(byte);
                }
            }
            sum.map(|sum| sum as f64 / width as f64)
        };
        // The last row of sky and the first row of ground.
        let (sky, ground) = (row(height / 2 - 1), row(height / 2));
        step = (0..3)
            .map(|c| (sky[c] - ground[c]).abs())
            .fold(0.0, f64::max);
        println!("{name:8} sky {sky:.1?}  ground {ground:.1?}  step {step:.2}");
        if let Some(dir) = &out {
            std::fs::create_dir_all(dir)?;
            pair.beauty.save_png(dir.join(format!("{name}.png")))?;
        }
    }
    if step < 1.0 {
        Ok(())
    } else {
        Err(format!("a step of {step:.2} levels at the horizon").into())
    }
}
