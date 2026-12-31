// Addition and multiplication on native f32, with the bits of exact.wgsl. Needs real.wgsl.
//
// A driver may flush subnormals, assume that nothing overflows, and fuse or reorder
// operations. So every result passes through an XOR with a word that is zero at run time.
// No compiler can know that, which keeps operations apart. Results that flushing or
// overflow could affect make the item doubtful, and it runs again with exact.wgsl. What
// remains is the rounding of ordinary results, which src/gpu.rs checks on every device.
//
// WGSL also leaves the result of an operation that overflows, or that takes an infinity or
// NaN, open (section 15.7.2). So operands that could do so are replaced by zeros before
// the operation, and the item is doubtful.

// Magnitudes from 2^-100 up to 2^127. A flushed subnormal operand is too small to change
// a sum in this range, and it turns a product into zero.
const TRUSTED = 0x0d800000u;
const TRUSTED_SPAN = 0x71800000u;
// No sum of two magnitudes below 2^127 overflows, and no product whose biased exponents
// add up to less than this.
const ADD_LIMIT = 0x7f000000u;
const MUL_LIMIT = 380u;

// Marks the item unless the result is certain or `known` from the operands alone.
fn vouch(bits: u32, known: bool, largest: u32) {
    let trusted = (bits & ~SIGN) - TRUSTED < TRUSTED_SPAN;
    doubtful |= !(trusted | known) | (largest >= INF);
}

fn add(a: real, b: real) -> real {
    let largest = max(a & ~SIGN, b & ~SIGN);
    let huge = largest >= ADD_LIMIT;
    let x = bitcast<f32>(select(a, 0u, huge));
    let y = bitcast<f32>(select(b, 0u, huge));
    let bits = bitcast<u32>(x + y) ^ runtime_zero;
    // x - x is +0, and only -0 plus -0 is -0.
    let zero = ((a ^ b) == SIGN) | (largest == 0u);
    vouch(bits, zero, largest);
    return select(bits, a & b & SIGN, zero);
}

fn mul(a: real, b: real) -> real {
    let aa = a & ~SIGN;
    let ab = b & ~SIGN;
    let largest = max(aa, ab);
    let huge = (largest >= INF) | ((aa >> 23u) + (ab >> 23u) >= MUL_LIMIT);
    let x = bitcast<f32>(select(a, 0u, huge));
    let y = bitcast<f32>(select(b, 0u, huge));
    let bits = bitcast<u32>(x * y) ^ runtime_zero;
    let zero = min(aa, ab) == 0u;
    vouch(bits, zero, largest);
    return select(bits, (a ^ b) & SIGN, zero);
}
