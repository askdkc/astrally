//! Dual-pass Beauty & Clay renderer guaranteeing exact 0 px geometry parity
//! and 0 chroma offset neutral grey Clay, with 1-frame hard-cut timeline support.

use std::convert::Infallible;
use std::io::{self, ErrorKind, Write};
use std::num::NonZeroU32;
use std::path::Path;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Mutex, OnceLock, PoisonError};

use glam::{DVec3, Vec3};

use crate::backend::{try_for_each_in_order, ComputeBackend};
use crate::camera::{Camera, Lens};
use crate::color::{BlockQuantizer, Lanes, ToneMapper, BLOCK};
use crate::denoise::{self, DenoiseConfig, Guides};
use crate::hdr::{AovBuffers, HdrImage};
use crate::math::{hash_u32, Ray};
use crate::output::replace_file;
use crate::post::{bloom_region, BloomConfig, ExposureSettings};
use crate::sampling::{AdaptiveSampling, Agreement, SamplePattern, Sampler, Spread};
use crate::sdf::Hit;

/// Which pass(es) to output.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum RenderPass {
    Beauty,
    Clay,
    Both,
    Split,
    /// One image per frame selected by a [TimelineSchedule].
    Timeline,
}

/// 1-frame hard-cut Beauty <=> Clay schedule (e.g. Clay windows at [240..390) and [630..750)).
#[derive(Debug, Clone)]
pub struct TimelineSchedule {
    pub fps: u32,
    pub total_frames: u32,
    /// Inclusive-start, exclusive-end frame ranges rendered as Clay.
    pub clay_windows: Vec<(u32, u32)>,
}

impl TimelineSchedule {
    pub fn default_30s() -> Self {
        Self::for_fps(30).expect("30 fps fits the 30-second schedule")
    }

    /// A 30-second sequence with Clay from 8 to 13 and 21 to 25 seconds.
    /// Window ends are exclusive, including when rendering a subsequence.
    pub fn for_fps(fps: u32) -> Option<Self> {
        if fps == 0 {
            return None;
        }
        Some(Self {
            fps,
            total_frames: fps.checked_mul(30)?,
            clay_windows: vec![(8 * fps, 13 * fps), (21 * fps, 25 * fps)],
        })
    }

    /// Returns true if frame is a Clay frame, false for Beauty.
    /// Transitions occur cleanly in 1 frame (hard cut, zero cross-fade).
    #[inline]
    pub fn is_clay_frame(&self, frame: u32) -> bool {
        self.clay_windows
            .iter()
            .any(|&(start, end)| frame >= start && frame < end)
    }

    /// Frame timestamp in seconds.
    #[inline]
    pub fn time_sec(&self, frame: u32) -> f32 {
        frame as f32 / self.fps.max(1) as f32
    }
}

/// First sample of each pixel, shared identically by Beauty and Clay.
/// Misses use zero for both fields. Other samples contribute to RGB only.
#[derive(Debug, Clone, Copy, Default)]
pub struct PixelGeometry {
    pub surface_id: u16,
    pub depth: f32,
}

/// Rendered 8-bit RGB image buffer.
#[derive(Debug, Clone)]
pub struct ImageBuffer {
    pub width: u32,
    pub height: u32,
    /// Tightly packed RGB8 bytes (len == width * height * 3).
    pub rgb: Vec<u8>,
}

impl ImageBuffer {
    /// Allocates a black image. Use [Self::try_new] for untrusted dimensions.
    pub fn new(width: u32, height: u32) -> Self {
        Self::try_new(width, height).expect("invalid RGB image size")
    }

    pub fn try_new(width: u32, height: u32) -> io::Result<Self> {
        let pixels = pixel_count(width, height)?;
        Ok(Self {
            width,
            height,
            rgb: vec![0; pixels * 3],
        })
    }

    pub(crate) fn validate(&self) -> io::Result<()> {
        if self.rgb.len() != pixel_count(self.width, self.height)? * 3 {
            return Err(invalid("RGB length does not match the image dimensions"));
        }
        Ok(())
    }

    /// Writes the RGB8 buffer as a lossless PNG file.
    ///
    /// A new or regular file appears at `path` only when it is complete. Links, devices, files
    /// with several hard links or with another owner or group, and files beside which no
    /// temporary file can be created are written in place, so a failure can leave a partial
    /// file. A replaced file keeps its permission bits, but not its access control list or
    /// extended attributes. If the rename fails, the error names the `.symplect3d-*.tmp` file
    /// that may hold the new contents.
    pub fn save_png<P: AsRef<Path>>(&self, path: P) -> std::io::Result<()> {
        self.validate()?;
        // Streamed rather than through encode_png, which would hold a second compressed copy.
        replace_file(path.as_ref(), |writer| self.write_png(writer))
    }

    /// Compresses the image into the bytes that [Self::save_png] writes, without touching the
    /// file system. Several images can be compressed at the same time and then written in a
    /// chosen order. The result holds the whole PNG in memory.
    pub fn encode_png(&self) -> io::Result<EncodedPng> {
        self.validate()?;
        let mut bytes = Vec::new();
        self.write_png(&mut bytes)?;
        Ok(EncodedPng { bytes })
    }

    /// The buffer must be valid.
    fn write_png(&self, writer: impl Write) -> io::Result<()> {
        let mut encoder = png::Encoder::new(writer, self.width, self.height);
        encoder.set_color(png::ColorType::Rgb);
        encoder.set_depth(png::BitDepth::Eight);
        let mut png_writer = encoder.write_header().map_err(io::Error::other)?;
        png_writer
            .write_image_data(&self.rgb)
            .map_err(io::Error::other)?;
        png_writer.finish().map_err(io::Error::other)
    }
}

/// A compressed PNG in memory, made by [ImageBuffer::encode_png].
#[derive(Debug, Clone)]
pub struct EncodedPng {
    bytes: Vec<u8>,
}

impl EncodedPng {
    /// Writes the PNG with the guarantees and exceptions of [ImageBuffer::save_png].
    pub fn save<P: AsRef<Path>>(&self, path: P) -> io::Result<()> {
        replace_file(path.as_ref(), |writer| writer.write_all(&self.bytes))
    }
}

/// Paired Beauty + Clay render output with shared exact geometry buffer and hash.
#[derive(Debug, Clone)]
pub struct DualRenderOutput {
    pub beauty: ImageBuffer,
    pub clay: ImageBuffer,
    pub geometry: Vec<PixelGeometry>,
    pub geometry_hash: u64,
}

/// What [try_render_layers] renders: the pair and the images that [RenderOptions] asks for.
#[derive(Debug, Clone)]
#[non_exhaustive]
pub struct RenderLayers {
    /// The output of [try_render_with] without the extra images.
    pub pair: DualRenderOutput,
    /// Clay of what lies behind transparent first surfaces, asked for with
    /// [RenderOptions::clay_behind]. Every sample without a value of
    /// [SceneFrame::shade_clay_behind] counts with its normal Clay. `None` if it was not
    /// asked for, or if no sample of the rendered region returned a value. The image would
    /// then have the bytes of [DualRenderOutput::clay]. [RenderOptions::denoise] leaves this
    /// image alone.
    pub clay_behind: Option<ImageBuffer>,
    /// Mean Beauty radiance of the samples, asked for with [RenderOptions::hdr]. It comes
    /// before exposure, bloom and tone mapping, so all three can be changed without tracing
    /// again: [HdrImage::expose], then [bloom](crate::post::bloom), then
    /// [HdrImage::tone_map] give the bytes of [DualRenderOutput::beauty]. With
    /// [RenderOptions::denoise] it is the denoised image. With [RenderOptions::region] it
    /// holds the region only, so a bloom made from it misses the halos of lights just
    /// outside, and the bytes near the border can differ.
    pub beauty_hdr: Option<HdrImage>,
    /// Mean Clay luminance in all three channels, before its own compression to 8 bits.
    /// Asked for with [RenderOptions::hdr], and denoised like [Self::beauty_hdr].
    pub clay_hdr: Option<HdrImage>,
    /// Asked for with [RenderOptions::aovs].
    pub aovs: Option<AovBuffers>,
    /// Samples that each pixel got, with [RenderOptions::adaptive].
    pub sample_counts: Option<Vec<u32>>,
}

/// Rendering configuration.
#[derive(Debug, Clone, Copy)]
pub struct RenderConfig {
    pub width: u32,
    pub height: u32,
    pub frame: u32,
    pub fps: u32,
    pub samples: u32,
}

/// Limit of the precision of f32 sample indices.
const MAX_SAMPLES: u32 = 1 << 24;

/// Part of a frame in pixels, counted from the upper left corner.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Region {
    pub x: u32,
    pub y: u32,
    pub width: u32,
    pub height: u32,
}

/// Optional parts of a render. The default renders the whole frame at one moment.
#[derive(Debug, Clone, Copy, Default)]
#[non_exhaustive]
pub struct RenderOptions {
    /// Render only this part of the frame. The buffers and [DualRenderOutput::geometry_hash]
    /// are those of the region. Each pixel has the bits that it has in the whole frame.
    /// [RenderConfig::width] and [RenderConfig::height] still describe the whole frame and
    /// must be within its size limits.
    pub region: Option<Region>,
    /// Motion blur. The shutter stays open for `1 / part` of the frame interval, from the
    /// time of the frame on. 1 is a shutter of 360 degrees and 2 one of 180 degrees.
    ///
    /// Every sample of a pixel sees its own moment. With `k = samples * part`, the renderer
    /// calls [Scene::prepare_frame] once per sample `s`, with frame `frame * k + s` at
    /// `fps * k` frames per second, and traces and shades that sample with the result.
    /// Sample 0 gets the [RenderConfig] of the render itself, so 1 sample per pixel gives
    /// the picture without blur, and [DualRenderOutput::geometry_hash] is that of the
    /// picture without blur at any sample count. Both numbers must fit `u32`.
    ///
    /// Limits:
    /// - A moving shape shows as up to `samples` sharp copies, not as a continuous smear.
    ///   The copies separate when the shape moves further than about `samples` times its
    ///   size during the exposure.
    /// - All `samples` prepared frames exist at once, so the time and the memory of
    ///   preparation grow with the sample count.
    /// - A scene that uses [RenderConfig::frame] as an index into stored states gets other
    ///   numbers here. It has to take its moment from [RenderConfig::time_sec].
    /// - The camera stands still at the time of the frame, unless [Self::moving_camera] is
    ///   set.
    /// - The moments have the precision of [RenderConfig::time_sec], an `f32`.
    pub shutter: Option<NonZeroU32>,
    /// Also render [RenderLayers::clay_behind]. Only [try_render_layers] can return it, so
    /// [try_render_with] returns [ErrorKind::InvalidInput] if this is set.
    pub clay_behind: bool,
    /// Depth of field. Every sample starts at its own point of the lens, and Beauty and Clay
    /// share its ray. The points spread evenly over the lens and depend only on the pixel of
    /// the whole frame, the sample and [RenderConfig::frame].
    ///
    /// Sample 0 starts at the center of the lens. [DualRenderOutput::geometry] and its hash
    /// are therefore those of the picture without a lens, and 1 sample per pixel shows no
    /// blur. The sharp sample is `1 / samples` of a pixel, visible as a faint sharp picture
    /// at low sample counts. [Self::lens_every_sample] removes it.
    pub lens: Option<Lens>,
    /// Spread sample 0 over [Self::lens] too. The blur is then free of the sharp picture, but
    /// the geometry and its hash are those of blurred rays. Needs [Self::lens].
    pub lens_every_sample: bool,
    /// Blur by the motion of the camera. Every sample after the first gets the
    /// [Scene::camera] of its own moment of [Self::shutter], which this needs. The scene must
    /// not cut to another view during the exposure.
    pub moving_camera: bool,
    /// Exposure of Beauty before bloom and tone mapping. `None` leaves the radiance alone.
    pub exposure: Option<ExposureSettings>,
    /// The curve of Beauty. Clay keeps its own.
    pub tone_mapper: ToneMapper,
    /// Bloom of Beauty. With [Self::region], the pixels of [BloomConfig::area] are traced
    /// too, so that light from outside of the region reaches into it. They take time and
    /// memory, and an error there stops the render.
    pub bloom: Option<BloomConfig>,
    /// Also return [RenderLayers::beauty_hdr] and [RenderLayers::clay_hdr]. Like
    /// [Self::clay_behind], this needs [try_render_layers].
    pub hdr: bool,
    /// Also return [RenderLayers::aovs]. Like [Self::clay_behind], this needs
    /// [try_render_layers].
    pub aovs: bool,
    /// How the samples spread over the pixel and over [Self::lens]. Sample 0 is the same with
    /// every pattern, unless [Self::lens_every_sample] moves it on the lens.
    pub pattern: SamplePattern,
    /// Stop sampling a pixel as soon as its samples agree. [RenderConfig::samples] is then the
    /// most that a pixel can get. Sample 0 and with it [DualRenderOutput::geometry] stay the
    /// same. [Self::clay_behind] has no say in when to stop, so that it cannot change the pair.
    ///
    /// With [Self::shutter], sample 0 keeps the moment of the frame, and the others take
    /// theirs in the order of the van der Corput sequence instead of one after another. The
    /// first few samples thus see the whole exposure. A pixel that skips a moving thing in all
    /// of them stops without it.
    pub adaptive: Option<AdaptiveSampling>,
    /// Remove the grain of Beauty and Clay before exposure, bloom and tone mapping. With
    /// [Self::region], the pixels of [DenoiseConfig::area] are traced too, as for
    /// [Self::bloom]. The filter calls [SceneFrame::albedo].
    pub denoise: Option<DenoiseConfig>,
}

impl RenderOptions {
    /// Sets [Self::region].
    pub fn region(mut self, region: Region) -> Self {
        self.region = Some(region);
        self
    }

    /// Sets [Self::shutter].
    pub fn shutter(mut self, part: NonZeroU32) -> Self {
        self.shutter = Some(part);
        self
    }

    /// Sets [Self::clay_behind].
    pub fn clay_behind(mut self) -> Self {
        self.clay_behind = true;
        self
    }

    /// Sets [Self::lens].
    pub fn lens(mut self, lens: Lens) -> Self {
        self.lens = Some(lens);
        self
    }

    /// Sets [Self::lens_every_sample].
    pub fn lens_every_sample(mut self) -> Self {
        self.lens_every_sample = true;
        self
    }

    /// Sets [Self::moving_camera].
    pub fn moving_camera(mut self) -> Self {
        self.moving_camera = true;
        self
    }

    /// Sets [Self::exposure].
    pub fn exposure(mut self, exposure: ExposureSettings) -> Self {
        self.exposure = Some(exposure);
        self
    }

    /// Sets [Self::tone_mapper].
    pub fn tone_mapper(mut self, tone_mapper: ToneMapper) -> Self {
        self.tone_mapper = tone_mapper;
        self
    }

    /// Sets [Self::bloom].
    pub fn bloom(mut self, bloom: BloomConfig) -> Self {
        self.bloom = Some(bloom);
        self
    }

    /// Sets [Self::hdr].
    pub fn hdr(mut self) -> Self {
        self.hdr = true;
        self
    }

    /// Sets [Self::aovs].
    pub fn aovs(mut self) -> Self {
        self.aovs = true;
        self
    }

    /// Sets [Self::pattern].
    pub fn pattern(mut self, pattern: SamplePattern) -> Self {
        self.pattern = pattern;
        self
    }

    /// Sets [Self::adaptive].
    pub fn adaptive(mut self, adaptive: AdaptiveSampling) -> Self {
        self.adaptive = Some(adaptive);
        self
    }

    /// Sets [Self::denoise].
    pub fn denoise(mut self, denoise: DenoiseConfig) -> Self {
        self.denoise = Some(denoise);
        self
    }

    /// Checks `cfg` and the options that depend on it, without a scene. [try_render_layers]
    /// does the same before it does anything else.
    pub fn validate(&self, cfg: &RenderConfig) -> io::Result<()> {
        cfg.validate()?;
        if let Some(r) = self.region {
            let fits = |start: u32, size: u32, full: u32| {
                size > 0 && start.checked_add(size).is_some_and(|end| end <= full)
            };
            if !fits(r.x, r.width, cfg.width) || !fits(r.y, r.height, cfg.height) {
                return Err(invalid("region is empty or reaches beyond the frame"));
            }
        }
        if let Some(part) = self.shutter {
            // The largest frame number and rate that the moments of the samples need.
            let fits = cfg.samples.checked_mul(part.get()).is_some_and(|k| {
                let last = cfg.frame.checked_mul(k);
                let last = last.and_then(|first| first.checked_add(cfg.samples - 1));
                last.is_some() && cfg.fps.checked_mul(k).is_some()
            });
            if !fits {
                return Err(invalid(
                    "frame or fps times samples and shutter part exceeds u32",
                ));
            }
        } else if self.moving_camera {
            return Err(invalid("moving_camera needs a shutter"));
        }
        if let Some(lens) = self.lens {
            lens.validate()?;
        } else if self.lens_every_sample {
            return Err(invalid("lens_every_sample needs a lens"));
        }
        if let Some(exposure) = self.exposure {
            exposure.validate()?;
        }
        if let Some(bloom) = self.bloom {
            bloom.validate()?;
        }
        if let Some(adaptive) = self.adaptive {
            adaptive.validate(cfg.samples)?;
        }
        if let Some(denoise) = self.denoise {
            denoise.validate()?;
        }
        Ok(())
    }
}

fn invalid(msg: &'static str) -> io::Error {
    io::Error::new(ErrorKind::InvalidInput, msg)
}

pub(crate) fn pixel_count(width: u32, height: u32) -> io::Result<usize> {
    if width == 0 || height == 0 {
        return Err(invalid("width and height must be positive"));
    }
    // Bound memory before allocating the two RGB buffers and the shared hit buffer.
    let pixels = u64::from(width) * u64::from(height);
    if width > 32_768 || height > 32_768 || pixels > 8192 * 8192 {
        return Err(invalid("image exceeds 32768 per side or 67108864 pixels"));
    }
    Ok(pixels as usize)
}

impl RenderConfig {
    /// Checks dimensions, timing and the precision limit for f32 sample indices.
    pub fn validate(&self) -> io::Result<()> {
        pixel_count(self.width, self.height)?;
        if self.fps == 0 {
            return Err(invalid("fps must be positive"));
        }
        if !(1..=MAX_SAMPLES).contains(&self.samples) {
            return Err(invalid("samples must be between 1 and 16777216"));
        }
        Ok(())
    }

    pub fn time_sec(&self) -> f32 {
        self.frame as f32 / self.fps.max(1) as f32
    }
}

/// One camera sample of a render.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub struct SampleId {
    /// Column of the pixel in the full frame of [RenderConfig::width] pixels.
    pub x: u32,
    /// Row of the pixel in the full frame of [RenderConfig::height] pixels.
    pub y: u32,
    /// Number of the sample in its pixel, from 0 to `samples - 1`. See [sample_offset].
    pub sample: u32,
}

/// Geometry and shading at a single instant, shared by all rows of a render.
/// A frame can borrow its [Scene] and own computed state such as displaced vertices.
/// The results must not depend on the order of the rays or on how they are batched.
///
/// The renderer calls [Self::trace_samples] and [Self::shade_sample], which by default drop
/// the [SampleId] and call [Self::trace_batch] and [Self::shade_pair].
///
/// The current renderer shades the samples of a pixel in the order of [SampleId::sample],
/// on one thread. It may trace them in separate batches. Without [RenderOptions::shutter] it
/// shades them one after another. With it, every sample has its own frame, and a frame gets
/// one sample of each of up to 64 neighboring pixels in a row. A frame may use this to cache
/// work, for example in a thread local keyed by the pixel, but its results must be the same
/// without it. With [RenderOptions::adaptive], a batch also holds one sample number, of up to
/// 64 pixels of a row that need not be neighbors, but no two of their columns are equal modulo
/// 64. The numbers of a pixel can end early. With [RenderOptions::lens] or
/// [RenderOptions::moving_camera], the rays of a batch start at different points.
pub trait SceneFrame: Sync {
    /// Intersect one primary ray.
    fn trace_primary(&self, ray: &Ray) -> Option<Hit>;

    /// Intersect neighboring samples of a row and write the hit of `rays[i]` to `hits[i]`.
    /// The default [Self::trace_samples] passes every sample here once, in slices of equal
    /// length with `hits` full of misses. Override it to share work between neighboring rays.
    fn trace_batch(&self, rays: &[Ray], hits: &mut [Option<Hit>]) {
        for (ray, hit) in rays.iter().zip(hits) {
            *hit = self.trace_primary(ray);
        }
    }

    /// Like [Self::trace_batch], with `ids[i]` naming the sample of `rays[i]`. The renderer
    /// calls this once for every sample, with three slices of equal length and `hits` full
    /// of misses.
    fn trace_samples(&self, rays: &[Ray], ids: &[SampleId], hits: &mut [Option<Hit>]) {
        let _ = ids;
        self.trace_batch(rays, hits);
    }

    /// Shade the same hit or miss for Beauty and Clay.
    fn shade_pair(&self, ray: &Ray, hit: Option<&Hit>) -> (Vec3, f32);

    /// Like [Self::shade_pair], with the sample that the ray belongs to. The renderer calls
    /// this once for every sample.
    fn shade_sample(&self, ray: &Ray, hit: Option<&Hit>, id: SampleId) -> (Vec3, f32) {
        let _ = id;
        self.shade_pair(ray, hit)
    }

    /// Clay of what lies behind a transparent first surface, as linear luminance like the
    /// Clay of [Self::shade_pair]. Return `None` where the first surface is opaque.
    ///
    /// The renderer calls this only with [RenderOptions::clay_behind], once for every sample
    /// with a hit, right after [Self::shade_sample] of that sample on the same thread. It
    /// does not trace again: a frame follows its own ray beyond `hit`. The value changes
    /// [RenderLayers::clay_behind] only, not the pair, the geometry or its hash. A value
    /// that is not finite stops the render.
    fn shade_clay_behind(&self, ray: &Ray, hit: &Hit, id: SampleId) -> Option<f32> {
        let _ = (ray, hit, id);
        None
    }

    /// Color of the surface without light, linear and from 0 to 1, for
    /// [AovBuffers::albedo]. `None` if the frame does not know it, as by default.
    ///
    /// The renderer calls this only with [RenderOptions::aovs] or [RenderOptions::denoise],
    /// once for every sample with a hit, after its shading and on the same thread. The value
    /// changes that buffer and the denoised images only. One that is not finite stops the
    /// render.
    fn albedo(&self, ray: &Ray, hit: &Hit, id: SampleId) -> Option<Vec3> {
        let _ = (ray, hit, id);
        None
    }
}

struct DirectFrame<'a, S: ?Sized> {
    scene: &'a S,
    time_sec: f32,
}

impl<S: Scene + ?Sized> SceneFrame for DirectFrame<'_, S> {
    fn trace_primary(&self, ray: &Ray) -> Option<Hit> {
        self.scene.trace_primary(ray, self.time_sec)
    }

    fn shade_pair(&self, ray: &Ray, hit: Option<&Hit>) -> (Vec3, f32) {
        self.scene.shade_pair(ray, hit, self.time_sec)
    }

    fn albedo(&self, _: &Ray, hit: &Hit, _: SampleId) -> Option<Vec3> {
        self.scene.albedo(hit, self.time_sec)
    }
}

/// The moment of sample `s` with [RenderOptions::shutter]. [RenderOptions::validate] has
/// checked that the numbers fit.
pub(crate) fn moment(cfg: RenderConfig, part: NonZeroU32, s: u32) -> RenderConfig {
    let k = cfg.samples * part.get();
    RenderConfig {
        frame: cfg.frame * k + s,
        fps: cfg.fps * k,
        ..cfg
    }
}

/// Prepares one frame per sample for [RenderOptions::shutter], each at its own moment of the
/// exposure. `first` is the frame of sample 0, and `order` holds the moments of all samples.
fn prepare_moments<'a, S: Scene + ?Sized>(
    scene: &'a S,
    cfg: RenderConfig,
    part: NonZeroU32,
    order: impl Iterator<Item = u32>,
    first: Box<dyn SceneFrame + 'a>,
) -> io::Result<Vec<Box<dyn SceneFrame + 'a>>> {
    let mut moments = vec![first];
    for s in order.skip(1) {
        moments.push(scene.prepare_frame(moment(cfg, part, s))?);
    }
    Ok(moments)
}

/// The offsets of the first samples. A table of all of them could take 128 MiB.
fn offset_table(samples: u32) -> Vec<(f32, f32)> {
    let first = 0..samples.min(4096);
    first.map(|s| subpixel(s, samples)).collect()
}

/// The numbers below `samples`, from 0 on. If samples may stop early, each run of them from
/// the start is spread over the whole range, in the order of the van der Corput sequence.
fn moment_order(samples: u32, stops_early: bool) -> impl Iterator<Item = u32> {
    let digits = u32::BITS - (samples - 1).leading_zeros();
    let turned = move |i: u32| {
        i.reverse_bits()
            .checked_shr(u32::BITS - digits)
            .unwrap_or(0)
    };
    let end = if stops_early { 1 << digits } else { samples };
    (0..end)
        .map(move |i| if stops_early { turned(i) } else { i })
        .filter(move |&s| s < samples)
}

/// What [Scene::background_position_at] found, in world coordinates.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum BackgroundTarget {
    /// A point. It is visible if the ray to it shows the surface ID of the pixel at its
    /// distance, or meets nothing for a pixel without a surface.
    Point(Vec3),
    /// A direction toward something infinitely far away, such as the sky. It moves only as
    /// the camera turns. It is visible if the ray along it meets nothing. Its length does
    /// not matter.
    Direction(Vec3),
}

/// Trait implemented by every procedural 3D scene in symplect3d.
///
/// The split between `trace_primary` and `shade_pair` enforces
/// the **0 px geometry parity** invariant by construction: both passes consume
/// the exact same `Option<Hit>` from a single primary ray evaluation.
pub trait Scene: Send + Sync {
    fn name(&self) -> &'static str;
    fn description(&self) -> &'static str;
    fn camera(&self, time_sec: f32) -> Camera;

    /// Called once by [try_render_dual] after validation, before dispatching rows, and once
    /// per sample with [RenderOptions::shutter].
    /// Override to compute state shared by primary rays and shading. The default
    /// calls [Self::trace_primary] and [Self::shade_pair] at [RenderConfig::time_sec].
    /// Each render owns its frame, so the same scene can render several times
    /// concurrently. Errors stop the render before tracing any rays.
    fn prepare_frame(&self, cfg: RenderConfig) -> io::Result<Box<dyn SceneFrame + '_>> {
        Ok(Box::new(DirectFrame {
            scene: self,
            time_sec: cfg.time_sec(),
        }))
    }

    /// Evaluates primary geometry intersection for a ray at time_sec.
    fn trace_primary(&self, ray: &Ray, time_sec: f32) -> Option<Hit>;

    /// Shades linear Beauty RGB given the primary ray and its exact geometry hit.
    fn shade_beauty(&self, ray: &Ray, hit: Option<&Hit>, time_sec: f32) -> Vec3;

    /// Shades scalar neutral Clay luminance given the primary ray and its exact geometry hit.
    fn shade_clay(&self, ray: &Ray, hit: Option<&Hit>, time_sec: f32) -> f32;

    /// Shade the same sample twice. Override to share expensive work such as shadows.
    fn shade_pair(&self, ray: &Ray, hit: Option<&Hit>, time_sec: f32) -> (Vec3, f32) {
        (
            self.shade_beauty(ray, hit, time_sec),
            self.shade_clay(ray, hit, time_sec),
        )
    }

    /// Position at the time `to` of the surface point that `hit` shows at the time `from`,
    /// in world coordinates and seconds. [crate::motion::try_render_motion] uses it.
    /// With [crate::motion::MotionOptions::backward], `to` is also earlier than `from`, here
    /// and in [Self::background_position_at].
    ///
    /// `None` means that the scene cannot tell, for example for foam or ripples on water,
    /// which have no fixed surface point. A scene that cuts to other content between the
    /// two times returns `None` too. The default always does. The result must depend only
    /// on the arguments and on the scene, and a result that is not finite is an error.
    fn position_at(&self, hit: &Hit, from: f32, to: f32) -> Option<Vec3> {
        let _ = (hit, from, to);
        None
    }

    /// Where the frame at the time `to` shows what `ray` sees at the time `from`, for what
    /// [Self::position_at] cannot follow: a ray that misses, or a hit without a fixed
    /// surface point. `ray` is the ray through the center of a pixel and `hit` what it
    /// meets.
    ///
    /// Only [crate::motion::try_render_motion_with] with
    /// [crate::motion::MotionOptions::background] calls it, and only where
    /// [Self::position_at] gave nothing. Unlike that method, it may approximate. `None`,
    /// as by default, leaves the motion unknown. The result must depend only on the
    /// arguments and on the scene, and a result that is not finite is an error.
    fn background_position_at(
        &self,
        ray: &Ray,
        hit: Option<&Hit>,
        from: f32,
        to: f32,
    ) -> Option<BackgroundTarget> {
        let _ = (ray, hit, from, to);
        None
    }

    /// Color of the surface without light at time_sec, for [SceneFrame::albedo]. Only the
    /// default [Self::prepare_frame] calls it. `None` if the scene does not know it, as by
    /// default.
    fn albedo(&self, hit: &Hit, time_sec: f32) -> Option<Vec3> {
        let _ = (hit, time_sec);
        None
    }
}

/// Position inside its pixel of camera sample `sample` of `samples`, in pixels from the upper
/// left corner, each in `[0, 1)`. These are the offsets that [try_render_dual] passes to
/// [Camera::ray]: the center for 1 sample, a 2×2 grid for 4 and a base-2/base-3 Halton
/// sequence for all other counts.
///
/// Returns `None` if `samples` is not between 1 and 16777216, the range of
/// [RenderConfig::validate], or if `sample` is not below `samples`.
pub fn sample_offset(sample: u32, samples: u32) -> Option<(f32, f32)> {
    (samples <= MAX_SAMPLES && sample < samples).then(|| subpixel(sample, samples))
}

/// [sample_offset] for numbers known to be in range.
fn subpixel(s: u32, spp: u32) -> (f32, f32) {
    match spp {
        1 => (0.5, 0.5),
        4 => (0.25 + 0.5 * (s % 2) as f32, 0.25 + 0.5 * (s / 2) as f32),
        _ => {
            let mut n = s + 1;
            let x = n.reverse_bits() as f32 / 4_294_967_296.0;
            let mut y = 0.0_f64;
            let mut weight = 1.0 / 3.0;
            while n > 0 {
                y += f64::from(n % 3) * weight;
                weight /= 3.0;
                n /= 3;
            }
            (x, (y as f32).min(1.0 - f32::EPSILON / 2.0))
        }
    }
}

/// Renders both passes with identical primary hits. Panics on invalid input or
/// non-finite scene output. Use [try_render_dual] to handle these errors.
pub fn render_dual<S: Scene + ?Sized, B: ComputeBackend + ?Sized>(
    scene: &S,
    backend: &B,
    cfg: RenderConfig,
) -> DualRenderOutput {
    try_render_dual(scene, backend, cfg).expect("dual render failed")
}

/// Samples of a row to trace before shading them. Neighbors can share more work in longer
/// batches, but rays and hits should stay in the first-level cache.
const BATCH: usize = 64;

/// Sums of the samples of a pixel. A long run of bright, finite f32 samples must not
/// overflow the average.
#[derive(Clone, Copy)]
struct Sums {
    beauty: DVec3,
    clay: f64,
    behind: f64,
}

impl Sums {
    const ZERO: Self = Self {
        beauty: DVec3::ZERO,
        clay: 0.0,
        behind: 0.0,
    };

    fn is_finite(&self) -> bool {
        self.beauty.is_finite() && self.clay.is_finite() && self.behind.is_finite()
    }
}

/// Like [Sums], for [AovBuffers].
#[derive(Clone, Copy, Default)]
struct AovSums {
    albedo: DVec3,
    normal: DVec3,
    /// Luminance of Beauty.
    light: Spread,
    clay: Spread,
}

impl AovSums {
    fn add_light(&mut self, rgb: Vec3, clay: f32, sample: u32) {
        let rgb = rgb.as_dvec3();
        let luminance = 0.2126 * rgb.x + 0.7152 * rgb.y + 0.0722 * rgb.z;
        self.light.add(luminance, sample);
        self.clay.add(clay.into(), sample);
    }
}

/// Parts of the output that one row of the picture writes.
struct Rows<'a> {
    /// `None` if the bytes have to wait for the denoiser or the bloom.
    beauty: Option<&'a mut [u8]>,
    /// `None` if the bytes have to wait for the denoiser.
    clay: Option<&'a mut [u8]>,
    geometry: &'a mut [PixelGeometry],
    behind: Option<&'a mut [u8]>,
    beauty_linear: Option<&'a mut [Vec3]>,
    clay_linear: Option<&'a mut [Vec3]>,
    aovs: Option<AovRows<'a>>,
    counts: Option<&'a mut [u32]>,
}

/// One row of [AovBuffers].
struct AovRows<'a> {
    albedo: &'a mut [Vec3],
    normal: &'a mut [Vec3],
    depth: &'a mut [f32],
    variance: &'a mut [f32],
    clay_variance: &'a mut [f32],
}

/// The next `n` elements, taken out of `rest`.
fn take_row<'a, T>(rest: &mut &'a mut [T], n: usize) -> &'a mut [T] {
    let (row, tail) = std::mem::take(rest).split_at_mut(n);
    *rest = tail;
    row
}

/// The pixels of `region` out of those of `area`, which contains it.
fn crop<T: Copy>(values: Vec<T>, area: Region, region: Region, channels: usize) -> Vec<T> {
    if area == region {
        return values;
    }
    let left = (region.x - area.x) as usize * channels;
    let width = region.width as usize * channels;
    values
        .chunks_exact(area.width as usize * channels)
        .skip((region.y - area.y) as usize)
        .take(region.height as usize)
        .flat_map(|row| &row[left..left + width])
        .copied()
        .collect()
}

/// The numbers for [Lens::point] of a sample. The points of a pixel follow the R2 sequence of
/// Roberts, which fills the square evenly at any sample count. Its start differs from pixel
/// to pixel and from frame to frame, so that the blur turns into grain and not into copies.
#[inline]
fn on_lens(id: SampleId, frame: u32, every_sample: bool) -> (f32, f32) {
    if id.sample == 0 && !every_sample {
        return (0.5, 0.5);
    }
    let seed = hash_u32(hash_u32(hash_u32(id.x).wrapping_add(id.y)).wrapping_add(frame));
    let part = |start: u32, step: u32| {
        let u = start.wrapping_add(id.sample.wrapping_mul(step));
        (u >> 8) as f32 / 16_777_216.0
    };
    // The steps are 2^32 divided by the plastic number and by its square.
    (
        part(seed, 0xC13F_A9A9),
        part(hash_u32(seed ^ 0x9E37_79B9), 0x91E1_0DA5),
    )
}

/// Rays of a row that a frame traces together.
struct Batch {
    count: usize,
    rays: [Ray; BATCH],
    ids: [SampleId; BATCH],
    hits: [Option<Hit>; BATCH],
}

impl Batch {
    fn new() -> Self {
        let id = SampleId {
            x: 0,
            y: 0,
            sample: 0,
        };
        Self {
            count: 0,
            rays: [Ray::new(Vec3::ZERO, Vec3::Z); BATCH],
            ids: [id; BATCH],
            hits: [None; BATCH],
        }
    }

    #[inline(always)]
    fn push(&mut self, ray: Ray, id: SampleId) {
        (self.rays[self.count], self.ids[self.count]) = (ray, id);
        self.count += 1;
    }

    /// Finds the hits of the rays, which are all of the same `frame`.
    #[inline(always)]
    fn trace(&mut self, frame: &dyn SceneFrame) -> io::Result<()> {
        let (rays, ids) = (&self.rays[..self.count], &self.ids[..self.count]);
        if !rays.iter().all(Ray::is_finite) {
            return Err(broken("non-finite camera ray"));
        }
        self.hits.fill(None);
        frame.trace_samples(rays, ids, &mut self.hits[..self.count]);
        Ok(())
    }

    #[inline]
    fn samples(&self) -> impl Iterator<Item = (&Ray, SampleId, &Option<Hit>)> {
        let ids = self.ids[..self.count].iter().copied();
        let rays = self.rays.iter().zip(ids).zip(&self.hits);
        rays.map(|((ray, id), hit)| (ray, id, hit))
    }
}

/// Averages of the pixels since the last multiple of [BLOCK].
struct Averages {
    beauty: [Lanes; 3],
    clay: Lanes,
    behind: Lanes,
}

impl Averages {
    const ZERO: Self = Self {
        beauty: [[0.0; BLOCK]; 3],
        clay: [0.0; BLOCK],
        behind: [0.0; BLOCK],
    };
}

fn broken(msg: &'static str) -> io::Error {
    io::Error::new(ErrorKind::InvalidData, msg)
}

/// What all rows of a render share.
struct Kernel<'a> {
    cfg: RenderConfig,
    options: RenderOptions,
    /// One frame for all samples, or with a shutter one per sample.
    frames: Vec<Box<dyn SceneFrame + 'a>>,
    /// One camera for all samples, or one per sample.
    cameras: Vec<Camera>,
    /// [subpixel] of the first samples.
    offsets: Vec<(f32, f32)>,
    sampler: Sampler,
    /// Factor of the exposure.
    gain: Option<f32>,
    /// What is returned.
    region: Region,
    /// What is traced: the region and the pixels that bloom and denoiser need around it.
    area: Region,
    /// Whether any sample of the region returned a value of its own.
    any_behind: AtomicBool,
    any_albedo: AtomicBool,
}

impl Kernel<'_> {
    #[inline]
    fn frame(&self, sample: u32) -> &dyn SceneFrame {
        &*self.frames[sample as usize % self.frames.len()]
    }

    fn in_region(&self, id: SampleId) -> bool {
        let inside = |at: u32, start: u32, size: u32| at.wrapping_sub(start) < size;
        let region = &self.region;
        inside(id.x, region.x, region.width) && inside(id.y, region.y, region.height)
    }

    /// The ray of a sample. The usual one is always inlined and the others are kept out of the
    /// way: as one function, this cost the default render of the clouds 4% more CPU time.
    #[inline(always)]
    fn ray(&self, id: SampleId) -> Ray {
        let (cfg, options) = (&self.cfg, &self.options);
        match self.offsets.get(id.sample as usize) {
            Some(&offset) if options.lens.is_none() && options.pattern == SamplePattern::Halton => {
                self.camera(id.sample)
                    .ray(id.x, id.y, cfg.width, cfg.height, offset)
            }
            _ => self.special_ray(id),
        }
    }

    #[inline(always)]
    fn camera(&self, sample: u32) -> &Camera {
        let camera = self.cameras.get(sample as usize);
        camera.unwrap_or(&self.cameras[0])
    }

    /// [Self::ray] with a lens, another pattern or a sample beyond the table.
    #[inline(never)]
    fn special_ray(&self, id: SampleId) -> Ray {
        let (cfg, options) = (&self.cfg, &self.options);
        let sobol = options.pattern == SamplePattern::Sobol;
        let first = subpixel(0, cfg.samples);
        let offset = match self.offsets.get(id.sample as usize) {
            _ if sobol => self
                .sampler
                .sample_from(id, cfg.frame, Sampler::PIXEL, first),
            Some(&offset) => offset,
            None => subpixel(id.sample, cfg.samples),
        };
        let camera = self.camera(id.sample);
        let Some(lens) = &options.lens else {
            return camera.ray(id.x, id.y, cfg.width, cfg.height, offset);
        };
        let point = match (sobol, options.lens_every_sample) {
            (false, every_sample) => on_lens(id, cfg.frame, every_sample),
            (true, true) => self.sampler.sample_2d(id, cfg.frame, Sampler::LENS),
            (true, false) => self
                .sampler
                .sample_from(id, cfg.frame, Sampler::LENS, (0.5, 0.5)),
        };
        camera.ray_with_lens(id.x, id.y, cfg.width, cfg.height, offset, lens, point)
    }

    /// Shades a sample and adds it to the sums of its pixel.
    #[inline(always)]
    fn shade(
        &self,
        frame: &dyn SceneFrame,
        rows: &mut Rows,
        (ray, id, hit): (&Ray, SampleId, &Option<Hit>),
        sum: &mut Sums,
        aov_sum: Option<&mut AovSums>,
    ) -> io::Result<(Vec3, f32)> {
        if let Some(h) = hit {
            if !h.t.is_finite() || h.t < 0.0 || !h.position.is_finite() || !h.normal.is_finite() {
                return Err(broken("invalid primary hit"));
            }
            if id.sample == 0 {
                let x = (id.x - self.area.x) as usize;
                rows.geometry[x] = PixelGeometry {
                    surface_id: h.surface_id,
                    depth: h.t,
                };
                if let Some(aovs) = &mut rows.aovs {
                    aovs.depth[x] = self.cameras[0].depth_of(h.position);
                }
            }
        }
        let (rgb, luma) = frame.shade_sample(ray, hit.as_ref(), id);
        sum.beauty += rgb.as_dvec3();
        sum.clay += f64::from(luma);
        if rows.behind.is_some() {
            let own = hit.and_then(|h| frame.shade_clay_behind(ray, &h, id));
            if own.is_some() && self.in_region(id) {
                self.any_behind.store(true, Ordering::Relaxed);
            }
            sum.behind += f64::from(own.unwrap_or(luma));
        }
        if let Some(sum) = aov_sum {
            sum.add_light(rgb, luma, id.sample);
            if let Some(h) = hit {
                sum.normal += h.normal.as_dvec3();
                if let Some(albedo) = frame.albedo(ray, h, id) {
                    if self.in_region(id) {
                        self.any_albedo.store(true, Ordering::Relaxed);
                    }
                    sum.albedo += albedo.as_dvec3();
                }
            }
        }
        Ok((rgb, luma))
    }

    /// Writes the averages of the pixel in column `x` of the traced part, of which `sums` hold
    /// `samples` samples. The pixels of a row must come in order.
    #[inline(always)]
    fn finish(
        &self,
        rows: &mut Rows,
        averages: &mut Averages,
        [x, y]: [usize; 2],
        (sum, aov_sum): (&Sums, Option<&AovSums>),
        samples: u32,
    ) -> io::Result<()> {
        if !sum.is_finite() {
            return Err(broken("non-finite shading result"));
        }
        let share = 1.0 / f64::from(samples);
        let Averages {
            beauty,
            clay,
            behind,
        } = averages;
        let i = x % BLOCK;
        let rgb = (sum.beauty * share).as_vec3();
        [beauty[0][i], beauty[1][i], beauty[2][i]] = rgb.to_array();
        clay[i] = (sum.clay * share) as f32;
        behind[i] = (sum.behind * share) as f32;
        if let Some(row) = &mut rows.beauty_linear {
            row[x] = rgb;
        }
        if let Some(row) = &mut rows.clay_linear {
            row[x] = Vec3::splat(clay[i]);
        }
        if let (Some(sum), Some(aovs)) = (aov_sum, &mut rows.aovs) {
            if !sum.albedo.is_finite() || !aovs.depth[x].is_finite() {
                return Err(broken("non-finite albedo or depth"));
            }
            aovs.albedo[x] = (sum.albedo * share).as_vec3();
            aovs.normal[x] = (sum.normal * share).as_vec3();
            aovs.variance[x] = sum.light.variance(samples);
            aovs.clay_variance[x] = sum.clay.variance(samples);
        }
        if i + 1 == BLOCK || x + 1 == self.area.width as usize {
            let bytes = (x - i) * 3..(x + 1) * 3;
            let (px, py) = (self.area.x + (x - i) as u32, self.area.y + y as u32);
            let quantizer = BlockQuantizer::new(px, py, self.cfg.frame);
            if let Some(row) = &mut rows.beauty {
                if let Some(gain) = self.gain {
                    beauty.iter_mut().flatten().for_each(|v| *v *= gain);
                }
                let row = &mut row[bytes.clone()];
                quantizer.beauty(self.options.tone_mapper, beauty, row);
            }
            if let Some(row) = &mut rows.clay {
                quantizer.clay(clay, &mut row[bytes.clone()]);
            }
            if let Some(row) = &mut rows.behind {
                quantizer.clay(behind, &mut row[bytes]);
            }
        }
        Ok(())
    }

    /// A row with all samples of every pixel.
    fn uniform_row(&self, y: usize, rows: &mut Rows) -> io::Result<()> {
        let samples = self.cfg.samples;
        // Rays, ids and dither use the pixel numbers of the whole frame.
        let mut next = SampleId {
            x: self.area.x,
            y: self.area.y + y as u32,
            sample: 0,
        };
        let end = self.area.x + self.area.width;
        // A batch holds consecutive samples of a row. With one frame per sample, it holds one
        // sample of neighboring pixels instead, so that each frame still gets full batches.
        // The samples of this many pixels alternate, and only their sums are kept.
        let span = if self.frames.len() > 1 {
            BATCH as u32
        } else {
            1
        };
        // The pixels whose samples alternate.
        let (mut left, mut right) = (next.x, end.min(next.x + span));
        let mut batch = Batch::new();
        // Of the pixels that are not finished, by their column modulo BATCH.
        let mut sums = [Sums::ZERO; BATCH];
        let mut aov_sums = rows.aovs.is_some().then(|| [AovSums::default(); BATCH]);
        let mut averages = Averages::ZERO;
        while next.x < end {
            batch.count = 0;
            while batch.count < BATCH && next.x < end {
                batch.push(self.ray(next), next);
                if span == 1 {
                    next.sample += 1;
                    if next.sample == samples {
                        (next.x, next.sample) = (next.x + 1, 0);
                    }
                    continue;
                }
                next.x += 1;
                if next.x == right {
                    (next.x, next.sample) = (left, next.sample + 1);
                    if next.sample == samples {
                        (left, right) = (right, end.min(right + span));
                        (next.x, next.sample) = (left, 0);
                    }
                    // The next sample number has a frame of its own.
                    break;
                }
            }
            let frame = self.frame(batch.ids[0].sample);
            batch.trace(frame)?;
            for sample in batch.samples() {
                let id = sample.1;
                let x = (id.x - self.area.x) as usize;
                let sum = &mut sums[x % BATCH];
                let mut aov_sum = aov_sums.as_mut().map(|sums| &mut sums[x % BATCH]);
                self.shade(frame, rows, sample, sum, aov_sum.as_deref_mut())?;
                if id.sample + 1 == samples {
                    let all = (&*sum, aov_sum.as_deref());
                    self.finish(rows, &mut averages, [x, y], all, samples)?;
                    *sum = Sums::ZERO;
                    if let Some(sum) = aov_sum {
                        *sum = AovSums::default();
                    }
                }
            }
        }
        Ok(())
    }

    /// A row in which every pixel stops as soon as its samples agree.
    fn adaptive_row(
        &self,
        y: usize,
        rows: &mut Rows,
        settings: &AdaptiveSampling,
    ) -> io::Result<()> {
        let w = self.area.width as usize;
        let mut sums = vec![Sums::ZERO; w];
        let mut aov_sums = rows.aovs.is_some().then(|| vec![AovSums::default(); w]);
        let mut agreements = vec![Agreement::default(); w];
        let mut counts = vec![0; w];
        let mut batch = Batch::new();
        // The columns that need more samples.
        let mut active: Vec<u32> = (0..self.area.width).collect();
        // They are dealt to groups of up to BATCH columns that all differ modulo BATCH, in the
        // numbers of the whole frame. A frame can thus cache work under that number, as with
        // a shutter. Sorting by it keeps the groups full and costs one step per column.
        let mut groups = vec![[0; BATCH]; w.div_ceil(BATCH)];
        let (mut from, mut to) = (0, settings.min_samples);
        loop {
            let mut sizes = [0; BATCH];
            for &x in &active {
                let slot = (self.area.x + x) as usize % BATCH;
                groups[sizes[slot]][slot] = x;
                sizes[slot] += 1;
            }
            let taken = sizes.into_iter().fold(0, usize::max);
            for (g, group) in groups[..taken].iter().enumerate() {
                for sample in from..to {
                    batch.count = 0;
                    for (&x, &size) in group.iter().zip(&sizes) {
                        if size > g {
                            let id = SampleId {
                                x: self.area.x + x,
                                y: self.area.y + y as u32,
                                sample,
                            };
                            batch.push(self.ray(id), id);
                        }
                    }
                    let frame = self.frame(sample);
                    batch.trace(frame)?;
                    for sample in batch.samples() {
                        let x = (sample.1.x - self.area.x) as usize;
                        let aov_sum = aov_sums.as_mut().map(|sums| &mut sums[x]);
                        let (rgb, luma) = self.shade(frame, rows, sample, &mut sums[x], aov_sum)?;
                        let surface = sample.2.map(|h| h.surface_id);
                        agreements[x].add(rgb, luma, surface, sample.1.sample);
                    }
                }
            }
            for &x in &active {
                counts[x as usize] = to;
            }
            active.retain(|&x| !agreements[x as usize].reached(settings.threshold, to));
            if to == self.cfg.samples || active.is_empty() {
                break;
            }
            (from, to) = (to, to.saturating_add(settings.step).min(self.cfg.samples));
        }
        let mut averages = Averages::ZERO;
        for (x, &samples) in counts.iter().enumerate() {
            let all = (&sums[x], aov_sums.as_ref().map(|sums| &sums[x]));
            self.finish(rows, &mut averages, [x, y], all, samples)?;
        }
        if let Some(row) = &mut rows.counts {
            row.copy_from_slice(&counts);
        }
        Ok(())
    }
}

/// Validates the configuration and renders directly into disjoint output rows.
/// Each primary ray is traced exactly once, including misses and multisampling.
pub fn try_render_dual<S: Scene + ?Sized, B: ComputeBackend + ?Sized>(
    scene: &S,
    backend: &B,
    cfg: RenderConfig,
) -> io::Result<DualRenderOutput> {
    try_render_with(scene, backend, cfg, RenderOptions::default())
}

/// Like [try_render_dual], with [RenderOptions]. Invalid options, and those that only
/// [try_render_layers] can serve, return [ErrorKind::InvalidInput] before the scene is called.
pub fn try_render_with<S: Scene + ?Sized, B: ComputeBackend + ?Sized>(
    scene: &S,
    backend: &B,
    cfg: RenderConfig,
    options: RenderOptions,
) -> io::Result<DualRenderOutput> {
    if options.clay_behind || options.hdr || options.aovs {
        return Err(invalid("clay_behind, hdr and aovs need try_render_layers"));
    }
    Ok(try_render_layers(scene, backend, cfg, options)?.pair)
}

/// Like [try_render_with], and also returns the images that [RenderOptions] asks for. Each
/// primary ray is still traced once. Invalid options return [ErrorKind::InvalidInput]
/// before the scene is called.
pub fn try_render_layers<S: Scene + ?Sized, B: ComputeBackend + ?Sized>(
    scene: &S,
    backend: &B,
    cfg: RenderConfig,
    options: RenderOptions,
) -> io::Result<RenderLayers> {
    options.validate(&cfg)?;
    let region = options.region.unwrap_or(Region {
        x: 0,
        y: 0,
        width: cfg.width,
        height: cfg.height,
    });
    // What is traced. Bloom needs the light around the region, and the denoiser what lies
    // around that light.
    let lit = options
        .bloom
        .map_or(region, |bloom| bloom.area(cfg.width, cfg.height, region));
    let area = options
        .denoise
        .map_or(lit, |denoise| denoise.area(cfg.width, cfg.height, lit));
    let first = scene.prepare_frame(cfg)?;
    let order = || moment_order(cfg.samples, options.adaptive.is_some());
    let frames = match options.shutter.filter(|_| cfg.samples > 1) {
        Some(part) => prepare_moments(scene, cfg, part, order(), first)?,
        None => vec![first],
    };
    let mut cameras = vec![scene.camera(cfg.time_sec())];
    if let Some(part) = options.shutter.filter(|_| options.moving_camera) {
        let moments = order().skip(1).map(|s| moment(cfg, part, s));
        cameras.extend(moments.map(|cfg| scene.camera(cfg.time_sec())));
    }
    let kernel = Kernel {
        cfg,
        options,
        frames,
        cameras,
        offsets: offset_table(cfg.samples),
        sampler: Sampler::new(cfg.samples),
        gain: options.exposure.map(|e| e.multiplier()),
        region,
        area,
        any_behind: AtomicBool::new(false),
        any_albedo: AtomicBool::new(false),
    };
    let (w, h) = (area.width as usize, area.height as usize);
    let n = pixel_count(area.width, area.height)?;
    // The bytes of the images that wait for the denoiser or the bloom come at the end.
    let denoises = options.denoise.is_some();
    let beauty_waits = denoises || options.bloom.is_some();
    let mut beauty = ImageBuffer::try_new(region.width, region.height)?;
    let mut clay = (!denoises).then(|| vec![0; n * 3]);
    let mut geometry = vec![PixelGeometry::default(); n];
    let mut behind = options.clay_behind.then(|| vec![0; n * 3]);
    let mut beauty_linear = (options.hdr || beauty_waits).then(|| vec![Vec3::ZERO; n]);
    let mut clay_linear = (options.hdr || denoises).then(|| vec![Vec3::ZERO; n]);
    let mut aovs = (options.aovs || denoises).then(|| AovBuffers {
        width: region.width,
        height: region.height,
        albedo: vec![Vec3::ZERO; n],
        normal: vec![Vec3::ZERO; n],
        depth: vec![0.0; n],
        variance: vec![0.0; n],
        clay_variance: vec![0.0; n],
    });
    let mut counts = options.adaptive.map(|_| vec![0; n]);
    let hasher = RowHasher::new(h);

    let mut rows: Vec<_> = {
        let mut beauty = (!beauty_waits).then_some(&mut beauty.rgb[..]);
        let mut clay = clay.as_deref_mut();
        let mut geometry = &mut geometry[..];
        let mut behind = behind.as_deref_mut();
        let mut beauty_linear = beauty_linear.as_deref_mut();
        let mut clay_linear = clay_linear.as_deref_mut();
        let mut aovs = aovs.as_mut().map(|a| AovRows {
            albedo: &mut a.albedo,
            normal: &mut a.normal,
            depth: &mut a.depth,
            variance: &mut a.variance,
            clay_variance: &mut a.clay_variance,
        });
        let mut counts = counts.as_deref_mut();
        let next = |_| Rows {
            beauty: beauty.as_mut().map(|b| take_row(b, w * 3)),
            clay: clay.as_mut().map(|c| take_row(c, w * 3)),
            geometry: take_row(&mut geometry, w),
            behind: behind.as_mut().map(|b| take_row(b, w * 3)),
            beauty_linear: beauty_linear.as_mut().map(|b| take_row(b, w)),
            clay_linear: clay_linear.as_mut().map(|c| take_row(c, w)),
            aovs: aovs.as_mut().map(|a| AovRows {
                albedo: take_row(&mut a.albedo, w),
                normal: take_row(&mut a.normal, w),
                depth: take_row(&mut a.depth, w),
                variance: take_row(&mut a.variance, w),
                clay_variance: take_row(&mut a.clay_variance, w),
            }),
            counts: counts.as_mut().map(|c| take_row(c, w)),
        };
        (0..h).map(next).collect()
    };
    try_for_each_in_order(backend, &mut rows, |y, rows| {
        match &options.adaptive {
            Some(settings) => kernel.adaptive_row(y, rows, settings)?,
            None => kernel.uniform_row(y, rows)?,
        }
        let finished: &mut [_] = std::mem::take(&mut rows.geometry);
        hasher.finish(y, finished);
        Ok::<_, io::Error>(())
    })?;
    let hash = hasher.into_hash();
    if let (Some(config), Some(beauty), Some(clay), Some(aovs)) = (
        &options.denoise,
        &mut beauty_linear,
        &mut clay_linear,
        &aovs,
    ) {
        let guides = Guides {
            width: w,
            geometry: &geometry,
            aovs,
            counts: counts.as_deref(),
            samples: cfg.samples,
        };
        denoise::filter(backend, config, &guides, beauty, clay);
    }
    let geometry = crop(geometry, area, region, 1);
    let geometry_hash = if area == region {
        hash
    } else {
        hash_geometry(&geometry)
    };
    let beauty_linear = beauty_linear.map(|rgb| crop(rgb, area, lit, 1));
    let clay_linear = clay_linear.map(|rgb| crop(rgb, area, region, 1));
    if let Some(linear) = beauty_linear.as_ref().filter(|_| beauty_waits) {
        let light = linear
            .iter()
            .map(|&c| kernel.gain.map_or(c, |gain| c * gain));
        let mut light: Vec<_> = light.collect();
        if let Some(bloom) = &options.bloom {
            light = bloom_region(light, backend, bloom, [cfg.width, cfg.height], region);
        }
        let tone = Some(options.tone_mapper);
        quantize(&light, backend, tone, cfg.frame, region, &mut beauty.rgb);
    }
    let clay = match (clay, &clay_linear) {
        (None, Some(linear)) => {
            let mut bytes = vec![0; linear.len() * 3];
            quantize(linear, backend, None, cfg.frame, region, &mut bytes);
            bytes
        }
        (bytes, _) => crop(bytes.unwrap_or_default(), area, region, 3),
    };
    let image = |rgb| ImageBuffer {
        width: region.width,
        height: region.height,
        rgb,
    };
    let linear = |rgb| HdrImage {
        width: region.width,
        height: region.height,
        rgb,
    };
    let any_behind = kernel.any_behind.into_inner();
    let any_albedo = kernel.any_albedo.into_inner();
    Ok(RenderLayers {
        pair: DualRenderOutput {
            beauty,
            clay: image(clay),
            geometry,
            geometry_hash,
        },
        clay_behind: behind
            .filter(|_| any_behind)
            .map(|rgb| image(crop(rgb, area, region, 3))),
        beauty_hdr: beauty_linear
            .filter(|_| options.hdr)
            .map(|rgb| linear(crop(rgb, lit, region, 1))),
        clay_hdr: clay_linear.filter(|_| options.hdr).map(linear),
        aovs: aovs.filter(|_| options.aovs).map(|a| AovBuffers {
            albedo: match any_albedo {
                true => crop(a.albedo, area, region, 1),
                false => Vec::new(),
            },
            normal: crop(a.normal, area, region, 1),
            depth: crop(a.depth, area, region, 1),
            variance: crop(a.variance, area, region, 1),
            clay_variance: crop(a.clay_variance, area, region, 1),
            ..a
        }),
        sample_counts: counts.map(|counts| crop(counts, area, region, 1)),
    })
}

/// Writes the bytes of a finished linear picture of `region`: Beauty with its curve, or Clay
/// without one.
pub(crate) fn quantize<B: ComputeBackend + ?Sized>(
    light: &[Vec3],
    backend: &B,
    tone: Option<ToneMapper>,
    frame: u32,
    region: Region,
    out: &mut [u8],
) {
    let w = region.width as usize;
    let rows = out.chunks_exact_mut(w * 3).zip(light.chunks_exact(w));
    let mut rows: Vec<_> = rows.collect();
    let Ok(()) = try_for_each_in_order(backend, &mut rows, |y, (bytes, light)| {
        let mut x = region.x;
        for (bytes, light) in bytes.chunks_mut(BLOCK * 3).zip(light.chunks(BLOCK)) {
            let mut lanes = [[0.0; BLOCK]; 3];
            for (i, c) in light.iter().enumerate() {
                [lanes[0][i], lanes[1][i], lanes[2][i]] = c.to_array();
            }
            let quantizer = BlockQuantizer::new(x, region.y + y as u32, frame);
            match tone {
                Some(tone) => quantizer.beauty(tone, &lanes, bytes),
                None => quantizer.clay(&lanes[0], bytes),
            }
            x += light.len() as u32;
        }
        Ok::<_, Infallible>(())
    });
}

/// Left half Beauty, right half Clay. Panics on invalid images or a size mismatch.
pub fn compose_split(beauty: &ImageBuffer, clay: &ImageBuffer) -> ImageBuffer {
    try_compose_split(beauty, clay).expect("incompatible split images")
}

/// Checked split composition. Omit the two-pixel divider on images narrower than four pixels.
pub fn try_compose_split(beauty: &ImageBuffer, clay: &ImageBuffer) -> io::Result<ImageBuffer> {
    beauty.validate()?;
    clay.validate()?;
    if (beauty.width, beauty.height) != (clay.width, clay.height) {
        return Err(invalid("split images have different dimensions"));
    }
    let mut out = beauty.clone();
    let stride = beauty.width as usize * 3;
    let mid = (beauty.width / 2) as usize * 3;
    for (row, right) in out
        .rgb
        .chunks_exact_mut(stride)
        .zip(clay.rgb.chunks_exact(stride))
    {
        row[mid..].copy_from_slice(&right[mid..]);
        if beauty.width >= 4 {
            row[mid - 3..mid + 3].fill(220);
        }
    }
    Ok(out)
}

/// Hashes finished rows in image order while later rows still render. Each byte needs the
/// hash of all bytes before it, so the rows cannot be hashed independently.
struct RowHasher<'a> {
    finished: Vec<OnceLock<&'a [PixelGeometry]>>,
    /// The first row that is not hashed yet, and the hash of the rows before it.
    state: Mutex<(usize, u64)>,
}

impl<'a> RowHasher<'a> {
    fn new(rows: usize) -> Self {
        Self {
            finished: (0..rows).map(|_| OnceLock::new()).collect(),
            state: Mutex::new((0, FNV_OFFSET)),
        }
    }

    /// Adds a finished row and hashes the rows that are ready, unless another worker does.
    fn finish(&self, y: usize, row: &'a [PixelGeometry]) {
        let _ = self.finished[y].set(row);
        if let Ok(mut state) = self.state.try_lock() {
            self.advance(&mut state);
        }
    }

    fn advance(&self, (next, hash): &mut (usize, u64)) {
        while let Some(row) = self.finished.get(*next).and_then(OnceLock::get) {
            *hash = extend_hash(*hash, row);
            *next += 1;
        }
    }

    /// Hashes the rows that no worker got to.
    fn into_hash(self) -> u64 {
        let mut state = self.state.lock().unwrap_or_else(PoisonError::into_inner);
        self.advance(&mut state);
        state.1
    }
}

const FNV_OFFSET: u64 = 0xcbf29ce484222325;

/// Deterministic 64-bit FNV-1a hash over the shared primary geometry buffer.
pub fn hash_geometry(geo: &[PixelGeometry]) -> u64 {
    extend_hash(FNV_OFFSET, geo)
}

fn extend_hash(mut h: u64, geo: &[PixelGeometry]) -> u64 {
    // A zero byte only multiplies the hash, so a byte and the zeros after it need one
    // multiplication by a power of the prime.
    const PRIME: u64 = 0x100000001b3;
    const PRIME_2: u64 = PRIME.wrapping_pow(2);
    const PRIME_6: u64 = PRIME.wrapping_pow(6);
    let mut add = |byte: u8, factor: u64| h = (h ^ u64::from(byte)).wrapping_mul(factor);
    for g in geo {
        // Quantize depth to 0.1 mm for deterministic hash
        let q = (g.depth * 10_000.0).round() as u32;
        match (g.surface_id.to_le_bytes(), q.to_le_bytes()) {
            // Background.
            ([0, 0], [0, 0, 0, 0]) => add(0, PRIME_6),
            // A surface with an ID below 256 within 1.6 km.
            ([id, 0], [a, b, c, 0]) => {
                add(id, PRIME_2);
                add(a, PRIME);
                add(b, PRIME);
                add(c, PRIME_2);
            }
            (id, depth) => {
                for byte in id.into_iter().chain(depth) {
                    add(byte, PRIME);
                }
            }
        }
    }
    h
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_table_of_offsets_stays_small() {
        assert_eq!(offset_table(16).len(), 16);
        assert_eq!(offset_table(1 << 24).len(), 4096);
    }

    #[test]
    fn halton_offsets_stay_inside_the_pixel_and_do_not_repeat() {
        use std::collections::HashSet;
        assert_eq!(sample_offset(0, 1), Some((0.5, 0.5)));
        for spp in [2, 3, 4, 5, 7, 13, 64, 1025] {
            let mut offsets = HashSet::new();
            for i in 0..spp {
                let (x, y) = sample_offset(i, spp).unwrap();
                assert!((0.0..1.0).contains(&x) && (0.0..1.0).contains(&y));
                assert!(offsets.insert((x.to_bits(), y.to_bits())));
                assert_eq!(sample_offset(i, spp), Some((x, y)));
            }
        }
        let (x, y) = sample_offset((1 << 24) - 1, 1 << 24).unwrap();
        assert!((0.0..1.0).contains(&x) && (0.0..1.0).contains(&y));
        for (i, spp) in [
            (0, 0),
            (1, 1),
            (4, 4),
            (u32::MAX, u32::MAX),
            (0, (1 << 24) + 1),
        ] {
            assert_eq!(sample_offset(i, spp), None, "{i} of {spp}");
        }
    }

    #[test]
    fn split_preserves_both_sides_with_odd_and_small_widths() {
        for width in 1..=7 {
            let mut b = ImageBuffer::new(width, 2);
            b.rgb.fill(47);
            let mut c = ImageBuffer::new(width, 2);
            c.rgb.fill(82);
            let split = try_compose_split(&b, &c).unwrap();
            for (i, pixel) in split.rgb.chunks_exact(3).enumerate() {
                let x = i as u32 % width;
                let mid = width / 2;
                let value = if width >= 4 && (x == mid || x + 1 == mid) {
                    220
                } else if x < mid {
                    47
                } else {
                    82
                };
                assert_eq!(pixel, [value; 3]);
            }
            c.height = 1;
            assert!(try_compose_split(&b, &c).is_err());
        }
    }

    #[test]
    fn geometry_hash_tracks_identity_and_quantized_depth() {
        let hash = |surface_id, depth| hash_geometry(&[PixelGeometry { surface_id, depth }]);
        assert_eq!(hash(3, 1.0), hash(3, 1.00001));
        assert_ne!(hash(3, 1.0), hash(3, 1.0001));
        assert_ne!(hash(3, 1.0), hash(2, 1.0));

        // The shortcuts for zero bytes keep the plain FNV-1a hash of every byte.
        let plain = |geometry: &[PixelGeometry]| {
            let bytes = geometry.iter().flat_map(|g| {
                let [a, b] = g.surface_id.to_le_bytes();
                let [c, d, e, f] = ((g.depth * 10_000.0).round() as u32).to_le_bytes();
                [a, b, c, d, e, f]
            });
            bytes.fold(0xcbf29ce484222325, |h: u64, byte| {
                (h ^ u64::from(byte)).wrapping_mul(0x100000001b3)
            })
        };
        let mut geometry = Vec::new();
        for surface_id in [0, 1, 255, 256, 0xff00, u16::MAX] {
            // These depths have zeros in every byte and on both sides of 2^24 steps.
            for depth in [0.0, 1e-4, 0.0256, 6.5536, 1677.7, 1677.8, 3e5, f32::NAN] {
                let pixel = PixelGeometry { surface_id, depth };
                assert_eq!(hash_geometry(&[pixel]), plain(&[pixel]), "{pixel:?}");
                geometry.push(pixel);
            }
        }
        assert_eq!(hash_geometry(&geometry), plain(&geometry));
        assert_eq!(hash_geometry(&[]), plain(&[]));
    }

    #[test]
    fn rows_may_finish_in_any_order_and_while_another_worker_hashes() {
        let geometry: Vec<_> = (0..40)
            .map(|i| PixelGeometry {
                surface_id: i,
                depth: f32::from(i) * 0.37,
            })
            .collect();
        let rows: Vec<_> = geometry.chunks(10).collect();
        let orders = (0..256).map(|n| [n % 4, n / 4 % 4, n / 16 % 4, n / 64]);
        for order in orders.filter(|order| (0..4).all(|y| order.contains(&y))) {
            for busy_from in 0..=4 {
                let hasher = RowHasher::new(4);
                let mut lock = None;
                for (i, &y) in order.iter().enumerate() {
                    if i == busy_from {
                        lock = Some(hasher.state.lock().unwrap());
                    }
                    hasher.finish(y, rows[y]);
                }
                drop(lock);
                let case = format!("{order:?}, busy from {busy_from}");
                assert_eq!(hasher.into_hash(), hash_geometry(&geometry), "{case}");
            }
        }
    }

    #[test]
    fn timeline_scales_windows_and_rejects_invalid_rates() {
        assert!(TimelineSchedule::for_fps(0).is_none());
        assert!(TimelineSchedule::for_fps(u32::MAX).is_none());
        for fps in [1, 24, 30, 60] {
            let schedule = TimelineSchedule::for_fps(fps).unwrap();
            assert_eq!(schedule.total_frames, fps * 30);
            for frame in 0..schedule.total_frames {
                assert_eq!(
                    schedule.is_clay_frame(frame),
                    matches!(frame / fps, 8..=12 | 21..=24)
                );
            }
            assert_eq!(schedule.time_sec(8 * fps), 8.0);
        }
    }

    #[test]
    fn hard_cut_schedule_switches_in_exactly_one_frame() {
        let sched = TimelineSchedule::default_30s();
        assert!(!sched.is_clay_frame(239));
        assert!(sched.is_clay_frame(240));
        assert!(sched.is_clay_frame(389));
        assert!(!sched.is_clay_frame(390));
        assert!(!sched.is_clay_frame(629));
        assert!(sched.is_clay_frame(630));
        assert!(sched.is_clay_frame(749));
        assert!(!sched.is_clay_frame(750));
    }
}
