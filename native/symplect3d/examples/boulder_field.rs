//! Renders a slope strewn with boulders as Beauty and Clay. A few rock meshes are placed
//! tens of thousands of times in a two level tree: the outer [Bvh] holds the boxes of the
//! instances and each mesh has its own [Bvh] over its triangles. Shadows use [Bvh::any].
//! Prints the timings, the number of camera rays that met the back of a triangle and the QA
//! report. Such a ray can only run exactly through a shared edge on an outline, where the
//! triangles in front and behind are at the same distance.
//!
//! ```bash
//! cargo run --release --example boulder_field -- [WIDTH] [HEIGHT] [SAMPLES] [DIR]
//! ```
use std::collections::HashMap;
use std::io;
use std::path::PathBuf;
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::Instant;

use symplect3d::backend::CpuRayonBackend;
use symplect3d::bvh::{ray_triangle, Aabb, Bvh};
use symplect3d::camera::Camera;
use symplect3d::glam::{Mat3, Vec3};
use symplect3d::material::{LightingRig, Material};
use symplect3d::math::portable::{cos, powf, sin};
use symplect3d::math::{fbm3, Ray};
use symplect3d::qa::QaReport;
use symplect3d::render::{try_render_dual, RenderConfig, Scene};
use symplect3d::sdf::Hit;

const MESHES: usize = 6;
/// Subdivisions of an icosahedron, 20 * 4^4 = 5120 triangles per rock.
const LEVELS: u32 = 4;
/// Rocks across and up the slope, 44000 in all. Their numbers must fit `Hit::surface_id`.
const ACROSS: u32 = 200;
const ALONG: u32 = 220;
const GROUND: u16 = 0;
/// Rise of the slope per metre toward -z.
const RISE: f32 = 0.35;
/// Offset of shadow rays from the surface, in metres.
const LIFT: f32 = 1e-3;

/// A number in `[0, 1)` that depends only on its arguments.
fn random(a: u32, b: u32) -> f32 {
    let mut x = a.wrapping_mul(0x9e37_79b9) ^ b.wrapping_mul(0x85eb_ca6b) ^ 0x5851_f42d;
    x = (x ^ (x >> 16)).wrapping_mul(0x7feb_352d);
    x = (x ^ (x >> 15)).wrapping_mul(0x846c_a68b);
    (x >> 8) as f32 / 16_777_216.0
}

fn unit_vector(a: u32, b: u32) -> Vec3 {
    let y = random(a, b) * 2.0 - 1.0;
    let angle = random(a, b + 1) * std::f32::consts::TAU;
    let r = (1.0 - y * y).max(0.0).sqrt();
    Vec3::new(r * cos(angle), y, r * sin(angle))
}

struct Mesh {
    positions: Vec<Vec3>,
    triangles: Vec<[u32; 3]>,
    tree: Bvh,
}

impl Mesh {
    /// A closed, outward wound rock of about unit radius: a subdivided icosahedron with
    /// flat cuts and rough faces. Vertices only move along their direction from the centre,
    /// so the surface cannot fold over itself.
    fn rock(seed: u32) -> io::Result<Self> {
        let g = (1.0 + 5.0_f32.sqrt()) / 2.0;
        let mut positions: Vec<Vec3> = [
            (-1.0, g, 0.0),
            (1.0, g, 0.0),
            (-1.0, -g, 0.0),
            (1.0, -g, 0.0),
            (0.0, -1.0, g),
            (0.0, 1.0, g),
            (0.0, -1.0, -g),
            (0.0, 1.0, -g),
            (g, 0.0, -1.0),
            (g, 0.0, 1.0),
            (-g, 0.0, -1.0),
            (-g, 0.0, 1.0),
        ]
        .iter()
        .map(|&(x, y, z)| Vec3::new(x, y, z).normalize())
        .collect();
        let mut triangles: Vec<[u32; 3]> = vec![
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
        for _ in 0..LEVELS {
            let mut middles = HashMap::new();
            let mut finer = Vec::with_capacity(triangles.len() * 4);
            for [a, b, c] in triangles {
                let mut middle = |p: u32, q: u32| {
                    *middles.entry((p.min(q), p.max(q))).or_insert_with(|| {
                        let m = (positions[p as usize] + positions[q as usize]).normalize();
                        positions.push(m);
                        positions.len() as u32 - 1
                    })
                };
                let [ab, bc, ca] = [middle(a, b), middle(b, c), middle(c, a)];
                finer.extend([[a, ab, ca], [b, bc, ab], [c, ca, bc], [ab, bc, ca]]);
            }
            triangles = finer;
        }
        let shift = Vec3::splat(seed as f32 * 17.3);
        let cuts: Vec<(Vec3, f32)> = (0..11)
            .map(|i| {
                let depth = 0.62 + 0.3 * random(seed, 100 + i);
                (unit_vector(seed, 200 + 2 * i), depth)
            })
            .collect();
        let squash = Vec3::new(
            1.0,
            0.55 + 0.35 * random(seed, 1),
            0.7 + 0.4 * random(seed, 2),
        );
        for p in &mut positions {
            let dir = *p;
            let mut radius = 1.0 + 0.7 * (fbm3(dir * 1.7 + shift, 3) - 0.5);
            for &(normal, depth) in &cuts {
                let along = dir.dot(normal) * radius;
                if along > depth {
                    radius *= depth / along;
                }
            }
            radius *= 1.0 + 0.16 * (fbm3(dir * 7.0 + shift, 3) - 0.5);
            *p = dir * radius * squash;
        }
        let boxes: Vec<Aabb> = triangles
            .iter()
            .map(|t| {
                let [a, b, c] = t.map(|i| positions[i as usize]);
                Aabb::new(a.min(b).min(c), a.max(b).max(c))
            })
            .collect();
        let tree = Bvh::new(&boxes)?;
        Ok(Self {
            positions,
            triangles,
            tree,
        })
    }

    fn corners(&self, triangle: u32) -> [Vec3; 3] {
        self.triangles[triangle as usize].map(|i| self.positions[i as usize])
    }

    fn closest(&self, ray: &Ray, t_max: f32) -> Option<(f32, u32)> {
        self.tree.closest(ray, t_max, |i, limit| {
            let [a, b, c] = self.corners(i);
            ray_triangle(ray, limit, a, b, c).map(|hit| hit.0)
        })
    }

    fn any(&self, ray: &Ray, t_max: f32) -> bool {
        self.tree.any(ray, t_max, |i, limit| {
            let [a, b, c] = self.corners(i);
            ray_triangle(ray, limit, a, b, c).is_some()
        })
    }
}

/// A rotated, scaled and moved copy of a mesh.
struct Rock {
    mesh: usize,
    turn: Mat3,
    scale: f32,
    centre: Vec3,
    tone: f32,
}

impl Rock {
    /// The ray in the frame of the mesh. The direction is divided by the scale as well, so
    /// distances along it are those of the world ray.
    fn local(&self, ray: &Ray) -> Ray {
        let back = self.turn.transpose();
        Ray {
            origin: back * (ray.origin - self.centre) / self.scale,
            dir: back * ray.dir / self.scale,
        }
    }
}

struct Field {
    meshes: Vec<Mesh>,
    rocks: Vec<Rock>,
    tree: Bvh,
    lighting: LightingRig,
    back_faces: AtomicU64,
}

fn ground_normal() -> Vec3 {
    Vec3::new(0.0, 1.0, RISE).normalize()
}

impl Field {
    fn new() -> io::Result<Self> {
        let meshes = (0..MESHES)
            .map(|i| Mesh::rock(i as u32 + 1))
            .collect::<io::Result<Vec<_>>>()?;
        let mut rocks = Vec::new();
        for row in 0..ALONG {
            for column in 0..ACROSS {
                let id = row * ACROSS + column;
                let x = -32.0 + 64.0 * (column as f32 + random(id, 0)) / ACROSS as f32;
                let z = 8.0 - 72.0 * (row as f32 + random(id, 1)) / ALONG as f32;
                // Many small stones and a few large blocks.
                let scale = 0.085 * powf(1.0 - 0.988 * random(id, 2), -0.55);
                let up = (ground_normal() + unit_vector(id, 3) * 0.45).normalize();
                let angle = random(id, 5) * std::f32::consts::TAU;
                let side = up.cross(Vec3::new(sin(angle), 0.0, cos(angle))).normalize();
                rocks.push(Rock {
                    mesh: (random(id, 6) * MESHES as f32) as usize,
                    turn: Mat3::from_cols(side, up, side.cross(up)),
                    scale,
                    centre: Vec3::new(x, -RISE * z, z) + ground_normal() * (0.3 * scale),
                    tone: random(id, 7),
                });
            }
        }
        let boxes: Vec<Aabb> = rocks
            .iter()
            .map(|rock| {
                let (mut low, mut high) = (Vec3::INFINITY, Vec3::NEG_INFINITY);
                for &p in &meshes[rock.mesh].positions {
                    let world = rock.turn * p * rock.scale + rock.centre;
                    low = low.min(world);
                    high = high.max(world);
                }
                // The mesh is tested in its own frame, which rounds differently.
                let pad = Vec3::splat(1e-5 * (rock.scale + rock.centre.length()));
                Aabb::new(low - pad, high + pad)
            })
            .collect();
        let tree = Bvh::new(&boxes)?;
        Ok(Self {
            meshes,
            rocks,
            tree,
            lighting: LightingRig {
                sun_dir: Vec3::new(-0.80, 0.42, 0.22).normalize(),
                sun_color: Vec3::new(3.4, 2.9, 2.25),
                sky_zenith: Vec3::new(0.18, 0.34, 0.68),
                sky_horizon: Vec3::new(0.60, 0.70, 0.84),
                ground_bounce: Vec3::new(0.24, 0.19, 0.14),
                fog_density: 0.004,
            },
            back_faces: AtomicU64::new(0),
        })
    }

    fn trace(&self, ray: &Ray) -> Option<Hit> {
        let normal = ground_normal();
        let approach = ray.dir.dot(normal);
        let ground = (approach < 0.0)
            .then(|| -ray.origin.dot(normal) / approach)
            .filter(|&t| t > 0.0 && t < 200.0);
        let rock = self.tree.closest(ray, ground.unwrap_or(200.0), |i, limit| {
            let rock = &self.rocks[i as usize];
            let hit = self.meshes[rock.mesh].closest(&rock.local(ray), limit);
            hit.map(|hit| hit.0)
        });
        let Some((t, i)) = rock else {
            return ground.map(|t| Hit {
                t,
                position: ray.at(t),
                normal,
                surface_id: GROUND,
            });
        };
        let rock = &self.rocks[i as usize];
        let mesh = &self.meshes[rock.mesh];
        // The same query again, to learn which triangle it was.
        let (_, triangle) = mesh.closest(&rock.local(ray), f32::INFINITY)?;
        let [a, b, c] = mesh.corners(triangle);
        let normal = (rock.turn * (b - a).cross(c - a)).normalize_or(Vec3::Y);
        if normal.dot(ray.dir) > 0.0 {
            self.back_faces.fetch_add(1, Ordering::Relaxed);
        }
        Some(Hit {
            t,
            position: ray.at(t),
            normal,
            surface_id: i as u16 + 1,
        })
    }

    /// 1 in sunlight, 0 in the shadow of a rock.
    fn sunlight(&self, hit: &Hit) -> f32 {
        if hit.normal.dot(self.lighting.sun_dir) <= 0.0 {
            return 0.0;
        }
        let ray = Ray::new(hit.position + hit.normal * LIFT, self.lighting.sun_dir);
        let blocked = self.tree.any(&ray, 100.0, |i, limit| {
            let rock = &self.rocks[i as usize];
            self.meshes[rock.mesh].any(&rock.local(&ray), limit)
        });
        if blocked {
            0.0
        } else {
            1.0
        }
    }

    fn albedo(&self, hit: &Hit) -> Vec3 {
        let p = hit.position;
        if hit.surface_id == GROUND {
            let grit = fbm3(p * 9.0, 3);
            return Vec3::new(0.11, 0.08, 0.052) * (0.6 + 0.8 * grit);
        }
        let tone = self.rocks[usize::from(hit.surface_id) - 1].tone;
        let grain = fbm3(p * 23.0, 3);
        Vec3::new(0.20, 0.19, 0.175).lerp(Vec3::new(0.21, 0.13, 0.075), tone * tone)
            * (0.65 + 0.7 * grain)
    }
}

impl Scene for Field {
    fn name(&self) -> &'static str {
        "boulder_field"
    }

    fn description(&self) -> &'static str {
        "instanced boulders on a slope in a two level bounding volume hierarchy"
    }

    fn camera(&self, _: f32) -> Camera {
        Camera::look_at(
            Vec3::new(2.0, 2.3, 9.5),
            Vec3::new(0.0, 2.1, -2.0),
            Vec3::Y,
            44.0,
        )
    }

    fn trace_primary(&self, ray: &Ray, _: f32) -> Option<Hit> {
        self.trace(ray)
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
            return (light.sample_sky(ray.dir), 0.55);
        };
        let shadow = self.sunlight(hit);
        // Darker close to the ground, where the neighbours hide the sky.
        let above = hit.position.dot(ground_normal());
        let ao = 0.5 + 0.5 * (above / 0.25).clamp(0.0, 1.0);
        let material = Material::matte(self.albedo(hit), 0.9);
        let beauty = light.shade_beauty(&material, hit.normal, -ray.dir, shadow, ao);
        (
            light.apply_aerial_perspective(beauty, ray.dir, hit.t),
            light.shade_clay(hit.normal, -ray.dir, shadow, ao),
        )
    }
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let mut args = std::env::args().skip(1);
    let mut number = |default: u32| args.next().map_or(Ok(default), |v| v.parse());
    let (width, height, samples) = (number(640)?, number(360)?, number(4)?);
    let out = args.next().map(PathBuf::from);
    if args.next().is_some() {
        return Err("usage: boulder_field [WIDTH] [HEIGHT] [SAMPLES] [DIR]".into());
    }
    let cfg = RenderConfig {
        width,
        height,
        frame: 0,
        fps: 30,
        samples,
    };
    let start = Instant::now();
    let scene = Field::new()?;
    let triangles: usize = scene
        .rocks
        .iter()
        .map(|rock| scene.meshes[rock.mesh].triangles.len())
        .sum();
    println!(
        "{} rocks, {triangles} instanced triangles, built in {:.0} ms",
        scene.rocks.len(),
        start.elapsed().as_secs_f64() * 1e3
    );
    let start = Instant::now();
    let pair = try_render_dual(&scene, &CpuRayonBackend::new(), cfg)?;
    println!(
        "render at {width}x{height}, {samples} spp: {:.1} s",
        start.elapsed().as_secs_f64()
    );
    println!(
        "camera rays on the back of a triangle: {}",
        scene.back_faces.load(Ordering::Relaxed)
    );
    let qa = QaReport::evaluate(scene.name(), cfg.frame, &pair);
    println!("{}", qa.to_json());
    if let Some(dir) = out {
        std::fs::create_dir_all(&dir)?;
        pair.beauty.save_png(dir.join("beauty.png"))?;
        pair.clay.save_png(dir.join("clay.png"))?;
        qa.save_json(dir.join("qa.json"))?;
    }
    if qa.pass {
        Ok(())
    } else {
        Err("QA failed".into())
    }
}
