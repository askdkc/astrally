//! Draws a `WaveField` up to the horizon as Beauty and Clay with a `HeightMap`.
//! Prints timings and geometry hashes, which must not depend on RAYON_NUM_THREADS.
//!
//! ```bash
//! cargo run --release --example open_water -- [FRAMES] [WIDTH] [HEIGHT] [SAMPLES] [PNG_DIR]
//! ```
use std::io;
use std::path::PathBuf;
use std::time::Instant;

use symplect3d::backend::CpuRayonBackend;
use symplect3d::camera::Camera;
use symplect3d::field::{WaveField, WaveFrame};
use symplect3d::glam::{Vec2, Vec3};
use symplect3d::heightmap::HeightMap;
use symplect3d::material::{LightingRig, Material};
use symplect3d::math::portable::exp;
use symplect3d::math::{smoothstep, Ray};
use symplect3d::qa::QaReport;
use symplect3d::render::{try_render_dual, RenderConfig, Scene, SceneFrame};
use symplect3d::sdf::Hit;

const WATER: u16 = 1;
/// Cell of the map in m, about a tenth of the shortest ripples that show.
const CELL: f32 = 0.1;
/// The map reaches this far. The waves flatten before, and a plane continues it.
const REACH: f32 = 240.0;
/// Half the width of the map, enough for the view at 16:9.
const HALF_WIDTH: f32 = 170.0;

struct Sea {
    waves: WaveField,
    lighting: LightingRig,
}

struct Frame<'a> {
    sea: &'a Sea,
    waves: WaveFrame,
    map: HeightMap,
}

impl Sea {
    fn sky(&self, dir: Vec3) -> (Vec3, f32) {
        (self.lighting.sample_sky(dir), 0.62)
    }
}

impl SceneFrame for Frame<'_> {
    fn trace_primary(&self, ray: &Ray) -> Option<Hit> {
        let mut hit = self
            .map
            .intersect(ray, 0.0, 2.0 * REACH, WATER)
            .or_else(|| {
                let t = -ray.origin.y / ray.dir.y;
                (ray.dir.y < 0.0 && t.is_finite()).then(|| Hit {
                    t,
                    position: ray.at(t),
                    normal: Vec3::Y,
                    surface_id: WATER,
                })
            })?;
        // A pixel far away covers many waves. Their mean is flatter than any one of them.
        let flat = 0.9 * smoothstep(15.0, 180.0, hit.t);
        hit.normal = hit.normal.lerp(Vec3::Y, flat).normalize();
        Some(hit)
    }

    fn shade_pair(&self, ray: &Ray, hit: Option<&Hit>) -> (Vec3, f32) {
        let light = &self.sea.lighting;
        let Some(hit) = hit else {
            return self.sea.sky(ray.dir);
        };
        let (n, view) = (hit.normal, -ray.dir);
        let near = 1.0 - smoothstep(30.0, 120.0, hit.t);
        let xz = Vec2::new(hit.position.x, hit.position.z);
        let foam = self.waves.foam(xz) * near;
        let far = smoothstep(10.0, 200.0, hit.t);
        let water = Material {
            albedo: Vec3::new(0.012, 0.075, 0.095).lerp(Vec3::splat(0.75), foam),
            // The slopes that the flattened normal lost widen the reflections instead.
            roughness: 0.12 + 0.23 * far + 0.5 * foam,
            metallic: 0.0,
            specular: 0.02,
        };
        let mut color = light.shade_beauty(&water, n, view, 1.0, 1.0);
        // Water mirrors the sky at grazing angles. Ripples keep the mean angle steeper.
        let graze = 1.0 - n.dot(view).max(0.12 * far).clamp(0.0, 1.0);
        let fresnel = 0.02 + 0.98 * graze * graze * graze * graze * graze;
        let mut mirror = (-view).reflect(n);
        mirror.y = mirror.y.abs();
        color += self.sea.sky(mirror).0 * fresnel * (1.0 - foam);
        // Haze towards the sky at the horizon, so that there is no step between them.
        let level = Vec3::new(ray.dir.x, 0.0, ray.dir.z).normalize_or(Vec3::Z);
        let haze = 1.0 - exp(-hit.t * 0.002);
        color = color.lerp(self.sea.sky(level).0, haze);
        (color, light.shade_clay(n, view, 1.0, 1.0))
    }
}

impl Scene for Sea {
    fn name(&self) -> &'static str {
        "open_water"
    }

    fn description(&self) -> &'static str {
        "waves up to the horizon"
    }

    fn camera(&self, _: f32) -> Camera {
        let eye = Vec3::new(0.0, 3.2, 0.0);
        Camera::look_at(eye, eye + Vec3::new(0.0, -0.11, 1.0), Vec3::Y, 40.0)
    }

    fn prepare_frame(&self, cfg: RenderConfig) -> io::Result<Box<dyn SceneFrame + '_>> {
        let waves = self.waves.at_time(cfg.time_sec());
        let columns = (2.0 * HALF_WIDTH / CELL) as usize + 1;
        let rows = (REACH / CELL) as usize + 1;
        let origin = Vec2::new(-HALF_WIDTH, 0.0);
        let map = HeightMap::from_fn(origin, CELL, columns, rows, |p| {
            waves.height(p) * (1.0 - smoothstep(0.5 * REACH, 0.95 * REACH, p.length()))
        })
        .map_err(|e| io::Error::new(io::ErrorKind::InvalidInput, e))?;
        Ok(Box::new(Frame {
            sea: self,
            waves,
            map,
        }))
    }

    // The renderer uses the frame above. These build one for a single ray.
    fn trace_primary(&self, _: &Ray, _: f32) -> Option<Hit> {
        None
    }

    fn shade_beauty(&self, ray: &Ray, _: Option<&Hit>, _: f32) -> Vec3 {
        self.sky(ray.dir).0
    }

    fn shade_clay(&self, ray: &Ray, _: Option<&Hit>, _: f32) -> f32 {
        self.sky(ray.dir).1
    }
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let mut args = std::env::args().skip(1);
    let mut number = |default: u32| args.next().map_or(Ok(default), |v| v.parse());
    let (frames, width, height) = (number(1)?, number(640)?, number(360)?);
    let samples = number(4)?;
    let out = args.next().map(PathBuf::from);
    if frames == 0 || args.next().is_some() {
        return Err("usage: open_water [FRAMES] [WIDTH] [HEIGHT] [SAMPLES] [PNG_DIR]".into());
    }

    let sea = Sea {
        waves: WaveField {
            amplitude: 0.35,
            wavelength: 9.0,
            // The speed of a 9 m wave on deep water.
            speed: 3.75,
            direction: Vec2::new(0.35, -1.0),
        },
        lighting: LightingRig {
            sun_dir: Vec3::new(-0.55, 0.42, 0.72).normalize(),
            sun_color: Vec3::new(2.6, 2.3, 1.9),
            sky_zenith: Vec3::new(0.16, 0.30, 0.55),
            sky_horizon: Vec3::new(0.55, 0.64, 0.74),
            ground_bounce: Vec3::new(0.10, 0.16, 0.18),
            fog_density: 0.0,
        },
    };
    let backend = CpuRayonBackend::new();
    if let Some(dir) = &out {
        std::fs::create_dir_all(dir)?;
    }
    for frame in 0..frames {
        let cfg = RenderConfig {
            width,
            height,
            frame,
            fps: 30,
            samples,
        };
        let start = Instant::now();
        let pair = try_render_dual(&sea, &backend, cfg)?;
        let millis = start.elapsed().as_secs_f64() * 1e3;
        let qa = QaReport::evaluate(sea.name(), frame, &pair);
        println!(
            "frame {frame} {width}x{height} at {samples} spp {millis:.1} ms  geometry hash {:016x}",
            pair.geometry_hash
        );
        println!("{}", qa.to_json());
        if let Some(dir) = &out {
            pair.beauty
                .save_png(dir.join(format!("beauty_{frame:04}.png")))?;
            pair.clay
                .save_png(dir.join(format!("clay_{frame:04}.png")))?;
            qa.save_json(dir.join(format!("qa_{frame:04}.json")))?;
        }
        if !qa.pass {
            return Err("QA failed".into());
        }
    }
    Ok(())
}
