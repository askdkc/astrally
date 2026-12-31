//! Close and quiet places for [synthesize_asmr].
//!
//! Each sound adds steady noise, shaped by filters, and small events such as a flake that
//! lands or a bubble that bursts. Time is cut into slots, and hashes decide what happens in
//! each. So the sound does not repeat, needs constant memory at any length and has the same
//! bits on any platform.

use std::array::from_fn;
use std::f64::consts::{FRAC_PI_2, TAU};
use std::io;
use std::path::Path;

use super::{
    audio_frame_count, fade, noise_from, noise_seed, replace_file, write_wav, AudioMetrics,
    SAMPLE_RATE,
};
use crate::math::portable::{exp_f64, sin};
use crate::math::{hash_u32, sin_cos};

/// A quiet place heard from close by, for [synthesize_asmr].
///
/// Both keep out the rumble below 200 Hz. They are models of how such places sound and not
/// recordings, and nothing was fitted to a measurement.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
#[non_exhaustive]
pub enum AsmrAmbience {
    /// A street corner in falling wet snow: dull, hushed air, the rustle of flakes that land
    /// on leaves, and now and then a faint breath of wind on a pole and its wires.
    WinterSnow,
    /// A rocky shore with gentle waves: the surge, the crackle of bubbles in its foam, and
    /// water that drains between wet pebbles.
    RockyShore,
}

/// Writes an ambience of its own as a WAV with the format, the levels and the guarantees of
/// [synthesize_wav](super::synthesize_wav): 48 kHz, 24 bits, stereo, -17 dBFS RMS or less, and
/// a peak of at most -3 dBFS. Turn it down for a hushed scene.
///
/// The [AudioProfile](super::AudioProfile)s and their bytes do not change.
///
/// ```
/// use symplect3d::audio::{synthesize_asmr, AsmrAmbience};
///
/// # let path = std::env::temp_dir().join(format!("symplect3d-hush-{}.wav", std::process::id()));
/// let levels = synthesize_asmr(AsmrAmbience::WinterSnow, 1.0, &path)?;
/// assert!(levels.peak_dbfs <= -3.0);
/// # std::fs::remove_file(path)?;
/// # Ok::<(), std::io::Error>(())
/// ```
pub fn synthesize_asmr<P: AsRef<Path>>(
    ambience: AsmrAmbience,
    duration_sec: f32,
    out_path: P,
) -> io::Result<AudioMetrics> {
    let total_frames = audio_frame_count(duration_sec)?;
    replace_file(out_path.as_ref(), |writer| match ambience {
        AsmrAmbience::WinterSnow => {
            write_wav(writer, total_frames, || samples(Snow::new(), total_frames))
        }
        AsmrAmbience::RockyShore => {
            write_wav(writer, total_frames, || samples(Shore::new(), total_frames))
        }
    })
}

/// A source of stereo samples in order.
trait Place {
    fn next(&mut self, frame: usize) -> [f64; 2];
}

/// The samples of a place without rumble, with the fades of the other profiles.
fn samples(mut place: impl Place, total_frames: usize) -> impl Iterator<Item = [f32; 2]> {
    // A Butterworth filter of fourth order.
    let mut rumble = [[0.541_196_1, 1.306_563].map(|q| Filter::high_pass(300.0, q)); 2];
    (0..total_frames).map(move |i| {
        let fade = fade(i, total_frames);
        let sound = place.next(i);
        from_fn(|channel| {
            let [first, second] = &mut rumble[channel];
            let clean = second.next(first.next(sound[channel]));
            (clean as f32 * fade).clamp(-0.98, 0.98)
        })
    })
}

/// A filter of second order after the audio EQ cookbook of R. Bristow-Johnson.
#[derive(Clone, Copy)]
struct Filter {
    b: [f64; 3],
    a: [f64; 2],
    state: [f64; 2],
}

impl Filter {
    /// Sine and cosine of the angle per sample, and the cookbook's alpha. Up to 15 kHz.
    fn angle(frequency: f64, q: f64) -> (f64, f64) {
        let (sin, cos) = sin_cos(TAU * frequency / f64::from(SAMPLE_RATE));
        (sin / (2.0 * q), cos)
    }

    fn new(b: [f64; 3], (alpha, cos): (f64, f64)) -> Self {
        let scale = 1.0 / (1.0 + alpha);
        Self {
            b: b.map(|b| b * scale),
            a: [-2.0 * cos * scale, (1.0 - alpha) * scale],
            state: [0.0; 2],
        }
    }

    fn low_pass(frequency: f64, q: f64) -> Self {
        let (alpha, cos) = Self::angle(frequency, q);
        let b = 0.5 * (1.0 - cos);
        Self::new([b, 2.0 * b, b], (alpha, cos))
    }

    fn high_pass(frequency: f64, q: f64) -> Self {
        let (alpha, cos) = Self::angle(frequency, q);
        let b = 0.5 * (1.0 + cos);
        Self::new([b, -2.0 * b, b], (alpha, cos))
    }

    /// Gain 1 at the frequency.
    fn band_pass(frequency: f64, q: f64) -> Self {
        let (alpha, cos) = Self::angle(frequency, q);
        Self::new([alpha, 0.0, -alpha], (alpha, cos))
    }

    fn next(&mut self, x: f64) -> f64 {
        let y = self.b[0] * x + self.state[0];
        self.state[0] = self.b[1] * x - self.a[0] * y + self.state[1];
        self.state[1] = self.b[2] * x - self.a[1] * y;
        y
    }
}

/// White noise in -1..1. The two streams and the two channels are independent.
fn noise(frame: usize, channel: usize, stream: u32) -> f64 {
    f64::from(noise_from(
        noise_seed(frame, channel as u32) | (stream << 31),
    ))
}

/// Random number from 0 to below 1.
fn random(key: u32, channel: u32) -> f64 {
    f64::from(hash_u32(key ^ channel) >> 8) / 16_777_216.0
}

fn step(edge0: f64, edge1: f64, x: f64) -> f64 {
    let t = ((x - edge0) / (edge1 - edge0)).clamp(0.0, 1.0);
    t * t * (3.0 - 2.0 * t)
}

/// `low * (high / low)^share`, so that every octave is as likely as the others.
fn between(low: f64, ratio_ln: f64, share: f64) -> f64 {
    low * exp_f64(ratio_ln * share)
}

/// Gains of the two channels for a place from 0, left, to 1, right, at equal power.
fn pan(place: f64) -> [f64; 2] {
    let (sin, cos) = sin_cos(place * FRAC_PI_2);
    [cos, sin]
}

/// Slowly changing strengths, computed at the ends of short spans and straight in between.
struct Slow<const N: usize> {
    at: fn(f64) -> [f64; N],
    ends: [[f64; N]; 2],
}

impl<const N: usize> Slow<N> {
    const SPAN: usize = 64;

    fn new(at: fn(f64) -> [f64; N]) -> Self {
        Self {
            at,
            ends: [[0.0; N]; 2],
        }
    }

    fn next(&mut self, frame: usize) -> [f64; N] {
        let (span, inside) = (frame / Self::SPAN, frame % Self::SPAN);
        if inside == 0 {
            let time = |span: usize| (span * Self::SPAN) as f64 / f64::from(SAMPLE_RATE);
            self.ends = [span, span + 1].map(|span| (self.at)(time(span)));
        }
        let t = inside as f64 / Self::SPAN as f64;
        from_fn(|i| self.ends[0][i] + (self.ends[1][i] - self.ends[0][i]) * t)
    }
}

/// Events that come at random. Each slot of time has room for one.
struct Events {
    kind: u32,
    /// Sample at which the event of this slot comes, and its key.
    due: Option<(usize, u32)>,
}

impl Events {
    const SLOT: usize = 256;

    fn new(kind: u32) -> Self {
        Self { kind, due: None }
    }

    /// The key of an event that starts at this sample, at `rate` events per second. Rates
    /// saturate at 187.5, one for each slot.
    fn next(&mut self, frame: usize, rate: f64) -> Option<u32> {
        if frame % Self::SLOT == 0 {
            let slot = (frame / Self::SLOT) as u32;
            let key = hash_u32(hash_u32(0x4153_4d52 ^ self.kind) ^ slot);
            let chance = rate * Self::SLOT as f64 / f64::from(SAMPLE_RATE);
            self.due = (random(key, 0) < chance).then(|| {
                let inside = (random(key, 1) * Self::SLOT as f64) as usize;
                (frame + inside, key)
            });
        }
        self.due.filter(|&(at, _)| at == frame).map(|(_, key)| key)
    }
}

/// Strength of the light wind over the street from 0 to 1.
fn breeze(t: f64) -> f64 {
    let wave = |period: f64, phase: f64| {
        let turns = t / period + phase;
        f64::from(sin(((turns - turns.floor()) * TAU) as f32))
    };
    0.5 + 0.28 * wave(9.7, 0.62) + 0.14 * wave(5.3, 0.17) + 0.08 * wave(2.9, 0.41)
}

/// Loudness of a rustle that rises within a millisecond and fades.
#[derive(Clone, Copy, Default)]
struct Rustle {
    energy: f64,
    smooth: f64,
}

/// [AsmrAmbience::WinterSnow].
struct Snow {
    slow: Slow<2>,
    /// Soft landings on snow and the crisper ones on leaves.
    landings: [Events; 2],
    /// Decay per sample of the two kinds.
    decay: [f64; 2],
    rustles: [[Rustle; 2]; 2],
    channels: [SnowFilters; 2],
}

#[derive(Clone, Copy)]
struct SnowFilters {
    /// Snow on the ground and in the air swallows the high tones.
    air: [Filter; 2],
    landing: [Filter; 2],
    /// Tones of the pole and of two wires.
    breath: [Filter; 3],
}

impl Snow {
    fn new() -> Self {
        let filters = SnowFilters {
            air: [Filter::low_pass(850.0, 0.5), Filter::low_pass(5_200.0, 0.6)],
            landing: [
                Filter::band_pass(2_300.0, 0.6),
                Filter::band_pass(4_600.0, 0.8),
            ],
            breath: [(392.0, 22.0), (587.0, 30.0), (911.0, 34.0)]
                .map(|(frequency, q)| Filter::band_pass(frequency, q)),
        };
        Self {
            slow: Slow::new(|t| {
                let breeze = breeze(t);
                [breeze, step(0.45, 0.95, breeze)]
            }),
            landings: [Events::new(1), Events::new(2)],
            decay: [0.009, 0.0035]
                .map(|seconds: f64| exp_f64(-1.0 / (seconds * f64::from(SAMPLE_RATE)))),
            rustles: [[Rustle::default(); 2]; 2],
            channels: [filters; 2],
        }
    }
}

impl Place for Snow {
    fn next(&mut self, frame: usize) -> [f64; 2] {
        let [breeze, breath] = self.slow.next(frame);
        for (kind, events) in self.landings.iter_mut().enumerate() {
            // A breeze shakes some more snow from the leaves.
            let rate = [46.0, 26.0][kind] * (0.6 + 0.8 * breeze);
            if let Some(key) = events.next(frame, rate) {
                let size = random(key, 2);
                let loud = [0.30, 0.34][kind] * (0.15 + 0.85 * size * size);
                let gains = pan(random(key, 3));
                for (channel, gain) in gains.into_iter().enumerate() {
                    self.rustles[channel][kind].energy += loud * gain;
                }
            }
        }
        from_fn(|channel| {
            let filters = &mut self.channels[channel];
            let [bed, grain] = [0, 1].map(|stream| noise(frame, channel, stream));
            let [dull, far] = &mut filters.air;
            let mut sound = far.next(dull.next(bed)) * (0.20 + 0.16 * breeze);
            for (kind, filter) in filters.landing.iter_mut().enumerate() {
                let rustle = &mut self.rustles[channel][kind];
                rustle.energy *= self.decay[kind];
                rustle.smooth += 0.03 * (rustle.energy - rustle.smooth);
                sound += filter.next(grain) * rustle.smooth;
            }
            for (filter, gain) in filters.breath.iter_mut().zip([0.26, 0.16, 0.08]) {
                sound += filter.next(bed) * gain * breath;
            }
            sound
        })
    }
}

/// Strengths of the surge, of the foam that it leaves and of the water that drains, for a
/// swell whose waves differ in height and distance.
fn swell(t: f64) -> [f64; 3] {
    /// Mean time in s between two waves.
    const PERIOD: f64 = 7.2;
    // The sound begins as a wave comes in.
    let t = t + 0.9;
    let wave = (t / PERIOD).floor();
    let mut sum = [0.0; 3];
    // The oldest of these waves is down to less than 0.1%.
    for age in 0..4 {
        let number = wave - f64::from(age);
        let key = hash_u32(0x5357_454c ^ number as i64 as u32);
        let since = t - number * PERIOD - 1.6 * random(key, 0);
        let height = 0.55 + 0.45 * random(key, 1);
        // Rises from the first time to the second and then fades.
        let pulse = |from: f64, to: f64, fall: f64| {
            step(from, to, since) * exp_f64(-(since - to).max(0.0) / fall)
        };
        sum[0] += height * pulse(0.0, 1.9, 1.3);
        sum[1] += height * height * pulse(1.1, 2.4, 1.9);
        sum[2] += height * pulse(2.6, 4.0, 1.7);
    }
    sum
}

/// A tone that fades: a bubble or a stone. The state turns and shrinks with each sample.
#[derive(Clone, Copy, Default)]
struct Tone {
    state: [f64; 2],
    turn: [f64; 2],
    gains: [f64; 2],
}

/// Tones that can sound at once. More than ever do, so none is cut off audibly.
const TONES: usize = 48;

/// [AsmrAmbience::RockyShore].
struct Shore {
    slow: Slow<3>,
    /// Bubbles in the foam, in two sets for twice the rate, drops and small bubbles in the
    /// draining water, and pebbles that knock together.
    events: [Events; 4],
    tones: [Tone; TONES],
    oldest: usize,
    channels: [ShoreFilters; 2],
}

#[derive(Clone, Copy)]
struct ShoreFilters {
    /// The bright and the dull part of the surge.
    surge: [Filter; 2],
    fizz: Filter,
    drain: Filter,
}

impl Shore {
    fn new() -> Self {
        let filters = ShoreFilters {
            surge: [
                Filter::low_pass(2_600.0, 0.5),
                Filter::low_pass(700.0, 0.55),
            ],
            fizz: Filter::band_pass(6_200.0, 0.7),
            drain: Filter::band_pass(1_900.0, 0.9),
        };
        Self {
            slow: Slow::new(swell),
            events: [3, 4, 5, 6].map(Events::new),
            tones: [Tone::default(); TONES],
            oldest: 0,
            channels: [filters; 2],
        }
    }

    /// Starts a tone at a frequency up to 15 kHz that fades to 1/e in `seconds`.
    fn strike(&mut self, frequency: f64, seconds: f64, gains: [f64; 2]) {
        let rate = f64::from(SAMPLE_RATE);
        let (sin, cos) = sin_cos(TAU * frequency / rate);
        let fall = exp_f64(-1.0 / (seconds * rate));
        self.tones[self.oldest] = Tone {
            state: [1.0, 0.0],
            turn: [cos * fall, sin * fall],
            gains,
        };
        self.oldest = (self.oldest + 1) % TONES;
    }
}

impl Place for Shore {
    fn next(&mut self, frame: usize) -> [f64; 2] {
        let [surge, foam, drain] = self.slow.next(frame);
        let rates = [
            12.0 + 170.0 * foam,
            4.0 + 150.0 * foam,
            9.0 + 70.0 * drain,
            0.6 + 26.0 * drain,
        ];
        for (kind, rate) in rates.into_iter().enumerate() {
            let Some(key) = self.events[kind].next(frame, rate) else {
                continue;
            };
            let gains = pan(random(key, 2));
            let size = random(key, 3);
            let loud = 0.2 + 0.8 * random(key, 4) * random(key, 4);
            match kind {
                // A bubble with a radius of R m sings at about 3.26 / R Hz (Minnaert): here
                // 0.4 to 2.2 mm. Its tone lasts for some ten swings.
                0 | 1 => {
                    let frequency = between(1_480.0, 1.70, size);
                    let gains = gains.map(|g| 0.085 * loud * g);
                    self.strike(frequency, 9.0 / frequency, gains);
                }
                // Larger ones in the trickle, 2 to 5.5 mm.
                2 => {
                    let frequency = between(590.0, 1.02, size);
                    let gains = gains.map(|g| 0.075 * loud * g);
                    self.strike(frequency, 8.0 / frequency, gains);
                }
                // Two of the tones of a wet pebble.
                _ => {
                    let frequency = between(1_900.0, 0.80, size);
                    let gains = gains.map(|g| 0.11 * loud * g);
                    self.strike(frequency, 0.0045, gains);
                    self.strike(2.32 * frequency, 0.0025, gains.map(|g| 0.5 * g));
                }
            }
        }

        let mut sound = [0.0; 2];
        for tone in &mut self.tones {
            let [x, y] = tone.state;
            if x == 0.0 && y == 0.0 {
                continue;
            }
            // Starts at zero, so that no click comes before the tone.
            for (sound, gain) in sound.iter_mut().zip(tone.gains) {
                *sound += y * gain;
            }
            let [cos, sin] = tone.turn;
            let next = [x * cos - y * sin, x * sin + y * cos];
            // End it at -120 dB instead of fading through subnormal numbers.
            tone.state = if next[0].abs() + next[1].abs() < 1e-6 {
                [0.0; 2]
            } else {
                next
            };
        }
        from_fn(|channel| {
            let filters = &mut self.channels[channel];
            let [wash, spray] = [0, 1].map(|stream| noise(frame, channel, stream));
            let [bright, dull] = &mut filters.surge;
            // A stronger surge is also brighter.
            sound[channel]
                + bright.next(wash) * (0.010 + 0.10 * surge * surge)
                + dull.next(wash) * (0.035 + 0.12 * surge)
                + filters.fizz.next(spray) * (0.004 + 0.055 * foam)
                + filters.drain.next(spray) * (0.006 + 0.045 * drain)
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn power(samples: &[f64]) -> f64 {
        samples.iter().map(|s| s * s).sum::<f64>() / samples.len() as f64
    }

    /// Gain in power for a tone, after the filter has settled.
    fn response(mut filter: Filter, frequency: f64) -> f64 {
        let out: Vec<_> = (0..48_000)
            .map(|i| filter.next((TAU * frequency * f64::from(i) / 48_000.0).sin()))
            .collect();
        2.0 * power(&out[24_000..])
    }

    #[test]
    fn filters_pass_their_band_and_stop_the_rest() {
        let q = std::f64::consts::FRAC_1_SQRT_2;
        // The Butterworth response is 1 / (1 + (f / f0)^4), but for the bilinear transform.
        let low = |f| response(Filter::low_pass(1_000.0, q), f);
        assert!((low(50.0) - 1.0).abs() < 1e-3 && (low(1_000.0) - 0.5).abs() < 1e-3);
        assert!((low(4_000.0) - 1.0 / 257.0).abs() < 1e-3);
        let high = |f| response(Filter::high_pass(1_000.0, q), f);
        assert!((high(8_000.0) - 1.0).abs() < 1e-3 && (high(1_000.0) - 0.5).abs() < 1e-3);
        assert!((high(250.0) - 1.0 / 257.0).abs() < 1e-3);
        let band = |f| response(Filter::band_pass(1_000.0, 5.0), f);
        assert!((band(1_000.0) - 1.0).abs() < 1e-3);
        assert!(band(500.0) < 0.02 && band(2_000.0) < 0.02);
    }

    #[test]
    fn events_come_at_their_rate_and_differ_by_kind() {
        let times = |kind: u32, rate: f64| {
            let mut events = Events::new(kind);
            (0..60 * 48_000)
                .filter(|&i| events.next(i, rate).is_some())
                .collect::<Vec<_>>()
        };
        assert!(times(1, 0.0).is_empty());
        for rate in [10.0, 80.0] {
            let count = times(1, rate).len() as f64;
            // Within four standard deviations.
            assert!((count - 60.0 * rate).abs() < 4.0 * (60.0 * rate).sqrt());
        }
        assert_eq!(times(1, 1e9).len(), 60 * 48_000 / Events::SLOT);
        assert_ne!(times(1, 80.0), times(2, 80.0));
    }

    /// No step in the slow curves, also not where one wave makes room for the next.
    #[test]
    fn slow_curves_are_smooth_and_bounded() {
        let mut before = swell(0.0);
        for i in 1..60_000 {
            let now = swell(f64::from(i) * 0.01);
            for (a, b) in before.iter().zip(now) {
                assert!(
                    (0.0..1.6).contains(&b) && (a - b).abs() < 0.02,
                    "{i}: {a} {b}"
                );
            }
            before = now;
            assert!((0.0..=1.0).contains(&breeze(f64::from(i) * 0.01)));
        }
    }

    /// A tone keeps its pitch and falls to 1/e in its time.
    #[test]
    fn tones_ring_at_their_pitch_and_fade() {
        let mut shore = Shore::new();
        shore.strike(2_000.0, 0.005, [1.0, 0.0]);
        let mut tone = shore.tones[0];
        let mut sound = Vec::new();
        for _ in 0..480 {
            sound.push(tone.state[1]);
            let ([x, y], [cos, sin]) = (tone.state, tone.turn);
            tone.state = [x * cos - y * sin, x * sin + y * cos];
        }
        for (i, s) in sound.iter().enumerate() {
            let t = i as f64 / 48_000.0;
            let expected = (TAU * 2_000.0 * t).sin() * (-t / 0.005).exp();
            assert!((s - expected).abs() < 1e-9, "{i}");
        }
    }

    /// The bubbles must not steal tones that still sound.
    #[test]
    fn there_are_enough_tones() {
        let mut shore = Shore::new();
        for i in 0..40 * 48_000 {
            shore.next(i);
            let next = shore.tones[shore.oldest];
            assert_eq!(next.state, [0.0; 2], "{i}");
        }
    }
}
