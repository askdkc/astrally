//! Rocks of different sizes roll down a slope, collide and come to rest, drawn as Beauty and
//! Clay. Writes one PNG pair per chosen frame of a 30 fps sequence and prints the hashes, which
//! must not depend on RAYON_NUM_THREADS.
//!
//! ```bash
//! # One frame, then a short sequence.
//! cargo run --release --example rolling_rocks
//! cargo run --release --example rolling_rocks -- 30 300 30 640 360 rocks
//! ```
use std::path::PathBuf;
use std::time::Instant;

use symplect3d::backend::CpuRayonBackend;
use symplect3d::camera::Camera;
use symplect3d::glam::{Quat, Vec2, Vec3};
use symplect3d::material::{LightingRig, Material};
use symplect3d::math::{fbm3, hash2, smoothstep, value_noise2, value_noise3, Ray};
use symplect3d::qa::QaReport;
use symplect3d::render::{try_render_dual, RenderConfig, Scene, SceneFrame};
use symplect3d::rigid::{ContactMaterial, RigidBody, RigidShape, RigidWorld};
use symplect3d::sdf::Hit;

const FPS: u32 = 30;
/// Steps of the rocks per frame.
const STEPS: u32 = 32;
const DT: f32 = 1.0 / (FPS * STEPS) as f32;
const DENSITY: f32 = 2600.0;

/// Fall of the upper slope per metre, and half the width of the bend into the flat.
const GRADE: f32 = 0.50;
const BEND: f32 = 2.0;
/// The terrain has no features higher than this above its mean surface.
const BUMP: f32 = 0.05;

/// Size in m and half axes of each rock as shares of the size.
const CAST: [(f32, [f32; 3]); 12] = [
    (0.42, [1.0, 0.78, 0.90]),
    (0.66, [1.0, 0.82, 0.88]),
    (0.27, [1.0, 0.70, 0.85]),
    (0.19, [1.0, 0.80, 0.78]),
    (0.50, [1.0, 0.92, 0.95]),
    (0.16, [1.0, 0.76, 0.92]),
    (0.33, [1.0, 0.68, 0.82]),
    (0.23, [1.0, 0.84, 0.80]),
    (0.38, [1.0, 0.74, 0.84]),
    (0.14, [1.0, 0.80, 0.90]),
    (0.30, [1.0, 0.78, 0.84]),
    (0.21, [1.0, 0.72, 0.94]),
];

/// Smooth mean height: a plane that falls toward +x and bends into flat ground.
fn mean_height(x: f32) -> f32 {
    if x >= BEND {
        0.0
    } else if x <= -BEND {
        -GRADE * x
    } else {
        GRADE * (BEND - x) * (BEND - x) / (4.0 * BEND)
    }
}

fn height(p: Vec2) -> f32 {
    // A shallow trough keeps the rocks near the middle.
    let side = p.y * p.y;
    mean_height(p.x) + 0.07 * side / (1.0 + side / 8.0) + (value_noise2(p * 1.7) - 0.5) * 2.0 * BUMP
}

fn ground(p: Vec2) -> (f32, Vec3) {
    const E: f32 = 0.03;
    let dx = height(p + Vec2::X * E) - height(p - Vec2::X * E);
    let dz = height(p + Vec2::Y * E) - height(p - Vec2::Y * E);
    (height(p), Vec3::new(-dx, 2.0 * E, -dz).normalize())
}

/// A lumpy rock: an icosahedron split once, with its 42 vertices moved in and out.
fn rock_mesh(index: u32, size: f32, axes: Vec3) -> (Vec<Vec3>, Vec<[u32; 3]>) {
    const PHI: f32 = 1.618_034;
    let mut points: Vec<Vec3> = [
        [-1.0, PHI, 0.0],
        [1.0, PHI, 0.0],
        [-1.0, -PHI, 0.0],
        [1.0, -PHI, 0.0],
        [0.0, -1.0, PHI],
        [0.0, 1.0, PHI],
        [0.0, -1.0, -PHI],
        [0.0, 1.0, -PHI],
        [PHI, 0.0, -1.0],
        [PHI, 0.0, 1.0],
        [-PHI, 0.0, -1.0],
        [-PHI, 0.0, 1.0],
    ]
    .iter()
    .map(|&v| Vec3::from(v).normalize())
    .collect();
    let faces: [[u32; 3]; 20] = [
        [0, 11, 5],
        [0, 5, 1],
        [0, 1, 7],
        [0, 7, 10],
        [0, 10, 11],
        [1, 5, 9],
        [5, 11, 4],
        [11, 10, 2],
        [10, 7, 6],
        [7, 1, 8],
        [3, 9, 4],
        [3, 4, 2],
        [3, 2, 6],
        [3, 6, 8],
        [3, 8, 9],
        [4, 9, 5],
        [2, 4, 11],
        [6, 2, 10],
        [8, 6, 7],
        [9, 8, 1],
    ];
    let mut middles: Vec<((u32, u32), u32)> = Vec::new();
    let mut triangles = Vec::new();
    for [a, b, c] in faces {
        let mut middle = |i: u32, j: u32| {
            let key = (i.min(j), i.max(j));
            if let Some(&(_, m)) = middles.iter().find(|m| m.0 == key) {
                return m;
            }
            let m = points.len() as u32;
            points.push((points[i as usize] + points[j as usize]).normalize());
            middles.push((key, m));
            m
        };
        let (ab, bc, ca) = (middle(a, b), middle(b, c), middle(c, a));
        triangles.extend([[a, ab, ca], [b, bc, ab], [c, ca, bc], [ab, bc, ca]]);
    }
    for (i, p) in points.iter_mut().enumerate() {
        let out = 0.74 + 0.48 * hash2(i as i32, index as i32 * 17 + 3);
        *p *= out * size * axes;
    }
    (points, triangles)
}

struct Film {
    world: RigidWorld,
    shapes: Vec<RigidShape>,
    released: usize,
    steps: u32,
    impacts: u32,
}

impl Film {
    fn new() -> Self {
        let shapes = CAST
            .iter()
            .enumerate()
            .map(|(i, &(size, axes))| {
                let (p, t) = rock_mesh(i as u32, size, axes.into());
                RigidShape::from_mesh(&p, &t).expect("rock mesh is closed")
            })
            .collect();
        let mut world = RigidWorld::default();
        world.ground = ContactMaterial {
            restitution: 0.25,
            friction: 0.7,
            rolling: 0.0,
        };
        Self {
            world,
            shapes,
            released: 0,
            steps: 0,
            impacts: 0,
        }
    }

    /// Rocks start out of view up the slope, one every 0.3 s.
    fn release(&mut self) {
        let i = self.released;
        if i >= CAST.len() || self.steps < i as u32 * (FPS * STEPS * 3 / 10) {
            return;
        }
        let size = CAST[i].0;
        let u = |k: i32| hash2(i as i32 * 31 + k, 7) - 0.5;
        let p = Vec2::new(-8.0 + 0.8 * u(1), 1.6 * u(2));
        let start = Vec3::new(p.x, height(p) + 1.4 * size + 0.1, p.y);
        let velocity = Vec3::new(2.6, -1.0, 0.6 * u(3));
        let spin = Vec3::new(2.0 * u(4), 2.0 * u(5), -1.4 / size);
        let body = RigidBody::new(&self.shapes[i], DENSITY, start)
            .and_then(|b| b.with_velocity(velocity, spin))
            .and_then(|b| {
                b.with_material(ContactMaterial {
                    restitution: 0.25,
                    friction: 0.7,
                    rolling: 0.03 * size,
                })
            })
            .expect("valid rock");
        self.world.add(body).expect("few rocks");
        self.released += 1;
    }

    fn advance(&mut self, frame: u32) {
        let mut events = Vec::new();
        while self.steps < frame * STEPS {
            self.release();
            self.world
                .step(&ground, DT, &mut events)
                .expect("finite state");
            self.steps += 1;
            self.impacts += events
                .drain(..)
                .filter(|e| e.blow(0.0, 1e9).is_some())
                .count() as u32;
        }
    }
}

struct Drawn {
    centre: Vec3,
    turn: Quat,
    radius: f32,
    planes: Vec<(Vec3, f32)>,
    tone: f32,
}

impl Drawn {
    /// Entry of the ray into the hull, with the world normal of the face.
    fn hit(&self, ray: &Ray) -> Option<(f32, Vec3)> {
        let o = ray.origin - self.centre;
        let b = o.dot(ray.dir);
        if b * b < o.length_squared() - self.radius * self.radius {
            return None;
        }
        let back = self.turn.conjugate();
        let (o, d) = (back * o, back * ray.dir);
        let (mut enter, mut leave, mut face) = (0.0_f32, f32::MAX, Vec3::ZERO);
        for &(n, offset) in &self.planes {
            let (along, inside) = (n.dot(d), offset - n.dot(o));
            if along < 0.0 {
                if inside / along > enter {
                    (enter, face) = (inside / along, n);
                }
            } else if along > 0.0 {
                leave = leave.min(inside / along);
            } else if inside < 0.0 {
                return None;
            }
        }
        (enter < leave && face != Vec3::ZERO).then(|| (enter, self.turn * face))
    }
}

struct Picture {
    rocks: Vec<Drawn>,
    lighting: LightingRig,
}

impl Picture {
    fn of(film: &Film) -> Self {
        let rocks = film
            .world
            .bodies()
            .iter()
            .enumerate()
            .map(|(i, b)| Drawn {
                centre: b.position(),
                turn: b.orientation(),
                radius: b.shape().radius(),
                planes: b.shape().planes().collect(),
                tone: hash2(i as i32, 91),
            })
            .collect();
        Self {
            rocks,
            lighting: LightingRig {
                sun_dir: Vec3::new(-0.35, 0.70, 0.62).normalize(),
                sun_color: Vec3::new(2.5, 2.2, 1.8),
                sky_zenith: Vec3::new(0.18, 0.28, 0.50),
                sky_horizon: Vec3::new(0.42, 0.46, 0.52),
                ground_bounce: Vec3::new(0.12, 0.10, 0.08),
                fog_density: 0.004,
            },
        }
    }

    fn nearest(&self, ray: &Ray) -> Option<(f32, Vec3, usize)> {
        let mut best: Option<(f32, Vec3, usize)> = None;
        for (i, rock) in self.rocks.iter().enumerate() {
            if let Some((t, n)) = rock.hit(ray) {
                if best.is_none_or(|b| t < b.0) {
                    best = Some((t, n, i));
                }
            }
        }
        best
    }

    /// First crossing of the terrain before `far`.
    fn terrain(&self, ray: &Ray, far: f32) -> Option<f32> {
        let above = |t: f32| {
            let p = ray.at(t);
            p.y - height(Vec2::new(p.x, p.z))
        };
        let (mut t, mut last) = (0.05, 0.05);
        while t < far {
            let gap = above(t);
            if gap < 0.0 {
                let (mut low, mut high) = (last, t);
                for _ in 0..24 {
                    let mid = 0.5 * (low + high);
                    if above(mid) < 0.0 {
                        high = mid;
                    } else {
                        low = mid;
                    }
                }
                return Some(high);
            }
            last = t;
            // The terrain rises by less than 1 m per metre wherever the camera looks.
            t += (gap * 0.45).max(0.008 + 0.002 * t);
        }
        None
    }

    fn shadow(&self, p: Vec3) -> f32 {
        let ray = Ray {
            origin: p,
            dir: self.lighting.sun_dir,
        };
        if self.rocks.iter().any(|r| r.hit(&ray).is_some()) {
            0.0
        } else {
            1.0
        }
    }

    /// Share of the sky that nearby rocks leave open.
    fn open(&self, p: Vec3, n: Vec3, own: Option<usize>) -> f32 {
        let mut open = 1.0;
        for (i, r) in self.rocks.iter().enumerate() {
            if Some(i) == own {
                continue;
            }
            let to = r.centre - p;
            let d2 = to.length_squared().max(1e-4);
            let size = 0.8 * r.radius;
            let facing = (n.dot(to) / d2.sqrt()).max(0.0);
            open *= 1.0 - 0.8 * facing * (size * size / d2).min(1.0);
        }
        open
    }
}

impl SceneFrame for Picture {
    fn trace_primary(&self, ray: &Ray) -> Option<Hit> {
        let rock = self.nearest(ray);
        let far = rock.map_or(60.0, |r| r.0);
        if let Some(t) = self.terrain(ray, far) {
            let p = ray.at(t);
            let normal = ground(Vec2::new(p.x, p.z)).1;
            return Some(Hit {
                t,
                position: p,
                normal,
                surface_id: 1,
            });
        }
        rock.map(|(t, normal, i)| Hit {
            t,
            position: ray.at(t),
            normal,
            surface_id: 2 + i as u16,
        })
    }

    fn shade_pair(&self, ray: &Ray, hit: Option<&Hit>) -> (Vec3, f32) {
        let light = &self.lighting;
        let Some(hit) = hit else {
            let sky = light.sample_sky(ray.dir);
            return (sky, 0.62 + 0.12 * ray.dir.y.clamp(0.0, 1.0));
        };
        let p = hit.position;
        let own = (hit.surface_id >= 2).then(|| usize::from(hit.surface_id - 2));
        let (mat, normal) = match own {
            None => {
                let soil = fbm3(p * 1.3, 4);
                let grain = value_noise3(p * 24.0);
                let albedo = Vec3::new(0.07, 0.048, 0.030)
                    .lerp(Vec3::new(0.14, 0.105, 0.065), smoothstep(0.35, 0.65, soil))
                    * (0.78 + 0.44 * grain);
                let rough = bump(p * 7.0);
                (
                    Material::matte(albedo, 0.95),
                    (hit.normal + rough * 0.25).normalize(),
                )
            }
            Some(i) => {
                let rock = &self.rocks[i];
                // Texture lives in the body frame, so that it turns with the rock.
                let q = rock.turn.conjugate() * (p - rock.centre);
                let at = q + Vec3::splat(7.0 * rock.tone);
                let patch = fbm3(at * 5.0, 4);
                let albedo = Vec3::new(0.11, 0.11, 0.115)
                    .lerp(Vec3::new(0.30, 0.25, 0.20), rock.tone)
                    * (0.66 + 0.7 * patch);
                let rough = rock.turn * bump(at * 13.0);
                (
                    Material::matte(albedo, 0.85),
                    (hit.normal + rough * 0.55).normalize(),
                )
            }
        };
        let shadow = self.shadow(p + hit.normal * 0.004);
        let open = self.open(p, hit.normal, own);
        let color = light.shade_beauty(&mat, normal, -ray.dir, shadow, open);
        (
            light.apply_aerial_perspective(color, ray.dir, hit.t),
            light.shade_clay(normal, -ray.dir, shadow, open),
        )
    }
}

/// Gradient of value noise, for roughness finer than the meshes.
fn bump(p: Vec3) -> Vec3 {
    const E: f32 = 0.25;
    let at = value_noise3(p);
    Vec3::new(
        value_noise3(p + Vec3::X * E) - at,
        value_noise3(p + Vec3::Y * E) - at,
        value_noise3(p + Vec3::Z * E) - at,
    ) / E
}

struct View<'a>(&'a Film);

impl Scene for View<'_> {
    fn name(&self) -> &'static str {
        "rolling_rocks"
    }

    fn description(&self) -> &'static str {
        "Rocks roll down a slope and come to rest"
    }

    fn camera(&self, _: f32) -> Camera {
        Camera::look_at(
            Vec3::new(3.6, 4.6, 11.0),
            Vec3::new(0.0, 0.8, 0.0),
            Vec3::Y,
            34.0,
        )
    }

    fn prepare_frame(&self, _: RenderConfig) -> std::io::Result<Box<dyn SceneFrame + '_>> {
        Ok(Box::new(Picture::of(self.0)))
    }

    fn trace_primary(&self, ray: &Ray, _: f32) -> Option<Hit> {
        Picture::of(self.0).trace_primary(ray)
    }

    fn shade_beauty(&self, ray: &Ray, hit: Option<&Hit>, _: f32) -> Vec3 {
        Picture::of(self.0).shade_pair(ray, hit).0
    }

    fn shade_clay(&self, ray: &Ray, hit: Option<&Hit>, _: f32) -> f32 {
        Picture::of(self.0).shade_pair(ray, hit).1
    }
}

fn main() -> std::io::Result<()> {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let number = |i: usize, default: u32| match args.get(i) {
        Some(a) => a.parse().map_err(std::io::Error::other),
        None => Ok(default),
    };
    let first = number(0, 120)?;
    let last = number(1, first)?;
    let every = number(2, 1)?.max(1);
    let (width, height) = (number(3, 640)?, number(4, 360)?);
    let dir = PathBuf::from(args.get(5).map_or("rolling_rocks", String::as_str));
    if last < first || last > 3600 {
        return Err(std::io::Error::other(
            "frames run from FIRST to LAST <= 3600",
        ));
    }
    std::fs::create_dir_all(&dir)?;

    let mut film = Film::new();
    let mut simulated = 0.0;
    for frame in (first..=last).step_by(every as usize) {
        let start = Instant::now();
        film.advance(frame);
        simulated += start.elapsed().as_secs_f64();
        let cfg = RenderConfig {
            width,
            height,
            frame,
            fps: FPS,
            samples: 4,
        };
        let start = Instant::now();
        let out = try_render_dual(&View(&film), &CpuRayonBackend, cfg)?;
        let rendered = start.elapsed().as_secs_f64();
        out.beauty
            .save_png(dir.join(format!("beauty_{frame:04}.png")))?;
        out.clay
            .save_png(dir.join(format!("clay_{frame:04}.png")))?;
        let report = QaReport::evaluate("rolling_rocks", frame, &out);
        let fastest = film
            .world
            .bodies()
            .iter()
            .map(|b| b.velocity().length())
            .fold(0.0, f32::max);
        println!(
            "frame {frame}: {} rocks, fastest {fastest:.3} m/s, {} impacts, render {rendered:.1} s, \
             geometry {:016x}, state {:016x}, qa {}",
            film.released,
            film.impacts,
            out.geometry_hash,
            film.world.state_hash(),
            if report.pass { "pass" } else { "FAIL" }
        );
    }
    println!(
        "{} steps in {simulated:.2} s, {:.2} ms per frame",
        film.steps,
        1000.0 * simulated / f64::from(film.steps.max(1) / STEPS).max(1.0)
    );
    Ok(())
}
