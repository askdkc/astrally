//! Advances snow in a gusty wind on the CPU and on the GPU. Prints the time per step and a
//! hash of the raw state, and fails if a single bit differs. The GPU runs twice if it can:
//! with native `f32` arithmetic and with exact arithmetic on integers.
//!
//! ```bash
//! cargo run --release --features wgpu --example gpu_particles -- [PARTICLES] [STEPS] [any]
//! ```
//!
//! `any` also accepts a software adapter, which tests the kernel but runs on the CPU.
use std::num::NonZeroU32;
use std::time::Instant;

use symplect3d::field::{ParticleField, WindField};
use symplect3d::glam::Vec3;
use symplect3d::gpu::Gpu;
use symplect3d::math::hash3;

fn state_bits(field: &ParticleField) -> impl Iterator<Item = u32> + '_ {
    [&field.positions, &field.velocities]
        .into_iter()
        .flat_map(|v| [&v.x, &v.y, &v.z])
        .flatten()
        .map(|x| x.to_bits())
}

/// FNV-1a over the bits of every position and velocity.
fn state_hash(field: &ParticleField) -> u64 {
    state_bits(field)
        .flat_map(u32::to_le_bytes)
        .fold(0xcbf2_9ce4_8422_2325, |hash, byte| {
            (hash ^ u64::from(byte)).wrapping_mul(0x100_0000_01b3)
        })
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let mut args = std::env::args().skip(1);
    let count: NonZeroU32 = args.next().unwrap_or("100000".into()).parse()?;
    let steps: NonZeroU32 = args.next().unwrap_or("30".into()).parse()?;
    let software = match (args.next().as_deref(), args.next()) {
        (None, None) => false,
        (Some("any"), None) => true,
        _ => return Err("usage: gpu_particles [PARTICLES] [STEPS] [any]".into()),
    };

    for info in Gpu::list() {
        println!("found {info}");
    }
    let mut gpu = Gpu::open_where(|info| software || !info.software)?;
    gpu.check_particle_batch(count.get() as usize, steps.get() as usize)?;
    let mut start = ParticleField::with_capacity(count.get() as usize);
    for i in 0..i32::try_from(count.get())? {
        let p = Vec3::new(hash3(i, 0, 0), hash3(i, 1, 0), hash3(i, 2, 0));
        start.push(p * Vec3::new(80.0, 30.0, 80.0), Vec3::NEG_Y, 0.004);
    }
    let wind = WindField {
        base_velocity: Vec3::new(9.5, 0.0, 2.5),
        gust_amplitude: 3.5,
        gust_frequency_hz: 0.28,
        turbulence_scale: 0.08,
    };
    let (gravity, drag, dt) = (Vec3::NEG_Y * 9.81, 6.0, 1.0 / 60.0);
    let times: Vec<f32> = (0..steps.get()).map(|i| i as f32 * dt).collect();
    println!("{count} particles, {steps} steps");

    let report = |name: &str, begin: Instant, field: &ParticleField| {
        let ms = begin.elapsed().as_secs_f64() * 1e3 / f64::from(steps.get());
        let hash = state_hash(field);
        println!("{name}: {ms:.3} ms per step, state {hash:016x}");
    };

    let mut on_cpu = start.clone();
    // Start the Rayon pool outside the timer.
    let cpu_name = format!("CPU, {} threads", rayon::current_num_threads());
    let begin = Instant::now();
    for &t in &times {
        on_cpu.step(&wind, gravity, drag, dt, t);
    }
    report(&cpu_name, begin, &on_cpu);

    let modes = [(true, "native f32"), (false, "integers only")];
    for (native, arithmetic) in modes {
        gpu.set_native(native);
        if gpu.native() != native {
            println!("{}: its rounding differs from the CPU", gpu.info());
            continue;
        }
        // Compile the kernel outside the timer.
        let mut warmup = ParticleField::with_capacity(1);
        warmup.push(Vec3::ZERO, Vec3::NEG_Y, 0.004);
        gpu.step_particles(&mut warmup, &wind, gravity, drag, dt, &[0.0])?;

        // Both transfers count. Verify every word independently of the printed hashes.
        let mut on_gpu = start.clone();
        let begin = Instant::now();
        gpu.step_particles(&mut on_gpu, &wind, gravity, drag, dt, &times)?;
        report(&format!("{}, {arithmetic}", gpu.info()), begin, &on_gpu);
        if !state_bits(&on_cpu).eq(state_bits(&on_gpu)) {
            return Err("the GPU state differs from the CPU state".into());
        }
    }
    Ok(())
}
