//! Sunlight that a wavy water surface focuses on the floor below it.
//!
//! A ray from the camera cannot find this light at a sensible sample count, so it is
//! followed from the sun. A regular lattice of beams, four for every cell of the map, hits
//! the surface. Each beam is refracted once, travels to the floor and adds its light to
//! 3×3 cells with quadratic B-spline weights.
//!
//! The same beams also pass through flat water, and the map is the ratio of the two sums.
//! This divides out the effect of the slope of the floor and most of the pattern that a
//! stretched lattice leaves on the cells.
//!
//! Not modelled: a second refraction or reflection, shadows of one wave on another,
//! absorption, scattering and objects on the floor.

use glam::{Vec2, Vec3};

use crate::backend::ComputeBackend;
use crate::refraction::ClearMedium;

/// Mean angular radius of the sun in radians: a semi-diameter of 959.6 arcseconds at one
/// astronomical unit. It gives the bright lines their soft edges.
const SUN_ANGULAR_RADIUS: f32 = 0.004_652;

/// Directions to four points of the sun, in units of its radius: a tilted square at
/// `1 / √2` of the radius, which has the variance of the uniform disc on both axes.
const DISC: [Vec2; 4] = [
    Vec2::new(0.223_606_8, 0.670_820_4),
    Vec2::new(-0.670_820_4, 0.223_606_8),
    Vec2::new(-0.223_606_8, -0.670_820_4),
    Vec2::new(0.670_820_4, -0.223_606_8),
];

/// Start of each of the four beams of a cell, in cells from its centre. Every beam repeats
/// at exactly one cell, where the spline weights add up to one.
const STARTS: [Vec2; 4] = [
    Vec2::new(-0.25, -0.25),
    Vec2::new(0.25, -0.25),
    Vec2::new(-0.25, 0.25),
    Vec2::new(0.25, 0.25),
];

/// Largest map, and largest lattice of cells from which beams start.
const MAX_CELLS: usize = 1 << 24;
const MAX_LATTICE: usize = 1 << 26;

/// Points on each side of the square lattices that estimate the water level and how far
/// the light moves sideways.
const PROBES: usize = 65;

/// Cells of a horizontal map over the floor.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct FloorGrid {
    /// Corner of the first cell, as (x, z) in metres.
    pub origin: Vec2,
    /// Side of a square cell in metres.
    pub cell: f32,
    /// Cells along x.
    pub nx: usize,
    /// Cells along z.
    pub nz: usize,
}

/// One point of the sun.
struct Sun {
    /// Unit direction toward one point of the sun.
    toward: Vec3,
    /// Flux through a horizontal unit of flat water.
    flat_flux: f32,
    /// Horizontal way per metre of descent below flat water.
    flat_run: Vec2,
}

/// Light of one point of the sun behind a surface with this slope: the way it goes per metre
/// of descent and its flux through a horizontal unit of the surface.
fn refract(medium: &ClearMedium, toward: Vec3, slope: Vec2) -> Option<(Vec2, f32)> {
    let normal = Vec3::new(-slope.x, 1.0, -slope.y);
    // Positive if this part of the surface faces the sun.
    let flux = toward.dot(normal);
    if flux <= 0.0 {
        return None;
    }
    let split = medium.split(-toward, normal);
    let down = split.refracted.filter(|d| d.y < 0.0)?;
    Some((
        Vec2::new(down.x, down.z) / -down.y,
        flux * (1.0 - split.reflectance),
    ))
}

/// Least height above the ground that a beam must lose per metre of descent, so that the
/// long step of the secant method is taken untried. It loses 1 above a level floor.
const LEAST_CLOSING: f32 = 0.25;

/// Share of a beam's height above the ground that a long step of the secant method may leave,
/// above or under it, and still count as landing.
const NEARLY_DOWN: f32 = 1.0 / 16.0;

/// Where a beam from `start` at the height `level` meets the floor, by the secant method.
/// A start on dry ground stays where it is. `None` if the floor is not finite at a point read.
///
/// Exact to rounding for a plane floor that falls away along the beam by at most 9/10 of its
/// descent, and for any that rises. A steep or bumpy floor can make the secant method alone land
/// hundreds of metres away, so two rules hold it back. Once a point under the ground is
/// known, the landing stays between it and the last point above. Before that, a beam that
/// barely closes on the ground first tries the long step. It takes it if that brings it
/// nearly down, as on a plane. If the try is farther under the ground, the landing is found
/// between it and the points above by straight lines only. Otherwise the beam goes on by its
/// height above the ground.
fn land(start: Vec2, level: f32, run: Vec2, floor: &impl Fn(Vec2) -> f32) -> Option<Vec2> {
    // Height of the beam above the ground after it has dropped by `t`.
    let above = |t: f32| {
        let height = level - t - floor(start + run * t);
        height.is_finite().then_some(height)
    };
    // Where the line between a point above the ground and one under it meets the ground.
    let between = |over: (f32, f32), under: (f32, f32)| {
        over.0 + (under.0 - over.0) * (over.1 / (over.1 - under.1))
    };
    let (mut t0, mut g0) = (0.0_f32, above(0.0)?);
    if g0 <= 0.0 {
        return Some(start);
    }
    // The last point found above the ground and, once there is one, the nearest point found
    // under it, with their heights.
    let (mut over, mut under) = ((0.0_f32, g0), None::<(f32, f32)>);
    // Whether a try found the point under the ground. It can lie far off, and the secant
    // method could leap anywhere short of it.
    let mut tried = false;
    let mut t1 = g0;
    for _ in 0..2 {
        let g1 = above(t1)?;
        if g1 > 0.0 {
            over = (t1, g1);
        } else {
            under = Some((t1, g1));
        }
        // No line through two equal heights meets the ground.
        let secant = (g1 != g0).then(|| (t1 - g1 * (t1 - t0) / (g1 - g0)).max(0.0));
        let next = match (under, secant) {
            (Some(under), Some(secant)) if !tried && (over.0..=under.0).contains(&secant) => secant,
            (Some(under), _) => between(over, under),
            (None, Some(secant)) if g0 - g1 >= LEAST_CLOSING * (t1 - t0) => secant,
            (None, Some(secant)) if secant > t1 && secant.is_finite() => {
                let there = above(secant)?;
                if there.abs() < NEARLY_DOWN * g1 {
                    secant
                } else if there <= 0.0 {
                    (under, tried) = (Some((secant, there)), true);
                    between(over, (secant, there))
                } else {
                    t1 + g1
                }
            }
            (None, _) => t1 + g1,
        };
        (t0, g0, t1) = (t1, g1, next);
    }
    let hit = start + run * t1;
    hit.is_finite().then_some(hit)
}

/// Weights of three cells around a position `f` in `[-0.5, 0.5]` from the middle one.
#[inline]
fn spline(f: f32) -> [f32; 3] {
    [
        0.5 * (0.5 - f) * (0.5 - f),
        0.75 - f * f,
        0.5 * (0.5 + f) * (0.5 + f),
    ]
}

/// Lattice of the cells from which beams start, in cells of the grid.
struct Reach {
    x: (i64, i64),
    z: (i64, i64),
    /// Largest way toward -z and +z, in rows.
    back: i64,
    forward: i64,
}

/// Sums of light below the wavy and below flat water, row by row.
type Strip = (usize, Vec<[f32; 2]>);

struct Caustics<'a, S, F> {
    grid: FloorGrid,
    medium: ClearMedium,
    suns: [Sun; 4],
    level: f32,
    surface: &'a S,
    floor: &'a F,
}

impl<S, F> Caustics<'_, S, F>
where
    S: Fn(Vec2) -> (f32, Vec2) + Sync,
    F: Fn(Vec2) -> f32 + Sync,
{
    fn sample(&self, p: Vec2) -> Result<(f32, Vec2), &'static str> {
        let (height, slope) = (self.surface)(p);
        if height.is_finite() && slope.is_finite() {
            Ok((height, slope))
        } else {
            Err("non-finite water surface")
        }
    }

    /// Smallest and largest way of the light from starts spread over a rectangle.
    fn drift(&self, lo: Vec2, hi: Vec2) -> Result<(Vec2, Vec2), &'static str> {
        let (mut least, mut most) = (Vec2::ZERO, Vec2::ZERO);
        for iz in 0..PROBES {
            for ix in 0..PROBES {
                let part = Vec2::new(ix as f32, iz as f32) / (PROBES - 1) as f32;
                let start = lo + (hi - lo) * part;
                let (height, slope) = self.sample(start)?;
                for sun in &self.suns {
                    let Some((run, _)) = refract(&self.medium, sun.toward, slope) else {
                        continue;
                    };
                    for (level, run) in [(height, run), (self.level, sun.flat_run)] {
                        let hit =
                            land(start, level, run, self.floor).ok_or("non-finite floor height")?;
                        least = least.min(hit - start);
                        most = most.max(hit - start);
                    }
                }
            }
        }
        Ok((least, most))
    }

    /// Beams start outside the map too, because the light moves sideways. The probes cover
    /// the map and then the area that the first ones found. A quarter of the range and four
    /// cells are spare.
    fn reach(&self) -> Result<Reach, &'static str> {
        let FloorGrid {
            origin,
            cell,
            nx,
            nz,
        } = self.grid;
        let end = origin + Vec2::new(nx as f32, nz as f32) * cell;
        let (least, most) = self.drift(origin, end)?;
        let (wider_least, wider_most) = self.drift(origin - most, end - least)?;
        let (least, most) = (least.min(wider_least), most.max(wider_most));
        let spare = (most - least) * 0.25 + Vec2::splat(4.0 * cell);
        // The casts saturate, and the size check below rejects what does not fit.
        let cells = |way: f32| (way / cell).ceil().clamp(0.0, MAX_LATTICE as f32) as i64;
        let (back, forward) = (cells(spare.y - least.y), cells(spare.y + most.y));
        let reach = Reach {
            x: (
                -cells(spare.x + most.x),
                nx as i64 + cells(spare.x - least.x),
            ),
            z: (-forward, nz as i64 + back),
            back,
            forward,
        };
        let size = (reach.x.1 - reach.x.0) as u64 * (reach.z.1 - reach.z.0) as u64;
        if size > MAX_LATTICE as u64 {
            return Err("the light moves too far sideways for this grid");
        }
        Ok(reach)
    }

    /// Adds the beams of the lattice rows `rows` to their own strip of the map.
    fn band(&self, reach: &Reach, rows: (i64, i64), out: &mut Strip) -> Result<(), &'static str> {
        let FloorGrid {
            origin,
            cell,
            nx,
            nz,
        } = self.grid;
        // Rows that beams from this band can reach, including the spline around a hit.
        let first = (rows.0 - reach.back - 2).clamp(0, nz as i64) as usize;
        let last = (rows.1 + reach.forward + 2).clamp(0, nz as i64) as usize;
        *out = (first, vec![[0.0; 2]; last.saturating_sub(first) * nx]);
        let height_in_cells = last.saturating_sub(first);
        let sums = &mut out.1;
        let mut add = |hit: Vec2, pass: usize, flux: f32| {
            let p = (hit - origin) / cell;
            // The middle cell of the 3×3 around the hit, whose centre is at index + 0.5.
            let (mx, mz) = (p.x.floor(), p.y.floor());
            let (wx, wz) = (spline(p.x - mx - 0.5), spline(p.y - mz - 0.5));
            let (mx, mz) = (mx as i64, mz as i64);
            for (dz, wz) in (-1..=1).zip(wz) {
                let row = mz.saturating_add(dz).saturating_sub(first as i64);
                if row < 0 || row >= height_in_cells as i64 {
                    continue;
                }
                for (dx, wx) in (-1..=1).zip(wx) {
                    let column = mx.saturating_add(dx);
                    if column >= 0 && column < nx as i64 {
                        sums[row as usize * nx + column as usize][pass] += flux * wx * wz;
                    }
                }
            }
        };
        for iz in rows.0..rows.1 {
            for ix in reach.x.0..reach.x.1 {
                let centre = Vec2::new(ix as f32 + 0.5, iz as f32 + 0.5);
                for (sun, start) in self.suns.iter().zip(STARTS) {
                    let start = origin + (centre + start) * cell;
                    let (height, slope) = self.sample(start)?;
                    let flat = land(start, self.level, sun.flat_run, self.floor)
                        .ok_or("non-finite floor height")?;
                    add(flat, 1, sun.flat_flux);
                    // Ground above the water takes the sun as it is.
                    if (self.floor)(start) >= height {
                        add(start, 0, sun.flat_flux);
                    } else if let Some((run, flux)) = refract(&self.medium, sun.toward, slope) {
                        let hit = land(start, height, run, self.floor)
                            .ok_or("non-finite floor height")?;
                        add(hit, 0, flux);
                    }
                }
            }
        }
        Ok(())
    }

    /// Sums of the flux that arrives in each cell, below the wavy and below flat water.
    fn sums<B: ComputeBackend + ?Sized>(&self, backend: &B) -> Result<Vec<[f32; 2]>, &'static str> {
        let reach = self.reach()?;
        let rows = reach.z.1 - reach.z.0;
        // The number of bands follows from the inputs alone, never from the threads. Bands
        // no narrower than the way of the light keep the strips small.
        let bands = (rows / (reach.back + reach.forward + 4)).clamp(8, 64);
        let mut strips: Vec<Strip> = (0..bands).map(|_| (0, Vec::new())).collect();
        backend.try_for_each_mut(&mut strips, |i, strip| {
            let i = i as i64;
            let span = (
                reach.z.0 + rows * i / bands,
                reach.z.0 + rows * (i + 1) / bands,
            );
            self.band(&reach, span, strip)
        })?;
        let nx = self.grid.nx;
        let mut sums = vec![[0.0_f32; 2]; nx * self.grid.nz];
        let mut lines: Vec<_> = sums.chunks_mut(nx).collect();
        backend.try_for_each_mut(&mut lines, |iz, line| {
            for (first, strip) in &strips {
                if iz < *first {
                    continue;
                }
                if let Some(from) = strip.get((iz - first) * nx..(iz - first + 1) * nx) {
                    for (sum, add) in line.iter_mut().zip(from) {
                        sum[0] += add[0];
                        sum[1] += add[1];
                    }
                }
            }
            Ok::<(), &'static str>(())
        })?;
        Ok(sums)
    }
}

fn prepare<'a, S, F>(
    grid: FloorGrid,
    sun_dir: Vec3,
    ior: f32,
    surface: &'a S,
    floor: &'a F,
) -> Result<Caustics<'a, S, F>, &'static str>
where
    S: Fn(Vec2) -> (f32, Vec2) + Sync,
    F: Fn(Vec2) -> f32 + Sync,
{
    let FloorGrid {
        origin,
        cell,
        nx,
        nz,
    } = grid;
    if nx == 0 || nz == 0 || nx.checked_mul(nz).is_none_or(|n| n > MAX_CELLS) {
        return Err("the grid needs 1 to 16777216 cells");
    }
    let end = origin + Vec2::new(nx as f32, nz as f32) * cell;
    if !(cell.is_finite() && cell > 0.0 && origin.is_finite() && end.is_finite()) {
        return Err("the grid needs a finite origin and a positive cell");
    }
    if !(ior.is_finite() && ior >= 1.0) {
        return Err("ior must be finite and at least 1");
    }
    let sun = sun_dir.as_dvec3().normalize_or_zero().as_vec3();
    // The whole disc has to be above the horizon.
    if !sun_dir.is_finite() || sun.y.is_nan() || sun.y <= SUN_ANGULAR_RADIUS {
        return Err("the sun must be above the horizon");
    }
    let medium = ClearMedium {
        ior,
        absorption: Vec3::ZERO,
    };
    let side = sun.cross(Vec3::Y).normalize_or(Vec3::X);
    let up = side.cross(sun);
    let mut suns = Vec::with_capacity(DISC.len());
    for offset in DISC {
        let toward =
            (sun + (side * offset.x + up * offset.y) * SUN_ANGULAR_RADIUS).normalize_or(sun);
        let (flat_run, flat_flux) =
            refract(&medium, toward, Vec2::ZERO).ok_or("the sun must be above the horizon")?;
        suns.push(Sun {
            toward,
            flat_flux,
            flat_run,
        });
    }
    let suns: [Sun; 4] = suns.try_into().map_err(|_| "four points of the sun")?;

    let mut caustics = Caustics {
        grid,
        medium,
        suns,
        level: 0.0,
        surface,
        floor,
    };
    // The level of the flat water: the mean height over the map.
    let mut total = 0.0_f64;
    for iz in 0..PROBES {
        for ix in 0..PROBES {
            let part = Vec2::new(ix as f32, iz as f32) / (PROBES - 1) as f32;
            total += f64::from(caustics.sample(origin + (end - origin) * part)?.0);
        }
    }
    caustics.level = (total / (PROBES * PROBES) as f64) as f32;
    Ok(caustics)
}

/// Sunlight on a floor below a wavy surface, relative to the light on the same floor below
/// flat water. A shader multiplies the direct sunlight by the value of the cell. Look up an
/// object above the floor where the refracted sunlight that reaches it meets the floor.
///
/// Returns `grid.nx * grid.nz` values, row by row along z. Cell `(ix, iz)` has its centre at
/// `grid.origin + (ix + 0.5, iz + 0.5) * grid.cell` and is at index `iz * nx + ix`.
///
/// `sun_dir` points toward the sun. `surface` returns the height of the water in metres and
/// its slopes `(dh/dx, dh/dz)` at (x, z), and `floor` the height of the ground there. Both
/// are called from several threads and must be pure. Flat water is at the mean height of
/// the surface over the map. Where the ground is above the water, it takes the sun as it
/// is. Cells that flat water leaves dark, on a floor turned away from the sun, hold 1.
///
/// The floor must be smooth at the size of a cell, and its slope times the horizontal way
/// of the light per metre of depth well below 1. On a steeper or bumpier floor, such as a
/// stony bank, the light lands only approximately. Beams start outside the map by the way
/// that probes on a 65×65 lattice find, plus a quarter of their range and four cells. A
/// narrow part of the surface or floor that moves light farther than all probes can leave
/// the edge of the map too dim. Waves shorter than about two cells are not resolved. Work
/// grows with the cells that beams start from, and the call holds up to 72 bytes per cell
/// of the map.
///
/// The bits do not depend on the number of threads.
///
/// # Errors
///
/// An empty grid or one of more than 16,777,216 cells, a cell that is not positive, an
/// `ior` below 1, a sun at or below the horizon, a non-finite height or slope, and light
/// that moves so far that beams would start from more than 67,108,864 cells.
pub fn caustics<B: ComputeBackend + ?Sized>(
    grid: FloorGrid,
    sun_dir: Vec3,
    ior: f32,
    surface: impl Fn(Vec2) -> (f32, Vec2) + Sync,
    floor: impl Fn(Vec2) -> f32 + Sync,
    backend: &B,
) -> Result<Vec<f32>, &'static str> {
    let caustics = prepare(grid, sun_dir, ior, &surface, &floor)?;
    // A hundredth of the light of a level floor.
    let dark = 0.01 * 4.0 * caustics.suns[0].flat_flux;
    Ok(caustics
        .sums(backend)?
        .into_iter()
        .map(|[wavy, flat]| if flat > dark { wavy / flat } else { 1.0 })
        .collect())
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::backend::CpuRayonBackend;
    use crate::math::portable::{cos, sin};

    const IOR: f32 = 1.333;
    const BACKEND: CpuRayonBackend = CpuRayonBackend;

    fn grid(n: usize) -> FloorGrid {
        FloorGrid {
            origin: Vec2::new(-0.3, 0.2),
            cell: 0.01,
            nx: n,
            nz: n,
        }
    }

    /// The second sun stands 10 degrees above the horizon.
    const SUNS: [Vec3; 2] = [Vec3::new(0.4, 0.8, 0.2), Vec3::new(0.788, 0.1736, 0.591)];

    fn flat(_: Vec2) -> (f32, Vec2) {
        (0.0, Vec2::ZERO)
    }

    /// Waves along x with the amplitude 4 mm and a length of 32 cm.
    fn wave(p: Vec2) -> (f32, Vec2) {
        let k = std::f32::consts::TAU / 0.32;
        (
            0.004 * cos(k * p.x),
            Vec2::new(-0.004 * k * sin(k * p.x), 0.0),
        )
    }

    #[test]
    fn flat_water_gives_one_for_a_high_and_a_low_sun() {
        let level = |_: Vec2| -0.5_f32;
        let tilted = |p: Vec2| -0.8 + 0.2 * p.x - 0.1 * p.y;
        for sun in SUNS {
            for floor in [&level as &(dyn Fn(Vec2) -> f32 + Sync), &tilted] {
                let map = caustics(grid(64), sun, IOR, flat, floor, &BACKEND).unwrap();
                for (i, v) in map.iter().enumerate() {
                    assert!((v - 1.0).abs() < 0.001, "{sun} cell {i}: {v}");
                }
            }
        }
    }

    #[test]
    fn the_beams_of_flat_water_cover_the_floor_as_theory_says() {
        // The ratio that caustics returns cannot show a lattice that misses the edge or
        // beats against the cells, so check the sums of flat water themselves.
        for sun in SUNS {
            for slope in [Vec2::ZERO, Vec2::new(0.1, -0.05)] {
                let floor = move |p: Vec2| -0.6 + slope.dot(p);
                let c = prepare(grid(64), sun, IOR, &flat, &floor).unwrap();
                let flux: f32 = c.suns.iter().map(|s| s.flat_flux).sum();
                // Per metre of depth the light moves this far away from the sun.
                let unit = sun.normalize();
                let across = Vec2::new(unit.x, unit.z).length();
                let sine = f64::from(across) / f64::from(IOR);
                let run = -Vec2::new(unit.x, unit.z) / across
                    * (sine / (1.0 - sine * sine).sqrt()) as f32;
                // A floor that falls away from the sun gets the same light on more area.
                let expected = 1.0 + run.dot(slope);
                // Aliasing of the stretched lattice stays below 0.5 % on the slope.
                let tolerance = if slope == Vec2::ZERO { 0.001 } else { 0.005 };
                for (i, [_, sum]) in c.sums(&BACKEND).unwrap().into_iter().enumerate() {
                    let relative = sum / flux / expected;
                    assert!(
                        (relative - 1.0).abs() < tolerance,
                        "{sun} {slope} cell {i}: {relative}"
                    );
                }
            }
        }
    }

    #[test]
    fn waves_move_light_without_changing_the_mean() {
        // 192 cells hold six waves.
        let map = caustics(grid(192), Vec3::Y, IOR, wave, |_| -0.8, &BACKEND).unwrap();
        let mean = map.iter().map(|&v| f64::from(v)).sum::<f64>() / map.len() as f64;
        assert!((mean - 1.0).abs() < 0.001, "mean {mean}");
    }

    #[test]
    fn crests_focus_light_as_a_thin_lens() {
        let k = std::f32::consts::TAU / 0.32;
        let curvature = 0.004 * k * k;
        for depth in [0.5, 0.8, 1.2] {
            let map = caustics(grid(96), Vec3::Y, IOR, wave, move |_| -depth, &BACKEND).unwrap();
            let peak = map.iter().fold(0.0_f32, |a, &b| a.max(b));
            // The beams of a crest start 4 mm higher than the mean level.
            let focus = 1.0 / (1.0 - (1.0 - 1.0 / IOR) * depth * curvature);
            assert!(
                (peak / focus - 1.0).abs() < 0.03,
                "depth {depth}: peak {peak}, expected {focus}"
            );
        }
    }

    #[test]
    fn a_small_map_is_a_part_of_a_large_one() {
        let floor = |p: Vec2| -0.7 + 0.1 * p.x;
        for sun in SUNS {
            let large = FloorGrid {
                origin: grid(1).origin - Vec2::splat(0.32),
                ..grid(128)
            };
            let large = caustics(large, sun, IOR, wave, floor, &BACKEND).unwrap();
            let small = caustics(grid(64), sun, IOR, wave, floor, &BACKEND).unwrap();
            // Both take flat water at the mean of their own map, so compare loosely.
            for iz in 0..64 {
                for ix in 0..64 {
                    let (a, b) = (small[iz * 64 + ix], large[(iz + 32) * 128 + ix + 32]);
                    assert!(
                        (a - b).abs() < 0.01 * b.max(1.0),
                        "{sun} {ix} {iz}: {a} {b}"
                    );
                }
            }
        }
    }

    #[test]
    fn dry_ground_takes_the_sun_as_it_is() {
        let floor = |p: Vec2| 0.5 * p.x;
        let map = caustics(grid(64), SUNS[0], IOR, flat, floor, &BACKEND).unwrap();
        assert!(map.iter().all(|v| (v - 1.0).abs() < 0.001));
        let c = prepare(grid(64), SUNS[0], IOR, &flat, &floor).unwrap();
        let flux: f32 = c.suns.iter().map(|s| s.flat_flux).sum();
        // Waves over dry ground change nothing.
        let dry = caustics(grid(64), SUNS[0], IOR, wave, |_| 0.1, &BACKEND).unwrap();
        assert!(dry.iter().all(|v| (v - 1.0).abs() < 0.001));
        // The last column lies 15 cm above the water.
        let sums = c.sums(&BACKEND).unwrap();
        assert!((sums[32 * 64 + 63][0] / flux - 1.0).abs() < 0.001);
    }

    #[test]
    fn bits_do_not_depend_on_the_number_of_threads() {
        let run = |threads| {
            rayon::ThreadPoolBuilder::new()
                .num_threads(threads)
                .build()
                .unwrap()
                .install(|| {
                    let floor = |p: Vec2| -0.6 + 0.1 * p.y;
                    caustics(grid(96), SUNS[0], IOR, wave, floor, &BACKEND)
                        .unwrap()
                        .into_iter()
                        .map(f32::to_bits)
                        .collect::<Vec<_>>()
                })
        };
        let one = run(1);
        for threads in [2, 5] {
            assert_eq!(one, run(threads), "{threads} threads");
        }
    }

    #[test]
    fn invalid_input_is_an_error() {
        let call = |grid: FloorGrid, sun, ior| {
            caustics(grid, sun, ior, flat, |_| -1.0, &BACKEND).map(|m| m.len())
        };
        let good = grid(4);
        assert_eq!(call(good, Vec3::Y, IOR), Ok(16));
        for bad in [
            FloorGrid { nx: 0, ..good },
            FloorGrid {
                nx: usize::MAX,
                nz: 2,
                ..good
            },
            FloorGrid {
                nx: 5000,
                nz: 5000,
                ..good
            },
            FloorGrid { cell: 0.0, ..good },
            FloorGrid { cell: -1.0, ..good },
            FloorGrid {
                cell: f32::NAN,
                ..good
            },
            FloorGrid {
                cell: f32::MAX,
                ..good
            },
            FloorGrid {
                origin: Vec2::INFINITY,
                ..good
            },
        ] {
            assert!(call(bad, Vec3::Y, IOR).is_err(), "{bad:?}");
        }
        for sun in [
            Vec3::ZERO,
            Vec3::X,
            Vec3::NEG_Y,
            Vec3::new(1.0, -0.1, 0.0),
            Vec3::splat(f32::NAN),
            Vec3::INFINITY,
        ] {
            assert!(call(good, sun, IOR).is_err(), "{sun}");
        }
        for ior in [0.0, 0.9, f32::NAN, f32::INFINITY] {
            assert!(call(good, Vec3::Y, ior).is_err(), "{ior}");
        }
        // Without refraction a low sun over a deep floor moves light by kilometres.
        let low = Vec3::new(1.0, 0.005, 0.0);
        let far = caustics(good, low, 1.0, flat, |_| -100.0, &BACKEND);
        assert_eq!(far, Err("the light moves too far sideways for this grid"));
        let nan = |_: Vec2| (f32::NAN, Vec2::ZERO);
        let steep = |_: Vec2| (0.0, Vec2::INFINITY);
        assert!(caustics(good, Vec3::Y, IOR, nan, |_| -1.0, &BACKEND).is_err());
        assert!(caustics(good, Vec3::Y, IOR, steep, |_| -1.0, &BACKEND).is_err());
        assert!(caustics(good, Vec3::Y, IOR, flat, |_| f32::NAN, &BACKEND).is_err());
        // Not found by the probes of the level, only by those of the way or by the beams.
        let hole = |p: Vec2| if p.x < -0.31 { f32::INFINITY } else { -1.0 };
        assert!(caustics(good, Vec3::Y, IOR, flat, hole, &BACKEND).is_err());
    }

    /// Straight ground through these points as (x, height), flat outside them.
    fn profile(points: &[(f32, f32)], x: f32) -> f32 {
        let mut last = points[0];
        for &next in points {
            if x <= next.0 {
                let share = ((x - last.0) / (next.0 - last.0).max(f32::MIN_POSITIVE)).max(0.0);
                return last.1 + (next.1 - last.1) * share;
            }
            last = next;
        }
        last.1
    }

    #[test]
    fn a_beam_on_a_bumpy_bank_stays_between_the_points_around_the_ground() {
        // A bank with a stone on it. The secant points at 0.1 m and 0.025 m lie nearly equally
        // deep under it, and the line through them met the water level 225 m away.
        let bank = |p: Vec2| profile(&[(0.0, -0.1), (0.025, 0.2751), (0.1, 0.2)], p.x);
        let hit = land(Vec2::ZERO, 0.0, Vec2::X, &bank).unwrap();
        assert!((0.0..=0.025).contains(&hit.x), "{hit}");
    }

    #[test]
    fn a_beam_that_barely_closes_on_the_ground_does_not_leap() {
        // Two points high above ground that runs almost along the beam, then a flat bed.
        // The line through them met the water level 50 m away instead of 25 cm.
        let ledge = |p: Vec2| profile(&[(0.0, -0.1), (0.1, -0.15), (0.2, -0.2499)], p.x);
        let hit = land(Vec2::ZERO, 0.0, Vec2::X, &ledge).unwrap();
        assert!((hit.x - 0.2499).abs() < 1e-5, "{hit}");
    }

    #[test]
    fn a_beam_lands_exactly_on_a_plane_that_falls_nearly_as_fast() {
        // The plane falls 0.8 m for each metre that the beam drops, and they meet at 3 m.
        let plane = |p: Vec2| -0.6 - 0.8 * p.x;
        let hit = land(Vec2::ZERO, 0.0, Vec2::X, &plane).unwrap();
        assert!((hit.x - 3.0).abs() < 1e-4, "{hit}");
    }

    #[test]
    fn a_beam_goes_down_where_the_ground_falls_away() {
        // A ledge 1 cm under the water, then a bed 1 m deep.
        let step = |p: Vec2| if p.x < 0.005 { -0.01 } else { -1.0 };
        let hit = land(Vec2::ZERO, 0.0, Vec2::X, &step).unwrap();
        assert!((hit.x - 1.0).abs() < 1e-5, "{hit}");
    }

    #[test]
    fn a_long_step_that_passes_under_the_ground_keeps_the_crossing() {
        // The try at 8 m is under the ground. A later, longer one finds ground at 897 m.
        let points = [
            (0.0, -1.0),
            (1.0, -1.875),
            (1.875, -2.749_145_5),
            (8.0, -2.0),
            (897.0, -897.0),
        ];
        let bank = |p: Vec2| profile(&points, p.x);
        let hit = land(Vec2::ZERO, 0.0, Vec2::X, &bank).unwrap();
        assert!(hit.x < 8.0 && (hit.x + bank(hit)).abs() < 1e-5, "{hit}");
    }

    #[test]
    fn a_non_finite_height_at_a_tried_point_is_not_swallowed() {
        for bad in [f32::NAN, f32::INFINITY, f32::NEG_INFINITY] {
            let floor = |p: Vec2| {
                if p.x == 8.0 {
                    bad
                } else {
                    profile(&[(0.0, -1.0), (1.0, -1.875)], p.x)
                }
            };
            assert_eq!(land(Vec2::ZERO, 0.0, Vec2::X, &floor), None, "{bad}");
        }
    }

    #[test]
    fn a_beam_goes_on_from_two_equal_heights_above_the_ground() {
        // The ground falls as fast as the beam for 1 m, then lies 2 m deep.
        let slide = |p: Vec2| profile(&[(0.0, -1.0), (1.0, -2.0)], p.x);
        let hit = land(Vec2::ZERO, 0.0, Vec2::X, &slide).unwrap();
        assert_eq!(hit, Vec2::new(2.0, 0.0));
    }

    #[test]
    fn a_steep_stony_bank_does_not_send_beams_far_away() {
        // A pool 10 cm deep between banks that climb steeply, with stones of 2 cm.
        let bed = |p: Vec2| {
            let bank = 2.0 * ((p.x - 0.02).abs() - 0.2).max(0.0);
            -0.1 + bank + 0.02 * sin(150.0 * p.x) * cos(110.0 * p.y)
        };
        for sun in SUNS {
            let c = prepare(grid(64), sun, IOR, &wave, &bed).unwrap();
            let reach = c.reach().expect("the light stays near the map");
            // The map is 64 cells wide and the water at most 12 cells deep.
            let (width, rows) = (reach.x.1 - reach.x.0, reach.z.1 - reach.z.0);
            assert!(width < 160 && rows < 160, "{sun}: {width} {rows}");
            let map = caustics(grid(64), sun, IOR, wave, bed, &BACKEND).unwrap();
            assert!(map.iter().all(|v| v.is_finite() && *v >= 0.0), "{sun}");
        }
    }

    #[test]
    fn a_hole_between_the_probes_does_not_overflow_the_row() {
        // No probe lies in this strip, but beams start in it. The depth is beyond what the
        // secant can multiply, and they fly so far toward -z that their row saturates.
        let hole = |p: Vec2| {
            if (p.x - 0.0225).abs() < 0.0006 {
                -1e20
            } else {
                -0.5
            }
        };
        let sun = Vec3::new(0.0, 0.8, 0.6);
        let map = caustics(grid(64), sun, IOR, flat, hole, &BACKEND).unwrap();
        assert!(map.iter().all(|v| v.is_finite()));
    }
}
