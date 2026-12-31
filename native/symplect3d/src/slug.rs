//! A slug that crawls on its mucus with waves of muscular contraction along the foot.
//!
//! [Slug] cuts the foot into segments. A wave of shortening runs from the tail to the head,
//! so a segment inside a wave moves forward against the others. The mucus below follows the
//! idea of Denny (1980): below a yield stress it holds like a solid, above it it flows like a
//! viscous liquid. The segments between the waves stick and push the body on. Inertia is
//! negligible, so every step solves for the body speed at which the drag of all segments and
//! the pull of gravity along the path sum to zero.
//!
//! Each segment keeps its contact area while it shortens, as if it widened. With a constant
//! viscosity and no yield stress, waves of any shape then leave the body where it was. Drag
//! per length of the deformed foot would instead move it at the wave speed times the mean
//! square of the strain.
//!
//! The head follows a heading that the caller chooses, and the body follows the path of the
//! head. The ground is a height function `y = ground(x, z)`, in m. [Slug::body] builds the
//! shape and [Slug::step] returns the mucus it left behind, which [TrailPatch] turns into
//! thickness for [crate::film::Film::pour].
//!
//! The model has no inertia, no sideways sliding and no lifting of the foot, and the body
//! does not collide with itself or with walls. It runs on one thread and takes its sines from
//! [crate::math::portable], so its bits do not depend on the thread count or the platform.

use std::collections::VecDeque;

use glam::{Vec2, Vec3};

use crate::math::portable::{cos, sin};
use crate::math::{smoothstep, Aabb};
use crate::sdf::op_smooth_union;

/// Path nodes per body length.
const PATH_NODES: f64 = 64.0;
/// Spine nodes of the body shape.
const SPINE: usize = 33;
/// Height of the trunk over its half width.
const FLATNESS: f32 = 0.78;
/// Height of the foot fringe over its half width.
const FRINGE: f32 = 0.22;
/// Mean of the pulse `16 x² (1 - x)²` over its width.
const PULSE_MEAN: f64 = 8.0 / 15.0;

/// Size, mucus and gait of a slug, in SI units.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct SlugParams {
    /// Length of the resting body in m.
    pub length: f32,
    /// Largest width of the foot in m.
    pub width: f32,
    /// Mass in kg.
    pub mass: f32,
    /// Segments of the foot, 8 to 100,000.
    pub segments: usize,
    /// Shear stress in Pa below which the mucus holds still.
    pub yield_stress: f32,
    /// Viscosity in Pa·s of the yielded mucus, above zero.
    pub viscosity: f32,
    /// Thickness in m of the mucus below the foot, and of the film left behind.
    pub mucus_thickness: f32,
    /// Distance between two waves in m.
    pub wavelength: f32,
    /// Speed of the waves along the resting foot in m/s.
    pub wave_speed: f32,
    /// Largest shortening inside a wave, as a share of the resting length, below 0.9.
    pub contraction: f32,
    /// Share of each wavelength that a wave covers, above 0 and below 0.5.
    pub duty: f32,
    /// Gravity in m/s², along -Y.
    pub gravity: f32,
}

impl SlugParams {
    /// A garden slug 6 cm long. The values are representative ones that give a plausible
    /// crawl of about 1 mm/s, not measurements of a species.
    pub const GARDEN: Self = Self {
        length: 0.06,
        width: 0.012,
        mass: 0.004,
        segments: 240,
        yield_stress: 200.0,
        viscosity: 1.0,
        mucus_thickness: 15e-6,
        wavelength: 0.012,
        wave_speed: 0.012,
        contraction: 0.4,
        duty: 0.3,
        gravity: 9.81,
    };

    fn validate(&self) -> Result<(), &'static str> {
        let positive = [
            self.length,
            self.width,
            self.mass,
            self.viscosity,
            self.mucus_thickness,
            self.wavelength,
        ];
        let nonnegative = [self.yield_stress, self.wave_speed, self.gravity];
        if !positive.iter().all(|v| v.is_finite() && *v > 0.0)
            || !nonnegative.iter().all(|v| v.is_finite() && *v >= 0.0)
        {
            return Err("slug needs finite positive sizes and nonnegative stress and speed");
        }
        if !(8..=100_000).contains(&self.segments) {
            return Err("slug needs 8 to 100,000 segments");
        }
        if !((0.0..0.9).contains(&self.contraction) && self.duty > 0.0 && self.duty < 0.5) {
            return Err("contraction must lie in [0, 0.9) and duty in (0, 0.5)");
        }
        if !(1e-4..=10.0).contains(&self.length) || self.width > self.length {
            return Err("slug length must lie between 0.1 mm and 10 m and exceed its width");
        }
        Ok(())
    }

    /// Contact area of the foot in m², the same at every moment of the gait.
    pub fn foot_area(&self) -> f64 {
        (0..self.segments).map(|i| self.area(i)).sum()
    }

    /// Strain between the waves. It is also the body speed over the wave speed when the
    /// parts between the waves do not move at all.
    pub fn stretch(&self) -> f32 {
        let pulse = PULSE_MEAN * f64::from(self.duty);
        (f64::from(self.contraction) * pulse / (1.0 - pulse)) as f32
    }

    /// Strain and displacement in m at the material position `s` in m and the time `t` in s.
    /// The displacement is the integral of the strain, with zero mean over a wavelength.
    fn wave(&self, s: f64, t: f64) -> (f64, f64) {
        let wavelength = f64::from(self.wavelength);
        let duty = f64::from(self.duty);
        let rest = f64::from(self.stretch());
        let depth = f64::from(self.contraction) + rest;
        let cycle = (s - f64::from(self.wave_speed) * t) / wavelength;
        let phase = cycle - cycle.floor();
        let (strain, inside) = if phase < duty {
            let x = phase / duty;
            let y = x * (1.0 - x);
            let area = 16.0 * x * x * x * (1.0 / 3.0 - x / 2.0 + x * x / 5.0);
            (rest - depth * 16.0 * y * y, area)
        } else {
            (rest, PULSE_MEAN)
        };
        // Mean of `inside` over a wavelength, the pulse averaging 4/15 inside its width.
        let inside_mean = duty * (4.0 / 15.0) + (1.0 - duty) * PULSE_MEAN;
        let shift = rest * (phase - 0.5) - depth * duty * (inside - inside_mean);
        (strain, shift * wavelength)
    }

    /// Half width of the body in m at the share `x` of its length from the tail.
    fn half_width(&self, x: f32) -> f32 {
        let tail = 0.12 + 0.88 * smoothstep(0.0, 0.55, x);
        let head = 1.0 - 0.3 * smoothstep(0.82, 1.0, x);
        0.5 * self.width * tail * head
    }

    /// Contact area in m² of the segment `i`.
    fn area(&self, i: usize) -> f64 {
        let x = (i as f32 + 0.5) / self.segments as f32;
        let segment = f64::from(self.length) / self.segments as f64;
        2.0 * f64::from(self.half_width(x)) * segment
    }
}

/// Body speed at which the drag of all segments equals `force`. Each entry holds the speed
/// of a segment against the body and its area. A segment with speed `v` over the ground
/// drags with `area * (yield_stress * sign(v) + drag * v)`, and with anything up to the
/// yield stress at rest. The total grows with the body speed, so there is one answer, and it
/// lies on a linear piece between two of the sorted segment speeds or on one of them.
fn balance(segments: &mut [(f64, f64)], yield_stress: f64, drag: f64, force: f64) -> f64 {
    // The body speed at which each segment is at rest.
    for (speed, _) in segments.iter_mut() {
        *speed = -*speed;
    }
    segments.sort_by(|a, b| a.0.total_cmp(&b.0));
    let total: f64 = segments.iter().map(|s| s.1).sum();
    let moment: f64 = -segments.iter().map(|s| s.0 * s.1).sum::<f64>();
    let linear = |forward: f64| {
        (force - yield_stress * (2.0 * forward - total) - drag * moment) / (drag * total)
    };
    let (mut forward, mut start) = (0.0, 0);
    while start < segments.len() {
        let rest = segments[start].0;
        let below = yield_stress * (2.0 * forward - total) + drag * (total * rest + moment);
        if force < below {
            return linear(forward);
        }
        let mut here = 0.0;
        while start < segments.len() && segments[start].0 == rest {
            here += segments[start].1;
            start += 1;
        }
        if force <= below + 2.0 * yield_stress * here {
            return rest;
        }
        forward += here;
    }
    linear(forward)
}

/// Mucus that one step left behind, between two points of the ground in world `x` and `z`.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Deposit {
    pub from: Vec2,
    pub to: Vec2,
    /// Width of the trail in m.
    pub width: f32,
    /// Volume of mucus in m³. Zero while the slug rests or slides back.
    pub volume: f64,
}

/// Point of the path of the head, with the distance along the path from its start.
#[derive(Debug, Clone, Copy)]
struct Node {
    distance: f64,
    position: Vec3,
}

/// Height of the ground, or an error if it is not finite.
fn height(ground: &impl Fn(Vec2) -> f32, p: Vec2) -> Result<f32, &'static str> {
    Some(ground(p))
        .filter(|h| h.is_finite())
        .ok_or("ground height must be finite")
}

/// The next path node after `from`, `step` m away towards the unit `direction` of `x` and
/// `z`, measured over the ground.
fn advance(
    from: Node,
    direction: Vec2,
    step: f64,
    ground: &impl Fn(Vec2) -> f32,
) -> Result<Node, &'static str> {
    if !direction.is_finite() {
        return Err("heading must be finite");
    }
    let start = Vec2::new(from.position.x, from.position.z);
    let rise = height(ground, start + direction * step as f32)? - from.position.y;
    // Shorten the horizontal step on slopes.
    let flat = step * step / (step * step + f64::from(rise) * f64::from(rise)).sqrt();
    let end = start + direction * flat as f32;
    let position = Vec3::new(end.x, height(ground, end)?, end.y);
    let chord = f64::from(position.distance(from.position));
    if !(chord > 0.0 && chord.is_finite()) {
        return Err("slug path cannot advance");
    }
    Ok(Node {
        distance: from.distance + chord,
        position,
    })
}

/// Unit vector of an azimuth from +X towards +Z, not finite for an azimuth that is not.
fn direction(azimuth: f32) -> Vec2 {
    Vec2::new(cos(azimuth), sin(azimuth))
}

/// State of a crawling slug. The closures for ground and heading are not stored, so pass the
/// same ones to every call.
///
/// ```
/// use symplect3d::glam::Vec2;
/// use symplect3d::slug::{Slug, SlugParams};
///
/// let flat = |_: Vec2| 0.0;
/// let straight = |_: f32| 0.0;
/// let mut slug = Slug::new(SlugParams::GARDEN, Vec2::ZERO, flat, straight)?;
/// for _ in 0..300 {
///     slug.step(1.0 / 30.0, flat, straight)?;
/// }
/// // Ten seconds took it about a centimetre forward, along +X.
/// assert!(slug.head().x > 0.005 && slug.head().x < 0.02);
/// # Ok::<(), &'static str>(())
/// ```
#[derive(Debug, Clone)]
pub struct Slug {
    params: SlugParams,
    time: f64,
    /// Distance of the resting head along the path.
    head: f64,
    speed: f64,
    secreted: f64,
    path: VecDeque<Node>,
    /// Direction in which the path goes on behind its first node.
    behind: Vec2,
}

impl Slug {
    /// A slug whose head is at `head` in world `x` and `z`. The body lies straight behind it,
    /// opposite to `heading(0)`. `heading` maps the distance that the head has crawled, in m,
    /// to the azimuth in radians from +X towards +Z.
    pub fn new(
        params: SlugParams,
        head: Vec2,
        ground: impl Fn(Vec2) -> f32,
        heading: impl Fn(f32) -> f32,
    ) -> Result<Self, &'static str> {
        params.validate()?;
        if !head.is_finite() {
            return Err("slug position must be finite");
        }
        let behind = -direction(heading(0.0));
        let length = f64::from(params.length);
        let step = length / PATH_NODES;
        let start = Node {
            distance: 0.0,
            position: Vec3::new(head.x, height(&ground, head)?, head.y),
        };
        let mut path = VecDeque::from([start]);
        // Walk backwards from the head and give these nodes negative distances.
        while path[0].distance > -1.25 * length {
            let mut node = advance(path[0], behind, step, &ground)?;
            node.distance = 2.0 * path[0].distance - node.distance;
            path.push_front(node);
        }
        Ok(Self {
            params,
            time: 0.0,
            head: 0.0,
            speed: 0.0,
            secreted: 0.0,
            path,
            behind,
        })
    }

    pub fn params(&self) -> &SlugParams {
        &self.params
    }

    /// Time in s since the start.
    pub fn time(&self) -> f64 {
        self.time
    }

    /// Body speed in m/s during the last step, negative when it slid back.
    pub fn speed(&self) -> f64 {
        self.speed
    }

    /// Distance in m that the body has moved along its path.
    pub fn distance(&self) -> f64 {
        self.head
    }

    /// Volume of mucus in m³ of all deposits so far.
    pub fn secreted(&self) -> f64 {
        self.secreted
    }

    /// Position of the resting head on the ground. The waves move the tip around it.
    pub fn head(&self) -> Vec3 {
        self.along(self.head).0
    }

    /// Position in m of the middle of each foot segment along the resting body from the tail,
    /// shifted by the waves.
    pub fn segments(&self) -> impl Iterator<Item = f64> + '_ {
        let step = f64::from(self.params.length) / self.params.segments as f64;
        (0..self.params.segments).map(move |i| {
            let s = (i as f64 + 0.5) * step;
            s + self.params.wave(s, self.time).1
        })
    }

    /// Position and unit tangent of the path at a distance from its start.
    fn along(&self, distance: f64) -> (Vec3, Vec3) {
        let after = self.path.partition_point(|n| n.distance < distance);
        let i = after.clamp(1, self.path.len() - 1);
        let (a, b) = (self.path[i - 1], self.path[i]);
        let t = ((distance - a.distance) / (b.distance - a.distance)) as f32;
        let chord = b.position - a.position;
        (a.position + chord * t, chord.normalize_or(Vec3::X))
    }

    /// Advances the slug by `dt` seconds. `dt` may not let a wave run farther than a quarter
    /// of its wavelength, and the body may not move farther than its own length. The state
    /// stays unchanged on an error.
    pub fn step(
        &mut self,
        dt: f32,
        ground: impl Fn(Vec2) -> f32,
        heading: impl Fn(f32) -> f32,
    ) -> Result<Deposit, &'static str> {
        let p = self.params;
        if !(dt.is_finite() && dt >= 0.0 && dt * p.wave_speed <= 0.25 * p.wavelength) {
            return Err("dt must be nonnegative and a wave may run a quarter wavelength at most");
        }
        let width = p.width;
        let tail = |slug: &Self| {
            let at = slug.along(slug.head - f64::from(p.length)).0;
            Vec2::new(at.x, at.z)
        };
        let from = tail(self);
        if dt == 0.0 {
            return Ok(Deposit {
                from,
                to: from,
                width,
                volume: 0.0,
            });
        }
        let dt = f64::from(dt);
        let step = f64::from(p.length) / p.segments as f64;
        let start = self.head - f64::from(p.length);
        let mass = f64::from(p.mass) * f64::from(p.gravity);
        let (mut pull, mut area) = (0.0, 0.0);
        let mut segments: Vec<(f64, f64)> = (0..p.segments)
            .map(|i| {
                let s = (i as f64 + 0.5) * step;
                let before = p.wave(s, self.time).1;
                let after = p.wave(s, self.time + dt).1;
                let a = p.area(i);
                pull += a * f64::from(self.along(start + s + before).1.y);
                area += a;
                ((after - before) / dt, a)
            })
            .collect();
        // Gravity pulls back with the slope under the foot, weighted like the mass.
        let force = -mass * pull / area;
        let drag = f64::from(p.viscosity) / f64::from(p.mucus_thickness);
        let speed = balance(&mut segments, f64::from(p.yield_stress), drag, force);
        let moved = speed * dt;
        if !(moved.is_finite() && moved.abs() <= f64::from(p.length)) {
            return Err("slug would move farther than its length in one step");
        }
        let head = self.head + moved;
        self.extend(head, &ground, &heading)?;
        self.head = head;
        self.time += dt;
        self.speed = speed;
        let volume = f64::from(p.mucus_thickness) * f64::from(width) * moved.max(0.0);
        self.secreted += volume;
        Ok(Deposit {
            from,
            to: tail(self),
            width,
            volume,
        })
    }

    /// Grows the path so that it covers the body with its head at `head`, and forgets the
    /// part far behind.
    fn extend(
        &mut self,
        head: f64,
        ground: &impl Fn(Vec2) -> f32,
        heading: &impl Fn(f32) -> f32,
    ) -> Result<(), &'static str> {
        let length = f64::from(self.params.length);
        let step = length / PATH_NODES;
        let mut ahead = Vec::new();
        let mut last = self.path[self.path.len() - 1];
        while last.distance < head + 0.25 * length {
            last = advance(last, direction(heading(last.distance as f32)), step, ground)?;
            ahead.push(last);
        }
        let mut behind = Vec::new();
        let mut first = self.path[0];
        while first.distance > head - 1.25 * length {
            let mut node = advance(first, self.behind, step, ground)?;
            node.distance = 2.0 * first.distance - node.distance;
            behind.push(node);
            first = node;
        }
        self.path.extend(ahead);
        for node in behind {
            self.path.push_front(node);
        }
        while self.path.len() > 2 && self.path[1].distance < head - 2.5 * length {
            self.path.pop_front();
            let chord = self.path[0].position - self.path[1].position;
            // Behind the first node the path goes on as it left it.
            self.behind = Vec2::new(chord.x, chord.z).normalize_or(self.behind);
        }
        Ok(())
    }

    /// The shape of the body on the ground. `max_slope` is the largest slope `|∇ground|`
    /// below the body, as rise over run. See [SlugBody::distance] for what it bounds.
    pub fn body<G: Fn(Vec2) -> f32>(
        &self,
        ground: G,
        max_slope: f32,
    ) -> Result<SlugBody<G>, &'static str> {
        if !(max_slope.is_finite() && max_slope >= 0.0) {
            return Err("slope bound must be finite and nonnegative");
        }
        let p = self.params;
        let start = self.head - f64::from(p.length);
        let spine: Vec<SpineNode> = (0..SPINE)
            .map(|j| {
                let x = j as f32 / (SPINE - 1) as f32;
                let s = f64::from(x) * f64::from(p.length);
                // The waves belong to the muscles of the sole. They widen the fringe and
                // leave the back where it is.
                let strain = p.wave(s, self.time).0;
                let (position, tangent) = self.along(start + s);
                SpineNode {
                    ground: Vec2::new(position.x, position.z),
                    forward: Vec2::new(tangent.x, tangent.z).normalize_or(Vec2::X),
                    material: s as f32,
                    radius: p.half_width(x),
                    // A shortened part bulges.
                    bulge: 1.0 - 0.2 * strain as f32,
                }
            })
            .collect();
        Ok(SlugBody::new(spine, p, ground, max_slope))
    }
}

#[derive(Debug, Clone, Copy)]
struct SpineNode {
    /// World `x` and `z`.
    ground: Vec2,
    forward: Vec2,
    /// Distance from the tail along the resting body.
    material: f32,
    radius: f32,
    /// Width of the fringe here over its width at rest.
    bulge: f32,
}

/// A round cone in the space of `(x, height above ground, z)`, flattened vertically.
#[derive(Debug, Clone, Copy)]
struct Cone {
    a: Vec3,
    b: Vec3,
    radius_a: f32,
    radius_b: f32,
    flatness: f32,
}

impl Cone {
    /// Distance, never more than the true one. Evaluating in a space stretched by
    /// `1 / flatness` and scaling back keeps the gradient at or below 1.
    #[inline]
    fn distance(&self, p: Vec3) -> f32 {
        let stretch = Vec3::new(1.0, 1.0 / self.flatness, 1.0);
        round_cone(
            p * stretch,
            self.a * stretch,
            self.b * stretch,
            self.radius_a,
            self.radius_b,
        ) * self.flatness
    }

    fn bounds(&self) -> (Vec3, Vec3) {
        let extent = |r: f32| Vec3::new(r, r * self.flatness, r);
        let (a, b) = (extent(self.radius_a), extent(self.radius_b));
        ((self.a - a).min(self.b - b), (self.a + a).max(self.b + b))
    }
}

/// Exact distance to the convex hull of two spheres (Inigo Quilez).
#[inline]
fn round_cone(p: Vec3, a: Vec3, b: Vec3, ra: f32, rb: f32) -> f32 {
    let ba = b - a;
    let l2 = ba.length_squared();
    let rr = ra - rb;
    let a2 = l2 - rr * rr;
    // One sphere holds the other, or nearly.
    let apart = a2 > 1e-4 * l2;
    if !apart {
        return if ra >= rb {
            (p - a).length() - ra
        } else {
            (p - b).length() - rb
        };
    }
    let il2 = 1.0 / l2;
    let pa = p - a;
    let y = pa.dot(ba);
    let z = y - l2;
    let x2 = (pa * l2 - ba * y).length_squared();
    let k = rr.signum() * rr * rr * x2;
    if z.signum() * a2 * z * z * l2 > k {
        (x2 + z * z * l2).sqrt() * il2 - rb
    } else if y.signum() * a2 * y * y * l2 < k {
        (x2 + y * y * l2).sqrt() * il2 - ra
    } else {
        ((x2 * a2 * il2).sqrt() + y * rr) * il2 - ra
    }
}

/// Cones that lie near each other, with a box to skip them all at once.
#[derive(Debug, Clone)]
struct Group {
    low: Vec3,
    high: Vec3,
    /// Smallest flatness of the cones.
    flatness: f32,
    cones: Vec<Cone>,
}

/// Cones per group.
const GROUP: usize = 8;

fn groups(cones: &[Cone]) -> Vec<Group> {
    cones
        .chunks(GROUP)
        .map(|cones| {
            let (mut low, mut high) = (Vec3::splat(f32::INFINITY), Vec3::splat(f32::NEG_INFINITY));
            let mut flatness = 1.0_f32;
            for cone in cones {
                let (a, b) = cone.bounds();
                (low, high) = (low.min(a), high.max(b));
                flatness = flatness.min(cone.flatness);
            }
            Group {
                low,
                high,
                flatness,
                cones: cones.to_vec(),
            }
        })
        .collect()
}

#[inline]
fn box_distance(p: Vec3, low: Vec3, high: Vec3) -> f32 {
    (low - p).max(p - high).max(Vec3::ZERO).length()
}

/// Smallest cone distance. A cone is never nearer than its flatness times the distance to
/// its box, so skipping a group on that bound keeps the exact minimum and its continuity.
#[inline]
fn nearest(groups: &[Group], p: Vec3) -> f32 {
    let mut best = f32::INFINITY;
    for group in groups {
        let outside = box_distance(p, group.low, group.high);
        if outside > 0.0 && outside * group.flatness >= best {
            continue;
        }
        for cone in &group.cones {
            best = best.min(cone.distance(p));
        }
    }
    best
}

/// The body of a slug as a signed distance field, built by [Slug::body].
///
/// It has a tapered trunk with a flat foot, a mantle over the back, two pairs of tentacles
/// and a fringe around the foot. The waves of the foot show only as bulges of the fringe.
/// The shape is defined by the height above the ground, so the
/// foot follows bumps exactly and the body bends with the slope. Its thickness is measured
/// upwards, which thins it on steep slopes.
#[derive(Debug, Clone)]
pub struct SlugBody<G> {
    spine: Vec<SpineNode>,
    /// Trunk and fringe.
    feet: Vec<Group>,
    mantle: Vec<Group>,
    tentacles: Vec<Group>,
    ground: G,
    /// Scale that keeps the gradient of the warped field at or below 1.
    scale: f32,
    /// Bounds in the space of height above ground.
    low: Vec3,
    high: Vec3,
    blend: f32,
}

impl<G: Fn(Vec2) -> f32> SlugBody<G> {
    fn new(spine: Vec<SpineNode>, p: SlugParams, ground: G, max_slope: f32) -> Self {
        let lift = |n: &SpineNode, h: f32| Vec3::new(n.ground.x, h, n.ground.y);
        let cone = |i: usize, rise: f32, grow: f32, flatness: f32| {
            let (a, b) = (&spine[i], &spine[i + 1]);
            Cone {
                a: lift(a, rise * a.radius),
                b: lift(b, rise * b.radius),
                radius_a: grow * a.radius,
                radius_b: grow * b.radius,
                flatness,
            }
        };
        let segments = 0..spine.len() - 1;
        let trunk = segments
            .clone()
            .map(|i| cone(i, 0.45 * FLATNESS, 1.0, FLATNESS));
        let fringe = segments.clone().map(|i| {
            let rest = cone(i, 0.04, 1.16, FRINGE);
            Cone {
                radius_a: rest.radius_a * spine[i].bulge,
                radius_b: rest.radius_b * spine[i + 1].bulge,
                ..rest
            }
        });
        let feet: Vec<Cone> = trunk.chain(fringe).collect();
        // The mantle covers the back between 55% and 82% of the length.
        let share = |i: usize| (i as f32 + 0.5) / (spine.len() - 1) as f32;
        let mantle: Vec<Cone> = segments
            .filter(|&i| (0.53..0.82).contains(&share(i)))
            .map(|i| cone(i, 0.78 * FLATNESS, 0.88, FLATNESS))
            .collect();
        let head = spine[spine.len() - 1];
        let forward = Vec3::new(head.forward.x, 0.0, head.forward.y);
        let side = Vec3::new(-head.forward.y, 0.0, head.forward.x);
        let r = 0.5 * p.width;
        let mut tentacles = Vec::new();
        for hand in [-1.0, 1.0] {
            // The upper pair carries the eyes at its thicker tips, the lower pair feels
            // the ground.
            for (root, tip, thick, bulb) in [
                (
                    Vec3::new(-0.15, 0.7, 0.28),
                    Vec3::new(0.95, 1.9, 0.75),
                    0.17,
                    0.15,
                ),
                (
                    Vec3::new(0.15, 0.3, 0.25),
                    Vec3::new(0.85, 0.22, 0.62),
                    0.11,
                    0.07,
                ),
            ] {
                let place = |q: Vec3| {
                    lift(&head, 0.0) + (forward * q.x + Vec3::Y * q.y + side * (q.z * hand)) * r
                };
                let (a, b) = (place(root), place(tip));
                tentacles.push(Cone {
                    a,
                    b,
                    radius_a: thick * r,
                    radius_b: 0.6 * thick * r,
                    flatness: 1.0,
                });
                tentacles.push(Cone {
                    a: b,
                    b,
                    radius_a: bulb * r,
                    radius_b: bulb * r,
                    flatness: 1.0,
                });
            }
        }
        let blend = 0.12 * p.width;
        let (mut low, mut high) = (Vec3::splat(f32::INFINITY), Vec3::splat(f32::NEG_INFINITY));
        for c in feet.iter().chain(&mantle).chain(&tentacles) {
            let (a, b) = c.bounds();
            low = low.min(a);
            high = high.max(b);
        }
        // Smooth unions swell the surface by a quarter of the blend at most.
        low -= Vec3::splat(blend);
        high += Vec3::splat(blend);
        low.y = 0.0;
        // Largest stretch of (x, y, z) -> (x, y - ground, z).
        let scale = 2.0 / (max_slope + (max_slope * max_slope + 4.0).sqrt());
        Self {
            spine,
            feet: groups(&feet),
            mantle: groups(&mantle),
            tentacles: groups(&tentacles),
            ground,
            scale,
            low,
            high,
            blend,
        }
    }

    /// Height above the ground of a world position, as the field sees it.
    #[inline]
    fn lifted(&self, p: Vec3) -> Vec3 {
        Vec3::new(p.x, p.y - (self.ground)(Vec2::new(p.x, p.z)), p.z)
    }

    /// Distance to the body in m.
    ///
    /// It never exceeds the true distance, and its gradient is at most 1, as long as the
    /// slope of the ground stays within the bound given to [Slug::body]. Flattened parts and
    /// smooth joints make it shorter than the true distance, down to about a fifth of it at
    /// the fringe.
    pub fn distance(&self, p: Vec3) -> f32 {
        let q = self.lifted(p);
        // The groove under the edge of the mantle stays visible with a narrow blend.
        let trunk = op_smooth_union(
            nearest(&self.feet, q),
            nearest(&self.mantle, q),
            0.5 * self.blend,
        );
        let body = op_smooth_union(trunk, nearest(&self.tentacles, q), self.blend);
        body.max(-q.y) * self.scale
    }

    /// A cheap value that [Self::distance] is never below, for
    /// [crate::sdf::SdfSample::union_bounded].
    pub fn lower_bound(&self, p: Vec3) -> f32 {
        let outside = box_distance(self.lifted(p), self.low, self.high);
        // Inside the box the field may be negative.
        if outside > self.blend {
            (FRINGE * outside - self.blend) * self.scale
        } else {
            f32::NEG_INFINITY
        }
    }

    /// Body coordinates in m of a point near the body: the distance from the tail along the
    /// resting body, the offset to the right of the spine and the height above the ground.
    /// The coordinates ride with the body, so textures made from them do not slide over its
    /// back. They do not follow the small to and fro of the sole in the waves.
    pub fn coordinates(&self, p: Vec3) -> Vec3 {
        let q = Vec2::new(p.x, p.z);
        let mut best = (f32::INFINITY, 0.0, 0.0);
        for pair in self.spine.windows(2) {
            let (a, b) = (pair[0], pair[1]);
            let ab = b.ground - a.ground;
            let t = ((q - a.ground).dot(ab) / ab.length_squared().max(f32::MIN_POSITIVE))
                .clamp(0.0, 1.0);
            let near = a.ground + ab * t;
            let distance = q.distance_squared(near);
            if distance < best.0 {
                let forward = a.forward.lerp(b.forward, t).normalize_or(Vec2::X);
                let material = a.material + (b.material - a.material) * t;
                best = (distance, material, forward.perp().dot(q - near));
            }
        }
        Vec3::new(best.1, best.2, self.lifted(p).y)
    }

    /// Box in world space around the body, given the lowest and highest ground below it.
    pub fn bounds(&self, lowest: f32, highest: f32) -> Aabb {
        let up = Vec3::Y;
        Aabb::new(self.low + up * lowest, self.high + up * highest)
    }
}

/// Mucus of a trail on a grid of square cells, in world `x` and `z`, ready for
/// [crate::film::Film::pour].
///
/// ```
/// use symplect3d::film::{Drains, Film, Liquid};
/// use symplect3d::glam::Vec2;
/// use symplect3d::slug::{Deposit, TrailPatch};
///
/// let mut patch = TrailPatch::new(Vec2::ZERO, 40, 40, 1e-3)?;
/// patch.add(&Deposit {
///     from: Vec2::new(0.01, 0.02),
///     to: Vec2::new(0.03, 0.02),
///     width: 0.01,
///     volume: 3e-9,
/// })?;
/// let mut film = Film::new(Liquid::MUCUS, 40, 40, 1e-3, Drains::default())?;
/// film.pour(|p| patch.thickness(p))?;
/// assert!((film.volume() / 3e-9 - 1.0).abs() < 1e-5);
/// # Ok::<(), &'static str>(())
/// ```
#[derive(Debug, Clone)]
pub struct TrailPatch {
    origin: Vec2,
    columns: usize,
    rows: usize,
    cell: f32,
    thickness: Vec<f64>,
}

impl TrailPatch {
    /// An empty patch whose corner with the smallest `x` and `z` lies at `origin`. It takes
    /// the same columns, rows and cell size in m as the film.
    pub fn new(origin: Vec2, columns: usize, rows: usize, cell: f32) -> Result<Self, &'static str> {
        if !(1..=8192).contains(&columns) || !(1..=8192).contains(&rows) {
            return Err("trail patch needs 1 to 8192 columns and rows");
        }
        if !(origin.is_finite() && (1e-6..=1.0).contains(&cell)) {
            return Err("trail cells must measure between 1e-6 and 1 m");
        }
        Ok(Self {
            origin,
            columns,
            rows,
            cell,
            thickness: vec![0.0; columns * rows],
        })
    }

    /// Spreads the volume of a deposit over a strip with round ends, thickest in the middle.
    /// The share that falls outside the patch is lost. Fails for a deposit that is not
    /// finite or whose strip spans more than 4096 cells in one direction.
    pub fn add(&mut self, deposit: &Deposit) -> Result<(), &'static str> {
        let Deposit {
            from,
            to,
            width,
            volume,
        } = *deposit;
        if !(from.is_finite() && to.is_finite() && width > 0.0 && width.is_finite()) {
            return Err("trail deposit must be finite with a positive width");
        }
        if !(volume >= 0.0 && volume.is_finite()) {
            return Err("trail volume must be finite and nonnegative");
        }
        if volume == 0.0 {
            return Ok(());
        }
        let radius = 0.5 * width;
        let cell = self.cell;
        let low = (from.min(to) - self.origin - Vec2::splat(radius)) / cell;
        let high = (from.max(to) - self.origin + Vec2::splat(radius)) / cell;
        if !((high - low).max_element() <= 4096.0 && low.abs().max_element() < 1e6) {
            return Err("trail deposit is too large or too far from the patch");
        }
        let (low, high) = (low.floor().as_ivec2(), high.floor().as_ivec2());
        let along = to - from;
        let weight = |x: i32, y: i32| {
            let centre = self.origin + Vec2::new(x as f32 + 0.5, y as f32 + 0.5) * cell;
            let t = (centre - from).dot(along) / along.length_squared().max(f32::MIN_POSITIVE);
            let near = from + along * t.clamp(0.0, 1.0);
            let share = 1.0 - centre.distance_squared(near) / (radius * radius);
            f64::from(share.max(0.0))
        };
        let cells = || (low.y..=high.y).flat_map(|y| (low.x..=high.x).map(move |x| (x, y)));
        let total: f64 = cells().map(|(x, y)| weight(x, y)).sum();
        let depth = volume / (f64::from(cell) * f64::from(cell));
        let inside = |x: i32, y: i32| {
            (0..self.columns as i32).contains(&x) && (0..self.rows as i32).contains(&y)
        };
        if total > 0.0 {
            let shares: Vec<_> = cells()
                .filter(|&(x, y)| inside(x, y))
                .map(|(x, y)| (y as usize * self.columns + x as usize, weight(x, y)))
                .collect();
            for (i, w) in shares {
                self.thickness[i] += depth * w / total;
            }
        } else {
            // A strip narrower than a cell can miss every centre.
            let at = ((from + to) * 0.5 - self.origin) / cell;
            let (x, y) = (at.x.floor() as i32, at.y.floor() as i32);
            if inside(x, y) {
                self.thickness[y as usize * self.columns + x as usize] += depth;
            }
        }
        Ok(())
    }

    /// Thickness in m of the cell at a position in the frame of the patch, measured from
    /// `origin`, and zero outside. This is what `Film::pour` asks for.
    pub fn thickness(&self, position: Vec2) -> f32 {
        let at = position / self.cell;
        let inside =
            at.x >= 0.0 && at.y >= 0.0 && at.x < self.columns as f32 && at.y < self.rows as f32;
        if inside {
            self.thickness[at.y as usize * self.columns + at.x as usize] as f32
        } else {
            0.0
        }
    }

    /// Volume in m³ on the patch.
    pub fn volume(&self) -> f64 {
        let area = f64::from(self.cell) * f64::from(self.cell);
        self.thickness.iter().sum::<f64>() * area
    }

    /// Empties the patch, for the next pour.
    pub fn clear(&mut self) {
        self.thickness.fill(0.0);
    }
}
