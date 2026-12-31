//! Fills a shishi-odoshi from a spout until it tips, writes the knocks as a WAV file and
//! renders the strongest outflow as Beauty and Clay. Prints the main blows, timings and
//! hashes, which must not depend on RAYON_NUM_THREADS.
//!
//! ```bash
//! cargo run --release --example shishi_odoshi -- [SECONDS] [WIDTH] [HEIGHT] [SAMPLES] [DIR]
//! ```
use std::f32::consts::PI;
use std::path::PathBuf;
use std::time::Instant;

use symplect3d::audio::{audio_frame_count, ring, save_wav};
use symplect3d::backend::CpuRayonBackend;
use symplect3d::camera::Camera;
use symplect3d::glam::{Vec2, Vec3};
use symplect3d::material::{weathered_concrete, LightingRig, Material};
use symplect3d::math::portable::{cos, sin};
use symplect3d::math::{fbm2, fbm3, smoothstep, Aabb, Ray};
use symplect3d::qa::QaReport;
use symplect3d::render::{try_render_dual, RenderConfig, Scene};
use symplect3d::sdf::{
    op_smooth_union, sd_capsule, sd_cylinder_y, sd_sphere, soft_shadow, sphere_trace, Hit,
    SdfSample,
};
use symplect3d::shishi_odoshi::{ShishiOdoshi, Tube, TubeStep};

const TUBE: Tube = Tube::BAMBOO;
/// Water from the spout in m³/s.
const FLOW: f32 = 1e-4;
const GRAVITY: f32 = 9.81;
const GROUND: f32 = -0.42;

const BAMBOO: u16 = 1;
const WATER: u16 = 2;
const STONE: u16 = 3;
const WOOD: u16 = 4;
const EARTH: u16 = 5;

fn spout(_: f64, angle: f32) -> f32 {
    if angle > 0.2 {
        FLOW
    } else {
        0.0
    }
}

/// Falling water that leaves `start` with the velocity `speed`.
struct Stream {
    start: Vec2,
    speed: Vec2,
    flow: f32,
    end: f32,
}

impl Stream {
    /// Distance to the stream, whose section shrinks as the water speeds up.
    fn distance(&self, p: Vec3) -> f32 {
        let fall = (self.start.y - p.y.clamp(self.end, self.start.y)).max(0.0);
        let vertical = (self.speed.y * self.speed.y + 2.0 * GRAVITY * fall).sqrt();
        let time = (vertical + self.speed.y) / GRAVITY;
        let radius =
            (self.flow / (PI * Vec2::new(vertical, self.speed.x).length().max(0.3))).sqrt();
        let center = Vec3::new(
            self.start.x + self.speed.x * time,
            p.y.clamp(self.end, self.start.y),
            0.0,
        );
        // The path leans, so the horizontal distance is too long.
        (p.distance(center) - radius) * 0.6
    }
}

struct Garden {
    sin: f32,
    cos: f32,
    level: f32,
    wet: bool,
    spout: Stream,
    pour: Option<Stream>,
    lighting: LightingRig,
}

impl Garden {
    fn new(shishi: &ShishiOdoshi) -> Self {
        let (sin, cos) = (sin(shishi.angle()), cos(shishi.angle()));
        let at = |s: f32, n: f32| Vec2::new(s * cos - n * sin, s * sin + n * cos);
        let lip = at(TUBE.mouth, -TUBE.inner_radius);
        let flow = shishi.outflow();
        let pour = (flow > 1e-5).then(|| Stream {
            start: lip + Vec2::Y * (flow / 3.0).sqrt(),
            speed: Vec2::new(cos, sin) * 0.8 + Vec2::new(-lip.y, lip.x) * shishi.spin(),
            flow,
            end: -0.23,
        });
        // The spout feeds the raised mouth and misses the lowered one.
        let end = if spout(shishi.time(), shishi.angle()) > 0.0 {
            0.06
        } else {
            -0.23
        };
        Self {
            sin,
            cos,
            level: shishi.water_level(),
            wet: shishi.volume() > 1e-6,
            spout: Stream {
                start: Vec2::new(0.33, 0.345),
                speed: Vec2::new(-0.12, 0.0),
                flow: FLOW,
                end,
            },
            pour,
            lighting: LightingRig {
                sun_dir: Vec3::new(-0.45, 0.72, 0.53).normalize(),
                sun_color: Vec3::new(3.7, 3.4, 2.9),
                sky_zenith: Vec3::new(0.34, 0.46, 0.62),
                sky_horizon: Vec3::new(0.60, 0.66, 0.62),
                ground_bounce: Vec3::new(0.20, 0.24, 0.13),
                fog_density: 0.05,
            },
        }
    }

    /// Position along the tube, across it and sideways.
    fn to_tube(&self, p: Vec3) -> Vec3 {
        Vec3::new(
            p.x * self.cos + p.y * self.sin,
            p.y * self.cos - p.x * self.sin,
            p.z,
        )
    }

    fn sdf(&self, p: Vec3) -> SdfSample {
        let height = p.y - GROUND;
        let earth = || {
            let bump = 0.03 * fbm2(Vec2::new(p.x, p.z) * 9.0, 4);
            SdfSample::new((height - bump) * 0.8, EARTH)
        };
        // All objects sit within 30 cm of z = 0. The farthest boulder reaches
        // 0.04 + 0.23 m, plus at most 0.05/4 m of blending and 3 mm of noise.
        // The streams have the smallest distance scale (0.6).
        let gap = p.z.abs() - 0.30;
        if gap > 0.0 && gap * 0.6 > height * 0.8 {
            return earth();
        }
        // The ground rises by at most 3 cm. Allow for rounding of the noise.
        self.objects(p)
            .union_bounded((height - 0.03001) * 0.8, earth)
    }

    fn objects(&self, p: Vec3) -> SdfSample {
        let q = self.to_tube(p);
        let around = Vec2::new(q.y, q.z).length();
        let square = |x: f32| x * x;
        let ring = |s: f32| square((1.0 - square((q.x - s) / 0.009)).max(0.0));
        let rings = ring(-0.30) + ring(TUBE.node) + ring(0.22);
        // The mouth is cut obliquely above its lower lip.
        let cut = ((q.x - TUBE.mouth) + (q.y + TUBE.outer_radius) * 0.9) * 0.743;
        let wall = (around - TUBE.outer_radius - 0.0022 * rings) * 0.9;
        let bore = (around - TUBE.inner_radius).max(TUBE.node - q.x);
        let tube = wall.max(-TUBE.tail - q.x).max(cut).max(-bore);
        let mut near = SdfSample::new(tube, BAMBOO);
        if self.wet {
            let pool = bore.max(p.y - self.level).max(cut + 1e-3);
            near = near.union(SdfSample::new(pool, WATER));
        }
        near = near.union(SdfSample::new(self.spout.distance(p), WATER));
        if let Some(pour) = &self.pour {
            near = near.union(SdfSample::new(pour.distance(p), WATER));
        }

        let post = |x: f32, z: f32, top: f32| {
            sd_capsule(p, Vec3::new(x, -0.5, z), Vec3::new(x, top, z), 0.014)
        };
        let pin = sd_capsule(p, Vec3::Z * -0.078, Vec3::Z * 0.078, 0.007);
        let (tip, root) = (Vec3::new(0.335, 0.35, 0.0), Vec3::new(0.80, 0.45, 0.0));
        let along = (root - tip).normalize();
        let pipe = sd_capsule(p, tip + along * 0.02, root, 0.021)
            .max((tip - p).dot(along))
            .max(-sd_capsule(
                p,
                tip - along * 0.05,
                tip + along * 0.08,
                0.015,
            ));
        let wood = post(0.0, 0.06, 0.05)
            .min(post(0.0, -0.06, 0.05))
            .min(post(0.66, 0.0, 0.40))
            .min(pin)
            .min(pipe);
        near = near.union(SdfSample::new(wood, WOOD));

        // The tail rests on a boulder, and the front meets the rim of a basin.
        let boulder = op_smooth_union(
            sd_sphere(p - Vec3::new(-0.33, -0.341, 0.0), 0.16),
            sd_sphere(p - Vec3::new(-0.38, -0.47, 0.04), 0.23),
            0.05,
        );
        let q = p - Vec3::new(0.415, -0.32, 0.0);
        let basin = (sd_cylinder_y(q, 0.156, 0.120) - 0.004).max(-sd_cylinder_y(
            q - Vec3::Y * 0.08,
            0.130,
            0.10,
        ));
        let stone = boulder.min(basin);
        let stone = if stone < 0.02 {
            stone + 0.003 * (fbm3(p * 30.0, 3) - 0.7)
        } else {
            stone - 0.003
        };
        near = near.union(SdfSample::new(stone * 0.9, STONE));
        let surface = sd_cylinder_y(q - Vec3::Y * 0.04, 0.132, 0.05);
        near.union(SdfSample::new(surface, WATER))
    }

    fn material(&self, hit: &Hit) -> Material {
        let p = hit.position;
        match hit.surface_id {
            BAMBOO => {
                let q = self.to_tube(p);
                let fiber = fbm3(Vec3::new(q.x * 6.0, q.y * 160.0, q.z * 160.0), 3);
                let green = Vec3::new(0.23, 0.33, 0.075).lerp(Vec3::new(0.50, 0.46, 0.17), fiber);
                // The cut and the bore show pale wood.
                let inside = Vec2::new(q.y, q.z).length() < TUBE.outer_radius - 0.001;
                Material {
                    albedo: if inside {
                        Vec3::new(0.60, 0.50, 0.29) * (0.75 + 0.35 * fiber)
                    } else {
                        green
                    },
                    roughness: 0.38,
                    metallic: 0.0,
                    specular: 0.045,
                }
            }
            WATER => Material {
                albedo: Vec3::new(0.05, 0.10, 0.10),
                roughness: 0.07,
                metallic: 0.0,
                specular: 0.06,
            },
            STONE => {
                let mut stone = weathered_concrete(p * 1.7);
                let moss = smoothstep(0.50, 0.72, fbm3(p * 16.0, 4) * (0.6 + 0.5 * hit.normal.y));
                stone.albedo = (stone.albedo * 0.55).lerp(Vec3::new(0.09, 0.14, 0.035), moss);
                stone
            }
            WOOD => {
                let grain = fbm3(p * Vec3::new(120.0, 9.0, 120.0), 3);
                Material::matte(Vec3::new(0.27, 0.19, 0.10) * (0.6 + 0.7 * grain), 0.7)
            }
            _ => {
                let tuft = fbm2(Vec2::new(p.x, p.z) * 55.0, 4);
                Material::matte(Vec3::new(0.075, 0.12, 0.03) * (0.5 + 1.1 * tuft), 0.95)
            }
        }
    }
}

impl Scene for Garden {
    fn name(&self) -> &'static str {
        "shishi_odoshi"
    }

    fn description(&self) -> &'static str {
        "a bamboo tube that fills, tips and knocks on a stone"
    }

    fn camera(&self, _: f32) -> Camera {
        let target = Vec3::new(0.08, -0.03, 0.0);
        Camera::look_at(Vec3::new(0.50, 0.42, 1.65), target, Vec3::Y, 32.0)
    }

    fn trace_primary(&self, ray: &Ray, _: f32) -> Option<Hit> {
        let bounds = Aabb::new(Vec3::new(-6.0, -0.5, -8.0), Vec3::new(6.0, 0.5, 1.2));
        let (near, far) = bounds.intersect(ray, 0.0, 14.0)?;
        sphere_trace(ray, near, far, 400, 1e-4, |p| self.sdf(p))
    }

    fn shade_beauty(&self, ray: &Ray, hit: Option<&Hit>, time: f32) -> Vec3 {
        self.shade_pair(ray, hit, time).0
    }

    fn shade_clay(&self, ray: &Ray, hit: Option<&Hit>, time: f32) -> f32 {
        self.shade_pair(ray, hit, time).1
    }

    fn shade_pair(&self, ray: &Ray, hit: Option<&Hit>, _: f32) -> (Vec3, f32) {
        let light = &self.lighting;
        let Some(hit) = hit else {
            return (light.sample_sky(ray.dir) * 0.6, 0.34);
        };
        // In meters the shortest step of soft_shadow would be 4.8 mm. In decimeters it is 2 mm.
        let start = (hit.position + hit.normal * 1e-3) * 10.0;
        let shadow = soft_shadow(start, light.sun_dir, 0.02, 12.0, 12.0, 96, |p| {
            let near = self.sdf(p * 0.1);
            SdfSample::new(near.dist * 10.0, near.surface_id)
        });
        let open = self.sdf(hit.position + hit.normal * 0.03).dist / 0.03;
        let ao = 0.35 + 0.65 * open.clamp(0.0, 1.0);
        let view = -ray.dir;
        let color = light.shade_beauty(&self.material(hit), hit.normal, view, shadow, ao);
        (
            light.apply_aerial_perspective(color, ray.dir, hit.t),
            light.shade_clay(hit.normal, view, shadow, ao),
        )
    }
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let mut args = std::env::args().skip(1);
    let mut number = |default: u32| args.next().map_or(Ok(default), |v| v.parse());
    let (seconds, width, height) = (number(20)?, number(640)?, number(360)?);
    let samples = number(4)?;
    let out = args.next().map(PathBuf::from);
    if seconds == 0 || args.next().is_some() {
        return Err("usage: shishi_odoshi [SECONDS] [WIDTH] [HEIGHT] [SAMPLES] [DIR]".into());
    }

    let cfg = RenderConfig {
        width,
        height,
        frame: 0,
        fps: 30,
        samples,
    };
    cfg.validate()?;
    // Check the RIFF limit before multiplying seconds by the simulation frame rate.
    let audio_frames = audio_frame_count(seconds as f32)?;
    if let Some(volume) = TUBE.tipping_volume()? {
        let wait = volume / f64::from(FLOW);
        println!(
            "without friction, tips at {:.3} l after {wait:.2} s",
            volume * 1e3
        );
    }
    let start = Instant::now();
    let mut shishi = ShishiOdoshi::new(TUBE)?;
    let (mut widest, mut shown) = (0.0, shishi.clone());
    for _ in 0..seconds * cfg.fps {
        shishi.step_with(TubeStep::default(), spout)?;
        if shishi.outflow() > widest {
            (widest, shown) = (shishi.outflow(), shishi.clone());
        }
    }
    let motion = start.elapsed().as_secs_f64() * 1e3;
    if shishi.strikes().is_empty() {
        return Err("no impacts yet, run for at least 7 seconds".into());
    }
    for s in shishi.strikes().iter().filter(|s| s.speed > 0.05) {
        let (place, blow) = (if s.tail { "stone" } else { "basin" }, s.blow(&TUBE));
        println!(
            "{:7.3} s  {place}  {:.2} m/s  {:.2} N s in {:.2} ms",
            s.time,
            s.speed,
            blow.impulse,
            blow.duration * 1e3
        );
    }
    println!(
        "{seconds} s in {motion:.1} ms  {:.2} l poured  state hash {:016x}",
        shishi.poured() * 1e3,
        shishi.state_hash()
    );

    let start = Instant::now();
    let blows: Vec<_> = shishi.strikes().iter().map(|s| s.blow(&TUBE)).collect();
    let sound = ring(&TUBE.modes()?, &blows, audio_frames)?;
    let hash = sound
        .iter()
        .flat_map(|s| s.to_bits().to_le_bytes())
        .fold(0xcbf2_9ce4_8422_2325_u64, |hash, byte| {
            (hash ^ u64::from(byte)).wrapping_mul(0x100_0000_01b3)
        });
    let time = start.elapsed().as_secs_f64() * 1e3;
    println!("{seconds} s of sound in {time:.1} ms  sample hash {hash:016x}");

    let scene = Garden::new(&shown);
    let start = Instant::now();
    let pair = try_render_dual(&scene, &CpuRayonBackend::new(), cfg)?;
    let render = start.elapsed().as_secs_f64() * 1e3;
    let qa = QaReport::evaluate(scene.name(), cfg.frame, &pair);
    println!(
        "render of {:.2} s at {width}x{height}, {samples} spp: {render:.1} ms",
        shown.time()
    );
    println!("{}", qa.to_json());
    if let Some(dir) = out {
        std::fs::create_dir_all(&dir)?;
        pair.beauty.save_png(dir.join("beauty.png"))?;
        pair.clay.save_png(dir.join("clay.png"))?;
        qa.save_json(dir.join("qa.json"))?;
        // The stone stands on the left.
        let stereo: Vec<_> = sound.iter().map(|&s| [s, 0.7 * s]).collect();
        let levels = save_wav(&stereo, dir.join("knock.wav"))?;
        println!("knock.wav peaks at {:.1} dBFS", levels.peak_dbfs);
    }
    // Two empty images also agree at 0 px, so check that everything is there.
    let visible = (BAMBOO..=EARTH).all(|id| pair.geometry.iter().any(|g| g.surface_id == id));
    if qa.pass && visible {
        Ok(())
    } else {
        Err("QA failed or part of the scene is missing".into())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use symplect3d::math::hash_u32;

    #[test]
    fn bounds_preserve_surface_ids_and_distance_bits() {
        let mut shishi = ShishiOdoshi::new(TUBE).unwrap();
        for frame in 0..=198 {
            if frame > 0 {
                shishi.step_with(TubeStep::default(), spout).unwrap();
            }
            if !matches!(frame, 0 | 180 | 198) {
                continue;
            }
            let garden = Garden::new(&shishi);
            let coord = |i| hash_u32(i) as f32 / u32::MAX as f32;
            for i in 0..10_000 {
                let p = Vec3::new(
                    2.0 * coord(i * 3) - 1.0,
                    coord(i * 3 + 1) - 0.5,
                    2.0 * coord(i * 3 + 2) - 1.0,
                );
                let earth = p.y - GROUND - 0.03 * fbm2(Vec2::new(p.x, p.z) * 9.0, 4);
                let full = garden.objects(p).union(SdfSample::new(earth * 0.8, EARTH));
                let fast = garden.sdf(p);
                assert_eq!(fast.surface_id, full.surface_id, "{p}");
                assert_eq!(fast.dist.to_bits(), full.dist.to_bits(), "{p}");
            }
        }
    }
}
