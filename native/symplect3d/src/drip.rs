//! Drops that hang from an edge, neck, break and fall, and threads of liquid between two
//! surfaces (SI units).
//!
//! A [Drip] is an axisymmetric column solved in one dimension: a stack of slices of fixed
//! volume, and the nodes between them move. The distance along the axis, called depth, grows
//! downwards from the upper contact, which is at depth 0. Gravity is a number that pulls
//! toward larger depth. [Drip::new] hangs liquid from an outlet or an edge, and
//! [Drip::bridge] spans it between two disks whose distance [Drip::stretch] changes.
//!
//! # Equations
//!
//! The model is the slender jet of Eggers and Dupont (1994, J. Fluid Mech. 262) in
//! Lagrangian form, after Fuchikami, Ishioka and Kiyono (1999, J. Phys. Soc. Jpn. 68):
//!
//! - Surface tension is minus the gradient of the area of the free surface, taken as cones
//!   between the slice centres. It holds both curvatures of the surface, so necks pinch and
//!   short waves are stable.
//! - Extension meets the viscosity of Trouton, three times the shear viscosity.
//! - [Elasticity] adds the polymer stress of the Oldroyd-B model. With a relaxation time of
//!   0 the liquid is Newtonian with [Liquid::viscosity] again.
//!
//! The viscous and elastic tension are solved implicitly, so that thick liquids take steps
//! as long as thin ones. Capillary waves bound the step: each call splits `dt` by the
//! shortest slice, and returns an error beyond 2²² substeps or a `dt` above 1 s.
//!
//! # Breaking
//!
//! A slice thinner than the pinch radius, between thicker parts, is cut in half and each
//! half stays with its side, so volume is kept exactly. Liquid leaves a surface only this
//! way: the contact line stays pinned at the radius that was given, and there is no contact
//! angle. Small free drops turn into spheres that only fall.
//! A sphere thrown up joins the liquid that still hangs above it when the two touch.
//!
//! # Limits
//!
//! - The flow is uniform across each slice, so the shape of a drop is approximate where the
//!   surface is steep, such as close to a contact much narrower than the drop.
//! - Elastic liquids can show ledges a few slices long on a drop right after it breaks
//!   off.
//! - Shear thinning of [Liquid] is ignored. Threads stretch and barely shear.
//! - Polymers stretch without limit, as in Oldroyd-B. There is no finite extensibility.
//! - No air drag, no wind, no sideways motion. Falling drops pass through each other.
//! - Jets are refused: inflow with a Weber number above 4, after Clanet and Lasheras (1999,
//!   J. Fluid Mech. 383).
//!
//! The solver uses `+ - * /`, `sqrt` and [crate::math::portable], in one thread, so its
//! state has the same bits everywhere.

use std::f64::consts::PI;

use glam::Vec3;

use crate::film::Liquid;
use crate::math::{portable, Aabb};

/// Longest step of one call in seconds.
const MAX_DT: f32 = 1.0;
/// Substeps in one call before the solver gives up.
const MAX_SUBSTEPS: u32 = 1 << 22;
/// Slices of all columns together.
const MAX_CELLS: usize = 1 << 14;
/// Length of a slice as a share of its radius.
const ASPECT: f64 = 0.3;
/// Longest slice of an elastic thread as a share of its radius.
const THREAD: f64 = 1.5;
/// Change of the radius over one long slice, as a share of it.
const CHANGE: f64 = 0.1;
/// Longest slice as a share of the upper contact radius, inverted.
const COARSEST: f64 = 6.0;
/// Weber number of the outlet above which liquid leaves as a jet.
const JET_WEBER: f64 = 4.0;
/// Marks the layout of [Drip::state].
const VERSION: f64 = 1.0;

/// The polymer part of a liquid, after Oldroyd-B.
///
/// `polymer_viscosity` is a share of [Liquid::viscosity], not an addition to it. The rest
/// belongs to the solvent. A thread thins as `exp(-t / (3 relaxation_time))` while its
/// elastic stress balances surface tension.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Elasticity {
    /// Time in seconds over which the stretched polymer relaxes. 0 means no elasticity.
    pub relaxation_time: f32,
    /// Viscosity in Pa·s that the polymer adds at rest, at most [Liquid::viscosity].
    pub polymer_viscosity: f32,
}

/// Liquid that hangs from an outlet or spans two surfaces.
///
/// ```
/// use symplect3d::drip::Drip;
/// use symplect3d::film::Liquid;
///
/// // A drop grows on a rod of 2 mm radius until it falls.
/// let mut drip = Drip::new(Liquid::WATER, 2e-3)?;
/// while drip.profiles().all(|p| p.attached_above()) {
///     drip.step(2e-7, 9.81, 0.01)?;
/// }
/// let fallen: f64 = drip.profiles().filter(|p| !p.attached_above()).map(|p| p.volume()).sum();
/// assert!(fallen > 3e-8 && fallen < 8e-8);
/// # Ok::<(), &'static str>(())
/// ```
#[derive(Debug, Clone)]
pub struct Drip {
    params: Params,
    state: State,
}

#[derive(Debug, Clone, Copy)]
struct Params {
    density: f64,
    tension: f64,
    viscosity: f64,
    polymer: f64,
    relaxation: f64,
    upper: f64,
    /// Contact radius on the lower surface. `None` without one.
    lower: Option<f64>,
    pinch: f64,
}

#[derive(Debug, Clone)]
struct State {
    /// Depth of the lower surface. 0 without one.
    gap: f64,
    /// Volume at the upper and lower contact that is too flat to solve.
    film: [f64; 2],
    columns: Vec<Column>,
    balls: Vec<Ball>,
}

#[derive(Debug, Clone)]
struct Column {
    /// Depth and speed of the nodes, one more than there are slices.
    z: Vec<f64>,
    v: Vec<f64>,
    volume: Vec<f64>,
    /// Axial and radial conformation of the polymer, 1 at rest.
    azz: Vec<f64>,
    arr: Vec<f64>,
    /// Whether the first and the last node are held by a surface.
    top: bool,
    bottom: bool,
}

#[derive(Debug, Clone, Copy)]
struct Ball {
    z: f64,
    v: f64,
    volume: f64,
}

/// Buffers of one substep.
#[derive(Default)]
struct Scratch {
    radius: Vec<f64>,
    area: Vec<f64>,
    stiffness: Vec<f64>,
    stress: Vec<f64>,
    lower: Vec<f64>,
    diagonal: Vec<f64>,
    right: Vec<f64>,
    upper: Vec<f64>,
}

fn cube_root(v: f64) -> f64 {
    if v <= 0.0 {
        return 0.0;
    }
    let mut x = f64::from(portable::powf(v as f32, 1.0 / 3.0));
    for _ in 0..3 {
        x = (2.0 * x + v / (x * x)) / 3.0;
    }
    x
}

/// `exp(-x)` for x >= 0, without the rounding of `f32` for the short steps of the solver.
fn decay(x: f64) -> f64 {
    if x < 0.01 {
        1.0 - x * (1.0 - x * (0.5 - x / 6.0))
    } else {
        f64::from(portable::exp(-x as f32))
    }
}

/// Volume of a spherical cap of height `h` on a circle of radius `a`.
fn cap_volume(a: f64, h: f64) -> f64 {
    PI * h * (3.0 * a * a + h * h) / 6.0
}

impl Column {
    fn cells(&self) -> usize {
        self.volume.len()
    }

    fn length(&self, i: usize) -> f64 {
        self.z[i + 1] - self.z[i]
    }

    fn radius(&self, i: usize) -> f64 {
        (self.volume[i] / (PI * self.length(i))).sqrt()
    }

    fn total(&self) -> f64 {
        self.volume.iter().sum()
    }

    /// Mass per density that node `j` carries.
    fn share(&self, j: usize) -> f64 {
        let above = if j > 0 { self.volume[j - 1] } else { 0.0 };
        let below = self.volume.get(j).copied().unwrap_or(0.0);
        0.5 * (above + below)
    }

    fn pinned(&self, j: usize) -> bool {
        (j == 0 && self.top) || (j == self.cells() && self.bottom)
    }

    /// A column of `cells` slices whose radius follows `radius` over `0..=1`.
    fn shaped(top: f64, length: f64, cells: usize, radius: impl Fn(f64) -> f64) -> Self {
        let d = length / cells as f64;
        let volume = (0..cells)
            .map(|i| {
                let r = radius((i as f64 + 0.5) / cells as f64);
                PI * r * r * d
            })
            .collect();
        Self {
            z: (0..=cells).map(|i| top + d * i as f64).collect(),
            v: vec![0.0; cells + 1],
            volume,
            azz: vec![1.0; cells],
            arr: vec![1.0; cells],
            top: false,
            bottom: false,
        }
    }

    /// A spherical cap of `volume` on a contact circle of radius `a`, which is at rest without
    /// gravity. It hangs from depth 0, or sits on the surface at depth `gap`.
    fn cap(a: f64, volume: f64, bottom: bool, gap: f64) -> Self {
        let mut height = 2.0 * volume / (PI * a * a);
        // The volume grows and curves upwards with the height, so Newton does not overshoot.
        for _ in 0..40 {
            height -= (cap_volume(a, height) - volume) / (0.5 * PI * (a * a + height * height));
        }
        let sphere = (a * a + height * height) / (2.0 * height);
        let top = if bottom { gap - height } else { 0.0 };
        let mut c = Column::shaped(top, height, 8, |s| {
            // Distance from the centre of the sphere along the axis.
            let s = if bottom { 1.0 - s } else { s };
            let x = sphere - height + s * height;
            (sphere * sphere - x * x).max(0.0).sqrt()
        });
        let scale = volume / c.total();
        c.volume.iter_mut().for_each(|v| *v *= scale);
        c.top = !bottom;
        c.bottom = bottom;
        c
    }

    /// Longest stable step of this column.
    fn limit(&self, p: &Params, gravity: f64) -> f64 {
        let mut dt = f64::MAX;
        let damping = p.viscosity - if p.relaxation > 0.0 { p.polymer } else { 0.0 };
        for i in 0..self.cells() {
            let d = self.length(i);
            let r = self.radius(i);
            // Frequency of the shortest capillary wave that the slices can hold, and its
            // viscous damping. An overdamped wave allows longer steps.
            let w2 =
                2.0 * p.tension / (p.density * d * d) * (1.0 / r.max(p.pinch) + 4.0 * r / (d * d));
            let c = 12.0 * damping / (p.density * d * d);
            dt = dt.min((0.4 / w2.sqrt()).max(0.2 * c / w2));
            let stretch = (self.v[i + 1] - self.v[i]).abs();
            if stretch > 0.0 {
                dt = dt.min(0.02 * d / stretch);
            }
            if gravity != 0.0 {
                dt = dt.min(0.2 * (d / gravity.abs()).sqrt());
            }
        }
        dt
    }

    /// Advances the column by `dt`. `inflow` enters the first slice.
    fn advance(
        &mut self,
        p: &Params,
        gravity: f64,
        inflow: f64,
        dt: f64,
        s: &mut Scratch,
    ) -> Result<(), &'static str> {
        let n = self.cells();
        if self.top {
            self.volume[0] += inflow * dt;
        }
        s.radius.clear();
        s.radius.extend((0..n).map(|i| self.radius(i)));
        self.area_gradient(p, &s.radius, &mut s.area);

        let fade = if p.relaxation > 0.0 {
            decay(dt / p.relaxation)
        } else {
            0.0
        };
        let solvent = p.viscosity - p.polymer;
        s.stiffness.clear();
        s.stress.clear();
        for i in 0..n {
            let d = self.length(i);
            let section = self.volume[i] / d;
            // The polymer stress at the end of the step, linear in the strain rate.
            let polymer = p.polymer * (1.0 - fade) * (2.0 * self.azz[i] + self.arr[i]);
            let elastic = if p.relaxation > 0.0 {
                p.polymer / p.relaxation * fade * (self.azz[i] - self.arr[i])
            } else {
                0.0
            };
            s.stiffness.push(section * (3.0 * solvent + polymer) / d);
            s.stress.push(section * elastic);
        }

        s.lower.clear();
        s.diagonal.clear();
        s.right.clear();
        s.upper.clear();
        for j in 0..=n {
            if self.pinned(j) {
                s.lower.push(0.0);
                s.diagonal.push(1.0);
                s.upper.push(0.0);
                s.right.push(self.v[j]);
                continue;
            }
            let mass = p.density * self.share(j);
            let (c0, t0, g0) = if j > 0 {
                (s.stiffness[j - 1], s.stress[j - 1], s.area[j - 1])
            } else {
                (0.0, 0.0, 0.0)
            };
            let (c1, t1, g1) = if j < n {
                (s.stiffness[j], s.stress[j], s.area[j])
            } else {
                (0.0, 0.0, 0.0)
            };
            let mut force = p.tension * (g1 - g0) + t1 - t0 + mass * gravity;
            if self.top && j == 1 && inflow > 0.0 {
                // The momentum of the liquid that leaves the outlet.
                force += p.density * inflow * inflow / (PI * p.upper * p.upper);
            }
            s.lower.push(-c0);
            s.diagonal.push(mass / dt + c0 + c1);
            s.upper.push(-c1);
            s.right.push(mass / dt * self.v[j] + force);
        }
        // Thomas algorithm. The matrix is diagonally dominant.
        for j in 1..=n {
            let factor = s.lower[j] / s.diagonal[j - 1];
            s.diagonal[j] -= factor * s.upper[j - 1];
            s.right[j] -= factor * s.right[j - 1];
        }
        self.v[n] = s.right[n] / s.diagonal[n];
        for j in (0..n).rev() {
            self.v[j] = (s.right[j] - s.upper[j] * self.v[j + 1]) / s.diagonal[j];
        }

        let mut before = self.length(0);
        for j in 0..=n {
            // A held node has the speed of its surface.
            self.z[j] += self.v[j] * dt;
            if j > 0 {
                let after = self.length(j - 1);
                if !(after > 0.0 && after.is_finite()) {
                    return Err("drip became unstable, use a shorter dt or slower surfaces");
                }
                let i = j - 1;
                if p.relaxation > 0.0 {
                    let s = after / before;
                    self.azz[i] = 1.0 + (self.azz[i] * s * s - 1.0) * fade;
                    self.arr[i] = 1.0 + (self.arr[i] / s - 1.0) * fade;
                }
                if j < n {
                    // The old position of node `j` has been overwritten.
                    before = self.z[j + 1] - (self.z[j] - self.v[j] * dt);
                }
            }
        }
        Ok(())
    }

    /// Derivative of the area of the free surface by the length of each slice.
    fn area_gradient(&self, p: &Params, r: &[f64], g: &mut Vec<f64>) {
        let n = self.cells();
        g.clear();
        g.resize(n, 0.0);
        // Change of the radius with the length, at a fixed volume.
        let shrink = |i: usize| -r[i] / (2.0 * self.length(i));
        for i in 0..n - 1 {
            let h = 0.5 * (self.length(i) + self.length(i + 1));
            let (sum, step) = (r[i] + r[i + 1], r[i] - r[i + 1]);
            let cone = (step * step + h * h).sqrt();
            let (a, b) = (shrink(i), shrink(i + 1));
            g[i] += PI * (cone * a + sum * (step * a + 0.5 * h) / cone);
            g[i + 1] += PI * (cone * b + sum * (-step * b + 0.5 * h) / cone);
        }
        for (i, held, contact) in [
            (0, self.top, p.upper),
            (n - 1, self.bottom, p.lower.unwrap_or(p.upper)),
        ] {
            let d = self.length(i);
            let a = shrink(i);
            g[i] += if held {
                // The cone from the contact line to the centre of the slice.
                let step = contact - r[i];
                let cone = (step * step + 0.25 * d * d).sqrt();
                PI * (cone * a + (contact + r[i]) * (-step * a + 0.25 * d) / cone)
            } else {
                // Beyond its centre the slice ends in a paraboloid of its radius and half
                // its volume, so of height d. With q = r²/2d the area is
                // (2π/3)(sqrt(q) (2d + q)^(3/2) - q²).
                let q = r[i] * r[i] / (2.0 * d);
                let dq = -2.0 * q / d;
                let (root, long) = (q.sqrt(), (2.0 * d + q).sqrt());
                2.0 * PI / 3.0
                    * (dq / (2.0 * root) * (2.0 * d + q) * long + 1.5 * root * long * (2.0 + dq)
                        - 2.0 * q * dq)
            };
        }
    }

    /// Halves slice `i`, which keeps volume and momentum. `sloped` shares the volume between
    /// the halves as the radius changes around them.
    fn split_cell(&mut self, i: usize, sloped: bool) {
        let whole = self.volume[i];
        // Halves of one radius would leave a ledge, which then rings as a short capillary
        // wave. Follow the squared radius of the neighbours instead, by the gentler slope.
        // Elastic liquids keep even halves: sloped ones thin their threads at another rate.
        // Slices longer than their radius too: sloping them left a ledge on the liquid that stays.
        let mut tilt = 0.0;
        let n = self.cells();
        if sloped && n > 1 && self.length(i) < self.radius(i) {
            let q = |k: usize| self.volume[k] / self.length(k);
            let slope =
                |a: usize| (q(a + 1) - q(a)) / (0.5 * (self.length(a) + self.length(a + 1)));
            // An end has a slope on one side only.
            let (up, down) = (slope(i.max(1) - 1), slope(i.min(n - 2)));
            if up * down > 0.0 {
                let gentle = if up.abs() < down.abs() { up } else { down };
                tilt = (0.25 * self.length(i) * gentle / q(i)).clamp(-0.5, 0.5);
            }
        }
        let (a, b) = (0.5 * whole * (1.0 - tilt), 0.5 * whole * (1.0 + tilt));
        self.volume[i] = b;
        self.volume.insert(i, a);
        self.azz.insert(i, self.azz[i]);
        self.arr.insert(i, self.arr[i]);
        self.z.insert(i + 1, 0.5 * (self.z[i] + self.z[i + 1]));
        self.v
            .insert(i + 1, (b * self.v[i] + a * self.v[i + 1]) / whole);
    }

    /// Joins slices `i` and `i + 1`, which keeps volume and momentum.
    fn merge(&mut self, i: usize) {
        let (a, b) = (self.volume[i], self.volume[i + 1]);
        let middle = self.v[i + 1];
        // The node between them hands its momentum to the two around it.
        for (j, gain) in [(i, b), (i + 2, a)] {
            if !self.pinned(j) {
                let mass = self.share(j);
                self.v[j] = (mass * self.v[j] + 0.5 * gain * middle) / (mass + 0.5 * gain);
            }
        }
        for c in [&mut self.azz, &mut self.arr] {
            c[i] = (c[i] * a + c[i + 1] * b) / (a + b);
            c.remove(i + 1);
        }
        self.volume[i] = a + b;
        self.volume.remove(i + 1);
        self.z.remove(i + 1);
        self.v.remove(i + 1);
    }

    /// Keeps the length of each slice near [ASPECT] of its radius. A uniform elastic thread
    /// has longer ones, still shorter than π radii, where they stay stable.
    fn remesh(&mut self, p: &Params) {
        let finest = p.pinch;
        let coarsest = (p.upper / COARSEST).max(finest);
        // Only polymers hold a thread that stays uniform while it gets thin. Without long
        // slices it would need thousands of them.
        let longest = if p.relaxation > 0.0 { THREAD } else { ASPECT };
        let target = |c: &Column, i: usize, volume: f64, d: f64| {
            let r = (volume / (PI * d)).sqrt();
            // Change of the radius per unit of depth, from the neighbours.
            let (a, b) = (i.saturating_sub(1), (i + 1).min(c.cells() - 1));
            let apart =
                0.5 * (c.length(a) + c.length(b)) + if b > a + 1 { c.length(i) } else { 0.0 };
            let slope = (c.radius(b) - c.radius(a)).abs() / apart;
            let even = (CHANGE * r / slope.max(1e-9)).clamp(ASPECT * r, longest * r);
            even.clamp(finest, coarsest)
        };
        let mut i = 0;
        while i < self.cells() {
            let d = self.length(i);
            let want = target(self, i, self.volume[i], d);
            if d > 1.6 * want {
                self.split_cell(i, p.relaxation == 0.0);
                i += 2;
                continue;
            }
            if d < 0.6 * want && self.cells() > 2 {
                // Join with the shorter neighbour.
                let up =
                    i > 0 && (i + 1 == self.cells() || self.length(i - 1) < self.length(i + 1));
                let k = if up { i - 1 } else { i };
                let joined = self.length(k) + self.length(k + 1);
                if joined <= 1.6 * target(self, k, self.volume[k] + self.volume[k + 1], joined) {
                    self.merge(k);
                    continue;
                }
            }
            i += 1;
        }
    }

    /// Cuts the column at its thinnest neck below the pinch radius and returns the lower part.
    fn pinch(&mut self, p: &Params) -> Option<Column> {
        let n = self.cells();
        // Nothing to allocate while no slice is thin.
        let thick = |i: usize| self.volume[i] >= PI * p.pinch * p.pinch * self.length(i);
        if (0..n).all(thick) {
            return None;
        }
        let r: Vec<f64> = (0..n).map(|i| self.radius(i)).collect();
        // Without thicker parts on both sides, a thin end only retracts.
        let wide = 2.0 * p.pinch;
        let mut below = vec![self.bottom; n + 1];
        for i in (0..n).rev() {
            below[i] = below[i + 1] || r[i] > wide;
        }
        let mut above = self.top;
        let mut neck: Option<usize> = None;
        for i in 0..n {
            if r[i] < p.pinch && above && below[i + 1] && neck.is_none_or(|k| r[i] < r[k]) {
                neck = Some(i);
            }
            above = above || r[i] > wide;
        }
        let k = neck?;
        let sloped = p.relaxation == 0.0;
        self.split_cell(k, sloped);
        let mut lower = Column {
            z: self.z[k + 1..].to_vec(),
            v: self.v[k + 1..].to_vec(),
            volume: self.volume.split_off(k + 1),
            azz: self.azz.split_off(k + 1),
            arr: self.arr.split_off(k + 1),
            top: false,
            bottom: self.bottom,
        };
        self.z.truncate(k + 2);
        self.v.truncate(k + 2);
        self.bottom = false;
        for c in [self, &mut lower] {
            if c.cells() < 2 {
                c.split_cell(0, sloped);
            }
        }
        Some(lower)
    }

    /// Depth and speed of the centre of mass.
    fn centre(&self) -> (f64, f64) {
        let (mut mass, mut depth, mut speed) = (0.0, 0.0, 0.0);
        for i in 0..self.cells() {
            let m = self.volume[i];
            mass += m;
            depth += m * 0.5 * (self.z[i] + self.z[i + 1]);
            speed += m * 0.5 * (self.v[i] + self.v[i + 1]);
        }
        (depth / mass, speed / mass)
    }

    /// Depth and radius at the ends and at the centres of the slices.
    fn knots(&self, p: &Params) -> Vec<(f64, f64)> {
        let n = self.cells();
        let mut knots = Vec::with_capacity(n + 2);
        knots.push((self.z[0], if self.top { p.upper } else { 0.0 }));
        for i in 0..n {
            knots.push((0.5 * (self.z[i] + self.z[i + 1]), self.radius(i)));
        }
        let lower = p.lower.unwrap_or(0.0);
        knots.push((self.z[n], if self.bottom { lower } else { 0.0 }));
        knots
    }
}

impl State {
    fn attached(&self, top: bool) -> Option<usize> {
        self.columns
            .iter()
            .position(|c| if top { c.top } else { c.bottom })
    }

    /// Cuts necks, turns small drops into balls and flat rests into films, and gives the
    /// films back to a column once they are deep enough.
    fn settle(&mut self, p: &Params) {
        let mut i = 0;
        while i < self.columns.len() {
            if let Some(lower) = self.columns[i].pinch(p) {
                self.columns.insert(i + 1, lower);
                continue;
            }
            let c = &self.columns[i];
            let length = c.z[c.cells()] - c.z[0];
            let volume = c.total();
            let round = cube_root(volume * 0.75 / PI);
            if !c.top && !c.bottom && round < 0.25 * p.upper && length < 5.0 * round {
                let (z, v) = c.centre();
                self.balls.push(Ball { z, v, volume });
                self.columns.remove(i);
                continue;
            }
            if c.top != c.bottom {
                let (end, contact) = if c.top {
                    (0, p.upper)
                } else {
                    (1, p.lower.unwrap_or(p.upper))
                };
                if length < 0.25 * contact {
                    self.film[end] += volume;
                    self.columns.remove(i);
                    continue;
                }
            }
            i += 1;
        }
        for (end, contact) in [(0, Some(p.upper)), (1, p.lower)] {
            let Some(a) = contact else { continue };
            if let Some(k) = self.attached(end == 0) {
                if self.film[end] > 0.0 {
                    let cell = if end == 0 {
                        0
                    } else {
                        self.columns[k].cells() - 1
                    };
                    self.columns[k].volume[cell] += self.film[end];
                    self.film[end] = 0.0;
                }
                continue;
            }
            // A spherical cap half as high as the contact radius is the smallest column.
            if self.film[end] >= cap_volume(a, 0.5 * a) {
                let c = Column::cap(a, self.film[end], end == 1, self.gap);
                self.columns.push(c);
                self.film[end] = 0.0;
            }
        }
    }

    /// Drops that fly back up into the liquid on the upper contact join it.
    fn rejoin_above(&mut self) {
        let Some(k) = self.attached(true) else { return };
        let c = &mut self.columns[k];
        let n = c.cells();
        let (tip, speed) = (c.z[n], c.v[n]);
        let mut back = 0.0;
        // A column that spans the gap has no tip to fly into.
        if !c.bottom {
            self.balls.retain(|b| {
                let joins = b.z - cube_root(b.volume * 0.75 / PI) <= tip && b.v < speed.min(0.0);
                if joins {
                    back += b.volume;
                }
                !joins
            });
            c.volume[n - 1] += back;
        }
    }

    /// Drops that reach the lower surface, or the liquid on it, join it.
    fn land(&mut self, p: &Params) {
        self.rejoin_above();
        if p.lower.is_none() {
            return;
        }
        let sitting = self.attached(false);
        let floor = sitting.map_or(self.gap, |k| self.columns[k].z[0]);
        let mut landed = 0.0;
        // A column that spans the gap leaves no place to fall to.
        if sitting.is_none_or(|k| !self.columns[k].top) {
            self.balls.retain(|b| {
                let lands = b.z + cube_root(b.volume * 0.75 / PI) >= floor && b.v >= 0.0;
                if lands {
                    landed += b.volume;
                }
                !lands
            });
            self.columns.retain(|c| {
                let lands = !c.top && !c.bottom && c.z[c.cells()] >= floor;
                if lands {
                    landed += c.total();
                }
                !lands
            });
        }
        if landed > 0.0 {
            match self.attached(false) {
                Some(k) => self.columns[k].volume[0] += landed,
                None => self.film[1] += landed,
            }
        }
    }
}

impl Drip {
    /// An outlet, or the rim of an edge, of `radius` metres that is still dry.
    pub fn new(liquid: Liquid, radius: f32) -> Result<Self, &'static str> {
        let params = Params::new(liquid, radius, None)?;
        Ok(Self {
            params,
            state: State {
                gap: 0.0,
                film: [0.0; 2],
                columns: Vec::new(),
                balls: Vec::new(),
            },
        })
    }

    /// `volume` m³ of liquid between two disks, `gap` metres apart, with contact circles of
    /// `upper` and `lower` metres radius. The surface starts as a parabola between them, so
    /// less volume than a cone gives it a waist. `gap` may be at most 1000 times `upper`.
    pub fn bridge(
        liquid: Liquid,
        upper: f32,
        lower: f32,
        gap: f32,
        volume: f64,
    ) -> Result<Self, &'static str> {
        let params = Params::new(liquid, upper, Some(lower))?;
        let gap = f64::from(gap);
        let upper = params.upper;
        if !(gap >= 0.25 * upper && gap <= 1000.0 * upper) {
            return Err("drip gap must be 0.25 to 1000 times the upper radius");
        }
        let lower = f64::from(lower);
        // Volume of r(s) = cone(s) + 4 w s (1 - s) is quadratic in the waist w.
        let step = lower - upper;
        let cone = upper * upper + upper * step + step * step / 3.0;
        let mixed = 4.0 / 3.0 * upper + 2.0 / 3.0 * step;
        let square = 8.0 / 15.0;
        let need = volume / (PI * gap);
        let root = mixed * mixed - 4.0 * square * (cone - need);
        let waist = (root.sqrt() - mixed) / (2.0 * square);
        let narrowest = 0.5 * upper.min(lower);
        if !(volume.is_finite() && root >= 0.0 && waist > -narrowest && waist < 4.0 * upper) {
            return Err("drip volume does not fit between the disks");
        }
        let finest = ASPECT * (upper.min(lower) + waist.min(0.0));
        let cells = ((gap / finest.min(upper / COARSEST)).ceil() as usize).clamp(4, MAX_CELLS / 2);
        let mut column = Column::shaped(0.0, gap, cells, |s| {
            upper + step * s + 4.0 * waist * s * (1.0 - s)
        });
        let scale = volume / column.total();
        column.volume.iter_mut().for_each(|v| *v *= scale);
        column.top = true;
        column.bottom = true;
        Ok(Self {
            params,
            state: State {
                gap,
                film: [0.0; 2],
                columns: vec![column],
                balls: Vec::new(),
            },
        })
    }

    /// Adds the polymer of a viscoelastic liquid.
    pub fn with_elasticity(mut self, elasticity: Elasticity) -> Result<Self, &'static str> {
        let time = f64::from(elasticity.relaxation_time);
        let polymer = f64::from(elasticity.polymer_viscosity);
        if !(time.is_finite() && time >= 0.0 && polymer >= 0.0 && polymer <= self.params.viscosity)
        {
            return Err("drip elasticity needs a finite time and a share of the viscosity");
        }
        self.params.relaxation = time;
        self.params.polymer = polymer;
        Ok(self)
    }

    /// Sets the radius below which a neck breaks, 1/50 of the narrower contact by default.
    /// It is also the shortest slice. A smaller one costs smaller time steps.
    pub fn with_pinch_radius(mut self, radius: f32) -> Result<Self, &'static str> {
        let radius = f64::from(radius);
        let contact = self.params.upper.min(self.params.lower.unwrap_or(f64::MAX));
        if !(radius >= 1e-3 * contact && radius <= 0.2 * contact) {
            return Err("drip pinch radius must be 0.001 to 0.2 of the contact radius");
        }
        self.params.pinch = radius;
        Ok(self)
    }

    /// Advances by `dt` seconds while `inflow` m³/s enter at the upper contact.
    ///
    /// `gravity` pulls toward larger depth, in m/s². Without a lower surface it must not be
    /// negative. On an error the state stays as it was.
    pub fn step(&mut self, inflow: f32, gravity: f32, dt: f32) -> Result<(), &'static str> {
        self.run(inflow, gravity, dt, None)
    }

    /// Like [Drip::step] without inflow, while the lower surface of a [Drip::bridge] moves at
    /// a steady speed to `gap` metres below the upper one. Liquid on it moves along. A surface
    /// that both move is given by their distance, plus the acceleration of the upper one in
    /// `gravity`.
    pub fn stretch(&mut self, gap: f32, gravity: f32, dt: f32) -> Result<(), &'static str> {
        if self.params.lower.is_none() {
            return Err("drip has no lower surface");
        }
        let gap = f64::from(gap);
        if !(gap >= 0.25 * self.params.upper && gap <= 1000.0 * self.params.upper) {
            return Err("drip gap must be 0.25 to 1000 times the upper radius");
        }
        if dt == 0.0 && gap != self.state.gap {
            return Err("drip surfaces cannot jump, give a dt above 0");
        }
        self.run(0.0, gravity, dt, Some(gap))
    }

    fn run(
        &mut self,
        inflow: f32,
        gravity: f32,
        dt: f32,
        gap: Option<f64>,
    ) -> Result<(), &'static str> {
        let p = self.params;
        if !(0.0..=MAX_DT).contains(&dt) {
            return Err("drip dt must be 0 to 1 s");
        }
        if !(gravity.abs() <= 1e4 && (p.lower.is_some() || gravity >= 0.0)) {
            return Err("drip gravity must be finite, at most 1e4 m/s², and downward at an outlet");
        }
        let flow = f64::from(inflow);
        let weber =
            2.0 * p.density * flow * flow / (PI * PI * p.tension * p.upper * p.upper * p.upper);
        if !(flow >= 0.0 && weber <= JET_WEBER) {
            return Err("drip inflow must be nonnegative and slow enough to drip, not jet");
        }
        let (gravity, dt) = (f64::from(gravity), f64::from(dt));
        // A copy, so that an error leaves the state as it was.
        let mut next = self.state.clone();
        let speed = gap.map_or(0.0, |to| (to - next.gap) / dt.max(f64::MIN_POSITIVE));
        let mut scratch = Scratch::default();
        let mut left = dt;
        let mut steps = 0;
        next.settle(&p);
        while left > 0.0 {
            steps += 1;
            if steps > MAX_SUBSTEPS {
                return Err("drip dt needs too many substeps");
            }
            for c in &mut next.columns {
                if c.bottom {
                    let n = c.cells();
                    c.v[n] = speed;
                }
            }
            let mut h = left;
            for c in &next.columns {
                h = h.min(c.limit(&p, gravity));
            }
            // Without this, the rounding of the last step leaves a sliver.
            if left < 1.5 * h {
                h = if left <= h { left } else { 0.5 * left };
            }
            for c in &mut next.columns {
                c.advance(&p, gravity, flow, h, &mut scratch)?;
                c.remesh(&p);
            }
            next.gap += speed * h;
            if next.attached(true).is_none() {
                next.film[0] += flow * h;
            }
            for b in &mut next.balls {
                b.z += (b.v + 0.5 * gravity * h) * h;
                b.v += gravity * h;
            }
            next.settle(&p);
            next.land(&p);
            if next.columns.iter().map(Column::cells).sum::<usize>() > MAX_CELLS {
                return Err("drip needs too many slices, use a larger pinch radius");
            }
            left -= h;
        }
        if let Some(to) = gap {
            next.gap = to;
            for c in next.columns.iter_mut().filter(|c| c.bottom) {
                let n = c.cells();
                c.z[n] = to;
            }
        }
        self.state = next;
        Ok(())
    }

    /// Liquid in m³: columns, free drops and what rests flat at the contacts.
    pub fn volume(&self) -> f64 {
        let s = &self.state;
        s.film[0]
            + s.film[1]
            + s.columns.iter().map(Column::total).sum::<f64>()
            + s.balls.iter().map(|b| b.volume).sum::<f64>()
    }

    /// Depth of the lower surface in m.
    pub fn gap(&self) -> Option<f32> {
        self.params.lower.map(|_| self.state.gap as f32)
    }

    /// Each connected body of liquid: the hanging ones and those in flight.
    pub fn profiles(&self) -> impl Iterator<Item = DropProfile<'_>> {
        let columns = self.state.columns.iter().map(Body::Column);
        let balls = self.state.balls.iter().map(Body::Ball);
        columns.chain(balls).map(|body| DropProfile {
            params: &self.params,
            body,
        })
    }

    /// Forgets the free drops whose centre is deeper than `depth` metres, and returns their
    /// volume in m³.
    pub fn discard_below(&mut self, depth: f32) -> f64 {
        let depth = f64::from(depth);
        let mut gone = 0.0;
        self.state.balls.retain(|b| {
            let below = b.z > depth;
            if below {
                gone += b.volume;
            }
            !below
        });
        self.state.columns.retain(|c| {
            let below = !c.top && !c.bottom && c.centre().0 > depth;
            if below {
                gone += c.total();
            }
            !below
        });
        gone
    }

    /// The surface as it is now, ready for distance queries.
    pub fn shape(&self) -> DripShape {
        let mut bodies: Vec<Vec<(f32, f32)>> = self
            .state
            .columns
            .iter()
            .map(|c| outline(&c.knots(&self.params), c.top, c.bottom))
            .collect();
        bodies.extend(self.state.balls.iter().map(sphere_outline));
        DripShape::new(bodies)
    }

    /// Everything that changes from step to step. [Drip::set_state] takes it back. The layout
    /// may change between versions.
    pub fn state(&self) -> Vec<f64> {
        let s = &self.state;
        let mut out = vec![
            VERSION,
            s.gap,
            s.film[0],
            s.film[1],
            s.columns.len() as f64,
            s.balls.len() as f64,
        ];
        for c in &s.columns {
            out.extend([
                c.cells() as f64,
                f64::from(u8::from(c.top) + 2 * u8::from(c.bottom)),
            ]);
            for part in [&c.z, &c.v, &c.volume, &c.azz, &c.arr] {
                out.extend_from_slice(part);
            }
        }
        for b in &s.balls {
            out.extend([b.z, b.v, b.volume]);
        }
        out
    }

    /// Restores what [Drip::state] returned, so that the liquid resumes with the same bits.
    /// Liquid, contacts, elasticity and pinch radius are not part of the state, so set them
    /// as before. Rejects a state that does not fit and leaves this one unchanged then.
    ///
    /// ```
    /// use symplect3d::drip::Drip;
    /// use symplect3d::film::Liquid;
    ///
    /// let mut drip = Drip::new(Liquid::SALIVA, 2e-3)?;
    /// drip.step(1e-7, 9.81, 0.1)?;
    /// let saved = drip.state();
    ///
    /// let mut resumed = Drip::new(Liquid::SALIVA, 2e-3)?;
    /// resumed.set_state(&saved)?;
    /// assert_eq!(resumed.state_hash(), drip.state_hash());
    /// # Ok::<(), &'static str>(())
    /// ```
    pub fn set_state(&mut self, state: &[f64]) -> Result<(), &'static str> {
        let next = read_state(state, &self.params).ok_or("drip state does not fit")?;
        self.state = next;
        Ok(())
    }

    /// FNV-1a hash of the bits of [Drip::state], for reproducibility checks.
    pub fn state_hash(&self) -> u64 {
        self.state()
            .into_iter()
            .flat_map(|v| v.to_bits().to_le_bytes())
            .fold(0xcbf2_9ce4_8422_2325, |hash, byte| {
                (hash ^ u64::from(byte)).wrapping_mul(0x100_0000_01b3)
            })
    }
}

fn read_state(state: &[f64], p: &Params) -> Option<State> {
    if !state.iter().all(|v| v.is_finite()) {
        return None;
    }
    let mut rest = state;
    let mut take = |n: usize| {
        let (head, tail) = (rest.get(..n)?, rest.get(n..)?);
        rest = tail;
        Some(head)
    };
    let count =
        |v: f64| (v >= 0.0 && v <= MAX_CELLS as f64 && v.fract() == 0.0).then_some(v as usize);
    let head = take(6)?;
    let (gap, film) = (head[1], [head[2], head[3]]);
    let gap_fits = match p.lower {
        Some(_) => gap >= 0.25 * p.upper && gap <= 1000.0 * p.upper,
        None => gap == 0.0 && film[1] == 0.0,
    };
    if head[0] != VERSION || !gap_fits || film.iter().any(|&v| v < 0.0) {
        return None;
    }
    let (columns, balls) = (count(head[4])?, count(head[5])?);
    let mut s = State {
        gap,
        film,
        columns: Vec::new(),
        balls: Vec::new(),
    };
    let mut cells = 0;
    for _ in 0..columns {
        let head = take(2)?;
        let n = count(head[0]).filter(|&n| n > 0)?;
        let ends = count(head[1]).filter(|&e| e < 4)?;
        cells += n;
        if cells > MAX_CELLS || (ends & 2 != 0 && p.lower.is_none()) {
            return None;
        }
        let c = Column {
            z: take(n + 1)?.to_vec(),
            v: take(n + 1)?.to_vec(),
            volume: take(n)?.to_vec(),
            azz: take(n)?.to_vec(),
            arr: take(n)?.to_vec(),
            top: ends & 1 != 0,
            bottom: ends & 2 != 0,
        };
        let positive = c
            .volume
            .iter()
            .chain(&c.azz)
            .chain(&c.arr)
            .all(|&v| v > 0.0);
        if !positive || c.z.windows(2).any(|w| w[1] <= w[0]) {
            return None;
        }
        s.columns.push(c);
    }
    for _ in 0..balls {
        let b = take(3)?;
        if b[2] <= 0.0 {
            return None;
        }
        s.balls.push(Ball {
            z: b[0],
            v: b[1],
            volume: b[2],
        });
    }
    rest.is_empty().then_some(s)
}

impl Params {
    fn new(liquid: Liquid, upper: f32, lower: Option<f32>) -> Result<Self, &'static str> {
        let properties = [liquid.density, liquid.viscosity, liquid.surface_tension];
        if !properties.iter().all(|v| v.is_finite() && *v > 0.0) {
            return Err("drip needs a finite positive density, viscosity and surface tension");
        }
        let fits = |r: f32| (1e-5..=0.1).contains(&r);
        if !(fits(upper) && lower.is_none_or(fits)) {
            return Err("drip contact radius must be 10 µm to 0.1 m");
        }
        let (upper, lower) = (f64::from(upper), lower.map(f64::from));
        Ok(Self {
            density: f64::from(liquid.density),
            tension: f64::from(liquid.surface_tension),
            viscosity: f64::from(liquid.viscosity),
            polymer: 0.0,
            relaxation: 0.0,
            upper,
            lower,
            pinch: upper.min(lower.unwrap_or(upper)) / 50.0,
        })
    }
}

#[derive(Clone, Copy)]
enum Body<'a> {
    Column(&'a Column),
    Ball(&'a Ball),
}

/// One connected body of liquid. Depths are in m below the upper contact.
#[derive(Clone, Copy)]
pub struct DropProfile<'a> {
    params: &'a Params,
    body: Body<'a>,
}

impl DropProfile<'_> {
    /// Volume in m³.
    pub fn volume(&self) -> f64 {
        match self.body {
            Body::Column(c) => c.total(),
            Body::Ball(b) => b.volume,
        }
    }

    /// Whether the body touches the upper contact.
    pub fn attached_above(&self) -> bool {
        matches!(self.body, Body::Column(c) if c.top)
    }

    /// Whether the body touches the lower surface.
    pub fn attached_below(&self) -> bool {
        matches!(self.body, Body::Column(c) if c.bottom)
    }

    /// Depth of the centre of mass.
    pub fn centre(&self) -> f64 {
        match self.body {
            Body::Column(c) => c.centre().0,
            Body::Ball(b) => b.z,
        }
    }

    /// Speed of the centre of mass in m/s, positive toward larger depth.
    pub fn speed(&self) -> f64 {
        match self.body {
            Body::Column(c) => c.centre().1,
            Body::Ball(b) => b.v,
        }
    }

    /// Depth, radius and slope `d radius / d depth` from the upper end to the lower one.
    ///
    /// The ends are the contact lines, or points of radius 0, where the slope is that of the
    /// nearest piece of the outline and not the vertical one of a round tip. A small free drop
    /// is a sphere.
    pub fn samples(&self) -> impl Iterator<Item = (f32, f32, f32)> {
        let knots = match self.body {
            Body::Column(c) => c.knots(self.params),
            Body::Ball(b) => sphere_outline(b)
                .into_iter()
                .map(|(z, r)| (f64::from(z), f64::from(r)))
                .collect(),
        };
        let last = knots.len() - 1;
        (0..knots.len()).map(move |i| {
            let (a, b) = (knots[i.saturating_sub(1)], knots[(i + 1).min(last)]);
            let slope = (b.1 - a.1) / (b.0 - a.0).max(1e-12);
            (knots[i].0 as f32, knots[i].1 as f32, slope as f32)
        })
    }
}

fn sphere_outline(b: &Ball) -> Vec<(f32, f32)> {
    let radius = cube_root(b.volume * 0.75 / PI) as f32;
    let z = b.z as f32;
    (0..=16)
        .map(|i| {
            let angle = std::f32::consts::PI * i as f32 / 16.0;
            let across = if i == 0 || i == 16 {
                0.0
            } else {
                radius * portable::sin(angle)
            };
            (z - radius * portable::cos(angle), across)
        })
        .collect()
}

/// A smooth outline through the knots: a monotone cubic of the squared radius (Fritsch and
/// Carlson), which does not overshoot at necks and makes free tips round.
fn outline(knots: &[(f64, f64)], top: bool, bottom: bool) -> Vec<(f32, f32)> {
    let n = knots.len();
    let chord: Vec<(f64, f64)> = knots
        .windows(2)
        .map(|w| {
            let h = (w[1].0 - w[0].0).max(1e-12);
            (h, (w[1].1 * w[1].1 - w[0].1 * w[0].1) / h)
        })
        .collect();
    let slope: Vec<f64> = (0..n)
        .map(|i| {
            if i == 0 || i == n - 1 {
                return chord[i.min(n - 2)].1;
            }
            let ((h0, d0), (h1, d1)) = (chord[i - 1], chord[i]);
            if d0 * d1 <= 0.0 {
                0.0
            } else {
                3.0 * (h0 + h1) / ((2.0 * h1 + h0) / d0 + (h1 + 2.0 * h0) / d1)
            }
        })
        .collect();
    let mut points = Vec::with_capacity(4 * n + 16);
    // The flat face on a surface closes the body.
    if top {
        points.push((knots[0].0 as f32, 0.0));
    }
    for i in 0..n - 1 {
        let ((z0, r0), (_, r1)) = (knots[i], knots[i + 1]);
        let h = chord[i].0;
        let (a, b) = (r0 * r0, r1 * r1);
        let (ma, mb) = (slope[i] * h, slope[i + 1] * h);
        let tip = if i == 0 && !top {
            Some(false)
        } else if i == n - 2 && !bottom {
            Some(true)
        } else {
            None
        };
        let parts = if tip.is_some() { 8 } else { 3 };
        for k in 0..parts {
            let mut f = k as f64 / parts as f64;
            // Points crowd toward a free tip, where the outline turns fastest.
            match tip {
                Some(false) => f *= f,
                Some(true) => f = 1.0 - (1.0 - f) * (1.0 - f),
                None => {}
            }
            let (f2, f3) = (f * f, f * f * f);
            let r2 = a * (2.0 * f3 - 3.0 * f2 + 1.0)
                + ma * (f3 - 2.0 * f2 + f)
                + b * (3.0 * f2 - 2.0 * f3)
                + mb * (f3 - f2);
            points.push(((z0 + h * f) as f32, r2.max(0.0).sqrt() as f32));
        }
    }
    points.push((knots[n - 1].0 as f32, knots[n - 1].1 as f32));
    if bottom {
        points.push((knots[n - 1].0 as f32, 0.0));
    }
    points
}

/// The surface of a [Drip] at one moment, around the Y axis: depth is `-y`, so the upper
/// contact is at the origin and the liquid lies below it.
#[derive(Debug, Clone)]
pub struct DripShape {
    bodies: Vec<Outline>,
}

#[derive(Debug, Clone)]
struct Outline {
    /// Depth and radius, by increasing depth.
    points: Vec<(f32, f32)>,
    widest: f32,
}

impl DripShape {
    fn new(bodies: Vec<Vec<(f32, f32)>>) -> Self {
        let bodies = bodies
            .into_iter()
            .map(|points| Outline {
                widest: points.iter().fold(0.0, |m, p| m.max(p.1)),
                points,
            })
            .collect();
        Self { bodies }
    }

    /// Signed distance in m to the outline turned around the axis, negative inside. It is
    /// exact for the cones between the outline points, so sphere tracing can take full steps.
    /// Infinite without liquid.
    pub fn distance(&self, p: Vec3) -> f32 {
        let (depth, across) = (-p.y, (p.x * p.x + p.z * p.z).sqrt());
        let mut signed = f32::INFINITY;
        for body in &self.bodies {
            let points = &body.points;
            let (first, last) = (points[0].0, points[points.len() - 1].0);
            let outside = (first - depth).max(depth - last).max(across - body.widest);
            if outside >= signed {
                continue;
            }
            let at = points
                .partition_point(|q| q.0 < depth)
                .clamp(1, points.len() - 1);
            let mut best = f32::INFINITY;
            let segment = |i: usize, best: &mut f32| {
                let ((z0, r0), (z1, r1)) = (points[i - 1], points[i]);
                let (dz, dr) = (z1 - z0, r1 - r0);
                let length = dz * dz + dr * dr;
                let t = if length > 0.0 {
                    (((depth - z0) * dz + (across - r0) * dr) / length).clamp(0.0, 1.0)
                } else {
                    0.0
                };
                let (ez, er) = (depth - z0 - t * dz, across - r0 - t * dr);
                *best = best.min((ez * ez + er * er).sqrt());
            };
            // Outwards from the depth of the point, as long as a segment can still be nearer.
            for i in (1..=at).rev() {
                if depth - points[i].0 > best {
                    break;
                }
                segment(i, &mut best);
            }
            for i in at + 1..points.len() {
                if points[i - 1].0 - depth > best {
                    break;
                }
                segment(i, &mut best);
            }
            let inside = depth > first && depth < last && {
                let ((z0, r0), (z1, r1)) = (points[at - 1], points[at]);
                let t = if z1 > z0 {
                    (depth - z0) / (z1 - z0)
                } else {
                    0.0
                };
                across < r0 + (r1 - r0) * t
            };
            signed = signed.min(if inside { -best } else { best });
        }
        signed
    }

    /// Box around all liquid. `None` without any.
    pub fn bounds(&self) -> Option<Aabb> {
        let mut bounds: Option<(Vec3, Vec3)> = None;
        for body in &self.bodies {
            let (first, last) = (body.points[0].0, body.points[body.points.len() - 1].0);
            let min = Vec3::new(-body.widest, -last, -body.widest);
            let max = Vec3::new(body.widest, -first, body.widest);
            bounds = Some(match bounds {
                Some((a, b)) => (a.min(min), b.max(max)),
                None => (min, max),
            });
        }
        bounds.map(|(a, b)| Aabb::new(a, b))
    }
}
