//! Draws a `Sea` up to the horizon as Beauty and Clay with a `HeightMap`.
//! Prints timings and geometry hashes, which must not depend on RAYON_NUM_THREADS.
//!
//! The waves come in layers of one size each, so that a layer can leave the picture where
//! pixels cover too much water to show it. Without this, far water flickers.
//!
//! ```bash
//! cargo run --release --example open_sea -- [FRAMES] [WIDTH] [HEIGHT] [SAMPLES] [PNG_DIR]
//! ```
use std::io;
use std::path::PathBuf;
use std::time::Instant;

use symplect3d::backend::CpuRayonBackend;
use symplect3d::camera::Camera;
use symplect3d::glam::{Vec2, Vec3};
use symplect3d::heightmap::HeightMap;
use symplect3d::material::{LightingRig, Material};
use symplect3d::math::portable::exp;
use symplect3d::math::{smoothstep, Ray};
use symplect3d::qa::QaReport;
use symplect3d::render::{try_render_dual, RenderConfig, Scene, SceneFrame};
use symplect3d::sdf::Hit;
use symplect3d::sea::{Sea, SeaFrame, SeaTile, WaveBand};

const WATER: u16 = 1;
/// Cell of the map in m. Shorter waves show in the normals only.
const CELL: f32 = 0.1;
/// The map reaches this far. The waves flatten before, and a plane continues it.
const REACH: f32 = 240.0;
/// Half the width of the map, enough for the view at 16:9.
const HALF_WIDTH: f32 = 170.0;

/// Height of the eye in m.
const EYE: f32 = 3.2;
/// Vertical field of view in degrees.
const VIEW: f32 = 40.0;

/// Waves of about one `wavelength`.
struct Layer {
    waves: Sea,
    wavelength: f32,
}

struct OpenSea {
    layers: Vec<Layer>,
    lighting: LightingRig,
}

struct Frame<'a> {
    sea: &'a OpenSea,
    /// The layers at the time of the frame, with their wavelengths.
    layers: Vec<(SeaFrame, f32)>,
    /// Radians that one pixel covers.
    pixel: f32,
    map: HeightMap,
}

impl OpenSea {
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
        // The waves shorter than a cell are in the slopes of the sea, not in the map.
        let xz = Vec2::new(hit.position.x, hit.position.z);
        let slope: Vec2 = self
            .layers
            .iter()
            .map(|(waves, wavelength)| {
                waves.slope(xz) * shows(*wavelength, xz.length(), self.pixel)
            })
            .sum::<Vec2>()
            * fade(xz);
        hit.normal = Vec3::new(-slope.x, 1.0, -slope.y).normalize();
        Some(hit)
    }

    fn shade_pair(&self, ray: &Ray, hit: Option<&Hit>) -> (Vec3, f32) {
        let light = &self.sea.lighting;
        let Some(hit) = hit else {
            return self.sea.sky(ray.dir);
        };
        let (n, view) = (hit.normal, -ray.dir);
        // The farther, the more waves are lost in a pixel.
        let far = smoothstep(10.0, 200.0, hit.t);
        let water = Material {
            albedo: Vec3::new(0.012, 0.075, 0.095),
            // The slopes that the flattened normal lost widen the reflections instead.
            roughness: 0.12 + 0.23 * far,
            metallic: 0.0,
            specular: 0.02,
        };
        let mut color = light.shade_beauty(&water, n, view, 1.0, 1.0);
        // Water mirrors the sky at grazing angles. Ripples keep the mean angle steeper.
        let graze = 1.0 - n.dot(view).max(0.12 * far).clamp(0.0, 1.0);
        let fresnel = 0.02 + 0.98 * graze * graze * graze * graze * graze;
        let mut mirror = (-view).reflect(n);
        mirror.y = mirror.y.abs();
        color += self.sea.sky(mirror).0 * fresnel;
        // Haze towards the sky at the horizon, so that there is no step between them.
        let level = Vec3::new(ray.dir.x, 0.0, ray.dir.z).normalize_or(Vec3::Z);
        let haze = 1.0 - exp(-hit.t * 0.002);
        color = color.lerp(self.sea.sky(level).0, haze);
        (color, light.shade_clay(n, view, 1.0, 1.0))
    }
}

/// How much of a wave shows at a distance: all of it while a pixel covers less than an
/// eighth of it, nothing from half of it on. A pixel is stretched along the view, and the
/// root of the stretch is a middle way between its two widths.
fn shows(wavelength: f32, distance: f32, pixel: f32) -> f32 {
    let covered = distance * pixel * (distance / EYE).max(1.0).sqrt();
    1.0 - smoothstep(wavelength / 8.0, wavelength / 2.0, covered)
}

/// Calms the far end of the map, so that the plane beyond meets it.
fn fade(xz: Vec2) -> f32 {
    1.0 - smoothstep(0.5 * REACH, 0.95 * REACH, xz.length())
}

impl Scene for OpenSea {
    fn name(&self) -> &'static str {
        "open_sea"
    }

    fn description(&self) -> &'static str {
        "a sea of many waves up to the horizon"
    }

    fn camera(&self, _: f32) -> Camera {
        let eye = Vec3::new(0.0, EYE, 0.0);
        Camera::look_at(eye, eye + Vec3::new(0.0, -0.11, 1.0), Vec3::Y, VIEW)
    }

    fn prepare_frame(&self, cfg: RenderConfig) -> io::Result<Box<dyn SceneFrame + '_>> {
        let layers = self
            .layers
            .iter()
            .map(|layer| Ok((layer.waves.at_time(cfg.time_sec())?, layer.wavelength)))
            .collect::<io::Result<Vec<_>>>()?;
        let pixel = VIEW.to_radians() / cfg.height as f32;
        let columns = (2.0 * HALF_WIDTH / CELL) as usize + 1;
        let rows = (REACH / CELL) as usize + 1;
        let origin = Vec2::new(-HALF_WIDTH, 0.0);
        let map = HeightMap::from_fn(origin, CELL, columns, rows, |p| {
            let height: f32 = layers
                .iter()
                .map(|(waves, wavelength)| waves.height(p) * shows(*wavelength, p.length(), pixel))
                .sum();
            height * fade(p)
        })
        .map_err(|e| io::Error::new(io::ErrorKind::InvalidInput, e))?;
        Ok(Box::new(Frame {
            sea: self,
            layers,
            pixel,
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
        return Err("usage: open_sea [FRAMES] [WIDTH] [HEIGHT] [SAMPLES] [PNG_DIR]".into());
    }

    // Wind from the far side, a little from the right: swell, wind sea, chop and ripples.
    // Each layer: wavelength, rms, width, spread, then texels and edges of its tiles. The
    // first edge of a layer reaches further than the layer shows, so that it does not
    // repeat in the picture.
    type Layout = (f32, f32, f32, f32, &'static [(usize, f32)]);
    let layers: [Layout; 4] = [
        (17.0, 0.17, 0.25, 12.0, &[(512, 251.0)]),
        (6.0, 0.11, 0.45, 5.0, &[(512, 251.0), (128, 23.0)]),
        (1.4, 0.028, 0.6, 2.0, &[(512, 83.0), (256, 5.3)]),
        (0.25, 0.004, 0.7, 1.0, &[(1024, 31.0)]),
    ];
    let layers = layers
        .into_iter()
        .zip(39..)
        .map(|((wavelength, rms, width, spread, tiles), seed)| {
            let tiles: Vec<_> = tiles
                .iter()
                .map(|&(texels, edge)| SeaTile { texels, edge })
                .collect();
            let band = WaveBand {
                wavelength,
                rms,
                width,
                direction: Vec2::new(-0.35, -1.0),
                spread,
            };
            let waves = Sea::new(&tiles, &[band], f32::INFINITY, seed)?;
            Ok(Layer { waves, wavelength })
        })
        .collect::<io::Result<Vec<_>>>()?;
    let sea = OpenSea {
        layers,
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
