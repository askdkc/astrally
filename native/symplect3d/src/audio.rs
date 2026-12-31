//! 48 kHz 24-bit stereo procedural natural ASMR audio synthesizer.
//!
//! Generates 100% procedural wind gusts and shoreline surf ambience with zero external
//! audio samples, exporting 24-bit PCM RIFF/WAVE files. [ring] turns the blows of a
//! simulation into the sound of the bodies they strike, and [save_wav] exports any samples.
//!
//! [AudioProfile::Balanced] moves energy of the ambience above 200 Hz, where small speakers
//! and phones can play it. It follows a finding that @kininarunote34 (きになるノート LAB)
//! reported from a verification on Linux.
//!
//! [synthesize_asmr] writes quiet places heard from close by, which no built-in scene uses.

mod asmr;

pub use asmr::{synthesize_asmr, AsmrAmbience};

use std::array::from_fn;
use std::f64::consts::{FRAC_PI_2, PI};
use std::io::{self, Write};
use std::path::Path;

use crate::math::portable::{log10_f64, powf, sin};
use crate::math::{hash_u32, sin_cos};
use crate::output::replace_file;

/// Audio ambience preset matching built-in scenes.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum AmbiencePreset {
    SunsetWind,
    SnowShoreSurf,
}

/// How the energy of an [AmbiencePreset] is spread over the frequencies.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub enum AudioProfile {
    /// The sound of v0.3.0, mostly below 200 Hz.
    #[default]
    Legacy,
    /// The low rumble rolls off below about 150 Hz, and a rush of wind or water and a
    /// hiss of air or spray follow the gusts and the waves above it.
    Balanced,
}

/// Summary metrics of a synthesized stereo audio buffer.
#[derive(Debug, Clone, Copy)]
pub struct AudioMetrics {
    pub sample_rate: u32,
    pub channels: u16,
    pub bit_depth: u16,
    pub total_frames: usize,
    pub rms_dbfs: f64,
    pub peak_dbfs: f64,
}

const SAMPLE_RATE: u32 = 48_000;
const FRAME_BYTES: u32 = 6;
const MAX_FRAMES: u32 = (u32::MAX - 36) / FRAME_BYTES;
const PCM_MAX: f64 = 8_388_607.0;
// Fix the normalization constants so that libm rounding cannot change a PCM byte.
const TARGET_RMS: f64 = 0.141_253_754_462_275_45; // 10^(-17/20)
const PEAK_LIMIT: f64 = 5_938_678.0; // floor(10^(-3/20) * PCM_MAX)

/// Round to the nearest sample and check the 32-bit RIFF chunk size before writing.
pub fn audio_frame_count(duration_sec: f32) -> io::Result<usize> {
    let frames = (f64::from(duration_sec) * f64::from(SAMPLE_RATE)).round();
    if !(1.0..=f64::from(MAX_FRAMES)).contains(&frames) {
        return Err(io::Error::new(
            io::ErrorKind::InvalidInput,
            format!(
                "duration must be finite, positive and round to 1..={MAX_FRAMES} stereo frames"
            ),
        ));
    }
    Ok(frames as usize)
}

/// White noise in [-1, 1). Interleaved seeds keep both channels independent at any
/// length. Separate offsets would turn one channel into a delayed copy of the other.
fn white_noise(frame: usize, channel: u32) -> f32 {
    noise_from(noise_seed(frame, channel))
}

fn noise_from(seed: u32) -> f32 {
    (hash_u32(seed) & 0x00FF_FFFF) as f32 / 8_388_608.0 - 1.0
}

fn noise_seed(frame: usize, channel: u32) -> u32 {
    frame as u32 * 2 + channel
}

/// Strength of the wind from 0.1 to 1 at `t` s.
fn gust(t: f32) -> f32 {
    0.55 + 0.30 * sin(t * 0.42 * std::f32::consts::TAU)
        + 0.15 * sin(t * 0.91 * std::f32::consts::TAU + 1.3)
}

/// Height of the wave on the shore from 0 to 1 at `t` s.
fn surge(t: f32) -> f32 {
    powf(0.5 + 0.5 * sin(t * 0.22 * std::f32::consts::TAU), 1.8)
}

/// The gain of the symmetric 50 ms fades at frame `i`, shortened for clips under 100 ms.
fn fade(i: usize, total_frames: usize) -> f32 {
    let fade_samples = (SAMPLE_RATE as usize / 20).min(total_frames / 2);
    let distance = i.min(total_frames - 1 - i);
    if total_frames < 3 || distance >= fade_samples {
        1.0
    } else {
        distance as f32 / fade_samples as f32
    }
}

/// Generate the same sequence twice so normalization needs constant memory.
fn stereo_samples(preset: AmbiencePreset, total_frames: usize) -> impl Iterator<Item = [f32; 2]> {
    let sample_rate = SAMPLE_RATE;
    // Simple 2-pole low-pass filter states per channel for pink/brown natural noise shaping
    let mut lp_l1 = 0.0f32;
    let mut lp_l2 = 0.0f32;
    let mut lp_r1 = 0.0f32;
    let mut lp_r2 = 0.0f32;
    let mut wire_phase = 0.0f32;

    (0..total_frames).map(move |i| {
        let t = i as f32 / sample_rate as f32;
        let wl = white_noise(i, 0);
        let wr = white_noise(i, 1);

        let (sl, sr) = match preset {
            AmbiencePreset::SunsetWind => {
                // Rolling wind gust envelope + subtle high-tension wire aeolian hum
                let gust = gust(t);
                let cutoff = (0.012 + 0.028 * gust).clamp(0.005, 0.12);
                lp_l1 += cutoff * (wl - lp_l1);
                lp_l2 += cutoff * 0.65 * (lp_l1 - lp_l2);
                lp_r1 += cutoff * (wr - lp_r1);
                lp_r2 += cutoff * 0.65 * (lp_r1 - lp_r2);

                wire_phase += std::f32::consts::TAU * (138.0 + 18.0 * gust) / sample_rate as f32;
                if wire_phase >= std::f32::consts::TAU {
                    wire_phase -= std::f32::consts::TAU;
                }
                let hum = sin(wire_phase) * 0.006 * gust;
                (lp_l2 * 1.65 * gust + hum, lp_r2 * 1.65 * gust - hum * 0.8)
            }
            AmbiencePreset::SnowShoreSurf => {
                // Periodic shoreline wave surge + lacy foam hiss
                let surge = surge(t);
                let c_body = 0.009 + 0.018 * surge;
                lp_l1 += c_body * (wl - lp_l1);
                lp_l2 += c_body * 0.55 * (lp_l1 - lp_l2);
                lp_r1 += c_body * (wr - lp_r1);
                lp_r2 += c_body * 0.55 * (lp_r1 - lp_r2);

                let hiss_l = (wl - lp_l1) * 0.045 * surge;
                let hiss_r = (wr - lp_r1) * 0.045 * surge;
                (
                    lp_l2 * 1.9 * (0.4 + 0.9 * surge) + hiss_l,
                    lp_r2 * 1.9 * (0.4 + 0.9 * surge) + hiss_r,
                )
            }
        };

        let fade = fade(i, total_frames);
        [
            (sl * fade).clamp(-0.98, 0.98),
            (sr * fade).clamp(-0.98, 0.98),
        ]
    })
}

// Gains of the rush and the hiss of [AudioProfile::Balanced], set so that the band energies
// of 30 s of each preset are spread as `tests/audio.rs` requires.
const WIND_RUSH: f32 = 0.12;
const WIND_HISS: f32 = 0.03;
const SURF_RUSH: f32 = 0.3;
const SURF_HISS: f32 = 0.02;

/// The filters of one channel of [AudioProfile::Balanced].
#[derive(Clone, Copy, Default)]
struct Shaper {
    /// Two high-pass stages for the sound of [AudioProfile::Legacy].
    rumble: [f32; 2],
    /// The two edges of the band of the rush.
    rush: [f32; 2],
    /// The low and high edges of the hiss.
    hiss: [f32; 2],
}

impl Shaper {
    /// One sample from that of the legacy sound and white noise, with the gains of the
    /// rush and the hiss.
    fn next(&mut self, bed: f32, noise: f32, rush: f32, hiss: f32) -> f32 {
        // A one-pole filter with coefficient a turns at about a * 7.6 kHz.
        let mut rest = bed;
        for low in &mut self.rumble {
            *low += 0.02 * (rest - *low);
            rest -= *low;
        }
        let [top, bottom] = &mut self.rush;
        *top += 0.12 * (noise - *top);
        *bottom += 0.035 * (*top - *bottom);
        let [low, smooth] = &mut self.hiss;
        *low += 0.45 * (noise - *low);
        *smooth += 0.7 * (noise - *low - *smooth);
        rest + (*top - *bottom) * rush + *smooth * hiss
    }
}

/// [stereo_samples] with the sound of [AudioProfile::Balanced].
fn balanced_samples(preset: AmbiencePreset, total_frames: usize) -> impl Iterator<Item = [f32; 2]> {
    /// Sets the noise of this profile apart from that of the legacy sound, whose seeds
    /// stay below this bit.
    const STREAM: u32 = 1 << 31;
    let mut shapers = [Shaper::default(); 2];
    stereo_samples(preset, total_frames)
        .enumerate()
        .map(move |(i, bed)| {
            let t = i as f32 / SAMPLE_RATE as f32;
            let (rush, hiss) = match preset {
                AmbiencePreset::SunsetWind => {
                    let gust = gust(t);
                    (WIND_RUSH * gust * gust, WIND_HISS * gust * gust)
                }
                AmbiencePreset::SnowShoreSurf => {
                    let surge = surge(t);
                    (
                        SURF_RUSH * (0.2 + 0.8 * surge),
                        SURF_HISS * (0.1 + 0.9 * surge * surge),
                    )
                }
            };
            let fade = fade(i, total_frames);
            from_fn(|channel| {
                let seed = noise_seed(i, channel as u32) | STREAM;
                let noise = noise_from(seed);
                let sample = shapers[channel].next(bed[channel], noise, rush, hiss);
                (sample * fade).clamp(-0.98, 0.98)
            })
        })
}

/// Synthesizes a stereo PCM WAV, reporting levels of the quantized samples. The file is written
/// with the guarantees and exceptions of
/// [ImageBuffer::save_png](crate::render::ImageBuffer::save_png).
///
/// This is [synthesize_wav_with] the profile [AudioProfile::Legacy].
pub fn synthesize_wav<P: AsRef<Path>>(
    preset: AmbiencePreset,
    duration_sec: f32,
    out_path: P,
) -> io::Result<AudioMetrics> {
    synthesize_wav_with(preset, AudioProfile::Legacy, duration_sec, out_path)
}

/// [synthesize_wav] with an [AudioProfile]. Both profiles have the same levels and give the
/// same bytes on any platform.
pub fn synthesize_wav_with<P: AsRef<Path>>(
    preset: AmbiencePreset,
    profile: AudioProfile,
    duration_sec: f32,
    out_path: P,
) -> io::Result<AudioMetrics> {
    let total_frames = audio_frame_count(duration_sec)?;
    replace_file(out_path.as_ref(), |writer| match profile {
        AudioProfile::Legacy => write_wav(writer, total_frames, || {
            stereo_samples(preset, total_frames)
        }),
        AudioProfile::Balanced => write_wav(writer, total_frames, || {
            balanced_samples(preset, total_frames)
        }),
    })
}

/// Writes finite stereo samples as a WAV at the levels of [synthesize_wav]: -17 dBFS RMS, or
/// less if the peak would exceed -3 dBFS. Sparse knocks therefore end at -3 dBFS peak. The
/// file is written like that of [synthesize_wav].
pub fn save_wav<P: AsRef<Path>>(samples: &[[f32; 2]], out_path: P) -> io::Result<AudioMetrics> {
    if samples.is_empty() || samples.len() > MAX_FRAMES as usize {
        return Err(invalid("stereo frame count outside the WAV size limit"));
    }
    if !samples.iter().flatten().all(|s| s.is_finite()) {
        return Err(invalid("audio samples must be finite"));
    }
    replace_file(out_path.as_ref(), |writer| {
        write_wav(writer, samples.len(), || samples.iter().copied())
    })
}

fn invalid(message: &str) -> io::Error {
    io::Error::new(io::ErrorKind::InvalidInput, message)
}

/// Reads the same samples twice, first to find the gain.
fn write_wav<I: Iterator<Item = [f32; 2]>>(
    w: &mut impl Write,
    total_frames: usize,
    samples: impl Fn() -> I,
) -> io::Result<AudioMetrics> {
    let channels: u16 = 2;
    let bits_per_sample: u16 = 24;
    let sample_rate = SAMPLE_RATE;
    let data_bytes = total_frames as u32 * FRAME_BYTES;
    let riff_size = 36 + data_bytes;
    let byte_rate = sample_rate * FRAME_BYTES;
    let block_align = FRAME_BYTES as u16;

    w.write_all(b"RIFF")?;
    w.write_all(&riff_size.to_le_bytes())?;
    w.write_all(b"WAVE")?;
    w.write_all(b"fmt ")?;
    w.write_all(&16u32.to_le_bytes())?;
    w.write_all(&1u16.to_le_bytes())?; // PCM
    w.write_all(&channels.to_le_bytes())?;
    w.write_all(&sample_rate.to_le_bytes())?;
    w.write_all(&byte_rate.to_le_bytes())?;
    w.write_all(&block_align.to_le_bytes())?;
    w.write_all(&bits_per_sample.to_le_bytes())?;
    w.write_all(b"data")?;
    w.write_all(&data_bytes.to_le_bytes())?;

    let count = 2.0 * total_frames as f64;
    let mut sum_sq = 0.0;
    let mut peak: f64 = 0.0;
    for s in samples().flatten().map(f64::from) {
        sum_sq += s * s;
        peak = peak.max(s.abs());
    }
    let gain = if peak == 0.0 {
        0.0
    } else {
        let rms = (sum_sq / count).sqrt();
        (TARGET_RMS * PCM_MAX / rms).min(PEAK_LIMIT / peak)
    };

    sum_sq = 0.0;
    peak = 0.0;
    for s in samples().flatten() {
        let pcm = (f64::from(s) * gain).round() as i32;
        w.write_all(&pcm.to_le_bytes()[..3])?;
        let sample = f64::from(pcm) / PCM_MAX;
        sum_sq += sample * sample;
        peak = peak.max(sample.abs());
    }
    w.flush()?;
    Ok(AudioMetrics {
        sample_rate,
        channels,
        bit_depth: bits_per_sample,
        total_frames,
        rms_dbfs: 20.0 * log10_f64((sum_sq / count).sqrt().max(1e-12)),
        peak_dbfs: 20.0 * log10_f64(peak.max(1e-12)),
    })
}

/// One resonance of a struck body.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Mode {
    /// Frequency in Hz, below half the sample rate of 48 kHz.
    pub frequency: f32,
    /// Time in s in which the sound falls by 60 dB, at least 0.001.
    pub decay: f32,
    /// Amplitude after a very short blow of 1 N·s.
    pub gain: f32,
}

/// One push on a body: a contact that rises and falls as Hertz found for elastic bodies.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Blow {
    /// Start in s.
    pub time: f64,
    /// Force summed over the contact, in N·s.
    pub impulse: f32,
    /// Length of the contact in s, at most 1. A long contact hardly excites modes that
    /// swing several times within it, so soft or slow blows sound dull.
    pub duration: f32,
}

/// Sound of a body with the given modes under a series of blows, as `frames` mono samples at
/// 48 kHz. Blows may overlap and come in any order. Those after the end are ignored.
///
/// Uses only exactly rounded operations, so the samples have the same bits on any platform.
/// Returns an error for invalid modes or blows, or if a sample overflows `f32`.
///
/// ```
/// use symplect3d::audio::{ring, save_wav, Blow, Mode};
///
/// // Strike a small bell twice, the second time more softly.
/// let bell = [(1200.0, 1.5, 1.0), (3300.0, 0.6, 0.5)]
///     .map(|(frequency, decay, gain)| Mode { frequency, decay, gain });
/// let blows = [(0.1, 0.02), (0.6, 0.005)]
///     .map(|(time, impulse)| Blow { time, impulse, duration: 3e-4 });
/// let samples = ring(&bell, &blows, 48_000)?;
/// let loudest = |part: &[f32]| part.iter().fold(0.0_f32, |max, s| max.max(s.abs()));
/// assert_eq!(loudest(&samples[..4_800]), 0.0);
/// assert!(loudest(&samples[4_800..9_600]) > 0.015);
/// # let path = std::env::temp_dir().join(format!("symplect3d-bell-{}.wav", std::process::id()));
/// save_wav(&samples.iter().map(|&s| [s, s]).collect::<Vec<_>>(), &path)?;
/// # std::fs::remove_file(path)?;
/// # Ok::<(), std::io::Error>(())
/// ```
pub fn ring(modes: &[Mode], blows: &[Blow], frames: usize) -> io::Result<Vec<f32>> {
    let rate = f64::from(SAMPLE_RATE);
    if !modes.iter().all(|m| {
        m.frequency > 0.0
            && f64::from(m.frequency) < rate / 2.0
            && m.decay.is_finite()
            && m.decay >= 1e-3
            && m.gain.is_finite()
    }) {
        return Err(invalid(
            "modes need 0 < frequency < 24000, a decay of 1 ms or more and a finite gain",
        ));
    }
    if !blows.iter().all(|b| {
        b.time.is_finite()
            && b.time >= 0.0
            && b.impulse.is_finite()
            && (0.0..=1.0).contains(&b.duration)
    }) {
        return Err(invalid(
            "blows need a time of 0 or later, a finite impulse and at most 1 s of contact",
        ));
    }

    let mut sound = Vec::new();
    sound.try_reserve_exact(frames).map_err(io::Error::other)?;
    // Most of a knock track is quiet. Allocate impulse storage only at contacts.
    let mut pushes = vec![None; frames.div_ceil(BLOCK)];
    let mut shape = Vec::new();
    for blow in blows {
        let start = blow.time * rate;
        let first = start.ceil() as usize;
        if first >= frames || blow.impulse == 0.0 {
            continue;
        }
        let length = f64::from(blow.duration) * rate;
        shape.clear();
        if length > 0.0 {
            // Normalize the entire contact even if the clip ends halfway through it.
            for i in first.. {
                let phase = (i as f64 - start) / length;
                if phase >= 1.0 {
                    break;
                }
                let force = sin_cos((phase - 0.5) * PI).1.max(0.0);
                shape.push(force * force.sqrt());
            }
        }
        let mut total: f64 = shape.iter().sum();
        if total == 0.0 {
            // A contact shorter than one sample, including an instantaneous impulse.
            shape.clear();
            shape.push(1.0);
            total = 1.0;
        }
        for (i, force) in (first..frames).zip(&shape) {
            let block = pushes[i / BLOCK].get_or_insert_with(|| Box::new([0.0; BLOCK]));
            block[i % BLOCK] += f64::from(blow.impulse) * force / total;
        }
    }

    let mut groups: Vec<_> = modes.chunks(LANES).map(ModeGroup::new).collect();
    for push in pushes {
        let len = (frames - sound.len()).min(BLOCK);
        if push.is_none() && groups.iter().all(ModeGroup::silent) {
            sound.resize(sound.len() + len, 0.0);
            continue;
        }
        let input = push.as_deref().unwrap_or(&[0.0; BLOCK]);
        let mut mix = [0.0; BLOCK];
        for group in &mut groups {
            group.add(&input[..len], &mut mix[..len]);
        }
        for &s in &mix[..len] {
            let sample = s as f32;
            if !sample.is_finite() {
                return Err(invalid("mode gain or impulse overflows a sample"));
            }
            sound.push(sample);
        }
    }
    Ok(sound)
}

/// Samples mixed at a time. The oscillator history spans block boundaries.
const BLOCK: usize = 512;

/// Damped oscillators in a fixed summation order, independent of the SIMD width.
struct ModeGroup {
    back: [f64; LANES],
    square: [f64; LANES],
    gain: [f64; LANES],
    last: [f64; LANES],
    older: [f64; LANES],
    before: f64,
}

impl ModeGroup {
    fn new(group: &[Mode]) -> Self {
        let rate = f64::from(SAMPLE_RATE);
        let mode = |l: usize| group.get(l);
        let turn: [(f64, f64); LANES] = from_fn(|l| {
            let angle = mode(l).map_or(0.0, |m| 2.0 * PI * f64::from(m.frequency) / rate);
            let (sin, cos) = sin_cos(angle - FRAC_PI_2);
            (cos, -sin)
        });
        let fall: [f64; LANES] = from_fn(|l| {
            mode(l).map_or(0.0, |m| {
                exp_minus(DECAY_60_DB / (f64::from(m.decay) * rate))
            })
        });
        let back: [f64; LANES] = from_fn(|l| 2.0 * fall[l] * turn[l].1);
        let square = fall.map(|f| f * f);
        let gain: [f64; LANES] =
            from_fn(|l| mode(l).map_or(0.0, |m| f64::from(m.gain) * fall[l] * turn[l].0));
        Self {
            back,
            square,
            gain,
            last: [0.0; LANES],
            older: [0.0; LANES],
            before: 0.0,
        }
    }

    fn silent(&self) -> bool {
        self.before == 0.0 && self.last == [0.0; LANES] && self.older == [0.0; LANES]
    }

    fn add(&mut self, push: &[f64], mix: &mut [f64]) {
        for (out, &now) in mix.iter_mut().zip(push) {
            let mut sum = 0.0;
            for l in 0..LANES {
                let next = self.back[l] * self.last[l] - self.square[l] * self.older[l]
                    + self.gain[l] * self.before;
                self.older[l] = self.last[l];
                // Silence stays zero instead of fading through slow subnormal numbers.
                self.last[l] = if next.abs() < 1e-60 { 0.0 } else { next };
                sum += self.last[l];
            }
            *out += sum;
            self.before = now;
        }
    }
}

/// Natural logarithm of 1000, the factor behind 60 dB. Written out, because `ln` comes from
/// the math library of the platform.
const DECAY_60_DB: f64 = 6.907_755_278_982_137;

/// Modes that [ring] computes in lockstep. Fixed, so that no host property can change the sum.
const LANES: usize = 4;

/// `exp(-x)` for `x` from 0 to 1 from its Taylor series.
fn exp_minus(x: f64) -> f64 {
    (1..=20)
        .rev()
        .fold(1.0, |sum, k| 1.0 - sum * x / f64::from(k))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn synthesizes_valid_24bit_48khz_wav() {
        for preset in [AmbiencePreset::SunsetWind, AmbiencePreset::SnowShoreSurf] {
            let mut wav = Vec::new();
            let frames = audio_frame_count(0.25).unwrap();
            let m = write_wav(&mut wav, frames, || stereo_samples(preset, frames)).unwrap();
            assert_eq!((m.sample_rate, m.channels, m.bit_depth), (48_000, 2, 24));
            assert_eq!(m.total_frames, 12_000);
            assert!(m.peak_dbfs <= -3.0);
            assert!((m.rms_dbfs + 17.0).abs() < 0.01 || (m.peak_dbfs + 3.0).abs() < 0.01);
            assert_eq!(wav.len(), 44 + 12_000 * 6);
            assert_eq!(&wav[..4], b"RIFF");
            assert_eq!(&wav[4..8], &((wav.len() - 8) as u32).to_le_bytes());
            assert_eq!(&wav[8..16], b"WAVEfmt ");
            assert_eq!(&wav[40..44], &(12_000_u32 * 6).to_le_bytes());
            assert_eq!(&wav[44..50], &[0; 6]);
            assert_eq!(&wav[wav.len() - 6..], &[0; 6]);
        }
    }

    /// Amplitude of one frequency in a signal.
    fn spectrum(samples: &[f32], frequency: f64) -> f64 {
        let (mut re, mut im) = (0.0, 0.0);
        for (i, s) in samples.iter().enumerate() {
            let phase = 2.0 * PI * frequency * i as f64 / f64::from(SAMPLE_RATE);
            re += f64::from(*s) * phase.cos();
            im += f64::from(*s) * phase.sin();
        }
        re.hypot(im)
    }

    #[test]
    fn a_short_blow_rings_like_a_damped_sine_and_loses_60_db_in_the_decay_time() {
        let mode = Mode {
            frequency: 440.0,
            decay: 0.25,
            gain: 2.0,
        };
        let blow = Blow {
            time: 0.01,
            impulse: 0.5,
            duration: 0.0,
        };
        let samples = ring(&[mode], &[blow], 24_000).unwrap();
        assert!(samples[..=480].iter().all(|&s| s == 0.0));
        for (i, &s) in samples[480..].iter().enumerate() {
            let t = i as f64 / f64::from(SAMPLE_RATE);
            let expected = 10.0_f64.powf(-3.0 * t / 0.25) * (2.0 * PI * 440.0 * t).sin();
            assert!(
                (f64::from(s) - expected).abs() < 1e-5,
                "{t}: {s} {expected}"
            );
        }
    }

    #[test]
    fn contact_and_decay_cross_block_and_clip_boundaries() {
        let modes = [330.0, 440.0, 550.0, 880.0, 1320.0].map(|frequency| Mode {
            frequency,
            decay: 0.005,
            gain: 1.0,
        });
        // Start on the very last sample of a block. The first nonzero response to an
        // instantaneous blow is on the next block, when the previous impulse is needed.
        let offset = 3 * BLOCK - 1;
        let time = (offset as f64 - 0.25) / f64::from(SAMPLE_RATE);
        let instant = Blow {
            time,
            duration: 0.0,
            impulse: 0.5,
        };
        let sound = ring(&modes, &[instant], offset + BLOCK).unwrap();
        let reference = ring(
            &modes,
            &[Blow {
                time: 0.0,
                ..instant
            }],
            BLOCK,
        )
        .unwrap();
        assert!(sound[..offset].iter().all(|&s| s == 0.0));
        assert_ne!(reference[1], 0.0);
        assert_eq!(sound[offset..], reference);

        // A cut through an extended blow must not redistribute its missing tail.
        let soft = Blow {
            duration: 0.003,
            ..instant
        };
        let whole = ring(&modes, &[soft], offset + BLOCK).unwrap();
        let prefix = ring(&modes, &[soft], offset + 53).unwrap();
        assert_eq!(prefix, whole[..prefix.len()]);
    }

    #[test]
    fn normalization_preserves_silence_and_scales_even_tiny_samples() {
        let encode = |value: f32| {
            let mut wav = Vec::new();
            let levels =
                write_wav(&mut wav, 2, || [[value, -value], [0.0; 2]].into_iter()).unwrap();
            (wav, levels)
        };
        assert!(encode(0.0).0[44..].iter().all(|&s| s == 0));
        let (quiet, levels) = encode(1e-25);
        assert!((levels.rms_dbfs + 17.0).abs() < 1e-5);
        assert_eq!(quiet, encode(1.0).0);
    }

    #[test]
    fn long_contacts_mute_high_modes_and_blows_add_up() {
        let modes = [300.0, 600.0, 1200.0, 2400.0, 4800.0].map(|frequency| Mode {
            frequency,
            decay: 0.2,
            gain: 1.0,
        });
        let blow = |time, duration| Blow {
            time,
            impulse: 1.0,
            duration,
        };
        let sharp = ring(&modes, &[blow(0.0, 1e-4)], 24_000).unwrap();
        let dull = ring(&modes, &[blow(0.0, 1.5e-3)], 24_000).unwrap();
        let share = modes.map(|m| {
            let f = f64::from(m.frequency);
            spectrum(&dull, f) / spectrum(&sharp, f)
        });
        // The spectrum of the push, integrated independently.
        for (mode, share) in modes.iter().zip(share).take(3) {
            let (mut wave, mut total) = (0.0, 0.0);
            for i in 0..2000 {
                let phase = (f64::from(i) + 0.5) / 2000.0;
                let force = (PI * phase).sin().powf(1.5);
                let turn = 2.0 * PI * f64::from(mode.frequency) * 1.5e-3 * (phase - 0.5);
                wave += force * turn.cos();
                total += force;
            }
            let expected = (wave / total).abs();
            assert!(
                (share - expected).abs() < 0.03,
                "{mode:?}: {share} {expected}"
            );
        }
        assert!(
            share[0] > 0.7 && share[3] < 0.1 && share[4] < 0.1,
            "{share:?}"
        );

        let both = ring(&modes, &[blow(0.2, 1e-3), blow(0.0, 1e-4)], 24_000).unwrap();
        let late = ring(&modes, &[blow(0.2, 1e-3)], 24_000).unwrap();
        for ((both, a), b) in both.iter().zip(&sharp).zip(&late) {
            assert!((both - a - b).abs() < 1e-5);
        }
    }

    #[test]
    fn invalid_modes_blows_and_samples_are_rejected() {
        let mode = Mode {
            frequency: 440.0,
            decay: 0.2,
            gain: 1.0,
        };
        let blow = Blow {
            time: 0.0,
            impulse: 1.0,
            duration: 1e-3,
        };
        for bad in [
            Mode {
                frequency: 0.0,
                ..mode
            },
            Mode {
                frequency: 24_000.0,
                ..mode
            },
            Mode { decay: 0.0, ..mode },
            Mode {
                gain: f32::NAN,
                ..mode
            },
        ] {
            assert!(ring(&[bad], &[blow], 10).is_err(), "{bad:?}");
        }
        for bad in [
            Blow { time: -1.0, ..blow },
            Blow {
                impulse: f32::INFINITY,
                ..blow
            },
            Blow {
                duration: 1.1,
                ..blow
            },
        ] {
            assert!(ring(&[mode], &[bad], 10).is_err(), "{bad:?}");
        }
        // A blow after the end and an empty clip are fine.
        let late = Blow {
            time: 1e300,
            ..blow
        };
        assert_eq!(ring(&[mode], &[late], 10).unwrap(), [0.0; 10]);
        assert!(ring(&[], &[blow], 0).unwrap().is_empty());
        assert!(ring(&[mode], &[blow], usize::MAX).is_err());
        let loud = Mode {
            frequency: 12_000.0,
            gain: f32::MAX,
            ..mode
        };
        let hard = Blow {
            impulse: 2.0,
            duration: 0.0,
            ..blow
        };
        assert!(ring(&[loud], &[hard], 2).is_err());
        let path = std::env::temp_dir().join("symplect3d-never-written.wav");
        assert!(save_wav(&[], &path).is_err());
        assert!(save_wav(&[[0.0, f32::NAN]], &path).is_err());
        assert!(!path.exists());
    }

    #[test]
    fn channels_never_reuse_a_noise_seed_in_the_30_second_preset() {
        let frames = audio_frame_count(30.0).unwrap();
        let mut used = vec![false; frames * 2];
        for (frame, channel) in (0..frames).flat_map(|i| [(i, 0), (i, 1)]) {
            let seed = noise_seed(frame, channel) as usize;
            assert!(!std::mem::replace(&mut used[seed], true));
        }
    }

    #[test]
    fn duration_must_fit_the_riff_header_and_round_to_at_least_one_frame() {
        for seconds in [-1.0, 0.0, 0.000001, f32::NAN, f32::INFINITY, 15_000.0] {
            assert!(audio_frame_count(seconds).is_err());
        }
        assert_eq!(audio_frame_count(0.01).unwrap(), 480);
    }
}
