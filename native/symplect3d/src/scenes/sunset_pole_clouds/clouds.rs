//! The sky of [SunsetPoleCloudsScene] along many neighboring rays.

use std::cell::RefCell;
use std::sync::Mutex;

use glam::{Mat4, Vec3, Vec4, Vec4Swizzles};

use super::{Points, SunsetPoleCloudsScene, CLOUD_SHADOW, CLOUD_STEPS};
use crate::math::portable::{exp, powf};
use crate::math::{hash3, smoothstep4, Ray};
use crate::render::{RenderConfig, SampleId};
use crate::sdf::{lanes_of, Hit};

/// As many samples as the renderer traces together.
const BATCH: usize = 64;
/// Four neighboring rays share vector lanes.
const GROUPS: usize = BATCH / 4;

const NO_RAY: Ray = Ray {
    origin: Vec3::ZERO,
    dir: Vec3::ZERO,
};

/// A sky computed ahead, with the frame and the ray that it belongs to.
#[derive(Clone, Copy)]
struct Ahead {
    frame: u64,
    ray: Ray,
    /// Beauty and Clay.
    sky: Vec4,
}

thread_local! {
    /// The skies of the last batch, and the factor of the column in their [place]s.
    static AHEAD: RefCell<(u32, [Ahead; BATCH])> = const {
        RefCell::new((0, [Ahead { frame: 0, ray: NO_RAY, sky: Vec4::ZERO }; BATCH]))
    };
}

/// Where [AHEAD] keeps the sky of a sample.
fn place(stride: u32, id: SampleId) -> usize {
    id.x.wrapping_mul(stride).wrapping_add(id.sample) as usize % BATCH
}

/// Counts the frames. An old sky can stay in [AHEAD] for any time, so no number comes again:
/// None follows the last one.
fn next_frame(last: &Mutex<u64>) -> Option<u64> {
    let mut last = last.lock().ok()?;
    *last = last.checked_add(1)?;
    Some(*last)
}

/// Four rays to the sky.
#[derive(Clone, Copy, Default)]
struct March {
    origin: Points,
    dir: Points,
    /// The cosine of the angle to the sun.
    sun_dot: Vec4,
    /// Where the rays enter the clouds, and the length of their steps. Both are zero for a ray
    /// that does not cross them.
    start: Vec4,
    step: Vec4,
    /// What the clouds send, and the part of the light behind them that they let through.
    light: Points,
    trans: Vec4,
}

/// One octave of value noise at four points and the lattice cells that hold them.
struct Octave {
    cell: Points,
    /// The noise at the start of the four edges along X, and its change along them.
    edges: [[Vec4; 2]; 4],
}

impl Octave {
    /// No point lies in these cells.
    const NOWHERE: Self = Self {
        cell: [Vec4::INFINITY; 3],
        edges: [[Vec4::ZERO; 2]; 4],
    };

    /// The bits of [crate::math::value_noise3] at four finite points.
    #[inline(always)]
    fn noise(&mut self, p: &Points) -> Vec4 {
        let offset = |cell: &Points| [0, 1, 2].map(|axis| p[axis] - cell[axis]);
        let mut f = offset(&self.cell);
        // Offsets in a cell are at least 0 and at most the last f32 below 1. Rounding does not
        // move the offset of a point outside the cell into this range.
        const LAST: Vec4 = Vec4::splat(1.0 - f32::EPSILON / 2.0);
        let below = f[0].min(f[1]).min(f[2]);
        let above = LAST - f[0].max(f[1]).max(f[2]);
        if below.min(above).min_element() < 0.0 {
            self.enter(p);
            f = offset(&self.cell);
        }
        let [ux, uy, uz] = f.map(|f| f * f * (3.0 - 2.0 * f));
        let mix = |a: Vec4, b: Vec4, u: Vec4| a + (b - a) * u;
        let [a, b, c, d] = [0, 1, 2, 3].map(|i| {
            let [start, change] = self.edges[i];
            start + change * ux
        });
        mix(mix(a, b, uy), mix(c, d, uy), uz)
    }

    /// Moves to the cells of four points. Most samples stay in their cells.
    #[cold]
    #[inline(never)]
    fn enter(&mut self, p: &Points) {
        let cell = p.map(Vec4::floor);
        let same = |axis: usize| cell[axis].cmpeq(self.cell[axis].wwww());
        if (same(0) & same(1) & same(2)).all() {
            // Four rays often follow the one before them into its cell.
            self.edges = self.edges.map(|edge| edge.map(|v| v.wwww()));
        } else {
            let [x, y, z] = cell.map(|axis| axis.to_array().map(|v| v as i32));
            // One corner of all four cells at a time, so that the compiler can hash them together.
            let corner = |dx: i32, dy: i32, dz: i32| {
                let hash = |i: usize| {
                    let (x, y) = (x[i].wrapping_add(dx), y[i].wrapping_add(dy));
                    hash3(x, y, z[i].wrapping_add(dz))
                };
                Vec4::new(hash(0), hash(1), hash(2), hash(3))
            };
            self.edges = [(0, 0), (1, 0), (0, 1), (1, 1)].map(|(dy, dz)| {
                let start = corner(0, dy, dz);
                [start, corner(1, dy, dz) - start]
            });
        }
        self.cell = cell;
    }
}

/// The bits of [crate::math::fbm3] at four points whose coordinates stay finite in all octaves.
#[inline(always)]
fn fbm(mut p: Points, octaves: &mut [Octave]) -> Vec4 {
    let (mut sum, mut amplitude, mut norm) = (Vec4::ZERO, 0.5f32, 0.0f32);
    for octave in octaves {
        sum += amplitude * octave.noise(&p);
        norm += amplitude;
        amplitude *= 0.5;
        p = [p[0] * 2.03 + 13.7, p[1] * 2.03 + -7.3, p[2] * 2.03 + 5.1];
    }
    sum / norm
}

/// The lattice cells last visited by one step of the march.
struct Cells {
    body: [Octave; 4],
    detail: [Octave; 2],
}

impl Cells {
    const NOWHERE: Self = Self {
        body: [Octave::NOWHERE; 4],
        detail: [Octave::NOWHERE; 2],
    };
}

/// Whether results made from this vector stay finite.
fn near(v: Vec3) -> bool {
    v.abs().cmplt(Vec3::splat(1e6)).all()
}

/// Computes the sky of one prepared frame for a batch of samples. Neighboring rays share most
/// of the cloud noise, but shading sees one ray at a time. So this runs when the batch is
/// traced, and the skies wait on the same thread until each sample is shaded.
pub(super) struct Skies<'a> {
    scene: &'a SunsetPoleCloudsScene,
    time_sec: f32,
    samples: u32,
    /// Tells this frame from every other one in [AHEAD].
    frame: u64,
    /// How far the wind has moved the clouds.
    advect: Vec3,
    /// From a step to the point that shades it.
    sunward: Vec3,
}

impl<'a> Skies<'a> {
    /// None if the scene has extreme values or the frames have no number left.
    pub(super) fn new(scene: &'a SunsetPoleCloudsScene, cfg: &RenderConfig) -> Option<Self> {
        // Not every target has 64-bit atomics.
        static LAST: Mutex<u64> = Mutex::new(0);
        Self::numbered(&LAST, scene, cfg)
    }

    fn numbered(
        last: &Mutex<u64>,
        scene: &'a SunsetPoleCloudsScene,
        cfg: &RenderConfig,
    ) -> Option<Self> {
        let frame = next_frame(last)?;
        let time_sec = cfg.time_sec();
        let advect = scene.wind.base_velocity * (time_sec * 0.65);
        let sunward = scene.lighting.sun_dir * 4.5;
        let clouds = &scene.clouds;
        let usual = [
            advect,
            sunward,
            scene.lighting.sun_color,
            Vec3::new(clouds.base_altitude, clouds.top_altitude, clouds.coverage),
        ];
        (usual.into_iter().all(near) && time_sec < 1e6).then_some(Self {
            scene,
            time_sec,
            samples: cfg.samples,
            frame,
            advect,
            sunward,
        })
    }

    /// The sky behind a ray, with the bits of [SunsetPoleCloudsScene::shade_sky].
    #[inline]
    pub(super) fn shade(&self, ray: &Ray, id: SampleId) -> (Vec3, f32) {
        let bits = |ray: &Ray| [ray.origin, ray.dir].map(|v| v.to_array().map(f32::to_bits));
        let ahead = AHEAD.with_borrow(|(stride, ahead)| ahead[place(*stride, id)]);
        if ahead.frame == self.frame && bits(&ahead.ray) == bits(ray) {
            return (ahead.sky.truncate(), ahead.sky.w);
        }
        self.scene.shade_sky(ray, self.time_sec)
    }

    /// Computes the skies of the rays that hit nothing.
    pub(super) fn prepare(&self, rays: &[Ray], ids: &[SampleId], hits: &[Option<Hit>]) {
        // The places must differ for all samples of a batch. It holds consecutive samples of
        // a row, or with a shutter one sample of consecutive pixels.
        let across = matches!(ids, [a, b, ..] if a.sample == b.sample);
        let stride = if across { 1 } else { self.samples };
        let mut open = [(0, NO_RAY); BATCH];
        let mut count = 0;
        for ((ray, id), _) in (rays.iter().zip(ids).zip(hits))
            .filter(|((ray, _), hit)| hit.is_none() && near(ray.origin) && near(ray.dir))
            .take(BATCH)
        {
            open[count] = (place(stride, *id), *ray);
            count += 1;
        }
        let open = &open[..count];
        let mut marches = [March::default(); GROUPS];
        let marches = &mut marches[..count.div_ceil(4)];
        for (march, open) in marches.iter_mut().zip(open.chunks(4)) {
            // The lanes that are left repeat the last ray.
            let rays = std::array::from_fn(|i| open[i.min(open.len() - 1)].1);
            *march = self.start(rays);
        }
        self.march(marches);
        AHEAD.with_borrow_mut(|(last, ahead)| {
            *last = stride;
            for (march, open) in marches.iter().zip(open.chunks(4)) {
                for (&(place, ray), sky) in open.iter().zip(self.behind(march)) {
                    let frame = self.frame;
                    ahead[place] = Ahead { frame, ray, sky };
                }
            }
        });
    }

    /// Four rays before their first step.
    fn start(&self, rays: [Ray; 4]) -> March {
        let dir = lanes_of(rays.map(|ray| ray.dir));
        let sun_dir = self.scene.lighting.sun_dir;
        let steps = rays.map(|ray| self.scene.cloud_steps(&ray).unwrap_or((0.0, 0.0)));
        March {
            origin: lanes_of(rays.map(|ray| ray.origin)),
            dir,
            sun_dot: dir[0] * sun_dir.x + dir[1] * sun_dir.y + dir[2] * sun_dir.z,
            start: Vec4::from_array(steps.map(|(start, _)| start)),
            step: Vec4::from_array(steps.map(|(_, step)| step)),
            light: [Vec4::ZERO; 3],
            trans: Vec4::ONE,
        }
    }

    /// The operations of [SunsetPoleCloudsScene::behind_clouds]. Returns Beauty and Clay of
    /// each ray. Far from the sun, its halo is too weak to change the color of the sky.
    fn behind(&self, march: &March) -> [Vec4; 4] {
        let lighting = &self.scene.lighting;
        let height = march.dir[1];
        let t = smoothstep4(-0.05, 0.55, height);
        let mut sky = [0, 1, 2]
            .map(|axis| lighting.sky_horizon[axis] * (1.0 - t) + lighting.sky_zenith[axis] * t);
        let sun_dot = march.sun_dot.clamp(Vec4::ZERO, Vec4::ONE);
        // The halo is less than 2.3 times this power. Light below 2^-25 of a color rounds away.
        let glow = sun_dot * sun_dot * sun_dot;
        let glow = (glow * glow) * (glow * glow);
        const FAINT: f32 = 1.0 / (1 << 27) as f32;
        let faint = |axis: usize| (lighting.sun_color[axis].abs() * glow).cmplt(sky[axis] * FAINT);
        if !(faint(0) & faint(1) & faint(2)).all() {
            let power = |y| Vec4::from_array(sun_dot.to_array().map(|x| powf(x, y)));
            let mut halo = power(12.0) * 0.45;
            // Below, the second power is less than 2^-26 of the first.
            if sun_dot.max_element() >= 0.79 {
                halo += power(96.0) * 1.8;
            }
            for (axis, sky) in sky.iter_mut().enumerate() {
                *sky += lighting.sun_color[axis] * halo;
            }
        }
        let ground = 0.16 + (0.34 - 0.16) * smoothstep4(-0.1, 0.65, height);
        let clay = 0.62 + (ground - 0.62) * march.trans;
        let [r, g, b] = [0, 1, 2].map(|axis| sky[axis] * march.trans + march.light[axis]);
        let rays = Mat4::from_cols(r, g, b, clay).transpose();
        [rays.x_axis, rays.y_axis, rays.z_axis, rays.w_axis]
    }

    /// The operations of [SunsetPoleCloudsScene::march_clouds], one step of all rays after the
    /// other. At the same step, neighboring rays mostly sample the same lattice cells.
    fn march(&self, marches: &mut [March]) {
        thread_local! {
            static CELLS: RefCell<[[Cells; 2]; CLOUD_STEPS]> = const {
                RefCell::new([const { [Cells::NOWHERE; 2] }; CLOUD_STEPS])
            };
        }
        if marches.iter().all(|march| march.step == Vec4::ZERO) {
            return;
        }
        let exp = |v: Vec4| Vec4::from_array(v.to_array().map(exp));
        let phase = |march: &March| 0.55 + (1.75 - 0.55) * smoothstep4(-0.3, 0.95, march.sun_dot);
        let mut phases = [Vec4::ZERO; GROUPS];
        for (slot, march) in phases.iter_mut().zip(&*marches) {
            *slot = phase(march);
        }
        let mut points = [[Vec4::ZERO; 3]; GROUPS];
        let mut densities = [Vec4::ZERO; GROUPS];
        let mut dense = [(0, Vec4::ZERO); GROUPS];
        CELLS.with_borrow_mut(|cells| {
            for (i, [on_ray, toward_sun]) in cells.iter_mut().enumerate() {
                for (p, march) in points.iter_mut().zip(&*marches) {
                    let t = march.start + (i as f32 + 0.5) * march.step;
                    *p = [0, 1, 2].map(|axis| march.origin[axis] + march.dir[axis] * t);
                }
                self.densities(&points[..marches.len()], on_ray, &mut densities);
                // Collects the groups in which a ray meets dense clouds. A ray ends when hardly
                // any light is left. Zero leaves the other rays as they are.
                let mut count = 0;
                for (group, march) in marches.iter().enumerate() {
                    let d = densities[group];
                    let counts = d.cmpgt(const { Vec4::splat(0.002) })
                        & march.trans.cmpge(const { Vec4::splat(0.04) });
                    let d = Vec4::select(counts, d, Vec4::ZERO);
                    dense[count] = (group, d);
                    points[count] = [0, 1, 2].map(|axis| points[group][axis] + self.sunward[axis]);
                    count += usize::from(d.max_element() > 0.0);
                }
                self.densities(&points[..count], toward_sun, &mut densities);
                for (&(group, d), &d_sun) in dense[..count].iter().zip(&densities) {
                    let march = &mut marches[group];
                    let beer = exp(-d_sun * 2.4);
                    let warm = 0.55 * beer * phases[group];
                    let cool = 1.0 - beer * 0.6;
                    let attenuation = exp(-d * march.step * 0.18);
                    for (axis, light) in march.light.iter_mut().enumerate() {
                        let sun_color = self.scene.lighting.sun_color[axis];
                        let lit = sun_color * warm + CLOUD_SHADOW[axis] * cool;
                        *light += march.trans * (lit * (1.0 - attenuation));
                    }
                    march.trans *= attenuation;
                }
            }
        });
    }

    /// The density of the clouds at many points, with the bits of
    /// [CloudField::density](crate::field::CloudField::density).
    #[inline(never)]
    fn densities(&self, points: &[Points], cells: &mut Cells, densities: &mut [Vec4; GROUPS]) {
        // Leaves room for rounding where a bound shows that the density is zero.
        const HEADROOM: f32 = 1e-4;
        const LIMIT: Vec4 = Vec4::splat(1.5);
        let clouds = &self.scene.clouds;
        let (base, top) = (clouds.base_altitude, clouds.top_altitude);
        let threshold = 1.0 - clouds.coverage;
        let scale = clouds.density_scale.max(0.0);
        let rise = self.time_sec * 0.03;
        for (&[x, y, z], density) in points.iter().zip(densities) {
            *density = Vec4::ZERO;
            let (above, below) = (y - base, y - top);
            let inside = above.cmpgt(Vec4::ZERO) & below.cmplt(Vec4::ZERO);
            let h = above / (top - base);
            let height_profile = smoothstep4(0.0, 0.18, h) * (1.0 - smoothstep4(0.62, 1.0, h));
            let height_profile = Vec4::select(inside, height_profile, Vec4::NEG_INFINITY);
            // Both noise terms lie in [0, 1]. Skip each one that cannot lift the density above
            // zero.
            if (height_profile - threshold).max_element() < -HEADROOM {
                continue;
            }
            let q = [
                (x - self.advect.x) * 0.018,
                (y - self.advect.y) * 0.018,
                (z - self.advect.z) * 0.018,
            ];
            let body = fbm(q, &mut cells.body) * height_profile - threshold;
            if body.max_element() < -HEADROOM {
                continue;
            }
            let q = [q[0] * 2.7 + 0.0, q[1] * 2.7 + rise, q[2] * 2.7 + 0.0];
            let raw = body - 0.18 * (1.0 - fbm(q, &mut cells.detail));
            let scaled = raw * scale;
            let scaled = Vec4::select(scaled.cmplt(LIMIT), scaled, LIMIT);
            *density = Vec4::select(raw.cmpgt(Vec4::ZERO), scaled, Vec4::ZERO);
        }
    }
}

#[cfg(test)]
mod tests {
    use glam::Quat;

    use super::*;
    use crate::math::{hash2, value_noise3};

    fn frame(frame: u32, samples: u32) -> RenderConfig {
        RenderConfig {
            width: 64,
            height: 36,
            frame,
            fps: 30,
            samples,
        }
    }

    /// The bits of Beauty and Clay. All NaN are alike, because their signs depend on the CPU.
    fn bits((beauty, clay): (Vec3, f32)) -> [u32; 4] {
        let bits = |v: f32| if v.is_nan() { f32::NAN } else { v }.to_bits();
        beauty.extend(clay).to_array().map(bits)
    }

    /// Consecutive samples of a row, three per pixel.
    fn ids(first: u32, count: usize) -> Vec<SampleId> {
        let id = |i| SampleId {
            x: i / 3,
            y: 7,
            sample: i % 3,
        };
        (first..first + count as u32).map(id).collect()
    }

    /// Rays of all kinds. A third of them passes below or above the clouds.
    fn rays(seed: i32, count: usize) -> Vec<Ray> {
        let ray = |i: usize| {
            let random =
                |k: i32, low: f32, high: f32| low + (high - low) * hash2(seed * 1000 + i as i32, k);
            let height = [random(0, -3.0, 9.0), random(0, 20.0, 70.0)][usize::from(i % 4 == 3)];
            let up = [random(1, 0.02, 0.9), random(1, -0.2, 0.05)][usize::from(i % 5 == 4)];
            Ray {
                origin: Vec3::new(random(2, -8.0, 8.0), height, random(3, -8.0, 8.0)),
                dir: Vec3::new(random(4, -1.0, 1.0), up, random(5, -1.0, 1.0)).normalize(),
            }
        };
        (0..count).map(ray).collect()
    }

    #[test]
    fn noise_matches_single_points_in_and_between_cells() {
        // On and beside the faces of cells, close to zero, and beyond the integers of f32 and i32.
        let edges = [
            0.0, 1e-30, 1e-9, 0.99999994, 1.0, 1.0000001, 7.25, 8388607.5, 8388609.0, 2.147e9, 3e9,
            1e12,
        ];
        let mut octave = Octave::NOWHERE;
        let mut points = [Vec3::ZERO; 4];
        let (mut stays, mut follows, mut moves) = (0, 0, 0);
        for i in 0..30_000 {
            let last = points[3];
            for (lane, p) in points.iter_mut().enumerate() {
                let random = |k: i32| hash2(i, lane as i32 * 8 + k);
                let edge = |axis: i32| {
                    let edge = edges[(random(axis) * edges.len() as f32) as usize];
                    [edge, -edge][usize::from(random(axis + 3) < 0.5)]
                };
                let away = Vec3::from([0, 1, 2].map(random)) - 0.5;
                *p = match i % 6 {
                    // In the cell of the last point.
                    0 | 1 => last.floor() + (away + 0.5) * 0.999,
                    2 | 3 => *p + away * 0.2,
                    4 => away * 40.0,
                    _ => Vec3::from([0, 1, 2].map(edge)),
                };
            }
            let before = octave.cell;
            let noise = octave.noise(&lanes_of(points));
            let expected = points.map(|p| value_noise3(p).to_bits());
            assert_eq!(noise.to_array().map(f32::to_bits), expected, "{points:?}");
            if octave.cell == before {
                stays += 1;
            } else if octave.cell == before.map(|axis| axis.wwww()) {
                follows += 1;
            } else {
                moves += 1;
            }
        }
        let fewest = stays.min(follows).min(moves);
        assert!(fewest > 3000, "{stays} {follows} {moves}");
    }

    #[test]
    fn densities_match_single_points() {
        let mut scene = SunsetPoleCloudsScene::new();
        let (base, top) = (scene.clouds.base_altitude, scene.clouds.top_altitude);
        // On the limits of the layer and just inside.
        let limits = [
            base,
            f32::from_bits(base.to_bits() + 1),
            top,
            f32::from_bits(top.to_bits() - 1),
        ];
        let coverages = [0.62, 0.9, 1.05, 1.3, 0.2, 0.0, -0.5].map(|coverage| (coverage, 0.32));
        let scales = [4.0, 0.0, -1.0, f32::INFINITY, f32::NAN].map(|scale| (0.62, scale));
        let mut cells = Cells::NOWHERE;
        let (mut thick, mut capped) = (0, 0);
        for (kind, (coverage, density_scale)) in coverages.into_iter().chain(scales).enumerate() {
            scene.clouds.coverage = coverage;
            scene.clouds.density_scale = density_scale;
            for i in 0..600 {
                let cfg = frame([0, 420, 899, 100_000][i % 4], 1);
                let skies = Skies::new(&scene, &cfg).unwrap();
                let points: [[Vec3; 4]; GROUPS] = std::array::from_fn(|group| {
                    let random = |k: usize, size: f32| {
                        (hash2((kind * 1000 + i) as i32, (group * 32 + k) as i32) - 0.5) * size
                    };
                    let center =
                        Vec3::new(random(0, 600.0), 40.0 + random(1, 50.0), random(2, 600.0));
                    // The points of neighboring rays lie close together.
                    let size = [0.4, 60.0][group % 2];
                    std::array::from_fn(|lane| {
                        let away = [0, 1, 2].map(|axis| random(4 + lane * 4 + axis, size));
                        let mut p = center + Vec3::from(away);
                        if group == 5 {
                            p.y = limits[lane];
                        }
                        p
                    })
                });
                let count = GROUPS - i % 3;
                let mut densities = [Vec4::NAN; GROUPS];
                skies.densities(&points.map(lanes_of)[..count], &mut cells, &mut densities);
                for (points, densities) in points[..count].iter().zip(densities) {
                    let density = |p| scene.clouds.density(p, &scene.wind, cfg.time_sec());
                    let expected = points.map(density);
                    let bits = |d: [f32; 4]| d.map(f32::to_bits);
                    assert_eq!(bits(densities.to_array()), bits(expected), "{points:?}");
                    thick += expected.iter().filter(|d| **d > 0.0).count();
                    capped += expected.iter().filter(|d| **d == 1.5).count();
                }
            }
        }
        assert!(thick > 30_000, "{thick} points in clouds");
        assert!(capped > 3000, "{capped} points of the highest density");
    }

    #[test]
    fn extreme_scenes_and_rays_are_shaded_one_by_one() {
        let cfg = frame(60, 1);
        let changes: [fn(&mut SunsetPoleCloudsScene); 8] = [
            |scene| scene.wind.base_velocity.x = 1e9,
            |scene| scene.wind.base_velocity.z = f32::NAN,
            |scene| scene.lighting.sun_dir.y = f32::INFINITY,
            |scene| scene.lighting.sun_color.z = f32::INFINITY,
            |scene| scene.lighting.sun_color.x = f32::NAN,
            |scene| scene.clouds.coverage = f32::INFINITY,
            |scene| scene.clouds.base_altitude = f32::NEG_INFINITY,
            |scene| scene.clouds.top_altitude = f32::NAN,
        ];
        for change in changes {
            let mut scene = SunsetPoleCloudsScene::new();
            change(&mut scene);
            assert!(Skies::new(&scene, &cfg).is_none());
        }
        let scene = SunsetPoleCloudsScene::new();
        let skies = Skies::new(&scene, &cfg).unwrap();
        let ray = |origin, dir| Ray { origin, dir };
        let up = Vec3::new(0.3, 0.4, -0.2);
        let rays = [
            ray(Vec3::ZERO, up),
            ray(Vec3::X * 2e6, up),
            ray(Vec3::ZERO, Vec3::new(1e7, 0.4, 0.0)),
            ray(Vec3::ZERO, Vec3::new(f32::INFINITY, 0.4, 0.0)),
        ];
        let ids = ids(0, rays.len());
        skies.prepare(&rays, &ids, &[None; 4]);
        assert_eq!(kept(&skies), 1);
        for (ray, id) in rays.iter().zip(ids) {
            let expected = scene.shade_sky(ray, cfg.time_sec());
            assert_eq!(bits(skies.shade(ray, id)), bits(expected), "{ray:?}");
        }
    }

    fn kept(skies: &Skies) -> usize {
        AHEAD.with_borrow(|(_, ahead)| ahead.iter().filter(|a| a.frame == skies.frame).count())
    }

    #[test]
    fn skies_computed_together_match_single_ones() {
        let mut scene = SunsetPoleCloudsScene::new();
        let (mut hazy, mut opaque) = (0, 0);
        // Only the last clouds are thick enough to end a march early.
        for (number, density_scale) in [(0, 0.32), (420, 0.32), (150, 4.0)] {
            scene.clouds.density_scale = density_scale;
            let cfg = frame(number, 3);
            for (seed, count) in (0..).zip([1, 2, 3, 4, 5, 31, 63, 64, 65, 200, 0].repeat(4)) {
                let skies = Skies::new(&scene, &cfg).unwrap();
                let (mut rays, ids) = (rays(seed, count), ids(seed as u32 * 50, count));
                if seed % 4 == 3 {
                    // None of them crosses the clouds, although some start there.
                    rays.iter_mut().for_each(|ray| ray.dir.y = -ray.dir.y.abs());
                }
                skies.prepare(&rays, &ids, &vec![None; count]);
                assert_eq!(kept(&skies), count.min(BATCH));
                for (ray, id) in rays.iter().zip(ids) {
                    let sky = scene.shade_sky(ray, cfg.time_sec());
                    assert_eq!(bits(skies.shade(ray, id)), bits(sky), "{ray:?}");
                    let (_, trans) = scene.march_clouds(ray, cfg.time_sec());
                    hazy += usize::from(trans < 1.0);
                    opaque += usize::from(trans < 0.04);
                }
            }
        }
        assert!(hazy > 1000 && opaque > 50, "{hazy} hazy, {opaque} opaque");
    }

    #[test]
    fn a_batch_of_one_sample_per_pixel_keeps_all_its_skies() {
        let scene = SunsetPoleCloudsScene::new();
        // With an even number of samples, the places of a batch of consecutive samples
        // would collide.
        for samples in [2, 4, 64, 70] {
            let cfg = frame(0, samples);
            let skies = Skies::new(&scene, &cfg).unwrap();
            let ids: Vec<_> = (0..BATCH as u32)
                .map(|x| SampleId { x, y: 7, sample: 1 })
                .collect();
            let rays = rays(1, BATCH);
            skies.prepare(&rays, &ids, &[None; BATCH]);
            assert_eq!(kept(&skies), BATCH, "{samples} spp");
            for (ray, id) in rays.iter().zip(ids) {
                let sky = scene.shade_sky(ray, cfg.time_sec());
                assert_eq!(bits(skies.shade(ray, id)), bits(sky), "{ray:?}");
            }
        }
    }

    #[test]
    fn colors_behind_clouds_match_single_rays() {
        fn check(scene: &SunsetPoleCloudsScene, seed: i32, dir: impl Fn(i32) -> Vec3) {
            let skies = Skies::new(scene, &frame(0, 1)).unwrap();
            let rays = [0, 1, 2, 3].map(|lane| Ray {
                origin: Vec3::ZERO,
                dir: dir(lane),
            });
            // A third of the rays pass between the clouds.
            let clouds = [0, 1, 2, 3].map(|lane| match seed % 3 {
                0 => (Vec3::ZERO, 1.0),
                _ => {
                    let random = |k| hash2(seed, 100 + 10 * lane + k);
                    (Vec3::from([0, 1, 2].map(random)), random(3))
                }
            });
            let march = March {
                light: lanes_of(clouds.map(|(light, _)| light)),
                trans: Vec4::from(clouds.map(|(_, trans)| trans)),
                ..skies.start(rays)
            };
            let skies = skies.behind(&march);
            for ((sky, ray), (light, trans)) in skies.iter().zip(&rays).zip(clouds) {
                let expected = scene.behind_clouds(ray, light, trans);
                assert_eq!(bits((sky.truncate(), sky.w)), bits(expected), "{ray:?}");
            }
        }
        let mut scene = SunsetPoleCloudsScene::new();
        let sun = scene.lighting.sun_dir;
        let across = sun.any_orthonormal_vector();
        // Around both limits and the sun, and everywhere else. The lanes of every fifth group
        // differ.
        for i in 0..10_000 {
            check(&scene, i, |lane| {
                let random = |k| 2.0 * hash2(i, 10 * lane + k) - 1.0;
                let cos = match if i % 5 == 4 { lane } else { i % 5 } {
                    0 => 0.79 + 1e-3 * random(0),
                    1 => 0.17 + 0.03 * random(0),
                    2 => 1.0 - 1e-3 * random(0).abs(),
                    _ => random(0),
                };
                let turn = Quat::from_axis_angle(sun, std::f32::consts::PI * random(1));
                sun * cos + turn * across * (1.0 - cos * cos).sqrt()
            });
        }
        // Closely around the limit of the second power.
        for i in -2500..2500 {
            check(&scene, i, |lane| {
                let cos = 0.79f32.to_bits().wrapping_add_signed(4 * i + lane);
                Vec3::X * (f32::from_bits(cos) / sun.x)
            });
        }
        let special = [Vec3::ZERO, -sun, sun, 2.0 * sun];
        check(&scene, 1, |lane| special[lane as usize]);
        let anywhere = |i| {
            move |lane: i32| {
                let random = |k| 2.0 * hash2(i, 10 * lane + k) - 1.0;
                Vec3::from([0, 1, 2].map(random)).normalize()
            }
        };
        // A sun of one color.
        for color in Vec3::AXES {
            scene.lighting.sun_color = color;
            for i in 0..100 {
                check(&scene, i, anywhere(i));
            }
        }
        // Colors that a caller may choose.
        let finite = [0.0, -0.0, 1e-30, 1e-9, -4.2, 9e5];
        for sun_color in finite {
            for sky in finite.into_iter().chain([1e30, f32::INFINITY, f32::NAN]) {
                scene.lighting.sun_color = Vec3::splat(sun_color);
                scene.lighting.sky_horizon = Vec3::splat(sky);
                scene.lighting.sky_zenith = Vec3::splat(0.5 * sky);
                for i in 0..100 {
                    check(&scene, i, anywhere(i));
                }
            }
        }
    }

    #[test]
    fn a_sky_is_used_only_for_its_frame_and_ray() {
        let scene = SunsetPoleCloudsScene::new();
        let mut other = SunsetPoleCloudsScene::new();
        other.clouds.coverage = 0.8;
        let cfg = frame(90, 3);
        let (rays, ids) = (rays(1, 64), ids(0, 64));
        let hits = [None; 64];
        // The same samples and rays at the same time, in two scenes.
        let skies = Skies::new(&scene, &cfg).unwrap();
        let others = Skies::new(&other, &cfg).unwrap();
        skies.prepare(&rays, &ids, &hits);
        others.prepare(&rays[..40], &ids[..40], &hits[..40]);
        let mut different = 0;
        for (i, (ray, id)) in rays.iter().zip(&ids).enumerate() {
            let expected = bits(scene.shade_sky(ray, cfg.time_sec()));
            let another = bits(other.shade_sky(ray, cfg.time_sec()));
            assert_eq!(bits(skies.shade(ray, *id)), expected, "{ray:?}");
            assert_eq!(bits(others.shade(ray, *id)), another, "{ray:?}");
            different += usize::from(i < 40 && expected != another);
        }
        assert!(different > 10, "{different} skies differ");
        // Another ray of the same sample. Rays of a pinhole camera differ only in direction.
        for (i, id) in ids.iter().enumerate() {
            let Ray { origin, dir } = rays[(i + 1) % 64];
            for ray in [
                Ray { origin, dir },
                Ray { origin, ..rays[i] },
                Ray { dir, ..rays[i] },
            ] {
                let expected = bits(scene.shade_sky(&ray, cfg.time_sec()));
                assert_eq!(bits(skies.shade(&ray, *id)), expected, "{ray:?}");
            }
        }
    }

    #[test]
    fn no_two_frames_share_a_number() {
        let scene = SunsetPoleCloudsScene::new();
        let mut other = SunsetPoleCloudsScene::new();
        other.clouds.coverage = 0.8;
        let cfg = frame(90, 3);
        let (rays, ids) = (rays(1, 64), ids(0, 64));
        // More frames later than 32 bits can count, old skies still wait on this thread.
        let last = Mutex::new(1 << 40);
        let skies = Skies::numbered(&last, &scene, &cfg).unwrap();
        skies.prepare(&rays, &ids, &[None; 64]);
        *last.lock().unwrap() += u64::from(u32::MAX);
        let later = Skies::numbered(&last, &other, &cfg).unwrap();
        assert_eq!(later.frame - skies.frame, 1 << 32);
        assert_eq!((kept(&skies), kept(&later)), (64, 0));
        for (ray, id) in rays.iter().zip(ids) {
            let expected = other.shade_sky(ray, cfg.time_sec());
            assert_eq!(bits(later.shade(ray, id)), bits(expected), "{ray:?}");
        }
        // After the last number, each sky is computed by itself.
        let last = Mutex::new(u64::MAX - 2);
        let frames = [0; 5].map(|_| Skies::numbered(&last, &scene, &cfg).map(|s| s.frame));
        let [a, b] = [u64::MAX - 1, u64::MAX].map(Some);
        assert_eq!(frames, [a, b, None, None, None]);
    }
}
