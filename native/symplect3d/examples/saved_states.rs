//! Simulates a falling sheet of silk once and keeps its state at every frame in a file. Each
//! frame is then drawn from its own file, in any order and on any machine, although every
//! state follows from the one before.
//!
//! ```bash
//! cargo run --release --example saved_states -- simulate 60
//! cargo run --release --example saved_states -- render --frame 45 --out out
//! ```
//!
//! The states are in the folder that the variable SAVED_STATES names, by default out/states.
//! Those that are already there are read instead of computed, so `simulate` goes on where a
//! run was stopped, with the same bits. `render` takes the arguments that scripts/farm.py
//! passes to a renderer. See docs/distributed-rendering.md.

use std::error::Error;
use std::fs::{self, File, OpenOptions};
use std::io::{self, ErrorKind, Read, Write};
use std::path::{Path, PathBuf};
use std::{env, process};

use symplect3d::backend::CpuRayonBackend;
use symplect3d::bvh::{ray_triangle, Aabb, Bvh};
use symplect3d::camera::Camera;
use symplect3d::cloth::{Cloth, ClothMesh, ClothStep, Fabric};
use symplect3d::field::WindField;
use symplect3d::glam::{Vec2, Vec3};
use symplect3d::material::{LightingRig, Material};
use symplect3d::math::Ray;
use symplect3d::qa::QaReport;
use symplect3d::render::{try_render_with, Region, RenderConfig, RenderOptions, Scene};
use symplect3d::sdf::{sd_sphere, Hit, SdfSample};

const USAGE: &str = "usage: saved_states simulate [FRAMES] | render [--frame N] [--width PX] \
                     [--height PX] [--samples N] [--region X,Y,W,H] [--out DIR] [--qa-json FILE]";
const NAME: &str = "saved_states";
/// Increase it when the layout of the files or the code of the simulation changes.
const VERSION: u32 = 1;
const FPS: u32 = 30;
const FLOOR_ID: u16 = 0;
const BALL_ID: u16 = 1;
const SILK_ID: u16 = 2;
/// The sheet rests slightly inside its colliders in places, so it wins over a solid that is
/// less than this far in front of it.
const SINK: f32 = 3e-3;

/// Every number that the simulation depends on. A state file repeats all of them.
#[derive(Debug, Clone, Copy)]
struct Fall {
    /// Vertices along each side of the sheet, which measures 1 m.
    side: usize,
    fabric: Fabric,
    /// Of the sheet above the floor at the start, in m.
    height: f32,
    wind: WindField,
    step: ClothStep,
    ball: Vec3,
    radius: f32,
}

impl Default for Fall {
    fn default() -> Self {
        Self {
            side: 96,
            fabric: Fabric::SILK,
            height: 1.1,
            wind: WindField {
                base_velocity: Vec3::new(1.5, 0.0, 0.4),
                gust_amplitude: 0.8,
                gust_frequency_hz: 0.5,
                turbulence_scale: 1.5,
            },
            step: ClothStep::default(),
            ball: Vec3::new(0.0, 0.6, 0.0),
            radius: 0.3,
        }
    }
}

impl Fall {
    /// The sheet of frame 0.
    fn start(&self) -> Result<Cloth, &'static str> {
        let place = |uv: Vec2| Vec3::new(uv.x - 0.5, self.height, uv.y - 0.5);
        Cloth::new(self.side, self.side, Vec2::ONE, self.fabric, place)
    }

    /// Moves the sheet from `frame` to the next one. The time comes from the frame number and
    /// not from a running sum, so a restored sheet meets the same wind.
    fn advance(&self, sheet: &mut Cloth, frame: u32) -> Result<(), &'static str> {
        let wind = self.wind.at_time(frame as f32 / FPS as f32);
        let solids = |p: Vec3| {
            let ball = sd_sphere(p - self.ball, self.radius);
            SdfSample::new(p.y, FLOOR_ID).union(SdfSample::new(ball, BALL_ID))
        };
        sheet.step_with(&CpuRayonBackend::new(), self.step, wind, solids)
    }

    /// The line of text at the start of a file. Another version, size or setting changes it.
    fn header(&self, frame: u32) -> String {
        let library = env!("CARGO_PKG_VERSION");
        format!("symplect3d {library} {NAME} {VERSION}, frame {frame} at {FPS} fps, {self:?}\n")
    }

    /// The header, then the positions and the velocities as little-endian `f32`, then
    /// [Cloth::state_hash]. The hash finds accidents, not forgeries.
    fn encode(&self, frame: u32, sheet: &Cloth) -> Vec<u8> {
        let mut bytes = self.header(frame).into_bytes();
        for field in [&sheet.positions, &sheet.velocities] {
            for axis in [&field.x, &field.y, &field.z] {
                bytes.extend(axis.iter().flat_map(|v| v.to_le_bytes()));
            }
        }
        bytes.extend(sheet.state_hash().to_le_bytes());
        bytes
    }

    /// Length of the positions and the velocities in a file.
    fn size(&self) -> usize {
        6 * 4 * self.side * self.side
    }

    fn decode(&self, frame: u32, bytes: &[u8]) -> Result<Cloth, &'static str> {
        let mut sheet = self.start()?;
        let (numbers, hash) = bytes
            .strip_prefix(self.header(frame).as_bytes())
            .ok_or("it belongs to another version, frame or simulation")?
            .split_last_chunk()
            .filter(|(numbers, _)| numbers.len() == self.size())
            .ok_or("it has the wrong size")?;
        let mut numbers = numbers.chunks_exact(4);
        for field in [&mut sheet.positions, &mut sheet.velocities] {
            for axis in [&mut field.x, &mut field.y, &mut field.z] {
                for (value, bytes) in axis.iter_mut().zip(&mut numbers) {
                    *value = f32::from_le_bytes(bytes.try_into().expect("four bytes"));
                }
            }
        }
        if sheet.state_hash() != u64::from_le_bytes(*hash) {
            return Err("its numbers do not match their hash");
        }
        Ok(sheet)
    }

    /// Gives the file its name when it is complete, so nobody reads half a state.
    fn save(&self, states: &Path, frame: u32, sheet: &Cloth) -> io::Result<()> {
        let path = state_path(states, frame);
        let (part, mut file) = create_part(&path)?;
        let written = file.write_all(&self.encode(frame, sheet));
        drop(file);
        written
            .and_then(|()| fs::rename(&part, path))
            .inspect_err(|_| drop(fs::remove_file(&part)))
    }

    /// Reads a state, or one byte more of a longer file, which is enough to refuse it.
    fn read(&self, frame: u32, file: impl Read) -> io::Result<Vec<u8>> {
        let size = self.header(frame).len() + self.size() + size_of::<u64>();
        let mut bytes = Vec::new();
        file.take(size as u64 + 1).read_to_end(&mut bytes)?;
        Ok(bytes)
    }

    fn load(&self, states: &Path, frame: u32) -> Result<Cloth, String> {
        open_regular(&state_path(states, frame))
            .and_then(|file| self.read(frame, file))
            .map_err(|e| e.to_string())
            .and_then(|bytes| Ok(self.decode(frame, &bytes)?))
            .map_err(|e| format!("cannot use the state of frame {frame}: {e}"))
    }

    /// Writes the states that are missing or refused. Returns how many, and the last sheet.
    fn simulate(&self, states: &Path, frames: u32) -> Result<(u32, Cloth), Box<dyn Error>> {
        fs::create_dir_all(states)?;
        let (mut computed, mut sheet) = (0, self.start()?);
        for frame in 0..frames {
            if let Ok(saved) = self.load(states, frame) {
                sheet = saved;
                continue;
            }
            if frame > 0 {
                self.advance(&mut sheet, frame - 1)?;
            }
            self.save(states, frame, &sheet)?;
            computed += 1;
        }
        Ok((computed, sheet))
    }
}

fn state_path(states: &Path, frame: u32) -> PathBuf {
    states.join(format!("state_{frame:04}.bin"))
}

/// Opens a file, but no pipe, where it would wait until somebody writes, and no link, which may
/// lead to one. Whoever can write to the folder can still exchange the file between the two
/// steps.
fn open_regular(path: &Path) -> io::Result<File> {
    if !fs::symlink_metadata(path)?.is_file() {
        return Err(io::Error::other("it is not a regular file"));
    }
    File::open(path)
}

/// Creates a file next to `path` under a name that nothing has yet. What is already there may
/// belong to another run, or be a link to a file elsewhere.
fn create_part(path: &Path) -> io::Result<(PathBuf, File)> {
    let mut number = 0;
    loop {
        let part = path.with_extension(format!("{}-{number}.part", process::id()));
        match OpenOptions::new().write(true).create_new(true).open(&part) {
            Err(e) if e.kind() == ErrorKind::AlreadyExists => number += 1,
            file => return Ok((part, file?)),
        }
    }
}

/// One moment of the fall, with all that is needed to draw it.
struct Moment {
    fall: Fall,
    silk: ClothMesh,
    tree: Bvh,
    lighting: LightingRig,
}

impl Moment {
    fn new(fall: Fall, sheet: &Cloth) -> Result<Self, Box<dyn Error>> {
        let silk = sheet.refined_mesh(4)?;
        let around = |triangle: &[u32; 3]| {
            let [a, b, c] = triangle.map(|i| silk.positions[i as usize]);
            Aabb::new(a.min(b).min(c), a.max(b).max(c))
        };
        let boxes: Vec<Aabb> = silk.triangles.iter().map(around).collect();
        Ok(Self {
            fall,
            tree: Bvh::new(&boxes)?,
            silk,
            lighting: LightingRig {
                sun_dir: Vec3::new(-0.55, 0.70, 0.30).normalize(),
                sun_color: Vec3::new(3.4, 3.1, 2.7),
                sky_zenith: Vec3::new(0.18, 0.34, 0.68),
                sky_horizon: Vec3::new(0.60, 0.70, 0.84),
                ground_bounce: Vec3::new(0.24, 0.20, 0.16),
                fog_density: 0.0,
            },
        })
    }

    fn silk_at(&self, ray: &Ray, t_max: f32, i: u32) -> Option<(f32, f32, f32)> {
        let [a, b, c] = self.silk.triangles[i as usize].map(|i| self.silk.positions[i as usize]);
        ray_triangle(ray, t_max, a, b, c)
    }

    /// The floor and the ball, seen from outside.
    fn solids(&self, ray: &Ray) -> Option<Hit> {
        let hit = |t: f32, normal: Vec3, surface_id: u16| Hit {
            t,
            position: ray.at(t),
            normal,
            surface_id,
        };
        let floor = -ray.origin.y / ray.dir.y;
        let floor = (ray.dir.y < 0.0 && floor > 0.0 && floor < 50.0).then_some(floor);
        let to = ray.origin - self.fall.ball;
        let b = to.dot(ray.dir);
        let under = b * b - (to.length_squared() - self.fall.radius * self.fall.radius);
        let ball = -b - under.max(0.0).sqrt();
        if under > 0.0 && ball > 0.0 && floor.is_none_or(|floor| ball < floor) {
            let normal = (ray.at(ball) - self.fall.ball) / self.fall.radius;
            return Some(hit(ball, normal, BALL_ID));
        }
        floor.map(|t| hit(t, Vec3::Y, FLOOR_ID))
    }
}

impl Scene for Moment {
    fn name(&self) -> &'static str {
        NAME
    }

    fn description(&self) -> &'static str {
        "a sheet of silk that falls onto a ball, drawn from a saved state"
    }

    fn camera(&self, _: f32) -> Camera {
        let target = Vec3::new(0.0, 0.6, 0.0);
        Camera::look_at(Vec3::new(1.2, 1.6, 1.6), target, Vec3::Y, 40.0)
    }

    fn trace_primary(&self, ray: &Ray, _: f32) -> Option<Hit> {
        let solid = self.solids(ray);
        let far = solid.map_or(50.0, |s| s.t + SINK);
        let nearest = self.tree.closest(ray, far, |i, limit| {
            self.silk_at(ray, limit, i).map(|hit| hit.0)
        });
        let Some((t, i)) = nearest else {
            return solid;
        };
        let (_, u, v) = self.silk_at(ray, f32::INFINITY, i)?;
        let [a, b, c] = self.silk.triangles[i as usize].map(|i| self.silk.normals[i as usize]);
        let normal = (a * (1.0 - u - v) + b * u + c * v).normalize_or(Vec3::Y);
        Some(Hit {
            t,
            position: ray.at(t),
            // Both sides of the sheet are seen.
            normal: if normal.dot(ray.dir) > 0.0 {
                -normal
            } else {
                normal
            },
            surface_id: SILK_ID,
        })
    }

    fn shade_beauty(&self, ray: &Ray, hit: Option<&Hit>, time: f32) -> Vec3 {
        self.shade_pair(ray, hit, time).0
    }

    fn shade_clay(&self, ray: &Ray, hit: Option<&Hit>, time: f32) -> f32 {
        self.shade_pair(ray, hit, time).1
    }

    fn shade_pair(&self, ray: &Ray, hit: Option<&Hit>, _: f32) -> (Vec3, f32) {
        let light = &self.lighting;
        let Some(hit) = hit else {
            return (light.sample_sky(ray.dir), 0.55);
        };
        let to_sun = Ray::new(hit.position + hit.normal * 1e-3, light.sun_dir);
        let sunlit = hit.normal.dot(light.sun_dir) > 0.0
            && self.solids(&to_sun).is_none()
            && !self.tree.any(&to_sun, 10.0, |i, limit| {
                self.silk_at(&to_sun, limit, i).is_some()
            });
        let shadow = if sunlit { 1.0 } else { 0.0 };
        let albedo = match hit.surface_id {
            FLOOR_ID => Vec3::new(0.34, 0.31, 0.27),
            BALL_ID => Vec3::new(0.10, 0.16, 0.24),
            _ => Vec3::new(0.52, 0.09, 0.08),
        };
        let material = Material::matte(albedo, 0.6);
        (
            light.shade_beauty(&material, hit.normal, -ray.dir, shadow, 1.0),
            light.shade_clay(hit.normal, -ray.dir, shadow, 1.0),
        )
    }
}

/// Draws one frame from its state alone, with the file names of `symplect3d render`.
fn render(fall: Fall, states: &Path, arguments: &[String]) -> Result<(), Box<dyn Error>> {
    let mut cfg = RenderConfig {
        width: 640,
        height: 360,
        frame: 0,
        fps: FPS,
        samples: 4,
    };
    let mut options = RenderOptions::default();
    let (mut out, mut report) = (PathBuf::from("out"), None);
    for pair in arguments.chunks(2) {
        let [flag, value] = pair else {
            return Err(USAGE.into());
        };
        let numbers: Result<Vec<u32>, _> = value.split(',').map(str::parse).collect();
        match (flag.as_str(), &numbers.unwrap_or_default()[..]) {
            ("--width", &[n]) => cfg.width = n,
            ("--height", &[n]) => cfg.height = n,
            ("--samples", &[n]) => cfg.samples = n,
            ("--frame", &[n]) => cfg.frame = n,
            ("--region", &[x, y, width, height]) => {
                options = options.region(Region {
                    x,
                    y,
                    width,
                    height,
                });
            }
            ("--out", _) => out = value.into(),
            ("--qa-json", _) => report = Some(value.into()),
            // There is only one choice for these.
            ("--fps", &[FPS]) => {}
            ("--scene", _) if value == NAME => {}
            ("--pass", _) if value == "both" => {}
            _ => return Err(format!("cannot use {flag} {value}. {USAGE}").into()),
        }
    }
    let scene = Moment::new(fall, &fall.load(states, cfg.frame)?)?;
    let pair = try_render_with(&scene, &CpuRayonBackend::new(), cfg, options)?;
    let qa = QaReport::evaluate(NAME, cfg.frame, &pair);
    if !qa.pass {
        return Err(format!("QA failed: {}", qa.to_json()).into());
    }
    fs::create_dir_all(&out)?;
    pair.beauty
        .save_png(out.join(format!("beauty_{:04}.png", cfg.frame)))?;
    pair.clay
        .save_png(out.join(format!("clay_{:04}.png", cfg.frame)))?;
    qa.save_json(report.unwrap_or_else(|| out.join("qa.json")))?;
    Ok(())
}

fn main() -> Result<(), Box<dyn Error>> {
    let arguments: Vec<String> = env::args().skip(1).collect();
    let states = env::var_os("SAVED_STATES").map_or("out/states".into(), PathBuf::from);
    let fall = Fall::default();
    match arguments.split_first() {
        Some((command, [])) if command == "--version" => {
            println!(
                "{NAME} {VERSION} of symplect3d {}",
                env!("CARGO_PKG_VERSION")
            );
        }
        Some((command, rest)) if command == "simulate" && rest.len() < 2 => {
            let frames = rest.first().map_or(Ok(60), |n| n.parse::<u32>())?;
            let (computed, last) = fall.simulate(&states, frames)?;
            let read = frames - computed;
            println!(
                "{computed} states computed, {read} read from {}",
                states.display()
            );
            println!("hash of the last state: {:016x}", last.state_hash());
        }
        Some((command, rest)) if command == "render" => render(fall, &states, rest)?,
        _ => return Err(USAGE.into()),
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[cfg(unix)]
    use std::{sync::mpsc, thread, time::Duration};

    const FRAMES: u32 = 16;

    /// Few enough vertices for a build without optimization.
    fn small() -> Fall {
        Fall {
            side: 24,
            ..Fall::default()
        }
    }

    /// The sheets of one run that nothing interrupts.
    fn straight() -> Vec<Cloth> {
        let (fall, mut sheet) = (small(), small().start().unwrap());
        let mut sheets = vec![sheet.clone()];
        for frame in 0..FRAMES - 1 {
            fall.advance(&mut sheet, frame).unwrap();
            sheets.push(sheet.clone());
        }
        // By then it has met the ball, so contacts are part of what is compared.
        let middle = sheet.positions.get(sheet.index(12, 12)).y;
        assert!((middle - 0.9).abs() < 0.02, "the middle is at {middle} m");
        assert!(sheet.positions.get(0).y < 0.8);
        sheets
    }

    fn with_folder(name: &str, test: impl FnOnce(&Path)) {
        let folder = env::temp_dir().join(format!("{NAME}-{name}-{}", process::id()));
        let _ = fs::remove_dir_all(&folder);
        fs::create_dir(&folder).unwrap();
        test(&folder);
        fs::remove_dir_all(&folder).unwrap();
    }

    #[test]
    fn a_restored_sheet_goes_on_with_the_same_bits() {
        let (fall, sheets) = (small(), straight());
        for (frame, pair) in (0..).zip(sheets.windows(2)) {
            let state = fall.encode(frame, &pair[0]);
            let mut restored = fall.decode(frame, &state).unwrap();
            assert_eq!(fall.encode(frame, &restored), state);
            fall.advance(&mut restored, frame).unwrap();
            assert_eq!(
                fall.encode(frame + 1, &restored),
                fall.encode(frame + 1, &pair[1]),
                "after a restart at frame {frame}"
            );
        }
    }

    #[test]
    fn simulate_only_computes_what_is_missing_or_refused() {
        let (fall, sheets) = (small(), straight());
        with_folder("simulate", |states| {
            assert_eq!(fall.simulate(states, 9).unwrap().0, 9);
            assert_eq!(fall.simulate(states, FRAMES).unwrap().0, FRAMES - 9);
            fs::remove_file(state_path(states, 3)).unwrap();
            fs::write(state_path(states, 11), "half a st").unwrap();
            let (computed, last) = fall.simulate(states, FRAMES).unwrap();
            assert_eq!(computed, 2);
            assert_eq!(last.state_hash(), sheets.last().unwrap().state_hash());
            for (frame, sheet) in (0..).zip(&sheets) {
                let state = fs::read(state_path(states, frame)).unwrap();
                assert!(state == fall.encode(frame, sheet), "frame {frame}");
            }
            assert_eq!(fs::read_dir(states).unwrap().count(), sheets.len());
        });
    }

    #[test]
    fn nothing_is_written_through_a_link() {
        let (fall, sheet) = (small(), small().start().unwrap());
        // Windows lets only administrators make symbolic links.
        let links: &[fn(&Path, &Path) -> io::Result<()>] = &[
            |file, link| fs::hard_link(file, link),
            #[cfg(unix)]
            |file, link| std::os::unix::fs::symlink(file, link),
        ];
        for link in links {
            with_folder("links", |folder| {
                let (states, outside) = (folder.join("states"), folder.join("outside"));
                fs::create_dir(&states).unwrap();
                fs::write(&outside, "keep").unwrap();
                // One name that anybody can guess, and the first one that this process tries.
                let path = state_path(&states, 7);
                let first = format!("{}-0.part", process::id());
                let taken = ["part", &first].map(|name| path.with_extension(name));
                for name in taken.iter().chain([&path]) {
                    link(&outside, name).unwrap();
                }
                fall.save(&states, 7, &sheet).unwrap();
                assert!(fs::read(&path).unwrap() == fall.encode(7, &sheet));
                for file in taken.iter().chain([&outside]) {
                    assert_eq!(fs::read_to_string(file).unwrap(), "keep", "{file:?}");
                }

                // A state that cannot get its name does not stay under the other one.
                fs::create_dir_all(state_path(&states, 8).join("in the way")).unwrap();
                fall.save(&states, 8, &sheet).unwrap_err();
                assert_eq!(fs::read_dir(&states).unwrap().count(), 4);
            });
        }
    }

    #[cfg(unix)]
    #[test]
    fn a_state_is_not_read_through_a_link_or_from_a_pipe() {
        let (fall, sheet) = (small(), small().start().unwrap());
        with_folder("special", |states| {
            let (path, elsewhere) = (state_path(states, 7), states.join("elsewhere"));
            fall.save(states, 7, &sheet).unwrap();
            assert!(fall.load(states, 7).is_ok());
            fs::rename(&path, &elsewhere).unwrap();
            std::os::unix::fs::symlink(&elsewhere, &path).unwrap();
            assert!(fs::read(&path).unwrap() == fall.encode(7, &sheet));
            for what in ["link", "pipe"] {
                // In a thread, because opening a pipe would never end.
                let (tell, told) = mpsc::channel();
                let folder = states.to_path_buf();
                thread::spawn(move || tell.send(fall.load(&folder, 7).err()));
                let error = told.recv_timeout(Duration::from_secs(10)).expect(what);
                let expected = "cannot use the state of frame 7: it is not a regular file";
                assert_eq!(error.as_deref(), Some(expected), "{what}");
                fs::remove_file(&path).unwrap();
                let made = process::Command::new("mkfifo").arg(&path).status();
                assert!(made.unwrap().success());
            }
        });
    }

    #[test]
    fn a_state_that_does_not_fit_is_refused() {
        let fall = small();
        let state = fall.encode(7, &straight()[7]);
        let refusal = |fall: Fall, frame, state: &[u8]| fall.decode(frame, state).err();
        assert_eq!(refusal(fall, 7, &state), None);
        let versions = format!(
            "symplect3d {} {NAME} {VERSION}, ",
            env!("CARGO_PKG_VERSION")
        );
        assert!(state.starts_with(versions.as_bytes()));

        let other = Some("it belongs to another version, frame or simulation");
        assert_eq!(refusal(fall, 8, &state), other);
        assert_eq!(refusal(Fall { side: 25, ..fall }, 7, &state), other);
        let mut calm = fall;
        calm.wind.gust_amplitude = 0.0;
        assert_eq!(refusal(calm, 7, &state), other);

        let size = Some("it has the wrong size");
        let numbers = fall.header(7).len();
        for end in [numbers, numbers + 8, state.len() - 4, state.len() - 1] {
            assert_eq!(refusal(fall, 7, &state[..end]), size, "{end} bytes");
        }
        assert_eq!(refusal(fall, 7, &[&state[..], &[0; 4]].concat()), size);
        // Nobody needs memory for a longer file to find that out.
        let mut more = io::repeat(0).take(1 << 20);
        let read = fall.read(7, state.chain(&mut more)).unwrap();
        assert_eq!(refusal(fall, 7, &read), size);
        assert_eq!(more.limit(), (1 << 20) - 1);

        for i in (0..state.len()).step_by(97).chain([state.len() - 1]) {
            let mut damaged = state.clone();
            damaged[i] ^= 1;
            let hash = Some("its numbers do not match their hash");
            let expected = if i < numbers { other } else { hash };
            assert_eq!(refusal(fall, 7, &damaged), expected, "byte {i}");
        }

        with_folder("refused", |states| {
            let error = fall.load(states, 7).err().unwrap();
            assert!(error.contains("the state of frame 7"), "{error}");
        });
    }

    #[test]
    fn a_frame_from_its_file_has_the_pixels_of_one_that_was_never_saved() {
        let (fall, sheets) = (small(), straight());
        let draw = |sheet: &Cloth, options| {
            let cfg = RenderConfig {
                width: 48,
                height: 27,
                frame: FRAMES - 1,
                fps: FPS,
                samples: 1,
            };
            let scene = Moment::new(fall, sheet).unwrap();
            try_render_with(&scene, &CpuRayonBackend::new(), cfg, options).unwrap()
        };
        let [before, last] = [&sheets[14], &sheets[15]];
        let whole = draw(last, RenderOptions::default());
        for id in [FLOOR_ID, BALL_ID, SILK_ID] {
            assert!(whole.geometry.iter().any(|g| g.surface_id == id), "{id}");
        }
        let earlier = draw(before, RenderOptions::default());
        assert_ne!(earlier.geometry_hash, whole.geometry_hash);
        let part = RenderOptions::default().region(Region {
            x: 5,
            y: 2,
            width: 30,
            height: 20,
        });
        with_folder("render", |folder| {
            fall.simulate(folder, FRAMES).unwrap();
            for (region, pair) in [("0,0,48,27", whole), ("5,2,30,20", draw(last, part))] {
                let fixed = "--scene saved_states --pass both --width 48 --height 27 --fps 30";
                let fixed = format!("{fixed} --samples 1 --frame 15 --region {region}");
                let mut arguments: Vec<String> = fixed.split(' ').map(String::from).collect();
                let (out, qa) = (folder.join(region), folder.join("report.json"));
                arguments.extend(["--out".into(), out.display().to_string()]);
                arguments.extend(["--qa-json".into(), qa.display().to_string()]);
                render(fall, folder, &arguments).unwrap();
                let report = QaReport::evaluate(NAME, 15, &pair).to_json();
                assert_eq!(fs::read_to_string(qa).unwrap(), report);
                let expected = folder.join("expected.png");
                for (image, name) in [(&pair.beauty, "beauty"), (&pair.clay, "clay")] {
                    image.save_png(&expected).unwrap();
                    let file = fs::read(out.join(format!("{name}_0015.png"))).unwrap();
                    assert!(file == fs::read(&expected).unwrap(), "{name} of {region}");
                }
            }
            for wrong in ["--shutter 180", "--fps 24", "--width 9,x", "--frame"] {
                let wrong: Vec<String> = wrong.split(' ').map(String::from).collect();
                assert!(render(fall, folder, &wrong).is_err(), "{wrong:?}");
            }
        });
    }
}
