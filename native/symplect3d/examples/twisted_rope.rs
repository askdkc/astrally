//! Hangs a laid rope of 19 fibers over a round rod and renders it close up as Beauty and
//! Clay. Each end has a whipping, held in place, below which the fibers have come unlaid. `bench` instead prints the median time of one step of a bundle of
//! hanging strands of 64 points, without and with contacts.
//!
//! ```bash
//! cargo run --release --example twisted_rope -- [PNG_DIR] [FRAMES] [WIDTH] [HEIGHT] [SAMPLES]
//! cargo run --release --example twisted_rope -- bench [STRANDS] [STEPS]
//! ```
use std::path::Path;
use std::time::Instant;

use symplect3d::backend::CpuRayonBackend;
use symplect3d::camera::Camera;
use symplect3d::glam::Vec3;
use symplect3d::material::{weathered_concrete, LightingRig, Material};
use symplect3d::math::{portable, Ray};
use symplect3d::qa::QaReport;
use symplect3d::render::{try_render_dual, RenderConfig, Scene};
use symplect3d::rope::Lay;
use symplect3d::sdf::{sd_capsule, sphere_trace, CapsuleTree, Hit, SdfSample};
use symplect3d::strand::{Fiber, StrandStep, Strands};

const FIBERS: usize = 19;
/// Points of one fiber.
const NODES: usize = 101;
/// A limp cord yarn. Without tension to speak of, a stiffer one would spring open.
const YARN: Fiber = Fiber {
    diameter: 1.8e-3,
    linear_density: 1.5e-3,
    stretch_stiffness: 20.0,
    bending_rigidity: 1.5e-8,
    damping: 0.0,
    friction: 0.6,
};
/// Axial length of one turn of the lay.
const PITCH: f32 = 0.05;
const ROD_RADIUS: f32 = 0.011;
/// Lengths of the two legs below the axis of the rod.
const LEGS: [f32; 2] = [0.088, 0.076];
/// Lengths below the whippings, which have come unlaid.
const UNLAID: [f32; 2] = [0.036, 0.028];
/// Length of one whipping.
const WHIPPING: f32 = 0.007;
/// Fibers are held this far beyond both ends of a whipping, more than one node apart, so
/// that they cannot bulge out of the sleeve.
const HELD_BEYOND: f32 = 0.003;

const WALL: u16 = 1;
const ROD: u16 = 2;
const BAND: u16 = 3;
/// Surface ID of the first color of yarn.
const FIRST_YARN: u16 = 4;
const COLORS: [Vec3; 3] = [
    Vec3::new(0.62, 0.45, 0.24),
    Vec3::new(0.72, 0.66, 0.52),
    Vec3::new(0.38, 0.07, 0.05),
];

const EYE: Vec3 = Vec3::new(0.083, -0.012, 0.192);
const TARGET: Vec3 = Vec3::new(0.0, -0.0387, 0.0);
const FIELD_OF_VIEW: f32 = 34.0;

/// The rod lies along the Z axis.
fn rod(p: Vec3) -> SdfSample {
    SdfSample::new(
        sd_capsule(p, Vec3::NEG_Z * 0.04, Vec3::Z * 0.028, ROD_RADIUS),
        ROD,
    )
}

/// Point and outward normal of the middle of the rope after `x` m from the lower end of
/// its first leg: up, over the rod and down again.
fn path(x: f32, radius: f32) -> (Vec3, Vec3) {
    let r = ROD_RADIUS + radius;
    let arc = std::f32::consts::PI * r;
    if x < LEGS[0] {
        (Vec3::new(-r, x - LEGS[0], 0.0), Vec3::NEG_X)
    } else if x < LEGS[0] + arc {
        let a = (x - LEGS[0]) / r;
        let out = Vec3::new(-portable::cos(a), portable::sin(a), 0.0);
        (out * r, out)
    } else {
        (Vec3::new(r, LEGS[0] + arc - x, 0.0), Vec3::X)
    }
}

/// The shape of one fiber as a fine polyline with the length up to each of its points.
fn shape(lay: &Lay, strand: usize, radius: f32) -> Vec<(f32, Vec3)> {
    let total = LEGS[0] + LEGS[1] + std::f32::consts::PI * (ROD_RADIUS + radius);
    // The share of a fiber that runs along the axis of the rope.
    let along = lay.position(strand, 1.0).x;
    let length = total / along;
    let mut points: Vec<(f32, Vec3)> = Vec::new();
    for i in 0..=600 {
        let s = length * i as f32 / 600.0;
        let offset = lay.position(strand, s);
        let x = offset.x;
        // Below the whippings the fibers fan out, each a little differently.
        let open = (1.0 - x / UNLAID[0])
            .max(1.0 - (total - x) / UNLAID[1])
            .max(0.0);
        let odd = portable::sin(2.4 * strand as f32);
        let spread = 1.0 + open * (1.1 + 0.8 * odd);
        let (middle, out) = path(x, radius);
        let p = middle + (out * offset.y + Vec3::Z * offset.z) * spread;
        let travelled = points.last().map_or(0.0, |&(l, q)| l + q.distance(p));
        points.push((travelled, p));
    }
    points
}

fn at(points: &[(f32, Vec3)], s: f32) -> Vec3 {
    let i = points
        .partition_point(|&(l, _)| l < s)
        .clamp(1, points.len() - 1);
    let ((a, p), (b, q)) = (points[i - 1], points[i]);
    p.lerp(q, ((s - a) / (b - a).max(1e-9)).clamp(0.0, 1.0))
}

/// Radius of the rope and the two ends of the axis of each whipping.
struct Bands {
    radius: f32,
    axes: [(Vec3, Vec3); 2],
}

/// The rope in its laid shape, with the whipped vertices held.
fn rope() -> Result<(Strands, Bands), &'static str> {
    let lay = Lay::new(FIBERS, YARN.diameter, PITCH, PITCH / 16.0).ok_or("the lay does not fit")?;
    let radius = (0..FIBERS).fold(0.0_f32, |r, s| r.max(lay.radius(s))) + 0.5 * YARN.diameter;
    let shapes: Vec<_> = (0..FIBERS).map(|s| shape(&lay, s, radius)).collect();
    let length = |s: usize| shapes[s].last().map_or(0.0, |&(l, _)| l);
    let mut strands = Strands::new(FIBERS, NODES, YARN, length, |strand, s| {
        at(&shapes[strand], s)
    })?;
    let total = LEGS[0] + LEGS[1] + std::f32::consts::PI * (ROD_RADIUS + radius);
    let whippings = [UNLAID[0], total - UNLAID[1] - WHIPPING];
    let axes = whippings.map(|w| (path(w, radius).0, path(w + WHIPPING, radius).0));
    for strand in 0..FIBERS {
        for node in 0..NODES {
            let p = strands.positions.get(strands.index(strand, node));
            // By the position of the vertex, as fibers differ in length up to a whipping.
            let held = axes.iter().any(|&(a, b)| {
                let along = (b - a).normalize();
                let h = (p - a).dot(along);
                (-HELD_BEYOND..=WHIPPING + HELD_BEYOND).contains(&h)
                    && (p - a - along * h).length() < 2.0 * radius
            });
            if held {
                strands.pin(strand, node);
            }
        }
    }
    Ok((strands, Bands { radius, axes }))
}

struct Hung {
    bands: Bands,
    trees: Vec<CapsuleTree>,
    lighting: LightingRig,
}

impl Hung {
    fn new(strands: &Strands, bands: Bands) -> Self {
        let segments: Vec<_> = strands.segments().collect();
        let trees = (0..COLORS.len()).map(|color| {
            let own: Vec<_> = segments
                .chunks(NODES - 1)
                .enumerate()
                .filter(|(strand, _)| strand % COLORS.len() == color)
                .flat_map(|(_, s)| s.iter().copied())
                .collect();
            CapsuleTree::new(&own, 0.5 * YARN.diameter)
        });
        Self {
            bands,
            trees: trees.collect(),
            lighting: LightingRig {
                sun_dir: Vec3::new(-0.3, 0.55, 0.78).normalize(),
                sun_color: Vec3::new(4.0, 3.7, 3.2),
                sky_zenith: Vec3::new(0.16, 0.19, 0.25),
                sky_horizon: Vec3::new(0.42, 0.43, 0.44),
                ground_bounce: Vec3::new(0.16, 0.14, 0.12),
                fog_density: 0.0,
            },
        }
    }

    fn sample(&self, p: Vec3) -> SdfSample {
        let mut solid = rod(p).union(SdfSample::new(p.z + 0.048, WALL));
        for &(a, b) in &self.bands.axes {
            // A short sleeve with flat ends around the rope.
            let axis = b - a;
            let length = axis.length();
            let h = (p - a).dot(axis) / length;
            let around = (p - a - axis * (h / length)).length() - self.bands.radius - 9e-4;
            let sleeve = around.max((h - 0.5 * length).abs() - 0.5 * length);
            solid = solid.union(SdfSample::new(sleeve, BAND));
        }
        (FIRST_YARN..)
            .zip(&self.trees)
            .fold(solid, |nearest, (id, tree)| {
                let distance = tree.distance_below(p, nearest.dist);
                nearest.union(SdfSample::new(distance, id))
            })
    }

    fn trace(&self, ray: &Ray, far: f32) -> Option<Hit> {
        sphere_trace(ray, 0.0, far, 512, 2e-5, |p| self.sample(p))
    }

    /// Share of the sky that nearby geometry leaves open.
    fn openness(&self, p: Vec3, normal: Vec3) -> f32 {
        let hidden: f32 = [(0.0008, 0.5), (0.002, 0.3), (0.005, 0.2)]
            .iter()
            .map(|&(h, weight)| weight * (1.0 - self.sample(p + normal * h).dist / h).max(0.0))
            .sum();
        (1.0 - hidden).clamp(0.2, 1.0)
    }
}

impl Scene for Hung {
    fn name(&self) -> &'static str {
        "twisted_rope"
    }

    fn description(&self) -> &'static str {
        "a laid rope with unlaying ends over a rod"
    }

    fn camera(&self, _: f32) -> Camera {
        Camera::look_at(EYE, TARGET, Vec3::Y, FIELD_OF_VIEW)
    }

    fn trace_primary(&self, ray: &Ray, _: f32) -> Option<Hit> {
        self.trace(ray, 2.0)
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
        let start = hit.position + hit.normal * 1.5e-4;
        let lit = hit.normal.dot(light.sun_dir) > 0.0
            && self.trace(&Ray::new(start, light.sun_dir), 0.5).is_none();
        let shadow = if lit { 1.0 } else { 0.0 };
        let open = self.openness(hit.position, hit.normal);
        let clay = light.shade_clay(hit.normal, -ray.dir, shadow, open);
        let material = match hit.surface_id {
            WALL => weathered_concrete(hit.position * 8.0),
            ROD => Material::matte(Vec3::new(0.16, 0.09, 0.05), 0.35),
            BAND => Material::matte(Vec3::new(0.05, 0.08, 0.14), 0.7),
            id => Material::matte(COLORS[usize::from(id - FIRST_YARN)], 0.75),
        };
        let color = light.shade_beauty(&material, hit.normal, -ray.dir, shadow, open);
        (color, clay)
    }
}

fn render(
    strands: &Strands,
    bands: Bands,
    out: &Path,
    cfg: RenderConfig,
) -> Result<(), Box<dyn std::error::Error>> {
    let start = Instant::now();
    let scene = Hung::new(strands, bands);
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
    // Two empty images also agree at 0 px, so check that every color of yarn is there.
    for id in (FIRST_YARN..).take(COLORS.len()) {
        if !pair.geometry.iter().any(|g| g.surface_id == id) {
            return Err("a color of yarn is not visible".into());
        }
    }
    if qa.pass {
        Ok(())
    } else {
        Err("QA failed".into())
    }
}

/// Median time of one step of `count` strands of 64 points hanging side by side, close
/// enough to touch.
fn bench(count: usize, steps: usize) -> Result<(), &'static str> {
    let side = (1..).find(|n| n * n >= count).unwrap_or(1);
    let gap = 1.02 * YARN.diameter;
    let place = |strand: usize, s: f32| {
        Vec3::new(
            (strand % side) as f32 * gap,
            -s,
            (strand / side) as f32 * gap,
        )
    };
    let backend = CpuRayonBackend::new();
    for contacts in [false, true] {
        let mut strands = Strands::new(count, 64, YARN, |_| 0.16, place)?;
        for strand in 0..count {
            strands.pin(strand, 0);
        }
        let mut times = Vec::new();
        for _ in 0..steps {
            let wind = |p: Vec3| Vec3::new(20.0 * p.z, 0.0, -20.0 * p.x);
            let open = |_| SdfSample::new(1.0, 0);
            let start = Instant::now();
            if contacts {
                strands.step_with_contacts(&backend, StrandStep::default(), wind, open)?;
            } else {
                strands.step_with(&backend, StrandStep::default(), wind, open)?;
            }
            times.push(start.elapsed().as_secs_f64() * 1e3);
        }
        times.sort_by(f64::total_cmp);
        println!(
            "{count} x 64 points, contacts {contacts}: median {:.3} ms, min {:.3} ms",
            times[times.len() / 2],
            times[0]
        );
    }
    Ok(())
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let args: Vec<_> = std::env::args().skip(1).collect();
    let number = |i: usize, default: u32| args.get(i).map_or(Ok(default), |v| v.parse());
    if args.first().map(String::as_str) == Some("bench") {
        let (count, steps) = (number(1, 100)? as usize, number(2, 9)? as usize);
        if count == 0 || steps == 0 {
            return Err("bench needs one or more strands and steps".into());
        }
        return Ok(bench(count, steps)?);
    }
    if args.len() > 5 {
        return Err("usage: twisted_rope [PNG_DIR] [FRAMES] [WIDTH] [HEIGHT] [SAMPLES]".into());
    }
    let frames = number(1, 30)?;
    let backend = CpuRayonBackend::new();
    let (mut strands, bands) = rope()?;
    let step = StrandStep {
        substeps: 64,
        ..StrandStep::default()
    };
    let start = Instant::now();
    for _ in 0..frames {
        strands.step_with_contacts(&backend, step, |_| Vec3::ZERO, rod)?;
    }
    println!(
        "{frames} frames in {:.0} ms, state {:016x}",
        start.elapsed().as_secs_f64() * 1e3,
        strands.state_hash()
    );
    if let Some(out) = args.first() {
        let cfg = RenderConfig {
            width: number(2, 960)?,
            height: number(3, 540)?,
            frame: frames.saturating_sub(1),
            fps: 30,
            samples: number(4, 4)?,
        };
        render(&strands, bands, Path::new(out), cfg)?;
    }
    Ok(())
}
