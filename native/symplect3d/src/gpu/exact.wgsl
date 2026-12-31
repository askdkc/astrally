// Addition and multiplication from u32 operations. Needs real.wgsl.
//
// WGSL lets a driver flush subnormals, fuse a product with a sum and choose the
// rounding direction, so native f32 results differ between GPUs. These do not.

fn add(a: real, b: real) -> real {
    let swap = (a & ~SIGN) < (b & ~SIGN);
    let x = select(a, b, swap);
    let y = select(b, a, swap);
    let ax = x & ~SIGN;
    let ay = y & ~SIGN;
    let sign = x & SIGN;
    let opposed = ((x ^ y) & SIGN) != 0u;
    if ax >= INF {
        return select(x, NAN, ax > INF || (opposed && ay == INF));
    }
    let ex = max(ax >> 23u, 1u);
    let ey = max(ay >> 23u, 1u);
    let mx = ((ax & (HIDDEN - 1u)) | select(0u, HIDDEN, ax >= HIDDEN)) << 3u;
    let my = ((ay & (HIDDEN - 1u)) | select(0u, HIDDEN, ay >= HIDDEN)) << 3u;
    let aligned = shift_sticky(my, min(ex - ey, 31u));
    if opposed {
        let m = mx - aligned;
        if m == 0u {
            return 0u;
        }
        let shift = min(countLeadingZeros(m) - 5u, ex - 1u);
        return pack(sign, ex - shift, m << shift);
    }
    let m = mx + aligned;
    let carry = m >> 27u;
    return pack(sign, ex + carry, shift_sticky(m, carry));
}

fn mul(a: real, b: real) -> real {
    let sign = (a ^ b) & SIGN;
    let aa = a & ~SIGN;
    let ab = b & ~SIGN;
    if aa >= INF || ab >= INF {
        return select(sign | INF, NAN, aa > INF || ab > INF || aa == 0u || ab == 0u);
    }
    if aa == 0u || ab == 0u {
        return sign;
    }
    let x = unpack(aa);
    let y = unpack(ab);
    // The 48-bit product from 12-bit halves, as two words of 24 bits.
    let xl = x.m & 0xfffu;
    let xh = x.m >> 12u;
    let yl = y.m & 0xfffu;
    let yh = y.m >> 12u;
    let middle = xh * yl + xl * yh;
    let low = xl * yl + ((middle & 0xfffu) << 12u);
    let high = xh * yh + (middle >> 12u) + (low >> 24u);
    let rest = low & 0xffffffu;
    // Keep 27 bits: the significand, two more bits and a trace of the remainder.
    let long = high >> 23u;
    let shift = 20u + long;
    let m = (high << (4u - long)) | (rest >> shift) | u32((rest & ((1u << shift) - 1u)) != 0u);
    return pack_any(sign, x.exponent + y.exponent - 127 + i32(long), m);
}
