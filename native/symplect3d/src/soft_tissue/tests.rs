// SPDX-License-Identifier: MIT
// Adapted from mino-minomushi/NatuPy · MIT · Copyright (c) 2026 るー (@ru__ru__ru__ru)
// dfc65a6cee27d32ca167632c95808764f6039b1a · src/natupy/model.py
// Rust translation for 400_bra with portable arithmetic and checked state updates.
// Adult avatars only. No medical or garment performance claims. See LICENSES/NatuPy-MIT.txt.

use super::*;

const DT: f64 = 1.0 / 60.0;
const LEFT: SwayConfig = SwayConfig {
    adult: true,
    side: Side::Left,
    softness: 1.0,
    damping: 1.0,
};

fn drive(tick: usize) -> ThoraxDrive {
    let phase = tick as f32 * 0.17;
    let s = f64::from(crate::math::portable::sin(phase));
    let c = f64::from(crate::math::portable::cos(phase));
    ThoraxDrive {
        specific_force: [3.0 * s, -GRAVITY + 5.0 * c, -2.0 * s],
        omega: [0.3 * c, -1.4 * s, 0.8 * c],
        alpha: [9.0 * s, 12.0 * c, -5.0 * s],
        arm: 0.75 * c,
    }
}

fn bits(points: Points19) -> [[u64; 3]; 19] {
    points.map(|xyz| xyz.map(f64::to_bits))
}

#[test]
fn adult_confirmation_precedes_tuning_and_rejected_steps_are_atomic() {
    assert!(matches!(
        SwayModel::new(SwayConfig {
            adult: false,
            softness: f64::NAN,
            ..LEFT
        }),
        Err(SwayError::NotAdult)
    ));
    let mut model = SwayModel::new(LEFT).unwrap();
    model.step(DT, drive(1)).unwrap();
    let mut control = model.clone();
    for dt in [0.0, -DT, f64::NAN, f64::INFINITY, 1.01] {
        assert!(model.step(dt, drive(3)).is_err());
    }
    for bad in [
        ThoraxDrive {
            arm: -1.00002,
            ..drive(2)
        },
        ThoraxDrive {
            alpha: [f64::NAN; 3],
            ..drive(2)
        },
        ThoraxDrive {
            omega: [f64::MAX; 3],
            ..drive(2)
        },
        ThoraxDrive {
            specific_force: [1e90; 3],
            ..drive(2)
        },
    ] {
        assert!(model.step(DT, bad).is_err());
    }
    for (s, d) in [(0.9, 1.0), (2.1, 1.0), (1.0, 0.2), (1.0, f64::NAN)] {
        assert_eq!(model.tune(s, d), Err(SwayError::InvalidTuning));
    }
    assert_eq!(
        bits(model.step(DT, drive(2)).unwrap()),
        bits(control.step(DT, drive(2)).unwrap())
    );
}

#[test]
fn overflowing_velocity_limiter_rejects_the_step_without_advancing() {
    let mut model = SwayModel::new(LEFT).unwrap();
    let input = ThoraxDrive {
        omega: [6e40, 0.0, 0.0],
        ..ThoraxDrive::AT_REST
    };
    model.step(0.004, input).unwrap();
    let mut control = model.clone();
    // The second substep leaves a finite v[2], but (v[2] / 0.28)² overflows.
    assert_eq!(model.step(0.004, input), Err(SwayError::NumericalFailure));
    let retry = |m: &mut SwayModel| bits(m.step(0.002, ThoraxDrive::AT_REST).unwrap());
    assert_eq!(retry(&mut model), retry(&mut control));
}

#[test]
fn standing_still_has_zero_displacement() {
    let mut model = SwayModel::new(LEFT).unwrap();
    for _ in 0..30 {
        let d = model.step(DT, ThoraxDrive::AT_REST).unwrap();
        assert_eq!(d, [[0.0; 3]; 19]);
        assert_eq!(model.positions(&d), *model.rest());
    }
}

#[test]
fn sine_and_abrupt_stop_match_python() {
    // Synthetic drive above, NatuPy dfc65a6c, left side. Millimetres at
    // tick 80, the first stationary input following 80 moving samples.
    let expected_mm = [
        [-0.9606238652, 0.3413565113, -0.2268717352],
        [-0.8412958285, 1.7901913906, -0.6490554410],
        [-1.2940537048, 0.0607626453, -0.1537231640],
        [-1.4032881032, 2.3300332324, -0.8415088518],
        [0.9476287916, 4.0306641790, -2.7443464020],
        [3.0518374045, 2.5952508370, -3.5586311746],
        [2.3888879924, 0.8239687670, -3.0158632350],
        [-0.4255164974, -1.6667339089, -0.4037995046],
        [-1.7714992163, 2.6083705694, -2.0057581450],
        [-1.2731909916, 4.8649280003, -4.6749233935],
        [1.4243545781, 0.6789391564, -4.8125125651],
        [1.1964533591, -0.5083712725, -2.8778911944],
        [-0.9912438782, -1.2654218960, -0.3944093647],
        [-1.0549564670, 2.5093252171, -1.2624504192],
        [-2.6450078101, 6.1825583268, -1.9429113402],
        [-1.1934191528, 1.7957393168, -2.0986864573],
        [0.9095086078, -0.7840014428, -2.6669722491],
        [0.5558611540, 1.3388990451, -0.3433520992],
        [-0.6224498755, 3.5747862917, -0.1390735046],
    ];
    let mut model = SwayModel::new(LEFT).unwrap();
    for tick in 0..80 {
        let d = model.step(DT, drive(tick)).unwrap();
        if tick == 0 {
            assert!((d[14][2] * 1000.0 - 12.4254597108).abs() < 1e-8);
        }
    }
    let actual = model.step(DT, ThoraxDrive::AT_REST).unwrap();
    for (i, xyz) in actual.iter().enumerate() {
        for (axis, x) in xyz.iter().enumerate() {
            assert!(
                (x * 1000.0 - expected_mm[i][axis]).abs() < 1e-8,
                "{} axis {axis}",
                POINTS[i]
            );
        }
    }
}

#[test]
fn right_side_mirrors_polar_and_axial_inputs() {
    let mut left = SwayModel::new(LEFT).unwrap();
    let mut right = SwayModel::new(SwayConfig {
        side: Side::Right,
        ..LEFT
    })
    .unwrap();
    let reflect = |[x, y, z]: [f64; 3]| [-x, y, z];
    assert_eq!(bits(left.rest().map(reflect)), bits(*right.rest()));
    for tick in 0..60 {
        let d = drive(tick);
        let mirrored = ThoraxDrive {
            specific_force: reflect(d.specific_force),
            omega: [d.omega[0], -d.omega[1], -d.omega[2]],
            alpha: [d.alpha[0], -d.alpha[1], -d.alpha[2]],
            arm: -d.arm,
        };
        let l = left.step(DT, d).unwrap();
        let r = right.step(DT, mirrored).unwrap();
        assert_eq!(bits(l.map(reflect)), bits(r));
        assert_eq!(
            bits(left.positions(&l).map(reflect)),
            bits(right.positions(&r))
        );
    }
}

#[test]
fn checkpoints_preserve_history_and_reset_preserves_tuning() {
    let mut model = SwayModel::new(LEFT).unwrap();
    for i in 0..32 {
        model.step(DT, drive(i)).unwrap();
    }
    let mut standard = model.clone();
    model.tune(2.0, 0.25).unwrap();
    assert_ne!(
        bits(model.step(DT, drive(32)).unwrap()),
        bits(standard.step(DT, drive(32)).unwrap())
    );
    let mut resumed = model.clone();
    for i in 33..90 {
        assert_eq!(
            bits(model.step(DT, drive(i)).unwrap()),
            bits(resumed.step(DT, drive(i)).unwrap())
        );
    }
    model.reset();
    let mut fresh = SwayModel::new(SwayConfig {
        softness: 2.0,
        damping: 0.25,
        ..LEFT
    })
    .unwrap();
    for (i, dt) in [DT, 0.001999, 0.002, 0.002001, DT].into_iter().enumerate() {
        assert_eq!(
            bits(model.step(dt, drive(i)).unwrap()),
            bits(fresh.step(dt, drive(i)).unwrap())
        );
    }
}
