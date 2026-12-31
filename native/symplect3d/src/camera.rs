//! Physically based pinhole camera with orbital and macro glide trajectories, and a thin
//! lens for depth of field.

use std::f32::consts::TAU;
use std::io::{self, ErrorKind};

use glam::{Vec2, Vec3};

use crate::math::portable::{cos, sin, tan};
use crate::math::Ray;
use crate::sampling::RayCone;

/// Camera with orthonormal basis and vertical field-of-view.
#[derive(Debug, Clone, Copy)]
pub struct Camera {
    pub position: Vec3,
    pub forward: Vec3,
    pub right: Vec3,
    pub up: Vec3,
    pub tan_half_fov: f32,
}

/// `v` with length 1. `None` if `v` is not finite, or so short that its square is zero.
fn unit(v: Vec3) -> Option<Vec3> {
    // The square of a length from about 1.8e19 on is infinite. Scale such a vector first.
    let scaled = || {
        let largest = v.abs().max_element();
        (v.is_finite() && largest > 1.0).then(|| (v / largest).normalize())
    };
    v.try_normalize().or_else(scaled)
}

impl Camera {
    /// Creates a camera looking from position toward target. A coincident target
    /// defaults to -Z. A parallel up vector gets a perpendicular replacement.
    pub fn look_at(position: Vec3, target: Vec3, world_up: Vec3, vfov_deg: f32) -> Self {
        let mut to = target - position;
        if !to.is_finite() {
            // Two finite points can be further apart than the largest f32.
            to = target * 0.5 - position * 0.5;
        }
        let forward = unit(to).unwrap_or(Vec3::NEG_Z);
        let side = forward.cross(unit(world_up).unwrap_or(Vec3::ZERO));
        // The cross product of nearly parallel vectors is only rounding error and can
        // point anywhere. Otherwise drop its residue along the view direction.
        let right = if side.length_squared() > 1e-12 {
            (side - forward * forward.dot(side)).normalize()
        } else {
            forward.any_orthonormal_vector()
        };
        let up = right.cross(forward).normalize();
        let fov = if vfov_deg.is_finite() {
            vfov_deg.clamp(0.01, 179.99)
        } else {
            45.0
        };
        let tan_half_fov = tan(0.5 * fov.to_radians());
        Self {
            position,
            forward,
            right,
            up,
            tan_half_fov,
        }
    }

    /// Generates a primary world-space ray for pixel coordinates (px, py) in [0, width) x [0, height).
    #[inline]
    pub fn ray(&self, px: u32, py: u32, width: u32, height: u32, jitter: (f32, f32)) -> Ray {
        Ray {
            origin: self.position,
            dir: self.view(px, py, width, height, jitter).normalize(),
        }
    }

    /// The direction of [Self::ray] before it gets length 1. Its part along
    /// [Self::forward] is 1, so `position + view * depth` lies at that depth.
    #[inline]
    fn view(&self, px: u32, py: u32, width: u32, height: u32, jitter: (f32, f32)) -> Vec3 {
        let (width, height) = (width.max(1), height.max(1));
        let aspect = width as f32 / height as f32;
        let ndc_x = ((px as f32 + jitter.0) / width as f32) * 2.0 - 1.0;
        let ndc_y = 1.0 - ((py as f32 + jitter.1) / height as f32) * 2.0;
        self.forward
            + self.right * (ndc_x * aspect * self.tan_half_fov)
            + self.up * (ndc_y * self.tan_half_fov)
    }

    /// Like [Self::ray], from a point of the opening of `lens` instead of its center.
    /// `on_lens` chooses the point, see [Lens::point]. All rays of one image point meet at
    /// the depth [Lens::focus_distance], measured along [Self::forward] and not along the
    /// ray. The center of the lens and a closed lens give the bits of [Self::ray].
    ///
    /// The arguments before `lens` are those of [Self::ray]. An invalid lens, see
    /// [Lens::validate], can give a ray that is not finite.
    #[inline]
    #[allow(clippy::too_many_arguments)] // Those of ray and two more.
    pub fn ray_with_lens(
        &self,
        px: u32,
        py: u32,
        width: u32,
        height: u32,
        jitter: (f32, f32),
        lens: &Lens,
        on_lens: (f32, f32),
    ) -> Ray {
        let offset = lens.point(on_lens);
        if offset == Vec2::ZERO {
            return self.ray(px, py, width, height, jitter);
        }
        let offset = self.right * offset.x + self.up * offset.y;
        let view = self.view(px, py, width, height, jitter);
        // The way to the point in focus, divided by its depth, which may be infinite.
        Ray {
            origin: self.position + offset,
            dir: (view - offset / lens.focus_distance).normalize(),
        }
    }

    /// The beam of one pixel of a picture with `height` rows, for [RayCone::footprint] of the
    /// hits of [Self::ray]. Its angle is that of a pixel in the middle of the picture. Those
    /// at the border see a little less.
    #[inline]
    pub fn ray_cone(&self, height: u32) -> RayCone {
        RayCone {
            width: 0.0,
            spread: 2.0 * self.tan_half_fov / height.max(1) as f32,
        }
    }

    /// Depth of `point` along the view in m, as in the Z of [Self::project]. It differs from
    /// the distance along a ray, [Hit::t](crate::sdf::Hit::t), except in the middle of the
    /// picture. A [Lens::focus_distance] is such a depth.
    #[inline]
    pub fn depth_of(&self, point: Vec3) -> f32 {
        (point - self.position).dot(self.forward)
    }

    /// Where `point` appears in a picture: the inverse of [Camera::ray]. X and Y are in
    /// pixels from the top left corner, so the centre of the first pixel lies at 0.5, and Z
    /// is the depth in m along the view. Points outside the picture get coordinates outside
    /// it. `None` if the point is not in front of the camera or a result is not finite.
    /// A width or height of 0 counts as 1. It does not test whether a surface hides the
    /// point, and far from the origin the precision of `f32` positions limits the result.
    ///
    /// ```
    /// use symplect3d::camera::Camera;
    /// use symplect3d::glam::Vec3;
    ///
    /// let camera = Camera::look_at(Vec3::new(0.0, 1.0, 4.0), Vec3::Y, Vec3::Y, 45.0);
    /// // Place a label 8 pixels above the top of a 2 m post.
    /// let (width, height) = (1280, 720);
    /// if let Some(top) = camera.project(Vec3::new(0.0, 2.0, 0.0), width, height) {
    ///     let (x, y) = (top.x, top.y - 8.0);
    ///     assert!((x - 640.0).abs() < 0.01 && y > 0.0 && y < 360.0);
    /// }
    /// // Nothing behind the camera appears in the picture.
    /// assert_eq!(camera.project(Vec3::new(0.0, 1.0, 5.0), width, height), None);
    /// ```
    #[inline]
    pub fn project(&self, point: Vec3, width: u32, height: u32) -> Option<Vec3> {
        let (width, height) = (width.max(1) as f32, height.max(1) as f32);
        let to = point - self.position;
        let depth = to.dot(self.forward);
        // Width of half the picture height at this depth.
        let unit = depth * self.tan_half_fov;
        let x = to.dot(self.right) * height / (width * unit);
        let y = to.dot(self.up) / unit;
        let pixel = Vec3::new((x + 1.0) * 0.5 * width, (1.0 - y) * 0.5 * height, depth);
        // An infinite point ahead would pass the first test alone.
        (unit > 0.0 && pixel.is_finite()).then_some(pixel)
    }
}

/// A thin lens for [RenderOptions::lens](crate::render::RenderOptions::lens). It blurs what
/// lies before or behind the plane in focus.
///
/// ```
/// use symplect3d::camera::{Camera, Lens};
/// use symplect3d::glam::Vec3;
///
/// let camera = Camera::look_at(Vec3::new(0.0, 1.0, 4.0), Vec3::Y, Vec3::Y, 30.0);
/// // An 85 mm lens at f/1.8 with 9 blades, focused on a point of the scene.
/// let lens = Lens::from_f_stop(85.0, 1.8)
///     .focused_at(camera.depth_of(Vec3::new(0.4, 1.2, 0.5)))
///     .with_blades(9, 0.0);
/// assert!(lens.validate().is_ok());
/// ```
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Lens {
    /// Radius of the opening in m. 0 is a pinhole, which has no blur.
    pub aperture_radius: f32,
    /// Depth of the plane in focus in m, along the view of the camera and not along the ray.
    /// [Camera::depth_of] gives it for a point. It may be infinite.
    pub focus_distance: f32,
    /// 0 for a round opening, or 3 to 16 for a polygon with this many corners.
    pub blades: u8,
    /// Angle of the first corner of the polygon in radians, from the right of the camera
    /// toward its up. A light behind the plane in focus shows the opening like this. One in
    /// front of the plane shows it upside down.
    pub blade_rotation: f32,
}

impl Lens {
    /// A round opening for a focal length in mm and an f-number, focused at infinity.
    /// The focal length sets only the size of the opening, `focal_mm / (2 * f_number)`. The
    /// field of view stays that of the [Camera].
    pub fn from_f_stop(focal_mm: f32, f_number: f32) -> Self {
        Self {
            aperture_radius: focal_mm / (2000.0 * f_number),
            focus_distance: f32::INFINITY,
            blades: 0,
            blade_rotation: 0.0,
        }
    }

    /// Sets [Self::focus_distance].
    pub fn focused_at(mut self, depth: f32) -> Self {
        self.focus_distance = depth;
        self
    }

    /// Sets [Self::blades] and [Self::blade_rotation].
    pub fn with_blades(mut self, blades: u8, rotation: f32) -> Self {
        (self.blades, self.blade_rotation) = (blades, rotation);
        self
    }

    /// Checks the ranges of all fields. The opening may be at most a million times as wide
    /// as the distance to the plane in focus.
    pub fn validate(&self) -> io::Result<()> {
        let fail = |message| Err(io::Error::new(ErrorKind::InvalidInput, message));
        if !(self.aperture_radius.is_finite() && self.aperture_radius >= 0.0) {
            return fail("the lens needs a finite aperture radius of at least 0");
        }
        // Also false for NaN.
        if !(self.focus_distance > 0.0 && self.aperture_radius / self.focus_distance <= 1e6) {
            return fail("the focus distance is not positive or far below the aperture radius");
        }
        if !matches!(self.blades, 0 | 3..=16) {
            return fail("a lens has 0 or 3 to 16 blades");
        }
        if !self.blade_rotation.is_finite() {
            return fail("the blade rotation is not finite");
        }
        Ok(())
    }

    /// The point of the opening for two numbers in `[0, 1]`, in m to the right and up from
    /// its center. Equal areas of the unit square get equal areas of the opening, and
    /// neighbors stay neighbors (Shirley and Chiu 1997). `(0.5, 0.5)` gives exactly zero.
    #[inline]
    pub fn point(&self, (u, v): (f32, f32)) -> Vec2 {
        let (a, b) = (2.0 * u - 1.0, 2.0 * v - 1.0);
        if self.aperture_radius == 0.0 || (a == 0.0 && b == 0.0) {
            return Vec2::ZERO;
        }
        // Concentric squares become concentric rings. The angle is a part of a full turn.
        let (radius, turn) = if a.abs() > b.abs() {
            (a, 0.125 * (b / a))
        } else {
            (b, 0.25 - 0.125 * (a / b))
        };
        let corner = |turn: f32| {
            let angle = TAU * turn + self.blade_rotation;
            Vec2::new(cos(angle), sin(angle))
        };
        if self.blades == 0 {
            // A negative radius is the opposite side.
            return corner(turn) * (radius * self.aperture_radius);
        }
        // Rings of the polygon instead of the circle: the angle walks along the edges.
        let turn = if radius < 0.0 { turn + 0.5 } else { turn };
        let turn = if turn < 0.0 { turn + 1.0 } else { turn };
        let sides = f32::from(self.blades);
        let side = ((turn * sides) as u32).min(u32::from(self.blades) - 1) as f32;
        let along = turn * sides - side;
        let edge = corner(side / sides) * (1.0 - along) + corner((side + 1.0) / sides) * along;
        edge * (radius.abs() * self.aperture_radius)
    }
}

/// Smooth orbital camera trajectory around a focal point.
#[derive(Debug, Clone, Copy)]
pub struct OrbitTrajectory {
    pub target: Vec3,
    pub radius: f32,
    pub height: f32,
    pub start_angle_deg: f32,
    pub angular_speed_deg_per_sec: f32,
    pub vfov_deg: f32,
}

impl OrbitTrajectory {
    pub fn camera_at(&self, time_sec: f32) -> Camera {
        let angle = (self.start_angle_deg + self.angular_speed_deg_per_sec * time_sec).to_radians();
        let pos = self.target
            + Vec3::new(
                self.radius * cos(angle),
                self.height,
                self.radius * sin(angle),
            );
        Camera::look_at(pos, self.target, Vec3::Y, self.vfov_deg)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::math::hash2;

    #[test]
    fn coincident_targets_and_parallel_up_have_finite_orthonormal_bases() {
        for target in [Vec3::ZERO, Vec3::Y, -Vec3::Y] {
            let cam = Camera::look_at(Vec3::ZERO, target, Vec3::Y, f32::NAN);
            assert!(
                cam.forward.is_normalized() && cam.up.is_normalized() && cam.right.is_normalized()
            );
            assert!(cam.forward.dot(cam.right).abs() < 1e-5);
            assert!(cam.ray(0, 0, 1, 1, (0.5, 0.5)).dir.is_normalized());
        }
    }

    #[test]
    fn off_axis_parallel_up_vectors_keep_an_orthogonal_basis() {
        for i in 0..512 {
            let dir = Vec3::new(hash2(i, 0), hash2(i, 1), hash2(i, 2)) - Vec3::splat(0.5);
            for up in [dir, dir * 3.7, dir * -0.31, dir + Vec3::X * 1e-5] {
                let cam = Camera::look_at(Vec3::ZERO, dir, up, 45.0);
                assert!(cam.right.is_normalized() && cam.up.is_normalized());
                for (a, b) in [
                    (cam.forward, cam.right),
                    (cam.forward, cam.up),
                    (cam.right, cam.up),
                ] {
                    assert!(a.dot(b).abs() < 1e-5, "{dir} with up {up}");
                }
            }
        }
        // A steep but valid view keeps the horizon implied by its up vector.
        let cam = Camera::look_at(Vec3::new(0.0, 100.0, 0.01), Vec3::ZERO, Vec3::Y, 45.0);
        assert!(cam.right.x > 0.999);
    }

    #[test]
    fn center_ray_points_at_target() {
        let cam = Camera::look_at(
            Vec3::new(0.0, 2.0, -5.0),
            Vec3::new(0.0, 2.0, 0.0),
            Vec3::Y,
            45.0,
        );
        let r = cam.ray(50, 50, 100, 100, (0.0, 0.0));
        assert!((r.dir - Vec3::Z).length() < 1e-4);
    }
}
