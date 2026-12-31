//! Elementary functions that return the same bits on every platform.
//!
//! `f32::sin`, `exp`, `powf` and their relatives call the C math library, whose rounding
//! differs between operating systems, library releases and even processors. The functions
//! here use only additions, multiplications, divisions and integer operations, which
//! IEEE 754 rounds alike everywhere. Call them in every kernel that shapes an image, a
//! simulation or a sound. `clippy.toml` rejects the methods of the standard library.
//!
//! [sin], [cos], [exp] and [powf] evaluate the polynomials of the Arm Optimized Routines
//! in `f64`, as glibc does since release 2.28. [ln] uses the logarithm of [powf]. NaN
//! results always have the bits of [f32::NAN]. [simd] has the same functions for four
//! numbers at once.
//!
//! ```
//! use symplect3d::math::portable::{cos, exp, powf, sin};
//!
//! assert_eq!(sin(1.0).to_bits(), 0x3f57_6aa4);
//! assert_eq!(cos(1.0).to_bits(), 0x3f0a_5140);
//! assert_eq!(exp(1.0).to_bits(), 0x402d_f854);
//! assert_eq!(powf(2.0, 0.5).to_bits(), 0x3fb5_04f3);
//! ```

// The constants, tables and evaluation order of sin, cos, exp and powf come from the Arm
// Optimized Routines, Copyright (c) 2017-2019 Arm Limited, used under the MIT License. Its
// permission notice is the one in the LICENSE file of this repository.

use std::f64::consts::{FRAC_1_SQRT_2, FRAC_2_PI, FRAC_PI_2, LN_10, LN_2, LOG2_E};

/// Adding this to an f64 far below 2^51 rounds it to an integer, ties to even, and leaves
/// that integer in the low bits.
const ROUND: f64 = 6_755_399_441_055_744.0;

/// The bits of 2/π. Each word starts 8 bits after the one before.
const TWO_OVER_PI_BITS: [u32; 24] = [
    0xa2, 0xa2f9, 0xa2f983, 0xa2f9836e, 0xf9836e4e, 0x836e4e44, 0x6e4e4415, 0x4e441529, 0x441529fc,
    0x1529fc27, 0x29fc2757, 0xfc2757d1, 0x2757d1f5, 0x57d1f534, 0xd1f534dd, 0xf534ddc0, 0x34ddc0db,
    0xddc0db62, 0xc0db6295, 0xdb629599, 0x6295993c, 0x95993c43, 0x993c4390, 0x3c439041,
];

/// The nearest multiple of π/2, modulo 4, and what remains of `x`. The magnitude of `x`
/// must be below 120.
#[inline]
fn quadrant(x: f64) -> (i32, f64) {
    let shifted = x * FRAC_2_PI + ROUND;
    let turns = shifted - ROUND;
    (shifted.to_bits() as i32, x - turns * FRAC_PI_2)
}

/// [quadrant] for any finite `x` of at least 2 in magnitude, from an exact product with 2/π.
#[cold]
fn quadrant_large(x: f32) -> (i32, f64) {
    let bits = x.to_bits();
    let words = &TWO_OVER_PI_BITS[((bits >> 26) & 15) as usize..];
    let mantissa = ((bits & 0x00ff_ffff) | 0x0080_0000) << ((bits >> 23) & 7);
    let product = |word: u32| u64::from(mantissa) * u64::from(word);
    let turns =
        ((product(words[8]) >> 32) | (product(words[0]) << 32)).wrapping_add(product(words[4]));
    let whole = turns.wrapping_add(1 << 61) >> 62;
    let rest = turns.wrapping_sub(whole << 62) as i64 as f64 * (FRAC_PI_2 / (1_u64 << 62) as f64);
    if x < 0.0 {
        (-(whole as i32), -rest)
    } else {
        (whole as i32, rest)
    }
}

/// Sine of `quadrant` quarter turns plus `x`, for `|x|` up to π/4.
#[inline]
fn sine(quadrant: i32, x: f64) -> f32 {
    let x2 = x * x;
    // The compiler can evaluate both in one vector, which beats a mispredicted branch.
    let sin = {
        let x3 = x * x2;
        let high = 0.008_332_178_146_138_854 + x2 * -0.000_195_172_989_813_857_25;
        (x + x3 * -0.166_666_549_437_010_84) + x3 * x2 * high
    };
    let cos = {
        let x4 = x2 * x2;
        let high = -0.001_388_676_379_437_604 + x2 * 2.439_045_070_356_454_2e-5;
        let low = 1.0 + x2 * -0.499_999_997_251_082_24;
        (low + x4 * 0.041_666_623_324_344_516) + x4 * x2 * high
    };
    let value = if quadrant & 1 == 0 { sin } else { cos } as f32;
    if quadrant & 2 == 0 {
        value
    } else {
        -value
    }
}

/// Sine of `x` radians, within 0.57 ULP.
#[inline]
pub fn sin(x: f32) -> f32 {
    if x.abs() < 120.0 {
        if x.abs() < 1.0 / 4096.0 {
            // Exact to rounding, and keeps the sign of zero.
            return x;
        }
        let (quadrant, rest) = quadrant(f64::from(x));
        return sine(quadrant, rest);
    }
    sin_large(x, 0)
}

/// Cosine of `x` radians, within 0.57 ULP.
#[inline]
pub fn cos(x: f32) -> f32 {
    if x.abs() < 120.0 {
        let (quadrant, rest) = quadrant(f64::from(x));
        return sine(quadrant.wrapping_add(1), rest);
    }
    sin_large(x, 1)
}

#[cold]
fn sin_large(x: f32, quarter_turns: i32) -> f32 {
    if !x.is_finite() {
        return f32::NAN;
    }
    let (quadrant, rest) = quadrant_large(x);
    sine(quadrant + quarter_turns, rest)
}

/// `x` without its whole turns, from -π/4 to 7π/4. The turns are those of 2π and not of the
/// nearest `f32`, so the sine of the result is that of `x` for every finite `x`.
#[cfg(feature = "wgpu")]
pub(crate) fn within_a_turn(x: f32) -> f32 {
    if !x.is_finite() {
        return f32::NAN;
    }
    let (quadrant, rest) = if x.abs() < 120.0 {
        quadrant(f64::from(x))
    } else {
        quadrant_large(x)
    };
    (f64::from(quadrant & 3) * FRAC_PI_2 + rest) as f32
}

/// Tangent of `x` radians, within 0.52 ULP. Slower than [sin] and [cos].
pub fn tan(x: f32) -> f32 {
    if !x.is_finite() {
        return f32::NAN;
    }
    if x == 0.0 {
        return x;
    }
    let (quadrant, rest) = if x.abs() < 120.0 {
        quadrant(f64::from(x))
    } else {
        quadrant_large(x)
    };
    let (sin, cos) = super::sin_cos(rest);
    if quadrant & 1 == 0 {
        (sin / cos) as f32
    } else {
        (-cos / sin) as f32
    }
}

/// The bits of 2^(i/32), minus `i << 47` so that adding `k << 47` gives 2^(k/32).
const EXP2: [u64; 32] = [
    0x3ff0000000000000,
    0x3fefd9b0d3158574,
    0x3fefb5586cf9890f,
    0x3fef9301d0125b51,
    0x3fef72b83c7d517b,
    0x3fef54873168b9aa,
    0x3fef387a6e756238,
    0x3fef1e9df51fdee1,
    0x3fef06fe0a31b715,
    0x3feef1a7373aa9cb,
    0x3feedea64c123422,
    0x3feece086061892d,
    0x3feebfdad5362a27,
    0x3feeb42b569d4f82,
    0x3feeab07dd485429,
    0x3feea47eb03a5585,
    0x3feea09e667f3bcd,
    0x3fee9f75e8ec5f74,
    0x3feea11473eb0187,
    0x3feea589994cce13,
    0x3feeace5422aa0db,
    0x3feeb737b0cdc5e5,
    0x3feec49182a3f090,
    0x3feed503b23e255d,
    0x3feee89f995ad3ad,
    0x3feeff76f2fb5e47,
    0x3fef199bdd85529c,
    0x3fef3720dcef9069,
    0x3fef5818dcfba487,
    0x3fef7c97337b9b5f,
    0x3fefa4afa2a490da,
    0x3fefd0765b6e4540,
];

/// Polynomial for 2^r with `|r|` up to 1/64, without the constant term 1.
const EXP2_TERMS: [f64; 3] = [
    0.055_503_615_593_415_35,
    0.240_228_452_244_572_2,
    0.693_147_180_691_620_3,
];

/// [EXP2_TERMS] for a remainder in units of 1/32.
const EXP_TERMS: [f64; 3] = [
    EXP2_TERMS[0] / 32768.0,
    EXP2_TERMS[1] / 1024.0,
    EXP2_TERMS[2] / 32.0,
];

/// 2^(k/32) times a power of two or of `e` near 1, given by the polynomial
/// `1 + c r + b r^2 + a r^3` in the remainder `r`.
#[inline]
fn exp2_split(k: u64, r: f64, [a, b, c]: [f64; 3]) -> f64 {
    let scale = f64::from_bits(EXP2[(k % 32) as usize].wrapping_add(k << 47));
    ((a * r + b) * (r * r) + (c * r + 1.0)) * scale
}

/// `e` to the power of `x`, within 0.51 ULP.
#[inline]
pub fn exp(x: f32) -> f32 {
    // Beyond this range every result is 0 or infinite in f32.
    if x.abs() < 150.0 {
        let z = 32.0 * LOG2_E * f64::from(x);
        let k = z + ROUND;
        return exp2_split(k.to_bits(), z - (k - ROUND), EXP_TERMS) as f32;
    }
    if x.is_nan() {
        f32::NAN
    } else if x > 0.0 {
        f32::INFINITY
    } else {
        0.0
    }
}

/// `1/c` and `log2(c)` for 16 values `c` spread over [0.7, 1.4).
const LOG2: [(f64, f64); 16] = [
    (1.398907162146528, -0.48430022186289673),
    (1.3403141896637998, -0.42257122959194704),
    (1.286432210124115, -0.3633754347673556),
    (1.2367150214269895, -0.30651309567405577),
    (1.1906977166711752, -0.25180720160537634),
    (1.1479821020556429, -0.19910014943794563),
    (1.1082251448272158, -0.14825100623281615),
    (1.0711297413057381, -0.09913323807318392),
    (1.036437278977283, -0.051632812977629436),
    (1.0, 0.0),
    (0.9492859795739057, 0.07508531937943004),
    (0.8951049428609004, 0.15987125980713107),
    (0.8476821620351103, 0.2384046664317681),
    (0.8050314851692001, 0.31288288605863257),
    (0.7664671008843108, 0.38370422656453185),
    (0.731428603316328, 0.451211048935815),
];

/// Base-2 logarithm of a positive number with the bits of an f32. The exponent may lie
/// below the range of f32, so that subnormal numbers can be normalized first.
#[inline]
fn log2(bits: u32) -> f64 {
    let offset = bits.wrapping_sub(0x3f33_0000);
    let (inverse, log) = LOG2[((offset >> 19) & 15) as usize];
    let exponent = offset & 0xff80_0000;
    let r = f64::from(f32::from_bits(bits.wrapping_sub(exponent))) * inverse - 1.0;
    let r2 = r * r;
    let high = 0.288_457_581_109_214 * r + -0.360_926_062_297_131_64;
    let mid = 0.480_898_481_472_577 * r + -0.721_347_467_500_629_1;
    let low = 1.442_695_040_877_434_2 * r + (log + f64::from(exponent as i32 >> 23));
    high * (r2 * r2) + (mid * r2 + low)
}

/// Natural logarithm of `x`, within 0.6 ULP. It is NaN below zero and minus infinity at
/// either zero.
#[inline]
pub fn ln(x: f32) -> f32 {
    if (f32::MIN_POSITIVE..f32::INFINITY).contains(&x) {
        return (log2(x.to_bits()) * LN_2) as f32;
    }
    ln_special(x)
}

/// Numbers that are not positive normal ones.
#[cold]
fn ln_special(x: f32) -> f32 {
    if x == 0.0 {
        f32::NEG_INFINITY
    } else if x.is_nan() || x < 0.0 {
        f32::NAN
    } else if x == f32::INFINITY {
        x
    } else {
        (log2(normalized(x)) * LN_2) as f32
    }
}

/// The bits of a positive subnormal number for [log2].
#[inline]
fn normalized(x: f32) -> u32 {
    (x * 8_388_608.0).to_bits().wrapping_sub(23 << 23)
}

/// `x` to the power of `y`, within 0.83 ULP. Special cases follow IEEE 754, so
/// `powf(x, 0.0)` and `powf(1.0, y)` are 1 even for NaN.
#[inline]
pub fn powf(x: f32, y: f32) -> f32 {
    if (f32::MIN_POSITIVE..f32::INFINITY).contains(&x) && y.is_finite() {
        return exp2(f64::from(y) * log2(x.to_bits()));
    }
    powf_special(x, y)
}

/// Rounds 2^x to f32.
#[inline]
fn exp2(x: f64) -> f32 {
    if x >= 128.0 {
        return f32::INFINITY;
    }
    if x <= -150.0 {
        return 0.0;
    }
    let k = x + ROUND / 32.0;
    exp2_split(k.to_bits(), x - (k - ROUND / 32.0), EXP2_TERMS) as f32
}

/// Bases that are not positive normal numbers, and exponents that are not finite.
#[cold]
fn powf_special(x: f32, y: f32) -> f32 {
    if y == 0.0 || x == 1.0 {
        return 1.0;
    }
    if x.is_nan() || y.is_nan() {
        return f32::NAN;
    }
    let magnitude = x.abs();
    if y.is_infinite() {
        return if magnitude == 1.0 {
            1.0
        } else if (magnitude > 1.0) == (y > 0.0) {
            f32::INFINITY
        } else {
            0.0
        };
    }
    // Every f32 from 2^24 upward is an even integer. Below that the cast is exact.
    let even = y.abs() >= 16_777_216.0;
    let odd = !even && y as i32 & 1 == 1;
    let whole = even || y as i32 as f32 == y;
    let result = if magnitude == 0.0 || magnitude.is_infinite() {
        if (magnitude == 0.0) == (y > 0.0) {
            0.0
        } else {
            f32::INFINITY
        }
    } else if x < 0.0 && !whole {
        return f32::NAN;
    } else if magnitude < f32::MIN_POSITIVE {
        exp2(f64::from(y) * log2(normalized(magnitude)))
    } else {
        exp2(f64::from(y) * log2(magnitude.to_bits()))
    };
    if x.is_sign_negative() && whole && odd {
        -result
    } else {
        result
    }
}

/// `e^x - 1` for `|x|` up to 0.35 from its Taylor series.
fn exp_m1_taylor(x: f64) -> f64 {
    let mut sum = 0.0;
    for n in (3..=14).rev() {
        sum = (1.0 + sum) * x / f64::from(n);
    }
    x + x * x * 0.5 * (1.0 + sum)
}

/// `e` to the power of `x`, within 1 ULP of f64 for normal results.
pub(crate) fn exp_f64(x: f64) -> f64 {
    if x.is_nan() {
        return f64::NAN;
    }
    // Results outside the range of f64 overflow or vanish below without special cases.
    let x = x.clamp(-746.0, 710.0);
    const LN2_HIGH: f64 = 0.693_147_180_558_298_7;
    const LN2_LOW: f64 = 1.646_594_958_289_708_2e-12;
    let k = (x * LOG2_E + ROUND) - ROUND;
    let rest = exp_m1_taylor((x - k * LN2_HIGH) - k * LN2_LOW);
    // Two factors keep each power of two inside the range of f64.
    let half = k as i64 / 2;
    let power = |n: i64| f64::from_bits(((n + 1023) as u64) << 52);
    (1.0 + rest) * power(half) * power(k as i64 - half)
}

/// `e^x - 1`, accurate near zero.
pub(crate) fn exp_m1_f64(x: f64) -> f64 {
    if x.abs() < 0.35 {
        // Keeps the sign of zero.
        return if x == 0.0 { x } else { exp_m1_taylor(x) };
    }
    exp_f64(x) - 1.0
}

/// Natural logarithm of a positive normal number.
pub(crate) fn ln_f64(x: f64) -> f64 {
    debug_assert!((f64::MIN_POSITIVE..f64::INFINITY).contains(&x));
    // Split x into 2^k m with m near 1, then sum the series of 2 artanh((m - 1) / (m + 1)).
    let offset = x.to_bits().wrapping_sub(FRAC_1_SQRT_2.to_bits());
    let k = offset as i64 >> 52;
    let m = f64::from_bits(x.to_bits().wrapping_sub((k as u64) << 52));
    let s = (m - 1.0) / (m + 1.0);
    let z = s * s;
    let mut sum = 0.0;
    for n in (1..=11).rev() {
        sum = (sum + 1.0 / f64::from(2 * n + 1)) * z;
    }
    2.0 * s * sum + 2.0 * s + k as f64 * LN_2
}

/// Decimal logarithm of a positive normal number.
pub(crate) fn log10_f64(x: f64) -> f64 {
    ln_f64(x) / LN_10
}

/// The functions of [portable](self) and the noise of [math](super) for four numbers at once.
///
/// Every lane has the bits that the scalar function returns for it, on every platform and for
/// every input, including signed zeros, subnormal numbers, infinities and NaN. The lanes do not
/// affect each other, but one lane outside the usual range sends all four through the scalar
/// function, which costs time. The functions use neither `unsafe` nor fused operations.
///
/// ```
/// use symplect3d::glam::Vec4;
/// use symplect3d::math::portable::{exp, simd::exp4};
///
/// let x = [-1.5, 0.0, 2.25, f32::INFINITY];
/// assert_eq!(exp4(Vec4::from_array(x)).to_array(), x.map(exp));
/// ```
// Operators on UVec4 and DVec4 compile to vector instructions, unlike closures over arrays.
// Scalar code repeats here operation by operation. Change both.
pub mod simd {
    use glam::{DVec4, UVec4, Vec2, Vec3, Vec4};

    use super::*;
    use crate::math::{fbm, rotate_octave2, shift_octave3, value_noise2, value_noise3};

    #[inline]
    fn to_bits(x: Vec4) -> UVec4 {
        UVec4::from_array(x.to_array().map(f32::to_bits))
    }

    #[inline]
    fn from_bits(bits: UVec4) -> Vec4 {
        Vec4::from_array(bits.to_array().map(f32::from_bits))
    }

    /// Calls a scalar function for each lane.
    #[cold]
    fn each(x: Vec4, f: impl Fn(f32) -> f32) -> Vec4 {
        Vec4::from_array(x.to_array().map(f))
    }

    /// Whether [quadrant] accepts every lane.
    #[inline]
    fn small_angles(x: Vec4) -> bool {
        const LIMIT: Vec4 = Vec4::splat(120.0);
        x.abs().cmplt(LIMIT).all()
    }

    /// Quarter turns in the low bits, and sine and cosine of what remains of `x`, from
    /// [quadrant] and [sine].
    #[inline]
    fn reduced_sin_cos(x: Vec4) -> (UVec4, Vec4, Vec4) {
        let x = x.as_dvec4();
        let shifted = x * FRAC_2_PI + ROUND;
        let turns = shifted - ROUND;
        let rest = x - turns * FRAC_PI_2;
        let x2 = rest * rest;
        let sin = {
            let x3 = rest * x2;
            let high = 0.008_332_178_146_138_854 + x2 * -0.000_195_172_989_813_857_25;
            (rest + x3 * -0.166_666_549_437_010_84) + x3 * x2 * high
        };
        let cos = {
            let x4 = x2 * x2;
            let high = -0.001_388_676_379_437_604 + x2 * 2.439_045_070_356_454_2e-5;
            let low = 1.0 + x2 * -0.499_999_997_251_082_24;
            (low + x4 * 0.041_666_623_324_344_516) + x4 * x2 * high
        };
        let turns = UVec4::from_array(shifted.to_array().map(|v| v.to_bits() as u32));
        (turns, sin.as_vec4(), cos.as_vec4())
    }

    /// The end of [sine]: `even` after an even number of quarter turns and `odd` after an odd
    /// one, negated in the second half of a turn.
    #[inline]
    fn turned(turns: UVec4, even: Vec4, odd: Vec4) -> Vec4 {
        let first = from_bits((turns & 1_u32) << 30_u32).cmpeq(Vec4::ZERO);
        let sign = from_bits(((turns & 2_u32) << 30_u32) | 1.0_f32.to_bits());
        Vec4::select(first, even, odd) * sign
    }

    /// The sine from [reduced_sin_cos], but tiny angles are their own sine.
    #[inline]
    fn turned_sin(x: Vec4, turns: UVec4, sin: Vec4, cos: Vec4) -> Vec4 {
        const TINY: Vec4 = Vec4::splat(1.0 / 4096.0);
        Vec4::select(x.abs().cmplt(TINY), x, turned(turns, sin, cos))
    }

    /// [sin] in four lanes.
    #[inline]
    pub fn sin4(x: Vec4) -> Vec4 {
        if !small_angles(x) {
            return each(x, sin);
        }
        let (turns, sin, cos) = reduced_sin_cos(x);
        turned_sin(x, turns, sin, cos)
    }

    /// [cos] in four lanes.
    #[inline]
    pub fn cos4(x: Vec4) -> Vec4 {
        if !small_angles(x) {
            return each(x, cos);
        }
        let (turns, sin, cos) = reduced_sin_cos(x);
        turned(turns.wrapping_add(UVec4::ONE), sin, cos)
    }

    /// [sin4] and [cos4] of the same angles, for little more than the cost of one.
    #[inline]
    pub fn sin_cos4(x: Vec4) -> (Vec4, Vec4) {
        if !small_angles(x) {
            return (each(x, sin), each(x, cos));
        }
        let (turns, sin, cos) = reduced_sin_cos(x);
        (
            turned_sin(x, turns, sin, cos),
            turned(turns.wrapping_add(UVec4::ONE), sin, cos),
        )
    }

    /// [exp2_split] with `k` in the low bits of `shifted`.
    #[inline]
    pub(super) fn exp2_split4(shifted: DVec4, r: DVec4, [a, b, c]: [f64; 3]) -> DVec4 {
        let scale = |k: u64| f64::from_bits(EXP2[(k % 32) as usize].wrapping_add(k << 47));
        let scale = DVec4::from_array(shifted.to_array().map(|k| scale(k.to_bits())));
        ((a * r + b) * (r * r) + (c * r + 1.0)) * scale
    }

    /// [exp] in four lanes.
    #[inline]
    pub fn exp4(x: Vec4) -> Vec4 {
        const LIMIT: Vec4 = Vec4::splat(150.0);
        if !x.abs().cmplt(LIMIT).all() {
            return each(x, exp);
        }
        let z = 32.0 * LOG2_E * x.as_dvec4();
        let k = z + ROUND;
        exp2_split4(k, z - (k - ROUND), EXP_TERMS).as_vec4()
    }

    /// Whether every lane is a positive normal number.
    #[inline]
    fn positive_normal(x: Vec4) -> bool {
        const LEAST: Vec4 = Vec4::splat(f32::MIN_POSITIVE);
        (x.cmpge(LEAST) & x.cmplt(Vec4::INFINITY)).all()
    }

    /// [log2] of positive normal numbers.
    #[inline]
    pub(super) fn log2x4(x: Vec4) -> DVec4 {
        let bits = to_bits(x);
        let offset = bits.wrapping_sub(UVec4::splat(0x3f33_0000));
        let exponent = offset & 0xff80_0000_u32;
        let [p, q, r, s] = ((offset >> 19_u32) & 15_u32)
            .to_array()
            .map(|i| LOG2[i as usize % 16]);
        let inverse = DVec4::new(p.0, q.0, r.0, s.0);
        let log = DVec4::new(p.1, q.1, r.1, s.1);
        let r = from_bits(bits.wrapping_sub(exponent)).as_dvec4() * inverse - 1.0;
        let r2 = r * r;
        let high = 0.288_457_581_109_214 * r + -0.360_926_062_297_131_64;
        let mid = 0.480_898_481_472_577 * r + -0.721_347_467_500_629_1;
        let whole = (exponent.as_ivec4() >> 23_i32).as_dvec4();
        let low = 1.442_695_040_877_434_2 * r + (log + whole);
        high * (r2 * r2) + (mid * r2 + low)
    }

    /// [ln] in four lanes.
    #[inline]
    pub fn ln4(x: Vec4) -> Vec4 {
        if !positive_normal(x) {
            return each(x, ln);
        }
        (log2x4(x) * LN_2).as_vec4()
    }

    /// [powf] in four lanes.
    #[inline]
    pub fn powf4(x: Vec4, y: Vec4) -> Vec4 {
        if positive_normal(x) && y.is_finite() {
            let power = y.as_dvec4() * log2x4(x);
            // Elsewhere exp2 returns zero or infinity.
            if (power.cmplt(DVec4::splat(128.0)) & power.cmpgt(DVec4::splat(-150.0))).all() {
                let k = power + ROUND / 32.0;
                return exp2_split4(k, power - (k - ROUND / 32.0), EXP2_TERMS).as_vec4();
            }
        }
        powf_each(x, y)
    }

    #[cold]
    fn powf_each(x: Vec4, y: Vec4) -> Vec4 {
        let (x, y) = (x.to_array(), y.to_array());
        Vec4::from_array(std::array::from_fn(|i| powf(x[i], y[i])))
    }

    /// Factors of the coordinates in [hash2](crate::math::hash2) and
    /// [hash3](crate::math::hash3).
    const PRIMES: [u32; 3] = [374_761_393, 668_265_263, 2_147_483_647];

    #[inline]
    fn hash_lanes(x: UVec4) -> UVec4 {
        let x = x
            .wrapping_mul(UVec4::splat(747_796_405))
            .wrapping_add(UVec4::splat(2_891_336_453));
        let shift = (x >> 28_u32).wrapping_add(UVec4::splat(4));
        let word = ((x >> shift) ^ x).wrapping_mul(UVec4::splat(277_803_737));
        (word >> 22_u32) ^ word
    }

    /// [hash_u32](crate::math::hash_u32) in four lanes.
    #[inline]
    pub fn hash_u32x4(x: [u32; 4]) -> [u32; 4] {
        hash_lanes(UVec4::from_array(x)).to_array()
    }

    /// The end of [hash2](crate::math::hash2) and [hash3](crate::math::hash3).
    #[inline]
    fn unit(x: UVec4) -> Vec4 {
        // Below 2^24 both the conversion and the product are exact.
        (hash_lanes(x) & 0x00ff_ffff_u32).as_ivec4().as_vec4() * (1.0 / 16_777_216.0)
    }

    /// The products of [PRIMES] with the coordinates of the low and the high sides of cells.
    #[inline]
    fn sides<const N: usize>(cell: [UVec4; N]) -> [[UVec4; 2]; N] {
        std::array::from_fn(|axis| {
            let prime = UVec4::splat(PRIMES[axis]);
            let low = cell[axis].wrapping_mul(prime);
            [low, low.wrapping_add(prime)]
        })
    }

    /// Lattice values at the corners of four 2D cells, in x-first order.
    #[inline]
    pub(crate) fn corners2x4(cell: [UVec4; 2]) -> [Vec4; 4] {
        let [[ix, jx], [iy, jy]] = sides(cell);
        [unit(ix ^ iy), unit(jx ^ iy), unit(ix ^ jy), unit(jx ^ jy)]
    }

    /// Lattice values at the corners of four 3D cells, in x-first order.
    #[inline]
    pub(crate) fn corners3x4(cell: [UVec4; 3]) -> [Vec4; 8] {
        let [[ix, jx], [iy, jy], [iz, jz]] = sides(cell);
        let [a, b, c, d] = [iy ^ iz, jy ^ iz, iy ^ jz, jy ^ jz];
        [
            unit(ix ^ a),
            unit(jx ^ a),
            unit(ix ^ b),
            unit(jx ^ b),
            unit(ix ^ c),
            unit(jx ^ c),
            unit(ix ^ d),
            unit(jx ^ d),
        ]
    }

    /// Whether [split_cells] accepts every coordinate.
    #[inline]
    fn near_origin<const N: usize>(p: [Vec4; N]) -> bool {
        const LIMIT: Vec4 = Vec4::splat(4_194_304.0);
        let mut near = Vec4::ZERO.cmplt(LIMIT);
        for axis in p {
            near &= axis.abs().cmplt(LIMIT);
        }
        near.all()
    }

    /// The lattice cells of coordinates below 2^22 in magnitude and the smoothed offsets
    /// inside.
    #[inline]
    fn split_cells(x: Vec4) -> (UVec4, Vec4) {
        // Between 2^23 and 2^24 an f32 holds an integer in its low bits.
        const BIAS: f32 = 12_582_912.0;
        let cell = x.floor();
        let f = x - cell;
        let index = to_bits(cell + BIAS).wrapping_sub(UVec4::splat(BIAS.to_bits()));
        (index, f * f * (3.0 - 2.0 * f))
    }

    #[inline]
    fn lerp(a: Vec4, b: Vec4, t: Vec4) -> Vec4 {
        a + (b - a) * t
    }

    /// [value_noise2] at four points, given by their X and Y coordinates.
    #[inline]
    pub fn value_noise2x4(x: Vec4, y: Vec4) -> Vec4 {
        if !near_origin([x, y]) {
            return value_noise2_each(x, y);
        }
        let [(ix, ux), (iy, uy)] = [x, y].map(split_cells);
        let [a, b, c, d] = corners2x4([ix, iy]);
        lerp(lerp(a, b, ux), lerp(c, d, ux), uy)
    }

    #[cold]
    fn value_noise2_each(x: Vec4, y: Vec4) -> Vec4 {
        let (x, y) = (x.to_array(), y.to_array());
        Vec4::from_array(std::array::from_fn(|i| value_noise2(Vec2::new(x[i], y[i]))))
    }

    /// [value_noise3] at four points, given by their X, Y and Z coordinates.
    #[inline]
    pub fn value_noise3x4(x: Vec4, y: Vec4, z: Vec4) -> Vec4 {
        if !near_origin([x, y, z]) {
            return value_noise3_each(x, y, z);
        }
        let [(ix, ux), (iy, uy), (iz, uz)] = [x, y, z].map(split_cells);
        let [a, b, c, d, e, f, g, h] = corners3x4([ix, iy, iz]);
        let near = lerp(lerp(a, b, ux), lerp(c, d, ux), uy);
        let far = lerp(lerp(e, f, ux), lerp(g, h, ux), uy);
        lerp(near, far, uz)
    }

    #[cold]
    fn value_noise3_each(x: Vec4, y: Vec4, z: Vec4) -> Vec4 {
        let (x, y, z) = (x.to_array(), y.to_array(), z.to_array());
        let noise = |i| value_noise3(Vec3::new(x[i], y[i], z[i]));
        Vec4::from_array(std::array::from_fn(noise))
    }

    /// [fbm2](crate::math::fbm2) at four points, given by their X and Y coordinates. They may
    /// lie anywhere, because no lattice cell is kept for the next call.
    #[inline]
    pub fn fbm2x4(x: Vec4, y: Vec4, octaves: u32) -> Vec4 {
        let noise = |_, &[x, y]: &[Vec4; 2]| value_noise2x4(x, y);
        fbm([x, y], octaves as usize, noise, rotate_octave2)
    }

    /// [fbm3](crate::math::fbm3) at four points, given by their X, Y and Z coordinates. They
    /// may lie anywhere, because no lattice cell is kept for the next call.
    #[inline]
    pub fn fbm3x4(x: Vec4, y: Vec4, z: Vec4, octaves: u32) -> Vec4 {
        let noise = |_, &[x, y, z]: &[Vec4; 3]| value_noise3x4(x, y, z);
        fbm([x, y, z], octaves as usize, noise, shift_octave3)
    }
}

#[cfg(test)]
mod tests {
    use glam::{DVec4, Vec4};

    use super::simd::*;
    use super::*;

    /// Name, function, reference and largest error in ULP.
    type Unary = (&'static str, fn(f32) -> f32, fn(f64) -> f64, f64);

    const UNARY: [Unary; 5] = [
        ("sin", sin, f64::sin, 0.57),
        ("cos", cos, f64::cos, 0.57),
        ("tan", tan, f64::tan, 0.52),
        ("exp", exp, f64::exp, 0.51),
        ("ln", ln, f64::ln, 0.6),
    ];

    /// Every 65,537th bit pattern, so all exponents, both signs, infinities and NaN occur.
    fn sweep() -> impl Iterator<Item = f32> {
        (0..=u32::MAX).step_by(65_537).map(f32::from_bits)
    }

    #[cfg(feature = "wgpu")]
    #[test]
    fn whole_turns_do_not_change_a_sine() {
        for x in sweep().chain([1e8, -1e8, 0.0, 119.9, -119.9, f32::MAX]) {
            let rest = within_a_turn(x);
            if !x.is_finite() {
                assert!(rest.is_nan());
                continue;
            }
            assert!((-0.79..5.5).contains(&rest), "{x}: {rest}");
            // The rounding of the rest moves both by at most half an ULP of 4.
            assert!((sin(rest) - sin(x)).abs() < 5e-7, "{x}: {rest}");
            assert!((cos(rest) - cos(x)).abs() < 5e-7, "{x}: {rest}");
        }
    }

    /// Pairs whose powers mostly stay finite, then pairs of arbitrary bits.
    fn pairs() -> impl Iterator<Item = (f32, f32)> {
        let word = |i, salt| crate::math::hash_u32(crate::math::hash_u32(i) ^ salt);
        let near = move |i| {
            let x = f32::from_bits(0x3c00_0000 + (word(i, 1) >> 5));
            (x, (word(i, 2) as f32 / 2.0_f32.powi(31) - 1.0) * 14.0)
        };
        let any = move |i| (f32::from_bits(word(i, 3)), f32::from_bits(word(i, 4)));
        (0..40_000).map(near).chain((0..40_000).map(any))
    }

    /// Distance from the exact result in units of the last place of an f32.
    fn error(result: f32, exact: f64) -> f64 {
        let magnitude = (exact.abs() as f32).max(f32::MIN_POSITIVE);
        let power_of_two = f32::from_bits(magnitude.to_bits() & 0x7f80_0000);
        let ulp = f64::from(power_of_two) * f64::from(f32::EPSILON);
        (f64::from(result) - exact).abs() / ulp
    }

    #[test]
    fn every_platform_returns_the_same_bits() {
        let checksum = |results: &mut dyn Iterator<Item = f32>| {
            results.fold(0xcbf2_9ce4_8422_2325_u64, |hash, value| {
                (hash ^ u64::from(value.to_bits())).wrapping_mul(0x0100_0000_01b3)
            })
        };
        let [sine, cosine, tangent, power_of_e, logarithm] =
            UNARY.map(|(_, f, ..)| checksum(&mut sweep().map(f)));
        let power = checksum(&mut pairs().map(|(x, y)| powf(x, y)));
        // Kernels round the f64 results to f32, but their last bits must agree as well.
        let wide = checksum(&mut (-3000..3000).flat_map(|i| {
            let x = f64::from(i) / 64.0;
            let positive = x * x + 0.01;
            [
                exp_f64(x),
                exp_m1_f64(x),
                ln_f64(positive),
                log10_f64(positive),
            ]
            .map(|value| f32::from_bits(value.to_bits() as u32))
        }));
        let sums = [sine, cosine, tangent, power_of_e, power, wide, logarithm];
        let expected = [
            0xda06_65bd_831a_5548,
            0xff86_097f_3a12_5874,
            0x0117_b118_7f00_ad58,
            0xb7b7_653c_7508_e5fc,
            0xc5ec_9bed_42b5_faf4,
            0x864d_e1fb_d4f5_14f4,
            0x8892_b8ba_72ff_b8b6,
        ];
        assert_eq!(sums, expected, "{sums:#x?}");
    }

    #[test]
    fn results_are_accurate() {
        for (name, f, exact, bound) in UNARY {
            for x in sweep().filter(|x| x.is_finite()) {
                let exact = exact(f64::from(x));
                if exact.abs() < f64::from(f32::MAX) {
                    let error = error(f(x), exact);
                    assert!(error < bound, "{name}({x:e}) is off by {error} ULP");
                }
            }
        }
        for (x, y) in pairs() {
            let exact = f64::from(x).powf(f64::from(y));
            if exact.abs() < f64::from(f32::MAX) {
                let error = error(powf(x, y), exact);
                assert!(error < 0.83, "powf({x:e}, {y:e}) is off by {error} ULP");
            }
        }
        for i in -40_000..40_000 {
            let x = f64::from(i) / 57.0;
            for (ours, exact, bound) in [
                (exp_f64(x), x.exp(), 2.0),
                (exp_m1_f64(x), x.exp_m1(), 5.0),
                (ln_f64(1.0 + x.abs()), (1.0 + x.abs()).ln(), 4.0),
                (log10_f64(1.0 + x.abs()), (1.0 + x.abs()).log10(), 5.0),
            ] {
                assert!(
                    (ours - exact).abs() <= bound * f64::EPSILON * exact.abs(),
                    "{x}"
                );
            }
        }
    }

    #[test]
    fn special_values_follow_the_standard_library() {
        // Equal bits, except that every NaN is the canonical one. The reference is computed
        // in f64 and rounded once, because the f32 functions of some C libraries round
        // powf(16777215.0, 1.5) the wrong way.
        let agree = |ours: f32, std: f64| {
            let std = if std.is_nan() { f32::NAN } else { std as f32 };
            ours.to_bits() == std.to_bits()
        };
        let tiny = f32::from_bits(1);
        let mut values = vec![
            0.0,
            tiny,
            f32::MIN_POSITIVE,
            0.5,
            1.0,
            1.5,
            2.0,
            3.0,
            88.8,
            104.0,
        ];
        values.extend([
            8_388_607.0,
            16_777_215.0,
            16_777_216.0,
            f32::MAX,
            f32::INFINITY,
        ]);
        values.push(f32::NAN);
        values.extend(values.clone().iter().map(|x| -x));
        assert_eq!(powf(16_777_215.0, 1.5).to_bits(), 0x517f_ffff);
        for &x in &values {
            let wide = f64::from(x);
            for (name, ours, std) in [
                ("sin", sin(x), wide.sin()),
                ("cos", cos(x), wide.cos()),
                ("exp", exp(x), wide.exp()),
                ("ln", ln(x), wide.ln()),
            ] {
                assert!(agree(ours, std), "{name}({x:e}) = {ours:e}, not {std:e}");
            }
            for &y in &values {
                let (ours, std) = (powf(x, y), wide.powf(f64::from(y)));
                assert!(
                    agree(ours, std),
                    "powf({x:e}, {y:e}) = {ours:e}, not {std:e}"
                );
            }
        }
        assert_eq!(tan(-0.0).to_bits(), (-0.0_f32).to_bits());
        assert!(tan(f32::INFINITY).is_nan() && tan(f32::NAN).is_nan());
        assert_eq!(exp_f64(f64::NEG_INFINITY), 0.0);
        assert_eq!(exp_f64(f64::INFINITY), f64::INFINITY);
        assert_eq!(exp_m1_f64(f64::NEG_INFINITY), -1.0);
        assert!(exp_f64(f64::NAN).is_nan() && exp_m1_f64(f64::NAN).is_nan());
        assert_eq!(exp_m1_f64(-0.0).to_bits(), (-0.0_f64).to_bits());
    }

    #[track_caller]
    fn same_bits(name: &str, input: &[[f32; 4]], lanes: Vec4, single: [f32; 4]) {
        let lanes = lanes.to_array();
        assert!(
            lanes.map(f32::to_bits) == single.map(f32::to_bits),
            "{name}{input:?} = {lanes:?}, not {single:?}"
        );
    }

    /// Compares every function of one number in lanes with the scalar one.
    fn check_unary(x: [f32; 4]) {
        let lanes = Vec4::from_array(x);
        let (sines, cosines) = (x.map(sin), x.map(cos));
        same_bits("sin4", &[x], sin4(lanes), sines);
        same_bits("cos4", &[x], cos4(lanes), cosines);
        let both = sin_cos4(lanes);
        same_bits("sin_cos4", &[x], both.0, sines);
        same_bits("sin_cos4", &[x], both.1, cosines);
        same_bits("exp4", &[x], exp4(lanes), x.map(exp));
        same_bits("ln4", &[x], ln4(lanes), x.map(ln));
    }

    fn check_powf(x: [f32; 4], y: [f32; 4]) {
        let single = std::array::from_fn(|i| powf(x[i], y[i]));
        let lanes = powf4(Vec4::from_array(x), Vec4::from_array(y));
        same_bits("powf4", &[x, y], lanes, single);
    }

    /// Four random words for each `i`.
    fn words(i: u32) -> [u32; 4] {
        hash_u32x4([i, !i, i ^ 0x5bd1_e995, i.wrapping_mul(9)])
    }

    /// Four random numbers from `low` to `high`.
    fn uniform(i: u32, low: f32, high: f32) -> [f32; 4] {
        words(i).map(|w| low + (high - low) * (w as f32 / 2.0_f32.powi(32)))
    }

    /// Numbers at which some function changes its path, with their neighbors and negatives.
    fn edges() -> Vec<f32> {
        let mut edges = vec![
            1.0 / 4096.0,
            0.5,
            std::f32::consts::FRAC_PI_4,
            1.0,
            2.0,
            88.72284,
            103.97208,
            // The path of the sine for small numbers would round these the other way.
            120.0,
            128.8053,
            226.32365,
            235.6221,
            150.0,
            1e10,
            f32::MIN_POSITIVE,
            f32::MIN_POSITIVE / 2.0,
            f32::MAX,
        ];
        let bits: Vec<u32> = edges.iter().map(|x| x.to_bits()).collect();
        edges.extend(bits.iter().flat_map(|b| [b - 1, b + 1]).map(f32::from_bits));
        // Where the logarithm changes its interval.
        edges.extend((0..=16).map(|i| f32::from_bits(0x3f33_0000 + (i << 19))));
        edges.extend([0.0, f32::from_bits(1), f32::INFINITY, f32::NAN]);
        edges.push(f32::from_bits(0x7fa0_0001));
        let negative: Vec<f32> = edges.iter().map(|x| -x).collect();
        edges.extend(negative);
        edges
    }

    #[test]
    fn lanes_have_the_bits_of_the_scalar_functions() {
        // All signs and exponents. The lanes share an exponent, so that every one of them
        // reaches the vector path where there is one. Two million numbers.
        for (i, bits) in (0..=u32::MAX).step_by(8_191).enumerate() {
            let [a, b, c, _] = words(i as u32).map(|w| w & 0x007f_ffff);
            let sign = if i % 2 == 0 { 0 } else { 1 << 31 };
            check_unary([bits, bits ^ a ^ sign, bits ^ b, bits ^ c ^ sign].map(f32::from_bits));
            check_unary([bits ^ a, bits ^ b, bits ^ c, bits].map(f32::from_bits));
        }
        // The usual ranges in more detail, and unrelated bits in every lane.
        for i in 0..250_000 {
            check_unary(uniform(i, -125.0, 125.0));
            check_unary(uniform(i, 0.0, 4.0));
            check_unary(words(i).map(f32::from_bits));
        }
        for x in edges() {
            for lane in 0..4 {
                let mut lanes = [0.3, 2.0, 4.0, 119.9];
                lanes[lane] = x;
                check_unary(lanes);
                check_unary(lanes.map(|x| -x));
            }
            check_unary([x; 4]);
        }
    }

    #[test]
    fn power_lanes_have_the_bits_of_the_scalar_power() {
        for i in 0..500_000 {
            // Most results are finite, and most groups stay on the vector path.
            let x = words(i).map(|w| f32::from_bits(0x3c00_0000 + (w >> 5)));
            check_powf(x, uniform(!i, -14.0, 14.0));
            if i % 4 == 0 {
                // Results around the largest number and in the subnormal range.
                check_powf(uniform(i, 1.9, 2.1), uniform(!i, 120.0, 130.0));
                check_powf(uniform(i, 1.9, 2.1), uniform(!i, -152.0, -124.0));
                check_powf(words(i).map(f32::from_bits), words(!i).map(f32::from_bits));
            }
        }
        let mut edges = edges();
        for power in [128.0_f32, 150.0, 149.0, 126.0, 3.0] {
            let near = [-1, 0, 1].map(|d| f32::from_bits(power.to_bits().wrapping_add_signed(d)));
            edges.extend(near.into_iter().chain(near.map(|x| -x)));
        }
        for (i, &x) in edges.iter().enumerate() {
            for (j, &y) in edges.iter().enumerate() {
                let (mut xs, mut ys) = ([0.3, 2.0, 1.0, 7.5], [2.2, -3.0, 0.0, 1.5]);
                xs[(i + j) % 4] = x;
                ys[(i + j) % 4] = y;
                check_powf(xs, ys);
                check_powf([x; 4], [y; 4]);
            }
        }
    }

    /// No test can cover all pairs, and rounding to f32 hides most errors in the last bits.
    /// But [powf] and its lanes only multiply between these two halves.
    #[test]
    fn both_halves_of_the_power_agree_in_every_bit_of_an_f64() {
        let same = |lanes: DVec4, single: [f64; 4]| {
            lanes.to_array().map(f64::to_bits) == single.map(f64::to_bits)
        };
        for i in 0..500_000 {
            let normal = f32::INFINITY.to_bits() - f32::MIN_POSITIVE.to_bits();
            let x = words(i).map(|w| f32::from_bits(f32::MIN_POSITIVE.to_bits() + w % normal));
            let logarithms = x.map(|x| log2(x.to_bits()));
            assert!(same(log2x4(Vec4::from_array(x)), logarithms), "{x:?}");

            let r = uniform(i, -1.0 / 64.0, 1.0 / 64.0).map(f64::from);
            let k = words(!i).map(|w| ROUND + f64::from(w % 8_000) - 4_000.0);
            let single = std::array::from_fn(|i| exp2_split(k[i].to_bits(), r[i], EXP2_TERMS));
            let lanes = exp2_split4(DVec4::from_array(k), DVec4::from_array(r), EXP2_TERMS);
            assert!(same(lanes, single), "{k:?} {r:?}");
        }
    }

    /// Every number there is. A minute or so in a release build:
    /// `cargo test --release --lib every_number -- --ignored`
    #[test]
    #[ignore = "covers all 2^32 numbers"]
    fn lanes_have_the_bits_of_the_scalar_functions_for_every_number() {
        use rayon::prelude::*;
        (0..1_u32 << 16).into_par_iter().for_each(|high| {
            for low in (0..1 << 16).step_by(4) {
                let bits = (high << 16) | low;
                check_unary([0, 1, 2, 3].map(|i| f32::from_bits(bits | i)));
            }
        });
    }

    #[test]
    fn noise_lanes_have_the_bits_of_the_scalar_noise() {
        use crate::math::{fbm2, fbm3, hash_u32, value_noise2, value_noise3};
        use glam::{Vec2, Vec3};

        let check = |x: [f32; 4], y: [f32; 4], z: [f32; 4], octaves: &[u32]| {
            let [a, b, c] = [x, y, z].map(Vec4::from_array);
            let flat = |f: &dyn Fn(Vec2) -> f32| [0, 1, 2, 3].map(|i| f(Vec2::new(x[i], y[i])));
            let solid =
                |f: &dyn Fn(Vec3) -> f32| [0, 1, 2, 3].map(|i| f(Vec3::new(x[i], y[i], z[i])));
            same_bits(
                "value_noise2x4",
                &[x, y],
                value_noise2x4(a, b),
                flat(&value_noise2),
            );
            same_bits(
                "value_noise3x4",
                &[x, y, z],
                value_noise3x4(a, b, c),
                solid(&value_noise3),
            );
            for &n in octaves {
                same_bits("fbm2x4", &[x, y], fbm2x4(a, b, n), flat(&|p| fbm2(p, n)));
                same_bits(
                    "fbm3x4",
                    &[x, y, z],
                    fbm3x4(a, b, c, n),
                    solid(&|p| fbm3(p, n)),
                );
            }
        };
        for i in 0..100_000 {
            assert_eq!(hash_u32x4(words(i)), words(i).map(hash_u32));
            // Around the origin, around the limit of the vector path and beyond it.
            let reach = [3.0, 1e3, 4.3e6, 5e9][i as usize % 4];
            let axis = |salt: u32| uniform(i ^ (salt << 24), -reach, reach);
            check(axis(1), axis(2), axis(3), &[2]);
        }
        let mut edges = vec![
            0.0,
            f32::from_bits(1),
            1e-10,
            0.25,
            1.0,
            7.0,
            1e30,
            f32::MAX,
        ];
        for power in [20, 21, 22, 23, 24, 31, 32] {
            let bits = 2.0_f32.powi(power).to_bits();
            edges.extend([bits - 1, bits, bits + 1].map(f32::from_bits));
        }
        edges.extend([f32::INFINITY, f32::NAN]);
        let negative: Vec<f32> = edges.iter().map(|x| -x).collect();
        edges.extend(negative);
        for &edge in &edges {
            for lane in 0..4 {
                for axis in 0..3 {
                    let mut p = [
                        [0.3, -1.7, 40.2, -9.0],
                        [5.5, 0.0, -3.1, 8.8],
                        [-0.4, 2.2, 6.0, 1.9],
                    ];
                    p[axis][lane] = edge;
                    let [x, y, z] = p;
                    // No octaves, and more than an f32 can weigh.
                    check(x, y, z, &[0, 1, 2, 4, 7, 200]);
                }
            }
        }
    }
}
