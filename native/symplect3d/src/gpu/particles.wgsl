// ParticleField::step of src/field.rs, bit for bit. Needs noise.wgsl and its arithmetic.
// An item is a position and a velocity. The parameters are the FrozenWind (velocity,
// offset, scale and turbulence), then gravity, drag and the time step.

fn wind(p: real3) -> real3 {
    // -0 leaves the first point unchanged. The others keep the components apart.
    var shifts = array<real3, 3>(
        real3(SIGN, SIGN, SIGN),
        real3(0x4134cccdu, 0x40966666u, 0xc101999au), // 11.3, 4.7, -8.1
        real3(0xc0a66666u, 0x4188cccdu, 0x4059999au), // -5.2, 17.1, 3.4
    );
    let q = sub3(scale3(p, param(6u)), param3(3u));
    var n: array<real, 3>;
    for (var c = 0; c < 3; c++) {
        n[c] = sub(mul(fbm3(add3(q, shifts[c]), 2u), 0x40000000u), ONE);
    }
    let turbulence = real3(n[0], mul(n[1], 0x3eb33333u), n[2]); // 0.35
    return add3(param3(0u), scale3(turbulence, param(7u)));
}

fn kernel(item: u32) {
    let at = item * 6u;
    let p = load3(at);
    let v = load3(at + 3u);
    let dt = param(12u);
    let acceleration = add3(param3(8u), scale3(sub3(wind(p), v), param(11u)));
    let next_v = add3(v, scale3(acceleration, dt));
    let next_p = add3(p, scale3(next_v, dt));
    if retry(item) {
        return;
    }
    if !is_finite3(next_p) || !is_finite3(next_v) {
        fail(item);
        return;
    }
    store3(at, next_p);
    store3(at + 3u, next_v);
}
