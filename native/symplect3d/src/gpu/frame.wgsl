// src/gpu.rs puts this frame in front of every kernel. The kernel defines
// `fn kernel(item: u32)`, which runs once per item and pass in no fixed order.

@group(0) @binding(0) var<storage, read> launch: array<u32>;
@group(0) @binding(1) var<storage, read_write> data: array<u32>;
@group(0) @binding(2) var<storage, read_write> failures: array<atomic<u32>>;
// The size of the second dispatch (x, y, z), the number of listed items and the items.
@group(0) @binding(3) var<storage, read_write> retries: array<atomic<u32>>;

// Always 0, but only the host knows that. native.wgsl hides its results behind it.
var<private> runtime_zero: u32;
// Set by native.wgsl when a result of this item may differ from the CPU.
var<private> doubtful: bool;

// Word k of the parameters of this pass.
fn param(k: u32) -> u32 {
    return launch[k + 3u];
}

fn param3(k: u32) -> vec3<u32> {
    return vec3(param(k), param(k + 1u), param(k + 2u));
}

fn load3(k: u32) -> vec3<u32> {
    return vec3(data[k], data[k + 1u], data[k + 2u]);
}

fn store3(k: u32, v: vec3<u32>) {
    data[k] = v.x;
    data[k + 1u] = v.y;
    data[k + 2u] = v.z;
}

// Rejects the whole launch. The host reports the lowest item of the first bad pass.
fn fail(item: u32) {
    atomicMin(&failures[launch[0]], item);
}

// Call this after the last arithmetic and before the first write. If it returns true,
// return at once: the item is on the list and runs again with exact arithmetic.
fn retry(item: u32) -> bool {
    if !doubtful {
        return false;
    }
    doubtful = false;
    let slot = atomicAdd(&retries[3], 1u);
    // Only a kernel with a second dispatch has room for the items. This catches native
    // arithmetic that the host did not recognize, which must not write past the list.
    if slot >= arrayLength(&retries) - 4u {
        fail(item);
        return true;
    }
    atomicStore(&retries[slot + 4u], item);
    // Rows of 65,535 groups, the portable limit per dimension.
    let group = slot / 64u;
    atomicMax(&retries[0], min(group + 1u, 65535u));
    atomicMax(&retries[1], group / 65535u + 1u);
    return true;
}

fn run(item: u32) {
    kernel(item);
    // The kernel wrote a doubtful result instead of calling `retry`.
    if doubtful {
        fail(item);
    }
}

@compute @workgroup_size(64)
fn main(@builtin(workgroup_id) group: vec3<u32>, @builtin(num_workgroups) grid: vec3<u32>,
        @builtin(local_invocation_index) local: u32) {
    let item = (group.y * grid.x + group.x) * 64u + local;
    if item < launch[1] {
        runtime_zero = launch[2];
        run(item);
    }
}

// The second dispatch of a pass, over the listed items only.
@compute @workgroup_size(64)
fn again(@builtin(workgroup_id) group: vec3<u32>, @builtin(local_invocation_index) local: u32) {
    let slot = (group.y * 65535u + group.x) * 64u + local;
    if slot < atomicLoad(&retries[3]) {
        run(atomicLoad(&retries[slot + 4u]));
    }
}
