//! A slug crawls over a wet stone and leaves a glossy trail. Renders Beauty and Clay frames
//! at 30 fps and prints the speed and a state hash, which must not depend on
//! RAYON_NUM_THREADS.
//!
//! ```bash
//! cargo run --release --example garden_slug -- [FRAMES] [WIDTH] [HEIGHT] [SAMPLES] [PNG_DIR]
//! ```
use std::path::PathBuf;
use std::time::Instant;

use symplect3d::backend::CpuRayonBackend;
use symplect3d::camera::Camera;
use symplect3d::film::{Drains, Film, Liquid};
use symplect3d::glam::{Vec2, Vec3};
use symplect3d::material::{wet_sand_material, AerialPerspective, LightingRig, Material};
use symplect3d::math::portable::sin;
use symplect3d::math::{fbm2, fbm3, smoothstep, Aabb, Ray};
use symplect3d::qa::QaReport;
use symplect3d::render::{try_render_dual, RenderConfig, Scene};
use symplect3d::sdf::{
    normal_and_curvature, path_inside, soft_shadow, sphere_trace, Hit, SdfSample,
};
use symplect3d::slug::{Slug, SlugBody, SlugParams, TrailPatch};
use symplect3d::subsurface::{Layer, Subsurface, TranslucentPoint};

/// Seconds that the slug has crawled before the first frame, so that a trail lies behind it.
const HEAD_START: u32 = 175;
const FPS: u32 = 30;
/// The film that holds the trail: corner, cells and cell size in m.
const ORIGIN: Vec2 = Vec2::new(-0.27, -0.04);
const COLUMNS: usize = 720;
const ROWS: usize = 200;
const CELL: f32 = 0.4e-3;
/// Bound of the slope of the stone.
const MAX_SLOPE: f32 = 0.6;
const STONE: u16 = 1;
const SKIN: u16 = 2;

/// Height of the wet stone in m at world `x` and `z`.
fn ground(p: Vec2) -> f32 {
    0.0022 * fbm2(p * 55.0, 3)
}

fn heading(distance: f32) -> f32 {
    0.22 * sin(55.0 * (distance - 0.0915))
}

struct Garden<'a> {
    body: SlugBody<fn(Vec2) -> f32>,
    film: &'a Film,
    tissue: &'a Subsurface,
    lighting: LightingRig,
    bounds: Aabb,
}

impl Garden<'_> {
    fn sdf(&self, p: Vec3) -> SdfSample {
        let stone = (p.y - ground(Vec2::new(p.x, p.z))) * 0.75;
        SdfSample::new(stone, STONE).union_bounded(self.body.lower_bound(p), || {
            SdfSample::new(self.body.distance(p), SKIN)
        })
    }

    /// Height in m of the grooves and warts of the skin, in body coordinates, so that they
    /// crawl along with the slug.
    fn wrinkles(&self, p: Vec3) -> f32 {
        let c = self.body.coordinates(p);
        // Long grooves run along the back. The mantle in the middle is grained finely.
        let mantle = smoothstep(0.030, 0.034, c.x) * (1.0 - smoothstep(0.047, 0.050, c.x));
        let groove = fbm3(Vec3::new(c.x * 260.0, c.y * 1500.0, c.z * 1500.0), 2);
        let grain = fbm3(c * 1900.0, 2);
        let ridged = 1.0 - (2.0 * groove - 1.0).abs();
        2.6e-4 * ridged * (1.0 - mantle) + 1.2e-4 * grain * mantle
    }

    fn skin(&self, ray: &Ray, hit: &Hit, shadow: f32) -> Vec3 {
        let field = |p: Vec3| SdfSample::new(self.body.distance(p), SKIN);
        let (normal, curvature) = normal_and_curvature(hit.position, 3e-4, &field);
        let e = 1.2e-4;
        let slope = Vec3::from_array([Vec3::X, Vec3::Y, Vec3::Z].map(|axis| {
            self.wrinkles(hit.position + axis * e) - self.wrinkles(hit.position - axis * e)
        })) / (2.0 * e);
        let tangent = slope - normal * slope.dot(normal);
        let bumped = (normal - tangent * 0.8).normalize_or(normal);
        let c = self.body.coordinates(hit.position);
        let point = TranslucentPoint {
            normal: bumped,
            curvature: curvature.clamp(-600.0, 600.0),
            thickness: path_inside(hit.position, -normal, 0.012, 2e-4, field),
            roughness: 0.16,
            specular: 0.035,
            shadow,
            ao: 0.55 + 0.45 * smoothstep(0.0, 0.004, c.z),
        };
        let color = self.tissue.shade(&self.lighting, -ray.dir, &point);
        // Dark mottles and flank stripes, a pale sole and black eyes.
        let mottle = smoothstep(0.56, 0.70, fbm3(c * 620.0, 3));
        let stripe = 1.0 - smoothstep(0.0004, 0.0012, (c.y.abs() - 0.0042).abs());
        let eye = smoothstep(0.0100, 0.0106, c.z);
        let sole = 1.0 - smoothstep(0.0004, 0.0018, c.z);
        let tint = Vec3::ONE
            .lerp(Vec3::new(0.45, 0.36, 0.30), mottle.max(0.7 * stripe))
            .lerp(Vec3::new(0.85, 0.85, 0.80), sole)
            .lerp(Vec3::splat(0.06), eye);
        // The mucus on top keeps its white glint over dark skin.
        let gloss = Material {
            albedo: Vec3::ZERO,
            roughness: 0.16,
            metallic: 0.0,
            specular: 0.035,
        };
        let shine = self
            .lighting
            .shade_beauty(&gloss, bumped, -ray.dir, shadow, 1.0);
        let seen = self.reflected_stone(ray, hit.position, bumped, &gloss, shadow);
        (color - shine).max(Vec3::ZERO) * tint + (shine + seen).max(Vec3::ZERO)
    }

    /// Change to the mirror reflection of the skin where the reflected ray runs into the
    /// stone. The lighting rig mirrors the sky in every direction, which draws a bright line
    /// along the underside of the rim of the foot, where the skin in truth mirrors the stone.
    fn reflected_stone(
        &self,
        ray: &Ray,
        position: Vec3,
        normal: Vec3,
        gloss: &Material,
        shadow: f32,
    ) -> Vec3 {
        let mirrored = ray.dir.reflect(normal);
        let downward = smoothstep(0.0, 0.1, -mirrored.y);
        if downward == 0.0 {
            return Vec3::ZERO;
        }
        // A black material without sun leaves only the mirrored sky.
        let sky = self
            .lighting
            .shade_beauty(gloss, normal, -ray.dir, 0.0, 1.0);
        let height = (position.y - ground(Vec2::new(position.x, position.z))).max(0.0);
        let t = (height / -mirrored.y).min(0.05);
        let mut point = position + mirrored * t;
        point.y = ground(Vec2::new(point.x, point.z));
        let stone = self.stone(
            &Ray::new(position, mirrored),
            &Hit {
                t,
                position: point,
                normal: Vec3::Y,
                surface_id: STONE,
            },
            shadow,
            self.occlusion(point, Vec3::Y),
        );
        let share = sky / self.lighting.sample_sky(mirrored).max(Vec3::splat(1e-3));
        (share * stone - sky) * downward
    }

    /// Share of the sky that the body leaves to the stone at `position`.
    fn occlusion(&self, position: Vec3, normal: Vec3) -> f32 {
        let above = position + normal * 0.003;
        0.3 + 0.7 * smoothstep(0.0, 0.003, self.body.distance(above))
    }

    fn stone(&self, ray: &Ray, hit: &Hit, shadow: f32, ao: f32) -> Vec3 {
        let p = hit.position;
        let light = &self.lighting;
        let speckle = fbm3(p * 900.0, 3);
        let moss = smoothstep(0.52, 0.68, fbm3(p * 85.0, 4));
        let stone = Vec3::new(0.055, 0.052, 0.048) * (0.4 + 1.2 * speckle)
            + Vec3::splat(0.12) * smoothstep(0.72, 0.82, fbm3(p * 420.0, 2));
        let green = Vec3::new(0.05, 0.11, 0.015) * (0.4 + 1.5 * fbm3(p * 1500.0, 2));
        let albedo = stone.lerp(green, moss);
        let q = Vec2::new(p.x, p.z) - ORIGIN;
        let trail = smoothstep(0.5e-6, 7e-6, self.film.sample(q).0);
        let wet = Material {
            albedo,
            ..wet_sand_material(p, 0.8)
        };
        let base = light.shade_beauty(&wet, hit.normal, -ray.dir, shadow, ao);
        if trail == 0.0 {
            return base;
        }
        // Mucus darkens and smooths the stone below it and mirrors the sky. It dries in
        // patches and ripples, which breaks the reflection up.
        let ripple = |p: Vec3| fbm3(p * 700.0, 3);
        let e = 2e-4;
        let slope = Vec3::new(
            ripple(p + Vec3::X * e) - ripple(p - Vec3::X * e),
            0.0,
            ripple(p + Vec3::Z * e) - ripple(p - Vec3::Z * e),
        ) / (2.0 * e);
        let smooth = (Vec3::Y + 0.25 * (hit.normal - Vec3::Y) - slope * 3e-4).normalize();
        let slime = Material {
            albedo: Vec3::ZERO,
            roughness: 0.10,
            metallic: 0.0,
            specular: 0.12,
        };
        let shine = light.shade_beauty(&slime, smooth, -ray.dir, shadow, 1.0);
        let mirror = light.sample_sky(ray.dir.reflect(smooth));
        let patchy = smoothstep(0.30, 0.70, fbm3(p * 260.0, 3));
        base * (1.0 - 0.25 * trail) + (shine + mirror * (0.03 + 0.12 * patchy)) * trail
    }
}

impl Scene for Garden<'_> {
    fn name(&self) -> &'static str {
        "garden_slug"
    }

    fn description(&self) -> &'static str {
        "a slug crawling over a wet stone"
    }

    fn camera(&self, _: f32) -> Camera {
        Camera::look_at(
            Vec3::new(0.030, 0.040, 0.066),
            Vec3::new(-0.033, 0.002, 0.0),
            Vec3::Y,
            33.0,
        )
    }

    fn trace_primary(&self, ray: &Ray, _: f32) -> Option<Hit> {
        let (near, far) = self.bounds.intersect(ray, 0.0, 2.0)?;
        // The rim of the foot reports about a fifth of the true distance, so a coarse
        // tolerance would count rays that pass a pixel outside it as hits.
        sphere_trace(ray, near, far, 4096, 2e-6, |p| self.sdf(p))
    }

    fn shade_beauty(&self, ray: &Ray, hit: Option<&Hit>, time: f32) -> Vec3 {
        self.shade_pair(ray, hit, time).0
    }

    fn shade_clay(&self, ray: &Ray, hit: Option<&Hit>, time: f32) -> f32 {
        self.shade_pair(ray, hit, time).1
    }

    fn shade_pair(&self, ray: &Ray, hit: Option<&Hit>, _: f32) -> (Vec3, f32) {
        let light = &self.lighting;
        let haze = AerialPerspective::horizon(3.0);
        let Some(hit) = hit else {
            return (light.sample_sky(ray.dir) * haze.tint, 0.30);
        };
        let start = hit.position + hit.normal * 1.5e-4;
        let shadow = soft_shadow(start, light.sun_dir, 2e-4, 0.05, 10.0, 80, |p| self.sdf(p));
        // The body hides part of the sky from the stone under its edge.
        let ao = if hit.surface_id == STONE {
            self.occlusion(hit.position, hit.normal)
        } else {
            1.0
        };
        let clay = light.shade_clay(hit.normal, -ray.dir, shadow, ao);
        let color = if hit.surface_id == SKIN {
            self.skin(ray, hit, shadow.max(0.35))
        } else {
            self.stone(ray, hit, shadow, ao)
        };
        // Haze only beyond the slug, so that it keeps its colors.
        let color = light
            .apply_aerial_perspective_with(&haze, color, ray.dir, (hit.t - 0.3).max(0.0))
            .unwrap_or(color);
        (color, clay)
    }
}

/// Slime-covered brown tissue.
fn tissue() -> Result<Subsurface, &'static str> {
    let stack = |absorption| {
        [[Layer {
            thickness: 1.0,
            absorption,
            scattering: 2500.0,
        }]]
    };
    Subsurface::new([&stack(70.0), &stack(380.0), &stack(1500.0)])
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let mut args = std::env::args().skip(1);
    let mut number = |default: u32| args.next().map_or(Ok(default), |v| v.parse());
    let (frames, width, height) = (number(1)?, number(960)?, number(540)?);
    let samples = number(4)?;
    let out = args.next().map(PathBuf::from);
    if frames == 0 || args.next().is_some() {
        return Err("usage: garden_slug [FRAMES] [WIDTH] [HEIGHT] [SAMPLES] [PNG_DIR]".into());
    }

    let backend = CpuRayonBackend::new();
    let params = SlugParams::GARDEN;
    let dt = 1.0 / FPS as f32;
    let mut slug = Slug::new(params, Vec2::new(-0.1595, 0.0027), ground, heading)?;
    let mut patch = TrailPatch::new(ORIGIN, COLUMNS, ROWS, CELL)?;
    let mut film = Film::new(Liquid::MUCUS, COLUMNS, ROWS, CELL, Drains::default())?;
    for _ in 0..HEAD_START * FPS {
        patch.add(&slug.step(dt, ground, heading)?)?;
    }
    film.pour(|p| patch.thickness(p))?;

    let tissue = tissue()?;
    let lighting = LightingRig {
        sun_dir: Vec3::new(-0.46, 0.62, -0.34).normalize(),
        sun_color: Vec3::new(3.9, 3.6, 3.1),
        sky_zenith: Vec3::new(0.50, 0.62, 0.78),
        sky_horizon: Vec3::new(0.55, 0.62, 0.58),
        ground_bounce: Vec3::new(0.20, 0.22, 0.14),
        fog_density: 0.0,
    };
    if let Some(dir) = &out {
        std::fs::create_dir_all(dir)?;
    }
    let start = slug.distance();
    for frame in 0..frames {
        if frame > 0 {
            patch.clear();
            patch.add(&slug.step(dt, ground, heading)?)?;
            film.pour(|p| patch.thickness(p))?;
        }
        let scene = Garden {
            body: slug.body(ground as fn(Vec2) -> f32, MAX_SLOPE)?,
            film: &film,
            tissue: &tissue,
            lighting,
            bounds: Aabb::new(Vec3::new(-0.6, -0.001, -0.7), Vec3::new(0.3, 0.02, 0.2)),
        };
        let cfg = RenderConfig {
            width,
            height,
            frame,
            fps: FPS,
            samples,
        };
        let clock = Instant::now();
        let pair = try_render_dual(&scene, &backend, cfg)?;
        let render = clock.elapsed().as_secs_f64() * 1e3;
        let qa = QaReport::evaluate(scene.name(), frame, &pair);
        println!(
            "frame {frame:4}  render {render:.0} ms  head {:.3} mm",
            slug.distance() * 1e3
        );
        // Two empty images also agree at 0 px, so check that the slug is there.
        if !(qa.pass && pair.geometry.iter().any(|g| g.surface_id == SKIN)) {
            return Err(format!("QA failed or the slug is missing: {}", qa.to_json()).into());
        }
        if let Some(dir) = &out {
            pair.beauty
                .save_png(dir.join(format!("beauty_{frame:04}.png")))?;
            pair.clay
                .save_png(dir.join(format!("clay_{frame:04}.png")))?;
            if frame == 0 {
                qa.save_json(dir.join("qa.json"))?;
            }
        }
    }
    let seconds = f64::from(frames - 1) * f64::from(dt);
    let speed = if seconds > 0.0 {
        (slug.distance() - start) / seconds
    } else {
        slug.speed()
    };
    let secreted = slug.secreted();
    println!(
        "speed {:.3} mm/s  mucus {:.2} µl, {:.2} µl on the film  head bits {:016x}  \
         film hash {:016x}",
        speed * 1e3,
        secreted * 1e9,
        film.volume() * 1e9,
        slug.distance().to_bits(),
        film.state_hash()
    );
    Ok(())
}
