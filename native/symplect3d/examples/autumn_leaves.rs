//! Autumn leaves that pile up in contact with each other, and more that fall against a low
//! sun, with outlines, veins and translucency from [symplect3d::foliage]. Prints the median
//! and the fastest time per frame and a hash of the raw state, which must not depend on
//! RAYON_NUM_THREADS. With a directory it also renders the last frame as Beauty and Clay.
//!
//! LEAVES counts the leaves on the ground. Each pile keeps within an unseen round wall.
//! The falling leaves have set places and join for the last frames.
//!
//! ```bash
//! cargo run --release --example autumn_leaves -- [LEAVES] [FRAMES] [PNG_DIR] [WIDTH] [HEIGHT] [SAMPLES]
//! ```
use std::path::Path;
use std::time::Instant;

use symplect3d::backend::CpuRayonBackend;
use symplect3d::camera::Camera;
use symplect3d::foliage::{Blade, LeafShape, Translucency};
use symplect3d::glam::{Quat, Vec3};
use symplect3d::leaf::{Leaf, LeafStep, Leaves};
use symplect3d::material::LightingRig;
use symplect3d::math::{fbm3, hash3, smoothstep, Ray};
use symplect3d::qa::QaReport;
use symplect3d::render::{try_render_dual, RenderConfig, Scene};
use symplect3d::sdf::{sphere_trace, Hit, SdfSample};

const GROUND: u16 = 1;
/// Surface ID of the first leaf. Each leaf has its own.
const FIRST_LEAF: u16 = 2;
/// Frames that the falling leaves fly before the picture.
const FALL_FRAMES: u32 = 4;

/// Shape, center and radius of the wall of each pile.
const PILES: [(LeafShape, Vec3, f32); 2] = [
    (LeafShape::Maple, Vec3::new(-0.13, 0.0, -0.02), 0.27),
    (LeafShape::Ginkgo, Vec3::new(0.33, 0.0, -0.16), 0.19),
];

/// Shape, place and attitude of each falling leaf, and its size. A leaf ends a few cm below
/// its place, more when it starts on edge.
const FALLING: [(LeafShape, [f32; 3], [f32; 4], f32); 12] = [
    (
        LeafShape::Maple,
        [-0.130, 0.165, 0.24],
        [0.62, 0.10, 0.22, 0.75],
        1.2,
    ),
    (
        LeafShape::Ginkgo,
        [0.050, 0.185, 0.21],
        [0.62, -0.10, -0.30, 0.73],
        1.05,
    ),
    (
        LeafShape::Camphor,
        [0.150, 0.110, 0.23],
        [0.60, 0.20, -0.55, 0.55],
        1.0,
    ),
    (
        LeafShape::Bamboo,
        [0.128, 0.194, 0.320],
        [0.30, -0.11, 0.14, 0.94],
        1.05,
    ),
    (
        LeafShape::Maple,
        [0.165, 0.215, 0.08],
        [0.55, 0.30, -0.20, 0.75],
        1.1,
    ),
    (
        LeafShape::Maple,
        [-0.235, 0.110, 0.08],
        [0.50, -0.30, 0.45, 0.68],
        0.95,
    ),
    (
        LeafShape::Ginkgo,
        [-0.175, 0.255, -0.04],
        [0.58, 0.25, 0.10, 0.77],
        0.95,
    ),
    (
        LeafShape::Camphor,
        [-0.020, 0.255, -0.06],
        [0.55, 0.10, 0.50, 0.66],
        0.95,
    ),
    (
        LeafShape::Maple,
        [0.295, 0.140, 0.00],
        [0.66, -0.20, -0.10, 0.71],
        0.9,
    ),
    (
        LeafShape::Bamboo,
        [0.127, 0.289, 0.053],
        [0.44, 0.18, 0.23, 0.85],
        0.9,
    ),
    (
        LeafShape::Maple,
        [0.070, 0.304, -0.102],
        [0.52, 0.40, 0.42, 0.63],
        1.0,
    ),
    (
        LeafShape::Ginkgo,
        [-0.330, 0.200, -0.16],
        [0.66, -0.15, -0.20, 0.71],
        0.9,
    ),
];

/// One leaf as the renderer sees it.
struct Drawn {
    leaves: usize,
    index: usize,
    blade: Blade,
    shape: LeafShape,
    center: Vec3,
    radius: f32,
}

/// The last frame. Rays test only the leaves whose bounding spheres they cross.
struct Autumn {
    swarms: Vec<Leaves>,
    drawn: Vec<Drawn>,
    lighting: LightingRig,
}

/// A number in -1..1 that belongs to one leaf.
fn random(i: usize, k: i32, seed: i32) -> f32 {
    hash3(i as i32, k, seed) * 2.0 - 1.0
}

/// Ground inside a round wall around `center`.
fn walled(p: Vec3, center: Vec3, radius: f32) -> SdfSample {
    let (x, z) = (p.x - center.x, p.z - center.z);
    SdfSample::new(p.y.min(radius - (x * x + z * z).sqrt()), GROUND)
}

/// Leaves of one shape held over their pile in a loose column.
fn scatter(
    shape: LeafShape,
    center: Vec3,
    radius: f32,
    count: usize,
    seed: i32,
) -> Result<Leaves, &'static str> {
    let mut leaves = Leaves::new(shape.leaf())?;
    for i in 0..count {
        let r = |k| random(i, k, seed);
        // A square inside the round wall.
        // Thinner toward the wall, so that the edge of the pile does not show it.
        let spread = 0.65 * radius * (0.6 + 0.4 * r(6).abs());
        let height = 0.01 + 0.10 * i as f32 / count as f32;
        let position = center + Vec3::new(spread * r(0), height, spread * r(1));
        let turn = Quat::from_xyzw(0.25 * r(2), r(3), 0.25 * r(4), 0.8);
        leaves.push(position, Vec3::ZERO, turn, 1.0 + 0.2 * r(5))?;
    }
    Ok(leaves)
}

impl Autumn {
    fn new(swarms: Vec<Leaves>, shapes: &[LeafShape]) -> Result<Self, &'static str> {
        let mut drawn = Vec::new();
        for (s, (leaves, &shape)) in swarms.iter().zip(shapes).enumerate() {
            for index in 0..leaves.len() {
                let size = leaves.size(index);
                let leaf = Leaf {
                    length: size * leaves.leaf().length,
                    width: size * leaves.leaf().width,
                    ..*leaves.leaf()
                };
                let camber = 0.10 + 0.10 * random(index, 7, s as i32);
                let fold = 0.08 + 0.10 * random(index, 8, s as i32);
                let blade = Blade::new(shape, &leaf)?.bent(camber, fold)?;
                drawn.push(Drawn {
                    leaves: s,
                    index,
                    radius: blade.bound(),
                    blade,
                    shape,
                    center: leaves.positions.get(index),
                });
            }
        }
        // The sun stands behind the leaves, so that the near ones are seen against it.
        let lighting = LightingRig {
            sun_dir: Vec3::new(-0.34, 0.45, -0.82).normalize(),
            sun_color: Vec3::new(5.6, 4.5, 3.1),
            sky_zenith: Vec3::new(0.015, 0.030, 0.070),
            sky_horizon: Vec3::new(0.10, 0.085, 0.075),
            ground_bounce: Vec3::new(0.20, 0.13, 0.08),
            fog_density: 0.06,
        };
        Ok(Self {
            swarms,
            drawn,
            lighting,
        })
    }

    fn near(&self, ray: &Ray) -> Vec<u16> {
        (0u16..)
            .zip(&self.drawn)
            .filter(|(_, leaf)| {
                let to = leaf.center - ray.origin;
                let t = to.dot(ray.dir);
                t > -leaf.radius && to.length_squared() - t * t < leaf.radius * leaf.radius
            })
            .map(|(i, _)| i)
            .collect()
    }

    fn trace(&self, ray: &Ray, far: f32) -> Option<Hit> {
        let near = self.near(ray);
        sphere_trace(ray, 0.0, far, 384, 4e-5, |p| {
            let ground = SdfSample::new(p.y, GROUND);
            near.iter().fold(ground, |nearest, &id| {
                let leaf = &self.drawn[usize::from(id)];
                let bound = (p - leaf.center).length() - leaf.radius;
                nearest.union_bounded(bound, || {
                    let local = self.swarms[leaf.leaves].to_blade(leaf.index, p);
                    SdfSample::new(leaf.blade.distance(local), id + FIRST_LEAF)
                })
            })
        })
    }

    /// Color of the pigments of one leaf.
    fn pigment(&self, leaf: &Drawn) -> Translucency {
        let chance = 0.5 + 0.5 * random(leaf.index, 9, leaf.leaves as i32);
        let mix = |a: Translucency, b: Translucency, t: f32| Translucency {
            absorption: a.absorption.lerp(b.absorption, t),
            scatter: a.scatter + (b.scatter - a.scatter) * t,
            thickness: a.thickness + (b.thickness - a.thickness) * t,
        };
        match leaf.shape {
            // From deep red through orange.
            LeafShape::Maple => mix(Translucency::RED, Translucency::YELLOW, chance * chance),
            LeafShape::Ginkgo => Translucency::YELLOW,
            LeafShape::Camphor => mix(Translucency::GREEN, Translucency::YELLOW, 0.3 * chance),
            LeafShape::Bamboo => mix(
                Translucency::GREEN,
                Translucency::YELLOW,
                0.6 + 0.3 * chance,
            ),
        }
    }

    /// Sunlight and skylight on a blade, seen from `to_view`, with `lit` 1 in the sun.
    fn leaf_color(&self, id: u16, hit: &Hit, normal: Vec3, to_view: Vec3, lit: f32) -> Vec3 {
        let light = &self.lighting;
        let leaf = &self.drawn[usize::from(id)];
        let q = self.swarms[leaf.leaves].to_blade(leaf.index, hit.position);
        let vein = leaf.blade.vein(q.x, q.z);
        let on_vein = 1.0 - smoothstep(0.6, 1.4, vein.distance / vein.half_width);
        let pigment = self.pigment(leaf);
        let split = pigment.split(normal, light.sun_dir, to_view, on_vein, false);
        // The color of the blade itself. Its shine at a slant comes from the material.
        let flat = pigment.split(normal, normal, normal, on_vein, false);
        let split = split.expect("unit directions and preset pigments");
        let flat = flat.expect("unit directions and preset pigments");
        let blotches = 1.0 + 0.5 * (fbm3(q * 140.0 + Vec3::splat(f32::from(id)), 3) - 0.5);
        // Veins stand out pale on the side that reflects.
        let albedo = flat.reflectance.lerp(
            flat.reflectance * 1.6 + Vec3::new(0.10, 0.08, 0.03),
            on_vein,
        ) * blotches;
        let facing = normal.dot(light.sun_dir);
        if facing * normal.dot(to_view) >= 0.0 {
            self.matte(albedo, normal, to_view, lit)
        } else {
            let sun = light.sun_color * (facing.abs() * lit);
            (sun * 0.7 + light.sky_horizon) * split.transmittance * blotches
        }
    }

    /// Normal of the middle surface of a leaf in the world. At the rim the normal of the hit
    /// points sideways, which would light the leaf as if it faced there.
    fn face(&self, id: u16, position: Vec3) -> Vec3 {
        let leaf = &self.drawn[usize::from(id)];
        let swarm = &self.swarms[leaf.leaves];
        let q = swarm.to_blade(leaf.index, position);
        swarm.orientation(leaf.index) * leaf.blade.normal(q.x, q.z)
    }

    /// 1 if the sun reaches `position` from the side of `normal` that faces it, else 0.
    fn sunlit(&self, position: Vec3, normal: Vec3) -> f32 {
        // Start on the sunny side of the blade, which may face away from the camera.
        let facing = normal.dot(self.lighting.sun_dir);
        let start = position + normal * (6e-4 * facing.signum());
        let ray = Ray::new(start, self.lighting.sun_dir);
        if self.trace(&ray, 3.0).is_none() {
            1.0
        } else {
            0.0
        }
    }

    /// Diffuse light only. The sun is low, and a shine would turn whole leaves and the
    /// ground white.
    fn matte(&self, albedo: Vec3, normal: Vec3, to_view: Vec3, lit: f32) -> Vec3 {
        let light = &self.lighting;
        let n = if normal.dot(to_view) < 0.0 {
            -normal
        } else {
            normal
        };
        let sun = light.sun_color * (n.dot(light.sun_dir).max(0.0) * lit * 0.5);
        let sky = light.sky_horizon.lerp(light.sky_zenith, n.y.max(0.0)) * 1.5;
        let bounce = light.ground_bounce * (0.5 - 0.5 * n.y);
        albedo.clamp(Vec3::ZERO, Vec3::splat(0.9)) * (sun + sky + bounce)
    }
}

impl Scene for Autumn {
    fn name(&self) -> &'static str {
        "autumn_leaves"
    }

    fn description(&self) -> &'static str {
        "leaves piling up and falling against a low autumn sun"
    }

    fn camera(&self, _: f32) -> Camera {
        let eye = Vec3::new(0.0, 0.32, 0.57);
        Camera::look_at(eye, Vec3::new(0.01, 0.12, 0.0), Vec3::Y, 40.0)
    }

    fn trace_primary(&self, ray: &Ray, _: f32) -> Option<Hit> {
        self.trace(ray, 8.0)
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
        let lit = self.sunlit(hit.position, hit.normal);
        let clay = light.shade_clay(hit.normal, -ray.dir, lit, 1.0);
        let color = if hit.surface_id == GROUND {
            let grain = fbm3(hit.position * 60.0, 4);
            let soil = Vec3::new(0.085, 0.055, 0.032) * (0.4 + 1.2 * grain);
            self.matte(soil, hit.normal, -ray.dir, lit)
        } else {
            let id = hit.surface_id - FIRST_LEAF;
            let normal = self.face(id, hit.position);
            let lit = self.sunlit(hit.position, normal);
            self.leaf_color(id, hit, normal, -ray.dir, lit)
        };
        (light.apply_aerial_perspective(color, ray.dir, hit.t), clay)
    }
}

fn render(scene: &Autumn, out: &Path, cfg: RenderConfig) -> Result<(), Box<dyn std::error::Error>> {
    let start = Instant::now();
    let pair = try_render_dual(scene, &CpuRayonBackend::new(), cfg)?;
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
    let (count, frames) = (number(0, 420)? as usize, number(1, 60)?);
    if args.len() > 6 || frames == 0 {
        return Err(
            "usage: autumn_leaves [LEAVES] [FRAMES] [PNG_DIR] [WIDTH] [HEIGHT] [SAMPLES]".into(),
        );
    }
    if count > usize::from(u16::MAX - FIRST_LEAF) - FALLING.len() {
        return Err("too many leaves to render".into());
    }

    let backend = CpuRayonBackend::new();
    let step = LeafStep::default();
    let still = |_| Vec3::ZERO;
    let (mut swarms, mut shapes) = (Vec::new(), Vec::new());
    for (seed, (shape, center, radius)) in PILES.into_iter().enumerate() {
        // Two thirds are maple.
        let share = if seed == 0 {
            count - count / 3
        } else {
            count / 3
        };
        let mut pile = scatter(shape, center, radius, share, seed as i32)?;
        let mut times = Vec::new();
        for _ in 0..frames {
            let start = Instant::now();
            pile.step_with_contacts(&backend, step, still, |p| walled(p, center, radius))?;
            times.push(start.elapsed().as_secs_f64() * 1e3);
        }
        times.sort_by(f64::total_cmp);
        println!(
            "{shape:?} pile of {share}  median {:7.3} ms  min {:7.3} ms  state {:016x}",
            (times[(times.len() - 1) / 2] + times[times.len() / 2]) * 0.5,
            times[0],
            pile.state_hash()
        );
        swarms.push(pile);
        shapes.push(shape);
    }
    for (shape, place, turn, size) in FALLING {
        let mut leaf = Leaves::new(shape.leaf())?;
        let start = Vec3::from_array(place) + Vec3::Y * 0.02;
        leaf.push(start, Vec3::ZERO, Quat::from_array(turn), size)?;
        for _ in 0..FALL_FRAMES.min(frames) {
            leaf.step_with(&backend, step, still, |p| SdfSample::new(p.y, GROUND))?;
        }
        swarms.push(leaf);
        shapes.push(shape);
    }
    if let Some(out) = args.get(2) {
        let cfg = RenderConfig {
            width: number(3, 960)?,
            height: number(4, 540)?,
            frame: frames - 1,
            fps: 30,
            samples: number(5, 4)?,
        };
        render(&Autumn::new(swarms, &shapes)?, Path::new(out), cfg)?;
    }
    Ok(())
}
