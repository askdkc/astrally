//! Directional albedos of the microfacet lobes, built on first use.
//!
//! Energy compensation and layering need the share of light that one bounce returns. There is
//! no closed form, so it is integrated once per table slice and interpolated. Every slice is
//! built serially from exactly rounded operations and [crate::math::portable], so its bits
//! do not depend on the platform or on the thread that builds it.
//!
//! Stored albedos are raised by a margin that exceeds the measured interpolation error.
//! A lobe that hands out `1 - albedo` therefore cannot hand out more than is missing.

use std::sync::OnceLock;

use glam::{Vec2, Vec3};

use super::bsdf::{fresnel_dielectric, microfacet};
use crate::math::portable::{cos, exp, powf, sin};
use crate::math::{max, min, pow5};

/// Nodes of the cosine axis of reflective tables. The cosine is the node position squared.
const MU: usize = 33;
/// Nodes of the cosine axis of transmissive tables, spaced like [MU].
const GLASS_MU: usize = 65;
/// Nodes of the roughness axis. The GGX alpha is the node position squared.
const ALPHA: usize = 33;
const COARSE_ALPHA: usize = 17;
/// Nodes of the anisotropy axis, spaced evenly in `sqrt(1 - 0.9 a)`.
const ASPECT: usize = 9;
/// Nodes of the azimuth axis, spaced evenly in the coordinate of [azimuth_coordinate].
const AZIMUTH: usize = 9;
/// Nodes of the index axis of transmissive tables, spaced evenly in the square root of
/// `|η - 1| / (η + 1)` past its smallest value. The albedo changes fastest near index 1.
const ETA: usize = 33;

/// The smallest and largest relative index of a refracting surface.
pub(super) const ETA_MIN: f32 = 1.01;
pub(super) const ETA_MAX: f32 = 2.5;
/// The smallest GGX alpha, a node of both roughness axes, so the smoothest surfaces need no
/// interpolation. Much smoother ones are not resolved by single precision.
pub(super) const ALPHA_MIN: f32 = 1.0 / 256.0;
/// The smallest alpha of the Charlie sheen distribution.
pub(super) const SHEEN_MIN: f32 = 0.07;
/// `sqrt(0.1)`, the aspect of the strongest anisotropy.
const ASPECT_MIN: f32 = 0.316_227_77;

const ISOTROPIC_MARGIN: f32 = 0.004;
const ANISOTROPIC_MARGIN: f32 = 0.016;
const GLASS_MARGIN: f32 = 0.006;
const SHEEN_MARGIN: f32 = 0.004;

/// Lower node and weight of the upper node for `u` in `0..=1` on an axis of `n` nodes.
#[inline]
fn cell(u: f32, n: usize) -> (usize, f32) {
    let x = min(max(u, 0.0), 1.0) * (n - 1) as f32;
    let i = (x as usize).min(n - 2);
    (i, x - i as f32)
}

#[inline]
fn node(i: usize, n: usize) -> f32 {
    i as f32 / (n - 1) as f32
}

/// Weights that give `2 ∫ f(μ) μ dμ` of the piecewise linear interpolation of `f` over
/// nodes in `u`, where `μ = u²`.
fn cosine_weights(n: usize) -> Vec<f32> {
    // Three-point Gauss-Legendre quadrature is exact up to degree 5. The integrand has
    // degree 4 on every segment.
    const NODES: [(f64, f64); 3] = [
        (-0.774_596_669_241_483_4, 5.0 / 9.0),
        (0.0, 8.0 / 9.0),
        (0.774_596_669_241_483_4, 5.0 / 9.0),
    ];
    let mut weights = vec![0.0_f64; n];
    let step = 1.0 / (n - 1) as f64;
    for i in 0..n - 1 {
        for (x, w) in NODES {
            let t = 0.5 * (x + 1.0);
            let u = (i as f64 + t) * step;
            // 2 μ dμ = 4 u³ du.
            let value = 0.5 * step * w * 4.0 * u * u * u;
            weights[i] += value * (1.0 - t);
            weights[i + 1] += value * t;
        }
    }
    weights.into_iter().map(|w| w as f32).collect()
}

/// Single-scatter albedo of a GGX surface with a Fresnel term of 1, and the share of it that
/// Schlick's `(1 - cos)^5` weighs, both seen from the unit `wo` above the surface.
fn reflected_albedo(wo: Vec3, alpha: Vec2, samples: u32) -> [f32; 2] {
    let (mut total, mut schlick) = (0.0_f64, 0.0_f64);
    for i in 0..samples {
        let u1 = (i as f32 + 0.5) / samples as f32;
        for j in 0..samples {
            let u2 = (j as f32 + 0.5) / samples as f32;
            let h = microfacet::sample_visible(wo, alpha, u1, u2);
            let wi = h * (2.0 * wo.dot(h)) - wo;
            if wi.z <= 0.0 {
                continue;
            }
            let weight = microfacet::shadowed_share(wo, wi, alpha);
            total += f64::from(weight);
            schlick += f64::from(weight * pow5(1.0 - min(max(wo.dot(h), 0.0), 1.0)));
        }
    }
    let count = f64::from(samples * samples);
    [(total / count) as f32, (schlick / count) as f32]
}

/// The margin keeps the albedo at least as large as the true one. The Schlick share must
/// not exceed the albedo, which keeps every Fresnel mix of the two at most the albedo.
fn padded([e, ec]: [f32; 2], margin: f32) -> [f32; 2] {
    let e = min(e + margin, 1.0);
    [e, min(ec + margin, e)]
}

/// The direction with cosine `mu` and azimuth given by its squared cosine.
fn direction(mu: f32, cos2: f32) -> Vec3 {
    let sin = max(1.0 - mu * mu, 0.0).sqrt();
    Vec3::new(sin * cos2.sqrt(), sin * max(1.0 - cos2, 0.0).sqrt(), mu)
}

/// Reflective albedo over the cosine axis, and over the azimuth axis if `columns > 1`.
pub(super) struct Slice {
    columns: usize,
    values: Vec<[f32; 2]>,
    /// Cosine-weighted average over the cosine axis, per azimuth node.
    averages: Vec<[f32; 2]>,
}

impl Slice {
    fn build(columns: usize, mut value: impl FnMut(f32, usize) -> [f32; 2]) -> Box<Self> {
        let mut values = Vec::with_capacity(MU * columns);
        for i in 0..MU {
            let u = node(i, MU);
            let mu = max(u * u, 1e-4);
            for j in 0..columns {
                values.push(value(mu, j));
            }
        }
        let weights = cosine_weights(MU);
        let averages = (0..columns)
            .map(|j| {
                let mut sum = [0.0_f32; 2];
                for (i, w) in weights.iter().enumerate() {
                    let v = values[i * columns + j];
                    sum = [sum[0] + w * v[0], sum[1] + w * v[1]];
                }
                sum
            })
            .collect();
        Box::new(Self {
            columns,
            values,
            averages,
        })
    }
}

fn isotropic_slice(index: usize) -> &'static Slice {
    static SLICES: [OnceLock<Box<Slice>>; ALPHA] = [const { OnceLock::new() }; ALPHA];
    SLICES[index].get_or_init(|| {
        let u = node(index, ALPHA);
        let alpha = Vec2::splat(max(u * u, ALPHA_MIN));
        Slice::build(1, |mu, _| {
            padded(
                reflected_albedo(direction(mu, 1.0), alpha, 32),
                ISOTROPIC_MARGIN,
            )
        })
    })
}

/// The coordinate of the azimuth axis of a direction, `0` across and `1` along the axis of
/// the larger alpha. Stretching by the square root of the alphas spreads the change of the
/// albedo evenly over the nodes.
#[inline]
fn azimuth_coordinate(x2: f32, y2: f32, alpha: Vec2) -> f32 {
    let along = x2 * alpha.x;
    let sum = along + y2 * alpha.y;
    if sum > 0.0 {
        along / sum
    } else {
        0.5
    }
}

fn anisotropic_slice(alpha_index: usize, aspect_index: usize) -> &'static Slice {
    static SLICES: [OnceLock<Box<Slice>>; COARSE_ALPHA * ASPECT] =
        [const { OnceLock::new() }; COARSE_ALPHA * ASPECT];
    SLICES[alpha_index * ASPECT + aspect_index].get_or_init(|| {
        let u = node(alpha_index, COARSE_ALPHA);
        let base = max(u * u, ALPHA_MIN);
        let k = 1.0 - node(aspect_index, ASPECT) * (1.0 - ASPECT_MIN);
        let alpha = Vec2::new(base / k, base * k);
        Slice::build(AZIMUTH, |mu, j| {
            let t = node(j, AZIMUTH);
            // The inverse of azimuth_coordinate.
            let along = t * alpha.y;
            let cos2 = along / (along + (1.0 - t) * alpha.x);
            padded(
                reflected_albedo(direction(mu, cos2), alpha, 24),
                ANISOTROPIC_MARGIN,
            )
        })
    })
}

/// Squared cosine and sine of azimuths spread over one quadrant. The albedo repeats in every
/// quadrant, so they give its average around the normal.
fn quadrant() -> &'static [(f32, f32); 48] {
    static STEPS: OnceLock<[(f32, f32); 48]> = OnceLock::new();
    STEPS.get_or_init(|| {
        std::array::from_fn(|step| {
            let phi = (step as f32 + 0.5) / 48.0 * std::f32::consts::FRAC_PI_2;
            let (c, s) = (cos(phi), sin(phi));
            (c * c, s * s)
        })
    })
}

/// The reflective albedo of one pair of GGX alphas.
#[derive(Clone, Copy)]
pub(super) struct Reflective {
    slices: [(&'static Slice, f32); 4],
    alpha: Vec2,
    /// Share of the hemisphere average that each azimuth node takes.
    azimuth: [f32; AZIMUTH],
}

impl Reflective {
    pub(super) fn isotropic(alpha: f32) -> Self {
        let (i, f) = cell(alpha.sqrt(), ALPHA);
        let (low, high) = (isotropic_slice(i), isotropic_slice(i + 1));
        let mut azimuth = [0.0; AZIMUTH];
        azimuth[0] = 1.0;
        Self {
            slices: [(low, 1.0 - f), (high, f), (low, 0.0), (low, 0.0)],
            alpha: Vec2::splat(alpha),
            azimuth,
        }
    }

    /// `base` is the alpha without anisotropy and `k` its aspect in `sqrt(0.1)..1`. The
    /// larger alpha, `base / k`, lies along the x axis.
    pub(super) fn anisotropic(base: f32, k: f32) -> Self {
        let alpha = Vec2::new(base / k, base * k);
        let (i, f) = cell(base.sqrt(), COARSE_ALPHA);
        let (j, g) = cell((1.0 - k) / (1.0 - ASPECT_MIN), ASPECT);
        let slices = [
            (anisotropic_slice(i, j), (1.0 - f) * (1.0 - g)),
            (anisotropic_slice(i, j + 1), (1.0 - f) * g),
            (anisotropic_slice(i + 1, j), f * (1.0 - g)),
            (anisotropic_slice(i + 1, j + 1), f * g),
        ];
        let mut azimuth = [0.0; AZIMUTH];
        let steps = quadrant();
        for &(x2, y2) in steps {
            let (node, w) = cell(azimuth_coordinate(x2, y2, alpha), AZIMUTH);
            azimuth[node] += (1.0 - w) / steps.len() as f32;
            azimuth[node + 1] += w / steps.len() as f32;
        }
        Self {
            slices,
            alpha,
            azimuth,
        }
    }

    /// Albedo and Schlick share seen along the unit `w`.
    pub(super) fn at(&self, w: Vec3) -> [f32; 2] {
        let (i, f) = cell(w.z.abs().sqrt(), MU);
        let columns = self.slices[0].0.columns;
        let (j, g) = if columns > 1 {
            cell(
                azimuth_coordinate(w.x * w.x, w.y * w.y, self.alpha),
                AZIMUTH,
            )
        } else {
            (0, 0.0)
        };
        let mut sum = [0.0_f32; 2];
        for (slice, weight) in self.slices {
            if weight == 0.0 {
                continue;
            }
            let row = |i: usize| {
                let a = slice.values[i * columns + j];
                if columns == 1 {
                    return a;
                }
                let b = slice.values[i * columns + j + 1];
                [a[0] + (b[0] - a[0]) * g, a[1] + (b[1] - a[1]) * g]
            };
            let (a, b) = (row(i), row(i + 1));
            sum = [
                sum[0] + weight * (a[0] + (b[0] - a[0]) * f),
                sum[1] + weight * (a[1] + (b[1] - a[1]) * f),
            ];
        }
        sum
    }

    /// Cosine-weighted average of [Self::at] over the hemisphere.
    pub(super) fn average(&self) -> [f32; 2] {
        let mut sum = [0.0_f32; 2];
        for (slice, weight) in self.slices {
            if weight == 0.0 {
                continue;
            }
            for (j, value) in slice.averages.iter().enumerate() {
                let w = weight * self.azimuth[j];
                sum = [sum[0] + w * value[0], sum[1] + w * value[1]];
            }
        }
        sum
    }
}

/// Single-scatter albedo of one side of a rough refracting surface, reflection and
/// transmission together, without the change of radiance by the index.
pub(super) struct GlassSlice {
    values: [f32; GLASS_MU],
    average: f32,
}

fn glass_albedo(mu: f32, alpha: f32, eta: f32) -> f32 {
    const SAMPLES: u32 = 24;
    let wo = direction(mu, 1.0);
    let alpha = Vec2::splat(alpha);
    let mut total = 0.0_f64;
    for i in 0..SAMPLES {
        let u1 = (i as f32 + 0.5) / SAMPLES as f32;
        for j in 0..SAMPLES {
            let u2 = (j as f32 + 0.5) / SAMPLES as f32;
            let h = microfacet::sample_visible(wo, alpha, u1, u2);
            let f = fresnel_dielectric(wo.dot(h), eta);
            let mirrored = h * (2.0 * wo.dot(h)) - wo;
            if mirrored.z > 0.0 {
                total += f64::from(f * microfacet::shadowed_share(wo, mirrored, alpha));
            }
            if let Some(wt) = microfacet::refract(wo, h, eta) {
                if wt.z < 0.0 {
                    total += f64::from((1.0 - f) * microfacet::shadowed_share(wo, wt, alpha));
                }
            }
        }
    }
    (total / f64::from(SAMPLES * SAMPLES)) as f32
}

fn glass_slice(inside: bool, eta_index: usize, alpha_index: usize) -> &'static GlassSlice {
    static SLICES: [OnceLock<Box<GlassSlice>>; 2 * ETA * ALPHA] =
        [const { OnceLock::new() }; 2 * ETA * ALPHA];
    let index = (usize::from(inside) * ETA + eta_index) * ALPHA + alpha_index;
    SLICES[index].get_or_init(|| {
        let (low, high) = eta_axis();
        let t = node(eta_index, ETA);
        let r = low + (high - low) * t * t;
        let eta = (1.0 + r) / (1.0 - r);
        let eta = if inside { 1.0 / eta } else { eta };
        let u = node(alpha_index, ALPHA);
        let alpha = max(u * u, ALPHA_MIN);
        let mut values = [0.0; GLASS_MU];
        for (i, value) in values.iter_mut().enumerate() {
            let u = node(i, GLASS_MU);
            let mu = max(u * u, 1e-4);
            *value = min(glass_albedo(mu, alpha, eta) + GLASS_MARGIN, 1.0);
        }
        let average = cosine_weights(GLASS_MU)
            .iter()
            .zip(&values)
            .fold(0.0, |sum, (w, v)| sum + w * v);
        Box::new(GlassSlice { values, average })
    })
}

/// The ends of the index axis.
fn eta_axis() -> (f32, f32) {
    let r = |eta: f32| (eta - 1.0) / (eta + 1.0);
    (r(ETA_MIN), r(ETA_MAX))
}

/// The albedo of one side of a refracting surface.
#[derive(Clone, Copy)]
pub(super) struct Glass {
    slices: [(&'static GlassSlice, f32); 4],
}

impl Glass {
    /// `eta` is the index beyond the surface relative to the side of the viewer, either in
    /// `ETA_MIN..=ETA_MAX` or the inverse of such a value.
    pub(super) fn new(alpha: f32, eta: f32) -> Self {
        let inside = eta < 1.0;
        let outer = if inside { 1.0 / eta } else { eta };
        let (low, high) = eta_axis();
        let t = ((outer - 1.0) / (outer + 1.0) - low) / (high - low);
        let (i, f) = cell(max(t, 0.0).sqrt(), ETA);
        let (j, g) = cell(alpha.sqrt(), ALPHA);
        Self {
            slices: [
                (glass_slice(inside, i, j), (1.0 - f) * (1.0 - g)),
                (glass_slice(inside, i, j + 1), (1.0 - f) * g),
                (glass_slice(inside, i + 1, j), f * (1.0 - g)),
                (glass_slice(inside, i + 1, j + 1), f * g),
            ],
        }
    }

    pub(super) fn at(&self, mu: f32) -> f32 {
        let (i, f) = cell(mu.abs().sqrt(), GLASS_MU);
        self.slices.iter().fold(0.0, |sum, (slice, w)| {
            let (a, b) = (slice.values[i], slice.values[i + 1]);
            sum + w * (a + (b - a) * f)
        })
    }

    pub(super) fn average(&self) -> f32 {
        self.slices
            .iter()
            .fold(0.0, |sum, (slice, w)| sum + w * slice.average)
    }
}

/// Smith shadowing term of the Charlie distribution, fitted by Estevez and Kulla (2017).
fn sheen_lambda(mu: f32, alpha: f32) -> f32 {
    // The cosine of two unit vectors can round to just above 1, and the fit raises 1 - mu
    // to a fractional power.
    let mu = mu.clamp(0.0, 1.0);
    let t = (1.0 - alpha) * (1.0 - alpha);
    let mix = |smooth: f32, rough: f32| smooth * t + rough * (1.0 - t);
    let a = mix(25.3245, 21.5473);
    let b = mix(3.32435, 3.82987);
    let c = mix(0.16801, 0.19823);
    let d = mix(-1.27393, -1.97760);
    let e = mix(-4.85967, -4.32054);
    let l = |x: f32| a / (1.0 + b * powf(x, c)) + d * x + e;
    if mu < 0.5 {
        exp(l(mu))
    } else {
        exp(2.0 * l(0.5) - l(1.0 - mu))
    }
}

/// The Charlie sheen BRDF without colour, for unit `wo` and `wi` above the surface.
pub(super) fn charlie(wo: Vec3, wi: Vec3, alpha: f32) -> f32 {
    let h = (wo + wi).normalize_or_zero();
    let inverse = 1.0 / alpha;
    // The squared sine keeps its digits where the half vector is near the normal.
    let d =
        (2.0 + inverse) * powf(h.x * h.x + h.y * h.y, 0.5 * inverse) / (2.0 * std::f32::consts::PI);
    let shadow = 1.0 + sheen_lambda(wo.z, alpha) + sheen_lambda(wi.z, alpha);
    d / (4.0 * wo.z * wi.z * shadow)
}

pub(super) struct SheenSlice {
    values: [f32; MU],
}

fn sheen_slice(index: usize) -> &'static SheenSlice {
    static SLICES: [OnceLock<Box<SheenSlice>>; COARSE_ALPHA] =
        [const { OnceLock::new() }; COARSE_ALPHA];
    SLICES[index].get_or_init(|| {
        const Z: u32 = 48;
        const PHI: u32 = 48;
        let alpha = SHEEN_MIN + (1.0 - SHEEN_MIN) * node(index, COARSE_ALPHA);
        let mut values = [0.0; MU];
        for (i, value) in values.iter_mut().enumerate() {
            let u = node(i, MU);
            let wo = direction(max(u * u, 1e-4), 1.0);
            let mut sum = 0.0_f64;
            for z in 0..Z {
                let z = (z as f32 + 0.5) / Z as f32;
                let s = (1.0 - z * z).sqrt();
                for p in 0..PHI {
                    // The integrand is symmetric about the plane of wo.
                    let phi = (p as f32 + 0.5) / PHI as f32 * std::f32::consts::PI;
                    let wi = Vec3::new(s * cos(phi), s * sin(phi), z);
                    sum += f64::from(charlie(wo, wi, alpha) * z);
                }
            }
            let albedo = sum * std::f64::consts::TAU / f64::from(Z * PHI);
            *value = albedo as f32 + SHEEN_MARGIN;
        }
        Box::new(SheenSlice { values })
    })
}

/// The albedo of the sheen lobe without colour. It may exceed 1.
#[derive(Clone, Copy)]
pub(super) struct Sheen {
    slices: [(&'static SheenSlice, f32); 2],
}

impl Sheen {
    pub(super) fn new(alpha: f32) -> Self {
        let (i, f) = cell((alpha - SHEEN_MIN) / (1.0 - SHEEN_MIN), COARSE_ALPHA);
        Self {
            slices: [(sheen_slice(i), 1.0 - f), (sheen_slice(i + 1), f)],
        }
    }

    pub(super) fn at(&self, mu: f32) -> f32 {
        let (i, f) = cell(mu.abs().sqrt(), MU);
        self.slices.iter().fold(0.0, |sum, (slice, w)| {
            let (a, b) = (slice.values[i], slice.values[i + 1]);
            sum + w * (a + (b - a) * f)
        })
    }
}
