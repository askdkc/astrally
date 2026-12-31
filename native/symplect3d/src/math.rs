//! Core math, ray, bounding-box, deterministic hashing, and procedural noise primitives.

use std::cell::Cell;
use std::ops::{Add, AddAssign, Div, Mul, Sub};

use glam::{UVec4, Vec2, Vec3, Vec4, Vec4Swizzles};

pub mod portable;

pub(crate) use portable::simd::sin4;
use portable::simd::{corners2x4, corners3x4};

/// A 3D ray with origin and unit direction.
#[derive(Debug, Clone, Copy)]
pub struct Ray {
    pub origin: Vec3,
    pub dir: Vec3,
}

impl Ray {
    /// Use the negative Z axis if the supplied direction cannot be normalized.
    #[inline]
    pub fn new(origin: Vec3, dir: Vec3) -> Self {
        Self {
            origin,
            dir: dir.normalize_or(Vec3::NEG_Z),
        }
    }

    #[inline]
    pub fn at(&self, t: f32) -> Vec3 {
        self.origin + self.dir * t
    }

    #[inline]
    pub(crate) fn is_finite(&self) -> bool {
        self.origin.is_finite() && self.dir.is_finite()
    }
}

/// Axis-aligned bounding box for fast spatial culling.
#[derive(Debug, Clone, Copy)]
pub struct Aabb {
    pub min: Vec3,
    pub max: Vec3,
}

impl Aabb {
    #[inline]
    pub fn new(min: Vec3, max: Vec3) -> Self {
        Self { min, max }
    }

    /// Slab ray-AABB intersection returning Some((t_near, t_far)).
    #[inline]
    pub fn intersect(&self, ray: &Ray, t_min: f32, t_max: f32) -> Option<(f32, f32)> {
        if !ray.is_finite()
            || ray.dir == Vec3::ZERO
            || !self.min.is_finite()
            || !self.max.is_finite()
            || !self.min.cmple(self.max).all()
            || t_min.is_nan()
            || t_max.is_nan()
            || t_min > t_max
        {
            return None;
        }
        let (mut near, mut far) = (t_min, t_max);
        for axis in 0..3 {
            let origin = ray.origin[axis];
            let direction = ray.dir[axis];
            if direction == 0.0 {
                // A ray on either face stays inside this slab, including for -0.0.
                if origin < self.min[axis] || origin > self.max[axis] {
                    return None;
                }
                continue;
            }
            let a = (self.min[axis] - origin) / direction;
            let b = (self.max[axis] - origin) / direction;
            near = near.max(a.min(b));
            far = far.min(a.max(b));
            if far < near {
                return None;
            }
        }
        Some((near, far))
    }
}

/// Smooth Hermite interpolation between edge0 and edge1.
#[inline]
pub fn smoothstep(edge0: f32, edge1: f32, x: f32) -> f32 {
    if edge0 == edge1 {
        return if x >= edge0 { 1.0 } else { 0.0 };
    }
    let t = ((x - edge0) / (edge1 - edge0)).clamp(0.0, 1.0);
    t * t * (3.0 - 2.0 * t)
}

/// [smoothstep] in four lanes, for edges that differ.
#[inline]
pub(crate) fn smoothstep4(edge0: f32, edge1: f32, x: Vec4) -> Vec4 {
    let t = (x - edge0) / (edge1 - edge0);
    // Vector minimums handle NaN differently on each CPU. These steps are f32::clamp.
    let t = Vec4::select(t.cmplt(Vec4::ZERO), Vec4::ZERO, t);
    let t = Vec4::select(t.cmpgt(Vec4::ONE), Vec4::ONE, t);
    t * t * (3.0 - 2.0 * t)
}

/// Linear interpolation.
#[inline]
pub fn lerp(a: f32, b: f32, t: f32) -> f32 {
    a + (b - a) * t
}

/// The smaller of two numbers, or `b` if they are equal or either is NaN. `f32::min` leaves
/// the sign of a zero to the processor and needs extra instructions to skip a NaN in `b`.
#[inline]
pub(crate) fn min(a: f32, b: f32) -> f32 {
    if a < b {
        a
    } else {
        b
    }
}

/// The larger of two numbers, or `b` if they are equal or either is NaN. See [min].
#[inline]
pub(crate) fn max(a: f32, b: f32) -> f32 {
    if a > b {
        a
    } else {
        b
    }
}

/// The fifth power, multiplied in a fixed order.
#[inline]
pub(crate) fn pow5(x: f32) -> f32 {
    let square = x * x;
    square * square * x
}

/// Sine and cosine for `|x|` up to 2 from their Taylor series. Uses only exactly rounded
/// operations, so unlike the C math library it returns the same bits on every platform.
pub(crate) fn sin_cos(x: f64) -> (f64, f64) {
    let z = x * x;
    let (mut sin, mut cos) = (1.0, 1.0);
    for k in (1..=12).rev() {
        let n = 2.0 * f64::from(k);
        sin = 1.0 - sin * z / (n * (n + 1.0));
        cos = 1.0 - cos * z / (n * (n - 1.0));
    }
    (x * sin, cos)
}

/// Deterministic 32-bit PCG-style hash for pixel/voxel seeding.
// The hashes in portable::simd repeat this and the lattice values below. Change both.
#[inline]
pub const fn hash_u32(mut x: u32) -> u32 {
    x = x.wrapping_mul(747796405).wrapping_add(2891336453);
    let word = ((x >> ((x >> 28).wrapping_add(4))) ^ x).wrapping_mul(277803737);
    (word >> 22) ^ word
}

/// Deterministic float in [0.0, 1.0) from 3D integer lattice coordinates.
#[inline]
pub const fn hash3(ix: i32, iy: i32, iz: i32) -> f32 {
    let h = hash_u32(
        (ix as u32).wrapping_mul(374761393)
            ^ (iy as u32).wrapping_mul(668265263)
            ^ (iz as u32).wrapping_mul(2147483647),
    );
    (h & 0x00FF_FFFF) as f32 / 16_777_216.0
}

/// Deterministic float in [0.0, 1.0) from 2D integer lattice coordinates.
#[inline]
pub const fn hash2(ix: i32, iy: i32) -> f32 {
    let h = hash_u32((ix as u32).wrapping_mul(374761393) ^ (iy as u32).wrapping_mul(668265263));
    (h & 0x00FF_FFFF) as f32 / 16_777_216.0
}

/// From here upward every f32 is an integer, so a coordinate has no offset in its cell.
const WHOLE: f32 = 8_388_608.0;

/// Splits a finite coordinate into its lattice cell and the offset inside it.
/// Equal to `x.floor()` and `x - x.floor()`, but stays inline on baseline x86-64,
/// where `floor` is a call into the C math library.
#[inline]
fn split_cell(x: f32) -> (i32, f32) {
    if x.abs() >= WHOLE {
        // The cast saturates beyond i32.
        return (x as i32, 0.0);
    }
    let truncated = x as i32;
    let cell = truncated - i32::from(truncated as f32 > x);
    (cell, x - cell as f32)
}

/// Lattice values at the corners of a 2D cell, in x-first order.
#[inline]
const fn corners2([ix, iy]: [i32; 2]) -> [f32; 4] {
    let (jx, jy) = (ix.wrapping_add(1), iy.wrapping_add(1));
    [hash2(ix, iy), hash2(jx, iy), hash2(ix, jy), hash2(jx, jy)]
}

/// Smooth 2D value noise in [0.0, 1.0].
// Fbm2Memo::sample, LaneCells2::noise, Fbm2Table::noise and simd::value_noise2x4 repeat these
// operations in vector lanes. Change all.
#[inline]
pub fn value_noise2(p: Vec2) -> f32 {
    if !p.is_finite() {
        return 0.0;
    }
    let (ix, fx) = split_cell(p.x);
    let (iy, fy) = split_cell(p.y);
    let f = Vec2::new(fx, fy);
    let u = f * f * (Vec2::splat(3.0) - 2.0 * f);
    let [a, b, c, d] = corners2([ix, iy]);
    lerp(lerp(a, b, u.x), lerp(c, d, u.x), u.y)
}

/// Lattice values at the corners of a 3D cell, in x-first order.
#[inline]
const fn corners3([ix, iy, iz]: [i32; 3]) -> [f32; 8] {
    let (jx, jy, jz) = (ix.wrapping_add(1), iy.wrapping_add(1), iz.wrapping_add(1));
    [
        hash3(ix, iy, iz),
        hash3(jx, iy, iz),
        hash3(ix, jy, iz),
        hash3(jx, jy, iz),
        hash3(ix, iy, jz),
        hash3(jx, iy, jz),
        hash3(ix, jy, jz),
        hash3(jx, jy, jz),
    ]
}

/// The lattice cell of a finite point and its smoothed offset inside.
#[inline]
fn split_cell3(p: Vec3) -> ([i32; 3], Vec3) {
    let (ix, fx) = split_cell(p.x);
    let (iy, fy) = split_cell(p.y);
    let (iz, fz) = split_cell(p.z);
    let f = Vec3::new(fx, fy, fz);
    ([ix, iy, iz], f * f * (Vec3::splat(3.0) - 2.0 * f))
}

/// Smooth 3D value noise in [0.0, 1.0].
// LaneCells3::noise and simd::value_noise3x4 repeat these operations in vector lanes. Change
// all.
// Always inline: with the lanes as a second caller, a call in every octave slowed the medium.
#[inline(always)]
pub fn value_noise3(p: Vec3) -> f32 {
    if !p.is_finite() {
        return 0.0;
    }
    let (cell, u) = split_cell3(p);
    let [n000, n100, n010, n110, n001, n101, n011, n111] = corners3(cell);

    let nx00 = lerp(n000, n100, u.x);
    let nx10 = lerp(n010, n110, u.x);
    let nx01 = lerp(n001, n101, u.x);
    let nx11 = lerp(n011, n111, u.x);

    let nxy0 = lerp(nx00, nx10, u.y);
    let nxy1 = lerp(nx01, nx11, u.y);
    lerp(nxy0, nxy1, u.z)
}

/// Sums octaves of noise with halving amplitudes and normalizes the result.
/// The noise is one value or a [Vec4] of independent lanes.
#[inline]
fn fbm<P, V>(mut p: P, octaves: usize, noise: impl Fn(usize, &P) -> V, next: impl Fn(P) -> P) -> V
where
    V: Default + AddAssign + Div<f32, Output = V>,
    f32: Mul<V, Output = V>,
{
    let mut sum = V::default();
    let mut amp = 0.5;
    let mut norm = 0.0;
    for octave in 0..octaves {
        if amp == 0.0 {
            break;
        }
        sum += amp * noise(octave, &p);
        norm += amp;
        p = next(p);
        amp *= 0.5;
    }
    if norm > 0.0 {
        sum / norm
    } else {
        V::default()
    }
}

#[inline]
fn next_octave2(p: Vec2) -> Vec2 {
    rotate_octave2(p.to_array()).into()
}

/// [next_octave2] for one point or for four points in lanes.
#[inline]
fn rotate_octave2<T>([x, y]: [T; 2]) -> [T; 2]
where
    T: Copy + Mul<f32, Output = T> + Add<Output = T> + Sub<Output = T>,
{
    [x * 1.62 - y * 1.21, x * 1.21 + y * 1.62]
}

#[inline]
fn next_octave3(p: Vec3) -> Vec3 {
    shift_octave3(p.to_array()).into()
}

/// [next_octave3] for one point or for four points in lanes.
#[inline]
fn shift_octave3<T>([x, y, z]: [T; 3]) -> [T; 3]
where
    T: Mul<f32, Output = T> + Add<f32, Output = T>,
{
    [x * 2.03 + 13.7, y * 2.03 + -7.3, z * 2.03 + 5.1]
}

/// 2D fractional Brownian motion in approximately [0.0, 1.0].
pub fn fbm2(p: Vec2, octaves: u32) -> f32 {
    fbm(p, octaves as usize, |_, p| value_noise2(*p), next_octave2)
}

/// 3D fractional Brownian motion in approximately [0.0, 1.0].
pub fn fbm3(p: Vec3, octaves: u32) -> f32 {
    fbm(p, octaves as usize, |_, p| value_noise3(*p), next_octave3)
}

/// The lattice cells last visited by four points in one octave. The values along the near and
/// the far edge of a cell are kept as the value at the first corner and the difference to the
/// second.
#[derive(Clone, Copy)]
struct LaneCells2 {
    cell: [Vec4; 2],
    edges: [[Vec4; 2]; 2],
}

impl LaneCells2 {
    /// Hashes the corners of four cells.
    #[inline]
    fn at(cell: [Vec4; 2]) -> Self {
        let [x, y] = cell.map(|axis| axis.to_array().map(|v| v as i32));
        // Neighboring rays mostly share a cell.
        let [a, b, c, d] = if x == [x[0]; 4] && y == [y[0]; 4] {
            let [a, b, c, d] = corners2([x[0], y[0]]);
            let all = |v: f32| Vec4::new(v, v, v, v);
            [all(a), all(b), all(c), all(d)]
        } else {
            corners2x4([x, y].map(|axis| UVec4::from_array(axis.map(|v| v as u32))))
        };
        let (b, d) = (b - a, d - c);
        Self {
            cell,
            edges: [[a, b], [c, d]],
        }
    }

    /// Moves `cells[i]` to the points in `octaves[i]`. Returns false if a point is not finite
    /// in some octave. Taking slices keeps one copy of this out of line for every
    /// [Fbm2Batch], which is faster.
    fn enter(cells: &mut [Self], octaves: &[[Vec4; 2]]) -> bool {
        // Each octave is farther from the origin than the one before.
        let finite = |[x, y]: &[Vec4; 2]| x.is_finite() && y.is_finite();
        if !octaves.last().is_some_and(finite) {
            return false;
        }
        for (cells, point) in cells.iter_mut().zip(octaves) {
            let cell = point.map(Vec4::floor);
            let same = cell[0].cmpeq(cells.cell[0]) & cell[1].cmpeq(cells.cell[1]);
            if !same.all() {
                *cells = Self::at(cell);
            }
        }
        true
    }

    /// The bits of [value_noise2] at four points in these cells.
    #[inline]
    fn noise(&self, &[x, y]: &[Vec4; 2]) -> Vec4 {
        let fade = |f: Vec4| f * f * (3.0 - 2.0 * f);
        let (ux, uy) = (fade(x - self.cell[0]), fade(y - self.cell[1]));
        let [near, far] = self
            .edges
            .map(|[first, difference]| first + difference * ux);
        near + (far - near) * uy
    }
}

/// [fbm2] at four points together, such as the steps of four neighboring rays. It returns the
/// bits of [fbm2] and hashes lattice cells only when a point leaves its cell. The lanes of
/// [Fbm2Memo] are octaves, which leave their cells one at a time. Here all points mostly
/// leave together and share the hashes of the next cell.
pub(crate) struct Fbm2Batch<const OCTAVES: usize>([LaneCells2; OCTAVES]);

impl<const OCTAVES: usize> Fbm2Batch<OCTAVES> {
    /// Takes the X and Y coordinates of the points.
    #[inline]
    pub(crate) fn sample(&mut self, points: [Vec4; 2]) -> Vec4 {
        let mut octaves = [points; OCTAVES];
        for i in 1..OCTAVES {
            octaves[i] = rotate_octave2(octaves[i - 1]);
        }
        // On Apple targets, splat is a library call unless it is evaluated at compile time.
        const HALF: Vec4 = Vec4::splat(0.5);
        // The offset from a cell lies in [0, 1) only inside that cell. Each step of a ray
        // waits for the last one, and this test is faster than waiting for floor. It rejects
        // NaN and, needlessly but safely, offsets that are zero or tiny.
        let mut inside = HALF.cmpeq(HALF);
        for (cells, point) in self.0.iter().zip(&octaves) {
            for (&v, &cell) in point.iter().zip(&cells.cell) {
                inside &= (v - cell - 0.5).abs().cmplt(HALF);
            }
        }
        if !inside.all() && !LaneCells2::enter(&mut self.0, &octaves) {
            let [x, y] = points.map(|axis| axis.to_array());
            let sample = |i| fbm2(Vec2::new(x[i], y[i]), OCTAVES as u32);
            return Vec4::from_array(std::array::from_fn(sample));
        }
        let noise = |octave: usize, p: &[Vec4; 2]| self.0[octave].noise(p);
        fbm(points, OCTAVES, noise, rotate_octave2)
    }
}

impl<const OCTAVES: usize> Default for Fbm2Batch<OCTAVES> {
    #[inline]
    fn default() -> Self {
        // No point lies in a cell at NaN, so the first sample enters its cells.
        let nowhere = LaneCells2 {
            cell: [Vec4::NAN; 2],
            edges: [[Vec4::NAN; 2]; 2],
        };
        Self([nowhere; OCTAVES])
    }
}

/// [fbm2] at four points together, for points in a box that is known in advance. It returns the
/// bits of [fbm2] and looks up every lattice cell, so it neither hashes nor waits for a branch
/// where points enter other cells, as [Fbm2Batch] does. The cells of all octaves share `CELLS`
/// places. With a power of two, a remainder bounds every index.
pub(crate) struct Fbm2Table<const OCTAVES: usize, const CELLS: usize> {
    octaves: [TableOctave; OCTAVES],
    /// The values at the first and the third corner of each cell and the differences to the
    /// second and the fourth, all times the weight of the octave.
    cells: Box<[Vec4; CELLS]>,
}

/// The cells of one octave in an [Fbm2Table], row by row.
#[derive(Clone, Copy)]
struct TableOctave {
    /// 2^23 plus the index of the cell at the origin, which may lie outside the table. Numbers
    /// from there to 2^24 hold an integer in their low bits.
    origin: f32,
    width: f32,
}

impl<const OCTAVES: usize, const CELLS: usize> Fbm2Table<OCTAVES, CELLS> {
    /// Covers a box and at least one more cell on every side in every octave. Panics if the
    /// table is too small for the box.
    pub(crate) fn new(min: Vec2, max: Vec2) -> Self {
        const { assert!(CELLS.is_power_of_two()) };
        let mut cells = Vec::with_capacity(CELLS);
        let mut corners = [min, max, Vec2::new(min.x, max.y), Vec2::new(max.x, min.y)];
        let mut weight = 0.5;
        let octaves = std::array::from_fn(|_| {
            // The octaves turn the box, but its corners remain the extreme points.
            let low = corners.into_iter().fold(Vec2::INFINITY, Vec2::min);
            let high = corners.into_iter().fold(Vec2::NEG_INFINITY, Vec2::max);
            let (low, high) = (low.floor().as_ivec2() - 1, high.floor().as_ivec2() + 1);
            let width = high.x - low.x + 1;
            let origin = cells.len() as i32 - (low.y * width + low.x);
            for iy in low.y..=high.y {
                for ix in low.x..=high.x {
                    let [a, b, c, d] = corners2([ix, iy]);
                    // The weights are powers of two, which scale a value and its rounding
                    // alike. The exception are products below the normal numbers, and these
                    // vanish in the sum with a corner that is not zero.
                    assert!(a.min(b).min(c).min(d) > 0.0, "a corner is zero");
                    cells.push(weight * Vec4::new(a, c, b - a, d - c));
                }
            }
            weight *= 0.5;
            corners = corners.map(next_octave2);
            TableOctave {
                origin: WHOLE + origin as f32,
                width: width as f32,
            }
        });
        assert!(cells.len() <= CELLS, "{} cells", cells.len());
        cells.resize(CELLS, Vec4::NAN);
        Self {
            octaves,
            cells: cells.try_into().expect("the table has its length"),
        }
    }

    /// Takes the X and Y coordinates of points in the box. Elsewhere the result is wrong.
    #[inline]
    pub(crate) fn sample(&self, points: [Vec4; 2]) -> Vec4 {
        let mut p = points;
        let mut sum = self.noise(&self.octaves[0], p);
        for octave in &self.octaves[1..] {
            p = rotate_octave2(p);
            sum += self.noise(octave, p);
        }
        // The sum of the weights.
        sum / const { 1.0 - 1.0 / (1_u32 << OCTAVES) as f32 }
    }

    /// [value_noise2] at four points, times the weight of the octave.
    #[inline]
    fn noise(&self, octave: &TableOctave, [x, y]: [Vec4; 2]) -> Vec4 {
        let (cx, cy) = (x.floor(), y.floor());
        let fade = |f: Vec4| f * f * (3.0 - 2.0 * f);
        let (ux, uy) = (fade(x - cx), fade(y - cy));
        let index = (cy * octave.width + cx + octave.origin).to_array();
        let [p, q, r, s] = index.map(|i| self.cells[i.to_bits() as usize % CELLS]);
        // The near and the far edge of two cells at a time.
        const HALVES: Vec4 = Vec4::new(-1.0, -1.0, 1.0, 1.0);
        let first = HALVES.cmplt(Vec4::ZERO);
        let edges = |p: Vec4, q: Vec4, u: Vec4| {
            Vec4::new(p.x, p.y, q.x, q.y) + Vec4::select(first, p.zwzw(), q) * u
        };
        let (low, high) = (edges(p, q, ux.xxyy()), edges(r, s, ux.zzww()));
        let near = Vec4::new(low.x, low.z, high.x, high.z);
        let far = Vec4::new(low.y, low.w, high.y, high.w);
        near + (far - near) * uy
    }
}

/// Whether a [Vec4] comparison holds in any lane.
// A function would have to name the type of the mask. That is BVec4A, or BVec4 if some crate in
// the build turns on the feature scalar-math of glam.
macro_rules! any {
    ($mask:expr) => {{
        use glam::Vec4;
        let mask = $mask;
        if cfg!(target_arch = "aarch64") {
            // Without a bitmask instruction, `mask.any()` narrows the lanes in several steps.
            const SET: Vec4 = Vec4::from_array([f32::from_bits(u32::MAX); 4]);
            let lanes = Vec4::select(mask, SET, Vec4::ZERO).to_array();
            lanes.map(f32::to_bits) != [0; 4]
        } else {
            mask.any()
        }
    }};
}
pub(crate) use any;

/// The lattice cell last visited in each of four octaves and the values at its
/// corners, in x-first order. Every vector holds one component of all octaves.
#[derive(Debug, Clone, Copy)]
struct Cells2 {
    cell: [Vec4; 2],
    corners: [Vec4; 4],
}

/// [fbm2] for coherent points, such as the steps along one ray. The first four octaves
/// share vector arithmetic and hash the corners of a lattice cell only on entering it.
/// Finer octaves rarely stay in a cell and match [fbm2] in speed.
///
/// Corner values depend on nothing but the cell, so [Self::sample] returns the bits
/// of [fbm2] for any query order. Keep one memo per ray or task, not in the scene.
/// Points that usually change cell between queries are faster with [fbm2].
///
/// ```
/// use symplect3d::{glam::Vec2, math::{fbm2, Fbm2Memo}};
///
/// let memo = Fbm2Memo::<3>::new();
/// for i in 0..100 {
///     let p = Vec2::new(i as f32 * 0.07, 2.5);
///     assert_eq!(memo.sample(p).to_bits(), fbm2(p, 3).to_bits());
/// }
/// ```
#[derive(Debug, Clone)]
pub struct Fbm2Memo<const OCTAVES: usize>(Cell<Cells2>);

impl<const OCTAVES: usize> Fbm2Memo<OCTAVES> {
    #[inline]
    pub fn new() -> Self {
        const ORIGIN: Cells2 = {
            let [a, b, c, d] = corners2([0; 2]);
            Cells2 {
                cell: [Vec4::ZERO; 2],
                corners: [
                    Vec4::splat(a),
                    Vec4::splat(b),
                    Vec4::splat(c),
                    Vec4::splat(d),
                ],
            }
        };
        Self(Cell::new(ORIGIN))
    }

    #[inline]
    pub fn sample(&self, p: Vec2) -> f32 {
        // Unused lanes rest at the origin and never leave their cell.
        let mut points = [Vec2::ZERO; 4];
        let mut q = p;
        for point in points.iter_mut().take(OCTAVES) {
            *point = q;
            q = next_octave2(q);
        }
        let x = Vec4::from_array(points.map(|p| p.x));
        let y = Vec4::from_array(points.map(|p| p.y));
        // The offset from a cell lies in [0, 1) only inside that cell. Each step of a ray
        // waits for the last one, and this test is faster than waiting for floor.
        let within = |f: Vec4| f.cmpge(Vec4::ZERO) & f.cmplt(Vec4::ONE);
        let mut last = self.0.get();
        let (mut fx, mut fy) = (x - last.cell[0], y - last.cell[1]);
        let inside = within(fx) & within(fy);
        if !inside.all() {
            // Written so that NaN fails too.
            let limit = Vec4::splat(WHOLE);
            if !(x.abs().cmplt(limit) & y.abs().cmplt(limit)).all() {
                return fbm2(p, OCTAVES as u32);
            }
            last.cell = [x.floor(), y.floor()];
            for i in (0..4).filter(|&i| !inside.test(i)) {
                let values = corners2(last.cell.map(|axis| axis[i] as i32));
                for (lanes, value) in last.corners.iter_mut().zip(values) {
                    lanes[i] = value;
                }
            }
            self.0.set(last);
            (fx, fy) = (x - last.cell[0], y - last.cell[1]);
        }

        let fade = |f: Vec4| f * f * (Vec4::splat(3.0) - 2.0 * f);
        let (ux, uy) = (fade(fx), fade(fy));
        let [a, b, c, d] = last.corners;
        let near = a + (b - a) * ux;
        let far = c + (d - c) * ux;
        let noise = (near + (far - near) * uy).to_array();
        let octave = |i: usize, p: &Vec2| match noise.get(i) {
            Some(&value) => value,
            None => value_noise2(*p),
        };
        fbm(p, OCTAVES, octave, next_octave2)
    }
}

impl<const OCTAVES: usize> Default for Fbm2Memo<OCTAVES> {
    fn default() -> Self {
        Self::new()
    }
}

/// The lattice cells last visited by four points in one octave. Each of the four edges
/// along x, in y-first order, holds the value at its start and the difference to its end.
#[derive(Clone, Copy)]
struct LaneCells3 {
    cell: [Vec4; 3],
    /// The middle of each cell, or NaN where f32 cannot represent it.
    center: [Vec4; 3],
    edges: [[Vec4; 2]; 4],
}

impl LaneCells3 {
    /// Hashes the corners of four cells.
    #[inline]
    fn at(cell: [Vec4; 3]) -> Self {
        let index = cell.map(|axis| UVec4::from_array(axis.to_array().map(|v| v as i32 as u32)));
        let [a, b, c, d, e, f, g, h] = corners3x4(index);
        const LIMIT: Vec4 = Vec4::splat(WHOLE);
        Self {
            cell,
            center: cell.map(|v| Vec4::select(v.abs().cmplt(LIMIT), v + 0.5, Vec4::NAN)),
            edges: [[a, b - a], [c, d - c], [e, f - e], [g, h - g]],
        }
    }

    /// Moves `cells[i]` to the points in `octaves[i]`. Returns false if a point is not finite
    /// in some octave. Out of line, because most samples stay in their cells.
    #[inline(never)]
    fn enter(cells: &mut [Self], octaves: &[[Vec4; 3]]) -> bool {
        // Each octave is farther from the origin than the one before.
        let finite = |axes: &[Vec4; 3]| axes.iter().all(|axis| axis.is_finite());
        if !octaves.last().is_some_and(finite) {
            return false;
        }
        for (cells, point) in cells.iter_mut().zip(octaves) {
            let cell = point.map(Vec4::floor);
            let same = |axis: usize| cell[axis].cmpeq(cells.cell[axis]);
            if !(same(0) & same(1) & same(2)).all() {
                *cells = Self::at(cell);
            }
        }
        true
    }

    /// The bits of [value_noise3] at four points in these cells.
    #[inline]
    fn noise(&self, &[x, y, z]: &[Vec4; 3]) -> Vec4 {
        let fade = |f: Vec4| f * f * (3.0 - 2.0 * f);
        let [ux, uy, uz] = [
            fade(x - self.cell[0]),
            fade(y - self.cell[1]),
            fade(z - self.cell[2]),
        ];
        let [a, b, c, d] = &self.edges;
        let along_x = |[start, difference]: &[Vec4; 2]| *start + *difference * ux;
        let mix = |a: Vec4, b: Vec4, u: Vec4| a + (b - a) * u;
        let near = mix(along_x(a), along_x(b), uy);
        let far = mix(along_x(c), along_x(d), uy);
        mix(near, far, uz)
    }
}

/// [fbm3] at four points together, such as four steps of a march. It returns the bits of
/// [fbm3] and hashes lattice cells only when a point leaves its cell.
pub(crate) struct Fbm3Batch<const OCTAVES: usize>([LaneCells3; OCTAVES]);

impl<const OCTAVES: usize> Fbm3Batch<OCTAVES> {
    pub(crate) const fn new() -> Self {
        // No point lies in a cell at NaN, so the first sample enters its cells.
        const NOWHERE: LaneCells3 = LaneCells3 {
            cell: [Vec4::NAN; 3],
            center: [Vec4::NAN; 3],
            edges: [[Vec4::NAN; 2]; 4],
        };
        Self([NOWHERE; OCTAVES])
    }

    /// Takes the X, Y and Z coordinates of the points.
    #[inline]
    pub(crate) fn sample(&mut self, points: [Vec4; 3]) -> Vec4 {
        let mut octaves = [points; OCTAVES];
        for i in 1..OCTAVES {
            octaves[i] = shift_octave3(octaves[i - 1]);
        }
        // On Apple targets, splat is a library call unless it is evaluated at compile time.
        const HALF: Vec4 = Vec4::splat(0.5);
        // A point closer to the middle than this is inside its cell. The test rejects NaN and,
        // needlessly but safely, points on the lower faces of a cell.
        let mut inside = HALF.cmpeq(HALF);
        for (cells, point) in self.0.iter().zip(&octaves) {
            for (&v, &center) in point.iter().zip(&cells.center) {
                inside &= (v - center).abs().cmplt(HALF);
            }
        }
        if !inside.all() && !LaneCells3::enter(&mut self.0, &octaves) {
            let [x, y, z] = points.map(|axis| axis.to_array());
            let sample = |i| fbm3(Vec3::new(x[i], y[i], z[i]), OCTAVES as u32);
            return Vec4::from_array(std::array::from_fn(sample));
        }
        let noise = |octave: usize, p: &[Vec4; 3]| self.0[octave].noise(p);
        fbm(points, OCTAVES, noise, shift_octave3)
    }
}

/// A lattice cell and the values at its corners, on the low and the high face along x.
/// Each face runs through y first and then through z.
type Faces = ([i32; 3], [Vec4; 2]);

const fn faces(cell: [i32; 3]) -> Faces {
    let [a, b, c, d, e, f, g, h] = corners3(cell);
    (cell, [Vec4::new(a, c, e, g), Vec4::new(b, d, f, h)])
}

/// Hashes the corners of a cell on entering it. Out of line, because most samples stay in
/// a cell of the memo and inlining this slowed them down.
#[cold]
#[inline(never)]
fn enter(slot: &Cell<Faces>, cell: [i32; 3]) -> [Vec4; 2] {
    let memo = faces(cell);
    slot.set(memo);
    memo.1
}

/// The 3D counterpart of [Fbm2Memo], with `SLOTS` lattice cells per octave. One is enough
/// for neighbouring samples on a sheet. More keep the cells along one ray for the next.
pub(crate) struct Fbm3Slots<const OCTAVES: usize, const SLOTS: usize>(
    [[Cell<Faces>; SLOTS]; OCTAVES],
);

impl<const OCTAVES: usize, const SLOTS: usize> Fbm3Slots<OCTAVES, SLOTS> {
    pub(crate) const fn new() -> Self {
        Self([const { [const { Cell::new(faces([0; 3])) }; SLOTS] }; OCTAVES])
    }

    #[inline]
    fn faces(&self, octave: usize, cell: [i32; 3]) -> [Vec4; 2] {
        // Consecutive cells along any axis use different slots.
        let [x, y, z] = cell.map(|axis| axis as u32);
        let place = x
            .wrapping_add(y.wrapping_mul(5))
            .wrapping_add(z.wrapping_mul(23));
        let slot = &self.0[octave][place as usize % SLOTS];
        let (last, values) = slot.get();
        if last == cell {
            return values;
        }
        enter(slot, cell)
    }

    #[inline]
    pub(crate) fn sample(&self, p: Vec3) -> f32 {
        let noise = |octave: usize, p: &Vec3| {
            if !p.is_finite() {
                return 0.0;
            }
            let (cell, u) = split_cell3(*p);
            let [low, high] = self.faces(octave, cell);
            let [a, b, c, d] = (low + (high - low) * u.x).to_array();
            lerp(lerp(a, b, u.y), lerp(c, d, u.y), u.z)
        };
        fbm(p, OCTAVES, noise, next_octave3)
    }
}

/// Structure-of-Arrays (SoA) 3D vector buffer for cache-friendly physics kernels.
#[derive(Debug, Clone, Default)]
pub struct Vec3SoA {
    pub x: Vec<f32>,
    pub y: Vec<f32>,
    pub z: Vec<f32>,
}

impl Vec3SoA {
    pub fn with_capacity(cap: usize) -> Self {
        Self {
            x: Vec::with_capacity(cap),
            y: Vec::with_capacity(cap),
            z: Vec::with_capacity(cap),
        }
    }

    pub fn push(&mut self, v: Vec3) {
        self.x.push(v.x);
        self.y.push(v.y);
        self.z.push(v.z);
    }

    #[inline]
    pub fn len(&self) -> usize {
        self.x.len()
    }

    #[inline]
    pub fn is_empty(&self) -> bool {
        self.x.is_empty()
    }

    /// Borrow disjoint component slices for a block of particles at a time.
    pub(crate) fn blocks_mut(&mut self) -> impl Iterator<Item = [&mut [f32]; 3]> {
        self.chunks_mut(0, 256)
    }

    /// Disjoint component slices of `len` items each, beginning at item `start`.
    pub(crate) fn chunks_mut(
        &mut self,
        start: usize,
        len: usize,
    ) -> impl Iterator<Item = [&mut [f32]; 3]> {
        self.x[start..]
            .chunks_mut(len)
            .zip(self.y[start..].chunks_mut(len))
            .zip(self.z[start..].chunks_mut(len))
            .map(|((x, y), z)| [x, y, z])
    }

    #[inline]
    pub fn get(&self, i: usize) -> Vec3 {
        Vec3::new(self.x[i], self.y[i], self.z[i])
    }

    #[inline]
    pub fn set(&mut self, i: usize, v: Vec3) {
        self.x[i] = v.x;
        self.y[i] = v.y;
        self.z[i] = v.z;
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn series_match_the_sine_and_cosine_of_the_math_library() {
        for i in -2000..=2000 {
            let x = f64::from(i) * 1e-3;
            let (sin, cos) = sin_cos(x);
            assert!((sin - x.sin()).abs() < 4e-16, "sin {x}");
            assert!((cos - x.cos()).abs() < 4e-16, "cos {x}");
        }
    }

    #[test]
    fn sine_lanes_have_the_bits_of_the_single_sine() {
        let check = |lanes: [f32; 4]| {
            let actual = sin4(Vec4::from_array(lanes)).to_array();
            let expected = lanes.map(portable::sin);
            assert_eq!(
                actual.map(f32::to_bits),
                expected.map(f32::to_bits),
                "{lanes:?}"
            );
        };
        for bits in (0..f32::INFINITY.to_bits()).step_by(9_973) {
            let x = f32::from_bits(bits);
            check([x, -x, 119.0 * x.fract(), f32::from_bits(bits + 1)]);
        }
        // The first magnitudes of each path and the last ones before them.
        let (tiny, large) = ((1.0_f32 / 4096.0).to_bits(), 120.0_f32.to_bits());
        let edges = [tiny - 1, tiny, large - 1, large].map(f32::from_bits);
        // Here the path for small numbers would round the other way.
        let hard = [128.8053, 226.32365, 235.6221];
        let special = [0.0, f32::MIN_POSITIVE, f32::MAX, f32::INFINITY, f32::NAN];
        for x in edges.into_iter().chain(hard).chain(special) {
            for lane in 0..4 {
                for x in [x, -x] {
                    let mut lanes = [0.3, -2.0, 4.0, -119.9];
                    lanes[lane] = x;
                    check(lanes);
                }
            }
        }
    }

    #[test]
    fn aabb_ray_intersection_works() {
        let b = Aabb::new(Vec3::splat(-1.0), Vec3::splat(1.0));
        let hit = b.intersect(&Ray::new(Vec3::new(0.0, 0.0, -5.0), Vec3::Z), 0.0, 100.0);
        assert!(hit.is_some());
        let (near, far) = hit.unwrap();
        assert!((near - 4.0).abs() < 1e-4);
        assert!((far - 6.0).abs() < 1e-4);

        let miss = b.intersect(&Ray::new(Vec3::new(5.0, 5.0, -5.0), Vec3::Z), 0.0, 100.0);
        assert!(miss.is_none());
    }

    #[test]
    fn parallel_rays_on_box_faces_and_nearly_parallel_rays() {
        let b = Aabb::new(-Vec3::ONE, Vec3::ONE);
        for x in [-1.0, 1.0] {
            let ray = Ray::new(Vec3::new(x, 0.0, -2.0), Vec3::Z);
            assert_eq!(b.intersect(&ray, 0.0, f32::INFINITY), Some((1.0, 3.0)));
        }
        let outside = Ray::new(Vec3::new(2.0, 0.0, -2.0), Vec3::Z);
        assert!(b.intersect(&outside, 0.0, f32::INFINITY).is_none());
        let long_box = Aabb::new(-Vec3::ONE, Vec3::new(1.0, 1.0, 3e9));
        let ray = Ray::new(Vec3::X * 2.0, Vec3::new(-1e-9, 0.0, 1.0));
        assert!(long_box.intersect(&ray, 0.0, 2e9).is_some());
    }

    #[test]
    fn extreme_noise_coordinates_and_equal_smoothstep_edges_are_finite() {
        for v in [f32::MAX, f32::INFINITY, f32::NAN, i32::MAX as f32] {
            assert!((0.0..=1.0).contains(&value_noise2(Vec2::splat(v))));
            assert!((0.0..=1.0).contains(&value_noise3(Vec3::splat(v))));
        }
        assert_eq!(smoothstep(1.0, 1.0, 1.0), 1.0);
        assert_eq!(smoothstep(1.0, 1.0, 0.5), 0.0);
        assert_eq!(smoothstep(1.0, 0.0, 0.25), 0.84375);
    }

    #[test]
    fn cells_match_the_standard_floor_at_every_magnitude() {
        // Sweep all finite exponents, then the neighbours of integers and of the limits.
        let sweep = (0..f32::INFINITY.to_bits())
            .step_by(9_973)
            .map(f32::from_bits);
        let seams = [
            0.0,
            1.0,
            2.0,
            255.0,
            8_388_607.0,
            8_388_608.0,
            2_147_483_648.0,
        ]
        .into_iter()
        .flat_map(|v: f32| {
            let bits = v.to_bits();
            [bits.saturating_sub(1), bits, bits + 1].map(f32::from_bits)
        });
        for v in sweep.chain(seams).chain([f32::MAX]) {
            for x in [v, -v] {
                let floor = x.floor();
                assert_eq!(split_cell(x), (floor as i32, x - floor), "{x:e}");
            }
        }
    }

    #[test]
    fn noise_bits_never_change() {
        // Noise uses only exactly rounded operations, so v0.1.0 fixed these bits
        // for every platform. A new value here changes every existing render.
        let mut hash = 0xcbf2_9ce4_8422_2325_u64;
        for i in 0..4096 {
            let s = i as f32 - 2048.0;
            for v in [
                fbm2(Vec2::new(s * 0.37, 91.0 - s * 1.13), 4),
                fbm3(Vec3::new(s * 0.29, s * -0.71, 17.5 + s * 0.053), 4),
            ] {
                for b in v.to_bits().to_le_bytes() {
                    hash = (hash ^ u64::from(b)).wrapping_mul(0x100_0000_01b3);
                }
            }
        }
        assert_eq!(hash, 0x9dde_133f_3d9c_dd4d);
    }

    #[test]
    fn minimum_and_maximum_have_one_answer_for_zeros_and_nan() {
        let numbers = [f32::NEG_INFINITY, -1.5, -0.0, 0.0, 2.0, f32::INFINITY];
        for a in numbers.into_iter().chain([f32::NAN]) {
            for b in numbers {
                // Comparing values ignores the sign of a zero, which the standard leaves open.
                assert_eq!((min(a, b), max(a, b)), (a.min(b), a.max(b)), "{a} {b}");
            }
        }
        for (a, b) in [(0.0_f32, -0.0_f32), (-0.0, 0.0)] {
            assert_eq!(min(a, b).to_bits(), b.to_bits());
            assert_eq!(max(a, b).to_bits(), b.to_bits());
        }
        assert!(min(1.0, f32::NAN).is_nan() && max(1.0, f32::NAN).is_nan());
    }

    #[test]
    fn cached_3d_cells_never_change_the_noise_bits() {
        let (single, many) = (Fbm3Slots::<2, 1>::new(), Fbm3Slots::<4, 64>::new());
        let check = |p: Vec3| {
            assert_eq!(single.sample(p).to_bits(), fbm3(p, 2).to_bits(), "{p}");
            assert_eq!(many.sample(p).to_bits(), fbm3(p, 4).to_bits(), "{p}");
        };
        // March along rays and compare each step with a second point nearby.
        for ray in 0..60 {
            let dir = Vec3::new(hash3(ray, 0, 0), hash3(ray, 1, 0), hash3(ray, 2, 0)) - 0.5;
            for step in 0..60 {
                let p = dir * (step as f32 * 0.4 - 3.0);
                check(p);
                check(p + Vec3::new(0.08, 0.02, -0.03));
            }
        }
        // These cells share a slot: 64 apart along X, or 5 along X against 1 along Y.
        for i in 0..200 {
            let x = i as f32 * 0.31;
            check(Vec3::new(x, 0.2, 0.7));
            check(Vec3::new(x + 64.0, 0.2, 0.7));
            check(Vec3::new(x - 5.0, 1.2, 0.7));
            check(Vec3::new(x - 23.0, 0.2, -0.3));
        }
        for v in [
            f32::MAX,
            -f32::MAX,
            3e9,
            -3e9,
            WHOLE,
            f32::NAN,
            f32::INFINITY,
            -0.0,
        ] {
            check(Vec3::splat(v));
            check(Vec3::new(0.3, v, -1.4));
        }
    }

    #[test]
    fn memo_matches_plain_noise_bits_for_any_query_order() {
        let batches = std::cell::RefCell::new((
            Fbm2Batch::<0>::default(),
            Fbm2Batch::<4>::default(),
            Fbm2Batch::<7>::default(),
        ));
        let memo = Fbm2Memo::<4>::new();
        let (none, single, long) = (
            Fbm2Memo::<0>::new(),
            Fbm2Memo::<1>::new(),
            Fbm2Memo::<7>::new(),
        );
        let pair = || (Fbm3Batch::<4>::new(), Fbm3Batch::<2>::new());
        let mut pairs = [pair(), pair(), pair(), pair()];
        let check = |p: Vec2| {
            assert_eq!(memo.sample(p).to_bits(), fbm2(p, 4).to_bits(), "{p}");
            assert_eq!(none.sample(p).to_bits(), fbm2(p, 0).to_bits(), "{p}");
            assert_eq!(single.sample(p).to_bits(), fbm2(p, 1).to_bits(), "{p}");
            assert_eq!(long.sample(p).to_bits(), fbm2(p, 7).to_bits(), "{p}");
            // Lanes in one cell, in neighboring cells and apart.
            for lanes in [
                [p; 4],
                [p, p, p + Vec2::X, p],
                [p + Vec2::Y, p, p, p],
                [p, Vec2::new(p.y, p.x), p * 0.999, -p],
            ] {
                let points = [0, 1].map(|axis| Vec4::from_array(lanes.map(|p| p[axis])));
                let (none, some, long) = &mut *batches.borrow_mut();
                let noise = [
                    (0, none.sample(points)),
                    (4, some.sample(points)),
                    (7, long.sample(points)),
                ];
                for (octaves, noise) in noise {
                    let expected = lanes.map(|p| fbm2(p, octaves).to_bits());
                    assert_eq!(noise.to_array().map(f32::to_bits), expected, "{lanes:?}");
                }
            }
        };
        let mut check3 = |p: Vec3| {
            // Lanes in one cell, in neighboring cells and apart.
            let lanes = [
                [p; 4],
                [p, p, p + Vec3::X, p],
                [p + Vec3::Y, p, p, p + Vec3::Z],
                [p, Vec3::new(p.y, p.z, p.x), p * 0.999, -p],
            ];
            for (lanes, (body, detail)) in lanes.into_iter().zip(&mut pairs) {
                let points = [0, 1, 2].map(|axis| Vec4::from_array(lanes.map(|p| p[axis])));
                for (octaves, noise) in [(4, body.sample(points)), (2, detail.sample(points))] {
                    let expected = lanes.map(|p| fbm3(p, octaves).to_bits());
                    assert_eq!(noise.to_array().map(f32::to_bits), expected, "{lanes:?}");
                }
            }
        };
        // Start in the preset origin cell, then step coherently across many cells.
        for i in 0..3000 {
            check(Vec2::new(0.013, -0.007) * i as f32);
            check3(Vec3::new(0.013, -0.007, 0.004) * i as f32);
        }
        // Unrelated points, revisits, saturated cells and invalid input.
        for i in 0..3000 {
            check((Vec2::new(hash2(i, 0), hash2(i, 1)) - Vec2::splat(0.5)) * 400.0);
            check(Vec2::ZERO);
            check3((Vec3::from_array([0, 1, 2].map(|k| hash2(i, k))) - Vec3::splat(0.5)) * 400.0);
            check3(Vec3::ZERO);
        }
        for v in [
            f32::MAX,
            -f32::MAX,
            3e9,
            -3e9,
            f32::NAN,
            f32::INFINITY,
            -0.0,
        ] {
            check(Vec2::splat(v));
            check(Vec2::new(0.3, v));
            check3(Vec3::splat(v));
            check3(Vec3::new(0.3, -1.7, v));
        }
        // Cross lattice lines by one ulp in both directions. Just below zero the
        // offset rounds up to one.
        let lines = [1.0, 2.0, 1024.0, WHOLE - 1.0, WHOLE]
            .into_iter()
            .flat_map(|line: f32| {
                [-1, 0, 1].map(|ulp| f32::from_bits(line.to_bits().wrapping_add_signed(ulp)))
            });
        for v in lines.chain([0.0, f32::from_bits(1), 1e-9]) {
            for v in [v, -v, v] {
                check(Vec2::new(v, 0.4));
                check(Vec2::new(-0.6, v));
                check(Vec2::splat(v));
                check3(Vec3::new(v, 0.4, -0.6));
                check3(Vec3::new(-0.6, v, 0.4));
                check3(Vec3::new(0.4, -0.6, v));
                check3(Vec3::splat(v));
            }
        }
        // Steps of half a cell, to where f32 cannot represent the middle of a cell of the
        // second octave.
        for i in 0..300 {
            let mut p = Vec3::new(0.4, -0.6, 0.2);
            p[i / 100] = 4_132_300.0 + 0.5 * (i % 100) as f32;
            check3(p);
        }
    }

    #[test]
    fn table_has_the_bits_of_plain_noise_in_its_box() {
        fn check<const OCTAVES: usize, const CELLS: usize>(min: Vec2, max: Vec2) {
            let table = Fbm2Table::<OCTAVES, CELLS>::new(min, max);
            let mut points = vec![min, max, Vec2::new(min.x, max.y), Vec2::new(max.x, min.y)];
            // The samples for a normal lie a little outside.
            points.extend([min - 0.01, max + 0.01]);
            for i in 0..4000_u32 {
                let along =
                    |axis| f32::from_bits(0x3f80_0000 | (hash_u32(2 * i + axis) >> 9)) - 1.0;
                let p = min + (max - min) * Vec2::new(along(0), along(1));
                // On a line of the lattice and next to it.
                let line = p.round().clamp(min, max);
                let next = line * Vec2::new(1.0 - f32::EPSILON, 1.0 + f32::EPSILON);
                points.extend([
                    p,
                    Vec2::new(line.x, p.y),
                    Vec2::new(p.x, line.y),
                    line,
                    next,
                ]);
            }
            // Lanes in neighboring places and far apart.
            for stride in [1, 5, 1777] {
                for i in 0..points.len() {
                    let lanes = [0, 1, 2, 3].map(|lane| points[(i + lane * stride) % points.len()]);
                    let xy = [lanes.map(|p| p.x), lanes.map(|p| p.y)].map(Vec4::from_array);
                    let actual = table.sample(xy).to_array().map(f32::to_bits);
                    let expected = lanes.map(|p| fbm2(p, OCTAVES as u32).to_bits());
                    assert_eq!(actual, expected, "{lanes:?}");
                }
            }
        }
        check::<1, 128>(Vec2::new(-3.0, 5.0), Vec2::new(4.0, 9.5));
        check::<3, 65536>(Vec2::new(-25.2, -1.12), Vec2::new(24.08, 28.0));
        check::<4, 8192>(Vec2::new(0.15, -1.88), Vec2::new(8.07, 2.8));
        check::<4, 16384>(Vec2::new(-900.0, 700.0), Vec2::new(-890.0, 707.0));
    }

    #[test]
    fn noise_is_deterministic_and_bounded() {
        let a = fbm3(Vec3::new(1.2, -3.4, 5.6), 4);
        let b = fbm3(Vec3::new(1.2, -3.4, 5.6), 4);
        assert_eq!(a, b);
        assert!((0.0..=1.0).contains(&a));
    }

    #[test]
    fn soa_storage_round_trips() {
        let mut soa = Vec3SoA::with_capacity(4);
        soa.push(Vec3::new(1.0, 2.0, 3.0));
        soa.push(Vec3::new(-4.0, 5.0, 6.0));
        assert_eq!(soa.len(), 2);
        assert_eq!(soa.get(1), Vec3::new(-4.0, 5.0, 6.0));
    }
}
