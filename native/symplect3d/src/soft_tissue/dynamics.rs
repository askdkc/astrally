// SPDX-License-Identifier: MIT
// Adapted from mino-minomushi/NatuPy · MIT · Copyright (c) 2026 るー (@ru__ru__ru__ru)
// dfc65a6cee27d32ca167632c95808764f6039b1a · src/natupy/model.py
// Rust translation for 400_bra with portable arithmetic and checked state updates.
// Adult avatars only. No medical or garment performance claims. See LICENSES/NatuPy-MIT.txt.

use super::{dot, from_fn, square, SwayError, ThoraxDrive, CASE, GRAVITY};

type Modes = [f64; 5];
type Matrix = [Modes; 5];

#[derive(Clone)]
pub(super) struct Tuning {
    stiffness: Matrix,
    damping: Matrix,
    straps: [Support; 12],
}

#[derive(Clone)]
struct Support {
    direction: Modes,
    slack: f64,
    damping: f64,
    preload: f64,
}

impl Tuning {
    pub fn new(softness: f64, damping: f64) -> Result<Self, SwayError> {
        if !(1.0..=2.0).contains(&softness) || !(0.25..=1.0).contains(&damping) {
            return Err(SwayError::InvalidTuning);
        }
        let scale = 1.0 / softness.sqrt();
        Ok(Self {
            stiffness: CASE.stiffness.map(|row| row.map(|x| x / softness)),
            damping: CASE.damping.map(|row| row.map(|x| x * damping)),
            straps: CASE.straps.map(|s| Support {
                direction: s.direction.map(|x| x * scale),
                slack: s.slack,
                damping: s.damping * damping,
                preload: 0.5 * (-s.slack + (square(s.slack) + square(CASE.corner)).sqrt()),
            }),
        })
    }
}

fn cross(a: [f64; 3], b: [f64; 3]) -> [f64; 3] {
    [
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    ]
}

impl ThoraxDrive {
    fn interpolate(self, end: Self, t: f64) -> Self {
        let mix = |x: f64, y: f64| x + (y - x) * t;
        Self {
            specific_force: from_fn(|i| mix(self.specific_force[i], end.specific_force[i])),
            omega: from_fn(|i| mix(self.omega[i], end.omega[i])),
            alpha: from_fn(|i| mix(self.alpha[i], end.alpha[i])),
            arm: mix(self.arm, end.arm),
        }
    }

    fn force_at(self, r: [f64; 3], velocity: [f64; 3]) -> [f64; 3] {
        let euler = cross(self.alpha, r);
        let centrifugal = cross(self.omega, cross(self.omega, r));
        let coriolis = cross(self.omega, velocity);
        let mut u =
            from_fn(|i| self.specific_force[i] - euler[i] - centrifugal[i] - 2.0 * coriolis[i]);
        u[1] += GRAVITY;
        u
    }

    pub(super) fn rest_force(self) -> [f64; 3] {
        self.force_at(CASE.center, [0.0; 3])
    }
}

#[derive(Clone, Default)]
pub(super) struct Dynamics {
    pub z: Modes,
    pub v: Modes,
}

impl Dynamics {
    pub fn advance(
        &mut self,
        tuning: &Tuning,
        dt: f64,
        start: ThoraxDrive,
        end: ThoraxDrive,
    ) -> Result<(), SwayError> {
        let steps = ((dt / 0.002 - 1e-9).ceil() as usize).max(1);
        for i in 0..steps {
            let mid = (i as f64 + 0.5) / steps as f64;
            self.substep(tuning, dt / steps as f64, start.interpolate(end, mid))?;
        }
        Ok(())
    }

    fn substep(&mut self, tuning: &Tuning, h: f64, drive: ThoraxDrive) -> Result<(), SwayError> {
        let project =
            |i: usize, modes: Modes| (0..5).map(|k| CASE.force[k][i] * modes[k]).sum::<f64>();
        let r = from_fn(|i| CASE.center[i] + project(i, self.z));
        let u = drive.force_at(r, from_fn(|i| project(i, self.v)));
        let [x, y, z] = drive.omega;
        let spin = [x * x, y * y, z * z, x * y, y * z, x * z];
        let mut g: Modes = from_fn(|k| {
            let force: f64 = (0..3)
                .map(|i| CASE.force[k][i] * u[i] + CASE.spin[k][i] * drive.alpha[i])
                .sum();
            CASE.arm[k] * drive.arm + dot(&CASE.spin_squared[k], &spin) + force
                - dot(&tuning.stiffness[k], &self.z)
        });
        let mut m: Matrix = from_fn(|k| {
            from_fn(|j| {
                let identity = if k == j { 1.0 } else { 0.0 };
                identity + h * tuning.damping[k][j]
            })
        });
        for strap in &tuning.straps {
            let n = strap.direction;
            let stretch = dot(&n, &self.z) - strap.slack;
            let width = (square(stretch) + square(CASE.corner)).sqrt();
            let tension = 0.5 * (stretch + width) - strap.preload;
            let hd = h * strap.damping * (0.5 * (1.0 + stretch / width));
            for k in 0..5 {
                g[k] -= n[k] * tension;
                for (entry, direction) in m[k].iter_mut().zip(n) {
                    *entry += hd * n[k] * direction;
                }
            }
        }
        let size = dot(&self.z, &self.z).sqrt();
        if size > CASE.stop_radius {
            let stop = CASE.stop_stiffness * (size - CASE.stop_radius) / size;
            for (value, z) in g.iter_mut().zip(self.z) {
                *value -= stop * z;
            }
        }
        self.v = solve(m, from_fn(|k| self.v[k] + h * g[k]))?;
        self.z = from_fn(|k| self.z[k] + h * self.v[k]);
        if !self.z.iter().all(|x| x.is_finite()) {
            return Err(SwayError::NumericalFailure);
        }
        Ok(())
    }
}

// The damping matrix is positive definite. Keep the original pivot and sum order.
fn solve(mut m: Matrix, mut y: Modes) -> Result<Modes, SwayError> {
    for k in 0..5 {
        if !m[k][k].is_finite() || m[k][k] <= 0.0 {
            return Err(SwayError::NumericalFailure);
        }
        let pivot = m[k];
        for j in k + 1..5 {
            let q = m[j][k] / pivot[k];
            for (entry, value) in m[j][k..].iter_mut().zip(&pivot[k..]) {
                *entry -= q * value;
            }
            y[j] -= q * y[k];
        }
    }
    let mut x = [0.0; 5];
    for k in (0..5).rev() {
        let sum: f64 = (k + 1..5).map(|j| m[k][j] * x[j]).sum();
        x[k] = (y[k] - sum) / m[k][k];
        if !x[k].is_finite() {
            return Err(SwayError::NumericalFailure);
        }
    }
    Ok(x)
}
