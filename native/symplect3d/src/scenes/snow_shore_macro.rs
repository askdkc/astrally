//! Built-in Scene 2: snow_shore_macro
//!
//! Snow-dusted shoreline with weathered coastal boulders, wet reflective sand,
//! breaking shoreline surf with lacy foam, and distant atmospheric snow peaks.

use std::cell::RefCell;
use std::sync::atomic::{AtomicU32, Ordering::Relaxed};
use std::sync::{LazyLock, OnceLock};

use glam::{Vec2, Vec3, Vec4};

use crate::camera::Camera;
use crate::field::{WaveField, WaveFrame};
use crate::material::{snow_material, wet_sand_material, LightingRig, Material};
use crate::math::{any, lerp, portable::exp, sin4, smoothstep, Fbm2Batch, Fbm2Table, Ray};
use crate::render::{BackgroundTarget, RenderConfig, Scene, SceneFrame};
use crate::sdf::{
    lanes_of, smooth_union4, soft_shadow, sphere_trace_batch, Hit, SdfBatch, SdfLanes, SdfSample,
};

const SURF_SNOW: u16 = 10;
const SURF_WET_SAND: u16 = 11;
const SURF_ROCK: u16 = 12;
const SURF_WATER: u16 = 13;
/// How fast the ripples of the water drift along [WaveField::direction] in m/s:
/// [WaveField::at_time] moves their noise by 0.6 per second, in coordinates of which
/// [WaveFrame::ripple_coord] has 1.4 per metre.
const RIPPLE_DRIFT: f32 = 0.6 / 1.4;

/// Width of the smooth transition between the boulders and the ground.
const BLEND: f32 = 0.18;
/// Boulders that are farther away than the ground by at least this do not change it. The smooth
/// union is exactly ground, and the rock ID cannot win either. Subtract the distances before
/// the comparison, as op_smooth_union does.
const APART: Vec4 = Vec4::splat(BLEND);
/// Boulder centers, with Y relative to the ground.
const ROCK_1: Vec3 = Vec3::new(-1.8, 0.12, 5.2);
const ROCK_2: Vec3 = Vec3::new(-0.7, 0.05, 7.6);
const ROCK_1_RADIUS: f32 = 0.72;
const ROCK_2_RADIUS: f32 = 0.52;
// Centered fBM displaces each sphere by at most half its noise scale.
// Use the full scale as a conservative margin.
const ROCK_1_NOISE: f32 = 0.12;
const ROCK_2_NOISE: f32 = 0.09;
/// Noise cells per unit of length on the boulders.
const ROCK_1_GRAIN: f32 = 2.5;
const ROCK_2_GRAIN: f32 = 3.1;
/// No boulder extends farther than this from its center.
const ROCK_REACH: f32 = ROCK_1_RADIUS + ROCK_1_NOISE;

/// Rays are followed between these distances.
const NEAR: f32 = 0.08;
const FAR: f32 = 95.0;
// Shallow rays can spend hundreds of short steps skimming a wave before reaching a distant
// ridge. Early exit still handles close hits.
const STEPS: u32 = 1024;
const EPSILON: f32 = 1.5e-3;

/// Contact shadows start this far above a surface, so that the surface does not shade itself.
const SHADOW_LIFT: f32 = 0.02;
/// Shadow rays are followed this far, which reaches from the near shore to the peaks.
const SHADOW_FAR: f32 = 40.0;
/// Larger values give harder penumbras.
const SHADOW_HARDNESS: f32 = 16.0;
const SHADOW_STEPS: u32 = 128;
/// Heights above a surface at which ambient occlusion reads the distance, and the weight of
/// each reading.
const AO_TAPS: [(f32, f32); 3] = [(0.08, 0.4), (0.2, 0.3), (0.45, 0.2)];
/// The distance to the ground is scaled down to this share. Above open ground the field is at
/// least this share of the height, so only other surfaces nearby occlude.
const GROUND_SCALE: f32 = 0.65;

/// Noise cells per unit of length on the ground.
const UNDULATION: f32 = 0.28;
const RIDGE: f32 = 0.045;
const RIDGE_OFFSET: Vec2 = Vec2::new(4.2, -1.7);

/// The noise of the ground from one corner to the other, and that of the boulders around them.
/// It does not change with time.
struct GroundTable {
    undulation: Fbm2Table<3, 65536>,
    ridge: Fbm2Table<4, 8192>,
    rock_1: Fbm2Table<2, 2048>,
    rock_2: Fbm2Table<2, 2048>,
}

static GROUND: LazyLock<GroundTable> = LazyLock::new(|| {
    let (min, max) = (GroundTable::MIN, GroundTable::MAX);
    let ridge = |xz: Vec2| xz * RIDGE + RIDGE_OFFSET;
    let (rocks_min, rocks_max) = (GroundTable::ROCKS_MIN, GroundTable::ROCKS_MAX);
    GroundTable {
        undulation: Fbm2Table::new(min * UNDULATION, max * UNDULATION),
        ridge: Fbm2Table::new(ridge(min), ridge(max)),
        rock_1: Fbm2Table::new(rocks_min * ROCK_1_GRAIN, rocks_max * ROCK_1_GRAIN),
        rock_2: Fbm2Table::new(rocks_min * ROCK_2_GRAIN, rocks_max * ROCK_2_GRAIN),
    }
});

impl GroundTable {
    // X and Z. The rays of the built-in camera stay inside for the first 50 seconds, even in
    // pictures of 21:9.
    const MIN: Vec2 = Vec2::new(-90.0, -4.0);
    const MAX: Vec2 = Vec2::new(86.0, 100.0);
    // Boulders need their noise only where they are less than BLEND farther away than the
    // ground. For a point `up` above and `h` beside the center of a boulder, the distance to
    // the center minus 0.65 * up is at least sqrt(1 - 0.65 * 0.65) * h. This keeps h below
    // 1.445 for the first boulder and below 1.083 for the second.
    const ROCKS_MIN: Vec2 = Vec2::new(-3.3, 3.7);
    const ROCKS_MAX: Vec2 = Vec2::new(0.4, 8.7);

    #[inline]
    fn height(&self, xz: [Vec4; 2]) -> Vec4 {
        ground_profile(xz, |p| self.undulation.sample(p), |p| self.ridge.sample(p))
    }

    /// Whether the table has every step along a ray. Rounding keeps the points of a ray in
    /// order, so all of them lie between the first and the last. The samples for a normal
    /// lie less than 4 mm away, and the tables have a whole cell to spare.
    fn covers(ray: &Ray) -> bool {
        [NEAR, FAR].iter().all(|&t| {
            let p = ray.at(t);
            let xz = Vec2::new(p.x, p.z);
            xz.cmpge(Self::MIN).all() && xz.cmple(Self::MAX).all()
        })
    }
}

/// Ground height profile: gently sloping snow-dusted shore on x < 0, wet sand near x = 0, water on x > 0.
#[inline]
fn ground_profile(
    [x, z]: [Vec4; 2],
    undulation: impl FnOnce([Vec4; 2]) -> Vec4,
    ridge: impl FnOnce([Vec4; 2]) -> Vec4,
) -> Vec4 {
    let slope = -0.11 * x;
    let undul = (undulation([x * UNDULATION, z * UNDULATION]) - 0.5) * 0.38;
    const PEAKS: Vec4 = Vec4::splat(16.0);
    let distant_peaks = if any!(z.cmpgt(PEAKS)) {
        let ridge = ridge([x * RIDGE + RIDGE_OFFSET.x, z * RIDGE + RIDGE_OFFSET.y]);
        // smoothstep(16.0, 48.0, z) in lanes, exactly zero in front of the peaks
        let t = ((z - 16.0) / (48.0 - 16.0)).clamp(Vec4::ZERO, Vec4::ONE);
        t * t * (3.0 - 2.0 * t) * ridge * 11.5
    } else {
        Vec4::ZERO
    };
    slope + undul + distant_peaks
}

/// Noise cells shared by the steps of neighboring rays that leave the [GroundTable]. Most
/// steps are far shorter than a cell of the low-frequency ground, so they can skip its hashes.
#[derive(Default)]
struct RayNoise {
    undulation: Fbm2Batch<3>,
    ridge: Fbm2Batch<4>,
    ripple: RippleNoise,
}

type RippleNoise = Fbm2Batch<{ WaveFrame::RIPPLE_OCTAVES }>;

/// The noise of the ripples on the water near the camera.
struct RippleTable(Fbm2Table<{ WaveFrame::RIPPLE_OCTAVES }, 131072>);

static RIPPLES: LazyLock<RippleTable> =
    LazyLock::new(|| RippleTable(Fbm2Table::new(RippleTable::MIN, RippleTable::MAX)));

impl RippleTable {
    // In the coordinates of WaveFrame::ripple_coord, which drift with time. For the first 30
    // seconds of the built-in camera, at least 98% of the lookups are inside. Waves hide most
    // of the water behind, and a box for all of it would need four times the memory.
    const MIN: Vec2 = Vec2::new(-3.0, 0.0);
    const MAX: Vec2 = Vec2::new(48.0, 70.0);

    /// Takes any points. The memo serves those outside the table.
    #[inline(always)]
    fn sample(&self, [x, z]: [Vec4; 2], memo: &mut RippleNoise) -> Vec4 {
        const MIN: [Vec4; 2] = [
            Vec4::splat(RippleTable::MIN.x),
            Vec4::splat(RippleTable::MIN.y),
        ];
        const MAX: [Vec4; 2] = [
            Vec4::splat(RippleTable::MAX.x),
            Vec4::splat(RippleTable::MAX.y),
        ];
        let inside = x.cmpge(MIN[0]) & x.cmple(MAX[0]) & z.cmpge(MIN[1]) & z.cmple(MAX[1]);
        if any!(!inside) {
            return Self::sample_outside([x, z], memo);
        }
        self.0.sample([x, z])
    }

    #[cold]
    #[inline(never)]
    fn sample_outside(xz: [Vec4; 2], memo: &mut RippleNoise) -> Vec4 {
        memo.sample(xz)
    }
}

impl RayNoise {
    #[inline]
    fn ground_height(&mut self, xz: [Vec4; 2]) -> Vec4 {
        ground_profile(xz, |p| self.undulation.sample(p), |p| self.ridge.sample(p))
    }
}

/// How steeply the rays from one point must rise to meet nothing. Those that pass just over
/// the peaks take so many steps that leaving them out saves more than the horizon costs.
struct Horizon {
    origin: Vec3,
    /// The bits of [ShoreFrame::clear_rise] for every bin of directions to the side, or of
    /// NaN until a ray needs it.
    rises: [AtomicU32; Horizon::BINS],
}

impl Horizon {
    /// The bins cover directions up to this far to either side per unit of Z.
    const SIDE: f32 = 2.0;
    const BINS: usize = 1024;
    const BIN: f32 = 2.0 * Self::SIDE / Self::BINS as f32;
    /// The second derivative of the ground in any horizontal direction is less than this. For
    /// one octave of value noise it is at most 6.5 per cell squared: 6p from the fade along one
    /// axis plus 4.5(1 - p * p) from the product of both, where p = |1 - 2u|. Over all octaves
    /// this makes 0.80 for the undulation and 1.27 for the peaks. Where the peaks begin, the
    /// slope of smoothstep adds 0.22 and its curvature 0.07.
    const BEND: f32 = 2.4;

    fn new(origin: Vec3) -> Self {
        Self {
            origin,
            rises: std::array::from_fn(|_| AtomicU32::new(f32::NAN.to_bits())),
        }
    }
}

/// [WaveFrame::swell] at four points in lanes.
struct SwellLanes {
    amplitude: f32,
    primary: SineLanes,
    secondary: SineLanes,
}

/// One sine of the swell.
struct SineLanes {
    direction: Vec2,
    wave_number: f32,
    phase_offset: f32,
}

impl SwellLanes {
    // WaveField::at_time derives the same constants. Change both.
    fn new(waves: &WaveField, t: f32) -> Self {
        let d = waves.direction.normalize_or_zero();
        let k = std::f32::consts::TAU / waves.wavelength.max(0.1);
        let phase = t * waves.speed * k;
        Self {
            amplitude: waves.amplitude,
            primary: SineLanes {
                direction: d,
                wave_number: k,
                phase_offset: phase,
            },
            secondary: SineLanes {
                direction: Vec2::new(d.x * 0.85 - d.y * 0.52, d.x * 0.52 + d.y * 0.85),
                wave_number: k * 1.65,
                phase_offset: phase * 1.25,
            },
        }
    }

    #[inline]
    fn height(&self, xz: [Vec4; 2]) -> Vec4 {
        self.amplitude * (0.65 * self.primary.at(xz) + 0.25 * self.secondary.at(xz))
    }
}

impl SineLanes {
    #[inline]
    fn at(&self, [x, z]: [Vec4; 2]) -> Vec4 {
        let along = x * self.direction.x + z * self.direction.y;
        sin4(along * self.wave_number - self.phase_offset)
    }
}

/// Procedural snow-dusted shoreline scene with breaking waves and distant mountains.
pub struct SnowShoreMacroScene {
    pub waves: WaveField,
    pub lighting: LightingRig,
    /// Soft shadows of the sun and ambient occlusion on the ground, the boulders and the
    /// water, in Beauty and Clay. Off by default. It reads the distance field many more times
    /// for every hit.
    pub contact_shadows: bool,
}

struct ShoreFrame<'a> {
    waves: WaveFrame,
    swell: SwellLanes,
    ground: &'a GroundTable,
    ripples: &'a RippleTable,
    /// The horizon from the origin of the first ray, which is the camera.
    horizon: OnceLock<Box<Horizon>>,
    lighting: &'a LightingRig,
    contact_shadows: bool,
}

impl Default for SnowShoreMacroScene {
    fn default() -> Self {
        Self::new()
    }
}

impl SnowShoreMacroScene {
    pub fn new() -> Self {
        let sun_dir = Vec3::new(0.65, 0.32, 0.69).normalize();
        Self {
            waves: WaveField {
                amplitude: 0.14,
                wavelength: 4.6,
                speed: 1.4,
                direction: Vec2::new(-0.35, -0.94),
            },
            lighting: LightingRig {
                sun_dir,
                sun_color: Vec3::new(1.85, 1.72, 1.62),
                sky_zenith: Vec3::new(0.14, 0.24, 0.42),
                sky_horizon: Vec3::new(0.56, 0.63, 0.72),
                ground_bounce: Vec3::new(0.24, 0.26, 0.30),
                fog_density: 0.011,
            },
            contact_shadows: false,
        }
    }

    fn frame(&self, time_sec: f32) -> ShoreFrame<'_> {
        ShoreFrame {
            waves: self.waves.at_time(time_sec),
            swell: SwellLanes::new(&self.waves, time_sec),
            ground: &GROUND,
            ripples: &RIPPLES,
            horizon: OnceLock::new(),
            lighting: &self.lighting,
            contact_shadows: self.contact_shadows,
        }
    }
}

/// The shore for rays that stay on the [GroundTable].
struct OnTable<'a>(&'a ShoreFrame<'a>);

/// The shore for other rays.
struct OffTable<'a>(&'a ShoreFrame<'a>);

impl SdfLanes for OnTable<'_> {
    type Cache = RippleNoise;

    #[inline(always)]
    fn sample(&self, p: [Vec4; 3], ripple: &mut RippleNoise) -> SdfBatch {
        self.0
            .eval_sdf(p, self.0.ground.height([p[0], p[2]]), ripple)
    }
}

impl SdfLanes for OffTable<'_> {
    type Cache = RayNoise;

    #[inline(always)]
    fn sample(&self, p: [Vec4; 3], noise: &mut RayNoise) -> SdfBatch {
        let gh = noise.ground_height([p[0], p[2]]);
        self.0.eval_sdf(p, gh, &mut noise.ripple)
    }
}

impl ShoreFrame<'_> {
    /// The distance from points above ground of height `gh`.
    #[inline(always)]
    fn eval_sdf(&self, [x, y, z]: [Vec4; 3], gh: Vec4, ripple: &mut RippleNoise) -> SdfBatch {
        const SNOW: Vec4 = SdfBatch::id(SURF_SNOW);
        const WET_SAND: Vec4 = SdfBatch::id(SURF_WET_SAND);
        const WATER: Vec4 = SdfBatch::id(SURF_WATER);
        const SNOW_LINE: Vec4 = Vec4::splat(0.22);
        let mut dist = (y - gh) * GROUND_SCALE;
        let mut surface_id = Vec4::select(y.cmpgt(SNOW_LINE), SNOW, WET_SAND);

        // Most steps are so far away from the boulders in Z that they need no square root.
        let rock_row = (z - ROCK_1.z).abs().min((z - ROCK_2.z).abs()) - ROCK_REACH;
        if any!(!(rock_row - dist).cmpge(APART)) {
            (dist, surface_id) = self.add_rocks([x, y, z], gh, dist, surface_id);
        }

        // Add the swell and then the ripples only where the water can be nearer than the land.
        let water_distance = |height: Vec4| (y - height) * 0.75;
        let near_water = !dist.cmple((y - self.waves.max_height()) * 0.75);
        if any!(near_water) {
            let swell = self.swell.height([x, z]);
            if any!(!dist.cmple(water_distance(swell + self.waves.max_ripple()))) {
                let coord = self.waves.ripple_coord([x, z]);
                let ripple = self.ripples.sample(coord, ripple);
                let water = water_distance(swell + self.waves.ripple(ripple));
                // The swell may be NaN in the other lanes, which may lie anywhere.
                let wet = near_water & !dist.cmple(water);
                dist = Vec4::select(wet, water, dist);
                surface_id = Vec4::select(wet, WATER, surface_id);
            }
        }
        SdfBatch { dist, surface_id }
    }

    /// The distance and the surface after a smooth union of the boulders with the ground.
    // Not inlined, to leave the registers to the steps that are far from the boulders.
    #[inline(never)]
    fn add_rocks(
        &self,
        [x, y, z]: [Vec4; 3],
        gh: Vec4,
        d_ground: Vec4,
        surface_id: Vec4,
    ) -> (Vec4, Vec4) {
        const ROCK: Vec4 = SdfBatch::id(SURF_ROCK);
        // The lanes of sd_sphere.
        let sphere = |center: Vec3, radius: f32| {
            let (x, y, z) = (x - center.x, y - (gh + center.y), z - center.z);
            let square = x * x + y * y + z * z;
            Vec4::from_array(square.to_array().map(f32::sqrt)) - radius
        };
        let r1 = sphere(ROCK_1, ROCK_1_RADIUS);
        let r2 = sphere(ROCK_2, ROCK_2_RADIUS);
        let bound = (r1 - ROCK_1_NOISE).min(r2 - ROCK_2_NOISE);
        let near = !(bound - d_ground).cmpge(APART);
        if !any!(near) {
            return (d_ground, surface_id);
        }
        let grain = |table: &Fbm2Table<2, 2048>, scale: f32| table.sample([x * scale, z * scale]);
        let a = r1 + (grain(&self.ground.rock_1, ROCK_1_GRAIN) - 0.5) * ROCK_1_NOISE;
        let b = r2 + (grain(&self.ground.rock_2, ROCK_2_GRAIN) - 0.5) * ROCK_2_NOISE;
        let rocks = a.min(b);
        // The table is wrong in the other lanes, which may lie anywhere.
        let is_rock = near & rocks.cmplt(d_ground + 0.06);
        (
            Vec4::select(near, smooth_union4(d_ground, rocks, BLEND), d_ground),
            Vec4::select(is_rock, ROCK, surface_id),
        )
    }
}

impl Scene for SnowShoreMacroScene {
    fn name(&self) -> &'static str {
        "snow_shore_macro"
    }

    fn description(&self) -> &'static str {
        "Snow-dusted shoreline with wet reflective sand, breaking waves, foam, and distant snow peaks"
    }

    fn camera(&self, time_sec: f32) -> Camera {
        let glide = time_sec * 0.12;
        let pos = Vec3::new(-1.35 + glide * 0.25, 1.35, -1.8 + glide);
        let target = Vec3::new(0.45, 0.55, 9.5 + glide * 0.4);
        Camera::look_at(pos, target, Vec3::Y, 42.0)
    }

    fn prepare_frame(&self, cfg: RenderConfig) -> std::io::Result<Box<dyn SceneFrame + '_>> {
        Ok(Box::new(self.frame(cfg.time_sec())))
    }

    fn trace_primary(&self, ray: &Ray, time_sec: f32) -> Option<Hit> {
        self.frame(time_sec).trace_primary(ray)
    }

    fn shade_beauty(&self, ray: &Ray, hit: Option<&Hit>, time_sec: f32) -> Vec3 {
        self.frame(time_sec).shade_beauty(ray, hit)
    }

    fn shade_clay(&self, ray: &Ray, hit: Option<&Hit>, time_sec: f32) -> f32 {
        self.frame(time_sec).shade_clay(ray, hit)
    }

    /// The sky moves only as the camera turns. A point of the water drifts with the
    /// ripples, which carry most of its visible detail, and rises or falls with the
    /// waves. Swell, foam and reflections move at other speeds.
    fn background_position_at(
        &self,
        ray: &Ray,
        hit: Option<&Hit>,
        from: f32,
        to: f32,
    ) -> Option<BackgroundTarget> {
        let Some(hit) = hit else {
            return Some(BackgroundTarget::Direction(ray.dir));
        };
        (hit.surface_id == SURF_WATER).then(|| {
            let xz = Vec2::new(hit.position.x, hit.position.z);
            let drift = self.waves.direction.normalize_or_zero() * (RIPPLE_DRIFT * (to - from));
            let rise = self.waves.height(xz + drift, to) - self.waves.height(xz, from);
            BackgroundTarget::Point(hit.position + Vec3::new(drift.x, rise, drift.y))
        })
    }

    /// Snow, sand and boulders stand still. Water has ripples and foam but no fixed points.
    fn position_at(&self, hit: &Hit, _from: f32, _to: f32) -> Option<Vec3> {
        matches!(hit.surface_id, SURF_SNOW | SURF_WET_SAND | SURF_ROCK).then_some(hit.position)
    }
}

impl SceneFrame for ShoreFrame<'_> {
    fn trace_primary(&self, ray: &Ray) -> Option<Hit> {
        let mut hit = [None];
        self.march(std::slice::from_ref(ray), &mut hit);
        hit[0]
    }

    fn trace_batch(&self, rays: &[Ray], hits: &mut [Option<Hit>]) {
        const BATCH: usize = 64;
        assert_eq!(rays.len(), hits.len(), "one hit per ray");
        let Some(first) = rays.first() else { return };
        let horizon = self
            .horizon
            .get_or_init(|| Box::new(Horizon::new(first.origin)));
        for (rays, hits) in rays.chunks(BATCH).zip(hits.chunks_mut(BATCH)) {
            let (mut low, mut places, mut n) = ([*first; BATCH], [0; BATCH], 0);
            for (i, ray) in rays.iter().enumerate() {
                if !self.clears(horizon, ray) {
                    (low[n], places[n]) = (*ray, i);
                    n += 1;
                }
            }
            hits.fill(None);
            self.march(&low[..n], &mut hits[..n]);
            // Going backwards, each hit trades places with a miss.
            for (i, &place) in places[..n].iter().enumerate().rev() {
                hits.swap(i, place);
            }
        }
    }

    fn shade_pair(&self, ray: &Ray, hit: Option<&Hit>) -> (Vec3, f32) {
        let light = self.visibility(hit);
        (self.beauty(ray, hit, light), self.clay(ray, hit, light))
    }
}

impl ShoreFrame<'_> {
    fn march(&self, rays: &[Ray], hits: &mut [Option<Hit>]) {
        if rays.iter().all(GroundTable::covers) {
            sphere_trace_batch(rays, hits, NEAR, FAR, STEPS, EPSILON, &OnTable(self));
        } else {
            sphere_trace_batch(rays, hits, NEAR, FAR, STEPS, EPSILON, &OffTable(self));
        }
    }

    /// Whether the ray is above the horizon, where [Self::march] would find nothing.
    #[inline]
    fn clears(&self, horizon: &Horizon, ray: &Ray) -> bool {
        let Ray { origin, dir } = *ray;
        let (side, rise) = (dir.x / dir.z, dir.y / dir.z);
        // The horizon is for unit vectors, but anyone can make other rays. Those that fall by
        // more than 1 in 50 rarely miss the water, so they are not worth a bin.
        let in_view = origin == horizon.origin
            && dir.length_squared() < 1.001
            && dir.z > 0.1
            && side.abs() < Horizon::SIDE
            && rise > -0.02;
        if !in_view {
            return false;
        }
        let bin = ((side + Horizon::SIDE) / Horizon::BIN) as usize;
        let bin = bin.min(Horizon::BINS - 1);
        let mut clear_rise = f32::from_bits(horizon.rises[bin].load(Relaxed));
        if clear_rise.is_nan() {
            // Threads that need the same bin at the same time store the same bits.
            clear_rise = self.clear_rise(origin, bin as f32 * Horizon::BIN - Horizon::SIDE);
            horizon.rises[bin].store(clear_rise.to_bits(), Relaxed);
        }
        rise > clear_rise
    }

    /// For the rays from `origin` that go between `side` and `side + Horizon::BIN` to the side
    /// per unit of Z: the rise per unit of Z above which they keep so far away from everything
    /// that no step can hit. It is infinite if the [GroundTable] ends before the rays do.
    #[inline(never)]
    fn clear_rise(&self, origin: Vec3, side: f32) -> f32 {
        /// The length of the sections along Z.
        const STEP: f32 = 0.25;
        // The largest tolerance of a hit, in height above the ground, and 1 mm for rounding.
        const CLEARANCE: f32 = EPSILON * (1.0 + 0.015 * FAR) / 0.65 + 1e-3;
        // This far above the ground, the first boulder is still 0.1 away and the second one
        // more. A smooth union takes away at most BLEND / 4 = 0.045 of that.
        const ROCK_TOP: f32 = ROCK_1.y + ROCK_1_RADIUS + 0.5 * ROCK_1_NOISE + 0.1;
        // This far from the boulders along Z, either the ground is nearer than they are by
        // BLEND and does not change, or both are farther away than BLEND.
        const ROCK_ROW: f32 = ROCK_REACH + 2.0 * BLEND;

        let sides = [side, side + Horizon::BIN];
        let nearest = side.max(-sides[1]).max(0.0);
        let widest = sides[1].max(-side);
        // How far the rays get along Z.
        let reach = 1.001 * FAR / (1.0 + nearest * nearest).sqrt();
        let end = reach + STEP;
        let min = Vec2::new(origin.x + (sides[0] * end).min(0.0), origin.z);
        let max = Vec2::new(origin.x + (sides[1] * end).max(0.0), origin.z + end);
        if !(min.cmpge(GroundTable::MIN).all() && max.cmple(GroundTable::MAX).all()) {
            return f32::INFINITY;
        }

        let (mut near, mut clear_rise) = (0.0, f32::NEG_INFINITY);
        while near <= reach {
            let far = near + STEP;
            let along = Vec4::new(near, near, far, far);
            let across = Vec4::new(sides[0], sides[1], sides[0], sides[1]) * along;
            let corners = self.ground.height([origin.x + across, origin.z + along]);
            // Between two points, the ground rises above the higher one by at most BEND / 8
            // times their distance squared. This covers both sides, and then the lines across.
            let width = Horizon::BIN * far;
            let squares = STEP * STEP * (1.0 + widest * widest) + width * width;
            let mut top = corners.max_element() + Horizon::BEND / 8.0 * squares;
            let (first, last) = (origin.z + near, origin.z + far);
            if last > ROCK_1.z - ROCK_ROW && first < ROCK_2.z + ROCK_ROW {
                top += ROCK_TOP;
            }
            let over = top.max(self.waves.max_height()) + CLEARANCE - origin.y;
            clear_rise = clear_rise.max(over / if over > 0.0 { near } else { far });
            near = far;
        }
        clear_rise
    }

    fn shade_beauty(&self, ray: &Ray, hit: Option<&Hit>) -> Vec3 {
        self.beauty(ray, hit, self.visibility(hit))
    }

    fn shade_clay(&self, ray: &Ray, hit: Option<&Hit>) -> f32 {
        self.clay(ray, hit, self.visibility(hit))
    }

    /// How much of the sunlight and of the ambient light reach a hit, each from 0 to 1.
    fn visibility(&self, hit: Option<&Hit>) -> (f32, f32) {
        let Some(h) = hit.filter(|_| self.contact_shadows) else {
            return (1.0, 1.0);
        };
        let noise = RefCell::new(RayNoise::default());
        let field = |p: Vec3| {
            let at = OffTable(self).sample(lanes_of([p; 4]), &mut noise.borrow_mut());
            // Only the distance matters here.
            SdfSample::new(at.dist.x, h.surface_id)
        };
        let sun = self.lighting.sun_dir.normalize_or_zero();
        // Both shaders multiply the shadow by the cosine of the angle to the sun.
        let shadow = if h.normal.dot(sun) > 0.0 {
            soft_shadow(
                h.position + h.normal * SHADOW_LIFT,
                sun,
                SHADOW_LIFT,
                SHADOW_FAR,
                SHADOW_HARDNESS,
                SHADOW_STEPS,
                field,
            )
        } else {
            0.0
        };
        let hidden: f32 = AO_TAPS
            .iter()
            .map(|&(height, weight)| {
                let open = GROUND_SCALE * height;
                let distance = field(h.position + h.normal * height).dist;
                weight * ((open - distance) / open).clamp(0.0, 1.0)
            })
            .sum();
        (shadow, 1.0 - hidden)
    }

    fn beauty(&self, ray: &Ray, hit: Option<&Hit>, (shadow, ao): (f32, f32)) -> Vec3 {
        if let Some(h) = hit {
            let xz = Vec2::new(h.position.x, h.position.z);
            let mat = match h.surface_id {
                SURF_SNOW => snow_material(h.position),
                SURF_WET_SAND => {
                    let wetness = 1.0 - smoothstep(-0.05, 0.35, h.position.y);
                    wet_sand_material(h.position, wetness)
                }
                SURF_ROCK => {
                    let snow_cap = smoothstep(0.55, 0.85, h.normal.y);
                    let rock = Material::matte(Vec3::new(0.18, 0.19, 0.21), 0.78);
                    let snow = snow_material(h.position);
                    Material {
                        albedo: rock.albedo.lerp(snow.albedo, snow_cap),
                        roughness: lerp(rock.roughness, snow.roughness, snow_cap),
                        metallic: 0.0,
                        specular: lerp(rock.specular, snow.specular, snow_cap),
                    }
                }
                _ => {
                    let foam = self.waves.foam(xz);
                    let shore_foam = smoothstep(1.2, -0.2, h.position.x) * 0.65;
                    let f = (foam + shore_foam).clamp(0.0, 1.0);
                    Material {
                        albedo: Vec3::new(0.04, 0.09, 0.13).lerp(Vec3::new(0.86, 0.89, 0.93), f),
                        roughness: lerp(0.08, 0.72, f),
                        metallic: 0.0,
                        specular: lerp(0.08, 0.04, f),
                    }
                }
            };
            let col = self
                .lighting
                .shade_beauty(&mat, h.normal, -ray.dir, shadow, ao);
            self.lighting.apply_aerial_perspective(col, ray.dir, h.t)
        } else {
            self.lighting.sample_sky(ray.dir)
        }
    }

    fn clay(&self, ray: &Ray, hit: Option<&Hit>, (shadow, ao): (f32, f32)) -> f32 {
        if let Some(h) = hit {
            let base = self.lighting.shade_clay(h.normal, -ray.dir, shadow, ao);
            // Subtle neutral depth fog for clean distant mountain readability
            let fog = 1.0 - exp(-h.t * self.lighting.fog_density);
            lerp(base, 0.42, fog.clamp(0.0, 0.75))
        } else {
            lerp(0.42, 0.24, smoothstep(0.0, 0.55, ray.dir.y))
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::math::fbm2;
    use crate::sdf::{lanes_of, op_smooth_union, sd_sphere, sphere_trace, SdfSample};

    fn ground_height(xz: Vec2) -> f32 {
        let peaks = if xz.y > 16.0 {
            let ridge = fbm2(xz * 0.045 + Vec2::new(4.2, -1.7), 4);
            smoothstep(16.0, 48.0, xz.y) * ridge * 11.5
        } else {
            0.0
        };
        -0.11 * xz.x + (fbm2(xz * 0.28, 3) - 0.5) * 0.38 + peaks
    }

    // Evaluate every noise octave at one point, as before culling, memos and lanes.
    fn unculled(scene: &SnowShoreMacroScene, p: Vec3, t: f32) -> SdfSample {
        let xz = Vec2::new(p.x, p.z);
        let gh = ground_height(xz);
        let ground = (p.y - gh) * 0.65;
        let a =
            sd_sphere(p - Vec3::new(-1.8, gh + 0.12, 5.2), 0.72) + (fbm2(xz * 2.5, 2) - 0.5) * 0.12;
        let b =
            sd_sphere(p - Vec3::new(-0.7, gh + 0.05, 7.6), 0.52) + (fbm2(xz * 3.1, 2) - 0.5) * 0.09;
        let rocks = a.min(b);
        let id = if rocks < ground + 0.06 {
            SURF_ROCK
        } else if p.y > 0.22 {
            SURF_SNOW
        } else {
            SURF_WET_SAND
        };
        let land = SdfSample::new(op_smooth_union(ground, rocks, 0.18), id);
        land.union(SdfSample::new(
            (p.y - scene.waves.height(xz, t)) * 0.75,
            SURF_WATER,
        ))
    }

    #[test]
    fn culling_and_memos_preserve_distance_bits_and_materials_across_seams() {
        let mut scene = SnowShoreMacroScene::new();
        let mut noise = RayNoise::default();
        for (t, amplitude) in [(0.0, 0.14), (4.25, -0.31), (13.0, 0.0)] {
            scene.waves.amplitude = amplitude;
            let frame = scene.frame(t);
            let mut points = Vec::new();
            for ix in -16..=8 {
                let x = ix as f32 * 0.2;
                for z in [
                    3.9, 4.1, 4.4, 5.2, 5.95, 6.4, 7.0, 7.6, 8.2, 8.65, 8.9, 16.1, 18.0, 45.0,
                ] {
                    let xz = Vec2::new(x, z);
                    let ground = ground_height(xz);
                    let water = scene.waves.height(xz, t);
                    let heights = [ground - 0.1, ground, ground + 0.8, water, 0.22, 1.35];
                    points.extend(heights.map(|y| Vec3::new(x, y, z)));
                }
            }
            let expected: Vec<_> = points.iter().map(|&p| unculled(&scene, p, t)).collect();
            // Lanes above one another, in neighboring places and far apart.
            for stride in [1, 7, 400] {
                for i in 0..points.len() {
                    let lanes = [0, 1, 2, 3].map(|lane| (i + lane * stride) % points.len());
                    let p = lanes_of(lanes.map(|i| points[i]));
                    let xz = [p[0], p[2]];
                    for gh in [GROUND.height(xz), noise.ground_height(xz)] {
                        let actual = frame.eval_sdf(p, gh, &mut noise.ripple);
                        for (lane, i) in lanes.into_iter().enumerate() {
                            let (p, expected) = (points[i], expected[i]);
                            let dist = actual.dist[lane];
                            let id = actual.surface_id[lane];
                            assert_eq!(id, f32::from(expected.surface_id), "{p} at {t}");
                            assert_eq!(dist.to_bits(), expected.dist.to_bits(), "{p} at {t}");
                        }
                    }
                }
            }
        }
    }

    #[test]
    fn boulders_have_the_same_bits_wherever_they_reach_the_ground() {
        let scene = SnowShoreMacroScene::new();
        let frame = scene.frame(0.0);
        let mut points = Vec::new();
        for (rock, extent) in [
            (ROCK_1, ROCK_1_RADIUS + ROCK_1_NOISE),
            (ROCK_2, ROCK_2_RADIUS + ROCK_2_NOISE),
        ] {
            let slope = (1.0_f32 - 0.65 * 0.65).sqrt();
            let reach = (BLEND + extent + 0.65 * rock.y) / slope;
            let center = Vec2::new(rock.x, rock.z);
            assert!(GroundTable::ROCKS_MIN.cmplt(center - reach).all());
            assert!(GroundTable::ROCKS_MAX.cmpgt(center + reach).all());
            for i in 0..64 {
                let beside = Vec2::from_angle(i as f32 * std::f32::consts::TAU / 64.0);
                for h in [0.3, 0.6, 0.8, 0.85, 0.9, 0.95, 0.999, 1.001].map(|h| h * reach) {
                    let xz = center + beside * h;
                    // The height where the boulder reaches farthest, and some below.
                    for up in [1.0, 0.9, 0.5, 0.0].map(|share| share * h * 0.65 / slope) {
                        points.push(Vec3::new(xz.x, ground_height(xz) + rock.y + up, xz.y));
                    }
                }
            }
        }
        for stride in [1, 37] {
            for i in 0..points.len() {
                let lanes = [0, 1, 2, 3].map(|lane| points[(i + lane * stride) % points.len()]);
                let p = lanes_of(lanes);
                let gh = GROUND.height([p[0], p[2]]);
                let actual = frame.eval_sdf(p, gh, &mut RippleNoise::default());
                for (lane, p) in lanes.into_iter().enumerate() {
                    let expected = unculled(&scene, p, 0.0);
                    let (dist, id) = (actual.dist[lane], actual.surface_id[lane]);
                    assert_eq!(id, f32::from(expected.surface_id), "{p}");
                    assert_eq!(dist.to_bits(), expected.dist.to_bits(), "{p}");
                }
            }
        }
    }

    #[test]
    fn ripples_have_the_same_bits_on_and_off_their_table() {
        let (min, max) = (RippleTable::MIN, RippleTable::MAX);
        let mut points = Vec::new();
        for i in 0..200 {
            let place = min + (max - min) * (i as f32 / 199.0);
            // Next to the edge, and farther away than the spare cells of the table reach.
            for beyond in [-9.0, -0.001, 0.0, 0.001, 9.0] {
                points.extend([
                    Vec2::new(min.x - beyond, place.y),
                    Vec2::new(max.x + beyond, place.y),
                    Vec2::new(place.x, min.y - beyond),
                    Vec2::new(place.x, max.y + beyond),
                ]);
            }
        }
        points.extend([Vec2::NAN, Vec2::new(9.0, f32::INFINITY)]);
        let mut memo = RippleNoise::default();
        // All lanes at the same edge, at different edges and at different distances.
        for stride in [20, 1, 5, 4] {
            for i in 0..points.len() {
                let lanes = [0, 1, 2, 3].map(|lane| points[(i + lane * stride) % points.len()]);
                let xz = [lanes.map(|p| p.x), lanes.map(|p| p.y)].map(Vec4::from_array);
                let actual = RIPPLES.sample(xz, &mut memo).to_array().map(f32::to_bits);
                let expected = lanes.map(|p| fbm2(p, WaveFrame::RIPPLE_OCTAVES as u32).to_bits());
                assert_eq!(actual, expected, "{lanes:?}");
            }
        }
    }

    #[test]
    fn swell_lanes_have_the_bits_of_the_wave_field() {
        let mut waves = SnowShoreMacroScene::new().waves;
        for (t, amplitude, wavelength) in [(0.0, 0.14, 4.6), (29.97, -0.31, 4.6), (3.5, 0.2, 0.0)] {
            (waves.amplitude, waves.wavelength) = (amplitude, wavelength);
            let (frame, lanes) = (waves.at_time(t), SwellLanes::new(&waves, t));
            for i in 0..4000 {
                let points = [0, 1, 2, 3].map(|lane| {
                    let i = (4 * i + lane) as f32;
                    Vec2::new((i * 0.37) % 130.0 - 65.0, (i * 0.11) % 100.0 - 3.0)
                });
                let xz = [points.map(|p| p.x), points.map(|p| p.y)].map(Vec4::from_array);
                let actual = lanes.height(xz).to_array().map(f32::to_bits);
                assert_eq!(
                    actual,
                    points.map(|p| frame.swell(p).to_bits()),
                    "{points:?}"
                );
            }
        }
    }

    // The hits of a batch must be those of single rays without tables, culling, memos or lanes.
    fn assert_plain_hits(scene: &SnowShoreMacroScene, rays: &[Ray], t: f32) -> Vec<Option<Hit>> {
        let mut hits = vec![None; rays.len()];
        scene.frame(t).trace_batch(rays, &mut hits);
        for (ray, hit) in rays.iter().zip(&hits) {
            let expected = sphere_trace(ray, 0.08, 95.0, 1024, 1.5e-3, |p| unculled(scene, p, t));
            let bits = |hit: &Hit| (hit.t.to_bits(), hit.normal, hit.surface_id);
            assert_eq!(
                hit.as_ref().map(bits),
                expected.as_ref().map(bits),
                "{ray:?}"
            );
        }
        hits
    }

    #[test]
    fn rays_that_leave_the_ground_table_hit_the_same_ground() {
        let scene = SnowShoreMacroScene::new();
        let (min, max) = (GroundTable::MIN, GroundTable::MAX);
        let (mut inside, mut all) = (Vec::new(), Vec::new());
        for i in 0..32 {
            let place = min + (max - min) * (0.1 + 0.25 * (i / 8) as f32);
            // Next to the edge, and farther away than the spare cells reach.
            let beyond = [-9.0, -0.001, 0.001, 9.0][i % 4];
            for (edge, outward) in [
                (Vec2::new(min.x, place.y), Vec2::NEG_X),
                (Vec2::new(max.x, place.y), Vec2::X),
                (Vec2::new(place.x, min.y), Vec2::NEG_Y),
                (Vec2::new(place.x, max.y), Vec2::Y),
            ] {
                let end = edge + outward * beyond;
                let end = Vec3::new(end.x, 1.0 + (i % 8) as f32, end.y);
                let dir = Vec3::new(outward.x, -0.05, outward.y).normalize();
                // The last or the first step of the ray is at the end.
                let leaving = Ray {
                    origin: end - dir * FAR,
                    dir,
                };
                let dir = Vec3::new(-outward.x, -0.05, -outward.y).normalize();
                let entering = Ray {
                    origin: end - dir * NEAR,
                    dir,
                };
                for ray in [leaving, entering] {
                    assert_eq!(GroundTable::covers(&ray), beyond < 0.0, "{ray:?}");
                    all.push(ray);
                    if beyond < 0.0 {
                        inside.push(ray);
                    }
                }
            }
        }
        // One ray outside sends its whole batch along the other path.
        for rays in [&inside, &all] {
            let hits = assert_plain_hits(&scene, rays, 2.5);
            let met = hits.iter().flatten().count();
            assert!(met > rays.len() / 2, "{met} of {}", rays.len());
        }
        let lost = Ray {
            origin: Vec3::NAN,
            dir: Vec3::Z,
        };
        assert!(!GroundTable::covers(&lost));
    }

    #[test]
    fn the_ground_table_covers_the_built_in_camera() {
        let scene = SnowShoreMacroScene::new();
        for t in [0.0, 30.0, 50.0] {
            for (x, y) in [(0, 0), (2559, 0), (0, 1079), (2559, 1079), (1280, 540)] {
                let ray = scene.camera(t).ray(x, y, 2560, 1080, (0.5, 0.5));
                assert!(GroundTable::covers(&ray), "{x},{y} at {t}");
            }
        }
    }

    // The time, the amplitude of the waves and the origin of the rays for some horizons.
    fn horizons() -> [(f32, f32, Vec3); 7] {
        let camera = |t| SnowShoreMacroScene::new().camera(t).position;
        let above_ground = |x, up, z| Vec3::new(x, ground_height(Vec2::new(x, z)) + up, z);
        [
            (0.0, 0.14, camera(0.0)),
            (29.97, -0.31, camera(29.97)),
            // Still water, which is exactly as high as the waves can get.
            (0.0, 0.0, camera(0.0)),
            // The boulders are higher than the ground behind them.
            (0.0, 0.14, above_ground(-1.8, 0.4, 3.0)),
            (0.0, 0.14, above_ground(-0.9, 0.3, 3.4)),
            // Far out on the water, and up on the snow.
            (3.0, 0.14, Vec3::new(40.0, 0.9, 2.0)),
            (3.0, 0.14, above_ground(-30.0, 0.5, 2.0)),
        ]
    }

    // The second boulder is close to the right, where the ground table covers whole rays.
    fn between_the_boulders() -> Vec3 {
        let xz = Vec2::new(-1.2, 6.6);
        Vec3::new(xz.x, ground_height(xz) + 0.1, xz.y)
    }

    #[test]
    fn the_horizon_has_room_for_what_is_between_its_samples() {
        let mut scene = SnowShoreMacroScene::new();
        let boulder = (0.0, 0.14, between_the_boulders());
        let mut looked = 0;
        for (t, amplitude, origin) in horizons().into_iter().chain([boulder]) {
            scene.waves.amplitude = amplitude;
            let frame = scene.frame(t);
            for bin in (0..Horizon::BINS).step_by(31) {
                let sides = [0, 1].map(|i| (bin + i) as f32 / 256.0 - 2.0);
                let clear_rise = frame.clear_rise(origin, sides[0]);
                if clear_rise == f32::INFINITY {
                    continue;
                }
                let nearest = sides[0].abs().min(sides[1].abs());
                let slant = (1.0 + nearest * nearest).sqrt();
                for i in 0..380 {
                    let ends = [i, i + 1].map(|i| i as f32 * 0.25);
                    if ends[0] * slant > 95.0 {
                        break;
                    }
                    let corners = ends
                        .map(|z| sides.map(|side| Vec2::new(origin.x + side * z, origin.z + z)));
                    let [[a, b], [c, d]] = corners;
                    let highest = [a, b, c, d].map(ground_height);
                    let highest = highest.into_iter().fold(f32::MIN, f32::max);
                    // The ground can bend up by this much between the corners.
                    let along = a.distance_squared(c).max(b.distance_squared(d));
                    let mut top = highest + 2.4 / 8.0 * (along + c.distance_squared(d));
                    // The boulders, and what blending adds to them.
                    if c.y > 4.2 && a.y < 8.3 {
                        top += 0.12 + 0.72 + 0.06 + 0.05;
                    }
                    // The tolerance of the farthest hit is 3.6 mm.
                    let top = (top + 0.0036 / 0.65).max(frame.waves.max_height() + 0.0036 / 0.75);
                    for z in ends {
                        let y = origin.y + clear_rise * z;
                        assert!(y > top, "{y} at {z}, {top}, bin {bin} from {origin}");
                    }
                    looked += 1;
                }
            }
        }
        assert!(looked > 40_000, "{looked}");
    }

    #[test]
    fn rays_just_above_the_horizon_meet_nothing() {
        let mut scene = SnowShoreMacroScene::new();
        for (t, amplitude, origin) in horizons() {
            scene.waves.amplitude = amplitude;
            let (frame, horizon) = (scene.frame(t), Horizon::new(origin));
            let mut rays = Vec::new();
            for bin in (0..Horizon::BINS).step_by(3) {
                let side = bin as f32 * Horizon::BIN - Horizon::SIDE;
                let clear_rise = frame.clear_rise(origin, side);
                for share in [0.01, 0.5, 0.99] {
                    let ray = |rise: f32| Ray {
                        origin,
                        dir: Vec3::new(side + share * Horizon::BIN, rise, 1.0).normalize(),
                    };
                    let (below, above) = (ray(clear_rise - 1e-5), ray(clear_rise + 1e-5));
                    assert!(!frame.clears(&horizon, &below), "{below:?}");
                    // Other directions have no horizon, or one that is too low to be of use.
                    if (-0.02..9.0).contains(&clear_rise) {
                        assert!(frame.clears(&horizon, &above), "{above:?}");
                        rays.push(above);
                    }
                }
            }
            assert!(rays.len() > 300, "{} rays from {origin}", rays.len());
            let mut hits = vec![None; rays.len()];
            frame.march(&rays, &mut hits);
            for (ray, hit) in rays.iter().zip(&hits) {
                assert!(hit.is_none(), "{ray:?} at {t}");
            }
        }
    }

    #[test]
    fn the_ground_bends_less_than_the_horizon_allows() {
        let mut most = 0.0_f32;
        for i in 0..40_000 {
            let spread = |ratio: f64, size: f64| (f64::from(i) * ratio % 1.0 * size) as f32;
            let p = Vec2::new(
                spread(0.618_034, 170.0) - 87.0,
                spread(0.754_878, 102.0) - 3.0,
            );
            let step = Vec2::from_angle(spread(0.569_840, 3.2)) * 0.05;
            let sides = ground_height(p + step) + ground_height(p - step);
            most = most.max((sides - 2.0 * ground_height(p)).abs() / step.length_squared());
        }
        assert!(most > 0.5 && most < Horizon::BEND, "{most}");
    }

    #[test]
    fn the_horizon_leaves_out_most_rays_that_miss_and_none_that_hit() {
        let mut scene = SnowShoreMacroScene::new();
        for (t, amplitude) in [(0.0, 0.14), (14.0, -0.31), (29.97, 0.0), (3.0, 2.0)] {
            scene.waves.amplitude = amplitude;
            let camera = scene.camera(t);
            let pixels = (0..18).flat_map(|y| (0..32).map(move |x| (x, y)));
            let rays: Vec<_> = pixels
                .map(|(x, y)| camera.ray(x, y, 32, 18, (0.5, 0.5)))
                .collect();
            let hits = assert_plain_hits(&scene, &rays, t);
            let (frame, horizon) = (scene.frame(t), Horizon::new(rays[0].origin));
            let left_out = rays.iter().filter(|ray| frame.clears(&horizon, ray));
            let (left_out, missed) = (left_out.count(), hits.iter().filter(|h| h.is_none()));
            let missed = missed.count();
            // The highest waves reach over the camera, so no direction is safe.
            let expected = if amplitude > 1.0 { 0 } else { missed * 9 / 10 };
            assert!(
                (expected..=missed).contains(&left_out),
                "{left_out} of {missed}"
            );
            assert_eq!(left_out > 100, amplitude < 1.0, "{left_out} of {missed}");
        }
    }

    #[test]
    fn rays_that_do_not_fit_the_horizon_are_followed() {
        let scene = SnowShoreMacroScene::new();
        let frame = scene.frame(0.0);
        let origin = scene.camera(0.0).position;
        let horizon = Horizon::new(origin);
        let clears = |origin: Vec3, dir: Vec3| frame.clears(&horizon, &Ray { origin, dir });
        let up = Vec3::new(0.1, 0.5, 1.0).normalize();
        assert!(clears(origin, up));
        for axis in Vec3::AXES {
            assert!(!clears(origin + axis * 1e-3, up));
        }
        for dir in [
            up * 2.0,
            -up,
            Vec3::new(0.0, 1.0, 0.05).normalize(),
            Vec3::new(2.1, 1.0, 1.0).normalize(),
            Vec3::new(-2.1, 1.0, 1.0).normalize(),
            Vec3::NAN,
            Vec3::ZERO,
        ] {
            assert!(!clears(origin, dir), "{dir}");
        }
        assert!(!clears(Vec3::NAN, up));
        // The ground table ends before these rays do.
        for origin in [Vec3::new(0.0, 9.0, 40.0), Vec3::new(80.0, 9.0, -1.0)] {
            let (horizon, dir) = (Horizon::new(origin), Vec3::new(0.3, 0.9, 1.0).normalize());
            assert!(!frame.clears(&horizon, &Ray { origin, dir }), "{origin}");
        }
        let ray = Ray {
            origin: between_the_boulders(),
            dir: Vec3::new(0.45, 0.3, 1.0).normalize(),
        };
        let hit = assert_plain_hits(&scene, &[ray], 0.0)[0];
        assert_eq!(hit.map(|hit| hit.surface_id), Some(SURF_ROCK));
    }

    #[test]
    fn batches_of_every_size_put_each_hit_in_its_place() {
        let scene = SnowShoreMacroScene::new();
        let (frame, camera) = (scene.frame(0.0), scene.camera(0.0));
        let ray = |i: u32| camera.ray(i * 37 % 64, i * 11 % 36, 64, 36, (0.5, 0.5));
        let mut rays: Vec<_> = (0..130).map(ray).collect();
        // These start elsewhere, below the horizon of the first ray.
        for ray in rays.iter_mut().skip(5).step_by(9) {
            ray.origin.y = 0.5;
        }
        let bits = |hit: Hit| (hit.t.to_bits(), hit.normal, hit.surface_id);
        let expected: Vec<_> = rays
            .iter()
            .map(|ray| frame.trace_primary(ray).map(bits))
            .collect();
        let stale = rays.iter().find_map(|ray| frame.trace_primary(ray));
        for n in [0, 1, 2, 63, 64, 65, 130] {
            for start in [0, 7] {
                let end = (start + n).min(rays.len());
                let mut hits = vec![stale; end - start];
                scene.frame(0.0).trace_batch(&rays[start..end], &mut hits);
                let actual: Vec<_> = hits.into_iter().map(|hit| hit.map(bits)).collect();
                assert_eq!(actual, expected[start..end], "{n} rays from {start}");
            }
        }
    }

    #[test]
    fn a_ray_that_needs_the_water_does_not_change_its_neighbor() {
        let scene = SnowShoreMacroScene::new();
        let frame = scene.frame(0.0);
        // The phase of the waves overflows at the first ray, which starts inside the ground.
        let far = Ray::new(Vec3::new(-10.0, 0.0, -3e38), Vec3::Y);
        let wet = Ray::new(Vec3::new(10.0, -0.5, 0.0), Vec3::Y);
        for (rays, ids) in [
            ([far, wet], [SURF_WET_SAND, SURF_WATER]),
            ([wet, far], [SURF_WATER, SURF_WET_SAND]),
        ] {
            let mut hits = [None; 2];
            frame.trace_batch(&rays, &mut hits);
            let bits = |hit: Hit| (hit.t.to_bits(), hit.normal, hit.surface_id);
            let alone = rays.map(|ray| frame.trace_primary(&ray).map(bits));
            assert_eq!(hits.map(|hit| hit.map(bits)), alone, "{rays:?}");
            assert_eq!(alone.map(|hit| hit.map(|(.., id)| id)), ids.map(Some));
        }
    }

    #[test]
    fn grazing_rays_reach_the_surface_beyond_the_first_wave() {
        let scene = SnowShoreMacroScene::new();
        let camera = scene.camera(0.0);
        // These frame-zero rays used to exhaust even a 512-step budget.
        for (x, y) in [(106, 131), (164, 161), (158, 173)] {
            let ray = camera.ray(x, y, 640, 360, (0.5, 0.5));
            assert!(
                scene.trace_primary(&ray, 0.0).is_some(),
                "sky gap at {x},{y}"
            );
            let rays: Vec<_> = (x - 11..x + 12)
                .map(|x| camera.ray(x, y, 640, 360, (0.5, 0.5)))
                .collect();
            assert_plain_hits(&scene, &rays, 0.0);
        }
    }

    #[test]
    fn contact_shadows_darken_behind_the_boulders_and_leave_open_ground_lit() {
        let mut scene = SnowShoreMacroScene::new();
        let down = |x, z| Ray::new(Vec3::new(x, 5.0, z), -Vec3::Y);
        // One metre and more from the first boulder, away from the sun, and open ground.
        let (behind, open) = (down(-2.69, 4.25), down(-4.0, 3.0));

        let plain = scene.frame(0.0);
        let hit = plain.trace_primary(&behind).unwrap();
        assert_eq!(plain.visibility(Some(&hit)), (1.0, 1.0));
        let lit = plain.shade_pair(&behind, Some(&hit));

        scene.contact_shadows = true;
        let frame = scene.frame(0.0);
        let (shadow, ao) = frame.visibility(Some(&hit));
        assert!(shadow < 0.05 && ao > 0.95, "{shadow} {ao}");
        let shaded = frame.shade_pair(&behind, Some(&hit));
        assert!(shaded.0.length() < 0.8 * lit.0.length() && shaded.1 < lit.1);
        // Both passes see the same light, one by one as well as together.
        assert_eq!(shaded.0, frame.shade_beauty(&behind, Some(&hit)));
        assert_eq!(shaded.1, frame.shade_clay(&behind, Some(&hit)));

        let hit = frame.trace_primary(&open).unwrap();
        let (shadow, ao) = frame.visibility(Some(&hit));
        assert!(shadow > 0.95 && ao > 0.95, "{shadow} {ao}");

        // At the foot of the boulder the ambient light is partly hidden.
        let foot = frame.trace_primary(&down(-2.62, 5.2)).unwrap();
        let (_, ao) = frame.visibility(Some(&foot));
        assert!(ao < 0.9, "{} {ao}", foot.position);
    }

    #[test]
    fn water_drifts_with_its_ripples_and_the_sky_keeps_its_direction() {
        let scene = SnowShoreMacroScene::default();
        let ray = Ray::new(Vec3::new(0.0, 2.0, 0.0), Vec3::new(0.3, -0.4, 1.0));
        let (from, to) = (1.0, 1.5);
        let hit = |surface_id| Hit {
            t: 3.0,
            position: Vec3::new(-2.0, scene.waves.height(Vec2::new(-2.0, 6.0), from), 6.0),
            normal: Vec3::Y,
            surface_id,
        };
        let target = scene.background_position_at(&ray, Some(&hit(SURF_WATER)), from, to);
        let Some(BackgroundTarget::Point(moved)) = target else {
            panic!("{target:?}");
        };
        let ripples =
            |p: Vec3, t| Vec2::from_array(scene.waves.at_time(t).ripple_coord([p.x, p.z]));
        let start = hit(SURF_WATER).position;
        assert!(ripples(moved, to).distance(ripples(start, from)) < 1e-5);
        assert!(start.distance(moved) > 0.1);
        let surface = scene.waves.height(Vec2::new(moved.x, moved.z), to);
        assert!((moved.y - surface).abs() < 1e-5);
        assert_eq!(
            scene.background_position_at(&ray, None, from, to),
            Some(BackgroundTarget::Direction(ray.dir))
        );
        let snow = scene.background_position_at(&ray, Some(&hit(SURF_SNOW)), from, to);
        assert_eq!(snow, None);
    }
}
