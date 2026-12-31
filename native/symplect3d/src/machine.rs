//! Reports about this computer and how fast it renders, as text and as JSON.

use std::env::{self, consts};
use std::fmt;
use std::fs;
use std::io;
use std::process::Command;
use std::sync::OnceLock;
use std::thread;
use std::time::{Duration, Instant};

use rayon::ThreadPoolBuilder;
use symplect3d::backend::{ComputeBackend, CpuRayonBackend};
use symplect3d::qa::QaReport;
#[cfg(feature = "wgpu")]
use symplect3d::qa::{ImageDiff, ParityReport};
use symplect3d::render::{try_render_dual, RenderConfig, Scene};
#[cfg(feature = "wgpu")]
use symplect3d::render::{DualRenderOutput, RenderOptions};
use symplect3d::scenes::BuiltinScene;

use crate::{cannot_start, print_line, QaFailure};

/// The version of the fields in all JSON objects. Later releases may add fields to a version,
/// but do not remove, rename or redefine any.
const SCHEMA: u32 = 1;

/// A JSON value as text.
pub struct Json(String);

impl fmt::Display for Json {
    fn fmt(&self, f: &mut fmt::Formatter) -> fmt::Result {
        f.write_str(&self.0)
    }
}

impl From<&str> for Json {
    fn from(text: &str) -> Self {
        let mut json = String::from('"');
        for c in text.chars() {
            match c {
                '"' | '\\' => json.extend(['\\', c]),
                '\n' => json.push_str("\\n"),
                '\0'..='\x1f' => json.push_str(&format!("\\u{:04x}", u32::from(c))),
                _ => json.push(c),
            }
        }
        json.push('"');
        Self(json)
    }
}

macro_rules! json_from_display {
    ($($kind:ty),*) => {$(
        impl From<$kind> for Json {
            fn from(value: $kind) -> Self {
                Self(value.to_string())
            }
        }
    )*};
}
json_from_display!(bool, u32, u64, usize);

impl<T: Into<Json>> From<Option<T>> for Json {
    fn from(value: Option<T>) -> Self {
        value.map_or_else(|| Self("null".into()), Into::into)
    }
}

impl Json {
    /// A number with this many decimals, or `null` if it is not finite.
    pub fn number(value: f64, decimals: usize) -> Self {
        let finite = value.is_finite();
        finite.then(|| Self(format!("{value:.decimals$}"))).into()
    }

    pub fn list(items: impl IntoIterator<Item = Self>) -> Self {
        Self::block(['[', ']'], items.into_iter().map(|item| item.0))
    }

    pub fn object(fields: impl IntoIterator<Item = (&'static str, Self)>) -> Self {
        let fields = fields.into_iter();
        Self::block(
            ['{', '}'],
            fields.map(|(name, value)| format!("\"{name}\": {value}")),
        )
    }

    fn block([open, close]: [char; 2], items: impl Iterator<Item = String>) -> Self {
        let items: Vec<_> = items.map(|item| item.replace('\n', "\n  ")).collect();
        if items.is_empty() {
            return Self(format!("{open}{close}"));
        }
        Self(format!("{open}\n  {}\n{close}", items.join(",\n  ")))
    }

    /// The same value on one line. Strings hold no line breaks, so only the layout has some.
    pub fn line(&self) -> String {
        let lines: Vec<_> = self.0.lines().map(str::trim_start).collect();
        lines.join(" ")
    }
}

/// A JSON object that says which fields to expect.
pub fn report(kind: &str, fields: impl IntoIterator<Item = (&'static str, Json)>) -> Json {
    let head = [("schema", SCHEMA.into()), ("type", kind.into())];
    Json::object(head.into_iter().chain(fields))
}

/// What the system tells about the computer.
#[derive(Debug, Default, PartialEq)]
struct Hardware {
    model: Option<String>,
    logical_cpus: Option<usize>,
    memory_bytes: Option<u64>,
}

impl Hardware {
    fn get() -> &'static Self {
        static HARDWARE: OnceLock<Hardware> = OnceLock::new();
        HARDWARE.get_or_init(Self::read)
    }

    fn read() -> Self {
        if cfg!(target_os = "macos") {
            // The full path, so that no other program of this name runs.
            let output = Command::new("/usr/sbin/sysctl")
                .args(["machdep.cpu.brand_string", "hw.logicalcpu", "hw.memsize"])
                .output();
            let text = output.map(|output| output.stdout).unwrap_or_default();
            Self::from_sysctl(&String::from_utf8_lossy(&text))
        } else if cfg!(windows) {
            let logical_cpus = env::var("NUMBER_OF_PROCESSORS").ok();
            Self {
                model: env::var("PROCESSOR_IDENTIFIER").ok(),
                logical_cpus: logical_cpus.and_then(|count| count.parse().ok()),
                // The standard library cannot tell.
                memory_bytes: None,
            }
        } else {
            let read = |path| fs::read_to_string(path).unwrap_or_default();
            Self::from_proc(&read("/proc/cpuinfo"), &read("/proc/meminfo"))
        }
    }

    fn from_sysctl(text: &str) -> Self {
        Self {
            model: field(text, "machdep.cpu.brand_string").map(Into::into),
            logical_cpus: field(text, "hw.logicalcpu").and_then(|count| count.parse().ok()),
            memory_bytes: field(text, "hw.memsize").and_then(|bytes| bytes.parse().ok()),
        }
    }

    fn from_proc(cpuinfo: &str, meminfo: &str) -> Self {
        let names = cpuinfo.lines().filter_map(|line| line.split_once(':'));
        let cpus = names.filter(|(name, _)| name.trim() == "processor").count();
        let kib = field(meminfo, "MemTotal").and_then(|total| total.strip_suffix(" kB"));
        Self {
            // Kernels for Arm do not name the model.
            model: field(cpuinfo, "model name").map(Into::into),
            logical_cpus: (cpus > 0).then_some(cpus),
            memory_bytes: kib.and_then(|kib| kib.parse::<u64>().ok()?.checked_mul(1024)),
        }
    }
}

/// The value in the first line of the form `name: value`.
fn field<'a>(text: &'a str, name: &str) -> Option<&'a str> {
    let mut fields = text.lines().filter_map(|line| line.split_once(':'));
    let (_, value) = fields.find(|(key, _)| key.trim() == name)?;
    Some(value.trim())
}

/// The number of CPUs that the system lets this program use. On Linux, the standard library
/// counts the affinity mask and the CPU quota of the control group. It rounds a quota of 1.5
/// CPUs down to 1. Rayon starts as many threads by default.
fn available_cpus() -> usize {
    thread::available_parallelism().map_or(1, usize::from)
}

/// The vector extensions of the CPU, and those that the compiler was allowed to use everywhere.
fn cpu_features() -> [Json; 2] {
    // Both checks only take literals.
    #[allow(unused_macros)]
    macro_rules! check {
        ($detected:ident: $($name:tt)*) => {
            [
                vec![$(($name, std::arch::$detected!($name))),*],
                vec![$(($name, cfg!(target_feature = $name))),*],
            ]
        };
    }
    #[cfg(target_arch = "aarch64")]
    let found = check!(is_aarch64_feature_detected:
        "neon" "fp16" "dotprod" "i8mm" "bf16" "sve" "sve2");
    #[cfg(any(target_arch = "x86", target_arch = "x86_64"))]
    let found = check!(is_x86_feature_detected:
        "sse2" "sse4.1" "sse4.2" "avx" "avx2" "fma" "avx512f" "avx512bw" "avx512dq" "avx512vl");
    #[cfg(not(any(target_arch = "aarch64", target_arch = "x86", target_arch = "x86_64")))]
    let found: [Vec<(&str, bool)>; 2] = Default::default();
    found.map(|features| {
        let present = features.into_iter().filter(|(_, present)| *present);
        Json::list(present.map(|(name, _)| name.into()))
    })
}

/// The program and the computer behind a report. This leaves out all names of users, hosts
/// and files.
fn environment() -> [(&'static str, Json); 4] {
    let hardware = Hardware::get();
    let [machine_features, build_features] = cpu_features();
    let abi = if cfg!(target_env = "gnu") {
        Some("gnu")
    } else if cfg!(target_env = "musl") {
        Some("musl")
    } else if cfg!(target_env = "msvc") {
        Some("msvc")
    } else {
        None
    };
    let build = [
        ("arch", consts::ARCH.into()),
        ("os", consts::OS.into()),
        ("env", abi.into()),
        ("debug", cfg!(debug_assertions).into()),
        ("cpu_features", build_features),
    ];
    let cpu = [
        ("model", hardware.model.as_deref().into()),
        ("features", machine_features),
        ("logical", hardware.logical_cpus.into()),
        ("available", available_cpus().into()),
    ];
    [
        ("version", env!("CARGO_PKG_VERSION").into()),
        ("build", Json::object(build)),
        ("cpu", Json::object(cpu)),
        ("memory_bytes", hardware.memory_bytes.into()),
    ]
}

/// The graphics adapters for compute kernels, or `null` if this build cannot search for them.
fn gpu_adapters() -> Json {
    #[cfg(feature = "wgpu")]
    {
        let adapters = symplect3d::gpu::Gpu::list();
        Json::list(adapters.iter().map(|gpu| {
            Json::object([
                ("name", gpu.name.as_str().into()),
                ("api", gpu.api.into()),
                ("software", gpu.software.into()),
            ])
        }))
    }
    #[cfg(not(feature = "wgpu"))]
    None::<bool>.into()
}

/// The report of `info --json`.
pub fn info() -> Json {
    let caps = CpuRayonBackend::new().capabilities();
    let backend = Json::object([
        ("name", caps.name.into()),
        ("worker_threads", caps.worker_threads.into()),
        ("cuda_required", caps.cuda_required.into()),
        ("deterministic", caps.deterministic.into()),
    ]);
    let scenes = BuiltinScene::all().iter().map(|id| {
        Json::object([
            ("name", id.name().into()),
            ("description", id.build().description().into()),
        ])
    });
    let fields = [
        ("backends", Json::list([backend])),
        ("gpu_adapters", gpu_adapters()),
        ("scenes", Json::list(scenes)),
    ];
    report("info", environment().into_iter().chain(fields))
}

/// Durations of the same work in ms, sorted.
#[derive(Default)]
struct Times(Vec<f64>);

impl Times {
    fn add(&mut self, ms: f64) {
        let place = self.0.partition_point(|&other| other < ms);
        self.0.insert(place, ms);
    }

    /// The value below which this part of the durations lies, interpolated between neighbors.
    fn quantile(&self, part: f64) -> f64 {
        let place = part * (self.0.len() - 1) as f64;
        let [below, above] = [place.floor(), place.ceil()].map(|i| self.0[i as usize]);
        below + (above - below) * place.fract()
    }

    fn median(&self) -> f64 {
        self.quantile(0.5)
    }

    fn min(&self) -> f64 {
        self.0[0]
    }

    /// Half the distance between the quartiles, as a part of the median.
    fn spread(&self) -> f64 {
        (self.quantile(0.75) - self.quantile(0.25)) / 2.0 / self.median()
    }

    fn fields(&self) -> [(&'static str, Json); 4] {
        [
            ("runs", self.0.len().into()),
            ("median_ms", Json::number(self.median(), 3)),
            ("min_ms", Json::number(self.min(), 3)),
            ("spread", Json::number(self.spread(), 4)),
        ]
    }
}

impl fmt::Display for Times {
    fn fmt(&self, f: &mut fmt::Formatter) -> fmt::Result {
        write!(
            f,
            "median {:8.1} ms  min {:8.1} ms  spread {:4.1} %",
            self.median(),
            self.min(),
            self.spread() * 100.0
        )
    }
}

/// A picture to render again and again.
struct Picture {
    scene: Box<dyn Scene>,
    cfg: RenderConfig,
    /// Of the first run.
    qa: Option<QaReport>,
}

impl Picture {
    fn new(id: &BuiltinScene, cfg: RenderConfig) -> Self {
        let scene = id.build();
        Self {
            scene,
            cfg,
            qa: None,
        }
    }

    /// Returns the duration of a render in ms. Every run has to give the same picture.
    fn render(&mut self) -> io::Result<f64> {
        let start = Instant::now();
        let out = try_render_dual(self.scene.as_ref(), &CpuRayonBackend::new(), self.cfg)?;
        let ms = start.elapsed().as_secs_f64() * 1000.0;
        let qa = QaReport::evaluate(self.scene.name(), self.cfg.frame, &out);
        let json = qa.to_json();
        let passed = qa.pass;
        let first = self.qa.get_or_insert(qa);
        if !passed || first.to_json() != json {
            let what = if passed {
                "a repeated render differs"
            } else {
                "QA failed"
            };
            return Err(io::Error::other(QaFailure(format!("{what}: {json}"))));
        }
        Ok(ms)
    }
}

/// Repeats a round of measurements. A slow computer gets fewer rounds, but at least one.
fn repeat(rounds: u32, mut round: impl FnMut() -> io::Result<()>) -> io::Result<()> {
    let start = Instant::now();
    for done in 0..rounds {
        if done > 0 && start.elapsed() > Duration::from_secs(30) {
            break;
        }
        round()?;
    }
    Ok(())
}

fn print_header(what: fmt::Arguments) -> io::Result<()> {
    let model = Hardware::get().model.as_deref();
    print_line(format_args!(
        "symplect3d v{} on {} ({} {}), {what}",
        env!("CARGO_PKG_VERSION"),
        model.unwrap_or("an unnamed CPU"),
        consts::OS,
        consts::ARCH
    ))?;
    if cfg!(debug_assertions) {
        print_line(format_args!(
            "This is a debug build. A release build is many times faster."
        ))?;
    }
    Ok(())
}

/// Sample count of the render that shows what a further sample costs.
const SAMPLES: u32 = 4;

/// Times both scenes at the size of `small`, with one and with more samples, and at twice that
/// size. Then estimates the time of `planned` frames.
pub fn benchmark(small: RenderConfig, planned: RenderConfig, runs: u32) -> io::Result<Json> {
    let threads = rayon::current_num_threads();
    print_header(format_args!("{threads} threads, at most {runs} runs"))?;
    let sampled = RenderConfig {
        samples: SAMPLES,
        ..small
    };
    let mut rows = Vec::new();
    for id in BuiltinScene::all() {
        for cfg in [small, sampled, twice(small)] {
            rows.push((Picture::new(id, cfg), Times::default()));
        }
    }
    // The first renders also wait for the threads and the memory.
    for (picture, _) in rows.iter_mut().step_by(3) {
        picture.render()?;
    }
    // Rounds, so that a change of the load affects all pictures.
    repeat(runs, || {
        for (picture, times) in &mut rows {
            times.add(picture.render()?);
        }
        Ok(())
    })?;

    let mut renders = Vec::new();
    for (picture, times) in &rows {
        let (name, cfg) = (picture.scene.name(), picture.cfg);
        let qa = picture.qa.as_ref().expect("every picture was rendered");
        let ns_per_pixel = times.median() * 1e6 / (f64::from(cfg.width) * f64::from(cfg.height));
        let ns_per_ray = ns_per_pixel / f64::from(cfg.samples);
        print_line(format_args!(
            "{name:<20} {:>9} {:>2} spp  {times}  {ns_per_ray:7.1} ns/ray  geo_hash={}",
            format!("{}x{}", cfg.width, cfg.height),
            cfg.samples,
            qa.geometry_hash_hex
        ))?;
        let head = [
            ("scene", name.into()),
            ("width", cfg.width.into()),
            ("height", cfg.height.into()),
            ("samples", cfg.samples.into()),
        ];
        let tail = [
            ("ns_per_pixel", Json::number(ns_per_pixel, 2)),
            ("ns_per_ray", Json::number(ns_per_ray, 2)),
            ("geometry_hash", qa.geometry_hash_hex.as_str().into()),
            ("beauty_crc32", qa.beauty_crc32.into()),
            ("clay_crc32", qa.clay_crc32.into()),
        ];
        let fields = head.into_iter().chain(times.fields()).chain(tail);
        renders.push(Json::object(fields));
    }

    let from = format!(
        "medians of {w}x{h} at 1 and {SAMPLES} spp and of {}x{} at 1 spp",
        2 * small.width,
        2 * small.height,
        w = small.width,
        h = small.height
    );
    let mut estimates = Vec::new();
    for rows in rows.chunks_exact(3) {
        let name = rows[0].0.scene.name();
        let medians = [0, 1, 2].map(|i| rows[i].1.median());
        let ms = estimate(medians, small, planned);
        print_line(format_args!(
            "{name:<20} {:>9} {:>2} spp  about {ms:.0} ms per frame, estimated from the {from}",
            format!("{}x{}", planned.width, planned.height),
            planned.samples,
        ))?;
        estimates.push(Json::object([
            ("scene", name.into()),
            ("width", planned.width.into()),
            ("height", planned.height.into()),
            ("samples", planned.samples.into()),
            ("ms", Json::number(ms, 1)),
            ("from", from.as_str().into()),
        ]));
    }
    let fields = [
        ("threads", threads.into()),
        ("renders", Json::list(renders)),
        ("estimates", Json::list(estimates)),
    ];
    Ok(report("benchmark", environment().into_iter().chain(fields)))
}

/// The runs of one scene on both renderers.
#[cfg(feature = "wgpu")]
struct Compared {
    cpu: Times,
    gpu: Times,
    /// The first picture of the GPU, which is not part of `gpu`.
    first_ms: f64,
    /// Of the first run that is too far from the CPU, or else of the first run.
    parity: ParityReport,
    /// Whether all pictures of the GPU have the same bits.
    repeatable: bool,
}

/// Compares every picture of the GPU, also the timed ones, with the first one of the CPU. The
/// comparisons are not part of the times. The CPU has to repeat its own bits.
#[cfg(feature = "wgpu")]
fn compare_runs(
    runs: u32,
    on_cpu: &dyn Fn() -> io::Result<DualRenderOutput>,
    on_gpu: &dyn Fn() -> io::Result<DualRenderOutput>,
) -> io::Result<Compared> {
    let time = |render: &dyn Fn() -> io::Result<DualRenderOutput>| -> io::Result<_> {
        let start = Instant::now();
        let out = render()?;
        Ok((out, start.elapsed().as_secs_f64() * 1000.0))
    };
    let same = |a: &DualRenderOutput, b: &DualRenderOutput| {
        a.geometry_hash == b.geometry_hash
            && a.beauty.rgb == b.beauty.rgb
            && a.clay.rgb == b.clay.rgb
    };
    // The first renders also compile the shader and wait for the threads and the memory.
    // Their pictures count, their times do not, except to show the wait.
    let (reference, _) = time(on_cpu)?;
    let (picture, first_ms) = time(on_gpu)?;
    let mut parity = ParityReport::compare(&reference, &picture);
    let (mut cpu, mut gpu) = (Times::default(), Times::default());
    let mut repeatable = true;
    repeat(runs, || {
        let (again, ms) = time(on_cpu)?;
        if !same(&again, &reference) {
            let message = "a repeated render on the CPU differs";
            return Err(io::Error::other(QaFailure(message.into())));
        }
        drop(again);
        cpu.add(ms);
        let (again, ms) = time(on_gpu)?;
        gpu.add(ms);
        repeatable &= same(&again, &picture);
        if parity.pass {
            let report = ParityReport::compare(&reference, &again);
            if !report.pass {
                parity = report;
            }
        }
        Ok(())
    })?;
    Ok(Compared {
        cpu,
        gpu,
        first_ms,
        parity,
        repeatable,
    })
}

/// Renders the scenes on the CPU and on the GPU, times both and compares the pictures. Also
/// says whether all of them, in every run, are close enough.
#[cfg(feature = "wgpu")]
pub fn parity(
    gpu: &symplect3d::gpu::Gpu,
    scenes: &[BuiltinScene],
    cfg: RenderConfig,
    runs: u32,
) -> io::Result<(Json, bool)> {
    let threads = rayon::current_num_threads();
    print_header(format_args!("{threads} threads, at most {runs} runs"))?;
    print_line(format_args!("GPU: {}", gpu.info()))?;
    let backend = CpuRayonBackend::new();
    let mut rows = Vec::new();
    let mut passed = true;
    for id in scenes {
        let scene = id.build_gpu();
        let on_gpu = || gpu.render(scene.as_ref(), &backend, cfg, RenderOptions::default());
        let on_cpu = || try_render_dual(scene.as_ref(), &backend, cfg);
        let Compared {
            cpu,
            gpu: other,
            first_ms,
            parity,
            repeatable,
        } = compare_runs(runs, &on_cpu, &on_gpu)?;
        passed &= parity.pass;
        let speedup = cpu.median() / other.median();
        print_line(format_args!(
            "{} {}x{} {} spp frame {}\n  CPU     {cpu}\n  GPU     {other}  \
             {speedup:.2}x the speed, first frame {first_ms:.1} ms",
            id.name(),
            cfg.width,
            cfg.height,
            cfg.samples,
            cfg.frame
        ))?;
        let images = [("Beauty", parity.beauty), ("Clay", parity.clay)];
        for (name, diff) in images {
            let diff = diff.ok_or_else(|| io::Error::other("the renders differ in size"))?;
            print_line(format_args!(
                "  {name:<7} PSNR {:.2} dB  SSIM {:.6}  max channel diff {}  outliers {:.5} %",
                diff.psnr_db, diff.ssim, diff.max_channel_diff, diff.outlier_pct
            ))?;
        }
        print_line(format_args!(
            "  Hits    {} px show another surface, {} px another depth | pass={}",
            parity.surface_mismatch_px, parity.depth_mismatch_px, parity.pass
        ))?;
        let image = |diff: Option<ImageDiff>| {
            diff.map(|diff| {
                Json::object([
                    ("psnr_db", Json::number(diff.psnr_db, 2)),
                    ("ssim", Json::number(diff.ssim, 6)),
                    ("max_channel_diff", u32::from(diff.max_channel_diff).into()),
                    ("outlier_pct", Json::number(diff.outlier_pct, 5)),
                ])
            })
        };
        rows.push(Json::object([
            ("scene", id.name().into()),
            ("cpu", Json::object(cpu.fields())),
            ("gpu", Json::object(other.fields())),
            ("gpu_first_ms", Json::number(first_ms, 3)),
            ("gpu_repeatable", repeatable.into()),
            ("speedup", Json::number(speedup, 3)),
            ("beauty", image(parity.beauty).into()),
            ("clay", image(parity.clay).into()),
            ("surface_mismatch_px", parity.surface_mismatch_px.into()),
            ("depth_mismatch_px", parity.depth_mismatch_px.into()),
            ("pass", parity.pass.into()),
        ]));
    }
    let info = gpu.info();
    let adapter = Json::object([
        ("name", info.name.as_str().into()),
        ("api", info.api.into()),
        ("software", info.software.into()),
    ]);
    let fields = [
        ("threads", threads.into()),
        ("gpu", adapter),
        ("width", cfg.width.into()),
        ("height", cfg.height.into()),
        ("samples", cfg.samples.into()),
        ("frame", cfg.frame.into()),
        ("scenes", Json::list(rows)),
        ("pass", passed.into()),
    ];
    let report = report("parity", environment().into_iter().chain(fields));
    Ok((report, passed))
}

/// The larger frame that [benchmark] renders.
pub fn twice(small: RenderConfig) -> RenderConfig {
    RenderConfig {
        width: small.width.saturating_mul(2),
        height: small.height.saturating_mul(2),
        ..small
    }
}

/// Estimates the time of `planned` from those of `small` with one and with [SAMPLES] samples
/// and of [twice] its size.
///
/// Part of the work grows with the area of a frame. The rest is at the outlines of shapes and
/// grows with the side, so a larger frame takes less time per pixel. Two sizes tell the parts
/// apart. On an 11-core Mac, scaling by the area alone came out 3% to 13% too high.
fn estimate([one, more, large]: [f64; 3], small: RenderConfig, planned: RenderConfig) -> f64 {
    let sample = (more - one).max(0.0) / f64::from(SAMPLES - 1);
    let time = one + sample * f64::from(planned.samples - 1);
    let area = (large / one / 2.0 - 1.0).clamp(0.0, 1.0);
    let pixels = |cfg: RenderConfig| f64::from(cfg.width) * f64::from(cfg.height);
    let side = (pixels(planned) / pixels(small)).sqrt();
    time * (area * side * side + (1.0 - area) * side)
}

/// Durations at one number of threads.
struct Trial {
    threads: usize,
    times: Times,
}

/// The least duration of a run under a CPU limit in ms. Linux stops all threads for the rest of
/// each 100 ms once they have used up their share. Runs of several such periods show the speed
/// of a long render.
const LIMITED_RUN: f64 = 300.0;

/// Measures several numbers of threads, and recommends the smallest one that is about as fast
/// as the fastest. This changes no setting.
pub fn autotune(cfg: RenderConfig, runs: u32) -> io::Result<Json> {
    let (width, height) = (cfg.width, cfg.height);
    let available = available_cpus();
    let logical = Hardware::get().logical_cpus;
    let limited = logical.is_some_and(|logical| logical > available);
    let counts = thread_counts(available, limited);
    print_header(format_args!(
        "both scenes at {width}x{height}, at most {runs} runs"
    ))?;
    let mut pictures: Vec<_> = BuiltinScene::all()
        .iter()
        .map(|id| Picture::new(id, cfg))
        .collect();
    let mut pools = Vec::new();
    let mut trials: Vec<Trial> = Vec::new();
    repeat(runs, || {
        for (i, &threads) in counts.iter().enumerate() {
            let mut render = |pool: &rayon::ThreadPool| -> io::Result<f64> {
                pool.install(|| pictures.iter_mut().map(Picture::render).sum())
            };
            if i == pools.len() {
                let pool = ThreadPoolBuilder::new().num_threads(threads).build();
                let pool = pool.map_err(|e| cannot_start(threads, e))?;
                // The first render also waits for the threads.
                render(&pool)?;
                pools.push(pool);
                let times = Times::default();
                trials.push(Trial { threads, times });
            } else if limited {
                // So that the run starts with what the same threads have left of the share.
                render(&pools[i])?;
            }
            let (mut sum, mut renders) = (render(&pools[i])?, 1.0);
            while limited && sum < LIMITED_RUN {
                sum += render(&pools[i])?;
                renders += 1.0;
            }
            trials[i].times.add(sum / renders);
            let fastest = fastest(&trials);
            let limit = 1.25 * fastest.times.median();
            if threads < fastest.threads && trials[i].times.min() > limit {
                // Even fewer threads take even longer.
                break;
            }
        }
        Ok(())
    })?;

    for Trial { threads, times } in &trials {
        print_line(format_args!("{threads:>4} threads  {times}"))?;
    }
    let fastest = fastest(&trials);
    let (tolerance, recommended) = recommend(&trials, limited);
    print_line(format_args!(
        "Fastest        : {} threads\n\
         Recommended    : --threads {recommended}, the fewest within {:.1} % of the fastest\n\
         No setting was changed.",
        fastest.threads,
        tolerance * 100.0
    ))?;
    let rows = trials.iter().map(|trial| {
        let threads = [("threads", trial.threads.into())];
        Json::object(threads.into_iter().chain(trial.times.fields()))
    });
    let fields = [
        ("width", width.into()),
        ("height", height.into()),
        ("samples", cfg.samples.into()),
        ("trials", Json::list(rows)),
        ("fastest_threads", fastest.threads.into()),
        ("tolerance", Json::number(tolerance, 4)),
        ("recommended_threads", recommended.into()),
    ];
    Ok(report("autotune", environment().into_iter().chain(fields)))
}

/// Numbers of threads to measure, the largest first: all available CPUs, the powers of two and
/// the numbers halfway between those.
fn thread_counts(available: usize, limited: bool) -> Vec<usize> {
    let mut counts = vec![available];
    // The limit may include part of another CPU, which only one more thread can use.
    if limited {
        counts.push(available + 1);
    }
    let powers = (0..usize::BITS).map(|bit| 1usize << bit);
    for power in powers.take_while(|&power| power < available) {
        counts.push(power);
        if power > 1 && power / 2 * 3 < available {
            counts.push(power / 2 * 3);
        }
    }
    counts.sort_unstable_by(|a, b| b.cmp(a));
    counts
}

fn fastest(trials: &[Trial]) -> &Trial {
    trials
        .iter()
        .min_by(|a, b| a.times.median().total_cmp(&b.times.median()))
        .expect("there is a trial")
}

/// The part by which the recommended number of threads may be slower than the fastest, and that
/// number. The part is the spread of the fastest, at least 2% and at most 5%. Under a CPU limit
/// it is always 5%, because runs that all start at the same point of a period are off by a few
/// percent without any spread.
fn recommend(trials: &[Trial], limited: bool) -> (f64, usize) {
    let fastest = &fastest(trials).times;
    let least = if limited { 0.05 } else { 0.02 };
    let tolerance = fastest.spread().clamp(least, 0.05);
    let limit = fastest.median() * (1.0 + tolerance);
    let close = trials.iter().filter(|trial| trial.times.median() <= limit);
    let threads = close.map(|trial| trial.threads).min();
    (tolerance, threads.expect("the fastest is within the limit"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn json_keeps_every_character_of_a_string() {
        let text = "\"名前\"\\é😀\n\r\t\0\u{1f}\u{7f}";
        let json = "\"\\\"名前\\\"\\\\é😀\\n\\u000d\\u0009\\u0000\\u001f\u{7f}\"";
        assert_eq!(Json::from(text).0, json);
        // On one line as well.
        assert_eq!(Json::from(text).line(), json);
    }

    #[test]
    fn json_is_indented_or_on_one_line() {
        let value = Json::object([
            (
                "list",
                Json::list([1u32.into(), Json::list([]), "a\n  b".into()]),
            ),
            ("object", Json::object([("yes", true.into())])),
            ("third", Json::number(1.0 / 3.0, 3)),
            (
                "infinite",
                Json::list([f64::NAN, f64::INFINITY].map(|v| Json::number(v, 1))),
            ),
            ("none", None::<&str>.into()),
        ]);
        let text = r#"{
  "list": [
    1,
    [],
    "a\n  b"
  ],
  "object": {
    "yes": true
  },
  "third": 0.333,
  "infinite": [
    null,
    null
  ],
  "none": null
}"#;
        assert_eq!(value.0, text);
        let line = r#"{ "list": [ 1, [], "a\n  b" ], "object": { "yes": true }, "third": 0.333, "infinite": [ null, null ], "none": null }"#;
        assert_eq!(value.line(), line);
    }

    #[test]
    fn hardware_comes_from_the_text_of_the_system() {
        let mac =
            "machdep.cpu.brand_string: Apple M3 Pro\nhw.logicalcpu: 11\nhw.memsize: 19327352832\n";
        let expected = Hardware {
            model: Some("Apple M3 Pro".into()),
            logical_cpus: Some(11),
            memory_bytes: Some(18 << 30),
        };
        assert_eq!(Hardware::from_sysctl(mac), expected);
        assert_eq!(
            Hardware::from_sysctl("hw.memsize: many"),
            Hardware::default()
        );

        let cpu = |id| {
            format!("processor\t: {id}\nmodel name\t: AMD EPYC 7763: 64-Core\nflags\t\t: fpu\n\n")
        };
        let memory = "MemTotal:       16374572 kB\nMemFree:          123456 kB\n";
        let expected = Hardware {
            model: Some("AMD EPYC 7763: 64-Core".into()),
            logical_cpus: Some(2),
            memory_bytes: Some(16_374_572 * 1024),
        };
        assert_eq!(Hardware::from_proc(&(cpu(0) + &cpu(1)), memory), expected);
        let arm = Hardware::from_proc("processor\t: 0\nBogoMIPS\t: 50.00\n", "");
        assert_eq!(
            (arm.model, arm.logical_cpus, arm.memory_bytes),
            (None, Some(1), None)
        );
        assert_eq!(Hardware::from_proc("", ""), Hardware::default());
        // More bytes than the number can hold.
        let bytes = |kib: u64| {
            let memory = format!("MemTotal: {kib} kB\n");
            Hardware::from_proc("", &memory).memory_bytes
        };
        let most = u64::MAX / 1024;
        assert_eq!(bytes(most), Some(most * 1024));
        assert_eq!(bytes(most + 1), None);
    }

    fn times(ms: &[f64]) -> Times {
        let mut times = Times::default();
        ms.iter().for_each(|&ms| times.add(ms));
        times
    }

    #[test]
    fn times_are_sorted_and_interpolated() {
        let odd = times(&[5.0, 1.0, 4.0, 2.0, 3.0]);
        assert_eq!((odd.median(), odd.min()), (3.0, 1.0));
        // Quartiles 2 and 4.
        assert_eq!(odd.spread(), 1.0 / 3.0);
        let even = times(&[2.0, 1.0]);
        assert_eq!((even.median(), even.quantile(0.25)), (1.5, 1.25));
        let one = times(&[7.0]);
        assert_eq!((one.median(), one.min(), one.spread()), (7.0, 7.0, 0.0));
    }

    #[test]
    fn thread_counts_go_down_in_small_steps() {
        assert_eq!(thread_counts(11, false), [11, 8, 6, 4, 3, 2, 1]);
        assert_eq!(thread_counts(1, false), [1]);
        // Room for the rest of a limit such as 1.5.
        assert_eq!(thread_counts(1, true), [2, 1]);
        assert_eq!(thread_counts(4, true), [5, 4, 3, 2, 1]);
        for available in 1..300 {
            let counts = thread_counts(available, false);
            assert_eq!((counts[0], counts[counts.len() - 1]), (available, 1));
            for pair in counts.windows(2) {
                assert!(pair[1] < pair[0] && pair[0] <= 2 * pair[1], "{counts:?}");
            }
        }
    }

    fn recommended(trials: &[(usize, &[f64])], limited: bool) -> usize {
        let trial = |&(threads, ms): &(usize, &[f64])| Trial {
            threads,
            times: times(ms),
        };
        let trials: Vec<_> = trials.iter().map(trial).collect();
        recommend(&trials, limited).1
    }

    #[test]
    fn the_fewest_threads_near_the_fastest_are_recommended() {
        let free = |trials: &[(usize, &[f64])]| recommended(trials, false);
        // Every CPU helps, the slower ones of an 11-core Mac included.
        assert_eq!(free(&[(11, &[56.5]), (8, &[65.3]), (6, &[73.0])]), 11);
        // A machine with 8 virtual CPUs that gets the time of 4.
        let shared: [(usize, &[f64]); 4] = [(8, &[25.4]), (6, &[25.0]), (4, &[25.3]), (3, &[33.0])];
        assert_eq!(free(&shared), 4);
        // More threads than CPUs can also be slower.
        assert_eq!(free(&[(16, &[30.0]), (8, &[20.0]), (6, &[26.0])]), 8);
        // 4% more is close if the fastest varies as much, but 6% more never is.
        let varied = [80.0, 90.0, 100.0, 110.0, 120.0];
        assert_eq!(free(&[(4, &varied), (3, &[104.0])]), 3);
        assert_eq!(free(&[(4, &varied), (3, &[106.0])]), 4);
        assert_eq!(free(&[(4, &[100.0]), (3, &[104.0])]), 4);
        assert_eq!(free(&[(4, &[100.0]), (3, &[101.0])]), 3);
        // Limits of 2 and of 2.5 CPUs.
        let whole: [(usize, &[f64]); 3] = [(3, &[100.0]), (2, &[104.0]), (1, &[204.0])];
        assert_eq!(recommended(&whole, true), 2);
        let part: [(usize, &[f64]); 3] = [(3, &[100.0]), (2, &[125.0]), (1, &[250.0])];
        assert_eq!(recommended(&part, true), 3);
    }

    #[test]
    fn an_estimate_adds_work_of_the_area_and_of_the_outlines() {
        let frame = |width, height, samples| RenderConfig {
            width,
            height,
            samples,
            frame: 0,
            fps: 30,
        };
        let time = |cfg: RenderConfig| {
            let pixels = f64::from(cfg.width) * f64::from(cfg.height);
            (60e-6 * pixels + 9e-3 * pixels.sqrt()) * (0.2 + 0.8 * f64::from(cfg.samples))
        };
        let small = frame(640, 360, 1);
        let medians = [small, frame(640, 360, SAMPLES), twice(small)].map(time);
        for planned in [
            frame(1920, 1080, 4),
            frame(7680, 4320, 64),
            frame(64, 36, 1),
            small,
        ] {
            let ratio = estimate(medians, small, planned) / time(planned);
            assert!((ratio - 1.0).abs() < 1e-9, "{planned:?}: {ratio}");
        }
        // Noise can turn either difference around, but a larger frame never takes less time.
        let planned = frame(7680, 4320, 64);
        for medians in [[10.0, 9.0, 40.0], [10.0, 40.0, 15.0]] {
            assert!(estimate(medians, small, planned) > 10.0);
        }
    }

    /// Renders the same small picture in every call, except in one, which `change` spoils.
    #[cfg(feature = "wgpu")]
    fn spoiled_in(
        call: u32,
        change: fn(&mut DualRenderOutput),
    ) -> impl Fn() -> io::Result<DualRenderOutput> {
        let calls = std::cell::Cell::new(0);
        move || {
            let cfg = RenderConfig {
                width: 64,
                height: 36,
                samples: 1,
                frame: 0,
                fps: 30,
            };
            let scene = BuiltinScene::SunsetPoleClouds.build();
            let mut out = try_render_dual(scene.as_ref(), &CpuRayonBackend::new(), cfg)?;
            if calls.replace(calls.get() + 1) == call {
                change(&mut out);
            }
            Ok(out)
        }
    }

    #[cfg(feature = "wgpu")]
    #[test]
    fn every_timed_picture_of_the_gpu_has_to_be_close_to_the_cpu() {
        let good = || spoiled_in(u32::MAX, |_| {});
        let compared = compare_runs(3, &good(), &good()).unwrap();
        assert!(compared.parity.pass && compared.repeatable);
        assert_eq!((compared.cpu.0.len(), compared.gpu.0.len()), (3, 3));

        // Call 0 warms up. The others are timed.
        let black = |out: &mut DualRenderOutput| {
            out.beauty.rgb.fill(0);
            out.clay.rgb.fill(0);
        };
        for call in 0..=3 {
            let compared = compare_runs(3, &good(), &spoiled_in(call, black)).unwrap();
            assert!(!compared.parity.pass, "black in call {call}");
            assert!(!compared.repeatable, "black in call {call}");
            assert!(compared.parity.beauty.unwrap().psnr_db < 20.0);
        }
        // A difference within the limits is not a failure, but not a repetition either.
        let nearly = spoiled_in(2, |out| out.beauty.rgb[0] ^= 1);
        let compared = compare_runs(3, &good(), &nearly).unwrap();
        assert!(compared.parity.pass && !compared.repeatable);
    }

    #[cfg(feature = "wgpu")]
    #[test]
    fn the_reference_of_the_gpu_has_to_repeat_its_bits() {
        let good = spoiled_in(u32::MAX, |_| {});
        let other = spoiled_in(1, |out| out.beauty.rgb[0] ^= 1);
        let error = compare_runs(3, &other, &good).err().unwrap();
        assert_eq!(crate::error_code(&error), "qa_failed");
    }

    #[test]
    fn repeated_renders_have_to_agree() {
        let cfg = RenderConfig {
            width: 8,
            height: 4,
            samples: 1,
            frame: 0,
            fps: 30,
        };
        let mut picture = Picture::new(&BuiltinScene::SunsetPoleClouds, cfg);
        assert!(picture.render().unwrap() > 0.0);
        assert!(picture.render().unwrap() > 0.0);
        picture.cfg.frame = 1;
        let error = picture.render().unwrap_err();
        assert_eq!(crate::error_code(&error), "qa_failed");
        assert!(
            error
                .to_string()
                .starts_with("a repeated render differs: {"),
            "{error}"
        );
    }
}
