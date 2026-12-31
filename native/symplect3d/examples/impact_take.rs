// SPDX-License-Identifier: MIT
// Impact Take by tuzuminami (MIT). PHY design credit — see THIRD_PARTY_NOTICES.md, PHY.
// Bake and replay inspired by Physika by voyager-so. Engine MIT OR Apache-2.0,
// Copyright (c) 2026 Nullframe, Inc. No Physika code, add-on or binaries included.
// https://github.com/voyager-so/physika/blob/8afe8689e6494778b46c5f6d72001c03178362d1/README.md
// https://github.com/voyager-so/physika/blob/8afe8689e6494778b46c5f6d72001c03178362d1/engine/LICENSE-MIT
//! Two blocks collide in the air. The collision is computed once and every step of 1/240 s
//! gets a file with its poses and contacts. Any step is then drawn from its own file, in any
//! order. Without arguments the frames around the first contact are drawn backwards.
//!
//! The files are for drawing only. To go on with the simulation, bake again from the start.
//!
//! ```bash
//! cargo run --release --example impact_take
//! cargo run --release --example impact_take -- bake out/impact
//! cargo run --release --example impact_take -- render out/impact 60 48 56
//! ```

#[path = "support/impact.rs"]
pub mod impact;
#[path = "support/take.rs"]
pub mod take;

use std::error::Error;
use std::io;
use std::path::Path;

use symplect3d::qa::QaReport;
use symplect3d::render::ImageBuffer;

/// The bytes that [ImageBuffer::save_png] writes. It would follow a link at its destination,
/// perhaps to a snapshot.
fn encode_png(image: &ImageBuffer) -> io::Result<Vec<u8>> {
    let mut bytes = Vec::new();
    let mut encoder = png::Encoder::new(&mut bytes, image.width, image.height);
    encoder.set_color(png::ColorType::Rgb);
    encoder.set_depth(png::BitDepth::Eight);
    let mut writer = encoder.write_header().map_err(io::Error::other)?;
    writer
        .write_image_data(&image.rgb)
        .map_err(io::Error::other)?;
    writer.finish().map_err(io::Error::other)?;
    Ok(bytes)
}

fn draw(dir: &Path, tick: u32) -> Result<(), Box<dyn Error>> {
    let path = impact::path(dir, tick);
    let frame = take::Snapshot::load(&path, impact::CASE, tick)
        .map_err(|e| format!("cannot use {}: {e}", path.display()))?;
    let pair = impact::render(&frame, 640, 360, 4)?;
    let qa = QaReport::evaluate("impact_take", tick, &pair);
    if !qa.pass {
        return Err(qa.to_json().into());
    }
    let out = |name: &str, kind: &str| dir.join(format!("{name}_{tick:04}.{kind}"));
    take::publish(&out("beauty", "png"), &encode_png(&pair.beauty)?)?;
    take::publish(&out("clay", "png"), &encode_png(&pair.clay)?)?;
    take::publish(&out("qa", "json"), qa.to_json().as_bytes())?;
    println!(
        "tick {tick}, {} contacts, geometry {}",
        frame.events.len(),
        qa.geometry_hash_hex
    );
    for e in frame.events {
        println!(
            "  {:?} at {:?}, impulse {} N s",
            e.bodies, e.position, e.impulse
        );
    }
    Ok(())
}

fn main() -> Result<(), Box<dyn Error>> {
    run(&std::env::args().skip(1).collect::<Vec<_>>())
}

/// The whole program for these arguments.
pub fn run(args: &[String]) -> Result<(), Box<dyn Error>> {
    let dir = Path::new(args.get(1).map_or("out/impact_take", String::as_str));
    match args {
        [] => {
            let first = impact::bake(dir)?;
            println!("First contact at tick {first}");
            for tick in [
                first + impact::PAD,
                first + 1,
                first,
                first - 1,
                first - impact::PAD,
            ] {
                draw(dir, tick)?;
            }
        }
        [op, _] if op == "bake" => {
            let first = impact::bake(dir)?;
            println!(
                "First contact at tick {first}, saved ticks 0 through {}",
                first + impact::PAD
            );
            return Ok(());
        }
        [op, _, ticks @ ..] if op == "render" && !ticks.is_empty() => {
            for tick in ticks {
                draw(dir, tick.parse()?)?;
            }
        }
        _ => return Err("usage: impact_take [bake DIR | render DIR TICK ...]".into()),
    }
    let credits = include_str!("impact_take.rs")
        .lines()
        .take_while(|s| s.starts_with("// "))
        .map(|s| &s[3..])
        .collect::<Vec<_>>()
        .join("\n");
    take::publish(&dir.join("credits.txt"), credits.as_bytes())?;
    Ok(())
}
