//! Every surface preset, and limestone soaked, as balls and as 10 cm swatches.
//! Each picture has its Clay pair from the same primary rays and fails if QA does.
//! The swatches are painted on flat ground, so their Clay is one grey.
//! Prints the geometry hashes, which must not depend on RAYON_NUM_THREADS.
//!
//! ```bash
//! cargo run --release --example surface_gallery -- [WIDTH] [HEIGHT] [SAMPLES] [DIR]
//! ```
use std::io;
use std::path::PathBuf;

use symplect3d::backend::CpuRayonBackend;
use symplect3d::camera::Camera;
use symplect3d::glam::Vec3;
use symplect3d::material::LightingRig;
use symplect3d::math::Ray;
use symplect3d::qa::QaReport;
use symplect3d::render::{try_render_dual, RenderConfig, Scene};
use symplect3d::sdf::Hit;
use symplect3d::surface::{Surface, SurfaceKind, SurfaceParams};

const COLUMNS: usize = 4;

#[derive(Clone, Copy, PartialEq)]
enum View {
    Balls,
    Swatches,
}

impl View {
    /// Name, half size of an item and distance between items, in m.
    fn layout(self) -> (&'static str, f32, f32) {
        match self {
            Self::Balls => ("balls", 0.2, 0.46),
            Self::Swatches => ("swatches", 0.05, 0.104),
        }
    }
}

struct Gallery {
    view: View,
    surfaces: [Surface; 8],
    lighting: LightingRig,
    /// Angle of one pixel in radians.
    pixel: f32,
}

impl Gallery {
    fn new(view: View, height: u32) -> io::Result<Self> {
        let soaked = Surface::new(
            SurfaceKind::Limestone,
            SurfaceParams {
                wetness: 1.0,
                ..SurfaceKind::Limestone.defaults()
            },
        )
        .map_err(io::Error::other)?;
        let mut surfaces = [soaked; 8];
        for (surface, kind) in surfaces.iter_mut().zip(SurfaceKind::ALL) {
            *surface = Surface::preset(kind);
        }
        let mut gallery = Self {
            view,
            surfaces,
            lighting: LightingRig {
                sun_dir: Vec3::new(-0.65, 0.55, 0.45).normalize(),
                sun_color: Vec3::new(2.4, 2.2, 1.95),
                sky_zenith: Vec3::new(0.22, 0.34, 0.55),
                sky_horizon: Vec3::new(0.50, 0.55, 0.62),
                ground_bounce: Vec3::new(0.16, 0.14, 0.12),
                fog_density: 0.0,
            },
            pixel: 0.0,
        };
        gallery.pixel = 2.0 * gallery.camera(0.0).tan_half_fov / height as f32;
        Ok(gallery)
    }

    /// Center of an item. Swatches lie in the ground, balls rest on it.
    fn center(&self, i: usize) -> Vec3 {
        let (_, half, step) = self.view.layout();
        let x = ((i % COLUMNS) as f32 - 1.5) * step;
        let z = ((i / COLUMNS) as f32 - 0.5) * step;
        let y = if self.view == View::Balls { half } else { 0.0 };
        Vec3::new(x, y, z)
    }

    /// Distance to the first ball along the ray and which one it is.
    fn ball(&self, ray: &Ray) -> Option<(f32, usize)> {
        let (_, radius, _) = self.view.layout();
        (0..self.surfaces.len())
            .filter_map(|i| {
                let to = self.center(i) - ray.origin;
                let along = to.dot(ray.dir);
                let square = radius * radius - (to - ray.dir * along).length_squared();
                let t = along - square.max(0.0).sqrt();
                (square > 0.0 && t > 1e-4).then_some((t, i))
            })
            .min_by(|a, b| a.0.total_cmp(&b.0))
    }
}

impl Scene for Gallery {
    fn name(&self) -> &'static str {
        self.view.layout().0
    }

    fn description(&self) -> &'static str {
        "procedural surface presets"
    }

    fn camera(&self, _time_sec: f32) -> Camera {
        match self.view {
            View::Balls => Camera::look_at(
                Vec3::new(0.0, 1.35, 2.35),
                Vec3::new(0.0, 0.14, 0.0),
                Vec3::Y,
                30.0,
            ),
            View::Swatches => {
                Camera::look_at(Vec3::new(0.0, 0.62, 0.10), Vec3::ZERO, Vec3::NEG_Z, 24.0)
            }
        }
    }

    fn trace_primary(&self, ray: &Ray, _time_sec: f32) -> Option<Hit> {
        let ground = (ray.dir.y < 0.0).then_some(-ray.origin.y / ray.dir.y);
        let ball = (self.view == View::Balls).then(|| self.ball(ray)).flatten();
        if let Some((t, i)) = ball.filter(|&(t, _)| ground.is_none_or(|g| t < g)) {
            let position = ray.origin + ray.dir * t;
            return Some(Hit {
                t,
                position,
                normal: (position - self.center(i)).normalize_or(Vec3::Y),
                surface_id: i as u16 + 1,
            });
        }
        let t = ground?;
        let position = ray.origin + ray.dir * t;
        let swatch = (0..self.surfaces.len()).find(|&i| {
            let (_, half, _) = self.view.layout();
            let from = (position - self.center(i)).abs();
            self.view == View::Swatches && from.x < half && from.z < half
        });
        Some(Hit {
            t,
            position,
            normal: Vec3::Y,
            surface_id: swatch.map_or(0, |i| i as u16 + 1),
        })
    }

    fn shade_beauty(&self, ray: &Ray, hit: Option<&Hit>, _time_sec: f32) -> Vec3 {
        let Some(hit) = hit else {
            return self.lighting.sky_horizon;
        };
        let shadow = self.shadow(hit);
        let Some(i) = hit.surface_id.checked_sub(1) else {
            let ground = Surface::preset(SurfaceKind::Plaster).sample(Vec3::ZERO, Vec3::Y);
            let mut material = ground.material();
            material.albedo = Vec3::splat(0.12);
            return self
                .lighting
                .shade_beauty(&material, Vec3::Y, -ray.dir, shadow, 1.0);
        };
        let footprint = hit.t * self.pixel;
        let sample =
            self.surfaces[usize::from(i)].sample_filtered(hit.position, hit.normal, footprint);
        self.lighting
            .shade_beauty(&sample.material(), sample.normal, -ray.dir, shadow, 1.0)
    }

    fn shade_clay(&self, ray: &Ray, hit: Option<&Hit>, _time_sec: f32) -> f32 {
        match hit {
            Some(hit) => self
                .lighting
                .shade_clay(hit.normal, -ray.dir, self.shadow(hit), 1.0),
            None => 0.5,
        }
    }
}

impl Gallery {
    fn shadow(&self, hit: &Hit) -> f32 {
        if self.view == View::Swatches {
            return 1.0;
        }
        let ray = Ray {
            origin: hit.position + hit.normal * 1e-3,
            dir: self.lighting.sun_dir,
        };
        f32::from(self.ball(&ray).is_none())
    }
}

fn main() -> io::Result<()> {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let number = |i: usize, default: u32| -> io::Result<u32> {
        args.get(i)
            .map_or(Ok(default), |a| a.parse().map_err(io::Error::other))
    };
    let (width, height, samples) = (number(0, 1280)?, number(1, 720)?, number(2, 4)?);
    let dir = PathBuf::from(args.get(3).map_or("out/surface_gallery", String::as_str));

    for view in [View::Balls, View::Swatches] {
        let gallery = Gallery::new(view, height)?;
        let cfg = RenderConfig {
            width,
            height,
            frame: 0,
            fps: 30,
            samples,
        };
        let out = try_render_dual(&gallery, &CpuRayonBackend::new(), cfg)?;
        let report = QaReport::evaluate(gallery.name(), 0, &out);
        let name = gallery.name();
        // Only now, so that a refused size leaves no directory behind.
        std::fs::create_dir_all(&dir)?;
        out.beauty
            .save_png(dir.join(format!("{name}_beauty.png")))?;
        out.clay.save_png(dir.join(format!("{name}_clay.png")))?;
        report.save_json(dir.join(format!("{name}_qa.json")))?;
        println!("{}", report.to_json());
        if !report.pass {
            return Err(io::Error::other(format!("QA failed for {name}")));
        }
    }
    println!("top row: concrete, limestone, basalt, snow");
    println!("bottom row: plaster, plain weave, twill, soaked limestone");
    Ok(())
}
