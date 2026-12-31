// SunsetPoleCloudsScene of src/scenes/sunset_pole_clouds.rs. Needs render.wgsl.

const POLE = 1.0;
const STEEL = 2.0;
const INSULATOR = 3.0;
const TRANSFORMER = 4.0;
const WIRE = 5.0;
const SPAN = 13.8;
const END_DROP = 1.10;
const MARGIN = 0.001;
const WIRE_X = vec4(-0.95, 0.95, -0.95, 0.95);
const WIRE_Y = vec4(7.85, 7.85, 8.95, 8.95);
const CLOUD_STEPS = 14u;

struct Clouds {
    // What the wind has moved the clouds by.
    advection: vec3<f32>,
    // How far the fine detail has risen.
    rise: f32,
    base: f32,
    top: f32,
    threshold: f32,
    density: f32,
}

// A straight part of all wires, from their place on the crossarm.
struct Strand {
    start: vec3<f32>,
    axis: vec3<f32>,
    inverse_square: f32,
}

var<private> clouds: Clouds;
var<private> strands: array<Strand, 4>;

fn strand(start: vec3<f32>, end: vec3<f32>) -> Strand {
    let axis = end - start;
    return Strand(start, axis, 1.0 / dot(axis, axis));
}

fn prepare() {
    clouds = Clouds(vector(SCENE), number(SCENE + 3u), number(SCENE + 4u), number(SCENE + 5u),
        number(SCENE + 6u), number(SCENE + 7u));
    let sway = number(SCENE + 8u);
    let anchor = vec3(0.0, 0.18, 0.14);
    let ahead = vec3(sway, -0.62, 0.5 * SPAN);
    let behind = vec3(-0.85 * sway, -0.62, -0.5 * SPAN);
    strands[0] = strand(anchor, ahead);
    strands[1] = strand(ahead, vec3(0.0, -END_DROP, SPAN));
    strands[2] = strand(anchor, behind);
    strands[3] = strand(behind, vec3(0.0, -END_DROP, -SPAN));
}

fn capped(side: f32, end: f32) -> f32 {
    return min(max(side, end), 0.0) + length(max(vec2(side, end), vec2(0.0)));
}

fn tapered_pole(p: vec3<f32>, bottom: f32, top: f32, height: f32) -> f32 {
    let taper = top - bottom;
    let radius = saturate(p.y / height) * taper + bottom;
    let side = (length(p.xz) - radius) * (height / sqrt(height * height + taper * taper));
    return capped(side, abs(p.y - 0.5 * height) - 0.5 * height);
}

fn centered_box(p: vec3<f32>, half: vec3<f32>) -> f32 {
    let q = abs(p) - half;
    return length(max(q, vec3(0.0))) + min(max(q.x, max(q.y, q.z)), 0.0);
}

// Never more than the distance to a shape inside the box.
fn box_bound(p: vec3<f32>, center: vec3<f32>, half: vec3<f32>) -> f32 {
    let q = abs(p - center) - half;
    return max(q.x, max(q.y, q.z)) - MARGIN;
}

// The two struts mirror each other, and the one on the side of the point is nearer.
fn strut(p: vec3<f32>, arm_y: f32) -> f32 {
    let start = vec3(0.62, arm_y - 0.02, 0.14);
    let axis = vec3(-0.54, -0.56, -0.10);
    let q = vec3(abs(p.x), p.yz) - start;
    let along = saturate(dot(q, axis) / dot(axis, axis));
    return length(q - along * axis) - 0.018;
}

fn pin_row(p: vec3<f32>) -> f32 {
    let x = min(abs(abs(p.x) - 0.38), abs(abs(p.x) - 0.95));
    let radius = length(vec2(x, p.z));
    let core = capped(radius - 0.042, abs(p.y) - 0.08);
    return min(core, length(vec2(radius - 0.052, p.y - 0.02)) - 0.016);
}

fn wires(p: vec3<f32>) -> f32 {
    var nearest = vec4(1e30);
    for (var i = 0u; i < 4u; i++) {
        let s = strands[i];
        let x = p.x - WIRE_X - s.start.x;
        let y = p.y - WIRE_Y - s.start.y;
        let z = p.z - s.start.z;
        let along = saturate((x * s.axis.x + y * s.axis.y + z * s.axis.z) * s.inverse_square);
        let dx = x - along * s.axis.x;
        let dy = y - along * s.axis.y;
        let dz = z - along * s.axis.z;
        nearest = min(nearest, dx * dx + dy * dy + dz * dz);
    }
    let pair = min(nearest.xy, nearest.zw);
    return sqrt(min(pair.x, pair.y)) - 0.011;
}

// The first shape wins a tie.
fn closer(a: vec2<f32>, distance: f32, surface: f32) -> vec2<f32> {
    return select(vec2(distance, surface), a, a.x <= distance);
}

fn sample_scene(p: vec3<f32>) -> vec2<f32> {
    var best = vec2(tapered_pole(p, 0.18, 0.115, 10.2), POLE);
    let far = vec3(p.xy, abs(p.z) - SPAN);
    let far_side = abs(far.z) - (0.16 + MARGIN) <= best.x;
    if far_side {
        best = closer(best, tapered_pole(far, 0.16, 0.11, 8.6), POLE);
    }
    let near_side = box_bound(p, vec3(0.0, 7.6405, 0.02), vec3(1.15, 1.5105, 0.26)) <= best.x;
    for (var i = 0u; i < 2u; i++) {
        let arm_y = select(7.85, 8.95, i == 0u);
        let end = far - vec3(0.0, arm_y - END_DROP, 0.0);
        if far_side && box_bound(end, vec3(0.0, -0.0925, 0.0), vec3(1.10, 0.1125, 0.055)) <= best.x {
            let bar = centered_box(end + vec3(0.0, 0.16, 0.0), vec3(1.10, 0.045, 0.05));
            best = closer(best, bar, STEEL);
            let radius = length(vec2(abs(end.x) - 0.95, end.z));
            best = closer(best, capped(radius - 0.055, abs(end.y + 0.06) - 0.08), INSULATOR);
        }
        let arm = vec3(p.x, p.y - arm_y, p.z);
        if near_side && box_bound(arm, vec3(0.0, -0.199, 0.115), vec3(1.15, 0.40, 0.094)) <= best.x {
            let bar = centered_box(arm - vec3(0.0, 0.0, 0.14), vec3(1.15, 0.045, 0.045));
            best = closer(best, min(bar, strut(p, arm_y)), STEEL);
            best = closer(best, pin_row(arm - vec3(0.0, 0.12, 0.14)), INSULATOR);
        }
    }
    if near_side && box_bound(p, vec3(-0.31, 6.57, 0.02), vec3(0.31, 0.44, 0.26)) <= best.x {
        let q = p - vec3(0.0, 6.55, 0.02);
        let radius = length(vec2(q.x + 0.36, q.z));
        let body = capped(radius - 0.24, abs(q.y) - 0.42);
        let cap = capped(radius - 0.26, abs(q.y - 0.43) - 0.03);
        best = closer(best, min(body, cap), TRANSFORMER);
        best = closer(best, centered_box(q + vec3(0.16, 0.0, 0.0), vec3(0.16, 0.08, 0.08)), STEEL);
    }
    return closer(best, wires(p), WIRE);
}

fn trace(ray: Ray) -> Hit {
    let range = clip_to_box(ray, vec3(-9.0, 0.0, -14.0), vec3(9.0, 11.4, 14.0), vec2(0.05, 40.0));
    return sphere_trace(ray, range, 256u, 1.2e-3);
}

// CloudField::density of src/field.rs.
fn cloud_density(p: vec3<f32>) -> f32 {
    if p.y <= clouds.base || p.y >= clouds.top {
        return 0.0;
    }
    let h = (p.y - clouds.base) / (clouds.top - clouds.base);
    let profile = ramp(0.0, 0.18, h) * (1.0 - ramp(0.62, 1.0, h));
    if profile - clouds.threshold < -1e-4 {
        return 0.0;
    }
    let q = (p - clouds.advection) * 0.018;
    let body = fbm3(q, 4u) * profile - clouds.threshold;
    if body <= 0.0 {
        return 0.0;
    }
    let detail = fbm3(q * 2.7 + vec3(0.0, clouds.rise, 0.0), 2u);
    let raw = body - 0.18 * (1.0 - detail);
    return clamp(raw * clouds.density, 0.0, 1.5);
}

fn shade_sky(ray: Ray) -> vec4<f32> {
    var through = 1.0;
    var light = vec3(0.0);
    if ray.dir.y > 0.02 {
        let start = max((clouds.base - ray.origin.y) / ray.dir.y, 2.0);
        let end = min((clouds.top - ray.origin.y) / ray.dir.y, 240.0);
        let dt = (end - start) / f32(CLOUD_STEPS);
        let facing = clamp(dot(ray.dir, lighting.sun_dir), -1.0, 1.0);
        let phase = mix(0.55, 1.75, ramp(-0.3, 0.95, facing));
        for (var i = 0u; i < CLOUD_STEPS && end > start && through >= 0.04; i++) {
            let p = ray.origin + ray.dir * (start + (f32(i) + 0.5) * dt);
            let d = cloud_density(p);
            if d > 0.002 {
                let beer = exp(-2.4 * cloud_density(p + lighting.sun_dir * 4.5));
                let warm = lighting.sun_color * (0.55 * beer * phase);
                let cool = vec3(0.11, 0.16, 0.34) * (1.0 - 0.6 * beer);
                let kept = exp(-d * dt * 0.18);
                light += through * (warm + cool) * (1.0 - kept);
                through *= kept;
            }
        }
    }
    let clear = mix(0.16, 0.34, ramp(-0.1, 0.65, ray.dir.y));
    return vec4(sample_sky(ray.dir) * through + light, mix(0.62, clear, through));
}

fn material_at(surface: u32, p: vec3<f32>) -> Material {
    switch surface {
        case 1u: {
            let grain = fbm3(p * 14.0, 3u);
            let grime = ramp(0.45, 0.82, fbm3(p * vec3(9.0, 1.4, 9.0), 3u));
            let base = vec3(0.44, 0.43, 0.41) * mix(0.86, 1.08, grain);
            let albedo = mix(base, vec3(0.24, 0.22, 0.20), grime * 0.42);
            return Material(albedo, mix(0.76, 0.94, grain), 0.0, 0.04);
        }
        case 2u: {
            let rust = ramp(0.48, 0.72, fbm3(p * 7.5 + vec3(3.1, 0.0, -2.4), 3u));
            let albedo = mix(vec3(0.42, 0.44, 0.46), vec3(0.36, 0.14, 0.06), rust);
            return Material(albedo, mix(0.38, 0.88, rust), mix(0.75, 0.08, rust), 0.06);
        }
        case 3u: {
            return Material(vec3(0.76, 0.74, 0.69), 0.22, 0.0, 0.07);
        }
        case 4u: {
            return Material(vec3(0.32, 0.35, 0.37), 0.56, 0.25, 0.05);
        }
        default: {
            return Material(vec3(0.08, 0.08, 0.09), 0.75, 0.0, 0.04);
        }
    }
}

fn shade(ray: Ray, hit: Hit) -> vec4<f32> {
    if hit.surface == 0u {
        return shade_sky(ray);
    }
    var shadow = 0.0;
    if dot(hit.normal, lighting.sun_dir) > 0.0 {
        shadow = soft_shadow(hit.pos + hit.normal * 0.015, vec2(0.03, 5.0), 10.0, 64u);
    }
    let color = shade_beauty(material_at(hit.surface, hit.pos), hit.normal, -ray.dir, shadow, 1.0);
    return vec4(aerial_perspective(color, ray.dir, hit.t),
        shade_clay(hit.normal, -ray.dir, shadow, 1.0));
}
