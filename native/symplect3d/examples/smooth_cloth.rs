//! Drops a silk square of 96 x 96 vertices onto a ball and renders it through a [Bvh] over
//! its triangles, as Beauty and Clay. FACTOR 0 draws the triangles of the simulation, any
//! other factor the mesh of [Cloth::refined_mesh], whose shadow outlines are smooth.
//!
//! ```bash
//! cargo run --release --example smooth_cloth -- [FACTOR] [WIDTH] [HEIGHT] [DIR]
//! ```

use std::path::PathBuf;
use std::time::Instant;

use symplect3d::backend::CpuRayonBackend;
use symplect3d::bvh::{ray_triangle, Aabb, Bvh};
use symplect3d::camera::Camera;
use symplect3d::cloth::{Cloth, ClothStep, Fabric};
use symplect3d::field::WindField;
use symplect3d::glam::{Vec2, Vec3};
use symplect3d::material::{LightingRig, Material};
use symplect3d::math::Ray;
use symplect3d::qa::QaReport;
use symplect3d::render::{try_render_dual, RenderConfig, Scene};
use symplect3d::sdf::{sd_sphere, Hit, SdfSample};

const SIDE: usize = 96;
const FRAMES: u32 = 45;
const BALL: Vec3 = Vec3::new(0.0, 0.6, 0.0);
const RADIUS: f32 = 0.3;
const FLOOR_ID: u16 = 0;
const BALL_ID: u16 = 1;
const CLOTH_ID: u16 = 2;
/// The sheet rests slightly inside its colliders in places, so it wins over a solid that is
/// less than this far in front of it.
const SINK: f32 = 3e-3;

struct Sheet {
    positions: Vec<Vec3>,
    normals: Vec<Vec3>,
    triangles: Vec<[u32; 3]>,
    tree: Bvh,
}

impl Sheet {
    fn new(cloth: &Cloth, factor: usize) -> Result<Self, Box<dyn std::error::Error>> {
        let (positions, normals, triangles) = if factor == 0 {
            let (columns, rows) = (cloth.columns(), cloth.rows());
            let positions = (0..cloth.positions.len())
                .map(|i| cloth.positions.get(i))
                .collect();
            let normals = (0..rows)
                .flat_map(|row| (0..columns).map(move |column| cloth.normal(column, row)))
                .collect();
            let mut triangles = Vec::new();
            for row in 1..rows {
                for column in 1..columns {
                    let d = (row * columns + column) as u32;
                    let [a, b, c] = [d - columns as u32 - 1, d - columns as u32, d - 1];
                    triangles.extend([[a, c, b], [b, c, d]]);
                }
            }
            (positions, normals, triangles)
        } else {
            let mesh = cloth.refined_mesh(factor)?;
            (mesh.positions, mesh.normals, mesh.triangles)
        };
        let boxes: Vec<Aabb> = triangles
            .iter()
            .map(|t: &[u32; 3]| {
                let [a, b, c]: [Vec3; 3] = t.map(|i| positions[i as usize]);
                Aabb::new(a.min(b).min(c), a.max(b).max(c))
            })
            .collect();
        let tree = Bvh::new(&boxes)?;
        Ok(Self {
            positions,
            normals,
            triangles,
            tree,
        })
    }

    fn hit(&self, ray: &Ray, t_max: f32, i: u32) -> Option<(f32, f32, f32)> {
        let [a, b, c] = self.triangles[i as usize].map(|i| self.positions[i as usize]);
        ray_triangle(ray, t_max, a, b, c)
    }
}

/// The floor and the ball, seen from outside.
fn solids(ray: &Ray) -> Option<Hit> {
    let floor = (ray.dir.y < 0.0)
        .then_some(-ray.origin.y / ray.dir.y)
        .filter(|&t| t > 0.0 && t < 50.0)
        .map(|t| Hit {
            t,
            position: ray.at(t),
            normal: Vec3::Y,
            surface_id: FLOOR_ID,
        });
    let to = ray.origin - BALL;
    let b = to.dot(ray.dir);
    let under = b * b - (to.length_squared() - RADIUS * RADIUS);
    let t = -b - under.max(0.0).sqrt();
    if under > 0.0 && t > 0.0 && floor.is_none_or(|f| t < f.t) {
        return Some(Hit {
            t,
            position: ray.at(t),
            normal: (ray.at(t) - BALL) / RADIUS,
            surface_id: BALL_ID,
        });
    }
    floor
}

struct Drape {
    sheet: Sheet,
    lighting: LightingRig,
}

impl Scene for Drape {
    fn name(&self) -> &'static str {
        "smooth_cloth"
    }

    fn description(&self) -> &'static str {
        "silk over a ball, drawn through a bounding volume hierarchy"
    }

    fn camera(&self, _: f32) -> Camera {
        Camera::look_at(
            Vec3::new(1.0, 1.45, 1.35),
            Vec3::new(0.0, 0.55, 0.0),
            Vec3::Y,
            40.0,
        )
    }

    fn trace_primary(&self, ray: &Ray, _: f32) -> Option<Hit> {
        let solid = solids(ray);
        let far = solid.map_or(50.0, |s| s.t + SINK);
        let sheet = &self.sheet;
        let nearest = sheet.tree.closest(ray, far, |i, limit| {
            sheet.hit(ray, limit, i).map(|hit| hit.0)
        });
        let Some((t, i)) = nearest else {
            return solid;
        };
        let (_, u, v) = sheet.hit(ray, f32::INFINITY, i)?;
        let [a, b, c] = sheet.triangles[i as usize].map(|i| sheet.normals[i as usize]);
        let normal = (a * (1.0 - u - v) + b * u + c * v).normalize_or(Vec3::Y);
        Some(Hit {
            t,
            position: ray.at(t),
            // Both sides of the sheet are seen.
            normal: if normal.dot(ray.dir) > 0.0 {
                -normal
            } else {
                normal
            },
            surface_id: CLOTH_ID,
        })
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
        let mut shadow = 0.0;
        if hit.normal.dot(light.sun_dir) > 0.0 {
            let to_sun = Ray::new(hit.position + hit.normal * 1e-3, light.sun_dir);
            let sheet = &self.sheet;
            let covered = sheet.tree.any(&to_sun, 10.0, |i, limit| {
                sheet.hit(&to_sun, limit, i).is_some()
            });
            let by_ball = solids(&to_sun).is_some_and(|s| s.surface_id == BALL_ID);
            if !covered && !by_ball {
                shadow = 1.0;
            }
        }
        let albedo = match hit.surface_id {
            FLOOR_ID => Vec3::new(0.34, 0.31, 0.27),
            BALL_ID => Vec3::new(0.10, 0.16, 0.24),
            _ => Vec3::new(0.52, 0.09, 0.08),
        };
        let material = Material::matte(albedo, 0.6);
        (
            light.shade_beauty(&material, hit.normal, -ray.dir, shadow, 1.0),
            light.shade_clay(hit.normal, -ray.dir, shadow, 1.0),
        )
    }
}

/// The sheet after it has fallen onto the ball in a light wind.
fn drape(backend: &CpuRayonBackend) -> Result<Cloth, &'static str> {
    let wind = WindField {
        base_velocity: Vec3::new(1.5, 0.0, 0.4),
        gust_amplitude: 0.8,
        gust_frequency_hz: 0.5,
        turbulence_scale: 1.5,
    };
    let scene =
        |p: Vec3| SdfSample::new(p.y, 0).union(SdfSample::new(sd_sphere(p - BALL, RADIUS), 1));
    let place = |uv: Vec2| Vec3::new(uv.x - 0.5, 0.95, uv.y - 0.5);
    let mut cloth = Cloth::new(SIDE, SIDE, Vec2::ONE, Fabric::SILK, place)?;
    for frame in 0..FRAMES {
        let t = frame as f32 / 30.0;
        cloth.step_with(backend, ClothStep::default(), wind.at_time(t), scene)?;
    }
    Ok(cloth)
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let mut args = std::env::args().skip(1);
    let mut number = |default: u32| args.next().map_or(Ok(default), |v| v.parse());
    let (factor, width, height) = (number(4)?, number(640)?, number(360)?);
    let out = args.next().map(PathBuf::from);
    if args.next().is_some() {
        return Err("usage: smooth_cloth [FACTOR] [WIDTH] [HEIGHT] [DIR]".into());
    }
    let cfg = RenderConfig {
        width,
        height,
        frame: 0,
        fps: 30,
        samples: 4,
    };
    let backend = CpuRayonBackend::new();
    let cloth = drape(&backend)?;
    let start = Instant::now();
    let scene = Drape {
        sheet: Sheet::new(&cloth, factor as usize)?,
        lighting: LightingRig {
            sun_dir: Vec3::new(-0.55, 0.70, 0.30).normalize(),
            sun_color: Vec3::new(3.4, 3.1, 2.7),
            sky_zenith: Vec3::new(0.18, 0.34, 0.68),
            sky_horizon: Vec3::new(0.60, 0.70, 0.84),
            ground_bounce: Vec3::new(0.24, 0.20, 0.16),
            fog_density: 0.0,
        },
    };
    println!(
        "factor {factor}: {} triangles, mesh and tree in {:.1} ms, state {:016x}",
        scene.sheet.triangles.len(),
        start.elapsed().as_secs_f64() * 1e3,
        cloth.state_hash()
    );
    let start = Instant::now();
    let pair = try_render_dual(&scene, &backend, cfg)?;
    println!(
        "render at {width}x{height}: {:.1} s",
        start.elapsed().as_secs_f64()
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
