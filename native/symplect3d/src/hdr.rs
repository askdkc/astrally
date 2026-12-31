//! Linear images before the conversion to 8 bits, buffers for denoising and compositing, and
//! their files: 16-bit PNG, Radiance HDR and OpenEXR.

use std::io::{self, ErrorKind, Write};
use std::path::Path;

use glam::Vec3;

use crate::color::ToneMapper;
use crate::math::portable::{exp_f64, ln_f64};
use crate::output::replace_file;
use crate::post::ExposureSettings;
use crate::render::{pixel_count, ImageBuffer};

/// Linear scene-referred RGB with the primaries of Rec.709, row by row from the top.
#[derive(Debug, Clone, PartialEq)]
pub struct HdrImage {
    pub width: u32,
    pub height: u32,
    /// `width * height` pixels.
    pub rgb: Vec<Vec3>,
}

/// Meaning of the numbers in [HdrImage::save_png16].
#[derive(Debug, Clone, Copy, PartialEq)]
#[non_exhaustive]
pub enum Png16 {
    /// The sRGB curve. Radiance from 0 to 1 fits, the rest is clipped.
    Srgb,
    /// HDR video: the primaries of BT.2020 and the PQ curve of SMPTE ST 2084, declared in a
    /// `cICP` chunk. Radiance 1 is shown with this luminance in cd/m², 203 for reference
    /// white by ITU-R BT.2408. More than 10000 cd/m² is clipped.
    Rec2020Pq { white: f32 },
}

impl HdrImage {
    /// Checks the size and the number of pixels.
    pub fn validate(&self) -> io::Result<()> {
        if self.rgb.len() != pixel_count(self.width, self.height)? {
            return Err(invalid("the pixels do not match the image dimensions"));
        }
        Ok(())
    }

    /// The image with another exposure. A finite value that would leave the range of f32
    /// stays at ±[f32::MAX]. Values that were not finite before are multiplied as they are.
    pub fn expose(&self, exposure: ExposureSettings) -> io::Result<Self> {
        self.validate()?;
        exposure.validate()?;
        let gain = exposure.multiplier();
        Ok(Self {
            rgb: self
                .rgb
                .iter()
                .map(|&c| {
                    let scaled = |x: f32| match x * gain {
                        y if y.is_infinite() && x.is_finite() => f32::MAX.copysign(y),
                        y => y,
                    };
                    Vec3::new(scaled(c.x), scaled(c.y), scaled(c.z))
                })
                .collect(),
            ..*self
        })
    }

    /// The 8-bit image with the dither of `frame`. `origin` is the pixel of the frame in the
    /// upper left corner, `(0, 0)` without a [Region](crate::render::Region). A renderer with
    /// the same settings gives the same bytes, so a picture can be graded without tracing.
    pub fn tone_map(
        &self,
        tone_mapper: ToneMapper,
        frame: u32,
        origin: (u32, u32),
    ) -> io::Result<ImageBuffer> {
        self.validate()?;
        let mut image = ImageBuffer::try_new(self.width, self.height)?;
        for (i, (c, out)) in self
            .rgb
            .iter()
            .zip(image.rgb.chunks_exact_mut(3))
            .enumerate()
        {
            let (x, y) = (i as u32 % self.width, i as u32 / self.width);
            let (x, y) = (origin.0.wrapping_add(x), origin.1.wrapping_add(y));
            out.copy_from_slice(&tone_mapper.to_u8(*c, x, y, frame));
        }
        Ok(image)
    }

    /// Writes RGB with 16 bits per channel and without dither. There is no tone curve: apply
    /// [ToneMapper::apply] first where highlights must fit. Files are replaced as by
    /// [ImageBuffer::save_png]. A value that is not finite is an [ErrorKind::InvalidData].
    pub fn save_png16<P: AsRef<Path>>(&self, path: P, encoding: Png16) -> io::Result<()> {
        self.check()?;
        let encode: &dyn Fn(Vec3) -> [f64; 3] = match encoding {
            Png16::Srgb => &|c| c.to_array().map(|x| srgb(f64::from(x))),
            Png16::Rec2020Pq { white } => {
                if !(white > 0.0 && white <= 10_000.0) {
                    return Err(invalid("the white of PQ must be above 0 and up to 10000"));
                }
                &move |c| rec2020(c).map(|x| pq(x * f64::from(white)))
            }
        };
        let mut bytes = Vec::with_capacity(self.rgb.len() * 6);
        for &c in &self.rgb {
            for v in encode(c) {
                bytes.extend(((v * 65535.0).round() as u16).to_be_bytes());
            }
        }
        replace_file(path.as_ref(), |writer| {
            let mut encoder = png::Encoder::new(writer, self.width, self.height);
            encoder.set_color(png::ColorType::Rgb);
            encoder.set_depth(png::BitDepth::Sixteen);
            // Neighboring values differ in the low bytes, which only a filter can shrink.
            encoder.set_filter(png::FilterType::Paeth);
            if encoding == Png16::Srgb {
                encoder.set_source_srgb(png::SrgbRenderingIntent::RelativeColorimetric);
            }
            let mut png_writer = encoder.write_header().map_err(io::Error::other)?;
            if encoding != Png16::Srgb {
                // BT.2020 primaries, PQ, RGB and full range by ITU-T H.273.
                let cicp = png::chunk::ChunkType(*b"cICP");
                png_writer
                    .write_chunk(cicp, &[9, 16, 0, 1])
                    .map_err(io::Error::other)?;
            }
            png_writer
                .write_image_data(&bytes)
                .map_err(io::Error::other)?;
            png_writer.finish().map_err(io::Error::other)
        })
    }

    /// Writes a Radiance `.hdr` file: 8 bits per channel with a common exponent, a precision
    /// of about 1%. Negative values become 0, as the format has none. Files are replaced as
    /// by [ImageBuffer::save_png].
    pub fn save_hdr<P: AsRef<Path>>(&self, path: P) -> io::Result<()> {
        self.check()?;
        replace_file(path.as_ref(), |writer| {
            let (w, h) = (self.width, self.height);
            write!(
                writer,
                "#?RADIANCE\nFORMAT=32-bit_rle_rgbe\n\n-Y {h} +X {w}\n"
            )?;
            // Pixels without run lengths. The largest mantissa is at least 128, so none of
            // them looks like the marks of a run, (1, 1, 1) and (2, 2, less than 128).
            self.rgb
                .iter()
                .try_for_each(|&c| writer.write_all(&rgbe(c)))
        })
    }

    /// Writes an OpenEXR file with the bits of the image: channels `R`, `G` and `B` of 32-bit
    /// floats, not compressed. Files are replaced as by [ImageBuffer::save_png].
    pub fn save_exr<P: AsRef<Path>>(&self, path: P) -> io::Result<()> {
        self.check()?;
        let channel = |i: usize| move |at: usize| self.rgb[at][i];
        let (r, g, b) = (channel(0), channel(1), channel(2));
        let channels: [Channel; 3] = [("B", &b), ("G", &g), ("R", &r)];
        write_exr(path.as_ref(), [self.width, self.height], &channels)
    }

    fn check(&self) -> io::Result<()> {
        self.validate()?;
        finite(self.rgb.iter().all(|c| c.is_finite()))
    }
}

/// What the first surfaces look like, for denoising and compositing. Row by row like
/// [HdrImage::rgb].
#[derive(Debug, Clone, PartialEq)]
#[non_exhaustive]
pub struct AovBuffers {
    pub width: u32,
    pub height: u32,
    /// Mean of [SceneFrame::albedo](crate::render::SceneFrame::albedo) over the samples.
    /// Misses and hits without a value count as black. Empty if no sample of the image
    /// returned a value.
    pub albedo: Vec<Vec3>,
    /// Mean normal of the samples in world coordinates. Misses count as zero, and it is
    /// shorter than 1 where the samples see different normals.
    pub normal: Vec<Vec3>,
    /// Depth of the first sample along the view of the camera in m, by
    /// [Camera::depth_of](crate::camera::Camera::depth_of), and 0 for a miss. It belongs to
    /// the hit of [PixelGeometry::depth](crate::render::PixelGeometry::depth), which holds
    /// the distance along the ray instead.
    pub depth: Vec<f32>,
    /// Variance of the Rec.709 luminance of Beauty between the samples of the pixel, with
    /// `samples - 1` in the denominator. Divide it by the samples for the variance of the
    /// pixel itself, with [AdaptiveSampling](crate::sampling::AdaptiveSampling) by those of
    /// [RenderLayers::sample_counts](crate::render::RenderLayers::sample_counts). Zero for a
    /// single sample.
    pub variance: Vec<f32>,
    /// Like [Self::variance], for the luminance of Clay. [Self::save_exr] leaves it out.
    pub clay_variance: Vec<f32>,
}

impl AovBuffers {
    pub fn validate(&self) -> io::Result<()> {
        let n = pixel_count(self.width, self.height)?;
        let albedo = self.albedo.is_empty() || self.albedo.len() == n;
        let numbers = [&self.depth, &self.variance, &self.clay_variance];
        if !albedo || self.normal.len() != n || numbers.iter().any(|v| v.len() != n) {
            return Err(invalid("the buffers do not match the image dimensions"));
        }
        Ok(())
    }

    /// Writes one OpenEXR file with the channels `Z`, `albedo.R` to `albedo.B` if there is an
    /// albedo, `normal.X` to `normal.Z` and `variance.V`, all 32-bit floats and not
    /// compressed. Files are replaced as by [ImageBuffer::save_png].
    pub fn save_exr<P: AsRef<Path>>(&self, path: P) -> io::Result<()> {
        self.validate()?;
        let vectors = self.albedo.iter().chain(&self.normal);
        let numbers = self.depth.iter().chain(&self.variance);
        finite(vectors.clone().all(|c| c.is_finite()) && numbers.clone().all(|x| x.is_finite()))?;
        let part = |of: &'static str| {
            let buffer = if of == "albedo" {
                &self.albedo
            } else {
                &self.normal
            };
            move |i: usize| move |at: usize| buffer[at][i]
        };
        let (albedo, normal) = (part("albedo"), part("normal"));
        let (r, g, b) = (albedo(0), albedo(1), albedo(2));
        let (x, y, z) = (normal(0), normal(1), normal(2));
        let depth = |at: usize| self.depth[at];
        let variance = |at: usize| self.variance[at];
        // In the order of their names, as the format wants it.
        let mut channels: Vec<Channel> = vec![("Z", &depth)];
        if !self.albedo.is_empty() {
            channels.extend([
                ("albedo.B", &b as &(dyn Fn(usize) -> f32 + Sync)),
                ("albedo.G", &g),
                ("albedo.R", &r),
            ]);
        }
        channels.extend([
            ("normal.X", &x as &(dyn Fn(usize) -> f32 + Sync)),
            ("normal.Y", &y),
            ("normal.Z", &z),
            ("variance.V", &variance),
        ]);
        write_exr(path.as_ref(), [self.width, self.height], &channels)
    }
}

/// The sRGB curve in f64, enough for 16 bits.
fn srgb(x: f64) -> f64 {
    let x = x.clamp(0.0, 1.0);
    if x <= 0.0031308 {
        12.92 * x
    } else {
        1.055 * power(x, 1.0 / 2.4) - 0.055
    }
}

/// `x^y` for a normal `x` above 0.
fn power(x: f64, y: f64) -> f64 {
    exp_f64(y * ln_f64(x))
}

/// Linear Rec.709 to linear BT.2020, by ITU-R BT.2087.
fn rec2020(c: Vec3) -> [f64; 3] {
    let [r, g, b] = c.to_array().map(f64::from);
    [
        0.6274 * r + 0.3293 * g + 0.0433 * b,
        0.0691 * r + 0.9195 * g + 0.0114 * b,
        0.0164 * r + 0.0880 * g + 0.8956 * b,
    ]
}

/// The PQ curve of SMPTE ST 2084 for a luminance in cd/m².
fn pq(luminance: f64) -> f64 {
    let y = (luminance / 10_000.0).clamp(1e-30, 1.0);
    let y = power(y, 2610.0 / 16384.0);
    let ratio = (3424.0 / 4096.0 + 2413.0 / 128.0 * y) / (1.0 + 2392.0 / 128.0 * y);
    power(ratio, 2523.0 / 32.0).min(1.0)
}

/// Three mantissas and their common exponent. The colors are `mantissa / 256 * 2^(e - 128)`.
fn rgbe(c: Vec3) -> [u8; 4] {
    // The exponent of a larger value would not fit a byte.
    let c = c
        .max(Vec3::ZERO)
        .min(Vec3::splat(f32::from_bits(0x7eff_ffff)));
    let largest = c.x.max(c.y).max(c.z);
    if largest < 1e-32 {
        return [0; 4];
    }
    // One more than the exponent of f32, so that the mantissa lies between a half and one.
    let exponent = (largest.to_bits() >> 23) as i32 - 126;
    let scale = f64::from_bits(((1023 + 8 - exponent) as u64) << 52);
    let [r, g, b] = c.to_array().map(|x| (f64::from(x) * scale) as u8);
    [r, g, b, (exponent + 128) as u8]
}

/// Name and value at the index of a pixel.
type Channel<'a> = (&'a str, &'a (dyn Fn(usize) -> f32 + Sync));

/// A single-part scanline file without compression. The channels must be sorted by name.
fn write_exr(path: &Path, [w, h]: [u32; 2], channels: &[Channel]) -> io::Result<()> {
    let mut header = vec![0x76, 0x2f, 0x31, 0x01, 2, 0, 0, 0];
    let mut attribute = |name: &str, kind: &str, value: &[u8]| {
        for text in [name, kind] {
            header.extend(text.as_bytes());
            header.push(0);
        }
        header.extend((value.len() as u32).to_le_bytes());
        header.extend(value);
    };
    let mut list = Vec::new();
    for (name, _) in channels {
        list.extend(name.as_bytes());
        // 32-bit float, not perceptually linear, and one sample per pixel.
        list.extend([0, 2, 0, 0, 0, 0, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0]);
    }
    list.push(0);
    let window: Vec<u8> = [0, 0, w - 1, h - 1]
        .iter()
        .flat_map(|x| x.to_le_bytes())
        .collect();
    let one = 1.0_f32.to_le_bytes();
    attribute("channels", "chlist", &list);
    attribute("compression", "compression", &[0]);
    attribute("dataWindow", "box2i", &window);
    attribute("displayWindow", "box2i", &window);
    attribute("lineOrder", "lineOrder", &[0]);
    attribute("pixelAspectRatio", "float", &one);
    attribute("screenWindowCenter", "v2f", &[0; 8]);
    attribute("screenWindowWidth", "float", &one);
    header.push(0);

    let row = w as usize * channels.len() * 4;
    let first = header.len() as u64 + u64::from(h) * 8;
    replace_file(path, |writer| {
        writer.write_all(&header)?;
        for y in 0..u64::from(h) {
            writer.write_all(&(first + y * (row as u64 + 8)).to_le_bytes())?;
        }
        for y in 0..h {
            writer.write_all(&y.to_le_bytes())?;
            writer.write_all(&(row as u32).to_le_bytes())?;
            let start = y as usize * w as usize;
            for (_, value) in channels {
                for at in start..start + w as usize {
                    writer.write_all(&value(at).to_le_bytes())?;
                }
            }
        }
        Ok(())
    })
}

fn invalid(message: &'static str) -> io::Error {
    io::Error::new(ErrorKind::InvalidInput, message)
}

fn finite(all: bool) -> io::Result<()> {
    if all {
        return Ok(());
    }
    let message = "a value of the image is not finite";
    Err(io::Error::new(ErrorKind::InvalidData, message))
}
