//! Exact screen motion from one frame to the next, computed from the scene instead of
//! estimated from the pictures.
//!
//! The ray through the centre of each pixel is traced as in a render with 1 sample per pixel.
//! [Scene::position_at] moves its hit to the time of the next frame, and the camera of that
//! frame projects it. A second ray from that camera tells whether the point is still visible.
//!
//! The motion is that of surface points. Shadows, highlights, fog, clouds and dither move on
//! their own, and motion blur does not change the result, which belongs to the time of the
//! frame. A camera that jumps between the two frames still gives correct motion.
//!
//! [try_render_motion_with] adds what [MotionOptions] asks for: motion of the sky, clouds
//! and water, motion to the previous frame, and masks that leave out hidden pixels and the
//! pixels at the edges of objects. These options follow findings that @kininarunote34
//! (きになるノート LAB) reported from a verification on Linux.

use std::io::{self, ErrorKind, Write};
use std::path::Path;

use glam::{Vec2, Vec3};

use crate::backend::ComputeBackend;
use crate::camera::Camera;
use crate::math::Ray;
use crate::output::replace_file;
use crate::render::{
    BackgroundTarget, Region, RenderConfig, RenderOptions, SampleId, Scene, SceneFrame,
};
use crate::sdf::Hit;

/// Both components of the flow of a pixel without one, the unknown value of `.flo` files.
/// Readers of that format treat magnitudes above 1e9 as unknown.
const UNKNOWN: f32 = 1e10;
const UNKNOWN_ABOVE: f32 = 1e9;

/// Largest difference along the ray between the predicted point and the surface that the next
/// frame shows: this many metres plus [TOLERANCE_PER_M] of the distance. Sphere tracing in the
/// built-in scenes stops less than 4 mm from a surface, which is further along a grazing ray,
/// so a much smaller limit would call visible points hidden. Parts with the same ID that are
/// closer than this behind one another are not told apart.
const TOLERANCE_M: f32 = 0.005;
const TOLERANCE_PER_M: f32 = 0.002;

const BATCH: usize = 64;

/// Two neighbors of one surface belong to different parts if their distances differ by more
/// than this share of the smaller one.
const DEPTH_JUMP: f32 = 0.1;

/// What the next frame shows of the point of a pixel. The number of a variant is its grey
/// value in [MotionField::save_visibility_png].
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[repr(u8)]
pub enum Visibility {
    /// The ray hit nothing, or the scene cannot tell where the point goes.
    Unknown = 0,
    /// The point leaves the picture or is no longer in front of the camera.
    Outside = 64,
    /// Something else is in front of it, or its surface is gone.
    Hidden = 128,
    /// The next frame shows it.
    Visible = 255,
}

/// Motion of every pixel of a frame or region, row by row.
#[derive(Debug, Clone)]
#[non_exhaustive]
pub struct MotionField {
    pub width: u32,
    pub height: u32,
    /// Position in the next frame minus the centre of the pixel, in pixels, X to the right
    /// and Y down. Both are 1e10 if the point has no position in the next frame. Points that
    /// are hidden or outside the picture in front of the camera keep their motion.
    pub flow: Vec<Vec2>,
    pub visibility: Vec<Visibility>,
    /// ID of the surface at the centre of each pixel, 0 for a miss. This can differ from
    /// [crate::render::PixelGeometry], which holds the first sample.
    pub surface_id: Vec<u16>,
}

impl MotionField {
    fn validate(&self) -> io::Result<()> {
        let pixels = u64::from(self.width) * u64::from(self.height);
        let lengths = [
            self.flow.len(),
            self.visibility.len(),
            self.surface_id.len(),
        ];
        if pixels == 0 || lengths.iter().any(|&n| n as u64 != pixels) {
            return Err(invalid("motion buffers do not match the dimensions"));
        }
        Ok(())
    }

    /// Writes [Self::flow] as a Middlebury `.flo` file, which OpenCV reads with
    /// `readOpticalFlow`. The file replaces `path` as in
    /// [crate::render::ImageBuffer::save_png].
    pub fn save_flo<P: AsRef<Path>>(&self, path: P) -> io::Result<()> {
        self.validate()?;
        replace_file(path.as_ref(), |writer| {
            writer.write_all(b"PIEH")?;
            // Both fit: [RenderConfig::validate] limits each side to 32768.
            writer.write_all(&self.width.to_le_bytes())?;
            writer.write_all(&self.height.to_le_bytes())?;
            for flow in &self.flow {
                writer.write_all(&flow.x.to_le_bytes())?;
                writer.write_all(&flow.y.to_le_bytes())?;
            }
            Ok(())
        })
    }

    /// Writes [Self::visibility] as an 8-bit grey PNG with the values of [Visibility].
    pub fn save_visibility_png<P: AsRef<Path>>(&self, path: P) -> io::Result<()> {
        self.validate()?;
        let bytes: Vec<u8> = self.visibility.iter().map(|&v| v as u8).collect();
        let size = (self.width, self.height);
        save_grey(path.as_ref(), size, png::BitDepth::Eight, &bytes)
    }

    /// Writes [Self::surface_id] as a 16-bit grey PNG.
    pub fn save_surface_id_png<P: AsRef<Path>>(&self, path: P) -> io::Result<()> {
        self.validate()?;
        let bytes: Vec<u8> = self
            .surface_id
            .iter()
            .flat_map(|id| id.to_be_bytes())
            .collect();
        let size = (self.width, self.height);
        save_grey(path.as_ref(), size, png::BitDepth::Sixteen, &bytes)
    }
}

/// What [try_render_motion_with] computes beyond [try_render_motion]. The default computes
/// nothing more.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct MotionOptions {
    /// Ask [Scene::background_position_at] about pixels that have no motion otherwise. Of the
    /// built-in scenes, it gives motion to the sky, the clouds and the water. This motion is
    /// an approximation: a cloud moves as one point at its mean depth, and water drifts
    /// with its ripples while the waves lift it.
    pub background: bool,
    /// Also compute the motion of each pixel to the previous frame. Frame 0 has none, so all
    /// its pixels are [Visibility::Unknown].
    pub backward: bool,
    /// Also mark the pixels whose motion can safely be used to warp a picture, see
    /// [Validity]. This traces one more primary ray per pixel for this frame and for each
    /// other one.
    pub validity: bool,
}

/// Whether a picture of the other frame can be warped onto a pixel. The number of a variant
/// is its grey value in [ValidityMask::save_png]. The first three have the values of
/// [Visibility].
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[repr(u8)]
pub enum Validity {
    /// The motion is unknown.
    Unknown = 0,
    /// The point leaves the picture or region, or a bilinear read at its target would. Such
    /// a read uses the pixels at the floor and the ceiling of the target, so even a
    /// rounding error of the flow can put a pixel at the border here.
    Outside = 64,
    /// The other frame does not show the point: it is occluded or its surface is gone.
    Hidden = 128,
    /// The other frame shows the point, but this pixel or one that a bilinear read at its
    /// target uses lies at an edge. There, a pixel of an anti-aliased picture mixes
    /// foreground and background.
    Boundary = 192,
    /// Visible, and away from edges in both frames.
    Valid = 255,
}

/// One [Validity] per pixel, row by row.
///
/// A pixel lies at an edge if one of its eight neighbors shows another surface ID, or the
/// same one at a distance that differs by more than 10%. Parts thinner than a pixel that no
/// ray through a pixel center hits are not seen.
#[derive(Debug, Clone)]
#[non_exhaustive]
pub struct ValidityMask {
    pub width: u32,
    pub height: u32,
    pub values: Vec<Validity>,
}

impl ValidityMask {
    /// Writes [Self::values] as an 8-bit grey PNG with the values of [Validity].
    pub fn save_png<P: AsRef<Path>>(&self, path: P) -> io::Result<()> {
        let pixels = u64::from(self.width) * u64::from(self.height);
        if pixels == 0 || self.values.len() as u64 != pixels {
            return Err(invalid("the mask does not match the dimensions"));
        }
        let bytes: Vec<u8> = self.values.iter().map(|&v| v as u8).collect();
        save_grey(
            path.as_ref(),
            (self.width, self.height),
            png::BitDepth::Eight,
            &bytes,
        )
    }
}

/// The result of [try_render_motion_with].
#[derive(Debug, Clone)]
#[non_exhaustive]
pub struct MotionOutput {
    /// Motion to the next frame.
    pub forward: MotionField,
    /// Motion to the previous frame, with [MotionOptions::backward]. It has the same
    /// meaning as [Self::forward] with "previous" for "next". To warp the previous picture
    /// onto this one, read it at each pixel center plus its flow.
    pub backward: Option<MotionField>,
    /// With [MotionOptions::validity], for [Self::forward].
    pub forward_validity: Option<ValidityMask>,
    /// With [MotionOptions::validity] and [MotionOptions::backward], for [Self::backward].
    pub backward_validity: Option<ValidityMask>,
}

fn save_grey(
    path: &Path,
    (width, height): (u32, u32),
    depth: png::BitDepth,
    bytes: &[u8],
) -> io::Result<()> {
    replace_file(path, |writer| {
        let mut encoder = png::Encoder::new(writer, width, height);
        encoder.set_color(png::ColorType::Grayscale);
        encoder.set_depth(depth);
        let mut png_writer = encoder.write_header().map_err(io::Error::other)?;
        png_writer
            .write_image_data(bytes)
            .map_err(io::Error::other)?;
        png_writer.finish().map_err(io::Error::other)
    })
}

fn invalid(message: &'static str) -> io::Error {
    io::Error::new(ErrorKind::InvalidInput, message)
}

fn bad_scene(message: &'static str) -> io::Error {
    io::Error::new(ErrorKind::InvalidData, message)
}

/// Motion from frame `cfg.frame` to the next one, for the whole frame or for `region` of it.
/// [RenderConfig::samples] is checked but does not change the result, which has the same bits
/// at any thread count. A pixel with a known motion needs a second primary ray.
///
/// This is [try_render_motion_with] without options, and returns its forward motion.
///
/// Returns [ErrorKind::InvalidInput] for an invalid configuration or region, or if there is
/// no next frame number, and [ErrorKind::InvalidData] if the scene returns values that are
/// not finite.
pub fn try_render_motion<S: Scene + ?Sized, B: ComputeBackend + ?Sized>(
    scene: &S,
    backend: &B,
    cfg: RenderConfig,
    region: Option<Region>,
) -> io::Result<MotionField> {
    let options = MotionOptions::default();
    try_render_motion_with(scene, backend, cfg, region, options).map(|output| output.forward)
}

/// [try_render_motion] with [MotionOptions]. The result has the same bits at any thread
/// count, and the errors are the same.
///
/// ```
/// use symplect3d::backend::CpuRayonBackend;
/// use symplect3d::motion::{try_render_motion_with, MotionOptions, Validity};
/// use symplect3d::render::RenderConfig;
/// use symplect3d::scenes::BuiltinScene;
///
/// let scene = BuiltinScene::SnowShoreMacro.build();
/// let cfg = RenderConfig { width: 64, height: 36, frame: 1, fps: 30, samples: 1 };
/// let options = MotionOptions { background: true, backward: true, validity: true };
/// let output = try_render_motion_with(scene.as_ref(), &CpuRayonBackend::new(), cfg, None, options)?;
/// let (flow, mask) = (&output.forward.flow, output.forward_validity.unwrap());
/// // Warp errors are meaningful where the mask says so.
/// let usable = mask.values.iter().zip(flow).filter(|(&v, _)| v == Validity::Valid).count();
/// assert!(usable > 0 && output.backward.is_some());
/// # Ok::<(), std::io::Error>(())
/// ```
pub fn try_render_motion_with<S: Scene + ?Sized, B: ComputeBackend + ?Sized>(
    scene: &S,
    backend: &B,
    cfg: RenderConfig,
    region: Option<Region>,
    options: MotionOptions,
) -> io::Result<MotionOutput> {
    RenderOptions {
        region,
        ..Default::default()
    }
    .validate(&cfg)?;
    let next = RenderConfig {
        frame: cfg
            .frame
            .checked_add(1)
            .ok_or_else(|| invalid("the last u32 frame has no next frame"))?,
        ..cfg
    };
    let previous = cfg
        .frame
        .checked_sub(1)
        .map(|frame| RenderConfig { frame, ..cfg });
    let region = region.unwrap_or(Region {
        x: 0,
        y: 0,
        width: cfg.width,
        height: cfg.height,
    });
    let now = scene.prepare_frame(cfg)?;
    // Edges need the neighbors of the pixels of the region, where the frame has them.
    let grid = Grid::around(region, cfg);
    let edges = match options.validity {
        true => Some(grid.trace(scene, backend, now.as_ref(), cfg)?),
        false => None,
    };
    let other = |to: Option<RenderConfig>| -> io::Result<(MotionField, Option<ValidityMask>)> {
        let then = match to {
            Some(to) => Some((to, scene.prepare_frame(to)?)),
            None => None,
        };
        let pass = Pass {
            scene,
            cfg,
            now: now.as_ref(),
            then: then.as_ref().map(|(to, frame)| (*to, frame.as_ref())),
            background: options.background,
        };
        let field = pass.render(backend, region)?;
        let mask = match (&edges, &then) {
            (Some(edges), Some((to, frame))) => {
                let seen = grid.trace(scene, backend, frame.as_ref(), *to)?;
                Some(validity(&field, region, grid, edges, &seen))
            }
            // Without another frame, nothing is known.
            (Some(_), None) => Some(ValidityMask {
                width: field.width,
                height: field.height,
                values: vec![Validity::Unknown; field.visibility.len()],
            }),
            (None, _) => None,
        };
        Ok((field, mask))
    };
    let (forward, forward_validity) = other(Some(next))?;
    let (backward, backward_validity) = match options.backward {
        true => {
            let (field, mask) = other(previous)?;
            (Some(field), mask)
        }
        false => (None, None),
    };
    Ok(MotionOutput {
        forward,
        backward,
        forward_validity,
        backward_validity,
    })
}

/// A part of the frame whose surfaces tell where edges are.
#[derive(Clone, Copy)]
struct Grid {
    x: u32,
    y: u32,
    width: u32,
    height: u32,
}

/// The surfaces that one frame shows on a [Grid].
struct Surfaces {
    id: Vec<u16>,
    /// Whether each pixel lies at an edge.
    edge: Vec<bool>,
}

impl Grid {
    /// `region` and one more pixel on each side, as far as the frame goes.
    fn around(region: Region, cfg: RenderConfig) -> Self {
        let (x, y) = (region.x.saturating_sub(1), region.y.saturating_sub(1));
        Self {
            x,
            y,
            width: (region.x + region.width + 1).min(cfg.width) - x,
            height: (region.y + region.height + 1).min(cfg.height) - y,
        }
    }

    fn trace<S: Scene + ?Sized, B: ComputeBackend + ?Sized>(
        self,
        scene: &S,
        backend: &B,
        frame: &dyn SceneFrame,
        cfg: RenderConfig,
    ) -> io::Result<Surfaces> {
        let camera = scene.camera(cfg.time_sec());
        let (w, h) = (self.width as usize, self.height as usize);
        let mut id = vec![0u16; w * h];
        let mut distance = vec![f32::INFINITY; w * h];
        let mut rows: Vec<_> = id
            .chunks_exact_mut(w)
            .zip(distance.chunks_exact_mut(w))
            .collect();
        backend.try_for_each_mut(&mut rows, |y, (id, distance)| {
            let py = self.y + y as u32;
            let rays: Vec<_> = (self.x..self.x + self.width)
                .map(|x| camera.ray(x, py, cfg.width, cfg.height, (0.5, 0.5)))
                .collect();
            if !rays.iter().all(Ray::is_finite) {
                return Err(bad_scene("non-finite camera ray"));
            }
            let mut hits = vec![None; w];
            frame.trace_batch(&rays, &mut hits);
            for (x, hit) in hits.iter().enumerate() {
                let Some(hit) = hit else { continue };
                check(hit)?;
                (id[x], distance[x]) = (hit.surface_id, hit.t);
            }
            Ok(())
        })?;
        let edge = (0..w * h)
            .map(|i| {
                let (x, y) = (i % w, i / w);
                (y.saturating_sub(1)..(y + 2).min(h)).any(|ny| {
                    (x.saturating_sub(1)..(x + 2).min(w)).any(|nx| {
                        let n = ny * w + nx;
                        let (a, b) = (distance[i], distance[n]);
                        id[n] != id[i]
                            || a.is_finite() != b.is_finite()
                            || (a - b).abs() > DEPTH_JUMP * a.min(b)
                    })
                })
            })
            .collect();
        Ok(Surfaces { id, edge })
    }
}

/// The first and last pixel that a bilinear read uses along an axis of `len` pixels, `flow`
/// pixels from the center of `pixel`: the floor and the ceiling of the target. None if
/// either lies outside. The sum is taken in integers, so that rounding cannot move the
/// target onto a neighboring center.
fn footprint(pixel: usize, flow: f32, len: u32) -> Option<[usize; 2]> {
    let pixel = pixel as i64;
    let low = pixel + flow.floor() as i64;
    let high = pixel + flow.ceil() as i64;
    (low >= 0 && high < i64::from(len)).then_some([low as usize, high as usize])
}

/// [Validity] of each pixel of `field`, from the surfaces of its frame and of the other one.
fn validity(
    field: &MotionField,
    region: Region,
    grid: Grid,
    now: &Surfaces,
    then: &Surfaces,
) -> ValidityMask {
    let w = field.width as usize;
    let place = |x: usize, y: usize| {
        let (x, y) = (
            x + (region.x - grid.x) as usize,
            y + (region.y - grid.y) as usize,
        );
        y * grid.width as usize + x
    };
    let values = (0..field.visibility.len())
        .map(|i| match field.visibility[i] {
            Visibility::Unknown => Validity::Unknown,
            Visibility::Outside => Validity::Outside,
            Visibility::Hidden => Validity::Hidden,
            Visibility::Visible => {
                let (x, y) = (i % w, i / w);
                let flow = field.flow[i];
                let across = footprint(x, flow.x, field.width);
                let down = footprint(y, flow.y, field.height);
                let (Some(across), Some(down)) = (across, down) else {
                    return Validity::Outside;
                };
                let id = field.surface_id[i];
                let mixed = down.into_iter().any(|ty| {
                    across.into_iter().any(|tx| {
                        let t = place(tx, ty);
                        then.edge[t] || then.id[t] != id
                    })
                });
                if now.edge[place(x, y)] || mixed {
                    Validity::Boundary
                } else {
                    Validity::Valid
                }
            }
        })
        .collect();
    ValidityMask {
        width: field.width,
        height: field.height,
        values,
    }
}

/// This frame and the one that the motion goes to.
struct Pass<'a, S: ?Sized> {
    scene: &'a S,
    cfg: RenderConfig,
    now: &'a dyn SceneFrame,
    /// None before frame 0.
    then: Option<(RenderConfig, &'a dyn SceneFrame)>,
    background: bool,
}

/// Consecutive pixels of one row.
struct Row<'a> {
    flow: &'a mut [Vec2],
    visibility: &'a mut [Visibility],
    surface_id: &'a mut [u16],
}

/// A point that the other frame may show.
struct Query {
    pixel: usize,
    /// The surface and its distance along the ray, or None for the sky and for a direction,
    /// where the ray must meet nothing.
    surface: Option<(u16, f32)>,
}

fn check(hit: &Hit) -> io::Result<()> {
    if !hit.t.is_finite() || hit.t < 0.0 || !hit.position.is_finite() || !hit.normal.is_finite() {
        return Err(bad_scene("invalid primary hit"));
    }
    Ok(())
}

/// `v` with length 1. Dividing by the largest component first keeps the squares of a huge
/// or tiny vector within the range of f32.
fn unit(v: Vec3) -> Vec3 {
    (v / v.abs().max_element()).normalize()
}

/// Where the camera shows `target`, as in [Camera::project].
fn project(camera: Camera, target: BackgroundTarget, width: u32, height: u32) -> Option<Vec3> {
    match target {
        BackgroundTarget::Point(point) => camera.project(point, width, height),
        // A direction is a point as seen from the camera at the origin.
        BackgroundTarget::Direction(dir) => Camera {
            position: Vec3::ZERO,
            ..camera
        }
        .project(dir, width, height),
    }
}

impl<S: Scene + ?Sized> Pass<'_, S> {
    fn render<B: ComputeBackend + ?Sized>(
        &self,
        backend: &B,
        region: Region,
    ) -> io::Result<MotionField> {
        let w = region.width as usize;
        let pixels = w * region.height as usize;
        let mut field = MotionField {
            width: region.width,
            height: region.height,
            flow: vec![Vec2::splat(UNKNOWN); pixels],
            visibility: vec![Visibility::Unknown; pixels],
            surface_id: vec![0; pixels],
        };
        let mut rows: Vec<_> = field
            .flow
            .chunks_exact_mut(w)
            .zip(field.visibility.chunks_exact_mut(w))
            .zip(field.surface_id.chunks_exact_mut(w))
            .collect();
        backend.try_for_each_mut(&mut rows, |y, ((flow, visibility), surface_id)| {
            let py = region.y + y as u32;
            for start in (0..w).step_by(BATCH) {
                let end = w.min(start + BATCH);
                self.trace(
                    region.x + start as u32,
                    py,
                    Row {
                        flow: &mut flow[start..end],
                        visibility: &mut visibility[start..end],
                        surface_id: &mut surface_id[start..end],
                    },
                )?;
            }
            Ok::<_, io::Error>(())
        })?;
        Ok(field)
    }

    fn trace(&self, x: u32, y: u32, row: Row) -> io::Result<()> {
        let RenderConfig { width, height, .. } = self.cfg;
        let from = self.cfg.time_sec();
        let camera = self.scene.camera(from);
        let ids: Vec<_> = (x..x + row.flow.len() as u32)
            .map(|x| SampleId { x, y, sample: 0 })
            .collect();
        let rays: Vec<_> = ids
            .iter()
            .map(|id| camera.ray(id.x, y, width, height, (0.5, 0.5)))
            .collect();
        if !rays.iter().all(Ray::is_finite) {
            return Err(bad_scene("non-finite camera ray"));
        }
        let mut hits = vec![None; rays.len()];
        self.now.trace_samples(&rays, &ids, &mut hits);
        for (pixel, hit) in hits.iter().enumerate() {
            let Some(hit) = hit else { continue };
            check(hit)?;
            row.surface_id[pixel] = hit.surface_id;
        }
        let Some((then_cfg, then)) = self.then else {
            return Ok(());
        };
        let to = then_cfg.time_sec();
        let then_camera = self.scene.camera(to);

        let mut queries = Vec::new();
        let mut back = Vec::new();
        for (pixel, hit) in hits.iter().enumerate() {
            let surface_point = hit
                .as_ref()
                .and_then(|hit| self.scene.position_at(hit, from, to))
                .map(BackgroundTarget::Point);
            let target = surface_point.or_else(|| {
                let ray = &rays[pixel];
                self.background
                    .then(|| {
                        self.scene
                            .background_position_at(ray, hit.as_ref(), from, to)
                    })
                    .flatten()
            });
            let Some(target) = target else { continue };
            let (BackgroundTarget::Point(at) | BackgroundTarget::Direction(at)) = target;
            if !at.is_finite() {
                return Err(bad_scene(if to < from {
                    "non-finite position in the previous frame"
                } else {
                    "non-finite position in the next frame"
                }));
            }
            let target = match target {
                BackgroundTarget::Direction(dir) => BackgroundTarget::Direction(unit(dir)),
                point => point,
            };
            row.visibility[pixel] = Visibility::Outside;
            let Some(seen) = project(then_camera, target, width, height) else {
                continue;
            };
            let flow = seen.truncate() - Vec2::new(ids[pixel].x as f32 + 0.5, y as f32 + 0.5);
            if flow.abs().max_element() >= UNKNOWN_ABOVE {
                continue;
            }
            row.flow[pixel] = flow;
            let inside = seen.x >= 0.0 && seen.y >= 0.0;
            if !(inside && seen.x < width as f32 && seen.y < height as f32) {
                continue;
            }
            let (dir, surface) = match target {
                BackgroundTarget::Point(point) => {
                    let way: Vec3 = point - then_camera.position;
                    let distance = way.length();
                    let surface = hit.as_ref().map(|hit| (hit.surface_id, distance));
                    (way / distance, surface)
                }
                // Every surface lies in front of something infinitely far away, so the ray
                // must meet nothing.
                BackgroundTarget::Direction(dir) => (dir, None),
            };
            let ray = Ray {
                origin: then_camera.position,
                dir,
            };
            if !ray.is_finite() {
                return Err(bad_scene("non-finite camera ray"));
            }
            row.visibility[pixel] = Visibility::Hidden;
            queries.push(Query { pixel, surface });
            back.push(ray);
        }

        let mut seen = vec![None; back.len()];
        then.trace_batch(&back, &mut seen);
        for (query, hit) in queries.iter().zip(&seen) {
            if let Some(hit) = hit {
                check(hit)?;
            }
            let visible = match (query.surface, hit) {
                (None, hit) => hit.is_none(),
                (Some((surface_id, distance)), Some(hit)) => {
                    let tolerance = TOLERANCE_M + TOLERANCE_PER_M * distance;
                    hit.surface_id == surface_id && (hit.t - distance).abs() <= tolerance
                }
                (Some(_), None) => false,
            };
            if visible {
                row.visibility[query.pixel] = Visibility::Visible;
            }
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::footprint;

    #[test]
    fn a_bilinear_read_uses_the_floor_and_the_ceiling_of_its_target() {
        for (pixel, flow, expected) in [
            (3, 0.0, Some([3, 3])),
            (3, 0.5, Some([3, 4])),
            (3, -0.0001, Some([2, 3])),
            (3, 0.0001, Some([3, 4])),
            (3, -1e-30, Some([2, 3])),
            (0, -1.0 / 2048.0, None),
            (0, -0.5, None),
            (9, 0.0, Some([9, 9])),
            (9, 0.0001, None),
        ] {
            assert_eq!(footprint(pixel, flow, 10), expected, "{pixel} {flow}");
        }
    }
}
