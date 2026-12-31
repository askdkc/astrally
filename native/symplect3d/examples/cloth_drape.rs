//! Drops one square of each fabric onto a ball in a gusty wind. Prints the median and the
//! fastest time per frame and a hash of the raw state, which must not depend on
//! RAYON_NUM_THREADS.
//!
//! ```bash
//! cargo run --release --example cloth_drape -- [VERTICES_PER_SIDE] [FRAMES] [OBJ_DIR]
//! ```
use std::fs::File;
use std::io::{self, BufWriter, Write};
use std::num::NonZeroU32;
use std::path::PathBuf;
use std::time::Instant;

use symplect3d::backend::CpuRayonBackend;
use symplect3d::cloth::{Cloth, ClothStep, Fabric};
use symplect3d::field::WindField;
use symplect3d::glam::{Vec2, Vec3};
use symplect3d::sdf::{sd_sphere, SdfSample};

/// Stream the final triangle mesh without holding another copy of the sheet.
fn write_obj(cloth: &Cloth, mut out: impl Write) -> io::Result<()> {
    for i in 0..cloth.positions.len() {
        let p = cloth.positions.get(i);
        writeln!(out, "v {} {} {}", p.x, p.y, p.z)?;
    }
    for row in 1..cloth.rows() {
        for column in 1..cloth.columns() {
            let d = cloth.index(column, row) + 1;
            let [a, b, c] = [d - cloth.columns() - 1, d - cloth.columns(), d - 1];
            writeln!(out, "f {a} {c} {b}\nf {b} {c} {d}")?;
        }
    }
    out.flush()
}

/// Frame counts are nonzero. Average the middle pair for an even count.
fn median(sorted: &[f64]) -> f64 {
    (sorted[(sorted.len() - 1) / 2] + sorted[sorted.len() / 2]) * 0.5
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let mut args = std::env::args().skip(1);
    let side: usize = args.next().map_or(Ok(64), |v| v.parse())?;
    let frames: NonZeroU32 = args.next().unwrap_or("60".into()).parse()?;
    let out = args.next().map(PathBuf::from);
    if args.next().is_some() {
        return Err("usage: cloth_drape [VERTICES_PER_SIDE] [FRAMES] [OBJ_DIR]".into());
    }

    let backend = CpuRayonBackend::new();
    let wind = WindField {
        base_velocity: Vec3::new(1.5, 0.0, 0.4),
        gust_amplitude: 0.8,
        gust_frequency_hz: 0.5,
        turbulence_scale: 1.5,
    };
    let scene = |p: Vec3| {
        SdfSample::new(p.y, 0).union(SdfSample::new(sd_sphere(p - Vec3::Y * 0.6, 0.3), 1))
    };
    for (name, fabric) in [
        ("silk", Fabric::SILK),
        ("linen", Fabric::LINEN),
        ("wool", Fabric::WOOL),
        ("wet_cotton", Fabric::COTTON.wet(1.5)),
    ] {
        let place = |uv: Vec2| Vec3::new(uv.x - 0.5, 0.95, uv.y - 0.5);
        let mut cloth = Cloth::new(side, side, Vec2::ONE, fabric, place)?;
        let mut times = Vec::new();
        for frame in 0..frames.get() {
            let start = Instant::now();
            let t = frame as f32 / 30.0;
            cloth.step_with(&backend, ClothStep::default(), wind.at_time(t), scene)?;
            times.push(start.elapsed().as_secs_f64() * 1e3);
        }
        times.sort_by(f64::total_cmp);
        println!(
            "{name:<11} {side}x{side}  median {:7.3} ms  min {:7.3} ms  state {:016x}",
            median(&times),
            times[0],
            cloth.state_hash()
        );
        if let Some(dir) = &out {
            std::fs::create_dir_all(dir)?;
            let file = File::create(dir.join(format!("{name}.obj")))?;
            write_obj(&cloth, BufWriter::new(file))?;
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn median_handles_one_odd_and_even_frame_counts() {
        assert_eq!(median(&[1.5]), 1.5);
        assert_eq!(median(&[1.0, 2.0, 9.0]), 2.0);
        assert_eq!(median(&[1.0, 2.0, 5.0, 9.0]), 3.5);
    }

    #[test]
    fn obj_faces_use_one_based_indices_and_match_the_cloth_normal() {
        let cloth = Cloth::new(3, 2, Vec2::new(2.0, 1.0), Fabric::SILK, |uv| {
            Vec3::new(uv.x, 0.0, uv.y)
        })
        .unwrap();
        assert_eq!(cloth.normal(1, 1), Vec3::Y);
        let mut bytes = Vec::new();
        write_obj(&cloth, &mut bytes).unwrap();
        assert_eq!(bytes, b"v 0 0 0\nv 1 0 0\nv 2 0 0\nv 0 0 1\nv 1 0 1\nv 2 0 1\nf 1 4 2\nf 2 4 5\nf 2 5 3\nf 3 5 6\n");
    }
}
