//! Exact motion on a scene with moving rigid shapes, still surfaces and a moving camera. No
//! shape casts a shadow, so a correct still surface looks the same in two frames once the
//! motion is undone. A second picture of the next frame slides the pattern of the still
//! surfaces by 3 pixels, the typical fault of a texture that uses the wrong coordinates.
//!
//! ```bash
//! cargo run --release --example moving_shapes -- DIR
//! python3 scripts/qa_diagnostics.py --beauty DIR/beauty_0000.png --clay DIR/clay_0000.png \
//!     --next-beauty DIR/beauty_0001.png --motion DIR/motion_0000.flo
//! ```
//!
//! Then replace `beauty_0001.png` with `slid_0001.png` and compare the reports. Prints the
//! error of the predicted positions: how far from the moved point a ray through the pixel
//! position of the flow meets the next frame.
use std::io;
use std::path::Path;

use symplect3d::backend::CpuRayonBackend;
use symplect3d::camera::Camera;
use symplect3d::glam::{Vec2, Vec3};
use symplect3d::math::portable::{cos, sin};
use symplect3d::math::{fbm2, Ray};
use symplect3d::motion::{try_render_motion, MotionField, Visibility};
use symplect3d::render::{try_render_dual, RenderConfig, Scene};
use symplect3d::sdf::Hit;

pub const GROUND: u16 = 1;
pub const WALL: u16 = 2;
pub const POST: u16 = 3;
pub const BALL: u16 = 4;
pub const FLYING_BALL: u16 = 5;
pub const CRATE: u16 = 6;
/// IDs of the surfaces that stand still.
pub const STILL: [u16; 4] = [GROUND, WALL, POST, BALL];

const WALL_Z: f32 = 4.0;
const POST_AXIS: Vec2 = Vec2::new(-1.6, 1.2);
const POST_RADIUS: f32 = 0.22;
const POST_HEIGHT: f32 = 2.2;
const BALL_CENTER: Vec3 = Vec3::new(1.5, 0.55, 1.0);
const BALL_RADIUS: f32 = 0.55;
const FLYING_RADIUS: f32 = 0.3;
const CRATE_HALF: Vec3 = Vec3::new(0.35, 0.25, 0.3);
const VFOV: f32 = 45.0;

/// Where a moving shape is: turned about its vertical axis, then moved.
#[derive(Clone, Copy)]
pub struct Pose {
    center: Vec3,
    yaw: f32,
}

impl Pose {
    pub fn of(surface_id: u16, time: f32) -> Option<Self> {
        match surface_id {
            FLYING_BALL => Some(Self {
                center: Vec3::new(-0.8 + 3.0 * time, 1.6 + 0.4 * sin(5.0 * time), -0.2),
                yaw: 0.0,
            }),
            CRATE => Some(Self {
                center: Vec3::new(0.2 - 1.5 * time, 0.8, -0.1 + 0.6 * time),
                yaw: 0.5 + 2.5 * time,
            }),
            _ => None,
        }
    }

    fn turn(v: Vec3, yaw: f32) -> Vec3 {
        let (s, c) = (sin(yaw), cos(yaw));
        Vec3::new(c * v.x + s * v.z, v.y, c * v.z - s * v.x)
    }

    pub fn local(&self, world: Vec3) -> Vec3 {
        Self::turn(world - self.center, -self.yaw)
    }

    pub fn world(&self, local: Vec3) -> Vec3 {
        Self::turn(local, self.yaw) + self.center
    }
}

/// Ray parameter and normal of the nearest entry into a sphere.
fn sphere(ray: &Ray, center: Vec3, radius: f32) -> Option<(f32, Vec3)> {
    let to = center - ray.origin;
    let along = to.dot(ray.dir);
    let gap = radius * radius - (to - ray.dir * along).length_squared();
    let t = along - gap.max(0.0).sqrt();
    (gap > 0.0 && t > 0.0).then(|| (t, (ray.at(t) - center) / radius))
}

fn post(ray: &Ray) -> Option<(f32, Vec3)> {
    let origin = Vec2::new(ray.origin.x, ray.origin.z) - POST_AXIS;
    let dir = Vec2::new(ray.dir.x, ray.dir.z);
    let along = -origin.dot(dir) / dir.length_squared();
    let gap = POST_RADIUS * POST_RADIUS - (origin + dir * along).length_squared();
    let t = along - (gap.max(0.0) / dir.length_squared()).sqrt();
    let p = ray.at(t);
    let normal = Vec3::new(p.x - POST_AXIS.x, 0.0, p.z - POST_AXIS.y) / POST_RADIUS;
    (gap > 0.0 && t > 0.0 && (0.0..=POST_HEIGHT).contains(&p.y)).then_some((t, normal))
}

fn crate_box(ray: &Ray, pose: Pose) -> Option<(f32, Vec3)> {
    let origin = pose.local(ray.origin);
    let dir = Pose::turn(ray.dir, -pose.yaw);
    let a = (-CRATE_HALF - origin) / dir;
    let b = (CRATE_HALF - origin) / dir;
    let enter = a.min(b);
    let (t, leave) = (enter.max_element(), a.max(b).min_element());
    let face = Vec3::new(
        f32::from(enter.x == t),
        f32::from(enter.y == t),
        f32::from(enter.z == t),
    );
    let normal = Pose::turn(-face * dir.signum(), pose.yaw).normalize();
    (t > 0.0 && t <= leave).then_some((t, normal))
}

/// `height` is that of the picture, for the size of a pixel. `slide_px` moves the pattern of
/// the still surfaces that many pixels to the right.
#[derive(Clone, Copy)]
pub struct MovingShapes {
    pub height: u32,
    pub slide_px: f32,
}

impl MovingShapes {
    fn color(&self, ray: &Ray, hit: &Hit, time: f32) -> Vec3 {
        let p = match Pose::of(hit.surface_id, time) {
            Some(pose) => pose.local(hit.position),
            None => {
                let camera = self.camera(time);
                let depth = (hit.position - camera.position).dot(camera.forward);
                let pixel = 2.0 * camera.tan_half_fov * depth / self.height as f32;
                hit.position - camera.right * (self.slide_px * pixel)
            }
        };
        // Noise on a slanted plane through the point, so that every face gets a pattern.
        let uv = Vec2::new(p.x + 0.7 * p.z, p.y - 0.7 * p.z);
        let noise = fbm2(uv * 6.0, 3);
        let tint = match hit.surface_id {
            GROUND => Vec3::new(0.35, 0.30, 0.22),
            WALL => Vec3::new(0.45, 0.42, 0.40),
            POST => Vec3::new(0.30, 0.20, 0.12),
            BALL => Vec3::new(0.15, 0.30, 0.55),
            FLYING_BALL => Vec3::new(0.60, 0.15, 0.10),
            _ => Vec3::new(0.20, 0.45, 0.15),
        };
        let light = 0.4 + 0.8 * hit.normal.dot(-ray.dir).max(0.0);
        tint * (0.2 + 1.8 * noise) * light
    }
}

impl Scene for MovingShapes {
    fn name(&self) -> &'static str {
        "moving_shapes"
    }

    fn description(&self) -> &'static str {
        "Moving rigid shapes before still surfaces, seen by a moving camera"
    }

    fn camera(&self, time: f32) -> Camera {
        let position = Vec3::new(0.3 * time, 1.7 + 0.1 * time, -4.5 + 0.4 * time);
        Camera::look_at(position, Vec3::new(0.0, 0.9, 0.5), Vec3::Y, VFOV)
    }

    fn trace_primary(&self, ray: &Ray, time: f32) -> Option<Hit> {
        let ground = -ray.origin.y / ray.dir.y;
        let wall = (WALL_Z - ray.origin.z) / ray.dir.z;
        let flying = Pose::of(FLYING_BALL, time)?;
        let shapes = [
            (GROUND, (ground > 0.0).then_some((ground, Vec3::Y))),
            (WALL, (wall > 0.0).then_some((wall, Vec3::NEG_Z))),
            (POST, post(ray)),
            (BALL, sphere(ray, BALL_CENTER, BALL_RADIUS)),
            (FLYING_BALL, sphere(ray, flying.center, FLYING_RADIUS)),
            (CRATE, crate_box(ray, Pose::of(CRATE, time)?)),
        ];
        shapes
            .into_iter()
            // The wall ends 3 m up, below the sky.
            .filter_map(|(id, found)| found.map(|(t, normal)| (id, t, normal)))
            .filter(|&(id, t, _)| id != WALL || ray.at(t).y <= 3.0)
            .min_by(|a, b| a.1.total_cmp(&b.1))
            .map(|(surface_id, t, normal)| Hit {
                t,
                position: ray.at(t),
                normal,
                surface_id,
            })
    }

    fn shade_beauty(&self, ray: &Ray, hit: Option<&Hit>, time: f32) -> Vec3 {
        hit.map_or(Vec3::new(0.3, 0.45, 0.7), |h| self.color(ray, h, time))
    }

    fn shade_clay(&self, ray: &Ray, hit: Option<&Hit>, _time: f32) -> f32 {
        hit.map_or(0.6, |h| 0.1 + 0.6 * h.normal.dot(-ray.dir).max(0.0))
    }

    fn position_at(&self, hit: &Hit, from: f32, to: f32) -> Option<Vec3> {
        match (Pose::of(hit.surface_id, from), Pose::of(hit.surface_id, to)) {
            (Some(now), Some(then)) => Some(then.world(now.local(hit.position))),
            _ => Some(hit.position),
        }
    }
}

/// Distances in metres, for every visible pixel, between the point of the pixel moved to the
/// next frame and the point where a ray through `centre + flow` meets that frame.
pub fn prediction_errors(
    scene: &MovingShapes,
    cfg: RenderConfig,
    motion: &MotionField,
) -> Vec<(u16, f32)> {
    let next = RenderConfig {
        frame: cfg.frame + 1,
        ..cfg
    };
    let (from, to) = (cfg.time_sec(), next.time_sec());
    let (camera, next_camera) = (scene.camera(from), scene.camera(to));
    let (width, height) = (cfg.width, cfg.height);
    let mut errors = Vec::new();
    for (i, visibility) in motion.visibility.iter().enumerate() {
        if *visibility != Visibility::Visible {
            continue;
        }
        let (x, y) = (i as u32 % width, i as u32 / width);
        let ray = camera.ray(x, y, width, height, (0.5, 0.5));
        let id = motion.surface_id[i];
        let point = scene.trace_primary(&ray, from).map_or(Vec3::NAN, |h| {
            match (Pose::of(id, from), Pose::of(id, to)) {
                (Some(now), Some(then)) => then.world(now.local(h.position)),
                _ => h.position,
            }
        });
        let seen = Vec2::new(x as f32 + 0.5, y as f32 + 0.5) + motion.flow[i];
        let (column, row) = (seen.x.floor(), seen.y.floor());
        let inside = (seen.x - column, seen.y - row);
        let ray = next_camera.ray(column as u32, row as u32, width, height, inside);
        let met = scene.trace_primary(&ray, to);
        errors.push((
            id,
            met.map_or(f32::INFINITY, |h| h.position.distance(point)),
        ));
    }
    errors
}

fn main() -> io::Result<()> {
    let Some(dir) = std::env::args_os().nth(1) else {
        return Err(io::Error::other("usage: moving_shapes DIR"));
    };
    let dir = Path::new(&dir);
    std::fs::create_dir_all(dir)?;
    let cfg = RenderConfig {
        width: 640,
        height: 360,
        frame: 0,
        fps: 30,
        samples: 4,
    };
    let next = RenderConfig { frame: 1, ..cfg };
    let scene = MovingShapes {
        height: cfg.height,
        slide_px: 0.0,
    };
    let slid = MovingShapes {
        slide_px: 3.0,
        ..scene
    };
    let backend = CpuRayonBackend::new();
    let now = try_render_dual(&scene, &backend, cfg)?;
    now.beauty.save_png(dir.join("beauty_0000.png"))?;
    now.clay.save_png(dir.join("clay_0000.png"))?;
    let then = try_render_dual(&scene, &backend, next)?;
    then.beauty.save_png(dir.join("beauty_0001.png"))?;
    try_render_dual(&slid, &backend, next)?
        .beauty
        .save_png(dir.join("slid_0001.png"))?;
    let motion = try_render_motion(&scene, &backend, cfg, None)?;
    motion.save_flo(dir.join("motion_0000.flo"))?;
    motion.save_visibility_png(dir.join("motion_0000_mask.png"))?;
    motion.save_surface_id_png(dir.join("motion_0000_ids.png"))?;

    let mut errors: Vec<f32> = prediction_errors(&scene, cfg, &motion)
        .into_iter()
        .map(|(_, error)| error)
        .collect();
    errors.sort_by(f32::total_cmp);
    let count = |v| motion.visibility.iter().filter(|&&own| own == v).count();
    println!(
        "visible {} hidden {} outside {} unknown {}",
        count(Visibility::Visible),
        count(Visibility::Hidden),
        count(Visibility::Outside),
        count(Visibility::Unknown)
    );
    if let Some(&max) = errors.last() {
        let at = |share: f32| errors[(share * (errors.len() - 1) as f32) as usize] * 1000.0;
        println!(
            "prediction error in mm: median {:.4}, 99% {:.4}, max {:.3}",
            at(0.5),
            at(0.99),
            max * 1000.0
        );
    }
    Ok(())
}
