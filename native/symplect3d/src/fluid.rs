//! Air that carries fine grains, such as powder snow or dust, on a regular grid.
//!
//! The grains are one number per cell, the concentration, which moves with the air. They
//! act on it only through the force given to [FluidGrid::step], so a cloud is heavy
//! because that force says so. The air is incompressible.
//!
//! Velocities live on the faces of the cells and the concentration at their centres. Each
//! step carries the velocity with a limited MacCormack scheme and the concentration with
//! limited fluxes through the faces (van Leer), then adds the sources and the force and
//! removes the divergence with four multigrid V-cycles. The flux form keeps the amount:
//! it changes only through the sources and the open sides, up to the rounding of `f32`.
//!
//! Not modelled: settling, viscosity, drag at walls, turbulence below the cell size and
//! obstacles inside the box. The limiters blur sharp edges over a few cells.
//!
//! ## Cost
//!
//! A grid holds about 86 bytes per cell. One step on 160 × 256 × 48 cells (2.0 million)
//! takes about 0.3 s with 3 threads on an Apple M3 Pro (11 cores) that also runs other
//! work, most of it in carrying the velocity.

use std::io;

use glam::Vec3;

use crate::backend::{ComputeBackend, CpuRayonBackend};
use crate::math::portable;

/// Most cells along one axis.
const MAX_AXIS: usize = 4096;
/// Most cells in a grid, about 11.5 GB of state.
const MAX_CELLS: usize = 1 << 27;
/// Most air that may leave a cell in one step, in volumes of that cell.
const MAX_COURANT: f32 = 4.0;
/// Most air that may leave a cell in one substep of the concentration. Up to this value
/// the limited fluxes cannot make a concentration negative.
const SUBSTEP_COURANT: f32 = 0.5;
/// V-cycles of the pressure solver in one step.
const CYCLES: usize = 4;
/// Cells that one task works on. Smaller arrays stay on the calling thread.
const TASK: usize = 4096;
/// Weight of one damped Jacobi sweep, the best one for smoothing seven points.
const DAMPING: f32 = 6.0 / 7.0;

/// What one side of the box does.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Side {
    /// Air slides along it and neither air nor grains pass.
    Wall,
    /// The pressure is zero half a cell outside. Air passes both ways. Grains leave at the
    /// concentration of the cell at the side, and air that comes in carries none.
    Open,
}

/// Size, place and sides of a [FluidGrid].
#[derive(Debug, Clone, Copy)]
pub struct FluidConfig {
    /// Cells along x, y and z, each from 1 to 4096 and at most 2^27 in total. Any number
    /// works, not only powers of two.
    pub cells: [usize; 3],
    /// Edge length of a cubic cell in m, from 1e-6 to 1e6.
    pub cell_size: f32,
    /// Corner of the box with the smallest coordinates, in m.
    pub origin: Vec3,
    /// The sides at -x, +x, -y, +y, -z and +z.
    pub sides: [Side; 6],
}

/// A sphere that fills the cells inside it with grains and drives their air.
#[derive(Debug, Clone, Copy)]
pub struct FluidSource {
    /// Centre in m.
    pub position: Vec3,
    /// Velocity in m/s that the air is pulled toward.
    pub velocity: Vec3,
    /// Radius in m, positive, with a square that is neither zero nor infinite in f32. A sphere
    /// that holds no cell centre and no face centre does nothing.
    pub radius: f32,
    /// How fast the centre approaches the velocity of the source and a concentration of 1,
    /// in 1/s. The pull fades as `(1 - (distance / radius)²)²`.
    pub rate: f32,
}

impl FluidSource {
    /// The share of the way to the target that a point covers in `dt`.
    fn share(&self, p: Vec3, dt: f32) -> f32 {
        let near = 1.0 - p.distance_squared(self.position) / (self.radius * self.radius);
        if near <= 0.0 {
            return 0.0;
        }
        1.0 - portable::exp(-self.rate * (near * near) * dt)
    }
}

/// Velocity on the faces across x, y and z, and concentration in the cells.
#[derive(Debug, Clone)]
struct Flow {
    faces: [Vec<f32>; 3],
    dense: Vec<f32>,
}

/// Velocity and concentration of the air in a box.
///
/// Slices of cells run fastest along x: cell `(i, j, k)` is entry `(k * ny + j) * nx + i`.
/// Its centre is at `origin + (i + 0.5, j + 0.5, k + 0.5) * cell_size`.
#[derive(Debug, Clone)]
pub struct FluidGrid {
    config: FluidConfig,
    now: Flow,
    /// Velocity at the cell centres, derived from the faces.
    centres: Vec<Vec3>,
    // Work space. A failed step leaves only these changed.
    next: Flow,
    first: [Vec<f32>; 3],
    spare: Vec<f32>,
    force: Vec<Vec3>,
    pressure: Vec<Level>,
}

impl FluidGrid {
    /// A box of still, clean air. Fails for a configuration outside the limits of
    /// [FluidConfig] and if the memory cannot be allocated.
    pub fn new(config: FluidConfig) -> io::Result<Self> {
        let n = config.cells;
        if n.iter().any(|&n| !(1..=MAX_AXIS).contains(&n)) {
            return Err(invalid(
                "a fluid grid needs 1 to 4096 cells along each axis",
            ));
        }
        let cells = n[0]
            .checked_mul(n[1])
            .and_then(|c| c.checked_mul(n[2]))
            .filter(|&c| c <= MAX_CELLS)
            .ok_or_else(|| invalid("a fluid grid holds at most 2^27 cells"))?;
        if !(1e-6..=1e6).contains(&config.cell_size) || !config.origin.is_finite() {
            return Err(invalid(
                "cells must measure between 1e-6 and 1e6 m and the origin must be finite",
            ));
        }
        let faces = || -> io::Result<[Vec<f32>; 3]> {
            let [x, y, z] = [0, 1, 2].map(|a| zeroed(cells / n[a] * (n[a] + 1)));
            Ok([x?, y?, z?])
        };
        let flow = || -> io::Result<Flow> {
            Ok(Flow {
                faces: faces()?,
                dense: zeroed(cells)?,
            })
        };
        Ok(Self {
            config,
            now: flow()?,
            centres: zeroed(cells)?,
            next: flow()?,
            first: faces()?,
            spare: zeroed(cells)?,
            force: zeroed(cells)?,
            pressure: Level::stack(n, config.sides)?,
        })
    }

    /// Velocity of the air at the cell centres in m/s.
    pub fn velocity(&self) -> &[Vec3] {
        &self.centres
    }

    /// Concentration of grains in the cells. Sources fill up to 1. It is never negative.
    pub fn concentration(&self) -> &[f32] {
        &self.now.dense
    }

    /// Root mean square over all cells of the divergence that is left, in 1/s.
    pub fn divergence_rms(&self) -> f32 {
        let n = self.config.cells;
        let mut sum = 0.0_f64;
        for c in 0..self.now.dense.len() {
            let at = [c % n[0], c / n[0] % n[1], c / (n[0] * n[1])];
            let out = f64::from(net_outflow(&self.now.faces, n, at));
            sum += out * out;
        }
        (sum / self.now.dense.len() as f64).sqrt() as f32 / self.config.cell_size
    }

    /// FNV-1a hash of the raw face velocity and concentration bits, for reproducibility
    /// checks.
    pub fn state_hash(&self) -> u64 {
        self.now
            .faces
            .iter()
            .chain([&self.now.dense])
            .flatten()
            .flat_map(|v| v.to_bits().to_le_bytes())
            .fold(0xcbf2_9ce4_8422_2325, |hash, byte| {
                (hash ^ u64::from(byte)).wrapping_mul(0x100_0000_01b3)
            })
    }

    /// [Self::step_with] on [CpuRayonBackend].
    pub fn step(
        &mut self,
        sources: &[FluidSource],
        force: impl Fn(Vec3, Vec3, f32) -> Vec3 + Sync,
        dt: f32,
    ) -> io::Result<()> {
        self.step_with(&CpuRayonBackend::new(), sources, force, dt)
    }

    /// Advances the air by `dt` seconds. The bits of the result do not depend on the
    /// number of threads.
    ///
    /// `force` returns an acceleration in m/s² for a cell, given the position of its
    /// centre, its velocity and its concentration. It is called once per cell and must be
    /// pure to keep the result reproducible. Gravity on the air itself only changes the
    /// pressure, so pass the pull on the grains: for grains that add `w` times the weight
    /// of the air at concentration 1, `gravity * (w * c / (1.0 + w * c))`.
    ///
    /// The air that leaves a cell in one step must not exceed 4 cell volumes, both before
    /// and after the step. For a flow along one axis this is 4 cells. Use several shorter
    /// steps for faster flows. Accuracy drops well before this limit, so about 1 is a good
    /// choice.
    ///
    /// The state stays unchanged if the step fails: `dt` or a source is invalid, `force`
    /// or the result is not finite, or the flow is too fast for `dt`.
    pub fn step_with<B: ComputeBackend + ?Sized>(
        &mut self,
        backend: &B,
        sources: &[FluidSource],
        force: impl Fn(Vec3, Vec3, f32) -> Vec3 + Sync,
        dt: f32,
    ) -> io::Result<()> {
        if !dt.is_finite() || dt < 0.0 {
            return Err(invalid("dt must be finite and nonnegative"));
        }
        if sources.iter().any(|s| {
            // `share` divides by the square, so 0 / 0 at the centre must not happen.
            let square = s.radius * s.radius;
            !(s.position.is_finite()
                && s.velocity.is_finite()
                && s.radius > 0.0
                && square > 0.0
                && square.is_finite()
                && s.rate.is_finite()
                && s.rate >= 0.0)
        }) {
            return Err(invalid(
                "sources need a finite position and velocity, a positive radius whose square is \
                 finite and not zero, and a rate of 0 or more",
            ));
        }
        if dt == 0.0 {
            return Ok(());
        }
        let k = dt / self.config.cell_size;
        if !k.is_finite() {
            return Err(invalid("dt is too long for these cells"));
        }
        let outflow = courant(backend, &self.now.faces, self.config, k)?;
        self.advect(backend, k)?;
        self.transport(backend, k, outflow)?;
        self.inject(backend, sources, dt)?;
        self.push(backend, &force, dt)?;
        self.project(backend)?;
        courant(backend, &self.next.faces, self.config, k)?;
        std::mem::swap(&mut self.now, &mut self.next);
        centre(
            backend,
            &self.now.faces,
            self.config.cells,
            &mut self.centres,
        )
    }

    /// Carries the velocity along itself into `next`.
    fn advect<B: ComputeBackend + ?Sized>(&mut self, backend: &B, k: f32) -> io::Result<()> {
        let n = self.config.cells;
        let sides = self.config.sides;
        let old = &self.now.faces;
        for axis in 0..3 {
            let lattice = Lattice::faces(n, axis);
            // Midpoint rule, from the velocity `v` at `p`.
            let departure = |p: Vec3, v: Vec3, k: f32| {
                let middle = p - v * (0.5 * k);
                p - velocity_at(old, n, middle) * k
            };
            let wall = |i: usize| {
                (i == 0 && sides[2 * axis] == Side::Wall)
                    || (i == n[axis] && sides[2 * axis + 1] == Side::Wall)
            };
            let first = &mut self.first[axis];
            rows(backend, first, lattice.n[0], |row, out| {
                for (i, o) in out.iter_mut().enumerate() {
                    let at = lattice.place(row, i);
                    *o = if wall(at[axis]) {
                        0.0
                    } else {
                        let p = lattice.point(at);
                        let from = departure(p, velocity_at(old, n, p), k);
                        lattice.sample(&old[axis], from)
                    };
                }
                Ok(())
            })?;
            let first = &self.first[axis];
            rows(
                backend,
                &mut self.next.faces[axis],
                lattice.n[0],
                |row, out| {
                    for (i, o) in out.iter_mut().enumerate() {
                        let at = lattice.place(row, i);
                        if wall(at[axis]) {
                            *o = 0.0;
                            continue;
                        }
                        let c = row * lattice.n[0] + i;
                        let p = lattice.point(at);
                        let v = velocity_at(old, n, p);
                        let back = lattice.sample(first, departure(p, v, -k));
                        // Half the error of going there and back, kept within the values that
                        // surround the departure point so that no new extremes appear.
                        let (low, high) = lattice.range(&old[axis], departure(p, v, k));
                        *o = (first[c] + 0.5 * (old[axis][c] - back)).max(low).min(high);
                    }
                    Ok(())
                },
            )?;
        }
        Ok(())
    }

    /// Carries the concentration through the faces into `next`. The old velocities are
    /// free of divergence, so an even concentration stays even.
    fn transport<B: ComputeBackend + ?Sized>(
        &mut self,
        backend: &B,
        k: f32,
        outflow: f32,
    ) -> io::Result<()> {
        let n = self.config.cells;
        let count = (outflow / SUBSTEP_COURANT).ceil().max(1.0);
        let k = k / count;
        let faces = &self.now.faces;
        for substep in 0..count as usize {
            if substep > 0 {
                std::mem::swap(&mut self.next.dense, &mut self.spare);
            }
            let old: &[f32] = if substep == 0 {
                &self.now.dense
            } else {
                &self.spare
            };
            rows(backend, &mut self.next.dense, n[0], |row, out| {
                let (j, z) = (row % n[1], row / n[1]);
                for (i, o) in out.iter_mut().enumerate() {
                    let at = [i, j, z];
                    let c = row * n[0] + i;
                    let mut gain = 0.0;
                    for (axis, stride) in [1, n[0], n[0] * n[1]].into_iter().enumerate() {
                        let speed = &faces[axis];
                        let (low, step) = face(n, axis, at);
                        let first = c - at[axis] * stride;
                        let line = |i: usize| old[first + i * stride];
                        let through = |f: usize, nu: f32| flux(line, n[axis], f, nu);
                        gain += through(at[axis], speed[low] * k)
                            - through(at[axis] + 1, speed[low + step] * k);
                    }
                    // Rounding can leave a tiny negative rest where the cell empties.
                    *o = (old[c] + gain).max(0.0);
                }
                Ok(())
            })?;
        }
        Ok(())
    }

    fn inject<B: ComputeBackend + ?Sized>(
        &mut self,
        backend: &B,
        sources: &[FluidSource],
        dt: f32,
    ) -> io::Result<()> {
        if sources.is_empty() {
            return Ok(());
        }
        let FluidConfig {
            cells: n,
            cell_size,
            origin,
            sides,
        } = self.config;
        let world = |p: Vec3| origin + p * cell_size;
        let cells = Lattice::cells(n);
        rows(backend, &mut self.next.dense, n[0], |row, out| {
            for (i, o) in out.iter_mut().enumerate() {
                let p = world(cells.point(cells.place(row, i)));
                for source in sources {
                    *o += (1.0 - *o).max(0.0) * source.share(p, dt);
                }
                // No later check reads the concentration.
                if !o.is_finite() {
                    return Err("non-finite fluid update");
                }
            }
            Ok(())
        })?;
        for (axis, faces) in self.next.faces.iter_mut().enumerate() {
            let lattice = Lattice::faces(n, axis);
            rows(backend, faces, lattice.n[0], |row, out| {
                for (i, o) in out.iter_mut().enumerate() {
                    let at = lattice.place(row, i);
                    if (at[axis] == 0 && sides[2 * axis] == Side::Wall)
                        || (at[axis] == n[axis] && sides[2 * axis + 1] == Side::Wall)
                    {
                        continue;
                    }
                    let p = world(lattice.point(at));
                    for source in sources {
                        *o += (source.velocity[axis] - *o) * source.share(p, dt);
                    }
                }
                Ok(())
            })?;
        }
        Ok(())
    }

    fn push<B: ComputeBackend + ?Sized>(
        &mut self,
        backend: &B,
        force: &(impl Fn(Vec3, Vec3, f32) -> Vec3 + Sync),
        dt: f32,
    ) -> io::Result<()> {
        let FluidConfig {
            cells: n,
            cell_size,
            origin,
            sides,
        } = self.config;
        let Flow { faces, dense } = &mut self.next;
        let cells = Lattice::cells(n);
        rows(backend, &mut self.force, n[0], |row, out| {
            for (i, o) in out.iter_mut().enumerate() {
                let at = cells.place(row, i);
                let p = origin + cells.point(at) * cell_size;
                *o = force(p, at_centre(faces, n, at), dense[row * n[0] + i]);
                if !o.is_finite() {
                    return Err("the force is not finite");
                }
            }
            Ok(())
        })?;
        let push = &self.force;
        let strides = [1, n[0], n[0] * n[1]];
        for (axis, faces) in faces.iter_mut().enumerate() {
            let lattice = Lattice::faces(n, axis);
            rows(backend, faces, lattice.n[0], |row, out| {
                for (i, o) in out.iter_mut().enumerate() {
                    let mut at = lattice.place(row, i);
                    let f = at[axis];
                    if (f == 0 && sides[2 * axis] == Side::Wall)
                        || (f == n[axis] && sides[2 * axis + 1] == Side::Wall)
                    {
                        continue;
                    }
                    // A face on an open side has only one cell.
                    at[axis] = f.min(n[axis] - 1);
                    let high = (at[2] * n[1] + at[1]) * n[0] + at[0];
                    let low = if f > 0 && f < n[axis] {
                        high - strides[axis]
                    } else {
                        high
                    };
                    *o += 0.5 * dt * (push[low][axis] + push[high][axis]);
                }
                Ok(())
            })?;
        }
        Ok(())
    }

    /// Removes the divergence of `next`.
    fn project<B: ComputeBackend + ?Sized>(&mut self, backend: &B) -> io::Result<()> {
        let n = self.config.cells;
        let faces = &self.next.faces;
        rows(backend, &mut self.pressure[0].rhs, n[0], |row, out| {
            for (i, o) in out.iter_mut().enumerate() {
                *o = net_outflow(faces, n, [i, row % n[1], row / n[1]]);
            }
            Ok(())
        })?;
        solve(backend, &mut self.pressure, self.config.sides, CYCLES)?;
        let q = &self.pressure[0].q;
        let sides = self.config.sides;
        let strides = [1, n[0], n[0] * n[1]];
        for (axis, faces) in self.next.faces.iter_mut().enumerate() {
            let lattice = Lattice::faces(n, axis);
            rows(backend, faces, lattice.n[0], |row, out| {
                for (i, o) in out.iter_mut().enumerate() {
                    let mut at = lattice.place(row, i);
                    let f = at[axis];
                    at[axis] = f.min(n[axis] - 1);
                    let c = (at[2] * n[1] + at[1]) * n[0] + at[0];
                    // The pressure beyond an open side is zero.
                    let gradient = if f == 0 {
                        match sides[2 * axis] {
                            Side::Wall => 0.0,
                            Side::Open => q[c],
                        }
                    } else if f == n[axis] {
                        match sides[2 * axis + 1] {
                            Side::Wall => 0.0,
                            Side::Open => -q[c],
                        }
                    } else {
                        q[c] - q[c - strides[axis]]
                    };
                    *o -= gradient;
                    if !o.is_finite() {
                        return Err("non-finite fluid update");
                    }
                }
                Ok(())
            })?;
        }
        Ok(())
    }
}

fn invalid(message: &str) -> io::Error {
    io::Error::new(io::ErrorKind::InvalidInput, message)
}

fn zeroed<T: Clone + Default>(len: usize) -> io::Result<Vec<T>> {
    let mut all = Vec::new();
    all.try_reserve_exact(len)
        .map_err(|e| io::Error::new(io::ErrorKind::OutOfMemory, e))?;
    all.resize(len, T::default());
    Ok(all)
}

/// Runs `kernel(row, cells)` on every row of `data`.
fn rows<B, T, F>(backend: &B, data: &mut [T], length: usize, kernel: F) -> io::Result<()>
where
    B: ComputeBackend + ?Sized,
    T: Send,
    F: Fn(usize, &mut [T]) -> Result<(), &'static str> + Sync + Send,
{
    let per_task = (TASK / length).max(1);
    let run = |task: usize, block: &mut [T]| {
        block
            .chunks_mut(length)
            .enumerate()
            .try_for_each(|(row, out)| kernel(task * per_task + row, out))
    };
    let result = if data.len() <= TASK {
        run(0, data)
    } else {
        let mut blocks: Vec<_> = data.chunks_mut(per_task * length).collect();
        backend.try_for_each_mut(&mut blocks, |task, block| run(task, block))
    };
    result.map_err(invalid)
}

/// Points of the cells or of the faces across one axis. Positions are in cells from the
/// corner of the box.
#[derive(Clone, Copy)]
struct Lattice {
    n: [usize; 3],
    offset: Vec3,
}

impl Lattice {
    fn cells(n: [usize; 3]) -> Self {
        Self {
            n,
            offset: Vec3::splat(0.5),
        }
    }

    fn faces(mut n: [usize; 3], axis: usize) -> Self {
        n[axis] += 1;
        let mut offset = Vec3::splat(0.5);
        offset[axis] = 0.0;
        Self { n, offset }
    }

    #[inline]
    fn place(&self, row: usize, i: usize) -> [usize; 3] {
        [i, row % self.n[1], row / self.n[1]]
    }

    #[inline]
    fn point(&self, at: [usize; 3]) -> Vec3 {
        Vec3::new(at[0] as f32, at[1] as f32, at[2] as f32) + self.offset
    }

    /// Lowest entry around `p`, the steps to its neighbours and the weights toward them.
    /// Points outside take the values at the edge.
    #[inline]
    fn around(&self, p: Vec3) -> (usize, [usize; 3], Vec3) {
        let [nx, ny, nz] = self.n;
        let p = p - self.offset;
        cell(self.n, [locate(p.x, nx), locate(p.y, ny), locate(p.z, nz)])
    }

    #[inline]
    fn sample(&self, values: &[f32], p: Vec3) -> f32 {
        blend(values, self.around(p))
    }

    /// Lowest and highest of the eight values around `p`.
    #[inline]
    fn range(&self, values: &[f32], p: Vec3) -> (f32, f32) {
        let (b, [x, y, z], _) = self.around(p);
        let corners = [0, x, y, x + y, z, x + z, y + z, x + y + z];
        corners
            .iter()
            .fold((f32::INFINITY, f32::NEG_INFINITY), |(low, high), &c| {
                (low.min(values[b + c]), high.max(values[b + c]))
            })
    }
}

/// Entry before `x` in a line of `n`, and the weight toward the one after it.
#[inline]
fn locate(x: f32, n: usize) -> (usize, f32) {
    let x = x.max(0.0).min((n - 1) as f32);
    let i = (x as usize).min(n.saturating_sub(2));
    (i, x - i as f32)
}

#[inline]
fn cell(n: [usize; 3], [x, y, z]: [(usize, f32); 3]) -> (usize, [usize; 3], Vec3) {
    let layer = n[0] * n[1];
    let step = |n: usize, stride: usize| if n > 1 { stride } else { 0 };
    (
        x.0 + y.0 * n[0] + z.0 * layer,
        [step(n[0], 1), step(n[1], n[0]), step(n[2], layer)],
        Vec3::new(x.1, y.1, z.1),
    )
}

/// Trilinear value in the cell that [cell] found.
#[inline]
fn blend(values: &[f32], (b, [x, y, z], w): (usize, [usize; 3], Vec3)) -> f32 {
    let row = |b: usize| values[b] + (values[b + x] - values[b]) * w.x;
    let plane = |b: usize| row(b) + (row(b + y) - row(b)) * w.y;
    plane(b) + (plane(b + z) - plane(b)) * w.z
}

/// Velocity in m/s at a point given in cells.
#[inline]
fn velocity_at(faces: &[Vec<f32>; 3], [nx, ny, nz]: [usize; 3], p: Vec3) -> Vec3 {
    // The three components share their places, on faces along their own axis and at
    // centres along the others.
    let (fx, fy, fz) = (
        locate(p.x, nx + 1),
        locate(p.y, ny + 1),
        locate(p.z, nz + 1),
    );
    let (cx, cy, cz) = (
        locate(p.x - 0.5, nx),
        locate(p.y - 0.5, ny),
        locate(p.z - 0.5, nz),
    );
    Vec3::new(
        blend(&faces[0], cell([nx + 1, ny, nz], [fx, cy, cz])),
        blend(&faces[1], cell([nx, ny + 1, nz], [cx, fy, cz])),
        blend(&faces[2], cell([nx, ny, nz + 1], [cx, cy, fz])),
    )
}

/// The face below a cell across one axis, and the step to the face above it.
#[inline]
fn face(n: [usize; 3], axis: usize, at: [usize; 3]) -> (usize, usize) {
    let m = Lattice::faces(n, axis).n;
    let step = [1, m[0], m[0] * m[1]][axis];
    ((at[2] * m[1] + at[1]) * m[0] + at[0], step)
}

/// Velocity leaving a cell minus velocity entering it, summed over the three axes.
#[inline]
fn net_outflow(faces: &[Vec<f32>; 3], n: [usize; 3], at: [usize; 3]) -> f32 {
    let mut sum = 0.0;
    for (axis, speed) in faces.iter().enumerate() {
        let (low, step) = face(n, axis, at);
        sum += speed[low + step] - speed[low];
    }
    sum
}

#[inline]
fn at_centre(faces: &[Vec<f32>; 3], n: [usize; 3], at: [usize; 3]) -> Vec3 {
    let mut v = Vec3::ZERO;
    for (axis, speed) in faces.iter().enumerate() {
        let (low, step) = face(n, axis, at);
        v[axis] = 0.5 * (speed[low] + speed[low + step]);
    }
    v
}

fn centre<B: ComputeBackend + ?Sized>(
    backend: &B,
    faces: &[Vec<f32>; 3],
    n: [usize; 3],
    out: &mut [Vec3],
) -> io::Result<()> {
    rows(backend, out, n[0], |row, out| {
        for (i, o) in out.iter_mut().enumerate() {
            *o = at_centre(faces, n, [i, row % n[1], row / n[1]]);
        }
        Ok(())
    })
}

/// The most air that leaves any cell in one step, in cell volumes, with `k` the step
/// divided by the cell size. Fails above [MAX_COURANT].
fn courant<B: ComputeBackend + ?Sized>(
    backend: &B,
    faces: &[Vec<f32>; 3],
    config: FluidConfig,
    k: f32,
) -> io::Result<f32> {
    let n = config.cells;
    let mut highest = vec![0.0_f32; n[1] * n[2]];
    rows(backend, &mut highest, 1, |row, out| {
        for i in 0..n[0] {
            let mut leaving = 0.0;
            for (axis, speed) in faces.iter().enumerate() {
                let (low, step) = face(n, axis, [i, row % n[1], row / n[1]]);
                leaving += (-speed[low]).max(0.0) + speed[low + step].max(0.0);
            }
            out[0] = out[0].max(leaving * k);
        }
        Ok(())
    })?;
    let highest = highest.into_iter().fold(0.0, f32::max);
    if highest <= MAX_COURANT {
        Ok(highest)
    } else {
        Err(invalid(
            "the air would cross more than 4 cells in one step, so use a shorter dt",
        ))
    }
}

/// Amount that crosses face `f` of a line of `n` cells, in cell volumes, when the air
/// moves `nu` cells. Outside the line there are no grains.
#[inline]
fn flux(line: impl Fn(usize) -> f32, n: usize, f: usize, nu: f32) -> f32 {
    let up = if nu > 0.0 {
        f.checked_sub(1)
    } else {
        Some(f).filter(|&f| f < n)
    };
    let Some(up) = up else {
        return 0.0;
    };
    let here = line(up);
    // Van Leer: the harmonic mean of both differences, and nothing at an extreme.
    let slope = if up > 0 && up + 1 < n {
        let (a, b) = (here - line(up - 1), line(up + 1) - here);
        if a * b > 0.0 {
            2.0 * a * b / (a + b)
        } else {
            0.0
        }
    } else {
        0.0
    };
    let toward = if nu > 0.0 { 0.5 } else { -0.5 };
    nu * (here + toward * (1.0 - nu.abs()) * slope)
}

/// Couplings of the pressure along one axis of one level.
#[derive(Debug, Clone)]
struct Axis {
    low: Vec<f32>,
    high: Vec<f32>,
    own: Vec<f32>,
}

/// The fine cells that one coarse cell covers, with their shares.
type Gather = [(usize, f32); 3];
/// The two coarse values that a fine cell interpolates between.
type Spread = [(usize, f32); 2];

/// One grid of the multigrid solver. Every level covers the whole box, so a level with an
/// odd number of cells along an axis has coarse cells less than twice as wide.
#[derive(Debug, Clone)]
struct Level {
    n: [usize; 3],
    axes: [Axis; 3],
    /// Transfers from and to the next finer level. Empty on the finest one.
    gather: [Vec<Gather>; 3],
    spread: [Vec<Spread>; 3],
    q: Vec<f32>,
    rhs: Vec<f32>,
    rest: Vec<f32>,
}

impl Level {
    /// All levels down to at most 2 cells along each axis.
    fn stack(cells: [usize; 3], sides: [Side; 6]) -> io::Result<Vec<Self>> {
        let mut levels = vec![Self::new(cells, cells, None, sides)?];
        let mut n = cells;
        while n.iter().any(|&n| n > 2) {
            let finer = n;
            n = n.map(|n| n.div_ceil(2));
            levels.push(Self::new(cells, n, Some(finer), sides)?);
        }
        Ok(levels)
    }

    fn new(
        finest: [usize; 3],
        n: [usize; 3],
        finer: Option<[usize; 3]>,
        sides: [Side; 6],
    ) -> io::Result<Self> {
        let axis = |a: usize| {
            // Cell size compared with the finest level.
            let wide = finest[a] as f32 / n[a] as f32;
            let couple = 1.0 / (wide * wide);
            // The value beyond an open side that keeps the zero of the pressure at the same
            // place on every level, half a fine cell outside, is -past times the value
            // inside. Zero beyond the side on all levels makes large grids diverge.
            let past = (wide - 1.0) / (wide + 1.0);
            let boundary = |side: Side| match side {
                Side::Wall => 0.0,
                Side::Open => (1.0 + past) * couple,
            };
            let low = (0..n[a]).map(|i| if i > 0 { couple } else { 0.0 });
            let high = (0..n[a]).map(|i| if i + 1 < n[a] { couple } else { 0.0 });
            let own = (0..n[a]).map(|i| {
                let below = if i > 0 {
                    couple
                } else {
                    boundary(sides[2 * a])
                };
                let above = if i + 1 < n[a] {
                    couple
                } else {
                    boundary(sides[2 * a + 1])
                };
                below + above
            });
            Axis {
                low: low.collect(),
                high: high.collect(),
                own: own.collect(),
            }
        };
        let gather = |a: usize| {
            let Some(finer) = finer else {
                return Vec::new();
            };
            // In units of 1 / n of a fine cell, so that the shares are exact.
            let (fine, coarse) = (finer[a], n[a]);
            (0..coarse)
                .map(|c| {
                    let (from, to) = (c * fine, (c + 1) * fine);
                    let first = from / coarse;
                    [0, 1, 2].map(|d| {
                        let i = first + d;
                        let overlap = to
                            .min((i + 1) * coarse)
                            .saturating_sub(from.max(i * coarse));
                        (i.min(fine - 1), overlap as f32 / fine as f32)
                    })
                })
                .collect()
        };
        let spread = |a: usize| {
            let Some(finer) = finer else {
                return Vec::new();
            };
            let (fine, coarse) = (finer[a], n[a]);
            let wide = finest[a] as f32 / coarse as f32;
            let past = (wide - 1.0) / (wide + 1.0);
            let beyond = |side: Side| match side {
                Side::Wall => 1.0,
                Side::Open => -past,
            };
            (0..fine)
                .map(|i| {
                    let t = (i as f32 + 0.5) * (coarse as f32 / fine as f32) - 0.5;
                    let below = t.floor();
                    let w = t - below;
                    if below < 0.0 {
                        [(0, w), (0, (1.0 - w) * beyond(sides[2 * a]))]
                    } else if below as usize + 1 >= coarse {
                        let last = coarse - 1;
                        [(last, 1.0 - w), (last, w * beyond(sides[2 * a + 1]))]
                    } else {
                        let c = below as usize;
                        [(c, 1.0 - w), (c + 1, w)]
                    }
                })
                .collect()
        };
        let cells = n[0] * n[1] * n[2];
        Ok(Self {
            n,
            axes: [axis(0), axis(1), axis(2)],
            gather: [gather(0), gather(1), gather(2)],
            spread: [spread(0), spread(1), spread(2)],
            q: zeroed(cells)?,
            rhs: zeroed(cells)?,
            rest: zeroed(cells)?,
        })
    }

    /// For one row: the sum of the coupled neighbours into `sum`, and the coupling of each
    /// cell to itself apart from that along x.
    #[inline]
    fn neighbours(&self, row: usize, sum: &mut [f32]) -> f32 {
        let [nx, ny, nz] = self.n;
        let (j, k) = (row % ny, row / ny);
        let q = &self.q;
        let at = row * nx;
        let here = &q[at..at + nx];
        let [x, y, z] = &self.axes;
        for (i, o) in sum.iter_mut().enumerate() {
            let below = if i > 0 { here[i - 1] } else { 0.0 };
            let above = if i + 1 < nx { here[i + 1] } else { 0.0 };
            *o = x.low[i] * below + x.high[i] * above;
        }
        let mut add = |weight: f32, from: usize| {
            for (o, v) in sum.iter_mut().zip(&q[from..from + nx]) {
                *o += weight * v;
            }
        };
        if j > 0 {
            add(y.low[j], at - nx);
        }
        if j + 1 < ny {
            add(y.high[j], at + nx);
        }
        if k > 0 {
            add(z.low[k], at - nx * ny);
        }
        if k + 1 < nz {
            add(z.high[k], at + nx * ny);
        }
        y.own[j] + z.own[k]
    }

    /// Damped Jacobi sweeps.
    fn smooth<B: ComputeBackend + ?Sized>(&mut self, backend: &B, times: usize) -> io::Result<()> {
        let nx = self.n[0];
        for _ in 0..times {
            let mut out = std::mem::take(&mut self.rest);
            let done = rows(backend, &mut out, nx, |row, out| {
                let own = self.neighbours(row, out);
                let at = row * nx;
                let (q, rhs) = (&self.q[at..at + nx], &self.rhs[at..at + nx]);
                for (i, o) in out.iter_mut().enumerate() {
                    let diagonal = self.axes[0].own[i] + own;
                    // Only a single cell between walls couples to nothing.
                    *o = if diagonal > 0.0 {
                        q[i] + DAMPING * ((*o - rhs[i]) / diagonal - q[i])
                    } else {
                        0.0
                    };
                }
                Ok(())
            });
            self.rest = std::mem::replace(&mut self.q, out);
            done?;
        }
        Ok(())
    }

    /// Leaves `rhs - A q` in `rest`.
    fn residual<B: ComputeBackend + ?Sized>(&mut self, backend: &B) -> io::Result<()> {
        let nx = self.n[0];
        let mut out = std::mem::take(&mut self.rest);
        let done = rows(backend, &mut out, nx, |row, out| {
            let own = self.neighbours(row, out);
            let at = row * nx;
            let (q, rhs) = (&self.q[at..at + nx], &self.rhs[at..at + nx]);
            for (i, o) in out.iter_mut().enumerate() {
                *o = rhs[i] - (*o - (self.axes[0].own[i] + own) * q[i]);
            }
            Ok(())
        });
        self.rest = out;
        done
    }
}

/// Subtracts the mean, summed row by row so that the threads do not change the bits.
fn remove_mean<B: ComputeBackend + ?Sized>(
    backend: &B,
    values: &mut [f32],
    length: usize,
) -> io::Result<()> {
    let mut sums = vec![0.0_f64; values.len() / length];
    rows(backend, &mut sums, 1, |row, sum| {
        let line = &values[row * length..][..length];
        sum[0] = line.iter().map(|&v| f64::from(v)).sum();
        Ok(())
    })?;
    let mean = (sums.iter().sum::<f64>() / values.len() as f64) as f32;
    rows(backend, values, length, |_, line| {
        line.iter_mut().for_each(|v| *v -= mean);
        Ok(())
    })
}

/// Solves `A q = rhs` on the finest level, starting from zero.
fn solve<B: ComputeBackend + ?Sized>(
    backend: &B,
    levels: &mut [Level],
    sides: [Side; 6],
    cycles: usize,
) -> io::Result<()> {
    // Between walls on all sides the pressure is only fixed up to a constant, and there is
    // a solution only if the right-hand side sums to zero. Rounding breaks that a little.
    let closed = sides == [Side::Wall; 6];
    if closed {
        let finest = &mut levels[0];
        remove_mean(backend, &mut finest.rhs, finest.n[0])?;
    }
    levels[0].q.fill(0.0);
    for _ in 0..cycles {
        cycle(backend, levels, closed)?;
    }
    Ok(())
}

/// One multigrid V-cycle.
fn cycle<B: ComputeBackend + ?Sized>(
    backend: &B,
    levels: &mut [Level],
    closed: bool,
) -> io::Result<()> {
    let Some((fine, rest)) = levels.split_first_mut() else {
        return Ok(());
    };
    let Some(coarse) = rest.first_mut() else {
        return fine.smooth(backend, 40);
    };
    fine.smooth(backend, 2)?;
    fine.residual(backend)?;

    let [nx, ny, _] = fine.n;
    let residual = &fine.rest;
    let [gx, gy, gz] = &coarse.gather;
    let cy = coarse.n[1];
    let length = coarse.n[0];
    rows(backend, &mut coarse.rhs, length, |row, out| {
        out.fill(0.0);
        for &(k, wk) in &gz[row / cy] {
            for &(j, wj) in &gy[row % cy] {
                let line = &residual[(k * ny + j) * nx..][..nx];
                let weight = wj * wk;
                for (o, parts) in out.iter_mut().zip(gx) {
                    let value: f32 = parts.iter().map(|&(i, w)| w * line[i]).sum();
                    *o += weight * value;
                }
            }
        }
        Ok(())
    })?;
    if closed {
        remove_mean(backend, &mut coarse.rhs, length)?;
    }
    coarse.q.fill(0.0);
    cycle(backend, rest, closed)?;

    let coarse = &rest[0];
    let [sx, sy, sz] = &coarse.spread;
    let [cx, cy, _] = coarse.n;
    let q = &coarse.q;
    rows(backend, &mut fine.q, nx, |row, out| {
        for &(k, wk) in &sz[row / ny] {
            for &(j, wj) in &sy[row % ny] {
                let line = &q[(k * cy + j) * cx..][..cx];
                let weight = wj * wk;
                for (o, &[(a, wa), (b, wb)]) in out.iter_mut().zip(sx) {
                    *o += weight * (wa * line[a] + wb * line[b]);
                }
            }
        }
        Ok(())
    })?;
    fine.smooth(backend, 2)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::math::hash3;

    const OPEN: [Side; 6] = [Side::Open; 6];
    const CLOSED: [Side; 6] = [Side::Wall; 6];
    /// Open on all sides but the ground.
    const SKY: [Side; 6] = [
        Side::Open,
        Side::Open,
        Side::Open,
        Side::Open,
        Side::Wall,
        Side::Open,
    ];

    fn grid(cells: [usize; 3], sides: [Side; 6]) -> FluidGrid {
        FluidGrid::new(FluidConfig {
            cells,
            cell_size: 1.0,
            origin: Vec3::ZERO,
            sides,
        })
        .unwrap()
    }

    fn still(_: Vec3, _: Vec3, _: f32) -> Vec3 {
        Vec3::ZERO
    }

    /// Weight of grains that add `w` times that of the air, on a slope of 30 degrees that
    /// falls toward +x, seen from a grid that lies on the slope.
    fn slope(_: Vec3, _: Vec3, c: f32) -> Vec3 {
        let (w, down) = (0.5, Vec3::new(0.5, 0.0, -0.866_025_4));
        down * (9.81 * w * c / (1.0 + w * c))
    }

    fn heap(at: Vec3) -> FluidSource {
        FluidSource {
            position: at,
            velocity: Vec3::ZERO,
            radius: 5.0,
            rate: 12.0,
        }
    }

    /// Amount of grains in cubic cells, and its centre in cells.
    fn amount(g: &FluidGrid) -> (f64, [f64; 3]) {
        let [nx, ny, _] = g.config.cells;
        let (mut sum, mut moment) = (0.0, [0.0; 3]);
        for (c, &v) in g.concentration().iter().enumerate() {
            let at = [c % nx, c / nx % ny, c / (nx * ny)];
            sum += f64::from(v);
            for a in 0..3 {
                moment[a] += f64::from(v) * (at[a] as f64 + 0.5);
            }
        }
        (sum, moment.map(|m| m / sum))
    }

    fn bits(g: &FluidGrid) -> Vec<u32> {
        let v = g.velocity().iter().flat_map(|v| v.to_array());
        let c = g.concentration().iter().copied();
        v.chain(c).map(f32::to_bits).collect()
    }

    /// Residual after each V-cycle compared with the start, for a right-hand side from a
    /// fixed seed.
    fn residuals(cells: [usize; 3], sides: [Side; 6]) -> Vec<f64> {
        let backend = CpuRayonBackend::new();
        let mut levels = Level::stack(cells, sides).unwrap();
        let [nx, ny, _] = cells;
        for (c, b) in levels[0].rhs.iter_mut().enumerate() {
            *b = hash3(
                (c % nx) as i32,
                (c / nx % ny) as i32,
                (c / (nx * ny)) as i32,
            ) - 0.5;
        }
        let closed = sides == CLOSED;
        if closed {
            remove_mean(&backend, &mut levels[0].rhs, nx).unwrap();
        }
        let norm = |levels: &mut [Level]| {
            levels[0].residual(&backend).unwrap();
            let rest = &levels[0].rest;
            (rest
                .iter()
                .map(|&v| f64::from(v) * f64::from(v))
                .sum::<f64>()
                / rest.len() as f64)
                .sqrt()
        };
        let start = norm(&mut levels);
        (0..8)
            .map(|_| {
                cycle(&backend, &mut levels, closed).unwrap();
                norm(&mut levels) / start
            })
            .collect()
    }

    fn converges(cells: [usize; 3], sides: [Side; 6]) {
        let r = residuals(cells, sides);
        println!(
            "{cells:?} {}: after 4 cycles {:.2e}, after 8 {:.2e}",
            if sides == CLOSED { "walls" } else { "open" },
            r[3],
            r[7]
        );
        assert!(r[3] < 1e-3 && r[7] < 1e-5, "{cells:?}: {r:?}");
    }

    #[test]
    fn the_pressure_converges_on_the_shape_of_the_issue() {
        converges([80, 128, 24], SKY);
    }

    #[test]
    fn the_pressure_converges_on_odd_and_flat_shapes_and_between_walls() {
        for cells in [[75, 45, 27], [128, 40, 8], [17, 130, 33], [96, 96, 1]] {
            converges(cells, SKY);
        }
        for cells in [[64, 48, 32], [45, 33, 19]] {
            converges(cells, CLOSED);
            converges(cells, OPEN);
        }
    }

    #[test]
    #[ignore = "slow in debug builds; run with --release -- --ignored --nocapture"]
    fn the_pressure_converges_on_large_grids() {
        for cells in [
            [80, 128, 24],
            [160, 128, 48],
            [128, 208, 48],
            [144, 256, 48],
            [160, 256, 48],
            [160, 256, 64],
            [161, 257, 65],
        ] {
            converges(cells, SKY);
        }
        converges([160, 256, 48], CLOSED);
        converges([160, 256, 48], OPEN);
    }

    #[test]
    fn a_right_hand_side_with_a_mean_is_solved_between_walls_apart_from_the_mean() {
        let backend = CpuRayonBackend::new();
        let mut levels = Level::stack([32, 24, 16], CLOSED).unwrap();
        for (c, b) in levels[0].rhs.iter_mut().enumerate() {
            // No pressure between walls has a constant right-hand side.
            *b = hash3(c as i32, 0, 0) - 0.5 + 3.0;
        }
        let mean = levels[0].rhs.iter().map(|&v| f64::from(v)).sum::<f64>() / 12288.0;
        let start = levels[0]
            .rhs
            .iter()
            .map(|&v| (f64::from(v) - mean).powi(2))
            .sum::<f64>();
        solve(&backend, &mut levels, CLOSED, CYCLES).unwrap();
        levels[0].residual(&backend).unwrap();
        let end: f64 = levels[0].rest.iter().map(|&v| f64::from(v).powi(2)).sum();
        assert!((end / start).sqrt() < 1e-3, "{}", (end / start).sqrt());
    }

    #[test]
    fn a_step_removes_the_divergence() {
        let mut g = grid([32, 48, 20], SKY);
        let jet = FluidSource {
            velocity: Vec3::new(3.0, 6.0, 1.0),
            ..heap(Vec3::new(16.0, 16.0, 6.0))
        };
        // The jet alone pushes into still air, which leaves rates near rate * speed / radius.
        g.step(&[jet], still, 0.1).unwrap();
        assert!(g.velocity().iter().any(|v| v.length() > 1.0));
        assert!(g.divergence_rms() < 1e-3, "{}", g.divergence_rms());
    }

    /// Grows a heavy cloud in a box and then leaves it alone. Returns the change of the
    /// amount per second.
    fn drift(sides: [Side; 6], seconds: usize) -> f64 {
        let mut g = grid([24, 24, 16], sides);
        let source = heap(Vec3::new(10.0, 12.0, 7.0));
        for _ in 0..10 {
            g.step(&[source], slope, 0.05).unwrap();
        }
        let start = amount(&g).0;
        assert!(start > 100.0);
        for _ in 0..20 * seconds {
            g.step(&[], slope, 0.05).unwrap();
        }
        (amount(&g).0 / start - 1.0) / seconds as f64
    }

    #[test]
    fn the_amount_stays_without_sources_and_outflow() {
        // Between walls nothing can leave, however ragged the cloud gets.
        let closed = drift(CLOSED, 4);
        println!("{closed:e} per second");
        assert!(closed.abs() < 1e-4, "{closed:e} per second");
    }

    #[test]
    fn a_uniform_wind_carries_a_blob_at_its_speed_and_out_of_the_box() {
        let sides = [
            Side::Open,
            Side::Open,
            Side::Wall,
            Side::Wall,
            Side::Wall,
            Side::Wall,
        ];
        let mut g = grid([32, 8, 8], sides);
        g.now.faces[0].fill(4.0);
        for (c, v) in g.now.dense.iter_mut().enumerate() {
            if (6..12).contains(&(c % 32)) {
                *v = 1.0;
            }
        }
        let (had, centre) = amount(&g);
        for _ in 0..40 {
            g.step(&[], still, 0.05).unwrap();
        }
        let (has, moved) = amount(&g);
        // 4 m/s for 2 s in cells of 1 m.
        assert!((moved[0] - centre[0] - 8.0).abs() < 0.05, "{moved:?}");
        assert!((has / had - 1.0).abs() < 1e-5);
        assert!(g
            .concentration()
            .iter()
            .all(|&c| (0.0..=1.0001).contains(&c)));
        // The wind is free of divergence and stays as it is.
        assert!(g
            .velocity()
            .iter()
            .all(|v| (*v - Vec3::X * 4.0).length() < 1e-4));
        // Clean air comes in and the blob leaves.
        for _ in 0..200 {
            g.step(&[], still, 0.05).unwrap();
        }
        assert!(amount(&g).0 < 1e-3 * had);
    }

    #[test]
    fn a_heavy_cloud_runs_down_a_slope_and_stays_near_the_ground() {
        // Walls left and right keep the spreading cloud in the box, like a gully.
        let mut sides = SKY;
        (sides[2], sides[3]) = (Side::Wall, Side::Wall);
        let mut g = grid([48, 16, 16], sides);
        let source = heap(Vec3::new(10.0, 8.0, 5.0));
        for _ in 0..10 {
            g.step(&[source], slope, 0.05).unwrap();
        }
        let (had, start) = amount(&g);
        for _ in 0..100 {
            g.step(&[], slope, 0.05).unwrap();
        }
        let (has, end) = amount(&g);
        let low: f64 = g.concentration()[..48 * 16 * 8]
            .iter()
            .map(|&c| f64::from(c))
            .sum();
        println!("from {start:?} to {end:?}, {} of it below 8 m", low / has);
        // A body of weight 0.33 on 30 degrees gains up to 1.6 m/s2, 20 m in 5 s from rest.
        assert!(end[0] > start[0] + 5.0);
        assert!(end[2] < start[2] && low / has > 0.85);
        assert!(has > 0.99 * had);
        assert!(g.concentration().iter().all(|&c| (0.0..=1.1).contains(&c)));
    }

    #[test]
    fn forces_on_all_the_air_end_in_the_pressure_or_move_it() {
        let gravity = |_: Vec3, _: Vec3, _: f32| Vec3::new(1.0, -2.0, -9.81);
        // Between walls the pressure holds the air up and nothing moves.
        let mut closed = grid([20, 14, 9], CLOSED);
        // With all sides open the same pull accelerates it as a whole only if it is even,
        // since the pressure is zero all around.
        let mut open = grid([20, 14, 9], OPEN);
        for _ in 0..5 {
            closed.step(&[], gravity, 0.02).unwrap();
            open.step(&[], gravity, 0.02).unwrap();
        }
        let fastest = closed.velocity().iter().map(|v| v.length());
        let fastest = fastest.fold(0.0, f32::max);
        assert!(fastest < 2e-3, "{fastest}");
        for v in open.velocity() {
            assert!((*v - Vec3::new(0.1, -0.2, -0.981)).length() < 1e-4, "{v}");
        }
    }

    #[test]
    fn a_source_pulls_toward_one_and_its_velocity_as_stated() {
        let mut g = grid([9, 9, 9], OPEN);
        let source = FluidSource {
            position: Vec3::splat(4.5),
            velocity: Vec3::ZERO,
            radius: 3.0,
            rate: 2.0,
        };
        g.step(&[source], still, 0.25).unwrap();
        let at = |i: usize| g.concentration()[(4 * 9 + 4) * 9 + i];
        // 1 - exp(-rate * w * dt) with w = 1 at the centre and (1 - 4/9)^2 two cells away.
        assert!((at(4) - 0.393_469_3).abs() < 1e-6);
        let off_centre = 1.0 - (-2.0 * (5.0_f64 / 9.0) * (5.0 / 9.0) * 0.25).exp();
        assert!((f64::from(at(6)) - off_centre).abs() < 1e-6, "{}", at(6));
        assert_eq!(at(7), 0.0);
    }

    #[test]
    fn one_and_three_threads_give_the_same_bits() {
        let run = |threads: usize| {
            let pool = rayon::ThreadPoolBuilder::new()
                .num_threads(threads)
                .build()
                .unwrap();
            pool.install(|| {
                // Large enough that every part of the step is split into tasks.
                let mut states = Vec::new();
                for sides in [SKY, CLOSED] {
                    let mut g = grid([32, 24, 16], sides);
                    let source = FluidSource {
                        velocity: Vec3::new(5.0, 1.0, 0.0),
                        ..heap(Vec3::new(10.0, 12.0, 6.0))
                    };
                    for _ in 0..6 {
                        g.step(&[source], slope, 0.1).unwrap();
                    }
                    states.push((g.state_hash(), bits(&g), g.divergence_rms().to_bits()));
                }
                states
            })
        };
        let one = run(1);
        assert_eq!(one, run(3));
        assert_eq!(one, run(8));
    }

    #[test]
    fn failed_steps_return_errors_and_leave_the_state_unchanged() {
        let mut g = grid([24, 16, 12], SKY);
        let source = heap(Vec3::new(8.0, 8.0, 4.0));
        for _ in 0..3 {
            g.step(&[source], slope, 0.05).unwrap();
        }
        let (hash, before) = (g.state_hash(), bits(&g));
        let bad = [
            FluidSource {
                position: Vec3::NAN,
                ..source
            },
            FluidSource {
                velocity: Vec3::INFINITY,
                ..source
            },
            FluidSource {
                radius: 0.0,
                ..source
            },
            FluidSource {
                radius: f32::NAN,
                ..source
            },
            FluidSource {
                rate: -1.0,
                ..source
            },
            FluidSource {
                rate: f32::INFINITY,
                ..source
            },
        ];
        for s in bad {
            assert!(g.step(&[s], slope, 0.05).is_err(), "{s:?}");
        }
        for dt in [-0.1, f32::NAN, f32::INFINITY, f32::MAX] {
            assert!(g.step(&[source], slope, dt).is_err(), "{dt}");
        }
        // A force that fails in one cell only, after the advection has run.
        for value in [f32::NAN, f32::INFINITY] {
            let one_bad_cell = |p: Vec3, _: Vec3, _: f32| {
                if p == Vec3::new(20.5, 9.5, 7.5) {
                    Vec3::splat(value)
                } else {
                    Vec3::ZERO
                }
            };
            assert!(g.step(&[source], one_bad_cell, 0.05).is_err());
        }
        // Finite input whose result is too fast or overflows.
        for value in [1e4, 3e38] {
            let hard = move |p: Vec3, _: Vec3, _: f32| Vec3::X * value * p.y;
            assert!(g.step(&[], hard, 1.0).is_err(), "{value}");
        }
        // The flow is too fast for a long step before it starts.
        let jet = FluidSource {
            velocity: Vec3::X * 30.0,
            ..source
        };
        assert!(g.step(&[jet], still, 1.0).is_err());
        assert_eq!((g.state_hash(), bits(&g)), (hash, before.clone()));
        g.step(&[source], slope, 0.0).unwrap();
        assert_eq!(bits(&g), before);
        g.step(&[source], slope, 0.05).unwrap();
        assert!(g.velocity().iter().all(|v| v.is_finite()));
    }

    #[test]
    fn a_radius_whose_square_is_zero_or_infinite_is_an_error() {
        let mut g = grid([9, 9, 9], SKY);
        let before = (g.state_hash(), bits(&g));
        // At the centre of a cell the first two would give 0 / 0.
        for radius in [1e-30, f32::from_bits(1), 1e20, f32::MAX, -1.0] {
            let source = FluidSource {
                radius,
                ..heap(Vec3::splat(4.5))
            };
            assert!(g.step(&[source], still, 0.05).is_err(), "{radius:e}");
            assert_eq!((g.state_hash(), bits(&g)), before, "{radius:e}");
        }
        // A square that is subnormal still works.
        let tiny = FluidSource {
            radius: 1e-22,
            ..heap(Vec3::splat(4.5))
        };
        g.step(&[tiny], still, 0.05).unwrap();
        assert!(g.concentration().iter().all(|c| c.is_finite()));
    }

    #[test]
    fn impossible_grids_are_errors() {
        let config = FluidConfig {
            cells: [8, 8, 8],
            cell_size: 1.0,
            origin: Vec3::ZERO,
            sides: OPEN,
        };
        for cells in [
            [0, 8, 8],
            [8, 8, 4097],
            [usize::MAX, 2, 2],
            [4096, 4096, 4096],
        ] {
            assert!(FluidGrid::new(FluidConfig { cells, ..config }).is_err());
        }
        for cell_size in [0.0, -1.0, f32::NAN, f32::INFINITY, 1e7] {
            assert!(FluidGrid::new(FluidConfig {
                cell_size,
                ..config
            })
            .is_err());
        }
        let origin = Vec3::new(f32::NAN, 0.0, 0.0);
        assert!(FluidGrid::new(FluidConfig { origin, ..config }).is_err());
        // Single cells and thin grids work.
        for cells in [[1, 1, 1], [1, 7, 2], [5, 1, 9]] {
            for sides in [OPEN, CLOSED] {
                let mut g = grid(cells, sides);
                g.step(&[heap(Vec3::ONE)], slope, 0.05).unwrap();
            }
        }
    }
}
