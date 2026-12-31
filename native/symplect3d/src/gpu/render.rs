//! The built-in scenes on a GPU: [Gpu::render].

use std::f32::consts::TAU;
use std::io::{self, ErrorKind};
use std::sync::OnceLock;

use glam::Vec3;

use super::{Gpu, GpuError, Kernel, Start};
use crate::backend::ComputeBackend;
use crate::material::LightingRig;
use crate::math::portable::within_a_turn;
use crate::render::{
    hash_geometry, moment, pixel_count, quantize, sample_offset, DualRenderOutput, ImageBuffer,
    PixelGeometry, Region, RenderConfig, RenderOptions, Scene,
};
use crate::sampling::SamplePattern;
use crate::scenes::{SnowShoreMacroScene, SunsetPoleCloudsScene};

const RENDER: &str = include_str!("render.wgsl");
const POLE: &str = include_str!("pole.wgsl");
const SHORE: &str = include_str!("shore.wgsl");

/// Words per pixel, as in `render.wgsl`.
const WORDS: usize = 6;
/// Side of the square of pixels in a workgroup.
const TILE: u32 = 8;
/// Pixels per launch. It bounds the memory and the time of one submission.
const BAND: u32 = 1 << 20;
/// The GPU adds the samples in `f32`. More of them would lose precision.
const MAX_SAMPLES: u32 = 4096;

/// The compiled scenes of a [Gpu].
#[derive(Debug, Default)]
pub(super) struct SceneKernels {
    pole: OnceLock<Kernel>,
    shore: OnceLock<Kernel>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Shader {
    Pole,
    Shore,
}

/// The shader of a scene and its parameters at one moment.
#[derive(Debug, Clone)]
pub struct Program {
    shader: Shader,
    lighting: LightingRig,
    /// In the order in which `prepare` of the shader reads them.
    numbers: Vec<f32>,
    /// One more parameter, after the numbers.
    flag: bool,
}

/// A scene that [Gpu::render] can draw. Both built-in scenes are, with any values in their
/// public fields. Other scenes need a shader of their own, so only this crate can add one.
pub trait GpuScene: Scene {
    #[doc(hidden)]
    fn gpu_program(&self, time_sec: f32) -> Program;
}

impl GpuScene for SunsetPoleCloudsScene {
    fn gpu_program(&self, time_sec: f32) -> Program {
        let clouds = &self.clouds;
        let mut numbers = (self.wind.base_velocity * (time_sec * 0.65))
            .to_array()
            .to_vec();
        numbers.extend([
            time_sec * 0.03,
            clouds.base_altitude,
            clouds.top_altitude,
            1.0 - clouds.coverage,
            clouds.density_scale.max(0.0),
            self.wire_sway(time_sec),
        ]);
        Program {
            shader: Shader::Pole,
            lighting: self.lighting,
            numbers,
            flag: false,
        }
    }
}

impl GpuScene for SnowShoreMacroScene {
    fn gpu_program(&self, time_sec: f32) -> Program {
        let waves = &self.waves;
        let d = waves.direction.normalize_or_zero();
        let wave_number = TAU / waves.wavelength.max(0.1);
        // The phases as WaveField::at_time rounds them. Their whole turns do not change a
        // sine, but cost a GPU precision, so the shader also gets the phases without them.
        let phase = time_sec * waves.speed * wave_number;
        let second = phase * 1.25;
        let (ripples, foam) = (d * (time_sec * 0.6), d * (time_sec * 0.45));
        Program {
            shader: Shader::Shore,
            lighting: self.lighting,
            numbers: vec![
                d.x,
                d.y,
                wave_number,
                phase,
                within_a_turn(phase),
                second,
                within_a_turn(second),
                waves.amplitude,
                ripples.x,
                ripples.y,
                foam.x,
                foam.y,
            ],
            flag: self.contact_shadows,
        }
    }
}

fn unsupported(message: &'static str) -> io::Error {
    GpuError::Input(message).into()
}

/// Refuses every option that the shaders do not know, so that none is ignored in silence.
fn check_options(cfg: &RenderConfig, options: &RenderOptions) -> io::Result<()> {
    cfg.validate()?;
    options.validate(cfg)?;
    // Without `..`, so that a new option does not compile until someone decides about it.
    let RenderOptions {
        region: _,
        shutter: _,
        clay_behind,
        lens,
        lens_every_sample: _,
        moving_camera: _,
        exposure: _,
        tone_mapper: _,
        bloom,
        hdr,
        aovs,
        pattern,
        adaptive,
        denoise,
    } = options;
    let refused = [
        (
            *clay_behind,
            "the GPU renderer has no Clay behind the picture",
        ),
        (lens.is_some(), "the GPU renderer has no depth of field"),
        (bloom.is_some(), "the GPU renderer has no bloom"),
        (*hdr, "the GPU renderer returns no linear pictures"),
        (*aovs, "the GPU renderer returns no AOVs"),
        (
            *pattern != SamplePattern::Halton,
            "the GPU renderer has only the Halton sample pattern",
        ),
        (
            adaptive.is_some(),
            "the GPU renderer has no adaptive sampling",
        ),
        (denoise.is_some(), "the GPU renderer has no denoiser"),
        (
            cfg.samples > MAX_SAMPLES,
            "the GPU renderer takes at most 4096 samples per pixel",
        ),
    ];
    match refused.into_iter().find(|(asked, _)| *asked) {
        Some((_, message)) => Err(unsupported(message)),
        None => Ok(()),
    }
}

/// The parameters of one sample. The first words describe the band and stay zero here.
fn sample_words(
    scene: &(impl GpuScene + ?Sized),
    cfg: RenderConfig,
    options: &RenderOptions,
    s: u32,
) -> io::Result<(Shader, Vec<u32>)> {
    let now = match options.shutter {
        Some(part) if s > 0 => moment(cfg, part, s),
        _ => cfg,
    };
    let seen = if options.moving_camera { now } else { cfg };
    let camera = scene.camera(seen.time_sec());
    let Program {
        shader,
        lighting,
        numbers,
        flag,
    } = scene.gpu_program(now.time_sec());
    let LightingRig {
        sun_dir,
        sun_color,
        sky_zenith,
        sky_horizon,
        ground_bounce,
        fog_density,
    } = lighting;
    let offset = sample_offset(s, cfg.samples)
        .ok_or_else(|| unsupported("the sample has no place in the pixel"))?;

    let mut values = vec![offset.0, offset.1];
    let mut push = |v: Vec3| values.extend(v.to_array());
    push(camera.position);
    push(camera.forward);
    push(camera.right);
    push(camera.up);
    values.push(camera.tan_half_fov);
    let mut push = |v: Vec3| values.extend(v.to_array());
    push(sun_dir);
    push(sun_color);
    push(sky_zenith);
    push(sky_horizon);
    push(ground_bounce);
    values.push(fog_density);
    values.extend(numbers);
    if !values.iter().all(|v| v.is_finite()) {
        return Err(unsupported("the GPU renderer needs a finite scene"));
    }
    if (sun_dir.length_squared() - 1.0).abs() > 1e-3 {
        return Err(unsupported("the GPU renderer needs a sun_dir of length 1"));
    }
    let head = [cfg.width, cfg.height, 0, 0, 0, 0, s];
    let mut words: Vec<u32> = head.into_iter().collect();
    words.extend(values.into_iter().map(f32::to_bits));
    words.push(u32::from(flag));
    Ok((shader, words))
}

/// An empty list with room for `len` items. Fails instead of aborting without the memory.
fn reserved<T>(len: usize) -> io::Result<Vec<T>> {
    let mut list = Vec::new();
    list.try_reserve_exact(len)
        .map_err(|e| io::Error::new(ErrorKind::OutOfMemory, e))?;
    Ok(list)
}

/// `len` copies of `value`. Fails like [reserved].
fn filled<T: Clone>(value: T, len: usize) -> io::Result<Vec<T>> {
    let mut list = reserved(len)?;
    list.resize(len, value);
    Ok(list)
}

/// The shader of the picture and the words of its passes, one per sample. Refuses everything
/// that [Gpu::render] cannot draw on any device.
fn plan(
    scene: &(impl GpuScene + ?Sized),
    cfg: RenderConfig,
    options: &RenderOptions,
) -> io::Result<(Shader, Vec<Vec<u32>>)> {
    check_options(&cfg, options)?;
    let mut shader = Shader::Pole;
    let mut passes = reserved(cfg.samples as usize)?;
    for s in 0..cfg.samples {
        let (kind, words) = sample_words(scene, cfg, options, s)?;
        shader = kind;
        passes.push(words);
    }
    Ok((shader, passes))
}

/// The number of items for a band whose sides are padded to whole tiles.
fn tiled_items(width: u32, height: u32) -> u32 {
    width.next_multiple_of(TILE) * height.next_multiple_of(TILE)
}

impl Gpu {
    /// Checks what [Gpu::render] refuses on every device: the size, more than 4096 samples,
    /// options without a shader and scenes that are not finite. It needs no GPU, so call it
    /// before opening one, creating files or rendering a reference on the CPU.
    ///
    /// ```
    /// use symplect3d::gpu::Gpu;
    /// use symplect3d::render::{RenderConfig, RenderOptions};
    /// use symplect3d::scenes::SunsetPoleCloudsScene;
    ///
    /// let scene = SunsetPoleCloudsScene::new();
    /// let cfg = RenderConfig { width: 640, height: 360, frame: 0, fps: 30, samples: 4 };
    /// assert!(Gpu::check(&scene, cfg, RenderOptions::default()).is_ok());
    /// let many = RenderConfig { samples: 4097, ..cfg };
    /// assert!(Gpu::check(&scene, many, RenderOptions::default()).is_err());
    /// ```
    pub fn check<S: GpuScene + ?Sized>(
        scene: &S,
        cfg: RenderConfig,
        options: RenderOptions,
    ) -> io::Result<()> {
        plan(scene, cfg, &options).map(drop)
    }

    /// Renders Beauty and Clay of a built-in scene on the GPU, for previews and heavy frames.
    /// The two share their primary rays, like those of the CPU.
    ///
    /// The picture is close to that of [try_render_with](crate::render::try_render_with), which
    /// stays the reference, but does not have its bits. It can differ between GPUs and
    /// drivers. Compare the two with [ParityReport](crate::qa::ParityReport). `backend` turns
    /// the light into bytes, with the same dither as on the CPU.
    ///
    /// [RenderOptions::region], [RenderOptions::shutter], [RenderOptions::moving_camera],
    /// [RenderOptions::exposure] and [RenderOptions::tone_mapper] work as on the CPU. All other
    /// options and more than 4096 samples return [ErrorKind::InvalidInput], as from
    /// [Gpu::check].
    ///
    /// ```no_run
    /// use symplect3d::backend::CpuRayonBackend;
    /// use symplect3d::gpu::Gpu;
    /// use symplect3d::render::{RenderConfig, RenderOptions};
    /// use symplect3d::scenes::SunsetPoleCloudsScene;
    ///
    /// let (gpu, scene) = (Gpu::open()?, SunsetPoleCloudsScene::new());
    /// let cfg = RenderConfig { width: 1920, height: 1080, frame: 0, fps: 30, samples: 4 };
    /// let picture = gpu.render(&scene, &CpuRayonBackend::new(), cfg, RenderOptions::default())?;
    /// picture.beauty.save_png("preview.png")?;
    /// # Ok::<(), std::io::Error>(())
    /// ```
    pub fn render<S: GpuScene + ?Sized, B: ComputeBackend + ?Sized>(
        &self,
        scene: &S,
        backend: &B,
        cfg: RenderConfig,
        options: RenderOptions,
    ) -> io::Result<DualRenderOutput> {
        let (shader, mut passes) = plan(scene, cfg, &options)?;
        let region = options.region.unwrap_or(Region {
            x: 0,
            y: 0,
            width: cfg.width,
            height: cfg.height,
        });
        let kernel = match shader {
            Shader::Pole => self.cached(&self.scenes.pole, &[RENDER, POLE])?,
            Shader::Shore => self.cached(&self.scenes.shore, &[RENDER, SHORE])?,
        };

        let total = pixel_count(region.width, region.height)?;
        let black = || -> io::Result<ImageBuffer> {
            Ok(ImageBuffer {
                width: region.width,
                height: region.height,
                rgb: filled(0, total * 3)?,
            })
        };
        let (mut beauty, mut clay) = (black()?, black()?);
        let mut geometry = filled(PixelGeometry::default(), total)?;
        let share = 1.0 / cfg.samples as f32;
        let gain = options.exposure.map_or(1.0, |e| e.multiplier());
        let rows = (BAND / region.width).max(1);
        for top in (0..region.height).step_by(rows as usize) {
            let band = Region {
                y: region.y + top,
                height: rows.min(region.height - top),
                ..region
            };
            for words in &mut passes {
                words[2..6].copy_from_slice(&[band.x, band.y, band.width, band.height]);
            }
            let pixels = band.width as usize * band.height as usize;
            let items = tiled_items(band.width, band.height);
            let data = self.launch_from(kernel, items, &passes, Start::Zeros(pixels * WORDS))?;

            let start = top as usize * region.width as usize;
            let mut light = filled(Vec3::ZERO, pixels)?;
            let mut neutral = filled(Vec3::ZERO, pixels)?;
            let width = region.width as usize;
            let mut rows = reserved(band.height as usize)?;
            rows.extend(
                data.chunks_exact(width * WORDS)
                    .zip(light.chunks_exact_mut(width))
                    .zip(neutral.chunks_exact_mut(width))
                    .zip(geometry[start..start + pixels].chunks_exact_mut(width)),
            );
            backend.try_for_each_mut(&mut rows, |_, (((words, light), neutral), geometry)| {
                let number = |word: u32| f32::from_bits(word) * share;
                for (x, pixel) in words.chunks_exact(WORDS).enumerate() {
                    let color = Vec3::new(number(pixel[0]), number(pixel[1]), number(pixel[2]));
                    let (color, gray) = (color * gain, number(pixel[3]));
                    let depth = f32::from_bits(pixel[5]);
                    if !(color.is_finite() && gray.is_finite() && depth.is_finite()) {
                        let message = "non-finite shading result on the GPU";
                        return Err(io::Error::new(ErrorKind::InvalidData, message));
                    }
                    light[x] = color;
                    neutral[x] = Vec3::splat(gray);
                    geometry[x] = PixelGeometry {
                        surface_id: pixel[4] as u16,
                        depth,
                    };
                }
                Ok(())
            })?;
            let bytes = start * 3..(start + pixels) * 3;
            let tone = Some(options.tone_mapper);
            let (beauty, clay) = (&mut beauty.rgb[bytes.clone()], &mut clay.rgb[bytes]);
            quantize(&light, backend, tone, cfg.frame, band, beauty);
            quantize(&neutral, backend, None, cfg.frame, band, clay);
        }
        let geometry_hash = hash_geometry(&geometry);
        Ok(DualRenderOutput {
            beauty,
            clay,
            geometry,
            geometry_hash,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::camera::Lens;
    use crate::render::RenderOptions as Options;
    use crate::sampling::AdaptiveSampling;
    use glam::Vec2;
    use wgpu::naga;

    /// Where the numbers of the shore hold the phases without their whole turns.
    const PHASE: usize = 4;
    const SECOND_PHASE: usize = 6;

    fn config(samples: u32) -> RenderConfig {
        RenderConfig {
            width: 64,
            height: 36,
            frame: 5,
            fps: 30,
            samples,
        }
    }

    /// Machines without a GPU can at least parse and type-check the shaders.
    #[test]
    fn the_shaders_are_valid_and_share_their_layout_with_the_host() {
        let scenes: [(&dyn GpuScene, _); 2] = [
            (&SunsetPoleCloudsScene::new(), POLE),
            (&SnowShoreMacroScene::new(), SHORE),
        ];
        for (scene, source) in scenes {
            let source = [super::super::FRAME, RENDER, source].join("\n");
            let module = naga::front::wgsl::parse_str(&source)
                .unwrap_or_else(|e| panic!("{}", e.emit_to_string(&source)));
            naga::valid::Validator::new(Default::default(), Default::default())
                .validate(&module)
                .unwrap_or_else(|e| panic!("{}", e.emit_to_string(&source)));
            let constant = |name: &str| {
                let found = module
                    .constants
                    .iter()
                    .find(|(_, c)| c.name.as_deref() == Some(name));
                let init = found.unwrap().1.init;
                match module.global_expressions[init] {
                    naga::Expression::Literal(naga::Literal::U32(value)) => value as usize,
                    ref other => panic!("{name} is {other:?}"),
                }
            };
            assert_eq!(constant("WORDS"), WORDS);
            let (_, words) = sample_words(scene, config(1), &Options::default(), 0).unwrap();
            let program = scene.gpu_program(config(1).time_sec());
            // The numbers of the scene and the flag come last.
            let first = words.len() - program.numbers.len() - 1;
            assert_eq!(constant("SCENE"), first, "{}", scene.name());
            assert_eq!(words[first], program.numbers[0].to_bits());
        }
    }

    #[test]
    fn whole_tiles_cover_every_pixel() {
        assert_eq!(tiled_items(1, 1), 64);
        assert_eq!(tiled_items(8, 8), 64);
        assert_eq!(tiled_items(9, 8), 128);
        assert_eq!(tiled_items(17, 9), 24 * 16);
        // The largest frame that a render accepts still fits.
        assert_eq!(tiled_items(32_768, 32), 32_768 * 32);
    }

    /// Without position, the water moves up and down by the phase alone, as on the CPU.
    #[test]
    fn a_large_phase_keeps_the_swell_of_the_cpu() {
        use crate::math::portable::sin;
        for (speed, wavelength) in [(1e8, TAU), (-3e5, 4.6), (7e30, 0.2), (1.4, 4.6), (0.0, 1.0)] {
            let mut scene = SnowShoreMacroScene::new();
            let waves = &mut scene.waves;
            (waves.speed, waves.wavelength, waves.direction) = (speed, wavelength, Vec2::ZERO);
            let expected = waves.at_time(1.0).swell(Vec2::ZERO);
            let amplitude = waves.amplitude;
            let numbers = scene.gpu_program(1.0).numbers;
            let (first, second) = (numbers[PHASE], numbers[SECOND_PHASE]);
            assert!(first.abs() < 7.0 && second.abs() < 7.0, "{first} {second}");
            let swell = amplitude * (0.65 * sin(-first) + 0.25 * sin(-second));
            assert!(
                (swell - expected).abs() < 1e-6 * amplitude,
                "speed {speed}: {swell} instead of {expected}"
            );
        }
        let mut endless = SnowShoreMacroScene::new();
        (endless.waves.speed, endless.waves.wavelength) = (f32::MAX, 0.1);
        let e = Gpu::check(&endless, config(1), Options::default());
        assert_eq!(e.unwrap_err().kind(), ErrorKind::InvalidInput);
    }

    /// The spacing of `f32` doubles at every power of two, so a phase below one and its
    /// difference from the angle beyond it are not multiples of the same number.
    #[test]
    fn the_shader_rounds_waves_like_the_cpu_across_powers_of_two() {
        use crate::math::portable::sin;
        const PROBE: &str = "fn kernel(item: u32) {
            prepare();
            let k = 2u * item;
            let xz = bitcast<vec2<f32>>(vec2(data[k], data[k + 1u]));
            data[k] = bitcast<u32>(first_sine(xz));
            data[k + 1u] = bitcast<u32>(swell(xz));
        }";
        let list = Gpu::list();
        if list.is_empty() {
            let required = std::env::var("SYMPLECT3D_REQUIRE_GPU").as_deref() == Ok("1");
            assert!(!required, "no GPU adapter found");
            eprintln!("skipped: no GPU adapter");
            return;
        }
        // Steps of a quarter also meet the ties between two multiples.
        let mut points = vec![Vec2::new(0.0, 5.25)];
        points.extend((-160..=160).map(|z| Vec2::new(0.0, z as f32 * 0.25)));
        let data: Vec<u32> = points
            .iter()
            .flat_map(|p| p.to_array().map(f32::to_bits))
            .collect();
        let mut speeds = vec![16_777_215.0, 0.0, 1.4, 1e8, 3e30];
        for power in 10..=26 {
            let edge = (1_u32 << power) as f32;
            let near = |step: i32| f32::from_bits(edge.to_bits().wrapping_add_signed(step));
            speeds.extend([near(-1), edge, near(1), edge - 8.0]);
        }
        // Pixels are not involved, so the kernel of the picture gives way to the probe.
        let module = RENDER.replace("fn kernel(", "fn picture(");
        assert_ne!(module, RENDER);
        for info in list {
            let gpu = Gpu::open_where(|other| *other == info).unwrap();
            let kernel = gpu.kernel(&[&module, SHORE, PROBE]).unwrap();
            for speed in speeds.iter().flat_map(|&s| [s, -s]) {
                let mut scene = SnowShoreMacroScene::new();
                let waves = &mut scene.waves;
                (waves.speed, waves.wavelength) = (speed, TAU);
                waves.direction = Vec2::new(0.0, -1.0);
                let (frame, amplitude) = (waves.at_time(1.0), waves.amplitude);
                let second = RenderConfig {
                    frame: 30,
                    ..config(1)
                };
                let (_, words) = sample_words(&scene, second, &Options::default(), 0).unwrap();
                let items = points.len() as u32;
                let out = gpu.launch(&kernel, items, &[words], &data).unwrap();
                for (p, out) in points.iter().zip(out.chunks_exact(2)) {
                    let [first, swell] = [out[0], out[1]].map(f32::from_bits);
                    let (sine, height) = (sin(-p.y - speed), frame.swell(*p));
                    // WGSL allows a sine an error of 2^-11.
                    assert!(
                        (first - sine).abs() < 1e-3 && (swell - height).abs() < 1e-3 * amplitude,
                        "{info}, speed {speed}, z {}: {first} instead of {sine}, {swell} instead of {height}",
                        p.y
                    );
                }
            }
        }
        assert!((sin(-5.25 - 16_777_215.0) + 0.03555).abs() < 1e-5);
    }

    #[test]
    fn a_list_that_does_not_fit_into_memory_is_an_error() {
        assert_eq!(filled(7_u8, 3).unwrap(), [7, 7, 7]);
        // Vec3 has 12 bytes, so the size in bytes also exceeds what a usize can hold.
        for len in [usize::MAX, usize::MAX / 12, isize::MAX as usize / 12 + 1] {
            let e = filled(Vec3::ZERO, len).unwrap_err();
            assert_eq!(e.kind(), ErrorKind::OutOfMemory, "{e}");
            let e = reserved::<PixelGeometry>(len).unwrap_err();
            assert_eq!(e.kind(), ErrorKind::OutOfMemory, "{e}");
        }
    }

    #[test]
    fn options_without_a_shader_are_refused_by_name() {
        let check = |samples, options| check_options(&config(samples), &options);
        assert!(check(4, Options::default()).is_ok());
        let lens = Lens {
            aperture_radius: 0.1,
            focus_distance: 5.0,
            blades: 0,
            blade_rotation: 0.0,
        };
        let adaptive = AdaptiveSampling {
            min_samples: 2,
            threshold: 0.01,
            step: 1,
        };
        for (options, name) in [
            (Options::default().clay_behind(), "Clay behind"),
            (Options::default().lens(lens), "depth of field"),
            (Options::default().bloom(Default::default()), "bloom"),
            (Options::default().hdr(), "linear"),
            (Options::default().aovs(), "AOVs"),
            (Options::default().pattern(SamplePattern::Sobol), "Halton"),
            (Options::default().adaptive(adaptive), "adaptive"),
            (Options::default().denoise(Default::default()), "denoiser"),
        ] {
            let e = check(4, options).unwrap_err();
            assert_eq!(e.kind(), ErrorKind::InvalidInput, "{e}");
            assert!(e.to_string().contains(name), "{name}: {e}");
        }
        assert!(check(MAX_SAMPLES, Options::default()).is_ok());
        let e = check(MAX_SAMPLES + 1, Options::default()).unwrap_err();
        assert!(e.to_string().contains("4096"), "{e}");
    }

    #[test]
    fn scenes_that_the_shader_cannot_draw_are_refused() {
        let check = |change: &dyn Fn(&mut SunsetPoleCloudsScene)| {
            let mut scene = SunsetPoleCloudsScene::new();
            change(&mut scene);
            sample_words(&scene, config(1), &Options::default(), 0)
        };
        assert!(check(&|_| {}).is_ok());
        for bad in [
            check(&|scene| scene.lighting.fog_density = f32::NAN),
            check(&|scene| scene.clouds.top_altitude = f32::INFINITY),
            check(&|scene| scene.lighting.sun_dir *= 1.1),
            check(&|scene| scene.lighting.sun_dir = Vec3::ZERO),
        ] {
            assert_eq!(bad.unwrap_err().kind(), ErrorKind::InvalidInput);
        }
    }
}
