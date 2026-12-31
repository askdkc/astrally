// SPDX-License-Identifier: MIT
// Adapted from mino-minomushi/NatuPy · MIT · Copyright (c) 2026 るー (@ru__ru__ru__ru)
// dfc65a6cee27d32ca167632c95808764f6039b1a · src/natupy/model.py
// Rust translation for 400_bra with portable arithmetic and checked state updates.
// Adult avatars only. No medical or garment performance claims. See LICENSES/NatuPy-MIT.txt.

use super::{
    dot, exp_f64, from_fn, lag, saturate, square, Dynamics, Points19, SwayError, ThoraxDrive, CASE,
    GRAVITY,
};

fn limited(x: f64, limit: f64) -> f64 {
    x / (1.0 + square(x / limit)).sqrt()
}

const POSITION_SCALE: f64 = 0.009;
const VELOCITY_SCALE: f64 = 0.28;
const FORCE_SCALE: f64 = 23.0;

impl Dynamics {
    pub fn read(&self, arm: f64, force: [f64; 3]) -> Result<Points19, SwayError> {
        // An infinite denominator would silently turn a finite input into zero.
        // Check the tightest scale used by either readout before squaring.
        let fits = |values: &[f64], scale: f64| {
            values.iter().all(|x| (x / scale).abs() <= f64::MAX.sqrt())
        };
        if !fits(&self.z, POSITION_SCALE)
            || !fits(&self.v, VELOCITY_SCALE)
            || !fits(&force, FORCE_SCALE)
        {
            return Err(SwayError::NumericalFailure);
        }

        let mut f = [0.0; 31];
        f[..5].copy_from_slice(&self.z);
        f[5] = arm;
        let bent = self.z.map(|t| limited(t, CASE.bend_limit));
        let mut k = 6;
        for (i, x) in bent.iter().enumerate() {
            for y in &bent[i..] {
                f[k] = x * y;
                k += 1;
            }
        }
        f[21] = arm * arm.abs();
        f[22] = arm * arm;
        f[23..28].copy_from_slice(&self.v.map(|x| limited(x, 0.9)));
        f[28..].copy_from_slice(&force.map(|x| limited(x, FORCE_SCALE)));

        let mut points = [[0.0; 3]; 19];
        for (xyz, point) in points.iter_mut().zip(&CASE.points) {
            *xyz = from_fn(|i| dot(&point.weights[i], &f));
            let size = dot(xyz, xyz).sqrt();
            if !size.is_finite() {
                return Err(SwayError::NumericalFailure);
            }
            // Only the base readout has this smooth radial cap.
            if size > point.limit {
                let half = 0.5 * point.limit;
                let length = point.limit + half * (1.0 - exp_f64(-(size - point.limit) / half));
                *xyz = xyz.map(|x| x * length / size);
            }
        }
        Ok(points)
    }
}

type Inputs = [f64; 7];

/// Extra terms identified specifically for 400_bra.
#[derive(Clone)]
pub(super) struct Memory {
    last: Inputs,
    last_energy: f64,
    energy: f64,
    lags: [Inputs; 3],
}

impl Memory {
    pub fn correct(
        state: &mut Option<Self>,
        dt: f64,
        input: ThoraxDrive,
        dynamics: &Dynamics,
        points: &mut Points19,
    ) -> Result<(), SwayError> {
        let p = input.arm;
        let [fx, fy, fz] = input.specific_force;
        let [ax, ay, az] = input.alpha.map(|x| x * 0.1);
        let x = [p, fx, fy + GRAVITY, fz, ax, ay, az];
        let energy = x[1..].iter().map(|&t| square(t)).sum::<f64>() + CASE.arm_weight * p * p;
        if !square(energy).is_finite() {
            return Err(SwayError::NumericalFailure);
        }
        let memory = if let Some(m) = state {
            m.energy = lag([m.energy], [m.last_energy], [energy], dt, 0.13)[0];
            for (stage, tau) in m.lags.iter_mut().zip(CASE.tau) {
                *stage = lag(*stage, m.last, x, dt, tau);
            }
            m.last = x;
            m.last_energy = energy;
            m
        } else {
            state.insert(Self {
                last: x,
                last_energy: energy,
                energy,
                lags: [x; 3],
            })
        };
        memory.apply(p, dynamics, points);
        Ok(())
    }

    fn apply(&self, p: f64, dynamics: &Dynamics, points: &mut Points19) {
        let [a, b, c] = self.lags;
        let q = self.energy;
        let gate = 1.0 / (1.0 + q.max(0.0) / square(CASE.level));
        let arm = [a[0], b[0], c[0], p - a[0]];
        let mut memory = [0.0; 26];
        memory[..4].copy_from_slice(&arm);
        memory[4..7].copy_from_slice(&self.lags.map(|s| s[0] * s[0].abs()));
        memory[7..10].copy_from_slice(&self.lags.map(|s| square(s[0])));
        memory[10..14].copy_from_slice(&arm.map(|t| gate * t));

        let mut state = [0.0; 28];
        state[..5].copy_from_slice(&dynamics.z.map(|t| saturate(t / POSITION_SCALE)));
        state[5..10].copy_from_slice(&dynamics.v.map(|t| saturate(t / VELOCITY_SCALE)));
        state[10..16].copy_from_slice(&[p, a[0], b[0], c[0], p.abs() * p, p * p]);
        for (i, t) in a[1..].iter().chain(&b[1..]).enumerate() {
            memory[14 + i] = gate * t * 0.1;
            state[16 + i] = 0.1 * t;
        }

        let weight = 1.0 / (1.0 + square(q.max(0.0) / square(CASE.vertical_level)));
        let ratio = 1.0 - CASE.vertical_soften / (1.0 + square(q / 16.0));
        for (i, point) in points.iter_mut().enumerate() {
            let base_y = point[1];
            for (axis, value) in point.iter_mut().enumerate() {
                let row = 3 * i + axis;
                *value += 0.001 * dot(&memory, &CASE.memory_weights[row]);
                if axis == 1 {
                    *value += weight * ((1.0 + CASE.vertical[i]) * base_y - *value);
                }
                *value += 0.001 * dot(&CASE.state_weights[row], &state);
            }
            point[1] *= ratio;
        }
    }
}
