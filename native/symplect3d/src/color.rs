//! Linear color pipeline, AgX-inspired filmic tone mapping, neutral Clay transform,
//! and deterministic triangular dithering for 8-bit sRGB PNG output. [ToneMapper] adds the
//! log-domain AgX curve as an option.

use std::f64::consts::LOG2_E;

use glam::Vec3;

use crate::math::{
    hash_u32,
    portable::{ln_f64, powf},
};

/// AgX-inspired filmic tone mapper operating on linear Rec.709 scene-referred RGB.
/// Desaturates extreme highlights smoothly to prevent harsh channel clipping.
#[inline]
pub fn tonemap_agx(color: Vec3) -> Vec3 {
    agx_outset(agx_film(color))
}

/// First half of [tonemap_agx], the inset and the filmic curve.
#[inline]
fn agx_film(color: Vec3) -> Vec3 {
    // Saturate extreme radiance before the quadratic curve can overflow.
    let c = color.max(Vec3::ZERO).min(Vec3::splat(1e12));
    // Subtle inset matrix for AgX-like highlight roll-off
    let inset = Vec3::new(
        0.842479 * c.x + 0.078434 * c.y + 0.079224 * c.z,
        0.042328 * c.x + 0.878469 * c.y + 0.079166 * c.z,
        0.042376 * c.x + 0.078434 * c.y + 0.879143 * c.z,
    );
    // The rational filmic curve approaches 2.51 / 2.43, slightly above one.
    (inset * (inset * 2.51 + Vec3::splat(0.03)))
        / (inset * (inset * 2.43 + Vec3::splat(0.59)) + Vec3::splat(0.14))
}

/// Second half of [tonemap_agx], from the outset to the soft highlights.
#[inline]
fn agx_outset(mapped: Vec3) -> Vec3 {
    // Gentle outset back toward Rec.709
    let out = Vec3::new(
        1.196879 * mapped.x - 0.098021 * mapped.y - 0.099030 * mapped.z,
        -0.052897 * mapped.x + 1.151903 * mapped.y - 0.098961 * mapped.z,
        -0.052972 * mapped.x - 0.098043 * mapped.y + 1.151074 * mapped.z,
    );
    // Roll off the last 6% smoothly so specular reflections retain detail
    // instead of hitting the hard sRGB ceiling.
    let excess = (out - Vec3::splat(0.94)).max(Vec3::ZERO);
    out.max(Vec3::ZERO).min(Vec3::splat(0.94)) + excess * 0.06 / (excess + Vec3::splat(0.06))
}

/// The curve from linear Beauty radiance to the display.
///
/// ```
/// use symplect3d::color::ToneMapper;
/// use symplect3d::glam::Vec3;
///
/// // A light 8 times and one 16 times as bright as white paper stay apart.
/// let [a, b] = [8.0, 16.0].map(|v| ToneMapper::Agx.apply(Vec3::splat(v)).x);
/// assert!(b - a > 0.05 && b < 1.0);
/// ```
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
#[non_exhaustive]
pub enum ToneMapper {
    /// [tonemap_agx], a rational filmic curve. Neutral radiance above about 3.35 falls into
    /// the last steps of 8 bits.
    #[default]
    Legacy,
    /// AgX by Troy Sobotka in the fit by Benjamin Wrensch: the logarithm of 16.5 stops
    /// around middle grey, then a sigmoid. It reaches white at a radiance of 16.29. Middle
    /// grey, 0.18, gets the middle of the 8-bit codes, 128, and white paper 202, which leaves
    /// room for lights.
    Agx,
    /// [Self::Agx] with more contrast (a power of 1.35) and saturation (1.4), in the order of
    /// the ASC CDL: the luminance that the saturation keeps is that after the power. Taken
    /// before it, as in some shaders, the darkest greys would turn black.
    AgxPunchy,
}

/// Bounds of the logarithm of AgX, 10 stops below and 6.5 stops above middle grey.
const AGX_MIN_EV: f64 = -12.47393;
const AGX_MAX_EV: f64 = 4.026069;

impl ToneMapper {
    /// Linear display RGB in `[0, 1]` for linear scene RGB of any size.
    pub fn apply(self, color: Vec3) -> Vec3 {
        match self {
            Self::Legacy => tonemap_agx(color),
            Self::Agx => agx_log(color, |c| c),
            Self::AgxPunchy => agx_log(color, |c| {
                let c = Vec3::from_array(c.max(Vec3::ZERO).to_array().map(|x| powf(x, 1.35)));
                let luma = 0.2126 * c.x + 0.7152 * c.y + 0.0722 * c.z;
                Vec3::splat(luma) + (c - Vec3::splat(luma)) * 1.4
            }),
        }
    }

    /// Bytes of a Beauty pixel, like [beauty_to_u8], which is this with [Self::Legacy].
    #[inline]
    pub fn to_u8(self, linear_rgb: Vec3, px: u32, py: u32, frame: u32) -> [u8; 3] {
        if self == Self::Legacy {
            return beauty_to_u8(linear_rgb, px, py, frame);
        }
        display_to_u8(self.apply(linear_rgb), px, py, frame)
    }

    /// Radiance from which on a neutral light does not get brighter. `None` for a curve
    /// that rises forever.
    pub fn white(self) -> Option<f32> {
        match self {
            Self::Legacy => None,
            // 2 to the power of [AGX_MAX_EV].
            Self::Agx | Self::AgxPunchy => Some(16.291_74),
        }
    }
}

/// AgX with the `look` between its curve and its outset.
fn agx_log(color: Vec3, look: impl Fn(Vec3) -> Vec3) -> Vec3 {
    let c = color.max(Vec3::ZERO).min(Vec3::splat(1e12));
    // The columns belong to red, green and blue. A pure primary gives its two other channels
    // almost the same value, so it fades to white without turning into another hue.
    let inset = [
        0.842_479_05 * c.x + 0.078_433_6 * c.y + 0.079_223_745 * c.z,
        0.042_328_242 * c.x + 0.878_468_63 * c.y + 0.079_166_13 * c.z,
        0.042_375_655 * c.x + 0.078_433_6 * c.y + 0.879_143 * c.z,
    ];
    let curve = |x: f32| {
        // The logarithm takes normal numbers only. This one lies below the lower bound.
        let ev = ln_f64(f64::from(x.max(1e-10))) * LOG2_E;
        let x = ((ev - AGX_MIN_EV) / (AGX_MAX_EV - AGX_MIN_EV)).clamp(0.0, 1.0);
        let high = ((15.5 * x - 40.14) * x + 31.96) * x - 6.868;
        ((((high * x + 0.4298) * x + 0.1191) * x) - 0.00232) as f32
    };
    let v = look(Vec3::from_array(inset.map(curve)));
    let outset = [
        1.196_879 * v.x - 0.098_020_88 * v.y - 0.099_029_74 * v.z,
        -0.052_896_85 * v.x + 1.151_903_1 * v.y - 0.098_961_18 * v.z,
        -0.052_971_636 * v.x - 0.098_043_45 * v.y + 1.151_073_7 * v.z,
    ];
    // The curve is made for a display with a gamma of 2.2.
    Vec3::from_array(outset.map(|x| powf(x.clamp(0.0, 1.0), 2.2)))
}

/// Converts linear [0, 1] channel to sRGB transfer curve.
#[inline]
pub fn linear_to_srgb_channel(x: f32) -> f32 {
    let x = if x.is_nan() { 0.0 } else { x.clamp(0.0, 1.0) };
    if x <= 0.0031308 {
        12.92 * x
    } else {
        1.055 * powf(x, 1.0 / 2.4) - 0.055
    }
}

/// Converts linear RGB to sRGB [0, 1].
#[inline]
pub fn linear_to_srgb(c: Vec3) -> Vec3 {
    Vec3::new(
        linear_to_srgb_channel(c.x),
        linear_to_srgb_channel(c.y),
        linear_to_srgb_channel(c.z),
    )
}

/// Deterministic triangular dither value in (-1.0, 1.0) for pixel (px, py, frame).
#[inline]
pub fn triangular_dither(px: u32, py: u32, frame: u32) -> f32 {
    let seed =
        px.wrapping_mul(374761393) ^ py.wrapping_mul(668265263) ^ frame.wrapping_mul(2147483647);
    let u1 = (hash_u32(seed) & 0x00FF_FFFF) as f32 / 16_777_216.0;
    let u2 = (hash_u32(seed.wrapping_add(1)) & 0x00FF_FFFF) as f32 / 16_777_216.0;
    u1 - u2
}

/// Quantizes linear Beauty RGB into 8-bit sRGB with AgX tone mapping and triangular dithering.
#[inline]
pub fn beauty_to_u8(linear_rgb: Vec3, px: u32, py: u32, frame: u32) -> [u8; 3] {
    display_to_u8(tonemap_agx(linear_rgb), px, py, frame)
}

/// Dithered sRGB bytes of linear display RGB.
#[inline]
fn display_to_u8(display: Vec3, px: u32, py: u32, frame: u32) -> [u8; 3] {
    let srgb = linear_to_srgb(display);
    let d = triangular_dither(px, py, frame) / 255.0;
    let r = ((srgb.x + d).clamp(0.0, 1.0) * 255.0).round() as u8;
    let g = ((srgb.y + d).clamp(0.0, 1.0) * 255.0).round() as u8;
    let b = ((srgb.z + d).clamp(0.0, 1.0) * 255.0).round() as u8;
    [r, g, b]
}

/// Compresses Clay luminance of any size to [0, 1]. NaN becomes black.
#[inline]
#[allow(clippy::manual_clamp)] // clamp keeps NaN.
fn compress_clay(luma: f32) -> f32 {
    let luma = luma.max(0.0).min(f32::MAX);
    luma / (1.0 + luma)
}

/// Quantizes scalar Clay luminance into strictly neutral 8-bit sRGB where R == G == B (0 chroma offset).
#[inline]
pub fn clay_to_u8(linear_luma: f32, px: u32, py: u32, frame: u32) -> [u8; 3] {
    let srgb = linear_to_srgb_channel(compress_clay(linear_luma));
    let d = triangular_dither(px, py, frame) / 255.0;
    let v = ((srgb + d).clamp(0.0, 1.0) * 255.0).round() as u8;
    [v, v, v]
}

/// Pixels that a [BlockQuantizer] converts together.
pub(crate) const BLOCK: usize = 64;

/// One linear channel of [BLOCK] neighboring pixels.
pub(crate) type Lanes = [f32; BLOCK];

/// Converts up to [BLOCK] neighboring pixels of a row to the same bytes as [ToneMapper::to_u8]
/// and [clay_to_u8], with loops that the compiler turns into SIMD code.
///
/// [srgb_255] replaces the power function by a polynomial. A value that its error could
/// carry across a rounding boundary, about 1 in 2000, is converted again by the function
/// for single pixels.
pub(crate) struct BlockQuantizer {
    px: u32,
    py: u32,
    frame: u32,
    dither: Lanes,
}

/// Largest error of [srgb_255], reached near white.
const CURVE_ERROR: f32 = 1.7e-4;

/// Distance from a rounding boundary below which the polynomial does not decide the byte.
/// Besides [CURVE_ERROR] it covers the roundings in both ways to add the dither: up to
/// 2^-16 for the sum near 1 times 255, 2^-17 each for that product and for the sum here,
/// and 2^-24 for the dither.
const MARGIN: f32 = {
    let margin = 1.0 / 4096.0;
    assert!(margin > CURVE_ERROR + 3.0 / 65536.0);
    margin
};

/// 255 times [linear_to_srgb_channel] for `x` in [0, 1], within [CURVE_ERROR].
#[inline]
fn srgb_255(x: f32) -> f32 {
    // Minimax polynomial in the fourth root of x, where the curve is almost straight.
    const C: [f32; 8] = [
        -14.903_811,
        31.510_908,
        372.694_34,
        -294.769_1,
        308.360_32,
        -229.122_25,
        100.666_36,
        -19.436_863,
    ];
    let t = x.sqrt().sqrt();
    let high = ((C[7] * t + C[6]) * t + C[5]) * t + C[4];
    let curve = (((high * t + C[3]) * t + C[2]) * t + C[1]) * t + C[0];
    if x <= 0.0031308 {
        12.92 * 255.0 * x
    } else {
        curve
    }
}

impl BlockQuantizer {
    /// For the pixels from `(px, py)` to the right.
    #[inline]
    pub(crate) fn new(px: u32, py: u32, frame: u32) -> Self {
        let mut dither = [0.0; BLOCK];
        for (i, dither) in (0..).zip(&mut dither) {
            *dither = triangular_dither(px.wrapping_add(i), py, frame);
        }
        Self {
            px,
            py,
            frame,
            dither,
        }
    }

    /// Writes [ToneMapper::to_u8] of the first `out.len() / 3` pixels.
    #[inline]
    pub(crate) fn beauty(&self, tone: ToneMapper, [r, g, b]: &[Lanes; 3], out: &mut [u8]) {
        let (mut x, mut y, mut z) = ([0.0; BLOCK], [0.0; BLOCK], [0.0; BLOCK]);
        if tone == ToneMapper::Legacy {
            // In one loop, the constants would not fit into the registers.
            for i in 0..BLOCK {
                [x[i], y[i], z[i]] = agx_film(Vec3::new(r[i], g[i], b[i])).to_array();
            }
            for i in 0..BLOCK {
                [x[i], y[i], z[i]] = agx_outset(Vec3::new(x[i], y[i], z[i])).to_array();
            }
        } else {
            // The logarithm is not SIMD code, so leave out the pixels that are not written.
            for i in 0..out.len() / 3 {
                [x[i], y[i], z[i]] = tone.apply(Vec3::new(r[i], g[i], b[i])).to_array();
            }
        }
        let mut unsure = [0; BLOCK];
        let r8 = self.round(&x, &mut unsure);
        let g8 = self.round(&y, &mut unsure);
        let b8 = self.round(&z, &mut unsure);
        self.write([&r8, &g8, &b8], &unsure, out, |i, px| {
            tone.to_u8(Vec3::new(r[i], g[i], b[i]), px, self.py, self.frame)
        });
    }

    /// Writes [clay_to_u8] of the first `out.len() / 3` pixels.
    #[inline]
    pub(crate) fn clay(&self, luma: &Lanes, out: &mut [u8]) {
        let mut x = [0.0; BLOCK];
        for (x, &luma) in x.iter_mut().zip(luma) {
            *x = compress_clay(luma);
        }
        let mut unsure = [0; BLOCK];
        let v8 = self.round(&x, &mut unsure);
        self.write([&v8; 3], &unsure, out, |i, px| {
            clay_to_u8(luma[i], px, self.py, self.frame)
        });
    }

    /// Dithered bytes of linear values in [0, 1]. Sets `unsure` where they may be wrong.
    #[inline]
    #[allow(clippy::manual_clamp)] // clamp keeps NaN, which takes more instructions.
    fn round(&self, x: &Lanes, unsure: &mut [u32; BLOCK]) -> [u8; BLOCK] {
        // At this size the spacing of f32 is 1, so adding it rounds to the nearest integer
        // and leaves that in the low bits. f32::round is a function call on x86-64.
        const INTEGERS: f32 = 12_582_912.0;
        let mut bytes = [0; BLOCK];
        for i in 0..BLOCK {
            let v = (srgb_255(x[i]) + self.dither[i]).max(0.0).min(255.0);
            let shifted = v + INTEGERS;
            bytes[i] = shifted.to_bits() as u8;
            unsure[i] |= u32::from((v - (shifted - INTEGERS)).abs() > 0.5 - MARGIN);
        }
        bytes
    }

    /// Interleaves the channels and calls `exact` with the index and x of unsure pixels.
    #[inline]
    fn write(
        &self,
        [r, g, b]: [&[u8; BLOCK]; 3],
        unsure: &[u32; BLOCK],
        out: &mut [u8],
        exact: impl Fn(usize, u32) -> [u8; 3],
    ) {
        let mut rgb = [0; 3 * BLOCK];
        for i in 0..BLOCK {
            rgb[3 * i] = r[i];
            rgb[3 * i + 1] = g[i];
            rgb[3 * i + 2] = b[i];
        }
        out.copy_from_slice(&rgb[..out.len()]);
        if unsure.iter().fold(0, |any, u| any | u) != 0 {
            for (i, (out, unsure)) in out.chunks_exact_mut(3).zip(unsure).enumerate() {
                if *unsure != 0 {
                    out.copy_from_slice(&exact(i, self.px.wrapping_add(i as u32)));
                }
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use rayon::prelude::*;

    const TONES: [ToneMapper; 3] = [ToneMapper::Legacy, ToneMapper::Agx, ToneMapper::AgxPunchy];

    #[test]
    fn clay_output_has_exact_zero_chroma_offset() {
        for py in 0..32 {
            for px in 0..32 {
                let luma = (px + py) as f32 * 0.05;
                let rgb = clay_to_u8(luma, px, py, 0);
                assert_eq!(rgb[0], rgb[1]);
                assert_eq!(rgb[1], rgb[2]);
            }
        }
    }

    #[test]
    fn extreme_radiance_does_not_wrap_highlights_to_black() {
        let mapped = tonemap_agx(Vec3::new(f32::MAX, f32::INFINITY, f32::NAN));
        assert!(mapped.is_finite() && mapped.x > 0.95);
        assert_eq!(linear_to_srgb_channel(f32::NAN), 0.0);
        assert!(clay_to_u8(f32::INFINITY, 1, 2, 3)[0] >= 254);
    }

    #[test]
    fn agx_stays_in_unit_range() {
        let bright = tonemap_agx(Vec3::new(25.0, 12.0, 3.0));
        assert!(bright.max_element() < 1.0);
        assert!(tonemap_agx(Vec3::splat(100.0)).x > tonemap_agx(Vec3::splat(10.0)).x);
        assert!(bright.x >= 0.0 && bright.y >= 0.0 && bright.z >= 0.0);
    }

    /// Largest difference of [srgb_255] from the exact curve over these f32 bit patterns.
    fn curve_error(bits: impl Iterator<Item = u32>) -> f64 {
        bits.map(f32::from_bits)
            .map(|x| f64::from(srgb_255(x)) - 255.0 * f64::from(linear_to_srgb_channel(x)))
            .fold(0.0, |worst, error| error.abs().max(worst))
    }

    #[test]
    fn the_polynomial_stays_within_its_error() {
        let (toe, one) = (0.0031308_f32.to_bits(), 1.0_f32.to_bits());
        let near = (toe - 1000..toe + 1000).chain(one - 10_000..=one);
        let error = curve_error((0..=one).step_by(9973).chain(near));
        assert!(error <= f64::from(CURVE_ERROR), "{error}");
        // A bound far above the error would send more pixels than needed to the slow way.
        assert!(error > 0.9 * f64::from(CURVE_ERROR), "{error}");
    }

    /// `cargo test --release --lib -- --ignored every_f32`
    #[test]
    #[ignore = "a billion values, slow without optimizations"]
    fn the_polynomial_stays_within_its_error_for_every_f32() {
        let one = 1.0_f32.to_bits();
        let parts = 1024;
        let error = (0..parts)
            .into_par_iter()
            .map(|part| curve_error((part..=one).step_by(parts as usize)))
            .reduce(|| 0.0, f64::max);
        println!("largest error {error:e}");
        assert!(error <= f64::from(CURVE_ERROR), "{error}");
    }

    /// Compares blocks of every length with the functions for single pixels.
    fn assert_same_bytes(rgb: &[Lanes; 3], luma: &Lanes, [px, py, frame]: [u32; 3], len: usize) {
        let block = BlockQuantizer::new(px, py, frame);
        let mut clay = [0; 3 * BLOCK];
        block.clay(luma, &mut clay[..3 * len]);
        for tone in TONES {
            let mut beauty = [0; 3 * BLOCK];
            block.beauty(tone, rgb, &mut beauty[..3 * len]);
            for i in 0..len {
                let color = Vec3::new(rgb[0][i], rgb[1][i], rgb[2][i]);
                let px = px.wrapping_add(i as u32);
                let expected = tone.to_u8(color, px, py, frame);
                let case = format!("{tone:?} of {color} at {px} {py} {frame}");
                assert_eq!(beauty[3 * i..3 * i + 3], expected, "{case}");
            }
        }
        for (i, &luma) in luma[..len].iter().enumerate() {
            let px = px.wrapping_add(i as u32);
            let at = 3 * i..3 * i + 3;
            let expected = clay_to_u8(luma, px, py, frame);
            assert_eq!(clay[at], expected, "{luma} at {px} {py} {frame}");
        }
    }

    #[test]
    fn blocks_match_single_pixels() {
        for n in 0..3000 {
            let lanes = |channel: u32| -> Lanes {
                std::array::from_fn(|i| {
                    let bits = hash_u32(n * 4096 + channel * 1024 + i as u32);
                    f32::from_bits(match n % 3 {
                        // Any f32, with negative, subnormal, infinite and NaN values.
                        0 => bits,
                        // From 2^-20 to 2^8, where the bytes are not all the same.
                        _ => (107 << 23) + bits % (28 << 23),
                    })
                })
            };
            // Some of the blocks pass the largest x.
            let px = if n % 5 == 0 { u32::MAX - n % 64 } else { n };
            let len = 1 + n as usize % BLOCK;
            let rgb = [lanes(0), lanes(1), lanes(2)];
            assert_same_bytes(&rgb, &lanes(3), [px, n / 7, n % 11], len);
        }
    }

    #[test]
    fn values_beside_a_rounding_boundary_match_single_pixels() {
        let mut unsure = [0; BLOCK];
        let mut count = 0;
        for n in 0..255 {
            let at = [n, 2 * n, 3 * n];
            let dither = BlockQuantizer::new(at[0], at[1], at[2]).dither;
            // Linear values that become n + 0.5 with the dither, up to the errors of f32.
            let linear: Lanes = dither.map(|dither| {
                let srgb = ((n as f32 + 0.5 - dither) / 255.0).clamp(0.0, 1.0);
                if srgb <= 0.04045 {
                    srgb / 12.92
                } else {
                    powf((srgb + 0.055) / 1.055, 2.4)
                }
            });
            BlockQuantizer::new(at[0], at[1], at[2]).round(&linear, &mut unsure);
            count += unsure.iter().sum::<u32>();
            unsure = [0; BLOCK];
            let luma = linear.map(|x| x / (1.0 - x));
            assert_same_bytes(&[luma; 3], &luma, at, BLOCK);
        }
        // Nearly all of them, so this test does reach the slow way.
        assert!(count > 255 * 60, "{count}");
    }

    #[test]
    fn unsure_agx_pixels_take_the_slow_way() {
        // Neutral radiances whose bytes lie beside a rounding boundary, found by bisection.
        for tone in [ToneMapper::Agx, ToneMapper::AgxPunchy] {
            let mut count = 0;
            for n in 20..230 {
                let at = [n, 2 * n, 3 * n];
                let block = BlockQuantizer::new(at[0], at[1], at[2]);
                let radiance = block.dither.map(|dither| {
                    let byte =
                        |x: f32| 255.0 * linear_to_srgb_channel(tone.apply(Vec3::splat(x)).x);
                    let (mut low, mut high) = (0.0_f32, 16.0_f32);
                    for _ in 0..40 {
                        let middle = 0.5 * (low + high);
                        if byte(middle) + dither < n as f32 + 0.5 {
                            low = middle;
                        } else {
                            high = middle;
                        }
                    }
                    low
                });
                let display = radiance.map(|x| tone.apply(Vec3::splat(x)).x);
                let mut unsure = [0; BLOCK];
                block.round(&display, &mut unsure);
                count += unsure.iter().sum::<u32>();
                assert_same_bytes(&[radiance; 3], &radiance, at, BLOCK);
            }
            assert!(count > 210 * 60, "{tone:?} {count}");
        }
    }

    /// Radiances from 2^-9 to `last`, with 64 steps per stop.
    fn stops(last: f32) -> Vec<f32> {
        let step = powf(2.0, 1.0 / 64.0);
        std::iter::successors(Some(1.0 / 512.0), |x| Some(x * step))
            .take_while(|&x| x < last)
            .chain([last])
            .collect()
    }

    #[test]
    fn agx_tells_neutral_lights_apart_up_to_a_radiance_of_16() {
        for tone in [ToneMapper::Agx, ToneMapper::AgxPunchy] {
            let display: Vec<_> = stops(16.0)
                .iter()
                .map(|&x| tone.apply(Vec3::splat(x)))
                .collect();
            for pair in display.windows(2) {
                assert!(pair[1].cmpgt(pair[0]).all(), "{tone:?} {pair:?}");
            }
            for c in display {
                assert!(c.max_element() - c.min_element() < 1e-3, "{tone:?} {c}");
            }
            // The white point is where the curve ends, and not before.
            let white = tone.white().unwrap();
            let at = |x: f32| tone.apply(Vec3::splat(x)).x;
            assert!(at(0.99 * white) < at(white));
            assert!((at(1.01 * white) - at(1e9)).abs() < 1e-6 && at(1e9) > 0.99);
        }
        // The curve is made to give middle grey the middle code value.
        let grey = linear_to_srgb_channel(ToneMapper::Agx.apply(Vec3::splat(0.18)).x);
        assert!((grey - 0.5).abs() < 0.005, "{grey}");
        // The old curve has used up its range long before.
        let bytes =
            |tone: ToneMapper, x| 255.0 * linear_to_srgb_channel(tone.apply(Vec3::splat(x)).x);
        let range = |tone| bytes(tone, 16.0) - bytes(tone, 4.0);
        assert!(
            range(ToneMapper::Legacy) < 3.0,
            "{}",
            range(ToneMapper::Legacy)
        );
        assert!(range(ToneMapper::Agx) > 12.0, "{}", range(ToneMapper::Agx));
    }

    #[test]
    fn agx_fades_primaries_to_white_without_another_hue() {
        for (i, primary) in [Vec3::X, Vec3::Y, Vec3::Z].into_iter().enumerate() {
            let mut last = (1.0_f32, 0.0_f32);
            for x in stops(4000.0) {
                let c = ToneMapper::Agx.apply(primary * x);
                let (own, others) = (c[i], [c[(i + 1) % 3], c[(i + 2) % 3]]);
                // On the straight line from the primary to white, both others are equal.
                assert!((others[0] - others[1]).abs() < 2e-3, "{primary} * {x}: {c}");
                let luma = c.dot(Vec3::new(0.2126, 0.7152, 0.0722));
                // Near black, the clamp at zero leaves nothing but the primary.
                let saturation = if own > 0.01 {
                    (own - others[0].min(others[1])) / own
                } else {
                    last.0
                };
                assert!(saturation <= last.0 + 2e-3, "{primary} * {x}: {saturation}");
                assert!(
                    luma >= last.1 - 2e-3,
                    "{primary} * {x}: {luma} after {}",
                    last.1
                );
                // No step is visible as an edge.
                assert!(last.0 - saturation < 0.05, "{primary} * {x}: {saturation}");
                last = (saturation, luma);
            }
            assert!(last.0 < 0.01 && last.1 > 0.98, "{primary}: {last:?}");
        }
    }

    #[test]
    fn every_tone_mapper_takes_any_radiance() {
        for tone in TONES {
            for x in [
                f32::MAX,
                f32::INFINITY,
                f32::NEG_INFINITY,
                f32::NAN,
                -1.0,
                -0.0,
                1e-45,
            ] {
                for c in [
                    Vec3::splat(x),
                    Vec3::new(x, 1.0, 0.0),
                    Vec3::new(0.0, 0.2, x),
                ] {
                    let mapped = tone.apply(c);
                    let inside = mapped.cmpge(Vec3::ZERO).all() && mapped.cmple(Vec3::ONE).all();
                    assert!(inside, "{tone:?} of {c}: {mapped}");
                }
            }
            assert_eq!(tone.apply(Vec3::ZERO), Vec3::ZERO);
        }
        assert_eq!(ToneMapper::default(), ToneMapper::Legacy);
    }
}
