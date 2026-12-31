//! Vendor-neutral GPU compute through `wgpu` and WGSL (cargo feature `wgpu`).
//!
//! The noise and particle kernels return the bits of their CPU counterparts. WGSL lets a
//! driver flush subnormals, fuse a product with a sum and choose the rounding direction, so
//! `f32` results differ between GPUs. Its `u32` operations have exactly one result. The
//! [EXACT] module builds IEEE 754 arithmetic from them, at tens of integer operations
//! per `f32` operation.
//!
//! The [NATIVE] module is faster. It computes with `f32`, keeps the driver from fusing or
//! reordering operations and notices results that flushing or overflow could affect. Only
//! those items run again with [EXACT]. [NOISE] and the particle kernel use it on every
//! device whose rounding passes a check, and [EXACT] on all others.
//!
//! [Gpu::render] is the exception. It draws the built-in scenes with plain `f32`, for speed,
//! so its pictures are close to those of the CPU and differ a little between GPUs. The CPU
//! stays the reference, and [ParityReport](crate::qa::ParityReport) measures the distance.
//!
//! [Gpu::open] picks a hardware GPU and compares its noise with the CPU before any use.
//! Without a suitable GPU it returns an error, so the caller can stay on the CPU:
//!
//! ```no_run
//! use symplect3d::{field::{ParticleField, WindField}, glam::Vec3, gpu::{Gpu, GpuError}};
//!
//! # fn demo(snow: &mut ParticleField, wind: &WindField) -> Result<(), GpuError> {
//! let (gravity, drag, dt) = (Vec3::NEG_Y * 9.81, 0.8, 1.0 / 30.0);
//! let times = [0.0, 1.0 / 30.0, 2.0 / 30.0];
//! if let Ok(gpu) = Gpu::open() {
//!     // Propagate rejected steps. Retrying invalid data with ParticleField::step can panic.
//!     gpu.step_particles(snow, wind, gravity, drag, dt, &times)?;
//! } else {
//!     for t in times {
//!         snow.step(wind, gravity, drag, dt, t);
//!     }
//! }
//! # Ok(())
//! # }
//! ```

use std::fmt;
use std::io::{self, ErrorKind};
use std::sync::{mpsc, Arc, Mutex, OnceLock, PoisonError};

use glam::Vec3;
use pollster::block_on;

use crate::field::{ParticleField, WindField};
use crate::math::{fbm3, hash3, hash_u32};

mod render;

pub use render::GpuScene;

/// WGSL module with exactly rounded `f32` arithmetic on raw bits: `add`, `sub`, `mul`,
/// `div`, `square_root`, `neg`, `from_u32` and the vector forms `add3`, `sub3`, `mul3` and `scale3`.
/// `from_u32(n, scale)` rounds `n * 2^scale` once for any `u32` and `i32` scale.
/// A NaN result is always `0x7fc00000`.
pub const EXACT: &str = concat!(
    include_str!("gpu/real.wgsl"),
    include_str!("gpu/exact.wgsl")
);

/// The functions of [EXACT] with the same bits, but `add`, `sub` and `mul` use native `f32`.
///
/// After its last arithmetic a kernel must call `if retry(item) { return; }`. It must not
/// write to `data` or call `fail` before that. Items with a doubtful result then run again
/// with [EXACT] in the same pass. A kernel that computes a doubtful result without calling
/// `retry` afterwards is rejected.
///
/// On a device whose rounding differs from the CPU, [Gpu::kernel] uses [EXACT] instead.
pub const NATIVE: &str = concat!(
    include_str!("gpu/real.wgsl"),
    include_str!("gpu/native.wgsl")
);

/// WGSL module with the bits of [value_noise3](crate::math::value_noise3) and
/// [fbm3]. Requires [EXACT] or [NATIVE].
pub const NOISE: &str = include_str!("gpu/noise.wgsl");

const FRAME: &str = include_str!("gpu/frame.wgsl");
const PARTICLES: &str = include_str!("gpu/particles.wgsl");
const PARTICLE_WORDS: usize = 6;
const STEP_WORDS: usize = 13;
const FBM3: &str = "fn kernel(item: u32) {
    let value = fbm3(load3(3u * item), param(0u));
    if retry(item) { return; }
    data[3u * item] = value;
}";
/// The last result shows whether the driver fuses a product with a sum.
const PROBE: &str = "fn kernel(item: u32) {
    let a = data[3u * item];
    let b = data[3u * item + 1u];
    let product = mul(a, b);
    let results = vec3(add(a, b), product, add(product, a));
    if retry(item) { return; }
    store3(3u * item, results);
}";

/// Operand pairs that expose other rounding modes, fusion, flushing and overflow.
fn probe_operands() -> Vec<[u32; 2]> {
    let special = [
        0,
        1,
        0x007f_ffff,
        0x0080_0000,
        0x3f7f_ffff,
        0x3f80_0000,
        0x3f80_0001,
        0x7f7f_ffff,
        0x7f80_0000,
        0x7fc0_0000,
    ];
    let special = special.map(|m| [m, m | (1 << 31)]).concat();
    let mut pairs: Vec<[u32; 2]> = special
        .iter()
        .flat_map(|&a| special.iter().map(move |&b| [a, b]))
        .collect();
    for i in 0..4096 {
        let (a, b) = (hash_u32(2 * i), hash_u32(2 * i + 1));
        // Any two operands, then sums that round, tie or cancel, then products of two odd
        // integers. Those with 25 bits lie halfway between two values.
        pairs.push([a, b]);
        pairs.push([a, (a & 0x7f80_0000) ^ (b & 0x81ff_ffff)]);
        let odd = [2049 + (a & 2046), 4097 + (b & 4094)];
        pairs.push(odd.map(|n| (n as f32).to_bits()));
    }
    pairs
}

/// The results of [PROBE] on the CPU.
fn probe_results(pair: [u32; 2]) -> [u32; 3] {
    let [a, b] = pair.map(f32::from_bits);
    [a + b, a * b, a * b + a].map(|x| if x.is_nan() { 0x7fc0_0000 } else { x.to_bits() })
}

/// Items per workgroup in `frame.wgsl` and the portable limit on groups per dimension.
const GROUP: u32 = 64;
const ROW: u32 = 65_535;
/// Pass, item count and a zero precede the parameters of each pass.
const HEADER: usize = 3;
/// An empty list of items to run again: a dispatch of no groups, then the item count.
const NO_RETRIES: [u32; 4] = [0, 1, 1, 0];

/// The use of a buffer that a kernel reads or writes.
const STORAGE: wgpu::BufferUsages = wgpu::BufferUsages::STORAGE
    .union(wgpu::BufferUsages::COPY_SRC)
    .union(wgpu::BufferUsages::COPY_DST);

/// What `data` holds before the first pass.
enum Start<'a> {
    Words(&'a [u32]),
    /// This many zeros, which need no transfer.
    Zeros(usize),
}

fn dispatch_size(items: u32) -> [u32; 2] {
    let groups = items.div_ceil(GROUP);
    // A power-of-two row count divides the full 2^32 item space. Padding the
    // last column can never wrap a shader index back onto an earlier item.
    let rows = groups.div_ceil(ROW).next_power_of_two();
    [groups.div_ceil(rows), rows]
}

/// Check the packed length before allocating a host copy. A binding is at most
/// u32::MAX bytes, so its item count also fits the shader's u32 index.
fn item_count(limits: &wgpu::Limits, count: usize, words: usize) -> Result<u32, GpuError> {
    let bytes = limits
        .max_buffer_size
        .min(u64::from(limits.max_storage_buffer_binding_size))
        .min(isize::MAX as u64);
    if count > bytes as usize / 4 / words {
        return Err(GpuError::Input(
            "the data exceeds the GPU storage binding limit",
        ));
    }
    Ok(count as u32)
}

/// Each pass binds one aligned block, addressed by a u32 dynamic byte offset.
fn pass_stride(limits: &wgpu::Limits, passes: usize, params: usize) -> Result<usize, GpuError> {
    let alignment = (limits.min_storage_buffer_offset_alignment as usize / 4).max(1);
    let max_bytes = limits
        .max_buffer_size
        .min(u64::from(u32::MAX))
        .min(isize::MAX as u64);
    let error = GpuError::Input("the pass parameters exceed the GPU buffer limit");
    let Some(stride) = params
        .checked_add(HEADER)
        .and_then(|n| n.checked_next_multiple_of(alignment))
    else {
        return Err(error);
    };
    if stride > limits.max_storage_buffer_binding_size as usize / 4
        || passes > max_bytes as usize / 4 / stride
    {
        return Err(error);
    }
    Ok(stride)
}

/// Why a GPU could not be used. The input of the failed call is unchanged.
#[derive(Debug, Clone, PartialEq, Eq)]
#[non_exhaustive]
pub enum GpuError {
    /// No suitable adapter exists. [Gpu::open] ignores software adapters.
    NoAdapter,
    /// The adapter does not reproduce the bits of the CPU.
    Inexact(String),
    /// The WGSL source of a kernel is invalid.
    Kernel(String),
    /// The driver rejected a call, ran out of memory or lost the device.
    Device(String),
    /// The arguments are invalid or exceed the limits of the device.
    Input(&'static str),
    /// The kernel rejected this item. If several fail, this is the lowest item of the
    /// first failing pass on every run and device.
    Rejected { pass: usize, item: u32 },
}

impl fmt::Display for GpuError {
    fn fmt(&self, f: &mut fmt::Formatter) -> fmt::Result {
        match self {
            Self::NoAdapter => write!(f, "no suitable GPU adapter"),
            Self::Inexact(name) => write!(f, "{name} does not reproduce the CPU results"),
            Self::Kernel(e) => write!(f, "invalid kernel: {e}"),
            Self::Device(e) => write!(f, "GPU error: {e}"),
            Self::Input(e) => write!(f, "{e}"),
            Self::Rejected { pass, item } => {
                write!(f, "the kernel rejected item {item} in pass {pass}")
            }
        }
    }
}

impl std::error::Error for GpuError {}

/// Invalid arguments give [ErrorKind::InvalidInput] and all other failures
/// [ErrorKind::Other], with the [GpuError] inside.
impl From<GpuError> for io::Error {
    fn from(e: GpuError) -> Self {
        let kind = match e {
            GpuError::Input(_) => ErrorKind::InvalidInput,
            _ => ErrorKind::Other,
        };
        Self::new(kind, e)
    }
}

/// A graphics adapter and the API that reaches it.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct GpuInfo {
    pub name: String,
    /// `vulkan`, `metal`, `dx12` or `gl`.
    pub api: &'static str,
    /// Runs on the CPU, for example lavapipe or WARP. Useful for tests, not for speed.
    pub software: bool,
}

impl fmt::Display for GpuInfo {
    fn fmt(&self, f: &mut fmt::Formatter) -> fmt::Result {
        let kind = if self.software {
            "software"
        } else {
            "hardware"
        };
        write!(f, "{} ({}, {kind})", self.name, self.api)
    }
}

/// A compiled WGSL kernel. Reuse it on the [Gpu] that compiled it.
#[derive(Debug)]
pub struct Kernel {
    device: Arc<wgpu::Device>,
    pipeline: wgpu::ComputePipeline,
    /// Runs the doubtful items of a native pipeline again.
    exact: Option<wgpu::ComputePipeline>,
}

/// An open GPU that passed the bit check.
#[derive(Debug)]
pub struct Gpu {
    info: GpuInfo,
    device: Arc<wgpu::Device>,
    queue: wgpu::Queue,
    layout: wgpu::BindGroupLayout,
    /// Error scopes belong to the device, so only one thread may use them at a time.
    scope: Mutex<()>,
    /// The device rounds `f32` like the CPU, and whether kernels make use of that.
    rounds_alike: bool,
    native: bool,
    fbm3: OnceLock<Kernel>,
    particles: OnceLock<Kernel>,
    scenes: render::SceneKernels,
}

/// Lists compute-capable adapters, the preferred one first. The environment variable
/// `WGPU_BACKEND` (`vulkan`, `metal`, `dx12` or `gl`) restricts the search.
fn adapters() -> Vec<(GpuInfo, wgpu::Adapter)> {
    let instance = wgpu::Instance::new(&wgpu::InstanceDescriptor::from_env_or_default());
    let mut found: Vec<_> = instance
        .enumerate_adapters(wgpu::Backends::all())
        .into_iter()
        .filter(|adapter| {
            let flags = adapter.get_downlevel_capabilities().flags;
            flags.contains(wgpu::DownlevelFlags::COMPUTE_SHADERS)
        })
        .map(|adapter| (adapter.get_info(), adapter))
        .collect();
    found.sort_by_key(|(info, _)| {
        let kind = match info.device_type {
            _ if is_software(info) => 4,
            wgpu::DeviceType::DiscreteGpu => 0,
            wgpu::DeviceType::IntegratedGpu => 1,
            wgpu::DeviceType::VirtualGpu => 2,
            wgpu::DeviceType::Other => 3,
            wgpu::DeviceType::Cpu => 4,
        };
        (kind, info.backend == wgpu::Backend::Gl)
    });
    found
        .into_iter()
        .map(|(info, adapter)| {
            let info = GpuInfo {
                software: is_software(&info),
                api: info.backend.to_str(),
                name: info.name,
            };
            (info, adapter)
        })
        .collect()
}

/// Whether an adapter runs on the CPU. Drivers usually say so in the device type, but one that
/// calls itself something else must not pass for a GPU, so the names of the known ones count
/// as well.
fn is_software(info: &wgpu::AdapterInfo) -> bool {
    const NAMES: [&str; 6] = [
        "llvmpipe",
        "lavapipe",
        "softpipe",
        "swiftshader",
        "mesa offscreen",
        "microsoft basic render",
    ];
    let names = [&info.name, &info.driver, &info.driver_info].map(|name| name.to_lowercase());
    info.device_type == wgpu::DeviceType::Cpu
        || NAMES
            .iter()
            .any(|known| names.iter().any(|name| name.contains(known)))
}

impl Gpu {
    /// Lists the adapters that can run compute kernels, the preferred one first.
    pub fn list() -> Vec<GpuInfo> {
        adapters().into_iter().map(|(info, _)| info).collect()
    }

    /// Opens the first hardware GPU that reproduces the bits of the CPU. This compiles a
    /// kernel for the check, so open the GPU once and keep it.
    pub fn open() -> Result<Self, GpuError> {
        Self::open_where(|info| !info.software)
    }

    /// Opens the first accepted adapter that reproduces the bits of the CPU. Accept
    /// software adapters to test kernels on a machine without a GPU.
    pub fn open_where(mut accept: impl FnMut(&GpuInfo) -> bool) -> Result<Self, GpuError> {
        let mut result = Err(GpuError::NoAdapter);
        for (info, adapter) in adapters() {
            if accept(&info) {
                result = Self::connect(info, &adapter);
                if result.is_ok() {
                    break;
                }
            }
        }
        result
    }

    fn connect(info: GpuInfo, adapter: &wgpu::Adapter) -> Result<Self, GpuError> {
        let available = adapter.limits();
        let (device, queue) = block_on(adapter.request_device(&wgpu::DeviceDescriptor {
            label: Some("symplect3d"),
            required_limits: wgpu::Limits {
                max_buffer_size: available.max_buffer_size,
                max_storage_buffer_binding_size: available.max_storage_buffer_binding_size,
                ..wgpu::Limits::downlevel_defaults()
            },
            ..Default::default()
        }))
        .map_err(|e| GpuError::Device(e.to_string()))?;
        let entry = |binding, read_only| wgpu::BindGroupLayoutEntry {
            binding,
            visibility: wgpu::ShaderStages::COMPUTE,
            ty: wgpu::BindingType::Buffer {
                ty: wgpu::BufferBindingType::Storage { read_only },
                has_dynamic_offset: binding == 0,
                min_binding_size: None,
            },
            count: None,
        };
        let layout = device.create_bind_group_layout(&wgpu::BindGroupLayoutDescriptor {
            label: None,
            entries: &[
                entry(0, true),
                entry(1, false),
                entry(2, false),
                entry(3, false),
            ],
        });
        let flags = adapter.get_downlevel_capabilities().flags;
        let mut gpu = Self {
            info,
            device: Arc::new(device),
            queue,
            layout,
            scope: Mutex::new(()),
            rounds_alike: false,
            native: flags.contains(wgpu::DownlevelFlags::INDIRECT_EXECUTION),
            fbm3: OnceLock::new(),
            particles: OnceLock::new(),
            scenes: render::SceneKernels::default(),
        };
        // Any failure here only costs speed. A lost device also fails the check below.
        gpu.rounds_alike =
            gpu.native && gpu.check_rounding().unwrap_or(false) && gpu.check_bits().is_ok();
        if !gpu.rounds_alike {
            gpu.set_native(false);
            gpu.check_bits()?;
        }
        Ok(gpu)
    }

    /// Compares native arithmetic with the CPU on [probe_operands].
    fn check_rounding(&self) -> Result<bool, GpuError> {
        let pairs = probe_operands();
        let data: Vec<u32> = pairs.iter().flat_map(|&[a, b]| [a, b, 0]).collect();
        let kernel = self.kernel(&[NATIVE, PROBE])?;
        let results = self.launch(&kernel, pairs.len() as u32, &[[]], &data)?;
        let mut results = pairs.iter().zip(results.chunks_exact(3));
        Ok(results.all(|(&pair, bits)| probe_results(pair) == bits))
    }

    /// Compares noise with the CPU at points from the origin out to saturated cells.
    fn check_bits(&self) -> Result<(), GpuError> {
        let points: Vec<Vec3> = (0..1024)
            .map(|i| {
                let direction = Vec3::from_array([0, 1, 2].map(|k| hash3(i, k, 7) - 0.5));
                direction * f32::from_bits(((i % 48 - 12 + 127) as u32) << 23)
            })
            .collect();
        let values = self.fbm3(&points, 5)?;
        let exact = points
            .iter()
            .zip(values)
            .all(|(p, value)| value.to_bits() == fbm3(*p, 5).to_bits());
        if exact {
            Ok(())
        } else {
            Err(GpuError::Inexact(self.info.to_string()))
        }
    }

    /// The adapter in use.
    pub fn info(&self) -> &GpuInfo {
        &self.info
    }

    /// Whether kernels built on [NATIVE] use native `f32`. It is false on devices whose
    /// rounding differs from the CPU. They use [EXACT], which gives the same bits.
    pub fn native(&self) -> bool {
        self.native
    }

    /// Turns native `f32` off or on for kernels compiled from now on, for example to
    /// compare speeds. It stays off on devices that failed the check.
    pub fn set_native(&mut self, on: bool) {
        self.native = on && self.rounds_alike;
        self.fbm3 = OnceLock::new();
        self.particles = OnceLock::new();
    }

    /// Runs GPU calls and turns the errors they raise into a result.
    fn checked<T>(
        &self,
        validation: fn(String) -> GpuError,
        run: impl FnOnce() -> Result<T, GpuError>,
    ) -> Result<T, GpuError> {
        let _guard = self.scope.lock().unwrap_or_else(PoisonError::into_inner);
        let filters = [
            wgpu::ErrorFilter::Internal,
            wgpu::ErrorFilter::OutOfMemory,
            wgpu::ErrorFilter::Validation,
        ];
        for filter in filters {
            self.device.push_error_scope(filter);
        }
        let result = run();
        // Close every scope before deciding, or later calls would report to this one.
        let raised = filters.map(|_| block_on(self.device.pop_error_scope()));
        // Prefer a device failure over any subsequent validation error it caused.
        match raised.into_iter().rev().flatten().next() {
            Some(e @ wgpu::Error::Validation { .. }) => Err(validation(e.to_string())),
            Some(e) => Err(GpuError::Device(e.to_string())),
            None => result,
        }
    }

    /// Compiles a kernel from WGSL modules such as [EXACT] and [NOISE]. One of them must
    /// define `fn kernel(item: u32)`. It can use these names:
    ///
    /// - `data`, the `array<u32>` passed to [Self::launch], with `load3` and `store3`
    /// - `param(k)` and `param3(k)`, the parameter words of the current pass
    /// - `retry(item)`, which a kernel built on [NATIVE] calls before its first write. With
    ///   other modules it returns false.
    /// - `fail(item)`, which rejects the launch
    ///
    /// Items run in no fixed order. For reproducible output an item may write only
    /// words of `data` that no other item reads or writes.
    ///
    /// ```no_run
    /// use symplect3d::gpu::{Gpu, NATIVE};
    ///
    /// let gpu = Gpu::open()?;
    /// let double = "fn kernel(item: u32) {
    ///     let sum = add(data[item], data[item]);
    ///     if retry(item) { return; }
    ///     data[item] = sum;
    /// }";
    /// let kernel = gpu.kernel(&[NATIVE, double])?;
    /// let bits = gpu.launch(&kernel, 2, &[[]], &[1.5_f32.to_bits(), 0.1_f32.to_bits()])?;
    /// assert_eq!(bits, [3.0_f32.to_bits(), 0.2_f32.to_bits()]);
    /// # Ok::<(), symplect3d::gpu::GpuError>(())
    /// ```
    pub fn kernel(&self, modules: &[&str]) -> Result<Kernel, GpuError> {
        let device = &self.device;
        // [NATIVE] also counts inside a longer module or without its final newline.
        let marker = NATIVE.trim_end();
        let compile = |arithmetic: &str, entry| {
            let modules = modules.iter().map(|m| m.replace(marker, arithmetic));
            let source: Vec<String> = [FRAME.to_owned()].into_iter().chain(modules).collect();
            let module = device.create_shader_module(wgpu::ShaderModuleDescriptor {
                label: None,
                source: wgpu::ShaderSource::Wgsl(source.join("\n").into()),
            });
            let layout = device.create_pipeline_layout(&wgpu::PipelineLayoutDescriptor {
                label: None,
                bind_group_layouts: &[&self.layout],
                push_constant_ranges: &[],
            });
            device.create_compute_pipeline(&wgpu::ComputePipelineDescriptor {
                label: None,
                layout: Some(&layout),
                module: &module,
                entry_point: Some(entry),
                compilation_options: Default::default(),
                cache: None,
            })
        };
        let native = self.native && modules.iter().any(|m| m.contains(marker));
        self.checked(GpuError::Kernel, || {
            Ok(Kernel {
                device: Arc::clone(&self.device),
                pipeline: compile(if native { NATIVE } else { EXACT }, "main"),
                exact: native.then(|| compile(EXACT, "again")),
            })
        })
    }

    /// Runs a kernel for the items `0..items` and returns the changed copy of `data`.
    /// `passes` holds the parameters of each pass. Each pass sees the data that the
    /// pass before it left, so simulation steps need no transfer in between.
    /// Use the [Gpu] that compiled `kernel`. Zero items or passes leave `data` unchanged.
    /// Otherwise provide at least one data word and keep all accesses in bounds.
    pub fn launch<P: AsRef<[u32]>>(
        &self,
        kernel: &Kernel,
        items: u32,
        passes: &[P],
        data: &[u32],
    ) -> Result<Vec<u32>, GpuError> {
        self.launch_from(kernel, items, passes, Start::Words(data))
    }

    fn launch_from<P: AsRef<[u32]>>(
        &self,
        kernel: &Kernel,
        items: u32,
        passes: &[P],
        data: Start,
    ) -> Result<Vec<u32>, GpuError> {
        // Pipeline IDs can coincide across wgpu instances, even on the same adapter.
        if !Arc::ptr_eq(&self.device, &kernel.device) {
            return Err(GpuError::Input("the kernel belongs to another GPU device"));
        }
        if items == 0 || passes.is_empty() {
            return Ok(match data {
                Start::Words(words) => words.to_vec(),
                Start::Zeros(count) => vec![0; count],
            });
        }
        let length = match data {
            Start::Words(words) => words.len(),
            Start::Zeros(count) => count,
        };
        if length == 0 {
            return Err(GpuError::Input("a nonempty launch needs a data buffer"));
        }
        let limits = self.device.limits();
        item_count(&limits, length, 1)?;
        // One failure word per pass. Check before iterating even for zero-sized P.
        let count = item_count(&limits, passes.len(), 1)?;
        if kernel.exact.is_some() {
            item_count(&limits, NO_RETRIES.len().saturating_add(items as usize), 1)?;
        }
        let size = dispatch_size(items);

        // Every pass has its own aligned block: the header, then the parameters.
        let words = passes.iter().map(|p| p.as_ref().len()).max().unwrap_or(0);
        let stride = pass_stride(&limits, passes.len(), words)?;
        let mut params = vec![0; stride * passes.len()];
        for (pass, (block, values)) in params.chunks_exact_mut(stride).zip(passes).enumerate() {
            let values = values.as_ref();
            block[0] = pass as u32;
            block[1] = items;
            block[HEADER..]
                .get_mut(..values.len())
                .ok_or(GpuError::Input("pass parameters changed size"))?
                .copy_from_slice(values);
        }

        self.checked(GpuError::Device, || {
            let params = self.upload(&params)?;
            let data = match data {
                Start::Words(words) => self.upload(words)?,
                // wgpu clears a new buffer before its first use.
                Start::Zeros(count) => self.buffer(4 * count as u64, STORAGE),
            };
            let failures = self.upload(&vec![u32::MAX; passes.len()])?;
            let empty = self.upload(&NO_RETRIES)?;
            let usage = wgpu::BufferUsages::COPY_DST;
            // Only a second dispatch needs the buffer for its size, and only devices that
            // support indirect dispatch get such a kernel.
            let second = kernel.exact.as_ref().map(|exact| {
                let groups = self.buffer(12, usage | wgpu::BufferUsages::INDIRECT);
                (exact, groups)
            });
            let retries = if second.is_some() {
                let usage = usage | wgpu::BufferUsages::STORAGE | wgpu::BufferUsages::COPY_SRC;
                self.buffer(empty.size() + 4 * u64::from(items), usage)
            } else {
                empty.clone()
            };
            let block = (stride * 4) as u32;
            let bindings = self.device.create_bind_group(&wgpu::BindGroupDescriptor {
                label: None,
                layout: &self.layout,
                entries: &[
                    wgpu::BindGroupEntry {
                        binding: 0,
                        resource: wgpu::BindingResource::Buffer(wgpu::BufferBinding {
                            buffer: &params,
                            offset: 0,
                            size: wgpu::BufferSize::new(u64::from(block)),
                        }),
                    },
                    wgpu::BindGroupEntry {
                        binding: 1,
                        resource: data.as_entire_binding(),
                    },
                    wgpu::BindGroupEntry {
                        binding: 2,
                        resource: failures.as_entire_binding(),
                    },
                    wgpu::BindGroupEntry {
                        binding: 3,
                        resource: retries.as_entire_binding(),
                    },
                ],
            });
            for pass in 0..count {
                // Submit each pass alone, because systems reset a GPU that works on
                // one submission for more than a few seconds.
                let mut encoder = self.device.create_command_encoder(&Default::default());
                if kernel.exact.is_some() {
                    encoder.copy_buffer_to_buffer(&empty, 0, &retries, 0, empty.size());
                }
                let mut compute = encoder.begin_compute_pass(&Default::default());
                compute.set_pipeline(&kernel.pipeline);
                compute.set_bind_group(0, &bindings, &[pass * block]);
                compute.dispatch_workgroups(size[0], size[1], 1);
                drop(compute);
                if let Some((exact, groups)) = &second {
                    // Usually no item is on the list, and this dispatch is empty.
                    encoder.copy_buffer_to_buffer(&retries, 0, groups, 0, groups.size());
                    let mut compute = encoder.begin_compute_pass(&Default::default());
                    compute.set_pipeline(exact);
                    compute.set_bind_group(0, &bindings, &[pass * block]);
                    compute.dispatch_workgroups_indirect(groups, 0);
                }
                self.queue.submit([encoder.finish()]);
            }
            let failures = self.download(&failures)?;
            if let Some(pass) = failures.iter().position(|&item| item != u32::MAX) {
                return Err(GpuError::Rejected {
                    pass,
                    item: failures[pass],
                });
            }
            self.download(&data)
        })
    }

    fn buffer(&self, size: u64, usage: wgpu::BufferUsages) -> wgpu::Buffer {
        // Mapping a new buffer would panic if the device is out of memory.
        self.device.create_buffer(&wgpu::BufferDescriptor {
            label: None,
            size,
            usage,
            mapped_at_creation: false,
        })
    }

    fn upload(&self, words: &[u32]) -> Result<wgpu::Buffer, GpuError> {
        let size = size_of_val(words) as u64;
        let buffer = self.buffer(size, STORAGE);
        // Write directly into staging memory instead of building a second host copy.
        let mut bytes = self
            .queue
            .write_buffer_with(&buffer, 0, wgpu::BufferSize::new(size).unwrap())
            .ok_or_else(|| GpuError::Device("could not stage GPU upload".into()))?;
        for (dst, word) in bytes.chunks_exact_mut(4).zip(words) {
            dst.copy_from_slice(&word.to_le_bytes());
        }
        drop(bytes);
        Ok(buffer)
    }

    fn download(&self, buffer: &wgpu::Buffer) -> Result<Vec<u32>, GpuError> {
        let usage = wgpu::BufferUsages::MAP_READ | wgpu::BufferUsages::COPY_DST;
        let staging = self.buffer(buffer.size(), usage);
        let mut encoder = self.device.create_command_encoder(&Default::default());
        encoder.copy_buffer_to_buffer(buffer, 0, &staging, 0, buffer.size());
        self.queue.submit([encoder.finish()]);
        let (sender, receiver) = mpsc::channel();
        staging
            .slice(..)
            .map_async(wgpu::MapMode::Read, move |result| {
                let _ = sender.send(result);
            });
        self.device
            .poll(wgpu::PollType::Wait)
            .map_err(|e| GpuError::Device(e.to_string()))?;
        match receiver.try_recv() {
            Ok(Ok(())) => {}
            Ok(Err(e)) => return Err(GpuError::Device(e.to_string())),
            Err(e) => return Err(GpuError::Device(e.to_string())),
        }
        let view = staging.slice(..).get_mapped_range();
        let words = view.chunks_exact(4);
        Ok(words
            .map(|b| u32::from_le_bytes([b[0], b[1], b[2], b[3]]))
            .collect())
    }

    /// Returns a built-in kernel and compiles it on first use.
    fn cached<'a>(
        &self,
        cell: &'a OnceLock<Kernel>,
        modules: &[&str],
    ) -> Result<&'a Kernel, GpuError> {
        if let Some(kernel) = cell.get() {
            return Ok(kernel);
        }
        let kernel = self.kernel(modules)?;
        Ok(cell.get_or_init(|| kernel))
    }

    /// Evaluates [fbm3] at many points with the same bits.
    pub fn fbm3(&self, points: &[Vec3], octaves: u32) -> Result<Vec<f32>, GpuError> {
        if points.is_empty() {
            return Ok(Vec::new());
        }
        let items = item_count(&self.device.limits(), points.len(), 3)?;
        let kernel = self.cached(&self.fbm3, &[NATIVE, NOISE, FBM3])?;
        let data: Vec<u32> = points
            .iter()
            .flat_map(|p| p.to_array().map(f32::to_bits))
            .collect();
        let result = self.launch(kernel, items, &[[octaves]], &data)?;
        Ok(result
            .iter()
            .step_by(3)
            .map(|&bits| f32::from_bits(bits))
            .collect())
    }

    /// Checks the buffer sizes for [Self::step_particles] before allocating the field
    /// or time array. Passing this check does not guarantee that memory is available.
    pub fn check_particle_batch(&self, particles: usize, steps: usize) -> Result<(), GpuError> {
        if particles != 0 && steps != 0 {
            let limits = self.device.limits();
            item_count(&limits, particles, PARTICLE_WORDS)?;
            item_count(&limits, steps, 1)?;
            pass_stride(&limits, steps, STEP_WORDS)?;
        }
        Ok(())
    }

    /// Advances particles like one [ParticleField::step] per entry of `times`, with the
    /// same bits. The particles stay on the GPU between the steps, so pass many times
    /// at once. If any step fails, the particles keep the state they had before the call.
    pub fn step_particles(
        &self,
        particles: &mut ParticleField,
        wind: &WindField,
        gravity: Vec3,
        drag: f32,
        dt: f32,
        times: &[f32],
    ) -> Result<(), GpuError> {
        particles.check_step(dt).map_err(GpuError::Input)?;
        if dt == 0.0 || times.is_empty() || particles.is_empty() {
            return Ok(());
        }
        self.check_particle_batch(particles.len(), times.len())?;
        let kernel = self.cached(&self.particles, &[NATIVE, NOISE, PARTICLES])?;
        let passes: Vec<[u32; STEP_WORDS]> = times
            .iter()
            .map(|&t| {
                let air = wind.frozen(t);
                let [ux, uy, uz] = air.velocity.to_array();
                let [ox, oy, oz] = air.offset.to_array();
                let [gx, gy, gz] = gravity.to_array();
                [
                    ux,
                    uy,
                    uz,
                    ox,
                    oy,
                    oz,
                    air.scale,
                    air.turbulence,
                    gx,
                    gy,
                    gz,
                    drag,
                    dt,
                ]
                .map(f32::to_bits)
            })
            .collect();
        let state: Vec<u32> = (0..particles.len())
            .flat_map(|i| {
                let [x, y, z] = particles.positions.get(i).to_array();
                let [u, v, w] = particles.velocities.get(i).to_array();
                [x, y, z, u, v, w].map(f32::to_bits)
            })
            .collect();
        let state = self.launch(kernel, particles.len() as u32, &passes, &state)?;
        for (i, words) in state.chunks_exact(PARTICLE_WORDS).enumerate() {
            let vector =
                |at: usize| Vec3::from_array([0, 1, 2].map(|k| f32::from_bits(words[at + k])));
            particles.positions.set(i, vector(0));
            particles.velocities.set(i, vector(3));
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn software_adapters_are_known_by_type_or_by_name() {
        let adapter = |device_type, name: &str, driver: &str, driver_info: &str| {
            is_software(&wgpu::AdapterInfo {
                name: name.into(),
                vendor: 0,
                device: 0,
                device_type,
                driver: driver.into(),
                driver_info: driver_info.into(),
                backend: wgpu::Backend::Vulkan,
            })
        };
        let other = wgpu::DeviceType::Other;
        assert!(adapter(wgpu::DeviceType::Cpu, "unknown", "", ""));
        assert!(adapter(other, "llvmpipe (LLVM 15.0.7, 256 bits)", "", ""));
        assert!(adapter(other, "Mesa", "Lavapipe", ""));
        assert!(adapter(other, "ANGLE", "", "SwiftShader driver"));
        let warp = "Microsoft Basic Render Driver";
        assert!(adapter(wgpu::DeviceType::DiscreteGpu, warp, "", ""));
        // Mesa also drives real GPUs, so its name alone means nothing.
        let mesa = "Mesa 24.0.9";
        assert!(!adapter(
            wgpu::DeviceType::DiscreteGpu,
            "AMD Radeon",
            "radv",
            mesa
        ));
        assert!(!adapter(
            wgpu::DeviceType::DiscreteGpu,
            "Tesla T4",
            "NVIDIA",
            "550.54"
        ));
        assert!(!adapter(
            wgpu::DeviceType::IntegratedGpu,
            "Apple M3 Pro",
            "",
            ""
        ));
    }

    #[test]
    fn dispatch_padding_never_wraps_the_shader_item_index() {
        let row = ROW * GROUP;
        for items in [
            1,
            63,
            64,
            65,
            row - 1,
            row,
            row + 1,
            row * 1024,
            row * 1024 + 1,
            u32::MAX,
        ] {
            let [x, y] = dispatch_size(items);
            assert!((1..=ROW).contains(&x) && (1..=ROW).contains(&y));
            let slots = u64::from(x) * u64::from(y) * u64::from(GROUP);
            assert!(slots >= u64::from(items) && slots <= 1 << 32);
            assert!(slots - u64::from(items) < u64::from(y * GROUP));
        }
    }

    #[test]
    fn packed_data_and_aligned_passes_fit_before_allocation() {
        let limits = wgpu::Limits {
            max_buffer_size: 1024,
            max_storage_buffer_binding_size: 512,
            min_storage_buffer_offset_alignment: 256,
            ..wgpu::Limits::downlevel_defaults()
        };
        assert_eq!(item_count(&limits, 21, 6), Ok(21));
        assert!(item_count(&limits, 22, 6).is_err());
        assert!(item_count(&limits, usize::MAX, 3).is_err());
        // Three header words precede the parameters in every block.
        assert_eq!(pass_stride(&limits, 4, 61), Ok(64));
        assert_eq!(pass_stride(&limits, 2, 62), Ok(128));
        for (passes, words) in [(3, 62), (1, 126), (usize::MAX, 0), (1, usize::MAX)] {
            assert!(matches!(
                pass_stride(&limits, passes, words),
                Err(GpuError::Input(_))
            ));
        }
    }

    #[test]
    fn the_probe_exposes_devices_that_fuse_or_round_differently() {
        // f64 holds every product of two f32 values, and the sum of two that are close.
        let toward_zero = |x: f64| {
            let near = x as f32;
            let beyond = f64::from(near).abs() > x.abs();
            f32::from_bits(near.to_bits() - u32::from(beyond))
        };
        let ties_away = |x: f64| {
            let near = x as f32;
            let next = f32::from_bits(near.to_bits() + 1);
            if f64::from(near) + f64::from(next) == 2.0 * x {
                next
            } else {
                near
            }
        };
        // Other results are doubtful, so they never reach the comparison.
        let trusted = |x: f32| (2.0_f32.powi(-100)..2.0_f32.powi(127)).contains(&x.abs());
        let mut caught = [[0; 2]; 3];
        for pair in probe_operands() {
            let [a, b] = pair.map(f32::from_bits);
            let [sum, product, chain] = probe_results(pair).map(f32::from_bits);
            let (x, y) = (f64::from(a), f64::from(b));
            for (k, (exact, result)) in [(x + y, sum), (x * y, product)].into_iter().enumerate() {
                if trusted(result) {
                    caught[0][k] += u32::from(toward_zero(exact) != result);
                    caught[1][k] += u32::from(ties_away(exact) != result);
                }
            }
            if trusted(product) && trusted(chain) {
                caught[2] = caught[2].map(|n| n + u32::from(a.mul_add(b, a) != chain));
            }
        }
        assert!(caught.iter().flatten().all(|&n| n > 100), "{caught:?}");
    }
}
