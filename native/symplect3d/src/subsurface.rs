//! Light scattering below the surface of layered media such as skin.
//!
//! A medium is a stack of [Layer]s. [Skin] builds one from melanin, blood and epidermis
//! thickness. [Subsurface::new] solves the diffusion equation through the layers once and
//! keeps two small tables. Shading then costs a few table lookups per point:
//! [Subsurface::diffuse] softens the terminator by the curvature of the surface, and
//! [Subsurface::transmitted] lets the sun shine through thin parts such as ears.
//! All lengths are in m, so the scene must use the same unit.
//!
//! The solver works per spatial frequency, where each layer has a closed form. On a
//! sphere the frequencies are those of the spherical harmonics, so no scattering profile
//! has to be fitted, sampled or blurred. Nothing is random, and no pixel depends on its
//! neighbours, so the output bits do not depend on the thread count.

use glam::Vec3;

use crate::material::{LightingRig, Material};
use crate::math::portable::{exp_f64, exp_m1_f64, ln_f64};
use crate::math::pow5;

/// Fluence over outward flux below the surface, `2 (1 + r) / (1 - r)`. Here `r` = 0.4935 is
/// the internal reflection of diffuse light at a refractive index of 1.4.
const BOUNDARY: f64 = 5.897;

/// Highest spherical harmonic summed one by one. A closure stands in for the rest.
const DEGREE: usize = 128;

/// Table nodes over the sun cosine. Odd, so that one lies exactly on the terminator.
const COSINES: usize = 65;
/// Table nodes over curvature, half of them below [CURVATURE_SCALE] in 1/m.
const CURVATURES: usize = 33;
const CURVATURE_SCALE: f32 = 250.0;
/// Table nodes over thickness, half of them below [THICKNESS_SCALE] in m.
const THICKNESSES: usize = 129;
const THICKNESS_SCALE: f32 = 2e-3;

/// Light would travel only 1 nm between two events, far below its wavelength.
const MAX_COEFFICIENT: f64 = 1e9;

/// One layer of a scattering medium in SI units.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Layer {
    /// Thickness in m. The deepest layer of a stack always continues to infinity.
    pub thickness: f64,
    /// Absorption coefficient in 1/m.
    pub absorption: f64,
    /// Reduced scattering coefficient in 1/m, which accounts for forward scattering.
    pub scattering: f64,
}

/// Share of the incoming light that leaves the top of `layers`, for light that varies
/// along the surface with the spatial frequency `k` in 1/m. The light enters at the top,
/// or through the bottom if `backlit`. Air lies below a stack of finite thickness.
///
/// Going up through the stack, the flux at each interface is `source - admittance * fluence`.
/// Only decaying exponentials occur, so thick and strongly absorbing layers are safe.
fn exitance(layers: &[Layer], k: f64, backlit: bool) -> f64 {
    if k.is_infinite() {
        return 0.0;
    }
    let (mut admittance, mut source, mut beam) = (1.0 / BOUNDARY, 0.0, 1.0);
    for layer in layers.iter().rev() {
        let h = layer.thickness;
        // The beam fades at the rate `mu`, diffuse light at the rate `q`.
        let mu = layer.absorption + layer.scattering;
        let q = (3.0 * layer.absorption * mu + k * k).sqrt().max(1e-6 * mu);
        let g = q / (3.0 * mu);
        let echo = (g - admittance) / (g + admittance);
        let decay = exp_f64(-q * h);
        let fade = exp_f64(-mu * h);
        // Beam light scattered at a depth z reaches the face where the beam entered with
        // the weight exp(-q z), and the opposite face with exp(-q (h - z)).
        let gap = (mu - q).abs().max(1e-9 * mu);
        let near = -exp_m1_f64(-(mu + q) * h) / (mu + q);
        let far = exp_f64(-mu.min(q) * h) * -exp_m1_f64(-gap * h) / gap;
        let norm = 1.0 / (1.0 + echo * decay * decay);
        let carried = decay * (1.0 + echo) * source;
        source = norm
            * if backlit {
                carried + beam * layer.scattering * (far + echo * decay * near)
            } else {
                // Relative to the beam at the top of this layer.
                fade * carried + layer.scattering * (near + echo * decay * far)
            };
        beam *= fade;
        admittance = g * norm * (1.0 - echo * decay * decay);
    }
    let unscattered = if backlit { beam } else { 0.0 };
    source / (1.0 + BOUNDARY * admittance) + unscattered
}

/// A symmetric slab of the given thickness, cut from the top of the stack and its mirror
/// image, like an ear with skin on both sides.
fn slab(stack: &[Layer], thickness: f64) -> Vec<Layer> {
    let mut rest = 0.5 * thickness;
    let half: Vec<_> = stack
        .iter()
        .map(|layer| {
            let thickness = layer.thickness.min(rest);
            rest -= thickness;
            Layer {
                thickness,
                ..*layer
            }
        })
        .collect();
    half.iter().chain(half.iter().rev()).copied().collect()
}

/// Terms of `max(0, x)` as a series of Legendre polynomials.
fn clamped_cosine_terms(x: f64) -> [f64; DEGREE + 1] {
    let mut terms = [0.0; DEGREE + 1];
    // The polynomials of degree l and l + 1, and l! / (2^l (l/2)!^2) for even l.
    let (mut p, mut next) = (1.0, x);
    let mut central = 1.0;
    for (l, term) in terms.iter_mut().enumerate() {
        let n = l as f64;
        if l == 1 {
            *term = 0.5 * p;
        } else if l % 2 == 0 {
            let sign = if l % 4 == 0 { -1.0 } else { 1.0 };
            *term = p * sign * central * (n + 0.5) / ((n + 2.0) * (n - 1.0));
            central *= (n + 1.0) / (n + 2.0);
        }
        let after = ((2.0 * n + 3.0) * x * next - (n + 1.0) * p) / (n + 2.0);
        (p, next) = (next, after);
    }
    terms
}

/// Position of `x` in a table whose nodes cover zero to infinity, half of them below `scale`.
#[inline]
fn compress(x: f32, scale: f32, nodes: usize) -> f32 {
    (1.0 - 1.0 / (1.0 + x.abs() / scale)) * (nodes - 1) as f32
}

/// Value at a node of such a table. The last node lies at infinity.
fn expand(node: usize, scale: f32, nodes: usize) -> f64 {
    f64::from(scale) * node as f64 / (nodes - 1 - node) as f64
}

/// Lower node and the fraction towards the next one.
#[inline]
fn split(position: f32, nodes: usize) -> (usize, f32) {
    let node = (position as usize).min(nodes - 2);
    (node, position - node as f32)
}

/// Precomputed light transport of a layered medium for the three RGB channels.
///
/// ```
/// use symplect3d::subsurface::{Layer, Skin, Subsurface};
///
/// let skin = Skin::LIGHT.subsurface()?;
/// // Red light travels farther, so it leaks past the terminator of a fingertip.
/// let leak = skin.diffuse(-0.1, 1.0 / 0.008);
/// assert!(leak.x > 3.0 * leak.z);
///
/// // Any other medium works too. Give each channel one or more stacks to average.
/// let wax = |absorption| [[Layer { thickness: 1.0, absorption, scattering: 2000.0 }]];
/// let candle = Subsurface::new([&wax(2.0), &wax(8.0), &wax(40.0)])?;
/// assert!(candle.albedo().x > candle.albedo().z);
/// # Ok::<(), &'static str>(())
/// ```
#[derive(Debug, Clone)]
pub struct Subsurface {
    /// Rows of [COSINES] nodes, one row per curvature.
    diffuse: Vec<Vec3>,
    transmitted: Vec<Vec3>,
}

impl Subsurface {
    /// Solves the light transport of a medium. Each channel averages one or more stacks,
    /// for example one per wavelength. Layers run from the surface down.
    ///
    /// Diffusion holds where scattering clearly outweighs absorption. The reflectance of
    /// [Skin::LIGHT] came out 4–9% above a random walk through the same layers.
    pub fn new<S: AsRef<[Layer]>>(channels: [&[S]; 3]) -> Result<Self, &'static str> {
        let mut stacks: [Vec<Vec<Layer>>; 3] = Default::default();
        for (stacks, channel) in stacks.iter_mut().zip(channels) {
            for stack in channel {
                let mut stack = stack.as_ref().to_vec();
                let valid = |l: &Layer| {
                    l.thickness >= 0.0
                        && l.absorption >= 0.0
                        && l.scattering > 0.0
                        && l.absorption + l.scattering <= MAX_COEFFICIENT
                };
                if !stack.iter().all(valid) {
                    return Err(
                        "layers need positive scattering, no negative values and at most 1e9 per m",
                    );
                }
                let Some(deepest) = stack.last_mut() else {
                    return Err("every stack needs at least one layer");
                };
                deepest.thickness = f64::INFINITY;
                stacks.push(stack);
            }
            if stacks.is_empty() {
                return Err("every channel needs at least one stack");
            }
        }
        // Average any property of a stack over the wavelengths of each channel.
        let rgb = |property: &dyn Fn(&[Layer]) -> f64| {
            let mean = |stacks: &Vec<Vec<Layer>>| {
                stacks.iter().map(|s| property(s)).sum::<f64>() / stacks.len() as f64
            };
            Vec3::from_array([0, 1, 2].map(|c| mean(&stacks[c]) as f32))
        };

        let cosine = |i: usize| i as f64 / ((COSINES - 1) / 2) as f64 - 1.0;
        let terms: Vec<_> = (0..COSINES)
            .map(|i| clamped_cosine_terms(cosine(i)))
            .collect();
        let mut diffuse = Vec::with_capacity(COSINES * CURVATURES);
        for node in 0..CURVATURES {
            let curvature = expand(node, CURVATURE_SCALE, CURVATURES);
            // The harmonic of degree l varies along a sphere like a plane wave of this frequency.
            let response = |l: usize| {
                let k = if l == 0 {
                    0.0
                } else {
                    curvature * ((l * (l + 1)) as f64).sqrt()
                };
                rgb(&|stack| exitance(stack, k, false))
            };
            // Treat the terms beyond DEGREE as equally damped. They then add up to the
            // rest of max(0, x), which is exact for flat and for tightly curved surfaces.
            let tail = response(2 * DEGREE);
            // max(0, x) has no odd terms beyond the first.
            let damping: Vec<_> = (0..=DEGREE)
                .map(|l| {
                    if l > 1 && l % 2 == 1 {
                        Vec3::ZERO
                    } else {
                        response(l) - tail
                    }
                })
                .collect();
            diffuse.extend(terms.iter().enumerate().map(|(i, terms)| {
                let sum = terms
                    .iter()
                    .zip(&damping)
                    .map(|(&term, &damping)| damping * term as f32)
                    .sum::<Vec3>();
                (tail * cosine(i).max(0.0) as f32 + sum).max(Vec3::ZERO)
            }));
        }
        // Front and back exitance together must not exceed the light that came in.
        let limit = Vec3::ONE - rgb(&|stack| exitance(stack, 0.0, false));
        let transmitted = (0..THICKNESSES)
            .map(|node| {
                let thickness = expand(node, THICKNESS_SCALE, THICKNESSES);
                rgb(&|stack| exitance(&slab(stack, thickness), 0.0, true)).min(limit)
            })
            .collect();
        Ok(Self {
            diffuse,
            transmitted,
        })
    }

    /// Linear RGB share of uniform light that the flat medium returns.
    pub fn albedo(&self) -> Vec3 {
        self.diffuse[COSINES - 1]
    }

    /// Light leaving a point per unit of sunlight, for the cosine between the surface normal
    /// and the sun and for the mean curvature in 1/m. A flat surface returns the albedo
    /// times `max(0, cosine)`. On a curved one, light also leaks past the terminator.
    /// The sign of the curvature does not matter.
    #[inline]
    pub fn diffuse(&self, cosine: f32, curvature: f32) -> Vec3 {
        let x = (cosine.clamp(-1.0, 1.0) + 1.0) * ((COSINES - 1) / 2) as f32;
        let (column, along) = split(x, COSINES);
        let y = compress(curvature, CURVATURE_SCALE, CURVATURES);
        let (row, across) = split(y, CURVATURES);
        let at = |row: usize| {
            let i = row * COSINES + column;
            self.diffuse[i].lerp(self.diffuse[i + 1], along)
        };
        at(row).lerp(at(row + 1), across)
    }

    /// Share of the light falling on the far side that passes a body of this thickness in m.
    /// It is limited to the light that the front does not return, so thin sheets do not
    /// create energy. Use `f32::INFINITY` for an opaque body.
    #[inline]
    pub fn transmitted(&self, thickness: f32) -> Vec3 {
        let x = compress(thickness, THICKNESS_SCALE, THICKNESSES);
        let (node, along) = split(x, THICKNESSES);
        self.transmitted[node].lerp(self.transmitted[node + 1], along)
    }

    /// Radiance towards the viewer. This is the counterpart of [LightingRig::shade_beauty]
    /// for a translucent body under a glossy surface film.
    ///
    /// `point.shadow` also dims the light that passes the body from behind. Where the front
    /// lies in shadow and the far side in the sun, use [Self::shade_with_back_shadow].
    pub fn shade(&self, rig: &LightingRig, view_dir: Vec3, point: &TranslucentPoint) -> Vec3 {
        self.shade_with_back_shadow(rig, view_dir, point, None)
    }

    /// [Self::shade] with a sun visibility of its own for the far side. The light that passes
    /// the body enters there, so `Some(back_shadow)` dims it instead of `point.shadow`. The
    /// film and the light scattered back from the front keep `point.shadow`. `None` gives the
    /// bits of [Self::shade], which `Some(point.shadow)` matches only up to rounding.
    ///
    /// Ask for `back_shadow` where the light enters, `point.thickness` below the point along
    /// the inward normal, and about other bodies only, as for `shadow`. Nothing passes a body
    /// of infinite thickness, which has no such place, so give `None` there.
    ///
    /// ```
    /// use symplect3d::glam::Vec3;
    /// use symplect3d::material::LightingRig;
    /// use symplect3d::sdf::{path_inside, sd_sphere, soft_shadow, SdfSample};
    /// use symplect3d::subsurface::{Skin, TranslucentPoint};
    ///
    /// let skin = Skin::LIGHT.subsurface()?;
    /// // A low sun behind a slab of skin 2 mm thick.
    /// let rig = LightingRig {
    ///     sun_dir: Vec3::new(10.0, -1.0, 0.0).normalize(),
    ///     sun_color: Vec3::ONE,
    ///     sky_zenith: Vec3::ZERO,
    ///     sky_horizon: Vec3::ZERO,
    ///     ground_bounce: Vec3::ZERO,
    ///     fog_density: 0.0,
    /// };
    /// let slab = |p: Vec3| SdfSample::new(p.y.abs() - 1e-3, 1);
    /// // A bead in front of it hides the sun from the point, but not from the far side.
    /// let bead = |p: Vec3| SdfSample::new(sd_sphere(p - Vec3::new(8e-3, 3e-3, 0.0), 3e-3), 2);
    /// let sun = |from: Vec3| soft_shadow(from, rig.sun_dir, 1e-4, 0.1, 32.0, 128, bead);
    ///
    /// let (p, normal) = (Vec3::Y * 1e-3, Vec3::Y);
    /// let thickness = path_inside(p, -normal, 0.05, 1e-4, slab);
    /// let point = TranslucentPoint {
    ///     normal,
    ///     curvature: 0.0,
    ///     thickness,
    ///     roughness: 0.4,
    ///     specular: 0.028,
    ///     shadow: sun(p),
    ///     ao: 1.0,
    /// };
    /// let back_shadow = sun(p - normal * thickness);
    /// assert!(point.shadow == 0.0 && back_shadow == 1.0);
    /// assert_eq!(skin.shade(&rig, normal, &point), Vec3::ZERO);
    /// let lit = skin.shade_with_back_shadow(&rig, normal, &point, Some(back_shadow));
    /// assert!(lit.x > 0.0);
    /// # Ok::<(), &'static str>(())
    /// ```
    pub fn shade_with_back_shadow(
        &self,
        rig: &LightingRig,
        view_dir: Vec3,
        point: &TranslucentPoint,
        back_shadow: Option<f32>,
    ) -> Vec3 {
        let n = point.normal.normalize_or(Vec3::Y);
        let v = view_dir.normalize_or_zero();
        let cosine = n.dot(rig.sun_dir.normalize_or_zero());
        // The film reflects like a black surface with the same gloss.
        let film = Material {
            albedo: Vec3::ZERO,
            roughness: point.roughness,
            metallic: 0.0,
            specular: point.specular,
        };
        let reflected = rig.shade_beauty(&film, n, v, point.shadow, point.ao);

        // The far side of a slab or a ball faces the opposite way.
        let through = self.transmitted(point.thickness) * (-cosine).max(0.0);
        let diffuse = self.diffuse(cosine, point.curvature);
        let leaving = match back_shadow {
            // One product, not two: the sum of two would change the last bits.
            None => (diffuse + through) * point.shadow,
            Some(back_shadow) => diffuse * point.shadow + through * back_shadow,
        };
        let grazing = pow5(1.0 - n.dot(v).clamp(0.0, 1.0));
        let escape = 1.0 - (point.specular + (1.0 - point.specular) * grazing);
        reflected
            + leaving * rig.sun_color * (escape / std::f32::consts::PI)
            + rig.ambient(self.albedo(), n, point.ao)
    }
}

/// Geometry and surface film at a shaded point of a translucent body.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct TranslucentPoint {
    pub normal: Vec3,
    /// Mean curvature in 1/m, for example from [crate::sdf::normal_and_curvature].
    pub curvature: f32,
    /// Thickness of the body below the point in m, for example from
    /// [crate::sdf::path_inside] along the inward normal. The path along the sun would be
    /// short near the terminator and count the light twice that leaks around the surface.
    /// `f32::INFINITY` disables transmission.
    pub thickness: f32,
    /// Roughness of the oily or wet film.
    pub roughness: f32,
    /// Reflectance of the film at normal incidence, 0.028 for skin.
    pub specular: f32,
    /// Sun visibility, from other bodies only. The body's own shadow is part of the
    /// scattering and would cut off the light behind the terminator.
    /// The far side can have its own value, see [Subsurface::shade_with_back_shadow].
    pub shadow: f32,
    /// Ambient occlusion.
    pub ao: f32,
}

/// Skin described by its pigments, in three layers: epidermis, a layer rich in small blood
/// vessels, and the deep dermis.
///
/// The optical formulas and melanin ranges come from S. L. Jacques, *Skin Optics* (1998), and
/// the hemoglobin spectra from S. Prahl's tables, both at omlc.org. Each RGB channel averages
/// three wavelengths, which is simpler than a full color-matching integral. The presets use
/// the middle of each published range. Their oxygenation of 75% is an assumption.
///
/// ```
/// use symplect3d::subsurface::Skin;
///
/// let blushing = Skin { plexus_blood: 0.10, ..Skin::LIGHT };
/// let (calm, blush) = (Skin::LIGHT.subsurface()?.albedo(), blushing.subsurface()?.albedo());
/// assert!(blush.y < 0.7 * calm.y && blush.x > 0.9 * calm.x);
/// # Ok::<(), &'static str>(())
/// ```
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Skin {
    /// Volume fraction of melanosomes in the epidermis. Typical values are 0.013–0.063 for
    /// light, 0.11–0.16 for moderately pigmented and 0.18–0.43 for dark skin.
    pub melanin: f32,
    /// Volume fraction of blood in the vessel layer just below the epidermis. It rises
    /// when skin blushes or warms up.
    pub plexus_blood: f32,
    /// Volume fraction of blood in the deep dermis.
    pub dermis_blood: f32,
    /// Share of the hemoglobin that carries oxygen.
    pub oxygenation: f32,
    /// Thickness of the epidermis in m.
    pub epidermis: f32,
}

/// A wavelength in nm with the molar extinction of oxygenated and deoxygenated hemoglobin
/// in 1/(cm M).
type Band = (f64, f64, f64);

/// Wavelengths averaged for the red, green and blue channels.
const BANDS: [[Band; 3]; 3] = [
    [
        (600.0, 3200.0, 14677.2),
        (620.0, 942.0, 6509.6),
        (640.0, 442.0, 4345.2),
    ],
    [
        (530.0, 39956.8, 39036.4),
        (550.0, 43016.0, 53412.0),
        (570.0, 44496.0, 45072.0),
    ],
    [
        (450.0, 62816.0, 103292.0),
        (460.0, 44480.0, 23388.8),
        (470.0, 33209.2, 16156.4),
    ],
];

impl Skin {
    /// Typical light skin.
    pub const LIGHT: Self = Self {
        melanin: 0.038,
        plexus_blood: 0.035,
        dermis_blood: 0.002,
        oxygenation: 0.75,
        epidermis: 60e-6,
    };
    /// Typical moderately pigmented skin.
    pub const MEDIUM: Self = Self {
        melanin: 0.135,
        ..Self::LIGHT
    };
    /// Typical dark skin.
    pub const DARK: Self = Self {
        melanin: 0.305,
        ..Self::LIGHT
    };

    fn layers(&self, (nm, oxygenated, deoxygenated): Band) -> [Layer; 3] {
        const PER_CM: f64 = 100.0;
        // Molar mass of hemoglobin 64500 g/mol, 150 g per liter of blood.
        let extinction = deoxygenated + (oxygenated - deoxygenated) * f64::from(self.oxygenation);
        let blood = std::f64::consts::LN_10 * extinction * 150.0 / 64500.0;
        let melanosome = 6.6e11 * exp_f64(-3.33 * ln_f64(nm));
        let bloodless = 0.244 + 85.3 * exp_f64(-(nm - 154.0) / 66.2);
        // Collagen fibers, plus structures far smaller than the wavelength.
        let square = nm * nm;
        let scattering = 2e5 / (nm * nm.sqrt()) + 2e12 / (square * square);
        let layer = |thickness: f32, share: f32, pigment: f64| Layer {
            thickness: f64::from(thickness),
            absorption: (bloodless + (pigment - bloodless) * f64::from(share)) * PER_CM,
            scattering: scattering * PER_CM,
        };
        [
            layer(self.epidermis, self.melanin, melanosome),
            // Small vessels are densest down to about 200 µm.
            layer(140e-6, self.plexus_blood, blood),
            layer(f32::INFINITY, self.dermis_blood, blood),
        ]
    }

    /// Solves the light transport of this skin.
    pub fn subsurface(&self) -> Result<Subsurface, &'static str> {
        let shares = [
            self.melanin,
            self.plexus_blood,
            self.dermis_blood,
            self.oxygenation,
        ];
        if !shares.iter().all(|share| (0.0..=1.0).contains(share)) {
            return Err("skin fractions must lie between 0 and 1");
        }
        if !self.epidermis.is_finite() || self.epidermis < 0.0 {
            return Err("epidermis thickness must be finite and nonnegative");
        }
        let [r, g, b] = BANDS.map(|channel| channel.map(|band| self.layers(band)));
        Subsurface::new([&r, &g, &b])
    }
}

#[cfg(test)]
mod tests {
    use glam::DVec3;

    use super::*;

    fn layer(thickness: f64, absorption: f64, scattering: f64) -> Layer {
        Layer {
            thickness,
            absorption,
            scattering,
        }
    }

    #[test]
    fn homogeneous_medium_matches_the_closed_form_however_it_is_split() {
        for (absorption, scattering) in [(1.0, 3000.0), (200.0, 2000.0), (900.0, 1500.0)] {
            let whole = [layer(f64::INFINITY, absorption, scattering)];
            // Total diffuse reflectance of a half space (Flock et al. 1989).
            let albedo = scattering / (absorption + scattering);
            let x = (3.0 * (1.0 - albedo)).sqrt();
            let expected = albedo / ((1.0 + x) * (1.0 + BOUNDARY / 3.0 * x));
            assert!((exitance(&whole, 0.0, false) - expected).abs() < 1e-12);

            let split = [30e-6, 0.0, 400e-6, f64::INFINITY]
                .map(|thickness| layer(thickness, absorption, scattering));
            for k in [0.0, 50.0, 700.0, 3e3, 1e6] {
                let (a, b) = (exitance(&whole, k, false), exitance(&split, k, false));
                assert!((a - b).abs() < 1e-12, "{k}: {a} {b}");
            }
            let (one, two) = (slab(&whole, 2e-3), slab(&split, 2e-3));
            for backlit in [false, true] {
                let (a, b) = (exitance(&one, 0.0, backlit), exitance(&two, 0.0, backlit));
                assert!((a - b).abs() < 1e-12, "{a} {b}");
            }
        }
    }

    #[test]
    fn a_slab_without_absorption_loses_no_light() {
        for thickness in [1e-6, 1e-4, 1e-3, 0.02] {
            let stack = [
                layer(0.3 * thickness, 0.0, 4000.0),
                layer(0.5 * thickness, 0.0, 700.0),
                layer(0.2 * thickness, 0.0, 9000.0),
            ];
            let total = exitance(&stack, 0.0, false) + exitance(&stack, 0.0, true);
            assert!((total - 1.0).abs() < 1e-4, "{thickness}: {total}");
        }
    }

    #[test]
    fn curvature_spreads_light_without_changing_its_total() {
        let skin = Skin::LIGHT.subsurface().unwrap();
        let albedo = skin.albedo();
        for i in 0..=100 {
            let x = i as f32 * 0.02 - 1.0;
            let flat = skin.diffuse(x, 0.0);
            assert!(
                (flat - albedo * x.max(0.0)).abs().max_element() < 1e-6,
                "{x}"
            );
            let point = skin.diffuse(x, f32::INFINITY);
            assert!((point - albedo * 0.25).abs().max_element() < 1e-6, "{x}");
        }
        for curvature in [1.0, 20.0, 125.0, 700.0, 1e4] {
            const N: usize = 4000;
            let mut total = Vec3::ZERO;
            let mut last = Vec3::ZERO;
            for i in 0..N {
                let exit = skin.diffuse((i as f32 + 0.5) * 2.0 / N as f32 - 1.0, curvature);
                assert!(exit.cmpge(last - 1e-3).all(), "{curvature}: {last} {exit}");
                last = exit;
                total += exit / N as f32;
            }
            // A ball catches a quarter of its surface area.
            let error = (total / (albedo * 0.25) - 1.0).abs().max_element();
            assert!(error < 5e-3, "{curvature}: {error}");
            assert_eq!(skin.diffuse(0.1, curvature), skin.diffuse(0.1, -curvature));
        }
        // Red travels farthest and passes thicker bodies.
        let leak = skin.diffuse(-0.05, 100.0) / albedo;
        assert!(leak.x > leak.y && leak.y > leak.z, "{leak}");
        let through = skin.transmitted(3e-3);
        assert!(
            through.x > 5.0 * through.y && through.y > 5.0 * through.z,
            "{through}"
        );
        assert_eq!(skin.transmitted(f32::INFINITY), Vec3::ZERO);
        assert!((skin.transmitted(0.0) + albedo - 1.0).abs().max_element() < 1e-6);
    }

    #[test]
    fn back_shadow_dims_only_the_light_that_passes_the_body() {
        let skin = Skin::LIGHT.subsurface().unwrap();
        let black = LightingRig {
            sun_dir: Vec3::NEG_Y,
            sun_color: Vec3::new(3.0, 2.0, 1.0),
            sky_zenith: Vec3::ZERO,
            sky_horizon: Vec3::ZERO,
            ground_bounce: Vec3::ZERO,
            fog_density: 0.0,
        };
        let point = TranslucentPoint {
            normal: Vec3::Y,
            curvature: 0.0,
            thickness: 1e-3,
            roughness: 0.4,
            specular: 0.028,
            shadow: 0.0,
            ao: 1.0,
        };
        // Seen along the normal, the film lets all but `specular` of the light out.
        let escape = 1.0 - point.specular;
        let through =
            skin.transmitted(point.thickness) * black.sun_color * (escape / std::f32::consts::PI);
        assert!(through.min_element() > 0.0);
        let shade = |back| skin.shade_with_back_shadow(&black, Vec3::Y, &point, back);
        assert_eq!(skin.shade(&black, Vec3::Y, &point), Vec3::ZERO);
        assert_eq!(shade(None), Vec3::ZERO);
        assert_eq!(shade(Some(0.0)), Vec3::ZERO);
        for back in [0.25, 1.0] {
            let ratio = shade(Some(back)) / (through * back);
            assert!((ratio - 1.0).abs().max_element() < 1e-5, "{back}: {ratio}");
        }
    }

    #[test]
    fn without_a_back_shadow_shading_keeps_its_bits() {
        let skin = Skin::LIGHT.subsurface().unwrap();
        let rig = LightingRig {
            sun_dir: Vec3::new(0.3, 0.8, -0.5).normalize(),
            sun_color: Vec3::new(3.1, 2.7, 2.2),
            sky_zenith: Vec3::new(0.2, 0.3, 0.6),
            sky_horizon: Vec3::new(0.5, 0.6, 0.7),
            ground_bounce: Vec3::new(0.3, 0.2, 0.1),
            fog_density: 0.0,
        };
        let mut random = random_numbers(3);
        let mut draw = || random() as f32;
        // The sum of two products rounds differently in some of these points.
        let mut split_differs = false;
        for _ in 0..1000 {
            let mut vector = || Vec3::new(draw(), draw(), draw()) * 2.0 - 1.0;
            let (normal, view) = (vector(), vector().normalize());
            let point = TranslucentPoint {
                normal,
                curvature: 500.0 * draw(),
                thickness: 5e-3 * draw(),
                roughness: draw(),
                specular: 0.1 * draw(),
                shadow: draw(),
                ao: draw(),
            };
            // The formula of `shade` before the far side had a value of its own.
            let n = point.normal.normalize_or(Vec3::Y);
            let cosine = n.dot(rig.sun_dir.normalize_or_zero());
            let v = view.normalize_or_zero();
            let film = Material {
                albedo: Vec3::ZERO,
                roughness: point.roughness,
                metallic: 0.0,
                specular: point.specular,
            };
            let through = skin.transmitted(point.thickness) * (-cosine).max(0.0);
            let grazing = pow5(1.0 - n.dot(v).clamp(0.0, 1.0));
            let escape = 1.0 - (point.specular + (1.0 - point.specular) * grazing);
            let expected = rig.shade_beauty(&film, n, v, point.shadow, point.ao)
                + (skin.diffuse(cosine, point.curvature) + through)
                    * point.shadow
                    * rig.sun_color
                    * (escape / std::f32::consts::PI)
                + rig.ambient(skin.albedo(), n, point.ao);
            let bits = |v: Vec3| v.to_array().map(f32::to_bits);
            let actual = skin.shade(&rig, view, &point);
            let none = skin.shade_with_back_shadow(&rig, view, &point, None);
            assert_eq!(bits(actual), bits(expected), "{point:?}");
            assert_eq!(bits(none), bits(expected), "{point:?}");
            let same = skin.shade_with_back_shadow(&rig, view, &point, Some(point.shadow));
            assert!(same.distance(expected) < 1e-5, "{same} {expected}");
            split_differs |= bits(same) != bits(expected);
        }
        assert!(split_differs);
    }

    #[test]
    fn invalid_media_are_rejected_and_extreme_ones_stay_finite() {
        let solve = |layer: Layer| {
            let stacks = [[layer]];
            Subsurface::new([&stacks, &stacks, &stacks])
        };
        for bad in [
            layer(-1.0, 1.0, 1.0),
            layer(1.0, -1.0, 1.0),
            layer(1.0, 1.0, 0.0),
            layer(f64::NAN, 1.0, 1.0),
            layer(1.0, f64::NAN, 1.0),
            layer(1.0, 1.0, f64::INFINITY),
        ] {
            assert!(solve(bad).is_err(), "{bad:?}");
        }
        let (none, empty): ([[Layer; 1]; 0], _) = ([], [[]; 1]);
        assert!(Subsurface::new([&none, &none, &none]).is_err());
        assert!(Subsurface::new::<[Layer; 0]>([&empty, &empty, &empty]).is_err());
        for skin in [
            Skin {
                melanin: 1.1,
                ..Skin::LIGHT
            },
            Skin {
                oxygenation: f32::NAN,
                ..Skin::LIGHT
            },
            Skin {
                epidermis: f32::INFINITY,
                ..Skin::LIGHT
            },
        ] {
            assert!(skin.subsurface().is_err(), "{skin:?}");
        }
        for (absorption, scattering) in [(0.0, 1e9), (0.0, 1e-9), (1e9, 1e-9), (5e8, 5e8)] {
            let medium = solve(layer(1.0, absorption, scattering)).unwrap();
            for value in medium.diffuse.iter().chain(&medium.transmitted) {
                assert!(value.is_finite() && value.min_element() >= 0.0, "{value}");
                assert!(value.max_element() < 1.0 + 1e-3, "{value}");
            }
        }
    }

    /// Follows a photon that enters a ball at its pole, by isotropic scattering in the same
    /// layers. Returns the cosine between entry and exit, the distance along x and the
    /// remaining weight.
    fn random_walk(
        layers: &[Layer],
        radius: f64,
        random: &mut impl FnMut() -> f64,
    ) -> Option<(f64, f64, f64)> {
        let shells: Vec<f64> = layers
            .iter()
            .scan(radius, |r, layer| {
                Some(std::mem::replace(r, *r - layer.thickness))
            })
            .collect();
        let (mut position, mut direction) = (DVec3::Z * radius, DVec3::NEG_Z);
        let (mut weight, mut i) = (1.0, 0);
        loop {
            // Travel through as many layers as this many mean free paths allow.
            let mut path = -random().ln();
            loop {
                let mu = layers[i].absorption + layers[i].scattering;
                let b = position.dot(direction);
                let crossing = |shell: f64, side: f64| {
                    let square = b * b - position.length_squared() + shell * shell;
                    (square >= 0.0).then(|| (side * square.sqrt() - b).max(0.0))
                };
                let inner = shells.get(i + 1).filter(|_| b < 0.0);
                let inward = inner.and_then(|&shell| crossing(shell, -1.0));
                let distance = inward.or(crossing(shells[i], 1.0)).unwrap_or(0.0);
                if path < mu * distance {
                    position += direction * (path / mu);
                    break;
                }
                path -= mu * distance;
                position += direction * distance;
                if inward.is_some() {
                    i += 1;
                } else if i > 0 {
                    i -= 1;
                } else {
                    // Fresnel reflection back into the ball at a refractive index of 1.4.
                    let normal = position.normalize();
                    let inside = normal.dot(direction).min(1.0);
                    let sine = 1.4 * (1.0 - inside * inside).sqrt();
                    let outside = (1.0 - sine * sine).max(0.0).sqrt();
                    let s = (1.4 * inside - outside) / (1.4 * inside + outside);
                    let p = (inside - 1.4 * outside) / (inside + 1.4 * outside);
                    if sine < 1.0 && random() >= 0.5 * (s * s + p * p) {
                        return Some((normal.z, position.x, weight));
                    }
                    direction -= normal * (2.0 * inside);
                }
            }
            weight *= layers[i].scattering / (layers[i].absorption + layers[i].scattering);
            if weight < 1e-2 {
                if random() > 0.1 {
                    return None;
                }
                weight *= 10.0;
            }
            let z = 2.0 * random() - 1.0;
            let (sin, cos) = (std::f64::consts::TAU * random()).sin_cos();
            let r = (1.0 - z * z).sqrt();
            direction = DVec3::new(r * cos, r * sin, z);
        }
    }

    /// Reproducible numbers in (0, 1] from the SplitMix64 generator.
    fn random_numbers(mut state: u64) -> impl FnMut() -> f64 {
        move || {
            state = state.wrapping_add(0x9e37_79b9_7f4a_7c15);
            let z = (state ^ (state >> 30)).wrapping_mul(0xbf58_476d_1ce4_e5b9);
            let z = (z ^ (z >> 27)).wrapping_mul(0x94d0_49bb_1331_11eb);
            (((z ^ (z >> 31)) >> 11) + 1) as f64 / (1_u64 << 53) as f64
        }
    }

    #[test]
    fn layered_skin_agrees_with_a_random_walk() {
        const PHOTONS: usize = 20_000;
        for (name, band) in [
            ("red", BANDS[0][1]),
            ("green", BANDS[1][1]),
            ("blue", BANDS[2][1]),
        ] {
            let layers = Skin::LIGHT.layers(band);
            let mut random = random_numbers(1);
            let ks = [0.0, 300.0, 1000.0];
            let mut walked = [0.0; 3];
            for _ in 0..PHOTONS {
                if let Some((_, x, weight)) = random_walk(&layers, 1.0, &mut random) {
                    for (sum, k) in walked.iter_mut().zip(ks) {
                        *sum += weight * (k * x).cos() / PHOTONS as f64;
                    }
                }
            }
            for (k, walked) in ks.into_iter().zip(walked) {
                let error = exitance(&layers, k, false) / walked - 1.0;
                assert!(error.abs() < 0.1, "{name} at {k}/m: {error}");
            }
        }
    }

    #[test]
    fn a_lit_ball_of_skin_agrees_with_a_random_walk() {
        const PHOTONS: usize = 40_000;
        const BINS: usize = 10;
        for radius in [4e-3, 10e-3] {
            for band in [BANDS[0][1], BANDS[1][1]] {
                let layers = Skin::LIGHT.layers(band);
                let stacks = [layers];
                let skin = Subsurface::new([&stacks, &stacks, &stacks]).unwrap();
                let mut random = random_numbers(7);
                let mut walked = [0.0; BINS];
                for _ in 0..PHOTONS {
                    // Parallel light hits the ball evenly across its shadow.
                    let entry = random().sqrt();
                    let turn = (std::f64::consts::TAU * random()).cos();
                    if let Some((cosine, _, weight)) = random_walk(&layers, radius, &mut random) {
                        let sines = ((1.0 - entry * entry) * (1.0 - cosine * cosine)).max(0.0);
                        let exit = entry * cosine + sines.sqrt() * turn;
                        let bin = ((exit + 1.0) * 0.5 * BINS as f64) as usize;
                        walked[bin.min(BINS - 1)] += weight * 0.25 * BINS as f64 / PHOTONS as f64;
                    }
                }
                for (bin, walked) in walked.into_iter().enumerate() {
                    const N: usize = 100;
                    let solved = (0..N)
                        .map(|i| {
                            let bin = bin as f32 + (i as f32 + 0.5) / N as f32;
                            let x = bin * 2.0 / BINS as f32 - 1.0;
                            let through = skin.transmitted(2.0 * radius as f32) * (-x).max(0.0);
                            (skin.diffuse(x, 1.0 / radius as f32) + through).x
                        })
                        .sum::<f32>()
                        / N as f32;
                    let error = (f64::from(solved) - walked).abs();
                    let allowed = 0.15 * walked + 0.012;
                    assert!(error < allowed, "{radius} m, bin {bin}: {solved} {walked}");
                }
            }
        }
    }
}
