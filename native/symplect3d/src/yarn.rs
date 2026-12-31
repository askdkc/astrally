//! Direct XPBD solver for eight yarns in lockstep, shared by the cloth and strand kernels.
//!
//! It uses only `+ - * /` and `sqrt`, which IEEE 754 rounds exactly.

use std::array::from_fn;

use glam::Vec3;

use crate::sdf::{checked_normal, SdfSample};

/// Yarns solved in lockstep. Fixed, so that no host property can change the result.
pub(crate) const LANES: usize = 8;
pub(crate) type Lane = [f32; LANES];
pub(crate) type Lane3 = [Lane; 3];

/// Keeps directions finite when two vertices coincide.
pub(crate) const MIN_LENGTH: f32 = 1e-9;

/// Smallest spring compliance as a multiple of the inverse vertex mass. Below it rounding
/// could cancel the pivots of a yarn held at both ends.
pub(crate) const MIN_COMPLIANCE: f32 = 1e-4;

/// Error in the length of a spring, relative to its rest length, that [Yarns::settle] accepts.
const TOLERANCE: f32 = 1e-2;

/// Most Newton steps per substep in [Yarns::settle], and most rounds of its last resort.
const MAX_PASSES: usize = 8;
const REACH_ROUNDS: usize = 64;

/// Rest length and compliances of a yarn. The compliances are divided by the substep squared.
pub(crate) struct YarnProperties {
    pub rest: f32,
    pub stretch: f32,
    pub bend: f32,
}

/// Contact with a collider and the substep that turns motion into velocity.
pub(crate) struct Contact {
    pub substep: f32,
    pub friction: f32,
    /// Smallest distance between a vertex and the collider.
    pub clearance: f32,
}

impl Contact {
    /// Pushes a vertex out of the collider and limits its slip by Coulomb friction.
    #[inline]
    fn resolve(
        &self,
        p: Vec3,
        old: Vec3,
        distance: f32,
        collider: &impl Fn(Vec3) -> SdfSample,
    ) -> Result<Vec3, &'static str> {
        if !distance.is_finite() {
            return Err("invalid collider distance");
        }
        let n = checked_normal(p, 5e-4, collider).ok_or("non-finite contact normal")?;
        let depth = self.clearance - distance;
        let p = p + n * depth;
        let slip = p - old;
        let slip = slip - n * slip.dot(n);
        let grip = self.friction * depth;
        let distance = slip.length();
        Ok(p - slip
            * if distance > grip {
                grip / distance
            } else {
                1.0
            })
    }
}

#[inline(always)]
pub(crate) fn lane3(f: impl Fn(usize, usize) -> f32) -> Lane3 {
    from_fn(|c| from_fn(|l| f(c, l)))
}

#[inline(always)]
pub(crate) fn sub(a: &Lane3, b: &Lane3) -> Lane3 {
    lane3(|c, l| a[c][l] - b[c][l])
}

#[inline(always)]
pub(crate) fn dot(a: &Lane3, b: &Lane3) -> Lane {
    from_fn(|l| a[0][l] * b[0][l] + a[1][l] * b[1][l] + a[2][l] * b[2][l])
}

/// One spring of eight chains after the forward sweep of the tridiagonal solver.
#[derive(Clone, Copy, Default)]
struct ChainRow {
    /// Holds the bending moment until the stretch sweep starts.
    direction: Lane3,
    upper: Lane,
    load: Lane,
}

/// One row of the factored bending system of eight yarns.
#[derive(Clone, Copy, Default)]
struct BendRow {
    near: Lane,
    far: Lane,
    pivot: Lane,
}

/// Eight yarns side by side. Lanes that are never set have no inverse mass, so the solver
/// leaves them alone.
#[derive(Clone)]
pub(crate) struct Yarns {
    pub now: Vec<Lane3>,
    pub old: Vec<Lane3>,
    pub inv_mass: Vec<Lane>,
    chain: Vec<ChainRow>,
    bending: Vec<BendRow>,
    /// Tension of each spring so far in this substep, only used by [Self::settle].
    tension: Vec<Lane>,
    rest: Lane,
    stretch: Lane,
    bend: Lane,
}

impl Yarns {
    pub fn new(nodes: usize) -> Self {
        Self {
            now: vec![Lane3::default(); nodes],
            old: vec![Lane3::default(); nodes],
            inv_mass: vec![Lane::default(); nodes],
            chain: vec![ChainRow::default(); nodes - 1],
            bending: vec![BendRow::default(); nodes - 1],
            tension: Vec::new(),
            rest: [0.0; LANES],
            stretch: [1.0; LANES],
            bend: [1.0; LANES],
        }
    }

    /// Sets the properties of one lane. `softness` scales both compliances.
    pub fn set_lane(&mut self, l: usize, yarn: &YarnProperties, softness: f32) {
        self.rest[l] = yarn.rest;
        self.stretch[l] = yarn.stretch * softness;
        self.bend[l] = yarn.bend * softness;
    }

    /// Moves `now` to satisfy the springs. `damping` is the damping time in substeps.
    pub fn solve(&mut self, damping: f32) {
        self.straighten(damping);
        self.pull(damping);
    }

    /// Like [Self::solve], but repeats the stretch step until every spring settles. Nothing
    /// holds a strand from the side, so its segments can turn far within a substep. A single
    /// linear step then leaves them much too long and feeds energy into the motion.
    ///
    /// A lane settles once all of its springs have their rest length or the right tension,
    /// both within [TOLERANCE]. From then on it stays untouched, so lanes never affect each
    /// other.
    pub fn settle(&mut self, damping: f32) {
        self.straighten(damping);
        self.tension.clear();
        self.tension.resize(self.chain.len(), Lane::default());
        let mut loose = self.newton::<true>(damping, None);
        for _ in 1..MAX_PASSES {
            if loose == [false; LANES] {
                return;
            }
            loose = self.newton::<true>(damping, Some(loose));
        }
        if loose != [false; LANES] {
            self.reach(loose);
        }
    }

    /// Corrects every length that is still off, vertex by vertex from the first to the last
    /// and back until all of them fit. This ignores the inertia but bounds the length of a
    /// strand in winds that carry it many segments far per substep. Several rounds are only
    /// needed between two pins.
    fn reach(&mut self, loose: [bool; LANES]) {
        let last = self.now.len() - 1;
        for _ in 0..REACH_ROUNDS {
            let mut moved = false;
            for k in 0..last {
                moved |= self.follow(k, k + 1, loose);
            }
            for k in (0..last).rev() {
                moved |= self.follow(k + 1, k, loose);
            }
            if !moved {
                break;
            }
        }
    }

    /// Moves vertex `b` straight to its rest distance from the neighbour `a` in every lane
    /// where that is off. Returns whether any lane was.
    #[inline]
    fn follow(&mut self, a: usize, b: usize, loose: [bool; LANES]) -> bool {
        let (from, to, w) = (self.now[a], self.now[b], self.inv_mass[b]);
        let d = sub(&to, &from);
        let square = dot(&d, &d);
        let excess: Lane = from_fn(|l| {
            let length = square[l].sqrt().max(MIN_LENGTH);
            let off = (length - self.rest[l]).abs() > TOLERANCE * self.rest[l];
            if loose[l] && w[l] > 0.0 && off {
                1.0 - self.rest[l] / length
            } else {
                0.0
            }
        });
        self.now[b] = lane3(|c, l| to[c][l] - d[c][l] * excess[l]);
        excess != Lane::default()
    }

    fn pull(&mut self, damping: f32) {
        self.newton::<false>(damping, None);
    }

    /// One Newton step for all springs of each chain at once. The Schur complement of
    /// the implicit step is tridiagonal, symmetric and positive definite.
    ///
    /// With `REPEAT` the step continues from the tension of the previous ones. It moves only
    /// the lanes in `loose` whose tension is still off, or all of them without a mask.
    /// Returns the moved lanes in which some length is off afterwards.
    #[inline(always)]
    fn newton<const REPEAT: bool>(
        &mut self,
        damping: f32,
        loose: Option<[bool; LANES]>,
    ) -> [bool; LANES] {
        let scale = 1.0 / (1.0 + damping);
        let compliance: Lane = from_fn(|l| self.stretch[l] * scale);
        let mut before = ChainRow::default();
        let mut pivot = Lane::default();
        let mut worst = Lane::default();
        for (k, row) in self.chain.iter_mut().enumerate() {
            let (w0, w1) = (self.inv_mass[k], self.inv_mass[k + 1]);
            let d = sub(&self.now[k + 1], &self.now[k]);
            let moved = sub(&d, &sub(&self.old[k + 1], &self.old[k]));
            let square = dot(&d, &d);
            let length: Lane = from_fn(|l| square[l].sqrt().max(MIN_LENGTH));
            let inverse: Lane = from_fn(|l| 1.0 / length[l]);
            let direction = lane3(|c, l| d[c][l] * inverse[l]);
            let rate = dot(&direction, &moved);
            let cosine = dot(&before.direction, &direction);
            let lower: Lane = from_fn(|l| -w0[l] * cosine[l]);
            let upper: Lane = from_fn(|l| lower[l] * pivot[l]);
            pivot = from_fn(|l| 1.0 / (w0[l] + w1[l] + compliance[l] - lower[l] * upper[l]));
            let mut error: Lane =
                from_fn(|l| (self.rest[l] - length[l] - damping * rate[l]) * scale);
            if REPEAT {
                let held = &self.tension[k];
                error = from_fn(|l| error[l] - compliance[l] * held[l]);
                worst = from_fn(|l| worst[l].max(error[l].abs()));
            }
            let load = from_fn(|l| (error[l] - lower[l] * before.load[l]) * pivot[l]);
            *row = ChainRow {
                direction,
                upper,
                load,
            };
            before = *row;
        }

        let active: [bool; LANES] = match loose {
            Some(loose) => from_fn(|l| loose[l] && worst[l] > TOLERANCE * self.rest[l]),
            None => [true; LANES],
        };
        if REPEAT && active == [false; LANES] {
            return active;
        }

        // A spring pulls on two vertices. Carry its force to the next vertex
        // so the reverse sweep computes each vector once.
        let mut next_pull = Lane3::default();
        let mut next_upper = Lane::default();
        let mut tension = Lane::default();
        // Track the new squared lengths. Comparing them needs no square root.
        let (mut shortest, mut longest) = ([f32::INFINITY; LANES], Lane::default());
        let mut next = Lane3::default();
        let mut measure = |a: &Lane3, b: &Lane3| {
            let d = sub(a, b);
            let square = dot(&d, &d);
            shortest = from_fn(|l| square[l].min(shortest[l]));
            longest = from_fn(|l| square[l].max(longest[l]));
        };
        for (k, row) in self.chain.iter().enumerate().rev() {
            tension = from_fn(|l| row.load[l] - next_upper[l] * tension[l]);
            if REPEAT {
                tension = from_fn(|l| if active[l] { tension[l] } else { 0.0 });
                let held = &mut self.tension[k];
                *held = from_fn(|l| held[l] + tension[l]);
            }
            let pull = lane3(|c, l| row.direction[c][l] * tension[l]);
            let (w, p) = (self.inv_mass[k + 1], self.now[k + 1]);
            let moved = lane3(|c, l| p[c][l] + w[l] * (pull[c][l] - next_pull[c][l]));
            self.now[k + 1] = moved;
            if REPEAT {
                if k + 1 < self.inv_mass.len() - 1 {
                    measure(&next, &moved);
                }
                next = moved;
            }
            next_pull = pull;
            next_upper = row.upper;
        }
        let (w, p) = (self.inv_mass[0], self.now[0]);
        self.now[0] = lane3(|c, l| p[c][l] - w[l] * next_pull[c][l]);
        if !REPEAT {
            return [false; LANES];
        }
        measure(&next, &self.now[0]);
        from_fn(|l| {
            let (short, long) = (1.0 - TOLERANCE, 1.0 + TOLERANCE);
            let square = |length: f32| length * length;
            active[l]
                && (shortest[l] < square(self.rest[l] * short)
                    || longest[l] > square(self.rest[l] * long))
        })
    }

    /// Factors the bending system of every yarn into `L D Lᵀ`. It has five diagonals and
    /// depends only on masses and stiffness, so one factorization serves a whole step.
    pub fn factor_bending(&mut self, damping: f32) {
        let compliance: Lane = from_fn(|l| self.bend[l] / (1.0 + damping));
        // Diagonal entries of the two previous rows.
        let (mut d1, mut d2) = ([1.0; LANES], [1.0; LANES]);
        for k in 1..self.chain.len() {
            let [w0, w1, w2]: [Lane; 3] = from_fn(|i| self.inv_mass[k - 1 + i]);
            // Neighbouring triples share two vertices, the ones after them share one.
            let near = if k > 1 { 1.0 } else { 0.0 };
            let far = if k > 2 { 1.0 } else { 0.0 };
            let before = self.bending[k - 1].near;
            let l2: Lane = from_fn(|l| far * w0[l] / d2[l]);
            let l1: Lane =
                from_fn(|l| (near * -2.0 * (w0[l] + w1[l]) - l2[l] * d2[l] * before[l]) / d1[l]);
            let d: Lane = from_fn(|l| {
                let own = w0[l] + 4.0 * w1[l] + w2[l] + compliance[l];
                own - l1[l] * l1[l] * d1[l] - l2[l] * l2[l] * d2[l]
            });
            self.bending[k] = BendRow {
                near: l1,
                far: l2,
                pivot: from_fn(|l| 1.0 / d[l]),
            };
            (d2, d1) = (d1, d);
        }
    }

    /// Bends each yarn towards a straight line, all of its vertices at once. The energy is
    /// quadratic in the second difference of the positions, i.e. in the curvature, which
    /// makes the system linear and separate for x, y and z.
    fn straighten(&mut self, damping: f32) {
        let scale = 1.0 / (1.0 + damping);
        let last = self.chain.len();
        // Keep the intermediate differences in registers in the forward sweep.
        #[inline(always)]
        fn second(v: &[Lane3], k: usize) -> Lane3 {
            let (a, b, c) = (&v[k - 1], &v[k], &v[k + 1]);
            lane3(|i, l| (a[i][l] - b[i][l]) + (c[i][l] - b[i][l]))
        }
        let (mut y1, mut y2) = (Lane3::default(), Lane3::default());
        for k in 1..last {
            let (bend, bend_old) = (second(&self.now, k), second(&self.old, k));
            let row = &self.bending[k];
            let y = lane3(|c, l| {
                let error = bend[c][l] + damping * (bend[c][l] - bend_old[c][l]);
                -error * scale - row.near[l] * y1[c][l] - row.far[l] * y2[c][l]
            });
            self.chain[k].direction = y;
            (y2, y1) = (y1, y);
        }
        // Back substitution. Vertex k + 1 is final once the moment at k is known.
        let (mut m1, mut m2) = (Lane3::default(), Lane3::default());
        let (mut near, mut far) = (Lane::default(), [Lane::default(); 2]);
        for k in (0..last).rev() {
            let m = if k > 0 {
                let (row, y) = (&self.bending[k], &self.chain[k].direction);
                lane3(|c, l| y[c][l] * row.pivot[l] - near[l] * m1[c][l] - far[1][l] * m2[c][l])
            } else {
                Lane3::default()
            };
            let (w, p) = (self.inv_mass[k + 1], self.now[k + 1]);
            self.now[k + 1] =
                lane3(|c, l| p[c][l] + w[l] * ((m[c][l] - m1[c][l]) + (m2[c][l] - m1[c][l])));
            (m2, m1) = (m1, m);
            near = self.bending[k].near;
            far = [self.bending[k].far, far[0]];
        }
        let (w, p) = (self.inv_mass[0], self.now[0]);
        self.now[0] = lane3(|c, l| p[c][l] + w[l] * m2[c][l]);
    }

    /// Resolves contacts and derives the velocity from the motion during the substep.
    pub fn finish(
        &mut self,
        velocity: &mut [Lane3],
        contact: &Contact,
        collider: &impl Fn(Vec3) -> SdfSample,
    ) -> Result<(), &'static str> {
        let per_second = 1.0 / contact.substep;
        for (i, (now, velocity)) in self.now.iter_mut().zip(velocity).enumerate() {
            let (old, w) = (&self.old[i], &self.inv_mass[i]);
            // Check all lanes together before passing positions to the SDF.
            if !now
                .iter()
                .flatten()
                .fold(true, |valid, x| valid & x.is_finite())
            {
                return Err("non-finite update");
            }
            let at = |v: &Lane3, l: usize| Vec3::new(v[0][l], v[1][l], v[2][l]);
            // Keep the common case branch-free so an inlined SDF can run on
            // eight vertices together. Pins and padding both have zero mass inverse.
            let all_free = w.iter().fold(true, |free, &w| free & (w > 0.0));
            let distances: Lane = if all_free {
                from_fn(|l| collider(at(now, l)).dist)
            } else {
                from_fn(|l| {
                    if w[l] > 0.0 {
                        collider(at(now, l)).dist
                    } else {
                        f32::INFINITY
                    }
                })
            };
            for (l, distance) in distances.into_iter().enumerate() {
                // Positive infinity is open space. NaN must reach the error check.
                if distance >= contact.clearance {
                    continue;
                }
                let p = contact.resolve(at(now, l), at(old, l), distance, collider)?;
                for c in 0..3 {
                    now[c][l] = p[c];
                }
            }
            let next = lane3(|c, l| (now[c][l] - old[c][l]) * per_second);
            *velocity = if all_free {
                next
            } else {
                lane3(|c, l| {
                    if w[l] > 0.0 {
                        next[c][l]
                    } else {
                        velocity[c][l]
                    }
                })
            };
        }
        Ok(())
    }
}
