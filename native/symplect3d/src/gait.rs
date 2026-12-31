//! Procedural walking and jogging motion for cameras, cloth rigs and avatars.
//!
//! **This is synthetic artistic kinematics.** The curves are a few sinusoids chosen to look
//! plausible. They were not measured, fitted or validated against people, and are not
//! biomechanical or clinical data.
//!
//! ```
//! use symplect3d::gait::{Gait, GaitConfig};
//! let gait = Gait::new(GaitConfig::walk())?;
//! let step = gait.sample(1.25)?;
//! assert!(step.position.z > 1.0 && step.specific_force[1] < 0.0);
//! # Ok::<(), symplect3d::gait::GaitError>(())
//! ```
//!
//! # Frames
//!
//! The world has +y up, the walker heads towards +z and +x is to their left. The thorax
//! frame has the same axes when the walker stands upright. [GaitSample::orientation] turns a
//! thorax vector into a world vector.
//!
//! # Driving other things
//!
//! - A camera: put it at [GaitSample::position] plus `orientation * offset`.
//! - [`cloth::ClothStep`](crate::cloth::ClothStep): to simulate a sheet in the thorax
//!   frame, set `gravity` to [GaitSample::specific_force]. This leaves out the forces of the
//!   rotation.
//! - `soft_tissue::SwayModel` (feature `adult-motion`, adult avatars only):
//!   `model.step(dt, ThoraxDrive::from(&sample))`.
//!
//! # Determinism
//!
//! A sample depends only on the configuration and the time, so frames can be drawn in any
//! order, and its bits are the same on every platform.
//! The phase is computed in `f64`, but [GaitSample::position] is `f32` and `z` keeps growing:
//! after an hour of walking, about 4 km away, it resolves only about 0.5 mm.

use glam::{Mat3, Vec3};

use crate::math::portable::{cos, sin};

const GRAVITY: f32 = 9.80665;
const TAU: f32 = std::f32::consts::TAU;
/// The largest time in seconds, before or after zero.
pub const MAX_TIME_S: f64 = 1e6;

/// Shape of a gait cycle. A *stride* is two steps, one of each foot.
///
/// Start from [GaitConfig::walk], [GaitConfig::brisk_walk] or [GaitConfig::jog] and change
/// what you need. Angles are in radians and amplitudes are half of the peak-to-peak move.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct GaitConfig {
    /// Steps per minute, `30..=240`.
    pub cadence_spm: f32,
    /// Distance covered in one stride in m, `0..=4`. Zero walks on the spot.
    pub stride_length_m: f32,
    /// Mean height of the thorax in m, `0..=3`.
    pub thorax_height_m: f32,
    /// Mean height of the pelvis in m, `0..=3`.
    pub pelvis_height_m: f32,
    /// Vertical bounce in m, `0..=0.15`. It happens once per step. The vertical acceleration
    /// that follows from it must not exceed gravity.
    pub bounce_m: f32,
    /// Part of a step after the foot strike at which the body is lowest, `0..=1`.
    pub bounce_low: f32,
    /// Back and forth surge around the mean speed in m, `0..=0.1`, once per step.
    pub surge_m: f32,
    /// Side to side move of the thorax in m, `0..=0.2`, once per stride.
    pub sway_m: f32,
    /// Side to side move of the pelvis in m, `0..=0.2`, once per stride.
    pub pelvis_sway_m: f32,
    /// Turn of the thorax about the vertical, `0..=0.5`, once per stride.
    pub yaw_rad: f32,
    /// Nod of the thorax about its left axis, `0..=0.5`, once per step.
    pub pitch_rad: f32,
    /// Tilt of the thorax to the side, `0..=0.5`, once per stride.
    pub roll_rad: f32,
    /// Constant forward lean of the thorax, `-0.5..=0.5`.
    pub lean_rad: f32,
    /// Turn of the pelvis about the vertical, `0..=0.5`, against the thorax.
    pub pelvis_yaw_rad: f32,
    /// Tilt of the pelvis to the side, `0..=0.5`.
    pub pelvis_roll_rad: f32,
    /// Size of the arm swing, `0..=1`.
    pub arm_swing: f32,
}

impl GaitConfig {
    /// An easy walk: 108 steps per minute at about 1.2 m/s.
    pub const fn walk() -> Self {
        Self {
            cadence_spm: 108.0,
            stride_length_m: 1.35,
            thorax_height_m: 1.30,
            pelvis_height_m: 0.95,
            bounce_m: 0.020,
            bounce_low: 0.0,
            surge_m: 0.008,
            sway_m: 0.020,
            pelvis_sway_m: 0.030,
            yaw_rad: 0.070,
            pitch_rad: 0.015,
            roll_rad: 0.025,
            lean_rad: 0.040,
            pelvis_yaw_rad: 0.090,
            pelvis_roll_rad: 0.070,
            arm_swing: 0.45,
        }
    }

    /// A brisk walk: 128 steps per minute at about 1.7 m/s.
    pub const fn brisk_walk() -> Self {
        Self {
            cadence_spm: 128.0,
            stride_length_m: 1.60,
            bounce_m: 0.026,
            surge_m: 0.010,
            sway_m: 0.016,
            pelvis_sway_m: 0.025,
            yaw_rad: 0.100,
            pitch_rad: 0.022,
            lean_rad: 0.080,
            pelvis_yaw_rad: 0.130,
            arm_swing: 0.65,
            ..Self::walk()
        }
    }

    /// A jog: 162 steps per minute at about 2.7 m/s. The body is lowest in the stance, about
    /// a quarter of a step after the foot strike.
    pub const fn jog() -> Self {
        Self {
            cadence_spm: 162.0,
            stride_length_m: 2.00,
            bounce_m: 0.030,
            bounce_low: 0.25,
            surge_m: 0.012,
            sway_m: 0.012,
            pelvis_sway_m: 0.018,
            yaw_rad: 0.130,
            pitch_rad: 0.030,
            roll_rad: 0.030,
            lean_rad: 0.140,
            pelvis_yaw_rad: 0.110,
            pelvis_roll_rad: 0.080,
            arm_swing: 0.90,
            ..Self::walk()
        }
    }

    /// Mean forward speed in m/s.
    pub fn speed(&self) -> f32 {
        self.stride_length_m * (self.cadence_spm / 120.0)
    }

    fn validate(&self) -> Result<(), GaitError> {
        let fields: [(&'static str, f32, f32, f32); 16] = [
            ("cadence_spm", self.cadence_spm, 30.0, 240.0),
            ("stride_length_m", self.stride_length_m, 0.0, 4.0),
            ("thorax_height_m", self.thorax_height_m, 0.0, 3.0),
            ("pelvis_height_m", self.pelvis_height_m, 0.0, 3.0),
            ("bounce_m", self.bounce_m, 0.0, 0.15),
            ("bounce_low", self.bounce_low, 0.0, 1.0),
            ("surge_m", self.surge_m, 0.0, 0.1),
            ("sway_m", self.sway_m, 0.0, 0.2),
            ("pelvis_sway_m", self.pelvis_sway_m, 0.0, 0.2),
            ("yaw_rad", self.yaw_rad, 0.0, 0.5),
            ("pitch_rad", self.pitch_rad, 0.0, 0.5),
            ("roll_rad", self.roll_rad, 0.0, 0.5),
            ("lean_rad", self.lean_rad, -0.5, 0.5),
            ("pelvis_yaw_rad", self.pelvis_yaw_rad, 0.0, 0.5),
            ("pelvis_roll_rad", self.pelvis_roll_rad, 0.0, 0.5),
            ("arm_swing", self.arm_swing, 0.0, 1.0),
        ];
        for (name, value, low, high) in fields {
            if !(low..=high).contains(&value) {
                return Err(GaitError::InvalidConfig(name));
            }
        }
        let step_rate = TAU * (self.cadence_spm / 60.0);
        if self.bounce_m * step_rate * step_rate > GRAVITY {
            return Err(GaitError::ExceedsGravity);
        }
        Ok(())
    }
}

/// Why a [Gait] was refused.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum GaitError {
    /// The named field of [GaitConfig] is not finite or outside its range.
    InvalidConfig(&'static str),
    /// `bounce_m` at this cadence would pull the body down faster than gravity can.
    ExceedsGravity,
    /// The time is not finite or farther than [MAX_TIME_S] from zero.
    InvalidTime,
}

impl std::fmt::Display for GaitError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::InvalidConfig(name) => write!(f, "gait field {name} is out of range"),
            Self::ExceedsGravity => {
                f.write_str("gait bounce needs a downward acceleration beyond gravity")
            }
            Self::InvalidTime => f.write_str("gait time must be finite and within 1e6 seconds"),
        }
    }
}

impl std::error::Error for GaitError {}

/// A foot of the walker.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Foot {
    Left,
    Right,
}

/// The walker at one moment.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct GaitSample {
    /// Thorax position in the world in m.
    pub position: Vec3,
    /// Thorax velocity in the world in m/s.
    pub velocity: Vec3,
    /// Thorax acceleration in the world in m/s².
    pub acceleration: Vec3,
    /// Turns thorax vectors into world vectors.
    pub orientation: Mat3,
    /// Gravity minus acceleration in the thorax frame in m/s². Standing still it is
    /// `[0, -9.80665, 0]`.
    pub specific_force: [f32; 3],
    /// Angular velocity of the thorax in the thorax frame in rad/s.
    pub angular_velocity: [f32; 3],
    /// Angular acceleration of the thorax in the thorax frame in rad/s².
    pub angular_acceleration: [f32; 3],
    /// Pelvis position in the world in m.
    pub pelvis_position: Vec3,
    /// Turn of the pelvis about the vertical in rad. Positive turns to the left.
    pub pelvis_yaw: f32,
    /// Tilt of the pelvis in rad. Positive raises its left side.
    pub pelvis_roll: f32,
    /// Arm swing from -1 to 1. Positive means that the left arm is forward.
    pub arm_swing: f32,
    /// Place in the stride in `0..1`: 0 is a left foot strike and 0.5 a right one.
    pub stride_phase: f32,
    /// Place in the step in `0..1`, 0 at either foot strike.
    pub step_phase: f32,
    /// Number of the step since time zero. A change marks a foot strike, so it can trigger
    /// footstep sounds or prints.
    pub step_index: i64,
    /// The foot of the latest strike.
    pub foot: Foot,
}

/// The largest f32 below 1 and below 0.5.
const BELOW_ONE: f32 = 1.0 - f32::EPSILON / 2.0;
const BELOW_HALF: f32 = 0.5 - f32::EPSILON / 4.0;

/// A validated gait. See the [module documentation](self).
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Gait {
    config: GaitConfig,
}

impl Gait {
    /// Checks every field of `config`.
    pub fn new(config: GaitConfig) -> Result<Self, GaitError> {
        config.validate()?;
        Ok(Self { config })
    }

    /// The configuration in use.
    pub fn config(&self) -> &GaitConfig {
        &self.config
    }

    /// The walker `time_s` seconds after a left foot strike at the origin.
    pub fn sample(&self, time_s: f64) -> Result<GaitSample, GaitError> {
        if !(-MAX_TIME_S..=MAX_TIME_S).contains(&time_s) {
            return Err(GaitError::InvalidTime);
        }
        let c = &self.config;
        // The phase is reduced in f64, so it stays sharp after hours.
        let stride_hz = f64::from(c.cadence_spm) / 120.0;
        let strides = time_s * stride_hz;
        let steps = strides * 2.0;
        let step_index = steps.floor() as i64;
        // Rounding to f32 can reach the next strike, for example at a time computed as a
        // strike time. Both phases stay before it, so that they agree with the step.
        let step_phase = ((steps - steps.floor()) as f32).min(BELOW_ONE);
        let (first, last) = if step_index.rem_euclid(2) == 0 {
            (0.0, BELOW_HALF)
        } else {
            (0.5, BELOW_ONE)
        };
        let phase = ((strides - strides.floor()) as f32).clamp(first, last);

        // Rates per stride (w) and per step (w2), and their sines and cosines.
        let w = TAU * (c.cadence_spm / 120.0);
        let w2 = 2.0 * w;
        let angle = TAU * phase;
        let (s1, c1) = (sin(angle), cos(angle));
        let (s2, c2) = (sin(2.0 * angle), cos(2.0 * angle));
        let delayed = 2.0 * angle - TAU * c.bounce_low;
        let (sd, cd) = (sin(delayed), cos(delayed));

        let forward = (f64::from(c.stride_length_m) * stride_hz * time_s) as f32 + c.surge_m * s2;
        let position = Vec3::new(c.sway_m * s1, c.thorax_height_m - c.bounce_m * cd, forward);
        let velocity = Vec3::new(
            c.sway_m * w * c1,
            c.bounce_m * w2 * sd,
            c.speed() + c.surge_m * w2 * c2,
        );
        let acceleration = Vec3::new(
            -c.sway_m * w * w * s1,
            c.bounce_m * w2 * w2 * cd,
            -c.surge_m * w2 * w2 * s2,
        );

        // Yaw, pitch and roll with their first two derivatives.
        let yaw = [c.yaw_rad * c1, -c.yaw_rad * w * s1, -c.yaw_rad * w * w * c1];
        let pitch = [
            c.lean_rad + c.pitch_rad * cd,
            -c.pitch_rad * w2 * sd,
            -c.pitch_rad * w2 * w2 * cd,
        ];
        let roll = [
            -c.roll_rad * s1,
            -c.roll_rad * w * c1,
            c.roll_rad * w * w * s1,
        ];
        let turn = Turn::new(yaw[0], pitch[0], roll[0]);
        let orientation = turn.matrix();
        let force = orientation.transpose() * (Vec3::new(0.0, -GRAVITY, 0.0) - acceleration);
        let (angular_velocity, angular_acceleration) = turn.rates(yaw, pitch, roll);

        Ok(GaitSample {
            position,
            velocity,
            acceleration,
            orientation,
            specific_force: force.to_array(),
            angular_velocity,
            angular_acceleration,
            pelvis_position: Vec3::new(
                c.pelvis_sway_m * s1,
                c.pelvis_height_m - c.bounce_m * cd,
                forward,
            ),
            pelvis_yaw: -c.pelvis_yaw_rad * c1,
            pelvis_roll: c.pelvis_roll_rad * s1,
            arm_swing: -c.arm_swing * c1,
            stride_phase: phase,
            step_phase,
            step_index,
            foot: if step_index.rem_euclid(2) == 0 {
                Foot::Left
            } else {
                Foot::Right
            },
        })
    }
}

/// Sines and cosines of the rotation `Ry(yaw) * Rx(pitch) * Rz(roll)`.
struct Turn {
    sy: f32,
    cy: f32,
    sp: f32,
    cp: f32,
    sr: f32,
    cr: f32,
}

impl Turn {
    fn new(yaw: f32, pitch: f32, roll: f32) -> Self {
        Self {
            sy: sin(yaw),
            cy: cos(yaw),
            sp: sin(pitch),
            cp: cos(pitch),
            sr: sin(roll),
            cr: cos(roll),
        }
    }

    fn matrix(&self) -> Mat3 {
        let Self {
            sy,
            cy,
            sp,
            cp,
            sr,
            cr,
        } = *self;
        Mat3::from_cols(
            Vec3::new(cy * cr + sy * sp * sr, cp * sr, -sy * cr + cy * sp * sr),
            Vec3::new(-cy * sr + sy * sp * cr, cp * cr, sy * sr + cy * sp * cr),
            Vec3::new(sy * cp, -sp, cy * cp),
        )
    }

    /// Angular velocity and acceleration in the turned frame, from each angle with its
    /// first two derivatives.
    fn rates(&self, yaw: [f32; 3], pitch: [f32; 3], roll: [f32; 3]) -> ([f32; 3], [f32; 3]) {
        let Self { sp, cp, sr, cr, .. } = *self;
        let ([_, dy, ddy], [_, dp, ddp], [_, dr, ddr]) = (yaw, pitch, roll);
        let velocity = [
            dp * cr + dy * sr * cp,
            -dp * sr + dy * cr * cp,
            dr - dy * sp,
        ];
        let acceleration = [
            ddp * cr - dp * sr * dr + ddy * sr * cp + dy * (cr * dr * cp - sr * sp * dp),
            -ddp * sr - dp * cr * dr + ddy * cr * cp + dy * (-sr * dr * cp - cr * sp * dp),
            ddr - ddy * sp - dy * cp * dp,
        ];
        (velocity, acceleration)
    }
}

/// The thorax movement of a sample for adult avatars. Arm swing keeps the sign of
/// [GaitSample::arm_swing].
#[cfg(feature = "adult-motion")]
impl From<&GaitSample> for crate::soft_tissue::ThoraxDrive {
    fn from(sample: &GaitSample) -> Self {
        Self {
            specific_force: sample.specific_force.map(f64::from),
            omega: sample.angular_velocity.map(f64::from),
            alpha: sample.angular_acceleration.map(f64::from),
            arm: f64::from(sample.arm_swing),
        }
    }
}

#[cfg(all(test, feature = "adult-motion"))]
mod adult_tests {
    use super::*;
    use crate::soft_tissue::{Side, SwayConfig, SwayModel, ThoraxDrive};

    #[test]
    fn every_preset_drives_the_sway_model() {
        for config in [
            GaitConfig::walk(),
            GaitConfig::brisk_walk(),
            GaitConfig::jog(),
        ] {
            let gait = Gait::new(config).unwrap();
            let mut model = SwayModel::new(SwayConfig {
                adult: true,
                side: Side::Left,
                softness: 1.0,
                damping: 1.0,
            })
            .unwrap();
            let mut moved = 0.0_f64;
            for frame in 0..180 {
                let sample = gait.sample(f64::from(frame) / 60.0).unwrap();
                let drive = ThoraxDrive::from(&sample);
                assert_eq!(drive.arm, f64::from(sample.arm_swing));
                assert_eq!(drive.omega[1], f64::from(sample.angular_velocity[1]));
                for point in model.step(1.0 / 60.0, drive).unwrap() {
                    for x in point {
                        assert!(x.is_finite() && x.abs() < 0.2, "{x}");
                        moved = moved.max(x.abs());
                    }
                }
            }
            assert!(moved > 0.001, "{moved}");
        }
    }
}
