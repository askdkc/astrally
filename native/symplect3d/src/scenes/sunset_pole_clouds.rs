//! Built-in Scene 1: sunset_pole_clouds
//!
//! Weathered Japanese concrete utility pole with galvanized crossarms, ceramic insulators,
//! cylindrical transformer, and wind-swaying power lines
//! silhouetted against dramatic advected sunset cumulus clouds.

mod clouds;

use std::cell::RefCell;

use glam::{Vec2, Vec3, Vec3Swizzles, Vec4, Vec4Swizzles};

use crate::camera::{Camera, OrbitTrajectory};
use crate::field::{CloudField, CloudMemo, WindField};
use crate::material::{weathered_concrete, weathered_steel, LightingRig, Material};
use crate::math::portable::{exp, sin};
use crate::math::{lerp, smoothstep, Aabb, Ray};
use crate::render::{BackgroundTarget, RenderConfig, SampleId, Scene, SceneFrame};
use crate::sdf::{
    lanes_of, soft_shadow, sphere_trace, sphere_trace_batch, Hit, SdfBatch, SdfLanes, SdfSample,
};

const SURF_POLE: u16 = 1;
const SURF_STEEL: u16 = 2;
const SURF_INSULATOR: u16 = 3;
const SURF_TRANSFORMER: u16 = 4;
const SURF_WIRE: u16 = 5;
const SPAN: f32 = 13.8;
const END_DROP: f32 = 1.10;
const ANCHOR_RISE: f32 = 0.18;
const ANCHOR_Z: f32 = 0.14;
const MID_DROP: f32 = 0.62;
/// Shadow steps are never longer than the distance to the scene, so rays that pass along the
/// wires take many of them.
const SHADOW_STEPS: u32 = 64;
const WIRE_X: f32 = 0.95;
const WIRE_RADIUS: f32 = 0.011;
const WIRE_ANCHORS: [(f32, f32); 4] = [
    (-WIRE_X, 7.85),
    (WIRE_X, 7.85),
    (-WIRE_X, 8.95),
    (WIRE_X, 8.95),
];
/// Depths where the straight parts of a wire meet.
const WIRE_JOINTS: [f32; 3] = [-0.5 * SPAN, ANCHOR_Z, 0.5 * SPAN];
/// Along z a wire moves at most 0.119 m in Y and 0.034 m in X per meter. The gap to it at the
/// same depth is therefore at most sqrt(1 + 0.119^2 + 0.034^2) times its distance.
const WIRE_SLANT: f32 = 1.0102;

/// Bottom radius, top radius and height.
const POLE: [f32; 3] = [0.18, 0.115, 10.2];
const FAR_POLE: [f32; 3] = [0.16, 0.11, 8.6];
const ARM_HEIGHTS: [f32; 2] = [8.95, 7.85];

// Center and half-extents of boxes around groups of shapes. Those of the arms are
// relative to the height of the arm.
const ARM_BOX: [Vec3; 2] = [Vec3::new(0.0, -0.199, 0.115), Vec3::new(1.15, 0.40, 0.094)];
const FAR_ARM_BOX: [Vec3; 2] = [Vec3::new(0.0, -0.0925, 0.0), Vec3::new(1.10, 0.1125, 0.055)];
const TRANSFORMER_BOX: [Vec3; 2] = [Vec3::new(-0.31, 6.57, 0.02), Vec3::new(0.31, 0.44, 0.26)];
/// Around both near arms and the transformer.
const NEAR_BOX: [Vec3; 2] = [Vec3::new(0.0, 7.6405, 0.02), Vec3::new(1.15, 1.5105, 0.26)];

/// Largest wire sway in meters, at the upper limit of the gust envelope.
const MAX_SWAY: f32 = 0.09 * 2.5;
// Allow 1 mm for roundoff in distance and projection calculations at this scale.
const BOUND_MARGIN: f32 = 0.001;

const TRACE_START: f32 = 0.05;
const TRACE_END: f32 = 40.0;
// A ray grazing a pole can take more than 120 short steps. Early exit keeps the larger
// budget free for all other rays.
const TRACE_STEPS: u32 = 256;
const TRACE_EPSILON: f32 = 1.2e-3;
/// No ray can hit a shape from farther away than this. The hit tolerance of
/// [sphere_trace] is largest at the end of the ray.
const REACH: f32 = TRACE_EPSILON * (1.0 + 0.015 * TRACE_END) + BOUND_MARGIN;

const CLOUD_STEPS: usize = 14;
/// Color of the clouds away from the sun.
const CLOUD_SHADOW: Vec3 = Vec3::new(0.11, 0.16, 0.34);

/// The X, Y and Z coordinates of four points.
type Points = [Vec4; 3];

#[inline]
fn sqrt(v: Vec4) -> Vec4 {
    Vec4::from_array(v.to_array().map(f32::sqrt))
}

/// Distance to a box in the maximum norm. It never exceeds the signed distance to a shape
/// inside the box, whether a point lies inside or outside.
#[inline]
fn box_bound(p: Points, [center, half]: [Vec3; 2]) -> Vec4 {
    let [x, y, z] = [0, 1, 2].map(|i| (p[i] - center[i]).abs() - half[i]);
    x.max(y).max(z) - BOUND_MARGIN
}

// These give the bits of the functions in [crate::sdf] for finite points.

/// Distance to a solid of revolution from the distances past its side and past its ends.
#[inline]
fn capped(side: Vec4, end: Vec4) -> Vec4 {
    let (x, y) = (side.max(Vec4::ZERO), end.max(Vec4::ZERO));
    side.max(end).min(Vec4::ZERO) + sqrt(x * x + y * y)
}

#[inline]
fn tapered_pole([x, y, z]: Points, [bottom, top, height]: [f32; 3]) -> Vec4 {
    let taper = top - bottom;
    let cos_slope = height / (height * height + taper * taper).sqrt();
    let radius = (y / height).clamp(Vec4::ZERO, Vec4::ONE) * taper + bottom;
    let side = (sqrt(x * x + z * z) - radius) * cos_slope;
    capped(side, (y - 0.5 * height).abs() - 0.5 * height)
}

#[inline]
fn centered_box([x, y, z]: Points, half: Vec3) -> Vec4 {
    let [x, y, z] = [x.abs() - half.x, y.abs() - half.y, z.abs() - half.z];
    let inside = x.max(y).max(z).min(Vec4::ZERO);
    let [x, y, z] = [x, y, z].map(|v| v.max(Vec4::ZERO));
    sqrt(x * x + y * y + z * z) + inside
}

/// The center line of a capsule.
#[derive(Clone, Copy)]
struct Strand {
    start: Vec3,
    axis: Vec3,
    length_squared: f32,
}

impl Strand {
    #[inline]
    fn new(start: Vec3, end: Vec3) -> Self {
        let axis = end - start;
        Self {
            start,
            axis,
            length_squared: axis.length_squared(),
        }
    }

    /// Squared distance. The least of several needs only one root.
    #[inline]
    fn distance_squared(&self, [x, y, z]: Points) -> Vec4 {
        let (start, axis) = (self.start, self.axis);
        let (x, y, z) = (x - start.x, y - start.y, z - start.z);
        let t = (x * axis.x + y * axis.y + z * axis.z) / self.length_squared;
        let t = t.clamp(Vec4::ZERO, Vec4::ONE);
        let (x, y, z) = (x - t * axis.x, y - t * axis.y, z - t * axis.z);
        x * x + y * y + z * z
    }
}

/// The two struts below a crossarm. They mirror each other, so the one on the side of the
/// point is nearer. Close to the middle, roundoff could decide otherwise.
#[inline]
fn strut_distance([x, y, z]: Points, arm_y: f32) -> Vec4 {
    let strut = Strand::new(
        Vec3::new(0.62, arm_y - 0.02, 0.14),
        Vec3::new(0.08, arm_y - 0.58, 0.04),
    );
    let mut squared = strut.distance_squared([x.abs(), y, z]);
    if x.abs().min_element() < 0.01 {
        squared = squared.min(strut.distance_squared([-x.abs(), y, z]));
    }
    sqrt(squared) - 0.018
}

// All four pin cores and skirts fit within 8 cm of the row axis in Y and Z.
#[inline]
fn pin_row_bound([_, y, z]: Points) -> Vec4 {
    y.abs().max(z.abs()) - (0.08 + BOUND_MARGIN)
}

/// Pins at 0.38 m and 0.95 m on both sides. The nearest axis has the nearest pin: farther
/// ones are at least 0.28 m away, past the radius of the skirt, where distances only grow.
#[inline]
fn pin_row_distance([x, y, z]: Points) -> Vec4 {
    let x = (x.abs() - 0.38).abs().min((x.abs() - 0.95).abs());
    let radius = sqrt(x * x + z * z);
    let core = capped(radius - 0.042, y.abs() - 0.08);
    let (side, y) = (radius - 0.052, y - 0.02);
    core.min(sqrt(side * side + y * y) - 0.016)
}

/// X and Y offset of a wire from its crossarm at depth `z`, constant past the ends.
#[inline]
fn wire_offset(z: Vec4, sway: f32) -> [Vec4; 2] {
    const MID: f32 = 0.5 * SPAN;
    // From 0 at the anchor to 1 at the middle of the span, then back to 0 in X.
    let ahead = z - ANCHOR_Z;
    let inner = (ahead / (MID - ANCHOR_Z)).max(ahead / (-MID - ANCHOR_Z));
    let outer = (z.abs() / MID - 1.0).clamp(Vec4::ZERO, Vec4::ONE);
    let mid_x = Vec4::select(
        ahead.cmpgt(Vec4::ZERO),
        Vec4::splat(sway),
        Vec4::splat(sway * -0.85),
    );
    [
        mid_x * inner.min(1.0 - outer),
        // Both parts slope down, the outer one less.
        (ANCHOR_RISE - (ANCHOR_RISE + MID_DROP) * inner)
            .max(-MID_DROP - (END_DROP - MID_DROP) * outer),
    ]
}

/// The axis of one wire.
#[inline]
fn wire_segments(ix: f32, arm_y: f32, sway: f32) -> [(Vec3, Vec3); 4] {
    let anchor = Vec3::new(ix, arm_y + ANCHOR_RISE, ANCHOR_Z);
    let far_pos = Vec3::new(ix, arm_y - END_DROP, SPAN);
    let far_neg = Vec3::new(ix, arm_y - END_DROP, -SPAN);
    let mid_pos = Vec3::new(ix + sway, arm_y - MID_DROP, SPAN * 0.5);
    let mid_neg = Vec3::new(ix - sway * 0.85, arm_y - MID_DROP, -SPAN * 0.5);

    [
        (anchor, mid_pos),
        (mid_pos, far_pos),
        (anchor, mid_neg),
        (mid_neg, far_neg),
    ]
}

/// Where the point of a wire at `p` is once the sway has changed from `from` to `to`: it
/// keeps its place along its segment and its offset from the axis. The offset would turn
/// with the segment, by less than 0.1 mm at this radius, which this ignores.
fn swayed(p: Vec3, from: f32, to: f32) -> Vec3 {
    let mut nearest = (f32::INFINITY, Vec3::ZERO);
    for (ix, arm_y) in WIRE_ANCHORS {
        let segments = wire_segments(ix, arm_y, from)
            .into_iter()
            .zip(wire_segments(ix, arm_y, to));
        for ((a, b), (next_a, next_b)) in segments {
            let along = ((p - a).dot(b - a) / (b - a).length_squared()).clamp(0.0, 1.0);
            let axis = a.lerp(b, along);
            let distance = p.distance_squared(axis);
            if distance < nearest.0 {
                nearest = (distance, next_a.lerp(next_b, along) - axis);
            }
        }
    }
    p + nearest.1
}

/// The part of a ray inside the scene bounds.
struct Sightline {
    origin: Vec3,
    dir: Vec3,
    inverse: Vec3,
    near: f32,
    far: f32,
}

/// Rays from the same point, by the least and the most of each component of their directions.
struct Beam {
    origin: Vec3,
    least: Vec3,
    most: Vec3,
}

impl Beam {
    /// None if the rays start at different points or a direction is not finite. Products with
    /// such a direction could be NaN and hide the hits of the other rays.
    fn around(rays: &[Ray]) -> Option<Self> {
        let origin = rays.first()?.origin;
        let mut valid = true;
        let (mut least, mut most) = (Vec4::INFINITY, Vec4::NEG_INFINITY);
        for ray in rays {
            valid &= ray.origin == origin && ray.dir.is_finite();
            let dir = ray.dir.extend(0.0);
            least = least.min(dir);
            most = most.max(dir);
        }
        valid.then(|| Self {
            origin,
            least: least.xyz(),
            most: most.xyz(),
        })
    }
}

/// The part of a beam that may lie in each of four boxes, as a range of t.
struct Overlap {
    enter: Vec4,
    leave: Vec4,
}

impl Overlap {
    const WHOLE: Self = Self {
        enter: Vec4::splat(TRACE_START),
        leave: Vec4::splat(TRACE_END),
    };

    /// Leaves only where `t * rate <= bound`. A beam meets this if its least rate does.
    #[inline]
    fn limit(&mut self, rate: f32, bound: Vec4) {
        // Keep the inverse finite. A lower rate can only leave more.
        let rate = if rate.abs() < 1e-9 { -1e-9 } else { rate };
        let t = bound * rate.recip();
        if rate > 0.0 {
            self.leave = self.leave.min(t);
        } else {
            self.enter = self.enter.max(t);
        }
    }

    #[inline]
    fn exists(&self) -> bool {
        self.enter.cmple(self.leave).any()
    }
}

/// Four boxes widened by [REACH], to test a ray against all of them together.
struct BoxBatch {
    center: [Vec4; 3],
    half: [Vec4; 3],
}

impl BoxBatch {
    fn new(boxes: [[Vec3; 2]; 4]) -> Self {
        let pack = |v: [Vec3; 4]| [0, 1, 2].map(|i| Vec4::from_array(v.map(|v| v[i])));
        Self {
            center: pack(boxes.map(|[center, _]| center)),
            half: pack(boxes.map(|[_, half]| half + Vec3::splat(REACH))),
        }
    }

    /// Whether the ray enters any of the boxes.
    #[inline]
    fn crossed(&self, ray: &Sightline) -> bool {
        let (mut enter, mut leave) = (Vec4::splat(ray.near), Vec4::splat(ray.far));
        for i in 0..3 {
            let middle = (self.center[i] - ray.origin[i]) * ray.inverse[i];
            let extent = self.half[i] * ray.inverse[i].abs();
            enter = enter.max(middle - extent);
            leave = leave.min(middle + extent);
        }
        enter.cmple(leave).any()
    }

    /// Whether any ray of the beam may enter any of the boxes.
    fn reached(&self, beam: &Beam) -> bool {
        let mut overlap = Overlap::WHOLE;
        for i in 0..3 {
            let middle = self.center[i] - beam.origin[i];
            overlap.limit(beam.least[i], self.half[i] + middle);
            overlap.limit(-beam.most[i], self.half[i] - middle);
        }
        overlap.exists()
    }
}

/// A straight part of the wires between two depths, where their X and Y offset from
/// the crossarm is `offset + slope * z`. The round tips past the last depth lie inside
/// the boxes of the far arms.
struct WireCourse {
    ends: [f32; 2],
    offset: Vec2,
    slope: Vec2,
}

impl WireCourse {
    /// How close a ray must come at the same depth. See [WIRE_SLANT] for the factor.
    const LIMIT: f32 = (WIRE_RADIUS + REACH) * WIRE_SLANT;

    fn new(ends: [f32; 2], sway: f32) -> Self {
        let [x, y] = wire_offset(Vec4::new(ends[0], ends[1], 0.0, 0.0), sway);
        let [a, b] = [0, 1].map(|end| Vec2::new(x[end], y[end]));
        let slope = (b - a) / (ends[1] - ends[0]);
        Self {
            ends,
            offset: a - slope * ends[0],
            slope,
        }
    }

    /// Whether the ray comes within reach of a wire.
    #[inline]
    fn crossed(&self, ray: &Sightline) -> bool {
        let [a, b] = self.ends.map(|z| (z - ray.origin.z) * ray.inverse.z);
        let (enter, leave) = (a.min(b).max(ray.near), a.max(b).min(ray.far));
        if enter > leave {
            return false;
        }
        // At the same depth, the gap between ray and wire is linear in t.
        let gap = ray.origin.xy() - self.offset - self.slope * ray.origin.z;
        let step = ray.dir.xy() - self.slope * ray.dir.z;
        let x = gap.x - Vec4::from_array(WIRE_ANCHORS.map(|(x, _)| x));
        let y = gap.y - Vec4::from_array(WIRE_ANCHORS.map(|(_, y)| y));
        let t = ((x * step.x + y * step.y) / -step.length_squared())
            .clamp(Vec4::splat(enter), Vec4::splat(leave));
        let (x, y) = (x + t * step.x, y + t * step.y);
        !(x * x + y * y)
            .cmpgt(Vec4::splat(Self::LIMIT * Self::LIMIT))
            .all()
    }

    /// Whether any ray of the beam may come within reach of a wire. In coordinates that
    /// follow the wires, their surroundings are boxes.
    fn reached(&self, beam: &Beam) -> bool {
        let mut overlap = Overlap::WHOLE;
        let [start, end] = self.ends.map(|z| z - beam.origin.z);
        overlap.limit(beam.least.z, Vec4::splat(end));
        overlap.limit(-beam.most.z, Vec4::splat(-start));
        let [x, y] = [WIRE_ANCHORS.map(|(x, _)| x), WIRE_ANCHORS.map(|(_, y)| y)];
        for (i, wires) in [x, y].into_iter().enumerate() {
            let slope = self.slope[i];
            let gap = beam.origin[i] - self.offset[i] - slope * beam.origin.z;
            let middle = Vec4::from_array(wires) - gap;
            let (a, b) = (slope * beam.least.z, slope * beam.most.z);
            overlap.limit(beam.least[i] - a.max(b), middle + Self::LIMIT);
            overlap.limit(a.min(b) - beam.most[i], Self::LIMIT - middle);
        }
        overlap.exists()
    }
}

/// The nearest shape so far at each of four points.
struct Nearest {
    dist: Vec4,
    surface_id: Vec4,
    /// The final distances do not exceed this.
    limit: Vec4,
}

impl Nearest {
    /// Like [SdfSample::union], keeps the first shape on a tie.
    #[inline]
    fn add<const SURFACE: u16>(&mut self, dist: Vec4) {
        let keep = self.dist.cmple(dist);
        self.dist = Vec4::select(keep, self.dist, dist);
        self.surface_id = Vec4::select(keep, self.surface_id, const { SdfBatch::id(SURFACE) });
        self.limit = self.limit.min(dist);
    }

    /// Whether a shape at least this far away changes nothing at all four points.
    #[inline]
    fn excludes(&self, bound: Vec4) -> bool {
        (bound - self.limit).min_element() > 0.0
    }
}

struct PoleGeometry {
    sway: f32,
    /// NaN if a squared length is not finite. This makes every distance NaN.
    wire_radius: f32,
    /// In the order of [WIRE_ANCHORS], each split at [WIRE_JOINTS].
    wires: [[Strand; 4]; 4],
    courses: [WireCourse; 4],
}

/// Weathered utility pole + wind-driven sunset volumetric clouds.
pub struct SunsetPoleCloudsScene {
    pub wind: WindField,
    pub clouds: CloudField,
    pub lighting: LightingRig,
    pub orbit: OrbitTrajectory,
    bounds: Aabb,
    boxes: [BoxBatch; 3],
}

struct PoleFrame<'a> {
    scene: &'a SunsetPoleCloudsScene,
    time_sec: f32,
    geometry: PoleGeometry,
    /// None for a direct query and for extreme scenes, which compute every sky by itself.
    skies: Option<clouds::Skies<'a>>,
}

impl Default for SunsetPoleCloudsScene {
    fn default() -> Self {
        Self::new()
    }
}

impl SunsetPoleCloudsScene {
    pub fn new() -> Self {
        let sun_dir = Vec3::new(-0.78, 0.20, 0.59).normalize();
        Self {
            wind: WindField {
                base_velocity: Vec3::new(9.5, 0.0, 2.5),
                gust_amplitude: 3.5,
                gust_frequency_hz: 0.28,
                turbulence_scale: 0.08,
            },
            clouds: CloudField {
                base_altitude: 22.0,
                top_altitude: 58.0,
                coverage: 0.62,
                density_scale: 0.32,
            },
            lighting: LightingRig {
                sun_dir,
                sun_color: Vec3::new(4.2, 1.65, 0.62),
                sky_zenith: Vec3::new(0.06, 0.13, 0.34),
                sky_horizon: Vec3::new(1.15, 0.44, 0.18),
                ground_bounce: Vec3::new(0.14, 0.10, 0.09),
                fog_density: 0.0025,
            },
            orbit: OrbitTrajectory {
                target: Vec3::new(0.0, 7.6, 0.0),
                radius: 6.4,
                height: -1.7,
                start_angle_deg: -68.0,
                angular_speed_deg_per_sec: 7.3,
                vfov_deg: 44.0,
            },
            bounds: Aabb::new(Vec3::new(-9.0, 0.0, -14.0), Vec3::new(9.0, 11.4, 14.0)),
            boxes: Self::boxes(),
        }
    }

    /// Boxes around every shape except the wires.
    fn boxes() -> [BoxBatch; 3] {
        let arm = |[center, half]: [Vec3; 2], y, z| [center + Vec3::new(0.0, y, z), half];
        let far_arm = |y, z| arm(FAR_ARM_BOX, y - END_DROP, z);
        let [high, low] = ARM_HEIGHTS;
        let upright = |radius, foot, height, z| {
            let half = Vec3::new(radius, 0.5 * height, radius);
            [Vec3::new(0.0, foot + half.y, z), half]
        };
        let far_pole = |z| upright(FAR_POLE[0], 0.0, FAR_POLE[2], z);
        // The near pole in thirds, each as wide as its lower end.
        let [bottom, top, height] = POLE;
        let third = |i: f32| {
            let height = height / 3.0;
            upright(lerp(bottom, top, i / 3.0), i * height, height, 0.0)
        };
        [
            [TRANSFORMER_BOX, third(0.0), third(1.0), third(2.0)],
            [
                arm(ARM_BOX, high, 0.0),
                arm(ARM_BOX, low, 0.0),
                far_pole(SPAN),
                far_pole(-SPAN),
            ],
            [
                far_arm(high, SPAN),
                far_arm(high, -SPAN),
                far_arm(low, SPAN),
                far_arm(low, -SPAN),
            ],
        ]
        .map(BoxBatch::new)
    }

    fn frame(&self, time_sec: f32) -> PoleFrame<'_> {
        PoleFrame {
            scene: self,
            time_sec,
            geometry: PoleGeometry::new(self.wire_sway(time_sec)),
            skies: None,
        }
    }

    pub(crate) fn wire_sway(&self, time_sec: f32) -> f32 {
        sin(time_sec * 2.1) * 0.09 * self.wind.gust_envelope(time_sec)
    }
}

impl PoleGeometry {
    fn new(sway: f32) -> Self {
        let mut geometry = Self {
            sway,
            wire_radius: WIRE_RADIUS,
            wires: WIRE_ANCHORS.map(|(ix, arm_y)| {
                let [to_pos, past_pos, to_neg, past_neg] =
                    wire_segments(ix, arm_y, sway).map(|(start, end)| Strand::new(start, end));
                [past_neg, to_neg, to_pos, past_pos]
            }),
            courses: [
                [-SPAN, WIRE_JOINTS[0]],
                [WIRE_JOINTS[0], WIRE_JOINTS[1]],
                [WIRE_JOINTS[1], WIRE_JOINTS[2]],
                [WIRE_JOINTS[2], SPAN],
            ]
            .map(|ends| WireCourse::new(ends, sway)),
        };
        let mut strands = geometry.wires.iter().flatten();
        if !strands.all(|strand| strand.length_squared.is_finite()) {
            geometry.wire_radius = f32::NAN;
        }
        geometry
    }

    /// Squared gaps from four points to the wires at the same depth.
    #[inline]
    fn wire_gaps(&self, [x, y, z]: Points) -> [Vec4; 4] {
        let [dx, dy] = wire_offset(z, self.sway);
        let (x, y) = (x - dx, y - dy);
        WIRE_ANCHORS.map(|(ix, arm_y)| {
            let (x, y) = (x - ix, y - arm_y);
            x * x + y * y
        })
    }

    /// [Self::eval_batch] at one point.
    fn eval_sdf(&self, p: Vec3) -> SdfSample {
        let sample = self.eval_batch(lanes_of([p; 4]));
        SdfSample::new(sample.dist.x, sample.surface_id.x as u16)
    }

    /// The nearest shape at each of four points, which are finite or all the same. The skipped
    /// shapes are farther away than another one at all of them, so every lane has the bits of
    /// an evaluation of all shapes.
    fn eval_batch(&self, p: Points) -> SdfBatch {
        let [x, y, z] = p;
        // Most steps lead along a wire. The nearest one limits the distance from above, by
        // its point at the same depth or its end.
        let gaps = self.wire_gaps(p);
        let gap = gaps[0].min(gaps[1]).min(gaps[2].min(gaps[3]));
        // A stronger sway is steeper. An invalid one must reach the exact distance.
        let (gap, slant) = if self.sway.abs() <= MAX_SWAY {
            (sqrt(gap), WIRE_SLANT)
        } else {
            (Vec4::INFINITY, f32::INFINITY)
        };
        let past = (z.abs() - SPAN).max(Vec4::ZERO);
        let limit = gap + past - (WIRE_RADIUS - BOUND_MARGIN);

        // Tapered concrete pole (y = 0..10.2 m)
        let pole = tapered_pole(p, POLE);
        let mut res = Nearest {
            dist: pole,
            surface_id: const { SdfBatch::id(SURF_POLE) },
            limit: limit.min(pole),
        };

        // The two far ends of each span also need a support when visible in the orbit.
        let remote = [x, y, z.abs() - SPAN];
        let far = !res.excludes(remote[2].abs() - (FAR_POLE[0] + BOUND_MARGIN));
        if far {
            res.add::<SURF_POLE>(tapered_pole(remote, FAR_POLE));
        }

        // Each group fits in one box, so most steps skip all of its shapes.
        let near = !res.excludes(box_bound(p, NEAR_BOX));
        for arm_y in ARM_HEIGHTS {
            // Steel bar and two insulators on the far poles
            let end_arm = [x, y - (arm_y - END_DROP), remote[2]];
            if far && !res.excludes(box_bound(end_arm, FAR_ARM_BOX)) {
                let [x, y, z] = end_arm;
                let bar = centered_box([x, y + 0.16, z], Vec3::new(1.10, 0.045, 0.05));
                res.add::<SURF_STEEL>(bar);
                let x = x.abs() - 0.95;
                let pin = capped(sqrt(x * x + z * z) - 0.055, (y + 0.06).abs() - 0.08);
                res.add::<SURF_INSULATOR>(pin);
            }

            // Steel crossarm, diagonal struts and ceramic pin insulators
            let [center, half] = ARM_BOX;
            if near && !res.excludes(box_bound(p, [center + Vec3::Y * arm_y, half])) {
                let z = z - 0.14;
                let bar = centered_box([x, y - arm_y, z], Vec3::new(1.15, 0.045, 0.045));
                res.add::<SURF_STEEL>(bar.min(strut_distance(p, arm_y)));
                let row = [x, y - (arm_y + 0.12), z];
                if !res.excludes(pin_row_bound(row)) {
                    res.add::<SURF_INSULATOR>(pin_row_distance(row));
                }
            }
        }

        // Cylindrical pole-mounted transformer with mounting bracket
        if near && !res.excludes(box_bound(p, TRANSFORMER_BOX)) {
            let (y, z) = (y - 6.55, z - 0.02);
            let side = x + 0.36;
            let radius = sqrt(side * side + z * z);
            let body = capped(radius - 0.24, y.abs() - 0.42);
            let cap = capped(radius - 0.26, (y - 0.43).abs() - 0.03);
            res.add::<SURF_TRANSFORMER>(body.min(cap));
            let bracket = centered_box([x + 0.16, y, z], Vec3::new(0.16, 0.08, 0.08));
            res.add::<SURF_STEEL>(bracket);
        }

        // See [WIRE_SLANT]. The nearest point of the nearest wire is less than a quarter of
        // the gap away in depth, or that much inward from the end.
        let shift = gap * 0.25 + past + 0.01;
        let low = (z - shift).min_element();
        let high = (z + shift).max_element();
        let first = WIRE_JOINTS.iter().filter(|&&z| z < low).count();
        let last = WIRE_JOINTS.iter().filter(|&&z| z <= high).count();
        let reach = ((res.limit + (WIRE_RADIUS + BOUND_MARGIN)) * slant).max(Vec4::ZERO);
        let mut nearest = Vec4::INFINITY;
        for (wire, gap) in self.wires.iter().zip(gaps) {
            if (gap - reach * reach).min_element() > 0.0 {
                continue;
            }
            for strand in &wire[first..=last] {
                nearest = nearest.min(strand.distance_squared(p));
            }
        }
        res.add::<SURF_WIRE>(sqrt(nearest) - self.wire_radius);

        SdfBatch {
            dist: res.dist,
            surface_id: res.surface_id,
        }
    }
}

impl SdfLanes for PoleGeometry {
    type Cache = ();

    #[inline(always)]
    fn sample(&self, p: Points, _: &mut ()) -> SdfBatch {
        // A shape is skipped for all lanes at once, and on some CPUs NaN in one of them hides
        // another. So [PoleFrame::trace_batch] marches only rays whose points stay finite.
        debug_assert!(p.iter().all(|v| v.is_finite()));
        self.eval_batch(p)
    }
}

// [clouds::Skies] repeats the operations of these functions for many rays. Change both.
impl SunsetPoleCloudsScene {
    fn shade_sky(&self, ray: &Ray, time_sec: f32) -> (Vec3, f32) {
        let (cloud_col, trans) = self.march_clouds(ray, time_sec);
        self.behind_clouds(ray, cloud_col, trans)
    }

    /// Beauty and Clay of the sky behind clouds that send this light and let this part through.
    fn behind_clouds(&self, ray: &Ray, cloud_col: Vec3, trans: f32) -> (Vec3, f32) {
        let sky = self.lighting.sample_sky(ray.dir);
        let base_bg = lerp(0.16, 0.34, smoothstep(-0.1, 0.65, ray.dir.y));
        (sky * trans + cloud_col, lerp(0.62, base_bg, trans))
    }

    /// Where a ray enters the cloud layer and the length of its steps, if it crosses it.
    fn cloud_steps(&self, ray: &Ray) -> Option<(f32, f32)> {
        if ray.dir.y <= 0.02 {
            return None;
        }
        let t_base = ((self.clouds.base_altitude - ray.origin.y) / ray.dir.y).max(2.0);
        let t_top = ((self.clouds.top_altitude - ray.origin.y) / ray.dir.y).min(240.0);
        (t_top > t_base).then_some((t_base, (t_top - t_base) / CLOUD_STEPS as f32))
    }

    /// The mean point of the clouds that a ray sees, weighted by what each step adds to
    /// their opacity. None where the clouds are too thin to carry visible detail.
    fn cloud_center(&self, ray: &Ray, time_sec: f32) -> Option<Vec3> {
        /// Below this opacity, the pixel follows the sky behind.
        const LEAST_OPACITY: f32 = 0.05;
        let (t_base, dt) = self.cloud_steps(ray)?;
        let (mut trans, mut weight, mut sum) = (1.0f32, 0.0f32, 0.0f32);
        for i in 0..CLOUD_STEPS {
            let t = t_base + (i as f32 + 0.5) * dt;
            let point = ray.origin + ray.dir * t;
            let d = self.clouds.density(point, &self.wind, time_sec);
            if d > 0.002 {
                let attenuation = exp(-d * dt * 0.18);
                let opacity = trans * (1.0 - attenuation);
                weight += opacity;
                sum += opacity * t;
                trans *= attenuation;
                if trans < 0.04 {
                    break;
                }
            }
        }
        (weight > LEAST_OPACITY).then(|| ray.origin + ray.dir * (sum / weight))
    }

    /// How much the clouds scatter sunlight along a ray.
    fn cloud_phase(&self, ray: &Ray) -> f32 {
        let sun_dot = ray.dir.dot(self.lighting.sun_dir).clamp(-1.0, 1.0);
        lerp(0.55, 1.75, smoothstep(-0.3, 0.95, sun_dot))
    }

    /// Lightweight volumetric cumulus ray-march for sunset sky backdrop.
    fn march_clouds(&self, ray: &Ray, time_sec: f32) -> (Vec3, f32) {
        let Some((t_base, dt)) = self.cloud_steps(ray) else {
            return (Vec3::ZERO, 1.0);
        };
        const STEPS: usize = CLOUD_STEPS;
        const GROUPS: usize = STEPS.div_ceil(4);
        let mut trans = 1.0f32;
        let mut light_acc = Vec3::ZERO;
        let phase = self.cloud_phase(ray);

        // At the same step, adjacent rays mostly sample the same lattice cells, both on the
        // ray and toward the sun. Corner values depend only on the cell, so each worker
        // can keep its memos across rays, frames and scenes.
        thread_local! {
            static CELLS: RefCell<[[CloudMemo; 2]; GROUPS]> =
                const { RefCell::new([const { [const { CloudMemo::new() }; 2] }; GROUPS]) };
        }
        CELLS.with_borrow_mut(|cells| {
            let density = |p, memo: &mut _| self.clouds.density_near(p, &self.wind, time_sec, memo);
            let point = |group: usize| {
                let i = (4 * group) as f32;
                let t = t_base + (Vec4::new(i, i + 1.0, i + 2.0, i + 3.0) + 0.5) * dt;
                [0, 1, 2].map(|axis| ray.origin[axis] + ray.dir[axis] * t)
            };
            // Four steps at a time. Computing all of them before the first branch on a density
            // is faster, although the march may end early.
            let mut on_ray = [[0.0; 4]; GROUPS];
            for (group, [memo, _]) in cells.iter_mut().enumerate() {
                on_ray[group] = density(point(group), memo).to_array();
            }
            let sunward = self.lighting.sun_dir * 4.5;
            'march: for (group, [_, memo]) in cells.iter_mut().enumerate() {
                let steps = STEPS - 4 * group;
                let mut toward_sun = None;
                for (lane, d) in on_ray[group].into_iter().enumerate().take(steps) {
                    if d > 0.002 {
                        let d_sun = toward_sun.get_or_insert_with(|| {
                            let p = point(group);
                            let p = [0, 1, 2].map(|axis| p[axis] + sunward[axis]);
                            density(p, memo).to_array()
                        })[lane];
                        let beer = exp(-d_sun * 2.4);
                        let warm_lit = self.lighting.sun_color * (0.55 * beer * phase);
                        let cool_shadow = CLOUD_SHADOW * (1.0 - beer * 0.6);
                        let attenuation = exp(-d * dt * 0.18);
                        let scatter = (warm_lit + cool_shadow) * (1.0 - attenuation);
                        light_acc += trans * scatter;
                        trans *= attenuation;
                        if trans < 0.04 {
                            break 'march;
                        }
                    }
                }
            }
        });
        (light_acc, trans)
    }
}

impl Scene for SunsetPoleCloudsScene {
    fn name(&self) -> &'static str {
        "sunset_pole_clouds"
    }

    fn description(&self) -> &'static str {
        "Weathered utility pole with wind-swaying wires and sunset volumetric clouds"
    }

    fn camera(&self, time_sec: f32) -> Camera {
        self.orbit.camera_at(time_sec)
    }

    fn prepare_frame(&self, cfg: RenderConfig) -> std::io::Result<Box<dyn SceneFrame + '_>> {
        Ok(Box::new(PoleFrame {
            skies: clouds::Skies::new(self, &cfg),
            ..self.frame(cfg.time_sec())
        }))
    }

    fn trace_primary(&self, ray: &Ray, time_sec: f32) -> Option<Hit> {
        self.frame(time_sec).trace_primary(ray)
    }

    fn shade_beauty(&self, ray: &Ray, hit: Option<&Hit>, time_sec: f32) -> Vec3 {
        self.shade_pair(ray, hit, time_sec).0
    }

    fn shade_clay(&self, ray: &Ray, hit: Option<&Hit>, time_sec: f32) -> f32 {
        self.shade_pair(ray, hit, time_sec).1
    }

    fn shade_pair(&self, ray: &Ray, hit: Option<&Hit>, time_sec: f32) -> (Vec3, f32) {
        // A direct query for the sky needs no wire geometry.
        if hit.is_none() {
            return self.shade_sky(ray, time_sec);
        }
        self.frame(time_sec).shade_pair(ray, hit)
    }

    /// Clouds move with the wind as one point at their mean depth along the ray. The clear
    /// sky moves only as the camera turns.
    fn background_position_at(
        &self,
        ray: &Ray,
        hit: Option<&Hit>,
        from: f32,
        to: f32,
    ) -> Option<BackgroundTarget> {
        if hit.is_some() {
            return None;
        }
        Some(match self.cloud_center(ray, from) {
            // The wind carries the noise of the clouds by this much.
            Some(point) => {
                BackgroundTarget::Point(point + self.wind.base_velocity * ((to - from) * 0.65))
            }
            None => BackgroundTarget::Direction(ray.dir),
        })
    }

    /// Only the wires move. Clouds are not surfaces and have no motion here.
    fn position_at(&self, hit: &Hit, from: f32, to: f32) -> Option<Vec3> {
        match hit.surface_id {
            SURF_POLE | SURF_STEEL | SURF_INSULATOR | SURF_TRANSFORMER => Some(hit.position),
            SURF_WIRE => Some(swayed(
                hit.position,
                self.wire_sway(from),
                self.wire_sway(to),
            )),
            _ => None,
        }
    }
}

impl PoleFrame<'_> {
    /// False only if the ray passes every shape at more than [REACH], so that
    /// [sphere_trace] could not hit. This settles most of the sky without a march.
    fn may_hit(&self, ray: &Ray, near: f32, far: f32) -> bool {
        if !self.bounds_hold(ray.origin) {
            return true;
        }
        // Keep the inverse finite. This moves the ray by less than 1e-7 m.
        let least = Vec3::splat(1e-9);
        let dir = Vec3::select(ray.dir.abs().cmpgt(least), ray.dir, least);
        let line = Sightline {
            origin: ray.origin,
            dir,
            inverse: dir.recip(),
            near,
            far,
        };
        self.scene.boxes.iter().any(|b| b.crossed(&line))
            || self.geometry.courses.iter().any(|c| c.crossed(&line))
    }

    /// False only if [Self::may_hit] is false for all of the rays, up to roundoff that its
    /// margin covers. One such test settles many neighbors.
    fn any_may_hit(&self, rays: &[Ray]) -> bool {
        match Beam::around(rays) {
            Some(beam) if self.bounds_hold(beam.origin) => {
                self.scene.boxes.iter().any(|b| b.reached(&beam))
                    || self.geometry.courses.iter().any(|c| c.reached(&beam))
            }
            _ => true,
        }
    }

    /// How much sunlight reaches a hit. Both shaders multiply it by the cosine of the angle to
    /// the sun, so on a surface that faces away any value gives the same result.
    fn shadow(&self, hit: &Hit) -> f32 {
        let sun_dir = self.scene.lighting.sun_dir;
        let cos = (hit.normal.normalize_or(Vec3::Y)).dot(sun_dir.normalize_or_zero());
        if cos <= 0.0 {
            return 0.0;
        }
        let origin = hit.position + hit.normal * 0.015;
        soft_shadow(origin, sun_dir, 0.03, 5.0, 10.0, SHADOW_STEPS, |p| {
            self.geometry.eval_sdf(p)
        })
    }

    /// Far outside the scene roundoff could exceed the margin of the tests above, and a
    /// stronger or invalid sway their boxes.
    fn bounds_hold(&self, origin: Vec3) -> bool {
        self.geometry.sway.abs() <= MAX_SWAY && origin.abs().max_element() <= 64.0
    }
}

impl SceneFrame for PoleFrame<'_> {
    fn trace_primary(&self, ray: &Ray) -> Option<Hit> {
        let (t_near, t_far) = self.scene.bounds.intersect(ray, TRACE_START, TRACE_END)?;
        if !self.may_hit(ray, t_near, t_far) {
            return None;
        }
        sphere_trace(ray, t_near, t_far, TRACE_STEPS, TRACE_EPSILON, |p| {
            self.geometry.eval_sdf(p)
        })
    }

    // The rays left after the tests against the boxes are close together, so four at a time
    // take similar steps.
    fn trace_batch(&self, rays: &[Ray], hits: &mut [Option<Hit>]) {
        const CHUNK: usize = 64;
        const GROUP: usize = 16;
        for (rays, hits) in rays.chunks(CHUNK).zip(hits.chunks_mut(CHUNK)) {
            hits.fill(None);
            if !self.any_may_hit(rays) {
                continue;
            }
            let mut ends = [(0, 0.0); CHUNK];
            let (mut count, mut end) = (0, TRACE_START);
            let groups = rays.chunks(GROUP).enumerate();
            let groups = groups.filter(|(_, group)| self.any_may_hit(group));
            for (i, ray) in groups.flat_map(|(n, group)| (n * GROUP..).zip(group)) {
                let bounds = &self.scene.bounds;
                let Some((near, far)) = bounds.intersect(ray, TRACE_START, TRACE_END) else {
                    continue;
                };
                // Rays from outside the bounds do not start together. One from far away can
                // have a direction so long that its points overflow.
                if near > TRACE_START || !self.bounds_hold(ray.origin) {
                    hits[i] = self.trace_primary(ray);
                } else if self.may_hit(ray, near, far) {
                    ends[count] = (i, far);
                    count += 1;
                    end = end.max(far);
                }
            }
            if count == 0 {
                continue;
            }
            let picked = ends.map(|(i, _)| rays[i]);
            let mut found = [None; CHUNK];
            sphere_trace_batch(
                &picked[..count],
                &mut found[..count],
                TRACE_START,
                end,
                TRACE_STEPS,
                TRACE_EPSILON,
                &self.geometry,
            );
            // Alone, each ray would stop at its own end.
            for (hit, (i, far)) in found.into_iter().zip(ends).take(count) {
                hits[i] = hit.filter(|hit| hit.t <= far);
            }
        }
    }

    fn trace_samples(&self, rays: &[Ray], ids: &[SampleId], hits: &mut [Option<Hit>]) {
        self.trace_batch(rays, hits);
        if let Some(skies) = &self.skies {
            skies.prepare(rays, ids, hits);
        }
    }

    fn shade_sample(&self, ray: &Ray, hit: Option<&Hit>, id: SampleId) -> (Vec3, f32) {
        match (hit, &self.skies) {
            (None, Some(skies)) => skies.shade(ray, id),
            _ => self.shade_pair(ray, hit),
        }
    }

    // The same shadow visibility and cloud transmittance drive both shaders.
    fn shade_pair(&self, ray: &Ray, hit: Option<&Hit>) -> (Vec3, f32) {
        let lighting = &self.scene.lighting;
        if let Some(h) = hit {
            let mat = match h.surface_id {
                SURF_POLE => weathered_concrete(h.position),
                SURF_STEEL => weathered_steel(h.position),
                SURF_INSULATOR => Material {
                    albedo: Vec3::new(0.76, 0.74, 0.69),
                    roughness: 0.22,
                    metallic: 0.0,
                    specular: 0.07,
                },
                SURF_TRANSFORMER => Material {
                    albedo: Vec3::new(0.32, 0.35, 0.37),
                    roughness: 0.56,
                    metallic: 0.25,
                    specular: 0.05,
                },
                _ => Material::matte(Vec3::new(0.08, 0.08, 0.09), 0.75),
            };
            let shadow = self.shadow(h);
            let col = lighting.shade_beauty(&mat, h.normal, -ray.dir, shadow, 1.0);
            let beauty = lighting.apply_aerial_perspective(col, ray.dir, h.t);
            let clay = lighting.shade_clay(h.normal, -ray.dir, shadow, 1.0);
            (beauty, clay)
        } else {
            self.scene.shade_sky(ray, self.time_sec)
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::math::hash2;
    use crate::sdf::{
        estimate_normal, sd_box, sd_capsule, sd_cylinder_y, sd_tapered_cylinder_y, sd_torus_y,
        CapsuleBatch,
    };

    fn pin_row_bound(row: Vec3) -> f32 {
        super::pin_row_bound(lanes_of([row; 4])).x
    }

    fn pin_row_distance(row: Vec3) -> f32 {
        super::pin_row_distance(lanes_of([row; 4])).x
    }

    // [Ray::new] would replace this direction.
    fn invalid_ray(origin: Vec3) -> Ray {
        let dir = Vec3::NAN;
        Ray { origin, dir }
    }

    // The distances below which a wire is not skipped.
    fn wire_bounds(p: Vec3, sway: f32) -> [f32; 4] {
        let gaps = PoleGeometry::new(sway).wire_gaps(lanes_of([p; 4]));
        gaps.map(|gap| gap.x.sqrt() / WIRE_SLANT - (WIRE_RADIUS + BOUND_MARGIN))
    }

    fn wire(ix: f32, arm_y: f32, sway: f32) -> CapsuleBatch {
        CapsuleBatch::new(wire_segments(ix, arm_y, sway), WIRE_RADIUS)
    }

    fn wire_offset(z: f32, sway: f32) -> Vec2 {
        let [x, y] = super::wire_offset(Vec4::splat(z), sway);
        Vec2::new(x.x, y.x)
    }

    // Every shape of v0.1.0 without bounds, as the reference for culling.
    fn unculled(p: Vec3, sway: f32) -> SdfSample {
        // Tapered concrete pole (y = 0..10.2 m)
        let mut res = SdfSample::new(sd_tapered_cylinder_y(p, 0.18, 0.115, 10.2), SURF_POLE);

        // The two far ends of each span also need a support when visible in the orbit.
        let remote = Vec3::new(p.x, p.y, p.z.abs() - SPAN);
        res = res.union(SdfSample::new(
            sd_tapered_cylinder_y(remote, 0.16, 0.11, 8.6),
            SURF_POLE,
        ));

        // Two steel crossarms + diagonal braces
        for arm_y in [8.95f32, 7.85f32] {
            let end_arm = remote - Vec3::Y * (arm_y - END_DROP);
            let bar = sd_box(end_arm + Vec3::Y * 0.16, Vec3::new(1.10, 0.045, 0.05));
            let pin = sd_cylinder_y(
                Vec3::new(end_arm.x.abs() - 0.95, end_arm.y + 0.06, end_arm.z),
                0.055,
                0.08,
            );
            res = res
                .union(SdfSample::new(bar, SURF_STEEL))
                .union(SdfSample::new(pin, SURF_INSULATOR));
            let d_arm = sd_box(
                p - Vec3::new(0.0, arm_y, 0.14),
                Vec3::new(1.15, 0.045, 0.045),
            );
            res = res.union(SdfSample::new(d_arm, SURF_STEEL));

            // Diagonal struts
            let b_l = sd_capsule(
                p,
                Vec3::new(-0.62, arm_y - 0.02, 0.14),
                Vec3::new(-0.08, arm_y - 0.58, 0.04),
                0.018,
            );
            let b_r = sd_capsule(
                p,
                Vec3::new(0.62, arm_y - 0.02, 0.14),
                Vec3::new(0.08, arm_y - 0.58, 0.04),
                0.018,
            );
            res = res.union(SdfSample::new(b_l.min(b_r), SURF_STEEL));

            // Ceramic pin insulators with ribbed skirts
            for ix in [-0.95f32, -0.38, 0.38, 0.95] {
                let ip = p - Vec3::new(ix, arm_y + 0.12, 0.14);
                let core = sd_cylinder_y(ip, 0.042, 0.08);
                let skirt = sd_torus_y(ip - Vec3::new(0.0, 0.02, 0.0), 0.052, 0.016);
                res = res.union(SdfSample::new(core.min(skirt), SURF_INSULATOR));
            }
        }

        // Cylindrical pole-mounted transformer with mounting bracket
        let tp = p - Vec3::new(-0.36, 6.55, 0.02);
        let body = sd_cylinder_y(tp, 0.24, 0.42);
        let cap = sd_cylinder_y(tp - Vec3::new(0.0, 0.43, 0.0), 0.26, 0.03);
        let bracket = sd_box(
            p - Vec3::new(-0.16, 6.55, 0.02),
            Vec3::new(0.16, 0.08, 0.08),
        );
        res = res.union(SdfSample::new(body.min(cap), SURF_TRANSFORMER));
        res = res.union(SdfSample::new(bracket, SURF_STEEL));

        // Piecewise linear wires attached to insulators
        for &(arm_y, ix) in &[
            (8.95f32, -0.95f32),
            (8.95, 0.95),
            (7.85, -0.95),
            (7.85, 0.95),
        ] {
            let anchor = Vec3::new(ix, arm_y + 0.18, 0.14);
            let far_pos = Vec3::new(ix, arm_y - END_DROP, SPAN);
            let far_neg = Vec3::new(ix, arm_y - END_DROP, -SPAN);
            let mid_pos = Vec3::new(ix + sway, arm_y - 0.62, SPAN * 0.5);
            let mid_neg = Vec3::new(ix - sway * 0.85, arm_y - 0.62, -SPAN * 0.5);

            let w1 = sd_capsule(p, anchor, mid_pos, 0.011);
            let w2 = sd_capsule(p, mid_pos, far_pos, 0.011);
            let w3 = sd_capsule(p, anchor, mid_neg, 0.011);
            let w4 = sd_capsule(p, mid_neg, far_neg, 0.011);
            res = res.union(SdfSample::new(w1.min(w2).min(w3).min(w4), SURF_WIRE));
        }

        res
    }

    #[test]
    fn points_of_a_wire_move_with_its_sway() {
        let (from, to) = (-0.07f32, 0.05);
        for (ix, arm_y) in WIRE_ANCHORS {
            for z in [-12.0, -6.9, -3.0, 2.0, 4.0, 6.9, 11.0] {
                let anchor = Vec3::new(ix, arm_y, 0.0);
                // A point beside the axis, by the formula of the culling bounds.
                let at = |sway| anchor + wire_offset(z, sway).extend(z);
                let beside = Vec3::new(0.6, 0.8, 0.0) * WIRE_RADIUS;
                let moved = swayed(at(from) + beside, from, to);
                let error = moved.distance(at(to) + beside);
                assert!(error < 2e-4, "{ix} {arm_y} {z}: {error}");
                // The point does move, so the check is not of a still wire.
                assert!(at(from).distance(at(to)) > 0.01);
            }
        }
    }

    // Centers and half-extents of the near arms, far arms, transformer and scene.
    const REGIONS: [(Vec3, Vec3); 6] = [
        (Vec3::new(0.0, 8.75, 0.115), Vec3::new(1.3, 0.6, 0.3)),
        (Vec3::new(0.0, 7.65, 0.115), Vec3::new(1.3, 0.6, 0.3)),
        (Vec3::new(0.0, 7.75, SPAN), Vec3::new(1.3, 0.3, 0.2)),
        (Vec3::new(0.0, 6.65, -SPAN), Vec3::new(1.3, 0.3, 0.2)),
        (Vec3::new(-0.31, 6.57, 0.02), Vec3::new(0.5, 0.6, 0.4)),
        (Vec3::new(0.0, 5.7, 0.0), Vec3::new(9.0, 5.7, 14.0)),
    ];

    #[test]
    fn culling_preserves_distance_bits_and_materials_around_every_shape() {
        let mut seen = [0; 6];
        let poses = [-MAX_SWAY, 0.0, MAX_SWAY].map(PoleGeometry::new);
        let mut check = |p: Vec3, pose: &PoleGeometry| {
            let sway = pose.sway;
            let expected = unculled(p, sway);
            let actual = pose.eval_sdf(p);
            assert_eq!(actual.surface_id, expected.surface_id, "{p}, sway {sway}");
            assert_eq!(
                actual.dist.to_bits(),
                expected.dist.to_bits(),
                "{p}, sway {sway}"
            );
            seen[usize::from(expected.surface_id)] += 1;
        };
        for (center, half) in REGIONS {
            for i in 0..12_000 {
                let u = Vec3::new(hash2(i, 0), hash2(i, 1), hash2(i, 2)) * 2.0 - Vec3::ONE;
                check(center + half * u, &poses[i as usize % poses.len()]);
            }
        }
        // Where the nearest shape changes, some points are at the same distance from both.
        let mut borders = 0;
        for i in 0..6000 {
            let (center, half) = REGIONS[i as usize % (REGIONS.len() - 1)];
            let point =
                |k| center + half * (Vec3::from([0, 1, 2].map(|j| hash2(i, k + j))) * 2.0 - 1.0);
            let pose = &poses[i as usize % poses.len()];
            let shape = |p| unculled(p, pose.sway).surface_id;
            let (mut a, mut b) = (point(3), point(6));
            if shape(a) == shape(b) {
                continue;
            }
            borders += 1;
            for _ in 0..30 {
                let middle = (a + b) * 0.5;
                check(middle, pose);
                if shape(middle) == shape(a) {
                    a = middle;
                } else {
                    b = middle;
                }
            }
        }
        assert!(borders > 1000, "{borders} borders");
        assert!(seen[1..].iter().all(|&n| n > 200), "{seen:?}");
    }

    #[test]
    fn batched_distances_match_every_shape_in_each_lane() {
        let arms = ARM_HEIGHTS.map(|y| [ARM_BOX[0] + Vec3::Y * y, ARM_BOX[1]]);
        for [center, half] in [TRANSFORMER_BOX, arms[0], arms[1]] {
            let rest = NEAR_BOX[1] - half - (center - NEAR_BOX[0]).abs();
            assert!(rest.min_element() > -1e-6, "{center} sticks out by {rest}");
        }

        // The last ones are too strong for the bounds of the wires.
        let sways = [-1.0, -0.4, 0.0, 0.7, 1.0, 1.01, 2.5, -14.0].map(|s| s * MAX_SWAY);
        let poses: Vec<_> = sways
            .into_iter()
            .chain([1e19, f32::INFINITY, f32::NAN])
            .map(PoleGeometry::new)
            .collect();
        let mut seen = [[0; 6]; 4];
        for i in 0..60_000 {
            let r = |k| 2.0 * hash2(i, k) - 1.0;
            let place = |lane: i32| Vec3::new(r(4 * lane), r(4 * lane + 1), r(4 * lane + 2));
            let points = [0, 1, 2, 3].map(|lane| {
                // Some of the points lie past the scene bounds.
                let (center, half) = REGIONS[(i / 4 + i % 4 * lane) as usize % REGIONS.len()];
                match i % 4 {
                    0 => center + half * place(0) + 0.02 * place(lane),
                    1 => center + 1.4 * half * place(lane),
                    2 => center + half * place(lane),
                    // Along one wire, which has the most steps
                    _ => {
                        Vec3::new(0.95, 8.4, 0.0)
                            + place(0) * Vec3::new(0.3, 0.8, 14.5)
                            + 0.3 * place(lane)
                    }
                }
            });
            let pose = &poses[(i / 7) as usize % poses.len()];
            let batch = pose.eval_batch(lanes_of(points));
            for (lane, p) in points.into_iter().enumerate() {
                let (dist, id) = (batch.dist[lane], batch.surface_id[lane] as u16);
                let expected = unculled(p, pose.sway);
                assert_eq!(id, expected.surface_id, "{points:?} at {}", pose.sway);
                assert!(
                    dist.to_bits() == expected.dist.to_bits()
                        || dist.is_nan() && expected.dist.is_nan(),
                    "lane {lane} of {points:?} at {}: {dist}, not {}",
                    pose.sway,
                    expected.dist
                );
                seen[lane][usize::from(id)] += 1;
            }
        }
        assert!(
            seen.iter().all(|n| n[1..].iter().all(|&n| n > 200)),
            "{seen:?}"
        );
    }

    #[test]
    fn invalid_directions_hide_no_hit_of_another_ray() {
        let scene = SunsetPoleCloudsScene::new();
        let frame = scene.frame(0.0);
        let ray = |dir| Ray {
            origin: Vec3::new(0.90, 8.33, 6.9),
            dir,
        };
        // This one starts beside a wire. Without sway the wires have no slope in X, and zero
        // times an infinite direction is NaN.
        let valid = ray(Vec3::X);
        let invalid = [
            Vec3::new(1.0, 0.0, f32::INFINITY),
            Vec3::new(1.0, 0.0, f32::NEG_INFINITY),
            Vec3::new(f32::NEG_INFINITY, 0.0, 1.0),
            Vec3::new(1.0, f32::NAN, 0.0),
            Vec3::NAN,
        ]
        .map(ray);
        for (a, b) in invalid.into_iter().flat_map(|a| invalid.map(|b| (a, b))) {
            for rays in [[valid, a, b], [a, valid, b], [a, b, valid]] {
                let mut hits = [None; 3];
                frame.trace_batch(&rays, &mut hits);
                for (ray, hit) in rays.iter().zip(hits) {
                    let hit = hit.map(|hit| (hit.t, hit.surface_id));
                    let expected = (ray.dir == Vec3::X).then_some((0.05, SURF_WIRE));
                    assert_eq!(hit, expected, "{ray:?} of {rays:?}");
                }
            }
        }
    }

    #[test]
    fn a_ray_that_overflows_hides_no_hit_of_another_ray() {
        let scene = SunsetPoleCloudsScene::new();
        let frame = scene.frame(0.0);
        let to_arm = Ray::new(Vec3::new(0.5, 8.95, 3.0), Vec3::NEG_Z);
        let to_far_pole = Ray::new(Vec3::new(0.0, 5.0, 9.0), Vec3::Z);
        // Its march starts beside the pole. The next point is beyond the range of f32.
        const LENGTH: f32 = (1u128 << 127) as f32;
        let long = Ray {
            origin: Vec3::new(TRACE_START * LENGTH, 3.0, 5.0),
            dir: Vec3::NEG_X * LENGTH,
        };
        assert_eq!(long.at(TRACE_START), Vec3::new(0.0, 3.0, 5.0));
        let bits = |hit: Option<Hit>| hit.map(|hit| (hit.t.to_bits(), hit.surface_id));
        let single = [to_arm, to_far_pole, long].map(|ray| bits(frame.trace_primary(&ray)));
        let surfaces = single.map(|hit| hit.map(|(_, surface_id)| surface_id));
        assert_eq!(surfaces, [Some(SURF_STEEL), Some(SURF_POLE), None]);
        for (arm, overflow) in (0..16).map(|i| (i / 4, i % 4)).filter(|(a, b)| a != b) {
            let (mut rays, mut expected) = ([to_far_pole; 4], [single[1]; 4]);
            (rays[arm], expected[arm]) = (to_arm, single[0]);
            (rays[overflow], expected[overflow]) = (long, single[2]);
            let mut hits = [None; 4];
            frame.trace_batch(&rays, &mut hits);
            assert_eq!(hits.map(bits), expected, "{rays:?}");
        }
    }

    #[test]
    fn batched_rays_match_single_ones() {
        let scene = SunsetPoleCloudsScene::new();
        let mut hits = [0; 6];
        let mut check = |frame: &PoleFrame, rays: &[Ray]| {
            // Stale hits must not survive.
            let stale = Hit {
                t: 1.0,
                position: Vec3::ZERO,
                normal: Vec3::Y,
                surface_id: 0,
            };
            let mut batch = vec![Some(stale); rays.len()];
            frame.trace_batch(rays, &mut batch);
            for (ray, hit) in rays.iter().zip(batch) {
                let bits = |hit: Hit| {
                    let (p, n) = (hit.position, hit.normal);
                    let lanes = [hit.t, p.x, p.y, p.z, n.x, n.y, n.z];
                    (lanes.map(f32::to_bits), hit.surface_id)
                };
                let single = frame.trace_primary(ray);
                assert_eq!(hit.map(bits), single.map(bits), "{ray:?}");
                hits[hit.map_or(0, |hit| usize::from(hit.surface_id))] += 1;
            }
        };
        for (time, sway) in [
            (0.0, None),
            (4.0, None),
            (14.0, Some(-0.9)),
            (21.0, Some(f32::NAN)),
        ] {
            let (camera, mut frame) = (scene.camera(time), scene.frame(time));
            if let Some(sway) = sway {
                frame.geometry = PoleGeometry::new(sway);
            }
            let rays: Vec<_> = (0..96 * 54)
                .map(|i| camera.ray(i % 96, i / 96, 96, 54, (0.5, 0.5)))
                .collect();
            for rays in rays.chunks(96 + time as usize) {
                check(&frame, rays);
            }
        }
        // From anywhere in and around the scene, past the end of the shortest ray too.
        let frame = scene.frame(3.0);
        let rays: Vec<_> = (0..12_000)
            .map(|i| {
                let r = |k| 2.0 * hash2(i, k) - 1.0;
                let origin = Vec3::new(14.0 * r(0), 5.0 + 9.0 * r(1), 22.0 * r(2));
                let (center, half) = REGIONS[i as usize % REGIONS.len()];
                let target = center + 0.7 * half * Vec3::new(r(3), r(4), r(5));
                Ray::new(origin, (target - origin).normalize())
            })
            .chain([Ray::new(Vec3::NAN, Vec3::Y), invalid_ray(Vec3::Y)])
            .collect();
        for rays in rays.chunks(77) {
            check(&frame, rays);
        }
        // Rays that leave the bounds through the ground just before the pole. Behind their end,
        // they would touch its foot.
        let ground: Vec<_> = (0..3000)
            .map(|i| {
                let angle = 6.0 * hash2(i, 0);
                let out = Vec3::new(sin(angle), 0.0, sin(angle + 1.5707964));
                let origin = out * 3.0 + Vec3::Y * (0.002 + 0.03 * hash2(i, 1));
                // One long ray in each batch keeps the others marching.
                let target = match i % 32 {
                    0 => Vec3::new(0.0, 8.0, 0.1),
                    _ => out * (0.182 + 0.03 * hash2(i, 2)),
                };
                Ray::new(origin, (target - origin).normalize())
            })
            .collect();
        for rays in ground.chunks(64) {
            check(&frame, rays);
        }
        let touches = |ray: &&Ray| {
            let hit = sphere_trace(
                ray,
                TRACE_START,
                TRACE_END,
                TRACE_STEPS,
                TRACE_EPSILON,
                |p| frame.geometry.eval_sdf(p),
            );
            hit.is_some() && frame.trace_primary(ray).is_none()
        };
        let touching = ground.iter().filter(touches).count();
        assert!(touching > 300, "{touching} rays touch the foot");
        check(&frame, &[]);
        assert!(hits.iter().all(|&n| n > 200), "{hits:?}");
    }

    #[test]
    fn pin_and_wire_bounds_never_exceed_exact_distances() {
        // The squared lengths of the wires are not finite, at 2e19 only some of them.
        for sway in [2e19, 1e20, -1e20, f32::INFINITY, f32::NAN] {
            for p in [Vec3::ZERO, Vec3::new(1e19, 8.33, 6.9)] {
                let sample = PoleGeometry::new(sway).eval_sdf(p);
                assert!(sample.dist.is_nan(), "{} at {sway}", sample.dist);
                assert_eq!(sample.surface_id, SURF_WIRE);
                assert!(wire(0.95, 8.95, sway).distance(p).is_nan());
            }
        }
        // Include the core caps, skirt, wire attachments, midpoints and far ends.
        for x in [-1.175, -0.95, -0.38, 0.0, 0.38, 0.95, 1.175] {
            for y in [-0.08, 0.0, 0.02, 0.08, 1.0] {
                for z in [0.0, 0.042, 0.052, 0.068, 4.0] {
                    let row = Vec3::new(x, y, z);
                    assert!(pin_row_bound(row) <= pin_row_distance(row), "{row}");
                }
            }
            for (i, (ix, arm_y)) in WIRE_ANCHORS.into_iter().enumerate() {
                for y in [
                    0.0,
                    arm_y - END_DROP,
                    arm_y - 0.62,
                    arm_y + ANCHOR_RISE,
                    11.4,
                ] {
                    for z in [-SPAN, -0.5 * SPAN, 0.14, 0.5 * SPAN, SPAN] {
                        let p = Vec3::new(x, y, z);
                        for sway in [-0.225, 0.0, 0.225] {
                            let bound = wire_bounds(p, sway)[i];
                            assert!(bound <= wire(ix, arm_y, sway).distance(p), "{p} at {sway}");
                        }
                    }
                }
            }
        }
    }

    #[test]
    fn wire_bound_is_conservative_and_tight_throughout_the_scene() {
        for i in 0..60_000 {
            let u = Vec3::new(hash2(i, 0), hash2(i, 1), hash2(i, 2)) * 2.0 - Vec3::ONE;
            // Half of the points lie close to one wire.
            let p = if i % 2 == 0 {
                Vec3::new(9.0, 5.7, 14.0) * u + Vec3::Y * 5.7
            } else {
                Vec3::new(0.3, 0.8, 14.0) * u + Vec3::new(0.95, 8.4, 0.0)
            };
            let sway = MAX_SWAY * (2.0 * hash2(i, 3) - 1.0);
            let exact = wire(0.95, 8.95, sway).distance(p);
            let bound = wire_bounds(p, sway)[3];
            assert!(bound <= exact, "{p} at {sway}: {bound} exceeds {exact}");
            // A loose bound would only cost time. Depths past the ends may be loose.
            if p.z.abs() < SPAN {
                assert!(exact - bound < 0.02 * exact + 0.002, "{p} at {sway}");
            }
        }
        let mut scene = SunsetPoleCloudsScene::new();
        let up = Ray::new(Vec3::new(5.0, 1.0, 5.0), Vec3::Y);
        let mut frame = scene.frame(0.0);
        assert!(!frame.may_hit(&up, 0.05, 10.0));
        for sway in [MAX_SWAY * 1.01, f32::INFINITY, f32::NAN] {
            frame.geometry = PoleGeometry::new(sway);
            assert!(frame.may_hit(&up, 0.05, 10.0), "sway {sway}");
        }
        // The scene itself never exceeds the limit.
        scene.wind.gust_amplitude = 1e6;
        assert!((0..900).all(|i| scene.wire_sway(i as f32 / 30.0).abs() <= MAX_SWAY));
    }

    #[test]
    fn grazing_rays_leave_no_holes() {
        let scene = SunsetPoleCloudsScene::new();
        // A 96-step budget ran out on these rays although their neighbours hit.
        for (frame, x, y) in [(0, 189, 255), (30, 153, 252), (570, 434, 254)] {
            let time = frame as f32 / 30.0;
            let ray = scene.camera(time).ray(x, y, 640, 360, (0.5, 0.5));
            assert!(
                scene.trace_primary(&ray, time).is_some(),
                "hole in frame {frame} at {x},{y}"
            );
        }

        // The march hits anything this close. No ray through such a point may be ruled
        // out, whether it runs along the surface or along an axis.
        let tolerance = TRACE_EPSILON * (1.0 + 0.015 * TRACE_END);
        let mut grazed = [0; 6];
        for (i, (center, half)) in (0..24_000).zip(REGIONS.into_iter().cycle()) {
            let r = |k| 2.0 * hash2(i, k) - 1.0;
            let mut frame = scene.frame(0.0);
            frame.geometry = PoleGeometry::new(MAX_SWAY * r(0));
            let sdf = |p| frame.geometry.eval_sdf(p);
            let mut p = center + half * Vec3::new(r(1), r(2), r(3));
            let mut normal = Vec3::Y;
            for _ in 0..6 {
                normal = estimate_normal(p, 1e-4, &sdf);
                p -= normal * (sdf(p).dist - 0.95 * tolerance);
            }
            let dir = match i % 7 {
                0 => Vec3::AXES[i as usize % 3] * r(4).signum(),
                _ => normal.cross(Vec3::new(r(4), r(5), r(6))).normalize(),
            };
            let t = 20.0 * hash2(i, 7);
            let ray = Ray::new(p - dir * t, dir);
            let sample = sdf(ray.at(t));
            match scene.bounds.intersect(&ray, 0.05, TRACE_END) {
                Some((near, far)) if near <= t && t <= far && sample.dist < tolerance => {
                    assert!(frame.may_hit(&ray, near, far), "{ray:?} grazes {sample:?}");
                    // Alone, and between rays on any side of it.
                    assert!(frame.any_may_hit(&[ray]), "{ray:?} grazes {sample:?}");
                    let beside = |k| {
                        let turn = Vec3::new(r(k), r(k + 1), r(k + 2)) * 0.02;
                        Ray::new(ray.origin, (dir + turn).normalize())
                    };
                    let beam = [beside(8), ray, beside(11)];
                    assert!(frame.any_may_hit(&beam), "{ray:?} grazes {sample:?}");
                    grazed[usize::from(sample.surface_id)] += 1;
                }
                _ => {}
            }
        }
        assert!(grazed[1..].iter().all(|&n| n > 200), "{grazed:?}");

        // Rays that are ruled out never hit. They include most of the sky.
        for time in [0.0, 5.0, 14.0] {
            let (camera, frame) = (scene.camera(time), scene.frame(time));
            let sdf = |p| frame.geometry.eval_sdf(p);
            let (mut inside, mut skipped) = (0, 0);
            for i in 0..96 * 54 {
                let ray = camera.ray(i % 96, i / 96, 96, 54, (0.5, 0.5));
                let Some((near, far)) = scene.bounds.intersect(&ray, 0.05, TRACE_END) else {
                    continue;
                };
                inside += 1;
                if !frame.may_hit(&ray, near, far) {
                    skipped += 1;
                    let hit = sphere_trace(&ray, near, far, 256, TRACE_EPSILON, sdf);
                    assert!(hit.is_none(), "{ray:?} at {time} s");
                }
            }
            assert!(skipped * 5 > inside * 4, "{skipped} of {inside}");
        }
    }

    #[test]
    fn rays_of_skipped_beams_never_hit() {
        let scene = SunsetPoleCloudsScene::new();
        let mut frame = scene.frame(0.0);
        // Not even past the bounds, where a ray would end.
        let misses = |frame: &PoleFrame, rays: &[Ray]| {
            let mut hits = vec![None; rays.len()];
            let sdf = &frame.geometry;
            let (start, end, steps) = (TRACE_START, TRACE_END, TRACE_STEPS);
            sphere_trace_batch(rays, &mut hits, start, end, steps, TRACE_EPSILON, sdf);
            assert!(hits.iter().all(Option::is_none), "{hits:?} on {rays:?}");
        };
        // Beams of all widths from anywhere, toward every shape and along the axes.
        let (mut skipped, mut near_miss) = (0, 0);
        for i in 0..24_000 {
            let r = |k| 2.0 * hash2(i, k) - 1.0;
            frame.geometry = PoleGeometry::new(MAX_SWAY * r(0));
            let (center, half) = REGIONS[i as usize % REGIONS.len()];
            let target = center + half * Vec3::new(r(1), r(2), r(3));
            let origin = match i % 3 {
                0 => Vec3::new(14.0 * r(4), 5.0 + 9.0 * r(5), 22.0 * r(6)),
                _ => target + 3.0 * Vec3::new(r(4), r(5), r(6)),
            };
            let middle = match i % 11 {
                0 => Vec3::AXES[i as usize % 3] * r(7).signum(),
                _ => (target - origin).normalize(),
            };
            let width = 0.1 * hash2(i, 8).powi(4);
            let rays: Vec<_> = (0..1 + i as usize % 9)
                .map(|n| {
                    let r = |k| 2.0 * hash2(i, 9 + 3 * n as i32 + k) - 1.0;
                    let turn = Vec3::new(r(0), r(1), r(2)) * width;
                    Ray::new(origin, (middle + turn).normalize())
                })
                .collect();
            if !frame.any_may_hit(&rays) {
                skipped += 1;
                misses(&frame, &rays);
            } else if rays.iter().all(|ray| {
                let span = scene.bounds.intersect(ray, TRACE_START, TRACE_END);
                !span.is_some_and(|(near, far)| frame.may_hit(ray, near, far))
            }) {
                near_miss += 1;
            }
        }
        assert!(skipped > 3000 && near_miss > 100, "{skipped}, {near_miss}");

        // Neighbors in an image. The tests settle most of the sky.
        for time in [0.0, 5.0, 14.0] {
            let camera = scene.camera(time);
            let frame = scene.frame(time);
            let mut skipped = 0;
            for y in 0..30 {
                let rays: Vec<_> = (0..640)
                    .map(|x| camera.ray(x, 12 * y, 640, 360, (0.5, 0.5)))
                    .collect();
                for rays in rays.chunks(16) {
                    if !frame.any_may_hit(rays) {
                        skipped += 1;
                        misses(&frame, rays);
                    }
                }
            }
            assert!(skipped > 30 * 40 / 2, "{skipped} at {time} s");
        }

        // Rays from different points, from far away and in an invalid wind stay in.
        let up = Ray::new(Vec3::new(5.0, 1.0, 5.0), Vec3::Y);
        let mut frame = scene.frame(0.0);
        assert!(!frame.any_may_hit(&[up, up]));
        assert!(frame.any_may_hit(&[up, Ray::new(Vec3::new(5.0, 1.0, 5.1), Vec3::Y)]));
        assert!(frame.any_may_hit(&[Ray::new(Vec3::Y * 65.0, Vec3::Y)]));
        assert!(frame.any_may_hit(&[Ray::new(Vec3::NAN, Vec3::Y)]));
        // An invalid direction does not hide those of the other rays.
        let hit = Ray::new(Vec3::new(5.0, 1.0, 0.0), Vec3::NEG_X);
        let broken = invalid_ray(hit.origin);
        for rays in [
            [hit, broken, broken],
            [broken, hit, broken],
            [broken, broken, hit],
        ] {
            assert!(frame.any_may_hit(&rays));
        }
        for sway in [MAX_SWAY * 1.01, f32::INFINITY, f32::NAN] {
            frame.geometry = PoleGeometry::new(sway);
            assert!(frame.any_may_hit(&[up]), "sway {sway}");
        }
    }

    #[test]
    fn grouped_cloud_steps_match_a_march_of_single_steps() {
        let mut scene = SunsetPoleCloudsScene::new();
        let march = |scene: &SunsetPoleCloudsScene, ray: &Ray, time: f32| {
            let (clouds, lighting) = (&scene.clouds, &scene.lighting);
            let density = |p| clouds.density(p, &scene.wind, time);
            let reach = |altitude: f32| (altitude - ray.origin.y) / ray.dir.y;
            let start = reach(clouds.base_altitude).max(2.0);
            let end = reach(clouds.top_altitude).min(240.0);
            let (mut light, mut trans) = (Vec3::ZERO, 1.0);
            if ray.dir.y <= 0.02 || end <= start {
                return (light, trans);
            }
            let dt = (end - start) / 14.0;
            let sun_dot = ray.dir.dot(lighting.sun_dir).clamp(-1.0, 1.0);
            let phase = lerp(0.55, 1.75, smoothstep(-0.3, 0.95, sun_dot));
            for i in 0..14 {
                let p = ray.at(start + (i as f32 + 0.5) * dt);
                let d = density(p);
                if d > 0.002 && trans >= 0.04 {
                    let beer = exp(-density(p + lighting.sun_dir * 4.5) * 2.4);
                    let lit = lighting.sun_color * (0.55 * beer * phase);
                    let shadow = Vec3::new(0.11, 0.16, 0.34) * (1.0 - beer * 0.6);
                    let attenuation = exp(-d * dt * 0.18);
                    light += trans * ((lit + shadow) * (1.0 - attenuation));
                    trans *= attenuation;
                }
            }
            (light, trans)
        };
        let bits = |(light, trans): (Vec3, f32)| light.extend(trans).to_array().map(f32::to_bits);
        let (mut hazy, mut opaque) = (0, 0);
        // Only the last clouds are thick enough to end a march early.
        for (time, density_scale) in [(0.0, 0.32), (14.0, 0.32), (5.0, 4.0)] {
            scene.clouds.density_scale = density_scale;
            let camera = scene.camera(time);
            for i in 0..64 * 36 {
                let ray = camera.ray(i % 64, i / 64, 64, 36, (0.5, 0.5));
                let clouds = scene.march_clouds(&ray, time);
                let expected = march(&scene, &ray, time);
                assert_eq!(bits(clouds), bits(expected), "{ray:?} at {time} s");
                hazy += usize::from(clouds.1 < 1.0);
                opaque += usize::from(clouds.1 < 0.04);
            }
        }
        assert!(hazy > 1000 && opaque > 200, "{hazy} hazy, {opaque} opaque");
    }

    #[test]
    fn shadows_are_skipped_only_where_they_change_nothing() {
        let scene = SunsetPoleCloudsScene::new();
        let (mut away, mut toward) = (0, 0);
        for time in [0.0, 4.0, 21.0] {
            let (camera, frame) = (scene.camera(time), scene.frame(time));
            for i in 0..160 * 90 {
                let ray = camera.ray(i % 160, i / 160, 160, 90, (0.5, 0.5));
                let Some(hit) = frame.trace_primary(&ray) else {
                    continue;
                };
                let origin = hit.position + hit.normal * 0.015;
                let sun_dir = scene.lighting.sun_dir;
                let shadow = soft_shadow(origin, sun_dir, 0.03, 5.0, 10.0, SHADOW_STEPS, |p| {
                    frame.geometry.eval_sdf(p)
                });
                if frame.shadow(&hit).to_bits() == shadow.to_bits() {
                    toward += 1;
                    continue;
                }
                away += 1;
                for mat in [
                    weathered_concrete(hit.position),
                    weathered_steel(hit.position),
                ] {
                    let shade = |shadow| {
                        let (normal, view) = (hit.normal, -ray.dir);
                        let beauty = scene.lighting.shade_beauty(&mat, normal, view, shadow, 1.0);
                        let clay = scene.lighting.shade_clay(normal, view, shadow, 1.0);
                        beauty.extend(clay).to_array().map(f32::to_bits)
                    };
                    assert_eq!(shade(shadow), shade(0.0), "{ray:?} at {time} s");
                }
            }
        }
        assert!(away > 100 && toward > 1000, "{away} away, {toward} toward");
    }

    #[test]
    fn all_wire_ends_contact_insulators_even_in_high_wind() {
        for sway in [-0.2, 0.2] {
            let geometry = PoleGeometry::new(sway);
            for y in [7.85, 8.95] {
                for x in [-0.95, 0.95] {
                    for z in [-SPAN, SPAN] {
                        let end = Vec3::new(x, y - END_DROP, z);
                        let sample = geometry.eval_sdf(end);
                        assert!(sample.dist < 0.0);
                        assert_eq!(sample.surface_id, SURF_INSULATOR);
                    }
                    let start = Vec3::new(x, y + 0.18, 0.14);
                    assert_eq!(geometry.eval_sdf(start).surface_id, SURF_INSULATOR);
                }
            }
        }
    }

    #[test]
    fn clouds_move_with_the_wind_and_clear_sky_keeps_its_direction() {
        let scene = SunsetPoleCloudsScene::default();
        let camera = scene.camera(0.0);
        let cloud = (0..640)
            .map(|x| camera.ray(x, 20, 640, 360, (0.5, 0.5)))
            .find(|ray| scene.cloud_center(ray, 0.0).is_some())
            .expect("a cloud in row 20");
        let point = |to| match scene.background_position_at(&cloud, None, 0.0, to) {
            Some(BackgroundTarget::Point(point)) => point,
            other => panic!("{other:?}"),
        };
        let height = point(0.0).y;
        assert!(height > scene.clouds.base_altitude && height < scene.clouds.top_altitude);
        let carried = point(2.0) - point(0.0);
        assert!(carried.distance(scene.wind.base_velocity * 1.3) < 1e-4);
        let level = Ray::new(camera.position, Vec3::new(1.0, 0.0, 0.0));
        assert_eq!(
            scene.background_position_at(&level, None, 0.0, 1.0),
            Some(BackgroundTarget::Direction(level.dir))
        );
    }
}
