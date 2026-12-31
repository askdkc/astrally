//! Thin films of liquid that run, drain, level and gather on surfaces.
//!
//! A [Liquid] holds the properties of water, saliva, mucus or shampoo in SI units. A [Film]
//! covers a rectangular patch of skin, tile or glass with a layer of it. The patch has its
//! own frame: X points to the right, Y up along the surface and Z out of it. Gravity is a
//! vector in this frame, so the same film can hang on a wall, lie on a floor or cling to a
//! ceiling. [Film::step_with] takes the liquid that lands on the patch as a closure, and
//! [Film::sample] returns the thickness and slope that a scene needs to draw the film.
//!
//! The solver averages velocity over the depth of the film. Gravity, the weight of thicker
//! parts and surface tension drive it, and the drag of the wall holds it back:
//! - Slow films follow lubrication theory, such as the falling film of Nusselt (1916).
//! - Fast films keep their momentum, so water runs in waves and shoots past obstacles.
//! - Shear thins saliva, mucus and shampoo after the model of Ellis, for which the speed of
//!   a film has a closed form.
//!
//! The liquid wets the whole surface. There is no contact angle, so it does not bead, and
//! no elasticity, so it does not pull strings. Drops under a ceiling grow but never fall
//! off, and without surface tension they shrink to single cells. Slopes must be gentle for
//! the exact numbers, but steep edges stay stable.
//!
//! No cell loses more than it holds, and what leaves one cell enters the next, so volume is
//! conserved up to rounding. The solver uses only `+ - * /` and `sqrt`, which IEEE 754
//! rounds exactly, and chooses its substeps from maxima over all cells. Its output bits do
//! not depend on the thread count.

use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::{Mutex, RwLock};

use glam::{Vec2, Vec3};

use crate::backend::ComputeBackend;

/// Cells beyond each side edge. They repeat the edge, so inner loops need no branches.
const PAD: usize = 2;

/// Cells that keep one thread busy. With fewer, threads wait for each other for too long.
const SHARE: usize = 3072;

/// Blocks of rows per thread. When a thread is slow, others take over the last ones.
const BLOCKS: usize = 3;

/// Fewest rows in a block. The velocities between two blocks are computed for both.
const FEWEST_ROWS: usize = 4;

/// Highest share of a cell that a velocity may cross in one substep. A limited face holds
/// at most 1.5 times the thickness of its cell, so four faces cannot take more than all.
const COURANT: f32 = 1.0 / 6.0;

/// Substeps in one call before the solver gives up.
const MAX_SUBSTEPS: u32 = 1 << 16;

/// Properties of a liquid in SI units.
///
/// The presets are representative values for telling liquids apart, not measurements.
///
/// ```
/// use symplect3d::film::Liquid;
///
/// // Half a millimetre on a wall: water races, shampoo creeps.
/// let speed = |liquid: Liquid| liquid.film_speed(0.5e-3, 9.81);
/// assert!(speed(Liquid::WATER) > 1000.0 * speed(Liquid::SHAMPOO));
/// ```
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Liquid {
    /// Density in kg/m³.
    pub density: f32,
    /// Viscosity at rest in Pa·s.
    pub viscosity: f32,
    /// Viscosity in Pa·s under strong shear. Equal to `viscosity` for simple liquids.
    pub thinned_viscosity: f32,
    /// Shear stress in Pa that halves the viscosity, if `thinned_viscosity` is far lower.
    pub thinning_stress: f32,
    /// Surface tension in N/m.
    pub surface_tension: f32,
}

impl Liquid {
    /// Water of a warm shower, 38 °C.
    pub const WATER: Self = Self::simple(993.0, 0.68e-3, 0.070);
    /// Slightly thicker than water when it runs, much thicker at rest.
    pub const SALIVA: Self = Self {
        density: 1005.0,
        viscosity: 0.05,
        thinned_viscosity: 1.5e-3,
        thinning_stress: 0.05,
        surface_tension: 0.058,
    };
    /// Slime of a slug or a nose, which hardly moves until it is pushed.
    pub const MUCUS: Self = Self {
        density: 1010.0,
        viscosity: 20.0,
        thinned_viscosity: 0.01,
        thinning_stress: 8.0,
        surface_tension: 0.050,
    };
    /// Thick and slow, thinner when rubbed.
    pub const SHAMPOO: Self = Self {
        density: 1030.0,
        viscosity: 5.0,
        thinned_viscosity: 0.02,
        thinning_stress: 60.0,
        surface_tension: 0.033,
    };

    /// A liquid whose viscosity does not depend on shear, such as water, oil or honey.
    pub const fn simple(density: f32, viscosity: f32, surface_tension: f32) -> Self {
        Self {
            density,
            viscosity,
            thinned_viscosity: viscosity,
            thinning_stress: 1.0,
            surface_tension,
        }
    }

    /// Mean speed in m/s of a steady, even film that `acceleration` in m/s² pulls along the
    /// surface. This is the speed of Nusselt for simple liquids and of Ellis for others.
    pub fn film_speed(&self, thickness: f32, acceleration: f32) -> f32 {
        let stress = self.density * acceleration * thickness;
        stress * thickness / (3.0 * self.film_viscosity(stress * stress))
    }

    /// Viscosity of a simple liquid whose film would run at the same speed, for the square
    /// of the stress at the wall. The factor 3/5 averages the thinning over the depth.
    #[inline(always)]
    fn film_viscosity(&self, stress_squared: f32) -> f32 {
        let thinning = 0.6 / (self.thinning_stress * self.thinning_stress);
        self.thinned_viscosity
            + (self.viscosity - self.thinned_viscosity) / (1.0 + thinning * stress_squared)
    }

    fn validate(&self) -> Result<(), &'static str> {
        let positive = [self.density, self.viscosity, self.thinning_stress];
        let nonnegative = [self.thinned_viscosity, self.surface_tension];
        if positive.iter().all(|v| v.is_finite() && *v > 0.0)
            && nonnegative.iter().all(|v| v.is_finite() && *v >= 0.0)
            && self.thinned_viscosity <= self.viscosity
        {
            Ok(())
        } else {
            Err("liquid needs finite positive properties and must not thicken under shear")
        }
    }
}

/// Edges of a patch over which liquid runs off. The other edges are walls.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct Drains {
    pub left: bool,
    pub right: bool,
    pub bottom: bool,
    pub top: bool,
}

/// Duration and gravity of [Film::step_with]. The default is one frame at 30 fps on an
/// upright wall.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct FilmStep {
    /// Duration of the whole step in seconds.
    pub dt: f32,
    /// Gravity in m/s² in the frame of the patch. Z is negative on a floor and positive
    /// under a ceiling.
    pub gravity: Vec3,
}

impl Default for FilmStep {
    fn default() -> Self {
        Self {
            dt: 1.0 / 30.0,
            gravity: Vec3::NEG_Y * 9.81,
        }
    }
}

/// A layer of liquid on a grid of square cells. Row 0 lies at the bottom, and the origin of
/// the patch is its lower left corner.
///
/// ```
/// use symplect3d::backend::CpuRayonBackend;
/// use symplect3d::film::{Drains, Film, FilmStep, Liquid};
/// use symplect3d::glam::Vec2;
///
/// // A shower wets the upper part of a wall, 24 mm wide and 48 mm high.
/// let drains = Drains { bottom: true, ..Drains::default() };
/// let mut film = Film::new(Liquid::WATER, 24, 48, 1e-3, drains)?;
/// let spray = |p: Vec2| if p.y > 0.04 { 2e-3 } else { 0.0 };
/// for _ in 0..30 {
///     film.step_with(&CpuRayonBackend::new(), FilmStep::default(), spray)?;
/// }
/// // The water has reached the bottom and runs down at a good speed.
/// assert!(film.thickness(12, 0) > 0.05e-3);
/// assert!(film.velocity(12, 10).y < -0.05);
/// # Ok::<(), &'static str>(())
/// ```
#[derive(Debug, Clone)]
pub struct Film {
    liquid: Liquid,
    drains: Drains,
    columns: usize,
    rows: usize,
    cell: f32,
    /// Height of the surface below the film.
    relief: Vec<f32>,
    flow: Flow,
}

/// Padded rows of the thickness in the cells and of the velocities through their left and
/// lower faces. Both velocities have one row more than there are cells. The spare row of
/// `across` stays zero.
#[derive(Debug, Clone)]
struct Flow {
    thickness: Vec<f32>,
    across: Vec<f32>,
    along: Vec<f32>,
}

/// Rows of the fields of a [Flow], in the order of the constants below.
type Block<'a> = [&'a mut [f32]; 3];
const THICKNESS: usize = 0;
const ACROSS: usize = 1;
const ALONG: usize = 2;

impl Flow {
    /// Splits the fields into blocks of `size` entries. The last block takes the rest and the
    /// row that only the velocities have.
    fn split(&mut self, size: usize) -> Vec<RwLock<Block<'_>>> {
        let count = self.thickness.len().div_ceil(size);
        let mut rest = [
            &mut self.thickness[..],
            &mut self.across[..],
            &mut self.along[..],
        ];
        let mut blocks = Vec::with_capacity(count);
        for _ in 1..count {
            blocks.push(RwLock::new(rest.each_mut().map(|rest| {
                let (block, above) = std::mem::take(rest).split_at_mut(size);
                *rest = above;
                block
            })));
        }
        blocks.push(RwLock::new(rest));
        blocks
    }
}

/// Largest thickness and speed in a set of cells. Maxima do not depend on their order.
#[derive(Debug, Clone, Copy, Default)]
struct Peak {
    thickness: f32,
    speed: f32,
}

impl Peak {
    fn max(self, other: Self) -> Self {
        Self {
            thickness: larger(self.thickness, other.thickness),
            speed: larger(self.speed, other.speed),
        }
    }
}

impl Film {
    /// A dry patch of `columns` by `rows` cells of the size `cell` in m. Cells of 0.5 to
    /// 1 mm suit skin. The number of substeps grows with the square of their number per m.
    pub fn new(
        liquid: Liquid,
        columns: usize,
        rows: usize,
        cell: f32,
        drains: Drains,
    ) -> Result<Self, &'static str> {
        liquid.validate()?;
        if !(1..=8192).contains(&columns) || !(1..=8192).contains(&rows) {
            return Err("film needs 1 to 8192 columns and rows");
        }
        if !(1e-6..=1.0).contains(&cell) {
            return Err("film cells must measure between 1e-6 and 1 m");
        }
        let stride = columns + 2 * PAD;
        Ok(Self {
            liquid,
            drains,
            columns,
            rows,
            cell,
            relief: vec![0.0; rows * stride],
            flow: Flow {
                thickness: vec![0.0; rows * stride],
                across: vec![0.0; (rows + 1) * stride],
                along: vec![0.0; (rows + 1) * stride],
            },
        })
    }

    pub fn columns(&self) -> usize {
        self.columns
    }

    pub fn rows(&self) -> usize {
        self.rows
    }

    /// Edge length of a cell in m.
    pub fn cell(&self) -> f32 {
        self.cell
    }

    pub fn liquid(&self) -> &Liquid {
        &self.liquid
    }

    /// Center of a cell in the frame of the patch in m.
    pub fn center(&self, column: usize, row: usize) -> Vec2 {
        Vec2::new(column as f32 + 0.5, row as f32 + 0.5) * self.cell
    }

    /// Thickness of a cell in m.
    pub fn thickness(&self, column: usize, row: usize) -> f32 {
        self.flow.thickness[self.index(column, row)]
    }

    /// Velocity of a cell in m/s, averaged over the depth of the film.
    pub fn velocity(&self, column: usize, row: usize) -> Vec2 {
        let i = self.index(column, row);
        let Flow { across, along, .. } = &self.flow;
        Vec2::new(
            across[i] + across[i + 1],
            along[i] + along[i + self.stride()],
        ) * 0.5
    }

    /// Volume of the liquid in m³.
    pub fn volume(&self) -> f64 {
        let cells = self.flow.thickness.chunks_exact(self.stride());
        let sum: f64 = cells
            .flat_map(|row| &row[PAD..PAD + self.columns])
            .map(|&h| f64::from(h))
            .sum();
        sum * f64::from(self.cell) * f64::from(self.cell)
    }

    /// Sets the height in m of bumps and grooves below the film. It should vary smoothly
    /// from cell to cell.
    pub fn set_relief(&mut self, height: impl Fn(Vec2) -> f32) -> Result<(), &'static str> {
        let relief = self.tabulate(height).ok_or("film relief must be finite")?;
        self.relief = relief;
        Ok(())
    }

    /// Adds liquid at once. `thickness` returns the added thickness in m at a position. The
    /// new liquid takes on the velocity of the film.
    pub fn pour(&mut self, thickness: impl Fn(Vec2) -> f32) -> Result<(), &'static str> {
        let added = self.tabulate(thickness);
        let added = added.filter(|a| a.iter().all(|&h| h >= 0.0));
        let added = added.ok_or("poured thickness must be finite and nonnegative")?;
        for (h, more) in self.flow.thickness.iter_mut().zip(added) {
            *h += more;
        }
        Ok(())
    }

    /// Thickness in m and its slope at any position of the patch, for drawing. Quadratic
    /// B-splines blend three by three cells, so highlights do not show the grid. Positions
    /// outside continue the edge.
    pub fn sample(&self, position: Vec2) -> (f32, Vec2) {
        let (x, dx, column) = spline(position.x / self.cell, self.columns);
        let (y, dy, row) = spline(position.y / self.cell, self.rows);
        let (mut value, mut slope) = (0.0, Vec2::ZERO);
        for b in 0..3 {
            let r = (row + b).saturating_sub(1).min(self.rows - 1);
            // The padding repeats the first and the last cell of the row.
            let cells = &self.flow.thickness[self.index(column, r) - 1..][..3];
            let line = x[0] * cells[0] + x[1] * cells[1] + x[2] * cells[2];
            value += y[b] * line;
            slope.x += y[b] * (dx[0] * cells[0] + dx[1] * cells[1] + dx[2] * cells[2]);
            slope.y += dy[b] * line;
        }
        (value, slope / self.cell)
    }

    /// FNV-1a hash of the raw state bits, for reproducibility checks.
    pub fn state_hash(&self) -> u64 {
        let Flow {
            thickness,
            across,
            along,
        } = &self.flow;
        [thickness, across, along]
            .into_iter()
            .flatten()
            .flat_map(|v| v.to_bits().to_le_bytes())
            .fold(0xcbf2_9ce4_8422_2325, |hash, byte| {
                (hash ^ u64::from(byte)).wrapping_mul(0x100_0000_01b3)
            })
    }

    /// The thickness in m and the velocities through the left and lower faces of the cells in
    /// m/s, in the order of [Film::state_hash]. [Film::set_state] takes them back. They are
    /// the buffers of the solver, with cells around the grid, so store them whole and read
    /// single cells with [Film::thickness] and [Film::velocity]. Their layout may change
    /// between versions.
    pub fn state(&self) -> [&[f32]; 3] {
        let Flow {
            thickness,
            across,
            along,
        } = &self.flow;
        [thickness, across, along]
    }

    /// Restores what [Film::state] returned, so that the film resumes with the same bits.
    /// The film needs the same size and drains as the saved one. Liquid, cell size and
    /// relief are not part of the state, so set them as before.
    ///
    /// Rejects wrong lengths, values that are not finite, negative thickness, flow through a
    /// wall and cells around the grid that do not match it. The film stays unchanged then.
    ///
    /// ```
    /// use symplect3d::film::{Drains, Film, Liquid};
    ///
    /// let mut film = Film::new(Liquid::WATER, 8, 8, 1e-3, Drains::default())?;
    /// film.pour(|p| p.x)?;
    /// let saved = film.state().map(<[f32]>::to_vec);
    ///
    /// let mut resumed = Film::new(Liquid::WATER, 8, 8, 1e-3, Drains::default())?;
    /// resumed.set_state([&saved[0], &saved[1], &saved[2]])?;
    /// assert_eq!(resumed.state_hash(), film.state_hash());
    /// # Ok::<(), &'static str>(())
    /// ```
    pub fn set_state(&mut self, state: [&[f32]; 3]) -> Result<(), &'static str> {
        if state.map(<[f32]>::len) != self.state().map(<[f32]>::len) {
            return Err("film state does not fit the grid");
        }
        if !state.into_iter().flatten().all(|v| v.is_finite()) {
            return Err("film state must be finite");
        }
        let [thickness, across, along] = state;
        if thickness.iter().any(|&h| h < 0.0) {
            return Err("film thickness must be nonnegative");
        }
        if !self.keeps_walls(thickness, across, along) {
            return Err("film state does not match the walls and edges of the patch");
        }
        self.flow.thickness.copy_from_slice(thickness);
        self.flow.across.copy_from_slice(across);
        self.flow.along.copy_from_slice(along);
        Ok(())
    }

    /// Advances the film by `step.dt`, in as many substeps as it needs to stay stable.
    ///
    /// `source` returns how fast liquid lands on the surface, as thickness per time in m/s.
    /// Negative values dry the film. New liquid takes on the velocity of the film. The
    /// closure is sampled once per cell per step and must be pure to keep the result
    /// reproducible. A shower of 9 litres per minute on 0.1 m² brings 1.5 mm/s.
    ///
    /// The state stays unchanged if the input is invalid, a result is not finite, or the
    /// step would take more than 65,536 substeps.
    pub fn step_with<B, S>(
        &mut self,
        backend: &B,
        step: FilmStep,
        source: S,
    ) -> Result<(), &'static str>
    where
        B: ComputeBackend + ?Sized,
        S: Fn(Vec2) -> f32 + Send + Sync,
    {
        if !step.dt.is_finite() || step.dt < 0.0 || !step.gravity.is_finite() {
            return Err("dt and gravity must be finite, and dt nonnegative");
        }
        if step.dt == 0.0 {
            return Ok(());
        }
        let solver = Solver::new(self, step.gravity);
        let mut flow = self.flow.clone();
        // The outer launch moves all the work onto a worker thread, where further launches
        // cost much less. Rayon runs a launch with a single item on the calling thread, so an
        // empty second item goes along.
        backend.try_for_each_mut(&mut [Some(&mut flow), None], |_, flow| {
            let Some(flow) = flow else { return Ok(()) };
            let mut rate = vec![0.0; self.relief.len()];
            let mut rows: Vec<_> = rate.chunks_exact_mut(self.stride()).collect();
            backend.try_for_each_mut(&mut rows, |row, cells| {
                for (column, cell) in cells[PAD..PAD + self.columns].iter_mut().enumerate() {
                    *cell = source(self.center(column, row));
                    if !cell.is_finite() {
                        return Err("non-finite film source");
                    }
                }
                Ok(())
            })?;
            solver.advance(backend, step.dt, &rate, flow)
        })?;
        self.flow = flow;
        Ok(())
    }

    fn stride(&self) -> usize {
        self.columns + 2 * PAD
    }

    fn index(&self, column: usize, row: usize) -> usize {
        assert!(column < self.columns && row < self.rows, "no such cell");
        row * self.stride() + PAD + column
    }

    /// Whether padded buffers of the right length are what the solver writes: the padding
    /// repeats the edge cells, and liquid crosses an outer edge only outward through a drain.
    fn keeps_walls(&self, thickness: &[f32], across: &[f32], along: &[f32]) -> bool {
        let (stride, n, drains) = (self.stride(), self.columns, self.drains);
        let same = |cells: &[f32], edge: f32| cells.iter().all(|v| v.to_bits() == edge.to_bits());
        let padded =
            |row: &[f32]| same(&row[..PAD], row[PAD]) && same(&row[PAD + n..], row[PAD + n - 1]);
        // Velocity through a wall or a drain, where `out` is positive for flow that leaves.
        let edge = |out: f32, open: bool| out == 0.0 || (open && out > 0.0);
        let columns = across.chunks_exact(stride).enumerate().all(|(j, row)| {
            if j == self.rows {
                // The spare row, which the solver never writes.
                return same(row, 0.0);
            }
            let (left, right) = (row[PAD], row[PAD + n]);
            edge(-left, drains.left)
                && edge(right, drains.right)
                && same(&row[..PAD], left)
                && same(&row[PAD + n..], right)
        });
        let rows = along.chunks_exact(stride).enumerate().all(|(j, row)| {
            let cells = &row[PAD..PAD + n];
            padded(row)
                && (j > 0 || cells.iter().all(|&v| edge(-v, drains.bottom)))
                && (j < self.rows || cells.iter().all(|&v| edge(v, drains.top)))
        });
        thickness.chunks_exact(stride).all(padded) && columns && rows
    }

    /// Padded table of a function of the position, or nothing if a value is not finite.
    fn tabulate(&self, value: impl Fn(Vec2) -> f32) -> Option<Vec<f32>> {
        let mut table = vec![0.0; self.relief.len()];
        for (row, cells) in table.chunks_exact_mut(self.stride()).enumerate() {
            for (column, cell) in cells[PAD..PAD + self.columns].iter_mut().enumerate() {
                *cell = value(self.center(column, row));
            }
            extend(cells);
        }
        table.iter().all(|v| v.is_finite()).then_some(table)
    }
}

/// Weights of three cells and their derivatives for a position in units of cells, and the
/// middle one of the cells.
#[inline]
fn spline(x: f32, cells: usize) -> ([f32; 3], [f32; 3], usize) {
    // False for NaN, which counts as the first edge.
    let x = if x > 0.0 { x.min(cells as f32) } else { 0.0 };
    let middle = (x as usize).min(cells - 1);
    let t = x - middle as f32;
    let (a, b) = (1.0 - t, t);
    let ends = [0.5 * a * a, 0.5 * b * b];
    (
        [ends[0], 1.0 - ends[0] - ends[1], ends[1]],
        [-a, a - b, b],
        middle,
    )
}

/// Repeats the first and last cell of a row in its padding.
#[inline]
fn extend(row: &mut [f32]) {
    let end = row.len() - PAD;
    let (first, last) = (row[PAD], row[end - 1]);
    row[..PAD].fill(first);
    row[end..].fill(last);
}

/// Highest magnitude. Eight independent lanes let the compiler use vector instructions, and
/// the order of a maximum does not matter. Ignores NaN.
#[inline]
fn highest(values: &[f32]) -> f32 {
    let mut lanes = [0.0_f32; 8];
    let chunks = values.chunks_exact(8);
    let rest = chunks.remainder();
    for chunk in chunks {
        for (lane, v) in lanes.iter_mut().zip(chunk) {
            *lane = larger(*lane, v.abs());
        }
    }
    let rest = rest.iter().fold(0.0, |a, v| larger(a, v.abs()));
    lanes.into_iter().fold(rest, larger)
}

/// The larger value. Ignores NaN in `b`, and compiles to one instruction.
#[inline(always)]
fn larger(a: f32, b: f32) -> f32 {
    if b > a {
        b
    } else {
        a
    }
}

/// Limits a magnitude. Unlike `f32::clamp` it does not check the limit, because a loop that
/// can panic gets no vector instructions. Keeps NaN.
#[inline(always)]
fn capped(v: f32, most: f32) -> f32 {
    let v = if v < -most { -most } else { v };
    if v > most {
        most
    } else {
        v
    }
}

/// Slope between two differences that never overshoots a neighbour.
#[inline(always)]
fn limited(a: f32, b: f32) -> f32 {
    let smaller = if a.abs() < b.abs() { a } else { b };
    if a * b > 0.0 {
        smaller
    } else {
        0.0
    }
}

/// Liquid that crosses each face of a row, from four cells in a line around every face.
#[inline(always)]
fn fluxes(speeds: &[f32], cells: [&[f32]; 4], out: &mut [f32]) {
    let n = out.len();
    let speeds = &speeds[..n];
    let [a, b, c, d] = cells.map(|row| &row[..n]);
    for i in 0..n {
        out[i] = flux(speeds[i], [a[i], b[i], c[i], d[i]]);
    }
}

/// Liquid that crosses a face at the speed `v`.
#[inline(always)]
fn flux(v: f32, [a, b, c, d]: [f32; 4]) -> f32 {
    let before = b + 0.5 * limited(b - a, c - b);
    let behind = c - 0.5 * limited(c - b, d - c);
    v * if v > 0.0 { before } else { behind }
}

/// Everything around a row of faces that [Solver::push] reads. "Low" is left or below, and
/// "high" is right or above. All slices have one entry per face.
struct Faces<'a> {
    /// Thickness of the low and the high cell.
    thickness: [&'a [f32]; 2],
    /// Pressure of the low and the high cell.
    pressure: [&'a [f32]; 2],
    /// Pressure beside both cells, on the low side and then on the high side.
    beside: [&'a [f32]; 4],
    /// Velocity through the faces, and through the low and the high face in line.
    velocity: [&'a [f32]; 3],
    /// Velocity through the parallel faces on the low and on the high side.
    parallel: [&'a [f32]; 2],
    /// Velocity through the four nearest faces of the other direction.
    crossing: [&'a [f32]; 4],
    /// Gravity through the faces and along them.
    gravity: [f32; 2],
}

struct Solver<'a> {
    film: &'a Film,
    gravity: Vec3,
    /// Surface tension over density.
    tension: f32,
    /// Square of the highest frequency on the grid per thickness of the film.
    stiffness: f32,
    /// Whether shear thins the liquid.
    thins: bool,
}

/// Progress through the substeps of a step.
struct Plan {
    /// Substeps before the current one, and the time that is left from its start in s.
    taken: u32,
    left: f32,
    /// Length of the current substep in s, and how many of these fill the time that is left.
    dt: f32,
    count: f32,
}

impl<'a> Solver<'a> {
    fn new(film: &'a Film, gravity: Vec3) -> Self {
        let liquid = &film.liquid;
        let tension = liquid.surface_tension / liquid.density;
        let waves = 8.0 / (film.cell * film.cell);
        // Where shear thins the liquid, its flow grows up to three times as fast as the force.
        let thins = liquid.viscosity > liquid.thinned_viscosity;
        let gain = if thins { 3.0 } else { 1.0 };
        Self {
            film,
            gravity,
            tension,
            stiffness: gain * waves * (gravity.z.abs() + waves * tension),
            thins,
        }
    }

    /// A padded row of a table with an entry for each cell. Beyond the grid the edge repeats.
    #[inline(always)]
    fn row<'b>(&self, table: &'b [f32], row: isize) -> &'b [f32] {
        let stride = self.film.stride();
        let row = row.clamp(0, self.film.rows as isize - 1) as usize;
        &table[row * stride..][..stride]
    }

    fn peak(&self, flow: &Flow) -> Peak {
        Peak {
            thickness: highest(&flow.thickness),
            speed: larger(highest(&flow.across), highest(&flow.along)),
        }
    }

    /// Advances the flow by `duration`. `rate` is the thickness that lands per second.
    fn advance<B: ComputeBackend + ?Sized>(
        &self,
        backend: &B,
        duration: f32,
        rate: &[f32],
        now: &mut Flow,
    ) -> Result<(), &'static str> {
        let Film { columns, rows, .. } = *self.film;
        let stride = self.film.stride();
        let threads = backend.capabilities().worker_threads;
        let team = (columns * rows).div_ceil(SHARE).min(threads).max(1);
        let blocks = if team == 1 { 1 } else { team * BLOCKS };
        let size = rows.div_ceil(blocks).max(FEWEST_ROWS) * stride;

        // Liquid that lands during the step makes the film thicker and its waves faster.
        let landing = rate.iter().fold(0.0, |a, &b| larger(a, b));
        let plan = RwLock::new(self.plan(0, duration, self.peak(now), landing)?);
        let mut next = now.clone();
        // Slow films move less per substep than the last digit of their thickness. The sum
        // of the changes is small enough to keep them.
        let mut change = vec![0.0; rate.len()];
        {
            let flows = [now.split(size), next.split(size)];
            let changes = change.chunks_mut(size);
            let changes: Vec<_> = changes
                .map(|change| Mutex::new((change, Peak::default())))
                .collect();
            let blocks = changes.len();
            let team = team.min(blocks);
            let rounds = Rounds::new(blocks);
            // Rayon needs longer to wake its threads than they need for a substep. So one
            // launch keeps a few of them for all substeps.
            let mut lines = vec![vec![0.0; LINES * stride]; team];
            backend.try_for_each_mut(&mut lines, |member, lines| {
                let advance_block = |substep: usize, block: usize| {
                    let (from, to) = (&flows[substep % 2], &flows[1 - substep % 2]);
                    let around = [block.checked_sub(1), Some(block), Some(block + 1)]
                        .map(|block| Some(from.get(block?)?.read().unwrap()));
                    let near = Near {
                        blocks: around.each_ref().map(|block| {
                            let fields = block.as_ref().map(|block| block.each_ref());
                            fields.map_or([&[][..]; 3], |fields| fields.map(|field| &**field))
                        }),
                        first: block * size,
                        size,
                        rows,
                        stride,
                    };
                    let dt = plan.read().unwrap().dt;
                    let mut next = to[block].write().unwrap();
                    let mut change = changes[block].lock().unwrap();
                    let (change, peak) = &mut *change;
                    *peak = self.sweep(dt, &near, rate, &mut next, change, lines);
                };
                let next_substep = || {
                    let mut plan = plan.write().unwrap();
                    let Plan {
                        taken,
                        left,
                        dt,
                        count,
                    } = *plan;
                    if count == 1.0 {
                        return Ok(false);
                    }
                    let peaks = changes.iter().map(|change| change.lock().unwrap().1);
                    let peak = peaks.fold(Peak::default(), Peak::max);
                    *plan = self.plan(taken + 1, left - dt, peak, landing)?;
                    Ok(true)
                };
                rounds.help(member * blocks / team, advance_block, next_substep)
            })?;
        }
        if plan.into_inner().unwrap().taken % 2 == 0 {
            std::mem::swap(now, &mut next);
        }
        let state = [&now.thickness, &now.across, &now.along];
        if state.into_iter().flatten().all(|v| v.is_finite()) {
            Ok(())
        } else {
            Err("non-finite film update")
        }
    }

    /// Splits the time that is left into substeps that are stable for the maxima of the flow.
    fn plan(&self, taken: u32, left: f32, peak: Peak, landing: f32) -> Result<Plan, &'static str> {
        let count = (left / self.stable_step(peak, landing)).ceil().max(1.0);
        if count > (MAX_SUBSTEPS - taken) as f32 {
            return Err("film needs too many substeps, so use larger cells or a shorter step");
        }
        let dt = left / count;
        Ok(Plan {
            taken,
            left,
            dt,
            count,
        })
    }

    /// Longest substep that keeps waves stable and leaves room below the Courant limit for
    /// liquid that starts to fall. Waves would become unstable at 2 over their frequency.
    fn stable_step(&self, peak: Peak, landing: f32) -> f32 {
        let cell = self.film.cell;
        let pull = self.gravity.length();
        let thickness = |dt: f32| peak.thickness + landing * dt.min(1.0);
        // Within a substep a film at rest gains less than the speed of a fall through one
        // cell, and less than its final speed.
        let fall = (pull * cell).sqrt();
        let start = fall.min(self.film.liquid.film_speed(thickness(cell / fall), pull));
        let run = 0.9 * COURANT * cell / (peak.speed + start);
        run.min(1.2 / (self.stiffness * thickness(run)).sqrt())
    }

    /// Advances a block of rows by one substep: the velocities, and then the thickness with
    /// what they carry and what lands. `change` is the difference from the start of the step.
    /// Returns the maxima.
    ///
    /// A single pass keeps the rows in the cache.
    fn sweep(
        &self,
        dt: f32,
        now: &Near,
        rate: &[f32],
        next: &mut Block,
        change: &mut [f32],
        lines: &mut [f32],
    ) -> Peak {
        let stride = self.film.stride();
        let n = self.film.columns;
        let share = dt / self.film.cell;
        let start = &self.film.flow.thickness[..];
        let mut lines = lines.chunks_exact_mut(stride);
        // Pressure in three rows, flux through the left, lower and upper faces of a row, and
        // the velocity through the upper faces of the block.
        let [mut below, mut here, mut above, side, mut low, mut high, border]: [_; LINES] =
            std::array::from_fn(|_| lines.next().unwrap());
        // Flux through the lower faces of row j.
        let climb = |j: isize, along: &[f32], out: &mut [f32]| {
            let cells = [-2, -1, 0, 1].map(|dj| part(now.row(THICKNESS, j + dj), 0, n));
            fluxes(part(along, 0, n), cells, &mut out[..n]);
        };

        let first = (now.first / stride) as isize;
        let [thickness, across, along] = next;
        // The upper faces belong to the next block, if there is one.
        let mut along = along.chunks_exact_mut(stride).chain([border]);
        self.weigh(now, first - 1, below);
        self.weigh(now, first, here);
        let lower = along.next().unwrap();
        let mut peak = Peak {
            speed: self.push_along(dt, now, first, [below, here], lower),
            ..Peak::default()
        };
        climb(first, lower, low);
        let rows = thickness.chunks_exact_mut(stride);
        let rows = rows.zip(change.chunks_exact_mut(stride));
        let faces = across.chunks_exact_mut(stride).zip(along);
        for (j, ((out, change), (across, along))) in (first..).zip(rows.zip(faces)) {
            self.weigh(now, j + 1, above);
            let speeds = [
                self.push_across(dt, now, j, [below, here, above], across),
                self.push_along(dt, now, j + 1, [here, above], along),
            ];
            peak.speed = speeds.into_iter().fold(peak.speed, larger);
            climb(j + 1, along, high);
            let cells = [-2, -1, 0, 1].map(|di| part(now.row(THICKNESS, j), di, n + 1));
            fluxes(part(across, 0, n + 1), cells, &mut side[..=n]);

            let (left, right) = (&side[..n], &side[1..][..n]);
            let (low_side, high_side) = (&low[..n], &high[..n]);
            let (start, rate) = (
                part(self.row(start, j), 0, n),
                part(self.row(rate, j), 0, n),
            );
            let (cells, change) = (&mut out[PAD..PAD + n], &mut change[PAD..PAD + n]);
            for i in 0..n {
                let gain = (left[i] - right[i]) + (low_side[i] - high_side[i]);
                let sum = change[i] + (share * gain + dt * rate[i]);
                // Keeps NaN, which ends the step with an error.
                let sum = if sum < -start[i] { -start[i] } else { sum };
                change[i] = sum;
                cells[i] = start[i] + sum;
            }
            peak.thickness = larger(peak.thickness, highest(cells));
            extend(out);
            std::mem::swap(&mut low, &mut high);
            (below, here, above) = (here, above, below);
        }
        peak
    }

    /// Pressure over density in a row from the weight and the curvature of the surface.
    fn weigh(&self, now: &Near, row: isize, out: &mut [f32]) {
        let n = self.film.columns;
        let curve = self.tension / (self.film.cell * self.film.cell);
        let row = row.clamp(0, self.film.rows as isize - 1);
        let [below, here, above] = [-1, 0, 1].map(|dj| {
            let relief = self.row(&self.film.relief, row + dj);
            [now.row(THICKNESS, row + dj), relief]
        });
        let [c, w, e, s, m] = [(here, 0), (here, -1), (here, 1), (below, 0), (above, 0)]
            .map(|(rows, di)| rows.map(|row| part(row, di, n)));
        let cells = &mut out[PAD..PAD + n];
        for i in 0..n {
            let at = |[h, relief]: [&[f32]; 2]| h[i] + relief[i];
            let here = at(c);
            let around = (at(w) + at(e)) + (at(s) + at(m));
            cells[i] = -self.gravity.z * here - curve * (around - 4.0 * here);
        }
        extend(out);
    }

    /// New velocities through the left faces of row `j`. `pressure` holds the row below it,
    /// the row itself and the one above. Returns the highest velocity.
    fn push_across(
        &self,
        dt: f32,
        now: &Near,
        j: isize,
        pressure: [&[f32]; 3],
        out: &mut [f32],
    ) -> f32 {
        let n = self.film.columns;
        let drains = self.film.drains;
        let Vec3 { x: gx, y: gy, .. } = self.gravity;
        let h = now.row(THICKNESS, j);
        let [p_below, p, p_above] = pressure;
        let [u_below, u, u_above] = [-1, 0, 1].map(|dj| now.row(ACROSS, j + dj));
        let [v, v_above] = [0, 1].map(|dj| now.row(ALONG, j + dj));
        let at = |row, di| part(row, di, n + 1);
        let faces = Faces {
            thickness: [at(h, -1), at(h, 0)],
            pressure: [at(p, -1), at(p, 0)],
            beside: [
                at(p_below, -1),
                at(p_below, 0),
                at(p_above, -1),
                at(p_above, 0),
            ],
            velocity: [at(u, 0), at(u, -1), at(u, 1)],
            parallel: [at(u_below, 0), at(u_above, 0)],
            crossing: [at(v, -1), at(v, 0), at(v_above, -1), at(v_above, 0)],
            gravity: [gx, gy],
        };
        let through = &mut out[PAD..=PAD + n];
        self.push(dt, &faces, through);
        let peak = highest(through);
        let left = if drains.left { out[PAD].min(0.0) } else { 0.0 };
        let right = if drains.right {
            out[PAD + n].max(0.0)
        } else {
            0.0
        };
        out[..=PAD].fill(left);
        out[PAD + n..].fill(right);
        peak
    }

    /// New velocities through the lower faces of row `j`. `pressure` holds the row below them
    /// and the one above. Returns the highest velocity.
    fn push_along(
        &self,
        dt: f32,
        now: &Near,
        j: isize,
        pressure: [&[f32]; 2],
        out: &mut [f32],
    ) -> f32 {
        let n = self.film.columns;
        let drains = self.film.drains;
        let Vec3 { x: gx, y: gy, .. } = self.gravity;
        let [p_below, p_above] = pressure;
        let [h_below, h_above] = [-1, 0].map(|dj| now.row(THICKNESS, j + dj));
        let [u_below, u_above] = [-1, 0].map(|dj| now.row(ACROSS, j + dj));
        let [v_below, v, v_above] = [-1, 0, 1].map(|dj| now.row(ALONG, j + dj));
        let at = |row, di| part(row, di, n);
        let faces = Faces {
            thickness: [at(h_below, 0), at(h_above, 0)],
            pressure: [at(p_below, 0), at(p_above, 0)],
            beside: [
                at(p_below, -1),
                at(p_above, -1),
                at(p_below, 1),
                at(p_above, 1),
            ],
            velocity: [at(v, 0), at(v_below, 0), at(v_above, 0)],
            parallel: [at(v, -1), at(v, 1)],
            crossing: [
                at(u_below, 0),
                at(u_below, 1),
                at(u_above, 0),
                at(u_above, 1),
            ],
            gravity: [gy, gx],
        };
        let through = &mut out[PAD..PAD + n];
        self.push(dt, &faces, through);
        let peak = highest(through);
        for v in through {
            if j == 0 {
                *v = if drains.bottom { v.min(0.0) } else { 0.0 };
            } else if j as usize == self.film.rows {
                *v = if drains.top { v.max(0.0) } else { 0.0 };
            }
        }
        extend(out);
        peak
    }

    /// Advances the velocities through a row of faces. The drag of the wall is implicit, so
    /// thin and viscous films need no shorter substeps.
    #[inline(always)]
    fn push(&self, dt: f32, faces: &Faces, out: &mut [f32]) {
        // The compiler builds one loop for each kind, so water skips the thinning.
        if self.thins {
            self.push_as::<true>(dt, faces, out);
        } else {
            self.push_as::<false>(dt, faces, out);
        }
    }

    #[inline(always)]
    fn push_as<const THINS: bool>(&self, dt: f32, faces: &Faces, out: &mut [f32]) {
        let n = out.len();
        let liquid = &self.film.liquid;
        let per_cell = 1.0 / self.film.cell;
        let fastest = COURANT * self.film.cell / dt;
        let drag = 3.0 * dt / liquid.density;
        let [low, high] = faces.thickness.map(|s| &s[..n]);
        let [p_low, p_high] = faces.pressure.map(|s| &s[..n]);
        let beside = faces.beside.map(|s| &s[..n]);
        let [here, back, ahead] = faces.velocity.map(|s| &s[..n]);
        let [below, above] = faces.parallel.map(|s| &s[..n]);
        let crossing = faces.crossing.map(|s| &s[..n]);
        for i in 0..n {
            let depth = 0.5 * (low[i] + high[i]);
            let force = faces.gravity[0] - (p_high[i] - p_low[i]) * per_cell;
            let viscosity = if THINS {
                let sides = (beside[2][i] + beside[3][i]) - (beside[0][i] + beside[1][i]);
                let side_force = faces.gravity[1] - 0.25 * sides * per_cell;
                let stress = liquid.density * depth;
                let forces = force * force + side_force * side_force;
                liquid.film_viscosity(stress * stress * forces)
            } else {
                liquid.viscosity
            };

            // Upwind differences carry the momentum along. Both sides are read before the
            // choice, because a load in a branch would rule out vector instructions.
            let v = here[i];
            let cross =
                0.25 * ((crossing[0][i] + crossing[1][i]) + (crossing[2][i] + crossing[3][i]));
            let (back, ahead, below, above) = (back[i], ahead[i], below[i], above[i]);
            let ahead = if v > 0.0 { v - back } else { ahead - v };
            let aside = if cross > 0.0 { v - below } else { above - v };
            let carried = (v * ahead + cross * aside) * per_cell;

            let square = depth * depth;
            let pushed = v + dt * (force - carried);
            let v = square * pushed / (square + drag * viscosity);
            out[i] = capped(v, fastest);
        }
    }
}

/// Rows of memory that [Solver::sweep] needs besides the state.
const LINES: usize = 7;

/// The rows of a flow in and around a block.
struct Near<'a> {
    /// Fields of the block below, of the block itself and of the one above. Those beyond the
    /// grid are empty.
    blocks: [[&'a [f32]; 3]; 3],
    /// First entry of the block, and entries in every block but the last.
    first: usize,
    size: usize,
    /// Rows of cells in the grid, and entries per row.
    rows: usize,
    stride: usize,
}

impl Near<'_> {
    /// A padded row of a field, with rows clamped to the grid.
    #[inline(always)]
    fn row(&self, field: usize, row: isize) -> &[f32] {
        let last = self.rows - usize::from(field != ALONG);
        // Counts from the start of the block below, which lies one size before this one.
        let entry = row.clamp(0, last as isize) as usize * self.stride + self.size - self.first;
        let [below, block, above] = self.blocks.each_ref().map(|fields| fields[field]);
        let rows = if entry < self.size {
            &below[entry..]
        } else if entry - self.size < block.len() {
            &block[entry - self.size..]
        } else {
            &above[entry - 2 * self.size..]
        };
        &rows[..self.stride]
    }
}

/// The entries of a padded row from the given column on.
#[inline(always)]
fn part(row: &[f32], first: isize, count: usize) -> &[f32] {
    &row[(PAD as isize + first) as usize..][..count]
}

/// Hands out blocks of work in rounds. A round starts when all blocks of the one before are
/// finished.
///
/// Every thread begins with blocks of its own, which it knows from the last round, and then
/// takes over those that the others have not reached. Any number of threads can help and may
/// come late. One alone finishes all rounds.
struct Rounds {
    /// How many rounds have started each block.
    started: Vec<AtomicUsize>,
    /// Blocks finished in all rounds so far.
    finished: AtomicUsize,
    /// The current round, or [Rounds::OVER].
    current: AtomicUsize,
}

impl Rounds {
    const OVER: usize = usize::MAX;

    fn new(blocks: usize) -> Self {
        Self {
            started: (0..blocks).map(|_| AtomicUsize::new(0)).collect(),
            finished: AtomicUsize::new(0),
            current: AtomicUsize::new(0),
        }
    }

    /// Works until the rounds are over, from block `first` on in each of them. `work` takes a
    /// round and a block. One thread calls `proceed` at the end of each round, which returns
    /// whether another one follows.
    fn help<E>(
        &self,
        first: usize,
        mut work: impl FnMut(usize, usize),
        proceed: impl Fn() -> Result<bool, E>,
    ) -> Result<(), E> {
        /// Ends the rounds when the first thread leaves, even if it panics. Otherwise the
        /// others would wait for it forever.
        struct Leave<'a>(&'a AtomicUsize);
        impl Drop for Leave<'_> {
            fn drop(&mut self) {
                self.0.store(Rounds::OVER, Ordering::Release);
            }
        }
        let _leave = Leave(&self.current);
        let blocks = self.started.len();
        let mut round = 0;
        while let Some(current) = self.wait_for(round) {
            round = current;
            for block in (first..blocks).chain(0..first) {
                if !self.start(round, block) {
                    continue;
                }
                work(round, block);
                if self.finished.fetch_add(1, Ordering::AcqRel) + 1 == (round + 1) * blocks {
                    if !proceed()? {
                        return Ok(());
                    }
                    self.current.store(round + 1, Ordering::Release);
                }
            }
            round += 1;
        }
        Ok(())
    }

    /// Claims a block of a round, unless another thread has done so.
    fn start(&self, round: usize, block: usize) -> bool {
        let started = &self.started[block];
        let claim =
            || started.compare_exchange(round, round + 1, Ordering::Relaxed, Ordering::Relaxed);
        started.load(Ordering::Relaxed) == round && claim().is_ok()
    }

    /// Waits until the given round or a later one starts, and returns it unless all are over.
    fn wait_for(&self, round: usize) -> Option<usize> {
        // Rounds are much shorter than the time that the system needs to wake a thread, so
        // threads stay awake. They let others run if there are more of them than cores.
        let mut tries = 0;
        loop {
            let current = self.current.load(Ordering::Acquire);
            if current >= round {
                return (current != Self::OVER).then_some(current);
            }
            if tries < 100 {
                tries += 1;
                std::hint::spin_loop();
            } else {
                std::thread::yield_now();
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::backend::CpuRayonBackend;
    use std::f32::consts::PI;

    const DOWN: Vec3 = Vec3::new(0.0, -9.81, 0.0);
    /// About as thick as glycerol, so inertia hardly matters.
    const SYRUP: Liquid = Liquid::simple(1200.0, 1.2, 0.0);

    fn run(film: &mut Film, gravity: Vec3, seconds: f32) {
        let step = FilmStep {
            dt: seconds,
            gravity,
        };
        film.step_with(&CpuRayonBackend, step, |_| 0.0).unwrap();
    }

    fn close(actual: f32, expected: f32, tolerance: f32) {
        let error = (actual / expected - 1.0).abs();
        assert!(
            error <= tolerance,
            "{actual} is {error} away from {expected}"
        );
    }

    #[test]
    fn even_films_fall_at_the_speeds_of_nusselt_and_ellis() {
        // Pulled along the diagonal, so the drag must not favour an axis.
        let pull = Vec3::new(9.81, -9.81, 0.0) / 2.0_f32.sqrt();
        let ellis = Liquid {
            thinned_viscosity: 0.0,
            ..Liquid::SHAMPOO
        };
        for (liquid, h) in [(SYRUP, 1e-3), (ellis, 4e-3), (Liquid::MUCUS, 2e-3)] {
            let mut film = Film::new(liquid, 48, 48, 2e-3, Drains::default()).unwrap();
            film.pour(|_| h).unwrap();
            for _ in 0..3 {
                run(&mut film, pull, 0.02);
            }
            let speed = film.velocity(24, 24).length();
            close(speed, liquid.film_speed(h, 9.81), 1e-3);
        }
        close(SYRUP.film_speed(1e-3, 9.81), 1200.0 * 9.81e-6 / 3.6, 1e-5);
        // Integral of the Ellis profile over the depth, by the midpoint rule.
        let stress = ellis.density * 9.81 * 4e-3;
        let profile = |s: f32| s * s * stress * (1.0 + (s * stress / 60.0).powi(2)) / 5.0;
        let mean = (0..1000).map(|k| profile((k as f32 + 0.5) / 1000.0));
        close(ellis.film_speed(4e-3, 9.81), mean.sum::<f32>() * 4e-6, 1e-3);
    }

    #[test]
    fn a_draining_wall_follows_jeffreys() {
        let drains = Drains {
            bottom: true,
            ..Drains::default()
        };
        let mut film = Film::new(SYRUP, 1, 200, 1e-3, drains).unwrap();
        film.pour(|_| 3e-3).unwrap();
        run(&mut film, DOWN, 20.0);
        // h = sqrt(nu x / (g t)), with x measured down from the top.
        for row in [20, 100, 160] {
            let x = 0.2 - film.center(0, row).y;
            let expected = (1e-3 * x / (9.81 * 20.0)).sqrt();
            close(film.thickness(0, row), expected, 0.01);
        }
    }

    #[test]
    fn a_blob_runs_down_a_dry_wall_like_huppert() {
        let drains = Drains::default();
        let mut film = Film::new(SYRUP, 1, 300, 1e-3, drains).unwrap();
        // A sheet of 40 mm² in cross section. Its front is a sharp step without tension.
        film.pour(|p| if p.y > 0.28 { 2e-3 } else { 0.0 }).unwrap();
        let area = film.volume() as f32 / 1e-3;
        run(&mut film, DOWN, 30.0);
        let front = (0..300).find(|&row| film.thickness(0, row) > 1e-4).unwrap();
        let expected = (9.0 * area * area * 9.81 / (4.0 * 1e-3) * 30.0).cbrt();
        close(0.3 - film.center(0, front).y, expected, 0.03);
        close(film.volume() as f32 / 1e-3, area, 1e-4);
    }

    #[test]
    fn ripples_level_on_floors_and_grow_under_ceilings_as_in_theory() {
        let liquid = Liquid::simple(1000.0, 0.3, 0.03);
        let (h, k) = (1e-3_f32, PI / 0.016);
        for gravity in [-9.81, 0.0, 9.81] {
            let mut film = Film::new(liquid, 32, 1, 0.5e-3, Drains::default()).unwrap();
            film.pour(|p| h * (1.0 + 0.01 * (k * p.x).cos())).unwrap();
            let ripple = |film: &Film| -> f32 {
                let wave = |i| (film.thickness(i, 0) - h) * (k * film.center(i, 0).x).cos();
                (0..32).map(wave).sum()
            };
            let before = ripple(&film);
            run(&mut film, Vec3::Z * gravity, 1.0);
            let growth = (ripple(&film) / before).ln();
            let mobility = h.powi(3) / (3.0 * 0.3);
            let expected = mobility * k * k * (1000.0 * gravity - 0.03 * k * k);
            close(growth, expected, 0.01);
        }
    }

    #[test]
    fn waves_on_shallow_water_have_the_right_period() {
        // Nearly without drag, so the wave keeps swinging.
        let liquid = Liquid::simple(1000.0, 1e-7, 0.07);
        let (h, k) = (2e-3_f32, PI / 0.032);
        let mut film = Film::new(liquid, 1, 64, 0.5e-3, Drains::default()).unwrap();
        film.pour(|p| h * (1.0 + 0.005 * (k * p.y).cos())).unwrap();
        let frequency = ((9.81 + 7e-5 * k * k) * h).sqrt() * k;
        run(&mut film, Vec3::NEG_Z * 9.81, 2.0 * PI / frequency);
        let phase = (film.thickness(0, 0) - h) / (0.005 * h);
        assert!((0.97..=1.001).contains(&phase), "{phase}");
        // At a quarter of a period the surface is flat.
        run(&mut film, Vec3::NEG_Z * 9.81, 0.5 * PI / frequency);
        let phase = (film.thickness(0, 0) - h) / (0.005 * h);
        assert!(phase.abs() < 0.03, "{phase}");
    }

    #[test]
    fn violent_splashes_keep_every_drop_and_stay_positive() {
        for liquid in [Liquid::WATER, Liquid::SALIVA, Liquid::MUCUS] {
            let mut film = Film::new(liquid, 26, 18, 1e-3, Drains::default()).unwrap();
            film.set_relief(|p| 0.8e-3 * (900.0 * p.x).sin() * (700.0 * p.y).cos())
                .unwrap();
            // Deep columns next to dry cells.
            film.pour(|p| {
                let cell = (p.x / 3e-3) as i32 + (p.y / 3e-3) as i32;
                if cell % 3 == 0 {
                    3e-3
                } else {
                    0.0
                }
            })
            .unwrap();
            let before = film.volume();
            for frame in 0..8 {
                let gravity = Vec3::new(40.0, -20.0, if frame < 4 { -9.81 } else { 5.0 });
                run(&mut film, gravity, 1.0 / 30.0);
            }
            assert!((film.volume() / before - 1.0).abs() < 1e-4);
            assert!(film.flow.thickness.iter().all(|&h| h >= 0.0));
        }
    }

    #[test]
    fn puddles_fill_hollows_to_a_level_surface() {
        let liquid = Liquid::simple(1000.0, 0.01, 0.0);
        let mut film = Film::new(liquid, 40, 40, 1e-3, Drains::default()).unwrap();
        let bowl = |p: Vec2| 4.0 * (p - Vec2::splat(0.02)).length_squared();
        film.set_relief(bowl).unwrap();
        film.pour(|_| 0.4e-3).unwrap();
        run(&mut film, Vec3::NEG_Z * 9.81, 20.0);
        let level = |i, j| film.thickness(i, j) + bowl(film.center(i, j));
        let middle = level(20, 20);
        close(level(26, 20), middle, 0.01);
        close(level(17, 13), middle, 0.01);
        assert!(film.thickness(0, 0) < 0.02e-3);
    }

    #[test]
    fn landing_liquid_adds_its_volume_and_drains_take_it_away() {
        let mut film = Film::new(Liquid::WATER, 20, 20, 1e-3, Drains::default()).unwrap();
        let flat = FilmStep {
            dt: 0.5,
            gravity: Vec3::NEG_Z * 9.81,
        };
        film.step_with(&CpuRayonBackend, flat, |_| 1e-3).unwrap();
        close(film.volume() as f32, 0.5e-3 * 0.02 * 0.02, 1e-4);
        // Drying stops at the bare surface.
        film.step_with(&CpuRayonBackend, flat, |_| -2e-3).unwrap();
        assert_eq!(film.volume(), 0.0);

        for (gravity, side) in [
            (Vec3::X, 0),
            (Vec3::NEG_X, 1),
            (Vec3::Y, 2),
            (Vec3::NEG_Y, 3),
        ] {
            let open = |s| s == side;
            let drains = Drains {
                right: open(0),
                left: open(1),
                top: open(2),
                bottom: open(3),
            };
            let mut film = Film::new(Liquid::WATER, 20, 20, 1e-3, drains).unwrap();
            film.pour(|_| 1e-3).unwrap();
            run(&mut film, gravity * 9.81, 1.0);
            assert!(film.volume() < 0.1e-3 * 4e-4, "{side}: {}", film.volume());
        }
    }

    #[test]
    fn capped_returns_the_bits_of_clamp() {
        let sizes = [
            0.0,
            1e-45,
            0.5,
            1.0,
            1.000_000_1,
            f32::MAX,
            f32::INFINITY,
            f32::NAN,
        ];
        for v in sizes.into_iter().flat_map(|v| [v, -v]) {
            for most in [0.0, 1e-45, 1.0, f32::MAX, f32::INFINITY] {
                let expected = v.clamp(-most, most).to_bits();
                assert_eq!(capped(v, most).to_bits(), expected, "{v} within {most}");
            }
        }
    }

    #[test]
    fn rounds_hand_out_each_block_once_and_never_overlap() {
        const LAST: usize = 49;
        for (threads, blocks) in [(1, 1), (1, 7), (2, 5), (4, 3), (8, 24), (11, 1)] {
            let rounds = Rounds::new(blocks);
            let log = Mutex::new(Vec::new());
            let ends = AtomicUsize::new(0);
            std::thread::scope(|scope| {
                for thread in 0..threads {
                    let (rounds, log, ends) = (&rounds, &log, &ends);
                    scope.spawn(move || {
                        let work = |round, block| log.lock().unwrap().push((round, block));
                        let proceed = || Ok::<_, ()>(ends.fetch_add(1, Ordering::Relaxed) < LAST);
                        rounds.help(thread * blocks / threads, work, proceed)
                    });
                }
            });
            let mut log = log.into_inner().unwrap();
            log.chunks_mut(blocks).for_each(<[_]>::sort);
            let all = (0..=LAST).flat_map(|round| (0..blocks).map(move |block| (round, block)));
            assert_eq!(log, all.collect::<Vec<_>>(), "{threads} threads");
        }
    }

    #[test]
    fn threads_begin_with_their_own_blocks() {
        let mut log = Vec::new();
        let work = |_, block| log.push(block);
        Rounds::new(5).help(3, work, || Ok::<_, ()>(false)).unwrap();
        assert_eq!(log, [3, 4, 0, 1, 2]);
    }

    #[test]
    fn rounds_end_for_every_thread_if_one_fails() {
        let end = |fail: fn(usize, usize), proceed: fn(usize) -> Result<bool, ()>| {
            let rounds = Rounds::new(5);
            let ends = AtomicUsize::new(0);
            let proceed = || proceed(ends.fetch_add(1, Ordering::Relaxed));
            let help = || rounds.help(0, fail, proceed);
            std::thread::scope(|scope| {
                let threads = [(); 4].map(|()| scope.spawn(help));
                threads.map(|thread| thread.join().ok())
            })
        };
        let results = end(
            |_, _| (),
            |round| if round < 9 { Ok(true) } else { Err(()) },
        );
        assert_eq!(results.iter().filter(|r| **r == Some(Err(()))).count(), 1);
        assert_eq!(results.iter().filter(|r| **r == Some(Ok(()))).count(), 3);
        let results = end(
            |round, block| assert!((round, block) != (9, 2)),
            |_| Ok(true),
        );
        assert_eq!(results.iter().filter(|r| r.is_none()).count(), 1);
        assert_eq!(results.iter().filter(|r| **r == Some(Ok(()))).count(), 3);
    }

    #[test]
    fn samples_are_smooth_and_know_their_slope() {
        let mut film = Film::new(SYRUP, 16, 12, 1e-3, Drains::default()).unwrap();
        film.pour(|p| 1e-3 + 0.1 * p.x + 0.05 * p.y).unwrap();
        // Splines reproduce linear functions away from the edges.
        let (h, slope) = film.sample(Vec2::new(7.3e-3, 5.9e-3));
        close(h, 1e-3 + 0.73e-3 + 0.295e-3, 1e-4);
        assert!((slope - Vec2::new(0.1, 0.05)).length() < 1e-4, "{slope}");
        // Outside, the edge continues.
        let outside = film.sample(Vec2::new(-1.0, f32::NAN)).0;
        assert!((outside - film.thickness(0, 0)).abs() < 1e-4);
    }

    #[test]
    fn invalid_input_leaves_the_film_unchanged() {
        let bad = Liquid {
            thinned_viscosity: 1.0,
            ..Liquid::WATER
        };
        assert!(Film::new(bad, 4, 4, 1e-3, Drains::default()).is_err());
        assert!(Film::new(SYRUP, 0, 4, 1e-3, Drains::default()).is_err());
        assert!(Film::new(SYRUP, 4, 4, f32::NAN, Drains::default()).is_err());
        let mut film = Film::new(SYRUP, 9, 9, 1e-3, Drains::default()).unwrap();
        film.pour(|p| p.x).unwrap();
        let hash = film.state_hash();
        assert!(film.pour(|_| -1.0).is_err());
        assert!(film.set_relief(|_| f32::INFINITY).is_err());
        let step = FilmStep::default();
        let nan = |p: Vec2| if p.x > 5e-3 { f32::NAN } else { 0.0 };
        assert!(film.step_with(&CpuRayonBackend, step, nan).is_err());
        for step in [
            FilmStep { dt: -1.0, ..step },
            FilmStep {
                gravity: Vec3::splat(f32::NAN),
                ..step
            },
            // Would need far too many substeps.
            FilmStep { dt: 1e9, ..step },
        ] {
            assert!(film.step_with(&CpuRayonBackend, step, |_| 0.0).is_err());
        }
        assert_eq!(film.state_hash(), hash);
        run(&mut film, DOWN, 0.0);
        assert_eq!(film.state_hash(), hash);
    }
}
