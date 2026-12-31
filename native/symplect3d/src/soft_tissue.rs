// SPDX-License-Identifier: MIT
// Adapted from mino-minomushi/NatuPy · MIT · Copyright (c) 2026 るー (@ru__ru__ru__ru)
// dfc65a6cee27d32ca167632c95808764f6039b1a · src/natupy/model.py
// Rust translation for 400_bra with portable arithmetic and checked state updates.
// Adult avatars only. No medical or garment performance claims. See LICENSES/NatuPy-MIT.txt.

//! Experimental secondary motion for **adult avatars only** (`adult-motion`).
//!
//! Adapted from [NatuPy](https://github.com/mino-minomushi/NatuPy/tree/dfc65a6cee27d32ca167632c95808764f6039b1a)
//! by るー (@ru__ru__ru__ru), MIT. This CPU model supports only the `400_bra`
//! coefficients. It cannot establish medical accuracy or clothing performance.
//! The caller must confirm adulthood. Clone a running model for an in-memory
//! checkpoint including all lag stages and the previous input.
//!
//! ```
//! use symplect3d::soft_tissue::{Side, SwayConfig, SwayModel, ThoraxDrive};
//! let mut model = SwayModel::new(SwayConfig {
//!     adult: true, side: Side::Left, softness: 1.0, damping: 1.0,
//! })?;
//! let displacement = model.step(1.0 / 60.0, ThoraxDrive::AT_REST)?;
//! assert_eq!(model.positions(&displacement), *model.rest());
//! # Ok::<(), symplect3d::soft_tissue::SwayError>(())
//! ```

mod coefficients;
mod dynamics;
mod history;
mod readout;
#[cfg(test)]
mod tests;

use crate::math::portable::{exp_f64, exp_m1_f64};
use coefficients::CASE;
use dynamics::{Dynamics, Tuning};
use history::History;
use readout::Memory;
use std::array::from_fn;

const GRAVITY: f64 = 9.80665;

/// Point order in every array returned by the model.
pub const POINTS: [&str; 19] = [
    "T1", "T2", "U1", "U2", "U3", "U4", "U5", "M1", "M2", "M3", "M4", "M5", "N1", "N2", "N3", "N4",
    "N5", "B2", "B3",
];

/// Thorax-local xyz triples in metres, in [POINTS] order.
pub type Points19 = [[f64; 3]; 19];

/// Side of the body. Pass the same thorax movement to both sides.
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Side {
    Left,
    Right,
}

/// Explicit configuration for one side of the 400 mL bra case.
#[derive(Clone, Copy, Debug)]
pub struct SwayConfig {
    /// Must be set to true by the caller for an adult avatar.
    pub adult: bool,
    pub side: Side,
    /// 1 (standard) to 2.
    pub softness: f64,
    /// 0.25 to 1 (standard).
    pub damping: f64,
}

/// Thorax frame with +x left, +y up, +z forward.
#[derive(Clone, Copy, Debug)]
pub struct ThoraxDrive {
    /// Gravity minus acceleration, m/s².
    pub specific_force: [f64; 3],
    /// Angular velocity, rad/s.
    pub omega: [f64; 3],
    /// Angular acceleration, rad/s².
    pub alpha: [f64; 3],
    /// Normalized arm swing from -1 to 1.
    pub arm: f64,
}

impl ThoraxDrive {
    /// Upright and stationary.
    pub const AT_REST: Self = Self {
        specific_force: [0.0, -GRAVITY, 0.0],
        omega: [0.0; 3],
        alpha: [0.0; 3],
        arm: 0.0,
    };

    fn mirror(&mut self) {
        self.specific_force[0] *= -1.0;
        for axis in 1..3 {
            self.omega[axis] *= -1.0;
            self.alpha[axis] *= -1.0;
        }
        self.arm *= -1.0;
    }
}

/// A failed operation leaves the previous state intact.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum SwayError {
    NotAdult,
    InvalidTuning,
    InvalidInput,
    StepTooLarge,
    NumericalFailure,
}

impl std::fmt::Display for SwayError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(match self {
            Self::NotAdult => "adult confirmation is required",
            Self::InvalidTuning => "softness must be in [1, 2] and damping in [0.25, 1]",
            Self::InvalidInput => "expected a finite drive, normalized arm and positive time step",
            Self::StepTooLarge => "time step exceeds one second",
            Self::NumericalFailure => "non-finite intermediate or singular system",
        })
    }
}

impl std::error::Error for SwayError {}

/// Five coupled modes with an independent observation history for one side.
#[derive(Clone)]
pub struct SwayModel {
    side: Side,
    rest: Points19,
    tuning: Tuning,
    state: State,
}

#[derive(Clone, Default)]
struct State {
    last: Option<ThoraxDrive>,
    dynamics: Dynamics,
    force: [f64; 3],
    memory: Option<Memory>,
    history: Option<History>,
}

impl SwayModel {
    /// Refuses unconfirmed adults before accessing the coefficients.
    pub fn new(config: SwayConfig) -> Result<Self, SwayError> {
        if !config.adult {
            return Err(SwayError::NotAdult);
        }
        Ok(Self {
            side: config.side,
            tuning: Tuning::new(config.softness, config.damping)?,
            rest: from_fn(|i| orient(CASE.points[i].rest, config.side)),
            state: State::default(),
        })
    }

    /// Upright positions in metres.
    pub fn rest(&self) -> &Points19 {
        &self.rest
    }

    /// Add the displacements from [Self::step] to the upright positions.
    pub fn positions(&self, displacement: &Points19) -> Points19 {
        from_fn(|i| from_fn(|j| self.rest[i][j] + displacement[i][j]))
    }

    /// Change the response without clearing motion or history.
    pub fn tune(&mut self, softness: f64, damping: f64) -> Result<(), SwayError> {
        self.tuning = Tuning::new(softness, damping)?;
        Ok(())
    }

    /// Clear all motion and input history, retaining tuning.
    pub fn reset(&mut self) {
        self.state = State::default();
    }

    /// Return displacements from standing in metres. The first call initializes
    /// the readout without integrating motion. Subsequent drives interpolate
    /// linearly. This port limits each call to one second to bound the work.
    pub fn step(&mut self, dt_s: f64, mut input: ThoraxDrive) -> Result<Points19, SwayError> {
        if !dt_s.is_finite()
            || dt_s <= 0.0
            || !input.arm.is_finite()
            || input.arm.abs() > 1.00001
            || !input
                .specific_force
                .iter()
                .chain(&input.omega)
                .chain(&input.alpha)
                .all(|x| x.is_finite())
        {
            return Err(SwayError::InvalidInput);
        }
        if dt_s > 1.0 {
            return Err(SwayError::StepTooLarge);
        }
        // Centrifugal acceleration is quadratic and is squared again by
        // the readout limiter. Reject overflow even on the first sample.
        if !square(dot(&input.omega, &input.omega)).is_finite() {
            return Err(SwayError::NumericalFailure);
        }
        if self.side == Side::Right {
            input.mirror();
        }

        let mut next = self.state.clone();
        if let Some(last) = next.last {
            next.dynamics.advance(&self.tuning, dt_s, last, input)?;
            next.force = lag(
                next.force,
                last.rest_force(),
                input.rest_force(),
                dt_s,
                0.015,
            );
        }
        next.last = Some(input);
        let mut points = next.dynamics.read(input.arm, next.force)?;
        Memory::correct(&mut next.memory, dt_s, input, &next.dynamics, &mut points)?;
        History::correct(&mut next.history, dt_s, input, &mut points);
        if !points.iter().flatten().all(|x| x.is_finite()) {
            return Err(SwayError::NumericalFailure);
        }
        self.state = next;
        Ok(points.map(|point| orient(point, self.side)))
    }
}

fn orient(mut point: [f64; 3], side: Side) -> [f64; 3] {
    if side == Side::Right {
        point[0] *= -1.0;
    }
    point
}

fn dot<const N: usize>(a: &[f64; N], b: &[f64; N]) -> f64 {
    a.iter().zip(b).map(|(x, y)| x * y).sum()
}

fn square(x: f64) -> f64 {
    x * x
}

fn saturate(x: f64) -> f64 {
    x / (1.0 + square(x)).sqrt()
}

// First-order lag for a linearly interpolated input, once per external tick.
fn lag<const N: usize>(y: [f64; N], start: [f64; N], end: [f64; N], dt: f64, tau: f64) -> [f64; N] {
    let q = dt / tau;
    let e = exp_f64(-q);
    let m = -exp_m1_f64(-q) / q;
    from_fn(|i| e * y[i] + (m - e) * start[i] + (1.0 - m) * end[i])
}
