//! Removes the grain of few samples per pixel with an edge-stopping À-Trous wavelet filter
//! that follows the surfaces, after Dammertz et al. ("Edge-avoiding À-Trous wavelet transform
//! for fast global illumination filtering", 2010) and the spatial part of SVGF (Schied et
//! al., 2017).

use std::convert::Infallible;
use std::io::{self, ErrorKind};

use glam::Vec3;

use crate::backend::{try_for_each_in_order, ComputeBackend};
use crate::hdr::{AovBuffers, HdrImage};
use crate::math::portable::exp;
use crate::render::{PixelGeometry, Region, RenderLayers};

/// Strength of the denoiser. Larger sigmas remove more noise and more detail.
///
/// Every pixel becomes a weighted mean of the pixels around it that show the same
/// [surface_id](PixelGeometry::surface_id), lie on about the same plane, face the same way and
/// differ in brightness by no more than their noise explains. Pixels of another surface, and
/// numbers that are not finite, get no weight at all. The mean is that of the light, not of the
/// color: the filter fits `color = light * albedo + haze` to the pixels around, so the texture
/// of [SceneFrame::albedo](crate::render::SceneFrame::albedo) stays sharp, also behind fog,
/// whose light does not depend on the albedo.
///
/// The filter knows the first surface of a pixel only. Edges behind glass, in mirrors and in
/// clouds, shadows and textures without an albedo are safe only where they stand out from the
/// noise. Edges blurred by a lens or a shutter keep the grain between their samples.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct DenoiseConfig {
    /// Passes of 5×5 pixels, from 1 to 5. The gaps between these double from pass to pass, so
    /// that light spreads by up to `2 * (2^passes - 1)` pixels.
    pub passes: u32,
    /// Difference in brightness where the weight falls to 1/e, in standard deviations.
    pub light_sigma: f32,
    /// Distance between the unit normals where the weight falls to 1/e.
    pub normal_sigma: f32,
    /// Distance from the plane through the pixel where the weight falls to 1/e, as a share of
    /// the depth.
    pub depth_sigma: f32,
}

impl Default for DenoiseConfig {
    fn default() -> Self {
        Self {
            passes: 3,
            light_sigma: 4.0,
            normal_sigma: 0.2,
            depth_sigma: 0.01,
        }
    }
}

/// Pixels that a pixel without a variance of its own looks at on each side to estimate it.
const SPOT: usize = 2;

impl DenoiseConfig {
    /// Checks the ranges.
    pub fn validate(&self) -> io::Result<()> {
        if !(1..=5).contains(&self.passes) {
            return Err(invalid("passes of the denoiser must be from 1 to 5"));
        }
        let sigmas = [self.light_sigma, self.normal_sigma, self.depth_sigma];
        if !sigmas.iter().all(|s| (1e-6..=1e6).contains(s)) {
            return Err(invalid(
                "sigmas of the denoiser must be from 0.000001 to 1000000",
            ));
        }
        Ok(())
    }

    /// The part of the frame that the denoised pixels of `region` depend on. A render with
    /// both also traces these pixels.
    pub fn area(&self, width: u32, height: u32, region: Region) -> Region {
        // The passes, and before the first one the variance of a neighbor.
        let reach = 2 * ((1 << self.passes.min(5)) - 1) + SPOT as u32 + 1;
        let (x, y) = (
            region.x.saturating_sub(reach),
            region.y.saturating_sub(reach),
        );
        let end = |start: u32, size: u32, full: u32| {
            let end = start.saturating_add(size).saturating_add(reach);
            end.min(full)
        };
        Region {
            x,
            y,
            width: end(region.x, region.width, width) - x,
            height: end(region.y, region.height, height) - y,
        }
    }
}

fn invalid(msg: &'static str) -> io::Error {
    io::Error::new(ErrorKind::InvalidInput, msg)
}

/// Returns [RenderLayers::beauty_hdr] and [RenderLayers::clay_hdr] without their grain, of a
/// render with [hdr](crate::render::RenderOptions::hdr) and
/// [aovs](crate::render::RenderOptions::aovs). `samples` are those of its
/// [RenderConfig](crate::render::RenderConfig). Clay keeps three equal channels. Pixels that
/// are not finite keep their value and do not spread. A variance that is negative or not
/// finite, in either buffer, is an [ErrorKind::InvalidInput].
///
/// [RenderOptions::denoise](crate::render::RenderOptions::denoise) does the same inside of a
/// render. Use that one with a [Region]: this function sees only the pixels of the image, so
/// a part of a frame gets other values near its border than the whole frame.
pub fn denoise<B: ComputeBackend + ?Sized>(
    layers: &RenderLayers,
    samples: u32,
    backend: &B,
    config: &DenoiseConfig,
) -> io::Result<(HdrImage, HdrImage)> {
    config.validate()?;
    let missing = || invalid("the denoiser needs a render with hdr and aovs");
    let mut beauty = layers.beauty_hdr.clone().ok_or_else(missing)?;
    let mut clay = layers.clay_hdr.clone().ok_or_else(missing)?;
    let aovs = layers.aovs.as_ref().ok_or_else(missing)?;
    beauty.validate()?;
    clay.validate()?;
    aovs.validate()?;
    let size = |image: &HdrImage| (image.width, image.height);
    let n = beauty.rgb.len();
    let counts = layers.sample_counts.as_deref();
    if size(&beauty) != size(&clay)
        || size(&beauty) != (aovs.width, aovs.height)
        || layers.pair.geometry.len() != n
        || counts.is_some_and(|counts| counts.len() != n)
    {
        return Err(invalid("the layers differ in size"));
    }
    if samples == 0 || counts.is_some_and(|counts| counts.contains(&0)) {
        return Err(invalid("samples must be positive"));
    }
    // The filter takes their square roots, which would spread NaN to the neighbors.
    let mut variances = aovs.variance.iter().chain(&aovs.clay_variance);
    if !variances.all(|v| v.is_finite() && *v >= 0.0) {
        return Err(invalid("variances must be finite and not negative"));
    }
    let guides = Guides {
        width: beauty.width as usize,
        geometry: &layers.pair.geometry,
        aovs,
        counts,
        samples,
    };
    filter(backend, config, &guides, &mut beauty.rgb, &mut clay.rgb);
    Ok((beauty, clay))
}

/// What the filter follows, for all pixels of an image or of a part of it.
pub(crate) struct Guides<'a> {
    pub width: usize,
    pub geometry: &'a [PixelGeometry],
    /// Only the buffers count, not the size.
    pub aovs: &'a AovBuffers,
    /// Samples of each pixel, if they differ.
    pub counts: Option<&'a [u32]>,
    pub samples: u32,
}

/// The surface in a pixel.
#[derive(Clone, Copy, Default)]
struct Surface {
    /// Equal for pixels that may mix, and [ALONE] for one that mixes with none.
    key: u32,
    /// Zero if it is not known.
    albedo: Vec3,
    normal: Vec3,
    /// 1 / depth, which changes evenly over the picture of a plane, or 0 for a miss.
    nearness: f32,
    /// Change of [Self::nearness] from a pixel to the next one in X and Y.
    slope: [f32; 2],
}

const ALONE: u32 = u32::MAX;
const MISS: u32 = 1 << 16;

/// The light in a pixel, with the variances of its means.
#[derive(Clone, Copy, Default)]
struct Light {
    beauty: Vec3,
    clay: f32,
    beauty_variance: f32,
    clay_variance: f32,
}

/// Values beyond this stay alone, so that no sum overflows.
const LIMIT: f32 = 1e30;
/// The same for an albedo.
const ALBEDO_LIMIT: f32 = 1e3;

/// Fills `out`, an image of `width` pixels per row, from the X and Y of each pixel.
fn fill<B, T>(
    backend: &B,
    out: &mut [T],
    width: usize,
    value: impl Fn(usize, usize) -> T + Sync + Send,
) where
    B: ComputeBackend + ?Sized,
    T: Send,
{
    let mut rows: Vec<_> = out.chunks_exact_mut(width).collect();
    let Ok(()) = try_for_each_in_order(backend, &mut rows, |y, row| {
        for (x, out) in row.iter_mut().enumerate() {
            *out = value(x, y);
        }
        Ok::<_, Infallible>(())
    });
}

/// The positions `at - reach * gap` to `at + reach * gap` that lie in `0..size`, with their
/// number from `-reach` to `reach`.
#[inline]
fn around(at: usize, size: usize, reach: usize, gap: usize) -> impl Iterator<Item = (i32, usize)> {
    (0..=2 * reach).filter_map(move |i| {
        let to = (at + i * gap).checked_sub(reach * gap)?;
        (to < size).then_some((i as i32 - reach as i32, to))
    })
}

/// Denoises Beauty and a Clay with equal channels in place.
pub(crate) fn filter<B: ComputeBackend + ?Sized>(
    backend: &B,
    config: &DenoiseConfig,
    guides: &Guides,
    beauty: &mut [Vec3],
    clay: &mut [Vec3],
) {
    let width = guides.width;
    let height = beauty.len() / width;
    let aovs = guides.aovs;
    let albedo = |i: usize| aovs.albedo.get(i).copied().unwrap_or_default();
    let samples = |i: usize| guides.counts.map_or(guides.samples, |counts| counts[i]);

    let mut lights = vec![Light::default(); beauty.len()];
    fill(backend, &mut lights, width, |x, y| {
        let i = y * width + x;
        let n = samples(i) as f32;
        let variance = |of: &[f32]| of.get(i).map_or(0.0, |v| (v / n).min(LIMIT));
        Light {
            beauty: beauty[i],
            clay: clay[i].x,
            beauty_variance: variance(&aovs.variance),
            clay_variance: variance(&aovs.clay_variance),
        }
    });

    let key = |i: usize| {
        let (light, geometry) = (&lights[i], &guides.geometry[i]);
        let depth = aovs.depth[i];
        let numbers = [
            light.beauty.x,
            light.beauty.y,
            light.beauty.z,
            light.clay,
            light.beauty_variance,
            light.clay_variance,
            depth,
        ];
        // Also false for NaN.
        let usable = numbers.iter().all(|v| v.abs() < LIMIT)
            && albedo(i).to_array().iter().all(|v| v.abs() < ALBEDO_LIMIT)
            && aovs.normal[i].is_finite();
        match (usable, geometry.surface_id, geometry.depth) {
            (false, ..) => ALONE,
            (true, 0, 0.0) => MISS,
            (true, id, _) => id.into(),
        }
    };
    let nearness = |i: usize| {
        let depth = aovs.depth[i];
        if depth.abs() > 1.0 / LIMIT {
            1.0 / depth
        } else {
            0.0
        }
    };
    let mut surfaces = vec![Surface::default(); beauty.len()];
    fill(backend, &mut surfaces, width, |x, y| {
        let i = y * width + x;
        let (own, here) = (key(i), nearness(i));
        // Of the changes to both sides the smaller one, as the other may cross an edge.
        let slope = |at: usize, size: usize, stride: usize| {
            let changes = around(at, size, 1, 1).filter_map(|(side, to)| {
                let j = if side < 0 { i - stride } else { i + stride };
                let same = side != 0 && to != at && key(j) == own;
                same.then(|| (nearness(j) - here) * side as f32)
            });
            changes.fold(None, |best: Option<f32>, change| match best {
                Some(best) if best.abs() <= change.abs() => Some(best),
                _ => Some(change),
            })
        };
        Surface {
            key: own,
            albedo: albedo(i),
            normal: aovs.normal[i],
            nearness: here,
            slope: [
                slope(x, width, 1).unwrap_or(0.0),
                slope(y, height, width).unwrap_or(0.0),
            ],
        }
    });

    // One sample has no variance. Its neighbors tell how much it may be off.
    if (0..beauty.len()).any(|i| samples(i) < 2) {
        let known = lights.clone();
        fill(backend, &mut lights, width, |x, y| {
            let i = y * width + x;
            let mut light = known[i];
            if samples(i) < 2 && surfaces[i].key != ALONE {
                (light.beauty_variance, light.clay_variance) =
                    variance_around(&known, &surfaces, [width, height], [x, y]);
            }
            light
        });
    }

    let mut next = vec![Light::default(); lights.len()];
    for pass in 0..config.passes {
        fill(backend, &mut next, width, |x, y| {
            smooth(
                &lights,
                &surfaces,
                [width, height],
                [x, y],
                1 << pass,
                config,
            )
        });
        std::mem::swap(&mut lights, &mut next);
    }

    fill(backend, beauty, width, {
        let old = beauty.to_vec();
        let (lights, surfaces) = (&lights, &surfaces);
        move |x, y| {
            let i = y * width + x;
            match surfaces[i].key {
                ALONE => old[i],
                _ => lights[i].beauty,
            }
        }
    });
    fill(backend, clay, width, {
        let old = clay.to_vec();
        let (lights, surfaces) = (&lights, &surfaces);
        move |x, y| {
            let i = y * width + x;
            match surfaces[i].key {
                ALONE => old[i],
                _ => Vec3::splat(lights[i].clay),
            }
        }
    });
}

#[inline]
fn luminance(c: Vec3) -> f32 {
    0.2126 * c.x + 0.7152 * c.y + 0.0722 * c.z
}

/// The part of the difference `to` between two colors that their albedos do not explain, which
/// differ by `step`. Between no light at all but haze and no haze, `color` changes by any share
/// of `per_albedo * step`.
#[inline]
fn unexplained(to: Vec3, step: Vec3, per_albedo: Vec3) -> Vec3 {
    let most = per_albedo * step;
    to - to.clamp(most.min(Vec3::ZERO), most.max(Vec3::ZERO))
}

/// The color without haze for an albedo of 1. Very dark surfaces count as less dark.
#[inline]
fn color_per_albedo(color: Vec3, albedo: Vec3) -> Vec3 {
    color.max(Vec3::ZERO) / albedo.max(Vec3::splat(0.02))
}

/// The variance of Beauty and Clay between the pixels of the same surface around `[x, y]`.
fn variance_around(
    lights: &[Light],
    surfaces: &[Surface],
    [width, height]: [usize; 2],
    [x, y]: [usize; 2],
) -> (f32, f32) {
    let own = y * width + x;
    let (first, albedo) = (&lights[own], surfaces[own].albedo);
    let per_albedo = color_per_albedo(first.beauty, albedo);
    let (mut n, mut sums, mut squares) = (0.0_f32, [0.0_f32; 2], [0.0_f32; 2]);
    for (_, ty) in around(y, height, SPOT, 1) {
        for (_, tx) in around(x, width, SPOT, 1) {
            let i = ty * width + tx;
            if surfaces[i].key != surfaces[own].key {
                continue;
            }
            let light = &lights[i];
            let distances = [
                luminance(unexplained(
                    light.beauty - first.beauty,
                    surfaces[i].albedo - albedo,
                    per_albedo,
                )),
                light.clay - first.clay,
            ];
            n += 1.0;
            for (k, d) in distances.into_iter().enumerate() {
                // Squares of larger numbers would overflow.
                let d = d.clamp(-1e15, 1e15);
                sums[k] += d;
                squares[k] += d * d;
            }
        }
    }
    let variance = |k: usize| ((squares[k] - sums[k] * sums[k] / n) / (n - 1.0).max(1.0)).max(0.0);
    (variance(0), variance(1))
}

/// One pixel of a pass, from pixels that are `gap` apart.
fn smooth(
    lights: &[Light],
    surfaces: &[Surface],
    [width, height]: [usize; 2],
    [x, y]: [usize; 2],
    gap: usize,
    config: &DenoiseConfig,
) -> Light {
    let own = y * width + x;
    let (here, light) = (&surfaces[own], &lights[own]);
    if here.key == ALONE {
        return *light;
    }

    // A variance from few samples is itself noisy, so its neighbors help.
    let (mut variances, mut total) = ([0.0_f32; 2], 0.0_f32);
    for (dy, ty) in around(y, height, 1, 1) {
        for (dx, tx) in around(x, width, 1, 1) {
            let i = ty * width + tx;
            if surfaces[i].key == here.key {
                let part = 0.25 / (1 << (dx.abs() + dy.abs())) as f32;
                variances[0] += part * lights[i].beauty_variance;
                variances[1] += part * lights[i].clay_variance;
                total += part;
            }
        }
    }
    // Nothing to remove. This also keeps the bits of a picture without noise.
    if variances == [0.0; 2] {
        return *light;
    }
    // The last term is for a Beauty or a Clay without noise, which only mixes with equal ones.
    let per_step = variances.map(|v| 1.0 / (config.light_sigma * (v / total).sqrt() + 1e-6));
    let per_normal = 1.0 / (config.normal_sigma * config.normal_sigma);
    let per_depth = 1.0 / (config.depth_sigma * here.nearness.abs().max(1.0 / LIMIT));

    const TENT: [f32; 3] = [0.375, 0.25, 0.0625];
    // Sums of the weights, of the weighted differences and of the weighted variances.
    let (mut beauty_weight, mut beauty, mut beauty_variance) = (0.0_f32, Vec3::ZERO, 0.0_f32);
    // The same of the albedo, of its square and of its product with Beauty.
    let (mut albedo, mut square, mut product) = (Vec3::ZERO, Vec3::ZERO, Vec3::ZERO);
    let per_albedo = color_per_albedo(light.beauty, here.albedo);
    let (mut clay_weight, mut clay, mut clay_variance) = (0.0_f32, 0.0_f32, 0.0_f32);
    for (dy, ty) in around(y, height, 2, gap) {
        for (dx, tx) in around(x, width, 2, gap) {
            let i = ty * width + tx;
            let (there, other) = (&surfaces[i], &lights[i]);
            if there.key != here.key {
                continue;
            }
            let normal = here.normal - there.normal;
            let steps = [dx * gap as i32, dy * gap as i32].map(|n| n as f32);
            let plane = here.nearness + here.slope[0] * steps[0] + here.slope[1] * steps[1];
            let shape = (normal.x * normal.x + normal.y * normal.y + normal.z * normal.z)
                * per_normal
                + (there.nearness - plane).abs() * per_depth;
            // The weight would be below 1e-8.
            if shape > 18.0 {
                continue;
            }
            let tent = TENT[dx.unsigned_abs() as usize] * TENT[dy.unsigned_abs() as usize];
            let to = other.beauty - light.beauty;
            let step = there.albedo - here.albedo;
            let off = unexplained(to, step, per_albedo);
            // For grey noise the difference in luminance. Colors of equal luminance differ too.
            let distance = ((off.x * off.x + off.y * off.y + off.z * off.z) / 3.0).sqrt();
            let weight = tent * exp(-(shape + distance * per_step[0]));
            beauty_weight += weight;
            beauty += weight * to;
            albedo += weight * step;
            square += weight * step * step;
            product += weight * step * to;
            beauty_variance += weight * weight * other.beauty_variance;
            let to = other.clay - light.clay;
            let weight = tent * exp(-(shape + to.abs() * per_step[1]));
            clay_weight += weight;
            clay += weight * to;
            clay_variance += weight * weight * other.clay_variance;
        }
    }
    // The pixel itself always counts, so no weight is zero.
    let (beauty, albedo) = (beauty / beauty_weight, albedo / beauty_weight);
    // Least squares for the light, which is not negative and at most all of the color.
    let spread = (square / beauty_weight - albedo * albedo).max(Vec3::ZERO);
    let slope = (product / beauty_weight - albedo * beauty) / (spread + 1e-6);
    let slope = slope.clamp(
        Vec3::ZERO,
        color_per_albedo(light.beauty + beauty, here.albedo + albedo),
    );
    let new = light.beauty + (beauty - slope * albedo);
    // The fit must not make light negative.
    let new = Vec3::select(light.beauty.cmpge(Vec3::ZERO), new.max(Vec3::ZERO), new);
    Light {
        beauty: new,
        clay: light.clay + clay / clay_weight,
        beauty_variance: beauty_variance / (beauty_weight * beauty_weight),
        clay_variance: clay_variance / (clay_weight * clay_weight),
    }
}
