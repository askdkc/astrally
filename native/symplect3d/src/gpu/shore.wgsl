// SnowShoreMacroScene of src/scenes/snow_shore_macro.rs. Needs render.wgsl.

const SNOW = 10.0;
const WET_SAND = 11.0;
const ROCK = 12.0;
const WATER = 13.0;
const BLEND = 0.18;
const NEAR = 0.08;
const FAR = 95.0;

struct Waves {
    direction: vec2<f32>,
    second_direction: vec2<f32>,
    wave_number: f32,
    // Of both sines at this moment: as on the CPU, and without its whole turns.
    phase: vec2<f32>,
    second_phase: vec2<f32>,
    amplitude: f32,
    ripple_offset: vec2<f32>,
    foam_offset: vec2<f32>,
}

var<private> waves: Waves;

fn prepare() {
    let d = vec2(number(SCENE), number(SCENE + 1u));
    waves = Waves(d, vec2(d.x * 0.85 - d.y * 0.52, d.x * 0.52 + d.y * 0.85),
        number(SCENE + 2u), vec2(number(SCENE + 3u), number(SCENE + 4u)),
        vec2(number(SCENE + 5u), number(SCENE + 6u)), number(SCENE + 7u),
        vec2(number(SCENE + 8u), number(SCENE + 9u)), vec2(number(SCENE + 10u), number(SCENE + 11u)));
}

fn contact_shadows() -> bool {
    return param(SCENE + 12u) != 0u;
}

fn ground_height(xz: vec2<f32>) -> f32 {
    var height = -0.11 * xz.x + (fbm2(xz * 0.28, 3u) - 0.5) * 0.38;
    if xz.y > 16.0 {
        height += ramp(16.0, 48.0, xz.y) * fbm2(xz * 0.045 + vec2(4.2, -1.7), 4u) * 11.5;
    }
    return height;
}

// The rounded result of one operation. As in native.wgsl, a word that is zero only at run time
// keeps the compiler from fusing or reordering it with the operations around it.
fn rounded(x: f32) -> f32 {
    return bitcast<f32>(bitcast<u32>(x) ^ runtime_zero);
}

// sin(angle - phase.x) as the CPU rounds it. The rounding of the difference moves the waves
// once the phase is large, so it has to stay. A sine of a large number is imprecise on a GPU,
// so the whole turns are taken out afterwards: adding phase.x back is exact where the phase is
// at least twice the angle, and phase.y then takes its place.
fn wave(angle: f32, phase: vec2<f32>) -> f32 {
    let difference = rounded(rounded(angle) - phase.x);
    return sin(rounded(difference + phase.x) - phase.y);
}

fn first_sine(xz: vec2<f32>) -> f32 {
    return wave(dot(xz, waves.direction) * waves.wave_number, waves.phase);
}

fn swell(xz: vec2<f32>) -> f32 {
    let second = wave(dot(xz, waves.second_direction) * (waves.wave_number * 1.65), waves.second_phase);
    return waves.amplitude * (0.65 * first_sine(xz) + 0.25 * second);
}

fn smooth_union(d1: f32, d2: f32, k: f32) -> f32 {
    let gap = d2 - d1;
    if abs(gap) >= k {
        return min(d1, d2);
    }
    let h = 0.5 + 0.5 * gap / k;
    return mix(d2, d1, h) - k * h * (1.0 - h);
}

fn sample_scene(p: vec3<f32>) -> vec2<f32> {
    let ground = ground_height(p.xz);
    var best = vec2((p.y - ground) * 0.65, select(WET_SAND, SNOW, p.y > 0.22));

    let r1 = length(p - vec3(-1.8, ground + 0.12, 5.2)) - 0.72;
    let r2 = length(p - vec3(-0.7, ground + 0.05, 7.6)) - 0.52;
    if min(r1 - 0.12, r2 - 0.09) - best.x < BLEND {
        let rocks = min(r1 + (fbm2(p.xz * 2.5, 2u) - 0.5) * 0.12,
            r2 + (fbm2(p.xz * 3.1, 2u) - 0.5) * 0.09);
        best = vec2(smooth_union(best.x, rocks, BLEND), select(best.y, ROCK, rocks < best.x + 0.06));
    }

    // Add the swell and then the ripples only where the water can be nearer than the land.
    let size = abs(waves.amplitude);
    let ripples = 0.51 * 0.35 * size;
    if best.x > (p.y - (0.9 * size + ripples)) * 0.75 {
        let height = swell(p.xz);
        if best.x > (p.y - (height + ripples)) * 0.75 {
            let ripple = (fbm2(p.xz * 1.4 - waves.ripple_offset, 3u) - 0.5) * waves.amplitude * 0.35;
            let water = (p.y - (height + ripple)) * 0.75;
            if best.x > water {
                best = vec2(water, WATER);
            }
        }
    }
    return best;
}

fn trace(ray: Ray) -> Hit {
    return sphere_trace(ray, vec2(NEAR, FAR), 1024u, 1.5e-3);
}

fn snow(p: vec3<f32>) -> Material {
    let drift = fbm3(p * 3.5, 3u);
    let sparkle = ramp(0.78, 0.94, fbm3(p * 42.0, 2u));
    return Material(vec3(0.82, 0.86, 0.92) * mix(0.92, 1.04, drift), mix(0.68, 0.25, sparkle), 0.0,
        mix(0.05, 0.14, sparkle));
}

fn wet_sand(p: vec3<f32>, wetness: f32) -> Material {
    let grain = fbm3(p * 18.0, 3u);
    let dry = vec3(0.34, 0.30, 0.25) * mix(0.9, 1.1, grain);
    let wet = vec3(0.11, 0.10, 0.095) * mix(0.92, 1.08, grain);
    return Material(mix(dry, wet, wetness), mix(0.82, 0.10, wetness), 0.0, mix(0.04, 0.09, wetness));
}

fn material_at(surface: u32, p: vec3<f32>, normal: vec3<f32>) -> Material {
    switch surface {
        case 10u: {
            return snow(p);
        }
        case 11u: {
            return wet_sand(p, 1.0 - ramp(-0.05, 0.35, p.y));
        }
        case 12u: {
            let cap = ramp(0.55, 0.85, normal.y);
            let cover = snow(p);
            return Material(mix(vec3(0.18, 0.19, 0.21), cover.albedo, cap),
                mix(0.78, cover.roughness, cap), 0.0, mix(0.04, cover.specular, cap));
        }
        default: {
            let crest = ramp(0.35, 0.92, first_sine(p.xz) * 0.5 + 0.5);
            let lace = ramp(0.42, 0.78, fbm2(p.xz * 3.8 - waves.foam_offset, 3u));
            let foam = saturate(crest * lace + ramp(1.2, -0.2, p.x) * 0.65);
            return Material(mix(vec3(0.04, 0.09, 0.13), vec3(0.86, 0.89, 0.93), foam),
                mix(0.08, 0.72, foam), 0.0, mix(0.08, 0.04, foam));
        }
    }
}

fn openness(p: vec3<f32>, normal: vec3<f32>) -> f32 {
    let taps = array(vec2(0.08, 0.4), vec2(0.2, 0.3), vec2(0.45, 0.2));
    var hidden = 0.0;
    for (var i = 0u; i < 3u; i++) {
        let open = 0.65 * taps[i].x;
        hidden += taps[i].y * saturate((open - sample_scene(p + normal * taps[i].x).x) / open);
    }
    return 1.0 - hidden;
}

fn shade(ray: Ray, hit: Hit) -> vec4<f32> {
    if hit.surface == 0u {
        return vec4(sample_sky(ray.dir), mix(0.42, 0.24, ramp(0.0, 0.55, ray.dir.y)));
    }
    var shadow = 1.0;
    var ao = 1.0;
    if contact_shadows() {
        ao = openness(hit.pos, hit.normal);
        shadow = 0.0;
        if dot(hit.normal, lighting.sun_dir) > 0.0 {
            shadow = soft_shadow(hit.pos + hit.normal * 0.02, vec2(0.02, 40.0), 16.0, 128u);
        }
    }
    let m = material_at(hit.surface, hit.pos, hit.normal);
    let color = shade_beauty(m, hit.normal, -ray.dir, shadow, ao);
    let haze = clamp(1.0 - exp(-hit.t * lighting.fog), 0.0, 0.75);
    return vec4(aerial_perspective(color, ray.dir, hit.t),
        mix(shade_clay(hit.normal, -ray.dir, shadow, ao), 0.42, haze));
}
