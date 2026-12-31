//! Open water from many linear waves that obey the dispersion relation
//! `w² = (g k + s k³) tanh(k d)`, summed by an FFT on periodic tiles (Tessendorf 2001).
//!
//! The waves do not interact, run up a beach or break, and one depth `d` enters the
//! relation. A [SeaFrame] is a height over the xz plane: points do not move sideways, so
//! crests are as round as troughs. A [ChoppyFrame] adds the horizontal shift of Tessendorf
//! and its derivatives, from which [crate::mesh::wave_mesh] builds a surface with sharp
//! crests and the Jacobian that tells where they overlap.

use std::convert::Infallible;
use std::f64::consts::TAU;
use std::io;

use glam::{DVec4, Vec2, Vec4};

use crate::backend::{ComputeBackend, CpuRayonBackend};
use crate::math::hash_u32;
use crate::math::portable::{cos, exp_f64, exp_m1_f64, ln_f64, simd::sin_cos4, sin};

/// Gravity in m/s².
const GRAVITY: f64 = 9.81;
/// Surface tension over density of water in m³/s².
const CAPILLARY: f64 = 7.2e-5;
/// Largest number of texels of all tiles together.
const MAX_TEXELS: usize = 1 << 22;

/// Waves around one wavelength. Their variance is log-normal in the wavenumber.
#[derive(Debug, Clone, Copy)]
pub struct WaveBand {
    /// Dominant wavelength in m.
    pub wavelength: f32,
    /// Standard deviation of the elevation in m.
    pub rms: f32,
    /// Standard deviation of ln k.
    pub width: f32,
    /// Where the waves travel, over the xz plane. Any length but zero.
    pub direction: Vec2,
    /// Exponent `s` of the spreading `cos^2s(angle / 2)` around the direction. 0 sends
    /// waves to all sides alike.
    pub spread: f32,
}

/// One periodic square of water.
#[derive(Debug, Clone, Copy)]
pub struct SeaTile {
    /// Samples along an edge, a power of two.
    pub texels: usize,
    /// Edge length and period in m.
    pub edge: f32,
}

#[derive(Debug, Clone)]
struct Waves {
    n: usize,
    edge: f32,
    /// Amplitude and phase of the wave along `k`, and of the one along `-k`, mirrored.
    start: Vec<[Vec2; 2]>,
    /// rad/s.
    omega: Vec<f64>,
}

/// A spectrum of waves. [Sea::at_time] gives the surface.
#[derive(Debug, Clone)]
pub struct Sea {
    tiles: Vec<Waves>,
}

#[derive(Debug, Clone)]
struct Tile {
    n: usize,
    /// Distance between samples in m.
    step: f64,
    /// Height, slopes along x and z and their mixed derivative, in rows of `n`.
    nodes: Vec<[f32; 4]>,
}

/// The surface of a [Sea] at one instant.
///
/// It is a bicubic Hermite patch between the samples of every tile, so height and slope are
/// continuous everywhere. To intersect rays with it, sample it into a
/// [HeightMap](crate::heightmap::HeightMap), whose cells then limit the detail of the hits:
///
/// ```
/// use symplect3d::glam::Vec2;
/// use symplect3d::heightmap::HeightMap;
/// use symplect3d::sea::{Sea, SeaTile, WaveBand};
///
/// let band = WaveBand {
///     wavelength: 8.0,
///     rms: 0.1,
///     width: 0.3,
///     direction: Vec2::new(1.0, 0.5),
///     spread: 6.0,
/// };
/// let tile = SeaTile { texels: 64, edge: 61.0 };
/// let waves = Sea::new(&[tile], &[band], f32::INFINITY, 1)?.at_time(2.5)?;
/// let map = HeightMap::from_fn(Vec2::ZERO, 0.25, 101, 101, |p| waves.height(p))
///     .map_err(std::io::Error::other)?;
/// assert_eq!(map.height(Vec2::new(5.0, 5.0)), waves.height(Vec2::new(5.0, 5.0)));
/// # Ok::<(), std::io::Error>(())
/// ```
#[derive(Debug, Clone)]
pub struct SeaFrame {
    tiles: Vec<Tile>,
    max_height: f32,
}

/// A [SeaFrame] with the horizontal shift of its points, as [Sea::choppy_at_time] gives
/// them. Both parts are bicubic Hermite patches between the same samples.
#[derive(Debug, Clone)]
pub struct ChoppyFrame {
    surface: SeaFrame,
    /// Shift along x and along z of every tile, with derivatives like a height.
    shifts: Vec<[Tile; 2]>,
}

/// One point of a [ChoppyFrame]. The water above `xz` moves to `xz + c * shift` at the
/// height `height`, where `c` is the choppiness that the caller picks.
#[derive(Debug, Clone, Copy)]
pub struct ChoppySample {
    /// Elevation in m, the same bits as [SeaFrame::height].
    pub height: f32,
    /// Derivatives of the height along x and z, the same bits as [SeaFrame::slope].
    pub slope: Vec2,
    /// Horizontal shift along x and z in m for a choppiness of 1.
    pub shift: Vec2,
    /// Derivatives of both parts of `shift` along x.
    pub shift_dx: Vec2,
    /// Derivatives of both parts of `shift` along z.
    pub shift_dz: Vec2,
}

fn invalid(message: &'static str) -> io::Error {
    io::Error::new(io::ErrorKind::InvalidInput, message)
}

/// Angular frequency in rad/s of the wavenumber `k` in 1/m over the depth `d` in m.
fn angular_frequency(k: f64, depth: f64) -> f64 {
    let x = 2.0 * k * depth;
    // tanh(k d), which is 1 to the precision of f64 long before the exponential overflows.
    let tanh = if x < 44.0 {
        let e = exp_m1_f64(x);
        e / (e + 2.0)
    } else {
        1.0
    };
    ((GRAVITY * k + CAPILLARY * k * k * k) * tanh).sqrt()
}

/// Wave number of an index of the FFT along one axis. None for the Nyquist index, whose
/// wave has no direction.
fn signed(index: usize, n: usize) -> Option<i32> {
    match index.cmp(&(n / 2)) {
        std::cmp::Ordering::Less => Some(index as i32),
        std::cmp::Ordering::Equal => None,
        std::cmp::Ordering::Greater => Some(index as i32 - n as i32),
    }
}

/// The wavenumbers in 1/m that every tile carries, so that no wave counts twice.
fn ranges(tiles: &[SeaTile]) -> Vec<(f64, f64)> {
    let mut lower = 0.0;
    (0..tiles.len())
        .map(|i| {
            let mut upper = f64::INFINITY;
            if let Some(next) = tiles.get(i + 1) {
                // The next tile takes over once 8 waves fit on it, or once this one has
                // fewer than 6 samples per wave.
                let samples = 6.0 * f64::from(tiles[i].edge) / tiles[i].texels as f64;
                let shortest = samples.max(f64::from(next.edge) / 8.0);
                upper = (TAU / shortest).max(lower);
            }
            let range = (lower, upper);
            lower = upper;
            range
        })
        .collect()
}

/// Two numbers in [0, 1) that belong to one wave of one tile.
fn random(seed: u32, tile: usize, m: i32, n: i32) -> (f64, f64) {
    let wave = hash_u32(hash_u32(hash_u32(seed) ^ tile as u32) ^ m as u32) ^ n as u32;
    let unit = |stream: u32| f64::from(hash_u32(hash_u32(wave) ^ stream)) / 4_294_967_296.0;
    (unit(0x9e37_79b9), unit(0x7f4a_7c15))
}

impl Sea {
    /// Waves of `bands` on `tiles` over water of `depth` m, which may be infinite.
    ///
    /// Tiles go from the longest edge to the shortest, and each carries its own range of
    /// wavelengths: a tile hands over to the next one below an eighth of that one's edge
    /// or below 6 of its own samples, whichever is longer. Periods that are no multiples
    /// of each other hide the repetition.
    ///
    /// The variance of a band goes to the waves that the tiles hold, so `rms` is met even
    /// if the tails of the band do not fit. A dominant wavelength longer than the first
    /// edge or shorter than 2 samples of the last tile is an error. The sum of
    /// independent bands has the root of the summed squares of their `rms`. At one instant
    /// it differs from that by the waves that run against each other, which is most for
    /// few waves and a small `spread`.
    ///
    /// The same `seed` gives the same sea on every platform.
    ///
    /// Needs a tile and a band, a power of two from 4 as `texels`, at most 2^22 texels in
    /// all, edges from 1e-3 to 1e6 m, and finite bands with positive `wavelength` and
    /// `width`, `rms` from 0 to 1e5 m and no negative `spread`.
    pub fn new(tiles: &[SeaTile], bands: &[WaveBand], depth: f32, seed: u32) -> io::Result<Self> {
        if tiles.is_empty() || bands.is_empty() {
            return Err(invalid("a sea needs at least one tile and one band"));
        }
        let mut texels = 0usize;
        for (i, tile) in tiles.iter().enumerate() {
            if !tile.texels.is_power_of_two() || tile.texels < 4 {
                return Err(invalid("texels of a tile must be a power of two from 4"));
            }
            texels = tile
                .texels
                .checked_mul(tile.texels)
                .and_then(|n| n.checked_add(texels))
                .filter(|&n| n <= MAX_TEXELS)
                .ok_or_else(|| invalid("tiles may hold at most 2^22 texels in all"))?;
            if !(1e-3..=1e6).contains(&tile.edge) {
                return Err(invalid(
                    "edges of tiles must measure between 1e-3 and 1e6 m",
                ));
            }
            if i > 0 && tile.edge >= tiles[i - 1].edge {
                return Err(invalid(
                    "tiles must go from the longest edge to the shortest",
                ));
            }
        }
        if depth.is_nan() || depth <= 0.0 {
            return Err(invalid("the depth of a sea must be positive"));
        }
        let (first, last) = (tiles[0], tiles[tiles.len() - 1]);
        for band in bands {
            let positive = |v: f32| v.is_finite() && v > 0.0;
            let not_negative = |v: f32| v.is_finite() && v >= 0.0;
            if !positive(band.wavelength)
                || !positive(band.width)
                || !not_negative(band.spread)
                || !not_negative(band.rms)
                || band.rms > 1e5
                || !band.direction.is_finite()
                || band.direction == Vec2::ZERO
            {
                return Err(invalid("a wave band has a value out of range"));
            }
            if band.wavelength > first.edge
                || f64::from(band.wavelength) < 2.0 * f64::from(last.edge) / last.texels as f64
            {
                return Err(invalid("the tiles cannot hold the wavelength of a band"));
            }
        }

        // Every wave of every tile: its index, direction, wavenumber and random numbers.
        struct Wave {
            tile: usize,
            at: usize,
            k: f64,
            unit: (f64, f64),
            /// The share of an exponentially distributed energy.
            chance: f64,
            phase: f64,
            /// Area in the plane of wavenumbers.
            area: f64,
        }
        let mut waves = Vec::new();
        for (i, (tile, (lower, upper))) in tiles.iter().zip(ranges(tiles)).enumerate() {
            let n = tile.texels;
            let spacing = TAU / f64::from(tile.edge);
            for at in 0..n * n {
                let (Some(x), Some(z)) = (signed(at % n, n), signed(at / n, n)) else {
                    continue;
                };
                let (kx, kz) = (f64::from(x) * spacing, f64::from(z) * spacing);
                let k = (kx * kx + kz * kz).sqrt();
                if k == 0.0 || k < lower || k >= upper {
                    continue;
                }
                let (a, b) = random(seed, i, x, z);
                waves.push(Wave {
                    tile: i,
                    at,
                    k,
                    unit: (kx / k, kz / k),
                    chance: -ln_f64(1.0 - a),
                    phase: b,
                    area: spacing * spacing,
                });
            }
        }

        let mut energy = vec![0.0; waves.len()];
        let mut share = vec![0.0; waves.len()];
        for band in bands {
            let peak = TAU / f64::from(band.wavelength);
            let (x, z) = (f64::from(band.direction.x), f64::from(band.direction.y));
            let length = (x * x + z * z).sqrt();
            let (x, z) = (x / length, z / length);
            let (width, spread) = (f64::from(band.width), f64::from(band.spread));
            let mut total = 0.0;
            for (share, wave) in share.iter_mut().zip(&waves) {
                let off = ln_f64(wave.k / peak) / width;
                // cos²(angle / 2), from the cosine of the angle.
                let half = 0.5 + 0.5 * (wave.unit.0 * x + wave.unit.1 * z);
                let fan = if spread == 0.0 {
                    1.0
                } else if half > 1e-12 {
                    exp_f64(spread * ln_f64(half))
                } else {
                    0.0
                };
                // Over k² the variance is log-normal in k.
                *share =
                    exp_f64(-0.5 * off * off) * fan * wave.area / (wave.k * wave.k) * wave.chance;
                total += *share;
            }
            if !(total > 1e-290 && total.is_finite()) {
                return Err(invalid("no wave of the tiles lies in a band"));
            }
            // Scaling what was drawn, not what is expected, meets rms with few waves too.
            let rms = f64::from(band.rms);
            let scale = rms * rms / total;
            for (energy, share) in energy.iter_mut().zip(&share) {
                *energy += share * scale;
            }
        }

        let mut start: Vec<Vec<Vec2>> = tiles
            .iter()
            .map(|t| vec![Vec2::ZERO; t.texels * t.texels])
            .collect();
        for (wave, energy) in waves.iter().zip(&energy) {
            // The wave and its mirror image each carry half of the variance.
            let amplitude = (0.5 * energy).sqrt() as f32;
            let phase = (TAU * wave.phase) as f32;
            start[wave.tile][wave.at] = Vec2::new(cos(phase), sin(phase)) * amplitude;
        }
        let tiles = tiles
            .iter()
            .zip(start)
            .map(|(tile, start)| {
                let n = tile.texels;
                let spacing = TAU / f64::from(tile.edge);
                let mirror = |at: usize| ((n - at / n) % n) * n + (n - at % n) % n;
                Waves {
                    n,
                    edge: tile.edge,
                    start: (0..n * n)
                        .map(|at| {
                            let back = start[mirror(at)];
                            [start[at], Vec2::new(back.x, -back.y)]
                        })
                        .collect(),
                    omega: (0..n * n)
                        .map(|at| {
                            let k = |i| f64::from(signed(i, n).unwrap_or(0)) * spacing;
                            let (x, z) = (k(at % n), k(at / n));
                            angular_frequency((x * x + z * z).sqrt(), f64::from(depth))
                        })
                        .collect(),
                }
            })
            .collect();
        Ok(Self { tiles })
    }

    /// The surface `t` seconds after the start, on all CPU cores. See [Self::at_time_with].
    pub fn at_time(&self, t: f32) -> io::Result<SeaFrame> {
        self.at_time_with(&CpuRayonBackend, t)
    }

    /// The surface `t` seconds after the start. It depends on `t` alone, so frames may come
    /// in any order, and not on the backend.
    ///
    /// Phases are computed in f64, but `t` itself is an f32: it resolves 1 ms only up to
    /// 16,384 s, and later frames move in steps. An error for a time that is not finite.
    pub fn at_time_with<B: ComputeBackend + ?Sized>(
        &self,
        backend: &B,
        t: f32,
    ) -> io::Result<SeaFrame> {
        if !t.is_finite() {
            return Err(invalid("the time of a sea must be finite"));
        }
        let mut max_height = 0.0;
        let tiles: Vec<Tile> = self
            .tiles
            .iter()
            .map(|waves| {
                let tile = waves.at_time(backend, f64::from(t));
                max_height += tile.bound();
                tile
            })
            .collect();
        Ok(SeaFrame {
            tiles,
            // Room for the rounding of the interpolation.
            max_height: max_height * 1.0001,
        })
    }

    /// The surface with its horizontal shift `t` seconds after the start, on all CPU cores.
    /// See [Self::choppy_at_time_with].
    pub fn choppy_at_time(&self, t: f32) -> io::Result<ChoppyFrame> {
        self.choppy_at_time_with(&CpuRayonBackend, t)
    }

    /// [Self::at_time_with] with the horizontal shift that moves water towards the crests.
    /// The height has the bits of [Self::at_time_with]. It takes three times as long and as
    /// much memory.
    pub fn choppy_at_time_with<B: ComputeBackend + ?Sized>(
        &self,
        backend: &B,
        t: f32,
    ) -> io::Result<ChoppyFrame> {
        if !t.is_finite() {
            return Err(invalid("the time of a sea must be finite"));
        }
        let mut max_height = 0.0;
        let mut tiles = Vec::with_capacity(self.tiles.len());
        let mut shifts = Vec::with_capacity(self.tiles.len());
        for waves in &self.tiles {
            let (tile, shift) = waves.choppy_at_time(backend, f64::from(t));
            max_height += tile.bound();
            tiles.push(tile);
            shifts.push(shift);
        }
        Ok(ChoppyFrame {
            surface: SeaFrame {
                tiles,
                max_height: max_height * 1.0001,
            },
            shifts,
        })
    }
}

impl Waves {
    fn at_time<B: ComputeBackend + ?Sized>(&self, backend: &B, t: f64) -> Tile {
        self.tile(backend, self.spectrum(backend, t))
    }

    /// The samples of two spectra, each of two real fields, in the order of the nodes.
    fn tile<B: ComputeBackend + ?Sized>(
        &self,
        backend: &B,
        [mut first, mut second]: [Vec<Vec2>; 2],
    ) -> Tile {
        let n = self.n;
        let mut scratch = vec![Vec2::ZERO; n * n];
        let twiddle = twiddles(n);
        fft2(backend, &twiddle, &mut first, &mut scratch);
        fft2(backend, &twiddle, &mut second, &mut scratch);
        Tile {
            n,
            step: f64::from(self.edge) / n as f64,
            nodes: first
                .iter()
                .zip(&second)
                .map(|(a, b)| [a.x, a.y, b.x, b.y])
                .collect(),
        }
    }

    /// The height and the shifts along x and z.
    fn choppy_at_time<B: ComputeBackend + ?Sized>(&self, backend: &B, t: f64) -> (Tile, [Tile; 2]) {
        let spectrum = self.spectrum(backend, t);
        let [x, x_mixed, z, z_mixed] = self.shift_spectrum(backend, &spectrum[0]);
        (
            self.tile(backend, spectrum),
            [
                self.tile(backend, [x, x_mixed]),
                self.tile(backend, [z, z_mixed]),
            ],
        )
    }

    /// The transforms of the shift `D` with `D(k) = i k/|k| H(k)`, from the first part of
    /// [Self::spectrum], which is `(1 - kx) H`. In pairs: `Dx` with its derivative along x,
    /// that along z with the mixed one, and the same for `Dz`. The wave of wavenumber zero
    /// has no direction and shifts nothing.
    fn shift_spectrum<B: ComputeBackend + ?Sized>(
        &self,
        backend: &B,
        height: &[Vec2],
    ) -> [Vec<Vec2>; 4] {
        let n = self.n;
        let spacing = TAU / f64::from(self.edge);
        let wavenumber = |i| (f64::from(signed(i, n).unwrap_or(0)) * spacing) as f32;
        let mut fields: [Vec<Vec2>; 4] = std::array::from_fn(|_| vec![Vec2::ZERO; n * n]);
        let [a, b, c, d] = &mut fields;
        let mut rows: Vec<_> = a
            .chunks_mut(n)
            .zip(b.chunks_mut(n))
            .zip(c.chunks_mut(n).zip(d.chunks_mut(n)))
            .collect();
        let Ok(()) = backend.try_for_each_mut(&mut rows, |z, ((a, b), (c, d))| {
            let kz = wavenumber(z);
            for x in 0..n {
                let kx = wavenumber(x);
                let k = (kx * kx + kz * kz).sqrt();
                if k == 0.0 {
                    continue;
                }
                let g = height[z * n + x];
                let turned = Vec2::new(-g.y, g.x);
                let (ux, uz) = (kx / k, kz / k);
                a[x] = turned * ux;
                b[x] = g * (-ux * kz);
                c[x] = turned * uz;
                d[x] = g * (-uz * kz);
            }
            Ok::<(), Infallible>(())
        });
        fields
    }

    /// The Fourier transforms of the height and of the slope along z. Two real fields share
    /// each: the height with the slope along x, and the slope along z with the mixed
    /// derivative.
    fn spectrum<B: ComputeBackend + ?Sized>(&self, backend: &B, t: f64) -> [Vec<Vec2>; 2] {
        let n = self.n;
        let spacing = TAU / f64::from(self.edge);
        let wavenumber = |i| (f64::from(signed(i, n).unwrap_or(0)) * spacing) as f32;
        let across: Vec<f32> = (0..n).map(|x| 1.0 - wavenumber(x)).collect();
        let mut height = vec![Vec2::ZERO; n * n];
        let mut steep = vec![Vec2::ZERO; n * n];
        let mut rows: Vec<_> = height.chunks_mut(n).zip(steep.chunks_mut(n)).collect();
        let Ok(()) = backend.try_for_each_mut(&mut rows, |z, (height, steep)| {
            let kz = wavenumber(z);
            // The edge is a power of two from 4, so four lanes at a time leave no rest.
            for x in (0..n).step_by(4) {
                let at = z * n + x;
                let start = &self.start[at..at + 4];
                let part =
                    |f: fn(&[Vec2; 2]) -> f32| Vec4::from_array([0, 1, 2, 3].map(|i| f(&start[i])));
                let along = [part(|w| w[0].x), part(|w| w[0].y)];
                let against = [part(|w| w[1].x), part(|w| w[1].y)];
                let zero = |[x, y]: [Vec4; 2]| x.cmpeq(Vec4::ZERO) & y.cmpeq(Vec4::ZERO);
                let still = zero(along) & zero(against);
                if still.all() {
                    continue;
                }
                let turns = DVec4::from_slice(&self.omega[at..at + 4]) * t / TAU;
                let phase = ((turns - turns.round()) * TAU).as_vec4();
                let (s, c) = sin_cos4(phase);
                let (a, b) = (times4(along, [c, -s]), times4(against, [c, s]));
                let h = [a[0] + b[0], a[1] + b[1]];
                let across = Vec4::from_slice(&across[x..x + 4]);
                let store = |to: &mut [Vec2], re: Vec4, im: Vec4| {
                    // Lanes without a wave keep their positive zeros.
                    let [re, im] = [re, im].map(|v| Vec4::select(still, Vec4::ZERO, v).to_array());
                    for (i, to) in to[x..x + 4].iter_mut().enumerate() {
                        *to = Vec2::new(re[i], im[i]);
                    }
                };
                store(height, h[0] * across, h[1] * across);
                store(steep, -h[1] * (kz * across), h[0] * (kz * across));
            }
            Ok::<(), Infallible>(())
        });
        [height, steep]
    }
}

/// Product of complex numbers.
#[inline]
fn times(a: Vec2, b: Vec2) -> Vec2 {
    Vec2::new(a.x * b.x - a.y * b.y, a.x * b.y + a.y * b.x)
}

/// [times] in four lanes. Real parts come first.
#[inline]
fn times4(a: [Vec4; 2], b: [Vec4; 2]) -> [Vec4; 2] {
    [a[0] * b[0] - a[1] * b[1], a[0] * b[1] + a[1] * b[0]]
}

/// `exp(2 pi i j / n)` for `j` below `n / 2`.
fn twiddles(n: usize) -> Vec<Vec2> {
    (0..n / 2)
        .map(|j| {
            let angle = (TAU * j as f64 / n as f64) as f32;
            Vec2::new(cos(angle), sin(angle))
        })
        .collect()
}

/// The sum `x[j] = sum of x[k] exp(2 pi i j k / n)` in place (Stockham, radix 2).
fn fft(twiddle: &[Vec2], x: &mut [Vec2], y: &mut [Vec2]) {
    let n = x.len();
    let (mut groups, mut width) = (n / 2, 1);
    let mut in_x = true;
    while groups >= 1 {
        let (from, to): (&[Vec2], &mut [Vec2]) = if in_x { (x, y) } else { (y, x) };
        let (low, high) = from.split_at(n / 2);
        for j in 0..groups {
            let w = twiddle[j * width];
            for k in 0..width {
                let (a, b) = (low[j * width + k], high[j * width + k]);
                to[2 * j * width + k] = a + b;
                to[(2 * j + 1) * width + k] = times(w, a - b);
            }
        }
        in_x = !in_x;
        groups /= 2;
        width *= 2;
    }
    if !in_x {
        x.copy_from_slice(y);
    }
}

/// [fft] along both axes of a square.
fn fft2<B: ComputeBackend + ?Sized>(
    backend: &B,
    twiddle: &[Vec2],
    data: &mut [Vec2],
    scratch: &mut [Vec2],
) {
    let n = 2 * twiddle.len();
    let rows = |data: &mut [Vec2]| {
        let mut blocks: Vec<_> = data.chunks_mut(8 * n).collect();
        let Ok(()) = backend.try_for_each_mut(&mut blocks, |_, block| {
            let mut spare = vec![Vec2::ZERO; n];
            for row in block.chunks_mut(n) {
                fft(twiddle, row, &mut spare);
            }
            Ok::<(), Infallible>(())
        });
    };
    let transpose = |from: &[Vec2], to: &mut [Vec2]| {
        let mut lines: Vec<_> = to.chunks_mut(n).collect();
        let Ok(()) = backend.try_for_each_mut(&mut lines, |j, line| {
            for (i, value) in line.iter_mut().enumerate() {
                *value = from[i * n + j];
            }
            Ok::<(), Infallible>(())
        });
    };
    rows(data);
    transpose(data, scratch);
    rows(scratch);
    transpose(scratch, data);
}

/// Weights of the values and the derivatives at both ends of a cubic Hermite curve, and
/// their derivatives.
#[inline]
fn hermite(t: f32) -> [[f32; 4]; 2] {
    let u = 1.0 - t;
    let value = [
        (1.0 + 2.0 * t) * u * u,
        t * u * u,
        t * t * (1.0 + 2.0 * u),
        -t * t * u,
    ];
    let change = [
        -6.0 * t * u,
        u * (1.0 - 3.0 * t),
        6.0 * t * u,
        t * (3.0 * t - 2.0),
    ];
    [value, change]
}

impl Tile {
    /// Height and slopes at a finite point.
    #[inline(always)]
    fn sample(&self, xz: Vec2) -> (f32, Vec2) {
        let mask = self.n - 1;
        let axis = |x: f32| {
            let u = f64::from(x) / self.step;
            let cell = u.floor();
            let i = cell as i64 as usize & mask;
            ([i, (i + 1) & mask], (u - cell) as f32)
        };
        let (i, fx) = axis(xz.x);
        let (j, fz) = axis(xz.y);
        let ([vx, cx], [vz, cz]) = (hermite(fx), hermite(fz));
        let step = self.step as f32;
        let (mut height, mut dx, mut dz) = (0.0, 0.0, 0.0);
        for (b, &row) in j.iter().enumerate() {
            for (a, &column) in i.iter().enumerate() {
                let [h, sx, sz, sxz] = self.nodes[row * self.n + column];
                // Value and derivative weights of this corner, per axis.
                let (v, d, cv, cd) = (vx[2 * a], vx[2 * a + 1], cx[2 * a], cx[2 * a + 1]);
                let level = v * h + d * step * sx;
                let tilt = v * sz + d * step * sxz;
                height += vz[2 * b] * level + vz[2 * b + 1] * step * tilt;
                dz += cz[2 * b] * level + cz[2 * b + 1] * step * tilt;
                let level = cv * h + cd * step * sx;
                let tilt = cv * sz + cd * step * sxz;
                dx += vz[2 * b] * level + vz[2 * b + 1] * step * tilt;
            }
        }
        (height, Vec2::new(dx / step, dz / step))
    }

    /// No point of the patches lies further from zero than their Bezier control points.
    fn bound(&self) -> f32 {
        let third = self.step as f32 / 3.0;
        let mut bound = 0.0f32;
        for &[h, sx, sz, sxz] in &self.nodes {
            let (x, z, xz) = (sx * third, sz * third, sxz * third * third);
            for a in [-1.0, 0.0, 1.0] {
                for b in [-1.0, 0.0, 1.0] {
                    let v = (h + a * x + b * z + a * b * xz).abs();
                    bound = if v > bound { v } else { bound };
                }
            }
        }
        bound
    }
}

impl SeaFrame {
    /// Elevation in m. NaN for a coordinate that is not finite.
    #[inline]
    pub fn height(&self, xz: Vec2) -> f32 {
        if !xz.is_finite() {
            return f32::NAN;
        }
        self.tiles.iter().map(|tile| tile.sample(xz).0).sum()
    }

    /// Derivatives of [Self::height] along x and z. Zero for a coordinate that is not
    /// finite.
    #[inline]
    pub fn slope(&self, xz: Vec2) -> Vec2 {
        if !xz.is_finite() {
            return Vec2::ZERO;
        }
        self.tiles.iter().map(|tile| tile.sample(xz).1).sum()
    }

    /// No point of the surface lies further than this above or below zero.
    #[inline]
    pub fn max_height(&self) -> f32 {
        self.max_height
    }
}

impl ChoppyFrame {
    /// The surface without the shift.
    #[inline]
    pub fn surface(&self) -> &SeaFrame {
        &self.surface
    }

    /// Height, shift and derivatives of the water that rests above `xz`. A coordinate that
    /// is not finite gives a NaN height and zeros.
    pub fn sample(&self, xz: Vec2) -> ChoppySample {
        let mut sample = ChoppySample {
            height: self.surface.height(xz),
            slope: self.surface.slope(xz),
            shift: Vec2::ZERO,
            shift_dx: Vec2::ZERO,
            shift_dz: Vec2::ZERO,
        };
        if !xz.is_finite() {
            return sample;
        }
        for [along_x, along_z] in &self.shifts {
            let ((x, x_slope), (z, z_slope)) = (along_x.sample(xz), along_z.sample(xz));
            sample.shift += Vec2::new(x, z);
            sample.shift_dx += Vec2::new(x_slope.x, z_slope.x);
            sample.shift_dz += Vec2::new(x_slope.y, z_slope.y);
        }
        sample
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Runs `f` on pools of 1, 4 and 11 threads.
    fn on_pools(f: impl Fn() + Sync) {
        for threads in [1, 4, 11] {
            let pool = rayon::ThreadPoolBuilder::new().num_threads(threads);
            pool.build().unwrap().install(&f);
        }
    }

    #[test]
    fn spectrum_lanes_have_the_bits_of_single_waves() {
        let band = WaveBand {
            wavelength: 3.0,
            rms: 0.1,
            width: 0.4,
            direction: Vec2::new(-0.35, -1.0),
            spread: 3.0,
        };
        let tiles = [(64, 40.0), (128, 9.0), (4, 1.0)];
        let tiles = tiles.map(|(texels, edge)| SeaTile { texels, edge });
        let mut sea = Sea::new(&tiles, &[band], 2.0, 7).unwrap();
        // Waves that stand still next to moving ones, also with negative zeros.
        for (i, start) in sea.tiles[1].start.iter_mut().enumerate() {
            if i % 5 == 0 {
                *start = [Vec2::ZERO, Vec2::new(-0.0, 0.0)];
            } else if i % 7 == 0 {
                start[i % 2] = Vec2::ZERO;
            }
        }
        let bits = |v: &[Vec2]| -> Vec<[u32; 2]> {
            v.iter().map(|v| v.to_array().map(f32::to_bits)).collect()
        };
        for waves in &sea.tiles {
            for t in [0.0, 0.1, 2.5, -7.25, 16_383.97, 1e12, f64::from(f32::MAX)] {
                let n = waves.n;
                let spacing = TAU / f64::from(waves.edge);
                let wavenumber = |i| (f64::from(signed(i, n).unwrap_or(0)) * spacing) as f32;
                let mut height = vec![Vec2::ZERO; n * n];
                let mut steep = vec![Vec2::ZERO; n * n];
                for at in 0..n * n {
                    let [along, against] = waves.start[at];
                    if along == Vec2::ZERO && against == Vec2::ZERO {
                        continue;
                    }
                    let turns = waves.omega[at] * t / TAU;
                    let phase = ((turns - turns.round()) * TAU) as f32;
                    let (c, s) = (cos(phase), sin(phase));
                    let h = times(along, Vec2::new(c, -s)) + times(against, Vec2::new(c, s));
                    let (kx, kz) = (wavenumber(at % n), wavenumber(at / n));
                    height[at] = h * (1.0 - kx);
                    steep[at] = Vec2::new(-h.y, h.x) * (kz * (1.0 - kx));
                }
                on_pools(|| {
                    let lanes = waves.spectrum(&CpuRayonBackend, t);
                    assert!(bits(&lanes[0]) == bits(&height), "height, n = {n}, t = {t}");
                    assert!(bits(&lanes[1]) == bits(&steep), "slope, n = {n}, t = {t}");
                });
            }
        }
    }

    #[test]
    fn the_fft_matches_the_direct_sum() {
        let n = 16;
        let input: Vec<Vec2> = (0..n as u32)
            .map(|i| Vec2::new((hash_u32(i) % 101) as f32, (hash_u32(i + 99) % 89) as f32) / 100.0)
            .collect();
        let mut output = input.clone();
        fft(&twiddles(n), &mut output, &mut vec![Vec2::ZERO; n]);
        for (j, out) in output.iter().enumerate() {
            let mut sum = (0.0f64, 0.0f64);
            for (k, v) in input.iter().enumerate() {
                let (s, c) = (TAU * (j * k % n) as f64 / n as f64).sin_cos();
                sum.0 += f64::from(v.x) * c - f64::from(v.y) * s;
                sum.1 += f64::from(v.x) * s + f64::from(v.y) * c;
            }
            assert!(
                (f64::from(out.x) - sum.0).abs() < 1e-4,
                "{j}: {out} {sum:?}"
            );
            assert!(
                (f64::from(out.y) - sum.1).abs() < 1e-4,
                "{j}: {out} {sum:?}"
            );
        }
    }

    // Normalizing hides a wave that counts twice from the total variance, but not from
    // the share of the tiles.
    #[test]
    fn every_tile_holds_the_share_of_the_band_that_its_wavelengths_have() {
        let tiles =
            [(256, 97.0), (128, 23.0), (64, 5.3)].map(|(texels, edge)| SeaTile { texels, edge });
        let (wavelength, width, rms) = (3.0, 0.8, 0.5);
        let band = WaveBand {
            wavelength,
            rms,
            width,
            direction: Vec2::X,
            spread: 0.0,
        };
        let sea = Sea::new(&tiles, &[band], f32::INFINITY, 5).unwrap();

        // Where a tile hands over: 8 waves on the next edge, or 6 samples of its own.
        let handover = [23.0 / 8.0f64, 6.0 * 23.0 / 128.0];
        let peak = TAU / f64::from(wavelength);
        let off = |shortest: f64| (TAU / shortest / peak).ln() / f64::from(width);
        let limits = [-8.0, off(handover[0]), off(handover[1]), 8.0];
        let area = |a: f64, b: f64| {
            let step = (b - a) / 4000.0;
            (0..4000)
                .map(|i| (-0.5 * (a + (f64::from(i) + 0.5) * step).powi(2)).exp() * step)
                .sum::<f64>()
        };
        for (i, waves) in sea.tiles.iter().enumerate() {
            let held: f64 = waves
                .start
                .iter()
                .map(|[along, _]| 2.0 * f64::from(along.length_squared()))
                .sum();
            let expected = area(limits[i], limits[i + 1]) / area(-8.0, 8.0);
            let held = held / f64::from(rms * rms);
            assert!(
                (held - expected).abs() < 0.04,
                "tile {i}: {held} for {expected}"
            );
        }
    }
}
