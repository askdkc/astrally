//! Motion blur from one moment per sample: discs in the wind and a spinning wheel, seen by a
//! still camera with a 180 degree shutter at 30 fps. Prints the error of each method against
//! 64 evenly spaced moments. With a directory it also writes `motion_blur.png`:
//!
//! ```text
//! no blur, 4 spp          | random time per ray, 4 spp
//! moment per sample, 4 spp | moment per sample, 16 spp
//! ```
//!
//! ```bash
//! cargo run --release --example motion_blur -- [PNG_DIR]
//! ```
use std::io;
use std::num::NonZeroU32;
use std::path::Path;

use symplect3d::backend::CpuRayonBackend;
use symplect3d::camera::Camera;
use symplect3d::glam::{Vec2, Vec3};
use symplect3d::math::portable::{cos, sin};
use symplect3d::math::{hash3, Ray};
use symplect3d::render::{
    try_render_with, ImageBuffer, RenderConfig, RenderOptions, SampleId, Scene, SceneFrame,
};
use symplect3d::sdf::Hit;

const DISCS: i32 = 40;
const WHEEL: u16 = 100;
const CFG: RenderConfig = RenderConfig {
    width: 640,
    height: 360,
    frame: 12,
    fps: 30,
    samples: 4,
};
/// Exposure of the 180 degree shutter in seconds.
const EXPOSURE: f32 = 1.0 / 60.0;

/// Discs of 5 cm that move at 5 to 10 m/s, in front of a wheel that turns 4 times a second.
#[derive(Clone, Copy)]
struct Wind;

impl Wind {
    fn hit(ray: &Ray, time: f32) -> Option<Hit> {
        let dt = time - CFG.time_sec();
        let at = |z: f32| {
            let t = (z - ray.origin.z) / ray.dir.z;
            (t, ray.at(t))
        };
        let hit = |t, position, surface_id| Hit {
            t,
            position,
            normal: Vec3::NEG_Z,
            surface_id,
        };
        let discs = (0..DISCS).filter_map(|i| {
            let r = |k| hash3(i, k, 1);
            let heading = Vec3::new(1.0, 0.8 * (r(1) - 0.5), 0.0).normalize();
            let velocity = heading * (5.0 + 5.0 * r(2));
            let start = Vec3::new(1.6 * r(3) - 0.8, 0.8 * r(4) - 0.4, 1.0 + 0.002 * i as f32);
            let center = start + velocity * dt;
            let (t, p) = at(center.z);
            (p.distance(center) < 0.025).then(|| hit(t, p, 1 + i as u16))
        });
        let wheel = {
            let (t, p) = at(1.2);
            let angle = 8.0 * std::f32::consts::PI * time;
            let (s, c) = (sin(angle), cos(angle));
            let q = Vec2::new(p.x + 0.42, p.y + 0.1);
            let q = Vec2::new(c * q.x + s * q.y, c * q.y - s * q.x).abs();
            let blade = q.min_element() < 0.025 && q.max_element() < 0.3;
            blade.then(|| hit(t, p, WHEEL))
        };
        discs.chain(wheel).min_by(|a, b| a.t.total_cmp(&b.t))
    }

    fn color(ray: &Ray, hit: Option<&Hit>) -> Vec3 {
        match hit {
            None => Vec3::new(0.05, 0.08, 0.16).lerp(Vec3::new(0.3, 0.22, 0.18), -ray.dir.y + 0.4),
            Some(h) if h.surface_id == WHEEL => Vec3::new(0.9, 0.9, 0.85),
            Some(h) => {
                let r = hash3(i32::from(h.surface_id), 0, 2);
                Vec3::new(1.2, 0.12 + 0.7 * r, 0.04)
            }
        }
    }
}

impl Scene for Wind {
    fn name(&self) -> &'static str {
        "wind"
    }
    fn description(&self) -> &'static str {
        "discs in the wind and a spinning wheel"
    }
    fn camera(&self, _: f32) -> Camera {
        Camera::look_at(Vec3::ZERO, Vec3::Z, Vec3::Y, 45.0)
    }
    fn trace_primary(&self, ray: &Ray, time: f32) -> Option<Hit> {
        Self::hit(ray, time)
    }
    fn shade_beauty(&self, ray: &Ray, hit: Option<&Hit>, _: f32) -> Vec3 {
        Self::color(ray, hit)
    }
    fn shade_clay(&self, _: &Ray, hit: Option<&Hit>, _: f32) -> f32 {
        hit.map_or(0.1, |_| 0.8)
    }
}

/// [Wind] with a time of its own for every ray, as a fraction of the exposure.
struct TimePerRay(fn(SampleId) -> f32);

impl Scene for TimePerRay {
    fn name(&self) -> &'static str {
        "time_per_ray"
    }
    fn description(&self) -> &'static str {
        "the same scene at a chosen time per ray"
    }
    fn camera(&self, time: f32) -> Camera {
        Wind.camera(time)
    }
    fn prepare_frame(&self, _: RenderConfig) -> io::Result<Box<dyn SceneFrame + '_>> {
        Ok(Box::new(self))
    }
    fn trace_primary(&self, ray: &Ray, time: f32) -> Option<Hit> {
        Wind::hit(ray, time)
    }
    fn shade_beauty(&self, ray: &Ray, hit: Option<&Hit>, _: f32) -> Vec3 {
        Wind::color(ray, hit)
    }
    fn shade_clay(&self, ray: &Ray, hit: Option<&Hit>, time: f32) -> f32 {
        Wind.shade_clay(ray, hit, time)
    }
}

impl SceneFrame for &TimePerRay {
    fn trace_primary(&self, ray: &Ray) -> Option<Hit> {
        Wind::hit(ray, CFG.time_sec())
    }
    fn trace_samples(&self, rays: &[Ray], ids: &[SampleId], hits: &mut [Option<Hit>]) {
        for ((ray, &id), hit) in rays.iter().zip(ids).zip(hits) {
            *hit = Wind::hit(ray, CFG.time_sec() + (self.0)(id) * EXPOSURE);
        }
    }
    fn shade_pair(&self, ray: &Ray, hit: Option<&Hit>) -> (Vec3, f32) {
        Wind.shade_pair(ray, hit, CFG.time_sec())
    }
}

fn render(scene: &dyn Scene, samples: u32, options: RenderOptions) -> io::Result<ImageBuffer> {
    let cfg = RenderConfig { samples, ..CFG };
    Ok(try_render_with(scene, &CpuRayonBackend, cfg, options)?.beauty)
}

/// Root mean square difference in code values, over the pixels that `moving` marks.
fn rms(image: &ImageBuffer, reference: &ImageBuffer, moving: &[bool]) -> f64 {
    let pixels = image.rgb.chunks_exact(3).zip(reference.rgb.chunks_exact(3));
    let (mut sum, mut count) = (0.0, 0);
    for ((a, b), _) in pixels.zip(moving).filter(|(_, &m)| m) {
        for (&a, &b) in a.iter().zip(b) {
            let d = f64::from(a) - f64::from(b);
            sum += d * d;
            count += 1;
        }
    }
    (sum / f64::from(count.max(1))).sqrt()
}

fn main() -> io::Result<()> {
    let blur = RenderOptions::default().shutter(NonZeroU32::new(2).unwrap_or(NonZeroU32::MIN));
    // 64 evenly spaced moments, in an order that differs from pixel to pixel.
    let reference = render(
        &TimePerRay(|id| ((37 * id.sample + 17 * id.x + 5 * id.y) % 64) as f32 / 64.0),
        64,
        RenderOptions::default(),
    )?;
    let random = TimePerRay(|id| hash3(id.x as i32, id.y as i32, id.sample as i32));
    let sharp = render(&Wind, 4, RenderOptions::default())?;
    // Pixels where the exposure differs from the still picture by more than the dither.
    let still = render(&Wind, 64, RenderOptions::default())?;
    let moving: Vec<bool> = still
        .rgb
        .chunks_exact(3)
        .zip(reference.rgb.chunks_exact(3))
        .map(|(a, b)| a.iter().zip(b).any(|(a, b)| a.abs_diff(*b) > 2))
        .collect();

    let panels = [
        ("no blur, 4 spp", sharp),
        (
            "random time per ray, 4 spp",
            render(&random, 4, RenderOptions::default())?,
        ),
        ("moment per sample, 4 spp", render(&Wind, 4, blur)?),
        ("moment per sample, 16 spp", render(&Wind, 16, blur)?),
    ];
    for (name, image) in &panels {
        println!(
            "{name:<27} RMS error {:6.2} where things move",
            rms(image, &reference, &moving)
        );
    }

    if let Some(dir) = std::env::args_os().nth(1) {
        let (width, height) = (CFG.width as usize * 3, CFG.height as usize);
        let mut sheet = ImageBuffer::try_new(CFG.width * 2, CFG.height * 2)?;
        for (i, (_, image)) in panels.iter().enumerate() {
            for (y, row) in image.rgb.chunks_exact(width).enumerate() {
                let start = (i / 2 * height + y) * width * 2 + i % 2 * width;
                sheet.rgb[start..start + width].copy_from_slice(row);
            }
        }
        std::fs::create_dir_all(&dir)?;
        sheet.save_png(Path::new(&dir).join("motion_blur.png"))?;
    }
    Ok(())
}
