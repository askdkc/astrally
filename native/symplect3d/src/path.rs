//! Deterministic path tracing: multi-bounce global illumination with next-event estimation
//! and multiple importance sampling.
//!
//! This module is opt-in. It does not change [crate::render] or any built-in scene.
//! A [PathScene] gives the geometry and a [PathMaterial] per hit, a [Lighting] holds the
//! lights, and a [PathTracer] joins them.
//!
//! # Estimator
//!
//! At every vertex with a [PathMaterial::Layered] surface the tracer picks one light with
//! equal probability, samples a direction on it (next-event estimation) and follows one
//! direction of [Bsdf::sample]. Both find the same light, so each gets the power heuristic
//! weight of the two densities per steradian, with the probability of the pick in the
//! density of the light. A light seen by a camera ray or after a mirror or glass has no
//! second way to be found and counts in full. [PathMaterial::Mirror] and
//! [PathMaterial::Glass] reflect into single directions, so they skip next-event estimation.
//! Shadow rays do not pass through glass.
//!
//! Paths end after [PathConfig::max_depth] scatterings, which loses the light of longer
//! paths, or earlier by Russian roulette, whose survivors are divided by their chance to
//! survive. No contribution is clamped. One that is not finite is left out, and a sum past
//! [f32::MAX] stays there.
//!
//! # Lights
//!
//! Lights belong to [Lighting] and not to the scene: every light that glows can also be
//! sampled. [Light::Quad] and [Light::Sphere] are bodies of their own that camera and
//! shadow rays hit. They glow and reflect nothing. Keep them off the surfaces of the scene,
//! because a light in the plane of a wall is hidden by it or hides it by rounding. Every
//! shadow ray and hit tests all lights in turn, so this suits tens of lights, not thousands.
//! A shadow ray stops 0.01% of its length short of a quad or sphere light.
//!
//! # Determinism
//!
//! The random numbers of a sample depend only on its pixel, sample number, frame, the number
//! of the bounce and the number of the draw. Images have the same bits with any number of
//! threads, if [PathScene] returns the same hits for the same rays.
//!
//! ```
//! use symplect3d::backend::CpuRayonBackend;
//! use symplect3d::camera::Camera;
//! use symplect3d::glam::Vec3;
//! use symplect3d::material::Bsdf;
//! use symplect3d::math::Ray;
//! use symplect3d::path::{Light, Lighting, PathConfig, PathMaterial, PathScene, PathTracer};
//! use symplect3d::render::RenderConfig;
//! use symplect3d::sdf::Hit;
//!
//! struct Floor;
//!
//! impl PathScene for Floor {
//!     fn intersect(&self, ray: &Ray, t_max: f32) -> Option<Hit> {
//!         let t = -ray.origin.y / ray.dir.y;
//!         (t > 0.0 && t < t_max).then(|| Hit {
//!             t,
//!             position: ray.at(t),
//!             normal: Vec3::Y,
//!             surface_id: 0,
//!         })
//!     }
//!
//!     fn material(&self, _hit: &Hit) -> PathMaterial {
//!         PathMaterial::Layered(Bsdf::default())
//!     }
//! }
//!
//! let lighting = Lighting::default().with_light(Light::Sphere {
//!     center: Vec3::new(0.0, 2.0, 0.0),
//!     radius: 0.5,
//!     radiance: Vec3::splat(8.0),
//! })?;
//! let tracer = PathTracer::new(&Floor, &lighting, PathConfig::default())?;
//! let camera = Camera::look_at(Vec3::new(0.0, 1.0, 4.0), Vec3::ZERO, Vec3::Y, 40.0);
//! let config = RenderConfig {
//!     width: 16,
//!     height: 9,
//!     frame: 0,
//!     fps: 30,
//!     samples: 4,
//! };
//! let image = tracer.render(&CpuRayonBackend::new(), &camera, config)?;
//! assert_eq!(image.rgb.len(), 16 * 9);
//! # Ok::<(), std::io::Error>(())
//! ```

use std::convert::Infallible;
use std::io::{self, ErrorKind};

use glam::Vec3;

use crate::backend::{try_for_each_in_order, ComputeBackend};
use crate::camera::Camera;
use crate::envmap::EnvMap;
use crate::hdr::HdrImage;
use crate::material::Bsdf;
use crate::math::portable::{cos, sin};
use crate::math::{max, min, Ray};
use crate::render::{pixel_count, sample_offset, RenderConfig, SampleId};
use crate::sdf::Hit;

const PI: f32 = std::f32::consts::PI;
/// Angular radius of the sun seen from the earth, in radians.
pub const SUN_ANGULAR_RADIUS: f32 = 0.004_652;
/// The most scatterings that [PathConfig::max_depth] allows.
pub const MAX_DEPTH: u32 = 1024;
/// Shadow rays stop this share short of the light, so that they do not hit its own surface.
const SHORT_OF_LIGHT: f32 = 1.0 - 1e-4;
/// The least step off a surface per unit of its largest coordinate, against rounding.
const STEP_PER_UNIT: f32 = 16.0 * f32::EPSILON;

// The draws of one vertex.
const PICK_LIGHT: u32 = 0;
const LIGHT_U: u32 = 1;
const LIGHT_V: u32 = 2;
const LOBE: u32 = 3;
const BSDF_U: u32 = 4;
const BSDF_V: u32 = 5;
const ROULETTE: u32 = 6;

/// How a surface scatters light.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum PathMaterial {
    /// The layered BSDF. Even its smoothest lobes have a density, so it takes part in
    /// next-event estimation.
    Layered(Bsdf),
    /// A perfect mirror on both sides. Channels are clamped to `0..=1`, and NaN or an
    /// infinity counts as 1.
    Mirror { reflectance: Vec3 },
    /// The smooth boundary of a clear solid, whose [Hit::normal] points out of it. It
    /// reflects or refracts by the Fresnel reflectance. `ior` is clamped to `1..=3`, and 1
    /// lets light pass straight through. `tint` is clamped like a mirror and applies to
    /// refracted light at each boundary.
    Glass { ior: f32, tint: Vec3 },
}

/// The geometry and materials that a [PathTracer] sees.
pub trait PathScene: Sync {
    /// The nearest hit with `0 < t < t_max`. The direction of `ray` has length 1.
    /// [Hit::normal] points out of a solid, or to the front of a sheet.
    /// The bits of the result must depend only on the arguments.
    fn intersect(&self, ray: &Ray, t_max: f32) -> Option<Hit>;

    /// Whether anything lies on the ray with `0 < t < t_max`, for shadow rays. Override it
    /// with a faster test that agrees with [PathScene::intersect].
    fn occluded(&self, ray: &Ray, t_max: f32) -> bool {
        self.intersect(ray, t_max).is_some()
    }

    /// The material at a hit of [PathScene::intersect].
    fn material(&self, hit: &Hit) -> PathMaterial;
}

/// A light. Radiance and irradiance are linear RGB, finite and not negative.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Light {
    /// A parallelogram with the corners `corner`, `corner + edge_u`, `corner + edge_v` and
    /// `corner + edge_u + edge_v`. It glows to the side of `edge_u × edge_v` and is black on
    /// the other one.
    Quad {
        corner: Vec3,
        edge_u: Vec3,
        edge_v: Vec3,
        radiance: Vec3,
    },
    /// A ball that glows outwards.
    Sphere {
        center: Vec3,
        radius: f32,
        radiance: Vec3,
    },
    /// A disk in the sky. `direction` points towards its center and `irradiance` falls on a
    /// surface that faces it. `angular_radius` is in radians, above 0 and at most 1.5, see
    /// [SUN_ANGULAR_RADIUS]. Its light adds to that of the environment.
    SunDisk {
        direction: Vec3,
        irradiance: Vec3,
        angular_radius: f32,
    },
}

#[derive(Debug, Clone, Copy)]
enum Shape {
    Quad {
        corner: Vec3,
        edge_u: Vec3,
        edge_v: Vec3,
        /// Unit normal of the glowing side.
        normal: Vec3,
        /// `n / (n · n)` of `n = edge_u × edge_v`, for the place of a point in the quad.
        place: Vec3,
        area: f32,
    },
    Sphere {
        center: Vec3,
        radius: f32,
    },
    Sun {
        direction: Vec3,
        /// `1 - cos` of the angular radius, without the loss of digits of that difference.
        one_minus_cos: f32,
    },
}

#[derive(Debug, Clone, Copy)]
struct Emitter {
    shape: Shape,
    radiance: Vec3,
}

/// A direction towards a light, from a point on a surface.
struct LightSample {
    dir: Vec3,
    radiance: Vec3,
    /// Per steradian, without the probability of the pick.
    pdf: f32,
    /// The point on a quad. Other lights are found again along `dir`.
    target: Option<Vec3>,
}

impl Emitter {
    fn new(light: Light) -> io::Result<Self> {
        let radiance_ok = |c: Vec3| c.is_finite() && c.min_element() >= 0.0;
        let (shape, radiance) = match light {
            Light::Quad {
                corner,
                edge_u,
                edge_v,
                radiance,
            } => {
                let n = edge_u.cross(edge_v);
                let squared = n.length_squared();
                let area = squared.sqrt();
                let place = n / squared;
                if !(corner.is_finite() && area.is_finite() && area > 0.0 && place.is_finite()) {
                    return Err(invalid("a quad light needs a finite area above 0"));
                }
                let normal = n / area;
                let shape = Shape::Quad {
                    corner,
                    edge_u,
                    edge_v,
                    normal,
                    place,
                    area,
                };
                (shape, radiance)
            }
            Light::Sphere {
                center,
                radius,
                radiance,
            } => {
                let squared = radius * radius;
                if !(center.is_finite() && radius > 0.0 && squared > 0.0 && squared.is_finite()) {
                    return Err(invalid("a sphere light needs a finite radius above 0"));
                }
                (Shape::Sphere { center, radius }, radiance)
            }
            Light::SunDisk {
                direction,
                irradiance,
                angular_radius,
            } => {
                let direction = direction.normalize_or_zero();
                if direction == Vec3::ZERO {
                    return Err(invalid("a sun disk needs a direction"));
                }
                if !(angular_radius > 0.0 && angular_radius <= 1.5) {
                    return Err(invalid("the angular radius of a sun is in (0, 1.5]"));
                }
                let half = sin(0.5 * angular_radius);
                let one_minus_cos = 2.0 * half * half;
                // The irradiance of a disk of radiance L that faces the surface is π L sin².
                let sine = sin(angular_radius);
                let radiance = irradiance / (PI * sine * sine);
                if !(one_minus_cos > 0.0 && radiance_ok(irradiance) && radiance.is_finite()) {
                    return Err(invalid("sun irradiance or angular radius out of range"));
                }
                let shape = Shape::Sun {
                    direction,
                    one_minus_cos,
                };
                (shape, radiance)
            }
        };
        if !radiance_ok(radiance) {
            return Err(invalid("light radiance must be finite and not negative"));
        }
        Ok(Self { shape, radiance })
    }

    /// The distance to the body of the light along the ray with a unit direction.
    fn hit(&self, ray: &Ray, t_max: f32) -> Option<f32> {
        match self.shape {
            Shape::Quad {
                corner,
                edge_u,
                edge_v,
                normal,
                place,
                ..
            } => {
                let t = normal.dot(corner - ray.origin) / normal.dot(ray.dir);
                // A ray along the plane gives NaN or an infinity.
                if !(t > 0.0 && t < t_max) {
                    return None;
                }
                let p = ray.at(t) - corner;
                let a = place.dot(p.cross(edge_v));
                let b = place.dot(edge_u.cross(p));
                ((0.0..=1.0).contains(&a) && (0.0..=1.0).contains(&b)).then_some(t)
            }
            Shape::Sphere { center, radius } => {
                let from = ray.origin - center;
                let along = from.dot(ray.dir);
                // The squared distance of the center from the line keeps more digits than
                // the usual discriminant.
                let inside = radius * radius - (from - ray.dir * along).length_squared();
                if inside.is_nan() || inside < 0.0 {
                    return None;
                }
                let half = inside.sqrt();
                [-along - half, -along + half]
                    .into_iter()
                    .find(|&t| t > 0.0 && t < t_max)
            }
            Shape::Sun { .. } => None,
        }
    }

    /// Radiance that leaves the body at `ray.at(t)` towards the origin of the ray.
    fn emitted(&self, ray: &Ray, t: f32) -> Vec3 {
        let front = match self.shape {
            Shape::Quad { normal, .. } => normal.dot(ray.dir) < 0.0,
            Shape::Sphere { center, .. } => (ray.at(t) - center).dot(ray.dir) < 0.0,
            Shape::Sun { .. } => false,
        };
        if front {
            self.radiance
        } else {
            Vec3::ZERO
        }
    }

    /// The density with which [Emitter::sample] from `p` draws the direction `dir`, which
    /// meets the light in `target`. `target` only matters for a quad.
    fn pdf(&self, p: Vec3, dir: Vec3, target: Vec3) -> f32 {
        match self.shape {
            Shape::Quad { normal, area, .. } => {
                let to = target - p;
                let squared = to.length_squared();
                let cosine = -normal.dot(to) / squared.sqrt();
                if cosine > 0.0 {
                    squared / (cosine * area)
                } else {
                    0.0
                }
            }
            Shape::Sphere { center, radius } => {
                cone((center - p).length_squared(), radius).map_or(0.0, cone_density)
            }
            Shape::Sun {
                direction,
                one_minus_cos,
            } => {
                // The squared chord is 2 (1 - cos), and the difference keeps its digits.
                if (dir - direction).length_squared() <= 2.0 * one_minus_cos {
                    cone_density(one_minus_cos)
                } else {
                    0.0
                }
            }
        }
    }

    fn sample(&self, p: Vec3, u: f32, v: f32) -> Option<LightSample> {
        let sample = match self.shape {
            Shape::Quad {
                corner,
                edge_u,
                edge_v,
                ..
            } => {
                let target = corner + edge_u * u + edge_v * v;
                let dir = (target - p).normalize_or_zero();
                LightSample {
                    dir,
                    radiance: self.radiance,
                    pdf: self.pdf(p, dir, target),
                    target: Some(target),
                }
            }
            Shape::Sphere { center, radius } => {
                let to = center - p;
                let one_minus_cos = cone(to.length_squared(), radius)?;
                LightSample {
                    dir: in_cone(to.normalize_or_zero(), one_minus_cos, u, v),
                    radiance: self.radiance,
                    pdf: cone_density(one_minus_cos),
                    target: None,
                }
            }
            Shape::Sun {
                direction,
                one_minus_cos,
            } => LightSample {
                dir: in_cone(direction, one_minus_cos, u, v),
                radiance: self.radiance,
                pdf: cone_density(one_minus_cos),
                target: None,
            },
        };
        Some(sample)
    }
}

/// `1 - cos` of the half angle under which a ball of `radius` appears from the squared
/// distance `squared`. `None` inside the ball, which shows no glowing side.
fn cone(squared: f32, radius: f32) -> Option<f32> {
    let sine = radius * radius / squared;
    if !(sine > 0.0 && sine < 1.0) {
        return None;
    }
    // 1 - cos without the loss of digits of that difference.
    Some(sine / (1.0 + (1.0 - sine).sqrt()))
}

fn cone_density(one_minus_cos: f32) -> f32 {
    1.0 / (2.0 * PI * one_minus_cos)
}

/// A direction that is uniform in solid angle within a cone about the unit `axis`.
fn in_cone(axis: Vec3, one_minus_cos: f32, u: f32, v: f32) -> Vec3 {
    let fall = u * one_minus_cos;
    let z = 1.0 - fall;
    let r = max(fall * (2.0 - fall), 0.0).sqrt();
    let phi = 2.0 * PI * v;
    // A frame of the axis (Duff et al. 2017).
    let sign = 1.0_f32.copysign(axis.z);
    let a = -1.0 / (sign + axis.z);
    let b = axis.x * axis.y * a;
    let x = Vec3::new(1.0 + sign * axis.x * axis.x * a, sign * b, -sign * axis.x);
    let y = Vec3::new(b, sign + axis.y * axis.y * a, -axis.y);
    (x * (r * cos(phi)) + y * (r * sin(phi)) + axis * z).normalize_or(axis)
}

/// The lights of a scene: any number of [Light]s and at most one environment map.
///
/// Without either, the scene is black.
#[derive(Debug, Clone, Default)]
pub struct Lighting {
    emitters: Vec<Emitter>,
    environment: Option<EnvMap>,
}

impl Lighting {
    /// Adds a light. Values outside the ranges of its fields are
    /// [ErrorKind::InvalidInput].
    pub fn with_light(mut self, light: Light) -> io::Result<Self> {
        self.emitters.push(Emitter::new(light)?);
        Ok(self)
    }

    /// Sets the sky around the scene, seen by every ray that leaves it. It replaces an
    /// earlier one. A uniform sky is a map of one color.
    pub fn with_environment(mut self, environment: EnvMap) -> Self {
        self.environment = Some(environment);
        self
    }

    /// The number of lights that next-event estimation picks from.
    fn count(&self) -> usize {
        self.emitters.len() + usize::from(self.environment.is_some())
    }

    /// The nearest body of a light before `t_max`, and its distance.
    fn closest(&self, ray: &Ray, t_max: f32) -> Option<(usize, f32)> {
        let mut nearest = None;
        let mut limit = t_max;
        for (index, emitter) in self.emitters.iter().enumerate() {
            if let Some(t) = emitter.hit(ray, limit) {
                (nearest, limit) = (Some((index, t)), t);
            }
        }
        nearest
    }

    /// Whether the body of a light other than `skip` lies before `t_max`.
    fn blocks(&self, ray: &Ray, t_max: f32, skip: usize) -> bool {
        self.emitters
            .iter()
            .enumerate()
            .any(|(index, emitter)| index != skip && emitter.hit(ray, t_max).is_some())
    }

    /// A direction towards light number `index`. The environment is the last one.
    fn sample(&self, index: usize, p: Vec3, u: f32, v: f32) -> Option<LightSample> {
        match self.emitters.get(index) {
            Some(emitter) => emitter.sample(p, u, v),
            None => {
                let (dir, radiance, pdf) = self.environment.as_ref()?.sample_direction(u, v);
                Some(LightSample {
                    dir,
                    radiance,
                    pdf,
                    target: None,
                })
            }
        }
    }
}

/// Which of the two ways find a light from a surface. The other two are for comparisons and
/// tests: all three have the same mean, apart from the noise.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub enum Strategy {
    /// Next-event estimation and BSDF sampling, weighted by the power heuristic.
    #[default]
    Mis,
    /// Only next-event estimation. Lights still count in full after a mirror or glass.
    NextEvent,
    /// Only BSDF sampling.
    Bsdf,
}

/// Settings of a [PathTracer].
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct PathConfig {
    /// The most scatterings on a path, at most [MAX_DEPTH]. 0 shows only the lights and the
    /// sky, 1 adds direct light.
    pub max_depth: u32,
    /// The scatterings after which Russian roulette starts to end paths. A path survives
    /// with the largest channel of its throughput, kept within `0.05..=0.95`. A value of
    /// [PathConfig::max_depth] or more turns it off.
    pub roulette_depth: u32,
    pub strategy: Strategy,
    /// How far rays start from a surface, along its normal. Far from the origin the step
    /// grows to 16 times [f32::EPSILON] times the largest coordinate of the point, so that
    /// rounding does not put it back on the surface. Geometry closer to a surface than the
    /// step is passed by. Raise it for hit points that are less exact, such as those of a
    /// ray marcher. Finite and above 0.
    pub epsilon: f32,
}

impl Default for PathConfig {
    fn default() -> Self {
        Self {
            max_depth: 8,
            roulette_depth: 3,
            strategy: Strategy::Mis,
            epsilon: 1e-4,
        }
    }
}

impl PathConfig {
    /// Checks the ranges of the fields.
    pub fn validate(&self) -> io::Result<()> {
        if self.max_depth > MAX_DEPTH {
            return Err(invalid("max_depth is above 1024"));
        }
        if !(self.epsilon > 0.0 && self.epsilon.is_finite()) {
            return Err(invalid("epsilon must be finite and above 0"));
        }
        Ok(())
    }
}

/// The random numbers of one camera sample, from a counter and not from a state.
#[derive(Clone, Copy)]
struct Stream(u64);

impl Stream {
    fn new(id: SampleId, frame: u32) -> Self {
        let pixel = mix(u64::from(id.x) | (u64::from(id.y) << 32));
        Self(mix(
            pixel ^ (u64::from(id.sample) | (u64::from(frame) << 32))
        ))
    }

    /// Draw `dim` of vertex `bounce`, uniform in `[0, 1)`.
    fn draw(self, bounce: u32, dim: u32) -> f32 {
        let counter = ((u64::from(bounce) << 8) | u64::from(dim)) + 1;
        let bits = mix(self
            .0
            .wrapping_add(counter.wrapping_mul(0x9E37_79B9_7F4A_7C15)));
        (bits >> 40) as f32 / 16_777_216.0
    }
}

/// The finalizer of SplitMix64, a permutation of `u64`.
fn mix(mut z: u64) -> u64 {
    z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
    z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
    z ^ (z >> 31)
}

/// The weight of the first of two sampling densities by the power heuristic. It works on
/// their ratio, whose square cannot overflow.
fn power_heuristic(a: f32, b: f32) -> f32 {
    if a > b {
        let ratio = b / a;
        1.0 / (1.0 + ratio * ratio)
    } else if b > 0.0 {
        let ratio = a / b;
        ratio * ratio / (1.0 + ratio * ratio)
    } else {
        0.0
    }
}

fn largest(c: Vec3) -> f32 {
    max(max(c.x, c.y), c.z)
}

fn unit_color(c: Vec3) -> Vec3 {
    let channel = |x: f32| {
        if x.is_finite() {
            min(max(x, 0.0), 1.0)
        } else {
            1.0
        }
    };
    Vec3::new(channel(c.x), channel(c.y), channel(c.z))
}

fn add(sum: &mut Vec3, contribution: Vec3) {
    if contribution.is_finite() {
        // Finite terms can sum to an infinity.
        *sum = (*sum + contribution).min(Vec3::splat(f32::MAX));
    }
}

/// Where the next ray of a path starts, on the side of `dir`.
fn leave(p: Vec3, normal: Vec3, dir: Vec3, epsilon: f32) -> Vec3 {
    let size = max(max(p.x.abs(), p.y.abs()), p.z.abs());
    let step = normal * max(epsilon, STEP_PER_UNIT * size);
    if dir.dot(normal) < 0.0 {
        p - step
    } else {
        p + step
    }
}

/// Reflection or refraction at a smooth dielectric boundary, chosen by `u`, for a ray with
/// the unit direction `dir`. Returns the new direction and the factor on its radiance.
fn glass(dir: Vec3, normal: Vec3, ior: f32, tint: Vec3, u: f32) -> (Vec3, Vec3) {
    let ior = if ior.is_finite() {
        min(max(ior, 1.0), 3.0)
    } else {
        1.5
    };
    // Nothing to reflect. Below, `1 - cos²` of a grazing ray rounds to 1, which would.
    if ior == 1.0 {
        return (dir, unit_color(tint));
    }
    let entering = dir.dot(normal) < 0.0;
    let (normal, eta) = if entering {
        (normal, ior)
    } else {
        (-normal, 1.0 / ior)
    };
    let cos_in = min(max(-dir.dot(normal), 0.0), 1.0);
    let mut k = 1.0 - (1.0 - cos_in * cos_in) / (eta * eta);
    if k <= 0.0 {
        // Close to an index of 1 that difference loses `cos²`. The factored form keeps it.
        k = ((eta - 1.0) * (eta + 1.0) + cos_in * cos_in) / (eta * eta);
    }
    let (fresnel, cos_out) = if k > 0.0 {
        let cos_out = k.sqrt();
        let s = (cos_in - eta * cos_out) / (cos_in + eta * cos_out);
        let p = (eta * cos_in - cos_out) / (eta * cos_in + cos_out);
        (min(0.5 * (s * s + p * p), 1.0), cos_out)
    } else {
        // Total internal reflection.
        (1.0, 0.0)
    };
    if u < fresnel {
        (dir + normal * (2.0 * cos_in), Vec3::ONE)
    } else {
        // Radiance changes by the squared index on the way through, as in Bsdf.
        let through = dir / eta + normal * (cos_in / eta - cos_out);
        (through, unit_color(tint) / (eta * eta))
    }
}

/// A path tracer of one scene and its lights.
pub struct PathTracer<'a, S: PathScene + ?Sized> {
    scene: &'a S,
    lighting: &'a Lighting,
    config: PathConfig,
}

impl<'a, S: PathScene + ?Sized> PathTracer<'a, S> {
    /// Checks the settings, see [PathConfig::validate].
    pub fn new(scene: &'a S, lighting: &'a Lighting, config: PathConfig) -> io::Result<Self> {
        config.validate()?;
        Ok(Self {
            scene,
            lighting,
            config,
        })
    }

    /// The radiance of the frame through `camera`, as the mean of `render.samples` paths per
    /// pixel at the places of [sample_offset].
    pub fn render<B: ComputeBackend + ?Sized>(
        &self,
        backend: &B,
        camera: &Camera,
        render: RenderConfig,
    ) -> io::Result<HdrImage> {
        render.validate()?;
        let (width, height) = (render.width, render.height);
        let mut rgb = vec![Vec3::ZERO; pixel_count(width, height)?];
        let mut rows: Vec<&mut [Vec3]> = rgb.chunks_mut(width as usize).collect();
        let Ok(()) = try_for_each_in_order(backend, &mut rows, |y, row| {
            let y = y as u32;
            for (x, pixel) in (0..width).zip(row.iter_mut()) {
                let mut sum = [0.0_f64; 3];
                for sample in 0..render.samples {
                    let jitter = sample_offset(sample, render.samples).unwrap_or((0.5, 0.5));
                    let ray = camera.ray(x, y, width, height, jitter);
                    let value = self.radiance(&ray, SampleId { x, y, sample }, render.frame);
                    for (total, channel) in sum.iter_mut().zip(value.to_array()) {
                        *total += f64::from(channel);
                    }
                }
                let [r, g, b] = sum.map(|total| (total / f64::from(render.samples)) as f32);
                *pixel = Vec3::new(r, g, b);
            }
            Ok::<_, Infallible>(())
        });
        Ok(HdrImage { width, height, rgb })
    }

    /// One estimate of the radiance that arrives along `ray`, with the random numbers of
    /// `id` in `frame`. Its mean over many samples is the value of the pixel.
    pub fn radiance(&self, ray: &Ray, id: SampleId, frame: u32) -> Vec3 {
        let stream = Stream::new(id, frame);
        let mut ray = Ray::new(ray.origin, ray.dir);
        let mut sum = Vec3::ZERO;
        let mut throughput = Vec3::ONE;
        // The surface point that sampled `ray` and the density of that sample. None for a
        // camera ray and after a mirror or glass.
        let mut previous: Option<(Vec3, f32)> = None;
        if !ray.origin.is_finite() {
            return sum;
        }
        for bounce in 0..=self.config.max_depth {
            let hit = self.scene.intersect(&ray, f32::MAX);
            let limit = hit.map_or(f32::MAX, |hit| hit.t);
            if let Some((index, t)) = self.lighting.closest(&ray, limit) {
                let emitter = &self.lighting.emitters[index];
                let radiance = emitter.emitted(&ray, t);
                if radiance != Vec3::ZERO {
                    let weight = self.found(previous, |p| emitter.pdf(p, ray.dir, ray.at(t)));
                    add(&mut sum, throughput * radiance * weight);
                }
                break;
            }
            let Some(hit) = hit else {
                self.sky(&ray, previous, throughput, &mut sum);
                break;
            };
            if bounce == self.config.max_depth {
                break;
            }
            let p = hit.position;
            let normal = hit.normal.normalize_or_zero();
            if !p.is_finite() || normal == Vec3::ZERO {
                break;
            }
            let draw = |dim| stream.draw(bounce, dim);
            let dir = match self.scene.material(&hit) {
                PathMaterial::Layered(bsdf) => {
                    let wo = -ray.dir;
                    if self.config.strategy != Strategy::Bsdf {
                        let direct = self.next_event(&bsdf, p, normal, wo, &draw);
                        add(&mut sum, throughput * direct);
                    }
                    let u = Vec3::new(draw(LOBE), draw(BSDF_U), draw(BSDF_V));
                    let Some(sample) = bsdf.sample(normal, wo, u) else {
                        break;
                    };
                    throughput *= sample.weight;
                    previous = Some((p, sample.pdf));
                    sample.wi
                }
                PathMaterial::Mirror { reflectance } => {
                    throughput *= unit_color(reflectance);
                    previous = None;
                    ray.dir - normal * (2.0 * ray.dir.dot(normal))
                }
                PathMaterial::Glass { ior, tint } => {
                    let (dir, weight) = glass(ray.dir, normal, ior, tint, draw(LOBE));
                    throughput *= weight;
                    previous = None;
                    dir
                }
            };
            if !throughput.is_finite() || throughput == Vec3::ZERO {
                break;
            }
            let scattered = bounce + 1;
            if scattered >= self.config.roulette_depth && scattered < self.config.max_depth {
                let survive = min(max(largest(throughput), 0.05), 0.95);
                if draw(ROULETTE) >= survive {
                    break;
                }
                throughput /= survive;
            }
            ray = Ray::new(leave(p, normal, dir, self.config.epsilon), dir);
        }
        sum
    }

    /// The weight of a light that a path ran into. `density` is that of the light from the
    /// point that sampled the ray.
    fn found(&self, previous: Option<(Vec3, f32)>, density: impl FnOnce(Vec3) -> f32) -> f32 {
        let Some((p, bsdf_pdf)) = previous else {
            return 1.0;
        };
        match self.config.strategy {
            Strategy::Bsdf => 1.0,
            Strategy::NextEvent => 0.0,
            Strategy::Mis => {
                power_heuristic(bsdf_pdf, density(p) / self.lighting.count().max(1) as f32)
            }
        }
    }

    /// Adds the light of a ray that leaves the scene: the environment and every sun that
    /// covers its direction.
    fn sky(&self, ray: &Ray, previous: Option<(Vec3, f32)>, throughput: Vec3, sum: &mut Vec3) {
        if let Some(environment) = &self.lighting.environment {
            let weight = self.found(previous, |_| environment.pdf(ray.dir));
            add(sum, throughput * environment.sample(ray.dir) * weight);
        }
        for emitter in &self.lighting.emitters {
            if matches!(emitter.shape, Shape::Sun { .. }) {
                let density = emitter.pdf(Vec3::ZERO, ray.dir, Vec3::ZERO);
                if density > 0.0 {
                    let weight = self.found(previous, |_| density);
                    add(sum, throughput * emitter.radiance * weight);
                }
            }
        }
    }

    /// The light that one picked light sends over the surface at `p` to `wo`.
    fn next_event(
        &self,
        bsdf: &Bsdf,
        p: Vec3,
        normal: Vec3,
        wo: Vec3,
        draw: &impl Fn(u32) -> f32,
    ) -> Vec3 {
        let count = self.lighting.count();
        if count == 0 {
            return Vec3::ZERO;
        }
        let index = ((draw(PICK_LIGHT) * count as f32) as usize).min(count - 1);
        let Some(light) = self.lighting.sample(index, p, draw(LIGHT_U), draw(LIGHT_V)) else {
            return Vec3::ZERO;
        };
        let density = light.pdf / count as f32;
        if !(density > 0.0 && density.is_finite()) || light.radiance == Vec3::ZERO {
            return Vec3::ZERO;
        }
        let value = bsdf.eval(normal, wo, light.dir);
        if value == Vec3::ZERO {
            return Vec3::ZERO;
        }
        let origin = leave(p, normal, light.dir, self.config.epsilon);
        let (shadow, reach) = match (light.target, self.lighting.emitters.get(index)) {
            (Some(target), _) => {
                let to = target - origin;
                (Ray::new(origin, to), to.length() * SHORT_OF_LIGHT)
            }
            (None, Some(emitter)) => {
                let shadow = Ray::new(origin, light.dir);
                let reach = match emitter.shape {
                    // A direction at the rim can miss the ball by rounding.
                    Shape::Sphere { center, .. } => {
                        emitter
                            .hit(&shadow, f32::MAX)
                            .unwrap_or_else(|| (center - origin).dot(shadow.dir))
                            * SHORT_OF_LIGHT
                    }
                    _ => f32::MAX,
                };
                (shadow, reach)
            }
            (None, None) => (Ray::new(origin, light.dir), f32::MAX),
        };
        if self.lighting.blocks(&shadow, reach, index) || self.scene.occluded(&shadow, reach) {
            return Vec3::ZERO;
        }
        let weight = match self.config.strategy {
            Strategy::Mis => power_heuristic(density, bsdf.pdf(normal, wo, light.dir)),
            _ => 1.0,
        };
        value * light.radiance * (normal.dot(light.dir).abs() * weight / density)
    }
}

fn invalid(what: &str) -> io::Error {
    io::Error::new(ErrorKind::InvalidInput, what)
}

#[cfg(test)]
mod tests {
    use super::*;

    /// `1 - cos²` of a grazing ray rounds to 1, which must not turn the ray back.
    #[test]
    fn a_grazing_ray_passes_straight_through_an_index_of_1() {
        let tint = Vec3::new(1.0, 0.5, 0.25);
        for y in [-1e-4, 1e-4] {
            let dir = Vec3::new(1.0, y, 0.0).normalize();
            // A draw of 0 reflects if there is any reflectance at all.
            assert_eq!(glass(dir, Vec3::Y, 1.0, tint, 0.0), (dir, tint), "{y}");
        }
    }

    /// Leaving an index just above 1, a ray above the critical angle is partly let through.
    #[test]
    fn an_index_close_to_1_does_not_reflect_all_of_a_grazing_ray() {
        // cos² of 2.5e-7 is above the critical 2.4e-7.
        let dir = Vec3::new(1.0, 5e-4, 0.0).normalize();
        let (through, weight) = glass(dir, Vec3::Y, 1.0 + f32::EPSILON, Vec3::ONE, 0.9);
        assert!(through.y > 0.0 && through.y < dir.y, "{through}");
        assert!((weight - Vec3::ONE).abs().max_element() < 1e-6, "{weight}");
    }
}
