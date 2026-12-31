//! Refraction, Fresnel reflection and absorption for clear media such as water.
//!
//! One smooth interface between air (index 1) and a medium that does not scatter. There is
//! no dispersion, polarisation state or rough-surface model.

use glam::{DVec3, Vec3};

use crate::math::portable::exp;

/// A clear medium seen from air or from inside.
///
/// Both fields are public, so the methods accept any value: an `ior` below 1, NaN or
/// infinite counts as 1, which means no interface, and an absorption that is negative or
/// NaN counts as 0. For a gas bubble inside water, keep the index of water and pass the
/// normal that points into the bubble.
///
/// # Radiance across the surface
///
/// Refraction squeezes or spreads the solid angle of a beam, so the radiance `L` is not the
/// same on both sides: `L / ior²` is. A radiance computed inside the medium, such as that
/// of a sea floor, therefore needs a factor `(1 - reflectance) / ior²` when it leaves into
/// the air, and a radiance from the air a factor `(1 - reflectance) * ior²` when a ray
/// inside the medium sees it. Irradiance and reflected light do not take this factor.
///
/// ```
/// use symplect3d::glam::Vec3;
/// use symplect3d::refraction::ClearMedium;
///
/// let water = ClearMedium::WATER;
/// let s = water.split(Vec3::new(0.6, -0.8, 0.0), Vec3::Y);
/// let (mirror, below, length) = (Vec3::ONE, Vec3::splat(0.5), 2.0);
/// let seen = mirror * s.reflectance
///     + below * water.transmittance(length) * (1.0 - s.reflectance) / (water.ior * water.ior);
/// assert!(seen.x < seen.z);
/// ```
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct ClearMedium {
    /// Refractive index relative to air.
    pub ior: f32,
    /// Absorption coefficient for red, green and blue in 1/m.
    pub absorption: Vec3,
}

/// What a surface does to one ray.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Split {
    /// Fresnel reflectance of unpolarised light, the mean of s and p, in `0..=1`.
    pub reflectance: f32,
    /// Unit direction of the mirrored ray.
    pub reflected: Vec3,
    /// Unit direction of the ray beyond the surface. `None` on total internal reflection.
    pub refracted: Option<Vec3>,
}

impl ClearMedium {
    /// Pure water. The absorption is that measured by Pope and Fry (1997), Applied Optics
    /// 36, near 615, 545 and 460 nm, one wavelength for each channel. Natural water also
    /// holds matter that absorbs and scatters.
    pub const WATER: Self = Self {
        ior: 1.333,
        absorption: Vec3::new(0.27, 0.052, 0.0105),
    };

    /// Clear turquoise sea over a pale floor, as at a rocky Mediterranean shore: [Self::WATER]
    /// with a little yellow dissolved matter, which absorbs 0.03 per m at 440 nm. Blue passes
    /// best, then green.
    ///
    /// Dissolved matter absorbs `a * exp(-0.014 (λ - 440))` at the wavelength λ in nm, taken at
    /// those of [Self::WATER]. The amount is a plausible value for the look and no measurement
    /// of a place. The refractive index is that of salty water, about 1.34.
    pub const fn mediterranean_turquoise() -> Self {
        Self {
            ior: 1.34,
            absorption: Vec3::new(0.2726, 0.0589, 0.0332),
        }
    }

    /// [Self::mediterranean_turquoise] with more dissolved matter, 0.12 per m at 440 nm. Green
    /// passes best, so the water turns emerald with depth but stays clear.
    ///
    /// ```
    /// use symplect3d::refraction::ClearMedium;
    ///
    /// // Down to a floor at 3 m and up again.
    /// let light = ClearMedium::mediterranean_emerald().transmittance(6.0);
    /// assert!(light.y > light.z && light.z > light.x);
    /// ```
    pub const fn mediterranean_emerald() -> Self {
        Self {
            ior: 1.34,
            absorption: Vec3::new(0.2804, 0.0796, 0.1012),
        }
    }

    /// Splits a ray at the surface of the medium.
    ///
    /// `dir` is the direction of travel and `normal` points out of the medium, into the air.
    /// A ray against the normal enters and a ray along it leaves. A ray that only grazes,
    /// with `dir` perpendicular to `normal`, counts as entering. Neither vector needs unit
    /// length. If one is zero or not finite, the result is empty: reflectance 0, a zero
    /// `reflected` and no `refracted`.
    ///
    /// The directions come back rounded to `f32`. Near grazing incidence the way back
    /// through the surface magnifies that rounding, by about `1 / cos` of the angle from
    /// the normal in air.
    pub fn split(&self, dir: Vec3, normal: Vec3) -> Split {
        let (Some(d), Some(n)) = (unit(dir), unit(normal)) else {
            return Split {
                reflectance: 0.0,
                reflected: Vec3::ZERO,
                refracted: None,
            };
        };
        let along = d.dot(n);
        let entering = along <= 0.0;
        // The normal that faces the ray.
        let m = if entering { n } else { -n };
        let cos_in = along.abs();
        let reflected = (d + m * (2.0 * cos_in)).as_vec3().normalize_or_zero();
        let index = f64::from(self.index());
        if index == 1.0 {
            return Split {
                reflectance: 0.0,
                reflected,
                refracted: Some(d.as_vec3()),
            };
        }
        let eta = if entering { 1.0 / index } else { index };
        // The tangential part is exact near the normal, where 1 - cos² is not.
        let sin2_in = (d + m * cos_in).length_squared();
        let k = 1.0 - eta * eta * sin2_in;
        if k <= 0.0 {
            return Split {
                reflectance: 1.0,
                reflected,
                refracted: None,
            };
        }
        let cos_out = k.sqrt();
        let s = (eta * cos_in - cos_out) / (eta * cos_in + cos_out);
        let p = (cos_in - eta * cos_out) / (cos_in + eta * cos_out);
        let out = (d * eta + m * (eta * cos_in - cos_out)).normalize_or_zero();
        Split {
            reflectance: ((0.5 * (s * s + p * p)) as f32).min(1.0),
            reflected,
            refracted: Some(out.as_vec3()),
        }
    }

    /// Fraction of the light in each channel that is left after `metres` inside the medium,
    /// by the Beer-Lambert law. A distance that is negative or NaN counts as 0.
    pub fn transmittance(&self, metres: f32) -> Vec3 {
        let metres = metres.max(0.0);
        let channel = |absorption: f32| {
            let absorption = absorption.max(0.0);
            // The product of 0 and infinity is NaN.
            if metres == 0.0 || absorption == 0.0 {
                1.0
            } else {
                exp(-absorption * metres)
            }
        };
        Vec3::new(
            channel(self.absorption.x),
            channel(self.absorption.y),
            channel(self.absorption.z),
        )
    }

    fn index(&self) -> f32 {
        if self.ior.is_finite() && self.ior >= 1.0 {
            self.ior
        } else {
            1.0
        }
    }
}

/// The unit vector in f64, whose squares neither overflow nor vanish for any f32.
fn unit(v: Vec3) -> Option<DVec3> {
    if !v.is_finite() {
        return None;
    }
    let v = v.as_dvec3();
    let length = v.length();
    (length > 0.0).then(|| v / length)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::math::hash_u32;

    const WATER: ClearMedium = ClearMedium::WATER;

    fn random(i: u32) -> f32 {
        (hash_u32(i) >> 8) as f32 / (1 << 24) as f32
    }

    fn random_unit(i: u32) -> Vec3 {
        let mut k = i.wrapping_mul(977);
        loop {
            let v = Vec3::new(random(k), random(k + 1), random(k + 2)) * 2.0 - 1.0;
            if (0.01..=1.0).contains(&v.length_squared()) {
                return v.normalize();
            }
            k += 3;
        }
    }

    /// A ray that meets a surface with the normal +Y at `degrees` from it.
    fn incident(degrees: f64) -> Vec3 {
        let a = degrees.to_radians();
        Vec3::new(a.sin() as f32, -a.cos() as f32, 0.0)
    }

    #[test]
    fn the_sea_presets_add_dissolved_matter_to_pure_water() {
        for (sea, matter) in [
            (ClearMedium::mediterranean_turquoise(), 0.03),
            (ClearMedium::mediterranean_emerald(), 0.12),
        ] {
            for (channel, wavelength) in [615.0, 545.0, 460.0_f64].into_iter().enumerate() {
                let expected = f64::from(WATER.absorption[channel])
                    + matter * (-0.014 * (wavelength - 440.0)).exp();
                let found = f64::from(sea.absorption[channel]);
                assert!((found - expected).abs() < 6e-5, "{found} {expected}");
            }
        }
        // Ten metres of either leave visible light, but hardly any red.
        let seen = |sea: ClearMedium| sea.transmittance(10.0);
        let (turquoise, emerald) = (
            seen(ClearMedium::mediterranean_turquoise()),
            seen(ClearMedium::mediterranean_emerald()),
        );
        assert!(turquoise.z > turquoise.y && turquoise.y > 0.5);
        assert!(emerald.y > emerald.z && emerald.y > 0.4);
        assert!(turquoise.x < 0.07 && emerald.x < 0.07);
    }

    #[test]
    fn reflectance_matches_the_angle_form_of_fresnel() {
        let table = [
            (0.0, 0.0204),
            (60.0, 0.0597),
            (80.0, 0.3479),
            (85.0, 0.5835),
        ];
        let n = 1.333_f64;
        for (degrees, expected) in table {
            let a = f64::to_radians(degrees);
            let independent = if degrees == 0.0 {
                ((n - 1.0) / (n + 1.0)).powi(2)
            } else {
                let b = (a.sin() / n).asin();
                let s = (a - b).sin() / (a + b).sin();
                let p = (a - b).tan() / (a + b).tan();
                0.5 * (s * s + p * p)
            };
            assert!((independent - expected).abs() < 5e-4, "{independent}");
            let got = f64::from(WATER.split(incident(degrees), Vec3::Y).reflectance);
            assert!((got - expected).abs() < 5e-4, "{degrees}: {got}");
            assert!((got - independent).abs() < 1e-6, "{degrees}: {got}");
        }
    }

    #[test]
    fn refraction_obeys_snell_and_returns_along_its_path() {
        let mut entered = 0;
        for i in 0..20_000 {
            let normal = random_unit(2 * i);
            let mut dir = random_unit(2 * i + 1);
            if dir.dot(normal) > 0.0 {
                dir = -dir;
            }
            // Within 89 degrees of the normal. See the rustdoc of split for grazing rays.
            if -dir.dot(normal) < 0.0175 {
                continue;
            }
            entered += 1;
            let s = WATER.split(dir, normal);
            let out = s.refracted.expect("air to water always refracts");
            let sine = |v: Vec3| v.as_dvec3().cross(normal.as_dvec3().normalize()).length();
            let error = sine(dir) - f64::from(WATER.ior) * sine(out);
            assert!(error.abs() < 1e-5, "Snell off by {error}");
            assert!(out.dot(normal) < 0.0);
            assert!((out.length() - 1.0).abs() < 1e-6);
            // Coplanar with the normal and on the same side of it.
            assert!(dir.cross(normal).dot(out).abs() < 1e-6);
            let back = WATER.split(-out, normal);
            let back_dir = back.refracted.expect("the way back stays below critical");
            assert!((back_dir + dir).length() < 1e-5, "{dir} {back_dir}");
            assert!((back.reflectance - s.reflectance).abs() < 1e-5);
            assert!((s.reflected.dot(normal) + dir.dot(normal)).abs() < 1e-6);
        }
        assert!(entered > 19_000);
    }

    #[test]
    fn light_from_inside_reflects_totally_beyond_the_critical_angle() {
        // asin(1 / 1.333) = 48.61 degrees.
        for (degrees, total) in [
            (0.0, false),
            (48.5, false),
            (48.7, true),
            (60.0, true),
            (89.9, true),
        ] {
            // Upwards, along the normal.
            let dir = incident(degrees) * Vec3::new(1.0, -1.0, 1.0);
            let s = WATER.split(dir, Vec3::Y);
            assert_eq!(s.refracted.is_none(), total, "{degrees}");
            assert_eq!(s.reflectance == 1.0, total, "{degrees}");
            assert!(s.reflected.y < 0.0);
        }
        let normal = WATER.split(Vec3::Y, Vec3::Y);
        assert!((normal.reflectance - 0.020_37).abs() < 1e-4);
    }

    #[test]
    fn transmittance_of_two_paths_multiplies() {
        for i in 0..10_000 {
            let (a, b) = (random(2 * i) * 40.0, random(2 * i + 1) * 40.0);
            let joint = WATER.transmittance(a + b);
            let apart = WATER.transmittance(a) * WATER.transmittance(b);
            assert!((joint - apart).abs().max_element() < 1e-5, "{a} {b}");
        }
        let one = WATER.transmittance(1.0);
        for (got, k) in one.to_array().into_iter().zip([0.27, 0.052, 0.0105]) {
            assert!((f64::from(got) - f64::exp(-k)).abs() < 1e-6);
        }
    }

    #[test]
    fn length_and_sign_of_the_inputs_do_not_matter_beyond_direction() {
        let unit = WATER.split(Vec3::new(0.6, -0.8, 0.0), Vec3::Y);
        for (d, n) in [(5.0, 0.25), (1e-30, 1e30), (1e38, 1e-40)] {
            let s = WATER.split(Vec3::new(0.6, -0.8, 0.0) * d, Vec3::Y * n);
            assert!((s.reflectance - unit.reflectance).abs() < 1e-6, "{d} {n}");
            assert!((s.refracted.unwrap() - unit.refracted.unwrap()).length() < 1e-6);
        }
        // The same ray against the opposite normal comes from inside.
        let inside = WATER.split(Vec3::new(0.6, -0.8, 0.0), -Vec3::Y);
        assert!(inside.refracted.unwrap().x > 0.6);
        assert!(unit.refracted.unwrap().x < 0.6);
        let grazing = WATER.split(Vec3::X, Vec3::Y);
        assert_eq!(grazing.reflectance, 1.0);
        assert!(grazing.refracted.unwrap().y < 0.0);
    }

    #[test]
    fn invalid_input_gives_finite_results() {
        for bad in [Vec3::ZERO, Vec3::splat(f32::NAN), Vec3::INFINITY] {
            for s in [WATER.split(bad, Vec3::Y), WATER.split(Vec3::NEG_Y, bad)] {
                assert_eq!(s.reflectance, 0.0);
                assert_eq!(s.reflected, Vec3::ZERO);
                assert_eq!(s.refracted, None);
            }
        }
        let dir = Vec3::new(0.6, -0.8, 0.0);
        for ior in [f32::NAN, -2.0, 0.0, 0.75, 1.0, f32::INFINITY] {
            let s = ClearMedium { ior, ..WATER }.split(dir, Vec3::Y);
            assert_eq!(s.reflectance, 0.0, "{ior}");
            assert!((s.refracted.unwrap() - dir).length() < 1e-6);
        }
        let huge = ClearMedium {
            ior: f32::MAX,
            ..WATER
        };
        for d in [dir, Vec3::NEG_Y, -dir, Vec3::Y] {
            let s = huge.split(d, Vec3::Y);
            assert!((0.0..=1.0).contains(&s.reflectance) && s.reflected.is_finite());
        }
        let odd = ClearMedium {
            ior: 1.333,
            absorption: Vec3::new(-1.0, f32::NAN, f32::INFINITY),
        };
        assert_eq!(odd.transmittance(3.0), Vec3::new(1.0, 1.0, 0.0));
        assert_eq!(odd.transmittance(0.0), Vec3::ONE);
        assert_eq!(odd.transmittance(-3.0), Vec3::ONE);
        assert_eq!(WATER.transmittance(f32::NAN), Vec3::ONE);
        assert_eq!(WATER.transmittance(f32::INFINITY), Vec3::ZERO);
    }
}
