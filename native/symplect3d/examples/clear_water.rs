//! Renders a shallow pool as Beauty and Clay: rocks and two posts below wavy clear water
//! that runs out on a sand bank, with the caustics on the floor. The water surface is the
//! primary hit, and Beauty follows the refracted and mirrored rays beyond it. Clay shows the
//! surface as opaque grey, so that the waves can be inspected. With `DIR`, a third image,
//! `clay_behind.png`, shows in Clay what the refracted ray meets below the surface.
//! Prints the timings and the QA report.
//!
//! ```bash
//! cargo run --release --example clear_water -- [WIDTH] [HEIGHT] [SAMPLES] [DIR]
//! ```
use std::io;
use std::path::PathBuf;
use std::time::Instant;

use symplect3d::backend::CpuRayonBackend;
use symplect3d::camera::Camera;
use symplect3d::caustics::{caustics, FloorGrid};
use symplect3d::glam::{Vec2, Vec3};
use symplect3d::material::{LightingRig, Material};
use symplect3d::math::portable::{cos, sin};
use symplect3d::math::{fbm2, fbm3, smoothstep, Aabb, Ray};
use symplect3d::qa::QaReport;
use symplect3d::refraction::ClearMedium;
use symplect3d::render::{
    try_render_layers, RenderConfig, RenderOptions, SampleId, Scene, SceneFrame,
};
use symplect3d::sdf::{
    op_smooth_union, sd_capsule, sd_sphere, soft_shadow, sphere_trace, Hit, SdfSample,
};

const WATER: ClearMedium = ClearMedium::WATER;
const SAND: u16 = 1;
const ROCK: u16 = 2;
const POST: u16 = 3;
const SURFACE: u16 = 4;

/// The floor under the caustics, 6 mm cells.
const GRID: FloorGrid = FloorGrid {
    origin: Vec2::new(-2.4, -2.7),
    cell: 0.006,
    nx: 800,
    nz: 700,
};

/// Ripples of the surface. Their directions step by the golden angle and their wave numbers
/// share no common period, so the net of light does not repeat as a grid.
const WAVES: u32 = 16;

/// Height and slope of the water, whose mean level is 0.
fn water(p: Vec2, time: f32) -> (f32, Vec2) {
    let (mut height, mut slope) = (0.0, Vec2::ZERO);
    let mut k = 9.0_f32;
    for i in 0..WAVES {
        let angle = i as f32 * 2.399_963;
        let dir = Vec2::new(cos(angle), sin(angle));
        // Each wave focuses about as much as the others.
        let amplitude = 0.85 / (k * k);
        // Deep water: the frequency is the root of g k.
        let a = k * dir.dot(p) - (9.81 * k).sqrt() * time + (i * i) as f32 * 1.7;
        height += amplitude * cos(a);
        slope -= dir * (amplitude * k * sin(a));
        k *= 1.117;
    }
    (height, slope)
}

/// Sand that falls toward the camera and leaves the water at the upper left.
fn floor(p: Vec2) -> f32 {
    let bank = smoothstep(0.25, 2.1, -p.y - 0.45 * p.x);
    let ripple = 0.006 * sin(31.0 * p.x + 9.0 * p.y + 4.0 * fbm2(p * 2.0, 3));
    -0.42 + 0.56 * bank + 0.05 * (fbm2(p * 1.3, 3) - 0.5) + ripple
}

/// Rocks and posts.
fn objects(p: Vec3) -> SdfSample {
    let rock = |centre: Vec3, r: f32| sd_sphere(p - centre, r);
    let mut stones = op_smooth_union(
        rock(Vec3::new(0.48, -0.33, 0.10), 0.19),
        rock(Vec3::new(0.66, -0.39, 0.26), 0.14),
        0.06,
    )
    .min(rock(Vec3::new(-0.72, -0.37, 0.38), 0.13))
    .min(rock(Vec3::new(-0.20, -0.42, 0.55), 0.09))
    // One rock that breaks the surface.
    .min(rock(Vec3::new(0.95, -0.12, -0.55), 0.2));
    if stones < 0.05 {
        stones += 0.03 * (fbm3(p * 14.0, 3) - 0.5);
    }
    // A slanted post through the surface shows the bend, and one lies under water.
    let post = sd_capsule(
        p,
        Vec3::new(-0.05, -0.50, 0.05),
        Vec3::new(-0.50, 0.48, -0.05),
        0.035,
    )
    .min(sd_capsule(
        p,
        Vec3::new(-0.55, -0.27, 0.72),
        Vec3::new(0.30, -0.31, -0.45),
        0.028,
    ));
    SdfSample::new(stones * 0.8, ROCK).union(SdfSample::new(post, POST))
}

fn solids(p: Vec3) -> SdfSample {
    let sand = (p.y - floor(Vec2::new(p.x, p.z))) * 0.7;
    SdfSample::new(sand, SAND).union(objects(p))
}

fn trace_solids(ray: &Ray) -> Option<Hit> {
    let bounds = Aabb::new(Vec3::new(-9.0, -0.8, -9.0), Vec3::new(9.0, 0.8, 5.0));
    let (near, far) = bounds.intersect(ray, 0.0, 20.0)?;
    sphere_trace(ray, near, far, 500, 2e-4, solids)
}

struct Pool {
    lighting: LightingRig,
}

impl Pool {
    fn new() -> Self {
        Self {
            lighting: LightingRig {
                sun_dir: Vec3::new(-0.45, 0.78, 0.35).normalize(),
                sun_color: Vec3::new(3.6, 3.35, 2.9),
                sky_zenith: Vec3::new(0.16, 0.32, 0.66),
                sky_horizon: Vec3::new(0.62, 0.72, 0.84),
                ground_bounce: Vec3::new(0.22, 0.19, 0.14),
                fog_density: 0.0,
            },
        }
    }
}

struct PoolFrame<'a> {
    pool: &'a Pool,
    time: f32,
    /// Sunlight on the floor relative to that below flat water. Empty counts as 1.
    light: Vec<f32>,
    /// Direction toward the sun below flat water.
    sun_below: Vec3,
}

/// Albedo of a solid and its grey for the Clay pass.
fn albedo(hit: &Hit) -> Vec3 {
    let p = hit.position;
    match hit.surface_id {
        SAND => {
            let grain = fbm2(Vec2::new(p.x, p.z) * 70.0, 3);
            let patch = fbm2(Vec2::new(p.x, p.z) * 3.0, 3);
            let dry = Vec3::new(0.66, 0.55, 0.36) * (0.75 + 0.5 * grain) * (0.85 + 0.3 * patch);
            // Wet sand above the water line is darker.
            dry * (0.55 + 0.45 * smoothstep(0.008, 0.045, p.y))
        }
        ROCK => {
            let moss = smoothstep(0.42, 0.68, fbm3(p * 11.0, 4));
            Vec3::new(0.21, 0.19, 0.17).lerp(Vec3::new(0.07, 0.11, 0.04), moss)
                * (0.7 + 0.6 * fbm3(p * 40.0, 2))
        }
        _ => {
            // Painted rings make the bend of a post easy to follow.
            if sin(p.y * 70.0 + p.x * 20.0) > 0.0 {
                Vec3::new(0.60, 0.08, 0.04)
            } else {
                Vec3::new(0.72, 0.68, 0.58)
            }
        }
    }
}

impl PoolFrame<'_> {
    /// The map at a point of the floor, bilinear between cell centres.
    fn caustic(&self, p: Vec2) -> f32 {
        let q = (p - GRID.origin) / GRID.cell - 0.5;
        let inside = q.cmpge(Vec2::ZERO).all()
            && q.cmplt(Vec2::new((GRID.nx - 1) as f32, (GRID.nz - 1) as f32))
                .all();
        if !inside || self.light.is_empty() {
            return 1.0;
        }
        let (ix, iz) = (q.x as usize, q.y as usize);
        let f = q - Vec2::new(ix as f32, iz as f32);
        let at = |x: usize, z: usize| self.light[z * GRID.nx + x];
        let near = at(ix, iz) + (at(ix + 1, iz) - at(ix, iz)) * f.x;
        let far = at(ix, iz + 1) + (at(ix + 1, iz + 1) - at(ix, iz + 1)) * f.x;
        near + (far - near) * f.y
    }

    fn occlusion(p: Vec3, normal: Vec3) -> f32 {
        let open = solids(p + normal * 0.04).dist / 0.03;
        0.35 + 0.65 * open.clamp(0.0, 1.0)
    }

    fn shadow(origin: Vec3, dir: Vec3, far: f32) -> f32 {
        soft_shadow(origin, dir, 0.008, far, 24.0, 96, solids)
    }

    /// Beauty radiance and Clay grey of a solid in the air.
    fn in_air(&self, hit: &Hit, view: Vec3) -> (Vec3, f32) {
        let light = &self.pool.lighting;
        let start = hit.position + hit.normal * 2e-3;
        let shadow = Self::shadow(start, light.sun_dir, 2.5);
        let ao = Self::occlusion(hit.position, hit.normal);
        let material = Material::matte(albedo(hit), 0.85);
        (
            light.shade_beauty(&material, hit.normal, view, shadow, ao),
            light.shade_clay(hit.normal, view, shadow, ao),
        )
    }

    /// Radiance and Clay grey inside the water, before it leaves through the surface.
    fn below_water(&self, ray: &Ray) -> (Vec3, f32) {
        let light = &self.pool.lighting;
        let Some(hit) = trace_solids(ray) else {
            // The open water far away, lit from above.
            return (Vec3::new(0.02, 0.10, 0.12), 0.2);
        };
        let p = hit.position;
        let depth = (water(Vec2::new(p.x, p.z), self.time).0 - p.y).max(0.0);
        // The way of the sunlight from the surface to this point.
        let to_sun = self.sun_below;
        let way = depth / to_sun.y;
        let mut shadow = Self::shadow(p + hit.normal * 2e-3, to_sun, way.max(0.01));
        if shadow > 0.0 {
            shadow *= Self::shadow(p + to_sun * way, light.sun_dir, 1.5);
        }
        // Where the sunlight that reaches this point would meet the floor.
        let mut on_floor = Vec2::new(p.x, p.z);
        for _ in 0..3 {
            let drop = (p.y - floor(on_floor)).max(0.0) / to_sun.y;
            on_floor = Vec2::new(p.x, p.z) - Vec2::new(to_sun.x, to_sun.z) * drop;
        }
        let focus = self.caustic(on_floor);

        // Irradiance below flat water: what passes the surface, per horizontal area, then
        // spread over the surface of the hit.
        let enter = 1.0 - WATER.split(-light.sun_dir, Vec3::Y).reflectance;
        let facing = hit.normal.dot(to_sun).max(0.0) / to_sun.y;
        let sun = light.sun_color
            * (enter * light.sun_dir.y * facing * shadow * focus)
            * WATER.transmittance(way);
        let ao = Self::occlusion(p, hit.normal);
        let sky = light.sky_horizon.lerp(light.sky_zenith, 0.6)
            * ((0.6 + 0.4 * hit.normal.y) * ao)
            * WATER.transmittance(depth);
        let beauty = albedo(&hit) * (sun / std::f32::consts::PI + sky * 0.45);
        // Clay keeps the shape, the shadows and the net of light, without colour.
        let clay = 0.46 * (0.62 * facing * shadow * focus + 0.3 * ao);
        (beauty * WATER.transmittance(hit.t), clay)
    }

    /// The water surface: the mirrored sky and solids and what comes from below in Beauty,
    /// an opaque grey in Clay.
    fn surface(&self, ray: &Ray, hit: &Hit) -> (Vec3, f32) {
        let light = &self.pool.lighting;
        let split = WATER.split(ray.dir, hit.normal);
        let mirrored = Ray::new(hit.position + hit.normal * 1e-3, split.reflected);
        let mirror = match trace_solids(&mirrored) {
            Some(seen) => self.in_air(&seen, -mirrored.dir).0,
            None => light.sample_sky(mirrored.dir),
        };
        let below = split.refracted.map_or(Vec3::ZERO, |dir| {
            self.below_water(&Ray::new(hit.position + dir * 1e-3, dir))
                .0
        });
        let r = split.reflectance;
        let beauty = mirror * r + below * (1.0 - r) / (WATER.ior * WATER.ior);
        // The normal stands in for the view, so that the grey follows from the normal alone.
        let clay = light.shade_clay(hit.normal, hit.normal, 1.0, 1.0);
        (beauty, clay)
    }
}

impl SceneFrame for PoolFrame<'_> {
    fn trace_primary(&self, ray: &Ray) -> Option<Hit> {
        let solid = trace_solids(ray);
        if ray.dir.y >= 0.0 {
            return solid;
        }
        // Newton steps on the height field, from the mean level.
        let mut t = -ray.origin.y / ray.dir.y;
        for _ in 0..4 {
            let p = ray.at(t);
            let (height, slope) = water(Vec2::new(p.x, p.z), self.time);
            let rate = ray.dir.y - slope.dot(Vec2::new(ray.dir.x, ray.dir.z));
            t -= (p.y - height) / rate.min(-0.05);
        }
        let p = ray.at(t);
        let (_, slope) = water(Vec2::new(p.x, p.z), self.time);
        // Where the ground is above the water, the solid is nearer.
        if t > 0.0 && t < 20.0 && solid.is_none_or(|s| t < s.t) {
            return Some(Hit {
                t,
                position: p,
                normal: Vec3::new(-slope.x, 1.0, -slope.y).normalize(),
                surface_id: SURFACE,
            });
        }
        solid
    }

    fn shade_pair(&self, ray: &Ray, hit: Option<&Hit>) -> (Vec3, f32) {
        match hit {
            None => (self.pool.lighting.sample_sky(ray.dir), 0.55),
            Some(hit) if hit.surface_id == SURFACE => self.surface(ray, hit),
            Some(hit) => self.in_air(hit, -ray.dir),
        }
    }

    fn shade_clay_behind(&self, ray: &Ray, hit: &Hit, _: SampleId) -> Option<f32> {
        if hit.surface_id != SURFACE {
            return None;
        }
        // The Clay below the water alone, without the surface.
        let dir = WATER.split(ray.dir, hit.normal).refracted?;
        Some(
            self.below_water(&Ray::new(hit.position + dir * 1e-3, dir))
                .1,
        )
    }
}

impl Scene for Pool {
    fn name(&self) -> &'static str {
        "clear_water"
    }

    fn description(&self) -> &'static str {
        "rocks and posts below clear water with caustics"
    }

    fn camera(&self, _: f32) -> Camera {
        let target = Vec3::new(0.0, -0.22, -0.08);
        Camera::look_at(Vec3::new(0.05, 1.35, 1.85), target, Vec3::Y, 36.0)
    }

    fn prepare_frame(&self, cfg: RenderConfig) -> io::Result<Box<dyn SceneFrame + '_>> {
        let time = cfg.time_sec();
        let start = Instant::now();
        let light = caustics(
            GRID,
            self.lighting.sun_dir,
            WATER.ior,
            |p| water(p, time),
            floor,
            &CpuRayonBackend::new(),
        )
        .map_err(io::Error::other)?;
        println!("caustics: {:.0} ms", start.elapsed().as_secs_f64() * 1e3);
        let sun_below = -WATER
            .split(-self.lighting.sun_dir, Vec3::Y)
            .refracted
            .ok_or_else(|| io::Error::other("no sunlight enters the water"))?;
        Ok(Box::new(PoolFrame {
            pool: self,
            time,
            light,
            sun_below,
        }))
    }

    // The renderer takes the frame above. These serve callers that trace single rays, without
    // caustics.
    fn trace_primary(&self, ray: &Ray, time: f32) -> Option<Hit> {
        self.still_frame(time).trace_primary(ray)
    }

    fn shade_beauty(&self, ray: &Ray, hit: Option<&Hit>, time: f32) -> Vec3 {
        self.still_frame(time).shade_pair(ray, hit).0
    }

    fn shade_clay(&self, ray: &Ray, hit: Option<&Hit>, time: f32) -> f32 {
        self.still_frame(time).shade_pair(ray, hit).1
    }
}

impl Pool {
    fn still_frame(&self, time: f32) -> PoolFrame<'_> {
        PoolFrame {
            pool: self,
            time,
            light: Vec::new(),
            sun_below: -WATER
                .split(-self.lighting.sun_dir, Vec3::Y)
                .refracted
                .unwrap_or(Vec3::NEG_Y),
        }
    }
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let mut args = std::env::args().skip(1);
    let mut number = |default: u32| args.next().map_or(Ok(default), |v| v.parse());
    let (width, height, samples) = (number(640)?, number(360)?, number(4)?);
    let out = args.next().map(PathBuf::from);
    if args.next().is_some() {
        return Err("usage: clear_water [WIDTH] [HEIGHT] [SAMPLES] [DIR]".into());
    }
    let cfg = RenderConfig {
        width,
        height,
        frame: 0,
        fps: 30,
        samples,
    };
    let scene = Pool::new();
    let start = Instant::now();
    // The third image costs a second shading below the water, so only with files to write.
    let mut options = RenderOptions::default();
    options.clay_behind = out.is_some();
    let layers = try_render_layers(&scene, &CpuRayonBackend::new(), cfg, options)?;
    let pair = layers.pair;
    println!(
        "render at {width}x{height}, {samples} spp: {:.1} s",
        start.elapsed().as_secs_f64()
    );
    let qa = QaReport::evaluate(scene.name(), cfg.frame, &pair);
    println!("{}", qa.to_json());
    if let Some(dir) = out {
        std::fs::create_dir_all(&dir)?;
        pair.beauty.save_png(dir.join("beauty.png"))?;
        pair.clay.save_png(dir.join("clay.png"))?;
        if let Some(behind) = &layers.clay_behind {
            behind.save_png(dir.join("clay_behind.png"))?;
        }
        qa.save_json(dir.join("qa.json"))?;
    }
    if qa.pass {
        Ok(())
    } else {
        Err("QA failed".into())
    }
}
