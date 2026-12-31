//! Blows maple, camphor and bamboo leaves past a post in the wind of a typhoon. Prints the
//! median and the fastest time per frame and a hash of the raw state, which must not depend
//! on RAYON_NUM_THREADS. With a directory it also renders the last frame as Beauty and Clay.
//!
//! ```bash
//! cargo run --release --example typhoon_leaves -- [LEAVES] [FRAMES] [PNG_DIR] [WIDTH] [HEIGHT] [SAMPLES]
//! ```
use std::path::Path;
use std::time::Instant;

use symplect3d::backend::CpuRayonBackend;
use symplect3d::camera::Camera;
use symplect3d::field::WindField;
use symplect3d::glam::{Quat, Vec3};
use symplect3d::leaf::{Leaf, LeafStep, Leaves};
use symplect3d::material::{weathered_concrete, wet_sand_material, LightingRig, Material};
use symplect3d::math::portable::{cos, sin};
use symplect3d::math::{fbm3, hash3, smoothstep, Ray};
use symplect3d::qa::QaReport;
use symplect3d::render::{try_render_dual, RenderConfig, Scene};
use symplect3d::sdf::{sd_cylinder_y, sd_leaf_y, sphere_trace, Hit, SdfSample};

const SPECIES: [(&str, Leaf, Vec3); 3] = [
    ("maple", Leaf::MAPLE, Vec3::new(0.62, 0.10, 0.03)),
    ("camphor", Leaf::CAMPHOR, Vec3::new(0.12, 0.27, 0.05)),
    ("bamboo", Leaf::BAMBOO, Vec3::new(0.42, 0.40, 0.09)),
];
const GROUND: u16 = 1;
const POST: u16 = 2;
/// Surface ID of the first leaf. Each leaf has its own.
const FIRST_LEAF: u16 = 3;
/// Leaves that drift out of the scene in the wind come back in on the other side.
const HALF_LENGTH: f32 = 4.0;

fn obstacles(p: Vec3) -> SdfSample {
    let post = sd_cylinder_y(p - Vec3::new(0.75, 0.0, -0.5), 0.09, 2.3);
    SdfSample::new(p.y, GROUND).union(SdfSample::new(post, POST))
}

/// Scatters leaves of random size and attitude over the scene.
fn scatter(leaf: Leaf, count: usize, species: usize) -> Result<Leaves, &'static str> {
    let mut leaves = Leaves::new(leaf)?;
    for i in 0..count {
        let r = |k| hash3(i as i32, k, species as i32) * 2.0 - 1.0;
        let position = Vec3::new(HALF_LENGTH * r(0), 1.35 + 1.3 * r(1), 2.4 * r(2) - 0.6);
        let turn = Quat::from_xyzw(r(3), r(4), r(5), r(6));
        leaves.push(position, Vec3::X * 12.0, turn, 1.0 + 0.3 * r(7))?;
    }
    Ok(leaves)
}

/// The last frame. Rays test only the leaves whose bounding spheres they cross.
struct Storm {
    swarms: Vec<Leaves>,
    /// Center and radius around each leaf, with its species and index.
    bounds: Vec<(Vec3, f32, usize, usize)>,
    lighting: LightingRig,
}

impl Storm {
    fn new(swarms: Vec<Leaves>) -> Self {
        let mut bounds = Vec::new();
        for (species, leaves) in swarms.iter().enumerate() {
            let half = 0.5 * leaves.leaf().length.max(leaves.leaf().width);
            for i in 0..leaves.len() {
                let radius = 1.15 * half * leaves.size(i);
                bounds.push((leaves.positions.get(i), radius, species, i));
            }
        }
        let lighting = LightingRig {
            sun_dir: Vec3::new(-0.80, 0.50, -0.33).normalize(),
            sun_color: Vec3::new(4.6, 4.0, 3.2),
            sky_zenith: Vec3::new(0.06, 0.08, 0.11),
            sky_horizon: Vec3::new(0.25, 0.28, 0.30),
            ground_bounce: Vec3::new(0.10, 0.10, 0.09),
            fog_density: 0.045,
        };
        Self {
            swarms,
            bounds,
            lighting,
        }
    }

    fn near(&self, ray: &Ray) -> Vec<u16> {
        let crosses = |&(center, radius, ..): &(Vec3, f32, usize, usize)| {
            let to = center - ray.origin;
            let t = to.dot(ray.dir);
            t > -radius && to.length_squared() - t * t < radius * radius
        };
        (0u16..)
            .zip(&self.bounds)
            .filter(|(_, bounds)| crosses(bounds))
            .map(|(i, _)| i)
            .collect()
    }

    /// A leaf in the frame of its blade, slightly bent and folded along its midrib.
    fn leaf(&self, id: u16, p: Vec3) -> f32 {
        let (.., species, i) = self.bounds[usize::from(id)];
        let leaves = &self.swarms[species];
        let size = leaves.size(i);
        let half = 0.5 * size * leaves.leaf().length;
        let p = leaves.to_blade(i, p);
        let y = p.y - 0.10 * p.x * p.x / half - 0.12 * p.z.abs();
        let p = Vec3::new(p.x, y, p.z.abs());
        let distance = if species == 0 {
            // Five pointed lobes grow from the base of a maple leaf.
            let stem = Vec3::new(p.x + 0.8 * half, p.y, p.z);
            [(0.0, 0.86), (0.72, 0.76), (1.42, 0.50)]
                .into_iter()
                .map(|(angle, reach): (f32, f32)| {
                    let (sin, cos) = (sin(angle), cos(angle));
                    let along = stem.x * cos + stem.z * sin - reach * half;
                    let across = stem.z * cos - stem.x * sin;
                    let lobe = Vec3::new(along, stem.y, across);
                    sd_leaf_y(lobe, reach * half, 0.23 * half, 2.5e-4)
                })
                .fold(f32::INFINITY, f32::min)
        } else {
            sd_leaf_y(p, half, 0.5 * size * leaves.leaf().width, 2.5e-4)
        };
        // Bending makes the field steeper than a true distance.
        distance * 0.93
    }

    fn trace(&self, ray: &Ray, far: f32) -> Option<Hit> {
        let near = self.near(ray);
        sphere_trace(ray, 0.0, far, 256, 4e-5, |p| {
            near.iter().fold(obstacles(p), |nearest, &id| {
                nearest.union(SdfSample::new(self.leaf(id, p), id + FIRST_LEAF))
            })
        })
    }

    fn leaf_material(&self, id: u16, p: Vec3) -> Material {
        let (.., species, i) = self.bounds[usize::from(id)];
        let leaves = &self.swarms[species];
        let q = leaves.to_blade(i, p) / (leaves.size(i) * 0.5 * leaves.leaf().length);
        let tint = hash3(i as i32, 11, species as i32) - 0.5;
        let blotches = fbm3(q * 3.0 + Vec3::splat(i as f32), 3) - 0.5;
        let warm = Vec3::new(1.0 + 0.5 * tint, 1.0 + 1.1 * tint + 0.8 * blotches, 1.0);
        let rib = 1.0 - smoothstep(0.012, 0.035, q.z.abs());
        let albedo = SPECIES[species].2 * warm * (1.0 + 0.7 * rib);
        Material::matte(albedo.clamp(Vec3::ZERO, Vec3::splat(0.9)), 0.38)
    }
}

impl Scene for Storm {
    fn name(&self) -> &'static str {
        "typhoon_leaves"
    }

    fn description(&self) -> &'static str {
        "leaves torn past a post by a typhoon"
    }

    fn camera(&self, _: f32) -> Camera {
        let eye = Vec3::new(-0.25, 0.62, 2.9);
        Camera::look_at(eye, Vec3::new(0.1, 0.95, 0.0), Vec3::Y, 44.0)
    }

    fn trace_primary(&self, ray: &Ray, _: f32) -> Option<Hit> {
        self.trace(ray, 60.0)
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
        // Start on the sunny side of the blade, which may face away from the camera.
        let facing = hit.normal.dot(light.sun_dir);
        let start = hit.position + hit.normal * (1.5e-3 * facing.signum());
        let sunny = self.trace(&Ray::new(start, light.sun_dir), 12.0).is_none();
        let shadow = if sunny { 1.0 } else { 0.0 };
        let clay = light.shade_clay(hit.normal, -ray.dir, shadow, 1.0);
        let material = match hit.surface_id {
            GROUND => wet_sand_material(hit.position * 1.5, 0.85),
            POST => weathered_concrete(hit.position),
            id => self.leaf_material(id - FIRST_LEAF, hit.position),
        };
        let mut color = light.shade_beauty(&material, hit.normal, -ray.dir, shadow, 1.0);
        if hit.surface_id >= FIRST_LEAF {
            // Thin blades glow in the light from behind.
            color += material.albedo * light.sun_color * (0.22 * shadow * (-facing).max(0.0));
        }
        (light.apply_aerial_perspective(color, ray.dir, hit.t), clay)
    }
}

fn render(
    swarms: Vec<Leaves>,
    out: &Path,
    cfg: RenderConfig,
) -> Result<(), Box<dyn std::error::Error>> {
    let scene = Storm::new(swarms);
    if scene.bounds.len() > usize::from(u16::MAX - FIRST_LEAF) {
        return Err("too many leaves to render, so leave out the directory".into());
    }
    let start = Instant::now();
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
    // Two empty images also agree at 0 px, so check that leaves are there.
    let covered = pair
        .geometry
        .iter()
        .filter(|g| g.surface_id >= FIRST_LEAF)
        .count();
    if qa.pass && covered > 0 {
        Ok(())
    } else {
        Err(format!("QA failed with {covered} pixels of leaves").into())
    }
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let args: Vec<_> = std::env::args().skip(1).collect();
    let number = |i: usize, default: u32| args.get(i).map_or(Ok(default), |v| v.parse());
    let (leaves, frames) = (number(0, 600)? as usize, number(1, 30)?);
    if args.len() > 6 || frames == 0 {
        return Err(
            "usage: typhoon_leaves [LEAVES] [FRAMES] [PNG_DIR] [WIDTH] [HEIGHT] [SAMPLES]".into(),
        );
    }

    let backend = CpuRayonBackend::new();
    let wind = WindField {
        base_velocity: Vec3::new(18.0, 0.0, 2.0),
        gust_amplitude: 9.0,
        gust_frequency_hz: 0.4,
        turbulence_scale: 0.9,
    };
    // A storm needs shorter substeps than a breeze.
    let step = LeafStep {
        substeps: 64,
        ..LeafStep::default()
    };
    let mut swarms = Vec::new();
    for (species, (name, leaf, _)) in SPECIES.into_iter().enumerate() {
        let count = (leaves + species) / SPECIES.len();
        let mut swarm = scatter(leaf, count, species)?;
        let mut times = Vec::new();
        for frame in 0..frames {
            let start = Instant::now();
            let t = frame as f32 / 30.0;
            // Friction holds the air back close to the ground.
            let air = |p: Vec3| wind.sample(p, t) * (p.y.max(0.0) / (p.y.max(0.0) + 0.1));
            swarm.step_with(&backend, step, air, obstacles)?;
            for x in swarm.positions.x.iter_mut().filter(|x| **x > HALF_LENGTH) {
                *x -= 2.0 * HALF_LENGTH;
            }
            times.push(start.elapsed().as_secs_f64() * 1e3);
        }
        times.sort_by(f64::total_cmp);
        println!(
            "{name:<8} {count} leaves  median {:7.3} ms  min {:7.3} ms  state {:016x}",
            (times[(times.len() - 1) / 2] + times[times.len() / 2]) * 0.5,
            times[0],
            swarm.state_hash()
        );
        swarms.push(swarm);
    }
    if let Some(out) = args.get(2) {
        let cfg = RenderConfig {
            width: number(3, 640)?,
            height: number(4, 360)?,
            frame: frames - 1,
            fps: 30,
            samples: number(5, 4)?,
        };
        render(swarms, Path::new(out), cfg)?;
    }
    Ok(())
}
