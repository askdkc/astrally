//! Colors of thin liquid films, and lather as a population of bubbles.
//!
//! # Film reflectance
//!
//! [FilmReflectance] is the light that a free film of liquid between two volumes of the same
//! gas reflects, such as the wall of a soap bubble. It follows the formula of Airy for the two
//! faces of the film, evaluated per wavelength from 380 to 780 nm in steps of 2 nm and for
//! both polarizations, which are averaged. The color matching functions of the CIE 1931 2°
//! observer are the multi-lobe Gaussian fits of Wyman, Sloan and Shirley ("Simple Analytic
//! Approximations to the CIE XYZ Color Matching Functions", JCGT 2(2), 2013). XYZ becomes
//! linear Rec.709 with the matrix of IEC 61966-2-1. Each channel is divided by its integral,
//! so a perfect mirror is white and no channel exceeds 1. Colors outside the gamut of
//! Rec.709 are clipped to it. Absorption, dispersion, roughness and light from behind the film
//! are ignored.
//!
//! The thinnest films, a few nm, reflect almost nothing and so look black. This follows from
//! the formula and is not a special case.
//!
//! # Lather
//!
//! [Lather] holds soft spherical bubbles on a wall in the frame of `film::Film`: X points to
//! the right, Y up along the wall and Z out of it. The wall is the plane `z = 0`. Their motion
//! follows the bubble model of Durian ("Foam mechanics at the bubble scale", Phys. Rev. Lett.
//! 75, 1995): there is no inertia, so the springs of the contacts, the weight and the viscous
//! drag of each bubble add to zero.
//!
//! For each bubble `i` with velocity `v_i`, neighbors `j` and unit vectors `n` to them:
//!
//! `Σ b (v_j - v_i) + Σ F n + W - z v_i + m g = 0`
//!
//! - Two bubbles rest at the distance `L = r_i + r_j - squeeze * s`, with `s` the smaller
//!   radius. A spring `F = k (d - L)` pushes closer ones apart and pulls slightly further ones
//!   back half as hard, like two bubbles that share liquid. The pull is largest at
//!   `L + 0.15 s` and ends at `L + 0.3 s`. Without it a lather on a wall would come apart
//!   under its weight. Overlaps deeper than `0.4 s` meet a spring eight times as stiff.
//! - `b = viscosity * s` is the drag between two bubbles.
//! - The wall pushes and pulls like a bubble, `W`, and holds a bubble that touches it back
//!   with `z = wall_friction * π r²`. A tenth of that acts on every bubble, for the liquid and
//!   the air around it.
//! - `m = density * 4π r³ / 3`.
//!
//! The springs act implicitly in time, so no step is too long to be stable. Ten sweeps of a
//! Jacobi iteration solve the velocities, starting from those of the last step, so a heap
//! that starts from rest takes a few steps to reach its speed. In a settled lather under
//! earth gravity, neighbors overlap by less than half the smaller radius.
//!
//! ## Gas
//!
//! - **Coarsening.** Gas diffuses from small to large bubbles:
//!   `dV_i/dt = coarsening * Σ A_ij (1/r_j - 1/r_i)`, with `A_ij` the area of the disc in
//!   which two spheres intersect. What one bubble loses the other gains. No bubble gives more
//!   than a quarter of its gas in one step. A bubble that shrinks below a radius of 50 µm
//!   hands its gas to the neighbor with the largest common disc.
//! - **Drainage and bursting.** A bubble is exposed if no neighbor lies over it, away from
//!   the wall. The film of an exposed bubble thins as `dh/dt = -h³ (r / 1 mm)² /
//!   (drain_time * (1 µm)²)`, so large bubbles go first. Below about `rupture`, between half
//!   and twice of it from bubble to bubble, it bursts.
//! - **Balance.** The gas of burst bubbles is added to [Lather::released], so
//!   `gas_volume() + released` changes only by rounding and by what [Lather::add] brings.
//!   The liquid of a burst film vanishes. It is not added to a `film::Film`.
//!
//! Bubbles do not merge by rupture of the film between them, and the gas is not compressible.

use std::f64::consts::PI;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::OnceLock;

use glam::Vec3;

use crate::backend::ComputeBackend;
use crate::math::portable::exp_f64;
use crate::math::{hash_u32, sin_cos};

/// Nodes of the table along the optical path `n d cos θt` in nm, and their spacing.
const PATHS: usize = 2002;
const PATH_STEP: f32 = 2.0;
/// Nodes along the reflectance of one face.
const FACES: usize = 33;
/// Optical paths in nm over which the colors fade to the mean of all fringes.
const FADE: [f32; 2] = [3000.0, 4000.0];

/// Reflected color of a free liquid film between two gases, linear Rec.709. See the module
/// documentation for the model.
///
/// The table is built once per process. The refractive index only enters the lookup.
///
/// Between the nodes the color is interpolated. Up to an optical path of 3000 nm and for
/// indices up to 1.5, it stays within 0.001 of the integral for cosines from 0.2 and within
/// 0.01 from 0.05. For indices up to 4 the two bounds are 0.004 and 0.02. Nearer to grazing
/// the table is not accurate: the exact reflectance of the thinnest films jumps towards 1
/// there, and the error can be almost as large. From 3000 to 4000 nm the color fades to the
/// grey mean over all fringes, `2R / (1 + R)` for the reflectance `R` of one face, which every
/// thicker film returns.
///
/// ```
/// use symplect3d::foam::FilmReflectance;
///
/// let film = FilmReflectance::new(1.33)?;
/// assert_eq!(film.at(0.0, 1.0), symplect3d::glam::Vec3::ZERO);
/// // About a quarter of green light in the film: the first bright order.
/// assert!(film.at(100e-9, 1.0).y > 10.0 * film.at(5e-9, 1.0).y);
/// # Ok::<(), &'static str>(())
/// ```
#[derive(Debug, Clone, Copy)]
pub struct FilmReflectance {
    index: f32,
    table: &'static [Vec3],
}

/// Reflectance of a film for one wavelength, for the reflectance `face` of each of its faces
/// and the squared sine of half the phase `2π path / wavelength` (Airy).
fn airy(face: f64, sin2: f64) -> f64 {
    let top = 4.0 * face * sin2;
    let bottom = (1.0 - face) * (1.0 - face) + top;
    if bottom > 0.0 {
        top / bottom
    } else {
        0.0
    }
}

/// Squared sine of `π turns`. The series of [sin_cos] holds only near zero.
fn sin_squared(turns: f64) -> f64 {
    let s = sin_cos(PI * (turns - turns.round())).0;
    s * s
}

/// Weights of the wavelengths in linear Rec.709. Each channel sums to 1.
fn spectrum() -> Vec<(f64, [f64; 3])> {
    let lobe = |l: f64, mean: f64, below: f64, above: f64| {
        let s = (l - mean) / if l < mean { below } else { above };
        exp_f64(-0.5 * s * s)
    };
    let mut waves: Vec<(f64, [f64; 3])> = (0..=200)
        .map(|i| {
            let l = 380.0 + 2.0 * f64::from(i);
            let x = 1.056 * lobe(l, 599.8, 37.9, 31.0) + 0.362 * lobe(l, 442.0, 16.0, 26.7)
                - 0.065 * lobe(l, 501.1, 20.4, 26.2);
            let y = 0.821 * lobe(l, 568.8, 46.9, 40.5) + 0.286 * lobe(l, 530.9, 16.3, 31.1);
            let z = 1.217 * lobe(l, 437.0, 11.8, 36.0) + 0.681 * lobe(l, 459.0, 26.0, 13.8);
            let end = if i == 0 || i == 200 { 0.5 } else { 1.0 };
            let rgb = [
                3.2406 * x - 1.5372 * y - 0.4986 * z,
                -0.9689 * x + 1.8758 * y + 0.0415 * z,
                0.0557 * x - 0.2040 * y + 1.0570 * z,
            ];
            (l, rgb.map(|v| v * end))
        })
        .collect();
    let mut white = [0.0; 3];
    for (_, rgb) in &waves {
        for (sum, v) in white.iter_mut().zip(rgb) {
            *sum += v;
        }
    }
    for (_, rgb) in &mut waves {
        for (v, sum) in rgb.iter_mut().zip(white) {
            *v /= sum;
        }
    }
    waves
}

/// Color divided by the mean over all fringes, `2R / (1 + R)`, which varies little with the
/// reflectance `R` of a face. Unclipped, so that the interpolation sees no kinks.
fn table() -> &'static [Vec3] {
    static TABLE: OnceLock<Vec<Vec3>> = OnceLock::new();
    TABLE.get_or_init(|| {
        let waves = spectrum();
        let mut table = vec![Vec3::ZERO; PATHS * FACES];
        let mut sin2 = vec![0.0; waves.len()];
        for (p, row) in table.chunks_exact_mut(FACES).enumerate() {
            let path = p as f64 * f64::from(PATH_STEP);
            for (s2, (l, _)) in sin2.iter_mut().zip(&waves) {
                *s2 = sin_squared(2.0 * path / l);
            }
            for (f, node) in row.iter_mut().enumerate() {
                // Nodes are dense where the faces reflect strongly and the fringes are sharp.
                let rest = 1.0 - f as f64 / (FACES - 1) as f64;
                let face = 1.0 - rest * rest;
                let mut sum = [0.0; 3];
                for (&s2, (_, rgb)) in sin2.iter().zip(&waves) {
                    // The limit of airy / mean for faces that reflect nothing.
                    let ratio = if f == 0 {
                        2.0 * s2
                    } else {
                        airy(face, s2) * (1.0 + face) / (2.0 * face)
                    };
                    for (c, w) in sum.iter_mut().zip(rgb) {
                        *c += w * ratio;
                    }
                }
                *node = Vec3::new(sum[0] as f32, sum[1] as f32, sum[2] as f32);
            }
        }
        table
    })
}

impl FilmReflectance {
    /// A film of a liquid with `refractive_index` against the gas around it, such as 1.33 for
    /// soapy water in air. Must lie between 1 and 4.
    pub fn new(refractive_index: f32) -> Result<Self, &'static str> {
        if !(1.0..=4.0).contains(&refractive_index) {
            return Err("film needs a refractive index from 1 to 4");
        }
        Ok(Self {
            index: refractive_index,
            table: table(),
        })
    }

    /// Color of the light that a film of `thickness_m` reflects under a white light, for the
    /// cosine of the angle between the ray and the normal *in the gas*. The angle inside the
    /// film follows from the law of refraction. The sign of the cosine is ignored, and it is
    /// capped at 1.
    ///
    /// Returns black for a thickness that is negative or NaN and for a cosine that is NaN.
    /// An infinite thickness returns the grey of thick films.
    pub fn at(&self, thickness_m: f32, cos_angle: f32) -> Vec3 {
        if thickness_m.is_nan() || thickness_m <= 0.0 || cos_angle.is_nan() || self.index == 1.0 {
            return Vec3::ZERO;
        }
        let n = self.index;
        let cos = cos_angle.abs().min(1.0);
        let inside = (1.0 - (1.0 - cos * cos) / (n * n)).sqrt();
        let across = (cos - n * inside) / (cos + n * inside);
        let along = (n * cos - inside) / (n * cos + inside);
        let path = thickness_m * 1e9 * n * inside;
        let color = self.polarized(path, across * across) + self.polarized(path, along * along);
        (color * 0.5).clamp(Vec3::ZERO, Vec3::ONE)
    }

    /// Unclipped color for one polarization.
    fn polarized(&self, path: f32, face: f32) -> Vec3 {
        let mean = 2.0 * face / (1.0 + face);
        if path >= FADE[1] {
            return Vec3::splat(mean);
        }
        let x = path / PATH_STEP;
        let i = x as usize;
        let s = (1.0 - (1.0 - face).max(0.0).sqrt()) * (FACES - 1) as f32;
        let j = (s as usize).min(FACES - 2);
        let row = |i: usize| {
            let nodes = &self.table[i * FACES + j..][..2];
            nodes[0].lerp(nodes[1], s - j as f32)
        };
        // Catmull-Rom along the path. The color is even in it, so the node before 0 is node
        // 1, and the thinnest films keep their quadratic rise.
        let [a, b, c, d] = [row(i.abs_diff(1)), row(i), row(i + 1), row(i + 2)];
        let f = x - i as f32;
        let ratio = b
            + (c - a + (a * 2.0 - b * 5.0 + c * 4.0 - d + ((b - c) * 3.0 + d - a) * f) * f)
                * (0.5 * f);
        let t = ((path - FADE[0]) / (FADE[1] - FADE[0])).clamp(0.0, 1.0);
        ratio.lerp(Vec3::ONE, t * t * (3.0 - 2.0 * t)) * mean
    }
}

/// Smallest and largest radius of a bubble in m that [Lather::add] takes.
const RADII: [f32; 2] = [1e-6, 1.0];
/// Bubbles that shrink below this radius in m give their gas away.
const SMALLEST: f32 = 50e-6;
/// Largest distance of a bubble from the origin in m, and largest number of bubbles.
const REACH: f32 = 1e3;
const MOST: usize = 1 << 22;
/// Ranges of the attraction and of the soft part of an overlap, as shares of the smaller
/// radius, the stiffness of the core and the strength of the attraction.
const PULL: f32 = 0.3;
const CORE: f32 = 0.4;
const HARD: f32 = 8.0;
const ADHESION: f32 = 0.5;
const SWEEPS: usize = 10;
/// Bubbles per parallel task.
const TASK: usize = 512;
/// Largest number of neighbor links of one search, with each pair of neighbors counted from
/// both sides. Bubbles that crowd into one place have about as many links as the square of
/// their number, more than memory or a u32 can hold.
const MOST_LINKS: usize = 1 << 27;

/// Properties of a lather in SI units. The defaults are representative values for a shampoo,
/// not measurements.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Froth {
    /// Density of the foam in kg/m³, gas and liquid together.
    pub density: f32,
    /// Spring constant `k` of a contact in N/m, of the order of the surface tension.
    pub stiffness: f32,
    /// Overlap of two bubbles at rest as a share of the smaller radius, from 0 to 0.3. It
    /// flattens the faces between them, as in a dry foam.
    pub squeeze: f32,
    /// Viscosity of the drag between two bubbles in Pa·s.
    pub viscosity: f32,
    /// Drag of the wet wall per area of the cross section of a bubble in Pa·s/m.
    pub wall_friction: f32,
    /// Diffusivity of coarsening in m²/s. Zero stops it.
    pub coarsening: f32,
    /// Seconds in which a film of 1 µm on a bubble of 1 mm radius thins to 0.58 µm.
    pub drain_time: f32,
    /// Film thickness in m around which bubbles burst. Zero stops bursting.
    pub rupture: f32,
}

impl Default for Froth {
    fn default() -> Self {
        Self {
            density: 120.0,
            stiffness: 0.15,
            squeeze: 0.2,
            viscosity: 1.0,
            wall_friction: 2400.0,
            coarsening: 1e-8,
            drain_time: 0.6,
            rupture: 60e-9,
        }
    }
}

impl Froth {
    fn validate(&self) -> Result<(), &'static str> {
        let positive = [
            self.stiffness,
            self.viscosity,
            self.wall_friction,
            self.drain_time,
        ];
        let nonnegative = [self.density, self.coarsening, self.rupture];
        if positive.iter().all(|v| v.is_finite() && *v > 0.0)
            && nonnegative.iter().all(|v| v.is_finite() && *v >= 0.0)
            && (0.0..=0.3).contains(&self.squeeze)
        {
            Ok(())
        } else {
            Err("froth needs finite positive properties and a squeeze from 0 to 0.3")
        }
    }
}

/// Duration and gravity of [Lather::step_with]. The default is one frame at 30 fps on an
/// upright wall.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct LatherStep {
    /// Duration of the whole step in seconds.
    pub dt: f32,
    /// Gravity in m/s² in the frame of the wall.
    pub gravity: Vec3,
    /// Equal parts of `dt`, from 1 to 1000. Contacts are searched anew in each.
    pub substeps: u32,
}

impl Default for LatherStep {
    fn default() -> Self {
        Self {
            dt: 1.0 / 30.0,
            gravity: Vec3::NEG_Y * 9.81,
            substeps: 2,
        }
    }
}

/// Bubbles of a lather as explicit state. The vectors have one entry per bubble. All public
/// fields together are the state: a clone, or a new lather with the same [Froth] and the same
/// fields, continues with the same bits. See the module documentation for the model.
///
/// ```
/// use symplect3d::backend::CpuRayonBackend;
/// use symplect3d::foam::{Froth, Lather, LatherStep};
/// use symplect3d::glam::Vec3;
///
/// let mut lather = Lather::new(Froth::default())?;
/// lather.add(Vec3::new(0.0, 0.0, 0.8e-3), 1e-3, 500e-9)?;
/// lather.add(Vec3::new(1.5e-3, 0.0, 0.8e-3), 1e-3, 500e-9)?;
/// for _ in 0..30 {
///     lather.step_with(&CpuRayonBackend::new(), LatherStep::default())?;
/// }
/// // Both slide down the wall.
/// assert!(lather.position[0].y < -1e-4);
/// # Ok::<(), &'static str>(())
/// ```
#[derive(Debug, Clone)]
pub struct Lather {
    froth: Froth,
    /// Centers in m.
    pub position: Vec<Vec3>,
    /// Velocities in m/s of the last step.
    pub velocity: Vec<Vec3>,
    /// Radii in m.
    pub radius: Vec<f32>,
    /// Seconds since the bubble was added.
    pub age: Vec<f32>,
    /// Thickness of the film of the bubble in m.
    pub film: Vec<f32>,
    /// Number of each bubble, which stays with it when others vanish. It decides the order of
    /// all sums, so keep it unique.
    pub id: Vec<u32>,
    /// Number of the next bubble to be added.
    pub next_id: u32,
    /// Gas in m³ that burst bubbles have set free.
    pub released: f64,
}

/// Neighbors of each bubble, in the order of their ids.
struct Near {
    start: Vec<u32>,
    other: Vec<u32>,
}

impl Near {
    fn of(&self, i: usize) -> &[u32] {
        &self.other[self.start[i] as usize..self.start[i + 1] as usize]
    }
}

fn volume(radius: f32) -> f64 {
    let r = f64::from(radius);
    4.0 / 3.0 * PI * r * r * r
}

/// Radius after the volume of a sphere has grown by `gain`. Newton iterations from the old
/// radius need no cube root of the platform.
fn grown(radius: f32, gain: f64) -> f32 {
    if gain == 0.0 {
        return radius;
    }
    let target = (volume(radius) + gain) * 3.0 / (4.0 * PI);
    let mut r = f64::from(radius);
    for _ in 0..6 {
        r -= (r * r * r - target) / (3.0 * r * r);
    }
    r as f32
}

/// Area of the disc in which two spheres at the distance `d` intersect.
fn disc(d: f32, a: f32, b: f32) -> f64 {
    if d >= a + b {
        return 0.0;
    }
    let small = a.min(b);
    let square = if d <= (a - b).abs() {
        small * small
    } else {
        let h = (d * d + a * a - b * b) / (2.0 * d);
        (a * a - h * h).clamp(0.0, small * small)
    };
    PI * f64::from(square)
}

/// Splits `values` into tasks and fills each entry from its index.
fn launch<B, T>(backend: &B, values: &mut [T], kernel: impl Fn(usize) -> T + Sync + Send)
where
    B: ComputeBackend + ?Sized,
    T: Send,
{
    let mut tasks: Vec<_> = values.chunks_mut(TASK).collect();
    let done: Result<(), ()> = backend.try_for_each_mut(&mut tasks, |t, task| {
        for (k, value) in task.iter_mut().enumerate() {
            *value = kernel(t * TASK + k);
        }
        Ok(())
    });
    debug_assert!(done.is_ok());
}

impl Lather {
    /// A lather without bubbles.
    pub fn new(froth: Froth) -> Result<Self, &'static str> {
        froth.validate()?;
        Ok(Self {
            froth,
            position: Vec::new(),
            velocity: Vec::new(),
            radius: Vec::new(),
            age: Vec::new(),
            film: Vec::new(),
            id: Vec::new(),
            next_id: 0,
            released: 0.0,
        })
    }

    pub fn froth(&self) -> &Froth {
        &self.froth
    }

    pub fn len(&self) -> usize {
        self.position.len()
    }

    pub fn is_empty(&self) -> bool {
        self.position.is_empty()
    }

    /// Adds a bubble at rest. The radius must lie between 1 µm and 1 m, the film between 0
    /// and 1 m and the position within 1 km of the origin. A lather holds at most 4,194,304
    /// bubbles.
    pub fn add(&mut self, position: Vec3, radius: f32, film: f32) -> Result<(), &'static str> {
        if !fits(position, radius) || !(0.0..=1.0).contains(&film) {
            return Err("bubble out of range");
        }
        if self.len() >= MOST || self.next_id == u32::MAX {
            return Err("too many bubbles");
        }
        self.position.push(position);
        self.velocity.push(Vec3::ZERO);
        self.radius.push(radius);
        self.age.push(0.0);
        self.film.push(film);
        self.id.push(self.next_id);
        self.next_id += 1;
        Ok(())
    }

    /// Gas in all bubbles in m³.
    pub fn gas_volume(&self) -> f64 {
        self.radius.iter().map(|&r| volume(r)).sum()
    }

    /// FNV-1a hash of the raw state bits, for reproducibility checks.
    pub fn state_hash(&self) -> u64 {
        let vectors = self.position.iter().chain(&self.velocity);
        let scalars = self.radius.iter().chain(&self.age).chain(&self.film);
        vectors
            .flat_map(|v| v.to_array())
            .chain(scalars.copied())
            .map(f32::to_bits)
            .chain(self.id.iter().copied())
            .chain([self.next_id])
            .flat_map(u32::to_le_bytes)
            .chain(self.released.to_bits().to_le_bytes())
            .fold(0xcbf2_9ce4_8422_2325, |hash, byte| {
                (hash ^ u64::from(byte)).wrapping_mul(0x100_0000_01b3)
            })
    }

    /// Advances the lather by `step.dt`: moves the bubbles, then lets gas diffuse, films
    /// drain and bubbles burst. Bubbles that vanish are removed from all vectors, and the
    /// others keep their order.
    ///
    /// The state stays unchanged if the step, the state or a result is invalid: a negative or
    /// non-finite `dt` or gravity, substeps outside 1 to 1000, vectors of different lengths,
    /// a bubble outside the ranges of [Lather::add], or bubbles so crowded that they have more
    /// than 134,217,728 (2^27) neighbors in total.
    pub fn step_with<B>(&mut self, backend: &B, step: LatherStep) -> Result<(), &'static str>
    where
        B: ComputeBackend + ?Sized,
    {
        if !step.dt.is_finite() || step.dt < 0.0 || !step.gravity.is_finite() {
            return Err("dt and gravity must be finite, and dt nonnegative");
        }
        if !(1..=1000).contains(&step.substeps) {
            return Err("lather needs 1 to 1000 substeps");
        }
        self.validate()?;
        if step.dt == 0.0 || self.is_empty() {
            return Ok(());
        }
        let mut next = self.clone();
        // As in the film solver: on a worker thread the many small launches cost much less.
        backend.try_for_each_mut(&mut [Some(&mut next), None], |_, next| {
            let Some(next) = next else { return Ok(()) };
            let h = step.dt / step.substeps as f32;
            for _ in 0..step.substeps {
                next.advance(backend, h, step.gravity)?;
            }
            next.exchange(backend, step.dt)
        })?;
        next.validate()?;
        *self = next;
        Ok(())
    }

    fn validate(&self) -> Result<(), &'static str> {
        let n = self.len();
        let lengths = [
            self.velocity.len(),
            self.radius.len(),
            self.age.len(),
            self.film.len(),
            self.id.len(),
        ];
        if n > MOST || lengths.iter().any(|&l| l != n) {
            return Err("lather vectors must have one entry per bubble");
        }
        let bubbles = self.position.iter().zip(&self.radius);
        if !bubbles.into_iter().all(|(&p, &r)| fits(p, r))
            || !self.velocity.iter().all(|v| v.is_finite())
            || !self.age.iter().chain(&self.film).all(|v| v.is_finite())
            || self.film.iter().any(|&h| h < 0.0)
            || !self.released.is_finite()
        {
            return Err("lather state is out of range or not finite");
        }
        Ok(())
    }

    /// Pairs of bubbles that touch or attract each other. The search uses cells sorted by
    /// their coordinates, so any spread of the bubbles fits in memory.
    fn neighbors<B: ComputeBackend + ?Sized>(&self, backend: &B) -> Result<Near, &'static str> {
        let n = self.len();
        let (position, radius, id) = (&self.position, &self.radius, &self.id);
        let largest = radius.iter().fold(0.0f32, |a, &r| a.max(r));
        let mean = radius.iter().map(|&r| f64::from(r)).sum::<f64>() / n.max(1) as f64;
        // Small cells for the many small bubbles, but no large one may search too many.
        let size = (2.0 * mean as f32).max(largest / 8.0);
        let cell = |p: Vec3| {
            let q = (p / size).floor();
            [q.z as i32, q.y as i32, q.x as i32]
        };
        let mut sorted: Vec<([i32; 3], u32)> = position
            .iter()
            .enumerate()
            .map(|(i, &p)| (cell(p), i as u32))
            .collect();
        sorted.sort_unstable();
        // Each pair belongs to its larger bubble, which therefore looks twice its radius far.
        let mut found: Vec<Vec<u32>> = vec![Vec::new(); n];
        let mut tasks: Vec<_> = found.chunks_mut(TASK).collect();
        // Counted during the search, which therefore stops before the lists outgrow memory.
        // Every bubble adds its own pairs once, so whether this fails depends on the total only.
        let pairs = AtomicUsize::new(0);
        backend.try_for_each_mut(&mut tasks, |t, task| {
            for (k, list) in task.iter_mut().enumerate() {
                let i = t * TASK + k;
                let (p, r) = (position[i], radius[i]);
                let reach = Vec3::splat((2.0 + PULL) * r);
                let (low, high) = (cell(p - reach), cell(p + reach));
                for z in low[0]..=high[0] {
                    for y in low[1]..=high[1] {
                        let from = sorted.partition_point(|e| e.0 < [z, y, low[2]]);
                        let row = sorted[from..].iter();
                        for &(_, j) in row.take_while(|e| e.0 <= [z, y, high[2]]) {
                            let j = j as usize;
                            let s = radius[j];
                            let owned = (s, id[j], j) < (r, id[i], i);
                            let far = r + s + PULL * s;
                            if owned && position[j].distance_squared(p) < far * far {
                                list.push(j as u32);
                            }
                        }
                    }
                }
                let before = pairs.fetch_add(list.len(), Ordering::Relaxed);
                if before.saturating_add(list.len()) > MOST_LINKS / 2 {
                    return Err("too many neighboring bubbles");
                }
            }
            Ok(())
        })?;
        // No count below exceeds MOST_LINKS, so none overflows a u32.
        let mut start = vec![0u32; n + 1];
        for (i, list) in found.iter().enumerate() {
            start[i + 1] += list.len() as u32;
            for &j in list {
                start[j as usize + 1] += 1;
            }
        }
        for i in 0..n {
            start[i + 1] += start[i];
        }
        let mut cursor = start.clone();
        let mut other = vec![0u32; start[n] as usize];
        for (i, list) in found.iter().enumerate() {
            for &j in list {
                let j = j as usize;
                other[cursor[i] as usize] = j as u32;
                cursor[i] += 1;
                other[cursor[j] as usize] = i as u32;
                cursor[j] += 1;
            }
        }
        // Sums in the order of the ids do not depend on the order of the bubbles.
        let mut rows = Vec::with_capacity(n);
        let mut rest = &mut other[..];
        for i in 0..n {
            let (row, tail) = rest.split_at_mut((start[i + 1] - start[i]) as usize);
            rows.push(row);
            rest = tail;
        }
        let mut tasks: Vec<_> = rows.chunks_mut(TASK).collect();
        let done: Result<(), ()> = backend.try_for_each_mut(&mut tasks, |_, task| {
            for row in task.iter_mut() {
                row.sort_unstable_by_key(|&j| (id[j as usize], j));
            }
            Ok(())
        });
        debug_assert!(done.is_ok());
        Ok(Near { start, other })
    }

    /// Unit vector from bubble `i` to bubble `j` and their distance.
    fn toward(&self, i: usize, j: usize) -> (Vec3, f32) {
        let d = self.position[j] - self.position[i];
        let length = d.length();
        if length > 1e-9 {
            (d / length, length)
        } else {
            // Concentric bubbles part along X.
            let side = if self.id[i] < self.id[j] { 1.0 } else { -1.0 };
            (Vec3::X * side, length)
        }
    }

    /// Moves the bubbles by one substep of the force balance.
    fn advance<B: ComputeBackend + ?Sized>(
        &mut self,
        backend: &B,
        h: f32,
        gravity: Vec3,
    ) -> Result<(), &'static str> {
        let near = self.neighbors(backend)?;
        let n = self.len();
        let froth = self.froth;
        let k = froth.stiffness;
        // Force along the contact, positive if it pulls, and the stiffness that acts
        // implicitly, for the gap beyond the rest distance and the radius that scales it.
        let spring = |gap: f32, s: f32| {
            let range = PULL * s;
            let deep = -gap - (CORE - froth.squeeze) * s;
            if gap < 0.0 {
                let core = HARD * k * deep.max(0.0);
                (
                    k * gap - core,
                    if deep > 0.0 { (1.0 + HARD) * k } else { k },
                )
            } else if gap < 0.5 * range {
                (ADHESION * k * gap, ADHESION * k)
            } else {
                (ADHESION * k * (range - gap).max(0.0), 0.0)
            }
        };
        // Matrix of each balance, stored as its inverse, and the part of the right side that
        // does not depend on velocities.
        let mut own = vec![(glam::Mat3::IDENTITY, Vec3::ZERO); n];
        let mut links = vec![(0.0f32, Vec3::ZERO); near.other.len()];
        // Drag b I + k h n nᵀ of the link to each neighbor, kept as b and sqrt(k h) n.
        {
            let mut rows = Vec::with_capacity(n);
            let mut rest = &mut links[..];
            for (i, own) in own.iter_mut().enumerate() {
                let (row, tail) = rest.split_at_mut(near.of(i).len());
                rows.push((own, row));
                rest = tail;
            }
            let mut tasks: Vec<_> = rows.chunks_mut(TASK).collect();
            backend.try_for_each_mut(&mut tasks, |t, task| {
                for (c, (own, row)) in task.iter_mut().enumerate() {
                    let i = t * TASK + c;
                    let r = self.radius[i];
                    let mut matrix = glam::Mat3::ZERO;
                    let mut force = Vec3::ZERO;
                    let mut drag = 0.0;
                    for (link, &j) in row.iter_mut().zip(near.of(i)) {
                        let j = j as usize;
                        let (axis, d) = self.toward(i, j);
                        let s = r.min(self.radius[j]);
                        let rest = r + self.radius[j] - froth.squeeze * s;
                        let (pull, stiff) = spring(d - rest, s);
                        let b = froth.viscosity * s;
                        let along = axis * (stiff * h).sqrt();
                        *link = (b, along);
                        matrix += outer(along);
                        force += axis * pull;
                        drag += b;
                    }
                    // The wall is a neighbor at rest.
                    let height = self.position[i].z;
                    let (pull, stiff) = spring(height - (1.0 - froth.squeeze) * r, r);
                    force -= Vec3::Z * pull;
                    matrix += outer(Vec3::Z * (stiff * h).sqrt());
                    let touching = (((1.0 + PULL) * r - height) / (PULL * r)).clamp(0.0, 1.0);
                    let area = std::f32::consts::PI * r * r;
                    drag += froth.wall_friction * area * (0.1 + touching);
                    matrix += glam::Mat3::from_diagonal(Vec3::splat(drag));
                    let mass = froth.density * volume(r) as f32;
                    **own = (matrix.inverse(), force + gravity * mass);
                }
                Ok::<(), &'static str>(())
            })?;
        }
        let mut velocity = self.velocity.clone();
        let mut swept = velocity.clone();
        for _ in 0..SWEEPS {
            launch(backend, &mut swept, |i| {
                let (inverse, force) = own[i];
                let mut sum = force;
                let first = near.start[i] as usize;
                for (&(b, along), &j) in links[first..].iter().zip(near.of(i)) {
                    let v = velocity[j as usize];
                    sum += v * b + along * along.dot(v);
                }
                inverse * sum
            });
            std::mem::swap(&mut velocity, &mut swept);
        }
        let moved = self.position.iter_mut().zip(&self.radius).zip(&velocity);
        for ((p, &r), v) in moved {
            *p += *v * h;
            // The wall is solid even if a spring yields.
            p.z = p.z.max(0.2 * r);
            if !p.is_finite() || !v.is_finite() {
                return Err("lather state became non-finite");
            }
        }
        self.velocity = velocity;
        Ok(())
    }

    /// Diffusion, drainage, bursting and the removal of bubbles.
    fn exchange<B: ComputeBackend + ?Sized>(
        &mut self,
        backend: &B,
        dt: f32,
    ) -> Result<(), &'static str> {
        let near = self.neighbors(backend)?;
        let n = self.len();
        let froth = self.froth;
        // Gas that bubble j sends to bubble i, before the limit.
        let flow = |i: usize, j: usize| {
            let (a, b) = (self.radius[i], self.radius[j]);
            let area = disc(self.position[i].distance(self.position[j]), a, b);
            let push = 1.0 / f64::from(b) - 1.0 / f64::from(a);
            f64::from(froth.coarsening) * f64::from(dt) * area * push
        };
        // Share of its outflow that each bubble can afford.
        let mut share = vec![0.0f64; n];
        launch(backend, &mut share, |i| {
            let out = near.of(i).iter().map(|&j| (-flow(i, j as usize)).max(0.0));
            let out: f64 = out.sum();
            let most = 0.25 * volume(self.radius[i]);
            if out > most {
                most / out
            } else {
                1.0
            }
        });
        let mut radius = vec![0.0f32; n];
        launch(backend, &mut radius, |i| {
            let gain = near.of(i).iter().map(|&j| {
                let j = j as usize;
                let q = flow(i, j);
                q * if q > 0.0 { share[j] } else { share[i] }
            });
            grown(self.radius[i], gain.sum())
        });
        let mut drained = vec![(0.0f32, false); n];
        launch(backend, &mut drained, |i| {
            let (exposed, film) = self.thinned(&near, i, dt);
            let limit = froth.rupture * (0.5 + 1.5 * unit(self.id[i]));
            (film, exposed && film < limit)
        });
        let burst: Vec<bool> = drained.iter().map(|d| d.1).collect();
        self.film = drained.iter().map(|d| d.0).collect();
        self.radius = radius;
        for age in &mut self.age {
            *age += dt;
        }
        self.remove(&near, &burst);
        Ok(())
    }

    /// Whether a bubble is exposed, and its film after `dt`.
    fn thinned(&self, near: &Near, i: usize, dt: f32) -> (bool, f32) {
        let covered = near.of(i).iter().any(|&j| {
            let j = j as usize;
            let (axis, d) = self.toward(i, j);
            axis.z > 0.5 && d < self.radius[i] + self.radius[j]
        });
        let h = self.film[i];
        if covered {
            return (false, h);
        }
        // The exact solution of the drainage equation over dt cannot overshoot.
        let size = self.radius[i] * 1e3;
        let relative = h * 1e6;
        let rate = 2.0 * dt * relative * relative * size * size / self.froth.drain_time;
        (true, h / (1.0 + rate).sqrt())
    }

    /// Removes burst bubbles and those that have become too small, in the order of the ids.
    fn remove(&mut self, near: &Near, burst: &[bool]) {
        let n = self.len();
        let mut gone: Vec<usize> = (0..n)
            .filter(|&i| burst[i] || self.radius[i] < SMALLEST)
            .collect();
        if gone.is_empty() {
            return;
        }
        gone.sort_unstable_by_key(|&i| (self.id[i], i));
        let mut alive = vec![true; n];
        for &i in &gone {
            alive[i] = false;
            let gas = volume(self.radius[i]);
            let heir = if burst[i] {
                None
            } else {
                let p = self.position[i];
                let mut best = (0.0, None);
                for &j in near.of(i) {
                    let j = j as usize;
                    let area = disc(p.distance(self.position[j]), self.radius[i], self.radius[j]);
                    if alive[j] && !burst[j] && area > best.0 {
                        best = (area, Some(j));
                    }
                }
                best.1
            };
            match heir {
                Some(j) => self.radius[j] = grown(self.radius[j], gas),
                None => self.released += gas,
            }
        }
        keep(&mut self.position, &alive);
        keep(&mut self.velocity, &alive);
        keep(&mut self.radius, &alive);
        keep(&mut self.age, &alive);
        keep(&mut self.film, &alive);
        keep(&mut self.id, &alive);
    }
}

fn keep<T>(values: &mut Vec<T>, alive: &[bool]) {
    let mut flags = alive.iter();
    values.retain(|_| flags.next() == Some(&true));
}

fn fits(position: Vec3, radius: f32) -> bool {
    position.abs().max_element() <= REACH
        && position.is_finite()
        && (RADII[0]..=RADII[1]).contains(&radius)
}

fn outer(v: Vec3) -> glam::Mat3 {
    glam::Mat3::from_cols(v * v.x, v * v.y, v * v.z)
}

fn unit(id: u32) -> f32 {
    (hash_u32(id) >> 8) as f32 / 16_777_216.0
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::backend::CpuRayonBackend;

    #[test]
    fn one_wavelength_peaks_first_at_a_quarter_of_it_in_the_film() {
        let (n, wavelength) = (1.33f64, 550.0f64);
        for cos in [1.0, 0.8, 0.5, 0.2f64] {
            let inside = (1.0 - (1.0 - cos * cos) / (n * n)).sqrt();
            let r = (cos - n * inside) / (cos + n * inside);
            let at = |thickness: f64| {
                airy(
                    r * r,
                    sin_squared(2.0 * n * thickness * inside / wavelength),
                )
            };
            assert_eq!(at(0.0), 0.0);
            let step = 0.01;
            let mut d = 0.0;
            while at(d + step) > at(d) {
                d += step;
            }
            let expected = wavelength / (4.0 * n * inside);
            assert!(
                (d - expected).abs() <= step,
                "cos {cos}: {d} not {expected}"
            );
        }
    }

    #[test]
    fn neighbors_match_a_search_of_all_pairs() {
        let mut lather = Lather::new(Froth::default()).unwrap();
        for i in 0..600u32 {
            let p = Vec3::new(unit(3 * i), unit(3 * i + 1), unit(3 * i + 2)) * 0.02;
            // A few large bubbles among many small ones.
            let r = if i % 97 == 0 {
                6e-3
            } else {
                2e-4 + 8e-4 * unit(i + 7000)
            };
            lather.add(p, r, 500e-9).unwrap();
        }
        let near = lather.neighbors(&CpuRayonBackend::new()).unwrap();
        for i in 0..lather.len() {
            let brute: Vec<u32> = (0..lather.len())
                .filter(|&j| {
                    let (a, b) = (lather.radius[i], lather.radius[j]);
                    let far = a + b + PULL * a.min(b);
                    j != i && lather.position[i].distance_squared(lather.position[j]) < far * far
                })
                .map(|j| j as u32)
                .collect();
            assert_eq!(near.of(i), brute, "bubble {i}");
        }
    }

    #[test]
    fn bubbles_crowded_into_one_place_are_an_error() {
        let mut lather = Lather::new(Froth::default()).unwrap();
        // Every pair touches, and 65,537 * 65,536 links do not fit in a u32.
        for _ in 0..65_537 {
            lather.add(Vec3::Z * 1e-3, 1e-3, 500e-9).unwrap();
        }
        let hash = lather.state_hash();
        let result = lather.step_with(&CpuRayonBackend::new(), LatherStep::default());
        assert_eq!(result, Err("too many neighboring bubbles"));
        assert_eq!(lather.state_hash(), hash);
    }
}
