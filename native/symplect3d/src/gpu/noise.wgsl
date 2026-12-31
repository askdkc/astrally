// The value noise and fBM of src/math.rs, bit for bit. Needs real.wgsl with exact.wgsl or
// native.wgsl.

fn hash_u32(seed: u32) -> u32 {
    let x = seed * 747796405u + 2891336453u;
    let word = ((x >> ((x >> 28u) + 4u)) ^ x) * 277803737u;
    return (word >> 22u) ^ word;
}

// The hashed fraction and the small cell index each fit in 24 bits. Their
// scales (-24 and 0) keep nonzero results normal, so no rounding is needed.
fn from_u24(n: u32, scale: i32) -> real {
    let zeros = countLeadingZeros(n);
    let bits = (u32(157 - i32(zeros) + scale) << 23u) + (n << (zeros - 8u));
    return select(0u, bits, n != 0u);
}

fn hash3(cell: vec3<i32>) -> real {
    let c = vec3<u32>(cell);
    let h = hash_u32((c.x * 374761393u) ^ (c.y * 668265263u) ^ (c.z * 2147483647u));
    return from_u24(h & 0x00ffffffu, -24);
}

struct Split {
    cell: i32,
    offset: real,
}

// The floor of a finite value and the distance above it.
fn split_cell(x: real) -> Split {
    let magnitude = x & ~SIGN;
    let negative = x >= SIGN;
    let e = magnitude >> 23u;
    let m = (magnitude & (HIDDEN - 1u)) | HIDDEN;
    if e >= 150u {
        // From 2^23 upward every value is an integer. Saturate beyond i32.
        if e >= 158u {
            return Split(select(0x7fffffff, i32(SIGN), negative), 0u);
        }
        let n = i32(m << (e - 150u));
        return Split(select(n, -n, negative), 0u);
    }
    var n = 0u;
    var fraction = magnitude != 0u;
    if e >= 127u {
        n = m >> (150u - e);
        fraction = (m & ((1u << (150u - e)) - 1u)) != 0u;
    }
    // Round negative values away from zero, then subtract the floor.
    let up = n + u32(negative && fraction);
    let floor_bits = from_u24(up, 0) | (x & SIGN);
    return Split(select(i32(up), -i32(up), negative), sub(x, select(floor_bits, 0u, up == 0u)));
}

fn lerp(a: real, b: real, t: real) -> real {
    return add(a, mul(sub(b, a), t));
}

fn value_noise3(p: real3) -> real {
    if !is_finite3(p) {
        return 0u;
    }
    let x = split_cell(p.x);
    let y = split_cell(p.y);
    let z = split_cell(p.z);
    let f = real3(x.offset, y.offset, z.offset);
    let u = mul3(mul3(f, f), sub3(vec3(0x40400000u), scale3(f, 0x40000000u)));
    let cell = vec3<i32>(x.cell, y.cell, z.cell);
    // Interpolate along x, then y, then z.
    var plane: array<u32, 2>;
    for (var k = 0; k < 2; k++) {
        var row: array<u32, 2>;
        for (var j = 0; j < 2; j++) {
            let corner = cell + vec3<i32>(0, j, k);
            row[j] = lerp(hash3(corner), hash3(corner + vec3<i32>(1, 0, 0)), u.x);
        }
        plane[k] = lerp(row[0], row[1], u.y);
    }
    return lerp(plane[0], plane[1], u.z);
}

fn fbm3(point: real3, octaves: u32) -> real {
    var p = point;
    var sum = 0u;
    var amp = HALF;
    var norm = 0u;
    for (var octave = 0u; octave < octaves; octave++) {
        if amp == 0u {
            break;
        }
        sum = add(sum, mul(amp, value_noise3(p)));
        norm = add(norm, amp);
        if octave + 1u == octaves {
            break;
        }
        // p * 2.03 + (13.7, -7.3, 5.1)
        p = add3(scale3(p, 0x4001eb85u), real3(0x415b3333u, 0xc0e9999au, 0x40a33333u));
        amp = mul(amp, HALF);
    }
    if norm == 0u {
        return 0u;
    }
    return div(sum, norm);
}
