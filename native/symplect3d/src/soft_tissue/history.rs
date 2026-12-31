// SPDX-License-Identifier: MIT
// Adapted from mino-minomushi/NatuPy · MIT · Copyright (c) 2026 るー (@ru__ru__ru__ru)
// dfc65a6cee27d32ca167632c95808764f6039b1a · src/natupy/model.py
// Rust translation for 400_bra with portable arithmetic and checked state updates.
// Adult avatars only. No medical or garment performance claims. See LICENSES/NatuPy-MIT.txt.

use super::{dot, lag, saturate, Points19, ThoraxDrive, CASE, GRAVITY};

type Features = [f64; 49];

#[derive(Clone)]
pub(super) struct History {
    last: Features,
    single: [Features; 3],
    cascade: [Features; 3],
}

impl History {
    fn features(input: ThoraxDrive) -> Features {
        let [fx, fy, fz] = input.specific_force;
        let [a, b, c] = [fx, fy + GRAVITY, fz].map(|t| saturate(t / 5.0));
        let [u, v, w] = input.omega.map(|t| saturate(t / 2.5));
        let [x, y, z] = input.alpha.map(|t| saturate(t / 25.0));
        let p = input.arm;
        // Column order of the fitted history matrix.
        #[rustfmt::skip]
        let features = [
            a, b, c, p, p*p.abs(), p*p, b*b.abs(), a*a, c*c, b*p, u, v, w, x, y, z,
            v*v, v*w, u*v, u*u, w*w, y*y, y*v, v*p, y*p, u*p, w*p,
            v*a, v*b, v*c, y*a, y*b, y*c, v.abs()*v, y.abs()*y, y*z, v*z, y*w, x*v,
            v*v*v, v*v*y, y*y*v, b*b, b*c, a*c, a*b, p*a, p*c, p*y*y,
        ];
        features
    }

    pub fn correct(state: &mut Option<Self>, dt: f64, input: ThoraxDrive, points: &mut Points19) {
        let f = Self::features(input);
        let history = if let Some(h) = state {
            for (stage, tau) in h.single.iter_mut().zip([0.018, 0.075, 0.240]) {
                *stage = lag(*stage, h.last, f, dt, tau);
            }
            // Each downstream stage sees both endpoints of its predecessor.
            let (mut before, mut now) = (h.last, f);
            for stage in &mut h.cascade {
                now = lag(*stage, before, now, dt, 0.030);
                before = *stage;
                *stage = now;
            }
            h.last = f;
            h
        } else {
            state.insert(Self {
                last: f,
                single: [f; 3],
                cascade: [f; 3],
            })
        };
        let [a, b, c] = history.single;
        let groups = [a, b, c, history.cascade[2]];
        let features: &[f64; 196] = groups.as_flattened().try_into().unwrap();
        for (x, row) in points.iter_mut().flatten().zip(&CASE.history) {
            *x += 0.001 * dot(row, features).clamp(-CASE.cap_mm, CASE.cap_mm);
        }
    }
}
