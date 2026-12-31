//! QA for the shared geometry buffer, neutral Clay and encoded RGB8 exposure.
//! Geometry parity comes from the renderer. A pair of PNGs alone cannot prove it.
//! [ParityReport] compares two renders of one frame, such as one from the CPU and one from a GPU.

use std::fmt::Write as _;
use std::io::Write as _;
use std::path::Path;

use crate::color::ToneMapper;
use crate::hdr::HdrImage;
use crate::output::replace_file;
use crate::post::ExposureSettings;
use crate::render::{hash_geometry, DualRenderOutput};

mod parity;

pub use parity::{ImageDiff, ParityReport};

/// A Beauty pixel is clipped white when all its channels reach this code value.
/// Before dithering, `tonemap_agx` never lifts the darkest channel above 252.35 of 255,
/// so 255 is out of reach. A neutral radiance above about 3.35 lands in the last
/// 2.4 steps, about the size of the dither, where highlight detail is gone.
///
/// This holds for [ToneMapper::Legacy] only. [ToneMapper::Agx] still resolves highlights in
/// these codes, so [HdrQaReport] measures its clipping before the tone curve.
const CLIPPED_WHITE: u8 = 250;

/// Quantitative QA summary for a rendered Beauty + Clay pair.
#[derive(Debug, Clone)]
pub struct QaReport {
    pub scene: String,
    pub width: u32,
    pub height: u32,
    pub frame: u32,
    pub geometry_hash_hex: String,
    /// Pixels missing a matching RGB or shared geometry entry.
    pub geometry_parity_mismatch_px: u64,
    /// CRCs of decoded, tightly packed RGB8, for detecting stale PNG/report pairs.
    pub beauty_crc32: u32,
    pub clay_crc32: u32,
    pub clay_max_chroma_diff: u8,
    pub clay_non_neutral_px: u64,
    pub beauty_mean_luma: f64,
    pub clay_mean_luma: f64,
    pub beauty_clipped_white_pct: f64,
    pub pass: bool,
}

fn luma(pixel: &[u8]) -> f64 {
    0.2126 * f64::from(pixel[0]) + 0.7152 * f64::from(pixel[1]) + 0.0722 * f64::from(pixel[2])
}

impl QaReport {
    /// Both shaders receive the same hit. Check that every pixel still has a
    /// complete pair and valid shared metadata, even for user-edited buffers.
    pub fn evaluate(scene: &str, frame: u32, out: &DualRenderOutput) -> Self {
        let (b, c) = (&out.beauty, &out.clay);
        let total_px = u64::from(b.width) * u64::from(b.height);
        let same_size = (b.width, b.height) == (c.width, c.height);
        let paired = if same_size {
            total_px
                .min((b.rgb.len().min(c.rgb.len()) / 3) as u64)
                .min(out.geometry.len() as u64)
        } else {
            0
        };
        let geometry_ok = out.geometry.len() as u64 == total_px
            && out
                .geometry
                .iter()
                .all(|g| g.depth.is_finite() && g.depth >= 0.0)
            && hash_geometry(&out.geometry) == out.geometry_hash;

        let mut max_chroma = 0;
        let mut non_neutral = 0;
        let mut b_luma_sum = 0.0;
        let mut c_luma_sum = 0.0;
        let mut clipped_white = 0_u64;
        for (beauty, clay) in b.rgb.chunks_exact(3).zip(c.rgb.chunks_exact(3)) {
            if beauty.iter().all(|&v| v >= CLIPPED_WHITE) {
                clipped_white += 1;
            }
            b_luma_sum += luma(beauty);
            c_luma_sum += luma(clay);
            let d = clay[0].max(clay[1]).max(clay[2]) - clay[0].min(clay[1]).min(clay[2]);
            max_chroma = max_chroma.max(d);
            if d > 0 {
                non_neutral += 1;
            }
        }
        let denom = total_px.max(1) as f64;
        let pass = same_size
            && b.validate().is_ok()
            && c.validate().is_ok()
            && geometry_ok
            && paired == total_px
            && non_neutral == 0;

        Self {
            scene: scene.to_string(),
            width: b.width,
            height: b.height,
            frame,
            geometry_hash_hex: format!("{:016x}", out.geometry_hash),
            geometry_parity_mismatch_px: total_px - paired,
            beauty_crc32: crc32fast::hash(&b.rgb),
            clay_crc32: crc32fast::hash(&c.rgb),
            clay_max_chroma_diff: max_chroma,
            clay_non_neutral_px: non_neutral,
            beauty_mean_luma: b_luma_sum / denom,
            clay_mean_luma: c_luma_sum / denom,
            beauty_clipped_white_pct: clipped_white as f64 / denom * 100.0,
            pass,
        }
    }

    /// Pretty-print JSON. User-edited non-finite metrics fail QA and serialize as null.
    pub fn to_json(&self) -> String {
        let finite = self.beauty_mean_luma.is_finite()
            && self.clay_mean_luma.is_finite()
            && self.beauty_clipped_white_pct.is_finite();
        format!(
            concat!(
                "{{\n",
                "  \"scene\": \"{}\",\n",
                "  \"width\": {},\n",
                "  \"height\": {},\n",
                "  \"frame\": {},\n",
                "  \"geometry_hash\": \"{}\",\n",
                "  \"geometry_parity_mismatch_px\": {},\n",
                "  \"beauty_crc32\": {},\n",
                "  \"clay_crc32\": {},\n",
                "  \"clay_max_chroma_diff\": {},\n",
                "  \"clay_non_neutral_px\": {},\n",
                "  \"beauty_mean_luma\": {},\n",
                "  \"clay_mean_luma\": {},\n",
                "  \"beauty_clipped_white_pct\": {},\n",
                "  \"pass\": {}\n",
                "}}\n"
            ),
            escape(&self.scene),
            self.width,
            self.height,
            self.frame,
            escape(&self.geometry_hash_hex),
            self.geometry_parity_mismatch_px,
            self.beauty_crc32,
            self.clay_crc32,
            self.clay_max_chroma_diff,
            self.clay_non_neutral_px,
            number(self.beauty_mean_luma, 3),
            number(self.clay_mean_luma, 3),
            number(self.beauty_clipped_white_pct, 4),
            self.pass && finite
        )
    }

    /// Writes [Self::to_json] to a file, with the guarantees and exceptions of
    /// [ImageBuffer::save_png](crate::render::ImageBuffer::save_png).
    pub fn save_json<P: AsRef<Path>>(&self, path: P) -> std::io::Result<()> {
        replace_file(path.as_ref(), |w| w.write_all(self.to_json().as_bytes()))
    }
}

/// QA of the linear images of [RenderOptions::hdr](crate::render::RenderOptions::hdr). It adds
/// to [QaReport], which stays the test of the 8-bit pair and does not know the tone mapper.
#[derive(Debug, Clone, PartialEq)]
#[non_exhaustive]
pub struct HdrQaReport {
    pub width: u32,
    pub height: u32,
    /// Beauty pixels with a channel that is infinite or not a number.
    pub non_finite_px: u64,
    /// Beauty pixels with a channel below zero.
    pub negative_px: u64,
    /// Largest channel and mean Rec.709 luminance of the finite Beauty pixels, with the
    /// exposure and before the bloom.
    pub peak: f64,
    pub mean_luminance: f64,
    /// Part of the pixels whose darkest channel is at or above [ToneMapper::white] with the
    /// exposure and before the bloom. They have lost all detail. Zero for a tone mapper
    /// without a white point.
    pub clipped_pct: f64,
    /// Clay pixels whose channels do not have the same bits.
    pub clay_non_neutral_px: u64,
    /// True if both images are complete and of one size, every value is finite, and the
    /// Clay is neutral. Clipping and negative values are for the reader to judge.
    pub pass: bool,
}

impl HdrQaReport {
    /// `exposure` and `tone_mapper` are those of the render.
    pub fn evaluate(
        beauty: &HdrImage,
        clay: &HdrImage,
        exposure: Option<ExposureSettings>,
        tone_mapper: ToneMapper,
    ) -> Self {
        let gain = exposure.map_or(1.0, |e| f64::from(e.multiplier()));
        let white = tone_mapper.white().map_or(f64::INFINITY, f64::from);
        let (mut non_finite_px, mut negative_px, mut clipped) = (0, 0, 0_u64);
        let (mut peak, mut sum) = (0.0_f64, 0.0);
        for c in &beauty.rgb {
            negative_px += u64::from(c.to_array().iter().any(|&v| v < 0.0));
            if !c.is_finite() {
                non_finite_px += 1;
                continue;
            }
            let [r, g, b] = c.to_array().map(|v| f64::from(v) * gain);
            peak = peak.max(r).max(g).max(b);
            sum += 0.2126 * r + 0.7152 * g + 0.0722 * b;
            clipped += u64::from(r.min(g).min(b) >= white);
        }
        let clay_finite = clay.rgb.iter().all(|c| c.is_finite());
        let neutral = |c: &glam::Vec3| {
            let [r, g, b] = c.to_array().map(f32::to_bits);
            r == g && g == b
        };
        let clay_non_neutral_px = clay.rgb.iter().filter(|c| !neutral(c)).count() as u64;
        let complete = beauty.validate().is_ok()
            && clay.validate().is_ok()
            && (beauty.width, beauty.height) == (clay.width, clay.height);
        let total = beauty.rgb.len().max(1) as f64;
        let finite = (total - non_finite_px as f64).max(1.0);
        Self {
            width: beauty.width,
            height: beauty.height,
            non_finite_px,
            negative_px,
            peak,
            mean_luminance: sum / finite,
            clipped_pct: clipped as f64 / total * 100.0,
            clay_non_neutral_px,
            pass: complete && non_finite_px == 0 && clay_finite && clay_non_neutral_px == 0,
        }
    }
}

fn number(value: f64, precision: usize) -> String {
    if value.is_finite() {
        format!("{value:.precision$}")
    } else {
        "null".to_owned()
    }
}

fn escape(s: &str) -> String {
    let mut result = String::with_capacity(s.len());
    for c in s.chars() {
        match c {
            '"' => result.push_str("\\\""),
            '\\' => result.push_str("\\\\"),
            '\n' => result.push_str("\\n"),
            '\r' => result.push_str("\\r"),
            '\t' => result.push_str("\\t"),
            '\0'..='\x1f' => write!(result, "\\u{:04x}", c as u32).unwrap(),
            _ => result.push(c),
        }
    }
    result
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::backend::CpuRayonBackend;
    use crate::camera::Camera;
    use crate::math::Ray;
    use crate::render::{try_render_dual, ImageBuffer, PixelGeometry, RenderConfig, Scene};
    use crate::sdf::Hit;
    use glam::Vec3;

    /// Every ray misses and sees the same neutral radiance.
    struct Uniform(f32);

    impl Scene for Uniform {
        fn name(&self) -> &'static str {
            "uniform"
        }
        fn description(&self) -> &'static str {
            "one radiance everywhere"
        }
        fn camera(&self, _: f32) -> Camera {
            Camera::look_at(Vec3::ZERO, Vec3::NEG_Z, Vec3::Y, 45.0)
        }
        fn trace_primary(&self, _: &Ray, _: f32) -> Option<Hit> {
            None
        }
        fn shade_beauty(&self, _: &Ray, _: Option<&Hit>, _: f32) -> Vec3 {
            Vec3::splat(self.0)
        }
        fn shade_clay(&self, _: &Ray, _: Option<&Hit>, _: f32) -> f32 {
            0.5
        }
    }

    fn pair() -> DualRenderOutput {
        let geometry = vec![PixelGeometry::default(); 2];
        DualRenderOutput {
            beauty: ImageBuffer {
                width: 2,
                height: 1,
                rgb: vec![255, 255, 255, 255, 0, 0],
            },
            clay: ImageBuffer::new(2, 1),
            geometry_hash: hash_geometry(&geometry),
            geometry,
        }
    }

    #[test]
    fn measures_rec709_and_detects_a_single_tinted_pixel() {
        let mut out = pair();
        out.clay.rgb[2] = 255;
        let report = QaReport::evaluate("test", 3, &out);
        assert!(!report.pass);
        assert_eq!(report.clay_non_neutral_px, 1);
        assert_eq!(report.clay_max_chroma_diff, 255);
        assert!((report.beauty_mean_luma - 154.6065).abs() < 1e-6);
        assert!((report.clay_mean_luma - 9.2055).abs() < 1e-6);
        assert_eq!(report.beauty_clipped_white_pct, 50.0);
    }

    #[test]
    fn overexposed_renders_count_as_clipped_white() {
        for (radiance, expected) in [(2.0, 0.0), (4.0, 100.0), (1e6, 100.0)] {
            let cfg = RenderConfig {
                width: 64,
                height: 36,
                frame: 0,
                fps: 30,
                samples: 1,
            };
            let out = try_render_dual(&Uniform(radiance), &CpuRayonBackend::new(), cfg).unwrap();
            let report = QaReport::evaluate("uniform", cfg.frame, &out);
            assert_eq!(
                report.beauty_clipped_white_pct, expected,
                "radiance {radiance}"
            );
        }
    }

    #[test]
    fn clipped_white_needs_every_channel_at_250_or_more() {
        for (rgb, expected) in [
            ([250, 250, 250], 100.0),
            ([249, 249, 249], 0.0),
            ([249, 255, 255], 0.0),
            ([255, 249, 255], 0.0),
            ([255, 255, 249], 0.0),
        ] {
            let mut out = pair();
            out.beauty.rgb = [rgb, rgb].concat();
            let report = QaReport::evaluate("test", 0, &out);
            assert_eq!(report.beauty_clipped_white_pct, expected, "{rgb:?}");
        }
    }

    #[test]
    fn malformed_buffers_and_stale_geometry_fail_closed() {
        let check = |out: &DualRenderOutput| QaReport::evaluate("test", 0, out);
        let mut out = pair();
        assert!(check(&out).pass);
        out.geometry[0].depth = 1.0;
        assert!(!check(&out).pass);
        out.geometry[0].depth = f32::NAN;
        assert!(!check(&out).pass);
        let mut out = pair();
        out.geometry.pop();
        assert_eq!(check(&out).geometry_parity_mismatch_px, 1);
        assert!(!check(&out).pass);
        let mut out = pair();
        out.clay.rgb.pop();
        assert!(!check(&out).pass);
        let mut out = pair();
        out.beauty.width = u32::MAX;
        out.beauty.height = u32::MAX;
        assert!(!check(&out).pass);
    }

    #[test]
    fn json_escapes_strings_and_never_writes_non_finite_numbers() {
        let mut report = QaReport::evaluate("雲\"\\\t\r\n\0\u{001f}", 0, &pair());
        report.geometry_hash_hex = "a\"b".into();
        report.beauty_mean_luma = f64::NAN;
        report.clay_mean_luma = f64::INFINITY;
        let json = report.to_json();
        assert!(json.contains(r#"雲\"\\\t\r\n\u0000\u001f"#));
        assert!(json.contains(r#"a\"b"#));
        assert_eq!(json.matches("null").count(), 2);
        assert!(json.contains("\"pass\": false"));
    }

    fn hdr(rgb: &[Vec3]) -> HdrImage {
        HdrImage {
            width: rgb.len() as u32,
            height: 1,
            rgb: rgb.to_vec(),
        }
    }

    #[test]
    fn hdr_clipping_follows_the_tone_mapper_and_leaves_the_8_bit_rule_alone() {
        // A radiance of 8 is white for the old curve and has detail with AgX.
        let beauty = hdr(&[8.0, 15.0, 17.0, 1000.0].map(Vec3::splat));
        let clay = hdr(&[Vec3::splat(0.5); 4]);
        let check = |exposure, tone| HdrQaReport::evaluate(&beauty, &clay, exposure, tone);
        let agx = check(None, ToneMapper::Agx);
        assert!(agx.pass && agx.clipped_pct == 50.0 && agx.peak == 1000.0);
        assert!((agx.mean_luminance - 260.0).abs() < 1e-9);
        assert_eq!(check(None, ToneMapper::Legacy).clipped_pct, 0.0);
        let darker = Some(ExposureSettings::NEUTRAL.brighter(-1.0));
        assert_eq!(check(darker, ToneMapper::Agx).clipped_pct, 25.0);

        let bytes = |tone: ToneMapper| tone.to_u8(Vec3::splat(8.0), 1, 1, 0);
        assert!(bytes(ToneMapper::Legacy)
            .iter()
            .all(|&v| v >= CLIPPED_WHITE));
        assert!(bytes(ToneMapper::Agx).iter().all(|&v| v < CLIPPED_WHITE));
    }

    #[test]
    fn hdr_reports_fail_for_broken_values_tinted_clay_and_wrong_sizes() {
        let good = hdr(&[Vec3::ONE; 2]);
        let check = |beauty: &HdrImage, clay: &HdrImage| {
            HdrQaReport::evaluate(beauty, clay, None, ToneMapper::Agx)
        };
        assert!(check(&good, &good).pass);
        let nan = check(&hdr(&[Vec3::ONE, Vec3::new(0.0, f32::NAN, 1.0)]), &good);
        assert!(!nan.pass && nan.non_finite_px == 1 && nan.mean_luminance == 1.0);
        let negative = check(&hdr(&[Vec3::ONE, Vec3::new(0.0, -0.1, 1.0)]), &good);
        assert!(negative.pass && negative.negative_px == 1);
        let tinted = check(
            &good,
            &hdr(&[Vec3::ONE, Vec3::new(1.0, 1.0, 1.0 + f32::EPSILON)]),
        );
        assert!(!tinted.pass && tinted.clay_non_neutral_px == 1);
        assert!(!check(&good, &hdr(&[Vec3::ONE, Vec3::INFINITY])).pass);
        assert!(!check(&good, &hdr(&[Vec3::ONE])).pass);
        let mut short = good.clone();
        short.rgb.pop();
        assert!(!check(&short, &good).pass);
    }
}
