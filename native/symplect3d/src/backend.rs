//! Compute backend abstraction for symplect3d.
//!
//! symplect3d is strictly CUDA-independent. The [ComputeBackend] trait dispatches Rust
//! kernels on the host, and [CpuRayonBackend] runs them on every CPU core with Rayon and
//! SoA/SIMD-friendly layouts. A GPU cannot run Rust closures. The `gpu` module (cargo
//! feature `wgpu`) therefore has its own launch interface for WGSL kernels.

use std::convert::Infallible;
use std::sync::{Mutex, PoisonError};

use rayon::prelude::*;

/// Compute backends.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum BackendKind {
    /// Portable multi-core CPU execution via Rayon.
    CpuRayon,
    /// Vendor-neutral GPU compute via wgpu/WGSL (Metal / Vulkan / DX12). No
    /// [ComputeBackend] uses it yet. The `gpu` module runs kernels and draws the built-in
    /// scenes without it.
    WgpuPlanned,
}

/// Runtime capabilities of a compute backend.
#[derive(Debug, Clone)]
pub struct BackendCapabilities {
    pub kind: BackendKind,
    pub name: &'static str,
    pub worker_threads: usize,
    pub cuda_required: bool,
    pub deterministic: bool,
}

/// Abstraction over tile/row-parallel rendering and physics-kernel dispatch.
pub trait ComputeBackend: Send + Sync {
    /// Returns static and runtime capabilities for this backend.
    fn capabilities(&self) -> BackendCapabilities;

    /// Executes row_fn(y) across 0..height in parallel and collects results in row order.
    fn par_rows<T, F>(&self, height: u32, row_fn: F) -> Vec<T>
    where
        T: Send,
        F: Fn(u32) -> T + Sync + Send;

    /// Runs a fallible kernel on disjoint items, e.g. borrowed rows of output buffers.
    /// The default is serial. The index always refers to the original item order.
    /// If several items fail, implementations must return the error with the lowest
    /// index, so that a failure is as reproducible as the output. Later items may or
    /// may not have run by then.
    fn try_for_each_mut<T, E, F>(&self, items: &mut [T], kernel: F) -> Result<(), E>
    where
        T: Send,
        E: Send,
        F: Fn(usize, &mut T) -> Result<(), E> + Sync + Send,
    {
        items
            .iter_mut()
            .enumerate()
            .try_for_each(|(i, item)| kernel(i, item))
    }
}

/// Portable multi-core CPU compute backend powered by Rayon.
#[derive(Debug, Clone, Default)]
pub struct CpuRayonBackend;

impl CpuRayonBackend {
    pub fn new() -> Self {
        Self
    }
}

impl ComputeBackend for CpuRayonBackend {
    fn capabilities(&self) -> BackendCapabilities {
        BackendCapabilities {
            kind: BackendKind::CpuRayon,
            name: "CPU (Rust + Rayon, zero-CUDA)",
            worker_threads: rayon::current_num_threads(),
            cuda_required: false,
            deterministic: true,
        }
    }

    fn par_rows<T, F>(&self, height: u32, row_fn: F) -> Vec<T>
    where
        T: Send,
        F: Fn(u32) -> T + Sync + Send,
    {
        (0..height).into_par_iter().map(row_fn).collect()
    }

    fn try_for_each_mut<T, E, F>(&self, items: &mut [T], kernel: F) -> Result<(), E>
    where
        T: Send,
        E: Send,
        F: Fn(usize, &mut T) -> Result<(), E> + Sync + Send,
    {
        // try_for_each would return whichever error a worker happened to reach first.
        items
            .par_iter_mut()
            .enumerate()
            .find_map_first(|(i, item)| kernel(i, item).err())
            .map_or(Ok(()), Err)
    }
}

/// Like [ComputeBackend::try_for_each_mut], for items that differ in cost, such as the rows
/// of an image. Rayon splits the items into a few long runs and divides only those that get
/// stolen, so workers can wait for the last run. Here the workers take runs from a queue, in
/// order, and the runs shrink to single items. Early items also finish first. The film and
/// sea simulations, with much shorter loops, ran slower: their workers waited for the lock.
pub(crate) fn try_for_each_in_order<B, T, E, F>(
    backend: &B,
    items: &mut [T],
    kernel: F,
) -> Result<(), E>
where
    B: ComputeBackend + ?Sized,
    T: Send,
    E: Send,
    F: Fn(usize, &mut T) -> Result<(), E> + Sync + Send,
{
    let workers = backend.capabilities().worker_threads;
    let workers = workers.max(1).min(items.len());
    let mut errors: Vec<Option<(usize, E)>> = (0..workers).map(|_| None).collect();
    let queue = Mutex::new((0, items));
    let lock = || queue.lock().unwrap_or_else(PoisonError::into_inner);
    let next = || {
        let mut queue = lock();
        let (first, items) = std::mem::take(&mut *queue);
        // An eighth of a worker's share. With single items from the start, workers would
        // wait for the lock when an image is only a few pixels wide.
        let (run, rest) = items.split_at_mut(items.len().div_ceil(8 * workers));
        *queue = (first + run.len(), rest);
        (!run.is_empty()).then_some((first, run))
    };
    let Ok(()) = backend.try_for_each_mut(&mut errors, |_, failure| {
        while let Some((first, run)) = next() {
            for (i, item) in (first..).zip(run) {
                if let Err(error) = kernel(i, item) {
                    // Workers already have all items before this one, and those may still fail.
                    lock().1 = &mut [];
                    *failure = Some((i, error));
                    break;
                }
            }
        }
        Ok::<_, Infallible>(())
    });
    let first = errors.into_iter().flatten().min_by_key(|&(i, _)| i);
    first.map_or(Ok(()), |(_, error)| Err(error))
}

#[cfg(test)]
mod tests {
    use std::sync::atomic::{AtomicUsize, Ordering};
    use std::time::{Duration, Instant};

    use super::*;

    fn pool(threads: usize) -> rayon::ThreadPool {
        rayon::ThreadPoolBuilder::new()
            .num_threads(threads)
            .build()
            .unwrap()
    }

    #[test]
    fn cpu_backend_is_cuda_free_and_ordered() {
        let backend = CpuRayonBackend::new();
        let caps = backend.capabilities();
        assert_eq!(caps.kind, BackendKind::CpuRayon);
        assert!(!caps.cuda_required);
        assert!(caps.worker_threads >= 1);

        let rows = backend.par_rows(16, |y| y * 3 + 1);
        assert_eq!(rows.len(), 16);
        for (i, v) in rows.iter().enumerate() {
            assert_eq!(*v, (i as u32) * 3 + 1);
        }
    }
    #[test]
    fn the_first_failing_item_decides_the_error_at_any_thread_count() {
        for threads in [1, 2, 4] {
            let pool = rayon::ThreadPoolBuilder::new()
                .num_threads(threads)
                .build()
                .unwrap();
            for _ in 0..50 {
                let mut items = [0_u32; 512];
                let result = pool.install(|| {
                    CpuRayonBackend.try_for_each_mut(&mut items, |i, item| {
                        *item = 1;
                        // Hold back the first worker until later items have failed.
                        if i == 0 {
                            std::thread::sleep(std::time::Duration::from_micros(200));
                        }
                        if i >= 37 {
                            Err(i)
                        } else {
                            Ok(())
                        }
                    })
                });
                assert_eq!(result, Err(37), "{threads} threads");
                assert!(items[..=37].iter().all(|&ran| ran == 1));
            }
        }
    }

    #[test]
    fn a_queue_hands_out_every_item_once() {
        for threads in [1, 2, 4] {
            for len in [0, 1, 2, 3, 1000] {
                let mut items = vec![0; len];
                let result = pool(threads).install(|| {
                    try_for_each_in_order(&CpuRayonBackend, &mut items, |i, item| {
                        *item += i + 1;
                        Ok::<_, ()>(())
                    })
                });
                assert_eq!(result, Ok(()));
                assert!(
                    items.into_iter().eq(1..=len),
                    "{len} items, {threads} threads"
                );
            }
        }
    }

    /// Runs everything on one thread and reports any number of workers.
    struct Reports(usize);

    impl ComputeBackend for Reports {
        fn capabilities(&self) -> BackendCapabilities {
            BackendCapabilities {
                worker_threads: self.0,
                ..CpuRayonBackend.capabilities()
            }
        }
        fn par_rows<T: Send, F: Fn(u32) -> T + Sync + Send>(&self, height: u32, row: F) -> Vec<T> {
            (0..height).map(row).collect()
        }
    }

    #[test]
    fn a_queue_does_not_need_the_workers_that_a_backend_reports() {
        for workers in [0, 1, 3, usize::MAX] {
            let ran = Mutex::new(Vec::new());
            let result = try_for_each_in_order(&Reports(workers), &mut [(); 10], |i, _| {
                ran.lock().unwrap().push(i);
                Ok::<_, ()>(())
            });
            assert_eq!(result, Ok(()));
            assert!(ran.into_inner().unwrap().into_iter().eq(0..10), "{workers}");
        }
    }

    #[test]
    fn a_slow_item_holds_back_a_few_others_at_first_and_none_at_the_end() {
        for (slow, others) in [(0, 90), (96, 99)] {
            let finished = AtomicUsize::new(0);
            let result = pool(2).install(|| {
                try_for_each_in_order(&CpuRayonBackend, &mut [(); 100], |i, _| {
                    let start = Instant::now();
                    while i == slow && finished.load(Ordering::Relaxed) < others {
                        if start.elapsed() > Duration::from_secs(20) {
                            return Err(i);
                        }
                        std::thread::yield_now();
                    }
                    finished.fetch_add(1, Ordering::Relaxed);
                    Ok(())
                })
            });
            assert_eq!(result, Ok(()));
        }
    }

    #[test]
    fn an_early_item_that_fails_late_decides_the_error_of_a_queue() {
        let pool = pool(4);
        for early in [3, 20].repeat(50) {
            let result = pool.install(|| {
                try_for_each_in_order(&CpuRayonBackend, &mut [(); 512], |i, _| {
                    if i < early {
                        return Ok(());
                    }
                    if i == early {
                        std::thread::sleep(Duration::from_micros(200));
                    }
                    Err(i)
                })
            });
            assert_eq!(result, Err(early));
        }
    }

    #[test]
    fn a_failure_empties_the_queue() {
        let mut items = [0; 512];
        let result = pool(1).install(|| {
            try_for_each_in_order(&CpuRayonBackend, &mut items, |i, item| {
                *item += 1;
                if i == 3 {
                    Err(i)
                } else {
                    Ok(())
                }
            })
        });
        assert_eq!(result, Err(3));
        assert_eq!(items.iter().sum::<i32>(), 4);
    }
}
