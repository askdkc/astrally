//! Equirectangular environment maps: loading, lookup and importance sampling.
//!
//! [EnvMap] reads Radiance `.hdr` files and a small part of OpenEXR from a local file or
//! from memory. It never touches the network. Values are linear radiance. OpenEXR files
//! are assumed to use the Rec.709 primaries.
//!
//! # Directions
//!
//! The top row of the map looks along +Y and the bottom row along -Y. The middle column
//! looks along -Z, and +X lies a quarter of the width to its right, so the picture is not
//! mirrored for a viewer inside it. [EnvMap::with_yaw_offset] turns the map about +Y.
//!
//! # Sampling
//!
//! [EnvMap::sample_direction] picks a texel with a probability proportional to its
//! luminance times its solid angle, and then a direction that is uniform in solid angle
//! inside the texel. The luminance of a texel here is the mean of the bilinear
//! reconstruction over it, which is `[1, 6, 1] / 8` of its neighbors in each axis. The
//! luminance of the texel alone would give a probability of zero to places where
//! [EnvMap::sample] already returns the light of a neighbor, and estimates would lose
//! that light. A map without any light is sampled uniformly over the sphere.
//!
//! The numbers that pick a texel are read in steps of 2^-24, the spacing of `f32` below one.
//! Every lit row holds a whole count of these steps, at least one, and so does every lit
//! texel of its row. What is left after these ones is shared in proportion to the light.
//! So a light beside a far brighter one can still be drawn, and [EnvMap::pdf] counts the
//! same steps, which makes it the density of the directions as they are drawn.
//!
//! All results come from additions, multiplications, divisions and square roots in a
//! fixed order, so they have the same bits on every platform and with any number of
//! threads.
//!
//! ```
//! use symplect3d::envmap::EnvMap;
//! use symplect3d::glam::Vec3;
//!
//! let sky = EnvMap::from_pixels(4, 2, vec![Vec3::ONE; 8])?;
//! let (dir, radiance, pdf) = sky.sample_direction(0.25, 0.75);
//! assert_eq!(radiance, Vec3::ONE);
//! assert_eq!(pdf.to_bits(), sky.pdf(dir).to_bits());
//! assert!((pdf - 0.25 / std::f32::consts::PI).abs() < 1e-6);
//! # Ok::<(), symplect3d::envmap::EnvMapError>(())
//! ```

use std::f64::consts::{FRAC_PI_2, PI, TAU};
use std::fmt;
use std::fs::{self, File};
use std::io::{self, Read};
use std::path::Path;

use glam::Vec3;

use crate::math::sin_cos;

/// The widest map that loads.
pub const MAX_WIDTH: u32 = 16_384;
/// The tallest map that loads.
pub const MAX_HEIGHT: u32 = 8_192;
/// The most texels that a map can have, as many as 8192 x 4096.
pub const MAX_PIXELS: u64 = 1 << 25;
/// The longest file that loads.
pub const MAX_FILE_BYTES: u64 = 640 << 20;
/// The longest header of a file that loads.
pub const MAX_HEADER_BYTES: usize = 64 << 10;

const MAX_EXR_CHANNELS: usize = 32;
const EXR_MAGIC: [u8; 4] = [0x76, 0x2f, 0x31, 0x01];
/// Angle in radians that a sample keeps from the edges of its texel. It is several times
/// the rounding error of a direction in `f32`, so [EnvMap::pdf] finds the same texel.
const EDGE_ANGLE: f64 = 1e-6;
/// Rec.709 luminance.
const LUMA: [f64; 3] = [0.2126, 0.7152, 0.0722];
/// The numbers `k / NUMBERS` that pick a texel. Each running sum of the sampling tables
/// counts them and ends here.
const NUMBERS: u32 = 1 << 24;

/// Why an environment map could not be loaded or changed.
#[derive(Debug)]
pub enum EnvMapError {
    /// The file could not be read.
    Io(io::Error),
    /// The data breaks the rules of its format, or a value is out of range.
    Invalid(String),
    /// The data may be valid, but uses a part of its format that is not read.
    Unsupported(String),
    /// The file or the map is larger than a limit of this module, or memory ran out.
    TooLarge(String),
}

impl fmt::Display for EnvMapError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Io(e) => write!(f, "cannot read the environment map: {e}"),
            Self::Invalid(what) => write!(f, "invalid environment map: {what}"),
            Self::Unsupported(what) => write!(f, "unsupported environment map: {what}"),
            Self::TooLarge(what) => write!(f, "environment map too large: {what}"),
        }
    }
}

impl std::error::Error for EnvMapError {
    fn source(&self) -> Option<&(dyn std::error::Error + 'static)> {
        match self {
            Self::Io(e) => Some(e),
            _ => None,
        }
    }
}

impl From<io::Error> for EnvMapError {
    fn from(e: io::Error) -> Self {
        Self::Io(e)
    }
}

type Result<T> = std::result::Result<T, EnvMapError>;

fn invalid(what: impl Into<String>) -> EnvMapError {
    EnvMapError::Invalid(what.into())
}

fn unsupported(what: impl Into<String>) -> EnvMapError {
    EnvMapError::Unsupported(what.into())
}

/// An equirectangular map of linear radiance with its sampling tables. It takes 16 bytes
/// per texel.
#[derive(Clone)]
pub struct EnvMap {
    width: usize,
    height: usize,
    /// Rows from +Y to -Y.
    texels: Vec<Vec3>,
    /// Cosine of the polar angle at the `height + 1` edges of the rows.
    row_cos: Vec<f64>,
    /// Solid angle of one texel of each row.
    row_omega: Vec<f64>,
    /// Running count along each row of the numbers that pick a column, shared by the
    /// filtered luminance.
    conditional: Vec<u32>,
    /// Running count over the rows of the numbers that pick a row, shared by luminance
    /// times solid angle.
    marginal: Vec<u32>,
    /// Spherical harmonics of the luminance up to band 2, in the frame of the map.
    harmonics: [f64; 9],
    peak: f32,
    yaw: f64,
    intensity: f64,
}

impl fmt::Debug for EnvMap {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("EnvMap")
            .field("width", &self.width)
            .field("height", &self.height)
            .field("yaw_offset", &self.yaw)
            .field("intensity", &self.intensity)
            .finish_non_exhaustive()
    }
}

impl EnvMap {
    /// Loads a `.hdr` or `.exr` file, told apart by its first bytes. See
    /// [EnvMap::from_bytes].
    pub fn load(path: impl AsRef<Path>) -> Result<Self> {
        let path = path.as_ref();
        // Opening a pipe would wait for a writer, and a device has no length.
        let metadata = fs::metadata(path)?;
        if !metadata.is_file() {
            return Err(invalid("not a regular file"));
        }
        if metadata.len() > MAX_FILE_BYTES {
            return Err(EnvMapError::TooLarge(format!(
                "{} bytes in the file",
                metadata.len()
            )));
        }
        let mut bytes = Vec::new();
        reserve(&mut bytes, metadata.len() as usize)?;
        // The file can grow while it is read.
        File::open(path)?
            .take(MAX_FILE_BYTES + 1)
            .read_to_end(&mut bytes)?;
        Self::from_bytes(&bytes)
    }

    /// Reads a Radiance or an OpenEXR file from memory.
    ///
    /// Radiance files need `FORMAT=32-bit_rle_rgbe` and the `-Y height +X width` order.
    /// Scanlines may be flat or run length encoded in the current form, not the one before
    /// 1991. A value is its mantissa times the power of two of its exponent. `EXPOSURE` and
    /// `COLORCORR` lines are not applied.
    ///
    /// OpenEXR files must have one part of scanlines, without compression or with `RLE`,
    /// and `R`, `G` and `B` channels of half or float values. Other channels are skipped.
    /// The data window must equal the display window. ZIP, PIZ and the other compressions
    /// are not read.
    ///
    /// Negative values, infinities and NaN are errors, as is any value or length that
    /// breaks the format.
    pub fn from_bytes(bytes: &[u8]) -> Result<Self> {
        if bytes.len() as u64 > MAX_FILE_BYTES {
            return Err(EnvMapError::TooLarge(format!("{} bytes", bytes.len())));
        }
        let (width, height, texels) = if bytes.starts_with(&EXR_MAGIC) {
            read_exr(bytes)?
        } else if bytes.starts_with(b"#?") {
            read_hdr(bytes)?
        } else {
            return Err(unsupported("neither a Radiance nor an OpenEXR file"));
        };
        Self::build(width, height, texels)
    }

    /// A map from `width * height` values of linear radiance, rows from +Y to -Y. Every
    /// value must be finite and not negative.
    pub fn from_pixels(width: u32, height: u32, mut pixels: Vec<Vec3>) -> Result<Self> {
        let count = check_size(width, height)?;
        if pixels.len() != count {
            return Err(invalid(format!(
                "{} values for {width} x {height} texels",
                pixels.len()
            )));
        }
        for (index, pixel) in pixels.iter_mut().enumerate() {
            *pixel = Vec3::from_array(check_values(pixel.to_array(), index)?);
        }
        Self::build(width as usize, height as usize, pixels)
    }

    /// Width in texels.
    pub fn width(&self) -> u32 {
        self.width as u32
    }

    /// Height in texels.
    pub fn height(&self) -> u32 {
        self.height as u32
    }

    /// Radiance of the texel `column` from the left in the row `row` from the top, times
    /// the intensity and without the yaw offset. `None` outside the map.
    pub fn texel(&self, column: u32, row: u32) -> Option<Vec3> {
        let (column, row) = (column as usize, row as usize);
        (column < self.width && row < self.height).then(|| {
            let texel = self.texels[row * self.width + column];
            texel
                .to_array()
                .map(f64::from)
                .map(|v| (v * self.intensity) as f32)
                .into()
        })
    }

    /// Turns the map about +Y by `yaw_offset` radians, so that what was seen along -Z is
    /// seen towards +X after a quarter turn. It replaces an earlier offset.
    pub fn with_yaw_offset(mut self, yaw_offset: f32) -> Result<Self> {
        if !yaw_offset.is_finite() {
            return Err(invalid("the yaw offset is not finite"));
        }
        self.yaw = wrap_angle(f64::from(yaw_offset));
        Ok(self)
    }

    /// Multiplies every radiance by `intensity`, which must be finite, not negative and
    /// small enough that the brightest texel stays finite. It replaces an earlier factor
    /// and leaves [EnvMap::pdf] as it is.
    pub fn with_intensity(mut self, intensity: f32) -> Result<Self> {
        let finite = f64::from(self.peak) * f64::from(intensity) <= f64::from(f32::MAX);
        if !(intensity.is_finite() && intensity >= 0.0 && finite) {
            return Err(invalid(format!("intensity {intensity}")));
        }
        self.intensity = f64::from(intensity);
        Ok(self)
    }

    /// Radiance seen along `dir`, from the four nearest texels. It wraps around in azimuth
    /// and stops at the top and bottom rows. `dir` need not be a unit vector. A zero or
    /// non-finite `dir` sees nothing.
    pub fn sample(&self, dir: Vec3) -> Vec3 {
        let Some((column, row)) = self.map_position(dir) else {
            return Vec3::ZERO;
        };
        let (x, y) = (column - 0.5, row - 0.5);
        let (left, top) = (x.floor(), y.floor());
        let (tx, ty) = (x - left, y - top);
        let x0 = (left as i64).rem_euclid(self.width as i64) as usize;
        let x1 = (x0 + 1) % self.width;
        let clamp_row = |row: f64| (row.max(0.0) as usize).min(self.height - 1);
        let (y0, y1) = (clamp_row(top), clamp_row(top + 1.0));
        let texel = |x: usize, y: usize| self.texels[y * self.width + x];
        let corners = [texel(x0, y0), texel(x1, y0), texel(x0, y1), texel(x1, y1)];
        let channel = |c: usize| {
            let [a, b, d, e] = corners.map(|corner| f64::from(corner[c]));
            let upper = a + (b - a) * tx;
            let lower = d + (e - d) * tx;
            ((upper + (lower - upper) * ty) * self.intensity) as f32
        };
        Vec3::new(channel(0), channel(1), channel(2))
    }

    /// A direction drawn from the light of the map, as `(dir, radiance, pdf)`. `u` picks
    /// the azimuth and `v` the elevation, both uniform in `[0, 1)`. A map with light reads
    /// them in steps of 2^-24. Values outside are moved to the nearest end, and NaN counts
    /// as 0. `dir` is a unit vector, `radiance`
    /// is [EnvMap::sample] of it and `pdf` is [EnvMap::pdf] of it, per steradian.
    pub fn sample_direction(&self, u: f32, v: f32) -> (Vec3, Vec3, f32) {
        // Up to the largest f32 below 1. The first branch also takes NaN and -0.
        let unit = |x: f32| {
            if x > 0.0 {
                f64::from(x.min(1.0 - f32::EPSILON / 2.0))
            } else {
                0.0
            }
        };
        let (u, v) = (unit(u), unit(v));
        let (cos_polar, azimuth) = if self.total() > 0 {
            let number = |x: f64| (x * f64::from(NUMBERS)) as u32;
            let (row, row_place) = invert(&self.marginal, number(v));
            let cumulative = &self.conditional[row * self.width..(row + 1) * self.width];
            let (column, column_place) = invert(cumulative, number(u));
            let inside = |place: f64, cells: f64| {
                let edge = EDGE_ANGLE * cells;
                place.max(edge).min(1.0 - edge)
            };
            let down = inside(row_place, self.height as f64 / PI);
            let along = inside(column_place, self.width as f64 / TAU);
            let (top, bottom) = (self.row_cos[row], self.row_cos[row + 1]);
            let map_azimuth = ((column as f64 + along) / self.width as f64 - 0.5) * TAU;
            (top - (top - bottom) * down, map_azimuth)
        } else {
            (1.0 - 2.0 * v, (u - 0.5) * TAU)
        };
        let sin_polar = ((1.0 - cos_polar) * (1.0 + cos_polar)).max(0.0).sqrt();
        let (sin, cos) = sin_cos_turn(wrap_angle(azimuth + self.yaw));
        let dir = Vec3::new(
            (sin_polar * sin) as f32,
            cos_polar as f32,
            (-sin_polar * cos) as f32,
        );
        (dir, self.sample(dir), self.pdf(dir))
    }

    /// Probability density per steradian with which [EnvMap::sample_direction] picks
    /// `dir`. It is 0 for a zero or non-finite `dir`.
    pub fn pdf(&self, dir: Vec3) -> f32 {
        let Some((column, row)) = self.map_position(dir) else {
            return 0.0;
        };
        if self.total() == 0 {
            return (0.25 / PI) as f32;
        }
        let column = column as usize % self.width;
        let row = (row as usize).min(self.height - 1);
        let cumulative = &self.conditional[row * self.width..(row + 1) * self.width];
        let share = |sums: &[u32], index| f64::from(step(sums, index)) / f64::from(NUMBERS);
        // A row without light holds no numbers, and neither do its columns.
        (share(&self.marginal, row) * share(cumulative, column) / self.row_omega[row]) as f32
    }

    /// Irradiance from the luminance of the map on a surface with this normal, without
    /// shadows. It comes from spherical harmonics up to band 2, so it is smooth, and small
    /// bright lights such as a sun are only approximate. It has no color, which keeps a
    /// Clay shader neutral. A zero or non-finite `normal` receives nothing.
    pub fn luminance_irradiance(&self, normal: Vec3) -> f32 {
        if !normal.is_finite() || normal == Vec3::ZERO {
            return 0.0;
        }
        let [x, y, z] = normal.to_array().map(f64::from);
        let length = (x * x + y * y + z * z).sqrt();
        let (x, y, z) = (x / length, y / length, z / length);
        let (sin, cos) = sin_cos_turn(self.yaw);
        let basis = harmonics(x * cos + z * sin, y, z * cos - x * sin);
        // The cosine lobe in the same harmonics.
        let lobe = [PI, 2.0 * PI / 3.0, PI / 4.0];
        let mut sum = 0.0;
        for (i, (coefficient, value)) in self.harmonics.iter().zip(basis).enumerate() {
            let band = match i {
                0 => 0,
                1..=3 => 1,
                _ => 2,
            };
            sum += lobe[band] * coefficient * value;
        }
        // π times a radiance near the end of f32 does not fit in f32.
        (sum.max(0.0) * self.intensity).min(f64::from(f32::MAX)) as f32
    }

    /// [NUMBERS], or 0 for a map without any light.
    fn total(&self) -> u32 {
        self.marginal[self.height - 1]
    }

    /// Where `dir` meets the map, in texels from its left and top edges.
    fn map_position(&self, dir: Vec3) -> Option<(f64, f64)> {
        if !dir.is_finite() || dir == Vec3::ZERO {
            return None;
        }
        let [x, y, z] = dir.to_array().map(f64::from);
        let polar = atan2((x * x + z * z).sqrt(), y);
        let turns = (atan2(x, -z) - self.yaw) / TAU + 0.5;
        let turns = turns - turns.floor();
        Some((turns * self.width as f64, polar / PI * self.height as f64))
    }

    /// The sampling tables of texels that are already checked.
    fn build(width: usize, height: usize, texels: Vec<Vec3>) -> Result<Self> {
        let mut row_cos = filled(height + 1, 0.0)?;
        for (edge, cos) in row_cos.iter_mut().enumerate() {
            let angle = PI * edge as f64 / height as f64;
            // The series behind sin_cos ends at 2.
            *cos = if angle <= FRAC_PI_2 {
                sin_cos(angle).1
            } else {
                -sin_cos(PI - angle).1
            };
        }
        let column_width = TAU / width as f64;
        let half_row = sin_cos(FRAC_PI_2 / height as f64).0;
        let mut row_omega = filled(height, 0.0)?;
        let mut row_center = filled(height, (0.0, 0.0))?;
        for row in 0..height {
            let angle = PI * (row as f64 + 0.5) / height as f64;
            let (sin, cos) = if angle <= FRAC_PI_2 {
                sin_cos(angle)
            } else {
                let (sin, cos) = sin_cos(PI - angle);
                (sin, -cos)
            };
            // The difference of the cosines at the edges, without its cancellation.
            row_omega[row] = column_width * 2.0 * sin * half_row;
            row_center[row] = (sin, cos);
        }
        let mut column_center = filled(width, (0.0, 0.0))?;
        for (column, center) in column_center.iter_mut().enumerate() {
            let azimuth = ((column as f64 + 0.5) / width as f64 - 0.5) * TAU;
            *center = sin_cos_turn(azimuth);
        }

        // [1, 6, 1] / 8 along a row, for the rows above, at and below.
        let blur_row = |row: usize, out: &mut [f64]| {
            let line = &texels[row * width..(row + 1) * width];
            for (column, value) in out.iter_mut().enumerate() {
                let left = luminance(line[(column + width - 1) % width]);
                let right = luminance(line[(column + 1) % width]);
                *value = (left + 6.0 * luminance(line[column]) + right) * 0.125;
            }
        };
        let mut above = filled(width, 0.0)?;
        let mut here = filled(width, 0.0)?;
        let mut below = filled(width, 0.0)?;
        blur_row(0, &mut above);
        blur_row(0, &mut here);

        let mut conditional = filled(texels.len(), 0)?;
        let mut weights = filled(width, 0.0)?;
        let mut row_weights = filled(height, 0.0)?;
        let mut coefficients = [0.0; 9];
        for row in 0..height {
            blur_row((row + 1).min(height - 1), &mut below);
            let (sin, cos) = row_center[row];
            for column in 0..width {
                let filtered = (above[column] + 6.0 * here[column] + below[column]) * 0.125;
                weights[column] = filtered;
                let (sin_azimuth, cos_azimuth) = column_center[column];
                let basis = harmonics(sin * sin_azimuth, cos, -sin * cos_azimuth);
                let weight = filtered * row_omega[row];
                for (coefficient, value) in coefficients.iter_mut().zip(basis) {
                    *coefficient += weight * value;
                }
            }
            let sums = &mut conditional[row * width..(row + 1) * width];
            row_weights[row] = accumulate(&weights, sums) * row_omega[row];
            std::mem::swap(&mut above, &mut here);
            std::mem::swap(&mut here, &mut below);
        }

        let mut marginal = filled(height, 0)?;
        accumulate(&row_weights, &mut marginal);

        let peak = texels
            .iter()
            .fold(0.0, |peak: f32, texel| peak.max(texel.max_element()));
        Ok(Self {
            width,
            height,
            texels,
            row_cos,
            row_omega,
            conditional,
            marginal,
            harmonics: coefficients,
            peak,
            yaw: 0.0,
            intensity: 1.0,
        })
    }
}

fn luminance(value: Vec3) -> f64 {
    LUMA[0] * f64::from(value.x) + LUMA[1] * f64::from(value.y) + LUMA[2] * f64::from(value.z)
}

/// The nine real spherical harmonics of bands 0 to 2 for a unit vector.
fn harmonics(x: f64, y: f64, z: f64) -> [f64; 9] {
    let flat = 0.5 * (1.0 / PI).sqrt();
    let linear = 0.5 * (3.0 / PI).sqrt();
    let product = 0.5 * (15.0 / PI).sqrt();
    let axial = 0.25 * (5.0 / PI).sqrt();
    let square = 0.25 * (15.0 / PI).sqrt();
    [
        flat,
        linear * x,
        linear * y,
        linear * z,
        product * x * y,
        product * y * z,
        axial * (3.0 * z * z - 1.0),
        product * x * z,
        square * (x * x - y * y),
    ]
}

/// Shares [NUMBERS] among the entries by weight, writes their running count to `sums` and
/// returns the sum of the weights. An entry with a weight above zero gets at least one
/// number, so a dim entry cannot vanish beside a bright one. Without any such entry all
/// counts are 0. There are fewer weights than [NUMBERS], none below zero.
fn accumulate(weights: &[f64], sums: &mut [u32]) -> f64 {
    let total = weights.iter().fold(0.0, |sum, &w| sum + w);
    let lit = weights.iter().filter(|&&w| w > 0.0).count() as u32;
    let (mut along, mut ones) = (0.0, 0);
    for (&weight, sum) in weights.iter().zip(sums) {
        along += weight;
        ones += u32::from(weight > 0.0);
        // `along` ends at `total` bit for bit, so the last count is exactly NUMBERS.
        *sum = if total > 0.0 {
            ones + (along / total * f64::from(NUMBERS - lit)).round() as u32
        } else {
            0
        };
    }
    total
}

/// The count of the entry at `index` of a running count.
fn step(cumulative: &[u32], index: usize) -> u32 {
    let before = if index == 0 { 0 } else { cumulative[index - 1] };
    cumulative[index] - before
}

/// The entry of a running count that holds `number`, and where the middle of that number
/// lies in the entry, from 0 to 1. `number` must be below the last count. Entries without
/// numbers are never picked.
fn invert(cumulative: &[u32], number: u32) -> (usize, f64) {
    let index = cumulative.partition_point(|&sum| sum <= number);
    let held = step(cumulative, index);
    let before = cumulative[index] - held;
    (index, (f64::from(number - before) + 0.5) / f64::from(held))
}

/// `angle` moved by whole turns into `[-π, π)`.
fn wrap_angle(angle: f64) -> f64 {
    let angle = angle.rem_euclid(TAU);
    if angle >= PI {
        angle - TAU
    } else {
        angle
    }
}

/// Sine and cosine of an angle within a few turns of 0.
fn sin_cos_turn(angle: f64) -> (f64, f64) {
    let quarters = (angle / FRAC_PI_2).round();
    let (sin, cos) = sin_cos(angle - quarters * FRAC_PI_2);
    match (quarters as i64).rem_euclid(4) {
        0 => (sin, cos),
        1 => (cos, -sin),
        2 => (-sin, -cos),
        _ => (-cos, sin),
    }
}

/// The angle of the point `(x, y)`, from -π to π. `f64::atan2` calls the C math library.
fn atan2(y: f64, x: f64) -> f64 {
    let (ax, ay) = (x.abs(), y.abs());
    if ax == 0.0 && ay == 0.0 {
        return 0.0;
    }
    let steep = ay > ax;
    let mut t = if steep { ax / ay } else { ay / ax };
    // Halve the angle twice. Then it is at most π/16 and the series converges fast.
    for _ in 0..2 {
        t /= 1.0 + (1.0 + t * t).sqrt();
    }
    let square = t * t;
    let mut series = 0.0;
    for k in (0..12).rev() {
        series = 1.0 / f64::from(2 * k + 1) - square * series;
    }
    let mut angle = 4.0 * t * series;
    if steep {
        angle = FRAC_PI_2 - angle;
    }
    if x < 0.0 {
        angle = PI - angle;
    }
    angle.copysign(y)
}

fn reserve<T>(buffer: &mut Vec<T>, len: usize) -> Result<()> {
    buffer
        .try_reserve_exact(len)
        .map_err(|_| EnvMapError::TooLarge(format!("no memory for {len} more entries")))
}

fn filled<T: Clone>(len: usize, value: T) -> Result<Vec<T>> {
    let mut buffer = Vec::new();
    reserve(&mut buffer, len)?;
    buffer.resize(len, value);
    Ok(buffer)
}

/// The number of texels, if a map of this size is allowed.
fn check_size(width: u32, height: u32) -> Result<usize> {
    if width == 0 || height == 0 {
        return Err(invalid(format!("{width} x {height} texels")));
    }
    let count = u64::from(width).checked_mul(u64::from(height));
    match count {
        Some(count) if width <= MAX_WIDTH && height <= MAX_HEIGHT && count <= MAX_PIXELS => {
            usize::try_from(count).map_err(|_| EnvMapError::TooLarge(format!("{count} texels")))
        }
        _ => Err(EnvMapError::TooLarge(format!("{width} x {height} texels"))),
    }
}

/// Radiance must be finite and not negative. -0 becomes 0.
fn check_values(values: [f32; 3], texel: usize) -> Result<[f32; 3]> {
    if values.iter().all(|v| v.is_finite() && *v >= 0.0) {
        Ok(values.map(|v| if v == 0.0 { 0.0 } else { v }))
    } else {
        Err(invalid(format!("radiance {values:?} at texel {texel}")))
    }
}

/// Reads a file from front to back and never past its end.
struct Cursor<'a> {
    bytes: &'a [u8],
    at: usize,
}

impl<'a> Cursor<'a> {
    fn remaining(&self) -> usize {
        self.bytes.len() - self.at
    }

    fn take(&mut self, len: usize) -> Result<&'a [u8]> {
        if len > self.remaining() {
            return Err(invalid("the file ends too early"));
        }
        let taken = &self.bytes[self.at..self.at + len];
        self.at += len;
        Ok(taken)
    }

    fn array<const N: usize>(&mut self) -> Result<[u8; N]> {
        let mut array = [0; N];
        array.copy_from_slice(self.take(N)?);
        Ok(array)
    }

    fn byte(&mut self) -> Result<u8> {
        Ok(self.array::<1>()?[0])
    }

    fn int(&mut self) -> Result<i32> {
        Ok(i32::from_le_bytes(self.array()?))
    }

    /// The bytes before the next `end`, which is skipped, within `limit` bytes.
    fn until(&mut self, end: u8, limit: usize) -> Result<&'a [u8]> {
        let rest = &self.bytes[self.at..];
        let window = &rest[..rest.len().min(limit)];
        let len = window
            .iter()
            .position(|&b| b == end)
            .ok_or_else(|| invalid("a header line or name has no end"))?;
        self.at += len + 1;
        Ok(&rest[..len])
    }
}

type Picture = (usize, usize, Vec<Vec3>);

fn read_hdr(bytes: &[u8]) -> Result<Picture> {
    let mut file = Cursor { bytes, at: 0 };
    let mut format = false;
    let mut first = true;
    loop {
        let line = file.until(b'\n', MAX_HEADER_BYTES.saturating_sub(file.at))?;
        if first {
            first = false;
        } else if line.is_empty() {
            break;
        } else if let Some(value) = line.strip_prefix(b"FORMAT=") {
            if value != b"32-bit_rle_rgbe" {
                return Err(unsupported("a FORMAT other than 32-bit_rle_rgbe"));
            }
            if format {
                return Err(invalid("two FORMAT lines"));
            }
            format = true;
        }
    }
    if !format {
        return Err(invalid("no FORMAT line"));
    }
    let (width, height) = resolution(file.until(b'\n', 64)?)?;
    let count = check_size(width, height)?;
    let (width, height) = (width as usize, height as usize);

    // Refuse a short file before the memory for its picture is taken. A run covers at
    // most 127 values of one of the four components.
    let encoded = (8..=0x7fff).contains(&width);
    let shortest = if encoded {
        4 + 4 * 2 * width.div_ceil(127)
    } else {
        4 * width
    };
    if height
        .checked_mul(shortest)
        .is_none_or(|len| len > file.remaining())
    {
        return Err(invalid("the file ends too early"));
    }

    let mut texels = Vec::new();
    reserve(&mut texels, count)?;
    let mut line = filled(width, [0u8; 4])?;
    for _ in 0..height {
        let head: [u8; 4] = file.array()?;
        if encoded && head[0] == 2 && head[1] == 2 && head[2] < 128 {
            if usize::from(u16::from_be_bytes([head[2], head[3]])) != width {
                return Err(invalid("a scanline of another width"));
            }
            for component in 0..4 {
                let mut x = 0;
                while x < width {
                    let code = file.byte()?;
                    let run = code > 128;
                    let len = usize::from(if run { code - 128 } else { code });
                    if len == 0 || len > width - x {
                        return Err(invalid("a run that is empty or too long"));
                    }
                    let pixels = &mut line[x..x + len];
                    if run {
                        let value = file.byte()?;
                        pixels.iter_mut().for_each(|p| p[component] = value);
                    } else {
                        for (pixel, &value) in pixels.iter_mut().zip(file.take(len)?) {
                            pixel[component] = value;
                        }
                    }
                    x += len;
                }
            }
        } else {
            line[0] = head;
            for pixel in line.iter_mut().skip(1) {
                *pixel = file.array()?;
            }
            // A normalized value never has this mantissa.
            if line.iter().any(|p| p[..3] == [1, 1, 1]) {
                return Err(unsupported("run length encoding from before 1991"));
            }
        }
        texels.extend(line.iter().map(|&rgbe| from_rgbe(rgbe)));
    }
    if file.remaining() != 0 {
        return Err(invalid("data after the last scanline"));
    }
    Ok((width, height, texels))
}

/// `(width, height)` from a line such as `-Y 512 +X 1024`.
fn resolution(line: &[u8]) -> Result<(u32, u32)> {
    let words: Vec<&[u8]> = line.split(|&b| b == b' ').collect();
    let [first, height, second, width] = words[..] else {
        return Err(invalid("the resolution line"));
    };
    if first != b"-Y" || second != b"+X" {
        let axis = |word: &[u8]| matches!(word, b"-Y" | b"+Y" | b"-X" | b"+X");
        return Err(if axis(first) && axis(second) {
            unsupported("a scanline order other than -Y +X")
        } else {
            invalid("the resolution line")
        });
    }
    let number = |word: &[u8]| {
        let digits = !word.is_empty() && word.iter().all(u8::is_ascii_digit);
        std::str::from_utf8(word)
            .ok()
            .filter(|_| digits)
            .and_then(|text| text.parse::<u32>().ok())
            .ok_or_else(|| invalid("a size in the resolution line"))
    };
    Ok((number(width)?, number(height)?))
}

fn from_rgbe([r, g, b, e]: [u8; 4]) -> Vec3 {
    if e == 0 {
        return Vec3::ZERO;
    }
    // 2^(e - 136), which is exact.
    let scale = f64::from_bits((u64::from(e) + 1023 - 136) << 52);
    let value = |mantissa: u8| (f64::from(mantissa) * scale) as f32;
    Vec3::new(value(r), value(g), value(b))
}

#[derive(Clone, Copy)]
struct Channel {
    /// 0, 1 or 2 for R, G or B.
    color: Option<usize>,
    /// 0 for unsigned integers, 1 for half and 2 for float.
    kind: i32,
}

impl Channel {
    fn bytes(self) -> usize {
        if self.kind == 1 {
            2
        } else {
            4
        }
    }
}

fn read_channels(value: &[u8]) -> Result<Vec<Channel>> {
    let mut list = Cursor {
        bytes: value,
        at: 0,
    };
    let mut channels = Vec::new();
    let mut previous: &[u8] = b"";
    loop {
        let name = list.until(0, 256)?;
        if name.is_empty() {
            break;
        }
        // Pixel data is in the order of the names, so a list out of order is ambiguous.
        if name <= previous {
            return Err(invalid("channels out of order or repeated"));
        }
        previous = name;
        if channels.len() == MAX_EXR_CHANNELS {
            return Err(EnvMapError::TooLarge("more than 32 channels".into()));
        }
        let kind = list.int()?;
        list.take(4)?;
        let sampling = (list.int()?, list.int()?);
        let color = [b"R", b"G", b"B"].iter().position(|&c| name == c);
        if !(0..=2).contains(&kind) {
            return Err(invalid("a channel of an unknown type"));
        }
        if color.is_some() && kind == 0 {
            return Err(unsupported("color as unsigned integers"));
        }
        if sampling != (1, 1) {
            return Err(unsupported("a subsampled channel"));
        }
        channels.push(Channel { color, kind });
    }
    if list.remaining() != 0 {
        return Err(invalid("data after the channel list"));
    }
    if channels.iter().filter(|c| c.color.is_some()).count() != 3 {
        return Err(unsupported("a picture without R, G and B channels"));
    }
    Ok(channels)
}

struct ExrHeader {
    channels: Vec<Channel>,
    compressed: bool,
    width: u32,
    height: u32,
    /// The y coordinate of the top row.
    top: i32,
}

fn read_exr_header(file: &mut Cursor) -> Result<ExrHeader> {
    file.take(EXR_MAGIC.len())?;
    let version = u32::from_le_bytes(file.array()?);
    if version & 0xff != 2 {
        return Err(unsupported("an OpenEXR version other than 2"));
    }
    // Only long names may be flagged. Other bits mark tiles, deep data and several parts.
    if version & !0x4ff != 0 {
        return Err(unsupported("tiles, deep data or several parts"));
    }

    const NAMES: [(&str, &str); 5] = [
        ("channels", "chlist"),
        ("compression", "compression"),
        ("dataWindow", "box2i"),
        ("displayWindow", "box2i"),
        ("lineOrder", "lineOrder"),
    ];
    let mut values: [Option<&[u8]>; 5] = [None; 5];
    loop {
        let name = file.until(0, 256)?;
        if name.is_empty() {
            break;
        }
        let kind = file.until(0, 256)?;
        let len = usize::try_from(file.int()?).map_err(|_| invalid("a negative length"))?;
        let value = file.take(len)?;
        if file.at > MAX_HEADER_BYTES {
            return Err(EnvMapError::TooLarge("the header".into()));
        }
        let known = NAMES.iter().position(|(n, _)| n.as_bytes() == name);
        if let Some(index) = known {
            if kind != NAMES[index].1.as_bytes() || values[index].is_some() {
                return Err(invalid(format!("the attribute {}", NAMES[index].0)));
            }
            values[index] = Some(value);
        }
    }
    let [Some(channels), Some(compression), Some(data), Some(display), Some(order)] = values else {
        return Err(invalid("a required attribute is missing"));
    };

    let channels = read_channels(channels)?;
    let compressed = match compression {
        [0] => false,
        [1] => true,
        [2..=9] => return Err(unsupported("compression other than none and RLE")),
        _ => return Err(invalid("the compression")),
    };
    if !matches!(order, [0 | 1]) {
        return Err(unsupported("scanlines in random order"));
    }
    if data != display {
        return Err(unsupported("a data window that is not the display window"));
    }
    let mut window = Cursor { bytes: data, at: 0 };
    let [left, top, right, bottom] = [window.int()?, window.int()?, window.int()?, window.int()?];
    if window.remaining() != 0 {
        return Err(invalid("the data window"));
    }
    let side = |from: i32, to: i32| {
        let len = i64::from(to) - i64::from(from) + 1;
        u32::try_from(len).map_err(|_| invalid("the data window"))
    };
    Ok(ExrHeader {
        channels,
        compressed,
        width: side(left, right)?,
        height: side(top, bottom)?,
        top,
    })
}

fn read_exr(bytes: &[u8]) -> Result<Picture> {
    let mut file = Cursor { bytes, at: 0 };
    let header = read_exr_header(&mut file)?;
    let count = check_size(header.width, header.height)?;
    let (width, height) = (header.width as usize, header.height as usize);
    // At most 16,384 texels of 32 channels of 4 bytes.
    let pixel_bytes: usize = header.channels.iter().map(|c| c.bytes()).sum();
    let line_bytes = width * pixel_bytes;

    // Refuse a short file before the memory for its picture is taken. Each scanline has an
    // offset and a chunk, and a run covers at most 128 bytes.
    let shortest = if header.compressed {
        2 * line_bytes.div_ceil(128)
    } else {
        line_bytes
    };
    if height
        .checked_mul(8 + 8 + shortest)
        .is_none_or(|len| len > file.remaining())
    {
        return Err(invalid("the file ends too early"));
    }

    let offsets = file.take(8 * height)?;
    let chunks_start = file.at;
    let mut texels = Vec::new();
    reserve(&mut texels, count)?;
    let mut packed = filled(line_bytes, 0u8)?;
    let mut line = filled(line_bytes, 0u8)?;
    let mut colors = filled(width, [0.0f32; 3])?;
    for row in 0..height {
        let mut offset = [0; 8];
        offset.copy_from_slice(&offsets[8 * row..8 * row + 8]);
        let at = usize::try_from(u64::from_le_bytes(offset))
            .ok()
            .filter(|at| (chunks_start..bytes.len()).contains(at))
            .ok_or_else(|| invalid("a scanline offset"))?;
        let mut chunk = Cursor { bytes, at };
        if i64::from(chunk.int()?) != i64::from(header.top) + row as i64 {
            return Err(invalid("a scanline out of place"));
        }
        let len = usize::try_from(chunk.int()?).map_err(|_| invalid("a negative length"))?;
        let data = chunk.take(len)?;
        let data = if len == line_bytes {
            // Also how RLE files store a line that would not shrink.
            data
        } else if header.compressed && len < line_bytes {
            unpack_runs(data, &mut packed)?;
            undo_predictor(&mut packed, &mut line);
            &line[..]
        } else {
            return Err(invalid("a scanline of the wrong length"));
        };

        let mut values = Cursor { bytes: data, at: 0 };
        for channel in &header.channels {
            let samples = values.take(width * channel.bytes())?;
            let Some(color) = channel.color else {
                continue;
            };
            for (pixel, sample) in colors.iter_mut().zip(samples.chunks_exact(channel.bytes())) {
                pixel[color] = match *sample {
                    [a, b] => from_half(u16::from_le_bytes([a, b])),
                    [a, b, c, d] => f32::from_le_bytes([a, b, c, d]),
                    _ => return Err(invalid("a sample")),
                };
            }
        }
        for &color in &colors {
            let color = check_values(color, texels.len())?;
            texels.push(Vec3::from_array(color));
        }
    }
    Ok((width, height, texels))
}

/// OpenEXR run length encoding. A count of `n >= 0` repeats the next byte `n + 1` times,
/// and `n < 0` copies `-n` bytes. It must fill `out` exactly.
fn unpack_runs(data: &[u8], out: &mut [u8]) -> Result<()> {
    let mut input = Cursor { bytes: data, at: 0 };
    let mut at = 0;
    while input.remaining() != 0 {
        let count = input.byte()? as i8;
        let len = if count < 0 {
            usize::from(count.unsigned_abs())
        } else {
            count as usize + 1
        };
        if len > out.len() - at {
            return Err(invalid("a run past the end of its scanline"));
        }
        if count < 0 {
            out[at..at + len].copy_from_slice(input.take(len)?);
        } else {
            out[at..at + len].fill(input.byte()?);
        }
        at += len;
    }
    if at != out.len() {
        return Err(invalid("a scanline with too few values"));
    }
    Ok(())
}

/// Undoes the two steps that OpenEXR applies before run length encoding: the difference
/// from the byte before, and even bytes before odd ones.
fn undo_predictor(packed: &mut [u8], out: &mut [u8]) {
    for i in 1..packed.len() {
        packed[i] = packed[i - 1].wrapping_add(packed[i]).wrapping_sub(128);
    }
    let half = packed.len().div_ceil(2);
    for (i, byte) in out.iter_mut().enumerate() {
        *byte = packed[i / 2 + (i % 2) * half];
    }
}

fn from_half(bits: u16) -> f32 {
    let sign = u32::from(bits >> 15) << 31;
    let exponent = u32::from((bits >> 10) & 0x1f);
    let mantissa = u32::from(bits & 0x3ff);
    match exponent {
        // Zero and subnormals are multiples of 2^-24.
        0 => f32::from_bits(sign | (mantissa as f32 * f32::from_bits(0x3380_0000)).to_bits()),
        31 => f32::from_bits(sign | 0x7f80_0000 | (mantissa << 13)),
        _ => f32::from_bits(sign | ((exponent + 112) << 23) | (mantissa << 13)),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn atan2_matches_the_standard_library() {
        let mut worst: f64 = 0.0;
        for i in 0..200_000 {
            let angle = (f64::from(i) / 200_000.0 - 0.5) * TAU;
            let radius = 10f64.powi(i % 41 - 20);
            let (y, x) = (radius * angle.sin(), radius * angle.cos());
            worst = worst.max((atan2(y, x) - y.atan2(x)).abs());
        }
        assert!(worst < 2e-15, "{worst}");
        for (y, x) in [(0.0, 1.0), (0.0, -1.0), (1.0, 0.0), (-1.0, 0.0), (1.0, 1.0)] {
            assert!((atan2(y, x) - f64::atan2(y, x)).abs() < 1e-15, "{y} {x}");
        }
    }

    #[test]
    fn sin_cos_turn_matches_the_standard_library() {
        for i in -100_000..=100_000 {
            let angle = f64::from(i) / 100_000.0 * TAU;
            let (sin, cos) = sin_cos_turn(angle);
            assert!((sin - angle.sin()).abs() < 1e-15, "{angle}");
            assert!((cos - angle.cos()).abs() < 1e-15, "{angle}");
        }
    }

    #[test]
    fn every_half_keeps_its_value() {
        for bits in 0..=u16::MAX {
            let value = from_half(bits);
            let (exponent, mantissa) = (i32::from((bits >> 10) & 0x1f), f64::from(bits & 0x3ff));
            let magnitude = match exponent {
                0 => mantissa * 2f64.powi(-24),
                31 if mantissa == 0.0 => f64::INFINITY,
                31 => {
                    assert!(value.is_nan());
                    continue;
                }
                _ => (1024.0 + mantissa) * 2f64.powi(exponent - 25),
            };
            let expected = if bits >> 15 == 1 {
                -magnitude
            } else {
                magnitude
            };
            assert_eq!(value.to_bits(), (expected as f32).to_bits(), "{bits:#x}");
        }
    }
}
