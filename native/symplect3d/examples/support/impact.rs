// SPDX-License-Identifier: MIT
//! Impact Take — procedural collision and rendering for the PHY example.
//! See impact_take.rs for the design credit and pinned source.

use std::fs;
use std::io;
use std::path::{Path, PathBuf};

use symplect3d::backend::CpuRayonBackend;
use symplect3d::bvh::ray_triangle;
use symplect3d::camera::Camera;
use symplect3d::glam::{Vec2, Vec3};
use symplect3d::material::{LightingRig, Material};
use symplect3d::math::{hash_u32, Ray};
use symplect3d::render::{try_render_dual, DualRenderOutput, RenderConfig, Scene};
use symplect3d::rigid::{ContactMaterial, RigidBody, RigidShape, RigidWorld};
use symplect3d::sdf::Hit;

use super::take::{Case, Pose, Snapshot};

const HZ: u32 = 240;
pub const CASE: Case = Case {
    version: u32::from_le_bytes(*b"IMP1"),
    dt: 1.0 / HZ as f32,
    gravity_y: -9.81,
    seed: 237,
};
pub const PAD: u32 = 24;

// Outward quads of a centred block. Use the same triangles for physics and rays.
const FACES: [[u32; 4]; 6] = [
    [0, 4, 6, 2],
    [1, 3, 7, 5],
    [0, 1, 5, 4],
    [2, 6, 7, 3],
    [0, 2, 3, 1],
    [4, 5, 7, 6],
];

fn corners() -> [Vec3; 8] {
    std::array::from_fn(|i| {
        let sign = |bit| if i & bit == 0 { -1.0 } else { 1.0 };
        Vec3::new(0.32 * sign(1), 0.27 * sign(2), 0.29 * sign(4))
    })
}

fn triangles() -> impl Iterator<Item = [u32; 3]> {
    FACES
        .into_iter()
        .flat_map(|[a, b, c, d]| [[a, b, c], [a, c, d]])
}

pub fn path(dir: &Path, tick: u32) -> PathBuf {
    dir.join(format!("impact_{tick:04}.take"))
}

pub fn flat(_: Vec2) -> (f32, Vec3) {
    (0.0, Vec3::Y)
}

pub struct Bake {
    pub world: RigidWorld,
    pub frame: Snapshot,
}

impl Bake {
    pub fn new() -> io::Result<Self> {
        let mut world = RigidWorld::default();
        world.gravity.y = CASE.gravity_y;
        let shape = RigidShape::from_mesh(&corners(), &triangles().collect::<Vec<_>>())?;
        let mut rng = CASE.seed;
        for side in [-1.0, 1.0] {
            rng = hash_u32(rng);
            let speed = 2.6 + 0.3 * (rng >> 8) as f32 / 16_777_216.0;
            let centre = Vec3::new(side * 0.96, 1.12, side * 0.11);
            let body = RigidBody::new(&shape, 700.0, centre)
                .and_then(|b| b.with_velocity(-side * speed * Vec3::X, Vec3::ZERO))
                .and_then(|b| {
                    b.with_material(ContactMaterial {
                        restitution: 0.75,
                        ..ContactMaterial::default()
                    })
                })
                .map_err(io::Error::other)?;
            world.add(body).map_err(io::Error::other)?;
        }
        let frame = Snapshot {
            case: CASE,
            tick: 0,
            next_id: world.bodies().len() as u32,
            rng,
            history: 0,
            poses: poses(&world),
            events: Vec::new(),
        };
        Ok(Self { world, frame })
    }

    /// Computes the next tick beside the current one and saves it. The solver and the events
    /// move on only when the file is in place, so a failed step can be tried again.
    pub fn advance(
        &mut self,
        ground: &(impl Fn(Vec2) -> (f32, Vec3) + Sync),
        dest: &Path,
    ) -> io::Result<()> {
        let mut world = self.world.clone();
        let mut events = Vec::new();
        world
            .step(ground, CASE.dt, &mut events)
            .map_err(io::Error::other)?;
        let next = Snapshot {
            tick: self
                .frame
                .tick
                .checked_add(1)
                .ok_or_else(|| io::Error::other("tick overflow"))?,
            history: self
                .frame
                .history
                .checked_add(u32::try_from(events.len()).map_err(io::Error::other)?)
                .ok_or_else(|| io::Error::other("history overflow"))?,
            poses: poses(&world),
            events,
            ..self.frame
        };
        next.save(dest)?;
        self.world = world;
        self.frame = next;
        Ok(())
    }
}

fn poses(world: &RigidWorld) -> Vec<Pose> {
    world
        .bodies()
        .iter()
        .enumerate()
        .map(|(id, b)| Pose {
            id: id as u32,
            position: b.position(),
            orientation: b.orientation(),
        })
        .collect()
}

/// Saves every tick until [PAD] after the first contact and returns the tick of that contact.
/// The f64 state of the solver is private, so a bake always starts at tick 0.
pub fn bake(dir: &Path) -> io::Result<u32> {
    fs::create_dir_all(dir)?;
    let mut bake = Bake::new()?;
    bake.frame.save(&path(dir, 0))?;
    let mut first = None;
    for tick in 1..=HZ {
        bake.advance(&flat, &path(dir, tick))?;
        if !bake.frame.events.is_empty() && first.is_none() {
            first = Some(tick);
        }
        if let Some(t) = first {
            if tick == t + PAD {
                return Ok(t);
            }
        }
    }
    Err(io::Error::other(
        "impact did not occur within the bake window",
    ))
}

struct Frame {
    blocks: Vec<[Vec3; 8]>,
    light: LightingRig,
}

impl Frame {
    fn hit(&self, ray: &Ray) -> Option<Hit> {
        let mut limit = 50.0;
        let mut hit = None;
        if ray.dir.y < 0.0 {
            let t = -ray.origin.y / ray.dir.y;
            if t > 0.0 && t < limit {
                hit = Some(Hit {
                    t,
                    position: ray.at(t),
                    normal: Vec3::Y,
                    surface_id: 3,
                });
                limit = t;
            }
        }
        for (id, block) in self.blocks.iter().enumerate() {
            for face in triangles() {
                let [a, b, c] = face.map(|i| block[i as usize]);
                if let Some((t, _, _)) = ray_triangle(ray, limit, a, b, c) {
                    limit = t;
                    hit = Some(Hit {
                        t,
                        position: ray.at(t),
                        normal: (b - a).cross(c - a).normalize(),
                        surface_id: 1 + id as u16,
                    });
                }
            }
        }
        hit
    }
}

impl Scene for Frame {
    fn name(&self) -> &'static str {
        "impact_take"
    }
    fn description(&self) -> &'static str {
        "Two blocks at the instant of impact"
    }

    fn camera(&self, _: f32) -> Camera {
        Camera::look_at(
            Vec3::new(0.95, 1.85, 2.9),
            Vec3::new(0.0, 0.72, 0.0),
            Vec3::Y,
            30.0,
        )
    }

    fn trace_primary(&self, ray: &Ray, _: f32) -> Option<Hit> {
        self.hit(ray)
    }

    fn shade_beauty(&self, ray: &Ray, hit: Option<&Hit>, time: f32) -> Vec3 {
        self.shade_pair(ray, hit, time).0
    }

    fn shade_clay(&self, ray: &Ray, hit: Option<&Hit>, time: f32) -> f32 {
        self.shade_pair(ray, hit, time).1
    }

    fn shade_pair(&self, ray: &Ray, hit: Option<&Hit>, _: f32) -> (Vec3, f32) {
        let light = &self.light;
        let Some(h) = hit else {
            return (light.sample_sky(ray.dir), 0.55);
        };
        let sun = Ray::new(h.position + h.normal * 0.001, light.sun_dir);
        let shadow = if h.normal.dot(light.sun_dir) > 0.0 && self.hit(&sun).is_none() {
            1.0
        } else {
            0.0
        };
        // Clay has a grey for each surface, so that faces with the same normal are told apart.
        let (color, grey) = match h.surface_id {
            1 => (Vec3::new(0.86, 0.19, 0.045), 0.8),
            2 => (Vec3::new(0.032, 0.26, 0.38), 0.6),
            _ => (Vec3::new(0.32, 0.30, 0.26), 1.0),
        };
        (
            light.shade_beauty(
                &Material::matte(color, 0.55),
                h.normal,
                -ray.dir,
                shadow,
                1.0,
            ),
            grey * light.shade_clay(h.normal, -ray.dir, shadow, 1.0),
        )
    }
}

pub fn render(
    frame: &Snapshot,
    width: u32,
    height: u32,
    samples: u32,
) -> io::Result<DualRenderOutput> {
    if frame.poses.len() != 2 || frame.next_id != 2 {
        return Err(io::Error::other("expected two impact blocks"));
    }
    let scene = Frame {
        blocks: frame
            .poses
            .iter()
            .map(|p| corners().map(|v| p.position + p.orientation * v))
            .collect(),
        light: LightingRig {
            sun_dir: Vec3::new(-0.6, 0.9, 0.45).normalize(),
            sun_color: Vec3::new(3.5, 3.0, 2.5),
            sky_zenith: Vec3::new(0.18, 0.34, 0.68),
            sky_horizon: Vec3::new(0.60, 0.70, 0.84),
            ground_bounce: Vec3::new(0.24, 0.20, 0.16),
            fog_density: 0.0,
        },
    };
    try_render_dual(
        &scene,
        &CpuRayonBackend::new(),
        RenderConfig {
            width,
            height,
            samples,
            frame: frame.tick,
            fps: HZ,
        },
    )
}
