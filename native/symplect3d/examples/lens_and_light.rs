//! Glass marbles and lamps at night, traced once without and once with a lens. All other
//! pictures come from the linear radiance of these two: tone curves, bloom, the buffers for
//! compositing and the files with more than 8 bits.
//! Prints the geometry hash, which must not depend on RAYON_NUM_THREADS.
//!
//! ```bash
//! cargo run --release --example lens_and_light -- [WIDTH] [HEIGHT] [SAMPLES] [DIR]
//! ```
use std::io;
use std::path::PathBuf;
use std::time::Instant;

use symplect3d::backend::CpuRayonBackend;
use symplect3d::camera::{Camera, Lens};
use symplect3d::color::ToneMapper;
use symplect3d::glam::Vec3;
use symplect3d::hdr::{AovBuffers, HdrImage, Png16};
use symplect3d::material::{LightingRig, Material};
use symplect3d::math::{lerp, smoothstep, Ray};
use symplect3d::post::{bloom, BloomConfig, ExposureSettings};
use symplect3d::qa::{HdrQaReport, QaReport};
use symplect3d::render::{
    try_render_layers, ImageBuffer, RenderConfig, RenderLayers, RenderOptions, Scene,
};
use symplect3d::sdf::Hit;

const FLOOR: u16 = 1;
/// Surface of the first ball. The others follow in their order.
const BALL: u16 = 2;
/// Depth of the row of marbles in the middle, in m from the camera.
const MIDDLE: f32 = 3.0;

#[derive(Clone, Copy)]
struct Ball {
    center: Vec3,
    radius: f32,
    albedo: Vec3,
    /// Radiance of its own.
    glow: Vec3,
}

struct NightTable {
    balls: Vec<Ball>,
    lighting: LightingRig,
}

impl NightTable {
    fn new() -> Self {
        let ball = |x: f32, z: f32, radius: f32, albedo: Vec3, glow: Vec3| Ball {
            center: Vec3::new(x, radius, z),
            radius,
            albedo,
            glow,
        };
        let marble = |x, z, radius, albedo| ball(x, z, radius, albedo, Vec3::ZERO);
        let lamp = |x, z, radius, glow| ball(x, z, radius, Vec3::splat(0.02), glow);
        let mut balls = vec![
            // Before the focus.
            marble(-0.42, 1.75, 0.13, Vec3::new(0.70, 0.12, 0.08)),
            lamp(0.40, 1.60, 0.05, Vec3::new(9.0, 5.0, 1.6)),
            // In focus: marbles between lamps in red, green, blue and white.
            marble(-0.20, 0.10, 0.16, Vec3::splat(0.75)),
            marble(0.22, 0.05, 0.16, Vec3::new(0.10, 0.28, 0.62)),
            lamp(-0.86, 0.0, 0.11, Vec3::new(12.0, 0.25, 0.12)),
            lamp(-0.52, 0.0, 0.11, Vec3::new(0.25, 10.0, 0.3)),
            lamp(0.56, 0.0, 0.11, Vec3::new(0.25, 0.5, 14.0)),
            lamp(0.90, 0.0, 0.11, Vec3::splat(12.0)),
        ];
        // Small lamps far behind it, which turn into discs.
        for i in 0..11 {
            let side = i as f32 - 5.0;
            let warm = i % 3 != 1;
            let glow = match warm {
                true => Vec3::new(40.0, 19.0, 6.0),
                false => Vec3::new(8.0, 18.0, 34.0),
            };
            let mut small = lamp(side * 0.62, -5.5 - (i % 4) as f32, 0.035, glow);
            small.center.y = 0.85 + 0.34 * ((i * 7) % 5) as f32 / 4.0;
            balls.push(small);
        }
        Self {
            balls,
            lighting: LightingRig {
                sun_dir: Vec3::new(-0.45, 0.80, 0.42).normalize(),
                sun_color: Vec3::new(0.34, 0.42, 0.62),
                sky_zenith: Vec3::new(0.020, 0.028, 0.055),
                sky_horizon: Vec3::new(0.050, 0.042, 0.060),
                ground_bounce: Vec3::new(0.020, 0.018, 0.018),
                fog_density: 0.0,
            },
        }
    }

    /// The first ball along the ray and the distance to it.
    fn ball(&self, ray: &Ray) -> Option<(usize, f32)> {
        let hit = |(i, ball): (usize, &Ball)| {
            let to = ball.center - ray.origin;
            let along = to.dot(ray.dir);
            let square = ball.radius * ball.radius - (to - ray.dir * along).length_squared();
            let t = along - square.max(0.0).sqrt();
            (square > 0.0 && t > 1e-3).then_some((i, t))
        };
        let hits = self.balls.iter().enumerate().filter_map(hit);
        hits.min_by(|a, b| a.1.total_cmp(&b.1))
    }

    fn shadow(&self, p: Vec3, n: Vec3) -> f32 {
        let origin = p + n * 1e-3;
        let ray = Ray {
            origin,
            dir: self.lighting.sun_dir,
        };
        f32::from(self.ball(&ray).is_none())
    }

    /// How open the hemisphere over a point is, from the size of the balls in it.
    fn openness(&self, p: Vec3, n: Vec3) -> f32 {
        let mut open = 1.0;
        for ball in &self.balls {
            let to = ball.center - p;
            let square = to.length_squared();
            // The ball that the point lies on covers nothing.
            if square > ball.radius * ball.radius * 1.02 {
                let up = (to.dot(n) / square.sqrt()).max(0.0);
                open *= 1.0 - up * ball.radius * ball.radius / square;
            }
        }
        open
    }

    fn color(&self, hit: &Hit) -> Vec3 {
        if let Some(ball) = hit.surface_id.checked_sub(BALL) {
            return self.balls[usize::from(ball)].albedo;
        }
        let tile = |x: f32| (x / 0.25).floor() as i32;
        let odd = (tile(hit.position.x) + tile(hit.position.z)) & 1 == 1;
        Vec3::splat(if odd { 0.34 } else { 0.07 })
    }

    /// Light that arrives from the lamps, each as if from its center.
    fn lamps(&self, p: Vec3, n: Vec3) -> Vec3 {
        let mut light = Vec3::ZERO;
        for ball in &self.balls {
            let to = ball.center - p;
            let square = to.length_squared().max(ball.radius * ball.radius);
            let facing = (to.dot(n) / square.sqrt()).max(0.0);
            light += ball.glow * (facing * ball.radius * ball.radius / square);
        }
        light
    }
}

impl Scene for NightTable {
    fn name(&self) -> &'static str {
        "night_table"
    }

    fn description(&self) -> &'static str {
        "Marbles and lamps on a table at night"
    }

    fn camera(&self, _: f32) -> Camera {
        let position = Vec3::new(0.0, 0.52, MIDDLE);
        Camera::look_at(position, Vec3::new(0.0, 0.30, 0.0), Vec3::Y, 34.0)
    }

    fn trace_primary(&self, ray: &Ray, _: f32) -> Option<Hit> {
        let floor = -ray.origin.y / ray.dir.y;
        let floor = (floor > 0.0 && floor < 40.0).then_some(floor);
        match self.ball(ray) {
            Some((i, t)) if floor.is_none_or(|floor| t < floor) => {
                let position = ray.at(t);
                Some(Hit {
                    t,
                    position,
                    normal: (position - self.balls[i].center).normalize(),
                    surface_id: BALL + i as u16,
                })
            }
            _ => floor.map(|t| Hit {
                t,
                position: ray.at(t),
                normal: Vec3::Y,
                surface_id: FLOOR,
            }),
        }
    }

    fn shade_beauty(&self, ray: &Ray, hit: Option<&Hit>, _: f32) -> Vec3 {
        let sky = Vec3::new(0.012, 0.014, 0.028);
        let Some(hit) = hit else {
            return sky;
        };
        let (p, n) = (hit.position, hit.normal);
        let glow = match hit.surface_id.checked_sub(BALL) {
            Some(ball) => self.balls[usize::from(ball)].glow,
            None => Vec3::ZERO,
        };
        let color = self.color(hit);
        let material = Material::matte(color, 0.35);
        let (shadow, open) = (self.shadow(p, n), self.openness(p, n));
        let rig = &self.lighting;
        let light = rig.shade_beauty(&material, n, -ray.dir, shadow, open);
        let light = light + color * self.lamps(p, n) + glow;
        light.lerp(sky, smoothstep(4.0, 30.0, hit.t))
    }

    fn shade_clay(&self, ray: &Ray, hit: Option<&Hit>, _: f32) -> f32 {
        let Some(hit) = hit else {
            return 0.05;
        };
        let (p, n) = (hit.position, hit.normal);
        let (shadow, open) = (self.shadow(p, n), self.openness(p, n));
        let clay = self.lighting.shade_clay(n, -ray.dir, shadow, open);
        lerp(clay, 0.05, smoothstep(4.0, 30.0, hit.t))
    }

    fn albedo(&self, hit: &Hit, _: f32) -> Option<Vec3> {
        Some(self.color(hit))
    }
}

/// A picture of numbers from 0 to 1.
fn paint(aovs: &AovBuffers, color: impl Fn(usize) -> Vec3) -> io::Result<ImageBuffer> {
    let mut image = ImageBuffer::try_new(aovs.width, aovs.height)?;
    for (i, pixel) in image.rgb.chunks_exact_mut(3).enumerate() {
        let bytes = (color(i).clamp(Vec3::ZERO, Vec3::ONE) * 255.0).round();
        pixel.copy_from_slice(&bytes.to_array().map(|v| v as u8));
    }
    Ok(image)
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let number = |i: usize, default: u32| args.get(i).map_or(Ok(default), |s| s.parse());
    let (width, height, samples) = (number(0, 1280)?, number(1, 720)?, number(2, 64)?);
    let dir = PathBuf::from(args.get(3).map_or("out/lens_and_light", String::as_str));
    std::fs::create_dir_all(&dir)?;

    let scene = NightTable::new();
    let backend = CpuRayonBackend::new();
    let config = RenderConfig {
        width,
        height,
        frame: 0,
        fps: 30,
        samples,
    };
    // The marbles stand 3 m away. A lens of 50 mm at f/0.7 has an opening of 71 mm.
    let lens = Lens::from_f_stop(50.0, 0.7)
        .focused_at(scene.camera(0.0).depth_of(Vec3::new(0.0, 0.11, 0.1)))
        .with_blades(6, 0.2);
    let start = Instant::now();
    let render = |options: RenderOptions| -> Result<RenderLayers, Box<dyn std::error::Error>> {
        let layers = try_render_layers(&scene, &backend, config, options.hdr().aovs())?;
        let report = QaReport::evaluate(scene.name(), config.frame, &layers.pair);
        println!("{}", report.to_json());
        // The limit for white pixels in that report is made for the Legacy curve.
        if report.geometry_parity_mismatch_px != 0 || report.clay_max_chroma_diff != 0 {
            return Err("quality check failed".into());
        }
        Ok(layers)
    };
    let sharp = render(RenderOptions::default())?;
    let blurred = render(RenderOptions::default().lens(lens).lens_every_sample())?;
    let seconds = start.elapsed().as_secs_f64();

    let linear = |layers: &RenderLayers| layers.beauty_hdr.clone().ok_or("no radiance");
    let (sharp_light, light) = (linear(&sharp)?, linear(&blurred)?);
    let exposure = ExposureSettings::NEUTRAL.brighter(0.5);
    let with_bloom = |image: &HdrImage| -> io::Result<HdrImage> {
        bloom(&image.expose(exposure)?, &backend, &BloomConfig::default())
    };
    let glow = with_bloom(&light)?;
    let png = |name: &str, image: &ImageBuffer| image.save_png(dir.join(name));
    let develop = |name: &str, image: &HdrImage, tone| -> io::Result<()> {
        png(name, &image.tone_map(tone, config.frame, (0, 0))?)
    };
    develop(
        "1_legacy.png",
        &sharp_light.expose(exposure)?,
        ToneMapper::Legacy,
    )?;
    develop("2_agx.png", &sharp_light.expose(exposure)?, ToneMapper::Agx)?;
    develop(
        "3_agx_punchy.png",
        &sharp_light.expose(exposure)?,
        ToneMapper::AgxPunchy,
    )?;
    develop("4_lens.png", &light.expose(exposure)?, ToneMapper::Agx)?;
    develop("5_lens_bloom.png", &glow, ToneMapper::Agx)?;
    png("6_clay.png", &blurred.pair.clay)?;

    let clay = blurred.clay_hdr.as_ref().ok_or("no Clay")?;
    let report = HdrQaReport::evaluate(&light, clay, Some(exposure), ToneMapper::Agx);
    println!("{report:?}");
    if !report.pass {
        return Err("quality check failed".into());
    }

    let aovs = sharp.aovs.as_ref().ok_or("no buffers")?;
    // The square root spreads the dark colors like the sRGB curve.
    let root = |c: Vec3| Vec3::new(c.x.sqrt(), c.y.sqrt(), c.z.sqrt());
    png("7_albedo.png", &paint(aovs, |i| root(aovs.albedo[i]))?)?;
    png(
        "8_normal.png",
        &paint(aovs, |i| aovs.normal[i] * 0.5 + 0.5)?,
    )?;
    let near = |depth: f32| if depth > 0.0 { 1.0 / depth } else { 0.0 };
    png(
        "9_depth.png",
        &paint(aovs, |i| Vec3::splat(near(aovs.depth[i])))?,
    )?;
    let noise = blurred.aovs.as_ref().ok_or("no buffers")?;
    png(
        "10_noise.png",
        &paint(noise, |i| {
            Vec3::splat((noise.variance[i] / samples as f32).sqrt() * 4.0)
        })?,
    )?;

    glow.save_exr(dir.join("light.exr"))?;
    glow.save_hdr(dir.join("light.hdr"))?;
    glow.save_png16(dir.join("light_pq.png"), Png16::Rec2020Pq { white: 203.0 })?;
    aovs.save_exr(dir.join("buffers.exr"))?;
    println!("{seconds:.2} s for two pairs, files in {}", dir.display());
    Ok(())
}
