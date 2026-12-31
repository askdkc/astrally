//! Physically-based procedural materials, weathering, and lighting rig.
//!
//! [Bsdf] is a layered surface model with matching evaluation, sampling and density.
//! [LightingRig::shade_beauty] and the built-in scenes keep using [Material] directly.

mod bsdf;
mod tables;

pub use bsdf::{Bsdf, BsdfSample};

use glam::Vec3;

use crate::math::portable::{exp, powf};
use crate::math::{fbm3, lerp, max, min, pow5, smoothstep};
use crate::refraction::ClearMedium;

/// Physically-based surface material parameters evaluated at a hit point.
#[derive(Debug, Clone, Copy)]
pub struct Material {
    pub albedo: Vec3,
    pub roughness: f32,
    pub metallic: f32,
    pub specular: f32,
}

impl Material {
    pub fn matte(albedo: Vec3, roughness: f32) -> Self {
        Self {
            albedo,
            roughness: roughness.clamp(0.05, 1.0),
            metallic: 0.0,
            specular: 0.04,
        }
    }

    /// This material after water has soaked and coated it, for stone, sand, bark and other
    /// porous surfaces. `wetness` runs from 0, dry, to 1, for example from
    /// [Whitewater::wetness](crate::shore::Whitewater::wetness). Give 1 below the water line,
    /// where [caustics](crate::caustics::caustics) light the floor. A value outside the range
    /// counts as the nearest end and NaN as 0, which returns the same bits.
    ///
    /// Water darkens a surface because its film mirrors part of the scattered light back
    /// inside. By Ångström's formula, an albedo `a` becomes `a / (n² (1 - a (1 - 1/n²)))` for
    /// the refractive index n of [ClearMedium::WATER](crate::refraction::ClearMedium::WATER),
    /// so middle tones lose most and colours get richer. The dark tone comes
    /// first, up to a wetness of 0.6, and the smooth film after it, from 0.3 on. A drying
    /// stone thus loses its shine before it turns pale. The film has a roughness of 0.12, but
    /// never makes a surface rougher, and reflects 0.0204 at normal incidence.
    ///
    /// An albedo outside 0 to 1 counts as the nearest end in this formula. Metal keeps its
    /// albedo and its reflectance, and only becomes smoother.
    ///
    /// ```
    /// use symplect3d::glam::Vec3;
    /// use symplect3d::material::limestone_material;
    ///
    /// let dry = limestone_material(Vec3::new(0.3, 0.1, 0.7));
    /// let wet = dry.wetted(1.0);
    /// assert!(wet.albedo.y < 0.85 * dry.albedo.y && wet.roughness < 0.2);
    /// ```
    pub fn wetted(&self, wetness: f32) -> Self {
        let wetness = min(max(wetness, 0.0), 1.0);
        // Also true for NaN, for which max returns 0.
        if wetness == 0.0 {
            return *self;
        }
        let soaked = smoothstep(0.0, 0.6, wetness);
        let film = smoothstep(0.3, 1.0, wetness);
        let porous = min(max(1.0 - self.metallic, 0.0), 1.0);
        let index = ClearMedium::WATER.ior;
        let escape = 1.0 / (index * index);
        // Beyond 1 the formula has a pole, after which it turns negative.
        let a = Vec3::from_array(self.albedo.to_array().map(|a| min(max(a, 0.0), 1.0)));
        let dark = a * escape / (Vec3::ONE - a * (1.0 - escape));
        Self {
            albedo: self.albedo.lerp(dark, soaked * porous),
            roughness: lerp(self.roughness, min(self.roughness, 0.12), film),
            metallic: self.metallic,
            specular: lerp(self.specular, 0.0204, film * porous),
        }
    }
}

/// Exponential haze between the viewer and a surface, fading towards the sky behind it.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct AerialPerspective {
    /// Optical depth per metre. Finite and not negative.
    pub density: f32,
    /// Factor on the sky colour that the haze fades to. Finite and not negative.
    /// [LightingRig::apply_aerial_perspective] uses 0.85.
    pub tint: f32,
    /// Largest share of haze, from 0 to 1. [LightingRig::apply_aerial_perspective]
    /// uses 0.92, which keeps distant silhouettes apart from the sky.
    pub limit: f32,
}

impl AerialPerspective {
    /// Haze that ends in the sky colour itself, for ground or water running to the horizon.
    pub const fn horizon(density: f32) -> Self {
        Self {
            density,
            tint: 1.0,
            limit: 1.0,
        }
    }
}

/// Directional sun + hemispherical sky + atmospheric fog lighting rig.
#[derive(Debug, Clone, Copy)]
pub struct LightingRig {
    /// Unit vector pointing toward the sun.
    pub sun_dir: Vec3,
    pub sun_color: Vec3,
    pub sky_zenith: Vec3,
    pub sky_horizon: Vec3,
    pub ground_bounce: Vec3,
    pub fog_density: f32,
}

impl LightingRig {
    /// Evaluates physical sky radiance along a unit view direction.
    #[inline]
    pub fn sample_sky(&self, dir: Vec3) -> Vec3 {
        let elev = dir.y.clamp(-0.2, 1.0);
        let t = smoothstep(-0.05, 0.55, elev);
        let mut col = self.sky_horizon.lerp(self.sky_zenith, t);
        let sun_dot = dir.dot(self.sun_dir).clamp(0.0, 1.0);
        let halo = powf(sun_dot, 12.0) * 0.45 + powf(sun_dot, 96.0) * 1.8;
        col += self.sun_color * halo;
        col
    }

    /// Evaluates physically-based direct + hemispherical + rim shading for Beauty pass.
    /// The sun's highlight is a GGX distribution with the height-correlated Smith visibility
    /// of Heitz (2014), with `alpha = roughness²` kept between 0.002 and 1. Metals have no
    /// diffuse light, neither from the sun nor from the sky and the ground.
    /// The sky reflection uses Schlick's term of `n·v`, which rises to `max(1 - roughness, f0)`
    /// at grazing angles instead of 1. A normal that faces away counts as grazing.
    #[inline]
    pub fn shade_beauty(
        &self,
        mat: &Material,
        normal: Vec3,
        view_dir: Vec3,
        shadow: f32,
        ao: f32,
    ) -> Vec3 {
        let n = normal.normalize_or(Vec3::Y);
        let l = self.sun_dir.normalize_or_zero();
        let v = view_dir.normalize_or_zero();
        let h = (l + v).normalize_or_zero();

        let ndl = n.dot(l).max(0.0);
        let ndv = n.dot(v).max(1e-4);
        let ndh = n.dot(h).max(0.0);
        let vdh = v.dot(h).max(0.0);

        // Schlick Fresnel
        let f0 = Vec3::splat(mat.specular).lerp(mat.albedo, mat.metallic);
        let fresnel = f0 + (Vec3::ONE - f0) * pow5(1.0 - vdh);

        // GGX microfacet specular. Without a sun above the surface, or when the half vector
        // is zero or below the surface, no microfacet mirrors the sun.
        let spec = if ndl > 0.0 && ndh > 0.0 {
            // Unlike clamp, a NaN roughness becomes the smoothest surface.
            let a = min(max(mat.roughness * mat.roughness, 0.002), 1.0);
            let a2 = a * a;
            // |n × h|² is 1 - (n·h)², but keeps its digits near the mirror direction, where
            // the distribution of a smooth surface has its narrow peak.
            let k = a / (n.cross(h).length_squared() + ndh * ndh * a2);
            let d = k * k / std::f32::consts::PI;
            // G2 / (4 n·l n·v) in one term, so the cosines are not divided out again.
            let along = |x: f32| (x * x * (1.0 - a2) + a2).sqrt();
            let visibility = 0.5 / (ndl * along(ndv) + ndv * along(ndl));
            fresnel * (d * visibility)
        } else {
            Vec3::ZERO
        };

        let dielectric = (1.0 - mat.metallic).clamp(0.0, 1.0);
        let kd = (Vec3::ONE - fresnel) * dielectric;
        let diffuse = kd * mat.albedo / std::f32::consts::PI;

        let direct = (diffuse + spec) * self.sun_color * ndl * shadow;

        // Only the diffuse part. [Self::ambient] also lights scattering bodies and media.
        let ambient = self.ambient(mat.albedo, n, ao) * dielectric;

        // Subtle grazing specular sky reflection (crucial for wet sand & porcelain insulators)
        let r_dir = (-v).reflect(n);
        let gloss = 1.0 - mat.roughness;
        // The sky is mirrored about the normal, so its Fresnel term must not know the sun.
        // Capping it by the gloss keeps the silhouettes of rough surfaces from lighting up.
        let grazing = Vec3::splat(1.0 - mat.roughness).max(f0);
        let sky_fresnel = f0 + (grazing - f0) * pow5(1.0 - ndv.min(1.0));
        let sky_refl = self.sample_sky(r_dir) * sky_fresnel * (gloss * gloss) * 0.55;

        direct + ambient + sky_refl
    }

    /// Hemispherical sky and ground bounce for a unit normal.
    #[inline]
    pub(crate) fn ambient(&self, albedo: Vec3, normal: Vec3, ao: f32) -> Vec3 {
        let sky_w = (normal.y * 0.5 + 0.5).clamp(0.0, 1.0);
        let ambient_light = self
            .ground_bounce
            .lerp(self.sky_horizon.lerp(self.sky_zenith, 0.4), sky_w);
        albedo * ambient_light * (0.38 * ao)
    }

    /// Evaluates opaque neutral-grey Clay luminance (scalar only, guaranteeing 0 chroma offset).
    #[inline]
    pub fn shade_clay(&self, normal: Vec3, view_dir: Vec3, shadow: f32, ao: f32) -> f32 {
        let n = normal.normalize_or(Vec3::Y);
        let l = self.sun_dir.normalize_or_zero();
        let v = view_dir.normalize_or_zero();
        let ndl = n.dot(l).max(0.0);
        let sky_w = (n.y * 0.5 + 0.5).clamp(0.0, 1.0);
        let rim = powf(1.0 - n.dot(v).abs(), 3.0) * 0.14;
        // Neutral 0.46 matte clay albedo with clear key/fill separation
        let direct = 0.78 * ndl * (0.28 + 0.72 * shadow);
        let fill = lerp(0.14, 0.34, sky_w) * ao;
        (0.46 * (direct + fill) + rim).max(0.01)
    }

    /// Applies exponential atmospheric aerial perspective to Beauty radiance.
    /// The haze has `fog_density`, tint 0.85 and limit 0.92, so it never quite reaches the
    /// sky. See [LightingRig::apply_aerial_perspective_with].
    #[inline]
    pub fn apply_aerial_perspective(&self, color: Vec3, ray_dir: Vec3, distance: f32) -> Vec3 {
        let haze = AerialPerspective {
            density: self.fog_density,
            tint: 0.85,
            limit: 0.92,
        };
        self.blend_haze(&haze, color, ray_dir, distance)
    }

    /// Fades `color`, seen `distance` metres away along the unit `ray_dir`, towards
    /// `sample_sky(ray_dir) * haze.tint`. The share of haze is
    /// `1 - exp(-density * distance)`, at most `haze.limit`. `fog_density` is not used.
    /// Clouds or other things that a scene draws over [LightingRig::sample_sky] are not
    /// part of the haze colour.
    ///
    /// An infinite distance is allowed and gives the full haze, or none at density 0.
    /// Returns `None` for a negative or NaN distance, for a `color` or `ray_dir` that is
    /// not finite and for a `haze` outside the ranges of its fields.
    #[inline]
    pub fn apply_aerial_perspective_with(
        &self,
        haze: &AerialPerspective,
        color: Vec3,
        ray_dir: Vec3,
        distance: f32,
    ) -> Option<Vec3> {
        let factor = |x: f32| x.is_finite() && x >= 0.0;
        let valid = factor(haze.density)
            && factor(haze.tint)
            && (0.0..=1.0).contains(&haze.limit)
            && distance >= 0.0
            && color.is_finite()
            && ray_dir.is_finite();
        // A finite distance keeps infinity times a density of 0 from becoming NaN.
        valid.then(|| self.blend_haze(haze, color, ray_dir, distance.min(f32::MAX)))
    }

    /// The blend without checks. `haze.limit` must not be negative or NaN.
    #[inline]
    fn blend_haze(
        &self,
        haze: &AerialPerspective,
        color: Vec3,
        ray_dir: Vec3,
        distance: f32,
    ) -> Vec3 {
        let t = 1.0 - exp(-distance * haze.density);
        let fog_col = self.sample_sky(ray_dir) * haze.tint;
        color.lerp(fog_col, t.clamp(0.0, haze.limit))
    }
}

/// Procedural weathered concrete material with aggregate grain and vertical rain streaks.
pub fn weathered_concrete(p: Vec3) -> Material {
    let grain = fbm3(p * 14.0, 3);
    let streak = fbm3(Vec3::new(p.x * 9.0, p.y * 1.4, p.z * 9.0), 3);
    let grime = smoothstep(0.45, 0.82, streak);
    let base = Vec3::new(0.44, 0.43, 0.41) * lerp(0.86, 1.08, grain);
    let stained = base.lerp(Vec3::new(0.24, 0.22, 0.20), grime * 0.42);
    Material {
        albedo: stained,
        roughness: lerp(0.76, 0.94, grain),
        metallic: 0.0,
        specular: 0.04,
    }
}

/// Procedural rusted galvanized steel material for brackets, crossarms, and transformers.
pub fn weathered_steel(p: Vec3) -> Material {
    let rust_noise = fbm3(p * 7.5 + Vec3::new(3.1, 0.0, -2.4), 3);
    let rust = smoothstep(0.48, 0.72, rust_noise);
    let steel = Vec3::new(0.42, 0.44, 0.46);
    let oxide = Vec3::new(0.36, 0.14, 0.06);
    Material {
        albedo: steel.lerp(oxide, rust),
        roughness: lerp(0.38, 0.88, rust),
        metallic: lerp(0.75, 0.08, rust),
        specular: 0.06,
    }
}

/// Procedural snow material with subtle micro-roughness variation.
pub fn snow_material(p: Vec3) -> Material {
    let drift = fbm3(p * 3.5, 3);
    let sparkle = smoothstep(0.78, 0.94, fbm3(p * 42.0, 2));
    Material {
        albedo: Vec3::new(0.82, 0.86, 0.92) * lerp(0.92, 1.04, drift),
        roughness: lerp(0.68, 0.25, sparkle),
        metallic: 0.0,
        specular: lerp(0.05, 0.14, sparkle),
    }
}

/// Procedural wet shoreline sand with high grazing specular reflectivity.
pub fn wet_sand_material(p: Vec3, wetness: f32) -> Material {
    let grain = fbm3(p * 18.0, 3);
    let dry = Vec3::new(0.34, 0.30, 0.25) * lerp(0.9, 1.1, grain);
    let wet = Vec3::new(0.11, 0.10, 0.095) * lerp(0.92, 1.08, grain);
    let w = wetness.clamp(0.0, 1.0);
    Material {
        albedo: dry.lerp(wet, w),
        roughness: lerp(0.82, 0.10, w),
        metallic: 0.0,
        specular: lerp(0.04, 0.09, w),
    }
}

/// Procedural pale limestone of a rocky shore, dry. It has cream and grey patches, fine grain
/// and darker pits. See [Material::wetted] for the part that the sea reaches.
pub fn limestone_material(p: Vec3) -> Material {
    let patches = fbm3(p * 1.7 + Vec3::new(4.2, -1.1, 7.9), 3);
    let grain = fbm3(p * 23.0, 3);
    let pits = smoothstep(0.62, 0.80, fbm3(p * 9.0 + Vec3::new(-2.6, 5.3, 0.4), 3));
    let cream = Vec3::new(0.64, 0.58, 0.48);
    let grey = Vec3::new(0.52, 0.51, 0.47);
    let stone = grey.lerp(cream, smoothstep(0.35, 0.65, patches)) * lerp(0.9, 1.08, grain);
    Material {
        albedo: stone * lerp(1.0, 0.62, pits),
        roughness: lerp(0.82, 0.95, grain),
        metallic: 0.0,
        specular: 0.04,
    }
}
