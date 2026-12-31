//! Shapes, veins and translucency of leaves, in the frame of [Leaves::to_blade].
//!
//! A [Blade] is the outline of a [LeafShape] in that frame: X from the base to the tip, Z across
//! and Y through the blade, with the origin at the middle of the length. The outlines are
//! polygons built from simple formulas. They tell species apart and are not botanical data.
//!
//! [Translucency] splits the light on a thin blade into what returns and what passes through.
//!
//! [Leaves::to_blade]: crate::leaf::Leaves::to_blade

use std::f32::consts::PI;

use glam::Vec3;

use crate::leaf::Leaf;
use crate::math::portable::{cos, exp, powf, sin};
use crate::math::pow5;

/// Outlines that belong to the presets of [Leaf].
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum LeafShape {
    /// Five pointed, toothed lobes around the base.
    Maple,
    /// A fan with a notch in the middle of its far edge.
    Ginkgo,
    /// An egg shape with a drawn-out tip.
    Camphor,
    /// Long and narrow with a long taper.
    Bamboo,
}

impl LeafShape {
    /// The preset of [Leaf] with this outline.
    pub const fn leaf(self) -> Leaf {
        match self {
            Self::Maple => Leaf::MAPLE,
            Self::Ginkgo => Leaf::GINKGO,
            Self::Camphor => Leaf::CAMPHOR,
            Self::Bamboo => Leaf::BAMBOO,
        }
    }
}

/// The vein nearest to a point, as returned by [Blade::vein].
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Vein {
    /// Distance in m from the point to the middle line of the vein, within the plane of the
    /// blade.
    pub distance: f32,
    /// Half the width of the vein in m at the nearest point. It shrinks toward the end.
    pub half_width: f32,
}

type P = [f32; 2];

#[derive(Debug, Clone, Copy)]
struct Segment {
    a: P,
    b: P,
    /// Half widths at both ends.
    width: P,
}

/// The shape of one leaf: outline, veins, thickness and a fixed bend.
///
/// Both halves of the blade mirror each other in Z exactly. For a leaf of
/// [size](crate::leaf::Leaves::size) `s`, build the blade from a [Leaf] with its length and
/// width multiplied by `s`, which keeps the thickness.
///
/// ```
/// use symplect3d::foliage::{Blade, LeafShape};
/// use symplect3d::glam::Vec3;
///
/// let shape = LeafShape::Maple;
/// let blade = Blade::new(shape, &shape.leaf())?;
/// assert!(blade.outline(0.0, 0.0) < 0.0);
/// assert!(blade.distance(Vec3::new(0.0, 0.01, 0.0)) > 0.009);
/// # Ok::<(), &'static str>(())
/// ```
#[derive(Debug, Clone)]
pub struct Blade {
    /// Upper half of the outline from the base to the tip, both on the axis.
    outline: Vec<P>,
    veins: Vec<Segment>,
    half: P,
    half_thickness: f32,
    camber: f32,
    fold: f32,
    /// One over the Lipschitz constant of the unscaled field.
    step: f32,
}

impl Blade {
    /// A flat blade with the length, width and thickness of `leaf`. Length and width must lie
    /// between 0.1 mm and 100 m, and the thickness between 0 and the width.
    pub fn new(shape: LeafShape, leaf: &Leaf) -> Result<Self, &'static str> {
        let sizes = 1e-4..=100.0;
        if !sizes.contains(&leaf.length)
            || !sizes.contains(&leaf.width)
            || !(0.0..=leaf.width).contains(&leaf.thickness)
        {
            return Err("blade needs a length and width from 1e-4 to 100 m and a thin blade");
        }
        let (mut outline, mut veins) = match shape {
            LeafShape::Maple => maple(),
            LeafShape::Ginkgo => ginkgo(),
            LeafShape::Camphor => simple(0.65, 1.2, true),
            LeafShape::Bamboo => simple(0.55, 1.35, false),
        };
        // Stretch the drawing so that it spans exactly the length and width of the leaf.
        let (mut low, mut high, mut side) = (f32::MAX, f32::MIN, 0.0_f32);
        for &[x, z] in &outline {
            low = low.min(x);
            high = high.max(x);
            side = side.max(z);
        }
        let half = [0.5 * leaf.length, 0.5 * leaf.width];
        let along = leaf.length / (high - low);
        let across = half[1] / side;
        let place = |[x, z]: P| [(x - low) * along - half[0], z * across];
        for p in &mut outline {
            *p = place(*p);
        }
        for vein in &mut veins {
            vein.a = place(vein.a);
            vein.b = place(vein.b);
            vein.width = vein.width.map(|w| w * leaf.length);
        }
        Ok(Self {
            outline,
            veins,
            half,
            half_thickness: 0.5 * leaf.thickness,
            camber: 0.0,
            fold: 0.0,
            step: 1.0,
        })
    }

    /// Bends the blade. Its middle surface lies at `y = camber · x² / (length / 2) + fold · |z|`,
    /// so `camber` raises base and tip and `fold` is the slope of each half from the midrib.
    /// Beyond the ends of the blade `x` counts as the end. Both must lie within ±2.
    pub fn bent(mut self, camber: f32, fold: f32) -> Result<Self, &'static str> {
        if !(-2.0..=2.0).contains(&camber) || !(-2.0..=2.0).contains(&fold) {
            return Err("blade camber and fold must lie within 2");
        }
        self.camber = camber;
        self.fold = fold;
        // The steepest slope of the middle surface.
        let slope = (4.0 * camber * camber + fold * fold).sqrt();
        self.step = 1.0 / (0.5 * slope + (1.0 + 0.25 * slope * slope).sqrt());
        Ok(self)
    }

    /// Radius of a sphere around the origin that holds the whole blade.
    pub fn bound(&self) -> f32 {
        let [a, b] = self.half;
        let rise = self.camber.abs() * a + self.fold.abs() * b + self.half_thickness;
        (a * a + b * b + rise * rise).sqrt()
    }

    /// Signed distance in m from `(x, z)` to the outline in the plane of the flat blade,
    /// negative inside. It is exact for the polygon.
    pub fn outline(&self, x: f32, z: f32) -> f32 {
        let p = [x, z.abs()];
        let (mut nearest, mut inside) = (f32::INFINITY, false);
        for pair in self.outline.windows(2) {
            let (a, b) = (pair[0], pair[1]);
            nearest = nearest.min(to_segment(p, a, b).0);
            // Count the edges beyond the point. The axis closes the half and is never beyond.
            if (a[0] > p[0]) != (b[0] > p[0])
                && a[1] + (p[0] - a[0]) / (b[0] - a[0]) * (b[1] - a[1]) > p[1]
            {
                inside = !inside;
            }
        }
        let distance = nearest.sqrt();
        if inside {
            -distance
        } else if p[0].is_nan() || p[1].is_nan() {
            f32::NAN
        } else {
            distance
        }
    }

    /// Lower bound of the distance from `p` to the blade, for [sphere_trace].
    ///
    /// A flat blade gives the exact distance. A bend shears the flat field, whose slope then
    /// reaches at most `s / 2 + √(1 + s² / 4)` with `s = √(4 camber² + fold²)`. The result
    /// is divided by this bound, so its Lipschitz constant is at most 1.
    ///
    /// [sphere_trace]: crate::sdf::sphere_trace
    pub fn distance(&self, p: Vec3) -> f32 {
        let [a, _] = self.half;
        let x = p.x.clamp(-a, a);
        let middle = self.camber * x * x / a + self.fold * p.z.abs();
        let through = (p.y - middle).abs() - self.half_thickness;
        let flat = self.outline(p.x, p.z);
        let (out, up) = (flat.max(0.0), through.max(0.0));
        let distance = flat.max(through).min(0.0) + (out * out + up * up).sqrt();
        if p.is_nan() {
            return f32::NAN;
        }
        distance * self.step
    }

    /// Unit normal of the middle surface at `(x, z)` in the frame of the blade, on the side of
    /// +Y. `x` stops at the ends of the blade as in [Blade::distance]. On the fold, `z = 0`,
    /// the slopes of both halves cancel and the normal has no Z component.
    ///
    /// Shade thin leaves with it: where a ray meets the rim, the normal of the SDF points
    /// sideways. A NaN coordinate gives NaN.
    pub fn normal(&self, x: f32, z: f32) -> Vec3 {
        let [a, _] = self.half;
        if x.is_nan() || z.is_nan() {
            return Vec3::NAN;
        }
        let along = 2.0 * self.camber * x.clamp(-a, a) / a;
        let across = if z > 0.0 {
            self.fold
        } else if z < 0.0 {
            -self.fold
        } else {
            0.0
        };
        Vec3::new(-along, 1.0, -across).normalize()
    }

    /// The vein nearest to `(x, z)`: the midrib or main veins and the thinner side veins.
    /// Nearest counts from the edge of a vein, so a side vein does not cut into the midrib.
    pub fn vein(&self, x: f32, z: f32) -> Vein {
        let p = [x, z.abs()];
        let mut best = Vein {
            distance: f32::INFINITY,
            half_width: 0.0,
        };
        for s in &self.veins {
            let (square, t) = to_segment(p, s.a, s.b);
            let distance = square.sqrt();
            let half_width = s.width[0] + (s.width[1] - s.width[0]) * t;
            if distance - half_width < best.distance - best.half_width {
                best = Vein {
                    distance,
                    half_width,
                };
            }
        }
        best
    }
}

/// Squared distance from `p` to the segment `ab` and the place of the nearest point on it.
fn to_segment(p: P, a: P, b: P) -> (f32, f32) {
    let (e, w) = ([b[0] - a[0], b[1] - a[1]], [p[0] - a[0], p[1] - a[1]]);
    let length = e[0] * e[0] + e[1] * e[1];
    let t = if length > 0.0 {
        ((w[0] * e[0] + w[1] * e[1]) / length).clamp(0.0, 1.0)
    } else {
        0.0
    };
    let d = [w[0] - t * e[0], w[1] - t * e[1]];
    (d[0] * d[0] + d[1] * d[1], t)
}

/// Half widths of main and side veins at their start and end, per length of the blade.
const MAIN: P = [0.009, 0.0025];
const SIDE: P = [0.004, 0.0012];

/// Appends a quadratic Bézier curve from `a` to `b` as `steps` points, without `a`.
fn curve(points: &mut Vec<P>, a: P, control: P, b: P, steps: u32) {
    for k in 1..=steps {
        let t = k as f32 / steps as f32;
        let s = 1.0 - t;
        points.push([0, 1].map(|c| s * s * a[c] + 2.0 * s * t * control[c] + t * t * b[c]));
    }
}

/// Appends a curved vein whose width shrinks from `width[0]` to `width[1]`.
fn vein(veins: &mut Vec<Segment>, a: P, control: P, b: P, width: P) {
    const PARTS: u32 = 6;
    let mut points = vec![a];
    curve(&mut points, a, control, b, PARTS);
    let at = |k: usize| width[0] + (width[1] - width[0]) * k as f32 / PARTS as f32;
    veins.extend(points.windows(2).enumerate().map(|(k, pair)| Segment {
        a: pair[0],
        b: pair[1],
        width: [at(k), at(k + 1)],
    }));
}

fn polar(degrees: f32, radius: f32) -> P {
    let angle = degrees * (PI / 180.0);
    [radius * cos(angle), radius * sin(angle)]
}

/// Camphor and bamboo: the half width follows `s^base (1 - s)^tip` from the base to the tip.
fn simple(base: f32, tip: f32, pinnate: bool) -> (Vec<P>, Vec<Segment>) {
    let peak = base / (base + tip);
    let top = powf(peak, base) * powf(1.0 - peak, tip);
    let half = |s: f32| powf(s, base) * powf(1.0 - s, tip) / top;
    const POINTS: u32 = 48;
    let outline = (0..=POINTS)
        .map(|k| {
            // Closer together at both ends, where the outline turns fastest.
            let s = 0.5 - 0.5 * cos(PI * k as f32 / POINTS as f32);
            let z = if k == 0 || k == POINTS { 0.0 } else { half(s) };
            [s, z]
        })
        .collect();
    let mut veins = Vec::new();
    let end = [0.96, 0.0];
    vein(&mut veins, [0.0, 0.0], [0.5, 0.0], end, MAIN);
    if pinnate {
        // Camphor has a strong pair of veins from near the base besides the midrib.
        let (from, to) = ([0.08, 0.0], [0.66, 0.6 * half(0.66)]);
        let bow = [0.28, 0.85 * half(0.28)];
        vein(&mut veins, from, bow, to, [MAIN[0] * 0.6, SIDE[1]]);
        for s in [0.38, 0.54, 0.69, 0.82] {
            let to = [s + 0.11, 0.72 * half(s + 0.11)];
            vein(&mut veins, [s, 0.0], [s + 0.07, 0.3 * half(s)], to, SIDE);
        }
    } else {
        // Bamboo has veins along its whole length.
        for share in [0.36, 0.68] {
            let at = |s: f32| [s, share * half(s)];
            let points: Vec<P> = (0..=12).map(|k| at(0.02 + 0.078 * k as f32)).collect();
            veins.extend(points.windows(2).map(|pair| Segment {
                a: pair[0],
                b: pair[1],
                width: [SIDE[1]; 2],
            }));
        }
    }
    (outline, veins)
}

fn maple() -> (Vec<P>, Vec<Segment>) {
    // Turning points around the junction of the veins, from the base to the middle lobe.
    let corners = [
        polar(180.0, 0.13),
        polar(140.0, 0.24),
        polar(103.0, 0.62),
        polar(75.0, 0.34),
        polar(47.0, 0.90),
        polar(22.0, 0.40),
        [1.0, 0.0],
    ];
    let mut outline = vec![[corners[0][0], 0.0]];
    for pair in corners.windows(2) {
        let (a, b) = (pair[0], pair[1]);
        // Swell every edge outward, to the left of the way from the base to the tip.
        let e = [b[0] - a[0], b[1] - a[1]];
        let control = [
            0.5 * (a[0] + b[0]) - 0.09 * e[1],
            0.5 * (a[1] + b[1]) + 0.09 * e[0],
        ];
        let start = outline.len();
        curve(&mut outline, a, control, b, 9);
        // Teeth along the lobes, but not at the corners.
        let length = (e[0] * e[0] + e[1] * e[1]).sqrt();
        if length > 0.3 {
            for k in [1, 3, 5] {
                let p = &mut outline[start + k];
                p[0] -= 0.022 * e[1] / length;
                p[1] = (p[1] + 0.022 * e[0] / length).max(0.01);
            }
        }
    }
    let mut veins = Vec::new();
    let junction = [-0.11, 0.0];
    for (degrees, reach, width) in [
        (0.0, 0.93, MAIN[0]),
        (47.0, 0.83, MAIN[0] * 0.9),
        (103.0, 0.55, MAIN[0] * 0.7),
    ] {
        let end = polar(degrees, reach);
        let middle = [0, 1].map(|c| 0.5 * (junction[c] + end[c]));
        vein(&mut veins, junction, middle, end, [width, MAIN[1] * 0.6]);
        for share in [0.36, 0.52, 0.68] {
            let from = [0, 1].map(|c| junction[c] + share * (end[c] - junction[c]));
            for turn in [-38.0, 38.0] {
                let way = polar(degrees + turn, 0.20 * (1.0 - share) + 0.03);
                let to = [from[0] + way[0], from[1] + way[1]];
                // The half below the axis is the mirror of the half above.
                if to[1] >= 0.0 {
                    let middle = [0, 1].map(|c| 0.5 * (from[c] + to[c]));
                    vein(&mut veins, from, middle, to, SIDE);
                }
            }
        }
    }
    let stalk = [polar(180.0, 0.13)[0], 0.0];
    vein(
        &mut veins,
        stalk,
        [-0.12, 0.0],
        junction,
        [MAIN[0] * 1.2; 2],
    );
    (outline, veins)
}

fn ginkgo() -> (Vec<P>, Vec<Segment>) {
    const CORNER: f32 = 56.0;
    /// Half the angle of the notch.
    const NOTCH: f32 = 11.0;
    // Radius of the far edge, a shallow wave that dips into the notch.
    let edge = |degrees: f32| {
        let t = degrees / CORNER;
        let notch = (1.0 - degrees / NOTCH).max(0.0);
        1.0 - 0.13 * t * t - 0.30 * notch + 0.018 * sin(degrees * 0.42)
    };
    let mut outline = vec![[0.0, 0.0]];
    let corner = polar(CORNER, edge(CORNER));
    // The sides leave the stalk in a slight hollow.
    let side = [0.55 * corner[0], 0.32 * corner[1]];
    curve(&mut outline, [0.0, 0.0], side, corner, 12);
    const POINTS: u32 = 40;
    for k in 1..=POINTS {
        let degrees = CORNER * (1.0 - k as f32 / POINTS as f32);
        let mut p = polar(degrees, edge(degrees));
        if k == POINTS {
            p[1] = 0.0;
        }
        outline.push(p);
    }
    let mut veins = Vec::new();
    let fork = polar(24.0, 0.30);
    vein(
        &mut veins,
        [0.0, 0.0],
        [0.15, 0.03],
        fork,
        [MAIN[0], SIDE[0]],
    );
    for k in 0..9 {
        let degrees = 3.0 + 6.0 * k as f32;
        let end = polar(degrees, 0.93 * edge(degrees));
        let from = if k < 3 { polar(8.0, 0.12) } else { fork };
        let bow = polar(0.8 * degrees + 6.0, 0.55);
        vein(&mut veins, from, bow, end, SIDE);
    }
    (outline, veins)
}

/// Refractive index of the leaf, for the angle of the path inside it.
const INDEX: f32 = 1.45;

/// Light leaving a thin blade, as shares of the incoming light per color.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Split {
    /// Share that returns to the side of the light.
    pub reflectance: Vec3,
    /// Share that leaves on the other side.
    pub transmittance: Vec3,
}

/// A thin colored blade. The presets are representative values for telling colors apart,
/// not measurements.
///
/// Light that enters is absorbed after Beer and Lambert along a path through the thickness,
/// longer at a slant. A fixed share turns back and the rest passes through. The model knows
/// no multiple reflection inside the blade and no direction of the scattered light.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Translucency {
    /// Absorption coefficient of the pigments per color in 1/m.
    pub absorption: Vec3,
    /// Share of the light inside that turns back, from 0 to 1.
    pub scatter: f32,
    /// Thickness in m between the veins.
    pub thickness: f32,
}

impl Translucency {
    /// Full of chlorophyll, which takes red and blue.
    pub const GREEN: Self = Self {
        absorption: Vec3::new(9000.0, 3200.0, 15000.0),
        scatter: 0.35,
        thickness: 0.2e-3,
    };
    /// The yellow pigments that stay when the chlorophyll is gone.
    pub const YELLOW: Self = Self {
        absorption: Vec3::new(700.0, 1800.0, 16000.0),
        scatter: 0.35,
        thickness: 0.2e-3,
    };
    /// Red anthocyanin of autumn.
    pub const RED: Self = Self {
        absorption: Vec3::new(1500.0, 14000.0, 15000.0),
        scatter: 0.3,
        thickness: 0.15e-3,
    };

    /// Splits the light from `to_light` as seen from `to_view`. Both point away from the
    /// surface and, like `normal`, need not have unit length. Which side of the blade they
    /// are on does not change the result: use the reflectance if both are on one side and
    /// the transmittance otherwise.
    ///
    /// `vein` from 0 to 1 is how much of a vein the point lies on, which triples the
    /// thickness at 1. A wet blade returns less and lets more through. Both shares add up to
    /// at most 1. Returns `None` for a zero or non-finite direction, a `vein` outside 0 to 1
    /// or properties out of range.
    pub fn split(
        &self,
        normal: Vec3,
        to_light: Vec3,
        to_view: Vec3,
        vein: f32,
        wet: bool,
    ) -> Option<Split> {
        let [normal, light, view] = [normal, to_light, to_view].map(Vec3::try_normalize);
        let (normal, light, view) = (normal?, light?, view?);
        let valid = self.absorption.is_finite()
            && self.absorption.min_element() >= 0.0
            && (0.0..=1.0).contains(&self.scatter)
            && self.thickness.is_finite()
            && self.thickness >= 0.0
            && (0.0..=1.0).contains(&vein);
        if !valid {
            return None;
        }
        // A water film has a weaker surface and hides the roughness that scatters.
        let (f0, scatter) = if wet {
            (0.020, 0.6 * self.scatter)
        } else {
            (0.034, self.scatter)
        };
        let [light, view] = [light, view].map(|d| normal.dot(d).abs().min(1.0));
        let surface = |cosine: f32| f0 + (1.0 - f0) * pow5(1.0 - cosine);
        let slant = |cosine: f32| {
            let inside = (1.0 - (1.0 - cosine * cosine) / (INDEX * INDEX)).sqrt();
            1.0 / inside
        };
        let path = self.thickness * (1.0 + 2.0 * vein) * 0.5 * (slant(light) + slant(view));
        let pass = Vec3::from_array(self.absorption.to_array().map(|a| exp(-a * path)));
        let first = surface(light);
        let entering = (1.0 - first) * (1.0 - surface(view));
        Some(Split {
            reflectance: Vec3::splat(first) + pass * pass * (entering * scatter),
            transmittance: pass * (entering * (1.0 - scatter)),
        })
    }
}
