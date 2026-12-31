//! Heaps of lather slide down a wet tiled wall, rendered as Beauty and Clay.
//!
//! ```bash
//! cargo run --release --example lather -- [FRAMES] [WIDTH] [HEIGHT] [SAMPLES] [PNG_DIR]
//! cargo run --release --example lather -- bubble [WIDTH] [HEIGHT] [SAMPLES] [PNG_DIR]
//! cargo run --release --example lather -- bench [BUBBLES] [STEPS]
//! ```
//!
//! `bubble` renders one soap bubble with [FilmReflectance] alone. `bench` runs a heap on
//! 1, 2, 4 and 10 threads and prints times and state hashes, which must be equal.
//!
//! Every bubble is a cell of the power diagram of the spheres, so the films between cells are
//! flat and the films to the air are spherical. A ray passes the films in a straight line and
//! gathers the reflection of the room at each one. The liquid channels where films meet
//! scatter light, and repeated scattering is replaced by one irradiance per bubble. This look
//! stays in the example, because it depends on the scene. Lengths here are in mm, and the
//! state of the library is in m.
use std::path::PathBuf;
use std::time::Instant;

use rayon::prelude::*;
use symplect3d::backend::CpuRayonBackend;
use symplect3d::camera::Camera;
use symplect3d::foam::{FilmReflectance, Froth, Lather, LatherStep};
use symplect3d::glam::{Vec2, Vec3};
use symplect3d::material::LightingRig;
use symplect3d::math::portable::exp;
use symplect3d::math::{fbm2, fbm3, hash_u32, smoothstep, value_noise3, Ray};
use symplect3d::qa::QaReport;
use symplect3d::render::{try_render_dual, RenderConfig, Scene};
use symplect3d::sdf::Hit;

type Failure = Box<dyn std::error::Error>;

/// Steps before the first frame, so that the packing settles off screen.
const LEAD: u32 = 30;
const ID_WALL: u16 = 1;
const ID_BUBBLE: u16 = 2;

fn unit(seed: u32) -> f32 {
    (hash_u32(seed) >> 8) as f32 / 16_777_216.0
}

fn key_dir() -> Vec3 {
    Vec3::new(-0.55, 0.62, 0.56).normalize()
}

fn mirror(d: Vec3, n: Vec3) -> Vec3 {
    d - n * (2.0 * d.dot(n))
}

/// Schlick's approximation for a water surface.
fn fresnel(cos: f32) -> f32 {
    let x = 1.0 - cos.clamp(0.0, 1.0);
    0.02 + 0.98 * x * x * x * x * x
}

/// A dim bathroom with a window at the upper left and a warm lamp on the right.
fn room(d: Vec3) -> Vec3 {
    let up = smoothstep(-0.8, 0.9, d.y);
    let mut color = Vec3::new(0.10, 0.11, 0.12).lerp(Vec3::new(0.34, 0.39, 0.44), up);
    let window = key_dir();
    let right = Vec3::Y.cross(window).normalize();
    let above = window.cross(right);
    let depth = d.dot(window);
    if depth > 0.3 {
        let (u, v) = (d.dot(right) / depth, d.dot(above) / depth);
        let pane = smoothstep(0.34, 0.29, u.abs()) * smoothstep(0.46, 0.41, v.abs());
        let bars = smoothstep(0.008, 0.022, u.abs()) * smoothstep(0.008, 0.022, v.abs());
        color += Vec3::new(9.0, 10.0, 11.0) * (pane * bars);
    }
    let lamp = Vec3::new(0.86, -0.05, 0.5).normalize();
    let near = smoothstep(0.93, 0.985, d.dot(lamp));
    color + Vec3::new(3.2, 2.1, 1.2) * near
}

/// Centre, half axes and height of each heap in mm.
const HEAPS: [[f32; 5]; 8] = [
    [-17.0, 9.0, 19.0, 16.0, 11.0],
    [-3.0, 3.0, 12.0, 10.0, 8.0],
    [21.0, 13.0, 14.0, 11.0, 9.0],
    [-27.0, -9.0, 7.0, 8.5, 5.5],
    [27.0, -6.0, 6.5, 5.5, 4.5],
    [8.0, -12.0, 3.6, 4.4, 3.0],
    [38.0, 10.0, 3.2, 2.8, 2.4],
    [-38.0, 6.0, 2.6, 3.0, 2.2],
];

/// Height of the lather above the wall at the start, with an irregular outline.
fn thickness(p: Vec2) -> f32 {
    let warp = Vec2::new(
        fbm2(p * 0.16 + Vec2::new(3.7, 9.1), 3),
        fbm2(p * 0.16 + Vec2::new(41.3, 2.9), 3),
    ) - Vec2::splat(0.5);
    HEAPS
        .iter()
        .map(|&[x, y, a, b, h]| {
            let q = p + warp * 9.0 * (a / 10.0).min(1.0);
            let (u, v) = ((q.x - x) / a, (q.y - y) / b);
            h * (1.0 - u * u - v * v).max(0.0).sqrt()
        })
        .fold(0.0, f32::max)
}

/// Spheres sorted into cubic cells, to find the ones near a point.
struct Grid {
    size: f32,
    cells: std::collections::BTreeMap<[i32; 3], Vec<u32>>,
}

impl Grid {
    fn new(size: f32) -> Self {
        Self {
            size,
            cells: Default::default(),
        }
    }

    fn key(&self, p: Vec3) -> [i32; 3] {
        (p / self.size).floor().as_ivec3().to_array()
    }

    fn insert(&mut self, p: Vec3, i: usize) {
        let key = self.key(p);
        self.cells.entry(key).or_default().push(i as u32);
    }

    /// Calls `f` for every sphere whose centre lies within `reach` of `p`, and some more.
    fn near(&self, p: Vec3, reach: f32, mut f: impl FnMut(usize)) {
        let low = self.key(p - Vec3::splat(reach));
        let high = self.key(p + Vec3::splat(reach));
        for x in low[0]..=high[0] {
            for y in low[1]..=high[1] {
                for z in low[2]..=high[2] {
                    for &i in self.cells.get(&[x, y, z]).into_iter().flatten() {
                        f(i as usize);
                    }
                }
            }
        }
    }
}

/// Packs the heaps from large to small bubbles. Each accepted bubble touches its nearest
/// neighbor at most, and all of them then swell into each other a little.
fn pack() -> Result<Lather, Failure> {
    // Largest and smallest radius, trials and depth below the surface that is filled.
    const LEVELS: [(f32, f32, u32, f32); 5] = [
        (3.2, 2.0, 1_000, 99.0),
        (2.0, 1.2, 8_000, 99.0),
        (1.2, 0.7, 60_000, 99.0),
        (0.7, 0.45, 250_000, 5.0),
        (0.45, 0.28, 500_000, 2.4),
    ];
    let mut spheres: Vec<(Vec3, f32)> = Vec::new();
    let mut grid = Grid::new(2.0);
    let mut seed = 1u32;
    let mut next = || {
        seed += 1;
        unit(seed)
    };
    for (level, &(largest, smallest, trials, depth)) in LEVELS.iter().enumerate() {
        for _ in 0..trials {
            let p = Vec2::new(-46.0 + 92.0 * next(), -20.0 + 48.0 * next());
            let (below, pick) = (next(), next());
            let top = thickness(p);
            if top < 2.0 * smallest {
                continue;
            }
            let z = (top - below * top.min(depth)).max(0.8 * smallest);
            let p = p.extend(z);
            // Patches of fine lather between coarse ones.
            if level < 2 && fbm3(p * 0.14, 2) < 0.46 {
                continue;
            }
            let mut free = (largest * (0.6 + 0.4 * pick)).min(z / 0.8);
            grid.near(p, free + 3.5, |i| {
                free = free.min(spheres[i].0.distance(p) - spheres[i].1);
            });
            if free >= smallest {
                grid.insert(p, spheres.len());
                spheres.push((p, free));
            }
        }
    }
    let mut lather = Lather::new(Froth::default())?;
    for (i, &(p, r)) in spheres.iter().enumerate() {
        let film = 250e-9 + 650e-9 * unit(i as u32 ^ 0x9e37_79b9);
        // A bounded swelling, so that large bubbles do not swallow their small neighbors.
        lather.add(p * 1e-3, (r + 0.1 * r.min(0.6)) * 1e-3, film)?;
    }
    Ok(lather)
}

/// Deepest overlap of two bubbles as a share of the smaller radius.
fn deepest(lather: &Lather) -> f32 {
    let mut grid = Grid::new(2.0e-3);
    for (i, &p) in lather.position.iter().enumerate() {
        grid.insert(p, i);
    }
    let mut most = 0.0f32;
    for (i, &p) in lather.position.iter().enumerate() {
        let r = lather.radius[i];
        grid.near(p, 2.0 * r + 2e-3, |j| {
            let s = lather.radius[j];
            if j != i && s <= r {
                most = most.max((r + s - p.distance(lather.position[j])) / s);
            }
        });
    }
    most
}

/// Share of space filled by bubbles, on a coarse grid. It stands in for shadows.
struct Fog {
    data: Vec<f32>,
}

const FOG_CELL: f32 = 1.2;
const FOG_MIN: Vec3 = Vec3::new(-66.0, -52.0, -2.4);
const FOG_DIM: [usize; 3] = [110, 87, 16];

impl Fog {
    fn new(bubbles: &[(Vec3, f32)]) -> Self {
        let mut data = vec![0.0f32; FOG_DIM[0] * FOG_DIM[1] * FOG_DIM[2]];
        for &(c, r) in bubbles {
            let fill = 4.19 * r * r * r / (FOG_CELL * FOG_CELL * FOG_CELL);
            let g = (c - FOG_MIN) / FOG_CELL - Vec3::splat(0.5);
            let f = g.floor();
            let t = g - f;
            for corner in 0..8 {
                let o = [corner & 1, (corner >> 1) & 1, corner >> 2];
                let mut index = 0;
                let mut weight = 1.0;
                let mut inside = true;
                for a in (0..3).rev() {
                    let k = f[a] as i32 + o[a];
                    inside &= k >= 0 && (k as usize) < FOG_DIM[a];
                    index = index * FOG_DIM[a] + k.max(0) as usize;
                    weight *= if o[a] == 1 { t[a] } else { 1.0 - t[a] };
                }
                if inside {
                    data[index] += fill * weight;
                }
            }
        }
        for v in &mut data {
            *v = v.min(1.0);
        }
        Self { data }
    }

    fn at(&self, p: Vec3) -> f32 {
        let g = (p - FOG_MIN) / FOG_CELL - Vec3::splat(0.5);
        let f = g.floor();
        if f.min_element() < 0.0 {
            return 0.0;
        }
        let [x, y, z] = f.as_uvec3().to_array().map(|v| v as usize);
        if x + 1 >= FOG_DIM[0] || y + 1 >= FOG_DIM[1] || z + 1 >= FOG_DIM[2] {
            return 0.0;
        }
        let t = g - f;
        let v = |x: usize, y: usize, z: usize| self.data[(z * FOG_DIM[1] + y) * FOG_DIM[0] + x];
        let line = |y, z| v(x, y, z) * (1.0 - t.x) + v(x + 1, y, z) * t.x;
        let face = |z| line(y, z) * (1.0 - t.y) + line(y + 1, z) * t.y;
        face(z) * (1.0 - t.z) + face(z + 1) * t.z
    }

    /// Transmittance from `p` in a direction, with extinction `k` per mm of full lather.
    fn through(&self, p: Vec3, dir: Vec3, k: f32) -> f32 {
        let depth: f32 = (0..14)
            .map(|i| self.at(p + dir * (0.8 + 1.3 * i as f32)))
            .sum();
        exp(-depth * 1.3 * k)
    }

    fn open(&self, p: Vec3) -> f32 {
        const DIRS: [Vec3; 5] = [
            Vec3::new(0.0, 0.0, 1.0),
            Vec3::new(0.7, 0.0, 0.71),
            Vec3::new(-0.7, 0.0, 0.71),
            Vec3::new(0.0, 0.7, 0.71),
            Vec3::new(0.0, -0.7, 0.71),
        ];
        let sum: f32 = DIRS.iter().map(|&d| self.through(p, d, 0.32)).sum();
        sum / DIRS.len() as f32
    }
}

/// Glaze color, normal and gloss of the wet tiled wall at a point.
fn wall(p: Vec2) -> (Vec3, Vec3) {
    const TILE: Vec2 = Vec2::new(31.0, 23.0);
    let row = ((p.y + 8.0) / TILE.y).floor();
    let shift = if row as i32 % 2 == 0 {
        0.0
    } else {
        0.5 * TILE.x
    };
    let q = Vec2::new(p.x + shift + 6.0, p.y + 8.0);
    let cell = (q / TILE).floor();
    let local = q - cell * TILE - TILE * 0.5;
    let edge = TILE * 0.5 - local.abs();
    let joint = edge.x.min(edge.y);
    let grout = smoothstep(0.75, 0.55, joint);
    let tone = unit((cell.x as i32 * 73 + cell.y as i32 * 1009) as u32);
    let cloud = fbm2(p * 0.11, 3);
    let glaze = Vec3::new(0.016, 0.070, 0.082).lerp(Vec3::new(0.035, 0.125, 0.130), cloud)
        * (0.82 + 0.36 * tone);
    let color = glaze.lerp(
        Vec3::new(0.30, 0.31, 0.29) * (0.8 + 0.4 * fbm2(p * 2.6, 2)),
        grout,
    );
    // The shoulders of the joint are round, and the glaze is slightly wavy.
    let bevel = smoothstep(1.9, 0.6, joint) * (1.0 - grout) * 0.5;
    let side = if edge.x < edge.y {
        Vec2::new(local.x.signum(), 0.0)
    } else {
        Vec2::new(0.0, local.y.signum())
    };
    let wave = Vec2::new(
        fbm2(p * 0.19 + Vec2::splat(5.0), 2),
        fbm2(p * 0.19 + Vec2::splat(31.0), 2),
    ) - Vec2::splat(0.5);
    let mut tilt = side * bevel + wave * 0.12;
    // Drops of water in patches, stretched downward.
    for (size, share) in [(8.3f32, 0.5), (3.1, 0.22)] {
        let drop_cell = (p / size).floor();
        let seed =
            (drop_cell.x as i32 * 7919 + drop_cell.y as i32 * 104_729) as u32 ^ size.to_bits();
        let patch = fbm2(drop_cell * size * 0.07 + Vec2::splat(11.0), 2);
        if unit(seed) < share * smoothstep(0.3, 0.7, patch) * 1.6 && grout < 0.5 {
            let random = unit(seed ^ 1);
            let radius = size * (0.05 + 0.17 * random * random);
            let jitter = Vec2::new(unit(seed ^ 2), unit(seed ^ 3));
            let centre = (drop_cell + jitter * 0.5 + 0.25) * size;
            // The outline is not quite round.
            let ragged = 0.92 + 0.16 * fbm2(p * 0.6, 2);
            let o = (p - centre) / Vec2::new(radius, radius * (1.15 + 0.5 * random)) * ragged;
            let inside = o.length_squared();
            if inside < 1.0 {
                tilt = o * (0.95 / (1.2 - inside).sqrt()).min(1.6);
            }
        }
    }
    (color, Vec3::new(tilt.x, tilt.y, 1.0).normalize())
}

#[derive(Clone, Copy)]
struct Bubble {
    centre: Vec3,
    radius: f32,
    film: f32,
    seed: u32,
    /// Direct light and share of the sky that reach the bubble.
    key: f32,
    open: f32,
}

/// Face of a cell: unit normal, distance from the centre and the bubble behind it.
#[derive(Clone, Copy)]
struct Face {
    normal: Vec3,
    offset: f32,
    other: u32,
}

struct Heap {
    bubbles: Vec<Bubble>,
    faces: Vec<Vec<Face>>,
    /// Bubbles that can cover each block of pixels, nearest first: distance and index.
    bins: Vec<Vec<(f32, u32)>>,
    columns: usize,
    size: [u32; 2],
    fog: Fog,
    film: FilmReflectance,
    rig: LightingRig,
}

const BIN: u32 = 8;

fn camera() -> Camera {
    Camera::look_at(
        Vec3::new(52.0, -30.0, 190.0),
        Vec3::new(-1.0, -1.0, 2.0),
        Vec3::Y,
        17.0,
    )
}

impl Heap {
    fn new(lather: &Lather, width: u32, height: u32) -> Result<Self, Failure> {
        let spheres: Vec<(Vec3, f32)> = lather
            .position
            .iter()
            .zip(&lather.radius)
            .map(|(&p, &r)| (p * 1e3, r * 1e3))
            .collect();
        let fog = Fog::new(&spheres);
        let bubbles: Vec<Bubble> = (0..spheres.len())
            .into_par_iter()
            .map(|i| {
                let (centre, radius) = spheres[i];
                Bubble {
                    centre,
                    radius,
                    film: lather.film[i] * 1e9,
                    seed: hash_u32(lather.id[i]),
                    key: fog.through(centre, key_dir(), 0.22),
                    open: fog.open(centre),
                }
            })
            .collect();
        let mut grid = Grid::new(2.0);
        for (i, &(p, _)) in spheres.iter().enumerate() {
            grid.insert(p, i);
        }
        let widest = spheres.iter().fold(0.0f32, |a, s| a.max(s.1));
        let faces = (0..spheres.len())
            .into_par_iter()
            .map(|i| {
                let (p, r) = spheres[i];
                let mut faces = Vec::new();
                grid.near(p, r + widest, |j| {
                    let (q, s) = spheres[j];
                    let d = p.distance(q);
                    if j != i && d < r + s && d > 1e-4 {
                        faces.push(Face {
                            normal: (q - p) / d,
                            offset: (d * d + r * r - s * s) / (2.0 * d),
                            other: j as u32,
                        });
                    }
                });
                faces
            })
            .collect();
        let cam = camera();
        let columns = width.div_ceil(BIN) as usize;
        let rows = height.div_ceil(BIN) as usize;
        let mut bins = vec![Vec::new(); columns * rows];
        for (i, &(p, r)) in spheres.iter().enumerate() {
            let Some(at) = cam.project(p, width, height) else {
                continue;
            };
            let reach = 1.08 * r / (at.z * cam.tan_half_fov) * 0.5 * height as f32 + 1.0;
            let span = |v: f32, n: usize| (v / BIN as f32).floor().clamp(0.0, n as f32 - 1.0);
            let near = cam.position.distance(p) - r;
            for y in span(at.y - reach, rows) as usize..=span(at.y + reach, rows) as usize {
                for x in span(at.x - reach, columns) as usize..=span(at.x + reach, columns) as usize
                {
                    bins[y * columns + x].push((near, i as u32));
                }
            }
        }
        bins.par_iter_mut()
            .for_each(|b| b.sort_by(|a, b| a.0.total_cmp(&b.0).then(a.1.cmp(&b.1))));
        Ok(Self {
            bubbles,
            faces,
            bins,
            columns,
            size: [width, height],
            fog,
            film: FilmReflectance::new(1.33)?,
            rig: LightingRig {
                sun_dir: key_dir(),
                sun_color: Vec3::new(3.2, 3.1, 2.9),
                sky_zenith: Vec3::new(0.40, 0.46, 0.56),
                sky_horizon: Vec3::new(0.52, 0.55, 0.58),
                ground_bounce: Vec3::new(0.26, 0.24, 0.22),
                fog_density: 0.0,
            },
        })
    }

    /// First outer film that the ray enters behind `from`.
    fn enter(&self, ray: &Ray, from: f32) -> Option<(f32, u32)> {
        let at = camera().project(ray.at(190.0), self.size[0], self.size[1])?;
        let x = (at.x.max(0.0) as u32 / BIN) as usize;
        let y = (at.y.max(0.0) as u32 / BIN) as usize;
        let bin = self.bins.get(y * self.columns + x.min(self.columns - 1))?;
        let mut best: Option<(f32, u32)> = None;
        for &(near, i) in bin {
            if best.is_some_and(|(t, _)| near >= t) {
                break;
            }
            let b = &self.bubbles[i as usize];
            let to = b.centre - ray.origin;
            let along = to.dot(ray.dir);
            let square = b.radius * b.radius - (to - ray.dir * along).length_squared();
            if square > 0.0 {
                let t = along - square.sqrt();
                if t > from && best.is_none_or(|(nearest, _)| t < nearest) {
                    best = Some((t, i));
                }
            }
        }
        best
    }

    /// Where a ray at `q` from the centre of cell `i` leaves it: distance and the face, or
    /// none for the film to the air.
    fn leave(&self, i: u32, q: Vec3, d: Vec3) -> (f32, Option<Face>) {
        let r = self.bubbles[i as usize].radius;
        let b = q.dot(d);
        let mut best = -b + (b * b - q.length_squared() + r * r).max(0.0).sqrt();
        let mut at = None;
        for face in &self.faces[i as usize] {
            let towards = face.normal.dot(d);
            if towards > 1e-5 {
                let t = ((face.offset - face.normal.dot(q)) / towards).max(0.0);
                if t < best {
                    (best, at) = (t, Some(*face));
                }
            }
        }
        (best, at)
    }

    /// Distance within the film with normal `n` from `q` to the nearest seam with another
    /// face of cell `i`.
    fn seam(&self, i: u32, q: Vec3, n: Vec3, skip: Option<u32>) -> f32 {
        let mut best = f32::INFINITY;
        for face in &self.faces[i as usize] {
            if Some(face.other) != skip {
                let gap = (face.offset - face.normal.dot(q)).max(0.0);
                let cos = face.normal.dot(n);
                best = best.min(gap * gap / (1.0 - cos * cos).max(0.01));
            }
        }
        best.sqrt()
    }

    /// Light that the liquid of a bubble scatters towards the viewer.
    fn milk(&self, b: &Bubble, n: Vec3) -> Vec3 {
        let wrap = (0.6 * n.dot(key_dir()) + 0.4).max(0.0);
        let sun = Vec3::new(1.15, 1.10, 1.02) * (b.key * (0.25 + 0.75 * wrap));
        let sky = Vec3::new(0.34, 0.40, 0.47) * (0.25 + 0.75 * b.open) * (0.8 + 0.2 * n.y);
        sun + sky
    }

    /// One film: adds its reflection and the channel of liquid at its rim.
    #[allow(clippy::too_many_arguments)]
    fn pass(
        &self,
        light: &mut Vec3,
        through: &mut Vec3,
        d: Vec3,
        n: Vec3,
        b: &Bubble,
        nm: f32,
        seam: f32,
        open: f32,
    ) {
        let n = if n.dot(d) > 0.0 { -n } else { n };
        let cos = -d.dot(n);
        let r = self.film.at(nm * 1e-9, cos);
        let mut seen = r * room(mirror(d, n)) * open;
        // Unresolved liquid in the film, and the channel around it.
        let width = 0.05 * b.radius + 0.025;
        let near = (1.0 - seam / width).max(0.0);
        let cover = 0.035 + 0.16 * exp(-b.radius * 2.4) + 0.62 * near * near * (3.0 - 2.0 * near);
        if near > 0.0 {
            seen += room(mirror(d, n)) * (fresnel(cos) * near * open * 0.5);
        }
        seen += self.milk(b, n) * cover;
        *light += *through * seen;
        *through *= (Vec3::ONE - r) * (1.0 - cover);
    }

    /// Follows a ray through the lather from its first film until the wall at `end`.
    fn lather(&self, ray: &Ray, mut t: f32, mut i: u32, end: f32) -> (Vec3, Vec3) {
        let (mut light, mut through) = (Vec3::ZERO, Vec3::ONE);
        let d = ray.dir;
        let mut films = 0;
        loop {
            let b = self.bubbles[i as usize];
            let q = ray.at(t) - b.centre;
            let n = q / b.radius;
            // Films drain downward, and large ones carry moving patterns.
            let swirl = value_noise3(n * 2.3 + Vec3::splat((b.seed % 97) as f32)) - 0.5;
            let outer = |n: Vec3| (b.film * (1.0 - 0.45 * n.y) + 420.0 * swirl).max(30.0);
            let open = 0.3 + 0.7 * b.open;
            let seam = self.seam(i, q, n, None);
            self.pass(&mut light, &mut through, d, n, &b, outer(n), seam, open);
            loop {
                let b = self.bubbles[i as usize];
                let q = ray.at(t) - b.centre;
                let (step, face) = self.leave(i, q, d);
                t += step;
                films += 1;
                if t >= end {
                    return (light, through);
                }
                let q = ray.at(t) - b.centre;
                let Some(face) = face else {
                    let n = q / b.radius;
                    let seam = self.seam(i, q, n, None);
                    let nm = (b.film * (1.0 - 0.45 * n.y)).max(30.0);
                    self.pass(&mut light, &mut through, d, n, &b, nm, seam, b.open);
                    break;
                };
                let other = self.bubbles[face.other as usize];
                let smaller = if other.radius < b.radius { other } else { b };
                let seam = self.seam(i, q, face.normal, Some(face.other));
                // The pressure of the smaller bubble bends the film into the larger one.
                let bend = (0.5 / other.radius - 0.5 / b.radius).clamp(-1.0, 1.0);
                let side = q - face.normal * q.dot(face.normal);
                let n = (side * bend - face.normal).normalize();
                let nm = 160.0 + 3.6 * ((b.seed ^ other.seed) & 127) as f32;
                let wall = Bubble {
                    radius: smaller.radius,
                    ..b
                };
                self.pass(
                    &mut light,
                    &mut through,
                    d,
                    n,
                    &wall,
                    nm,
                    seam,
                    b.open * 0.7,
                );
                i = face.other;
                if films > 22 || through.max_element() < 0.04 {
                    let rest = self.milk(&self.bubbles[i as usize], -d);
                    return (light + through * rest, Vec3::ZERO);
                }
            }
            match self.enter(ray, t + 2e-3) {
                Some((next, j)) if films < 34 && next < end => (t, i) = (next, j),
                _ => return (light, through),
            }
        }
    }

    fn wall_color(&self, ray: &Ray, t: f32) -> Vec3 {
        let p = ray.at(t);
        let (albedo, n) = wall(p.truncate());
        let sun = self.fog.through(p, key_dir(), 0.42);
        let open = self.fog.open(p);
        let ndl = n.dot(key_dir()).max(0.0);
        let diffuse = albedo * (Vec3::new(2.3, 2.2, 2.0) * ndl * sun + room(n) * (1.5 * open));
        let mirrored = mirror(ray.dir, n);
        let gloss = fresnel(-ray.dir.dot(n)) + 0.012;
        diffuse + room(mirrored) * (gloss * (0.25 + 0.75 * open * sun))
    }
}

impl Scene for Heap {
    fn name(&self) -> &'static str {
        "lather"
    }

    fn description(&self) -> &'static str {
        "lather sliding down a wet tiled wall"
    }

    fn camera(&self, _: f32) -> Camera {
        camera()
    }

    fn trace_primary(&self, ray: &Ray, _: f32) -> Option<Hit> {
        let end = -ray.origin.z / ray.dir.z;
        if let Some((t, i)) = self.enter(ray, 0.0).filter(|&(t, _)| t < end) {
            let b = &self.bubbles[i as usize];
            let position = ray.at(t);
            return Some(Hit {
                t,
                position,
                normal: (position - b.centre) / b.radius,
                surface_id: ID_BUBBLE,
            });
        }
        (end > 0.0 && end.is_finite()).then(|| {
            let position = ray.at(end);
            Hit {
                t: end,
                position,
                normal: wall(position.truncate()).1,
                surface_id: ID_WALL,
            }
        })
    }

    fn shade_beauty(&self, ray: &Ray, hit: Option<&Hit>, time: f32) -> Vec3 {
        self.shade_pair(ray, hit, time).0
    }

    fn shade_clay(&self, ray: &Ray, hit: Option<&Hit>, time: f32) -> f32 {
        self.shade_pair(ray, hit, time).1
    }

    fn shade_pair(&self, ray: &Ray, hit: Option<&Hit>, _: f32) -> (Vec3, f32) {
        let Some(hit) = hit else {
            return (room(ray.dir), 0.3);
        };
        let shadow = self.fog.through(hit.position, key_dir(), 0.42);
        let ao = 0.35 + 0.65 * self.fog.open(hit.position);
        let clay = self.rig.shade_clay(hit.normal, -ray.dir, shadow, ao);
        let end = -ray.origin.z / ray.dir.z;
        let beauty = match self.enter(ray, 0.0).filter(|&(t, _)| t < end) {
            Some((t, i)) if hit.surface_id == ID_BUBBLE => {
                let (light, through) = self.lather(ray, t, i, end);
                light + through * self.wall_color(ray, end)
            }
            _ => self.wall_color(ray, hit.t),
        };
        (beauty, clay)
    }
}

/// One soap bubble in front of the room, with a film that is thinnest at the top.
struct SoapBubble {
    film: FilmReflectance,
    rig: LightingRig,
}

impl SoapBubble {
    const RADIUS: f32 = 30.0;

    fn thickness_m(n: Vec3) -> f32 {
        let swirl = fbm3(n * 2.6 + Vec3::new(0.0, fbm3(n * 1.7, 3) * 2.5, 0.0), 4) - 0.5;
        let drained = (0.5 - 0.5 * n.y).max(0.0);
        (20.0 + 760.0 * drained + 420.0 * swirl * drained.sqrt()).max(8.0) * 1e-9
    }

    /// Reflection of the film at a point of the sphere.
    fn film_at(&self, d: Vec3, n: Vec3) -> Vec3 {
        self.film.at(Self::thickness_m(n), d.dot(n))
    }
}

impl Scene for SoapBubble {
    fn name(&self) -> &'static str {
        "soap_bubble"
    }

    fn description(&self) -> &'static str {
        "the colors of one soap bubble"
    }

    fn camera(&self, _: f32) -> Camera {
        Camera::look_at(Vec3::new(0.0, 0.0, 190.0), Vec3::ZERO, Vec3::Y, 24.0)
    }

    fn trace_primary(&self, ray: &Ray, _: f32) -> Option<Hit> {
        let along = -ray.origin.dot(ray.dir);
        let square = Self::RADIUS * Self::RADIUS - (ray.origin + ray.dir * along).length_squared();
        (square > 0.0).then(|| {
            let t = along - square.sqrt();
            Hit {
                t,
                position: ray.at(t),
                normal: ray.at(t) / Self::RADIUS,
                surface_id: ID_BUBBLE,
            }
        })
    }

    fn shade_beauty(&self, ray: &Ray, hit: Option<&Hit>, time: f32) -> Vec3 {
        self.shade_pair(ray, hit, time).0
    }

    fn shade_clay(&self, ray: &Ray, hit: Option<&Hit>, time: f32) -> f32 {
        self.shade_pair(ray, hit, time).1
    }

    fn shade_pair(&self, ray: &Ray, hit: Option<&Hit>, _: f32) -> (Vec3, f32) {
        // A darker view of the room than the lights that it reflects.
        let back = |d: Vec3| room(Vec3::new(d.x, d.y, -d.z)) * 0.12;
        let Some(hit) = hit else {
            return (back(ray.dir), 0.12);
        };
        let d = ray.dir;
        let clay = self.rig.shade_clay(hit.normal, -d, 1.0, 1.0);
        let near = self.film_at(d, hit.normal);
        let far = ray.at(2.0 * -hit.position.dot(d) + hit.t);
        let inner = far / Self::RADIUS;
        let second = self.film_at(d, inner);
        let beauty = near * room(mirror(d, hit.normal))
            + (Vec3::ONE - near)
                * (second * room(mirror(d, -inner)) + (Vec3::ONE - second) * back(d));
        (beauty, clay)
    }
}

/// Renders one picture, checks it and writes it as `<stem>_beauty.png` and `_clay.png`.
fn draw<S: Scene>(
    scene: &S,
    cfg: RenderConfig,
    out: Option<&(PathBuf, String)>,
) -> Result<(), Failure> {
    let start = Instant::now();
    let pair = try_render_dual(scene, &CpuRayonBackend::new(), cfg)?;
    let render = start.elapsed().as_secs_f64();
    let qa = QaReport::evaluate(scene.name(), cfg.frame, &pair);
    println!(
        "render {}x{} at {} spp {render:.2} s  geometry hash {:016x}",
        cfg.width, cfg.height, cfg.samples, pair.geometry_hash
    );
    if let Some((dir, stem)) = out {
        std::fs::create_dir_all(dir)?;
        pair.beauty
            .save_png(dir.join(format!("{stem}_beauty.png")))?;
        pair.clay.save_png(dir.join(format!("{stem}_clay.png")))?;
    }
    if qa.pass {
        Ok(())
    } else {
        println!("{}", qa.to_json());
        Err("QA failed".into())
    }
}

/// A heap of `count` bubbles in jittered rows against the wall.
fn crowd(count: usize) -> Result<Lather, Failure> {
    let mut lather = Lather::new(Froth::default())?;
    for i in 0..count {
        let k = i as u32;
        let cell = Vec3::new((i % 50) as f32, (i / 50 % 50) as f32, (i / 2500) as f32);
        let jitter = Vec3::new(unit(4 * k), unit(4 * k + 1), unit(4 * k + 2)) - 0.5;
        let p = (cell + jitter * 0.3) * 1.5e-3 + Vec3::Z * 0.8e-3;
        let r = 0.6e-3 + 0.4e-3 * unit(4 * k + 3);
        lather.add(p, r, 150e-9 + 700e-9 * unit(k ^ 0x5151))?;
    }
    Ok(lather)
}

fn bench(count: usize, steps: u32) -> Result<(), Failure> {
    let mut hashes = Vec::new();
    for threads in [1, 2, 4, 10] {
        let pool = rayon::ThreadPoolBuilder::new()
            .num_threads(threads)
            .build()?;
        let mut lather = crowd(count)?;
        let start = Instant::now();
        pool.install(|| {
            let backend = CpuRayonBackend::new();
            (0..steps).try_for_each(|_| lather.step_with(&backend, LatherStep::default()))
        })?;
        let seconds = start.elapsed().as_secs_f64();
        let finite = lather.position.iter().all(|p| p.is_finite());
        println!(
            "{threads:2} threads  {count} bubbles, {} left after {steps} steps  {seconds:.1} s  \
             finite {finite}  deepest overlap {:.3}  state hash {:016x}",
            lather.len(),
            deepest(&lather),
            lather.state_hash()
        );
        hashes.push(lather.state_hash());
    }
    if hashes.windows(2).all(|h| h[0] == h[1]) {
        Ok(())
    } else {
        Err("state depends on the thread count".into())
    }
}

fn main() -> Result<(), Failure> {
    const USAGE: &str = "usage: lather [bubble|bench] [numbers...] [PNG_DIR]";
    let mut args: Vec<String> = std::env::args().skip(1).collect();
    let mode = match args.first().map(String::as_str) {
        Some("bubble" | "bench") => args.remove(0),
        _ => String::new(),
    };
    let mut args = args.into_iter();
    let mut number = |default: u32| args.next().map_or(Ok(default), |v| v.parse());
    if mode == "bench" {
        let (count, steps) = (number(20_000)?, number(300)?);
        return bench(count as usize, steps);
    }
    let frames = if mode == "bubble" { 1 } else { number(1)? };
    let (width, height) = (number(640)?, number(360)?);
    let samples = number(4)?;
    let out = args.next().map(PathBuf::from);
    if frames == 0 || args.next().is_some() {
        return Err(USAGE.into());
    }
    let mut cfg = RenderConfig {
        width,
        height,
        frame: 0,
        fps: 30,
        samples,
    };
    if mode == "bubble" {
        let scene = SoapBubble {
            film: FilmReflectance::new(1.33)?,
            rig: LightingRig {
                sun_dir: key_dir(),
                sun_color: Vec3::ONE,
                sky_zenith: Vec3::ONE,
                sky_horizon: Vec3::ONE,
                ground_bounce: Vec3::ONE,
                fog_density: 0.0,
            },
        };
        let out = out.map(|dir| (dir, "bubble".to_string()));
        return draw(&scene, cfg, out.as_ref());
    }

    let backend = CpuRayonBackend::new();
    let mut lather = pack()?;
    let gas = lather.gas_volume();
    println!(
        "{} bubbles  deepest overlap {:.3}",
        lather.len(),
        deepest(&lather)
    );
    // Settle without gravity first: the largest move tells whether the packing bursts apart.
    let mut farthest = 0.0f32;
    for step in 0..LEAD {
        let before = (step == 0).then(|| lather.position.clone());
        let still = LatherStep {
            gravity: Vec3::ZERO,
            ..LatherStep::default()
        };
        lather.step_with(&backend, still)?;
        if let Some(before) = before {
            for (a, b) in before.iter().zip(&lather.position) {
                farthest = farthest.max(a.distance(*b));
            }
        }
    }
    println!(
        "first step moved at most {:.3} mm  settled overlap {:.3}",
        farthest * 1e3,
        deepest(&lather)
    );
    let mean_y = |l: &Lather| {
        let sum: f64 = l.position.iter().map(|p| f64::from(p.y)).sum();
        sum / l.len().max(1) as f64
    };
    let from = mean_y(&lather);
    let mut times = Vec::new();
    for frame in 0..frames {
        let start = Instant::now();
        lather.step_with(&backend, LatherStep::default())?;
        times.push(start.elapsed().as_secs_f64() * 1e3);
        cfg.frame = frame;
        let scene = Heap::new(&lather, width, height)?;
        let stem = out.clone().map(|dir| (dir, format!("frame_{frame:04}")));
        draw(&scene, cfg, stem.as_ref())?;
    }
    times.sort_by(f64::total_cmp);
    println!(
        "mean height fell by {:.2} mm",
        (from - mean_y(&lather)) * 1e3
    );
    println!(
        "{} bubbles left  step {:.2} ms (median)  deepest overlap {:.3}  gas balance {:.1e}  \
         state hash {:016x}",
        lather.len(),
        times[times.len() / 2],
        deepest(&lather),
        (lather.gas_volume() + lather.released - gas) / gas,
        lather.state_hash()
    );
    Ok(())
}
