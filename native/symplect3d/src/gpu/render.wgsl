// Primary rays, sky, materials and shading of the built-in scenes in native f32. Drivers may
// fuse, reorder and approximate these operations, so the pictures come close to those of the
// CPU without having the same bits. src/gpu/render.rs explains how they are compared.
//
// The module of a scene defines
//   fn prepare()                                     reads its parameters, from SCENE on
//   fn sample_scene(p: vec3<f32>) -> vec2<f32>       distance and surface ID
//   fn trace(ray: Ray) -> Hit                        surface 0 where the ray meets nothing
//   fn shade(ray: Ray, hit: Hit) -> vec4<f32>        Beauty, then Clay

const PI = 3.14159265358979;
const TAU = 6.28318530717959;
// The first parameter word of the scene. src/gpu/render.rs writes them in the same order.
const SCENE = 38u;
// Words per pixel: the sums of Beauty and Clay, then the surface and depth of sample 0.
const WORDS = 6u;

struct Ray {
    origin: vec3<f32>,
    dir: vec3<f32>,
}

struct Hit {
    surface: u32,
    t: f32,
    pos: vec3<f32>,
    normal: vec3<f32>,
}

struct Lighting {
    sun_dir: vec3<f32>,
    sun_color: vec3<f32>,
    zenith: vec3<f32>,
    horizon: vec3<f32>,
    ground_bounce: vec3<f32>,
    fog: f32,
}

struct Material {
    albedo: vec3<f32>,
    roughness: f32,
    metallic: f32,
    specular: f32,
}

var<private> lighting: Lighting;

fn number(k: u32) -> f32 {
    return bitcast<f32>(param(k));
}

fn vector(k: u32) -> vec3<f32> {
    return bitcast<vec3<f32>>(param3(k));
}

// WGSL leaves smoothstep open where the edges are in falling order.
fn ramp(from_edge: f32, to_edge: f32, x: f32) -> f32 {
    let t = saturate((x - from_edge) / (to_edge - from_edge));
    return t * t * (3.0 - 2.0 * t);
}

// The hashes and lattice of src/math.rs.
fn hash_u32(seed: u32) -> u32 {
    let x = seed * 747796405u + 2891336453u;
    let word = ((x >> ((x >> 28u) + 4u)) ^ x) * 277803737u;
    return (word >> 22u) ^ word;
}

fn fraction(hash: u32) -> f32 {
    return f32(hash & 0x00ffffffu) * (1.0 / 16777216.0);
}

fn value_noise2(p: vec2<f32>) -> f32 {
    let cell = floor(p);
    let f = p - cell;
    let u = f * f * (3.0 - 2.0 * f);
    let c = vec2<u32>(vec2<i32>(cell));
    let x = vec2(c.x, c.x + 1u) * 374761393u;
    let y = vec2(c.y, c.y + 1u) * 668265263u;
    let low = mix(fraction(hash_u32(x.x ^ y.x)), fraction(hash_u32(x.y ^ y.x)), u.x);
    let high = mix(fraction(hash_u32(x.x ^ y.y)), fraction(hash_u32(x.y ^ y.y)), u.x);
    return mix(low, high, u.y);
}

fn value_noise3(p: vec3<f32>) -> f32 {
    let cell = floor(p);
    let f = p - cell;
    let u = f * f * (3.0 - 2.0 * f);
    let c = vec3<u32>(vec3<i32>(cell));
    let x = vec2(c.x, c.x + 1u) * 374761393u;
    let y = vec2(c.y, c.y + 1u) * 668265263u;
    let z = vec2(c.z, c.z + 1u) * 2147483647u;
    var side: vec2<f32>;
    for (var i = 0u; i < 2u; i++) {
        let a = mix(fraction(hash_u32(x.x ^ y.x ^ z[i])), fraction(hash_u32(x.y ^ y.x ^ z[i])), u.x);
        let b = mix(fraction(hash_u32(x.x ^ y.y ^ z[i])), fraction(hash_u32(x.y ^ y.y ^ z[i])), u.x);
        side[i] = mix(a, b, u.y);
    }
    return mix(side.x, side.y, u.z);
}

fn fbm2(point: vec2<f32>, octaves: u32) -> f32 {
    var p = point;
    var amplitude = 0.5;
    var sum = 0.0;
    var norm = 0.0;
    for (var i = 0u; i < octaves; i++) {
        sum += amplitude * value_noise2(p);
        norm += amplitude;
        p = vec2(p.x * 1.62 - p.y * 1.21, p.x * 1.21 + p.y * 1.62);
        amplitude *= 0.5;
    }
    return sum / norm;
}

fn fbm3(point: vec3<f32>, octaves: u32) -> f32 {
    var p = point;
    var amplitude = 0.5;
    var sum = 0.0;
    var norm = 0.0;
    for (var i = 0u; i < octaves; i++) {
        sum += amplitude * value_noise3(p);
        norm += amplitude;
        p = p * 2.03 + vec3(13.7, -7.3, 5.1);
        amplitude *= 0.5;
    }
    return sum / norm;
}

// The part of the ray inside a box, as the least and the most t. Empty if they are reversed.
fn clip_to_box(ray: Ray, low: vec3<f32>, high: vec3<f32>, range: vec2<f32>) -> vec2<f32> {
    var near = range.x;
    var far = range.y;
    for (var i = 0u; i < 3u; i++) {
        if ray.dir[i] == 0.0 {
            if ray.origin[i] < low[i] || ray.origin[i] > high[i] {
                return vec2(1.0, 0.0);
            }
            continue;
        }
        let a = (low[i] - ray.origin[i]) / ray.dir[i];
        let b = (high[i] - ray.origin[i]) / ray.dir[i];
        near = max(near, min(a, b));
        far = min(far, max(a, b));
    }
    return vec2(near, far);
}

// sphere_trace of src/sdf.rs.
fn sphere_trace(ray: Ray, range: vec2<f32>, steps: u32, epsilon: f32) -> Hit {
    var hit: Hit;
    var t = range.x;
    for (var i = 0u; i < steps && t <= range.y; i++) {
        let p = ray.origin + ray.dir * t;
        let nearest = sample_scene(p);
        let tolerance = epsilon * (1.0 + 0.015 * t);
        if nearest.x < tolerance {
            let largest = max(abs(p.x), max(abs(p.y), abs(p.z)));
            let offset = max(tolerance, min(64.0 * 1.1920929e-7 * largest, 1e-4));
            hit.surface = u32(nearest.y);
            hit.t = t;
            hit.pos = p;
            hit.normal = normal_at(p, offset);
            return hit;
        }
        t += max(nearest.x, tolerance * 0.5);
    }
    return hit;
}

fn normal_at(p: vec3<f32>, offset: f32) -> vec3<f32> {
    let a = vec3(1.0, -1.0, -1.0);
    let b = vec3(-1.0, -1.0, 1.0);
    let c = vec3(-1.0, 1.0, -1.0);
    let d = vec3(1.0, 1.0, 1.0);
    let sum = a * sample_scene(p + a * offset).x + b * sample_scene(p + b * offset).x
        + c * sample_scene(p + c * offset).x + d * sample_scene(p + d * offset).x;
    let square = dot(sum, sum);
    if square > 0.0 {
        return sum / sqrt(square);
    }
    return vec3(0.0, 1.0, 0.0);
}

// soft_shadow of src/sdf.rs.
fn soft_shadow(origin: vec3<f32>, range: vec2<f32>, hardness: f32, steps: u32) -> f32 {
    let dir = lighting.sun_dir;
    let contact = min(range.y / 50000.0, 1e-4);
    let longest = range.y * 0.3;
    var result = 1.0;
    var t = max(range.x, 1e-6);
    var before = 0.0;
    var last = 0.0;
    var step = 0.0;
    for (var i = 0u; i < steps; i++) {
        let h = sample_scene(origin + dir * t).x;
        if h < contact {
            return 0.0;
        }
        result = min(hardness * h / t, result);
        if step > 0.0 && (h <= last || last <= before) {
            // The nearest point of the ray may lie between the last two steps.
            let back = (h * h + step * step - last * last) / (2.0 * step);
            let square = h * h - back * back;
            let at = t - back;
            if back > 0.0 && back <= step && square > 0.0 && at > 0.0
                && hardness * sqrt(max(square, 0.0)) < result * at {
                let between = sample_scene(origin + dir * at).x;
                if between < contact {
                    return 0.0;
                }
                result = min(hardness * between / at, result);
            }
        }
        let next = t + min(max(h, 0.0), longest);
        if next <= t {
            return 0.0;
        }
        before = last;
        last = h;
        step = next - t;
        t = next;
        if t > range.y {
            break;
        }
    }
    return saturate(result);
}

// LightingRig::sample_sky of src/material.rs. Products, because pow(0, x) may be undefined.
fn sample_sky(dir: vec3<f32>) -> vec3<f32> {
    let s = saturate(dot(dir, lighting.sun_dir));
    let s4 = s * s * s * s;
    let s12 = s4 * s4 * s4;
    let s24 = s12 * s12;
    let s96 = s24 * s24 * s24 * s24;
    let base = mix(lighting.horizon, lighting.zenith, ramp(-0.05, 0.55, clamp(dir.y, -0.2, 1.0)));
    return base + lighting.sun_color * (s12 * 0.45 + s96 * 1.8);
}

fn pow5(x: f32) -> f32 {
    let square = x * x;
    return square * square * x;
}

fn sky_weight(normal: vec3<f32>) -> f32 {
    return saturate(normal.y * 0.5 + 0.5);
}

fn smith(x: f32, a2: f32) -> f32 {
    return sqrt(x * x * (1.0 - a2) + a2);
}

// LightingRig::shade_beauty of src/material.rs. `v` points to the camera.
fn shade_beauty(m: Material, n: vec3<f32>, v: vec3<f32>, shadow: f32, ao: f32) -> vec3<f32> {
    let l = lighting.sun_dir;
    let between = l + v;
    let h = between / max(length(between), 1e-20);
    let ndl = max(dot(n, l), 0.0);
    let ndv = max(dot(n, v), 1e-4);
    let ndh = max(dot(n, h), 0.0);
    let vdh = max(dot(v, h), 0.0);
    let f0 = mix(vec3(m.specular), m.albedo, m.metallic);
    let fresnel = f0 + (1.0 - f0) * pow5(max(1.0 - vdh, 0.0));
    var specular = vec3(0.0);
    if ndl > 0.0 && ndh > 0.0 {
        let a = clamp(m.roughness * m.roughness, 0.002, 1.0);
        let a2 = a * a;
        let side = cross(n, h);
        let k = a / (dot(side, side) + ndh * ndh * a2);
        let visibility = 0.5 / (ndl * smith(ndv, a2) + ndv * smith(ndl, a2));
        specular = fresnel * (k * k / PI * visibility);
    }
    let dielectric = saturate(1.0 - m.metallic);
    let diffuse = (1.0 - fresnel) * dielectric * m.albedo / PI;
    let direct = (diffuse + specular) * lighting.sun_color * (ndl * shadow);
    let sky = mix(lighting.horizon, lighting.zenith, 0.4);
    let hemisphere = mix(lighting.ground_bounce, sky, sky_weight(n));
    let ambient = m.albedo * hemisphere * (0.38 * ao * dielectric);
    let gloss = 1.0 - m.roughness;
    let grazing = max(vec3(gloss), f0);
    let sky_fresnel = f0 + (grazing - f0) * pow5(1.0 - min(ndv, 1.0));
    let reflected = sample_sky(reflect(-v, n)) * sky_fresnel * (gloss * gloss * 0.55);
    return direct + ambient + reflected;
}

// LightingRig::shade_clay of src/material.rs.
fn shade_clay(n: vec3<f32>, v: vec3<f32>, shadow: f32, ao: f32) -> f32 {
    let ndl = max(dot(n, lighting.sun_dir), 0.0);
    let edge = max(1.0 - abs(dot(n, v)), 0.0);
    let rim = edge * edge * edge * 0.14;
    let direct = 0.78 * ndl * (0.28 + 0.72 * shadow);
    let fill = mix(0.14, 0.34, sky_weight(n)) * ao;
    return max(0.46 * (direct + fill) + rim, 0.01);
}

fn aerial_perspective(color: vec3<f32>, dir: vec3<f32>, t: f32) -> vec3<f32> {
    let haze = clamp(1.0 - exp(-t * lighting.fog), 0.0, 0.92);
    return mix(color, sample_sky(dir) * 0.85, haze);
}

fn add_number(k: u32, value: f32) {
    data[k] = bitcast<u32>(bitcast<f32>(data[k]) + value);
}

// One sample of one pixel. Neighbors share a workgroup of 8 x 8 pixels, because their rays
// take similar numbers of steps.
fn kernel(item: u32) {
    let band = vec2(param(4u), param(5u));
    let tile = item / 64u;
    let tiles = (band.x + 7u) / 8u;
    let place = vec2(item % 8u, item / 8u % 8u) + 8u * vec2(tile % tiles, tile / tiles);
    if any(place >= band) {
        return;
    }
    lighting = Lighting(vector(22u), vector(25u), vector(28u), vector(31u), vector(34u), number(37u));
    prepare();

    let size = vec2(f32(param(0u)), f32(param(1u)));
    let pixel = vec2<f32>(place + vec2(param(2u), param(3u))) + vec2(number(7u), number(8u));
    let ndc = vec2(pixel.x / size.x * 2.0 - 1.0, 1.0 - pixel.y / size.y * 2.0);
    let half_height = number(21u);
    let dir = vector(12u) + vector(15u) * (ndc.x * (size.x / size.y) * half_height)
        + vector(18u) * (ndc.y * half_height);
    let ray = Ray(vector(9u), normalize(dir));
    let hit = trace(ray);
    let light = shade(ray, hit);

    let word = WORDS * (place.y * band.x + place.x);
    add_number(word, light.x);
    add_number(word + 1u, light.y);
    add_number(word + 2u, light.z);
    add_number(word + 3u, light.w);
    if param(6u) == 0u {
        data[word + 4u] = hit.surface;
        data[word + 5u] = bitcast<u32>(hit.t);
    }
}
