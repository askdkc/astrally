//! Well spread numbers for the samples of a pixel, when to stop sampling it, and the size of
//! a pixel on a surface.

use std::io::{self, ErrorKind};

use glam::{Vec2, Vec3};

use crate::math::{hash_u32, smoothstep, value_noise2, value_noise3};
use crate::render::SampleId;

/// How the samples of a pixel spread over the pixel and over the lens.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
#[non_exhaustive]
pub enum SamplePattern {
    /// The same points in every pixel, see [sample_offset](crate::render::sample_offset), and
    /// an R2 sequence on the lens.
    #[default]
    Halton,
    /// The points of [Sampler], which differ from pixel to pixel and from frame to frame. What
    /// is left of the error looks like fine grain. Sample 0 stays where it is with
    /// [Self::Halton], so the geometry and its hash are the same.
    Sobol,
}

/// Numbers from 0 to 1 for the random choices of a sample. They depend only on the arguments,
/// so neither threads nor regions change them.
///
/// One Sobol sequence with Owen scrambling runs through all pixels in Morton order, as in the
/// sampler of Ahmed and Wonka ("Screen-space blue-noise diffusion of Monte Carlo sampling
/// error via hierarchical ordering of pixels", 2020). Let the samples per pixel be a power of
/// two. The numbers of each pair of dimensions, (0, 1), (2, 3) and so on, are then spread
/// evenly in three ways. Any block of `2^k` numbers below has one in each of the `2^k` equal
/// parts of the unit square, however the square is divided into halves along both sides.
///
/// - The first `2^k` samples of a pixel are such a block, so sampling can stop early.
/// - All samples of a square of `2^j` by `2^j` pixels are one, if its corner is a multiple of
///   `2^j`. Neighbors thus make opposite errors, which average out in the eye.
/// - One sample of a pixel in `2^k` frames is one, if the first frame is a multiple of `2^k`.
///
/// Different pairs are independent of each other.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Sampler {
    /// Binary digits of a sample number.
    digits: u32,
}

impl Sampler {
    /// First of the two dimensions of the place inside the pixel, which
    /// [SamplePattern::Sobol] uses.
    pub const PIXEL: u32 = 0;
    /// First of the two dimensions of the place on the lens, which [SamplePattern::Sobol]
    /// uses.
    pub const LENS: u32 = 2;
    /// Free for the moment of a sample in a scene that moves by itself. The shutter of the
    /// renderer has one moment per sample number instead.
    pub const TIME: u32 = 4;
    /// Free for the first step into a cloud.
    pub const VOLUME: u32 = 5;
    /// Free for the place on a lamp or on the disk of the sun, two dimensions.
    pub const LIGHT: u32 = 6;
    /// Free for all further choices. Take two dimensions for each reflection.
    pub const BOUNCE: u32 = 8;

    /// For renders with this many samples per pixel, the most in case of adaptive sampling.
    pub fn new(samples: u32) -> Self {
        let digits = u32::BITS - samples.saturating_sub(1).leading_zeros();
        Self {
            digits: digits.min(24),
        }
    }

    /// The number of a sample in dimension `dim`, at least 0 and below 1. `id.sample` must be
    /// below the samples given to [Self::new].
    #[inline]
    pub fn sample_nd(&self, id: SampleId, frame: u32, dim: u32) -> f32 {
        unit(self.number(id, frame, dim))
    }

    /// The numbers in the dimensions `dim` and `dim + 1`. An even `dim` spreads both together.
    #[inline]
    pub fn sample_2d(&self, id: SampleId, frame: u32, dim: u32) -> (f32, f32) {
        (
            self.sample_nd(id, frame, dim),
            self.sample_nd(id, frame, dim + 1),
        )
    }

    /// [Self::sample_2d] with sample 0 moved to `first` and the other samples of the pixel
    /// moved along, so that each pixel stays evenly covered. Every frame has other points for
    /// these. Neighbors and other frames no longer complement the pixel exactly.
    #[inline]
    pub(crate) fn sample_from(
        &self,
        id: SampleId,
        frame: u32,
        dim: u32,
        first: (f32, f32),
    ) -> (f32, f32) {
        if id.sample == 0 {
            return first;
        }
        let part = |dim: u32, first: f32| {
            // The flips below cancel all that the samples of a pixel share, such as the term
            // for the frame in Self::number. So the frame has to choose the points themselves.
            let seed = hash_u32(self.place(id, dim).1 ^ hash_u32(frame));
            let at = |sample| sobol(self.place(SampleId { sample, ..id }, dim).0, dim, seed);
            // Flipping the same binary digits everywhere swaps equal parts of the interval.
            let flips = at(0) ^ (first * 4_294_967_296.0) as u32;
            unit(at(id.sample) ^ flips)
        };
        (part(dim, first.0), part(dim + 1, first.1))
    }

    /// The index of a sample in the Sobol sequence and the seed of its scrambling.
    #[inline]
    fn place(&self, id: SampleId, dim: u32) -> (u32, u32) {
        let place = (morton(id.x, id.y) << self.digits).wrapping_add(u64::from(id.sample));
        // The sequence has 2^32 points. Pixels beyond them get a scrambling of their own.
        let (index, tile) = (place as u32, (place >> 32) as u32);
        (index, hash_u32(hash_u32(dim / 2).wrapping_add(tile)))
    }

    #[inline]
    fn number(&self, id: SampleId, frame: u32, dim: u32) -> u32 {
        let (index, seed) = self.place(id, dim);
        let moment = hash_u32(seed ^ 0x5851_F42D);
        sobol(index, dim, seed) ^ sobol(frame, dim, moment)
    }
}

/// The top bits of a fraction with 32 bits.
#[inline]
fn unit(bits: u32) -> f32 {
    (bits >> 8) as f32 / 16_777_216.0
}

/// The bits of `x` and `y` in turn, those of `x` first.
#[inline]
fn morton(x: u32, y: u32) -> u64 {
    let spread = |v: u32| {
        let mut v = u64::from(v);
        for (shift, mask) in [
            (16, 0x0000_FFFF_0000_FFFF),
            (8, 0x00FF_00FF_00FF_00FF),
            (4, 0x0F0F_0F0F_0F0F_0F0F),
            (2, 0x3333_3333_3333_3333),
            (1, 0x5555_5555_5555_5555),
        ] {
            v = (v | (v << shift)) & mask;
        }
        v
    };
    spread(x) | (spread(y) << 1)
}

/// Point `index` of the first or, for an odd `dim`, second dimension of the Sobol sequence,
/// with the points in an order that depends on `seed` and with Owen scrambling, by Burley
/// ("Practical hash-based Owen scrambling", 2020).
#[inline]
fn sobol(index: u32, dim: u32, seed: u32) -> u32 {
    let index = scramble(index.reverse_bits(), seed).reverse_bits();
    // Digits of the number, the highest one in bit 0.
    let mut digits = index;
    if dim % 2 == 1 {
        // The second generator matrix is Pascal's triangle modulo 2: digit i is the sum of all
        // bits whose number contains the binary digits of i.
        for (shift, mask) in [
            (1, 0xAAAA_AAAA),
            (2, 0xCCCC_CCCC),
            (4, 0xF0F0_F0F0),
            (8, 0xFF00_FF00),
            (16, 0xFFFF_0000_u32),
        ] {
            digits ^= (digits & mask) >> shift;
        }
    }
    scramble(digits, hash_u32(seed.wrapping_add(dim % 2 + 1))).reverse_bits()
}

/// A permutation in which every bit depends only on itself and on lower ones: the hash of
/// Laine and Karras with the constants of Vegdahl.
#[inline]
fn scramble(mut x: u32, seed: u32) -> u32 {
    x ^= x.wrapping_mul(0x3d20_adea);
    x = x.wrapping_add(seed);
    x = x.wrapping_mul((seed >> 16) | 1);
    x ^= x.wrapping_mul(0x0552_6c56);
    x ^ x.wrapping_mul(0x53a2_2864)
}

/// When to stop sampling a pixel before [RenderConfig::samples](crate::render::RenderConfig).
///
/// A pixel gets `min_samples`, then `step` more at a time, until the samples agree. It then
/// has a relative standard error of its mean of at most `threshold`, in the RGB of Beauty and
/// in Clay, and all of its samples show the same surface. Only the samples of the pixel
/// decide, so neither threads nor regions change its value.
///
/// A pixel that gets all samples has the bits of the render without this option, apart from
/// [RenderOptions::shutter](crate::render::RenderOptions::shutter), which then takes its
/// moments in another order. Few samples can agree by chance: a thin wire or a small light
/// between them is missed, and edges of wires show steps with 2 samples. Raise `min_samples`
/// against that. 4 with [SamplePattern::Sobol] is a good start.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct AdaptiveSampling {
    /// At least 2 and at most the samples of the render. With [SamplePattern::Sobol], powers
    /// of two cover the pixel evenly.
    pub min_samples: u32,
    /// Such as 0.015. With 0, only pixels without any difference stop early. Pixels darker
    /// than 0.01 count as 0.01.
    pub threshold: f32,
    /// Samples between two checks, at least 1.
    pub step: u32,
}

impl AdaptiveSampling {
    /// Checks the ranges above for a render with `samples` per pixel.
    pub fn validate(&self, samples: u32) -> io::Result<()> {
        if !(2..=samples).contains(&self.min_samples) {
            return Err(invalid(
                "min_samples must be from 2 to the samples of the render",
            ));
        }
        if self.step == 0 {
            return Err(invalid("step must be positive"));
        }
        if !(self.threshold.is_finite() && self.threshold >= 0.0) {
            return Err(invalid("threshold must be finite and not negative"));
        }
        Ok(())
    }
}

fn invalid(msg: &'static str) -> io::Error {
    io::Error::new(ErrorKind::InvalidInput, msg)
}

/// Sums for the mean and the variance of the samples of a pixel. The samples count as their
/// distance from the first one, which keeps small variances of bright pixels exact.
#[derive(Debug, Clone, Copy, Default)]
pub(crate) struct Spread {
    first: f64,
    distance: f64,
    square: f64,
}

impl Spread {
    #[inline]
    pub(crate) fn add(&mut self, value: f64, sample: u32) {
        if sample == 0 {
            self.first = value;
        }
        let distance = value - self.first;
        self.distance += distance;
        self.square += distance * distance;
    }

    /// Sum of the squared distances from the mean of `n` samples. Rounding can push a sum of
    /// zero below it.
    #[inline]
    fn deviation(&self, n: f64) -> f64 {
        self.square - self.distance * self.distance / n
    }

    /// Between the samples, with one less of them in the denominator.
    pub(crate) fn variance(&self, samples: u32) -> f32 {
        let n = f64::from(samples);
        let sum = self.deviation(n);
        (sum.max(0.0) / (n - 1.0).max(1.0)).min(f64::from(f32::MAX)) as f32
    }
}

/// What [AdaptiveSampling] knows about a pixel.
#[derive(Debug, Clone, Copy, Default)]
pub(crate) struct Agreement {
    beauty: [Spread; 3],
    clay: Spread,
    /// Of the first sample, `None` for a miss.
    surface: Option<u16>,
    mixed: bool,
}

impl Agreement {
    pub(crate) fn add(&mut self, rgb: Vec3, clay: f32, surface: Option<u16>, sample: u32) {
        for (spread, value) in self.beauty.iter_mut().zip(rgb.to_array()) {
            spread.add(value.into(), sample);
        }
        self.clay.add(clay.into(), sample);
        if sample == 0 {
            self.surface = surface;
        }
        self.mixed |= surface != self.surface;
    }

    /// Whether `samples` samples are enough. Never for values that are not finite.
    pub(crate) fn reached(&self, threshold: f32, samples: u32) -> bool {
        /// Below this, the limit is about half a step of the 8-bit image.
        const DARK: f64 = 0.01;
        let n = f64::from(samples);
        let threshold = f64::from(threshold);
        let agree = |parts: &[Spread]| {
            let (mut error, mut light, mut dark) = (0.0, 0.0, 0.0);
            for part in parts {
                let mean = part.first + part.distance / n;
                error += part.deviation(n) / ((n - 1.0) * n);
                light += mean * mean;
                dark += DARK * DARK;
            }
            error <= threshold * threshold * light.max(dark)
        };
        !self.mixed && agree(&self.beauty) && agree(&[self.clay])
    }
}

/// The beam of a pixel along its ray, after Akenine-Möller et al. ("Texture level of detail
/// strategies for real-time ray tracing", 2019). [Camera::ray_cone](crate::camera::Camera::ray_cone)
/// gives the one of a primary ray.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct RayCone {
    /// Diameter of the beam at the origin of the ray in m.
    pub width: f32,
    /// Growth of the diameter per m of the ray, for small angles the opening angle in rad.
    /// Negative while the beam narrows, as behind a concave mirror.
    pub spread: f32,
}

impl RayCone {
    /// Diameter of the beam at the distance `t` along the ray.
    #[inline]
    pub fn width_at(&self, t: f32) -> f32 {
        (self.width + self.spread * t).abs()
    }

    /// The beam that goes on from a hit at the distance `t`, for a reflected or refracted ray.
    /// `turn` is added to [Self::spread]: 0 for a flat surface.
    #[inline]
    pub fn after(&self, t: f32, turn: f32) -> Self {
        Self {
            width: self.width + self.spread * t,
            spread: self.spread + turn,
        }
    }

    /// Length of the spot that the beam lights on a surface at the distance `t`, where
    /// `cos_theta` is the cosine between the ray and the normal, of either sign. The spot is
    /// longest along the slope, and this is that length. It ends at 1000 beams, for surfaces
    /// seen edge-on.
    #[inline]
    pub fn footprint(&self, t: f32, cos_theta: f32) -> f32 {
        self.width_at(t) / cos_theta.abs().max(1e-3)
    }
}

/// How much of an octave is left whose cells are `1 / frequency` wide, seen through a spot of
/// `width`: all of it up to a frequency of `0.5 / width`, nothing from twice that on.
#[inline]
fn octave_share(frequency: f32, width: f32) -> f32 {
    1.0 - smoothstep(0.5, 1.0, frequency * width)
}

/// The loop of fbm in `crate::math`, with its operations while an octave is whole.
#[inline]
fn fbm_filtered<P: Copy>(
    mut p: P,
    octaves: u32,
    width: f32,
    growth: f32,
    noise: impl Fn(P) -> f32,
    next: impl Fn(P) -> P,
) -> f32 {
    let (mut sum, mut amp, mut norm, mut frequency) = (0.0, 0.5, 0.0, 1.0);
    for _ in 0..octaves {
        if amp == 0.0 {
            break;
        }
        let share = octave_share(frequency, width);
        sum += amp
            * if share >= 1.0 {
                noise(p)
            } else if share > 0.0 {
                0.5 + share * (noise(p) - 0.5)
            } else {
                0.5
            };
        norm += amp;
        p = next(p);
        amp *= 0.5;
        frequency *= growth;
    }
    if norm > 0.0 {
        sum / norm
    } else {
        0.0
    }
}

/// [fbm2](crate::math::fbm2) without the octaves that are too fine for a spot of
/// `filter_width`, in the units of `p`. They fade into their mean of 0.5, so a surface keeps
/// its brightness and its fine grain no longer flickers in the distance. Multiply
/// [RayCone::footprint] by the scale of `p` for the width. 0 gives the bits of fbm2.
pub fn fbm2_filtered(p: Vec2, octaves: u32, filter_width: f32) -> f32 {
    // The rotation and the growth of an octave in fbm2: the length of (1.62, 1.21).
    let next = |p: Vec2| Vec2::new(p.x * 1.62 - p.y * 1.21, p.x * 1.21 + p.y * 1.62);
    fbm_filtered(p, octaves, filter_width, 2.022, value_noise2, next)
}

/// Like [fbm2_filtered], for [fbm3](crate::math::fbm3).
pub fn fbm3_filtered(p: Vec3, octaves: u32, filter_width: f32) -> f32 {
    let next = |p: Vec3| Vec3::new(p.x * 2.03 + 13.7, p.y * 2.03 + -7.3, p.z * 2.03 + 5.1);
    fbm_filtered(p, octaves, filter_width, 2.03, value_noise3, next)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::math::{fbm2, fbm3};

    /// Whether the points have one in each part of every division of the unit square into
    /// `points.len()` equal rectangles with sides that are powers of two.
    fn is_net(points: &[(f32, f32)]) -> bool {
        let n = points.len();
        assert!(n.is_power_of_two());
        (0..=n.trailing_zeros()).all(|k| {
            let (across, down) = (1 << k, n >> k);
            let mut seen = vec![false; n];
            points.iter().all(|&(x, y)| {
                assert!((0.0..1.0).contains(&x) && (0.0..1.0).contains(&y));
                let cell = (x * across as f32) as usize + (y * down as f32) as usize * across;
                !std::mem::replace(&mut seen[cell], true)
            })
        })
    }

    fn id(x: u32, y: u32, sample: u32) -> SampleId {
        SampleId { x, y, sample }
    }

    #[test]
    fn the_first_samples_of_a_pixel_cover_the_square_evenly() {
        for samples in [2, 16, 64, 1024, 1 << 24] {
            let sampler = Sampler::new(samples);
            for (x, y, frame) in [(0, 0, 0), (17, 5, 3), (1919, 1079, 240), (32767, 32767, 9)] {
                for dim in [0, 2, 4, 6, 40] {
                    for n in [1, 2, 4, 16, 64, 1024] {
                        let point = |s| sampler.sample_2d(id(x, y, s), frame, dim);
                        let points: Vec<_> = (0..samples.min(n)).map(point).collect();
                        assert!(is_net(&points), "{samples} spp, {x} {y} {frame} {dim} {n}");
                        let first = (0.5, 1.0 / 3.0);
                        let from = |s| sampler.sample_from(id(x, y, s), frame, dim, first);
                        let points: Vec<_> = (0..samples.min(n)).map(from).collect();
                        assert!(is_net(&points) && points[0] == first);
                    }
                }
            }
        }
    }

    #[test]
    fn neighbors_and_frames_complement_each_other() {
        for samples in [1, 4] {
            let sampler = Sampler::new(samples);
            for size in [2, 4, 8] {
                for corner in [(0, 0), (3 * size, 5 * size), (800, 1064)] {
                    let mut points = Vec::new();
                    for i in 0..size * size {
                        for s in 0..samples {
                            let at = id(corner.0 + i % size, corner.1 + i / size, s);
                            points.push(sampler.sample_2d(at, 7, Sampler::LENS));
                        }
                    }
                    assert!(is_net(&points), "{samples} spp, {size} at {corner:?}");
                }
            }
            for start in [0, 16, 240] {
                let at = |frame| sampler.sample_2d(id(33, 78, samples - 1), frame, 4);
                assert!(is_net(&(start..start + 16).map(at).collect::<Vec<_>>()));
            }
        }
    }

    #[test]
    fn samples_after_the_first_differ_from_frame_to_frame() {
        let sampler = Sampler::new(4);
        let first = (0.5, 1.0 / 3.0);
        for dim in [Sampler::PIXEL, Sampler::LENS] {
            for (x, y) in [(0, 0), (17, 5), (1919, 1079)] {
                let at = |frame, s| sampler.sample_from(id(x, y, s), frame, dim, first);
                for sample in 1..4 {
                    for frame in 0..4 {
                        assert_eq!(at(frame, 0), first);
                        assert_eq!(at(frame, sample), at(frame, sample));
                        for other in 0..frame {
                            assert_ne!(
                                at(frame, sample),
                                at(other, sample),
                                "frames {other} and {frame}, sample {sample} of {x} {y}, {dim}"
                            );
                        }
                    }
                }
            }
        }
    }

    #[test]
    fn pairs_of_dimensions_are_independent() {
        let sampler = Sampler::new(16);
        // The correlation of n independent pairs is about 1 / sqrt(n).
        let correlation = |pairs: &[(f32, f32)]| {
            let sum: f32 = pairs.iter().map(|(a, b)| (a - 0.5) * (b - 0.5)).sum();
            12.0 * sum / pairs.len() as f32
        };
        let ids = (0..4096).map(|i| id(i % 64 + 300, i / 64 + 200, i % 16));
        let pairs = |f: &dyn Fn(SampleId) -> (f32, f32)| ids.clone().map(f).collect::<Vec<_>>();
        for (a, b) in [(0, 2), (1, 3), (2, 4), (4, 5), (5, 6), (0, 9)] {
            let of = |id| (sampler.sample_nd(id, 0, a), sampler.sample_nd(id, 0, b));
            let c = correlation(&pairs(&of));
            assert!(c.abs() < 0.06, "dimensions {a} and {b}: {c}");
        }
    }

    #[test]
    fn numbers_never_change() {
        let sampler = Sampler::new(16);
        let of = |x, y, s, frame, dim| sampler.sample_nd(id(x, y, s), frame, dim);
        let got = [
            of(0, 0, 0, 0, 0),
            of(1, 0, 3, 0, 1),
            of(1919, 1079, 15, 240, 2),
            of(32767, 1, 7, u32::MAX, 9),
        ];
        let want = [0.10279548, 0.9458606, 0.44710392, 0.42400074];
        assert_eq!(got.map(f32::to_bits), want.map(f32::to_bits), "{got:?}");
    }

    #[test]
    fn the_second_dimension_is_the_sobol_sequence() {
        // Direction numbers of the polynomial x + 1.
        let slow = |mut index: u32| {
            let (mut out, mut direction) = (0, 1_u32 << 31);
            while index != 0 {
                if index & 1 == 1 {
                    out ^= direction;
                }
                direction ^= direction >> 1;
                index >>= 1;
            }
            out
        };
        // Seed 0 and the seed that the digits get. Undo both scramblings by comparing sets.
        for index in [0, 1, 2, 3, 77, 1 << 31, u32::MAX, 0x1234_5678] {
            let moved = scramble(u32::reverse_bits(index), 5).reverse_bits();
            let digits = slow(moved).reverse_bits();
            let want = scramble(digits, hash_u32(5 + 2)).reverse_bits();
            assert_eq!(sobol(index, 1, 5), want, "{index}");
        }
    }

    #[test]
    fn a_pixel_stops_only_when_all_of_its_samples_agree() {
        let check = |samples: &[(Vec3, f32, Option<u16>)], threshold| {
            let mut pixel = Agreement::default();
            for (i, &(rgb, clay, surface)) in samples.iter().enumerate() {
                pixel.add(rgb, clay, surface, i as u32);
            }
            pixel.reached(threshold, samples.len() as u32)
        };
        let same = (Vec3::new(0.2, 0.4, 0.1), 0.5, Some(3));
        assert!(check(&[same; 2], 0.0) && check(&[(Vec3::ZERO, 0.0, None); 2], 0.0));
        for other in [Some(4), Some(0), None] {
            assert!(!check(&[same, (same.0, same.1, other)], 1e9));
            // A later sample of the first surface does not hide the other one.
            assert!(!check(&[same, (same.0, same.1, other), same], 1e9));
        }
        // The standard error of two samples is half their distance. Clay alone can object, and
        // so can colors of equal luminance.
        assert!(!check(&[same, (same.0, 0.52, same.2)], 0.0195));
        assert!(check(&[same, (same.0, 0.52, same.2)], 0.0197));
        let green = Vec3::new(0.2 + 0.1 / 0.2126, 0.4 - 0.1 / 0.7152, 0.1);
        assert!(!check(&[same, (green, same.1, same.2)], 0.1));
        for bad in [f32::NAN, f32::INFINITY, f32::NEG_INFINITY] {
            for all in [
                [same, (Vec3::splat(bad), 0.5, same.2)],
                [(Vec3::splat(bad), 0.5, same.2); 2],
                [same, (same.0, bad, same.2)],
            ] {
                assert!(!check(&all, 1e9), "{bad}");
            }
        }
    }

    #[test]
    fn filtered_noise_starts_as_the_plain_one_and_ends_at_its_mean() {
        for i in 0..200 {
            let p = Vec3::new(i as f32 * 0.37 - 20.0, i as f32 * 0.11, 3.0 - i as f32);
            for octaves in [0, 1, 5, 200] {
                let (flat, solid) = (fbm2(p.truncate(), octaves), fbm3(p, octaves));
                let whole = (
                    fbm2_filtered(p.truncate(), octaves, 0.0),
                    fbm3_filtered(p, octaves, 0.0),
                );
                assert_eq!(flat.to_bits(), whole.0.to_bits());
                assert_eq!(solid.to_bits(), whole.1.to_bits());
            }
            assert_eq!(fbm2_filtered(p.truncate(), 5, 1.0), 0.5);
            assert_eq!(fbm3_filtered(p, 5, 7.0), 0.5);
            // Two octaves are left where the third has cells of the width of the spot.
            let two = fbm2(p.truncate(), 2) * 0.75 + 0.5 * 0.125;
            let three = fbm2_filtered(p.truncate(), 3, 1.0 / (2.022 * 2.022));
            let low = 1.0 - smoothstep(0.5, 1.0, 1.0 / 2.022);
            assert_eq!(low, 1.0);
            assert!((three * 0.875 - two).abs() < 1e-6);
        }
    }

    #[test]
    fn a_cone_grows_with_the_distance_and_stretches_on_slopes() {
        let cone = RayCone {
            width: 0.01,
            spread: 0.002,
        };
        assert!((cone.footprint(10.0, 1.0) - 0.03).abs() < 1e-7);
        assert!((cone.footprint(10.0, -0.5) - 0.06).abs() < 1e-7);
        assert_eq!(cone.footprint(10.0, 0.0), cone.footprint(10.0, 1e-3));
        let after = cone.after(10.0, 0.0);
        assert!((after.width_at(5.0) - cone.width_at(15.0)).abs() < 1e-8);
        // A concave mirror brings the beam to a point, behind which it widens again.
        let focused = cone.after(10.0, -0.005);
        assert!(focused.width_at(10.0) < 1e-7 && focused.width_at(20.0) > 0.02);
    }
}
