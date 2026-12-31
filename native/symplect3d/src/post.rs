//! Optional steps between the linear Beauty radiance and the tone curve: exposure and bloom.
//! Clay takes none of them.

use std::convert::Infallible;
use std::f64::consts::{LN_2, LOG2_E};
use std::io::{self, ErrorKind};
use std::ops::Range;

use glam::Vec3;

use crate::backend::{try_for_each_in_order, ComputeBackend};
use crate::hdr::HdrImage;
use crate::math::portable::{exp_f64, ln_f64};
use crate::render::Region;

/// Exposure of a camera as an exposure value at ISO 100. One more halves the picture.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct ExposureSettings {
    /// Between -64 and 64. Sunlight takes about 15 and a lit room 5 to 7 if the scene gives
    /// its radiance in cd/m². Scenes with light around 1, such as the built-in ones, need
    /// values around [Self::NEUTRAL].
    pub ev100: f32,
}

impl ExposureSettings {
    /// Leaves the radiance as it is.
    pub const NEUTRAL: Self = Self {
        ev100: -0.263_034_4,
    };

    /// The settings of a camera: f-number, exposure time in seconds and ISO speed.
    pub fn from_camera(f_number: f32, seconds: f32, iso: f32) -> Self {
        let [n, t, iso] = [f_number, seconds, iso].map(f64::from);
        let ratio = n * n / t * 100.0 / iso;
        let ev100 = if ratio >= f64::MIN_POSITIVE && ratio.is_finite() {
            (ln_f64(ratio) * LOG2_E) as f32
        } else {
            f32::NAN
        };
        Self { ev100 }
    }

    /// Makes the picture brighter by this many stops, or darker if negative.
    pub fn brighter(self, stops: f32) -> Self {
        Self {
            ev100: self.ev100 - stops,
        }
    }

    pub fn validate(&self) -> io::Result<()> {
        // Also false for NaN.
        if self.ev100.abs() <= 64.0 {
            Ok(())
        } else {
            Err(invalid("ev100 must be between -64 and 64"))
        }
    }

    /// Factor for the radiance, `1 / (1.2 * 2^ev100)`: a radiance that would saturate the
    /// sensor becomes 1 (ISO 12232).
    pub fn multiplier(&self) -> f32 {
        (exp_f64(-f64::from(self.ev100) * LN_2) / 1.2) as f32
    }
}

/// Bloom: the light that the glass of a lens and the sensor scatter around bright spots.
///
/// The picture is halved again and again with the 13 taps of Jimenez (2014) and brought back
/// with a tent of 9 taps, and a part of every pixel is replaced by the result. There is no
/// threshold, so bright and dark pixels are treated alike, and the light only moves. At the
/// frame edge the picture continues as its mirror image. The sum over the picture therefore
/// stays the same, exactly up to rounding when `2^levels` divides both sides of the frame.
///
/// The widths are in pixels: at twice the size, one more level gives the same look.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct BloomConfig {
    /// Part of the light that is scattered, from 0 to 1.
    pub intensity: f32,
    /// How much of the scattered light goes on to the next wider level, from 0 to 1.
    pub scatter: f32,
    /// Halvings, from 1 to 12. Level `n` reaches less than `8 * 2^n` pixels far. Halving also
    /// stops when a side is a single pixel.
    pub levels: u8,
}

impl Default for BloomConfig {
    fn default() -> Self {
        Self {
            intensity: 0.05,
            scatter: 0.7,
            levels: 6,
        }
    }
}

impl BloomConfig {
    pub fn validate(&self) -> io::Result<()> {
        let part = |x: f32| (0.0..=1.0).contains(&x);
        if !part(self.intensity) || !part(self.scatter) {
            return Err(invalid(
                "bloom intensity and scatter must be between 0 and 1",
            ));
        }
        if !(1..=12).contains(&self.levels) {
            return Err(invalid("bloom needs 1 to 12 levels"));
        }
        Ok(())
    }

    /// The part of the frame that the bloom of `region` depends on. [Region] renders also
    /// trace these pixels, so that they get the light from outside.
    pub fn area(&self, width: u32, height: u32, region: Region) -> Region {
        Pyramid::new(self, [width, height], region).down[0].region()
    }
}

/// Adds bloom to a whole frame. Values are limited to the range from 0 to 1e12 first.
pub fn bloom<B: ComputeBackend + ?Sized>(
    image: &HdrImage,
    backend: &B,
    config: &BloomConfig,
) -> io::Result<HdrImage> {
    config.validate()?;
    image.validate()?;
    let whole = Region {
        x: 0,
        y: 0,
        width: image.width,
        height: image.height,
    };
    let size = [image.width, image.height];
    Ok(HdrImage {
        rgb: bloom_region(image.rgb.clone(), backend, config, size, whole),
        ..*image
    })
}

/// Pixels of `region` with bloom, from the pixels of [BloomConfig::area] in `scene`. The
/// result has the bits of the same pixels of the whole frame: every value of the pyramid
/// is computed from the same numbers in the same order, or not at all.
pub(crate) fn bloom_region<B: ComputeBackend + ?Sized>(
    mut scene: Vec<Vec3>,
    backend: &B,
    config: &BloomConfig,
    size: [u32; 2],
    region: Region,
) -> Vec<Vec3> {
    let pyramid = Pyramid::new(config, size, region);
    for c in &mut scene {
        *c = c.max(Vec3::ZERO).min(Vec3::splat(1e12));
    }
    let mut levels = vec![Level {
        size: pyramid.sizes[0],
        rect: pyramid.down[0].clone(),
        rgb: scene,
    }];
    for (size, rect) in pyramid.sizes.iter().zip(&pyramid.down).skip(1) {
        let fine = &levels[levels.len() - 1];
        let next = Level::from_rows(backend, *size, rect.clone(), |y, row| {
            fine.halve_row(y, rect.x.clone(), row);
        });
        levels.push(next);
    }
    // From the widest level back, each one is mixed into the next finer one.
    let mut wide = levels.pop().unwrap_or_else(|| unreachable!());
    while let Some(own) = levels.pop() {
        let k = levels.len();
        let rect = &pyramid.up[k];
        let part = if k == 0 {
            config.intensity
        } else {
            config.scatter
        };
        wide = Level::from_rows(backend, own.size, rect.clone(), |y, row| {
            wide.double_row(y, rect.x.clone(), row);
            let own = &own.row(y)[rect.x.start - own.rect.x.start..];
            for (out, own) in row.iter_mut().zip(own) {
                *out = *own * (1.0 - part) + *out * part;
            }
        });
    }
    wide.crop(region)
}

/// The sizes of the levels and the parts of them that a region needs.
struct Pyramid {
    /// Width and height of the whole level.
    sizes: Vec<[usize; 2]>,
    /// Parts of the halved pictures. The first is the part of the frame itself.
    down: Vec<Rect>,
    /// Parts of the pictures on the way back.
    up: Vec<Rect>,
}

impl Pyramid {
    fn new(config: &BloomConfig, size: [u32; 2], region: Region) -> Self {
        let mut sizes = vec![size.map(|n| n as usize)];
        for _ in 0..config.levels {
            let [w, h] = sizes[sizes.len() - 1];
            if w.min(h) <= 1 {
                break;
            }
            sizes.push([w.div_ceil(2), h.div_ceil(2)]);
        }
        let mut up = vec![Rect::new(region)];
        for size in &sizes[1..] {
            up.push(
                up[up.len() - 1].map(*size, |r| (r.start / 2) as i64 - 2..(r.end / 2) as i64 + 3),
            );
        }
        let mut down = up.clone();
        for k in (1..sizes.len()).rev() {
            let taps = |r: &Range<usize>| 2 * r.start as i64 - 2..2 * r.end as i64 + 2;
            down[k - 1] = down[k - 1].union(&down[k].map(sizes[k - 1], taps));
        }
        Self { sizes, down, up }
    }
}

/// Columns and rows of a level.
#[derive(Debug, Clone, PartialEq)]
struct Rect {
    x: Range<usize>,
    y: Range<usize>,
}

impl Rect {
    fn new(r: Region) -> Self {
        let range = |start: u32, size: u32| start as usize..start as usize + size as usize;
        Self {
            x: range(r.x, r.width),
            y: range(r.y, r.height),
        }
    }

    fn region(&self) -> Region {
        Region {
            x: self.x.start as u32,
            y: self.y.start as u32,
            width: self.x.len() as u32,
            height: self.y.len() as u32,
        }
    }

    /// The part of a level of `size` that the taps of this part of another level read.
    fn map(&self, size: [usize; 2], taps: impl Fn(&Range<usize>) -> Range<i64>) -> Self {
        let inside = |range: &Range<usize>, n: usize| {
            let (taps, n) = (taps(range), n as i64);
            // What lies outside comes from the mirror image inside.
            let start = taps.start.min(2 * n - taps.end).clamp(0, n - 1);
            let end = taps.end.max(-taps.start).clamp(1, n);
            start as usize..end as usize
        };
        Self {
            x: inside(&self.x, size[0]),
            y: inside(&self.y, size[1]),
        }
    }

    fn union(&self, other: &Self) -> Self {
        let union = |a: &Range<usize>, b: &Range<usize>| a.start.min(b.start)..a.end.max(b.end);
        Self {
            x: union(&self.x, &other.x),
            y: union(&self.y, &other.y),
        }
    }
}

/// Continues `0..n` as its mirror image, with the edge between two equal pixels.
#[inline]
fn mirror(i: i64, n: usize) -> usize {
    let i = i.rem_euclid(2 * n as i64) as usize;
    i.min(2 * n - 1 - i)
}

/// The part `rect` of a picture of `size`.
struct Level {
    size: [usize; 2],
    rect: Rect,
    rgb: Vec<Vec3>,
}

impl Level {
    /// Computes the rows of `rect`, each from its number in the whole level.
    fn from_rows<B: ComputeBackend + ?Sized>(
        backend: &B,
        size: [usize; 2],
        rect: Rect,
        fill: impl Fn(usize, &mut [Vec3]) + Sync + Send,
    ) -> Self {
        let mut rgb = vec![Vec3::ZERO; rect.x.len() * rect.y.len()];
        let mut rows: Vec<_> = rgb.chunks_exact_mut(rect.x.len()).collect();
        let first = rect.y.start;
        let Ok(()) = try_for_each_in_order(backend, &mut rows, |i, row| {
            fill(first + i, row);
            Ok::<_, Infallible>(())
        });
        Self { size, rect, rgb }
    }

    fn row(&self, y: usize) -> &[Vec3] {
        let w = self.rect.x.len();
        &self.rgb[(y - self.rect.y.start) * w..][..w]
    }

    /// The rows from `first` on, continued beyond the edges.
    fn rows<const N: usize>(&self, first: i64) -> [&[Vec3]; N] {
        std::array::from_fn(|i| self.row(mirror(first + i as i64, self.size[1])))
    }

    /// The values of `line`, which spans the columns of this level, from the column `first`
    /// on, continued beyond the edges.
    #[inline]
    fn columns<const N: usize>(&self, line: &[Vec3], first: i64) -> [Vec3; N] {
        let (start, n) = (self.rect.x.start, self.size[0]);
        if first >= 0 && first as usize + N <= n {
            let at = first as usize - start;
            return std::array::from_fn(|i| line[at..at + N][i]);
        }
        std::array::from_fn(|i| line[mirror(first + i as i64, n) - start])
    }

    /// Row `y` of the picture at half the size. The 13 bilinear taps average 6 by 6 pixels:
    /// half of the weight is an even box of 4 by 4, and the other half are four such boxes,
    /// each shifted by a pixel in both directions. Both are products of a row and a column.
    /// Equal distances from the middle are added first, so mirrored pictures get mirrored
    /// bits.
    fn halve_row(&self, y: usize, columns: Range<usize>, out: &mut [Vec3]) {
        let even = |[_, a, b, c, d, _]: [Vec3; 6]| ((a + d) + (b + c)) * 0.25;
        let wide =
            |[a, b, c, d, e, f]: [Vec3; 6]| (((a + f) + (b + e)) + ((c + d) + (c + d))) * 0.125;
        let rows: [&[Vec3]; 6] = self.rows(2 * y as i64 - 2);
        let lines = |mix: &dyn Fn([Vec3; 6]) -> Vec3| -> Vec<Vec3> {
            let columns = 0..self.rect.x.len();
            columns.map(|x| mix(rows.map(|row| row[x]))).collect()
        };
        let (even_line, wide_line) = (lines(&even), lines(&wide));
        for (x, out) in columns.zip(out) {
            let first = 2 * x as i64 - 2;
            let a = even(self.columns(&even_line, first));
            let b = wide(self.columns(&wide_line, first));
            *out = (a + b) * 0.5;
        }
    }

    /// Row `y` of the picture at twice the size: a tent of 3 by 3 bilinear taps, one pixel of
    /// this level apart. The new pixels lie a quarter of a pixel beside the old ones.
    fn double_row(&self, y: usize, columns: Range<usize>, out: &mut [Vec3]) {
        /// From the far side to the near side of the new pixel.
        fn tent([a, b, c, d]: [Vec3; 4], odd: bool) -> Vec3 {
            let [a, b, c, d] = if odd { [d, c, b, a] } else { [a, b, c, d] };
            ((a + b * 5.0) + (c * 7.0 + d * 3.0)) * 0.0625
        }
        // Even pixels lie before the middle of the old pixel, odd ones behind it.
        let first = |i: usize| (i / 2) as i64 - 2 + (i % 2) as i64;
        let rows: [&[Vec3]; 4] = self.rows(first(y));
        let line: Vec<Vec3> = (0..self.rect.x.len())
            .map(|x| tent(rows.map(|row| row[x]), y % 2 == 1))
            .collect();
        for (x, out) in columns.zip(out) {
            *out = tent(self.columns(&line, first(x)), x % 2 == 1);
        }
    }

    fn crop(self, region: Region) -> Vec<Vec3> {
        let part = Rect::new(region);
        if part == self.rect {
            return self.rgb;
        }
        let x = part.x.start - self.rect.x.start..part.x.end - self.rect.x.start;
        part.y
            .flat_map(|y| &self.row(y)[x.clone()])
            .copied()
            .collect()
    }
}

fn invalid(message: &'static str) -> io::Error {
    io::Error::new(ErrorKind::InvalidInput, message)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::backend::CpuRayonBackend;
    use crate::math::hash_u32;

    fn image(width: u32, height: u32, rgb: impl Fn(u32) -> Vec3) -> HdrImage {
        HdrImage {
            width,
            height,
            rgb: (0..width * height).map(rgb).collect(),
        }
    }

    /// Dark noise with a few bright pixels.
    fn noise(width: u32, height: u32) -> HdrImage {
        image(width, height, |i| {
            let part = |k: u32| (hash_u32(3 * i + k) >> 8) as f32 / 16_777_216.0;
            Vec3::new(part(0), part(1), part(2)) * if hash_u32(i) % 97 == 0 { 300.0 } else { 0.5 }
        })
    }

    fn with(intensity: f32, scatter: f32, levels: u8) -> BloomConfig {
        BloomConfig {
            intensity,
            scatter,
            levels,
        }
    }

    fn apply(image: &HdrImage, config: &BloomConfig) -> HdrImage {
        bloom(image, &CpuRayonBackend, config).unwrap()
    }

    fn bits(rgb: &[Vec3]) -> Vec<[u32; 3]> {
        rgb.iter().map(|c| c.to_array().map(f32::to_bits)).collect()
    }

    #[test]
    fn a_bright_pixel_gets_a_smooth_symmetric_halo() {
        // An odd size has a middle pixel, but only half of the levels would. A pair of 2^k
        // pixels in the middle of an even size is mirrored on all levels.
        let n = 256;
        let middle = |i: u32| [i % n, i / n].iter().all(|&x| x == n / 2 || x == n / 2 - 1);
        let light = image(n, n, |i| Vec3::splat(if middle(i) { 100.0 } else { 0.0 }));
        let out = apply(&light, &with(0.1, 0.7, 6));
        let at = |x: u32, y: u32| out.rgb[(y * n + x) as usize];
        for y in 0..n {
            for x in 0..n {
                let c = at(x, y);
                assert!(c.min_element() >= 0.0 && c.x == c.y && c.y == c.z);
                for (x, y) in [(n - 1 - x, y), (x, n - 1 - y)] {
                    assert_eq!(at(x, y).x.to_bits(), c.x.to_bits(), "{x} {y}");
                }
                // Rows are added up before columns, so this differs in the rounding.
                assert!((at(y, x).x - c.x).abs() <= 1e-6 * c.x, "{x} {y}");
            }
        }
        let halo: Vec<f32> = (n / 2 + 1..n).map(|x| at(x, n / 2).x).collect();
        assert!(halo[0] > 0.05 && halo[60] > 0.0, "{halo:?}");
        for (i, pair) in halo.windows(2).enumerate() {
            // It only falls, and nowhere by half from one pixel to the next.
            assert!(pair[1] <= pair[0], "{i}: {pair:?}");
            assert!(pair[0] - pair[1] <= 0.5 * pair[0], "{i}: {pair:?}");
        }
    }

    #[test]
    fn a_single_bright_pixel_keeps_its_place() {
        let (w, h) = (256, 192);
        for (px, py) in [(128, 96), (101, 83), (96, 96)] {
            let light = image(w, h, |i| Vec3::splat(100.0 * f32::from(i == py * w + px)));
            let out = apply(&light, &with(0.2, 0.7, 3));
            let (mut sum, mut x, mut y) = (0.0, 0.0, 0.0);
            for (i, c) in out.rgb.iter().enumerate() {
                assert!(c.x >= 0.0);
                sum += f64::from(c.x);
                x += f64::from(c.x) * f64::from(i as u32 % w);
                y += f64::from(c.x) * f64::from(i as u32 / w);
            }
            // The wide levels have a coarse grid, but the center of the halo ignores it. The
            // halo does not reach the edge here, where its mirror image would move the center.
            assert!((x / sum - f64::from(px)).abs() < 1e-3, "{} {px}", x / sum);
            assert!((y / sum - f64::from(py)).abs() < 1e-3, "{} {py}", y / sum);
        }
    }

    #[test]
    fn light_moves_but_does_not_appear_or_vanish() {
        let sum = |image: &HdrImage| image.rgb.iter().map(|c| c.as_dvec3()).sum::<glam::DVec3>();
        // 16 divides both sides, also with bright pixels at the edge.
        let light = noise(96, 64);
        for config in [with(0.05, 0.7, 4), with(1.0, 1.0, 4), with(0.6, 0.0, 1)] {
            let ratio = sum(&apply(&light, &config)) / sum(&light);
            assert!(
                (ratio - 1.0).abs().max_element() < 1e-5,
                "{config:?} {ratio}"
            );
        }
        // An even picture stays even at any size.
        for (w, h) in [(1, 1), (1, 40), (37, 1), (2, 3), (33, 65), (100, 7)] {
            let even = image(w, h, |_| Vec3::new(0.25, 3.0, 70.0));
            for c in apply(&even, &with(0.8, 0.7, 12)).rgb {
                let error = (c / Vec3::new(0.25, 3.0, 70.0) - 1.0).abs();
                assert!(error.max_element() < 1e-5, "{w} {h}: {c}");
            }
        }
    }

    #[test]
    fn no_intensity_changes_no_bit_and_bad_values_are_limited() {
        let light = noise(50, 31);
        let same = apply(&light, &with(0.0, 0.7, 6));
        assert_eq!(bits(&same.rgb), bits(&light.rgb));
        let mut broken = light.clone();
        broken.rgb[300] = Vec3::new(f32::INFINITY, f32::MAX, -5.0);
        broken.rgb[301] = Vec3::splat(f32::NAN);
        let out = apply(&broken, &with(0.3, 0.9, 6));
        assert!(out
            .rgb
            .iter()
            .all(|c| c.is_finite() && c.min_element() >= 0.0));
        broken.rgb.pop();
        assert!(bloom(&broken, &CpuRayonBackend, &BloomConfig::default()).is_err());
    }

    #[test]
    fn a_region_has_the_bits_of_the_whole_picture() {
        for (n, (w, h)) in [(90, 70), (64, 64), (1, 50), (57, 3), (200, 33)]
            .into_iter()
            .enumerate()
        {
            let light = noise(w, h);
            for levels in [1, 2, 4, 12] {
                let config = with(0.3, 0.7, levels);
                let whole = apply(&light, &config);
                for i in 0..12 {
                    let pick = |k: u32, size: u32| {
                        let start = hash_u32(1000 * n as u32 + 10 * i + k) % size;
                        (start, 1 + hash_u32(start + i) % (size - start))
                    };
                    let ((x, width), (y, height)) = (pick(0, w), pick(1, h));
                    let region = Region {
                        x,
                        y,
                        width,
                        height,
                    };
                    let cut = |r: Region, image: &HdrImage| -> Vec<Vec3> {
                        let rows = r.y..r.y + r.height;
                        let row = |y: u32| (r.x..r.x + r.width).map(move |x| (y * w + x) as usize);
                        rows.flat_map(row).map(|i| image.rgb[i]).collect()
                    };
                    let area = config.area(w, h, region);
                    let input = cut(area, &light);
                    let part = bloom_region(input, &CpuRayonBackend, &config, [w, h], region);
                    let expected = cut(region, &whole);
                    assert_eq!(bits(&part), bits(&expected), "{w} {h} {levels} {region:?}");
                }
            }
        }
        // A small region of a large picture does not need all of it.
        let region = Region {
            x: 900,
            y: 500,
            width: 100,
            height: 100,
        };
        for levels in 1..=5 {
            let area = with(0.1, 0.7, levels).area(1920, 1080, region);
            let reach = 8 << levels;
            assert!(
                area.x > 900 - reach && area.width < 100 + 2 * reach,
                "{area:?}"
            );
            assert!(
                area.y > 500 - reach && area.height < 100 + 2 * reach,
                "{area:?}"
            );
        }
    }

    #[test]
    fn thread_counts_do_not_change_a_bit() {
        let light = noise(150, 90);
        let run = |threads| {
            let pool = rayon::ThreadPoolBuilder::new().num_threads(threads);
            let out = || apply(&light, &BloomConfig::default());
            bits(&pool.build().unwrap().install(out).rgb)
        };
        let one = run(1);
        assert!(one == run(4) && one == run(11));
    }

    #[test]
    fn exposure_follows_the_camera() {
        assert_eq!(ExposureSettings::NEUTRAL.multiplier(), 1.0);
        let brighter = ExposureSettings::NEUTRAL.brighter(3.0).multiplier();
        assert!((brighter - 8.0).abs() < 1e-5);
        // Bright sun: f/16 at the reciprocal of the ISO speed.
        let sun = ExposureSettings::from_camera(16.0, 0.01, 100.0);
        assert!((sun.ev100 - 14.643_856).abs() < 1e-5, "{}", sun.ev100);
        let ev = |iso| ExposureSettings::from_camera(2.8, 0.02, iso).ev100;
        assert!((ev(100.0) - ev(400.0) - 2.0).abs() < 1e-5);
        for bad in [f32::NAN, 65.0, f32::NEG_INFINITY] {
            assert!(ExposureSettings { ev100: bad }.validate().is_err());
        }
        for (n, t, iso) in [(0.0, 1.0, 100.0), (2.0, 0.0, 100.0), (2.0, 1.0, -1.0)] {
            assert!(ExposureSettings::from_camera(n, t, iso).validate().is_err());
        }
    }
}
