//! How far a picture is from its reference: [ParityReport].

use std::io::{self, Write as _};
use std::path::Path;

use super::{luma, number, QaReport};
use crate::math::portable;
use crate::output::replace_file;
use crate::render::{DualRenderOutput, ImageBuffer};

/// Differences up to this many code values come from the rounding before the dither.
const TOLERANCE: u8 = 2;
/// Depths may differ by this part.
const DEPTH_TOLERANCE: f64 = 0.01;
/// Side of the windows of [ImageDiff::ssim].
const WINDOW: usize = 8;

/// The difference between two RGB8 pictures.
#[derive(Debug, Clone, Copy, PartialEq)]
#[non_exhaustive]
pub struct ImageDiff {
    /// Peak signal-to-noise ratio over all channels in dB. Infinite for equal pictures.
    pub psnr_db: f64,
    /// Mean structural similarity of the Rec.709 luma, 1 for equal pictures. The windows are
    /// the 8x8 tiles of the picture with equal weights, so values differ a little from those of
    /// tools with a sliding Gaussian window.
    pub ssim: f64,
    /// Largest difference of a channel in code values.
    pub max_channel_diff: u8,
    /// Part of the pixels with a channel that differs by more than 2 code values.
    pub outlier_pct: f64,
}

impl ImageDiff {
    /// Returns `None` if a picture is incomplete or the sizes differ.
    pub fn measure(reference: &ImageBuffer, candidate: &ImageBuffer) -> Option<Self> {
        let size = |image: &ImageBuffer| (image.width, image.height);
        if reference.validate().is_err()
            || candidate.validate().is_err()
            || size(reference) != size(candidate)
        {
            return None;
        }
        let (mut squares, mut largest, mut outliers) = (0_u64, 0, 0_u64);
        let pixels = reference.rgb.chunks_exact(3);
        for (a, b) in pixels.zip(candidate.rgb.chunks_exact(3)) {
            let diffs = [0, 1, 2].map(|k| a[k].abs_diff(b[k]));
            squares += diffs.iter().map(|&d| u64::from(d).pow(2)).sum::<u64>();
            let most = diffs[0].max(diffs[1]).max(diffs[2]);
            largest = largest.max(most);
            outliers += u64::from(most > TOLERANCE);
        }
        let mean_square = squares as f64 / reference.rgb.len() as f64;
        Some(Self {
            psnr_db: if squares == 0 {
                f64::INFINITY
            } else {
                10.0 * portable::log10_f64(255.0 * 255.0 / mean_square)
            },
            ssim: ssim(reference, candidate),
            max_channel_diff: largest,
            outlier_pct: outliers as f64 / (reference.rgb.len() / 3) as f64 * 100.0,
        })
    }

    fn passes(&self) -> bool {
        self.psnr_db >= ParityReport::MIN_PSNR_DB
            && self.ssim >= ParityReport::MIN_SSIM
            && self.outlier_pct <= ParityReport::MAX_OUTLIER_PCT
    }

    fn to_json(self) -> String {
        format!(
            concat!(
                "{{ \"psnr_db\": {}, \"ssim\": {}, ",
                "\"max_channel_diff\": {}, \"outlier_pct\": {} }}"
            ),
            number(self.psnr_db, 2),
            number(self.ssim, 6),
            self.max_channel_diff,
            number(self.outlier_pct, 5)
        )
    }
}

/// The mean over all tiles. Those at the right and bottom edges can be smaller.
fn ssim(a: &ImageBuffer, b: &ImageBuffer) -> f64 {
    const C1: f64 = (0.01 * 255.0) * (0.01 * 255.0);
    const C2: f64 = (0.03 * 255.0) * (0.03 * 255.0);
    let (width, height) = (a.width as usize, a.height as usize);
    let (mut sum, mut tiles) = (0.0, 0_u32);
    for top in (0..height).step_by(WINDOW) {
        for left in (0..width).step_by(WINDOW) {
            let (mut n, mut x, mut y) = (0.0, 0.0, 0.0);
            let (mut xx, mut yy, mut xy) = (0.0, 0.0, 0.0);
            for row in top..height.min(top + WINDOW) {
                for column in left..width.min(left + WINDOW) {
                    let at = (row * width + column) * 3;
                    let (p, q) = (luma(&a.rgb[at..at + 3]), luma(&b.rgb[at..at + 3]));
                    n += 1.0;
                    x += p;
                    y += q;
                    xx += p * p;
                    yy += q * q;
                    xy += p * q;
                }
            }
            let (x, y) = (x / n, y / n);
            let (var_x, var_y, cov) = (xx / n - x * x, yy / n - y * y, xy / n - x * y);
            sum += (2.0 * x * y + C1) * (2.0 * cov + C2)
                / ((x * x + y * y + C1) * (var_x + var_y + C2));
            tiles += 1;
        }
    }
    sum / f64::from(tiles)
}

/// Compares a render with its reference. Compare frames of at least 640x360: in a much smaller
/// one, a single pixel at the outline of a shape can exceed the limits. The usual pair is a render of
/// `Gpu::render` and one of [try_render_with](crate::render::try_render_with).
///
/// ```
/// use symplect3d::backend::CpuRayonBackend;
/// use symplect3d::qa::ParityReport;
/// use symplect3d::render::{try_render_dual, RenderConfig};
/// use symplect3d::scenes::SunsetPoleCloudsScene;
///
/// let cfg = RenderConfig { width: 64, height: 36, frame: 0, fps: 30, samples: 1 };
/// let reference = try_render_dual(&SunsetPoleCloudsScene::new(), &CpuRayonBackend::new(), cfg)?;
/// let mut other = reference.clone();
/// other.beauty.rgb[0] ^= 1;
/// let report = ParityReport::compare(&reference, &other);
/// assert!(report.pass);
/// assert_eq!(report.beauty.unwrap().max_channel_diff, 1);
/// # Ok::<(), std::io::Error>(())
/// ```
#[derive(Debug, Clone, PartialEq)]
#[non_exhaustive]
pub struct ParityReport {
    /// `None` if the pictures cannot be compared, which fails the report.
    pub beauty: Option<ImageDiff>,
    pub clay: Option<ImageDiff>,
    /// Pixels that show another surface than the reference. All of them if the two renders
    /// have different numbers of pixels.
    pub surface_mismatch_px: u64,
    /// Pixels with the surface of the reference, but a depth more than 1% off.
    pub depth_mismatch_px: u64,
    /// Pixels of the reference.
    pub total_px: u64,
    pub pass: bool,
}

impl ParityReport {
    /// The least [ImageDiff::psnr_db] of a passed report.
    pub const MIN_PSNR_DB: f64 = 50.0;
    /// The least [ImageDiff::ssim] of a passed report.
    pub const MIN_SSIM: f64 = 0.99;
    /// The largest [ImageDiff::outlier_pct] of a passed report. [Self::surface_mismatch_px] and
    /// [Self::depth_mismatch_px] together must not exceed this part of the pixels either. A ray
    /// that grazes an edge can hit in one render and miss in the other. This changes a few
    /// single pixels a lot, so the report has no limit for [ImageDiff::max_channel_diff].
    pub const MAX_OUTLIER_PCT: f64 = 0.1;

    /// Both renders also have to pass [QaReport].
    pub fn compare(reference: &DualRenderOutput, candidate: &DualRenderOutput) -> Self {
        let beauty = ImageDiff::measure(&reference.beauty, &candidate.beauty);
        let clay = ImageDiff::measure(&reference.clay, &candidate.clay);
        let total_px = reference.geometry.len() as u64;
        let (mut surfaces, mut depths) = (0, 0);
        if reference.geometry.len() == candidate.geometry.len() {
            for (a, b) in reference.geometry.iter().zip(&candidate.geometry) {
                let (depth, other) = (f64::from(a.depth), f64::from(b.depth));
                // An infinite depth would tolerate every other one.
                let close =
                    depth.is_finite() && (depth - other).abs() <= DEPTH_TOLERANCE * depth.abs();
                if a.surface_id != b.surface_id {
                    surfaces += 1;
                } else if !close {
                    // This also counts depths that are not numbers.
                    depths += 1;
                }
            }
        } else {
            surfaces = total_px;
        }
        let few = |count: u64| count as f64 <= total_px as f64 * (Self::MAX_OUTLIER_PCT / 100.0);
        let passes = |diff: &Option<ImageDiff>| diff.as_ref().is_some_and(ImageDiff::passes);
        let valid = |out| QaReport::evaluate("", 0, out).pass;
        Self {
            pass: passes(&beauty)
                && passes(&clay)
                && total_px > 0
                // No pixel counts in both.
                && few(surfaces + depths)
                && valid(reference)
                && valid(candidate),
            beauty,
            clay,
            surface_mismatch_px: surfaces,
            depth_mismatch_px: depths,
            total_px,
        }
    }

    /// Pretty-print JSON. The PSNR of equal pictures is infinite and becomes `null`.
    pub fn to_json(&self) -> String {
        let image = |diff: Option<ImageDiff>| diff.map_or("null".into(), ImageDiff::to_json);
        format!(
            concat!(
                "{{\n",
                "  \"beauty\": {},\n",
                "  \"clay\": {},\n",
                "  \"surface_mismatch_px\": {},\n",
                "  \"depth_mismatch_px\": {},\n",
                "  \"total_px\": {},\n",
                "  \"pass\": {}\n",
                "}}\n"
            ),
            image(self.beauty),
            image(self.clay),
            self.surface_mismatch_px,
            self.depth_mismatch_px,
            self.total_px,
            self.pass
        )
    }

    /// Writes [Self::to_json] to a file, with the guarantees and exceptions of
    /// [ImageBuffer::save_png].
    pub fn save_json<P: AsRef<Path>>(&self, path: P) -> io::Result<()> {
        replace_file(path.as_ref(), |w| w.write_all(self.to_json().as_bytes()))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::render::{hash_geometry, PixelGeometry};

    fn image(width: u32, height: u32, value: impl Fn(u32, u32) -> u8) -> ImageBuffer {
        let mut image = ImageBuffer::new(width, height);
        for (i, pixel) in image.rgb.chunks_exact_mut(3).enumerate() {
            let i = i as u32;
            pixel.fill(value(i % width, i / width));
        }
        image
    }

    fn render(beauty: ImageBuffer, clay: ImageBuffer) -> DualRenderOutput {
        let geometry = vec![
            PixelGeometry {
                surface_id: 3,
                depth: 10.0,
            };
            beauty.rgb.len() / 3
        ];
        DualRenderOutput {
            beauty,
            clay,
            geometry_hash: hash_geometry(&geometry),
            geometry,
        }
    }

    fn gradient(x: u32, y: u32) -> u8 {
        (40 + x / 2 + y / 2) as u8
    }

    fn sample() -> DualRenderOutput {
        render(image(160, 120, gradient), image(160, 120, |_, _| 90))
    }

    #[test]
    fn equal_pictures_have_no_difference() {
        let report = ParityReport::compare(&sample(), &sample());
        let diff = report.beauty.unwrap();
        assert!(report.pass);
        assert_eq!(diff.psnr_db, f64::INFINITY);
        assert!((diff.ssim - 1.0).abs() < 1e-12);
        assert_eq!((diff.max_channel_diff, diff.outlier_pct), (0, 0.0));
        assert!(report.to_json().contains("\"psnr_db\": null"));
    }

    #[test]
    fn metrics_match_values_from_their_definitions() {
        // One channel of 100 pixels is off by 30: the mean square is 900 / 300 = 3.
        let a = image(10, 10, |_, _| 100);
        let mut b = a.clone();
        b.rgb[3 * 57 + 1] = 130;
        let diff = ImageDiff::measure(&a, &b).unwrap();
        assert!((diff.psnr_db - 10.0 * (65025.0_f64 / 3.0).log10()).abs() < 1e-9);
        assert_eq!((diff.max_channel_diff, diff.outlier_pct), (30, 1.0));

        // Two flat pictures: only the brightness term is left.
        let (a, b) = (image(8, 8, |_, _| 100), image(8, 8, |_, _| 120));
        let c1 = 2.55_f64.powi(2);
        let expected = (2.0 * 100.0 * 120.0 + c1) / (100.0 * 100.0 + 120.0 * 120.0 + c1);
        let diff = ImageDiff::measure(&a, &b).unwrap();
        assert!((diff.ssim - expected).abs() < 1e-9, "{}", diff.ssim);

        // Opposite patterns of one mean: only the covariance is left, and it is negative.
        let a = image(8, 8, |x, _| if x % 2 == 0 { 90 } else { 110 });
        let b = image(8, 8, |x, _| if x % 2 == 0 { 110 } else { 90 });
        let c2 = 7.65_f64.powi(2);
        let expected = (c2 - 200.0) / (200.0 + c2);
        let diff = ImageDiff::measure(&a, &b).unwrap();
        assert!((diff.ssim - expected).abs() < 1e-9, "{}", diff.ssim);
    }

    #[test]
    fn tiles_at_the_edges_count_as_much_as_the_others() {
        // Of the four tiles only the one with the last pixel changes.
        let a = image(9, 9, |_, _| 50);
        let mut b = a.clone();
        b.rgb[3 * 80..].fill(200);
        let c1 = 2.55_f64.powi(2);
        let expected = (2.0 * 50.0 * 200.0 + c1) / (50.0 * 50.0 + 200.0 * 200.0 + c1);
        let diff = ImageDiff::measure(&a, &b).unwrap();
        assert!((diff.ssim - (3.0 + expected) / 4.0).abs() < 1e-9);
    }

    #[test]
    fn every_kind_of_difference_fails_alone() {
        let reference = sample();
        let check = |change: &dyn Fn(&mut DualRenderOutput)| {
            let mut out = reference.clone();
            change(&mut out);
            out.geometry_hash = hash_geometry(&out.geometry);
            ParityReport::compare(&reference, &out)
        };
        // Within the tolerance: every second pixel off by 1, or a few of the 19200 far off.
        let half = |image: &mut ImageBuffer| {
            let pixels = image.rgb.chunks_exact_mut(3).step_by(2);
            pixels.for_each(|p| p.iter_mut().for_each(|v| *v += 1));
        };
        assert!(check(&|out| half(&mut out.beauty)).pass);
        assert!(check(&|out| out.clay.rgb[..3].fill(150)).pass);
        assert!(check(&|out| out.geometry[0].surface_id = 4).pass);
        assert!(check(&|out| out.geometry.iter_mut().for_each(|g| g.depth *= 1.009)).pass);
        // Beyond it, in one part at a time.
        // A whole picture that is brighter by a single code value fails as well.
        assert!(!check(&|out| out.beauty.rgb.iter_mut().for_each(|v| *v += 1)).pass);
        assert!(!check(&|out| out.clay.rgb.iter_mut().for_each(|v| *v += 1)).pass);
        assert!(!check(&|out| out.clay.rgb[..60].fill(240)).pass);
        assert!(!check(&|out| out.beauty.rgb[..60].fill(240)).pass);
        let ids = check(&|out| out.geometry[..20].iter_mut().for_each(|g| g.surface_id = 4));
        assert!(!ids.pass && ids.surface_mismatch_px == 20 && ids.depth_mismatch_px == 0);
        let depths = check(&|out| out.geometry[..20].iter_mut().for_each(|g| g.depth = 10.2));
        assert!(!depths.pass && depths.depth_mismatch_px == 20 && depths.surface_mismatch_px == 0);
        // The two share one budget of 0.1%, here 19 pixels.
        let mixed = |n: usize| {
            check(&|out| {
                out.geometry[..10].iter_mut().for_each(|g| g.surface_id = 4);
                out.geometry[10..n].iter_mut().for_each(|g| g.depth = 10.2);
            })
        };
        assert!(mixed(19).pass);
        let over = mixed(20);
        assert_eq!((over.surface_mismatch_px, over.depth_mismatch_px), (10, 10));
        assert!(!over.pass);
        // A pixel that differs in both counts once.
        let both = check(&|out| {
            for hit in &mut out.geometry[..19] {
                (hit.surface_id, hit.depth) = (4, 10.2);
            }
        });
        assert!(both.pass && both.surface_mismatch_px == 19 && both.depth_mismatch_px == 0);
        // One tinted Clay pixel is within the tolerance of the pictures, but not of the QA.
        let tinted = check(&|out| out.clay.rgb[0] += 1);
        assert!(!tinted.pass && tinted.clay.unwrap().passes());
    }

    #[test]
    fn a_low_psnr_or_ssim_fails_without_help_from_the_others() {
        let good = ImageDiff {
            psnr_db: 50.0,
            ssim: 0.99,
            max_channel_diff: 255,
            outlier_pct: 0.1,
        };
        assert!(good.passes());
        for bad in [
            ImageDiff {
                psnr_db: 49.9,
                ..good
            },
            ImageDiff {
                ssim: 0.989,
                ..good
            },
            ImageDiff {
                outlier_pct: 0.11,
                ..good
            },
            ImageDiff {
                psnr_db: f64::NAN,
                ..good
            },
        ] {
            assert!(!bad.passes(), "{bad:?}");
        }
    }

    #[test]
    fn renders_of_other_sizes_or_without_pixels_fail() {
        let small = render(image(160, 119, gradient), image(160, 119, |_, _| 90));
        let turned = render(image(120, 160, gradient), image(120, 160, |_, _| 90));
        for other in [small, turned] {
            let report = ParityReport::compare(&sample(), &other);
            assert!(!report.pass && report.beauty.is_none() && report.clay.is_none());
            assert!(report.to_json().contains("\"beauty\": null"));
        }
        let mut broken = sample();
        broken.beauty.rgb.pop();
        assert!(!ParityReport::compare(&broken, &broken).pass);
        for depth in [f32::NAN, f32::INFINITY, f32::NEG_INFINITY] {
            let mut endless = sample();
            endless.geometry[0].depth = depth;
            for (a, b) in [
                (&endless, &endless),
                (&endless, &sample()),
                (&sample(), &endless),
            ] {
                let report = ParityReport::compare(a, b);
                assert!(!report.pass && report.depth_mismatch_px == 1, "{depth}");
            }
        }
        let mut empty = sample();
        for image in [&mut empty.beauty, &mut empty.clay] {
            *image = ImageBuffer {
                width: 0,
                height: 0,
                rgb: Vec::new(),
            };
        }
        empty.geometry.clear();
        empty.geometry_hash = hash_geometry(&[]);
        assert!(!ParityReport::compare(&empty, &empty).pass);
    }
}
