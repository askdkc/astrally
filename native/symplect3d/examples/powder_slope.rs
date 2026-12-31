//! A heavy cloud of grains released on a slope of 30 degrees. The grid lies on the slope,
//! so its floor is the ground and gravity leans toward +x. Writes `powder_slope.png`: four
//! times from top to bottom, each with a cut along the slope through the middle (left) and
//! the thickness seen from above (right). Prints the time per step, the amount and a hash
//! of the raw state, which must not depend on RAYON_NUM_THREADS.
//!
//! ```bash
//! cargo run --release --example powder_slope -- [OUT_DIR] [NX NY NZ] [STEPS]
//! ```
use std::path::PathBuf;
use std::time::Instant;

use symplect3d::fluid::{FluidConfig, FluidGrid, FluidSource, Side};
use symplect3d::glam::Vec3;
use symplect3d::render::ImageBuffer;

/// Excess weight of the dusty air at concentration 1 compared with that of clean air.
const WEIGHT: f32 = 0.6;
/// Gravity seen from a grid that lies on a slope of 30 degrees.
const DOWN: Vec3 = Vec3::new(4.905, 0.0, -8.495_709);
/// Seconds per step.
const DT: f32 = 1.0 / 20.0;
/// Pixels per cell.
const ZOOM: usize = 3;
const GAP: usize = 6;

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let out = PathBuf::from(args.first().map_or("out/powder_slope", String::as_str));
    let number = |i: usize, default: usize| args.get(i).map_or(Ok(default), |a| a.parse());
    let cells = [number(1, 160)?, number(2, 64)?, number(3, 40)?];
    let steps = number(4, 240)?;
    let [nx, ny, nz] = cells;
    let mut grid = FluidGrid::new(FluidConfig {
        cells,
        cell_size: 1.0,
        origin: Vec3::ZERO,
        // Only the ground is closed.
        sides: [
            Side::Open,
            Side::Open,
            Side::Open,
            Side::Open,
            Side::Wall,
            Side::Open,
        ],
    })?;
    // Grains thrown up near the top of the slope for two seconds.
    let release = FluidSource {
        position: Vec3::new(18.0, 0.5 * ny as f32, 4.0),
        velocity: Vec3::new(4.0, 0.0, 0.5),
        radius: 8.0,
        rate: 6.0,
    };
    let release_steps = (2.0 / DT) as usize;

    let width = ZOOM * 2 * nx + GAP;
    let height = 4 * ZOOM * ny.max(nz) + 3 * GAP;
    let mut image = ImageBuffer::try_new(u32::try_from(width)?, u32::try_from(height)?)?;
    image.rgb.fill(40);
    let mut times = Vec::new();
    let mut shown = 0;
    for step in 1..=steps {
        let sources: &[FluidSource] = if step <= release_steps {
            std::slice::from_ref(&release)
        } else {
            &[]
        };
        let start = Instant::now();
        grid.step(
            sources,
            |_, _, c| DOWN * (WEIGHT * c / (1.0 + WEIGHT * c)),
            DT,
        )?;
        times.push(start.elapsed());
        if step * 4 >= (shown + 1) * steps {
            draw(&mut image, &grid, cells, shown * (ZOOM * ny.max(nz) + GAP));
            report(&grid, cells, step);
            shown += 1;
        }
    }
    std::fs::create_dir_all(&out)?;
    let path = out.join("powder_slope.png");
    image.save_png(&path)?;
    times.sort();
    if let Some(median) = times.get(times.len() / 2) {
        println!(
            "{nx} x {ny} x {nz}: median {:.1} ms per step, {:.1} s for {steps} steps",
            median.as_secs_f64() * 1e3,
            times.iter().sum::<std::time::Duration>().as_secs_f64()
        );
    }
    println!("state hash {:016x}", grid.state_hash());
    println!("wrote {}", path.display());
    Ok(())
}

fn report(grid: &FluidGrid, [nx, ny, _]: [usize; 3], step: usize) {
    let (mut sum, mut along, mut up) = (0.0_f64, 0.0_f64, 0.0_f64);
    for (c, &v) in grid.concentration().iter().enumerate() {
        sum += f64::from(v);
        along += f64::from(v) * ((c % nx) as f64 + 0.5);
        up += f64::from(v) * ((c / (nx * ny)) as f64 + 0.5);
    }
    let fastest = grid
        .velocity()
        .iter()
        .map(|v| v.length())
        .fold(0.0, f32::max);
    println!(
        "t {:.1} s: amount {sum:.1} m3, centre {:.1} m down the slope and {:.1} m above it, \
         fastest air {fastest:.1} m/s, rms divergence {:.1e} 1/s",
        step as f32 * DT,
        along / sum,
        up / sum,
        grid.divergence_rms()
    );
}

/// The cut at the middle of y on the left, the thickness from above on the right.
fn draw(image: &mut ImageBuffer, grid: &FluidGrid, [nx, ny, nz]: [usize; 3], top: usize) {
    let c = grid.concentration();
    let width = image.width as usize;
    let mut paint = |left: usize, i: usize, row: usize, depth: f32| {
        // Opacity of grains that block light over a few metres.
        let cover = depth / (depth + 1.0);
        let (sky, snow) = (Vec3::new(20.0, 32.0, 56.0), Vec3::new(244.0, 246.0, 250.0));
        let color = sky.lerp(snow, cover);
        for y in 0..ZOOM {
            for x in 0..ZOOM {
                let at = 3 * ((top + row * ZOOM + y) * width + left + i * ZOOM + x);
                image.rgb[at..at + 3].copy_from_slice(&[
                    color.x as u8,
                    color.y as u8,
                    color.z as u8,
                ]);
            }
        }
    };
    for i in 0..nx {
        for k in 0..nz {
            paint(
                0,
                i,
                ny.max(nz) - 1 - k,
                6.0 * c[(k * ny + ny / 2) * nx + i],
            );
        }
        for j in 0..ny {
            let thick: f32 = (0..nz).map(|k| c[(k * ny + j) * nx + i]).sum();
            paint(nx * ZOOM + GAP, i, j, thick);
        }
    }
}
