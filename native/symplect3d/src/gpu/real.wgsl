// IEEE 754 binary32 arithmetic on raw bits, rounded to nearest, ties to even.
//
// This part serves both exact.wgsl and native.wgsl, which add `add` and `mul`. It uses
// only u32 operations, which have exactly one result on every GPU, and returns the bits
// that Rust computes on the CPU. Every NaN result is 0x7fc00000.

alias real = u32;
alias real3 = vec3<u32>;

const SIGN = 0x80000000u;
const INF = 0x7f800000u;
const NAN = 0x7fc00000u;
const HIDDEN = 0x00800000u;
const ONE = 0x3f800000u;
const HALF = 0x3f000000u;

fn is_finite(a: real) -> bool {
    return (a & INF) != INF;
}

// Shifts right and keeps a trace of the lost bits in bit 0. The shift is below 32.
fn shift_sticky(m: u32, shift: u32) -> u32 {
    let lost = m & ((1u << shift) - 1u);
    return (m >> shift) | u32(lost != 0u);
}

// Rounds a significand with three extra low bits. The exponent is biased and at least
// 1. Only a subnormal at exponent 1 may lack the hidden bit, which bit 26 holds.
fn pack(sign: u32, exponent: u32, m: u32) -> real {
    let rounded = (m + 3u + ((m >> 3u) & 1u)) >> 3u;
    return sign | min(((exponent - 1u) << 23u) + rounded, INF);
}

fn neg(a: real) -> real {
    return select(a ^ SIGN, NAN, (a & ~SIGN) > INF);
}

fn sub(a: real, b: real) -> real {
    return add(a, b ^ SIGN);
}

struct Unpacked {
    exponent: i32,
    m: u32,
}

// Splits a finite nonzero magnitude so that bit 23 of m is set.
fn unpack(magnitude: u32) -> Unpacked {
    let e = magnitude >> 23u;
    let m = magnitude & (HIDDEN - 1u);
    if e == 0u {
        let shift = countLeadingZeros(m) - 8u;
        return Unpacked(1 - i32(shift), m << shift);
    }
    return Unpacked(i32(e), m | HIDDEN);
}

// Rounds a normalized significand with three extra low bits at any exponent.
fn pack_any(sign: u32, exponent: i32, m: u32) -> real {
    if exponent < 1 {
        return pack(sign, 1u, shift_sticky(m, u32(min(1 - exponent, 31))));
    }
    return pack(sign, u32(min(exponent, 255)), m);
}

fn div(a: real, b: real) -> real {
    let sign = (a ^ b) & SIGN;
    let aa = a & ~SIGN;
    let ab = b & ~SIGN;
    if aa > INF || ab > INF || (aa == ab && (aa == 0u || aa == INF)) {
        return NAN;
    }
    if aa == INF || ab == 0u {
        return sign | INF;
    }
    if aa == 0u || ab == INF {
        return sign;
    }
    let x = unpack(aa);
    let y = unpack(ab);
    // Long division. The first quotient bit is 1, then three digits of 8 bits and one
    // of 2 bits follow.
    let small = u32(x.m < y.m);
    var remainder = (x.m << small) - y.m;
    var quotient = 1u;
    for (var i = 0u; i < 4u; i++) {
        let bits = select(8u, 2u, i == 3u);
        let n = remainder << bits;
        let digit = n / y.m;
        remainder = n - digit * y.m;
        quotient = (quotient << bits) | digit;
    }
    let m = quotient | u32(remainder != 0u);
    return pack_any(sign, x.exponent - y.exponent + 127 - i32(small), m);
}

fn square_root(a: real) -> real {
    if (a & ~SIGN) == 0u || a == INF {
        return a;
    }
    // NaN or negative.
    if a > INF {
        return NAN;
    }
    let x = unpack(a);
    let e = x.exponent - 127;
    // Each pair of radicand bits gives one bit of the root, from the top down. The
    // radicand is the significand, doubled for an odd exponent, and then zeros.
    var radicand = x.m << (1u + u32(e & 1));
    var remainder = 0u;
    var root = 0u;
    for (var i = 0; i < 26; i++) {
        remainder = (remainder << 2u) | ((radicand >> 24u) & 3u);
        radicand <<= 2u;
        let trial = (root << 2u) | 1u;
        let fits = remainder >= trial;
        remainder -= select(0u, trial, fits);
        root = (root << 1u) | u32(fits);
    }
    return pack(0u, u32((e >> 1u) + 127), (root << 1u) | u32(remainder != 0u));
}

// Round n * 2^scale once, including when it underflows into the subnormal range.
fn from_u32(n: u32, scale: i32) -> real {
    if n == 0u {
        return 0u;
    }
    let zeros = countLeadingZeros(n);
    // The top bit is at 31 - zeros. Clamp extreme scales before adding the bias:
    // even u32::MAX rounds to zero at -182, and even 1 overflows at 128.
    let exponent = 158 - i32(zeros) + clamp(scale, -182, 128);
    let m = shift_sticky(n << zeros, 5u);
    return pack_any(0u, exponent, m);
}

fn add3(a: real3, b: real3) -> real3 {
    return real3(add(a.x, b.x), add(a.y, b.y), add(a.z, b.z));
}

fn sub3(a: real3, b: real3) -> real3 {
    return add3(a, b ^ vec3(SIGN));
}

fn mul3(a: real3, b: real3) -> real3 {
    return real3(mul(a.x, b.x), mul(a.y, b.y), mul(a.z, b.z));
}

fn scale3(a: real3, s: real) -> real3 {
    return mul3(a, vec3(s));
}

fn is_finite3(a: real3) -> bool {
    return is_finite(a.x) && is_finite(a.y) && is_finite(a.z);
}
