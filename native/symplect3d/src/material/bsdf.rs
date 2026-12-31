//! A layered BSDF that evaluates, samples and gives the density of the same lobes.
//!
//! From the top: a dielectric clearcoat, a fibre sheen and a base that mixes a conductor,
//! an opaque dielectric (GGX over diffuse) and a transmitting dielectric.

use glam::{Vec2, Vec3};

use super::tables::{self, Glass, Reflective, Sheen, ALPHA_MIN, ETA_MAX, ETA_MIN, SHEEN_MIN};
use super::Material;
use crate::math::portable::{cos, sin};
use crate::math::{max, min, pow5};

const PI: f32 = std::f32::consts::PI;
/// The smallest average missing albedo, see [missing_average].
const MISSING_FLOOR: f32 = 0.01;
/// Directions closer to the surface plane than this cosine, about 0.03°, carry no light.
/// Much below it the albedo tables are too coarse to conserve energy.
const GRAZING: f32 = 5e-4;

/// Surface parameters of the layered BSDF.
///
/// Every field is public, so the methods accept any value. A number that is NaN or infinite
/// counts as the value of [Bsdf::default], and a number outside the stated range counts as
/// the nearest end of it.
///
/// # Directions and units
///
/// `wo` points from the surface to the viewer and `wi` from the surface to where the light
/// comes from. `normal` points out of the surface. None of them needs unit length.
/// [Bsdf::eval] returns the BSDF in 1/sr without the cosine of `wi`.
///
/// # Reciprocity and energy
///
/// Reflection is the same with `wo` and `wi` exchanged. A refracting surface carries
/// radiance from a camera path, so with the indices `n_o` and `n_i` on the two sides
/// `eval(wo, wi) / n_o² == eval(wi, wo) / n_i²`. In the same way a white surface in a
/// uniform environment returns at most all of the light: `∫ f cos θi (n_i / n_o)² dωi ≤ 1`.
/// The tables behind the energy compensation keep this to within 0.5 %.
///
/// Some surfaces return noticeably less than all of the light. Smooth surfaces and glass
/// whose index is close to 1 lose up to about 10 % near grazing angles. The layers do not
/// pass light back and forth between each other, and rough diffuse reflection is not
/// renormalised: a white surface returns about 0.78 under a coat of index 3, 0.82 as
/// [Bsdf::wool] and 0.88 with fully rough diffuse reflection at index 2.5.
///
/// # Example
///
/// ```
/// use symplect3d::glam::Vec3;
/// use symplect3d::material::Bsdf;
///
/// let coated = Bsdf {
///     base_color: Vec3::new(0.5, 0.1, 0.1),
///     clearcoat: 1.0,
///     clearcoat_roughness: 0.1,
///     ..Bsdf::default()
/// };
/// let wo = Vec3::new(0.3, 1.0, 0.0);
/// let sample = coated.sample(Vec3::Y, wo, Vec3::new(0.6, 0.3, 0.8)).unwrap();
/// assert_eq!(sample.value, coated.eval(Vec3::Y, wo, sample.wi));
/// assert_eq!(sample.pdf, coated.pdf(Vec3::Y, wo, sample.wi));
/// ```
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Bsdf {
    /// Diffuse albedo, the reflectance of a metal at normal incidence and the tint of
    /// transmitted light, each channel in `0..=1`.
    pub base_color: Vec3,
    /// Share of the base that is a conductor, `0..=1`.
    pub metallic: f32,
    /// Perceptual roughness in `0..=1`. The GGX alpha is its square, at least 1/256.
    pub roughness: f32,
    /// Refractive index of the dielectric base, `1..=3`. A transmitting surface keeps it in
    /// `1.01..=2.5`.
    pub ior: f32,
    /// Stretch of the highlight, `-1..=1`. Positive values make the surface rougher along
    /// the tangent and smoother across it, negative values the other way round. Refraction
    /// through a solid stays isotropic.
    pub anisotropy: f32,
    /// Direction of the anisotropy. It is projected onto the surface. A tangent that is
    /// zero, not finite or along the normal is replaced by one derived from the normal.
    pub tangent: Vec3,
    /// Roughness of the diffuse reflection, `0..=1`. 0 is Lambert and 1 the rough end of
    /// the energy-preserving Oren-Nayar model of Portsmouth, Kutz and Hill (2024).
    pub diffuse_roughness: f32,
    /// Share of the dielectric base that transmits light, `0..=1`.
    pub transmission: f32,
    /// A thin sheet, such as a leaf or a window pane: transmitted light keeps its direction,
    /// and both sides look alike. Otherwise the normal points out of a solid with index
    /// [Bsdf::ior], and an opaque surface is black from behind.
    pub thin_walled: bool,
    /// Coverage of a smooth dielectric coat over everything else, `0..=1`.
    pub clearcoat: f32,
    /// Perceptual roughness of the coat, `0..=1`.
    pub clearcoat_roughness: f32,
    /// Refractive index of the coat, `1..=3`.
    pub clearcoat_ior: f32,
    /// Colour of the fibre sheen, each channel in `0..=1`. Black means none.
    pub sheen_color: Vec3,
    /// Roughness of the sheen, `0.07..=1`.
    pub sheen_roughness: f32,
}

/// A direction drawn by [Bsdf::sample].
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct BsdfSample {
    /// Unit direction towards the light.
    pub wi: Vec3,
    /// [Bsdf::eval] of `wi`. It is zero for a direction that the surface cannot scatter to,
    /// such as a reflection below an opaque surface.
    pub value: Vec3,
    /// [Bsdf::pdf] of `wi` per steradian, above 0.
    pub pdf: f32,
    /// `value * |cos θi| / pdf`, the factor on the radiance from `wi`.
    pub weight: Vec3,
}

impl Default for Bsdf {
    /// A white, matte dielectric with index 1.5 and no extra layers.
    fn default() -> Self {
        Self {
            base_color: Vec3::ONE,
            metallic: 0.0,
            roughness: 0.5,
            ior: 1.5,
            anisotropy: 0.0,
            tangent: Vec3::X,
            diffuse_roughness: 0.0,
            transmission: 0.0,
            thin_walled: false,
            clearcoat: 0.0,
            clearcoat_roughness: 0.1,
            clearcoat_ior: 1.5,
            sheen_color: Vec3::ZERO,
            sheen_roughness: 0.3,
        }
    }
}

impl From<&Material> for Bsdf {
    /// Takes albedo, roughness and metallic as they are. The index is the one whose
    /// reflectance at normal incidence is `specular`, so `specular` counts as at most 0.25.
    fn from(material: &Material) -> Self {
        let f0 = clamped(material.specular, 0.0, 0.25, 0.04);
        let root = f0.sqrt();
        Self {
            base_color: material.albedo,
            metallic: material.metallic,
            roughness: material.roughness,
            ior: (1.0 + root) / (1.0 - root),
            ..Self::default()
        }
    }
}

impl From<Material> for Bsdf {
    fn from(material: Material) -> Self {
        Self::from(&material)
    }
}

impl Bsdf {
    /// Matte woven cotton with a faint sheen.
    pub fn cotton(color: Vec3) -> Self {
        Self {
            base_color: color,
            roughness: 0.9,
            diffuse_roughness: 0.3,
            sheen_color: Vec3::splat(0.25),
            sheen_roughness: 0.5,
            ..Self::default()
        }
    }

    /// Silk with a highlight stretched by its threads, which run along [Bsdf::tangent].
    pub fn silk(color: Vec3) -> Self {
        Self {
            base_color: color,
            roughness: 0.35,
            anisotropy: -0.8,
            sheen_color: color * 0.2,
            sheen_roughness: 0.3,
            ..Self::default()
        }
    }

    /// Rough wool with a broad sheen.
    pub fn wool(color: Vec3) -> Self {
        Self {
            base_color: color,
            roughness: 1.0,
            diffuse_roughness: 0.8,
            sheen_color: color * 0.5 + Vec3::splat(0.2),
            sheen_roughness: 0.6,
            ..Self::default()
        }
    }

    /// Velvet, dark when seen head-on and bright at the silhouette.
    pub fn velvet(color: Vec3) -> Self {
        Self {
            base_color: color * 0.25,
            roughness: 1.0,
            sheen_color: color,
            sheen_roughness: 0.25,
            ..Self::default()
        }
    }

    /// The BSDF for light from `wi` towards `wo`. Zero for a normal or direction that is
    /// zero or not finite, and for directions within 0.03° of the surface plane.
    pub fn eval(&self, normal: Vec3, wo: Vec3, wi: Vec3) -> Vec3 {
        let Some(surface) = Surface::new(self, normal, wo) else {
            return Vec3::ZERO;
        };
        match surface.local(wi) {
            Some(wi) => surface.value(wi),
            None => Vec3::ZERO,
        }
    }

    /// Density per steradian with which [Bsdf::sample] draws `wi`, including directions
    /// where [Bsdf::eval] is zero. [Bsdf::sample] rejects a draw within 0.03° of the surface
    /// plane, and the density there is 0, so the integral over the sphere of `wi` is 1 less
    /// the share of such draws. Returns 0 where [Bsdf::sample] cannot draw anything.
    pub fn pdf(&self, normal: Vec3, wo: Vec3, wi: Vec3) -> f32 {
        let Some(surface) = Surface::new(self, normal, wo) else {
            return 0.0;
        };
        match surface.local(wi) {
            Some(wi) => surface.density(wi),
            None => 0.0,
        }
    }

    /// Draws a direction from three uniform numbers in `0..1`: `u.x` picks the lobe and
    /// `u.y`, `u.z` the direction. Numbers outside that range are clamped into it, and NaN
    /// counts as 0.5. Returns `None` if the surface scatters no light towards `wo`, or if
    /// the drawn direction has no finite density or lies within 0.03° of the surface plane.
    pub fn sample(&self, normal: Vec3, wo: Vec3, u: Vec3) -> Option<BsdfSample> {
        let surface = Surface::new(self, normal, wo)?;
        let uniform = |x: f32| clamped(x, 0.0, 0.999_999_94, 0.5);
        let drawn = surface.draw(uniform(u.x), uniform(u.y), uniform(u.z))?;
        let wi = surface.world(drawn).normalize_or_zero();
        // The same path as eval and pdf, so that all three agree to the bit.
        let local = surface.local(wi)?;
        let pdf = surface.density(local);
        if !(pdf > 0.0 && pdf.is_finite()) {
            return None;
        }
        let value = surface.value(local);
        let weight = value * (local.z.abs() / pdf);
        weight.is_finite().then_some(BsdfSample {
            wi,
            value,
            pdf,
            weight,
        })
    }
}

#[inline]
fn clamped(x: f32, low: f32, high: f32, default: f32) -> f32 {
    if x.is_finite() {
        min(max(x, low), high)
    } else {
        default
    }
}

#[inline]
fn color(c: Vec3, default: f32) -> Vec3 {
    Vec3::new(
        clamped(c.x, 0.0, 1.0, default),
        clamped(c.y, 0.0, 1.0, default),
        clamped(c.z, 0.0, 1.0, default),
    )
}

#[inline]
fn mean(c: Vec3) -> f32 {
    (c.x + c.y + c.z) / 3.0
}

/// GGX alpha of a perceptual roughness.
#[inline]
fn alpha_of(roughness: f32) -> f32 {
    max(roughness * roughness, ALPHA_MIN)
}

/// Reflectance of an interface at normal incidence.
#[inline]
fn f0_of(ior: f32) -> f32 {
    let r = (ior - 1.0) / (ior + 1.0);
    r * r
}

/// Reflectance of unpolarised light at a dielectric interface. `cos` is the cosine of the
/// incident ray and `eta` the index beyond the interface relative to the near side.
pub(super) fn fresnel_dielectric(cos: f32, eta: f32) -> f32 {
    let cos = min(max(cos, 0.0), 1.0);
    let k = 1.0 - (1.0 - cos * cos) / (eta * eta);
    if k <= 0.0 {
        return 1.0;
    }
    let out = k.sqrt();
    let s = (cos - eta * out) / (cos + eta * out);
    let p = (eta * cos - out) / (eta * cos + out);
    min(0.5 * (s * s + p * p), 1.0)
}

/// Average of [fresnel_dielectric] over a cosine-weighted hemisphere, fitted by Kulla and
/// Conty (2017).
fn fresnel_average(eta: f32) -> f32 {
    if eta >= 1.0 {
        (eta - 1.0) / (4.08567 + 1.00071 * eta)
    } else {
        0.997_118 + eta * (0.1014 - eta * (0.965_241 + eta * 0.130_607))
    }
}

/// GGX with anisotropic alphas, in the frame where the surface normal is +Z.
pub(super) mod microfacet {
    use super::*;

    /// The normal distribution.
    #[inline]
    pub(crate) fn distribution(h: Vec3, alpha: Vec2) -> f32 {
        let (x, y) = (h.x / alpha.x, h.y / alpha.y);
        let k = x * x + y * y + h.z * h.z;
        1.0 / (PI * alpha.x * alpha.y * k * k)
    }

    /// `|cos θ| (1 + 2Λ)` of Smith's shadowing function.
    #[inline]
    pub(crate) fn stretched(w: Vec3, alpha: Vec2) -> f32 {
        let (x, y) = (w.x * alpha.x, w.y * alpha.y);
        (x * x + y * y + w.z * w.z).sqrt()
    }

    /// Height-correlated `G2 / (4 |cos θo cos θi|)` of Heitz (2014), in one term, so the
    /// cosines are not divided out again.
    #[inline]
    pub(crate) fn visibility(wo: Vec3, wi: Vec3, alpha: Vec2) -> f32 {
        0.5 / (wi.z.abs() * stretched(wo, alpha) + wo.z.abs() * stretched(wi, alpha))
    }

    /// `G2 / G1(wo)`, the weight of a sampled visible normal.
    #[inline]
    pub(crate) fn shadowed_share(wo: Vec3, wi: Vec3, alpha: Vec2) -> f32 {
        let (o, i) = (wo.z.abs(), wi.z.abs());
        i * (o + stretched(wo, alpha)) / (i * stretched(wo, alpha) + o * stretched(wi, alpha))
    }

    /// A normal visible from `wo` above the surface, after Dupuy and Benyoub (2023).
    #[inline]
    pub(crate) fn sample_visible(wo: Vec3, alpha: Vec2, u1: f32, u2: f32) -> Vec3 {
        let v = Vec3::new(wo.x * alpha.x, wo.y * alpha.y, wo.z).normalize_or(Vec3::Z);
        let phi = 2.0 * PI * u1;
        let z = (1.0 - u2) * (1.0 + v.z) - v.z;
        let s = max(1.0 - z * z, 0.0).sqrt();
        let h = Vec3::new(s * cos(phi), s * sin(phi), z) + v;
        Vec3::new(h.x * alpha.x, h.y * alpha.y, max(h.z, 0.0)).normalize_or(Vec3::Z)
    }

    /// The direction of travel beyond the facet `h`, pointing away from it. `None` on total
    /// internal reflection.
    #[inline]
    pub(crate) fn refract(wo: Vec3, h: Vec3, eta: f32) -> Option<Vec3> {
        let cos_in = wo.dot(h);
        let k = 1.0 - (1.0 - cos_in * cos_in) / (eta * eta);
        (k > 0.0).then(|| h * (cos_in / eta - k.sqrt()) - wo / eta)
    }

    /// Density of the direction that mirrors `wo` about a visible normal. It covers the
    /// whole sphere, including directions below the surface.
    #[inline]
    pub(crate) fn reflected_density(wo: Vec3, wi: Vec3, alpha: Vec2) -> f32 {
        // wo · h is half of |wo + wi|, never negative, so only the side of h matters. A test
        // of wo · h would see the rounding of a grazing forward reflection.
        let h = (wo + wi).normalize_or_zero();
        if h.z <= 0.0 {
            return 0.0;
        }
        distribution(h, alpha) / (2.0 * (wo.z + stretched(wo, alpha)))
    }
}

/// The facet that refracts `wo` into `wi`, the density of `wi` per unit transmittance and
/// the cosine of `wo` on the facet. `None` if no visible facet does.
fn refracted(wo: Vec3, wi: Vec3, alpha: Vec2, eta: f32) -> Option<(f32, f32, f32)> {
    let h = (wi * eta + wo).normalize_or_zero();
    let h = if h.z < 0.0 { -h } else { h };
    let (o, i) = (wo.dot(h), wi.dot(h));
    if !(h.z > 0.0 && o > 0.0 && i < 0.0) {
        return None;
    }
    let denominator = i + o / eta;
    let jacobian = -i / (denominator * denominator);
    let visible =
        microfacet::distribution(h, alpha) * 2.0 * o / (wo.z + microfacet::stretched(wo, alpha));
    let density = visible * jacobian;
    density.is_finite().then_some((density, o, -i))
}

/// The transmitting part of the base.
#[derive(Clone, Copy)]
enum Transmitting {
    /// A sheet that lets light through without bending it.
    Thin { average: f32 },
    /// A boundary of a solid. `near` is the side of `wo` and `far` the other one.
    Solid {
        eta: f32,
        alpha: f32,
        near: Glass,
        far: Glass,
        /// Cosine-weighted averages of the missing albedo of both sides.
        missing: (f32, f32),
        /// Share of the multiply scattered light from `wo` that stays on its side.
        mirrored: f32,
    },
}

/// A BSDF prepared for one normal and one `wo`, in the frame where +Z is the side of `wo`.
struct Surface {
    tangent: Vec3,
    bitangent: Vec3,
    normal: Vec3,
    /// -1 if `wo` is behind the normal.
    side: f32,
    thin_walled: bool,
    wo: Vec3,

    base_color: Vec3,
    diffuse_roughness: f32,
    alpha: Vec2,
    albedo: Reflective,
    /// Cosine-weighted average of the missing albedo of the base.
    missing: f32,

    /// Shares of the base. All are 0 where the lobes are hidden.
    metal: f32,
    opaque: f32,
    clear: f32,

    f0: f32,
    f90: f32,
    fresnel_ms: f32,
    metal_ms: Vec3,
    /// `1 - ` average albedo of the dielectric highlight.
    diffuse_norm: f32,

    coat: Option<Coat>,
    sheen: Option<Fibres>,
    transmitting: Option<Transmitting>,
    /// Probabilities of the sampling lobes, see [Lobe]. All are 0 for a black surface.
    probabilities: [f32; 6],
    front: bool,
}

#[derive(Clone, Copy)]
struct Coat {
    weight: f32,
    alpha: f32,
    albedo: Reflective,
    f0: f32,
    f90: f32,
    fresnel_ms: f32,
    missing: f32,
}

#[derive(Clone, Copy)]
struct Fibres {
    color: Vec3,
    strength: f32,
    alpha: f32,
    albedo: Sheen,
}

#[derive(Clone, Copy)]
enum Lobe {
    CoatHighlight,
    Sheen,
    Highlight,
    Cosine,
    Transmitting,
    TransmittingCosine,
}

const LOBES: [Lobe; 6] = [
    Lobe::CoatHighlight,
    Lobe::Sheen,
    Lobe::Highlight,
    Lobe::Cosine,
    Lobe::Transmitting,
    Lobe::TransmittingCosine,
];

/// Fresnel reflectance of Kulla and Conty for light that bounced more than once, from the
/// average reflectance of one bounce and the average albedo.
fn bounced_fresnel(reflectance: f32, albedo: f32) -> f32 {
    let rest = 1.0 - reflectance * (1.0 - albedo);
    if rest > 0.0 {
        min(reflectance * reflectance * albedo / rest, 1.0)
    } else {
        0.0
    }
}

/// Albedo of a dielectric highlight with multiple scattering.
#[inline]
fn highlight_albedo([e, ec]: [f32; 2], f0: f32, f90: f32, fresnel_ms: f32) -> f32 {
    min(f0 * e + (f90 - f0) * ec + fresnel_ms * (1.0 - e), 1.0)
}

/// The average missing albedo, at least [MISSING_FLOOR].
///
/// A smooth surface misses light only at grazing angles, so its average is nearly 0 and a
/// lobe divided by it would be a rare spike for the sampler. The floor only dims that lobe,
/// by at most the little that is missing.
#[inline]
fn missing_average(albedo: f32) -> f32 {
    max(1.0 - albedo, MISSING_FLOOR)
}

/// `missing(wo) * missing(wi) / (π average)`, the lobe of Kulla and Conty.
#[inline]
fn bounced(missing_o: f32, missing_i: f32, average: f32) -> f32 {
    missing_o * missing_i / (PI * average)
}

/// Energy-preserving Oren-Nayar reflection of Portsmouth, Kutz and Hill (2024), in 1/sr.
fn oren_nayar(albedo: Vec3, roughness: f32, wo: Vec3, wi: Vec3) -> Vec3 {
    const A: f32 = 0.5 - 2.0 / (3.0 * PI);
    const B: f32 = 2.0 / 3.0 - 28.0 / (15.0 * PI);
    let scale = 1.0 / (1.0 + A * roughness);
    let s = wo.dot(wi) - wo.z * wi.z;
    let s = if s > 0.0 { s / max(wo.z, wi.z) } else { s };
    let single = albedo * (scale * (1.0 + roughness * s) / PI);
    // Directional albedo of the rough lobe, from the fit of the same paper.
    let directional = |mu: f32| {
        let m = 1.0 - mu;
        let g = m * (0.057_108_53 + m * (0.491_881_87 + m * (-0.332_181_45 + m * 0.071_442_99)));
        (1.0 + roughness * g) * scale
    };
    let average = scale * (1.0 + B * roughness);
    let ms = albedo * albedo * average / (Vec3::ONE - albedo * max(1.0 - average, 0.0));
    let missing = max(1.0 - directional(wo.z), 0.0) * max(1.0 - directional(wi.z), 0.0);
    single + ms * (missing / (PI * max(1.0 - average, 1e-7)))
}

impl Surface {
    fn new(bsdf: &Bsdf, normal: Vec3, wo: Vec3) -> Option<Self> {
        let d = Bsdf::default();
        let normal = normal.normalize_or_zero();
        let wo = wo.normalize_or_zero();
        if normal == Vec3::ZERO || wo == Vec3::ZERO {
            return None;
        }

        // A tangent frame of the normal (Duff et al. 2017), for tangents that give none.
        let sign = 1.0_f32.copysign(normal.z);
        let a = -1.0 / (sign + normal.z);
        let fallback = Vec3::new(
            1.0 + sign * normal.x * normal.x * a,
            sign * normal.x * normal.y * a,
            -sign * normal.x,
        );
        let given = bsdf.tangent.normalize_or_zero();
        let projected = given - normal * normal.dot(given);
        let mut tangent = if projected.length_squared() > 1e-8 {
            projected.normalize_or(fallback)
        } else {
            fallback
        };
        let mut bitangent = normal.cross(tangent);
        let anisotropy = clamped(bsdf.anisotropy, -1.0, 1.0, d.anisotropy);
        if anisotropy < 0.0 {
            // A quarter turn, so that the larger alpha is always along x.
            (tangent, bitangent) = (bitangent, -tangent);
        }

        let z = wo.dot(normal);
        let side = if z < 0.0 { -1.0 } else { 1.0 };
        let wo = Vec3::new(wo.dot(tangent), wo.dot(bitangent), z * side);
        if wo.z <= GRAZING {
            return None;
        }
        let front = side > 0.0 || bsdf.thin_walled;

        let alpha = alpha_of(clamped(bsdf.roughness, 0.0, 1.0, d.roughness));
        let (alphas, albedo) = if anisotropy == 0.0 {
            (Vec2::splat(alpha), Reflective::isotropic(alpha))
        } else {
            let k = (1.0 - 0.9 * anisotropy.abs()).sqrt();
            (
                Vec2::new(alpha / k, alpha * k),
                Reflective::anisotropic(alpha, k),
            )
        };
        let average = albedo.average();
        let missing = missing_average(average[0]);

        let base_color = color(bsdf.base_color, 1.0);
        let metallic = clamped(bsdf.metallic, 0.0, 1.0, d.metallic);
        let transmission = clamped(bsdf.transmission, 0.0, 1.0, d.transmission);
        let ior = clamped(bsdf.ior, 1.0, 3.0, d.ior);
        let f0 = f0_of(ior);
        // An index of 1 is no interface, so it reflects nothing even at grazing angles.
        let f90 = min(50.0 * f0, 1.0);
        let fresnel_ms = bounced_fresnel(f0 + (f90 - f0) / 21.0, average[0]);
        let ms = |f: f32| bounced_fresnel(f + (1.0 - f) / 21.0, average[0]);
        let metal_ms = Vec3::new(ms(base_color.x), ms(base_color.y), ms(base_color.z));
        let diffuse_norm = 1.0 - highlight_albedo(average, f0, f90, fresnel_ms);

        let clearcoat = clamped(bsdf.clearcoat, 0.0, 1.0, d.clearcoat);
        let coat = (clearcoat > 0.0).then(|| {
            let roughness = clamped(bsdf.clearcoat_roughness, 0.0, 1.0, d.clearcoat_roughness);
            let alpha = alpha_of(roughness);
            let albedo = Reflective::isotropic(alpha);
            let average = albedo.average();
            let f0 = f0_of(clamped(bsdf.clearcoat_ior, 1.0, 3.0, d.clearcoat_ior));
            let f90 = min(50.0 * f0, 1.0);
            Coat {
                weight: clearcoat,
                alpha,
                albedo,
                f0,
                f90,
                fresnel_ms: bounced_fresnel(f0 + (f90 - f0) / 21.0, average[0]),
                missing: missing_average(average[0]),
            }
        });

        let sheen_color = color(bsdf.sheen_color, 0.0);
        let strength = max(max(sheen_color.x, sheen_color.y), sheen_color.z);
        let sheen = (strength > 0.0).then(|| {
            let alpha = clamped(bsdf.sheen_roughness, SHEEN_MIN, 1.0, d.sheen_roughness);
            Fibres {
                color: sheen_color,
                strength,
                alpha,
                albedo: Sheen::new(alpha),
            }
        });

        let clear = (1.0 - metallic) * transmission;
        let transmitting = (clear > 0.0).then(|| {
            let eta = min(max(ior, ETA_MIN), ETA_MAX);
            if bsdf.thin_walled {
                let f = fresnel_average(eta);
                Transmitting::Thin {
                    average: 2.0 * f / (1.0 + f),
                }
            } else {
                let eta = if side > 0.0 { eta } else { 1.0 / eta };
                // Refraction has no anisotropic table, so it uses the plain roughness.
                let near = Glass::new(alpha, eta);
                let far = Glass::new(alpha, 1.0 / eta);
                let missing = (
                    missing_average(near.average()),
                    missing_average(far.average()),
                );
                // Crossing flux of multiply scattered light, the same seen from either side
                // up to the factor eta² of reciprocity.
                let crossing = min(
                    (1.0 - fresnel_average(eta)) * missing.0,
                    (1.0 - fresnel_average(1.0 / eta)) * missing.1 * eta * eta,
                );
                let mirrored = max(1.0 - crossing / missing.0, 0.0);
                Transmitting::Solid {
                    eta,
                    alpha,
                    near,
                    far,
                    missing,
                    mirrored,
                }
            }
        });

        let shown = f32::from(u8::from(front));
        let mut surface = Self {
            tangent,
            bitangent,
            normal,
            side,
            thin_walled: bsdf.thin_walled,
            wo,
            base_color,
            diffuse_roughness: clamped(bsdf.diffuse_roughness, 0.0, 1.0, d.diffuse_roughness),
            alpha: alphas,
            albedo,
            missing,
            metal: metallic * shown,
            opaque: (1.0 - metallic) * (1.0 - transmission) * shown,
            clear,
            f0,
            f90,
            fresnel_ms,
            metal_ms,
            diffuse_norm,
            coat,
            sheen,
            transmitting,
            probabilities: [0.0; 6],
            front,
        };
        surface.probabilities = surface.lobe_probabilities();
        surface
            .probabilities
            .iter()
            .any(|&p| p > 0.0)
            .then_some(surface)
    }

    /// `wi` in the frame of the surface: tangent, bitangent and the normal on the side of
    /// `wo`. `None` for a direction that is zero, not finite or within [GRAZING] of the
    /// surface plane.
    fn local(&self, wi: Vec3) -> Option<Vec3> {
        let wi = wi.normalize_or_zero();
        let local = Vec3::new(
            wi.dot(self.tangent),
            wi.dot(self.bitangent),
            wi.dot(self.normal) * self.side,
        );
        (local.z.abs() > GRAZING).then_some(local)
    }

    fn world(&self, w: Vec3) -> Vec3 {
        self.tangent * w.x + self.bitangent * w.y + self.normal * (w.z * self.side)
    }

    /// Share of the light that the coat keeps for itself, seen along `w`.
    fn coated(&self, w: Vec3) -> f32 {
        match &self.coat {
            Some(c) => c.weight * highlight_albedo(c.albedo.at(w), c.f0, c.f90, c.fresnel_ms),
            None => 0.0,
        }
    }

    fn fibred(&self, w: Vec3) -> f32 {
        match &self.sheen {
            Some(s) => s.strength * min(s.albedo.at(w.z), 1.0),
            None => 0.0,
        }
    }

    /// Albedo of the highlight of the opaque dielectric.
    fn polished(&self, albedo: [f32; 2]) -> f32 {
        highlight_albedo(albedo, self.f0, self.f90, self.fresnel_ms)
    }

    fn lobe_probabilities(&self) -> [f32; 6] {
        let wo = self.wo;
        let albedo = self.albedo.at(wo);
        let missing = max(1.0 - albedo[0], 0.0);
        let coat = if self.front { self.coated(wo) } else { 0.0 };
        let below_coat = 1.0 - coat;
        let sheen = if self.front { self.fibred(wo) } else { 0.0 };
        let base = below_coat * (1.0 - sheen);

        let metal_albedo = self.base_color * albedo[0] + (Vec3::ONE - self.base_color) * albedo[1];
        let polished = self.polished(albedo);
        // The floors keep every lobe reachable where an estimate of its albedo is 0.
        let highlight =
            base * (self.metal * max(mean(metal_albedo), 0.05) + self.opaque * max(polished, 0.05));
        // Light scattered more than once is brightest at grazing angles, even where little is
        // missing towards `wo`. The floors keep the weights of such samples small.
        let cosine = base
            * (self.metal * max(mean(self.metal_ms) * missing, 0.02)
                + self.opaque
                    * (max(mean(self.base_color) * (1.0 - polished), 0.02)
                        + self.fresnel_ms * missing));

        let (single, multiple) = match &self.transmitting {
            Some(t) => {
                let e = match t {
                    Transmitting::Thin { .. } => albedo[0],
                    Transmitting::Solid { near, .. } => near.at(wo.z),
                };
                let weight = base * self.clear;
                (weight * max(e, 0.05), weight * max(1.0 - e, 0.02))
            }
            None => (0.0, 0.0),
        };

        let mut p = [
            coat,
            below_coat * sheen,
            highlight,
            cosine,
            single,
            multiple,
        ];
        let sum: f32 = p.iter().sum();
        if sum > 0.0 {
            p.iter_mut().for_each(|x| *x /= sum);
        } else {
            p = [0.0; 6];
        }
        p
    }

    /// The BSDF of the unit `wi` in the local frame.
    fn value(&self, wi: Vec3) -> Vec3 {
        let wo = self.wo;
        let up = wi.z > 0.0;
        let visible = up && self.front;
        // The coat and the sheen lie on the outer face, so only a direction outside passes
        // them. Inside a solid nothing is taken away, because nothing is reflected there.
        let outside = self.thin_walled || up == (self.side > 0.0);
        let passes = |w: Vec3, outer: bool, share: fn(&Self, Vec3) -> f32| {
            if outer {
                1.0 - share(self, w)
            } else {
                1.0
            }
        };
        let cover = passes(wo, self.front, Self::coated) * passes(wi, outside, Self::coated);
        let fibres = passes(wo, self.front, Self::fibred) * passes(wi, outside, Self::fibred);

        let mut base = Vec3::ZERO;
        if visible && (self.metal > 0.0 || self.opaque > 0.0) {
            let h = (wo + wi).normalize_or_zero();
            let cos_h = min(max(wo.dot(h), 0.0), 1.0);
            let lobe = microfacet::distribution(h, self.alpha)
                * microfacet::visibility(wo, wi, self.alpha);
            let schlick = pow5(1.0 - cos_h);
            let (albedo_o, albedo_i) = (self.albedo.at(wo), self.albedo.at(wi));
            let multiple = bounced(
                max(1.0 - albedo_o[0], 0.0),
                max(1.0 - albedo_i[0], 0.0),
                self.missing,
            );
            if self.metal > 0.0 {
                let f = self.base_color + (Vec3::ONE - self.base_color) * schlick;
                base += (f * lobe + self.metal_ms * multiple) * self.metal;
            }
            if self.opaque > 0.0 {
                let f = self.f0 + (self.f90 - self.f0) * schlick;
                let highlight = f * lobe + self.fresnel_ms * multiple;
                // What the highlight does not return, on the way in and on the way out.
                let passed = (1.0 - self.polished(albedo_o)) * (1.0 - self.polished(albedo_i));
                let flat = if self.diffuse_norm > 1e-6 {
                    self.base_color * (passed / (PI * self.diffuse_norm))
                } else {
                    Vec3::ZERO
                };
                let r = self.diffuse_roughness;
                // The normalisation is exact only for a lobe without a preferred direction,
                // so the rough lobe goes without it.
                let diffuse = if r > 0.0 {
                    flat * (1.0 - r) + oren_nayar(self.base_color, r, wo, wi) * (passed * r)
                } else {
                    flat
                };
                base += (diffuse + Vec3::splat(highlight)) * self.opaque;
            }
        }
        base += self.transmitted(wi);

        let mut below_coat = base * fibres;
        if let (true, Some(s)) = (visible, &self.sheen) {
            let excess = max(max(s.albedo.at(wo.z), s.albedo.at(wi.z)), 1.0);
            below_coat += s.color * (tables::charlie(wo, wi, s.alpha) / excess);
        }
        let mut value = below_coat * cover;
        if let (true, Some(c)) = (visible, &self.coat) {
            let alpha = Vec2::splat(c.alpha);
            let h = (wo + wi).normalize_or_zero();
            let cos_h = min(max(wo.dot(h), 0.0), 1.0);
            let f = c.f0 + (c.f90 - c.f0) * pow5(1.0 - cos_h);
            let multiple = bounced(
                max(1.0 - c.albedo.at(wo)[0], 0.0),
                max(1.0 - c.albedo.at(wi)[0], 0.0),
                c.missing,
            );
            let lobe = microfacet::distribution(h, alpha) * microfacet::visibility(wo, wi, alpha);
            value += Vec3::splat(c.weight * (f * lobe + c.fresnel_ms * multiple));
        }
        value
    }

    /// The transmitting part of the base, reflection and transmission.
    fn transmitted(&self, wi: Vec3) -> Vec3 {
        let wo = self.wo;
        let up = wi.z > 0.0;
        let value = match &self.transmitting {
            None => return Vec3::ZERO,
            Some(Transmitting::Thin { average }) => {
                // A sheet transmits into the mirror image of what it would reflect.
                let mirrored = Vec3::new(wi.x, wi.y, wi.z.abs());
                let h = (wo + mirrored).normalize_or_zero();
                let f = self.sheet_fresnel(wo.dot(h));
                let lobe = microfacet::distribution(h, self.alpha)
                    * microfacet::visibility(wo, mirrored, self.alpha);
                let multiple = bounced(
                    max(1.0 - self.albedo.at(wo)[0], 0.0),
                    max(1.0 - self.albedo.at(mirrored)[0], 0.0),
                    self.missing,
                );
                if up {
                    Vec3::splat(f * lobe + average * multiple)
                } else {
                    self.base_color * ((1.0 - f) * lobe + (1.0 - average) * multiple)
                }
            }
            Some(Transmitting::Solid {
                eta,
                alpha,
                near,
                far,
                missing,
                mirrored,
            }) => {
                let alpha = Vec2::splat(*alpha);
                let missing_o = max(1.0 - near.at(wo.z), 0.0);
                if up {
                    let h = (wo + wi).normalize_or_zero();
                    let f = fresnel_dielectric(wo.dot(h), *eta);
                    let lobe =
                        microfacet::distribution(h, alpha) * microfacet::visibility(wo, wi, alpha);
                    let multiple = bounced(missing_o, max(1.0 - near.at(wi.z), 0.0), missing.0);
                    Vec3::splat(f * lobe + mirrored * multiple)
                } else {
                    let single = match refracted(wo, wi, alpha, *eta) {
                        Some((_, o, i)) => {
                            let h = (wi * *eta + wo).normalize_or_zero();
                            let h = if h.z < 0.0 { -h } else { h };
                            let denominator = -i + o / eta;
                            let g = 4.0 * wo.z * wi.z.abs() * microfacet::visibility(wo, wi, alpha);
                            microfacet::distribution(h, alpha)
                                * (1.0 - fresnel_dielectric(o, *eta))
                                * g
                                * (i * o)
                                / (wo.z * wi.z.abs() * denominator * denominator)
                        }
                        None => 0.0,
                    };
                    let multiple = bounced(missing_o, max(1.0 - far.at(wi.z), 0.0), missing.1);
                    // Radiance changes by the squared index on the way through.
                    self.base_color * ((single + (1.0 - mirrored) * multiple) / (eta * eta))
                }
            }
        };
        value * self.clear
    }

    /// Reflectance of a thin sheet with all reflections between its two faces.
    fn sheet_fresnel(&self, cos: f32) -> f32 {
        // f0 of the opaque base is the same interface, but the sheet keeps the index away
        // from 1, as a solid does.
        let root = self.f0.sqrt();
        let eta = min(max((1.0 + root) / (1.0 - root), ETA_MIN), ETA_MAX);
        let f = fresnel_dielectric(cos, eta);
        2.0 * f / (1.0 + f)
    }

    /// Density of the unit `wi` in the local frame.
    fn density(&self, wi: Vec3) -> f32 {
        let wo = self.wo;
        let cosine = wi.z.abs() / PI;
        let up = wi.z > 0.0;
        let mut total = 0.0;
        for (lobe, &p) in LOBES.iter().zip(&self.probabilities) {
            if p == 0.0 {
                continue;
            }
            let density = match (lobe, &self.coat, &self.transmitting) {
                (Lobe::CoatHighlight, Some(c), _) => {
                    microfacet::reflected_density(wo, wi, Vec2::splat(c.alpha))
                }
                (Lobe::Sheen, ..) if up => 1.0 / (2.0 * PI),
                (Lobe::Highlight, ..) => microfacet::reflected_density(wo, wi, self.alpha),
                (Lobe::Cosine, ..) if up => cosine,
                (Lobe::Transmitting, _, Some(Transmitting::Thin { .. })) => {
                    let mirrored = Vec3::new(wi.x, wi.y, -wi.z);
                    let share = |w: Vec3| self.sheet_fresnel(wo.dot((wo + w).normalize_or_zero()));
                    share(wi) * microfacet::reflected_density(wo, wi, self.alpha)
                        + (1.0 - share(mirrored))
                            * microfacet::reflected_density(wo, mirrored, self.alpha)
                }
                (Lobe::Transmitting, _, Some(Transmitting::Solid { eta, alpha, .. })) => {
                    let alpha = Vec2::splat(*alpha);
                    let h = (wo + wi).normalize_or_zero();
                    let mirror = fresnel_dielectric(wo.dot(h), *eta)
                        * microfacet::reflected_density(wo, wi, alpha);
                    let through = match refracted(wo, wi, alpha, *eta) {
                        Some((density, o, _)) => density * (1.0 - fresnel_dielectric(o, *eta)),
                        None => 0.0,
                    };
                    mirror + through
                }
                (Lobe::TransmittingCosine, _, Some(t)) => {
                    let mirrored = match t {
                        Transmitting::Thin { average } => *average,
                        Transmitting::Solid { mirrored, .. } => *mirrored,
                    };
                    cosine * if up { mirrored } else { 1.0 - mirrored }
                }
                _ => 0.0,
            };
            total += p * density;
        }
        total
    }

    /// A direction in the local frame.
    fn draw(&self, u_lobe: f32, u1: f32, u2: f32) -> Option<Vec3> {
        let wo = self.wo;
        let mut start = 0.0;
        let mut chosen = None;
        for (lobe, &p) in LOBES.iter().zip(&self.probabilities) {
            if p > 0.0 {
                // The part of u_lobe that is left picks between reflection and transmission.
                chosen = Some((*lobe, min(max((u_lobe - start) / p, 0.0), 1.0)));
                if u_lobe < start + p {
                    break;
                }
                start += p;
            }
        }
        let (lobe, rest) = chosen?;

        let mirror = |h: Vec3| h * (2.0 * wo.dot(h)) - wo;
        let disc = |z: f32, radius: f32| {
            let phi = 2.0 * PI * u2;
            Vec3::new(radius * cos(phi), radius * sin(phi), z)
        };
        let cosine = || disc(max(1.0 - u1, 0.0).sqrt(), u1.sqrt());
        Some(match lobe {
            Lobe::CoatHighlight => {
                let alpha = Vec2::splat(self.coat.as_ref()?.alpha);
                mirror(microfacet::sample_visible(wo, alpha, u1, u2))
            }
            Lobe::Sheen => disc(u1, max(1.0 - u1 * u1, 0.0).sqrt()),
            Lobe::Highlight => mirror(microfacet::sample_visible(wo, self.alpha, u1, u2)),
            Lobe::Cosine => cosine(),
            Lobe::Transmitting => match self.transmitting.as_ref()? {
                Transmitting::Thin { .. } => {
                    let h = microfacet::sample_visible(wo, self.alpha, u1, u2);
                    let w = mirror(h);
                    if rest < self.sheet_fresnel(wo.dot(h)) {
                        w
                    } else {
                        Vec3::new(w.x, w.y, -w.z)
                    }
                }
                Transmitting::Solid { eta, alpha, .. } => {
                    let h = microfacet::sample_visible(wo, Vec2::splat(*alpha), u1, u2);
                    if rest < fresnel_dielectric(wo.dot(h), *eta) {
                        mirror(h)
                    } else {
                        microfacet::refract(wo, h, *eta)?
                    }
                }
            },
            Lobe::TransmittingCosine => {
                let mirrored = match self.transmitting.as_ref()? {
                    Transmitting::Thin { average } => *average,
                    Transmitting::Solid { mirrored, .. } => *mirrored,
                };
                let w = cosine();
                if rest < mirrored {
                    w
                } else {
                    Vec3::new(w.x, w.y, -w.z)
                }
            }
        })
    }
}
