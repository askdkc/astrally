//! `render --proof` and `verify`.
//!
//! A proof is a JSON file with the settings of a render, the QA of each frame and the size and
//! SHA-256 of every file that the render wrote. It names files only relative to its own
//! directory. [verify] renders again in a new temporary directory and passes only if the files
//! on disk, the new render and the proof agree bit for bit.
//!
//! A proof is not signed. It shows whether files and settings still match each other, not who
//! made them.

use std::collections::{HashMap, HashSet};
use std::env;
use std::error::Error;
use std::fmt;
use std::fs::{self, File};
use std::io::{self, ErrorKind, Read, Write};
use std::num::NonZeroU32;
use std::path::{Component, Path, PathBuf};
use std::sync::atomic::{AtomicU32, Ordering};
use std::time::{Instant, SystemTime, UNIX_EPOCH};

use symplect3d::motion::MotionOptions;
use symplect3d::qa::QaReport;
use symplect3d::render::{Region, RenderConfig, RenderOptions};
use symplect3d::scenes::BuiltinScene;

use self::json::Value;
use self::sha256::Sha256;
use crate::device::is_windows_device;
use crate::machine::Json;
use crate::{context, invalid, name_file, output, print_line, QaFailure, RenderJob, PASSES};

mod json;
mod sha256;

const SCHEMA: &str = "symplect3d.proof";
const SCHEMA_VERSION: u32 = 1;
/// The most frames and bytes of a proof. They limit its size, not the work of rendering it,
/// which [MAX_WORK] does.
const MAX_FRAMES: u32 = 10_000;
const MAX_BYTES: u64 = 64 << 20;
/// The most pixel samples (pixels of the region, times samples, times frames) that `verify`
/// renders without `--max-work`: about 500 frames of 1920x1080 at 16 samples. A proof is
/// only a small text file, so it must not be able to keep a machine busy for days.
pub(crate) const MAX_WORK: u64 = 1 << 34;
/// With a shutter, every sample also prepares its own frame of the scene. On the shore that
/// takes about 10 microseconds, so a sample counts this many pixels more.
const SHUTTER_SETUP: u64 = 256;
/// Those frames stay in memory until the picture is done, about 5.5 kB each on the shore,
/// however few pixels there are. So each sample counts at least this much work, which holds
/// [MAX_WORK] to 65,536 samples per pixel.
const SHUTTER_HELD: u64 = 1 << 18;
/// The files are results of the renderer, not measurements and not edited by hand.
const DATA_ORIGIN: &str = "computed";
/// Motion files with `--motion-background`, which estimates the motion of sky and water.
const APPROXIMATE: &str = "computed_approximate";
const SIMULATION_MODE: &str = "deterministic_cpu";
/// The scenes are procedural models, not captures of the real world.
const CONTENT: &str = "procedural";
/// There is no seed to choose: random numbers follow from pixel, sample and frame.
const SEEDING: &str = "pixel_sample_frame";
/// The last field of a proof holds the SHA-256 of all bytes before this mark.
const SEAL: &str = ",\n  \"body_sha256\": \"";

/// A proof that cannot be read, or that asks for something unsafe.
#[derive(Debug)]
pub(crate) struct InvalidProof(String);

impl fmt::Display for InvalidProof {
    fn fmt(&self, f: &mut fmt::Formatter) -> fmt::Result {
        write!(f, "invalid proof: {}", self.0)
    }
}

impl Error for InvalidProof {}

/// Files or settings that do not match their proof.
#[derive(Debug)]
pub(crate) struct VerifyFailure(usize);

impl fmt::Display for VerifyFailure {
    fn fmt(&self, f: &mut fmt::Formatter) -> fmt::Result {
        let plural = if self.0 == 1 { "" } else { "s" };
        write!(f, "verification failed with {} problem{plural}", self.0)
    }
}

impl Error for VerifyFailure {}

fn invalid_proof(message: impl Into<String>) -> io::Error {
    io::Error::other(InvalidProof(message.into()))
}

#[derive(Debug, PartialEq)]
struct Generator {
    version: String,
    git_commit: Option<String>,
    git_dirty: Option<bool>,
    arch: String,
    os: String,
    debug: bool,
}

impl Generator {
    /// This build.
    fn current() -> Self {
        Self {
            version: env!("CARGO_PKG_VERSION").into(),
            git_commit: option_env!("SYMPLECT3D_GIT_COMMIT").map(Into::into),
            git_dirty: option_env!("SYMPLECT3D_GIT_DIRTY").map(|dirty| dirty == "true"),
            arch: env::consts::ARCH.into(),
            os: env::consts::OS.into(),
            debug: cfg!(debug_assertions),
        }
    }
}

#[derive(Debug, PartialEq)]
struct MotionSettings {
    path: String,
    background: bool,
    backward: bool,
    masks: bool,
}

/// What decides the files of a render. The paths are relative to the directory of the proof.
#[derive(Debug, PartialEq)]
struct Parameters {
    scene: String,
    pass: String,
    width: u32,
    height: u32,
    frame: u32,
    frames: u32,
    fps: u32,
    samples: u32,
    shutter_degrees: Option<u32>,
    region: Option<[u32; 4]>,
    out_dir: String,
    qa_json: Option<String>,
    motion: Option<MotionSettings>,
}

impl Parameters {
    fn of(job: &RenderJob, base: &Path) -> io::Result<Self> {
        let pass = PASSES.iter().find(|(_, pass)| *pass == job.pass);
        let qa_json = job.qa_json.as_deref().map(|path| relative(base, path));
        let motion = match &job.motion {
            Some(path) => Some(MotionSettings {
                path: relative(base, path)?,
                background: job.motion_options.background,
                backward: job.motion_options.backward,
                masks: job.motion_options.validity,
            }),
            None => None,
        };
        Ok(Self {
            scene: job.scene.name().into(),
            pass: pass.expect("every pass has a name").0.into(),
            width: job.cfg.width,
            height: job.cfg.height,
            frame: job.cfg.frame,
            frames: job.frames,
            fps: job.cfg.fps,
            samples: job.cfg.samples,
            shutter_degrees: job.options.shutter.map(|part| 360 / part),
            region: job.options.region.map(|r| [r.x, r.y, r.width, r.height]),
            out_dir: relative(base, &job.out_dir)?,
            qa_json: qa_json.transpose()?,
            motion,
        })
    }

    /// The same render with its files in `root`. The paths must have passed [resolve].
    fn job(&self, root: &Path) -> Result<RenderJob, String> {
        let scene = BuiltinScene::from_name(&self.scene)
            .filter(|scene| scene.name() == self.scene)
            .ok_or_else(|| format!("unknown scene {:?}", self.scene))?;
        let (_, pass) = PASSES
            .into_iter()
            .find(|(name, _)| *name == self.pass)
            .ok_or_else(|| format!("unknown pass {:?}", self.pass))?;
        if self.frames > MAX_FRAMES {
            return Err(format!("frames must be at most {MAX_FRAMES}"));
        }
        let mut options = RenderOptions::default();
        if let Some([x, y, width, height]) = self.region {
            options = options.region(Region {
                x,
                y,
                width,
                height,
            });
        }
        if let Some(degrees) = self.shutter_degrees {
            let part = (degrees != 0 && 360 % degrees == 0)
                .then(|| NonZeroU32::new(360 / degrees))
                .flatten()
                .ok_or("shutter_degrees must divide 360")?;
            options = options.shutter(part);
        }
        let join = |path: &str| {
            if path == "." {
                root.to_owned()
            } else {
                root.join(path)
            }
        };
        let motion_options = self.motion.as_ref().map(|motion| MotionOptions {
            background: motion.background,
            backward: motion.backward,
            validity: motion.masks,
        });
        Ok(RenderJob {
            // `verify` renders on the CPU, which wrote the bytes.
            #[cfg(feature = "wgpu")]
            gpu: None,
            scene,
            pass,
            cfg: RenderConfig {
                width: self.width,
                height: self.height,
                frame: self.frame,
                fps: self.fps,
                samples: self.samples,
            },
            frames: self.frames,
            out_dir: join(&self.out_dir),
            qa_json: self.qa_json.as_deref().map(join),
            motion: self.motion.as_ref().map(|motion| join(&motion.path)),
            motion_options: motion_options.unwrap_or_default(),
            options,
        })
    }

    /// The pixel samples of the render, which its time grows with, and what a shutter adds.
    fn work(&self) -> u64 {
        let [width, height] = self
            .region
            .map_or([self.width, self.height], |r| [r[2], r[3]]);
        let mut pixels = u64::from(width).saturating_mul(height.into());
        let shutter = self.shutter_degrees.is_some();
        if shutter {
            pixels = pixels.saturating_add(SHUTTER_SETUP);
        }
        let samples = u64::from(self.samples);
        let work = pixels
            .saturating_mul(samples)
            .saturating_mul(self.frames.into());
        if shutter {
            work.max(samples.saturating_mul(SHUTTER_HELD))
        } else {
            work
        }
    }

    fn approximations(&self) -> Vec<String> {
        let background = self.motion.as_ref().is_some_and(|m| m.background);
        background
            .then(|| "motion_background".into())
            .into_iter()
            .collect()
    }

    /// Where the pixels of a file with this role come from.
    fn origin(&self, role: &str) -> &'static str {
        let filled_in = matches!(
            role,
            "flow" | "flow_mask" | "back_flow" | "back_mask" | "validity" | "back_validity"
        );
        if filled_in && !self.approximations().is_empty() {
            APPROXIMATE
        } else {
            DATA_ORIGIN
        }
    }
}

/// The integers of a [QaReport]. They tell whether Beauty and Clay share their geometry.
#[derive(Debug, PartialEq)]
struct FrameQa {
    frame: u32,
    pass: bool,
    geometry_hash: String,
    geometry_parity_mismatch_px: u64,
    clay_max_chroma_diff: u32,
    clay_non_neutral_px: u64,
    beauty_crc32: u32,
    clay_crc32: u32,
}

impl FrameQa {
    fn of(qa: &QaReport) -> Self {
        Self {
            frame: qa.frame,
            pass: qa.pass,
            geometry_hash: qa.geometry_hash_hex.clone(),
            geometry_parity_mismatch_px: qa.geometry_parity_mismatch_px,
            clay_max_chroma_diff: qa.clay_max_chroma_diff.into(),
            clay_non_neutral_px: qa.clay_non_neutral_px,
            beauty_crc32: qa.beauty_crc32,
            clay_crc32: qa.clay_crc32,
        }
    }
}

#[derive(Debug, PartialEq)]
struct Artifact {
    path: String,
    role: String,
    frame: u32,
    bytes: u64,
    sha256: String,
    data_origin: String,
}

#[derive(Debug, PartialEq)]
struct Proof {
    generator: Generator,
    data_origin: String,
    simulation_mode: String,
    content: String,
    approximations: Vec<String>,
    parameters: Parameters,
    threads: u32,
    seeding: String,
    qa: Vec<FrameQa>,
    artifacts: Vec<Artifact>,
}

impl Proof {
    fn new(parameters: Parameters) -> Self {
        // Approximate if any file is, so that a reader of this field alone is not misled.
        let origin = if parameters.approximations().is_empty() {
            DATA_ORIGIN
        } else {
            APPROXIMATE
        };
        Self {
            generator: Generator::current(),
            data_origin: origin.into(),
            simulation_mode: SIMULATION_MODE.into(),
            content: CONTENT.into(),
            approximations: parameters.approximations(),
            parameters,
            threads: 0,
            seeding: SEEDING.into(),
            qa: Vec::new(),
            artifacts: Vec::new(),
        }
    }

    /// The text of the file, with its seal.
    fn to_text(&self) -> String {
        let g = &self.generator;
        let p = &self.parameters;
        let text = |value: &Option<String>| Json::from(value.as_deref());
        let generator = Json::object([
            ("name", "symplect3d".into()),
            ("version", g.version.as_str().into()),
            ("git_commit", text(&g.git_commit)),
            ("git_dirty", g.git_dirty.into()),
            ("arch", g.arch.as_str().into()),
            ("os", g.os.as_str().into()),
            ("debug", g.debug.into()),
        ]);
        let motion = p.motion.as_ref().map(|m| {
            Json::object([
                ("path", m.path.as_str().into()),
                ("background", m.background.into()),
                ("backward", m.backward.into()),
                ("masks", m.masks.into()),
            ])
        });
        let region = p
            .region
            .map(|region| Json::list(region.into_iter().map(Json::from)));
        let parameters = Json::object([
            ("scene", p.scene.as_str().into()),
            ("pass", p.pass.as_str().into()),
            ("width", p.width.into()),
            ("height", p.height.into()),
            ("frame", p.frame.into()),
            ("frames", p.frames.into()),
            ("fps", p.fps.into()),
            ("samples", p.samples.into()),
            ("shutter_degrees", p.shutter_degrees.into()),
            ("region", nullable(region)),
            ("out_dir", p.out_dir.as_str().into()),
            ("qa_json", text(&p.qa_json)),
            ("motion", nullable(motion)),
        ]);
        let rng = Json::object([
            ("user_seed", nullable(None)),
            ("seeding", self.seeding.as_str().into()),
        ]);
        let qa = self.qa.iter().map(|q| {
            Json::object([
                ("frame", q.frame.into()),
                ("pass", q.pass.into()),
                ("geometry_hash", q.geometry_hash.as_str().into()),
                (
                    "geometry_parity_mismatch_px",
                    q.geometry_parity_mismatch_px.into(),
                ),
                ("clay_max_chroma_diff", q.clay_max_chroma_diff.into()),
                ("clay_non_neutral_px", q.clay_non_neutral_px.into()),
                ("beauty_crc32", q.beauty_crc32.into()),
                ("clay_crc32", q.clay_crc32.into()),
            ])
        });
        let artifacts = self.artifacts.iter().map(|a| {
            Json::object([
                ("path", a.path.as_str().into()),
                ("role", a.role.as_str().into()),
                ("frame", a.frame.into()),
                ("bytes", a.bytes.into()),
                ("sha256", a.sha256.as_str().into()),
                ("data_origin", a.data_origin.as_str().into()),
            ])
        });
        let approximations = self.approximations.iter().map(|a| a.as_str().into());
        let body = Json::object([
            ("schema", SCHEMA.into()),
            ("schema_version", SCHEMA_VERSION.into()),
            ("generator", generator),
            ("data_origin", self.data_origin.as_str().into()),
            ("simulation_mode", self.simulation_mode.as_str().into()),
            ("content", self.content.as_str().into()),
            ("approximations", Json::list(approximations)),
            ("parameters", parameters),
            ("threads", self.threads.into()),
            ("rng", rng),
            ("qa", Json::list(qa)),
            ("artifacts", Json::list(artifacts)),
        ])
        .to_string();
        seal(body.strip_suffix("\n}").expect("an object with fields"))
    }

    fn from_text(text: &str) -> Result<Self, String> {
        let value = json::parse(text).map_err(|e| e.to_string())?;
        let mut top = Fields::new(value, "the proof")?;
        if top.text("schema")? != SCHEMA {
            return Err(format!("schema must be {SCHEMA:?}"));
        }
        let version = top.number::<u32>("schema_version")?;
        if version != SCHEMA_VERSION {
            return Err(format!("unsupported schema_version {version}"));
        }
        let mut g = top.object("generator")?;
        if g.text("name")? != "symplect3d" {
            return Err("generator.name must be \"symplect3d\"".into());
        }
        let generator = Generator {
            version: g.text("version")?,
            git_commit: g.optional("git_commit", Fields::to_text)?,
            git_dirty: g.optional("git_dirty", Fields::to_bool)?,
            arch: g.text("arch")?,
            os: g.text("os")?,
            debug: g.bool("debug")?,
        };
        g.done()?;

        let mut p = top.object("parameters")?;
        let motion = p.optional("motion", |value, _| Fields::new(value, "motion"))?;
        let motion = match motion {
            Some(mut m) => {
                let motion = MotionSettings {
                    path: m.text("path")?,
                    background: m.bool("background")?,
                    backward: m.bool("backward")?,
                    masks: m.bool("masks")?,
                };
                m.done()?;
                Some(motion)
            }
            None => None,
        };
        let region = p.optional("region", |value, name| match value {
            Value::List(items) => items
                .into_iter()
                .map(|item| Fields::to_number(item, name))
                .collect::<Result<Vec<u32>, _>>()?
                .try_into()
                .map_err(|_| format!("{name} must have 4 numbers")),
            _ => Err(format!("{name} must be a list or null")),
        })?;
        let parameters = Parameters {
            scene: p.text("scene")?,
            pass: p.text("pass")?,
            width: p.number("width")?,
            height: p.number("height")?,
            frame: p.number("frame")?,
            frames: p.number("frames")?,
            fps: p.number("fps")?,
            samples: p.number("samples")?,
            shutter_degrees: p.optional("shutter_degrees", Fields::to_number)?,
            region,
            out_dir: p.text("out_dir")?,
            qa_json: p.optional("qa_json", Fields::to_text)?,
            motion,
        };
        p.done()?;

        let mut rng = top.object("rng")?;
        if rng.take("user_seed")? != Value::Null {
            return Err("rng.user_seed must be null, the renderer takes no seed".into());
        }
        let seeding = rng.text("seeding")?;
        rng.done()?;

        let qa = top.list("qa", |value| {
            let mut q = Fields::new(value, "a qa entry")?;
            let qa = FrameQa {
                frame: q.number("frame")?,
                pass: q.bool("pass")?,
                geometry_hash: q.text("geometry_hash")?,
                geometry_parity_mismatch_px: q.number("geometry_parity_mismatch_px")?,
                clay_max_chroma_diff: q.number("clay_max_chroma_diff")?,
                clay_non_neutral_px: q.number("clay_non_neutral_px")?,
                beauty_crc32: q.number("beauty_crc32")?,
                clay_crc32: q.number("clay_crc32")?,
            };
            q.done()?;
            Ok(qa)
        })?;
        let artifacts = top.list("artifacts", |value| {
            let mut a = Fields::new(value, "an artifact")?;
            let artifact = Artifact {
                path: a.text("path")?,
                role: a.text("role")?,
                frame: a.number("frame")?,
                bytes: a.number("bytes")?,
                sha256: a.text("sha256")?,
                data_origin: a.text("data_origin")?,
            };
            a.done()?;
            Ok(artifact)
        })?;
        let proof = Self {
            generator,
            data_origin: top.text("data_origin")?,
            simulation_mode: top.text("simulation_mode")?,
            content: top.text("content")?,
            approximations: top.list("approximations", |value| {
                Fields::to_text(value, "approximations")
            })?,
            parameters,
            threads: top.number("threads")?,
            seeding,
            qa,
            artifacts,
        };
        // Checked against the bytes of the file, not here.
        top.text("body_sha256")?;
        top.done()?;
        Ok(proof)
    }
}

fn nullable(value: Option<Json>) -> Json {
    value.unwrap_or_else(|| Json::from(None::<bool>))
}

/// Adds the last field to the body of an object.
fn seal(body: &str) -> String {
    format!("{body}{SEAL}{}\"\n}}\n", sha256::digest(body.as_bytes()))
}

/// Whether no byte has changed since [seal].
fn is_sealed(text: &str) -> bool {
    text.rfind(SEAL)
        .is_some_and(|end| seal(&text[..end]) == text)
}

/// The fields of a JSON object, each taken once. A field that nobody takes is an error.
struct Fields {
    what: &'static str,
    left: Vec<(String, Value)>,
}

impl Fields {
    fn new(value: Value, what: &'static str) -> Result<Self, String> {
        match value {
            Value::Object(left) => Ok(Self { what, left }),
            _ => Err(format!("{what} must be an object")),
        }
    }

    fn take(&mut self, name: &str) -> Result<Value, String> {
        let found = self.left.iter().position(|(key, _)| key == name);
        let found = found.ok_or_else(|| format!("{} lacks {name:?}", self.what))?;
        Ok(self.left.swap_remove(found).1)
    }

    fn done(self) -> Result<(), String> {
        match self.left.first() {
            Some((name, _)) => Err(format!("{} has an unknown field {name:?}", self.what)),
            None => Ok(()),
        }
    }

    fn to_text(value: Value, name: &str) -> Result<String, String> {
        match value {
            Value::Text(text) => Ok(text),
            _ => Err(format!("{name} must be a string")),
        }
    }

    fn to_bool(value: Value, name: &str) -> Result<bool, String> {
        match value {
            Value::Bool(value) => Ok(value),
            _ => Err(format!("{name} must be true or false")),
        }
    }

    fn to_number<T: std::str::FromStr>(value: Value, name: &str) -> Result<T, String> {
        match value {
            Value::Number(word) => word.parse().ok(),
            _ => None,
        }
        .ok_or_else(|| format!("{name} must be a whole number in range"))
    }

    fn text(&mut self, name: &str) -> Result<String, String> {
        Self::to_text(self.take(name)?, name)
    }

    fn bool(&mut self, name: &str) -> Result<bool, String> {
        Self::to_bool(self.take(name)?, name)
    }

    fn number<T: std::str::FromStr>(&mut self, name: &str) -> Result<T, String> {
        Self::to_number(self.take(name)?, name)
    }

    fn object(&mut self, name: &'static str) -> Result<Fields, String> {
        Fields::new(self.take(name)?, name)
    }

    fn optional<T>(
        &mut self,
        name: &str,
        read: impl FnOnce(Value, &str) -> Result<T, String>,
    ) -> Result<Option<T>, String> {
        match self.take(name)? {
            Value::Null => Ok(None),
            value => read(value, name).map(Some),
        }
    }

    fn list<T>(
        &mut self,
        name: &str,
        read: impl FnMut(Value) -> Result<T, String>,
    ) -> Result<Vec<T>, String> {
        match self.take(name)? {
            Value::List(items) => items.into_iter().map(read).collect(),
            _ => Err(format!("{name} must be a list")),
        }
    }
}

/// The directory that the paths of a proof start from.
fn base_of(proof: &Path) -> io::Result<PathBuf> {
    let parent = proof.parent().filter(|p| !p.as_os_str().is_empty());
    std::path::absolute(parent.unwrap_or(Path::new(".")))
}

/// Characters that change the order in which a terminal shows the text around them.
fn is_bidi_control(c: char) -> bool {
    matches!(
        c,
        '\u{61c}' | '\u{200e}' | '\u{200f}' | '\u{202a}'..='\u{202e}' | '\u{2066}'..='\u{2069}'
    )
}

/// Rejects names that could mean another file here or on another system.
fn check_name(name: &str) -> Result<(), &'static str> {
    if name.is_empty() || name == "." || name == ".." {
        Err("it has an empty, \".\" or \"..\" part")
    } else if name.contains(['\\', ':']) {
        Err("it has a backslash or a colon")
    } else if name.chars().any(|c| c.is_control() || is_bidi_control(c)) {
        Err("it has a control character")
    } else if name.ends_with(['.', ' ']) {
        // Windows drops these, so that ".. " would mean "..".
        Err("a part of it ends with a dot or a space")
    } else {
        Ok(())
    }
}

/// `path` as a proof writes it: from `base`, with `/` between the names, and `.` for `base`.
fn relative(base: &Path, path: &Path) -> io::Result<String> {
    let outside = || {
        invalid(format!(
            "--proof needs all outputs in its directory or below, but {} is not. Give the \
             paths in the same form, or choose another directory for the proof",
            path.display()
        ))
    };
    let full = std::path::absolute(path)?;
    let rest = full.strip_prefix(base).map_err(|_| outside())?;
    let mut names = Vec::new();
    for part in rest.components() {
        let Component::Normal(name) = part else {
            return Err(outside());
        };
        let name = name
            .to_str()
            .ok_or("it is not valid UTF-8")
            .and_then(|name| check_name(name).map(|()| name));
        names.push(
            name.map_err(|why| {
                invalid(format!("{} cannot go into a proof: {why}", path.display()))
            })?,
        );
    }
    if names.is_empty() {
        Ok(".".into())
    } else {
        Ok(names.join("/"))
    }
}

/// Why a path of a proof cannot be used.
#[derive(Debug)]
enum PathError {
    /// The proof is at fault.
    Unsafe(String),
    /// This machine is, for example by refusing access.
    Io(io::Error),
}

impl From<PathError> for io::Error {
    fn from(e: PathError) -> Self {
        match e {
            PathError::Unsafe(why) => io::Error::other(why),
            PathError::Io(e) => e,
        }
    }
}

/// The file of a path in a proof. It stays below `base` and passes through no link. Missing
/// parts are left for the caller to report.
fn resolve(base: &Path, path: &str) -> Result<PathBuf, PathError> {
    let refuse = |why: &str| PathError::Unsafe(format!("unsafe path: {why}"));
    let mut full = base.to_owned();
    if path == "." {
        return Ok(full);
    }
    // An absolute path starts with an empty name or has a colon.
    for name in path.split('/') {
        check_name(name).map_err(refuse)?;
        full.push(name);
        if is_windows_device(&full) {
            return Err(refuse("it names a device"));
        }
        match fs::symlink_metadata(&full) {
            Ok(found) if found.is_symlink() => {
                return Err(refuse("it passes through a symbolic link"));
            }
            Ok(_) => {}
            // A file in place of a directory also means that the file is missing.
            Err(e) if matches!(e.kind(), ErrorKind::NotFound | ErrorKind::NotADirectory) => {}
            Err(e) => return Err(PathError::Io(e)),
        }
    }
    Ok(full)
}

/// The size and SHA-256 of a regular file.
fn measure(path: &Path) -> io::Result<(u64, String)> {
    let found = fs::symlink_metadata(path)?;
    if !found.is_file() {
        return Err(io::Error::other("not a regular file"));
    }
    let mut hash = Sha256::new();
    io::copy(&mut File::open(path)?, &mut hash)?;
    Ok((hash.bytes(), hash.finish()))
}

/// Collects the proof of a render while it runs.
pub(crate) struct Recorder {
    path: PathBuf,
    base: PathBuf,
    proof: Proof,
}

impl Recorder {
    /// Fails before anything is written if the render cannot have a proof. `last` is its
    /// last frame.
    pub(crate) fn new(job: &RenderJob, last: u32, path: &Path) -> io::Result<Self> {
        let json = path
            .extension()
            .is_some_and(|ext| ext.eq_ignore_ascii_case("json"));
        if !json || fs::symlink_metadata(path).is_ok_and(|found| !found.is_file()) {
            return Err(invalid(format!(
                "--proof requires a filename that ends in .json and is no link or directory, \
                 got {}",
                path.display()
            )));
        }
        if job.frames > MAX_FRAMES {
            return Err(invalid(format!(
                "--proof takes at most {MAX_FRAMES} frames"
            )));
        }
        let base = base_of(path)?;
        let parameters = Parameters::of(job, &base)?;
        for frame in job.cfg.frame..=last {
            for (_, output) in job.outputs(frame) {
                let name = relative(&base, &output)?;
                let full = resolve(&base, &name).map_err(|e| match e {
                    PathError::Unsafe(why) => invalid(format!("{}: {why}", output.display())),
                    PathError::Io(e) => name_file(e, "check", &output),
                })?;
                // A FIFO or a device could not be read back for its digest.
                if fs::symlink_metadata(full).is_ok_and(|found| !found.is_file()) {
                    return Err(invalid(format!(
                        "{}: --proof requires outputs that are regular files",
                        output.display()
                    )));
                }
            }
        }
        Ok(Self {
            path: path.to_owned(),
            base,
            proof: Proof::new(parameters),
        })
    }

    /// Takes the files of a frame as they are on disk now.
    pub(crate) fn record(&mut self, job: &RenderJob, qa: &QaReport) -> io::Result<()> {
        for (role, output) in job.outputs(qa.frame) {
            let name = relative(&self.base, &output)?;
            let (bytes, sha256) = resolve(&self.base, &name)
                .map_err(io::Error::from)
                .and_then(|path| measure(&path))
                .map_err(|e| name_file(e, "read back", &output))?;
            self.proof.artifacts.push(Artifact {
                data_origin: self.proof.parameters.origin(role).into(),
                path: name,
                role: role.into(),
                frame: qa.frame,
                bytes,
                sha256,
            });
        }
        self.proof.qa.push(FrameQa::of(qa));
        Ok(())
    }

    /// Writes the proof, which is only done after all frames.
    pub(crate) fn publish(mut self, threads: usize) -> io::Result<()> {
        self.proof.threads = u32::try_from(threads).map_err(io::Error::other)?;
        let text = self.proof.to_text();
        if text.len() as u64 > MAX_BYTES {
            return Err(io::Error::other(
                "the proof would be larger than verify reads; render fewer frames or use \
                 shorter paths",
            ));
        }
        output::replace_file(&self.path, |file| file.write_all(text.as_bytes()))
            .map_err(|e| name_file(e, "write", &self.path))?;
        print_line(format_args!(
            "Wrote the proof of {} files to {}",
            self.proof.artifacts.len(),
            self.path.display()
        ))
    }
}

/// A new directory that only this user can use, removed when it is dropped.
struct TempDir(PathBuf);

impl TempDir {
    fn new() -> io::Result<Self> {
        static NEXT: AtomicU32 = AtomicU32::new(0);
        let mut builder = fs::DirBuilder::new();
        #[cfg(unix)]
        std::os::unix::fs::DirBuilderExt::mode(&mut builder, 0o700);
        let root = std::path::absolute(env::temp_dir())?;
        let stamp = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map_or(0, |time| time.as_nanos());
        loop {
            let id = NEXT.fetch_add(1, Ordering::Relaxed);
            let path = root.join(format!(
                "symplect3d-verify-{}-{stamp}-{id}",
                std::process::id()
            ));
            // Fails on anything that is there already, so that nothing else is used.
            match builder.create(&path) {
                Ok(()) => return Ok(Self(path)),
                Err(e) if e.kind() == ErrorKind::AlreadyExists && id < 100 => {}
                Err(e) => return Err(context(e, "cannot create a temporary directory")),
            }
        }
    }
}

impl Drop for TempDir {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

fn read_text(path: &Path) -> io::Result<String> {
    let cannot = |e| name_file(e, "read", path);
    let found = fs::symlink_metadata(path).map_err(cannot)?;
    if !found.is_file() {
        return Err(invalid_proof(format!(
            "{} is not a regular file",
            path.display()
        )));
    }
    let mut bytes = Vec::new();
    File::open(path)
        .and_then(|file| file.take(MAX_BYTES + 1).read_to_end(&mut bytes))
        .map_err(cannot)?;
    if bytes.len() as u64 > MAX_BYTES {
        return Err(invalid_proof("the file is too large"));
    }
    String::from_utf8(bytes).map_err(|_| invalid_proof("the file is not UTF-8"))
}

/// Prints one problem and counts it.
struct Problems(usize);

impl Problems {
    fn add(&mut self, what: &str, problem: impl fmt::Display) -> io::Result<()> {
        self.0 += 1;
        print_line(format_args!("FAIL  {what}: {problem}"))
    }
}

/// Stops before anything is rendered or any file of the proof is read, if a path could reach
/// outside the directory of the proof.
fn check_paths(base: &Path, proof: &Proof) -> io::Result<()> {
    let p = &proof.parameters;
    let settings = [Some(&p.out_dir), p.qa_json.as_ref()];
    let motion = p.motion.as_ref().map(|motion| &motion.path);
    let mut problems = Problems(0);
    for path in settings
        .into_iter()
        .chain([motion])
        .flatten()
        .chain(proof.artifacts.iter().map(|artifact| &artifact.path))
    {
        // Quoted, so that a control character cannot act on the terminal.
        match resolve(base, path) {
            Ok(_) => {}
            Err(PathError::Unsafe(why)) => problems.add(&format!("{path:?}"), why)?,
            Err(PathError::Io(e)) => return Err(context(e, format_args!("cannot check {path:?}"))),
        }
    }
    match problems.0 {
        0 => Ok(()),
        _ => Err(invalid_proof(
            "it names unsafe paths, so nothing was rendered",
        )),
    }
}

/// The first digits of a digest, enough to tell two apart.
fn short(digest: &str) -> String {
    digest
        .chars()
        .take(16)
        .flat_map(char::escape_default)
        .collect()
}

/// How the size and digest of `what` differ from the entry of the proof.
fn differs(listed: &Artifact, what: &str, bytes: u64, digest: &str) -> String {
    format!(
        "{what} differs from the proof: {bytes} bytes with SHA-256 {}…, the proof has {} \
         bytes with {}…",
        short(digest),
        listed.bytes,
        short(&listed.sha256)
    )
}

/// What keeps the file on disk from matching its entry. Its path must have passed [resolve].
fn check_file(base: &Path, listed: &Artifact, problems: &mut Problems) -> io::Result<()> {
    let name = &listed.path;
    match resolve(base, name)
        .map_err(io::Error::from)
        .and_then(|path| measure(&path))
    {
        Ok((bytes, digest)) if (bytes, &digest) != (listed.bytes, &listed.sha256) => {
            problems.add(name, differs(listed, "the file", bytes, &digest))
        }
        Ok(_) => Ok(()),
        Err(e) if e.kind() == ErrorKind::NotFound => problems.add(name, "the file is missing"),
        Err(e) => problems.add(name, format_args!("cannot read the file: {e}")),
    }
}

/// What keeps a file of the proof from matching its entry.
fn compare(
    base: &Path,
    listed: &Artifact,
    rendered: &Artifact,
    problems: &mut Problems,
) -> io::Result<()> {
    let name = &rendered.path;
    let before = problems.0;
    if (&listed.role, listed.frame, &listed.data_origin)
        != (&rendered.role, rendered.frame, &rendered.data_origin)
    {
        problems.add(
            name,
            format_args!(
                "the proof calls it {:?} of frame {} ({:?}), the settings make it {:?} of frame \
                 {} ({:?})",
                listed.role,
                listed.frame,
                listed.data_origin,
                rendered.role,
                rendered.frame,
                rendered.data_origin
            ),
        )?;
    }
    // Again, because it may have changed while the frames were rendered.
    check_file(base, listed, problems)?;
    if (rendered.bytes, &rendered.sha256) != (listed.bytes, &listed.sha256) {
        problems.add(
            name,
            differs(listed, "a new render", rendered.bytes, &rendered.sha256),
        )?;
    }
    if problems.0 == before {
        print_line(format_args!("ok    {name}"))?;
    }
    Ok(())
}

/// Compares the proof and the files beside it with a render of its settings.
fn check(base: &Path, proof: &Proof, rendered: &Proof, problems: &mut Problems) -> io::Result<()> {
    for (what, listed, expected) in [
        ("data_origin", &proof.data_origin, &rendered.data_origin),
        (
            "simulation_mode",
            &proof.simulation_mode,
            &rendered.simulation_mode,
        ),
        ("content", &proof.content, &rendered.content),
        ("rng.seeding", &proof.seeding, &rendered.seeding),
    ] {
        if listed != expected {
            problems.add(what, format_args!("{listed:?} should be {expected:?}"))?;
        }
    }
    if proof.approximations != rendered.approximations {
        problems.add(
            "approximations",
            format_args!(
                "{:?} should be {:?}",
                proof.approximations, rendered.approximations
            ),
        )?;
    }

    // [verify] has refused a path that is listed twice.
    let mut listed: HashMap<_, _> = proof
        .artifacts
        .iter()
        .map(|artifact| (artifact.path.as_str(), artifact))
        .collect();
    for artifact in &rendered.artifacts {
        match listed.remove(artifact.path.as_str()) {
            Some(listed) => compare(base, listed, artifact, problems)?,
            None => problems.add(&artifact.path, "the proof does not list this output")?,
        }
    }
    // In the order of the proof.
    for artifact in &proof.artifacts {
        if listed.remove(artifact.path.as_str()).is_some() {
            problems.add(&artifact.path, "the settings do not make this file")?;
        }
    }

    if proof.qa.len() != rendered.qa.len() {
        problems.add(
            "qa",
            format_args!(
                "the proof has {} frames, the settings make {}",
                proof.qa.len(),
                rendered.qa.len()
            ),
        )?;
    }
    for (listed, qa) in proof.qa.iter().zip(&rendered.qa) {
        if listed != qa {
            let what = format!("qa of frame {}", qa.frame);
            problems.add(&what, format_args!("the proof has {listed:?}, not {qa:?}"))?;
        }
    }
    Ok(())
}

/// An error of the render in `temp`. A setting that `render` would refuse makes the proof
/// invalid, not the command. Logs can be public, and on some systems the temporary directory
/// names the user, so the message does not.
fn outside_temp(e: io::Error, temp: &Path) -> io::Error {
    let message = e.to_string().replace(&temp.display().to_string(), "<temp>");
    match e.kind() {
        ErrorKind::InvalidInput => invalid_proof(message),
        kind if e.get_ref().is_some_and(|inner| inner.is::<QaFailure>()) => {
            io::Error::new(kind, QaFailure(message))
        }
        kind => io::Error::new(kind, message),
    }
}

/// Renders the settings of a proof again, in a temporary directory.
fn render_again(proof: &Proof, threads: Option<usize>) -> io::Result<Proof> {
    let temp = TempDir::new()?;
    let job = proof.parameters.job(&temp.0).map_err(invalid_proof)?;
    let threads = match threads {
        Some(threads) => threads,
        None => usize::try_from(proof.threads)
            .ok()
            .filter(|n| (1..=crate::max_threads()).contains(n))
            .ok_or_else(|| invalid_proof("threads is out of range"))?,
    };
    let refused = |e| outside_temp(e, &temp.0);
    let (last, _) = job.check().map_err(refused)?;
    let mut recorder = Recorder::new(&job, last, &temp.0.join("proof.json")).map_err(refused)?;
    let p = &proof.parameters;
    print_line(format_args!(
        "note  rendering {} frames of {} at {}x{}, {} spp on {threads} threads",
        p.frames, p.scene, p.width, p.height, p.samples
    ))?;
    job.render(Some(threads), None, |qa, _, _| {
        recorder.record(&job, qa)?;
        // The frame has its digests, so that only one frame at a time takes up space, also
        // if the run is interrupted and leaves the directory behind.
        for (_, output) in job.outputs(qa.frame) {
            let _ = fs::remove_file(output);
        }
        Ok(())
    })
    .map_err(refused)?;
    Ok(recorder.proof)
}

/// Passes only if the proof, the files beside it and a new render agree bit for bit. Each
/// file gets a line, `ok` or `FAIL`. Nothing is rendered if the files already differ from
/// the proof, or if it asks for more than `max_work` pixel samples.
pub(crate) fn verify(path: &Path, threads: Option<usize>, max_work: u64) -> io::Result<()> {
    let start = Instant::now();
    let text = read_text(path)?;
    let sealed = is_sealed(&text);
    let broken = "the file was changed or damaged, its body_sha256 does not match";
    let proof = Proof::from_text(&text).map_err(|why| {
        let note = if sealed {
            String::new()
        } else {
            format!(" ({broken})")
        };
        invalid_proof(format!("{why}{note}"))
    })?;
    let mut problems = Problems(0);
    if !sealed {
        let name = path.file_name().unwrap_or_default().to_string_lossy();
        problems.add(&name, broken)?;
    }
    let base = base_of(path)?;
    check_paths(&base, &proof)?;

    let now = Generator::current();
    let made = &proof.generator;
    if (&made.version, &made.git_commit) != (&now.version, &now.git_commit) {
        // Quoted, because the proof can hold any text.
        let commit = |g: &Generator| g.git_commit.clone().unwrap_or_else(|| "unknown".into());
        print_line(format_args!(
            "note  made by version {:?} at commit {:?}, checked with {:?} at {:?}",
            made.version,
            commit(made),
            now.version,
            commit(&now)
        ))?;
    }
    if made.git_dirty == Some(true) || now.git_dirty == Some(true) {
        print_line(format_args!(
            "note  a build had uncommitted source changes, so its commit does not describe it"
        ))?;
    }

    let before = problems.0;
    let mut names = HashSet::new();
    for artifact in &proof.artifacts {
        if !names.insert(&artifact.path) {
            problems.add(&artifact.path, "the proof lists it twice")?;
            // Reading it for every entry would let a small proof cost any amount of time.
            continue;
        }
        check_file(&base, artifact, &mut problems)?;
    }
    if problems.0 > before {
        print_line(format_args!(
            "note  nothing was rendered, because files differ from the proof"
        ))?;
        return Err(io::Error::other(VerifyFailure(problems.0)));
    }
    let work = proof.parameters.work();
    if work > max_work {
        let shutter = match proof.parameters.shutter_degrees {
            Some(_) => " (a shutter makes each sample count for more)",
            None => "",
        };
        return Err(invalid(format!(
            "the proof asks for {work} pixel samples{shutter}, more than the limit of \
             {max_work}; to render it, pass --max-work {work}"
        )));
    }

    let rendered = render_again(&proof, threads)?;
    check(&base, &proof, &rendered, &mut problems)?;
    if problems.0 > 0 {
        return Err(io::Error::other(VerifyFailure(problems.0)));
    }
    print_line(format_args!(
        "Verified {} files of {} frames bit for bit in {:.1} ms",
        rendered.artifacts.len(),
        rendered.qa.len(),
        start.elapsed().as_secs_f64() * 1000.0
    ))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn sha256_matches_the_values_of_fips_180() {
        let cases: [(&[u8], &str); 3] = [
            (
                b"",
                "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
            ),
            (
                b"abc",
                "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
            ),
            (
                b"abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq",
                "248d6a61d20638b8e5c026930c3e6039a33ce45964ff2167f6ecedd419db06c1",
            ),
        ];
        for (data, digest) in cases {
            assert_eq!(sha256::digest(data), digest);
        }
        assert_eq!(
            sha256::digest(&vec![b'a'; 1_000_000]),
            "cdc76e5c9914fb9281a1c7e284d73e67f1809a48a497200e046d39ccc7112cd0"
        );
    }

    /// The lengths around one and two blocks, fed in every way. The digest of all of them
    /// was computed with Python's hashlib.
    #[test]
    fn sha256_does_not_depend_on_the_pieces() {
        let data: Vec<u8> = (0..200).collect();
        let mut all = String::new();
        for length in 0..=data.len() {
            let whole = sha256::digest(&data[..length]);
            for piece in [1, 7, 63, 64, 65] {
                let mut hash = Sha256::new();
                data[..length].chunks(piece).for_each(|c| hash.update(c));
                assert_eq!(hash.bytes(), length as u64);
                assert_eq!(hash.finish(), whole, "{length} bytes in pieces of {piece}");
            }
            all.push_str(&whole);
        }
        assert_eq!(
            sha256::digest(all.as_bytes()),
            "b367ea311264aae50e6260b96a10761169ce3eec5d5f8f2258351f82c7252776"
        );
    }

    #[test]
    fn json_is_read_strictly() {
        let text =
            r#" {"a": [1, -0.5e+2, true, null], "\u00e9\ud83d\ude00\/": "\"\\\n", "é": {}} "#;
        let Value::Object(fields) = json::parse(text).unwrap() else {
            panic!("an object");
        };
        assert_eq!(fields[1].0, "é😀/");
        assert_eq!(fields[1].1, Value::Text("\"\\\n".into()));
        for bad in [
            "",
            "{",
            "{}{}",
            "[1,]",
            "{\"a\":1,}",
            "{\"a\":1,\"a\":2}",
            "{a:1}",
            "01",
            "1.",
            ".5",
            "+1",
            "NaN",
            "\"a",
            "\"\t\"",
            "\"\\x\"",
            "\"\\ud800\"",
            "\"\\udc00\"",
            "\"\\ud800\\u0041\"",
            "// comment\n1",
            "[[[[[[[[[[1]]]]]]]]]]",
        ] {
            assert!(json::parse(bad).is_err(), "{bad}");
        }
    }

    fn sample() -> Proof {
        let mut proof = Proof::new(Parameters {
            scene: "sunset_pole_clouds".into(),
            pass: "both".into(),
            width: 8,
            height: 4,
            frame: u32::MAX,
            frames: 1,
            fps: 30,
            samples: 1,
            shutter_degrees: Some(180),
            region: Some([1, 2, 3, 1]),
            out_dir: ".".into(),
            qa_json: Some("q\"a.json".into()),
            motion: Some(MotionSettings {
                path: "m/雲.flo".into(),
                background: true,
                backward: false,
                masks: true,
            }),
        });
        proof.threads = 3;
        proof.qa.push(FrameQa {
            frame: u32::MAX,
            pass: true,
            geometry_hash: "0123456789abcdef".into(),
            geometry_parity_mismatch_px: u64::MAX,
            clay_max_chroma_diff: 0,
            clay_non_neutral_px: 0,
            beauty_crc32: 1,
            clay_crc32: u32::MAX,
        });
        proof.artifacts.push(Artifact {
            path: "beauty_0000.png".into(),
            role: "beauty".into(),
            frame: 0,
            bytes: u64::MAX,
            sha256: sha256::digest(b"x"),
            data_origin: DATA_ORIGIN.into(),
        });
        proof
    }

    #[test]
    fn a_proof_reads_back_as_written() {
        let proof = sample();
        assert_eq!(proof.approximations, ["motion_background"]);
        let text = proof.to_text();
        assert!(is_sealed(&text));
        assert_eq!(Proof::from_text(&text).unwrap(), proof);
    }

    #[test]
    fn the_seal_notices_every_changed_bit() {
        let text = sample().to_text();
        for i in 0..text.len() {
            for bit in 0..8 {
                let mut bytes = text.clone().into_bytes();
                bytes[i] ^= 1 << bit;
                if let Ok(changed) = String::from_utf8(bytes) {
                    assert!(!is_sealed(&changed), "byte {i} bit {bit}");
                }
            }
        }
        assert!(!is_sealed(&format!("{text} ")));
        assert!(!is_sealed(""));
    }

    #[test]
    fn a_proof_has_exactly_the_fields_of_its_version() {
        let text = sample().to_text();
        for (from, to, error) in [
            (
                "\"schema_version\": 1",
                "\"schema_version\": 2",
                "schema_version 2",
            ),
            ("symplect3d.proof", "symplect3d.other", "schema must be"),
            (
                "\"width\": 8",
                "\"width\": 8, \"extra\": 1",
                "unknown field \"extra\"",
            ),
            ("\"width\": 8,", "", "lacks \"width\""),
            ("\"width\": 8", "\"width\": -8", "width must be"),
            ("\"width\": 8", "\"width\": 8.0", "width must be"),
            ("\"width\": 8", "\"width\": \"8\"", "width must be"),
            ("\"user_seed\": null", "\"user_seed\": 1", "takes no seed"),
        ] {
            assert!(text.contains(from), "{from}");
            let why = Proof::from_text(&text.replacen(from, to, 1)).unwrap_err();
            assert!(why.contains(error), "{why}");
        }
    }

    #[test]
    fn paths_of_a_proof_stay_below_it() {
        let base = std::path::absolute("some/dir").unwrap();
        assert_eq!(resolve(&base, ".").unwrap(), base);
        assert_eq!(
            resolve(&base, "a/b.png").unwrap(),
            base.join("a").join("b.png")
        );
        for path in [
            "x\u{202e}gnp",
            "a/\u{2067}",
            "",
            "/etc/passwd",
            "..",
            "../a",
            "a/../../b",
            "a/./b",
            "a//b",
            "a/",
            "C:/x",
            "C:x",
            "a\\..\\b",
            ".. /a",
            "a.",
            "a\0b",
            "a\nb",
        ] {
            let refused = resolve(&base, path);
            assert!(matches!(refused, Err(PathError::Unsafe(_))), "{path:?}");
        }
    }

    #[test]
    fn outputs_are_written_relative_to_the_proof() {
        let base = base_of(Path::new("out/proof.json")).unwrap();
        let name = |path: &str| relative(&base, Path::new(path));
        assert_eq!(name("out").unwrap(), ".");
        assert_eq!(name("./out/a/b.png").unwrap(), "a/b.png");
        for outside in ["other/a.png", "out/../a.png", "outer", "."] {
            let e = name(outside).unwrap_err();
            assert_eq!(e.kind(), ErrorKind::InvalidInput, "{outside}");
        }
        assert_eq!(
            base_of(Path::new("proof.json")).unwrap(),
            std::path::absolute(".").unwrap()
        );
    }

    #[test]
    fn errors_of_a_render_do_not_name_the_temporary_directory() {
        let temp = Path::new("/private-tmp/someone");
        let message = "cannot write /private-tmp/someone/a.png";
        for kind in [ErrorKind::PermissionDenied, ErrorKind::InvalidInput] {
            let e = outside_temp(io::Error::new(kind, message), temp);
            assert!(e.to_string().ends_with("cannot write <temp>/a.png"), "{e}");
            let invalid = e.get_ref().is_some_and(|inner| inner.is::<InvalidProof>());
            assert_eq!(invalid, kind == ErrorKind::InvalidInput);
        }
        let qa = outside_temp(io::Error::other(QaFailure(message.into())), temp);
        assert!(qa.get_ref().is_some_and(|inner| inner.is::<QaFailure>()));
        assert_eq!(qa.to_string(), "cannot write <temp>/a.png");
    }

    #[test]
    fn work_counts_the_pixel_samples_of_the_region() {
        let mut p = sample().parameters;
        (p.width, p.height, p.samples, p.frames) = (100, 10, 3, 2);
        (p.region, p.shutter_degrees) = (None, None);
        assert_eq!(p.work(), 6000);
        p.region = Some([1, 2, 5, 4]);
        assert_eq!(p.work(), 120);
        // What a forged proof can hold must not wrap around to little work.
        p.region = None;
        (p.width, p.height, p.samples, p.frames) = (u32::MAX, u32::MAX, u32::MAX, u32::MAX);
        assert_eq!(p.work(), u64::MAX);
    }

    #[test]
    fn work_counts_what_a_shutter_adds_to_each_sample() {
        let mut p = sample().parameters;
        (p.width, p.height, p.samples, p.frames) = (1920, 1080, 16, 2);
        p.region = None;
        assert_eq!(p.work(), (1920 * 1080 + 256) * 16 * 2);
        // A region of one pixel does not shrink the frames of the scene that are held.
        p.region = Some([0, 0, 1, 1]);
        (p.samples, p.frames) = (65_536, 1);
        assert_eq!(p.work(), MAX_WORK);
        p.samples = 65_537;
        assert!(p.work() > MAX_WORK);
        p.shutter_degrees = None;
        assert_eq!(p.work(), 65_537);
    }

    #[test]
    fn a_proof_that_verify_could_not_read_is_not_written() {
        let dir = TempDir::new().unwrap();
        let path = dir.0.join("proof.json");
        let mut proof = sample();
        proof.qa.clear();
        proof.artifacts = vec![Artifact {
            path: "a".repeat(MAX_BYTES as usize),
            role: "beauty".into(),
            frame: 0,
            bytes: 0,
            sha256: String::new(),
            data_origin: DATA_ORIGIN.into(),
        }];
        let recorder = Recorder {
            path: path.clone(),
            base: dir.0.clone(),
            proof,
        };
        let e = recorder.publish(1).unwrap_err();
        assert!(e.to_string().contains("larger than verify reads"), "{e}");
        assert!(!path.exists());
    }
}
