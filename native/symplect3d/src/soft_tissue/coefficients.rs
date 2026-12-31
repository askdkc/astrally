// SPDX-License-Identifier: MIT
// Adapted from mino-minomushi/NatuPy · MIT · Copyright (c) 2026 るー (@ru__ru__ru__ru)
// dfc65a6cee27d32ca167632c95808764f6039b1a · src/natupy/data/400_bra.json
// Rust translation for 400_bra with portable arithmetic and checked state updates.
// Adult avatars only. No medical or garment performance claims. See LICENSES/NatuPy-MIT.txt.

// Decode the pinned, single-case stream once at compile time. Each dimension
// below is part of the file format. Truncation or trailing bytes fail the build.
struct Reader(&'static [u8]);

impl Reader {
    const fn scalar(&mut self) -> f64 {
        let (bytes, rest) = self.0.split_first_chunk::<8>().unwrap();
        self.0 = rest;
        let value = f64::from_le_bytes(*bytes);
        assert!(value.is_finite());
        value
    }

    const fn row<const N: usize>(&mut self) -> [f64; N] {
        let mut row = [0.0; N];
        let mut i = 0;
        while i < N {
            row[i] = self.scalar();
            i += 1;
        }
        row
    }

    const fn matrix<const M: usize, const N: usize>(&mut self) -> [[f64; N]; M] {
        let mut rows = [[0.0; N]; M];
        let mut i = 0;
        while i < M {
            rows[i] = self.row();
            i += 1;
        }
        rows
    }
}

#[derive(Clone, Copy)]
pub(super) struct Strap {
    pub direction: [f64; 5],
    pub slack: f64,
    pub damping: f64,
}

#[derive(Clone, Copy)]
pub(super) struct Point {
    pub rest: [f64; 3],
    pub limit: f64,
    pub weights: [[f64; 31]; 3],
}

pub(super) struct Case {
    pub center: [f64; 3],
    pub force: [[f64; 3]; 5],
    pub spin: [[f64; 3]; 5],
    pub spin_squared: [[f64; 6]; 5],
    pub arm: [f64; 5],
    pub stiffness: [[f64; 5]; 5],
    pub damping: [[f64; 5]; 5],
    pub straps: [Strap; 12],
    pub corner: f64,
    pub stop_radius: f64,
    pub stop_stiffness: f64,
    pub bend_limit: f64,
    pub points: [Point; 19],
    pub tau: [f64; 3],
    pub level: f64,
    pub arm_weight: f64,
    pub memory_weights: [[f64; 26]; 57],
    pub vertical: [f64; 19],
    pub vertical_level: f64,
    pub state_weights: [[f64; 28]; 57],
    pub vertical_soften: f64,
    pub cap_mm: f64,
    pub history: [[f64; 196]; 57],
}

pub(super) static CASE: Case = {
    let mut r = Reader(include_bytes!("400_bra.bin"));
    let case = Case {
        center: r.row(),
        force: r.matrix(),
        spin: r.matrix(),
        spin_squared: r.matrix(),
        arm: r.row(),
        stiffness: r.matrix(),
        damping: r.matrix(),
        straps: {
            let mut straps = [Strap {
                direction: [0.0; 5],
                slack: 0.0,
                damping: 0.0,
            }; 12];
            let mut i = 0;
            while i < straps.len() {
                straps[i] = Strap {
                    direction: r.row(),
                    slack: r.scalar(),
                    damping: r.scalar(),
                };
                i += 1;
            }
            straps
        },
        corner: r.scalar(),
        stop_radius: r.scalar(),
        stop_stiffness: r.scalar(),
        bend_limit: r.scalar(),
        points: {
            let mut points = [Point {
                rest: [0.0; 3],
                limit: 0.0,
                weights: [[0.0; 31]; 3],
            }; 19];
            let mut i = 0;
            while i < points.len() {
                points[i] = Point {
                    rest: r.row(),
                    limit: r.scalar(),
                    weights: r.matrix(),
                };
                i += 1;
            }
            points
        },
        tau: r.row(),
        level: r.scalar(),
        arm_weight: r.scalar(),
        memory_weights: r.matrix(),
        vertical: r.row(),
        vertical_level: r.scalar(),
        state_weights: r.matrix(),
        vertical_soften: r.scalar(),
        cap_mm: r.scalar(),
        history: r.matrix(),
    };
    assert!(r.0.is_empty());
    case
};
