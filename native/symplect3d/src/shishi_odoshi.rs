//! A shishi-odoshi: a hinged bamboo tube that fills with water, tips, empties and falls back
//! onto a stone with a knock.
//!
//! A [Tube] holds the shape and the material in SI units. [ShishiOdoshi] couples three
//! things, and each depends on the others:
//! - **Water** lies in the chamber with a level surface. It enters at the rate that a closure
//!   returns and leaves over the lower lip of the mouth by critical flow, as over a weir.
//! - **The tube** turns about its hinge under its own weight and that of the water. The water
//!   runs toward the mouth as the tube dips, so it tips over with a snap.
//! - **Sound** follows from the blows. Each [Strike] knows its speed and the mass behind it.
//!   [Strike::blow] turns them into a push on the stone after Hertz, and [Tube::modes] gives
//!   the resonances for [audio::ring](crate::audio::ring).
//!
//! The solver runs on one thread and uses only `+ - * /` and `sqrt`, which IEEE 754 rounds
//! exactly, so its output bits depend on neither the thread count nor the math library.

use std::f64::consts::PI;

use crate::audio::{Blow, Mode};
use crate::math::sin_cos;

/// Density of water in kg/m³.
const WATER: f64 = 998.0;

/// Share of `area * sqrt(g * head)` that flows over the lip. Critical flow gives 0.54 in a
/// channel with a flat bed and 0.46 at the bottom of a round one.
const LIP_FLOW: f64 = 0.5;

/// Largest tilt in rad. The level of the water is measured across the tube.
const MAX_TILT: f32 = 1.4;

/// Shape and material of the tube in SI units. Positions along it count from the hinge.
///
/// ```
/// use symplect3d::shishi_odoshi::Tube;
///
/// // A heavier tail needs more water to lift it, up to the point where the tube overflows.
/// let light = Tube::BAMBOO.tipping_volume()?.unwrap();
/// let heavy = Tube { counterweight: 0.2, ..Tube::BAMBOO }.tipping_volume()?.unwrap();
/// assert!(heavy > light);
/// assert_eq!(Tube { counterweight: 1.0, ..Tube::BAMBOO }.tipping_volume()?, None);
/// # Ok::<(), &'static str>(())
/// ```
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Tube {
    /// Distance from the hinge to the lower lip of the mouth in m. The mouth may be cut
    /// obliquely above the lip, as long as the cut is steeper than the tilt.
    pub mouth: f32,
    /// Distance from the hinge back to the end that strikes the stone in m.
    pub tail: f32,
    /// Where the node lies that closes the chamber, in m from the hinge toward the mouth.
    /// Negative values put it behind the hinge.
    pub node: f32,
    pub inner_radius: f32,
    pub outer_radius: f32,
    /// Density of the wall in kg/m³.
    pub density: f32,
    /// Additional mass at the tail in kg, such as the nodes left in it.
    pub counterweight: f32,
    /// Tilt in rad with the tail on the stone. Positive angles raise the mouth.
    pub rest: f32,
    /// Lowest tilt in rad, where the front meets its stop.
    pub dip: f32,
    /// Share of the speed that a blow returns, from 0 to 1.
    pub restitution: f32,
    /// Torque in N·m that the hinge holds back by dry friction.
    pub friction: f32,
    /// Stiffness of the contact in N/m^1.5. A force `F` dents it by `(F / stiffness)^(2/3)`.
    pub contact: f32,
    /// Young's modulus along the fibers in Pa.
    pub young: f32,
    /// Shear modulus in Pa. Bamboo shears easily, which lowers its upper resonances.
    pub shear: f32,
}

impl Tube {
    /// 70 cm of thick bamboo that tips at about 0.54 l. The values are representative, not
    /// measured.
    pub const BAMBOO: Self = Self {
        mouth: 0.34,
        tail: 0.36,
        node: -0.02,
        inner_radius: 0.028,
        outer_radius: 0.035,
        density: 750.0,
        counterweight: 0.12,
        rest: 0.42,
        dip: -0.5,
        restitution: 0.25,
        friction: 0.01,
        contact: 3e8,
        young: 15e9,
        shear: 1.2e9,
    };

    /// Volume of water in m³ at which the resting tube starts to tip under gravity of any
    /// strength, for a hinge without friction. `None` if it overflows first. As in
    /// [ShishiOdoshi::new], the empty tube must be heavier behind the hinge.
    pub fn tipping_volume(&self) -> Result<Option<f64>, &'static str> {
        let body = Body::new(self, 1.0)?;
        let (sin, cos) = sin_cos(body.rest);
        let lift = |level: f64| {
            let pool = body.pool(sin, cos, level);
            (body.moment * cos - pool.pull(sin, cos), pool.volume)
        };
        // Water first gathers behind the hinge and then ever farther in front of it, so the
        // torque changes its sign at most once.
        let (mut low, mut high) = (body.floor(sin, cos), body.lip(sin, cos));
        if low >= high || lift(high).0 > 0.0 {
            return Ok(None);
        }
        for _ in 0..60 {
            let middle = 0.5 * (low + high);
            if lift(middle).0 > 0.0 {
                low = middle;
            } else {
                high = middle;
            }
        }
        Ok(Some(lift(high).1))
    }

    /// Resonances that a blow on the tail excites: four of the wall, which bends like a free
    /// beam with shear after Timoshenko, and three of the air in the empty chamber. The
    /// pitch follows from the shape. Damping and the mix of wall and air are estimates.
    pub fn modes(&self) -> Result<Vec<Mode>, &'static str> {
        self.validate()?;
        let [length, inner, outer] =
            [self.mouth + self.tail, self.inner_radius, self.outer_radius].map(f64::from);
        let gyration = (inner * inner + outer * outer).sqrt() / 2.0;
        let sound = (f64::from(self.young) / f64::from(self.density)).sqrt();
        // A thin wall carries shear on about half of its section.
        let soft = 1.0 + f64::from(self.young) / (0.53 * f64::from(self.shear));
        let wall = [4.730_041, 7.853_205, 10.995_608, 14.137_165].map(|wave: f64| {
            let bend = wave * gyration / length;
            let frequency = wave * bend * sound / (2.0 * PI * length);
            (frequency / (1.0 + bend * bend * soft).sqrt(), 40.0, 1.0)
        });
        let chamber = f64::from(self.mouth - self.node) + 0.61 * inner;
        let air = [1.0, 3.0, 5.0].map(|odd| (odd * 343.0 / (4.0 * chamber), 30.0, 0.5));
        let audible = |&(frequency, ..): &(f64, f64, f64)| frequency < 20_000.0;
        let modes = wall.into_iter().chain(air).filter(audible);
        let modes: Vec<_> = modes
            .map(|(frequency, quality, gain): (f64, f64, f64)| Mode {
                frequency: frequency as f32,
                // Time to lose 60 dB, ln(1000) / π periods per unit of quality.
                decay: (2.198_806 * quality / frequency) as f32,
                gain: gain as f32,
            })
            .collect();
        if modes.iter().any(|m| !m.decay.is_finite()) {
            return Err("tube resonance is too low to represent its decay");
        }
        Ok(modes)
    }

    fn validate(&self) -> Result<(), &'static str> {
        let positive = [
            self.mouth,
            self.tail,
            self.inner_radius,
            self.outer_radius,
            self.density,
            self.contact,
            self.young,
            self.shear,
        ];
        let nonnegative = [self.counterweight, self.friction];
        if !positive.iter().all(|v| v.is_finite() && *v > 0.0)
            || !nonnegative.iter().all(|v| v.is_finite() && *v >= 0.0)
        {
            return Err("tube needs finite positive sizes and stiffness, and no negative values");
        }
        if !(self.outer_radius > self.inner_radius
            && self.node < self.mouth
            && self.node > -self.tail)
        {
            return Err("tube needs a wall, and a node between the tail and the mouth");
        }
        if !(-MAX_TILT <= self.dip && self.dip < self.rest && self.rest <= MAX_TILT) {
            return Err("tube needs a dip below its rest, both within 1.4 rad");
        }
        if !(0.0..=1.0).contains(&self.restitution) {
            return Err("restitution must lie between 0 and 1");
        }
        Ok(())
    }
}

/// Time step and gravity of [ShishiOdoshi::step_with]. The default is one frame at 30 fps.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct TubeStep {
    /// Duration of the whole step in seconds.
    pub dt: f32,
    /// Solver substeps within `dt`. The default takes about 1 ms each.
    pub substeps: u32,
    /// Gravity in m/s², straight down.
    pub gravity: f32,
}

impl Default for TubeStep {
    fn default() -> Self {
        Self {
            dt: 1.0 / 30.0,
            substeps: 32,
            gravity: 9.81,
        }
    }
}

/// One blow of the tube against a stop.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Strike {
    /// Time in s since the start of the simulation.
    pub time: f64,
    /// Whether the tail struck the stone. Otherwise the front met its stop.
    pub tail: bool,
    /// Speed of the end that struck, in m/s.
    pub speed: f32,
    /// Mass in kg that a point would need there to strike as hard.
    pub mass: f32,
}

impl Strike {
    /// Impulse and duration of the contact after Hertz. Fast blows are shorter, so they
    /// sound brighter as well as louder.
    pub fn blow(&self, tube: &Tube) -> Blow {
        let [mass, speed, stiffness] = [self.mass, self.speed, tube.contact].map(f64::from);
        // Depth where the contact has stored the kinetic energy, to the power 5/2.
        let dent = 1.25 * mass * speed * speed / stiffness;
        let depth = fifth_root(dent * dent);
        Blow {
            time: self.time,
            impulse: (mass * speed * (1.0 + f64::from(tube.restitution))) as f32,
            duration: (2.943_275 * depth / speed.max(1e-9)) as f32,
        }
    }
}

/// Newton iteration from above, which falls until rounding stops it.
fn fifth_root(x: f64) -> f64 {
    let mut root = x.max(1.0);
    loop {
        let square = root * root;
        let next = (4.0 * root + x / (square * square)) / 5.0;
        if next.is_nan() || next >= root {
            return root;
        }
        root = next;
    }
}

/// Everything but the blows that changes while a [ShishiOdoshi] runs, in SI units. See
/// [ShishiOdoshi::state].
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct TubeState {
    /// Tilt in rad. Positive angles raise the mouth.
    pub angle: f64,
    /// Angular velocity in rad/s.
    pub spin: f64,
    /// Water in the chamber in m³.
    pub volume: f64,
    /// Height of the water surface above the hinge in m.
    pub level: f64,
    /// Simulated time in s.
    pub time: f64,
    /// Water in m³ that has left over the lip since the start.
    pub poured: f64,
    /// Rate in m³/s at which water left over the lip at the end of the last step.
    pub outflow: f64,
}

/// A shishi-odoshi in motion.
///
/// ```
/// use symplect3d::audio::{audio_frame_count, ring};
/// use symplect3d::shishi_odoshi::{ShishiOdoshi, Tube, TubeStep};
///
/// let tube = Tube::BAMBOO;
/// let mut shishi = ShishiOdoshi::new(tube)?;
/// for _ in 0..300 {
///     // The spout pours 0.1 l/s. Once the mouth dips, the water falls past it.
///     let spout = |_, angle| if angle > 0.2 { 1e-4 } else { 0.0 };
///     shishi.step_with(TubeStep::default(), spout)?;
/// }
/// // With friction it tips after about 5.5 s, empties and knocks on its way back.
/// let knock = shishi.strikes().iter().find(|s| s.tail).unwrap();
/// assert!(knock.time > 7.0 && knock.time < 7.7, "{knock:?}");
///
/// // The same blows, as sound at 48 kHz.
/// let blows: Vec<_> = shishi.strikes().iter().map(|s| s.blow(&tube)).collect();
/// let samples = ring(&tube.modes()?, &blows, audio_frame_count(10.0)?)?;
/// assert_eq!(samples.len(), 480_000);
/// # Ok::<(), Box<dyn std::error::Error>>(())
/// ```
#[derive(Debug, Clone)]
pub struct ShishiOdoshi {
    tube: Tube,
    state: State,
    time: f64,
    poured: f64,
    outflow: f64,
    strikes: Vec<Strike>,
}

#[derive(Debug, Clone, Copy)]
struct State {
    angle: f64,
    spin: f64,
    volume: f64,
    /// Height of the surface above the hinge. The next solve starts from it.
    level: f64,
}

impl ShishiOdoshi {
    /// An empty tube with its tail on the stone. The tail must be the heavier end.
    pub fn new(tube: Tube) -> Result<Self, &'static str> {
        let body = Body::new(&tube, 1.0)?;
        let (sin, cos) = sin_cos(body.rest);
        Ok(Self {
            tube,
            state: State {
                angle: body.rest,
                spin: 0.0,
                volume: 0.0,
                level: body.floor(sin, cos),
            },
            time: 0.0,
            poured: 0.0,
            outflow: 0.0,
            strikes: Vec::new(),
        })
    }

    pub fn tube(&self) -> &Tube {
        &self.tube
    }

    /// Simulated time in s.
    pub fn time(&self) -> f64 {
        self.time
    }

    /// Tilt of the tube in rad. Positive angles raise the mouth.
    pub fn angle(&self) -> f32 {
        self.state.angle as f32
    }

    /// Angular velocity in rad/s.
    pub fn spin(&self) -> f32 {
        self.state.spin as f32
    }

    /// Water in the chamber in m³.
    pub fn volume(&self) -> f64 {
        self.state.volume
    }

    /// Height of the water surface above the hinge in m. Below the chamber if it is empty.
    pub fn water_level(&self) -> f32 {
        self.state.level as f32
    }

    /// Water in m³ that has left over the lip since the start.
    pub fn poured(&self) -> f64 {
        self.poured
    }

    /// Rate in m³/s at which water left over the lip at the end of the last step,
    /// including excess inflow when full. Zero before stepping or just after [Self::set].
    pub fn outflow(&self) -> f32 {
        self.outflow as f32
    }

    /// All blows since the start, in order.
    pub fn strikes(&self) -> &[Strike] {
        &self.strikes
    }

    /// Turns the tube to `angle` and fills it with `volume` m³ of water, all at rest.
    /// Clears the instantaneous outflow and keeps the time, total poured and strikes.
    pub fn set(&mut self, angle: f32, volume: f64) -> Result<(), &'static str> {
        let body = Body::new(&self.tube, 1.0)?;
        let angle = f64::from(angle);
        if !(body.dip..=body.rest).contains(&angle) || !(0.0..=body.capacity).contains(&volume) {
            return Err("angle or volume beyond the stops or the chamber");
        }
        let (sin, cos) = sin_cos(angle);
        self.state = State {
            angle,
            spin: 0.0,
            volume,
            level: body.settle(sin, cos, volume, 0.0).level,
        };
        self.outflow = 0.0;
        Ok(())
    }

    /// The state in full precision. Together with [Self::strikes] it is all that
    /// [Self::set_state] needs.
    pub fn state(&self) -> TubeState {
        let State {
            angle,
            spin,
            volume,
            level,
        } = self.state;
        TubeState {
            angle,
            spin,
            volume,
            level,
            time: self.time,
            poured: self.poured,
            outflow: self.outflow,
        }
    }

    /// Restores a state and the blows before it, so that a tube of the same shape resumes
    /// with the same bits. The tube itself is not part of the state.
    ///
    /// Rejects values that are not finite, an angle beyond the stops, water that does not
    /// fit the chamber or its level, negative time or amounts, and blows that are out of
    /// order, later than `time` or negative. The tube stays unchanged then.
    ///
    /// ```
    /// use symplect3d::shishi_odoshi::{ShishiOdoshi, Tube, TubeStep};
    ///
    /// let mut shishi = ShishiOdoshi::new(Tube::BAMBOO)?;
    /// shishi.step_with(TubeStep::default(), |_, _| 1e-3)?;
    ///
    /// let mut resumed = ShishiOdoshi::new(*shishi.tube())?;
    /// resumed.set_state(shishi.state(), shishi.strikes())?;
    /// assert_eq!(resumed.state_hash(), shishi.state_hash());
    /// # Ok::<(), &'static str>(())
    /// ```
    pub fn set_state(&mut self, state: TubeState, strikes: &[Strike]) -> Result<(), &'static str> {
        let body = Body::new(&self.tube, 1.0)?;
        let TubeState {
            angle,
            spin,
            volume,
            level,
            time,
            poured,
            outflow,
        } = state;
        // The same limit as in step_with, so that the getters stay finite.
        let finite = [angle, spin, level, outflow]
            .iter()
            .all(|&v| (v as f32).is_finite());
        if !finite || !volume.is_finite() || !time.is_finite() || !poured.is_finite() {
            return Err("tube state must be finite");
        }
        if !(body.dip..=body.rest).contains(&angle) || !(0.0..=body.capacity).contains(&volume) {
            return Err("angle or volume beyond the stops or the chamber");
        }
        if time < 0.0 || poured < 0.0 || outflow < 0.0 {
            return Err("tube time, poured water and outflow must be nonnegative");
        }
        let (sin, cos) = sin_cos(angle);
        let held = body.pool(sin, cos, level).volume;
        let top = (body.node * sin).max(body.mouth * sin) + body.radius * cos;
        if !(body.floor(sin, cos)..=top).contains(&level)
            || (held - volume).abs() > 1e-6 * body.capacity
        {
            return Err("water level does not match the angle and the volume");
        }
        // Blow times are summed per substep and can differ from `time` in the last digits.
        let slack = 1e-9 + 1e-12 * time;
        let mut last = 0.0;
        for s in strikes {
            // Both are false for NaN.
            let in_order = (last - slack..=time + slack).contains(&s.time);
            let sound = [s.speed, s.mass].iter().all(|v| v.is_finite() && *v >= 0.0);
            if !in_order || !sound {
                return Err("blows must be in order, not later than the state and not negative");
            }
            last = s.time;
        }
        self.state = State {
            angle,
            spin,
            volume,
            level,
        };
        (self.time, self.poured, self.outflow) = (time, poured, outflow);
        self.strikes = strikes.to_vec();
        Ok(())
    }

    /// FNV-1a hash of the raw state bits and all blows, for reproducibility checks.
    pub fn state_hash(&self) -> u64 {
        let State {
            angle,
            spin,
            volume,
            level,
        } = self.state;
        let blows = self.strikes.iter().flat_map(|s| {
            let kind = f64::from(u8::from(s.tail));
            [s.time, kind, f64::from(s.speed), f64::from(s.mass)]
        });
        let words = [
            angle,
            spin,
            volume,
            level,
            self.time,
            self.poured,
            self.outflow,
        ];
        words
            .into_iter()
            .chain(blows)
            .flat_map(|v| v.to_bits().to_le_bytes())
            .fold(0xcbf2_9ce4_8422_2325, |hash, byte| {
                (hash ^ u64::from(byte)).wrapping_mul(0x100_0000_01b3)
            })
    }

    /// Advances the tube and its water by `step.dt`.
    ///
    /// `inflow` takes the time in s and the tilt in rad and returns the water that lands in
    /// the mouth in m³/s. It is called once per substep. The stream should miss a mouth that
    /// has dipped. It enters gently, so its own push on the tube is ignored.
    ///
    /// The state stays unchanged on invalid input, non-finite output or too many impacts
    /// to resolve in 64 intervals per substep. Increase `substeps` for fast motion.
    pub fn step_with<F>(&mut self, step: TubeStep, inflow: F) -> Result<(), &'static str>
    where
        F: Fn(f64, f32) -> f32,
    {
        if !step.dt.is_finite() || step.dt < 0.0 || step.substeps == 0 {
            return Err("dt must be finite and nonnegative, with one or more substeps");
        }
        if !step.gravity.is_finite() || step.gravity <= 0.0 {
            return Err("gravity must be finite and positive");
        }
        if step.dt == 0.0 {
            return Ok(());
        }
        let body = Body::new(&self.tube, f64::from(step.gravity))?;
        let (mut state, mut poured, mut strikes) = (self.state, self.poured, Vec::new());
        let substep = f64::from(step.dt) / f64::from(step.substeps);
        let mut held = body.held_volume(state);
        let mut flow = 0.0;
        for i in 0..step.substeps {
            let begin = self.time + substep * f64::from(i);
            flow = f64::from(inflow(begin, state.angle as f32));
            if !flow.is_finite() || flow < 0.0 {
                return Err("inflow must be finite and nonnegative");
            }
            // Still sample the spout and add the water in exactly the same order.
            let filled = state.volume + flow * substep;
            if filled < held {
                state.volume = filled;
                continue;
            }
            held = 0.0;
            let mut left = substep;
            for _ in 0..64 {
                let (end, used, hit) = body.advance(state, flow, left, substep);
                // Use the same rounding as the volume update when nothing spills.
                poured += (state.volume + flow * used - end.volume).max(0.0);
                state = end;
                strikes.extend(hit.map(|hit| Strike {
                    time: begin + (substep - left) + used,
                    ..hit
                }));
                left -= used;
                if left <= 0.0 {
                    break;
                }
            }
            if left > 0.0 {
                return Err("too many impacts in one substep, increase substeps");
            }
        }
        let (sin, cos) = sin_cos(state.angle);
        state.level = body.settle(sin, cos, state.volume, state.level).level;
        let mut outflow = body.spill(sin, cos, state.level);
        if state.volume == body.capacity {
            outflow = outflow.max(flow);
        }
        if !state.volume.is_finite()
            || !poured.is_finite()
            || ![state.angle, state.spin, state.level, outflow]
                .iter()
                .all(|&v| (v as f32).is_finite())
            || strikes
                .iter()
                .any(|s| !s.speed.is_finite() || !s.mass.is_finite())
        {
            return Err("non-finite tube update");
        }
        self.state = state;
        self.time += f64::from(step.dt);
        self.poured = poured;
        self.outflow = outflow;
        self.strikes.append(&mut strikes);
        Ok(())
    }
}

/// Water below a level surface, with integrals over the volume divided by the density.
#[derive(Debug, Clone, Copy, Default)]
struct Pool {
    level: f64,
    volume: f64,
    /// Integrals of the position along and across the tube.
    along: f64,
    across: f64,
    /// Integral of the squared distance from the hinge.
    spread: f64,
    /// Integrals over the surface, seen across the tube: 1, the horizontal distance x from
    /// the hinge, the squared distance q, and x q.
    surface: [f64; 4],
}

impl Pool {
    /// Moment of the weight about the hinge in kg·m, positive if it lowers the mouth.
    fn pull(&self, sin: f64, cos: f64) -> f64 {
        WATER * (self.along * cos - self.across * sin)
    }
}

/// The tube reduced to the numbers of the equation of motion.
struct Body {
    /// Moment of inertia about the hinge in kg·m² and surplus moment of the tail in kg·m.
    inertia: f64,
    moment: f64,
    gravity: f64,
    node: f64,
    mouth: f64,
    tail: f64,
    radius: f64,
    capacity: f64,
    rest: f64,
    dip: f64,
    restitution: f64,
    friction: f64,
}

struct Rates {
    spin: f64,
    volume: f64,
    inertia: f64,
    level: f64,
}

impl Body {
    fn new(tube: &Tube, gravity: f64) -> Result<Self, &'static str> {
        tube.validate()?;
        let [mouth, tail, node, radius, outer, extra] = [
            tube.mouth,
            tube.tail,
            tube.node,
            tube.inner_radius,
            tube.outer_radius,
            tube.counterweight,
        ]
        .map(f64::from);
        let wall = f64::from(tube.density) * PI * (outer * outer - radius * radius);
        let moment = wall * (tail * tail - mouth * mouth) / 2.0 + extra * tail;
        if moment <= 0.0 {
            return Err("the empty tube must be heavier behind the hinge");
        }
        let cubes = mouth * mouth * mouth + tail * tail * tail;
        let across = (mouth + tail) * (outer * outer + radius * radius) / 4.0;
        Ok(Self {
            inertia: wall * (cubes / 3.0 + across) + extra * tail * tail,
            moment,
            gravity,
            node,
            mouth,
            tail,
            radius,
            capacity: PI * radius * radius * (mouth - node),
            rest: f64::from(tube.rest),
            dip: f64::from(tube.dip),
            restitution: f64::from(tube.restitution),
            friction: f64::from(tube.friction),
        })
    }

    /// Height of the lowest point of the chamber above the hinge.
    fn floor(&self, sin: f64, cos: f64) -> f64 {
        (self.node * sin).min(self.mouth * sin) - self.radius * cos
    }

    /// Height of the lower lip above the hinge.
    fn lip(&self, sin: f64, cos: f64) -> f64 {
        self.mouth * sin - self.radius * cos
    }

    /// A conservative volume below which the tube can neither tip nor spill during filling.
    /// The surface at the start of a step has already been solved for the current volume.
    fn held_volume(&self, y: State) -> f64 {
        if y.angle != self.rest || y.spin != 0.0 || self.rest <= 0.0 {
            return 0.0;
        }
        let (sin, cos) = sin_cos(self.rest);
        let lip = self.lip(sin, cos);
        if y.level >= lip {
            return 0.0;
        }
        // Even if every added drop acted at the lower lip (the longest forward arm),
        // the tail would stay down until the new water used up this much moment.
        let pool = self.pool(sin, cos, y.level);
        let margin = self.moment * cos - pool.pull(sin, cos);
        let arm = self.mouth * cos + self.radius * sin;
        let held = y.volume.min(pool.volume) + margin / (WATER * arm);
        held.min(self.pool(sin, cos, lip).volume)
    }

    /// Integrates the water below `level`. Sections that are full or dry are exact.
    fn pool(&self, sin: f64, cos: f64, level: f64) -> Pool {
        let r = self.radius;
        // The surface lies at `top - slope * s` across the tube, for s along it.
        let top = level / cos;
        let slope = if sin.abs() < 1e-200 {
            1e-200
        } else {
            sin / cos
        };
        let (full, dry) = ((top - r) / slope, (top + r) / slope);
        let clip = |s: f64| s.clamp(self.node, self.mouth);
        let (from, to, partly) = if slope > 0.0 {
            (self.node, clip(full), (clip(full), clip(dry)))
        } else {
            (clip(full), self.mouth, (clip(dry), clip(full)))
        };
        let area = PI * r * r;
        let mut pool = Pool {
            level,
            volume: area * (to - from),
            along: area * (to * to - from * from) / 2.0,
            across: 0.0,
            spread: area * ((to * to * to - from * from * from) / 3.0 + r * r / 4.0 * (to - from)),
            surface: [0.0; 4],
        };
        let length = partly.1 - partly.0;
        if length <= 0.0 {
            return pool;
        }
        for [place, weight] in STATIONS {
            // Stations crowd at both ends, where the width of the surface grows like a root.
            let s = partly.0 + length * (place * place * (3.0 - 2.0 * place));
            let w = length * weight * 6.0 * place * (1.0 - place);
            let u = ((top - slope * s) / r).clamp(-1.0, 1.0);
            let half = (1.0 - u * u).sqrt();
            let turn = arcsin(u, half);
            // Close to the bottom, cancellation can leave a negative last bit.
            let wet = r * r * (turn + u * half + PI / 2.0).max(0.0);
            let second = ((turn - u * half * (1.0 - 2.0 * u * u)) / 4.0 + PI / 8.0).max(0.0);
            pool.volume += w * wet;
            pool.along += w * wet * s;
            pool.across -= w * r * r * r * half * half * half * (2.0 / 3.0);
            pool.spread += w * (wet * s * s + r * r * r * r * second);
            let n = u * r;
            let (x, q) = (s * cos - n * sin, s * s + n * n);
            let width = w * 2.0 * r * half;
            for (sum, value) in pool.surface.iter_mut().zip([1.0, x, q, x * q]) {
                *sum += width * value;
            }
        }
        pool
    }

    /// Finds the level of a given volume by Newton's method within a shrinking bracket.
    fn settle(&self, sin: f64, cos: f64, volume: f64, guess: f64) -> Pool {
        let mut low = self.floor(sin, cos);
        let mut high = (self.node * sin).max(self.mouth * sin) + self.radius * cos;
        if volume <= 0.0 {
            return Pool {
                level: low,
                ..Pool::default()
            };
        }
        if volume >= self.capacity {
            return self.pool(sin, cos, high);
        }
        let inside = |level: f64, low: f64, high: f64| {
            if level > low && level < high {
                level
            } else {
                0.5 * (low + high)
            }
        };
        let mut pool = self.pool(sin, cos, inside(guess, low, high));
        for _ in 0..80 {
            let excess = pool.volume - volume;
            if excess.abs() <= 1e-12 * volume + 1e-18 {
                break;
            }
            if excess > 0.0 {
                high = pool.level;
            } else {
                low = pool.level;
            }
            let next = pool.level - excess * cos / pool.surface[0];
            pool = self.pool(sin, cos, inside(next, low, high));
        }
        pool
    }

    /// Rate at which water flows over the lip in m³/s.
    fn spill(&self, sin: f64, cos: f64, level: f64) -> f64 {
        let head = level - self.lip(sin, cos);
        if head <= 0.0 {
            return 0.0;
        }
        let u = (head / (self.radius * cos) - 1.0).min(1.0);
        let half = (1.0 - u * u).sqrt();
        let area = self.radius * self.radius * (arcsin(u, half) + u * half + PI / 2.0).max(0.0);
        LIP_FLOW * area * (self.gravity * head).sqrt()
    }

    /// Lagrange's equation for a tube whose water keeps a level surface and otherwise moves
    /// along with it. Water that lands is at rest, and water that leaves takes the speed of
    /// the lip with it.
    fn rates(&self, y: &State, flow: f64) -> Rates {
        let (sin, cos) = sin_cos(y.angle);
        let pool = self.settle(sin, cos, y.volume, y.level);
        let out = self.spill(sin, cos, pool.level);
        let [width, x, q, xq] = pool.surface;
        let (near, shift) = if width > 0.0 {
            // Mean squared distance of the surface, and how the inertia grows with the tilt.
            (q / width, WATER * (x / width * q - xq) / cos)
        } else {
            (0.0, 0.0)
        };
        let lip = self.mouth * self.mouth + self.radius * self.radius;
        let carried = WATER * (near * flow + (lip - near) * out);
        let inertia = self.inertia + WATER * pool.spread;
        let torque = self.gravity * (self.moment * cos - pool.pull(sin, cos))
            - y.spin * (carried + 0.5 * shift * y.spin);
        let push = if y.spin > 0.0 {
            torque - self.friction
        } else if y.spin < 0.0 {
            torque + self.friction
        } else {
            // Dry friction holds a tube at rest.
            torque - torque.clamp(-self.friction, self.friction)
        };
        Rates {
            spin: push / inertia,
            volume: flow - out,
            inertia,
            level: pool.level,
        }
    }

    /// One step of the midpoint rule.
    fn midpoint(&self, y: State, start: &Rates, flow: f64, time: f64) -> (State, Rates) {
        let half = 0.5 * time;
        let middle = State {
            angle: (y.angle + half * y.spin).clamp(self.dip, self.rest),
            spin: y.spin + half * start.spin,
            volume: (y.volume + half * start.volume).clamp(0.0, self.capacity),
            level: start.level,
        };
        let rates = self.rates(&middle, flow);
        let end = State {
            angle: y.angle + time * middle.spin,
            spin: y.spin + time * rates.spin,
            volume: (y.volume + time * rates.volume).clamp(0.0, self.capacity),
            level: rates.level,
        };
        (end, rates)
    }

    /// Advances by `time` or up to the next blow. Returns the time used and the blow.
    fn advance(
        &self,
        mut y: State,
        flow: f64,
        time: f64,
        substep: f64,
    ) -> (State, f64, Option<Strike>) {
        let start = self.rates(&y, flow);
        y.level = start.level;
        let on_stone = y.angle >= self.rest && start.spin >= 0.0;
        let on_stop = y.angle <= self.dip && start.spin <= 0.0;
        if y.spin == 0.0 && (on_stone || on_stop) {
            let still = Rates { spin: 0.0, ..start };
            let (mut end, _) = self.midpoint(y, &still, flow, time);
            (end.angle, end.spin) = (y.angle, 0.0);
            return (end, time, None);
        }
        let (mut end, rates) = self.midpoint(y, &start, flow, time);
        if end.spin * y.spin < 0.0 && self.friction > 0.0 {
            // Friction stops the tube. The next substep decides whether it starts again.
            end.spin = 0.0;
        }
        let tail = end.angle > self.rest;
        if !tail && end.angle >= self.dip {
            return (end, time, None);
        }

        // Solve for the moment of the blow with constant acceleration, then repeat the step.
        let (stop, sign, arm) = if tail {
            (self.rest, 1.0, self.tail)
        } else {
            (self.dip, -1.0, self.mouth)
        };
        let gap = stop - y.angle;
        let root = (y.spin * y.spin + 2.0 * rates.spin * gap).max(0.0).sqrt() * sign;
        let used = if y.spin * sign > 0.0 {
            2.0 * gap / (y.spin + root)
        } else {
            (root - y.spin) / rates.spin
        };
        let used = if used.is_finite() {
            used.clamp(0.0, time)
        } else {
            time
        };
        let (mut end, rates) = self.midpoint(y, &start, flow, used);
        let speed = end.spin * sign;
        end.angle = stop;
        end.spin *= -self.restitution;
        // A bounce that ends within a substep is not worth following.
        let press = rates.spin * sign;
        if speed <= 0.0 || 2.0 * self.restitution * speed <= press * substep {
            end.spin = 0.0;
        }
        let strike = (speed > 0.0).then_some(Strike {
            time: 0.0,
            tail,
            speed: (speed * arm) as f32,
            mass: (rates.inertia / (arm * arm)) as f32,
        });
        (end, used, strike)
    }
}

/// Arcsine of `u`, given its cosine, from three half-angle steps and the series of the
/// arctangent. The error is below 1e-15.
fn arcsin(u: f64, cos: f64) -> f64 {
    let mut t = u / (1.0 + cos);
    for _ in 0..3 {
        t /= 1.0 + (1.0 + t * t).sqrt();
    }
    let z = t * t;
    let mut series = 0.0;
    for odd in [15.0, 13.0, 11.0, 9.0, 7.0, 5.0, 3.0, 1.0] {
        series = 1.0 / odd - z * series;
    }
    16.0 * t * series
}

/// Places in 0..1 and weights of four Gauss-Legendre rules with four points each.
const STATIONS: [[f64; 2]; 16] = {
    const RULE: [[f64; 2]; 4] = [
        [-0.861_136_311_594_052_6, 0.347_854_845_137_453_8],
        [-0.339_981_043_584_856_3, 0.652_145_154_862_546_1],
        [0.339_981_043_584_856_3, 0.652_145_154_862_546_1],
        [0.861_136_311_594_052_6, 0.347_854_845_137_453_8],
    ];
    let mut stations = [[0.0; 2]; 16];
    let mut i = 0;
    while i < 16 {
        let [place, weight] = RULE[i % 4];
        stations[i] = [((i / 4) as f64 + 0.5 + 0.5 * place) / 4.0, weight / 8.0];
        i += 1;
    }
    stations
};

#[cfg(test)]
mod tests {
    use super::*;

    const LITER: f64 = 1e-3;

    fn body(tube: &Tube) -> Body {
        Body::new(tube, 9.81).unwrap()
    }

    /// Kinetic and potential energy of the tube and its water in J.
    fn energy(body: &Body, y: &State) -> f64 {
        let (sin, cos) = sin_cos(y.angle);
        let pool = body.settle(sin, cos, y.volume, y.level);
        let height = WATER * (pool.along * sin + pool.across * cos) - body.moment * sin;
        0.5 * (body.inertia + WATER * pool.spread) * y.spin * y.spin + body.gravity * height
    }

    /// Runs under a steady stream that misses the mouth once it has dipped.
    fn run(tube: Tube, flow: f32, seconds: u32, substeps: u32) -> ShishiOdoshi {
        let mut shishi = ShishiOdoshi::new(tube).unwrap();
        let step = TubeStep {
            substeps,
            ..TubeStep::default()
        };
        for _ in 0..seconds * 30 {
            let spout = |_, angle| if angle > 0.2 { flow } else { 0.0 };
            shishi.step_with(step, spout).unwrap();
        }
        shishi
    }

    #[test]
    fn the_arcsine_matches_the_math_library() {
        for i in -1000..=1000 {
            let u = f64::from(i) * 1e-3;
            let actual = arcsin(u, (1.0 - u * u).sqrt());
            assert!((actual - u.asin()).abs() < 1e-15, "{u}");
        }
    }

    #[test]
    fn barely_wet_sections_cannot_pull_water_back_over_the_lip() {
        let body = body(&Tube {
            inner_radius: 1.0,
            outer_radius: 1.1,
            ..Tube::BAMBOO
        });
        for k in 30..=52 {
            let level = -1.0 + 2.0_f64.powi(-k);
            let pool = body.pool(0.0, 1.0, level);
            assert!(pool.volume >= 0.0 && pool.spread >= 0.0, "{pool:?}");
            assert!(body.spill(0.0, 1.0, level) >= 0.0);
        }
    }

    #[test]
    fn pools_match_a_count_of_small_cubes_and_the_level_inverts_the_volume() {
        let body = body(&Tube::BAMBOO);
        for (angle, fill) in [
            (0.42, 0.2),
            (0.42, 0.7),
            (0.05, 0.4),
            (0.0, 0.5),
            (-1e-9, 0.5),
            (-0.3, 0.3),
            (-0.5, 0.05),
            (1.2, 0.6),
        ] {
            let (sin, cos) = sin_cos(angle);
            let low = body.floor(sin, cos);
            let high = (body.node * sin).max(body.mouth * sin) + body.radius * cos;
            let pool = body.pool(sin, cos, low + fill * (high - low));

            // Rows across the tube, whose water-filled length and width are exact.
            let (rows, columns) = (400, 400);
            let mut sums = [0.0; 4];
            for i in 0..rows {
                let n = body.radius * (2.0 * (f64::from(i) + 0.5) / f64::from(rows) - 1.0);
                let width = 2.0 * (body.radius * body.radius - n * n).sqrt();
                for j in 0..columns {
                    let share = (f64::from(j) + 0.5) / f64::from(columns);
                    let s = body.node + share * (body.mouth - body.node);
                    if s * sin + n * cos <= pool.level {
                        for (sum, v) in sums.iter_mut().zip([1.0, s, n, s * s + n * n]) {
                            *sum += width * v;
                        }
                    }
                }
            }
            let cell =
                2.0 * body.radius / f64::from(rows) * (body.mouth - body.node) / f64::from(columns);
            let actual = [pool.volume, pool.along, pool.across, pool.spread];
            let scale = [1.0, body.mouth, body.radius, body.mouth * body.mouth]
                .map(|s| s * body.capacity * 3e-3);
            for ((actual, sum), scale) in actual.into_iter().zip(sums).zip(scale) {
                let expected = sum * cell;
                assert!(
                    (actual - expected).abs() < scale,
                    "{angle} {fill}: {actual} {expected}"
                );
            }
            let settled = body.settle(sin, cos, pool.volume, 0.0);
            assert!((settled.level - pool.level).abs() < 1e-9, "{angle} {fill}");
        }
        // Half a level tube has a closed form.
        let half = body.pool(0.0, 1.0, 0.0);
        let r = body.radius;
        assert!((half.volume - body.capacity / 2.0).abs() < 1e-12 * body.capacity);
        let centroid = -4.0 * r / (3.0 * PI);
        assert!((half.across / half.volume - centroid).abs() < 1e-9);
    }

    #[test]
    fn sloshing_water_conserves_energy_and_the_dry_tube_falls_as_fast_as_theory() {
        // Released at rest, the heavier tail falls while the water runs back to the node. It
        // never reaches the lip, and there is no friction.
        let tube = Tube {
            node: -0.3,
            mouth: 0.4,
            density: 150.0,
            rest: 1.4,
            friction: 0.0,
            ..Tube::BAMBOO
        };
        let body = body(&tube);
        let volume = 1.2 * LITER;
        let mut y = State {
            angle: 0.15,
            spin: 0.0,
            volume,
            level: 0.0,
        };
        let start = energy(&body, &y);
        let inertia = |y: &State| body.rates(y, 0.0).inertia;
        let before = inertia(&y);
        while y.angle < 1.2 {
            let rates = body.rates(&y, 0.0);
            y = body.midpoint(y, &rates, 0.0, 1e-3).0;
            assert_eq!(y.volume, volume, "the test must not spill");
            let motion = 0.5 * inertia(&y) * y.spin * y.spin;
            let drift = energy(&body, &y) - start;
            assert!(
                drift.abs() < 2e-4 * motion + 1e-6,
                "{y:?}: {drift} of {motion}"
            );
        }
        // The water that moved changed the inertia, so the test covers that term too.
        assert!(
            (inertia(&y) / before - 1.0).abs() > 0.05,
            "{before} {}",
            inertia(&y)
        );

        // The dry tube falls from its dip onto the stone.
        let tube = Tube {
            friction: 0.0,
            ..Tube::BAMBOO
        };
        let body = Body::new(&tube, 9.81).unwrap();
        let mut shishi = ShishiOdoshi::new(tube).unwrap();
        shishi.set(tube.dip, 0.0).unwrap();
        for _ in 0..90 {
            shishi.step_with(TubeStep::default(), |_, _| 0.0).unwrap();
        }
        let rise = sin_cos(body.rest).0 - sin_cos(body.dip).0;
        let speed = (2.0 * 9.81 * body.moment * rise / body.inertia).sqrt() * body.tail;
        let first = shishi.strikes()[0];
        assert!(first.tail);
        assert!(
            (f64::from(first.speed) / speed - 1.0).abs() < 1e-4,
            "{first:?} {speed}"
        );
        // Each bounce returns the same share of the speed until the tube rests.
        for pair in shishi.strikes().windows(2) {
            let share = pair[1].speed / pair[0].speed;
            assert!((share - tube.restitution).abs() < 0.01, "{share}");
        }
        assert!(shishi.strikes().len() >= 3);
        assert_eq!((shishi.angle(), shishi.spin()), (tube.rest, 0.0));
    }

    #[test]
    fn the_tube_tips_at_its_tipping_volume_and_keeps_a_steady_beat() {
        let tube = Tube {
            friction: 0.0,
            ..Tube::BAMBOO
        };
        let tipping = tube.tipping_volume().unwrap().unwrap();
        assert!(tipping > 0.5 * LITER && tipping < 0.6 * LITER, "{tipping}");
        let flow = 0.1e-3;
        let shishi = run(tube, flow, 60, 32);

        // The tube is still up to the moment it holds that much water.
        let mut still = ShishiOdoshi::new(tube).unwrap();
        let wait = tipping / f64::from(flow);
        while still.angle() == tube.rest {
            still.step_with(TubeStep::default(), |_, _| flow).unwrap();
        }
        assert!(
            (still.time() - wait).abs() < 0.04,
            "{} {wait}",
            still.time()
        );

        // Main blows on the stone, without the bounces after them.
        let mut knocks: Vec<Strike> = Vec::new();
        for s in shishi.strikes().iter().filter(|s| s.tail) {
            if knocks.last().is_none_or(|k| s.time - k.time > 1.0) {
                knocks.push(*s);
            }
        }
        assert!(knocks.len() >= 5, "{}", knocks.len());
        let beats: Vec<f64> = knocks.windows(2).map(|k| k[1].time - k[0].time).collect();
        for beat in &beats {
            assert!((beat - beats[0]).abs() < 0.01, "{beats:?}");
            // Filling takes most of it, then the tube dips, empties and returns.
            assert!(*beat > wait - 0.5 && *beat < wait + 3.0, "{beat} {wait}");
        }

        // No water is lost: what landed is in the tube or has run over the lip.
        let mut landed = 0.0;
        let mut check = ShishiOdoshi::new(tube).unwrap();
        for _ in 0..900 {
            let step = TubeStep::default();
            let substep = f64::from(step.dt) / f64::from(step.substeps);
            let sum = std::cell::Cell::new(0.0);
            check
                .step_with(step, |_, angle| {
                    let flow = if angle > 0.2 { flow } else { 0.0 };
                    sum.set(sum.get() + f64::from(flow) * substep);
                    flow
                })
                .unwrap();
            landed += sum.get();
            // The reported level belongs to the end of the step.
            let (sin, cos) = sin_cos(check.state.angle);
            let below = body(&tube).pool(sin, cos, check.state.level).volume;
            assert!((below - check.volume()).abs() < 1e-9 * LITER, "{below}");
        }
        let found = check.volume() + check.poured();
        assert!((found / landed - 1.0).abs() < 1e-9, "{found} {landed}");
        assert!(check.poured() > tipping);
    }

    #[test]
    fn finer_steps_hardly_move_the_blows() {
        let coarse = run(Tube::BAMBOO, 0.1e-3, 16, 32);
        let fine = run(Tube::BAMBOO, 0.1e-3, 16, 256);
        let main = |s: &ShishiOdoshi| -> Vec<Strike> {
            s.strikes()
                .iter()
                .copied()
                .filter(|s| s.speed > 0.2)
                .collect()
        };
        let (coarse, fine) = (main(&coarse), main(&fine));
        assert_eq!(coarse.len(), fine.len());
        assert!(coarse.len() >= 4);
        for (a, b) in coarse.iter().zip(&fine) {
            assert!((a.time - b.time).abs() < 5e-3, "{a:?} {b:?}");
            assert!((a.speed / b.speed - 1.0).abs() < 0.01, "{a:?} {b:?}");
        }
    }

    #[test]
    fn a_busy_substep_accounts_for_every_drop_or_rolls_back() {
        let tube = Tube {
            restitution: 1.0,
            friction: 0.0,
            ..Tube::BAMBOO
        };
        let mut shishi = ShishiOdoshi::new(tube).unwrap();
        shishi.set(tube.dip, 0.0).unwrap();
        for _ in 0..9 {
            shishi.step_with(TubeStep::default(), |_, _| 0.0).unwrap();
        }
        // Keep the speed of the falling tail but reduce gravity. The tube now crosses
        // between the stops many times without being pressed against either of them.
        let step = TubeStep {
            dt: 2.0,
            substeps: 1,
            gravity: 0.01,
        };
        let before = shishi.state_hash();
        assert!(shishi
            .step_with(TubeStep { dt: 100.0, ..step }, |_, _| 0.0)
            .is_err());
        assert_eq!(shishi.state_hash(), before);
        let flow = 1e-5;
        shishi.step_with(step, |_, _| flow).unwrap();
        assert!(shishi.strikes().len() > 4);
        assert!(shishi.strikes().windows(2).all(|s| s[0].time < s[1].time));
        assert!(shishi.strikes().last().unwrap().time <= shishi.time());
        let landed = f64::from(flow) * f64::from(step.dt);
        assert!((shishi.volume() + shishi.poured() - landed).abs() < 1e-18);
    }

    #[test]
    fn a_filling_tube_stays_dry_outside_until_the_lip_is_reached() {
        let step = TubeStep::default();
        let mut shishi = ShishiOdoshi::new(Tube::BAMBOO).unwrap();
        let calls = std::cell::Cell::new(0);
        let mut expected = 0.0;
        for _ in 0..150 {
            shishi
                .step_with(step, |_, _| {
                    calls.set(calls.get() + 1);
                    if calls.get() % 2 == 0 {
                        2e-4
                    } else {
                        0.0
                    }
                })
                .unwrap();
            for _ in 0..step.substeps / 2 {
                expected += f64::from(2e-4_f32) * (f64::from(step.dt) / f64::from(step.substeps));
            }
            assert_eq!(shishi.volume(), expected);
            assert_eq!(shishi.angle(), Tube::BAMBOO.rest);
            assert_eq!((shishi.outflow(), shishi.poured()), (0.0, 0.0));
        }
        assert_eq!(calls.get(), 150 * step.substeps);
        // A saturated chamber must pass on the excess. Resetting it must clear the jet.
        shishi.step_with(step, |_, _| 1.0).unwrap();
        assert_eq!(shishi.outflow(), 1.0);
        let poured = shishi.poured();
        assert!((poured + shishi.volume() - expected - f64::from(step.dt)).abs() < 1e-15);
        shishi.set(Tube::BAMBOO.rest, 0.0).unwrap();
        assert_eq!((shishi.outflow(), shishi.poured()), (0.0, poured));
    }

    #[test]
    fn a_heavy_tail_overflows_for_ever_and_friction_holds_the_tube_back() {
        let heavy = Tube {
            counterweight: 1.0,
            ..Tube::BAMBOO
        };
        let flow = 0.2e-3;
        let shishi = run(heavy, flow, 20, 32);
        assert!(shishi.strikes().is_empty());
        assert_eq!(shishi.angle(), heavy.rest);
        // As much runs over the lip as lands.
        assert!((shishi.outflow() / flow - 1.0).abs() < 1e-3);

        // Dry friction delays the tipping by the water that overcomes it.
        let free = Tube {
            friction: 0.0,
            ..Tube::BAMBOO
        };
        let sticky = Tube {
            friction: 0.1,
            ..Tube::BAMBOO
        };
        let volume = free.tipping_volume().unwrap().unwrap() * 1.02;
        for (tube, moves) in [(free, true), (sticky, false)] {
            let mut shishi = ShishiOdoshi::new(tube).unwrap();
            shishi.set(tube.rest, volume).unwrap();
            shishi.step_with(TubeStep::default(), |_, _| 0.0).unwrap();
            assert_eq!(shishi.angle() < tube.rest, moves, "{}", tube.friction);
        }
    }

    #[test]
    fn contacts_last_as_long_as_an_integrated_hertz_impact() {
        let tube = Tube::BAMBOO;
        for (speed, mass) in [(0.05, 0.3), (0.7, 0.35), (3.0, 1.0)] {
            let strike = Strike {
                time: 1.0,
                tail: true,
                speed,
                mass,
            };
            let blow = strike.blow(&tube);
            let (mut dent, mut velocity, mut time) = (0.0_f64, f64::from(speed), 0.0);
            let dt = f64::from(blow.duration) * 1e-5;
            loop {
                let force = f64::from(tube.contact) * dent * dent.sqrt();
                velocity -= force / f64::from(mass) * dt;
                dent += velocity * dt;
                time += dt;
                if dent <= 0.0 {
                    break;
                }
            }
            assert!(
                (time / f64::from(blow.duration) - 1.0).abs() < 1e-3,
                "{speed}"
            );
            assert_eq!(blow.time, 1.0);
            assert!((blow.impulse / (mass * speed * 1.25) - 1.0).abs() < 1e-6);
        }
        // Longer tubes sound lower, and thin walls bend like an ideal beam.
        let low = Tube {
            mouth: 0.68,
            tail: 0.72,
            node: -0.04,
            ..tube
        };
        let pitch = |t: &Tube| {
            t.modes()
                .unwrap()
                .iter()
                .map(|m| m.frequency)
                .collect::<Vec<_>>()
        };
        assert_eq!(pitch(&tube).len(), 7);
        assert!(pitch(&low)
            .iter()
            .zip(pitch(&tube))
            .all(|(l, t)| *l < 0.6 * t));
        let rod = Tube {
            mouth: 5.0,
            tail: 5.0,
            ..tube
        };
        // f = 3.5608 / L² * sqrt(E I / m), with the radius of gyration for I / m.
        let gyration = (0.028_f64.powi(2) + 0.035_f64.powi(2)).sqrt() / 2.0;
        let expected = 3.5608 / 100.0 * (15e9_f64 / 750.0).sqrt() * gyration;
        assert!((f64::from(pitch(&rod)[0]) / expected - 1.0).abs() < 0.01);
    }

    #[test]
    fn invalid_input_is_rejected_and_leaves_the_state_unchanged() {
        let tube = Tube::BAMBOO;
        let slow = Tube {
            young: f32::MIN_POSITIVE,
            density: f32::MAX,
            ..tube
        };
        assert!(slow.modes().is_err());
        for bad in [
            Tube { mouth: 0.0, ..tube },
            Tube {
                inner_radius: 0.04,
                ..tube
            },
            Tube { node: 0.4, ..tube },
            Tube { dip: 0.5, ..tube },
            Tube { rest: 1.6, ..tube },
            Tube {
                restitution: 1.1,
                ..tube
            },
            Tube {
                density: f32::NAN,
                ..tube
            },
            // Nothing pulls the tail back onto the stone.
            Tube {
                tail: 0.2,
                counterweight: 0.0,
                ..tube
            },
        ] {
            assert!(ShishiOdoshi::new(bad).is_err(), "{bad:?}");
            assert!(bad.tipping_volume().is_err(), "{bad:?}");
        }
        let mut shishi = run(tube, 0.1e-3, 5, 32);
        let before = shishi.state_hash();
        let step = TubeStep::default();
        for bad in [
            TubeStep {
                dt: f32::NAN,
                ..step
            },
            TubeStep { dt: -1.0, ..step },
            TubeStep {
                substeps: 0,
                ..step
            },
            TubeStep {
                gravity: 0.0,
                ..step
            },
        ] {
            assert!(shishi.step_with(bad, |_, _| 0.0).is_err(), "{bad:?}");
        }
        for flow in [-1.0, f32::NAN, f32::INFINITY] {
            let late = |time, _| if time > 5.01 { flow } else { 0.0 };
            assert!(shishi.step_with(step, late).is_err());
        }
        assert!(shishi.set(0.6, 0.0).is_err());
        assert!(shishi.set(0.0, 1.0).is_err());
        assert_eq!(shishi.state_hash(), before);
        shishi
            .step_with(TubeStep { dt: 0.0, ..step }, |_, _| 1.0)
            .unwrap();
        assert_eq!(shishi.state_hash(), before);
        // A torrent fills the tube to the brim and no further.
        shishi.step_with(step, |_, _| 1e3).unwrap();
        assert!(shishi.volume() <= body(&tube).capacity);
    }
}
