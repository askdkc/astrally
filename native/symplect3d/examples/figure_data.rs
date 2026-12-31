//! Writes the numbers behind the figures of the README as one JSON file. Every curve and
//! contour comes from the public functions of the crate, so the figures show what the code
//! does. docs/figures/build.py turns the file into drawings.
//!
//! ```bash
//! cargo run --release --example figure_data -- [FILE]
//! ```
use std::cell::RefCell;
use std::f32::consts::TAU;
use std::fmt::Write as _;
use std::path::PathBuf;

use symplect3d::audio::ring;
use symplect3d::backend::CpuRayonBackend;
use symplect3d::caustics::{caustics, FloorGrid};
use symplect3d::cloth::{Cloth, ClothStep, Fabric};
use symplect3d::color::{linear_to_srgb, linear_to_srgb_channel, tonemap_agx, triangular_dither};
use symplect3d::field::{CloudField, ParticleField, WaveField, WindField};
use symplect3d::glam::{Vec2, Vec3};
use symplect3d::material::LightingRig;
use symplect3d::math::portable::{cos, exp, powf, sin};
use symplect3d::math::{fbm2, fbm3, smoothstep, Ray};
use symplect3d::medium::{optical_depth, DensityGrid, Medium};
use symplect3d::refraction::ClearMedium;
use symplect3d::sdf::{
    op_smooth_union, sd_capsule, sd_sphere, soft_shadow, sphere_trace, SdfSample,
};
use symplect3d::sea::{Sea, SeaTile, WaveBand};
use symplect3d::shishi_odoshi::{ShishiOdoshi, Tube, TubeStep};
use symplect3d::subsurface::Skin;

type Error = Box<dyn std::error::Error>;

/// JSON object under construction. Numbers keep five significant decimals.
#[derive(Default)]
struct Json(String);

impl Json {
    fn key(&mut self, name: &str) {
        let comma = if self.0.is_empty() { "" } else { ",\n" };
        write!(self.0, "{comma}\"{name}\": ").unwrap();
    }

    fn list(&mut self, name: &str, values: impl IntoIterator<Item = f32>) {
        self.key(name);
        let values: Vec<_> = values.into_iter().map(|v| format!("{v:.5}")).collect();
        write!(self.0, "[{}]", values.join(",")).unwrap();
    }

    fn object(&mut self, name: &str, inner: Json) {
        self.key(name);
        write!(self.0, "{{\n{}\n}}", inner.0).unwrap();
    }
}

/// `n` evenly spaced values from `a` to `b`.
fn span(a: f32, b: f32, n: usize) -> impl Iterator<Item = f32> + Clone {
    (0..n).map(move |i| a + (b - a) * i as f32 / (n - 1) as f32)
}

/// Values of `f` on a grid, row by row from the top.
fn grid(
    x: (f32, f32),
    y: (f32, f32),
    nx: usize,
    ny: usize,
    f: impl Fn(f32, f32) -> f32,
) -> Vec<f32> {
    span(y.1, y.0, ny)
        .flat_map(|y| span(x.0, x.1, nx).map(move |x| (x, y)))
        .map(|(x, y)| f(x, y))
        .collect()
}

/// The section used for the marching figure: two spheres and a capsule on the plane z = 0.
fn section(p: Vec3) -> f32 {
    let rock = op_smooth_union(
        sd_sphere(p - Vec3::new(3.1, 0.55, 0.0), 0.55),
        sd_sphere(p - Vec3::new(3.95, 0.25, 0.0), 0.42),
        0.45,
    );
    let beam = sd_capsule(p, Vec3::new(5.4, 3.3, 0.0), Vec3::new(6.9, 2.5, 0.0), 0.32);
    rock.min(beam).min(p.y + 0.05)
}

/// Rays through the section, with the points where sphere_trace asked for the distance.
fn march() -> Json {
    let mut out = Json::default();
    out.list(
        "field",
        grid((-0.4, 8.0), (-0.4, 4.0), 211, 111, |x, y| {
            section(Vec3::new(x, y, 0.0))
        }),
    );
    let eye = Vec3::new(0.0, 1.9, 0.0);
    for (name, target) in [
        ("hit", Vec3::new(3.05, 0.95, 0.0)),
        ("miss", Vec3::new(7.0, 1.84, 0.0)),
    ] {
        let visits = RefCell::new(Vec::new());
        let ray = Ray::new(eye, (target - eye).normalize());
        let hit = sphere_trace(&ray, 0.0, 7.7, 200, 0.004, |p| {
            let d = section(p);
            visits.borrow_mut().push((p, d));
            SdfSample::new(d, 0)
        });
        let mut visits = visits.into_inner();
        if hit.is_some() {
            // The last four calls sample the normal.
            visits.truncate(visits.len() - 4);
        }
        let steps = visits.iter().flat_map(|(p, d)| [p.x, p.y, *d]);
        out.list(name, steps);
        out.list(
            &format!("{name}_normal"),
            hit.iter().flat_map(|h| h.normal.to_array()),
        );
    }
    out
}

fn union() -> Json {
    let mut out = Json::default();
    for (name, k) in [("k0", 0.0), ("k1", 0.5), ("k2", 1.0)] {
        let f = |x: f32, y: f32| {
            let p = Vec3::new(x, y, 0.0);
            let a = sd_sphere(p - Vec3::new(-0.62, 0.0, 0.0), 0.62);
            let b = sd_sphere(p - Vec3::new(0.66, 0.0, 0.0), 0.46);
            op_smooth_union(a, b, k)
        };
        out.list(name, grid((-1.8, 1.8), (-1.2, 1.2), 145, 97, f));
    }
    out
}

/// Shadow of a ball on the ground for three values of `k`.
fn shadow() -> Json {
    let mut out = Json::default();
    let sun = Vec3::new(-0.55, 1.0, 0.0).normalize();
    let ball = |p: Vec3| SdfSample::new(sd_sphere(p - Vec3::Y * 1.2, 0.5), 0);
    for (name, k) in [("k4", 4.0), ("k12", 12.0), ("k64", 64.0)] {
        out.list(
            name,
            span(-1.0, 2.6, 181)
                .map(|x| soft_shadow(Vec3::new(x, 0.0, 0.0), sun, 0.01, 6.0, k, 400, ball)),
        );
    }
    out
}

/// A vertical section through [CloudField] and the steps of its density.
fn clouds() -> Result<Json, Error> {
    let clouds = CloudField {
        base_altitude: 0.0,
        top_altitude: 90.0,
        coverage: 0.56,
        density_scale: 1.0,
    };
    let calm = WindField {
        base_velocity: Vec3::ZERO,
        gust_amplitude: 0.0,
        gust_frequency_hz: 0.0,
        turbulence_scale: 0.0,
    };
    let (x, y, nx, ny) = ((300.0, 480.0), (0.0, 90.0), 161, 81);
    let point = |x: f32, y: f32| Vec3::new(x, y, 40.0);
    let noise = |x: f32, y: f32| fbm3(point(x, y) * 0.018, 4);
    let profile = |y: f32| {
        let h = y / 90.0;
        smoothstep(0.0, 0.18, h) * (1.0 - smoothstep(0.62, 1.0, h))
    };
    let body = |x: f32, y: f32| noise(x, y) * profile(y) - (1.0 - clouds.coverage);
    let detail = |x: f32, y: f32| {
        let q = point(x, y) * 0.018 * 2.7;
        body(x, y) - 0.18 * (1.0 - fbm3(q, 2))
    };
    let density = |x: f32, y: f32| clouds.density(point(x, y), &calm, 0.0);
    // The steps repeat the source of CloudField. Stop if they no longer lead to its result.
    for (steps, whole) in grid(x, y, nx, ny, detail)
        .iter()
        .zip(grid(x, y, nx, ny, density))
    {
        if (steps.clamp(0.0, 1.5) - whole).abs() > 1e-4 {
            return Err(format!("cloud steps give {steps}, CloudField gives {whole}").into());
        }
    }
    let mut out = Json::default();
    out.list("noise", grid(x, y, nx, ny, noise));
    out.list(
        "shaped",
        grid(x, y, nx, ny, |x, y| noise(x, y) * profile(y)),
    );
    out.list("body", grid(x, y, nx, ny, body));
    out.list("detail", grid(x, y, nx, ny, detail));
    Ok(out)
}

fn waves() -> Result<Json, Error> {
    let field = WaveField {
        amplitude: 1.0,
        wavelength: 4.0,
        speed: 1.0,
        direction: Vec2::X,
    };
    let k = TAU / field.wavelength;
    let main = |x: f32| sin(x * k) * 0.65;
    let side = |x: f32| sin(x * 0.85 * (k * 1.65)) * 0.25;
    let ripple = |x: f32| (fbm2(Vec2::new(x * 1.4, 0.0), 3) - 0.5) * 0.35;
    let whole = |x: f32| field.height(Vec2::new(x, 0.0), 0.0);
    let x = span(0.0, 16.0, 641);
    for x in x.clone() {
        let sum = main(x) + side(x) + ripple(x);
        if (sum - whole(x)).abs() > 1e-4 {
            return Err(format!("the waves add up to {sum}, WaveField gives {}", whole(x)).into());
        }
    }
    let mut out = Json::default();
    out.list("main", x.clone().map(main));
    out.list("side", x.clone().map(side));
    out.list("ripple", x.clone().map(ripple));
    out.list("height", x.clone().map(whole));
    out.list("foam", x.map(|x| field.foam(Vec2::new(x, 0.0), 0.0)));
    Ok(out)
}

/// A mass on a spring with a period of 2π: ParticleField against the explicit Euler method,
/// which the crate does not use.
fn oscillator() -> Result<Json, Error> {
    const DT: f32 = 0.2;
    let mut particle = ParticleField::with_capacity(1);
    particle.push(Vec3::X, Vec3::ZERO, 0.01);
    let (mut p, mut v) = (1.0_f32, 0.0_f32);
    let (mut kept, mut lost) = (vec![1.0, 0.0], vec![1.0, 0.0]);
    for step in 0..400 {
        particle.step_with(&CpuRayonBackend::new(), DT, |p, _| -p)?;
        kept.push(particle.positions.get(0).x);
        kept.push(particle.velocities.get(0).x);
        if step < 60 {
            (p, v) = (p + v * DT, v - p * DT);
            lost.extend([p, v]);
        }
    }
    let mut out = Json::default();
    out.list("semi_implicit", kept);
    out.list("explicit", lost);
    Ok(out)
}

fn tone() -> Json {
    let mut out = Json::default();
    let stops = span(-8.0, 5.0, 131).map(|s| 0.18 * powf(2.0, s));
    let curve = |light: f32, channel: usize, color: Vec3| {
        linear_to_srgb(tonemap_agx(color * light)).to_array()[channel]
    };
    out.list("gray", stops.clone().map(|x| curve(x, 0, Vec3::ONE)));
    out.list("clip", stops.clone().map(linear_to_srgb_channel));
    // An orange light, brighter and brighter.
    let orange = Vec3::new(1.0, 0.32, 0.06);
    let strip = span(-6.0, 6.0, 49).map(|s| 0.18 * powf(2.0, s));
    out.list(
        "orange",
        strip
            .clone()
            .flat_map(|x| linear_to_srgb(tonemap_agx(orange * x)).to_array()),
    );
    out.list(
        "orange_clip",
        strip.flat_map(|x| linear_to_srgb(orange * x).to_array()),
    );
    out
}

/// Distribution of the dither and a dark gradient of four 8-bit levels.
fn dither() -> Json {
    const BINS: usize = 40;
    let mut counts = [0.0_f32; BINS];
    for y in 0..512 {
        for x in 0..512 {
            let bin = ((triangular_dither(x, y, 0) + 1.0) * 0.5 * BINS as f32) as usize;
            counts[bin.min(BINS - 1)] += 1.0;
        }
    }
    // Scale the bars to a density with an area of 1 over [-1, 1].
    let scale = BINS as f32 / 2.0 / (512.0 * 512.0);
    let (width, height) = (192, 40);
    let level = |x: u32| 4.0 * x as f32 / (width - 1) as f32;
    let cells = |noise: bool| {
        (0..height).flat_map(move |y| {
            (0..width).map(move |x| {
                let d = if noise {
                    triangular_dither(x, y, 0)
                } else {
                    0.0
                };
                (level(x) + d).clamp(0.0, 4.0).round()
            })
        })
    };
    let mut out = Json::default();
    out.list("histogram", counts.map(|c| c * scale));
    out.list("plain", cells(false));
    out.list("dithered", cells(true));
    // Mean of each column over many rows. It follows the gradient although every value is
    // an integer.
    let mean = (0..width).map(|x| {
        let sum: f32 = (0..2000)
            .map(|y| (level(x) + triangular_dither(x, y, 0)).round())
            .sum();
        sum / 2000.0
    });
    out.list("mean", mean);
    out
}

/// Light leaving light, medium and dark skin on both sides of the terminator.
fn skin() -> Result<Json, Error> {
    let mut out = Json::default();
    // A finger with a radius of 8 mm.
    let curvature = 0.5 / 0.008;
    for (name, skin) in [
        ("light", Skin::LIGHT),
        ("medium", Skin::MEDIUM),
        ("dark", Skin::DARK),
    ] {
        let body = skin.subsurface()?;
        for (suffix, curvature) in [("", curvature), ("_flat", 0.0)] {
            out.list(
                &format!("{name}{suffix}"),
                span(-0.6, 1.0, 97).flat_map(|c| body.diffuse(c, curvature).to_array()),
            );
        }
    }
    Ok(out)
}

fn shishi() -> Result<Json, Error> {
    let tube = Tube::BAMBOO;
    let mut shishi = ShishiOdoshi::new(tube)?;
    let mut motion = Vec::new();
    for _ in 0..840 {
        motion.extend([shishi.time() as f32, shishi.angle(), shishi.volume() as f32]);
        let spout = |_, angle| if angle > 0.2 { 1e-4 } else { 0.0 };
        shishi.step_with(TubeStep::default(), spout)?;
    }
    let strikes = shishi.strikes();
    let blows: Vec<_> = strikes.iter().map(|s| s.blow(&tube)).collect();
    let modes = tube.modes()?;
    let sound = ring(&modes, &blows, 28 * 48_000)?;
    let mut out = Json::default();
    out.list("motion", motion);
    out.list(
        "strikes",
        strikes
            .iter()
            .flat_map(|s| [s.time as f32, f32::from(u8::from(s.tail)), s.speed]),
    );
    out.list(
        "modes",
        modes.iter().flat_map(|m| [m.frequency, m.decay, m.gain]),
    );
    // Loudest sample of each 20 ms.
    let peak = |part: &[f32]| part.iter().fold(0.0_f32, |max, s| max.max(s.abs()));
    out.list("sound", sound.chunks(960).map(peak));
    let knock = strikes
        .iter()
        .find(|s| s.tail)
        .ok_or("the tube never knocked")?;
    let first = (knock.time * 48_000.0) as usize;
    out.list("knock", sound[first..first + 2400].iter().copied());
    Ok(out)
}

/// Three moments of a square of linen that falls onto a ball.
fn cloth() -> Result<Json, Error> {
    const SIDE: usize = 41;
    let scene = |p: Vec3| {
        SdfSample::new(p.y, 0).union(SdfSample::new(sd_sphere(p - Vec3::Y * 0.6, 0.3), 1))
    };
    let place = |uv: Vec2| Vec3::new(uv.x - 0.5, 1.0, uv.y - 0.5);
    let mut cloth = Cloth::new(SIDE, SIDE, Vec2::ONE, Fabric::LINEN, place)?;
    let mut out = Json::default();
    for frame in 0..=45 {
        if let Some(name) = [(5, "t0"), (13, "t1"), (45, "t2")]
            .iter()
            .find_map(|&(f, name)| (f == frame).then_some(name))
        {
            let points = 0..cloth.positions.len();
            out.list(name, points.flat_map(|i| cloth.positions.get(i).to_array()));
        }
        cloth.step_with(
            &CpuRayonBackend::new(),
            ClothStep::default(),
            |_| Vec3::ZERO,
            scene,
        )?;
    }
    Ok(out)
}

/// Sun rays through a wavy water surface, and the light that [caustics] puts on the floor.
fn refraction() -> Result<Json, Error> {
    const DEPTH: f32 = 0.55;
    const WIDTH: f32 = 1.2;
    let k = [TAU / 0.3, TAU / 0.17];
    let amplitude = [0.007, 0.002];
    let height = move |x: f32| amplitude[0] * cos(k[0] * x) + amplitude[1] * cos(k[1] * x + 1.0);
    let slope = move |x: f32| {
        -amplitude[0] * k[0] * sin(k[0] * x) - amplitude[1] * k[1] * sin(k[1] * x + 1.0)
    };
    let sun = Vec3::new(0.2, 1.0, 0.0).normalize();
    let water = ClearMedium::WATER;
    let mut rays = Vec::new();
    for x in span(-0.02, WIDTH + 0.14, 37) {
        let surface = Vec3::new(x, height(x), 0.0);
        let normal = Vec3::new(-slope(x), 1.0, 0.0).normalize();
        let down = water
            .split(-sun, normal)
            .refracted
            .ok_or("sunlight from above is not reflected totally")?;
        let above = surface + sun * ((0.14 - surface.y) / sun.y);
        let floor = surface + down * ((-DEPTH - surface.y) / down.y);
        rays.extend([above.x, above.y, surface.x, surface.y, floor.x, floor.y]);
    }
    let grid = FloorGrid {
        origin: Vec2::new(0.0, -0.01),
        cell: 0.004,
        nx: 300,
        nz: 5,
    };
    let light = caustics(
        grid,
        sun,
        water.ior,
        |p| (height(p.x), Vec2::new(slope(p.x), 0.0)),
        |_| -DEPTH,
        &CpuRayonBackend,
    )?;
    let mut out = Json::default();
    out.list("surface", span(0.0, WIDTH, 241).map(height));
    out.list("rays", rays);
    out.list("light", light[2 * grid.nx..3 * grid.nx].iter().copied());
    out.list("size", [WIDTH, DEPTH]);
    Ok(out)
}

/// Phase speed of a wave of one length, read from how far a [Sea] moves in a short time.
fn wave_speed(length: f32, depth: f32) -> Result<f32, Error> {
    const N: usize = 16;
    let band = WaveBand {
        wavelength: length,
        rms: 0.001 * length,
        width: 0.01,
        direction: Vec2::X,
        spread: 200.0,
    };
    let tile = SeaTile {
        texels: N,
        edge: length,
    };
    let sea = Sea::new(&[tile], &[band], depth, 1)?;
    // The wave of one period along x, as a complex amplitude.
    let wave = |t: f32| -> Result<Vec2, Error> {
        let frame = sea.at_time(t)?;
        Ok((0..N).fold(Vec2::ZERO, |sum, i| {
            let turn = TAU * i as f32 / N as f32;
            let h = frame.height(Vec2::new(length * i as f32 / N as f32, 0.0));
            sum + Vec2::new(cos(turn), -sin(turn)) * h
        }))
    };
    let dt = 0.002 * length.sqrt();
    let (a, b) = (wave(0.0)?, wave(dt)?);
    // The angle from `a` to `b`. It is small, so its sine stands for it.
    let turned = (a.x * b.y - a.y * b.x) / (a.length() * b.length());
    Ok(turned.abs() / dt * length / TAU)
}

fn sea() -> Result<Json, Error> {
    // From 5 mm to 200 m, evenly on a logarithmic axis.
    // 5 mm to 200 m, as powers of ten.
    let lengths: Vec<f32> = span(-2.30103, 2.30103, 93).map(|e| powf(10.0, e)).collect();
    let mut out = Json::default();
    out.list("length", lengths.iter().copied());
    for (name, depth) in [("deep", f32::INFINITY), ("shallow", 1.0)] {
        let speeds: Result<Vec<_>, _> = lengths.iter().map(|&l| wave_speed(l, depth)).collect();
        out.list(name, speeds?);
    }
    Ok(out)
}

/// A lumpy ball of smoke lit from the upper left, and one ray that looks through it.
fn smoke() -> Result<Json, Error> {
    const N: usize = 64;
    let cell = 2.0 / N as f32;
    let origin = Vec3::splat(-1.0);
    let data = (0..N * N * N)
        .map(|i| {
            let index = Vec3::new((i % N) as f32, (i / N % N) as f32, (i / N / N) as f32);
            let p = origin + (index + 0.5) * cell;
            let r = p.length() * (0.75 + 0.55 * fbm3(p * 2.2 + Vec3::splat(3.0), 4));
            4.0 * smoothstep(0.95, 0.6, r)
        })
        .collect();
    let density = DensityGrid::new(origin, cell, [N; 3], data)?;
    let sun = Vec3::new(-0.6, 0.8, 0.0);
    let to_sun = optical_depth(&density, sun, |_| 0.0, &CpuRayonBackend)?;
    let medium = Medium {
        density: &density,
        to_sun: &to_sun,
        to_sky: None,
        albedo: Vec3::splat(0.9),
        phase: 0.0,
    };
    let rig = LightingRig {
        sun_dir: sun,
        sun_color: Vec3::splat(5.0),
        sky_zenith: Vec3::splat(0.3),
        sky_horizon: Vec3::splat(0.5),
        ground_bounce: Vec3::splat(0.2),
        fog_density: 0.0,
    };
    let ray = Ray {
        origin: Vec3::new(-1.0, -0.1, 0.0),
        dir: Vec3::X,
    };
    let mut light = Vec::new();
    let mut through = Vec::new();
    for t in span(0.0, 2.0, 101) {
        let (l, share) = medium
            .march(&ray, t, 0.01, 0.0, &rig, |_, extinction| extinction)
            .ok_or("the march refused its input")?;
        light.push(l.x);
        through.push(share);
    }
    let all = light.last().copied().filter(|&l| l > 0.0).ok_or("dark")?;
    let section = |g: &DensityGrid| {
        grid((-1.0, 1.0), (-1.0, 1.0), 129, 129, |x, y| {
            g.sample(Vec3::new(x, y, 0.0))
        })
    };
    let mut out = Json::default();
    out.list("density", section(&density));
    out.list("lit", section(&to_sun).into_iter().map(|d| exp(-d)));
    out.list("light", light.into_iter().map(|l| l / all));
    out.list("through", through);
    out.list("ray", [ray.origin.y]);
    out.list("sun", [sun.x, sun.y]);
    Ok(out)
}

fn main() -> Result<(), Error> {
    let file = std::env::args().nth(1);
    let file = PathBuf::from(file.unwrap_or("out/figure_data.json".into()));
    let mut all = Json::default();
    all.object("march", march());
    all.object("union", union());
    all.object("shadow", shadow());
    all.object("clouds", clouds()?);
    all.object("waves", waves()?);
    all.object("oscillator", oscillator()?);
    all.object("tone", tone());
    all.object("dither", dither());
    all.object("skin", skin()?);
    all.object("shishi", shishi()?);
    all.object("cloth", cloth()?);
    all.object("refraction", refraction()?);
    all.object("sea", sea()?);
    all.object("smoke", smoke()?);
    if let Some(dir) = file.parent() {
        std::fs::create_dir_all(dir)?;
    }
    std::fs::write(&file, format!("{{\n{}\n}}\n", all.0))?;
    println!("figure data in {}", file.display());
    Ok(())
}
