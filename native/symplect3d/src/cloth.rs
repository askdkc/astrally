//! Woven cloth as a grid of yarns, solved with extended position-based dynamics (XPBD).
//!
//! A [Fabric] holds physical properties in SI units, independent of the grid. A [Cloth]
//! is a sheet of that fabric. [Cloth::step_with] takes any air velocity field and any SDF
//! as closures, so the same wind and geometry can drive cloth, particles and renders.
//!
//! Each substep solves stretch and bending along whole weft and warp yarns with direct
//! banded solvers. Tension crosses the sheet at once, so a fine grid does not hang like
//! rubber. Shear is far softer and takes one Gauss-Seidel sweep. Raise the substeps if a
//! fine grid skews too easily.
//!
//! The solver works on fixed blocks of eight yarns and uses only `+ - * /` and `sqrt`,
//! which IEEE 754 rounds exactly. Its output bits do not depend on the thread count.
//!
//! A [Cloth] does not see itself or other sheets. A [LayeredClothWorld] holds several sheets
//! of any [Fabric] over a moving body and never lets two surfaces cross. It costs far more.

mod contact;
mod layered;

use std::array::from_fn;

use glam::{Vec2, Vec3};

use crate::backend::ComputeBackend;
use crate::math::Vec3SoA;
use crate::sdf::SdfSample;
use crate::yarn::{
    dot, lane3, Contact, Lane, Lane3, YarnProperties, Yarns, LANES, MIN_COMPLIANCE, MIN_LENGTH,
};

pub use contact::{count_mesh_intersections, count_points_inside, count_self_intersections};
pub use layered::{
    BodyCollider, ClothLayer, LayeredClothConfig, LayeredClothReport, LayeredClothStep,
    LayeredClothWorld, PinTarget, DENIM,
};

/// Smaller sheets run on the calling thread. Each substep has three short parallel phases
/// that wait for the slowest worker. On a busy host that costs more than it saves.
const PARALLEL_VERTICES: usize = 1 << 16;

/// Physical properties of a fabric in SI units, independent of the grid resolution.
///
/// The presets are representative values for telling fabrics apart, not measurements of
/// a particular cloth. Use struct update syntax to adjust them.
///
/// ```
/// use symplect3d::cloth::Fabric;
///
/// let canvas = Fabric { bending_rigidity: 2e-4, ..Fabric::LINEN };
/// let soaked = Fabric::COTTON.wet(1.5);
/// assert!(soaked.area_density > canvas.area_density);
/// ```
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Fabric {
    /// Mass per area in kg/m².
    pub area_density: f32,
    /// Force per width and strain along the columns axis in N/m.
    pub weft_stiffness: f32,
    /// Force per width and strain along the rows axis in N/m.
    pub warp_stiffness: f32,
    /// Resistance to skewing the weave in N/m.
    pub shear_stiffness: f32,
    /// Moment per width and curvature in N·m.
    pub bending_rigidity: f32,
    /// Internal friction as a time in seconds. A mode of angular frequency ω is damped
    /// by the ratio `damping * ω / 2`.
    pub damping: f32,
    /// Coulomb friction coefficient against colliders.
    pub friction: f32,
    /// Aerodynamic drag coefficient for air moving through the sheet's normal.
    pub drag: f32,
    /// Thickness in m. Colliders keep the middle of the sheet half of this away.
    pub thickness: f32,
}

impl Fabric {
    /// Light and limp, slides easily and catches every gust.
    pub const SILK: Self = Self {
        area_density: 0.06,
        weft_stiffness: 2000.0,
        warp_stiffness: 3000.0,
        shear_stiffness: 15.0,
        bending_rigidity: 2.5e-6,
        damping: 0.5e-3,
        friction: 0.25,
        drag: 1.2,
        thickness: 0.15e-3,
    };
    /// Crisp, barely stretches and holds broad folds.
    pub const LINEN: Self = Self {
        area_density: 0.19,
        weft_stiffness: 6000.0,
        warp_stiffness: 8000.0,
        shear_stiffness: 80.0,
        bending_rigidity: 2.2e-5,
        damping: 2e-3,
        friction: 0.4,
        drag: 1.0,
        thickness: 0.4e-3,
    };
    /// Plain dry cotton. See [Self::wet] for a soaked one.
    pub const COTTON: Self = Self {
        area_density: 0.14,
        weft_stiffness: 2500.0,
        warp_stiffness: 3500.0,
        shear_stiffness: 60.0,
        bending_rigidity: 8e-6,
        damping: 2e-3,
        friction: 0.45,
        drag: 1.1,
        thickness: 0.3e-3,
    };
    /// Heavy, thick and elastic with strong internal friction.
    pub const WOOL: Self = Self {
        area_density: 0.28,
        weft_stiffness: 600.0,
        warp_stiffness: 900.0,
        shear_stiffness: 40.0,
        bending_rigidity: 1.4e-5,
        damping: 4e-3,
        friction: 0.5,
        drag: 1.0,
        thickness: 1.2e-3,
    };

    /// The same fabric holding `water` kg of water per kg of dry cloth, about 1.5 when
    /// soaked. It gains that mass, turns limp, damps faster and grips more. The factors
    /// are a simple model, not measurements.
    pub fn wet(self, water: f32) -> Self {
        let water = water.max(0.0);
        Self {
            area_density: self.area_density * (1.0 + water),
            bending_rigidity: self.bending_rigidity / (1.0 + water),
            damping: self.damping * (1.0 + 2.0 * water),
            friction: self.friction * (1.0 + 0.5 * water),
            ..self
        }
    }

    fn validate(&self) -> Result<(), &'static str> {
        let positive = [
            self.area_density,
            self.weft_stiffness,
            self.warp_stiffness,
            self.shear_stiffness,
            self.bending_rigidity,
        ];
        let nonnegative = [self.damping, self.friction, self.drag, self.thickness];
        if positive.iter().all(|v| v.is_finite() && *v > 0.0)
            && nonnegative.iter().all(|v| v.is_finite() && *v >= 0.0)
        {
            Ok(())
        } else {
            Err("fabric needs finite positive density and stiffness, and no negative values")
        }
    }
}

/// Time step and environment of [Cloth::step_with]. The default is one frame at 30 fps.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct ClothStep {
    /// Duration of the whole step in seconds.
    pub dt: f32,
    /// Solver substeps within `dt`. More of them leave less error in the springs.
    pub substeps: u32,
    /// Gravity in m/s².
    pub gravity: Vec3,
    /// Air density in kg/m³. Zero gives a vacuum.
    pub air_density: f32,
}

impl Default for ClothStep {
    fn default() -> Self {
        Self {
            dt: 1.0 / 30.0,
            substeps: 16,
            gravity: Vec3::NEG_Y * 9.81,
            air_density: 1.2,
        }
    }
}

/// Triangles of a smooth surface over a [Cloth], for drawing. See [Cloth::refined_mesh].
#[derive(Debug, Clone)]
pub struct ClothMesh {
    /// Vertices per row.
    pub columns: usize,
    pub rows: usize,
    /// In m, row by row.
    pub positions: Vec<Vec3>,
    /// Unit normals of the surface with the orientation of [Cloth::normal], or zero where
    /// the surface is degenerate.
    pub normals: Vec<Vec3>,
    /// Two triangles per cell, wound so that their faces agree with the normals.
    pub triangles: Vec<[u32; 3]>,
}

/// Where the fabric of a [ClothMesh] lies on its sheet and which way it runs there, one
/// entry per vertex in the order of [ClothMesh::positions]. It is kept apart from the mesh,
/// so only those who ask for it pay its 20 bytes per vertex.
/// See [Cloth::refined_mesh_with_weave].
#[derive(Debug, Clone)]
pub struct ClothWeave {
    /// Place on the flat sheet from 0 to 1, `u` along the columns and `v` along the rows.
    pub uvs: Vec<Vec2>,
    /// Unit direction of the warp yarns towards larger `v`, at right angles to the normal,
    /// or zero where the normal is zero. `normal.cross(tangent)` points towards larger `u`,
    /// along the weft unless the weave is sheared.
    pub tangents: Vec<Vec3>,
}

/// A rectangular sheet of [Fabric] sampled at `columns * rows` vertices, row by row.
///
/// ```
/// use symplect3d::backend::CpuRayonBackend;
/// use symplect3d::cloth::{Cloth, ClothStep, Fabric};
/// use symplect3d::glam::{Vec2, Vec3};
/// use symplect3d::sdf::{sd_sphere, SdfSample};
///
/// // Drop a silk square onto a ball in a light breeze.
/// let place = |uv: Vec2| Vec3::new(uv.x - 0.25, 0.32, uv.y - 0.25);
/// let mut silk = Cloth::new(25, 25, Vec2::splat(0.5), Fabric::SILK, place)?;
/// let ball = |p: Vec3| SdfSample::new(sd_sphere(p, 0.3), 1);
/// for _ in 0..10 {
///     silk.step_with(&CpuRayonBackend::new(), ClothStep::default(), |_| Vec3::X, ball)?;
/// }
/// assert!(silk.positions.get(silk.index(12, 12)).y > 0.299);
/// assert!(silk.positions.get(silk.index(0, 0)).y < 0.25);
/// # Ok::<(), &'static str>(())
/// ```
#[derive(Debug, Clone)]
pub struct Cloth {
    /// Vertex positions in m. Keep them within about 10 m of the origin. By default gravity
    /// moves a vertex by only 0.04 mm per substep, which `f32` rounds off farther out.
    pub positions: Vec3SoA,
    pub velocities: Vec3SoA,
    columns: usize,
    rows: usize,
    spacing: Vec2,
    fabric: Fabric,
    /// Zero for pinned vertices.
    inv_mass: Vec<f32>,
}

impl Cloth {
    /// Builds a sheet at rest. `size` is its extent in m along the columns and the rows.
    /// `place` maps each flat position within `size` to world space. The rest shape is
    /// always the flat sheet, so a map that stretches it starts under tension.
    /// Both dimensions need at least two vertices, with at most 4,194,304 in total.
    /// The grid must give finite, positive vertex masses and inverse masses in `f32`.
    pub fn new(
        columns: usize,
        rows: usize,
        size: Vec2,
        fabric: Fabric,
        place: impl Fn(Vec2) -> Vec3,
    ) -> Result<Self, &'static str> {
        const MAX_VERTICES: usize = 1 << 22;
        let vertices = columns.saturating_mul(rows);
        if columns < 2 || rows < 2 || vertices > MAX_VERTICES {
            return Err("cloth needs 2 or more columns and rows, and at most 4194304 vertices");
        }
        if !size.is_finite() || size.min_element() <= 0.0 {
            return Err("cloth size must be finite and positive");
        }
        fabric.validate()?;
        let spacing = size / Vec2::new((columns - 1) as f32, (rows - 1) as f32);
        // The corner carries the smallest mass. Its reciprocal also catches an
        // overflowing cell mass, which would silently pin the entire sheet.
        let cell_mass = fabric.area_density * (spacing.x * spacing.y);
        let corner_inverse = 1.0 / (cell_mass * 0.5 * 0.5);
        if !corner_inverse.is_finite() || corner_inverse == 0.0 {
            return Err("cloth vertex masses and inverse masses must be finite and positive");
        }
        let mut cloth = Self {
            positions: Vec3SoA::with_capacity(vertices),
            velocities: Vec3SoA::with_capacity(vertices),
            columns,
            rows,
            spacing,
            fabric,
            inv_mass: Vec::with_capacity(vertices),
        };
        for row in 0..rows {
            for column in 0..columns {
                let p = place(Vec2::new(column as f32, row as f32) * cloth.spacing);
                if !p.is_finite() {
                    return Err("cloth placement must be finite");
                }
                cloth.positions.push(p);
                cloth.velocities.push(Vec3::ZERO);
                cloth.inv_mass.push(1.0 / cloth.vertex_mass(column, row));
            }
        }
        Ok(cloth)
    }

    pub fn columns(&self) -> usize {
        self.columns
    }

    pub fn rows(&self) -> usize {
        self.rows
    }

    pub fn fabric(&self) -> &Fabric {
        &self.fabric
    }

    /// Index of a vertex in the position and velocity buffers. Panics outside the grid.
    #[inline]
    pub fn index(&self, column: usize, row: usize) -> usize {
        assert!(column < self.columns && row < self.rows, "outside the grid");
        row * self.columns + column
    }

    /// Each vertex carries the fabric around it, so edges weigh half and corners a quarter.
    fn vertex_mass(&self, column: usize, row: usize) -> f32 {
        let share = |i: usize, count: usize| if i == 0 || i + 1 == count { 0.5 } else { 1.0 };
        let area = self.spacing.x * self.spacing.y;
        self.fabric.area_density * area * share(column, self.columns) * share(row, self.rows)
    }

    /// Stops a vertex and detaches it from all forces. It then moves at whatever value
    /// its entry in [Self::velocities] is given and drags the cloth along.
    pub fn pin(&mut self, column: usize, row: usize) {
        let i = self.index(column, row);
        self.inv_mass[i] = 0.0;
        self.velocities.set(i, Vec3::ZERO);
    }

    /// Lets a pinned vertex move freely again, starting at its current velocity.
    pub fn unpin(&mut self, column: usize, row: usize) {
        let i = self.index(column, row);
        self.inv_mass[i] = 1.0 / self.vertex_mass(column, row);
    }

    /// Unit normal from the neighbouring vertices, or zero where the sheet is degenerate.
    pub fn normal(&self, column: usize, row: usize) -> Vec3 {
        let at = |column, row| self.positions.get(self.index(column, row));
        let along_row = at((column + 1).min(self.columns - 1), row) - at(column.max(1) - 1, row);
        let along_column = at(column, (row + 1).min(self.rows - 1)) - at(column, row.max(1) - 1);
        along_column.cross(along_row).normalize_or_zero()
    }

    /// A finer mesh for drawing, with `factor` cells along each side of a cell of the
    /// sheet. The simulation does not change.
    ///
    /// The surface is the uniform cubic B-spline with the vertices as control points,
    /// continued beyond the border with mirrored points. It keeps flat and evenly
    /// stretched sheets and the four corners, but smooths everything else: it passes near
    /// the other vertices, pinned ones included, not through them. It does so even with a
    /// factor of 1, and it does not keep the sheet out of colliders.
    ///
    /// Fails for a factor of 0, for more than 67108864 vertices and for a state that is
    /// not finite.
    pub fn refined_mesh(&self, factor: usize) -> Result<ClothMesh, &'static str> {
        self.refine(factor, |_, _| {})
    }

    /// The mesh of [Self::refined_mesh] together with the fabric coordinates and the warp
    /// direction of each of its vertices, for textures and for sheen that follows the
    /// threads. Fails where [Self::refined_mesh] does.
    ///
    /// ```
    /// use symplect3d::cloth::{Cloth, Fabric};
    /// use symplect3d::glam::{Vec2, Vec3};
    ///
    /// // A flat sheet with the rows running towards +Z.
    /// let place = |uv: Vec2| Vec3::new(uv.x, 0.0, uv.y);
    /// let cloth = Cloth::new(3, 3, Vec2::ONE, Fabric::SILK, place)?;
    /// let (mesh, weave) = cloth.refined_mesh_with_weave(4)?;
    /// let last = mesh.positions.len() - 1;
    /// assert_eq!((weave.uvs[0], weave.uvs[last]), (Vec2::ZERO, Vec2::ONE));
    /// assert_eq!(weave.tangents[0], Vec3::Z);
    /// assert_eq!(mesh.normals[0].cross(weave.tangents[0]), Vec3::X);
    /// # Ok::<(), &'static str>(())
    /// ```
    pub fn refined_mesh_with_weave(
        &self,
        factor: usize,
    ) -> Result<(ClothMesh, ClothWeave), &'static str> {
        let (columns, rows) = self.refined_size(factor)?;
        let mut tangents = Vec::with_capacity(columns * rows);
        let mesh = self.refine(factor, |down, normal| {
            let flatten = |t: Vec3| (t - normal * t.dot(normal)).normalize_or_zero();
            // Where the weave is all but collapsed, the normal is mostly rounding error and
            // can lie near `down`. The second pass removes what the first one leaves.
            tangents.push(if normal == Vec3::ZERO {
                Vec3::ZERO
            } else {
                flatten(flatten(down))
            });
        })?;
        let mut uvs = Vec::with_capacity(columns * rows);
        for row in 0..rows {
            let v = row as f32 / (rows - 1) as f32;
            uvs.extend(
                (0..columns).map(|column| Vec2::new(column as f32 / (columns - 1) as f32, v)),
            );
        }
        Ok((mesh, ClothWeave { uvs, tangents }))
    }

    /// Columns and rows of the mesh refined by `factor`.
    fn refined_size(&self, factor: usize) -> Result<(usize, usize), &'static str> {
        const MAX_VERTICES: usize = 1 << 26;
        let fine = |n: usize| (n - 1).checked_mul(factor)?.checked_add(1);
        fine(self.columns)
            .zip(fine(self.rows))
            .filter(|&(c, r)| factor > 0 && c.checked_mul(r).is_some_and(|n| n <= MAX_VERTICES))
            .ok_or("cloth refinement needs a positive factor and at most 67108864 vertices")
    }

    /// Builds the refined mesh and hands `visit` the derivative down the rows and the normal
    /// of every vertex in order.
    fn refine(
        &self,
        factor: usize,
        mut visit: impl FnMut(Vec3, Vec3),
    ) -> Result<ClothMesh, &'static str> {
        let (columns, rows) = self.refined_size(factor)?;
        let p = &self.positions;
        if [p.x.len(), p.y.len(), p.z.len()] != [self.inv_mass.len(); 3] {
            return Err("cloth component lengths differ from the grid");
        }
        if !(0..p.len()).all(|i| p.get(i).is_finite()) {
            return Err("non-finite cloth state");
        }

        // Evaluate the tensor product one direction at a time: first along every row.
        let across = Spline::new(self.columns, factor);
        let along = Spline::new(self.rows, factor);
        let mut points = Vec::with_capacity(self.rows * columns);
        let mut slopes = Vec::with_capacity(self.rows * columns);
        for row in 0..self.rows {
            for sample in &across.samples {
                let at = |column| p.get(row * self.columns + column);
                let (point, slope) = sample.evaluate(self.columns, at);
                points.push(point);
                slopes.push(slope);
            }
        }
        let mut mesh = ClothMesh {
            columns,
            rows,
            positions: Vec::with_capacity(columns * rows),
            normals: Vec::with_capacity(columns * rows),
            triangles: Vec::with_capacity(2 * (columns - 1) * (rows - 1)),
        };
        for sample in &along.samples {
            for column in 0..columns {
                let at = |row| points[row * columns + column];
                let (point, down) = sample.evaluate(self.rows, at);
                let right = sample.blend(self.rows, |row| slopes[row * columns + column]);
                if !point.is_finite() {
                    return Err("non-finite refined cloth");
                }
                let normal = down.cross(right).normalize_or_zero();
                mesh.positions.push(point);
                mesh.normals.push(normal);
                visit(down, normal);
            }
        }
        for row in 1..rows {
            for column in 1..columns {
                let d = (row * columns + column) as u32;
                let [a, b, c] = [d - columns as u32 - 1, d - columns as u32, d - 1];
                mesh.triangles.push([a, c, b]);
                mesh.triangles.push([b, c, d]);
            }
        }
        Ok(mesh)
    }

    /// FNV-1a hash of the raw position and velocity bits, for reproducibility checks.
    pub fn state_hash(&self) -> u64 {
        [&self.positions, &self.velocities]
            .into_iter()
            .flat_map(|v| [&v.x, &v.y, &v.z])
            .flatten()
            .flat_map(|v| v.to_bits().to_le_bytes())
            .fold(0xcbf2_9ce4_8422_2325, |hash, byte| {
                (hash ^ u64::from(byte)).wrapping_mul(0x100_0000_01b3)
            })
    }

    /// Advances the cloth by `step.dt`.
    ///
    /// `air` returns the air velocity in m/s. With drag enabled it is sampled together
    /// with the cloth normal once per free vertex per step. Drag follows the velocity
    /// in every substep. `collider` is a static SDF in world space, evaluated once per
    /// free vertex per substep, plus four nearby samples for each contact normal.
    /// Use a distance of `f32::INFINITY` for open space. Contact normals require
    /// finite samples. A NaN or negative infinity fails the step. Colliders thinner than the
    /// distance travelled in one substep can be missed, and the cloth does not collide
    /// with itself. Both closures must be pure to keep the result reproducible.
    ///
    /// Sheets of 65,536 vertices or more use the workers of `backend`, smaller ones the
    /// calling thread. The state stays unchanged if the input is invalid or a result is
    /// not finite.
    pub fn step_with<B, A, C>(
        &mut self,
        backend: &B,
        step: ClothStep,
        air: A,
        collider: C,
    ) -> Result<(), &'static str>
    where
        B: ComputeBackend + ?Sized,
        A: Fn(Vec3) -> Vec3 + Send + Sync,
        C: Fn(Vec3) -> SdfSample + Send + Sync,
    {
        if !step.dt.is_finite() || step.dt < 0.0 || step.substeps == 0 {
            return Err("dt must be finite and nonnegative, with one or more substeps");
        }
        if !step.gravity.is_finite() || !step.air_density.is_finite() || step.air_density < 0.0 {
            return Err("gravity and air density must be finite, and air density nonnegative");
        }
        for field in [&self.positions, &self.velocities] {
            if [field.x.len(), field.y.len(), field.z.len()] != [self.inv_mass.len(); 3] {
                return Err("cloth component lengths differ from the grid");
            }
        }
        if step.dt == 0.0 {
            return Ok(());
        }
        let solver = Solver::new(self, &step)?;
        let columns = self.columns;
        let band = LANES * columns;
        let backend = (backend, self.inv_mass.len() >= PARALLEL_VERTICES);

        let mut wefts = vec![Weft::new(columns); self.rows.div_ceil(LANES)];
        run(backend, &mut wefts, |b, weft| {
            weft.load(self, b * LANES, &solver, &air)?;
            weft.yarns.factor_bending(solver.damping);
            Ok(())
        })?;
        let mut warps = vec![Yarns::new(self.rows); columns.div_ceil(LANES)];
        run(backend, &mut warps, |b, warp| {
            load_masses(warp, &solver.warp, columns, b * LANES, |row, column| {
                self.inv_mass[row * columns + column]
            });
            warp.factor_bending(solver.damping);
            Ok(())
        })?;

        let mut now = self.positions.clone();
        let mut old = self.positions.clone();
        for substep in 0..step.substeps {
            // Finish the previous substep, apply the forces and solve all weft yarns.
            let mut rows: Vec<_> = wefts
                .iter_mut()
                .zip(now.chunks_mut(0, band).zip(old.chunks_mut(0, band)))
                .collect();
            run(backend, &mut rows, |_, (weft, (now, old))| {
                weft.gather(now, columns);
                if substep > 0 {
                    weft.yarns
                        .finish(&mut weft.velocity, &solver.contact, &collider)?;
                }
                weft.predict(&solver);
                weft.yarns.solve(solver.damping);
                scatter_rows(&weft.yarns.now, now, columns);
                scatter_rows(&weft.yarns.old, old, columns);
                Ok(())
            })?;

            // The warp yarns cross all rows. Solve them in their own buffers.
            run(backend, &mut warps, |b, warp| {
                gather_columns(warp, &now, &old, b * LANES, columns);
                warp.solve(solver.damping);
                Ok(())
            })?;

            // Write them back and solve the shear springs within each block of rows,
            // then the ones that cross from one block to the next.
            let [ox, oy, oz] = [&old.x[..], &old.y, &old.z];
            let shear = |now: &mut [&mut [f32]; 3], first: usize, rows: usize| {
                let start = first * columns;
                let old = [&ox[start..], &oy[start..], &oz[start..]];
                for row in 0..rows.saturating_sub(1) {
                    solver.shear_row(now, old, &self.inv_mass[start..], row * columns, columns);
                }
            };
            let mut rows: Vec<_> = now.chunks_mut(0, band).collect();
            run(backend, &mut rows, |b, now| {
                scatter_columns(&warps, now, b * LANES, columns);
                shear(now, b * LANES, now[0].len() / columns);
                Ok(())
            })?;
            // Too little work to be worth waiting for the workers once more.
            let seams = now.chunks_mut(band.min(self.inv_mass.len()) - columns, band);
            for (b, mut now) in seams.enumerate() {
                // The last row of the sheet has no next row.
                if now[0].len() > columns {
                    shear(&mut now, b * LANES + LANES - 1, 2);
                }
            }
        }

        // The last substep no longer needs the row-major old positions.
        let mut velocities = old;
        let mut rows: Vec<_> = wefts
            .iter_mut()
            .zip(now.chunks_mut(0, band).zip(velocities.chunks_mut(0, band)))
            .collect();
        run(backend, &mut rows, |_, (weft, (now, velocities))| {
            weft.gather(now, columns);
            weft.yarns
                .finish(&mut weft.velocity, &solver.contact, &collider)?;
            scatter_rows(&weft.yarns.now, now, columns);
            scatter_rows(&weft.velocity, velocities, columns);
            // Also check velocities and moving pins, which skip the collider.
            let finite = |v: &[&mut [f32]; 3]| v.iter().all(|v| v.iter().all(|v| v.is_finite()));
            if finite(now) && finite(velocities) {
                Ok(())
            } else {
                Err("non-finite cloth update")
            }
        })?;
        self.positions = now;
        self.velocities = velocities;
        Ok(())
    }
}

/// Sample positions of a uniform cubic B-spline through `count` control points.
struct Spline {
    samples: Vec<SplineSample>,
}

/// One position: the segment it lies in and the weights of the four points around it.
struct SplineSample {
    segment: usize,
    weights: [f32; 4],
    /// Derivative of the weights by the parameter of the segment.
    slopes: [f32; 4],
}

impl Spline {
    fn new(count: usize, factor: usize) -> Self {
        let samples = (0..=(count - 1) * factor)
            .map(|k| {
                // The last sample ends the last segment instead of starting another.
                let segment = (k / factor).min(count - 2);
                let s = (k - segment * factor) as f32 / factor as f32;
                let r = 1.0 - s;
                SplineSample {
                    segment,
                    weights: [
                        r * r * r,
                        (3.0 * s - 6.0) * s * s + 4.0,
                        ((3.0 - 3.0 * s) * s + 3.0) * s + 1.0,
                        s * s * s,
                    ]
                    .map(|w| w / 6.0),
                    slopes: [
                        -r * r,
                        (3.0 * s - 4.0) * s,
                        (2.0 - 3.0 * s) * s + 1.0,
                        s * s,
                    ]
                    .map(|w| w * 0.5),
                }
            })
            .collect();
        Self { samples }
    }
}

impl SplineSample {
    /// The four control points, with mirrored ones beyond the ends.
    fn points(&self, count: usize, at: impl Fn(usize) -> Vec3) -> [Vec3; 4] {
        let i = self.segment;
        let before = if i == 0 {
            at(0) * 2.0 - at(1)
        } else {
            at(i - 1)
        };
        let after = if i + 2 == count {
            at(count - 1) * 2.0 - at(count - 2)
        } else {
            at(i + 2)
        };
        [before, at(i), at(i + 1), after]
    }

    fn blend(&self, count: usize, at: impl Fn(usize) -> Vec3) -> Vec3 {
        let p = self.points(count, at);
        let w = self.weights;
        p[0] * w[0] + p[1] * w[1] + p[2] * w[2] + p[3] * w[3]
    }

    /// Value and derivative.
    fn evaluate(&self, count: usize, at: impl Fn(usize) -> Vec3) -> (Vec3, Vec3) {
        let p = self.points(count, at);
        let (w, d) = (self.weights, self.slopes);
        // The slope weights add up to zero, so differences from one point lose less to
        // rounding and give exactly zero for equal points.
        (
            p[0] * w[0] + p[1] * w[1] + p[2] * w[2] + p[3] * w[3],
            (p[0] - p[1]) * d[0] + (p[2] - p[1]) * d[2] + (p[3] - p[1]) * d[3],
        )
    }
}

/// Runs a kernel on every block of yarns, on the backend's workers only if `parallel`.
fn run<B, T, F>(
    (backend, parallel): (&B, bool),
    blocks: &mut [T],
    kernel: F,
) -> Result<(), &'static str>
where
    B: ComputeBackend + ?Sized,
    T: Send,
    F: Fn(usize, &mut T) -> Result<(), &'static str> + Send + Sync,
{
    if parallel {
        backend.try_for_each_mut(blocks, kernel)
    } else {
        blocks
            .iter_mut()
            .enumerate()
            .try_for_each(|(i, block)| kernel(i, block))
    }
}

/// Constants of one step.
struct Solver {
    weft: YarnProperties,
    warp: YarnProperties,
    shear: YarnProperties,
    /// Damping time in substeps.
    damping: f32,
    contact: Contact,
    /// Velocity gained from gravity per substep.
    fall: [f32; 3],
    /// Fraction of the relative air speed gained per substep and m/s.
    drag: f32,
}

impl Solver {
    fn new(cloth: &Cloth, step: &ClothStep) -> Result<Self, &'static str> {
        let f = &cloth.fabric;
        let h = step.dt / step.substeps as f32;
        let h2 = h * h;
        let (dx, dy) = (cloth.spacing.x, cloth.spacing.y);
        let stiffest = MIN_COMPLIANCE / (f.area_density * dx * dy);
        let yarn = |along: f32, across: f32, stiffness: f32| YarnProperties {
            rest: along,
            stretch: (along / (stiffness * across * h2)).max(stiffest),
            bend: (along * along * along / (f.bending_rigidity * across * h2)).max(stiffest),
        };
        let diagonal2 = dx * dx + dy * dy;
        let solver = Self {
            weft: yarn(dx, dy, f.weft_stiffness),
            warp: yarn(dy, dx, f.warp_stiffness),
            // Two diagonals per cell store the energy of the skewed weave.
            shear: YarnProperties {
                rest: diagonal2.sqrt(),
                stretch: 2.0 * dx * dy / (f.shear_stiffness * diagonal2 * h2),
                bend: 0.0,
            },
            damping: f.damping / h,
            contact: Contact {
                substep: h,
                friction: f.friction,
                clearance: 0.5 * f.thickness,
            },
            fall: (step.gravity * h).to_array(),
            drag: 0.5 * step.air_density * f.drag / f.area_density * h,
        };
        let coefficients = [
            solver.weft.stretch,
            solver.weft.bend,
            solver.warp.stretch,
            solver.warp.bend,
            solver.shear.rest,
            solver.shear.stretch,
        ];
        if coefficients.iter().any(|&c| !c.is_finite() || c <= 0.0)
            || !solver.damping.is_finite()
            || !solver.drag.is_finite()
            || !solver.fall.iter().all(|v| v.is_finite())
        {
            return Err("cloth solver coefficients out of range");
        }
        Ok(solver)
    }

    /// Both diagonals of every cell between a row and the next. The springs of one
    /// diagonal share no vertex, so their order cannot matter.
    fn shear_row(
        &self,
        now: &mut [&mut [f32]; 3],
        old: [&[f32]; 3],
        inv_mass: &[f32],
        row: usize,
        columns: usize,
    ) {
        for (a, b) in [(row, row + columns + 1), (row + 1, row + columns)] {
            let mut i = 0;
            while i + LANES < columns {
                self.springs::<LANES>(now, old, inv_mass, [a + i, b + i]);
                i += LANES;
            }
            if i + 4 < columns {
                self.springs::<4>(now, old, inv_mass, [a + i, b + i]);
                i += 4;
            }
            while i + 1 < columns {
                self.springs::<1>(now, old, inv_mass, [a + i, b + i]);
                i += 1;
            }
        }
    }

    /// Solves N independent shear springs between consecutive vertices from `a` and `b`.
    #[inline(always)]
    fn springs<const N: usize>(
        &self,
        now: &mut [&mut [f32]; 3],
        old: [&[f32]; 3],
        inv_mass: &[f32],
        [a, b]: [usize; 2],
    ) {
        fn load<const N: usize>(v: &[f32], at: usize) -> [f32; N] {
            let v = &v[at..at + N];
            from_fn(|l| v[l])
        }
        let (wa, wb) = (load::<N>(inv_mass, a), load::<N>(inv_mass, b));
        let (pa, pb): ([[f32; N]; 3], [[f32; N]; 3]) =
            (from_fn(|c| load(now[c], a)), from_fn(|c| load(now[c], b)));
        let (qa, qb): ([[f32; N]; 3], [[f32; N]; 3]) =
            (from_fn(|c| load(old[c], a)), from_fn(|c| load(old[c], b)));
        let d: [[f32; N]; 3] = from_fn(|c| from_fn(|l| pb[c][l] - pa[c][l]));
        let pull: [f32; N] = from_fn(|l| {
            let length = (d[0][l] * d[0][l] + d[1][l] * d[1][l] + d[2][l] * d[2][l])
                .sqrt()
                .max(MIN_LENGTH);
            let moved = |c: usize| d[c][l] * (d[c][l] - (qb[c][l] - qa[c][l]));
            let rate = (moved(0) + moved(1) + moved(2)) / length;
            let error = length - self.shear.rest + self.damping * rate;
            error / (((1.0 + self.damping) * (wa[l] + wb[l]) + self.shear.stretch) * length)
        });
        for c in 0..3 {
            let (na, nb): ([f32; N], [f32; N]) = (
                from_fn(|l| pa[c][l] + wa[l] * pull[l] * d[c][l]),
                from_fn(|l| pb[c][l] - wb[l] * pull[l] * d[c][l]),
            );
            now[c][a..a + N].copy_from_slice(&na);
            now[c][b..b + N].copy_from_slice(&nb);
        }
    }
}

/// Eight neighbouring weft yarns with the velocity and air data of their vertices.
#[derive(Clone)]
struct Weft {
    yarns: Yarns,
    velocity: Vec<Lane3>,
    normal: Vec<Lane3>,
    /// Air speed along the normal.
    draft: Vec<Lane>,
}

impl Weft {
    fn new(columns: usize) -> Self {
        Self {
            yarns: Yarns::new(columns),
            velocity: vec![Lane3::default(); columns],
            normal: vec![Lane3::default(); columns],
            draft: vec![Lane::default(); columns],
        }
    }

    fn load(
        &mut self,
        cloth: &Cloth,
        first: usize,
        solver: &Solver,
        air: &impl Fn(Vec3) -> Vec3,
    ) -> Result<(), &'static str> {
        let rows = LANES.min(cloth.rows - first);
        let mass = |column, row| cloth.inv_mass[cloth.index(column, row)];
        load_masses(&mut self.yarns, &solver.weft, cloth.rows, first, mass);
        for column in 0..cloth.columns {
            for l in 0..rows {
                let i = cloth.index(column, first + l);
                let position = cloth.positions.get(i);
                let velocity = cloth.velocities.get(i);
                if !position.is_finite() || !velocity.is_finite() {
                    return Err("non-finite cloth state");
                }
                if solver.drag > 0.0 && cloth.inv_mass[i] > 0.0 {
                    let normal = cloth.normal(column, first + l);
                    let draft = air(position).dot(normal);
                    if !draft.is_finite() {
                        return Err("non-finite cloth air velocity");
                    }
                    self.draft[column][l] = draft;
                    for c in 0..3 {
                        self.normal[column][c][l] = normal[c];
                    }
                }
                for c in 0..3 {
                    self.velocity[column][c][l] = velocity[c];
                }
            }
        }
        Ok(())
    }

    fn gather(&mut self, now: &[&mut [f32]; 3], columns: usize) {
        for (c, from) in now.iter().enumerate() {
            for (l, row) in from.chunks_exact(columns).enumerate() {
                for (to, from) in self.yarns.now.iter_mut().zip(row) {
                    to[c][l] = *from;
                }
            }
        }
    }

    /// Applies gravity and drag, then moves every vertex along its velocity. The drag is
    /// implicit in the relative speed, so light fabric stays stable in strong wind.
    fn predict(&mut self, solver: &Solver) {
        for i in 0..self.velocity.len() {
            let (v, n, w) = (self.velocity[i], self.normal[i], self.yarns.inv_mass[i]);
            let speed = dot(&v, &n);
            let gain: Lane = from_fn(|l| {
                let relative = self.draft[i][l] - speed[l];
                let drag = solver.drag * relative.abs();
                relative * drag / (1.0 + drag)
            });
            let v = lane3(|c, l| {
                if w[l] > 0.0 {
                    v[c][l] + solver.fall[c] + n[c][l] * gain[l]
                } else {
                    v[c][l]
                }
            });
            let old = self.yarns.now[i];
            self.yarns.old[i] = old;
            self.yarns.now[i] = lane3(|c, l| old[c][l] + v[c][l] * solver.contact.substep);
        }
    }
}

/// Takes the yarns from `first` out of `count` in total.
fn load_masses(
    yarns: &mut Yarns,
    properties: &YarnProperties,
    count: usize,
    first: usize,
    at: impl Fn(usize, usize) -> f32,
) {
    for l in 0..LANES.min(count - first) {
        let yarn = first + l;
        // Yarns on the edge carry half the width and get twice the compliance.
        let edge = yarn == 0 || yarn + 1 == count;
        yarns.set_lane(l, properties, if edge { 2.0 } else { 1.0 });
        for (node, w) in yarns.inv_mass.iter_mut().enumerate() {
            w[l] = at(node, yarn);
        }
    }
}

fn gather_columns(yarns: &mut Yarns, now: &Vec3SoA, old: &Vec3SoA, first: usize, columns: usize) {
    let width = LANES.min(columns - first);
    for (to, from) in [(&mut yarns.now, now), (&mut yarns.old, old)] {
        for (c, from) in [&from.x, &from.y, &from.z].into_iter().enumerate() {
            for (to, from) in to.iter_mut().zip(from.chunks_exact(columns)) {
                copy_lane(&mut to[c][..width], &from[first..]);
            }
        }
    }
}

/// Fills `to`, which holds one lane or less. The constant size of a full lane turns the
/// copy into two moves instead of a library call.
#[inline(always)]
fn copy_lane(to: &mut [f32], from: &[f32]) {
    if to.len() == LANES {
        to.copy_from_slice(&from[..LANES]);
    } else {
        to.copy_from_slice(&from[..to.len()]);
    }
}

fn scatter_rows(from: &[Lane3], to: &mut [&mut [f32]; 3], columns: usize) {
    for (c, to) in to.iter_mut().enumerate() {
        for (l, row) in to.chunks_exact_mut(columns).enumerate() {
            for (to, from) in row.iter_mut().zip(from) {
                *to = from[c][l];
            }
        }
    }
}

fn scatter_columns(from: &[Yarns], to: &mut [&mut [f32]; 3], first: usize, columns: usize) {
    for (c, to) in to.iter_mut().enumerate() {
        for (r, row) in to.chunks_exact_mut(columns).enumerate() {
            for (to, yarns) in row.chunks_mut(LANES).zip(from) {
                copy_lane(to, &yarns.now[first + r][c]);
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::backend::CpuRayonBackend;

    const VACUUM: ClothStep = ClothStep {
        dt: 1.0 / 30.0,
        substeps: 16,
        gravity: Vec3::ZERO,
        air_density: 0.0,
    };

    fn open_space(_: Vec3) -> SdfSample {
        SdfSample::new(f32::INFINITY, 0)
    }

    fn still_air(_: Vec3) -> Vec3 {
        Vec3::ZERO
    }

    fn advance(cloth: &mut Cloth, step: ClothStep, steps: u32) {
        for _ in 0..steps {
            cloth
                .step_with(&CpuRayonBackend, step, still_air, open_space)
                .unwrap();
        }
    }

    /// Total mass, momentum and angular momentum about the origin.
    fn momentum(cloth: &Cloth) -> (f32, Vec3, Vec3) {
        let (mut mass, mut linear, mut angular) = (0.0, Vec3::ZERO, Vec3::ZERO);
        for (i, w) in cloth.inv_mass.iter().enumerate() {
            let p = cloth.velocities.get(i) / *w;
            mass += 1.0 / w;
            linear += p;
            angular += cloth.positions.get(i).cross(p);
        }
        (mass, linear, angular)
    }

    #[test]
    fn hanging_cloth_stretches_by_the_analytic_amount_on_any_grid() {
        // A sheet under its own weight grows by density * g * height² / (2 * stiffness).
        let fabric = Fabric {
            warp_stiffness: 60.0,
            shear_stiffness: 0.1,
            damping: 0.02,
            ..Fabric::COTTON
        };
        let expected = fabric.area_density * 9.81 / (2.0 * fabric.warp_stiffness);
        for (columns, rows) in [(3, 9), (10, 17), (5, 66)] {
            let place = |uv: Vec2| Vec3::new(uv.x, -uv.y, 0.0);
            let mut cloth = Cloth::new(columns, rows, Vec2::new(0.2, 1.0), fabric, place).unwrap();
            for column in 0..columns {
                cloth.pin(column, 0);
            }
            advance(&mut cloth, ClothStep::default(), 30);
            for column in 0..columns {
                let bottom = cloth.positions.get(cloth.index(column, rows - 1));
                let grown = -bottom.y - 1.0;
                assert!(
                    (grown / expected - 1.0).abs() < 0.03,
                    "{columns}x{rows}, column {column}: {grown} m instead of {expected} m"
                );
                let top = cloth.positions.get(column);
                assert_eq!(
                    top,
                    place(Vec2::new(0.2 / (columns - 1) as f32 * column as f32, 0.0))
                );
            }
        }
    }

    #[test]
    fn clamped_strip_sags_like_a_cantilever_at_any_spacing_and_in_both_directions() {
        let fabric = Fabric {
            damping: 0.02,
            ..Fabric::LINEN
        };
        let step = ClothStep {
            dt: 1.0 / 60.0,
            substeps: 40,
            ..ClothStep::default()
        };
        for (segments, along_rows) in [(10, false), (10, true), (20, false)] {
            // Two pinned lines clamp the slope. The strip can bend from halfway between them.
            let spacing = 0.02 / segments as f32;
            let length = 0.02 + 0.5 * spacing;
            let (long, wide) = (segments + 2, 4);
            let flat = Vec2::new((long - 1) as f32 * spacing, 0.006);
            let (columns, rows, size) = if along_rows {
                (wide, long, Vec2::new(flat.y, flat.x))
            } else {
                (long, wide, flat)
            };
            let place = |uv: Vec2| Vec3::new(uv.x, 0.0, uv.y);
            let mut cloth = Cloth::new(columns, rows, size, fabric, place).unwrap();
            for line in 0..2 {
                for i in 0..wide {
                    let (column, row) = if along_rows { (i, line) } else { (line, i) };
                    cloth.pin(column, row);
                }
            }
            advance(&mut cloth, step, 20);
            // The tip drops by density * g * length⁴ / (8 * rigidity).
            let expected = fabric.area_density * 9.81 * length.powi(4) / (8.0 * 2.2e-5);
            let drop = -cloth.positions.get(cloth.positions.len() - 1).y;
            assert!(
                (drop / expected - 1.0).abs() < 0.03,
                "{segments} segments: {drop} m instead of {expected} m"
            );
        }
    }

    #[test]
    fn free_cloth_keeps_its_momentum_and_loses_energy() {
        let place = |uv: Vec2| Vec3::new(uv.x - 0.2, 0.02 * (uv.x * 30.0).sin(), uv.y - 0.3);
        let mut cloth = Cloth::new(13, 19, Vec2::new(0.4, 0.6), Fabric::WOOL, place).unwrap();
        for i in 0..cloth.positions.len() {
            let p = cloth.positions.get(i);
            let kick = Vec3::new(p.z, (i % 5) as f32 * 0.1, -p.x) + Vec3::X * 0.3;
            cloth.velocities.set(i, kick);
        }
        let energy = |cloth: &Cloth| {
            let speed2 = |i| cloth.velocities.get(i).length_squared();
            (0..cloth.positions.len())
                .map(|i| 0.5 * speed2(i) / cloth.inv_mass[i])
                .sum::<f32>()
        };
        let (mass, linear, angular) = momentum(&cloth);
        assert!((mass - 0.28 * 0.24).abs() < 1e-5);
        let before = energy(&cloth);
        advance(&mut cloth, VACUUM, 30);
        let (_, linear_after, angular_after) = momentum(&cloth);
        assert!(linear.distance(linear_after) < 1e-3 * linear.length());
        assert!(
            angular.distance(angular_after) < 0.03 * angular.length(),
            "{angular} became {angular_after}"
        );
        assert!(energy(&cloth) < before);
    }

    #[test]
    fn a_flat_free_sheet_falls_without_any_deformation() {
        let place = |uv: Vec2| Vec3::new(uv.x, 1.0, uv.y);
        let mut cloth = Cloth::new(9, 10, Vec2::ONE, Fabric::SILK, place).unwrap();
        let step = ClothStep {
            gravity: Vec3::NEG_Y * 9.81,
            ..VACUUM
        };
        advance(&mut cloth, step, 6);
        // Semi-implicit Euler over n substeps falls g * dt² * n * (n + 1) / 2.
        let h = step.dt / 16.0;
        let y = 1.0 - 9.81 * h * h * (96.0 * 97.0 / 2.0);
        for i in 0..cloth.positions.len() {
            let (p, rest) = (
                cloth.positions.get(i),
                place(Vec2::new((i % 9) as f32 / 8.0, (i / 9) as f32 / 9.0)),
            );
            assert!(p.distance(rest.with_y(y)) < 1e-4, "vertex {i}: {p}");
        }
    }

    #[test]
    fn friction_holds_a_sheet_until_the_slope_is_too_steep() {
        // Tilt gravity instead of the ground. Coulomb friction holds up to tan(angle) = 0.4.
        let ground = |p: Vec3| SdfSample::new(p.y, 1);
        let rest = 0.5 * Fabric::LINEN.thickness;
        for (slope, slides) in [(0.36_f32, false), (0.6, true)] {
            let place = |uv: Vec2| Vec3::new(uv.x, rest, uv.y);
            let mut cloth = Cloth::new(10, 9, Vec2::splat(0.2), Fabric::LINEN, place).unwrap();
            let angle = slope.atan();
            let step = ClothStep {
                gravity: Vec3::new(angle.sin(), -angle.cos(), 0.0) * 9.81,
                ..VACUUM
            };
            for _ in 0..15 {
                cloth
                    .step_with(&CpuRayonBackend, step, still_air, ground)
                    .unwrap();
            }
            let moved = cloth.positions.get(0).x;
            // Sliding for half a second at g * (sin - 0.4 * cos).
            let expected = 0.5 * 9.81 * (angle.sin() - 0.4 * angle.cos()) * 0.25;
            if slides {
                assert!(
                    (moved / expected - 1.0).abs() < 0.05,
                    "{moved} vs {expected}"
                );
            } else {
                assert!(moved.abs() < 1e-4, "{moved}");
            }
            for i in 0..cloth.positions.len() {
                assert!((cloth.positions.get(i).y - rest).abs() < 2e-5);
            }
        }
    }

    #[test]
    fn wind_drives_the_sheet_to_the_air_speed_and_lighter_fabric_faster() {
        let wind = Vec3::new(0.0, 0.0, 40.0);
        let speeds = [Fabric::SILK, Fabric::COTTON, Fabric::COTTON.wet(1.5)].map(|fabric| {
            let place = |uv: Vec2| Vec3::new(uv.x, uv.y, 0.0);
            let mut cloth = Cloth::new(9, 9, Vec2::splat(0.5), fabric, place).unwrap();
            let step = ClothStep {
                air_density: 1.2,
                ..VACUUM
            };
            let mut speeds = [0.0; 2];
            for frame in 0..60 {
                cloth
                    .step_with(&CpuRayonBackend, step, |_| wind, open_space)
                    .unwrap();
                let speed = momentum(&cloth).1.z / momentum(&cloth).0;
                // Implicit drag never overshoots the wind, however light the fabric.
                assert!(speed > 0.0 && speed < 40.0);
                if frame == 0 {
                    speeds[0] = speed;
                }
                speeds[1] = speed;
            }
            speeds
        });
        assert!(speeds[0][0] > speeds[1][0] && speeds[1][0] > speeds[2][0]);
        assert!(speeds[0][1] > 38.0, "{speeds:?}");
    }

    #[test]
    fn a_moving_pin_drags_the_cloth_along() {
        let place = |uv: Vec2| Vec3::new(uv.x, 0.0, uv.y);
        let mut cloth = Cloth::new(9, 17, Vec2::new(0.2, 0.4), Fabric::LINEN, place).unwrap();
        for column in 0..9 {
            cloth.pin(column, 0);
            cloth.velocities.set(column, Vec3::NEG_Z * 0.5);
        }
        advance(&mut cloth, VACUUM, 60);
        for column in 0..9 {
            // One metre in two seconds, and the far edge keeps up with the length of the sheet.
            let far = cloth.positions.get(cloth.index(column, 16));
            assert!((cloth.positions.get(column).z + 1.0).abs() < 1e-3);
            assert!((far.z + 0.6).abs() < 0.02, "{far}");
        }
        cloth.unpin(0, 0);
        assert_eq!(
            cloth.inv_mass[0].to_bits(),
            cloth.inv_mass[8 + 16 * 9].to_bits()
        );
    }

    #[test]
    fn bad_collider_samples_abort_the_whole_step() {
        let place = |uv: Vec2| Vec3::new(uv.x, 0.0, uv.y);
        let mut cloth = Cloth::new(10, 9, Vec2::ONE, Fabric::LINEN, place).unwrap();
        let before = cloth.state_hash();
        let step = ClothStep {
            substeps: 2,
            ..ClothStep::default()
        };
        // Only the last vertex in the second substep encounters the bad sample.
        for bad in [f32::NAN, f32::NEG_INFINITY] {
            let collider = |p: Vec3| {
                if p.x > 0.99 && p.z > 0.99 && p.y < -0.005 {
                    SdfSample::new(bad, 1)
                } else {
                    open_space(p)
                }
            };
            assert!(cloth
                .step_with(&CpuRayonBackend, step, still_air, collider)
                .is_err());
            assert_eq!(cloth.state_hash(), before);
        }
        // A valid distance at the vertex can still have invalid normal samples.
        let bad_normal = |p: Vec3| SdfSample::new(if p.y == 0.0 { 0.0 } else { f32::NAN }, 1);
        assert!(cloth
            .step_with(&CpuRayonBackend, VACUUM, still_air, bad_normal)
            .is_err());
        assert_eq!(cloth.state_hash(), before);
    }

    #[test]
    fn callbacks_skip_pins_padding_and_disabled_drag() {
        use std::sync::atomic::{AtomicUsize, Ordering};

        let place = |uv: Vec2| Vec3::new(uv.x, 0.0, uv.y);
        let mut cloth = Cloth::new(3, 10, Vec2::ONE, Fabric::SILK, place).unwrap();
        cloth.pin(0, 0);
        let wind_samples = AtomicUsize::new(0);
        let distances = AtomicUsize::new(0);
        let air = |p| {
            assert_ne!(p, Vec3::ZERO);
            wind_samples.fetch_add(1, Ordering::Relaxed);
            Vec3::ZERO
        };
        let ground = |p: Vec3| {
            assert_ne!(p, Vec3::ZERO);
            distances.fetch_add(1, Ordering::Relaxed);
            SdfSample::new(p.y, 1)
        };
        // One SDF query plus four normal probes at each of 29 contacts.
        let step = ClothStep {
            substeps: 1,
            air_density: 1.2,
            ..VACUUM
        };
        cloth
            .step_with(&CpuRayonBackend, step, air, ground)
            .unwrap();
        assert_eq!(wind_samples.load(Ordering::Relaxed), 29);
        assert_eq!(distances.load(Ordering::Relaxed), 29 * 5);
        cloth
            .step_with(&CpuRayonBackend, VACUUM, air, open_space)
            .unwrap();
        assert_eq!(wind_samples.load(Ordering::Relaxed), 29);
    }

    #[test]
    fn vertex_mass_and_its_inverse_must_be_representable() {
        for side in [1e-22, 1e-19, 1e21] {
            // Overflowing mass would give every vertex the inverse mass of a pin.
            assert!(Cloth::new(3, 3, Vec2::splat(side), Fabric::SILK, |_| Vec3::ZERO).is_err());
        }
    }

    #[test]
    fn invalid_input_and_failed_steps_leave_the_state_unchanged() {
        let place = |uv: Vec2| Vec3::new(uv.x, 0.0, uv.y);
        let new = |columns, rows, size, fabric| Cloth::new(columns, rows, size, fabric, place);
        assert!(new(1, 5, Vec2::ONE, Fabric::SILK).is_err());
        assert!(new(usize::MAX, 3, Vec2::ONE, Fabric::SILK).is_err());
        assert!(new(3, 3, Vec2::new(1.0, 0.0), Fabric::SILK).is_err());
        assert!(new(3, 3, Vec2::splat(f32::NAN), Fabric::SILK).is_err());
        for bending_rigidity in [0.0, -1.0, f32::NAN, f32::INFINITY] {
            let fabric = Fabric {
                bending_rigidity,
                ..Fabric::SILK
            };
            assert!(new(3, 3, Vec2::ONE, fabric).is_err());
        }
        assert!(Cloth::new(3, 3, Vec2::ONE, Fabric::SILK, |_| Vec3::NAN).is_err());

        // Every grid size exercises different partial blocks and seams.
        for (columns, rows) in [(2, 2), (3, 8), (8, 9), (17, 15), (16, 16)] {
            let mut cloth = new(columns, rows, Vec2::ONE, Fabric::SILK).unwrap();
            advance(&mut cloth, ClothStep::default(), 1);
            let before = cloth.state_hash();
            let step = ClothStep::default();
            for bad in [
                ClothStep { dt: -1.0, ..step },
                ClothStep {
                    dt: f32::MIN_POSITIVE,
                    ..step
                },
                ClothStep {
                    dt: f32::NAN,
                    ..step
                },
                ClothStep {
                    substeps: 0,
                    ..step
                },
                ClothStep {
                    gravity: Vec3::NAN,
                    ..step
                },
                ClothStep {
                    air_density: -1.0,
                    ..step
                },
                ClothStep {
                    gravity: Vec3::splat(f32::MAX),
                    ..step
                },
            ] {
                assert!(cloth
                    .step_with(&CpuRayonBackend, bad, still_air, open_space)
                    .is_err());
            }
            // One bad air sample in the last vertex must not advance the others.
            let last = cloth.positions.get(cloth.positions.len() - 1);
            let gust = |p: Vec3| if p == last { Vec3::NAN } else { Vec3::Y };
            assert!(cloth
                .step_with(&CpuRayonBackend, step, gust, open_space)
                .is_err());
            assert_eq!(cloth.state_hash(), before);
            let still = ClothStep { dt: 0.0, ..step };
            cloth
                .step_with(&CpuRayonBackend, still, still_air, open_space)
                .unwrap();
            assert_eq!(cloth.state_hash(), before);
            cloth.velocities.y.pop();
            assert!(cloth
                .step_with(&CpuRayonBackend, step, still_air, open_space)
                .is_err());
        }
    }
}
