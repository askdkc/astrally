//! Renders two water balloons hitting a tiled floor, as Beauty and Clay. The blue one
//! squashes and bounces, the red one falls from higher up and bursts.
//!
//! ```bash
//! cargo run --release --example water_balloon -- [WIDTH] [HEIGHT] [SAMPLES] [DIR]
//! # One of the three moments: squash (default), rebound or burst.
//! cargo run --release --example water_balloon -- --scene burst
//! # 120 numbered pictures, 1/240 s apart, which is slow motion by 8 at 30 fps.
//! cargo run --release --example water_balloon -- --frames 120 960 540 2 /tmp/frames
//! # Seconds per 1/30 s frame of the solver alone, at 642 and 2562 vertices.
//! cargo run --release --example water_balloon -- --bench
//! ```
//!
//! What the picture adds to the solver: the knot is decoration, the torn skin is slowed as
//! if by air, and after the burst the
//! parcels of [Balloon::water_points] fly without pressure. They stop at the floor and
//! spread along it, and a density grid turns them into one surface.
use std::collections::HashMap;
use std::io;
use std::path::PathBuf;
use std::time::Instant;

use symplect3d::backend::CpuRayonBackend;
use symplect3d::balloon::{Balloon, BalloonStep, Membrane, WaterPoint};
use symplect3d::bvh::{ray_triangle, Aabb, Bvh};
use symplect3d::camera::Camera;
use symplect3d::glam::Vec3;
use symplect3d::material::{LightingRig, Material};
use symplect3d::math::portable::{cos, powf, sin};
use symplect3d::math::Ray;
use symplect3d::qa::QaReport;
use symplect3d::refraction::ClearMedium;
use symplect3d::render::{try_render_dual, RenderConfig, Scene};
use symplect3d::sdf::{Hit, SdfSample};

/// Simulated time between two pictures of a sequence.
const PICTURE: f32 = 1.0 / 240.0;
/// Time of each named moment, in s.
const SQUASH: f32 = 0.208;
const REBOUND: f32 = 0.242;
const BURST: f32 = 0.267;
/// Radius and fill of both balloons.
const RADIUS: f32 = 0.03;
const STRETCH: f32 = 2.2;
/// Cell of the grid that turns water parcels into a surface, in m.
const CELL: f32 = 4e-3;
const FLOOR: u16 = 0;
const WATER: u16 = 1;
/// Skins and knots come in pairs, one for each balloon.
const SKIN: u16 = 2;
const KNOT: u16 = 4;
const DEPTH: u32 = 7;
const LIFT: f32 = 2e-4;

/// A triangle mesh with smooth normals and a tree over its triangles.
struct Mesh {
    positions: Vec<Vec3>,
    normals: Vec<Vec3>,
    triangles: Vec<[u32; 3]>,
    /// Current over natural area per triangle, which thins the skin.
    spread: Vec<f32>,
    tree: Bvh,
    id: u16,
}

impl Mesh {
    fn new(
        positions: Vec<Vec3>,
        triangles: Vec<[u32; 3]>,
        spread: Vec<f32>,
        id: u16,
    ) -> io::Result<Self> {
        let mut normals = vec![Vec3::ZERO; positions.len()];
        let mut boxes = Vec::with_capacity(triangles.len());
        for t in &triangles {
            let [a, b, c] = t.map(|i| positions[i as usize]);
            for &i in t {
                normals[i as usize] += (b - a).cross(c - a);
            }
            boxes.push(Aabb::new(a.min(b).min(c), a.max(b).max(c)));
        }
        for n in &mut normals {
            *n = n.normalize_or(Vec3::Y);
        }
        Ok(Self {
            tree: Bvh::new(&boxes)?,
            positions,
            normals,
            triangles,
            spread,
            id,
        })
    }

    fn corners(&self, i: u32) -> [Vec3; 3] {
        self.triangles[i as usize].map(|v| self.positions[v as usize])
    }

    fn closest(&self, ray: &Ray, t_max: f32) -> Option<(f32, u32)> {
        self.tree.closest(ray, t_max, |i, limit| {
            let [a, b, c] = self.corners(i);
            ray_triangle(ray, limit, a, b, c).map(|hit| hit.0)
        })
    }
}

struct Contact {
    t: f32,
    /// Geometric normal, out of the mesh.
    face: Vec3,
    normal: Vec3,
    spread: f32,
    id: u16,
}

struct Picture {
    meshes: Vec<Mesh>,
    /// Which balloons still hold their water.
    intact: [bool; 2],
    lighting: LightingRig,
}

/// Colour that latex of the natural thickness lets through, and the colour it scatters.
fn latex(balloon: usize) -> (Vec3, Vec3) {
    if balloon == 0 {
        (Vec3::new(0.02, 0.16, 0.55), Vec3::new(0.01, 0.09, 0.42))
    } else {
        (Vec3::new(0.62, 0.015, 0.02), Vec3::new(0.50, 0.012, 0.012))
    }
}

/// Filter and opacity of a skin stretched to `spread` times its natural area.
fn sheet(balloon: usize, spread: f32) -> (Vec3, Vec3, f32) {
    let (through, scatter) = latex(balloon);
    let thickness = 1.0 / spread.max(1.0);
    // Stretched latex is thinner, so paler and clearer.
    let exponent = 0.25 + 4.0 * thickness;
    let filter = Vec3::new(
        powf(through.x, exponent),
        powf(through.y, exponent),
        powf(through.z, exponent),
    );
    (filter, scatter, 0.18 + 0.75 * thickness.sqrt())
}

impl Picture {
    fn closest(&self, ray: &Ray) -> Option<Contact> {
        let mut best: Option<(f32, u32, &Mesh)> = None;
        for mesh in &self.meshes {
            let limit = best.map_or(20.0, |b| b.0);
            if let Some((t, i)) = mesh.closest(ray, limit) {
                best = Some((t, i, mesh));
            }
        }
        let floor = (ray.dir.y < 0.0)
            .then_some(-ray.origin.y / ray.dir.y)
            .filter(|&t| t > 0.0 && t < best.map_or(20.0, |b| b.0));
        if let Some(t) = floor {
            return Some(Contact {
                t,
                face: Vec3::Y,
                normal: Vec3::Y,
                spread: 1.0,
                id: FLOOR,
            });
        }
        let (t, i, mesh) = best?;
        let [a, b, c] = mesh.corners(i);
        let face = (b - a).cross(c - a).normalize_or(Vec3::Y);
        let (_, u, v) = ray_triangle(ray, f32::INFINITY, a, b, c)?;
        let [na, nb, nc] = mesh.triangles[i as usize].map(|k| mesh.normals[k as usize]);
        let normal = (na * (1.0 - u - v) + nb * u + nc * v).normalize_or(face);
        Some(Contact {
            t,
            face,
            // A crumpled skin can bend the smooth normal to the wrong side.
            normal: if normal.dot(face) > 0.3 { normal } else { face },
            spread: mesh.spread.get(i as usize).copied().unwrap_or(1.0),
            id: mesh.id,
        })
    }

    /// Sunlight that reaches `point`, coloured by the balloons on the way.
    fn sunlight(&self, point: Vec3) -> Vec3 {
        let mut light = Vec3::ONE;
        let mut ray = Ray::new(point, self.lighting.sun_dir);
        for _ in 0..6 {
            let Some(hit) = self.closest(&ray) else { break };
            light *= match hit.id {
                SKIN | 3 => {
                    let (filter, ..) = sheet(usize::from(hit.id - SKIN), hit.spread);
                    filter * 0.45 + Vec3::splat(0.25)
                }
                WATER => Vec3::splat(0.92),
                _ => Vec3::splat(0.15),
            };
            ray.origin = ray.at(hit.t + LIFT);
        }
        light
    }

    fn surroundings(&self, dir: Vec3) -> Vec3 {
        let sky = self.lighting.sample_sky(dir);
        // Two soft studio lamps give the glossy surfaces something to mirror.
        let lamp = |to: Vec3, size: f32| {
            let near = ((dir.dot(to.normalize()) - 1.0 + size) / size).clamp(0.0, 1.0);
            near * near
        };
        sky + Vec3::new(3.0, 2.9, 2.7) * lamp(Vec3::new(-0.6, 0.55, 0.55), 0.06)
            + Vec3::new(1.2, 1.4, 1.7) * lamp(Vec3::new(0.85, 0.3, 0.25), 0.1)
    }

    fn floor(&self, position: Vec3, dir: Vec3) -> Vec3 {
        let size = 0.055;
        let (x, z) = (position.x / size, position.z / size);
        let joint = (x - x.round()).abs().min((z - z.round()).abs()) < 0.022;
        let odd = (x.floor() as i32 + z.floor() as i32).rem_euclid(2) == 1;
        let albedo = if joint {
            Vec3::splat(0.18)
        } else if odd {
            Vec3::new(0.46, 0.45, 0.43)
        } else {
            Vec3::new(0.66, 0.65, 0.62)
        };
        let shadow = self.sunlight(position + Vec3::Y * LIFT);
        let material = Material::matte(albedo, 0.85);
        let shade = |s: f32| self.lighting.shade_beauty(&material, Vec3::Y, -dir, s, 1.0);
        let (dark, lit) = (shade(0.0), shade(1.0));
        // Fades into the backdrop, which also hides the aliasing of far tiles.
        let far = (((position.x * position.x + position.z * position.z).sqrt() - 0.35) / 1.1)
            .clamp(0.0, 1.0);
        let backdrop = self
            .lighting
            .sample_sky(Vec3::new(dir.x, 0.0, dir.z).normalize_or(Vec3::NEG_Z));
        (dark + (lit - dark) * shadow).lerp(backdrop, far * far * (3.0 - 2.0 * far))
    }

    /// Light arriving along `ray`. `wet` says that the ray runs inside water.
    fn radiance(&self, ray: Ray, wet: bool, depth: u32) -> Vec3 {
        let water = ClearMedium::WATER;
        let Some(hit) = self.closest(&ray) else {
            return self.surroundings(ray.dir);
        };
        let position = ray.at(hit.t);
        let through = if wet {
            water.transmittance(hit.t)
        } else {
            Vec3::ONE
        };
        if hit.id == FLOOR {
            return through * self.floor(position, ray.dir);
        }
        if depth == 0 {
            return through * self.surroundings(ray.dir);
        }
        let outward = if hit.face.dot(ray.dir) > 0.0 {
            -hit.normal
        } else {
            hit.normal
        };
        if hit.id >= KNOT {
            let (_, scatter) = latex(usize::from(hit.id - KNOT));
            let material = Material::matte(scatter, 0.6);
            let sun = self.sunlight(position + outward * LIFT).max_element();
            return through
                * self
                    .lighting
                    .shade_beauty(&material, outward, -ray.dir, sun, 0.8);
        }
        let beyond = |dir: Vec3, wet: bool| {
            let side = if dir.dot(hit.face) > 0.0 { LIFT } else { -LIFT };
            let next = Ray {
                origin: position + hit.face * side,
                dir,
            };
            self.radiance(next, wet, depth - 1)
        };
        let balloon = usize::from(hit.id.saturating_sub(SKIN));
        // An intact skin is also the boundary of the water. A torn one is a lone sheet.
        let bounds_water = hit.id == WATER || self.intact[balloon];
        let split = if bounds_water {
            water.split(ray.dir, hit.normal)
        } else {
            water.split(ray.dir, outward)
        };
        let mirrored = if split.reflectance > 0.01 {
            beyond(split.reflected, wet) * split.reflectance
        } else {
            Vec3::ZERO
        };
        let passed = if !bounds_water {
            beyond(ray.dir, false)
        } else {
            match split.refracted {
                // Radiance picks up the square of the index on the way in and loses it on
                // the way out, which cancels for a camera in the air.
                Some(dir) => beyond(dir, !wet) * (1.0 - split.reflectance),
                None => Vec3::ZERO,
            }
        };
        if hit.id == WATER {
            return through * (mirrored + passed * Vec3::new(0.84, 0.93, 0.97));
        }
        let (filter, scatter, opacity) = sheet(balloon, hit.spread);
        let sun = self.sunlight(position + outward * LIFT).max_element();
        let lit = self.lighting.shade_beauty(
            &Material::matte(scatter, 0.45),
            outward,
            -ray.dir,
            sun,
            1.0,
        );
        // Sun that shines through from behind makes latex glow.
        let glow =
            filter * self.lighting.sun_color * (-outward.dot(self.lighting.sun_dir)).max(0.0);
        let half = (self.lighting.sun_dir - ray.dir).normalize_or(outward);
        let gloss = Vec3::splat(1.6 * powf(outward.dot(half).max(0.0), 180.0) * sun);
        let body = lit * opacity * 0.7 + glow * 0.05 + passed * filter * (1.0 - 0.35 * opacity);
        through * (mirrored + body + gloss)
    }

    fn clay(&self, ray: &Ray) -> f32 {
        let Some(hit) = self.closest(ray) else {
            return 0.55;
        };
        let outward = if hit.face.dot(ray.dir) > 0.0 {
            -hit.normal
        } else {
            hit.normal
        };
        let position = ray.at(hit.t);
        let shadow = f32::from(u8::from(
            self.closest(&Ray::new(position + outward * LIFT, self.lighting.sun_dir))
                .is_none(),
        ));
        let ao = if hit.id == FLOOR {
            1.0
        } else {
            0.55 + 0.45 * (position.y / 0.05).clamp(0.0, 1.0)
        };
        self.lighting.shade_clay(outward, -ray.dir, shadow, ao)
    }
}

impl Scene for Picture {
    fn name(&self) -> &'static str {
        "water_balloon"
    }

    fn description(&self) -> &'static str {
        "water balloons squashing, bouncing and bursting on a tiled floor"
    }

    fn camera(&self, _: f32) -> Camera {
        Camera::look_at(
            Vec3::new(0.02, 0.23, 0.66),
            Vec3::new(0.0, 0.082, 0.0),
            Vec3::Y,
            32.0,
        )
    }

    fn trace_primary(&self, ray: &Ray, _: f32) -> Option<Hit> {
        self.closest(ray).map(|hit| Hit {
            t: hit.t,
            position: ray.at(hit.t),
            normal: hit.face,
            surface_id: hit.id,
        })
    }

    fn shade_beauty(&self, ray: &Ray, _: Option<&Hit>, _: f32) -> Vec3 {
        self.radiance(*ray, false, DEPTH)
    }

    fn shade_clay(&self, ray: &Ray, _: Option<&Hit>, _: f32) -> f32 {
        self.clay(ray)
    }
}

fn floor_sdf(p: Vec3) -> SdfSample {
    SdfSample::new(p.y, 1)
}

/// One balloon with what the picture needs to follow it.
struct Actor {
    balloon: Balloon,
    natural_areas: Vec<f32>,
    knot: usize,
    water: Vec<WaterPoint>,
}

impl Actor {
    fn new(centre: Vec3, break_stretch: f32) -> Result<Self, &'static str> {
        let skin = Membrane {
            radius: RADIUS,
            break_stretch,
            ..Membrane::NATURAL_RUBBER
        };
        let balloon = Balloon::new(skin, 4, centre, STRETCH)?;
        let natural_areas = balloon
            .triangles()
            .iter()
            .map(|t| {
                let [a, b, c] = t.map(|i| balloon.positions.get(i as usize));
                (b - a).cross(c - a).length() / (STRETCH * STRETCH)
            })
            .collect();
        // The knot sits high on the side that faces the camera.
        let toward = Vec3::new(-0.25, 1.0, 0.35).normalize();
        let knot = (0..balloon.positions.len())
            .max_by(|&a, &b| {
                let height = |i| (balloon.positions.get(i) - centre).dot(toward);
                height(a).total_cmp(&height(b))
            })
            .unwrap_or(0);
        Ok(Self {
            balloon,
            natural_areas,
            knot,
            water: Vec::new(),
        })
    }

    fn advance(&mut self, dt: f32) -> Result<(), &'static str> {
        let was_intact = !self.balloon.is_ruptured();
        let step = BalloonStep {
            dt,
            ..Default::default()
        };
        self.balloon
            .step_with(&CpuRayonBackend::new(), step, floor_sdf)?;
        if self.balloon.is_ruptured() {
            // Stands in for the drag of the air on the loose skin.
            let kept = 1.0 - dt / 0.04;
            for i in 0..self.balloon.velocities.len() {
                let v = self.balloon.velocities.get(i);
                self.balloon.velocities.set(i, v * kept);
            }
        }
        if was_intact && self.balloon.is_ruptured() {
            self.water = self.balloon.water_points(CELL)?;
        } else {
            drift(&mut self.water, dt);
        }
        Ok(())
    }

    fn skin(&self, id: u16) -> io::Result<Mesh> {
        let b = &self.balloon;
        let positions: Vec<Vec3> = (0..b.positions.len()).map(|i| b.positions.get(i)).collect();
        let spread = b
            .triangles()
            .iter()
            .zip(&self.natural_areas)
            .map(|(t, &natural)| {
                let [a, b, c] = t.map(|i| positions[i as usize]);
                (b - a).cross(c - a).length() / natural
            })
            .collect();
        Mesh::new(positions, b.triangles().to_vec(), spread, id)
    }

    /// A neck and a rolled lip, standing on the skin.
    fn knot(&self, id: u16) -> io::Result<Mesh> {
        let at = self.balloon.positions.get(self.knot);
        let mut out = Vec3::ZERO;
        for t in self.balloon.triangles() {
            if t.contains(&(self.knot as u32)) {
                let [a, b, c] = t.map(|i| self.balloon.positions.get(i as usize));
                out += (b - a).cross(c - a);
            }
        }
        let up = out.normalize_or(Vec3::Y);
        let side = up.any_orthonormal_vector();
        let other = up.cross(side);
        // Radius and height along the outline, from the skin to the tip.
        let outline = [
            (6.0, -0.6),
            (3.2, 1.0),
            (2.4, 3.0),
            (4.6, 4.2),
            (5.0, 5.6),
            (3.6, 6.6),
            (1.6, 6.2),
            (0.05, 5.4),
        ];
        let around = 20_u32;
        let mut positions = Vec::new();
        for (ring, &(radius, height)) in outline.iter().enumerate() {
            for k in 0..around {
                let angle = k as f32 / around as f32 * std::f32::consts::TAU;
                // Folds of the tied neck.
                let fold = 1.0 + 0.14 * sin(5.0 * angle + ring as f32);
                let r = radius * fold * 1e-3;
                positions
                    .push(at + up * (height * 1e-3) + (side * cos(angle) + other * sin(angle)) * r);
            }
        }
        let mut triangles = Vec::new();
        for ring in 0..outline.len() as u32 - 1 {
            for k in 0..around {
                let (a, b) = (ring * around + k, ring * around + (k + 1) % around);
                triangles.push([a, b, b + around]);
                triangles.push([a, b + around, a + around]);
            }
        }
        Mesh::new(positions, triangles, Vec::new(), id)
    }
}

/// Free flight of the released water, with a floor that turns a fall into an outward run.
fn drift(water: &mut [WaterPoint], dt: f32) {
    let count = water.len().max(1) as f32;
    let middle = water.iter().map(|p| p.position).sum::<Vec3>() / count;
    let steps = (dt / 1e-3).ceil().max(1.0);
    let h = dt / steps;
    for point in water {
        for _ in 0..steps as u32 {
            point.velocity.y -= 9.81 * h;
            point.position += point.velocity * h;
            if point.position.y < 0.5 * CELL && point.velocity.y < 0.0 {
                let away = Vec3::new(
                    point.position.x - middle.x,
                    0.0,
                    point.position.z - middle.z,
                );
                let run = -0.6 * point.velocity.y * (away.length() / 0.06).min(1.0);
                point.velocity += away.normalize_or_zero() * run;
                point.velocity.y = 0.0;
                point.position.y = 0.5 * CELL;
            }
            if point.position.y <= CELL {
                // The floor drags the sheet of water that runs over it.
                let drag = 1.0 - 6.0 * h;
                point.velocity.x *= drag;
                point.velocity.z *= drag;
            }
        }
    }
}

/// The surface around water parcels: their density on a grid, cut at half the density of
/// solid water by marching tetrahedra.
fn water_surface(water: &[&WaterPoint]) -> io::Result<Option<Mesh>> {
    if water.is_empty() {
        return Ok(None);
    }
    // Starts below the floor, so that water lying on it is kept.
    let low = Vec3::new(-0.45, -4.0 * CELL, -0.35);
    let size = [226_usize, 94, 176];
    let node = |i: usize, j: usize, k: usize| (k * size[1] + j) * size[0] + i;
    let mut density = vec![0.0_f32; size[0] * size[1] * size[2]];
    let cell_volume = CELL * CELL * CELL;
    for point in water {
        let g = (point.position - low) / CELL;
        let base = g.floor();
        if base.cmplt(Vec3::splat(2.0)).any()
            || (base.x as usize) + 3 >= size[0]
            || (base.y as usize) + 3 >= size[1]
            || (base.z as usize) + 3 >= size[2]
        {
            continue;
        }
        // A tent two cells wide on each side, which adds up to one over the nodes.
        for dz in -1..=2 {
            for dy in -1..=2 {
                for dx in -1..=2 {
                    let at = base + Vec3::new(dx as f32, dy as f32, dz as f32);
                    let w = (Vec3::splat(2.0) - (at - g).abs()).max(Vec3::ZERO) / 4.0;
                    let index = node(at.x as usize, at.y as usize, at.z as usize);
                    density[index] += w.x * w.y * w.z * point.volume / cell_volume;
                }
            }
        }
    }
    // Six tetrahedra around the diagonal of a cube, by the bits of their corners.
    const TETRAHEDRA: [[usize; 4]; 6] = [
        [0, 1, 3, 7],
        [0, 3, 2, 7],
        [0, 2, 6, 7],
        [0, 6, 4, 7],
        [0, 4, 5, 7],
        [0, 5, 1, 7],
    ];
    let level = 0.35;
    let mut positions = Vec::new();
    let mut triangles = Vec::new();
    let mut edges: HashMap<(usize, usize), u32> = HashMap::new();
    for k in 0..size[2] - 1 {
        for j in 0..size[1] - 1 {
            for i in 0..size[0] - 1 {
                let corner: [(usize, Vec3); 8] = std::array::from_fn(|c| {
                    let (x, y, z) = (i + (c & 1), j + ((c >> 1) & 1), k + (c >> 2));
                    let p = low + Vec3::new(x as f32, y as f32, z as f32) * CELL;
                    (node(x, y, z), p)
                });
                let inside = |c: usize| density[corner[c].0] > level;
                let count = (0..8).filter(|&c| inside(c)).count();
                if count == 0 || count == 8 {
                    continue;
                }
                for tetrahedron in TETRAHEDRA {
                    let (wet, dry): (Vec<usize>, Vec<usize>) =
                        tetrahedron.iter().partition(|&&c| inside(c));
                    let mut cross = |a: usize, b: usize| {
                        let (na, pa) = corner[a];
                        let (nb, pb) = corner[b];
                        *edges.entry((na.min(nb), na.max(nb))).or_insert_with(|| {
                            let s = (level - density[na]) / (density[nb] - density[na]);
                            positions.push(pa.lerp(pb, s));
                            positions.len() as u32 - 1
                        })
                    };
                    let faces = match (wet.len(), dry.len()) {
                        (1, 3) => vec![[
                            cross(wet[0], dry[0]),
                            cross(wet[0], dry[1]),
                            cross(wet[0], dry[2]),
                        ]],
                        (3, 1) => vec![[
                            cross(dry[0], wet[0]),
                            cross(dry[0], wet[1]),
                            cross(dry[0], wet[2]),
                        ]],
                        (2, 2) => {
                            let a = cross(wet[0], dry[0]);
                            let b = cross(wet[0], dry[1]);
                            let c = cross(wet[1], dry[1]);
                            let d = cross(wet[1], dry[0]);
                            vec![[a, b, c], [a, c, d]]
                        }
                        _ => Vec::new(),
                    };
                    if wet.is_empty() || dry.is_empty() {
                        continue;
                    }
                    // Turn each face to point from the wet corners to the dry ones.
                    let mean = |list: &[usize]| {
                        list.iter().map(|&c| corner[c].1).sum::<Vec3>() / list.len() as f32
                    };
                    let outward = mean(&dry) - mean(&wet);
                    for [a, b, c] in faces {
                        let [pa, pb, pc] = [a, b, c].map(|v| positions[v as usize]);
                        if (pb - pa).cross(pc - pa).dot(outward) >= 0.0 {
                            triangles.push([a, b, c]);
                        } else {
                            triangles.push([a, c, b]);
                        }
                    }
                }
            }
        }
    }
    if triangles.is_empty() {
        return Ok(None);
    }
    Ok(Some(Mesh::new(positions, triangles, Vec::new(), WATER)?))
}

struct Stage {
    actors: [Actor; 2],
}

impl Stage {
    fn new() -> Result<Self, &'static str> {
        Ok(Self {
            actors: [
                // Lands after 0.17 s and survives.
                Actor::new(Vec3::new(-0.085, 0.215, 0.02), 6.0)?,
                // Lands after 0.25 s, with a skin that does not take the blow.
                Actor::new(Vec3::new(0.085, 0.38, -0.015), 2.6)?,
            ],
        })
    }

    fn advance(&mut self, dt: f32) -> Result<(), &'static str> {
        self.actors.iter_mut().try_for_each(|a| a.advance(dt))
    }

    fn picture(&self) -> io::Result<Picture> {
        let mut meshes = Vec::new();
        for (i, actor) in self.actors.iter().enumerate() {
            meshes.push(actor.skin(SKIN + i as u16)?);
            meshes.push(actor.knot(KNOT + i as u16)?);
        }
        let water: Vec<&WaterPoint> = self.actors.iter().flat_map(|a| &a.water).collect();
        meshes.extend(water_surface(&water)?);
        Ok(Picture {
            meshes,
            intact: [0, 1].map(|i| !self.actors[i].balloon.is_ruptured()),
            lighting: LightingRig {
                sun_dir: Vec3::new(-0.45, 0.78, 0.42).normalize(),
                sun_color: Vec3::new(2.5, 2.35, 2.1),
                sky_zenith: Vec3::new(0.30, 0.36, 0.48),
                sky_horizon: Vec3::new(0.72, 0.72, 0.74),
                ground_bounce: Vec3::new(0.30, 0.28, 0.26),
                fog_density: 0.0,
            },
        })
    }
}

/// Median seconds of one 1/30 s frame of a balloon that lands, over three runs of 20
/// frames from the same start.
fn bench() -> Result<(), &'static str> {
    for subdivisions in [3, 4] {
        let mut runs = Vec::new();
        let mut vertices = 0;
        for _ in 0..3 {
            let mut b = Balloon::new(Membrane::NATURAL_RUBBER, subdivisions, Vec3::Y * 0.1, 2.0)?;
            vertices = b.positions.len();
            let start = Instant::now();
            for _ in 0..20 {
                b.step_with(&CpuRayonBackend::new(), BalloonStep::default(), floor_sdf)?;
            }
            runs.push(start.elapsed().as_secs_f64() / 20.0);
        }
        runs.sort_by(f64::total_cmp);
        println!(
            "{vertices} vertices, {} threads: {:.1} ms per frame (runs {:.1} to {:.1})",
            rayon::current_num_threads(),
            runs[1] * 1e3,
            runs[0] * 1e3,
            runs[2] * 1e3
        );
    }
    Ok(())
}

fn render(
    stage: &Stage,
    cfg: RenderConfig,
    dir: Option<&PathBuf>,
    suffix: &str,
) -> Result<(), Box<dyn std::error::Error>> {
    let picture = stage.picture()?;
    let start = Instant::now();
    let pair = try_render_dual(&picture, &CpuRayonBackend::new(), cfg)?;
    println!(
        "render at {}x{}, {} spp: {:.1} s",
        cfg.width,
        cfg.height,
        cfg.samples,
        start.elapsed().as_secs_f64()
    );
    let qa = QaReport::evaluate(picture.name(), cfg.frame, &pair);
    println!("{}", qa.to_json());
    if let Some(dir) = dir {
        std::fs::create_dir_all(dir)?;
        pair.beauty
            .save_png(dir.join(format!("beauty{suffix}.png")))?;
        pair.clay.save_png(dir.join(format!("clay{suffix}.png")))?;
        qa.save_json(dir.join(format!("qa{suffix}.json")))?;
    }
    if qa.pass {
        Ok(())
    } else {
        Err("QA failed".into())
    }
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
    const USAGE: &str = "usage: water_balloon [--bench | --scene squash|rebound|burst | \
                         --frames N] [WIDTH] [HEIGHT] [SAMPLES] [DIR]";
    let mut args = std::env::args().skip(1).peekable();
    let (mut time, mut frames) = (SQUASH, None);
    match args.peek().map(String::as_str) {
        Some("--bench") => return Ok(bench()?),
        Some("--scene") => {
            args.next();
            time = match args.next().as_deref() {
                Some("squash") => SQUASH,
                Some("rebound") => REBOUND,
                Some("burst") => BURST,
                _ => return Err(USAGE.into()),
            };
        }
        Some("--frames") => {
            args.next();
            frames = Some(args.next().ok_or(USAGE)?.parse::<u32>()?);
        }
        _ => {}
    }
    let mut number = |default: u32| args.next().map_or(Ok(default), |v| v.parse());
    let (width, height, samples) = (number(960)?, number(540)?, number(4)?);
    let out = args.next().map(PathBuf::from);
    if args.next().is_some() {
        return Err(USAGE.into());
    }
    let mut cfg = RenderConfig {
        width,
        height,
        frame: 0,
        fps: 30,
        samples,
    };
    let mut stage = Stage::new()?;
    let start = Instant::now();
    match frames {
        None => {
            let pictures = (time / PICTURE).round() as u32;
            for _ in 0..pictures {
                stage.advance(PICTURE)?;
            }
            println!(
                "simulated {time} s in {:.1} s",
                start.elapsed().as_secs_f64()
            );
            for (name, actor) in ["blue", "red"].iter().zip(&stage.actors) {
                println!(
                    "{name}: ruptured {}, {} water parcels",
                    actor.balloon.is_ruptured(),
                    actor.water.len()
                );
            }
            render(&stage, cfg, out.as_ref(), "")?;
        }
        Some(count) => {
            for frame in 0..count {
                cfg.frame = frame;
                render(&stage, cfg, out.as_ref(), &format!("_{frame:04}"))?;
                stage.advance(PICTURE)?;
            }
        }
    }
    Ok(())
}
