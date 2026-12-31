//! Composable physical field kernels inspired by NVIDIA Warp's modular design,
//! implemented in strictly CUDA-independent Rust with SoA layouts.

use std::convert::Infallible;
use std::ops::{Mul, Sub};

use glam::{Vec2, Vec3, Vec4};

use crate::backend::{ComputeBackend, CpuRayonBackend};
use crate::math::portable::{cos, simd::fbm3x4, sin};
use crate::math::{fbm2, fbm3, smoothstep, smoothstep4, Fbm3Batch, Fbm3Slots, Vec3SoA};

/// Time-evolving 3D wind velocity field with synoptic drift and turbulent gusts.
#[derive(Debug, Clone, Copy)]
pub struct WindField {
    pub base_velocity: Vec3,
    pub gust_amplitude: f32,
    pub gust_frequency_hz: f32,
    pub turbulence_scale: f32,
}

impl WindField {
    /// Evaluates the instantaneous wind vector at world position p and time t (seconds).
    #[inline]
    pub fn sample(&self, p: Vec3, t: f32) -> Vec3 {
        self.scattered(t)(p)
    }

    /// Scattered particles share the gust but rarely share lattice corners.
    #[inline]
    fn scattered(self, t: f32) -> impl Fn(Vec3) -> Vec3 {
        // One lane for each velocity component. The last lane is spare.
        self.sampler(t, |[a, b, c]| {
            let lanes = |axis: usize| Vec4::new(a[axis], b[axis], c[axis], c[axis]);
            let noise = fbm3x4(lanes(0), lanes(1), lanes(2), 2);
            [noise.x, noise.y, noise.z]
        })
    }

    /// [Self::sample] at four points, given by their X, Y and Z coordinates.
    // This repeats the operations of sampler in vector lanes. Change both.
    #[inline]
    fn scattered4(self, t: f32) -> impl Fn([Vec4; 3]) -> [Vec4; 3] {
        let air = self.frozen(t);
        move |[x, y, z]| {
            let [x, y, z] = [
                x * air.scale - air.offset.x,
                y * air.scale - air.offset.y,
                z * air.scale - air.offset.z,
            ];
            let nx = fbm3x4(x, y, z, 2) * 2.0 - 1.0;
            let ny = fbm3x4(x + 11.3, y + 4.7, z + -8.1, 2) * 2.0 - 1.0;
            let nz = fbm3x4(x + -5.2, y + 17.1, z + 3.4, 2) * 2.0 - 1.0;
            [
                air.velocity.x + nx * air.turbulence,
                air.velocity.y + ny * 0.35 * air.turbulence,
                air.velocity.z + nz * air.turbulence,
            ]
        }
    }

    /// Fix the time in seconds for a batch of nearby points. Pass `wind.at_time(t)`
    /// to [Cloth::step_with](crate::cloth::Cloth::step_with) to compute the gust once
    /// and reuse lattice corners between vertices. This gives the same bits as
    /// [Self::sample] for any query order. For scattered points use [Self::sample].
    pub fn at_time(self, t: f32) -> impl Fn(Vec3) -> Vec3 + Send + Sync {
        // One memo per velocity component on each worker. Corners depend only on
        // integer coordinates, so they can be shared across frames and wind fields.
        thread_local! {
            static NOISE: [Fbm3Slots<2, 1>; 3] = const { [const { Fbm3Slots::new() }; 3] };
        }
        self.sampler(t, |[a, b, c]| {
            NOISE.with(|[x, y, z]| [x.sample(a), y.sample(b), z.sample(c)])
        })
    }

    /// The parts of the field that depend on time but not on the position.
    #[inline]
    pub(crate) fn frozen(self, t: f32) -> FrozenWind {
        let phase = t * self.gust_frequency_hz * std::f32::consts::TAU;
        let gust = 0.55 * sin(phase) + 0.30 * sin(phase * 1.73 + 1.1) + 0.15 * cos(phase * 3.1);
        let dir = self.base_velocity.normalize_or_zero();
        FrozenWind {
            velocity: self.base_velocity + dir * (gust * self.gust_amplitude),
            offset: self.base_velocity * (t * 0.15),
            scale: self.turbulence_scale,
            turbulence: 0.35 * self.gust_amplitude,
        }
    }

    // The GPU kernel in src/gpu/particles.wgsl repeats these operations. Change both.
    #[inline]
    fn sampler(self, t: f32, noise: impl Fn([Vec3; 3]) -> [f32; 3]) -> impl Fn(Vec3) -> Vec3 {
        let air = self.frozen(t);
        move |p| {
            let turb_p = p * air.scale - air.offset;
            let [nx, ny, nz] = noise([
                turb_p,
                turb_p + Vec3::new(11.3, 4.7, -8.1),
                turb_p + Vec3::new(-5.2, 17.1, 3.4),
            ])
            .map(|n| n * 2.0 - 1.0);
            air.velocity + Vec3::new(nx, ny * 0.35, nz) * air.turbulence
        }
    }

    /// Wind speed at the origin relative to the base speed, clamped to [0.2, 2.5].
    /// Useful for driving cable sway.
    #[inline]
    pub fn gust_envelope(&self, t: f32) -> f32 {
        let v = self.sample(Vec3::ZERO, t).length();
        let base = self.base_velocity.length().max(0.1);
        (v / base).clamp(0.2, 2.5)
    }
}

/// A [WindField] at one instant.
pub(crate) struct FrozenWind {
    pub velocity: Vec3,
    pub offset: Vec3,
    pub scale: f32,
    pub turbulence: f32,
}

/// Shoreline wave height and foam field combining directional swells and capillary ripples.
#[derive(Debug, Clone, Copy)]
pub struct WaveField {
    pub amplitude: f32,
    pub wavelength: f32,
    pub speed: f32,
    pub direction: Vec2,
}

/// Swells, ripples and foam at one instant. Build with [WaveField::at_time].
#[derive(Debug, Clone, Copy)]
pub struct WaveFrame {
    amplitude: f32,
    max_ripple: f32,
    max_height: f32,
    primary: Swell,
    secondary: Swell,
    ripple_offset: Vec2,
    foam_offset: Vec2,
}

#[derive(Debug, Clone, Copy)]
struct Swell {
    direction: Vec2,
    wave_number: f32,
    phase_offset: f32,
}

impl Swell {
    #[inline]
    fn sine(&self, xz: Vec2) -> f32 {
        // Folding the wave number into the direction changes the rounding.
        sin(xz.dot(self.direction) * self.wave_number - self.phase_offset)
    }
}

impl WaveField {
    /// Prepare the swells and texture offsets once for many queries at `t` seconds.
    #[inline]
    pub fn at_time(&self, t: f32) -> WaveFrame {
        let d = self.direction.normalize_or_zero();
        let k = std::f32::consts::TAU / self.wavelength.max(0.1);
        let phase = t * self.speed * k;
        // Centered fBM lies in [-0.5, 0.5]. Allow for roundoff and multiply
        // in evaluation order, even when the amplitude is subnormal.
        let max_ripple = 0.51 * self.amplitude.abs() * WaveFrame::RIPPLE_SCALE;
        WaveFrame {
            amplitude: self.amplitude,
            max_ripple,
            max_height: self.amplitude.abs() * (0.65 + 0.25) + max_ripple,
            primary: Swell {
                direction: d,
                wave_number: k,
                phase_offset: phase,
            },
            secondary: Swell {
                direction: Vec2::new(d.x * 0.85 - d.y * 0.52, d.x * 0.52 + d.y * 0.85),
                wave_number: k * 1.65,
                phase_offset: phase * 1.25,
            },
            ripple_offset: d * (t * 0.6),
            foam_offset: d * (t * 0.45),
        }
    }

    /// Surface elevation without evaluating the foam texture during ray marching.
    #[inline]
    pub fn height(&self, xz: Vec2, t: f32) -> f32 {
        self.at_time(t).height(xz)
    }

    /// Foam intensity in [0, 1] for surface shading.
    #[inline]
    pub fn foam(&self, xz: Vec2, t: f32) -> f32 {
        self.at_time(t).foam(xz)
    }

    /// Returns (surface_height_y, foam_intensity_0_1) at horizontal coordinate xz and time t.
    pub fn sample(&self, xz: Vec2, t: f32) -> (f32, f32) {
        let waves = self.at_time(t);
        (waves.height(xz), waves.foam(xz))
    }
}

impl WaveFrame {
    const RIPPLE_SCALE: f32 = 0.35;
    pub(crate) const RIPPLE_OCTAVES: usize = 3;

    /// Surface elevation at the frame time, with the same bits as [WaveField::height].
    #[inline]
    pub fn height(&self, xz: Vec2) -> f32 {
        let coord = Vec2::from_array(self.ripple_coord(xz.to_array()));
        self.swell(xz) + self.ripple(fbm2(coord, Self::RIPPLE_OCTAVES as u32))
    }

    /// No crest rises above this height at any point or time.
    #[inline]
    pub fn max_height(&self) -> f32 {
        self.max_height
    }

    /// Elevation without ripples, which are far more expensive.
    #[inline]
    pub(crate) fn swell(&self, xz: Vec2) -> f32 {
        self.amplitude * (0.65 * self.primary.sine(xz) + 0.25 * self.secondary.sine(xz))
    }

    /// Ripples never exceed this height above or below the swell.
    #[inline]
    pub(crate) fn max_ripple(&self) -> f32 {
        self.max_ripple
    }

    /// Where to sample the noise of the ripples, for one point or four in lanes.
    #[inline]
    pub(crate) fn ripple_coord<V>(&self, [x, z]: [V; 2]) -> [V; 2]
    where
        V: Mul<f32, Output = V> + Sub<f32, Output = V>,
    {
        [
            x * 1.4 - self.ripple_offset.x,
            z * 1.4 - self.ripple_offset.y,
        ]
    }

    /// Ripple height from [fbm2] with [Self::RIPPLE_OCTAVES] octaves at [Self::ripple_coord].
    #[inline]
    pub(crate) fn ripple<V>(&self, noise: V) -> V
    where
        V: Mul<f32, Output = V> + Sub<f32, Output = V>,
    {
        (noise - 0.5) * self.amplitude * Self::RIPPLE_SCALE
    }

    /// Foam intensity at the frame time, with the same bits as [WaveField::foam].
    #[inline]
    pub fn foam(&self, xz: Vec2) -> f32 {
        let crest = smoothstep(0.35, 0.92, self.primary.sine(xz) * 0.5 + 0.5);
        let foam_noise = fbm2(xz * 3.8 - self.foam_offset, 3);
        (crest * smoothstep(0.42, 0.78, foam_noise)).clamp(0.0, 1.0)
    }
}

/// Advected volumetric cumulus cloud field driven by a WindField.
#[derive(Debug, Clone, Copy)]
pub struct CloudField {
    pub base_altitude: f32,
    pub top_altitude: f32,
    pub coverage: f32,
    pub density_scale: f32,
}

/// Lattice cells around the last four samples of a [CloudField]. Keep one memo for each
/// series of neighbouring points, such as the same four steps of the march along adjacent
/// rays.
pub(crate) struct CloudMemo {
    body: Fbm3Batch<4>,
    detail: Fbm3Batch<2>,
}

impl CloudMemo {
    pub(crate) const fn new() -> Self {
        Self {
            body: Fbm3Batch::new(),
            detail: Fbm3Batch::new(),
        }
    }
}

impl CloudField {
    /// Leaves room for rounding where a bound shows that the density is zero.
    const HEADROOM: f32 = 1e-4;

    /// Evaluates cloud optical density at world position p and time t.
    #[inline]
    pub fn density(&self, p: Vec3, wind: &WindField, t: f32) -> f32 {
        self.density_from(p, wind, t, |q| fbm3(q, 4), |q| fbm3(q, 2))
    }

    /// Returns the bits of [Self::density] at four points for any query order. Takes their
    /// X, Y and Z coordinates.
    // This repeats the operations of density_from in vector lanes. Change both.
    #[inline]
    pub(crate) fn density_near(
        &self,
        [x, y, z]: [Vec4; 3],
        wind: &WindField,
        t: f32,
        memo: &mut CloudMemo,
    ) -> Vec4 {
        // Outside the layer the profile is far below any threshold.
        let (above, below) = (y - self.base_altitude, y - self.top_altitude);
        let inside = above.cmpgt(Vec4::ZERO) & below.cmplt(Vec4::ZERO);
        let h = above / (self.top_altitude - self.base_altitude);
        let height_profile = smoothstep4(0.0, 0.18, h) * (1.0 - smoothstep4(0.62, 1.0, h));
        let height_profile = Vec4::select(inside, height_profile, Vec4::NEG_INFINITY);
        // Skip each noise term only if it cannot lift any of the four densities.
        const EMPTY: Vec4 = Vec4::splat(-CloudField::HEADROOM);
        let threshold = 1.0 - self.coverage;
        if (height_profile - threshold).cmplt(EMPTY).all() {
            return Vec4::ZERO;
        }
        let advect = wind.base_velocity * (t * 0.65);
        let q = [
            (x - advect.x) * 0.018,
            (y - advect.y) * 0.018,
            (z - advect.z) * 0.018,
        ];
        let body = memo.body.sample(q) * height_profile - threshold;
        if body.cmplt(EMPTY).all() {
            return Vec4::ZERO;
        }
        let [x, y, z] = q;
        let q = [x * 2.7 + 0.0, y * 2.7 + t * 0.03, z * 2.7 + 0.0];
        let raw = body - 0.18 * (1.0 - memo.detail.sample(q));
        // Vector minimums handle NaN differently on each CPU. This is f32::min.
        const LIMIT: Vec4 = Vec4::splat(1.5);
        let density = raw * self.density_scale.max(0.0);
        let density = Vec4::select(density.cmplt(LIMIT), density, LIMIT);
        Vec4::select(raw.cmpgt(Vec4::ZERO), density, Vec4::ZERO)
    }

    /// Fix the time in seconds for many points along neighbouring rays. This gives the
    /// same bits as [Self::density] for any query order, but reuses lattice corners.
    pub fn at_time(self, wind: &WindField, t: f32) -> impl Fn(Vec3) -> f32 + Send + Sync {
        // Corners depend only on integer coordinates, so each worker can keep them
        // across rays, frames and cloud fields.
        thread_local! {
            static BODY: Fbm3Slots<4, 64> = const { Fbm3Slots::new() };
            static DETAIL: Fbm3Slots<2, 64> = const { Fbm3Slots::new() };
        }
        let wind = *wind;
        move |p| {
            let body = |p| BODY.with(|memo| memo.sample(p));
            let detail = |p| DETAIL.with(|memo| memo.sample(p));
            self.density_from(p, &wind, t, body, detail)
        }
    }

    #[inline]
    fn density_from(
        &self,
        p: Vec3,
        wind: &WindField,
        t: f32,
        body_noise: impl Fn(Vec3) -> f32,
        detail_noise: impl Fn(Vec3) -> f32,
    ) -> f32 {
        if p.y <= self.base_altitude || p.y >= self.top_altitude {
            return 0.0;
        }
        let h = (p.y - self.base_altitude) / (self.top_altitude - self.base_altitude);
        let height_profile = smoothstep(0.0, 0.18, h) * (1.0 - smoothstep(0.62, 1.0, h));
        // Both noise terms lie in [0, 1]. Skip each one that cannot lift the
        // density above zero.
        let threshold = 1.0 - self.coverage;
        if height_profile - threshold < -Self::HEADROOM {
            return 0.0;
        }
        let advect = wind.base_velocity * (t * 0.65);
        let q = (p - advect) * 0.018;
        let body = body_noise(q) * height_profile - threshold;
        if body < -Self::HEADROOM {
            return 0.0;
        }
        let detail = detail_noise(q * 2.7 + Vec3::new(0.0, t * 0.03, 0.0));
        let raw = body - 0.18 * (1.0 - detail);
        // Empty air stays empty at any scale, including an infinite one.
        if raw > 0.0 {
            (raw * self.density_scale.max(0.0)).min(1.5)
        } else {
            0.0
        }
    }
}

const NOT_FINITE: &str = "non-finite particle update";

/// Replaces the velocities of some particles by those after a step.
// ParticleField::step repeats these operations in vector lanes. Change both.
#[inline]
fn accelerate(
    [px, py, pz]: [&[f32]; 3],
    [vx, vy, vz]: [&mut [f32]; 3],
    dt: f32,
    acceleration: impl Fn(Vec3, Vec3) -> Vec3,
) -> Result<(), &'static str> {
    for i in 0..px.len() {
        let p = Vec3::new(px[i], py[i], pz[i]);
        let v = Vec3::new(vx[i], vy[i], vz[i]);
        let next_v = v + acceleration(p, v) * dt;
        let next_p = p + next_v * dt;
        if !next_p.is_finite() || !next_v.is_finite() {
            return Err(NOT_FINITE);
        }
        [vx[i], vy[i], vz[i]] = next_v.to_array();
    }
    Ok(())
}

/// Structure-of-Arrays (SoA) particle field for snow, sea spray, or atmospheric dust.
#[derive(Debug, Clone)]
pub struct ParticleField {
    pub positions: Vec3SoA,
    pub velocities: Vec3SoA,
    pub radii: Vec<f32>,
}

impl ParticleField {
    pub fn with_capacity(n: usize) -> Self {
        Self {
            positions: Vec3SoA::with_capacity(n),
            velocities: Vec3SoA::with_capacity(n),
            radii: Vec::with_capacity(n),
        }
    }

    pub fn push(&mut self, pos: Vec3, vel: Vec3, radius: f32) {
        self.positions.push(pos);
        self.velocities.push(vel);
        self.radii.push(radius);
    }

    pub fn len(&self) -> usize {
        self.radii.len()
    }

    pub fn is_empty(&self) -> bool {
        self.radii.is_empty()
    }

    /// Rejects an invalid time step and component arrays of different lengths.
    pub(crate) fn check_step(&self, dt: f32) -> Result<(), &'static str> {
        if !dt.is_finite() || dt < 0.0 {
            return Err("dt must be finite and nonnegative");
        }
        for field in [&self.positions, &self.velocities] {
            if [field.x.len(), field.y.len(), field.z.len()] != [self.len(); 3] {
                return Err("particle component lengths differ");
            }
        }
        Ok(())
    }

    /// Semi-implicit Euler advection under wind and gravity. For custom forces or
    /// fallible input validation use [Self::step_with]. This wrapper panics if a
    /// component length, time step or computed state is invalid.
    pub fn step(&mut self, wind: &WindField, gravity: Vec3, drag: f32, dt: f32, t: f32) {
        let (sample, sample4) = (wind.scattered(t), wind.scattered4(t));
        // The last particles of a block that do not fill four lanes.
        let rest = |p, v| gravity + (sample(p) - v) * drag;
        let update = |[px, py, pz]: [&[f32]; 3], [vx, vy, vz]: [&mut [f32]; 3]| {
            let whole = px.len() / 4 * 4;
            for i in (0..whole).step_by(4) {
                let lanes = |values: &[f32]| Vec4::from_slice(&values[i..i + 4]);
                let p = [lanes(px), lanes(py), lanes(pz)];
                let v = [lanes(vx), lanes(vy), lanes(vz)];
                let air = sample4(p);
                let mut finite = true;
                let next: [Vec4; 3] = std::array::from_fn(|axis| {
                    let acceleration = gravity[axis] + (air[axis] - v[axis]) * drag;
                    let next_v = v[axis] + acceleration * dt;
                    let next_p = p[axis] + next_v * dt;
                    finite &= next_v.is_finite() & next_p.is_finite();
                    next_v
                });
                if !finite {
                    return Err(NOT_FINITE);
                }
                for (values, next) in [&mut *vx, &mut *vy, &mut *vz].into_iter().zip(next) {
                    next.write_to_slice(&mut values[i..i + 4]);
                }
            }
            accelerate(
                [&px[whole..], &py[whole..], &pz[whole..]],
                [&mut vx[whole..], &mut vy[whole..], &mut vz[whole..]],
                dt,
                rest,
            )
        };
        self.advance(&CpuRayonBackend::new(), dt, update)
            .expect("invalid particle step");
    }

    /// Apply a pure acceleration kernel to independent SoA blocks. Velocity is
    /// updated before position. Invalid layouts and time steps fail before dispatch.
    /// A temporary velocity buffer keeps the state unchanged if a numerical
    /// failure occurs in any block.
    ///
    /// ```
    /// use symplect3d::{backend::CpuRayonBackend, field::ParticleField, glam::Vec3};
    ///
    /// let mut snow = ParticleField::with_capacity(1);
    /// snow.push(Vec3::Y * 10.0, Vec3::ZERO, 0.01);
    /// // Any pure Fn(position, velocity) -> acceleration is a kernel.
    /// snow.step_with(&CpuRayonBackend::new(), 0.5, |_, v| Vec3::NEG_Y * 9.8 - v * 0.2)?;
    /// assert_eq!(snow.velocities.get(0), Vec3::NEG_Y * 4.9);
    /// # Ok::<(), &'static str>(())
    /// ```
    pub fn step_with<B, F>(
        &mut self,
        backend: &B,
        dt: f32,
        acceleration: F,
    ) -> Result<(), &'static str>
    where
        B: ComputeBackend + ?Sized,
        F: Fn(Vec3, Vec3) -> Vec3 + Send + Sync,
    {
        self.advance(backend, dt, |positions, velocities| {
            accelerate(positions, velocities, dt, &acceleration)
        })
    }

    /// Advances by one step. `update` takes the positions of a block and replaces its
    /// velocities by the next ones.
    fn advance<B, F>(&mut self, backend: &B, dt: f32, update: F) -> Result<(), &'static str>
    where
        B: ComputeBackend + ?Sized,
        F: Fn([&[f32]; 3], [&mut [f32]; 3]) -> Result<(), &'static str> + Send + Sync,
    {
        self.check_step(dt)?;
        if dt == 0.0 || self.is_empty() {
            return Ok(());
        }
        // Zeroed memory costs nothing until the workers touch it.
        let zeros = || vec![0.0; self.velocities.len()];
        let mut next = Vec3SoA {
            x: zeros(),
            y: zeros(),
            z: zeros(),
        };
        let mut blocks: Vec<_> = self
            .positions
            .blocks_mut()
            .zip(self.velocities.blocks_mut())
            .zip(next.blocks_mut())
            .collect();
        backend.try_for_each_mut(&mut blocks, |_, (([px, py, pz], old), new)| {
            for (new, old) in new.iter_mut().zip(old) {
                new.copy_from_slice(old);
            }
            let [vx, vy, vz] = new;
            update([px, py, pz], [vx, vy, vz])
        })?;

        // The positions move only after every block has succeeded. Contiguous component arrays
        // let the compiler vectorize this update.
        let Ok(()) = backend.try_for_each_mut(&mut blocks, |_, ((positions, _), speeds)| {
            for (positions, speeds) in positions.iter_mut().zip(speeds) {
                for (position, speed) in positions.iter_mut().zip(speeds.iter()) {
                    *position += speed * dt;
                }
            }
            Ok::<(), Infallible>(())
        });
        self.velocities = next;
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fixed_time_wind_matches_direct_samples_even_when_fields_are_interleaved() {
        let wind = WindField {
            base_velocity: Vec3::new(1.5, 0.0, 0.4),
            gust_amplitude: 0.8,
            gust_frequency_hz: 0.5,
            turbulence_scale: 1.5,
        };
        let other = WindField {
            base_velocity: Vec3::ZERO,
            turbulence_scale: 12.0,
            ..wind
        };
        let bits = |v: Vec3| v.to_array().map(f32::to_bits);
        for t in [0.0, 0.25, 19.0] {
            let a = wind.at_time(t);
            let b = other.at_time(-t);
            let nearby = (-500..500).map(|i| Vec3::new(0.003, 0.002, -0.005) * i as f32);
            for p in nearby.chain([Vec3::ZERO, Vec3::splat(3e9), Vec3::splat(f32::MAX)]) {
                let expected = bits(wind.sample(p, t));
                assert_eq!(bits(a(p)), expected);
                assert_eq!(bits(b(-p)), bits(other.sample(-p, -t)));
                assert_eq!(bits(a(p)), expected);
            }
        }
    }

    #[test]
    fn wind_and_particles_evolve_deterministically() {
        let wind = WindField {
            base_velocity: Vec3::new(6.0, 0.0, 1.5),
            gust_amplitude: 2.0,
            gust_frequency_hz: 0.25,
            turbulence_scale: 0.1,
        };
        let mut pf = ParticleField::with_capacity(2);
        pf.push(Vec3::new(0.0, 5.0, 0.0), Vec3::ZERO, 0.02);
        pf.step(&wind, Vec3::new(0.0, -9.81, 0.0), 0.5, 1.0 / 30.0, 1.0);
        let p = pf.positions.get(0);
        assert!(p.x > 0.0);
        assert!(p.y < 5.0);
    }

    #[test]
    fn particle_lanes_have_the_bits_of_single_particles() {
        let wind = WindField {
            base_velocity: Vec3::new(9.5, -0.3, 2.5),
            gust_amplitude: 3.5,
            gust_frequency_hz: 0.28,
            turbulence_scale: 0.7,
        };
        // The air as the documentation of the wind defines it, one point at a time.
        let air = |p: Vec3, t: f32| {
            let air = wind.frozen(t);
            let p = p * air.scale - air.offset;
            let noise = |shift: Vec3| fbm3(p + shift, 2) * 2.0 - 1.0;
            let (x, y) = (fbm3(p, 2) * 2.0 - 1.0, noise(Vec3::new(11.3, 4.7, -8.1)));
            let z = noise(Vec3::new(-5.2, 17.1, 3.4));
            air.velocity + Vec3::new(x, y * 0.35, z) * air.turbulence
        };
        let bits = |v: &Vec3SoA| -> Vec<u32> {
            let all = v.x.iter().chain(&v.y).chain(&v.z);
            all.map(|v| v.to_bits()).collect()
        };
        let (gravity, drag, dt) = (Vec3::new(0.1, -9.81, 0.0), 6.0, 1.0 / 60.0);
        // Every number of particles left after the last four lanes, in the first block and in
        // later ones.
        for count in (1..=9).chain(253..=260).chain([1023, 5000]) {
            let mut start = ParticleField::with_capacity(count);
            for i in 0..count as i32 {
                let unit = |axis| crate::math::hash3(i, axis, 7) - 0.5;
                // Some points lie where the noise leaves its fast path or beyond the lattice.
                let reach = match i % 97 {
                    13 => 2e7,
                    57 => 1e12,
                    _ => 80.0,
                };
                let p = Vec3::new(unit(0), unit(1), unit(2)) * reach;
                start.push(p, Vec3::new(unit(3), unit(4), unit(5)) * 9.0, 0.01);
            }
            let mut expected = start.clone();
            for step in 0..3 {
                let t = step as f32 * 0.7;
                let update = |p, v| gravity + (air(p, t) - v) * drag;
                expected.step_with(&CpuRayonBackend, dt, update).unwrap();
            }
            for threads in [1, 4, 11] {
                let mut actual = start.clone();
                let pool = rayon::ThreadPoolBuilder::new().num_threads(threads);
                pool.build().unwrap().install(|| {
                    for step in 0..3 {
                        actual.step(&wind, gravity, drag, dt, step as f32 * 0.7);
                    }
                });
                let same = bits(&actual.positions) == bits(&expected.positions)
                    && bits(&actual.velocities) == bits(&expected.velocities);
                assert!(same, "{count} particles on {threads} threads");
            }
            for i in 0..count {
                let p = start.positions.get(i);
                let (actual, expected) = (wind.sample(p, 1.3), air(p, 1.3));
                assert_eq!(
                    actual.to_array().map(f32::to_bits),
                    expected.to_array().map(f32::to_bits)
                );
            }
        }
    }

    #[test]
    fn a_particle_that_overflows_in_any_lane_leaves_all_unchanged() {
        let wind = WindField {
            base_velocity: Vec3::X,
            gust_amplitude: 0.0,
            gust_frequency_hz: 1.0,
            turbulence_scale: 0.5,
        };
        // Four lanes of the second block and the particle after the last four lanes.
        for bad in [256, 257, 258, 259, 512] {
            for axis in 0..3 {
                let mut particles = ParticleField::with_capacity(513);
                for i in 0..513 {
                    let mut v = Vec3::Y;
                    v[axis] = if i == bad { f32::MAX } else { v[axis] };
                    particles.push(Vec3::X * i as f32, v, 0.01);
                }
                let before = particles.clone();
                let step = || particles.step(&wind, Vec3::ZERO, -9.0, 1.0, 0.0);
                assert!(std::panic::catch_unwind(std::panic::AssertUnwindSafe(step)).is_err());
                for i in 0..513 {
                    assert_eq!(particles.positions.get(i), before.positions.get(i));
                    assert_eq!(particles.velocities.get(i), before.velocities.get(i));
                }
            }
        }
    }

    #[test]
    fn custom_particle_kernel_advances_every_block_including_the_tail() {
        let backend = CpuRayonBackend::new();
        let mut pf = ParticleField::with_capacity(1025);
        for i in 0..1025 {
            pf.push(Vec3::X * i as f32, Vec3::Y, 0.2);
        }
        pf.step_with(&backend, 0.5, |_, v| -2.0 * v + Vec3::Z)
            .unwrap();
        for i in 0..pf.len() {
            assert_eq!(pf.velocities.get(i), Vec3::Z * 0.5);
            assert_eq!(pf.positions.get(i), Vec3::new(i as f32, 0.0, 0.25));
        }
        assert!(pf.step_with(&backend, f32::NAN, |_, _| Vec3::ZERO).is_err());
        pf.velocities.y.pop();
        assert!(pf.step_with(&backend, 1.0, |_, _| Vec3::ZERO).is_err());
    }

    #[test]
    fn numerical_failure_does_not_partially_advance_particles() {
        let mut particles = ParticleField::with_capacity(513);
        for i in 0..513 {
            particles.push(Vec3::X * i as f32, Vec3::Y, 0.01);
        }
        let result = particles.step_with(&CpuRayonBackend, 1.0, |p, _| {
            if p.x == 512.0 {
                Vec3::NAN
            } else {
                Vec3::Z
            }
        });
        assert!(result.is_err());
        for i in 0..particles.len() {
            assert_eq!(particles.positions.get(i), Vec3::X * i as f32);
            assert_eq!(particles.velocities.get(i), Vec3::Y);
        }
    }

    #[test]
    fn cloud_density_is_bounded_and_zero_outside_the_layer() {
        let wind = WindField {
            base_velocity: Vec3::X,
            gust_amplitude: 0.0,
            gust_frequency_hz: 1.0,
            turbulence_scale: 0.5,
        };
        let cloud = CloudField {
            base_altitude: 1.0,
            top_altitude: 1.5,
            coverage: 1.0,
            density_scale: 5.0,
        };
        for y in [0.0, 1.0, 1.5, 2.0] {
            assert_eq!(cloud.density(Vec3::Y * y, &wind, 0.0), 0.0);
        }
        assert!((0.0..=1.5).contains(&cloud.density(Vec3::Y * 1.25, &wind, 1.0)));
        // An infinite scale saturates the cloud without filling the clear air.
        let solid = CloudField {
            coverage: 0.62,
            density_scale: f32::INFINITY,
            ..cloud
        };
        let mut seen = [false; 2];
        for i in 0..2000 {
            let p = Vec3::new(i as f32 * 3.1, 1.0 + i as f32 * 0.00025, i as f32 * -1.7);
            let thin = CloudField {
                density_scale: 1e-3,
                ..solid
            };
            let filled = thin.density(p, &wind, 0.0) > 0.0;
            let expected = if filled { 1.5 } else { 0.0 };
            assert_eq!(solid.density(p, &wind, 0.0), expected, "{p}");
            seen[usize::from(filled)] = true;
        }
        assert_eq!(seen, [true; 2]);
    }

    #[test]
    fn skipped_cloud_noise_never_changes_the_density_bits() {
        let wind = WindField {
            base_velocity: Vec3::new(9.5, 0.0, 2.5),
            gust_amplitude: 3.5,
            gust_frequency_hz: 0.28,
            turbulence_scale: 0.08,
        };
        let (mut empty, mut filled) = (0, 0);
        // Shared by every cloud and time, like the memos of a render worker.
        let mut memo = CloudMemo::new();
        let coverages = [-0.2, 0.0, 0.38, 0.62, 1.0, 1.3, f32::NAN].map(|c| (c, 0.32));
        // These scales saturate the cloud or remove it.
        let scales = [f32::INFINITY, f32::NAN, -1.0].map(|scale| (0.62, scale));
        for (coverage, density_scale) in coverages.into_iter().chain(scales) {
            let cloud = CloudField {
                base_altitude: 22.0,
                top_altitude: 58.0,
                coverage,
                density_scale,
            };
            // Evaluate every octave, as before culling.
            let plain = |p: Vec3, t: f32| {
                let h = (p.y - 22.0) / 36.0;
                let profile = smoothstep(0.0, 0.18, h) * (1.0 - smoothstep(0.62, 1.0, h));
                let q = (p - wind.base_velocity * (t * 0.65)) * 0.018;
                let detail = fbm3(q * 2.7 + Vec3::new(0.0, t * 0.03, 0.0), 2);
                let raw = fbm3(q, 4) * profile - (1.0 - coverage) - 0.18 * (1.0 - detail);
                if h > 0.0 && h < 1.0 && raw > 0.0 {
                    (raw * density_scale.max(0.0)).min(1.5)
                } else {
                    0.0
                }
            };
            for i in 0..4000 {
                let s = i as f32;
                let p = Vec3::new(s * 1.7 - 3000.0, 22.0 + s * 0.009, s * -0.9);
                let t = s * 0.01;
                let expected = plain(p, t);
                let actual = cloud.density(p, &wind, t);
                assert_eq!(actual.to_bits(), expected.to_bits(), "{p}, {coverage}");
                // Lanes at other heights, some outside the layer, and one odd point.
                let mut odd = p;
                let value = [22.0, 58.0, 40.0, f32::NAN, f32::INFINITY][i % 5];
                odd[if i % 5 < 3 { 1 } else { i % 3 }] = value;
                let lanes = [p + Vec3::Y * 9.0, p, odd, p - Vec3::Y * 9.0];
                let points = [0, 1, 2].map(|axis| Vec4::from_array(lanes.map(|p| p[axis])));
                let near = cloud.density_near(points, &wind, t, &mut memo).to_array();
                let every = lanes.map(|p| plain(p, t));
                assert_eq!(near.map(f32::to_bits), every.map(f32::to_bits), "{lanes:?}");
                let shared = cloud.at_time(&wind, t)(p);
                assert_eq!(shared.to_bits(), expected.to_bits(), "{p}, {coverage}");
                if actual > 0.0 {
                    filled += 1;
                } else {
                    empty += 1;
                }
            }
        }
        assert!(
            empty > 4000 && filled > 4000,
            "{empty} empty, {filled} filled"
        );
    }

    #[test]
    fn prepared_waves_preserve_the_original_height_and_foam_bits() {
        for (direction, wavelength, amplitude) in [
            (Vec2::new(-0.35, -0.94), 4.6, 0.14),
            (Vec2::new(1.7, -9.0), 0.02, -0.31),
            (Vec2::ZERO, 3.0, 0.0),
            (Vec2::X, 0.45, f32::from_bits(3)),
        ] {
            let field = WaveField {
                amplitude,
                wavelength,
                speed: 1.4,
                direction,
            };
            for t in [-1.5, 0.0, 4.25, 13.0, 29.9] {
                let waves = field.at_time(t);
                for i in -100..100 {
                    let xz = Vec2::new(i as f32 * 0.39, 2.5 - i as f32 * 0.61);
                    // Original pointwise formulas, independent of the prepared state.
                    let d = direction.normalize_or_zero();
                    let k = std::f32::consts::TAU / wavelength.max(0.1);
                    let first = sin(xz.dot(d) * k - t * field.speed * k);
                    let second = xz
                        .dot(Vec2::new(d.x * 0.85 - d.y * 0.52, d.x * 0.52 + d.y * 0.85))
                        * (k * 1.65)
                        - t * field.speed * k * 1.25;
                    let swell = amplitude * (0.65 * first + 0.25 * sin(second));
                    let ripple = (fbm2(xz * 1.4 - d * (t * 0.6), 3) - 0.5) * amplitude * 0.35;
                    let crest = smoothstep(0.35, 0.92, first * 0.5 + 0.5);
                    let noise = fbm2(xz * 3.8 - d * (t * 0.45), 3);
                    let foam = (crest * smoothstep(0.42, 0.78, noise)).clamp(0.0, 1.0);
                    assert_eq!(waves.height(xz).to_bits(), (swell + ripple).to_bits());
                    assert_eq!(waves.foam(xz).to_bits(), foam.to_bits());
                    assert!(swell + ripple <= waves.swell(xz) + waves.max_ripple());
                    assert!((swell + ripple).abs() <= waves.max_height());
                }
            }
        }
    }

    #[test]
    fn wave_field_stays_bounded() {
        let wf = WaveField {
            amplitude: 0.25,
            wavelength: 4.0,
            speed: 1.5,
            direction: Vec2::new(0.0, 1.0),
        };
        let (h, foam) = wf.sample(Vec2::new(1.5, 2.3), 2.0);
        assert!(h.abs() <= 0.5);
        assert!((0.0..=1.0).contains(&foam));
    }
}
