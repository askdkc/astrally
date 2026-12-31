//! Smoke, dust and powder snow: a density on a regular grid that surfaces can enter.
//!
//! [DensityGrid] holds extinction in 1/m. [optical_depth] integrates it from every cell towards a
//! direction, and [Medium::march] follows a ray through the grid up to the surface behind it.
//! A scene combines the result as `surface * transmittance + light`.
//!
//! # Grid
//!
//! Cell `(i, j, k)` covers one cube of edge `cell` from `origin + (i, j, k) * cell`, and its value
//! stands at the centre of that cube. Values between centres are trilinear. In the outer half of a
//! border cell the value of the nearest centres continues to the face, so that a uniform grid is
//! uniform up to its faces. Outside the box of the cells the density is zero. A cloud that should
//! not end in a flat face needs empty cells at the border.
//!
//! # Empty space
//!
//! [optical_depth] and [Medium::march] pass over blocks of 8×8×8 cells without density. They
//! leave out only samples that would read zero, and take the others at the same places, so
//! the result has the same bits as a walk over every sample.
//!
//! # Light
//!
//! Light is scattered once:
//!
//! - Sun: `albedo * sun_color * p(θ) * exp(-to_sun)`, where `p` is the Henyey-Greenstein phase
//!   function, normalized over the sphere, and `sun_color` is the irradiance that also lights the
//!   surfaces of [LightingRig].
//! - Sky: the mean of the ambient light that [LightingRig] gives a surface facing up and one
//!   facing down, scattered equally in all directions. It therefore carries the same factor as
//!   the ambient light of surfaces. With [Medium::to_sky] the upper half is dimmed by
//!   `exp(-to_sky)`, one direction standing for the whole hemisphere. The lower half is not
//!   dimmed.
//!
//! There is no multiple scattering, so thick clouds of high albedo come out darker than real
//! ones. There is no aerial perspective, and light that a surface reflects does not reach the
//! medium.

use std::ops::RangeInclusive;
use std::sync::OnceLock;

use glam::Vec3;

use crate::backend::ComputeBackend;
use crate::material::LightingRig;
use crate::math::portable::exp;
use crate::math::{min, Aabb, Ray};

/// Largest number of cells of a [DensityGrid].
pub const MAX_CELLS: usize = 1 << 24;

/// [Medium::march] stops once less than this share of the light from behind gets through. The
/// returned transmittance then exceeds the exact one by at most this much, and the returned
/// light lacks at most this share of the brightest light that the medium scatters.
pub const MIN_TRANSMITTANCE: f32 = 1e-3;

/// Largest number of steps of one [Medium::march]. A step that would need more is lengthened so
/// that the march still covers the whole segment.
pub const MAX_STEPS: usize = 1 << 14;

/// Values of [optical_depth] end here. `exp(-100)` is 4e-44.
const MAX_DEPTH: f32 = 100.0;

/// Cells along an edge of the blocks that the walks skip when they hold no density.
const BLOCK: usize = 8;

/// Values on a regular grid, x running fastest, then y, then z. As a density they are extinction
/// in 1/m, and as a result of [optical_depth] they are optical depths.
#[derive(Debug, Clone)]
pub struct DensityGrid {
    origin: Vec3,
    cell: f32,
    dims: [usize; 3],
    data: Vec<f32>,
    /// Which blocks have density, found by the first walk through the grid.
    blocks: OnceLock<Blocks>,
}

/// Blocks of [BLOCK] cells along each axis. A block holds every sample whose lower trilinear
/// cells lie in it, so it also looks at one cell past its far faces.
#[derive(Debug, Clone)]
struct Blocks {
    count: [usize; 3],
    /// Whether a sample in the block can read a value above zero, x running fastest.
    full: Vec<bool>,
    any_empty: bool,
}

impl Blocks {
    fn full(&self, [x, y, z]: [usize; 3]) -> bool {
        let [cx, cy, _] = self.count;
        self.full[x + cx * (y + cy * z)]
    }
}

impl DensityGrid {
    /// A grid of `dims` cells with edges of `cell` m whose lowest corner is `origin`.
    ///
    /// Fails if a dimension is zero, there are more than [MAX_CELLS] cells, the length of `data`
    /// is not the number of cells, a value is negative or not finite, or the box has no finite
    /// positive extent in f32.
    pub fn new(
        origin: Vec3,
        cell: f32,
        dims: [usize; 3],
        data: Vec<f32>,
    ) -> Result<Self, &'static str> {
        let cells = dims
            .iter()
            .try_fold(1usize, |n, &d| n.checked_mul(d))
            .filter(|n| (1..=MAX_CELLS).contains(n))
            .ok_or("a grid needs between 1 and 16777216 cells")?;
        if data.len() != cells {
            return Err("the data do not match the dimensions of the grid");
        }
        if !data.iter().all(|v| v.is_finite() && *v >= 0.0) {
            return Err("grid values must be finite and not negative");
        }
        let grid = Self {
            origin,
            cell,
            dims,
            data,
            blocks: OnceLock::new(),
        };
        let bounds = grid.bounds();
        let usable = cell.is_finite()
            && cell > 0.0
            && (1.0 / cell).is_finite()
            && bounds.min.is_finite()
            && bounds.max.is_finite()
            && bounds.min.cmplt(bounds.max).all();
        if !usable {
            return Err("the box of the grid must be finite and not empty");
        }
        Ok(grid)
    }

    /// Lowest corner of the box in m.
    pub fn origin(&self) -> Vec3 {
        self.origin
    }

    /// Edge of one cell in m.
    pub fn cell(&self) -> f32 {
        self.cell
    }

    /// Number of cells along x, y and z.
    pub fn dims(&self) -> [usize; 3] {
        self.dims
    }

    /// Values at the cell centres, `x + dims[0] * (y + dims[1] * z)`.
    pub fn data(&self) -> &[f32] {
        &self.data
    }

    /// Trilinear value at `p`, or zero outside the box and for a `p` that is not a number.
    pub fn sample(&self, p: Vec3) -> f32 {
        let bounds = self.bounds();
        if p.cmpge(bounds.min).all() && p.cmple(bounds.max).all() {
            self.interpolate(p)
        } else {
            0.0
        }
    }

    fn bounds(&self) -> Aabb {
        let [x, y, z] = self.dims.map(|d| d as f32);
        Aabb::new(self.origin, self.origin + Vec3::new(x, y, z) * self.cell)
    }

    /// Value at a point of the box. Points that rounding put just outside count as on its face.
    #[inline(always)]
    fn interpolate(&self, p: Vec3) -> f32 {
        self.trilinear((p - self.origin) / self.cell)
    }

    /// [Self::interpolate] at a point in cells from the origin.
    #[inline(always)]
    fn trilinear(&self, q: Vec3) -> f32 {
        let [nx, ny, nz] = self.dims;
        let axis = |q: f32, n: usize| {
            let q = (q - 0.5).clamp(0.0, (n - 1) as f32);
            let i = q as usize;
            (i, (i + 1).min(n - 1), q - i as f32)
        };
        let (x0, x1, fx) = axis(q.x, nx);
        let (y0, y1, fy) = axis(q.y, ny);
        let (z0, z1, fz) = axis(q.z, nz);
        let lerp = |a: f32, b: f32, t: f32| a + (b - a) * t;
        let row = |y: usize, z: usize| {
            let start = nx * (y + ny * z);
            lerp(self.data[start + x0], self.data[start + x1], fx)
        };
        lerp(
            lerp(row(y0, z0), row(y1, z0), fy),
            lerp(row(y0, z1), row(y1, z1), fy),
            fz,
        )
    }

    /// The blocks of the grid, or `None` if each of them has density.
    fn empty_space(&self) -> Option<&Blocks> {
        let blocks = self.blocks.get_or_init(|| {
            let count = self.dims.map(|d| d.div_ceil(BLOCK));
            let mut full = vec![false; count[0] * count[1] * count[2]];
            // The blocks that look at a cell: its own, and the one before from its first cell.
            let around = |i: usize| (i.saturating_sub(1) / BLOCK)..=(i / BLOCK);
            let [nx, ny, _] = self.dims;
            for (c, &v) in self.data.iter().enumerate() {
                if v > 0.0 {
                    for bz in around(c / (nx * ny)) {
                        for by in around(c / nx % ny) {
                            for bx in around(c % nx) {
                                full[bx + count[0] * (by + count[1] * bz)] = true;
                            }
                        }
                    }
                }
            }
            let any_empty = full.contains(&false);
            Blocks {
                count,
                full,
                any_empty,
            }
        });
        blocks.any_empty.then_some(blocks)
    }

    /// Block of the cells that [Self::trilinear] reads at a finite `q`.
    #[inline(always)]
    fn block(&self, q: Vec3) -> [usize; 3] {
        let [nx, ny, nz] = self.dims;
        let axis = |q: f32, n: usize| (q - 0.5).clamp(0.0, (n - 1) as f32) as usize / BLOCK;
        [axis(q.x, nx), axis(q.y, ny), axis(q.z, nz)]
    }

    /// The samples of a walk along a line that share the block of one of them.
    ///
    /// `at(s)` is sample `s`, at a distance along the line from `origin` in the direction `dir`
    /// that does not decrease with `s`. Returns whether the block of sample `now` is empty, so
    /// that its samples read zero, and the last sample in `now..=last` found to share it.
    /// For a block with density it returns a sample to read up to before asking again.
    /// `guess` turns the distance at which the line leaves the block into a sample.
    #[inline]
    fn run(
        &self,
        blocks: &Blocks,
        (origin, dir): (Vec3, Vec3),
        (now, last): (usize, usize),
        at: impl Fn(usize) -> Vec3,
        guess: impl Fn(f32) -> f32,
    ) -> (bool, usize) {
        let p = at(now);
        if !p.is_finite() {
            return (false, now);
        }
        // The same operations as in [Self::interpolate].
        let block_at = |p: Vec3| self.block((p - self.origin) / self.cell);
        let block = block_at(p);
        if blocks.full(block) {
            // Reading samples needs no proof, so leave the next few unchecked.
            return (false, last.min(now + BLOCK - 1));
        }
        let mut exit = f32::INFINITY;
        for (axis, &b) in block.iter().enumerate() {
            let d = dir[axis];
            // The first block along an axis also holds the points before its cells, and the
            // last one those after them.
            let face = if d > 0.0 && b + 1 < blocks.count[axis] {
                (b + 1) * BLOCK
            } else if d < 0.0 && b > 0 {
                b * BLOCK
            } else {
                continue;
            };
            let plane = self.origin[axis] + (face as f32 + 0.5) * self.cell;
            exit = min(exit, (plane - origin[axis]) / d);
        }
        // Every coordinate of `at(s)` is monotone in `s`, also after rounding, and so is the
        // block along each axis. Two samples in one block therefore enclose only samples of it.
        // The analytic exit is only a guess, which this checks.
        let guess = (guess(exit) as usize).min(last);
        for s in [guess, guess.saturating_sub(1), guess.saturating_sub(2)] {
            if s > now {
                let p = at(s);
                if p.is_finite() && block_at(p) == block {
                    return (true, s);
                }
            }
        }
        (true, now)
    }
}

/// Optical depth from the centre of every cell to the face of the box in the direction `dir`,
/// plus `solid` at that centre. The result has the geometry of `grid` and ends at 100.
///
/// `solid` is the shadow of objects: the optical depth that bodies between a point and the light
/// add. Return 0 in the open and a large value or infinity behind a body. A cell in shadow then
/// gets no sunlight from [Medium::march], only light from the sky. The depth is interpolated
/// between cells, so a very large value widens a shadow by up to a cell; a value of a few units
/// that falls off over a cell gives a smoother edge. Cells inside a body are interpolated with
/// those around it, so give them the value of the nearest point of its surface.
///
/// The integral takes midpoint steps of half a cell. Fails if `dir` is zero or not finite,
/// `solid` returns a negative number or NaN, or the grid is so large that the length of a path
/// through it does not fit in f32.
pub fn optical_depth<B: ComputeBackend + ?Sized>(
    grid: &DensityGrid,
    dir: Vec3,
    solid: impl Fn(Vec3) -> f32 + Sync,
    backend: &B,
) -> Result<DensityGrid, &'static str> {
    // Scaling by the largest component first keeps very long and very short vectors in range.
    let scale = dir.abs().max_element();
    if !(dir.is_finite() && scale > 0.0) {
        return Err("the direction must be finite and not zero");
    }
    let dir = (dir / scale).normalize();
    let bounds = grid.bounds();
    let [nx, ny, nz] = grid.dims;
    // A ray from a centre leaves the box after at most `2 * (nx + ny + nz)` half cells, or
    // twice that where rounding stretched the box far from the origin.
    let most_steps = (8 * (nx + ny + nz)) as f32;
    let blocks = grid.empty_space();
    let mut data = vec![0.0; grid.data.len()];
    let mut rows: Vec<_> = data.chunks_exact_mut(nx).collect();
    backend.try_for_each_mut(&mut rows, |row, values| {
        let (j, k) = (row % ny, row / ny);
        for (i, value) in values.iter_mut().enumerate() {
            let centre = Vec3::new(i as f32 + 0.5, j as f32 + 0.5, k as f32 + 0.5);
            let p = grid.origin + centre * grid.cell;
            let shadow = solid(p);
            if shadow.is_nan() || shadow < 0.0 {
                return Err("the shadow of a solid must not be negative or NaN");
            }
            let length = bounds
                .intersect(&Ray { origin: p, dir }, 0.0, f32::INFINITY)
                .map_or(0.0, |(_, far)| far);
            let steps = (length / (0.5 * grid.cell)).ceil().max(1.0);
            // The far face of a huge box is infinitely far in f32.
            if !(length.is_finite() && steps <= most_steps) {
                return Err("the path through the grid is too long for f32");
            }
            let h = length / steps;
            let steps = steps as usize;
            let at = |s: usize| p + dir * ((s as f32 + 0.5) * h);
            let mut sum = 0.0;
            let mut s = 0;
            'walk: while s < steps {
                let mut end = steps;
                // A sample of zero changes neither the sum nor the test below.
                if let Some(blocks) = blocks {
                    let guess = |exit: f32| exit / h - 0.5;
                    let (empty, found) = grid.run(blocks, (p, dir), (s, steps - 1), at, guess);
                    if empty {
                        s = found + 1;
                        continue;
                    }
                    end = found + 1;
                }
                for s in s..end {
                    sum += grid.interpolate(at(s));
                    if sum * h >= MAX_DEPTH {
                        break 'walk;
                    }
                }
                s = end;
            }
            *value = (sum * h + shadow).min(MAX_DEPTH);
        }
        Ok(())
    })?;
    Ok(DensityGrid {
        origin: grid.origin,
        cell: grid.cell,
        dims: grid.dims,
        data,
        blocks: OnceLock::new(),
    })
}

/// An approximation of [optical_depth] whose work grows with the number of cells alone, not
/// also with the length of the paths through them.
///
/// It runs parallel rays in the direction `dir` through the centres of the cells in the face
/// that the light enters, and sweeps them from that face, slice by slice across the axis that
/// `dir` is most aligned with. A ray takes one midpoint sample from one slice to the next, a
/// step of 1 to 1.73 cells, and adds it to the sum of the slice before. Paths that end before
/// the next slice take the steps of [optical_depth]. A cell then reads the depth per length of
/// path between the four rays around it, and multiplies it by the length of its own path. The
/// interpolation is therefore made once and does not build up from slice to slice. It is exact
/// for a uniform density. Where the density varies it softens shadow edges by up to about a
/// cell, so compare with [optical_depth] before relying on sharp shadows. The error is largest
/// where `dir` runs nearly along a face of the grid, over long paths.
///
/// The arguments, the errors and the geometry of the result are those of [optical_depth].
/// `solid` is added to its own cell only and does not travel to the cells behind it, just as
/// with [optical_depth], which asks `solid` once for each cell. The sweep needs about one more
/// f32 per cell of working memory.
pub fn optical_depth_sweep<B: ComputeBackend + ?Sized>(
    grid: &DensityGrid,
    dir: Vec3,
    solid: impl Fn(Vec3) -> f32 + Sync,
    backend: &B,
) -> Result<DensityGrid, &'static str> {
    let scale = dir.abs().max_element();
    if !(dir.is_finite() && scale > 0.0) {
        return Err("the direction must be finite and not zero");
    }
    let dir = (dir / scale).normalize();
    let dims = grid.dims;
    let size = dir.abs();
    // The dominant axis `a` of the direction, and the two axes `b` and `c` of a slice.
    let (a, b, c) = if size.x >= size.y && size.x >= size.z {
        (0, 1, 2)
    } else if size.y >= size.z {
        (1, 0, 2)
    } else {
        (2, 0, 1)
    };
    let (slices, columns, lines) = (dims[a], dims[b], dims[c]);
    // Distance in cells from a point, itself in cells from the origin, to the face it leaves by.
    let faces = [0, 1, 2].map(|axis| {
        if dir[axis] > 0.0 {
            dims[axis] as f32
        } else {
            0.0
        }
    });
    let inverse = [0, 1, 2].map(|axis| {
        if dir[axis] != 0.0 {
            1.0 / dir[axis]
        } else {
            f32::INFINITY
        }
    });
    let exit = |q: Vec3| {
        let mut length = f32::INFINITY;
        for axis in 0..3 {
            if inverse[axis].is_finite() {
                length = min(length, (faces[axis] - q[axis]) * inverse[axis]);
            }
        }
        length
    };
    // The longest path starts at the centre of a corner cell.
    let [fx, fy, fz] = [0, 1, 2].map(|axis| {
        if dir[axis] < 0.0 {
            dims[axis] as f32 - 0.5
        } else {
            0.5
        }
    });
    if !(exit(Vec3::new(fx, fy, fz)) * grid.cell).is_finite() {
        return Err("the path through the grid is too long for f32");
    }
    let blocks = grid.empty_space();
    // Midpoint integral over `length` cells from `q`, in `steps` steps.
    let integral = |q: Vec3, length: f32, steps: usize| {
        if let Some(blocks) = blocks {
            // Both ends in one empty block: every sample between them reads zero.
            let block = grid.block(q);
            if block == grid.block(q + dir * length) && !blocks.full(block) {
                return 0.0;
            }
        }
        let h = length / steps as f32;
        let mut sum = 0.0;
        for s in 0..steps {
            sum += grid.trilinear(q + dir * ((s as f32 + 0.5) * h));
        }
        sum * (h * grid.cell)
    };
    // The same in steps of at most half a cell, as [optical_depth] takes them.
    let whole = |q: Vec3, length: f32| integral(q, length, (length / 0.5).ceil().max(1.0) as usize);

    // Distance in cells along a ray from one slice to the next.
    let spacing = 1.0 / size[a];
    // How far a ray moves across the columns and lines from one slice to the next, going away
    // from the light. Each is at most one cell.
    let shift = [-dir[b] * spacing, -dir[c] * spacing];
    // Slices are counted from the face that the light enters. This is its own inverse.
    let layer = |step: usize| {
        if dir[a] > 0.0 {
            slices - 1 - step
        } else {
            step
        }
    };
    // Where ray `(u, v)` crosses the middle of the slice `step`.
    let point = |step: usize, u: isize, v: isize| {
        let mut q = Vec3::ZERO;
        q[a] = layer(step) as f32 + 0.5;
        q[b] = u as f32 + 0.5 + step as f32 * shift[0];
        q[c] = v as f32 + 0.5 + step as f32 * shift[1];
        q
    };
    let inside = |x: f32, n: usize| x >= 0.0 && x <= n as f32;
    // The first of the `width` rays along the columns that can be inside in the slice `step`.
    let width = columns + 2;
    let first_u = |step: usize| (-(step as f32) * shift[0]).floor() as isize - 1;

    // Sweep the lines of rays. Each needs only its own slice before.
    let drift = (slices - 1) as f32 * shift[1];
    let first_v = (-0.5 - drift.max(0.0)).floor() as isize;
    let last_v = (lines as f32 - 0.5 - drift.min(0.0)).ceil() as isize;
    let spans = line_spans(first_v..=last_v, slices, lines, shift[1], |step, v| {
        point(step, 0, v)[c]
    });
    let mut sheet: Vec<Sheet> = spans
        .into_iter()
        .map(|(start, end)| Sheet {
            start,
            // A value below zero marks a ray that is outside the grid.
            mean: vec![-1.0; (end - start) * width],
        })
        .collect();
    backend.try_for_each_mut(&mut sheet, |index, sheet| {
        let v = first_v + index as isize;
        // Depth of each ray up to the slice before, at `u` modulo `width`.
        let mut depth = vec![0.0f32; width];
        let start = sheet.start;
        for (n, means) in sheet.mean.chunks_exact_mut(width).enumerate() {
            let step = start + n;
            for (u, mean) in (first_u(step)..).zip(means) {
                let q = point(step, u, v);
                if !inside(q[b], columns) {
                    continue;
                }
                let length = exit(q);
                let slot = u.rem_euclid(width as isize) as usize;
                let before = n > 0 && inside(point(step - 1, u, v)[b], columns);
                // No cap here: the cells average these depths, so a cap would darken too
                // little next to a path longer than MAX_DEPTH.
                depth[slot] = if before && length > spacing {
                    integral(q, spacing, 1) + depth[slot]
                } else {
                    whole(q, length)
                };
                if length > 0.0 {
                    *mean = depth[slot] / length;
                }
            }
        }
        Ok::<_, &'static str>(())
    })?;

    let mean_at = |step: usize, u: isize, v: isize| {
        let sheet = sheet.get(usize::try_from(v - first_v).ok()?)?;
        let n = step.checked_sub(sheet.start)?;
        let slot = usize::try_from(u - first_u(step)).ok()?;
        let at = n * width + slot;
        let mean = *sheet.mean.get(at).filter(|_| slot < width)?;
        (mean >= 0.0).then_some(mean)
    };
    let [nx, ny, _] = dims;
    let mut data = vec![0.0; grid.data.len()];
    let mut rows: Vec<_> = data.chunks_exact_mut(nx).collect();
    backend.try_for_each_mut(&mut rows, |row, values| {
        let (j, k) = (row % ny, row / ny);
        for (i, value) in values.iter_mut().enumerate() {
            let cell = [i, j, k];
            let centre = Vec3::new(i as f32 + 0.5, j as f32 + 0.5, k as f32 + 0.5);
            let shadow = solid(grid.origin + centre * grid.cell);
            if shadow.is_nan() || shadow < 0.0 {
                return Err("the shadow of a solid must not be negative or NaN");
            }
            let length = exit(centre);
            let step = layer(cell[a]);
            // Weighted depth per length of the rays around the cell that are in the grid.
            let (mut sum, mut weight) = (0.0, 0.0);
            if length > spacing {
                let u = cell[b] as f32 - step as f32 * shift[0];
                let v = cell[c] as f32 - step as f32 * shift[1];
                let (u0, v0) = (u.floor(), v.floor());
                let (fu, fv) = (u - u0, v - v0);
                for (du, dv, w) in [
                    (0, 0, (1.0 - fu) * (1.0 - fv)),
                    (1, 0, fu * (1.0 - fv)),
                    (0, 1, (1.0 - fu) * fv),
                    (1, 1, fu * fv),
                ] {
                    if w > 0.0 {
                        if let Some(mean) = mean_at(step, u0 as isize + du, v0 as isize + dv) {
                            sum += w * mean;
                            weight += w;
                        }
                    }
                }
            }
            let depth = if weight > 0.0 {
                sum / weight * length
            } else {
                whole(centre, length)
            };
            *value = (depth + shadow).min(MAX_DEPTH);
        }
        Ok(())
    })?;
    Ok(DensityGrid {
        origin: grid.origin,
        cell: grid.cell,
        dims: grid.dims,
        data,
        blocks: OnceLock::new(),
    })
}

/// The slices `start..end` in which each line of rays of [optical_depth_sweep] is inside the
/// grid, `(slices, slices)` for a line that never is. `at(step, v)` is the position of line
/// `v` across the `lines` cells in the slice `step`, and it grows by `shift` per slice.
///
/// Over ascending lines the first slice that has reached the grid moves only one way, so it
/// is followed from line to line. The work grows with the slices, the lines and the lengths
/// of the spans, not with the slices times the lines.
fn line_spans(
    v: RangeInclusive<isize>,
    slices: usize,
    lines: usize,
    shift: f32,
    at: impl Fn(usize, isize) -> f32,
) -> Vec<(usize, usize)> {
    let limit = lines as f32;
    let falling = shift < 0.0;
    let mut reached = if falling { 0 } else { slices };
    v.map(|v| {
        if falling {
            while reached < slices && at(reached, v) > limit {
                reached += 1;
            }
        } else {
            while reached > 0 && at(reached - 1, v) >= 0.0 {
                reached -= 1;
            }
        }
        let inside = |step| (0.0..=limit).contains(&at(step, v));
        let start = if reached < slices && inside(reached) {
            reached
        } else {
            slices
        };
        let end = (start..slices).find(|&s| !inside(s)).unwrap_or(slices);
        (start, end)
    })
    .collect()
}

/// The rays of one line of [optical_depth_sweep].
struct Sheet {
    /// Number of slices before the line enters the grid.
    start: usize,
    /// Depth per cell of path of each ray, slice by slice.
    mean: Vec<f32>,
}

/// A start of the first step for the pixel `(x, y)`, in `[0, 1)`: interleaved gradient noise,
/// which spreads neighbouring pixels apart. It depends on nothing but the position.
///
/// A jittered start turns the bands of a long step into noise from pixel to pixel; it does not
/// remove the error. With `n` samples per pixel, give sample `s` the start
/// `(pixel_jitter(x, y) + s as f32 / n as f32).fract()`, which averages most of that noise out.
pub fn pixel_jitter(x: u32, y: u32) -> f32 {
    let v = (0.067_110_56 * x as f32 + 0.005_837_15 * y as f32).fract();
    (52.982_918 * v).fract()
}

/// A participating medium: what [Medium::march] draws.
#[derive(Debug, Clone, Copy)]
pub struct Medium<'a> {
    /// Extinction in 1/m.
    pub density: &'a DensityGrid,
    /// [optical_depth] towards the sun. Points outside its box are lit.
    pub to_sun: &'a DensityGrid,
    /// [optical_depth] straight up, which dims the light of the sky. `None` leaves it undimmed.
    pub to_sky: Option<&'a DensityGrid>,
    /// Share of the light that a grain scatters instead of absorbing it, per channel in `[0, 1]`.
    pub albedo: Vec3,
    /// Mean cosine of the Henyey-Greenstein phase function, strictly between -1 and 1. Positive
    /// values scatter forwards, so the medium brightens when seen against the sun.
    pub phase: f32,
}

impl Medium<'_> {
    /// Light that the medium scatters towards the origin of `ray`, and the share of the light
    /// from behind that gets through, up to the distance `t_max` of a surface or infinity.
    ///
    /// The march covers the part of the ray inside the box of the density and in front of
    /// `t_max`. `step` is in m. The first step is `jitter * step` long, where `jitter` is in
    /// `[0, 1)`, and the last one ends at the end of the segment. Each step takes the density
    /// and the light at its middle. See [MIN_TRANSMITTANCE] and [MAX_STEPS] for the limits.
    ///
    /// `detail` receives the middle of a step and the extinction of the grid there, and returns
    /// the extinction to use, which adds structure below the cell size. It is called only where
    /// the grid is not empty, so it cannot create a medium, and an empty grid gives exactly
    /// `(Vec3::ZERO, 1.0)`. The light grids do not see it.
    ///
    /// To march a ray in two pieces, march up to `a`, then march a ray from `ray.at(a)` up to
    /// `t_max - a`; the whole is `light1 + transmittance1 * light2` and the product of the two
    /// transmittances.
    ///
    /// Returns `None` if the ray is not finite or its direction not of unit length, `t_max` is
    /// NaN, `step` is not finite and positive, `jitter`, `albedo` or `phase` is outside its
    /// range, the light of `rig` is not finite, or `detail` returns a negative or non-finite
    /// value. A `t_max` of zero or less is an empty segment.
    pub fn march(
        &self,
        ray: &Ray,
        t_max: f32,
        step: f32,
        jitter: f32,
        rig: &LightingRig,
        detail: impl Fn(Vec3, f32) -> f32,
    ) -> Option<(Vec3, f32)> {
        let lit = [
            rig.sun_dir,
            rig.sun_color,
            rig.sky_zenith,
            rig.sky_horizon,
            rig.ground_bounce,
        ];
        let valid = ray.origin.is_finite()
            && ray.dir.is_finite()
            && ray.dir.is_normalized()
            && !t_max.is_nan()
            && step.is_finite()
            && step > 0.0
            && (0.0..1.0).contains(&jitter)
            && self.albedo.cmpge(Vec3::ZERO).all()
            && self.albedo.cmple(Vec3::ONE).all()
            && self.phase > -1.0
            && self.phase < 1.0
            && lit.iter().all(|v| v.is_finite());
        if !valid {
            return None;
        }
        let clear = Some((Vec3::ZERO, 1.0));
        if t_max <= 0.0 {
            return clear;
        }
        let Some((near, far)) = self.density.bounds().intersect(ray, 0.0, t_max) else {
            return clear;
        };
        let length = far - near;
        if !(length > 0.0 && length.is_finite()) {
            return clear;
        }
        let h = step.max(length / (MAX_STEPS - 2) as f32);
        let steps = ((length / h - jitter).ceil().max(0.0) as usize).min(MAX_STEPS - 1);

        let sun = rig.sun_dir.normalize_or_zero();
        // A rig without a direction to the sun has no sunlight.
        let phase = if sun == Vec3::ZERO {
            0.0
        } else {
            henyey_greenstein(ray.dir.dot(sun), self.phase)
        };
        let direct = self.albedo * rig.sun_color * phase;
        let above = rig.ambient(self.albedo, Vec3::Y, 1.0) * 0.5;
        let below = rig.ambient(self.albedo, Vec3::NEG_Y, 1.0) * 0.5;

        let blocks = self.density.empty_space();
        // Step `k` ends at `to(k)` and samples its middle, which does not decrease with `k`.
        let to = |k: usize| {
            if k == steps {
                far
            } else {
                (near + (jitter + k as f32) * h).min(far)
            }
        };
        let middle = |k: usize| {
            let from = if k == 0 { near } else { to(k - 1) };
            ray.at(from + 0.5 * (to(k) - from))
        };

        let (mut light, mut depth, mut through) = (Vec3::ZERO, 0.0f32, 1.0f32);
        let mut from = near;
        // Steps before `seen` are read without asking whether their block is empty.
        let (mut k, mut seen) = (0, 0);
        while k <= steps {
            let now = k;
            let end = to(now);
            let size = end - from;
            let p = ray.at(from + 0.5 * size);
            from = end;
            k += 1;
            if size <= 0.0 {
                continue;
            }
            // Pass over the steps in an empty block, which would change nothing.
            if let Some(blocks) = blocks.filter(|_| now >= seen) {
                let line = (ray.origin, ray.dir);
                let guess = |exit: f32| (exit - near) / h - jitter + 0.5;
                let (empty, end) = self.density.run(blocks, line, (now, steps), middle, guess);
                if empty {
                    (k, from) = (end + 1, to(end));
                    continue;
                }
                seen = end + 1;
            }
            let grid = self.density.interpolate(p);
            if grid <= 0.0 {
                continue;
            }
            let extinction = detail(p, grid);
            if !(extinction >= 0.0 && extinction.is_finite()) {
                return None;
            }
            if extinction == 0.0 {
                continue;
            }
            depth += extinction * size;
            let behind = exp(-depth);
            let open = self.to_sky.map_or(1.0, |g| exp(-g.sample(p)));
            let source = direct * exp(-self.to_sun.sample(p)) + above * open + below;
            light += source * (through - behind);
            through = behind;
            if through < MIN_TRANSMITTANCE {
                break;
            }
        }
        Some((light, through))
    }
}

/// Henyey-Greenstein phase function per steradian, for a cosine of the scattering angle.
fn henyey_greenstein(cos: f32, g: f32) -> f32 {
    // Mirroring a negative g keeps both terms of the base positive, so it cannot round to zero.
    let (g, cos) = if g < 0.0 { (-g, -cos) } else { (g, cos) };
    let base = (1.0 - g) * (1.0 - g) + 2.0 * g * (1.0 - cos.clamp(-1.0, 1.0));
    (1.0 - g) * (1.0 + g) / (4.0 * std::f32::consts::PI * base * base.sqrt())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_spans_of_the_sweep_take_work_in_proportion_to_the_grid() {
        for lines in [1, 3, 40] {
            for shift in [-1.0, -0.7, -0.5, -0.01, 0.0, 0.01, 0.5, 0.7, 1.0] {
                for slices in [1, 2, 17, 4000] {
                    let drift = (slices - 1) as f32 * shift;
                    let first = (-0.5 - drift.max(0.0)).floor() as isize;
                    let last = (lines as f32 - 0.5 - drift.min(0.0)).ceil() as isize;
                    let at = |step: usize, v: isize| v as f32 + 0.5 + step as f32 * shift;
                    let calls = std::cell::Cell::new(0);
                    let spans = line_spans(first..=last, slices, lines, shift, |step, v| {
                        calls.set(calls.get() + 1);
                        at(step, v)
                    });
                    // The same as a search from the first slice for every line.
                    let inside = |s: usize, v| (0.0..=lines as f32).contains(&at(s, v));
                    let mut filled = 0;
                    for (v, &(start, end)) in (first..=last).zip(&spans) {
                        let from = (0..slices).find(|&s| inside(s, v)).unwrap_or(slices);
                        let to = (from..slices).find(|&s| !inside(s, v)).unwrap_or(slices);
                        assert_eq!((start, end), (from, to), "{lines} {shift} {slices} {v}");
                        filled += end - start;
                    }
                    let bound = slices + 4 * spans.len() + filled;
                    assert!(calls.get() <= bound, "{} {bound}", calls.get());
                }
            }
        }
    }

    #[test]
    fn the_phase_function_keeps_all_light_and_has_the_mean_cosine_g() {
        for g in [-0.8f32, -0.3, 0.0, 0.5, 0.9] {
            // Midpoint rule over the cosine; the solid angle of a ring is 2 pi d(cos).
            let n = 200_000;
            let (mut total, mut mean) = (0.0f64, 0.0f64);
            for i in 0..n {
                let cos = -1.0 + 2.0 * (i as f32 + 0.5) / n as f32;
                let ring = f64::from(henyey_greenstein(cos, g)) * std::f64::consts::TAU * 2.0
                    / f64::from(n);
                total += ring;
                mean += ring * f64::from(cos);
            }
            assert!((total - 1.0).abs() < 1e-4, "g {g}: {total}");
            assert!((mean - f64::from(g)).abs() < 1e-4, "g {g}: {mean}");
        }
        for g in [-0.999_999_94f32, 0.999_999_94] {
            assert!(henyey_greenstein(1.0, g).is_finite());
            assert!(henyey_greenstein(-1.0, g).is_finite());
        }
    }
    /// Numbers that look random and are the same on every platform.
    fn numbers(mut state: u64) -> impl FnMut() -> f32 {
        move || {
            state = state.wrapping_add(0x9E37_79B9_7F4A_7C15);
            let mut x = state;
            x = (x ^ (x >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
            x = (x ^ (x >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
            ((x ^ (x >> 31)) >> 40) as f32 / (1u64 << 24) as f32
        }
    }

    /// Grids that are mostly empty, with dense cells on both sides of the faces of blocks.
    fn sparse_grids() -> Vec<DensityGrid> {
        let shapes = [
            (Vec3::new(-1.0, -2.0, 0.5), 0.1, [35, 9, 41]),
            (Vec3::new(-4.8, 0.0, -4.8), 0.15, [64, 16, 64]),
            (Vec3::new(1e4, -3e3, 7e3), 0.3, [24, 24, 24]),
            (Vec3::ZERO, 1.0, [1, 1, 40]),
            (Vec3::splat(-0.7), 0.07, [17, 33, 8]),
        ];
        let mut grids = Vec::new();
        for (index, (origin, cell, dims)) in shapes.into_iter().enumerate() {
            let mut next = numbers(index as u64);
            let cells: usize = dims.iter().product();
            // Single cells, and cells next to the face between two blocks.
            for count in [1, 5, 40] {
                let mut data = vec![0.0; cells];
                for n in 0..count {
                    let at = dims.map(|d| {
                        let any = ((next() * d as f32) as usize).min(d - 1);
                        let face = (any / BLOCK * BLOCK + n % 2 * (BLOCK - 1)).min(d - 1);
                        if n % 3 == 0 {
                            face
                        } else {
                            any
                        }
                    });
                    data[at[0] + dims[0] * (at[1] + dims[1] * at[2])] = 0.1 + 20.0 * next();
                }
                grids.push(DensityGrid::new(origin, cell, dims, data).unwrap());
            }
        }
        grids
    }

    /// The same grid, walked sample by sample.
    fn dense(grid: &DensityGrid) -> DensityGrid {
        let dense = DensityGrid {
            blocks: OnceLock::new(),
            ..grid.clone()
        };
        let count = grid.dims.map(|d| d.div_ceil(BLOCK));
        let blocks = Blocks {
            count,
            full: vec![true; count.iter().product()],
            any_empty: false,
        };
        dense.blocks.set(blocks).unwrap();
        dense
    }

    /// Directions along the axes, along diagonals and at random.
    fn directions(seed: u64) -> Vec<Vec3> {
        let mut next = numbers(seed);
        let mut all = vec![
            Vec3::X,
            Vec3::Y,
            Vec3::Z,
            -Vec3::X,
            -Vec3::Y,
            -Vec3::Z,
            Vec3::ONE,
            Vec3::new(1.0, 0.0, -1.0),
            Vec3::new(1.0, 1e-6, 0.0),
        ];
        all.extend((0..40).map(|_| Vec3::new(next(), next(), next()) * 2.0 - 1.0));
        all
    }

    fn bits(grid: &DensityGrid) -> Vec<u32> {
        grid.data.iter().map(|v| v.to_bits()).collect()
    }

    #[test]
    fn empty_blocks_change_no_bit_of_an_optical_depth() {
        let backend = crate::backend::CpuRayonBackend;
        let mut sparse = 0;
        for (index, grid) in sparse_grids().iter().enumerate() {
            sparse += usize::from(grid.empty_space().is_some());
            let plain = dense(grid);
            for dir in directions(index as u64) {
                let walked = optical_depth(&plain, dir, |_| 0.0, &backend).unwrap();
                let skipped = optical_depth(grid, dir, |_| 0.0, &backend).unwrap();
                assert_eq!(bits(&walked), bits(&skipped), "grid {index}, {dir}");
                let walked = optical_depth_sweep(&plain, dir, |_| 0.0, &backend).unwrap();
                let skipped = optical_depth_sweep(grid, dir, |_| 0.0, &backend).unwrap();
                assert_eq!(bits(&walked), bits(&skipped), "sweep, grid {index}, {dir}");
            }
        }
        // The crowded small grids have no empty block; the others must.
        assert!(sparse >= 12, "{sparse}");
    }

    #[test]
    fn empty_blocks_change_no_bit_and_no_call_of_a_march() {
        let rig = LightingRig {
            sun_dir: Vec3::new(0.3, 0.8, -0.2).normalize(),
            sun_color: Vec3::new(3.0, 2.5, 2.0),
            sky_zenith: Vec3::new(0.2, 0.3, 0.6),
            sky_horizon: Vec3::new(0.6, 0.7, 0.8),
            ground_bounce: Vec3::new(0.3, 0.25, 0.2),
            fog_density: 0.0,
        };
        let mut lit = 0;
        for (index, grid) in sparse_grids().iter().enumerate() {
            let plain = dense(grid);
            let bounds = grid.bounds();
            let size = bounds.max - bounds.min;
            let mut next = numbers(100 + index as u64);
            let dirs = directions(200 + index as u64);
            for n in 0..6000 {
                let inside = bounds.min + Vec3::new(next(), next(), next()) * size;
                // Some rays run along the face of a block or through the centres of cells.
                let through = match n % 4 {
                    0 => {
                        let q = (inside - grid.origin) / grid.cell / BLOCK as f32;
                        grid.origin + (q.floor() * BLOCK as f32 + 0.5) * grid.cell
                    }
                    1 => {
                        let lit = grid.data.iter().position(|&v| v > 0.0).unwrap();
                        let [nx, ny, _] = grid.dims;
                        let at = Vec3::new(
                            (lit % nx) as f32,
                            (lit / nx % ny) as f32,
                            (lit / nx / ny) as f32,
                        );
                        grid.origin + (at + 0.5) * grid.cell
                    }
                    _ => inside,
                };
                let dir = dirs[n % dirs.len()].normalize();
                let back = if n % 5 == 0 {
                    0.0
                } else {
                    size.length() * next()
                };
                let ray = Ray {
                    origin: through - dir * back,
                    dir,
                };
                let step = grid.cell * [0.05, 0.5, 1.0, 3.7, 40.0][n % 5];
                let jitter = next() * 0.999;
                let t_max = if n % 3 == 0 {
                    back + size.length() * next()
                } else {
                    f32::INFINITY
                };
                let run = |density: &DensityGrid| {
                    let medium = Medium {
                        density,
                        to_sun: grid,
                        to_sky: None,
                        albedo: Vec3::new(0.9, 0.8, 0.7),
                        phase: 0.4,
                    };
                    let calls = std::cell::RefCell::new(Vec::new());
                    let detail = |p: Vec3, extinction: f32| {
                        calls
                            .borrow_mut()
                            .push([p.x, p.y, p.z, extinction].map(f32::to_bits));
                        extinction
                    };
                    let (light, through) = medium
                        .march(&ray, t_max, step, jitter, &rig, detail)
                        .unwrap();
                    let out = [light.x, light.y, light.z, through].map(f32::to_bits);
                    (out, calls.into_inner())
                };
                let walked = run(&plain);
                lit += usize::from(!walked.1.is_empty());
                assert_eq!(walked, run(grid), "grid {index}, ray {n}: {ray:?}");
            }
        }
        assert!(lit > 5000, "{lit}");
    }
}
