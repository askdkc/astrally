//! Draws one picture step by step: a stone ring that stands in still water at dusk. Every
//! stage is an image of the same frame, from the distance field to the finished Beauty.
//! Prints the geometry hash, which must not depend on RAYON_NUM_THREADS.
//!
//! ```bash
//! cargo run --release --example render_stages -- [WIDTH] [HEIGHT] [SAMPLES] [DIR]
//! ```
use std::cell::Cell;
use std::io;
use std::path::PathBuf;
use std::time::Instant;

use symplect3d::backend::CpuRayonBackend;
use symplect3d::camera::Camera;
use symplect3d::color::linear_to_srgb;
use symplect3d::field::{CloudField, WaveField, WaveFrame, WindField};
use symplect3d::glam::{Vec2, Vec3};
use symplect3d::material::{LightingRig, Material};
use symplect3d::math::portable::exp;
use symplect3d::math::{fbm2, fbm3, lerp, smoothstep, Ray};
use symplect3d::qa::QaReport;
use symplect3d::render::{try_render_dual, ImageBuffer, RenderConfig, Scene};
use symplect3d::sdf::{
    estimate_normal, op_smooth_union, sd_sphere, sd_torus_y, soft_shadow, sphere_trace, Hit,
    SdfSample,
};

const STONE: u16 = 1;
const WATER: u16 = 2;

const RING: f32 = 1.5;
const RING_THICKNESS: f32 = 0.155;
/// Center and radius of the boulders at the feet of the ring.
const BOULDERS: [(Vec3, f32); 6] = [
    (Vec3::new(-1.66, -0.12, 0.06), 0.40),
    (Vec3::new(-2.20, -0.14, 0.20), 0.27),
    (Vec3::new(-1.22, -0.13, -0.46), 0.22),
    (Vec3::new(1.62, -0.14, 0.04), 0.36),
    (Vec3::new(2.02, -0.10, -0.38), 0.20),
    (Vec3::new(2.62, -0.13, 0.30), 0.23),
];
const FAR: f32 = 160.0;

struct StoneRing {
    waves: WaveFrame,
    clouds: CloudField,
    wind: WindField,
    lighting: LightingRig,
}

impl StoneRing {
    fn new() -> Self {
        let waves = WaveField {
            amplitude: 0.0026,
            wavelength: 0.9,
            speed: 0.35,
            direction: Vec2::new(0.35, -0.94),
        };
        Self {
            waves: waves.at_time(2.0),
            clouds: CloudField {
                base_altitude: 120.0,
                top_altitude: 250.0,
                coverage: 0.475,
                density_scale: 1.0,
            },
            wind: WindField {
                base_velocity: Vec3::new(2.0, 0.0, 0.4),
                gust_amplitude: 0.0,
                gust_frequency_hz: 0.1,
                turbulence_scale: 0.0,
            },
            lighting: LightingRig {
                sun_dir: Vec3::new(-0.86, 0.36, -0.30).normalize(),
                sun_color: Vec3::new(4.6, 2.3, 1.05),
                sky_zenith: Vec3::new(0.018, 0.034, 0.15),
                sky_horizon: Vec3::new(0.66, 0.235, 0.12),
                ground_bounce: Vec3::new(0.10, 0.08, 0.13),
                fog_density: 0.006,
            },
        }
    }

    /// Ring and boulders, which flow into each other.
    fn stone(&self, p: Vec3) -> f32 {
        // The torus lies in the XZ plane, so swap Y and Z to stand it up.
        let mut dist = sd_torus_y(Vec3::new(p.x, p.z, p.y), RING, RING_THICKNESS);
        for (center, radius) in BOULDERS {
            dist = op_smooth_union(dist, sd_sphere(p - center, radius), 0.16);
        }
        // Weathering near the surface. The factor shortens the steps for the added slope.
        let near = smoothstep(0.5, 0.1, dist);
        if near > 0.0 {
            let rough = (fbm3(p * 3.1, 4) - 0.5) * 0.075 + (fbm3(p * 12.0, 3) - 0.5) * 0.016;
            dist += rough * near;
        }
        dist * 0.8
    }

    fn map(&self, p: Vec3) -> SdfSample {
        let water = SdfSample::new((p.y - self.waves.height(Vec2::new(p.x, p.z))) * 0.9, WATER);
        SdfSample::new(self.stone(p), STONE).union(water)
    }

    fn trace(&self, ray: &Ray, sdf: impl Fn(Vec3) -> SdfSample) -> Option<Hit> {
        // Rays towards the horizon skim the water and need many short steps.
        sphere_trace(ray, 0.02, FAR, 2000, 6e-4, sdf)
    }

    fn shadow(&self, p: Vec3, n: Vec3) -> f32 {
        let start = p + n * 0.012;
        let stone = |q| SdfSample::new(self.stone(q), STONE);
        soft_shadow(start, self.lighting.sun_dir, 0.02, 6.0, 14.0, 200, stone)
    }

    /// How open the surroundings are, from four samples along the normal.
    fn openness(&self, p: Vec3, n: Vec3) -> f32 {
        let mut hidden = 0.0;
        let mut weight = 1.0;
        for i in 1..=4 {
            let h = 0.07 * i as f32;
            hidden += (h - self.map(p + n * h).dist).max(0.0) * weight;
            weight *= 0.7;
        }
        (1.0 - 1.6 * hidden).clamp(0.0, 1.0)
    }

    fn stone_material(&self, p: Vec3) -> Material {
        let grain = fbm3(p * 9.0, 4);
        let bands = fbm3(Vec3::new(p.x * 1.2, p.y * 6.0, p.z * 1.2), 3);
        let base = Vec3::new(0.40, 0.41, 0.44).lerp(Vec3::new(0.19, 0.20, 0.24), bands);
        let mut stone = Material::matte(base * lerp(0.72, 1.22, grain), 0.86);
        // The water has darkened and polished the foot of the stone.
        let wet = smoothstep(0.17, 0.03, p.y + (grain - 0.5) * 0.12);
        stone.albedo *= lerp(1.0, 0.36, wet);
        stone.roughness = lerp(stone.roughness, 0.28, wet);
        stone
    }

    fn stone_light(&self, hit: &Hit, view: Vec3) -> Vec3 {
        let (p, n) = (hit.position, hit.normal);
        let shadow = self.shadow(p, n);
        let light = self.openness(p, n);
        let stone = self.stone_material(p);
        self.lighting.shade_beauty(&stone, n, view, shadow, light)
    }

    /// Sky and clouds, whose light comes from a short march towards the sun.
    fn sky(&self, ray: &Ray) -> Vec3 {
        // The camera sees only the lowest part of the sky, so let dusk fall faster.
        let up = Vec3::new(ray.dir.x, ray.dir.y * 2.6, ray.dir.z).normalize();
        let sky = self.lighting.sample_sky(up);
        if ray.dir.y < 0.015 {
            return sky;
        }
        let density = |p| self.clouds.density(p, &self.wind, 0.0);
        let near = (self.clouds.base_altitude - ray.origin.y) / ray.dir.y;
        let far = ((self.clouds.top_altitude - ray.origin.y) / ray.dir.y).min(near + 900.0);
        let step = (far - near) / 72.0;
        let (mut glow, mut clear) = (Vec3::ZERO, 1.0);
        for i in 0..72 {
            let p = ray.at(near + (i as f32 + 0.5) * step);
            let d = density(p);
            if d <= 0.0 {
                continue;
            }
            let mut thick = 0.0;
            for j in 1..=4 {
                thick += density(p + self.lighting.sun_dir * (9.0 * j as f32)) * 9.0;
            }
            let lit = exp(-thick * 0.16);
            let shade = Vec3::new(0.10, 0.072, 0.16);
            let color = shade + self.lighting.sun_color * (0.22 * lit);
            let stop = 1.0 - exp(-d * step * 0.12);
            glow += color * (clear * stop);
            clear *= 1.0 - stop;
            if clear < 0.01 {
                break;
            }
        }
        // Distant clouds sink into the haze above the horizon.
        let haze = smoothstep(0.02, 0.16, ray.dir.y);
        sky.lerp(sky * clear + glow, haze)
    }

    fn water_light(&self, hit: &Hit, ray: &Ray) -> Vec3 {
        let (p, n) = (hit.position, hit.normal);
        let mut dir = ray.dir.reflect(n);
        dir.y = dir.y.abs().max(1e-3);
        let mirror = Ray::new(p + Vec3::Y * 0.004, dir.normalize());
        let stone = |q| SdfSample::new(self.stone(q), STONE);
        let seen = match sphere_trace(&mirror, 0.02, 12.0, 200, 1e-3, stone) {
            Some(hit) => self.stone_light(&hit, -mirror.dir),
            None => self.sky(&mirror),
        };
        let facing = (-ray.dir).dot(n).clamp(0.0, 1.0);
        let grazing = 1.0 - facing;
        let fresnel = 0.02 + 0.98 * (grazing * grazing) * (grazing * grazing) * grazing;
        let deep = Vec3::new(0.030, 0.040, 0.075);
        let water = deep.lerp(seen, (fresnel * 1.25).min(1.0));

        // A thin line of foam where the water touches the stone.
        let xz = Vec2::new(p.x, p.z);
        let edge = self.stone(p) + (fbm2(xz * 9.0, 3) - 0.5) * 0.10;
        let foam = smoothstep(0.055, 0.0, edge) * smoothstep(0.36, 0.60, fbm2(xz * 26.0, 3));
        let white = Material::matte(Vec3::new(0.78, 0.76, 0.76), 0.9);
        let shadow = self.shadow(p, n);
        let bubbles = self.lighting.shade_beauty(&white, n, -ray.dir, shadow, 1.0);
        water.lerp(bubbles, foam * 0.8)
    }
}

impl Scene for StoneRing {
    fn name(&self) -> &'static str {
        "stone_ring"
    }

    fn description(&self) -> &'static str {
        "Stone ring standing in still water at dusk"
    }

    fn camera(&self, _: f32) -> Camera {
        let position = Vec3::new(0.40, 0.55, -8.2);
        Camera::look_at(position, Vec3::new(0.0, 0.06, 0.0), Vec3::Y, 31.0)
    }

    fn trace_primary(&self, ray: &Ray, _: f32) -> Option<Hit> {
        self.trace(ray, |p| self.map(p))
    }

    fn shade_beauty(&self, ray: &Ray, hit: Option<&Hit>, _: f32) -> Vec3 {
        let Some(hit) = hit else {
            return self.sky(ray);
        };
        let color = if hit.surface_id == WATER {
            self.water_light(hit, ray)
        } else {
            self.stone_light(hit, -ray.dir)
        };
        let rig = &self.lighting;
        rig.apply_aerial_perspective(color, ray.dir, hit.t)
    }

    fn shade_clay(&self, ray: &Ray, hit: Option<&Hit>, _: f32) -> f32 {
        let backdrop = lerp(0.16, 0.045, smoothstep(0.0, 0.26, ray.dir.y));
        let Some(hit) = hit else {
            return backdrop;
        };
        let (p, n) = (hit.position, hit.normal);
        let light = self.openness(p, n);
        let clay = self
            .lighting
            .shade_clay(n, -ray.dir, self.shadow(p, n), light);
        lerp(backdrop, clay, exp(-hit.t * 0.012))
    }
}

/// Colors of the diagrams, in sRGB.
const INK: Vec3 = Vec3::new(0.078, 0.086, 0.114);
const INDIGO: Vec3 = Vec3::new(0.239, 0.243, 0.510);
const EMBER: Vec3 = Vec3::new(0.851, 0.467, 0.184);
const FOAM: Vec3 = Vec3::new(0.961, 0.949, 0.925);

/// Blends the four colors above, from ink at 0 to foam at 1.
fn ramp(x: f32) -> Vec3 {
    let x = x.clamp(0.0, 1.0) * 3.0;
    if x < 1.0 {
        INK.lerp(INDIGO, x)
    } else if x < 2.0 {
        INDIGO.lerp(EMBER, x - 1.0)
    } else {
        EMBER.lerp(FOAM, x - 2.0)
    }
}

/// Averages the sRGB color of 2×2 rays per pixel.
fn paint(
    width: u32,
    height: u32,
    camera: &Camera,
    color: impl Fn(&Ray) -> Vec3 + Sync,
) -> io::Result<ImageBuffer> {
    use symplect3d::backend::ComputeBackend;

    let mut image = ImageBuffer::try_new(width, height)?;
    let mut rows: Vec<_> = image.rgb.chunks_exact_mut(width as usize * 3).collect();
    CpuRayonBackend::new().try_for_each_mut(&mut rows, |y, row| {
        for (x, pixel) in row.chunks_exact_mut(3).enumerate() {
            let mut sum = Vec3::ZERO;
            for jitter in [(0.25, 0.25), (0.75, 0.25), (0.25, 0.75), (0.75, 0.75)] {
                let ray = camera.ray(x as u32, y as u32, width, height, jitter);
                sum += color(&ray).clamp(Vec3::ZERO, Vec3::ONE);
            }
            let bytes = (sum * (255.0 / 4.0)).round().to_array();
            pixel.copy_from_slice(&bytes.map(|v| v as u8));
        }
        Ok::<(), io::Error>(())
    })?;
    Ok(image)
}

/// Colors the distance field where a ray crosses the plane of the ring, with a line for
/// every 0.2 units of distance.
fn slice(scene: &StoneRing, ray: &Ray, pixel: f32) -> Vec3 {
    let p = ray.at(-ray.origin.z / ray.dir.z);
    let dist = scene.map(p).dist;
    if dist < 0.0 {
        return INK.lerp(INDIGO, 0.25);
    }
    let shade = ramp(0.92 - 0.72 * (dist / 1.7).min(1.0).sqrt());
    let to_line = ((dist / 0.2 + 0.5).fract() - 0.5).abs() * 0.2;
    let line = smoothstep(1.6 * pixel, 0.6 * pixel, to_line);
    shade.lerp(FOAM, line * 0.55)
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let number = |i: usize, default: u32| args.get(i).map_or(Ok(default), |s| s.parse());
    let (width, height, samples) = (number(0, 1280)?, number(1, 720)?, number(2, 4)?);
    let dir = PathBuf::from(args.get(3).map_or("out/render_stages", String::as_str));
    std::fs::create_dir_all(&dir)?;

    let scene = StoneRing::new();
    let config = RenderConfig {
        width,
        height,
        frame: 0,
        fps: 30,
        samples,
    };
    let start = Instant::now();
    let output = try_render_dual(&scene, &CpuRayonBackend::new(), config)?;
    let seconds = start.elapsed().as_secs_f64();
    let report = QaReport::evaluate(scene.name(), config.frame, &output);

    let camera = scene.camera(0.0);
    let hit = |ray: &Ray| scene.trace_primary(ray, 0.0);
    // Size of a pixel at the ring.
    let pixel = 2.0 * 8.2 * 0.277 / height as f32;

    let distance = paint(width, height, &camera, |ray| slice(&scene, ray, pixel))?;
    let steps = paint(width, height, &camera, |ray| {
        // sphere_trace asks for the distance once per step, and for the normal at the end.
        let calls = Cell::new(0u32);
        let counted = |p| {
            calls.set(calls.get() + 1);
            scene.map(p)
        };
        let normal = if scene.trace(ray, counted).is_some() {
            4
        } else {
            0
        };
        let steps = (calls.get() - normal) as f32;
        ramp(steps / (steps + 60.0))
    })?;
    let depth = paint(width, height, &camera, |ray| {
        hit(ray).map_or(INK, |h| ramp(1.0 - 0.85 * smoothstep(3.0, 18.0, h.t)))
    })?;
    let normal = paint(width, height, &camera, |ray| {
        hit(ray).map_or(INK, |h| {
            let n = estimate_normal(h.position, 1e-3, &|p| scene.map(p));
            // Point Z at the camera, as normal maps do.
            Vec3::new(n.x, n.y, -n.z) * 0.5 + 0.5
        })
    })?;
    let light = |ray: &Ray| scene.shade_beauty(ray, hit(ray).as_ref(), 0.0);
    let clipped = paint(width, height, &camera, |ray| linear_to_srgb(light(ray)))?;

    for (name, image) in [
        ("1_distance", &distance),
        ("2_steps", &steps),
        ("3_depth", &depth),
        ("4_normal", &normal),
        ("5_clay", &output.clay),
        ("6_light", &clipped),
        ("7_beauty", &output.beauty),
    ] {
        image.save_png(dir.join(name).with_extension("png"))?;
    }
    println!("{}", report.to_json());
    println!("{seconds:.2} s for the pair, images in {}", dir.display());
    if !report.pass {
        return Err("quality check failed".into());
    }
    Ok(())
}
