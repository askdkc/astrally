//! Height fields over the xz plane, such as water or terrain, with a ray intersection.
//!
//! A height is not a distance, so [sphere_trace](crate::sdf::sphere_trace) needs a bound of
//! the steepest slope. [HeightMap::intersect] needs none. It walks the cells under a ray,
//! skips blocks of cells whose largest height lies below the ray and solves the quadratic of
//! a bilinear cell for the crossing. The blocks have 16×16 and 4×4 cells, and on larger maps
//! also 32×32, 64×64 and so on up to half of the shorter side. A ray passes over a large
//! block only where that leaves it in the same state as a walk over the blocks of 16×16
//! would, so the larger blocks change no bit of a hit.

use glam::{Vec2, Vec3};

use crate::backend::{ComputeBackend, CpuRayonBackend};
use crate::math::Ray;
use crate::sdf::Hit;

/// Largest number of samples of a map.
const MAX_SAMPLES: usize = 1 << 26;

/// Cells along an edge of the two levels of bounds that the walk goes by, coarse first.
const BLOCKS: [usize; 2] = [16, 4];

/// Largest number of levels of bounds above [BLOCKS]. A map of [MAX_SAMPLES] has 8 at most.
const MAX_COARSE: usize = 8;

/// Heights over the xz plane on a square grid, bilinear in between.
///
/// Sample `(i, j)` lies at `origin + cell * (i, j)`, with x from `i` and z from `j`, so the
/// map covers `cell * (nx - 1)` by `cell * (nz - 1)`. There is no surface outside of that
/// rectangle: rays pass, and neither its sides nor the underside are walls.
///
/// The map does not filter its input. Detail finer than two cells aliases, and a surface
/// that overhangs, such as a curling wave, is not a height field.
///
/// ```
/// use symplect3d::glam::{Vec2, Vec3};
/// use symplect3d::heightmap::HeightMap;
/// use symplect3d::math::Ray;
///
/// let slope = HeightMap::from_fn(Vec2::ZERO, 0.5, 21, 21, |p| 0.1 * p.x)?;
/// let down = Ray::new(Vec3::new(4.0, 3.0, 5.0), Vec3::NEG_Y);
/// let hit = slope.intersect(&down, 0.0, 100.0, 7).unwrap();
/// assert!((hit.t - 2.6).abs() < 1e-5);
/// assert_eq!(hit.surface_id, 7);
/// # Ok::<(), &'static str>(())
/// ```
#[derive(Debug, Clone)]
pub struct HeightMap {
    origin: Vec2,
    cell: f32,
    nx: usize,
    nz: usize,
    /// Rows of `nx` samples.
    heights: Vec<f32>,
    /// Largest height in every block of [BLOCKS] cells, in rows.
    bounds: [Vec<f32>; 2],
    /// The same for blocks of 32, 64 and more cells along an edge.
    coarse: Vec<Vec<f32>>,
    low: f32,
    high: f32,
}

impl HeightMap {
    /// Samples `height`, in m, at the `nx` by `nz` points of the grid on all CPU cores.
    /// See [Self::from_fn_with].
    pub fn from_fn(
        origin: Vec2,
        cell: f32,
        nx: usize,
        nz: usize,
        height: impl Fn(Vec2) -> f32 + Sync,
    ) -> Result<Self, &'static str> {
        Self::from_fn_with(&CpuRayonBackend, origin, cell, nx, nz, height)
    }

    /// Like [Self::from_fn] on a chosen backend. The result does not depend on it.
    ///
    /// Needs at least 2 samples along each axis and at most 2^26 in total (256 MiB of
    /// heights), a cell from 1e-4 to 1e4 m, and an origin and heights within 1e6 m.
    pub fn from_fn_with<B: ComputeBackend + ?Sized>(
        backend: &B,
        origin: Vec2,
        cell: f32,
        nx: usize,
        nz: usize,
        height: impl Fn(Vec2) -> f32 + Sync,
    ) -> Result<Self, &'static str> {
        if nx < 2 || nz < 2 || nx.checked_mul(nz).is_none_or(|n| n > MAX_SAMPLES) {
            return Err("height map needs 2 samples per axis and at most 2^26 in total");
        }
        if !(1e-4..=1e4).contains(&cell) {
            return Err("height map cells must measure between 1e-4 and 1e4 m");
        }
        if !(origin.x.abs() <= 1e6 && origin.y.abs() <= 1e6) {
            return Err("height map origin must lie within 1e6 m");
        }
        let mut heights = vec![0.0; nx * nz];
        let mut rows: Vec<_> = heights.chunks_exact_mut(nx).collect();
        backend.try_for_each_mut(&mut rows, |j, row| {
            for (i, h) in row.iter_mut().enumerate() {
                *h = height(origin + Vec2::new(i as f32, j as f32) * cell);
                if !h.is_finite() || h.abs() > 1e6 {
                    return Err("height map heights must be finite and within 1e6 m");
                }
            }
            Ok(())
        })?;
        let (mut low, mut high) = (heights[0], heights[0]);
        for &h in &heights {
            low = if h < low { h } else { low };
            high = if h > high { h } else { high };
        }
        let bounds = BLOCKS.map(|size| block_maxima(&heights, nx, nz, size));
        let coarse = coarse_maxima(&bounds[0], nx - 1, nz - 1);
        Ok(Self {
            origin,
            cell,
            nx,
            nz,
            heights,
            bounds,
            coarse,
            low,
            high,
        })
    }

    /// Height in m. Outside of the map this repeats the nearest edge, so that differences
    /// near an edge stay usable, although [Self::intersect] finds no surface there. NaN for
    /// a coordinate that is not finite.
    #[inline]
    pub fn height(&self, xz: Vec2) -> f32 {
        if !xz.is_finite() {
            return f32::NAN;
        }
        let (i, j, fx, fz) = self.locate(xz);
        let [a, b, c, d] = self.corners(i, j);
        let near = a + (b - a) * fx;
        let far = c + (d - c) * fx;
        near + (far - near) * fz
    }

    /// Unit normal that points up, continuous over the whole map.
    ///
    /// It interpolates central differences of the samples (one-sided at the edges), so that
    /// shading shows no facets. Inside a cell it differs from the normal of the bilinear
    /// patch itself. Outside of the map it repeats the nearest edge, and it is `+Y` for a
    /// coordinate that is not finite.
    pub fn normal(&self, xz: Vec2) -> Vec3 {
        if !xz.is_finite() {
            return Vec3::Y;
        }
        let (i, j, fx, fz) = self.locate(xz);
        let slope = |i: usize, j: usize| {
            let (west, east) = (i.saturating_sub(1), (i + 1).min(self.nx - 1));
            let (south, north) = (j.saturating_sub(1), (j + 1).min(self.nz - 1));
            let at = |i: usize, j: usize| self.heights[j * self.nx + i];
            Vec2::new(
                (at(east, j) - at(west, j)) / ((east - west) as f32 * self.cell),
                (at(i, north) - at(i, south)) / ((north - south) as f32 * self.cell),
            )
        };
        let near = slope(i, j).lerp(slope(i + 1, j), fx);
        let far = slope(i, j + 1).lerp(slope(i + 1, j + 1), fx);
        let s = near.lerp(far, fz);
        Vec3::new(-s.x, 1.0, -s.y).normalize()
    }

    /// First point from `t_min` to `t_max` where the ray passes from above the surface to
    /// on or below it.
    ///
    /// The hit has `position == ray.at(t)` on the bilinear surface, within the rounding of
    /// `f32` coordinates, the [Self::normal] there and the given `surface_id`. A ray that
    /// starts or enters the map below the surface finds nothing until it has come out on
    /// top, so rays from below and rays that leave the surface upwards pass. `None` also for
    /// a ray that is not finite or has no direction, and for `t_min` below zero or not
    /// finite or `t_max` below `t_min`. `t_max` may be infinite.
    pub fn intersect(&self, ray: &Ray, t_min: f32, t_max: f32, surface_id: u16) -> Option<Hit> {
        let t = self.crossing(ray, t_min, t_max, || {})? as f32;
        let t = t.clamp(t_min, t_max);
        // A ray that is slow enough gets past the range of f32.
        let position = ray.at(t);
        if !position.is_finite() {
            return None;
        }
        Some(Hit {
            t,
            position,
            normal: self.normal(Vec2::new(position.x, position.z)),
            surface_id,
        })
    }

    /// Distance of the crossing. Calls `query` for every bound and every cell it reads.
    #[inline]
    fn crossing(&self, ray: &Ray, t_min: f32, t_max: f32, mut query: impl FnMut()) -> Option<f64> {
        if !ray.is_finite()
            || ray.dir == Vec3::ZERO
            || !(t_min.is_finite() && t_min >= 0.0 && t_max >= t_min)
        {
            return None;
        }
        // Grid units horizontally and m vertically. f64 keeps the root on the surface at
        // large distances, and its basic operations round the same on every platform.
        let cell = f64::from(self.cell);
        let mut u0 = (f64::from(ray.origin.x) - f64::from(self.origin.x)) / cell;
        let mut v0 = (f64::from(ray.origin.z) - f64::from(self.origin.y)) / cell;
        let du = f64::from(ray.dir.x) / cell;
        let dv = f64::from(ray.dir.z) / cell;
        let (y0, dy) = (f64::from(ray.origin.y), f64::from(ray.dir.y));

        let (mut start, mut end) = (f64::from(t_min), f64::from(t_max));
        for (p, d, samples, from, x) in [
            (&mut u0, du, self.nx, self.origin.x, ray.origin.x),
            (&mut v0, dv, self.nz, self.origin.y, ray.origin.z),
        ] {
            let last = (samples - 1) as f64;
            if d == 0.0 {
                // The last sample lies where f32 puts it, which can be past `last` cells in
                // f64. A ray straight up or down there is still on the map.
                if *p > last && x <= from + (samples - 1) as f32 * self.cell {
                    *p = last;
                }
                if !(0.0..=last).contains(p) {
                    return None;
                }
                continue;
            }
            let (a, b) = (-*p / d, (last - *p) / d);
            let (near, far) = if a < b { (a, b) } else { (b, a) };
            start = if near > start { near } else { start };
            end = if far < end { far } else { end };
        }
        // Past the lowest or highest sample there is nothing left to cross.
        if dy != 0.0 {
            let limit = if dy < 0.0 { self.low } else { self.high };
            let past = (f64::from(limit) + dy.signum() - y0) / dy;
            end = if past < end { past } else { end };
        } else if y0 > f64::from(self.high) || y0 < f64::from(self.low) {
            return None;
        }
        if !(start <= end && end.is_finite()) {
            return None;
        }

        let mut t = start;
        let mut above = false;
        let high = f64::from(self.high);
        if dy < 0.0 && y0 + dy * t > high {
            t = (high - y0) / dy;
            if t > end {
                return None;
            }
            above = true;
        }
        let index = |p: f64, last: usize| (p.max(0.0) as usize).min(last - 1);
        let mut i = index(u0 + du * t, self.nx - 1);
        let mut j = index(v0 + dv * t, self.nz - 1);
        // The cell at `t` on the axis that stays inside the block. Never step backwards.
        let along = |p: f64, d: f64, now: usize, first: usize, size: usize, cells: usize| {
            let at = p.max(0.0) as usize;
            if d > 0.0 {
                at.clamp(now, (first + size).min(cells) - 1)
            } else if d < 0.0 {
                at.clamp(first, now)
            } else {
                now
            }
        };
        let walk = Walk {
            u0,
            v0,
            du,
            dv,
            y0,
            dy,
            end,
        };
        // The block of each level that the ray was last found below, and where.
        let mut below = [(usize::MAX, 0.0); 2];
        // The coarse block of each level that the ray did not pass over.
        let mut failed = [usize::MAX; MAX_COARSE];
        loop {
            let mut size = 1;
            let mut skip = false;
            for (level, &block) in BLOCKS.iter().enumerate() {
                let (bi, bj) = (i / block, j / block);
                let width = (self.nx - 1).div_ceil(block);
                let id = bj * width + bi;
                // A ray that does not rise stays below a bound that it has reached.
                if below[level].0 == id && t >= below[level].1 {
                    continue;
                }
                let bound = f64::from(self.bounds[level][id]);
                query();
                let y = y0 + dy * t;
                if y <= bound {
                    if dy <= 0.0 {
                        below[level] = (id, t);
                    }
                    continue;
                }
                let exit = leave(u0, du, bi * block, block, self.nx - 1)
                    .min(leave(v0, dv, bj * block, block, self.nz - 1))
                    .min(end);
                if y0 + dy * exit > bound {
                    (size, skip) = (block, true);
                    above = true;
                    break;
                }
                // The ray sinks to the bound inside the block. Look closer from there.
                let sunk = (bound - y0) / dy;
                if sunk > t {
                    t = sunk;
                    above = true;
                    i = along(u0 + du * t, du, i, bi * block, block, self.nx - 1);
                    j = along(v0 + dv * t, dv, j, bj * block, block, self.nz - 1);
                }
            }
            if size == BLOCKS[0] {
                if let Some(landing) = self.leap(&walk, t, (i, j), &mut failed, &mut query) {
                    (t, i, j) = landing?;
                    continue;
                }
            }
            let (first_i, first_j) = (i / size * size, j / size * size);
            let exit_i = leave(u0, du, first_i, size, self.nx - 1);
            let exit_j = leave(v0, dv, first_j, size, self.nz - 1);
            let exit = exit_i.min(exit_j).min(end).max(t);

            if !skip {
                query();
                let [h00, h10, h01, h11] = self.corners(i, j).map(f64::from);
                let (b, c, d) = (h10 - h00, h01 - h00, h11 - h10 - h01 + h00);
                let (fu, fv) = (u0 + du * t - i as f64, v0 + dv * t - j as f64);
                // Height of the ray over the patch at `t + s` is (qa s + qb) s + qc.
                let qa = -d * du * dv;
                let qb = dy - (b * du + c * dv + d * (fu * dv + fv * du));
                let qc = y0 + dy * t - (h00 + b * fu + c * fv + d * fu * fv);
                if let Some(s) = first_descent(qa, qb, qc, exit - t, &mut above) {
                    return Some(t + s);
                }
            }

            if exit >= end {
                return None;
            }
            t = exit;
            if exit_i <= exit_j {
                if du > 0.0 {
                    i = first_i + size;
                    if i >= self.nx - 1 {
                        return None;
                    }
                } else {
                    i = first_i.checked_sub(1)?;
                }
                j = along(v0 + dv * t, dv, j, first_j, size, self.nz - 1);
            } else {
                if dv > 0.0 {
                    j = first_j + size;
                    if j >= self.nz - 1 {
                        return None;
                    }
                } else {
                    j = first_j.checked_sub(1)?;
                }
                i = along(u0 + du * t, du, i, first_i, size, self.nx - 1);
            }
        }
    }

    /// Passes over the largest coarse block above which the ray stays. Returns `None` where
    /// the walk has to go on by itself, `Some(None)` where the ray leaves the map or its
    /// range, and `Some` of the distance and cell past the block otherwise.
    ///
    /// The ray must be above the block of [BLOCKS] cells around the cell `(i, j)` from `t` to
    /// its far side. The walk would then skip one such block after the other, and this
    /// returns only where it can tell the state that it would reach.
    #[inline]
    fn leap(
        &self,
        walk: &Walk,
        t: f64,
        (i, j): (usize, usize),
        failed: &mut [usize; MAX_COARSE],
        query: &mut impl FnMut(),
    ) -> Option<Option<(f64, usize, usize)>> {
        let &Walk {
            u0,
            v0,
            du,
            dv,
            y0,
            dy,
            end,
        } = walk;
        let fine = BLOCKS[0];
        let (columns, rows) = (self.nx - 1, self.nz - 1);
        // Where the ray leaves the block of `size` cells around the cell, along each axis.
        let sides = |size: usize| {
            (
                leave(u0, du, i / size * size, size, columns),
                leave(v0, dv, j / size * size, size, rows),
            )
        };
        let mut found = None;
        for (level, bounds) in self.coarse.iter().enumerate() {
            let size = fine << (level + 1);
            let id = j / size * columns.div_ceil(size) + i / size;
            if failed[level] == id {
                break;
            }
            query();
            let bound = f64::from(bounds[id]);
            let (exit_i, exit_j) = sides(size);
            let exit = exit_i.min(exit_j).min(end);
            // The height of the ray is monotone, so it is above the bound all the way.
            if !(y0 + dy * t > bound && y0 + dy * exit > bound) {
                failed[level] = id;
                break;
            }
            found = Some((size, exit_i, exit_j, exit));
        }
        let (size, exit_i, exit_j, exit) = found?;
        // Rounding can put a side of the current block behind `t`. The walk then differs.
        let (near_i, near_j) = sides(fine);
        if !(near_i > t && near_j > t) {
            return None;
        }
        if exit >= end {
            return Some(None);
        }
        if exit_i == exit_j {
            return None;
        }
        // The first cell past the block, along the axis that leaves it.
        let past = |now: usize, d: f64, cells: usize| {
            let first = now / size * size;
            if d > 0.0 {
                Some(first + size).filter(|&next| next < cells)
            } else {
                first.checked_sub(1)
            }
        };
        // The cell along the other axis, if it is clear of the sides of its blocks.
        let beside = |p: f64, d: f64, now: usize, cells: usize| {
            if d == 0.0 {
                return Some(now);
            }
            let at = (p + d * exit).max(0.0) as usize;
            let first = at / fine * fine;
            let next = (first + fine).min(cells);
            let (near, far, onward) = if d > 0.0 {
                (first, next, at >= now && at < cells)
            } else {
                (next, first, at <= now)
            };
            let entered = at / fine == now / fine || (near as f64 - p) / d < exit;
            (onward && at / size == now / size && entered && (far as f64 - p) / d > exit)
                .then_some(at)
        };
        if exit_i < exit_j {
            let j = beside(v0, dv, j, rows)?;
            Some(past(i, du, columns).map(|i| (exit, i, j)))
        } else {
            let i = beside(u0, du, i, columns)?;
            Some(past(j, dv, rows).map(|j| (exit, i, j)))
        }
    }

    /// Cell of a finite point, clamped to the map, and the position inside it.
    #[inline]
    fn locate(&self, xz: Vec2) -> (usize, usize, f32, f32) {
        let axis = |x: f32, origin: f32, samples: usize| {
            let u = ((x - origin) / self.cell).clamp(0.0, (samples - 1) as f32);
            let i = (u as usize).min(samples - 2);
            (i, u - i as f32)
        };
        let (i, fx) = axis(xz.x, self.origin.x, self.nx);
        let (j, fz) = axis(xz.y, self.origin.y, self.nz);
        (i, j, fx, fz)
    }

    /// Heights at (i, j), (i + 1, j), (i, j + 1) and (i + 1, j + 1).
    #[inline]
    fn corners(&self, i: usize, j: usize) -> [f32; 4] {
        let near = j * self.nx + i;
        let far = near + self.nx;
        [
            self.heights[near],
            self.heights[near + 1],
            self.heights[far],
            self.heights[far + 1],
        ]
    }
}

/// A ray in grid units horizontally and m vertically, up to the distance `end`.
struct Walk {
    u0: f64,
    v0: f64,
    du: f64,
    dv: f64,
    y0: f64,
    dy: f64,
    end: f64,
}

/// Where the ray leaves the cells `first..first + size` along one axis.
#[inline]
fn leave(p: f64, d: f64, first: usize, size: usize, cells: usize) -> f64 {
    if d > 0.0 {
        ((first + size).min(cells) as f64 - p) / d
    } else if d < 0.0 {
        (first as f64 - p) / d
    } else {
        f64::INFINITY
    }
}

/// First `s` in `0..=length` where `(a s + b) s + c` falls from positive to zero or below.
/// `above` tells whether the ray was above just before, which closes the seams that
/// rounding leaves between cells, and returns whether it is above at the end.
#[inline]
fn first_descent(a: f64, b: f64, c: f64, length: f64, above: &mut bool) -> Option<f64> {
    if *above && c <= 0.0 {
        return Some(0.0);
    }
    *above = c > 0.0;
    // The parabola is monotone on either side of its vertex.
    let vertex = -0.5 * b / a;
    let middle = if vertex > 0.0 && vertex < length {
        vertex
    } else {
        length
    };
    let mut from = 0.0;
    for to in [middle, length] {
        let value = (a * to + b) * to + c;
        if *above && value <= 0.0 {
            // The stable form of the two roots. Only one of them lies in this piece.
            let root = (b * b - 4.0 * a * c).max(0.0).sqrt();
            let q = -0.5 * (b + if b < 0.0 { -root } else { root });
            let (r, s) = (q / a, c / q);
            let inside = |x: f64| x >= from && x <= to;
            let found = if inside(s) {
                s
            } else if inside(r) {
                r
            } else {
                // A root that rounding pushed just past an end of the piece.
                to
            };
            return Some(found);
        }
        *above = value > 0.0;
        from = to;
    }
    None
}

/// Largest sample of every block of `size` by `size` cells, including its far edges.
fn block_maxima(heights: &[f32], nx: usize, nz: usize, size: usize) -> Vec<f32> {
    let (columns, rows) = ((nx - 1).div_ceil(size), (nz - 1).div_ceil(size));
    let mut maxima = Vec::with_capacity(columns * rows);
    for bj in 0..rows {
        for bi in 0..columns {
            let mut top = f32::MIN;
            for j in bj * size..=((bj + 1) * size).min(nz - 1) {
                for &h in &heights[j * nx + bi * size..=j * nx + ((bi + 1) * size).min(nx - 1)] {
                    top = if h > top { h } else { top };
                }
            }
            maxima.push(top);
        }
    }
    maxima
}

/// Largest values of blocks of 32, 64 and more cells along an edge, up to half of the shorter
/// side, from those of blocks of 16 cells over `columns` by `rows` cells.
fn coarse_maxima(fine: &[f32], columns: usize, rows: usize) -> Vec<Vec<f32>> {
    let mut levels: Vec<Vec<f32>> = Vec::new();
    let mut size = 2 * BLOCKS[0];
    while size <= columns.min(rows) / 2 && levels.len() < MAX_COARSE {
        let finer = levels.last().map_or(fine, Vec::as_slice);
        let (width, height) = (columns.div_ceil(size / 2), rows.div_ceil(size / 2));
        let mut maxima = Vec::with_capacity(width.div_ceil(2) * height.div_ceil(2));
        for j in (0..height).step_by(2) {
            for i in (0..width).step_by(2) {
                let mut top = f32::MIN;
                for y in j..(j + 2).min(height) {
                    for &h in &finer[y * width + i..y * width + (i + 2).min(width)] {
                        top = if h > top { h } else { top };
                    }
                }
                maxima.push(top);
            }
        }
        levels.push(maxima);
        size *= 2;
    }
    levels
}

/// The two surfaces of the issue, compared with a reference that shares no code with the map.
#[cfg(test)]
mod tests {
    use super::*;
    use crate::camera::Camera;
    use crate::field::WaveField;
    use crate::math::fbm2;
    use crate::sdf::{sphere_trace, SdfSample};
    use rayon::prelude::*;
    use std::cell::Cell;

    const FAR: f32 = 280.0;

    fn sea() -> impl Fn(Vec2) -> f32 + Sync {
        let waves = WaveField {
            amplitude: 0.8,
            wavelength: 12.0,
            speed: 3.0,
            direction: Vec2::new(0.3, -1.0),
        }
        .at_time(3.0);
        move |p| waves.height(p)
    }

    #[test]
    fn a_ray_over_low_ground_reads_one_bound_per_coarse_block() {
        // One peak off the path keeps the ray below the highest sample of the map.
        let peak = |p: Vec2| if p == Vec2::new(8.0, 32.0) { 1.0 } else { 0.0 };
        let map = HeightMap::from_fn(Vec2::ZERO, 1.0, 257, 33, peak).unwrap();
        let ray = Ray {
            origin: Vec3::new(0.0, 0.5, 4.5),
            dir: Vec3::X,
        };
        let mut queries = 0;
        let hit = map.crossing(&ray, 0.0, f32::INFINITY, || queries += 1);
        assert_eq!(hit, None);
        assert_eq!(queries, 256 / BLOCKS[0]);
    }

    fn rock(p: Vec2) -> f32 {
        let ridge = 1.0 - (2.0 * fbm2(p * 0.028, 7) - 1.0).abs();
        26.0 * ridge * ridge - 13.0
    }

    /// Its own samples and bilinear interpolation.
    struct Reference {
        n: usize,
        cell: f32,
        data: Vec<f32>,
        top: f32,
    }

    impl Reference {
        fn new(n: usize, cell: f32, f: impl Fn(Vec2) -> f32 + Sync) -> Self {
            let data: Vec<f32> = (0..n * n)
                .into_par_iter()
                .map(|i| f(Vec2::new((i % n) as f32, (i / n) as f32) * cell))
                .collect();
            let top = data.iter().copied().fold(f32::MIN, f32::max);
            Self { n, cell, data, top }
        }

        fn height(&self, p: Vec3) -> f32 {
            let hi = (self.n - 1) as f32;
            let x = (p.x / self.cell).clamp(0.0, hi);
            let z = (p.z / self.cell).clamp(0.0, hi);
            let ix = (x as usize).min(self.n - 2);
            let iz = (z as usize).min(self.n - 2);
            let (fx, fz) = (x - ix as f32, z - iz as f32);
            let at = |i: usize, j: usize| self.data[j * self.n + i];
            (at(ix, iz) * (1.0 - fx) + at(ix + 1, iz) * fx) * (1.0 - fz)
                + (at(ix, iz + 1) * (1.0 - fx) + at(ix + 1, iz + 1) * fx) * fz
        }

        fn max_slope(&self) -> f32 {
            let (n, mut steepest) = (self.n, 0.0f32);
            for j in 0..n - 1 {
                for i in 0..n - 1 {
                    let k = j * n + i;
                    let dx = self.data[k + 1] - self.data[k];
                    let dz = self.data[k + n] - self.data[k];
                    steepest = steepest.max(Vec2::new(dx, dz).length() / self.cell);
                }
            }
            steepest
        }

        /// Steps of 1 cm and a bisection, inside the map only.
        fn march(&self, ray: &Ray) -> Option<f32> {
            const STEP: f32 = 0.01;
            let side = (self.n - 1) as f32 * self.cell;
            let mut first = 0;
            if ray.origin.y > self.top {
                if ray.dir.y >= 0.0 {
                    return None;
                }
                first = ((ray.origin.y - self.top) / -ray.dir.y / STEP) as u32;
            }
            let mut above = false;
            for k in first..(FAR / STEP) as u32 {
                let t = k as f32 * STEP;
                let p = ray.at(t);
                if !(0.0..=side).contains(&p.x) || !(0.0..=side).contains(&p.z) {
                    above = false;
                    continue;
                }
                if p.y > self.height(p) {
                    above = true;
                    if p.y > self.top && ray.dir.y >= 0.0 {
                        return None;
                    }
                    continue;
                }
                if above {
                    let (mut a, mut b) = (t - STEP, t);
                    for _ in 0..20 {
                        let m = 0.5 * (a + b);
                        let q = ray.at(m);
                        if q.y > self.height(q) {
                            a = m;
                        } else {
                            b = m;
                        }
                    }
                    return Some(b);
                }
            }
            None
        }
    }

    /// From the highest of some points near the edge of the map, `eye` m above it.
    fn camera(map: &Reference, eye: f32) -> Camera {
        let from = (0..1540)
            .map(|i| Vec3::new(120.0 + 2.0 * (i % 35) as f32, 0.0, 2.0 + (i / 35) as f32))
            .max_by(|a, b| map.height(*a).total_cmp(&map.height(*b)))
            .unwrap();
        let from = from + Vec3::Y * (map.height(from).max(0.0) + eye);
        Camera::look_at(from, from + Vec3::new(0.0, -0.08, 1.0), Vec3::Y, 36.0)
    }

    #[derive(Debug)]
    struct Measure {
        hits: usize,
        agree: f64,
        holes: f64,
        false_hits: usize,
        /// Largest distance in height between a hit and the surface.
        off: f32,
        queries: f64,
        /// The same for the walk over the blocks of [BLOCKS] alone.
        walked: f64,
        /// Mean queries of the march of the scaled sphere_trace, without its normals.
        traced: Vec<(u32, f64, f64)>,
    }

    /// `n` samples `cell` m apart and `w` by `h` rays.
    fn measure(
        n: usize,
        cell: f32,
        (w, h): (u32, u32),
        eye: f32,
        steps: &[u32],
        f: impl Fn(Vec2) -> f32 + Sync,
    ) -> Measure {
        let reference = Reference::new(n, cell, &f);
        let map = HeightMap::from_fn(Vec2::ZERO, cell, n, n, &f).unwrap();
        let camera = camera(&reference, eye);
        let rays: Vec<(Ray, Option<f32>)> = (0..w * h)
            .into_par_iter()
            .map(|i| {
                let ray = camera.ray(i % w, i / w, w, h, (0.5, 0.5));
                (ray, reference.march(&ray))
            })
            .collect();
        let hits = rays.iter().filter(|r| r.1.is_some()).count();
        let (mut agree, mut holes, mut false_hits, mut queries) = (0, 0, 0, 0u64);
        let mut walked = 0u64;
        let mut off = 0.0f32;
        for (ray, exact) in &rays {
            let mut count = 0;
            let new = map.crossing(ray, 0.0, FAR, || count += 1);
            queries += count;
            let old = walk_in_turn(&map, ray, 0.0, FAR, || walked += 1);
            assert_eq!(old.map(f64::to_bits), new.map(f64::to_bits), "{ray:?}");
            let hit = map.intersect(ray, 0.0, FAR, 1);
            if let Some(hit) = hit {
                let p = hit.position;
                off = off.max((p.y - reference.height(p)).abs());
            }
            match (exact, hit) {
                (Some(a), Some(b)) => agree += usize::from((a - b.t).abs() <= 0.01 * a + 0.1),
                (Some(_), None) => holes += 1,
                (None, Some(_)) => false_hits += 1,
                (None, None) => {}
            }
        }
        let scale = 1.0 / (1.0 + reference.max_slope().powi(2)).sqrt();
        let traced = steps
            .iter()
            .map(|&steps| {
                let out: Vec<(u32, bool)> = rays
                    .par_iter()
                    .map(|(ray, exact)| {
                        let count = Cell::new(0);
                        let hit = sphere_trace(ray, 0.0, FAR, steps, 1e-3, |p| {
                            count.set(count.get() + 1);
                            SdfSample::new((p.y - reference.height(p)) * scale, 1)
                        });
                        let normal = if hit.is_some() { 4 } else { 0 };
                        (count.get() - normal, exact.is_some() && hit.is_none())
                    })
                    .collect();
                let mean = out.iter().map(|o| f64::from(o.0)).sum::<f64>() / out.len() as f64;
                let lost = out.iter().filter(|o| o.1).count() as f64 / hits as f64;
                (steps, mean, lost)
            })
            .collect();
        Measure {
            hits,
            agree: agree as f64 / hits as f64,
            holes: holes as f64 / hits as f64,
            false_hits,
            off,
            queries: queries as f64 / rays.len() as f64,
            walked: walked as f64 / rays.len() as f64,
            traced,
        }
    }

    fn accept(name: &str, m: &Measure, rays: usize) {
        assert!(m.hits > rays / 4, "{name}: {m:?}");
        assert!(m.agree >= 0.995, "{name}: {m:?}");
        assert!(m.holes < 0.0005, "{name}: {m:?}");
        assert!(m.false_hits * 200 <= m.hits, "{name}: {m:?}");
        // Rounding of t at 280 m, times the slope.
        assert!(m.off < 5e-4, "{name}: {m:?}");
        assert!(m.queries <= m.walked, "{name}: {m:?}");
        for &(steps, traced, _) in &m.traced {
            assert!(m.queries <= traced, "{name}, {steps} steps: {m:?}");
        }
    }

    // The same area as in the issue with coarser cells and fewer rays.
    #[test]
    fn the_sea_of_the_issue_matches_a_fine_march_with_fewer_queries() {
        let m = measure(512, 0.6, (64, 36), 2.5, &[256], sea());
        accept("sea", &m, 64 * 36);
    }

    #[test]
    fn the_rock_of_the_issue_matches_a_fine_march_with_fewer_queries() {
        let m = measure(512, 0.6, (64, 36), 6.0, &[256], rock);
        accept("rock", &m, 64 * 36);
    }

    /// The conditions of the issue:
    /// `cargo test --release --lib -- --ignored --nocapture conditions_of_the_issue`
    #[test]
    #[ignore = "full resolution, slow without optimizations"]
    fn conditions_of_the_issue() {
        let steps = [256, 2048];
        let sea = measure(3072, 0.1, (320, 180), 2.5, &steps, sea());
        let rock = measure(3072, 0.1, (320, 180), 6.0, &steps, rock);
        println!("sea: {sea:?}\nrock: {rock:?}");
        accept("sea", &sea, 320 * 180);
        accept("rock", &rock, 320 * 180);
    }

    /// Numbers that look random and are the same on every platform.
    fn hashes(mut state: u64) -> impl FnMut() -> f32 {
        move || {
            state = state.wrapping_add(0x9E37_79B9_7F4A_7C15);
            let mut x = state;
            x = (x ^ (x >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
            x = (x ^ (x >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
            ((x ^ (x >> 31)) >> 40) as f32 / (1u64 << 24) as f32
        }
    }

    /// Maps large enough for coarse blocks, with cells and origins that make the sides of
    /// blocks exact numbers, and with ones that do not.
    fn large_maps() -> Vec<HeightMap> {
        let spikes = |p: Vec2| {
            let h = hashes((u64::from(p.x.to_bits()) << 32) | u64::from(p.y.to_bits()))();
            if h < 0.0005 {
                4.0
            } else {
                0.0
            }
        };
        vec![
            HeightMap::from_fn(Vec2::ZERO, 1.0, 513, 385, spikes).unwrap(),
            HeightMap::from_fn(Vec2::new(-20.0, -31.0), 0.1, 400, 613, spikes).unwrap(),
            HeightMap::from_fn(Vec2::new(-64.0, -64.0), 0.5, 257, 257, |p| {
                (0.5 * fbm2(p * 0.08, 4) - 0.2).max(0.0) * 8.0
            })
            .unwrap(),
            HeightMap::from_fn(Vec2::ZERO, 1.0, 260, 260, |p| {
                // Terraces, so that a level ray can run at the height of a bound.
                if (p.x as u32 / 48 + p.y as u32 / 80) % 3 == 0 {
                    2.0
                } else {
                    1.0
                }
            })
            .unwrap(),
        ]
    }

    /// Rays over `map`, many of them through corners and along the sides of blocks.
    fn adversarial_rays(map: &HeightMap, seed: u64, count: usize) -> Vec<(Ray, f32, f32)> {
        let mut next = hashes(seed);
        let size = Vec2::new((map.nx - 1) as f32, (map.nz - 1) as f32);
        let top = map.high;
        (0..count)
            .map(|n| {
                // In cells: anywhere, or on a side of a block of 16, 32 or 64 cells.
                let mut at = Vec2::new(next() * 1.2 - 0.1, next() * 1.2 - 0.1) * size;
                if n % 3 == 0 {
                    let block = (16 << (n / 3 % 3)) as f32;
                    at.x = (at.x / block).round() * block;
                    if n % 2 == 0 {
                        at.y = (at.y / block).round() * block;
                    }
                }
                let height = match n % 5 {
                    0 => top,
                    1 => top * 0.5,
                    2 => top + 0.001 * next(),
                    _ => top * (0.05 + 1.5 * next()),
                };
                let slope = match n % 7 {
                    0 => 0.0,
                    1 => 0.02 * next(),
                    2 => -next(),
                    3 => -2e-6,
                    _ => -0.03 * next(),
                };
                let turn = match n % 8 {
                    0 => Vec2::new(1.0, 0.0),
                    1 => Vec2::new(0.0, -1.0),
                    2 => Vec2::new(1.0, 1.0),
                    3 => Vec2::new(-1.0, 1.0),
                    4 => Vec2::new(-2.0, -1.0),
                    5 => Vec2::ZERO,
                    _ => Vec2::new(next() - 0.5, next() - 0.5),
                };
                let dir = if turn == Vec2::ZERO {
                    Vec3::new(0.0, -1.0, 0.0)
                } else {
                    Vec3::new(turn.x, slope * turn.length(), turn.y)
                };
                let xz = map.origin + at * map.cell;
                let origin = Vec3::new(xz.x, height, xz.y);
                let t_min = if n % 11 == 0 { next() * 20.0 } else { 0.0 };
                let t_max = if n % 13 == 0 {
                    t_min + next() * 200.0
                } else {
                    f32::INFINITY
                };
                // Unit length or not, as a caller of `intersect` may pass either.
                let dir = if n % 2 == 0 { dir.normalize() } else { dir };
                (Ray { origin, dir }, t_min, t_max)
            })
            .collect()
    }

    #[test]
    fn coarse_blocks_change_no_bit_of_a_crossing() {
        let mut hits = 0;
        let (mut before, mut after) = (0, 0);
        for (index, map) in large_maps().iter().enumerate() {
            assert!(!map.coarse.is_empty());
            for (ray, t_min, t_max) in adversarial_rays(map, index as u64, 40_000) {
                let old = walk_in_turn(map, &ray, t_min, t_max, || before += 1);
                let new = map.crossing(&ray, t_min, t_max, || after += 1);
                assert_eq!(
                    old.map(f64::to_bits),
                    new.map(f64::to_bits),
                    "map {index}, {ray:?}, {t_min}..{t_max}"
                );
                hits += usize::from(new.is_some());
            }
        }
        assert!(hits > 20_000, "{hits}");
        assert!(after < before, "{after} {before}");
    }

    /// The walk over the blocks of [BLOCKS] alone, as it was before the larger blocks. It
    /// reads every bound anew and takes each block in turn.
    fn walk_in_turn(
        map: &HeightMap,
        ray: &Ray,
        t_min: f32,
        t_max: f32,
        mut query: impl FnMut(),
    ) -> Option<f64> {
        if !ray.is_finite()
            || ray.dir == Vec3::ZERO
            || !(t_min.is_finite() && t_min >= 0.0 && t_max >= t_min)
        {
            return None;
        }
        // Grid units horizontally and m vertically. f64 keeps the root on the surface at
        // large distances, and its basic operations round the same on every platform.
        let cell = f64::from(map.cell);
        let u0 = (f64::from(ray.origin.x) - f64::from(map.origin.x)) / cell;
        let v0 = (f64::from(ray.origin.z) - f64::from(map.origin.y)) / cell;
        let du = f64::from(ray.dir.x) / cell;
        let dv = f64::from(ray.dir.z) / cell;
        let (y0, dy) = (f64::from(ray.origin.y), f64::from(ray.dir.y));

        let (mut start, mut end) = (f64::from(t_min), f64::from(t_max));
        for (p, d, last) in [(u0, du, map.nx - 1), (v0, dv, map.nz - 1)] {
            let last = last as f64;
            if d == 0.0 {
                if !(0.0..=last).contains(&p) {
                    return None;
                }
                continue;
            }
            let (a, b) = (-p / d, (last - p) / d);
            let (near, far) = if a < b { (a, b) } else { (b, a) };
            start = if near > start { near } else { start };
            end = if far < end { far } else { end };
        }
        // Past the lowest or highest sample there is nothing left to cross.
        if dy != 0.0 {
            let limit = if dy < 0.0 { map.low } else { map.high };
            let past = (f64::from(limit) + dy.signum() - y0) / dy;
            end = if past < end { past } else { end };
        } else if y0 > f64::from(map.high) || y0 < f64::from(map.low) {
            return None;
        }
        if !(start <= end && end.is_finite()) {
            return None;
        }

        let mut t = start;
        let mut above = false;
        let high = f64::from(map.high);
        if dy < 0.0 && y0 + dy * t > high {
            t = (high - y0) / dy;
            if t > end {
                return None;
            }
            above = true;
        }
        let index = |p: f64, last: usize| (p.max(0.0) as usize).min(last - 1);
        let mut i = index(u0 + du * t, map.nx - 1);
        let mut j = index(v0 + dv * t, map.nz - 1);
        // Where the ray leaves the cells `first..first + size` along one axis.
        let leave = |p: f64, d: f64, first: usize, size: usize, cells: usize| {
            if d > 0.0 {
                ((first + size).min(cells) as f64 - p) / d
            } else if d < 0.0 {
                (first as f64 - p) / d
            } else {
                f64::INFINITY
            }
        };
        // The cell at `t` on the axis that stays inside the block. Never step backwards.
        let along = |p: f64, d: f64, now: usize, first: usize, size: usize, cells: usize| {
            let at = p.max(0.0) as usize;
            if d > 0.0 {
                at.clamp(now, (first + size).min(cells) - 1)
            } else if d < 0.0 {
                at.clamp(first, now)
            } else {
                now
            }
        };
        loop {
            let mut size = 1;
            let mut skip = false;
            for (level, &block) in BLOCKS.iter().enumerate() {
                let (bi, bj) = (i / block, j / block);
                let width = (map.nx - 1).div_ceil(block);
                let bound = f64::from(map.bounds[level][bj * width + bi]);
                query();
                let y = y0 + dy * t;
                if y <= bound {
                    continue;
                }
                let exit = leave(u0, du, bi * block, block, map.nx - 1)
                    .min(leave(v0, dv, bj * block, block, map.nz - 1))
                    .min(end);
                if y0 + dy * exit > bound {
                    (size, skip) = (block, true);
                    above = true;
                    break;
                }
                // The ray sinks to the bound inside the block. Look closer from there.
                let sunk = (bound - y0) / dy;
                if sunk > t {
                    t = sunk;
                    above = true;
                    i = along(u0 + du * t, du, i, bi * block, block, map.nx - 1);
                    j = along(v0 + dv * t, dv, j, bj * block, block, map.nz - 1);
                }
            }
            let (first_i, first_j) = (i / size * size, j / size * size);
            let exit_i = leave(u0, du, first_i, size, map.nx - 1);
            let exit_j = leave(v0, dv, first_j, size, map.nz - 1);
            let exit = exit_i.min(exit_j).min(end).max(t);

            if !skip {
                query();
                let [h00, h10, h01, h11] = map.corners(i, j).map(f64::from);
                let (b, c, d) = (h10 - h00, h01 - h00, h11 - h10 - h01 + h00);
                let (fu, fv) = (u0 + du * t - i as f64, v0 + dv * t - j as f64);
                // Height of the ray over the patch at `t + s` is (qa s + qb) s + qc.
                let qa = -d * du * dv;
                let qb = dy - (b * du + c * dv + d * (fu * dv + fv * du));
                let qc = y0 + dy * t - (h00 + b * fu + c * fv + d * fu * fv);
                if let Some(s) = first_descent(qa, qb, qc, exit - t, &mut above) {
                    return Some(t + s);
                }
            }

            if exit >= end {
                return None;
            }
            t = exit;
            if exit_i <= exit_j {
                if du > 0.0 {
                    i = first_i + size;
                    if i >= map.nx - 1 {
                        return None;
                    }
                } else {
                    i = first_i.checked_sub(1)?;
                }
                j = along(v0 + dv * t, dv, j, first_j, size, map.nz - 1);
            } else {
                if dv > 0.0 {
                    j = first_j + size;
                    if j >= map.nz - 1 {
                        return None;
                    }
                } else {
                    j = first_j.checked_sub(1)?;
                }
                i = along(u0 + du * t, du, i, first_i, size, map.nx - 1);
            }
        }
    }
}
