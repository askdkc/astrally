#include <metal_stdlib>
using namespace metal;

// One group owns the entire coupled system. Each distance colour has
// disjoint endpoints. Contact detection reads a common snapshot, as in
// hair_cloth_gpu.Projector. Only the ordered impulse pass can write it.
struct Config {
  uint particles, faces, anchors, colours, iterations, mode, sequential, links, hair;
};
struct Hit {
  float3 weights, normal;
  float limit, depth;
  int face;
};
struct Face {
  float3 a, b, c;
  float3 at(float3 w) const { return a * w.x + b * w.y + c * w.z; }
  float3 normal() const { return cross(b - a, c - a); }
  bool nearest(float3 p, thread float3 &w) const {
    float3 u = b - a, v = c - a, d = p - a;
    float aa = dot(u, u), bb = dot(u, v), cc = dot(v, v), det = aa * cc - bb * bb;
    if (det <= 1e-22f)
      return false;
    float r = (dot(d, u) * cc - dot(d, v) * bb) / det;
    float s = (dot(d, v) * aa - dot(d, u) * bb) / det;
    w = float3(1 - r - s, r, s);
    if (min(w.x, min(w.y, w.z)) >= 0)
      return true;
    float best = INFINITY;
    float3 pts[] = {a, b, c};
    for (uint i = 0; i < 3; i++) {
      uint j = (i + 1) % 3;
      float3 e = pts[j] - pts[i];
      float t = clamp(dot(p - pts[i], e) / max(dot(e, e), 1e-22f), 0.f, 1.f);
      float3 q = p - (pts[i] + e * t);
      float d2 = dot(q, q);
      if (d2 < best) {
        best = d2;
        w = 0;
        w[i] = 1 - t;
        w[j] = t;
      }
    }
    return true;
  }
};

// Match the finite triangle endpoint sweep in hair_cloth.contact.
inline void testFace(float3 p, float3 prev, Face t, Face old, float radius, int j,
                     thread Hit &hit) {
  float3 w, n = t.normal(), n0 = old.normal();
  float size = length(n);
  if (size < 1e-11f || !t.nearest(p, w))
    return;
  n /= size;
  float d0 = dot(prev - old.a, n0) / max(length(n0), 1e-11f), d1 = dot(p - t.a, n);
  if (d0 * d1 < 0 && abs(d0 - d1) > 1e-11f) {
    float f = d0 / (d0 - d1);
    float3 q = mix(prev, p, f), b;
    Face mid = {mix(old.a, t.a, f), mix(old.b, t.b, f), mix(old.c, t.c, f)};
    if (mid.nearest(q, b) && length(mid.at(b) - q) <= max(radius * .25f, 1e-8f)) {
      n *= sign(d0);
      float d = radius - dot(p - t.at(b), n);
      if (d > hit.depth)
        hit = Hit{b, n, radius, d, j};
      return;
    }
  }
  float3 diff = p - t.at(w);
  float len = length(diff), depth = radius - (len <= 1e-11f ? 0.f : len);
  if (depth > hit.depth) {
    float3 dir = len <= 1e-11f ? n * (d0 < 0 ? -1.f : 1.f) : diff / len;
    hit = Hit{w, dir, dot(diff, dir) + depth, depth, j};
  }
}

inline float3 position(uint i, device const float4 *base, threadgroup float3 *x) {
  return base[i].xyz + x[i];
}
inline float3 previous(uint i, device const float4 *base, device const float4 *old) {
  return base[i].xyz + old[i].xyz;
}

// Greedy colouring in anchor order. A later batch remeasures its gap
// after all earlier impulses. The same scalar acts on both bodies.
inline float applyHit(Hit hit, uint a, uint b, uint3 v, device const float4 *base,
                      threadgroup float3 *x, constant Config &cfg, thread float4 &stats) {
  float t = a == b ? 0.f : .5f;
  float2 ha = float2(1 - t, t), hw = float2(base[a].w, base[b].w) * ha;
  float3 cw =
      cfg.mode == 2 ? float3(base[v.x].w, base[v.y].w, base[v.z].w) * hit.weights : float3(0);
  float denom = dot(ha, hw) + dot(hit.weights, cw);
  if (denom <= 1e-11f)
    return 0;
  float3 p = mix(position(a, base, x), position(b, base, x), t);
  Face f = {position(v.x, base, x), position(v.y, base, x), position(v.z, base, x)};
  float mag = (hit.limit - dot(p - f.at(hit.weights), hit.normal)) / denom;
  if (mag <= 0)
    return 0;
  float3 impulse = mag * hit.normal;
  x[a] += hw.x * impulse;
  if (b != a)
    x[b] += hw.y * impulse;
  x[v.x] -= cw.x * impulse;
  x[v.y] -= cw.y * impulse;
  x[v.z] -= cw.z * impulse;
  stats.y += 1;
  stats.z += mag * (hw.x + hw.y);
  stats.w += mag * (cw.x + cw.y + cw.z);
  return mag * max(cw.x, max(cw.y, cw.z));
}

// Assign 32 colours at once with a per-particle occupancy mask. Pending
// constraints that conflict in all 32 are processed on the next sweep.
inline void applyHits(device Hit *hits, device const float4 *anchor, device const uint4 *tri,
                      device const float4 *base, threadgroup float3 *x, constant Config &cfg,
                      threadgroup uint *used, threadgroup short *next,
                      threadgroup atomic_uint *presence, thread float4 &stats) {
  bool pending = true;
  while (pending) {
    short head[32];
    for (uint i = 0; i < 32; i++)
      head[i] = -1;
    pending = false;
    for (uint word = 0; word < (cfg.anchors + 31) / 32; word++) {
      uint bits = atomic_load_explicit(presence + word, memory_order_relaxed);
      while (bits) {
        uint k = word * 32 + ctz(bits);
        bits &= bits - 1;
        int face = hits[k].face;
        if (face < 0)
          continue;
        uint a = uint(anchor[k].x), b = uint(anchor[k].y);
        uint3 v = tri[face].xyz;
        uint freeMask = ~(used[a] | used[b] | used[v.x] | used[v.y] | used[v.z]);
        if (!freeMask) {
          pending = true;
          continue;
        }
        uint colour = ctz(freeMask), mask = 1u << colour;
        used[a] |= mask;
        used[b] |= mask;
        used[v.x] |= mask;
        used[v.y] |= mask;
        used[v.z] |= mask;
        next[k] = head[colour];
        head[colour] = short(k);
      }
    }
    for (uint i = 0; i < 32 && head[i] >= 0; i++) {
      for (int k = head[i]; k >= 0; k = next[k]) {
        uint a = uint(anchor[k].x), b = uint(anchor[k].y);
        uint3 v = tri[hits[k].face].xyz;
        applyHit(hits[k], a, b, v, base, x, cfg, stats);
        hits[k].face = -1;
        used[a] = used[b] = used[v.x] = used[v.y] = used[v.z] = 0;
      }
    }
  }
}

inline bool oversized(float3 lo, float3 hi) {
  float3 span = floor(hi / .035f) - floor(lo / .035f) + 1;
  return span.x * span.y * span.z > 4096;
}

// Match contact.cpp: finish each anchor before reading the next. Lanes
// search separate triangles. Break equal-depth ties by original face ID.
// With 32 lanes each lane owns the union of one 32-face block. A ballot
// skips disjoint blocks while preserving face order. The original sweep
// (including its footprint limit) is still applied to every retained face.
inline float4 sequentialHits(device const float4 *anchors, device const uint4 *tri,
                             device const float4 *base, device const float4 *old,
                             device const float4 *bounds, threadgroup float3 *x,
                             constant Config &cfg, uint lane, uint lanes,
                             threadgroup atomic_uint *invalid, threadgroup float3 *start) {
  bool indexed = cfg.sequential == 2 && lanes == 32;
  float3 lower = INFINITY, upper = -INFINITY;
  if (indexed) {
    for (uint j = lane * 32; j < min(lane * 32 + 32, cfg.faces); j++) {
      lower = min(lower, bounds[2 * j].xyz);
      upper = max(upper, bounds[2 * j + 1].xyz);
    }
    for (uint v = cfg.hair + lane; v < cfg.particles; v += lanes)
      start[v - cfg.hair] = x[v];
    simdgroup_barrier(mem_flags::mem_threadgroup);
  }
  float3 motion = 0;
  float padding = 2e-8f;
  float4 totals = 0;
  for (uint k = 0; k < cfg.anchors; k++) {
    float4 anchor = anchors[k];
    uint a = uint(anchor.x), b = uint(anchor.y);
    float3 p = (position(a, base, x) + position(b, base, x)) * .5f;
    float3 prev = (previous(a, base, old) + previous(b, base, old)) * .5f;
    float3 lo = min(p, prev) - (anchor.z + padding), hi = max(p, prev) + (anchor.z + padding);
    if (!lane && oversized(lo, hi))
      atomic_store_explicit(invalid, 2, memory_order_relaxed);
    Hit best = {0, 0, 0, 1e-9f, -1};
    uint blocks = 0;
    if (indexed) {
      float3 pad = motion + anchor.z + 8e-6f;
      float3 l = max(lo, min(p, prev) - pad), h = min(hi, max(p, prev) + pad);
      bool overlap = all(l <= upper) && all(h >= lower);
      blocks = simd_sum(overlap ? (1u << lane) : 0u);
      lo = l;
      hi = h;
    }
    for (uint first = 0; indexed ? blocks != 0 : first < cfg.faces; first += lanes) {
      uint j = (indexed ? ctz(blocks) * 32 : first) + lane;
      if (indexed)
        blocks &= blocks - 1;
      if (j >= cfg.faces || any(lo > bounds[2 * j + 1].xyz) || any(hi < bounds[2 * j].xyz))
        continue;
      uint3 v = tri[j].xyz;
      Face t = {position(v.x, base, x), position(v.y, base, x), position(v.z, base, x)};
      Face before = {previous(v.x, base, old), previous(v.y, base, old), previous(v.z, base, old)};
      totals.x++;
      testFace(p, prev, t, before, anchor.z, int(j), best);
    }
    float depth = simd_max(best.depth);
    if (depth <= 1e-9f)
      continue;
    int winner = simd_min(best.depth == depth ? best.face : 2147483647);
    simdgroup_barrier(mem_flags::mem_threadgroup);
    float change = 0;
    float3 shift = 0;
    if (best.face == winner) {
      uint3 v = tri[winner].xyz;
      change = applyHit(best, a, b, v, base, x, cfg, totals);
      if (indexed)
        for (uint m = 0; m < 3; m++)
          shift = max(shift, abs(x[v[m]] - start[v[m] - cfg.hair]));
    }
    if (indexed)
      motion = max(motion, simd_max(shift));
    padding += simd_max(change);
    simdgroup_barrier(mem_flags::mem_threadgroup);
  }
  return simd_sum(totals);
}

kernel void coupled(device float4 *state [[buffer(0)]], device const float4 *old [[buffer(1)]],
                    device const float4 *base [[buffer(2)]],
                    device const float4 *links [[buffer(3)]], device const uint *ends [[buffer(4)]],
                    device const uint4 *tri [[buffer(5)]],
                    device const float4 *anchors [[buffer(6)]], device Hit *hits [[buffer(7)]],
                    device float4 *report [[buffer(8)]], constant Config &cfg [[buffer(9)]],
                    device float4 *bounds [[buffer(10)]], uint tid [[thread_index_in_threadgroup]],
                    uint width [[threads_per_threadgroup]], uint lanes [[threads_per_simdgroup]],
                    uint actor [[threadgroup_position_in_grid]]) {
  // Indices are local. Each threadgroup owns a separate character including
  // its contact scratch space. Prediction and audit cover the whole cast.
  state += actor * cfg.particles;
  old += actor * cfg.particles;
  base += actor * cfg.particles;
  links += actor * cfg.links;
  ends += actor * (cfg.colours + 1);
  tri += actor * cfg.faces;
  anchors += actor * cfg.anchors;
  hits += actor * cfg.anchors;
  report += actor;
  bounds += actor * 2 * cfg.faces;
  // Displacement from rest. This also keeps a motionless body exactly at rest.
  threadgroup float3 x[1024];
  threadgroup float3 start[512];
  threadgroup atomic_uint candidates, active, invalid, presence[32];
  threadgroup uint used[1024];
  threadgroup short next[1024];
  for (uint i = tid; i < cfg.particles; i += width)
    used[i] = 0;
  if (!tid) {
    atomic_store_explicit(&candidates, 0, memory_order_relaxed);
    atomic_store_explicit(&invalid, 0, memory_order_relaxed);
  }
  for (uint i = tid; i < cfg.particles; i += width)
    x[i] = state[i].xyz;
  float4 stats = 0;
  for (uint it = 0; it < max(1u, cfg.iterations); it++) {
    if (!tid)
      atomic_store_explicit(&active, 0, memory_order_relaxed);
    for (uint i = tid; i < 32; i += width)
      atomic_store_explicit(presence + i, 0, memory_order_relaxed);
    for (uint group = 0; cfg.iterations && group < cfg.colours; group++) {
      threadgroup_barrier(mem_flags::mem_threadgroup);
      for (uint j = ends[group] + tid; j < ends[group + 1]; j += width) {
        float4 e = links[j];
        uint a = uint(e.x), b = uint(e.y);
        float3 rest = base[a].xyz - base[b].xyz;
        float3 diff = rest + (x[a] - x[b]);
        float len = length(diff);
        float3 delta = diff * (((length(rest) - len) / e.z) / max(len, 1e-11f));
        x[a] += delta * base[a].w;
        x[b] -= delta * base[b].w;
      }
    }
    threadgroup_barrier(mem_flags::mem_threadgroup);
    if (!cfg.mode && cfg.iterations)
      continue;
    for (uint j = tid; j < cfg.faces; j += width) {
      uint3 v = tri[j].xyz;
      Face t = {position(v.x, base, x), position(v.y, base, x), position(v.z, base, x)};
      Face before = {previous(v.x, base, old), previous(v.y, base, old), previous(v.z, base, old)};
      float3 l = min(min(t.a, t.b), min(t.c, min(before.a, min(before.b, before.c))));
      float3 h = max(max(t.a, t.b), max(t.c, max(before.a, max(before.b, before.c))));
      bounds[2 * j] = float4(l, 0);
      bounds[2 * j + 1] = float4(h, 0);
      if (oversized(l, h))
        atomic_store_explicit(&invalid, 2, memory_order_relaxed);
    }
    threadgroup_barrier(mem_flags::mem_device);
    if (cfg.sequential && cfg.iterations) {
      if (tid < lanes)
        stats +=
            sequentialHits(anchors, tri, base, old, bounds, x, cfg, tid, lanes, &invalid, start);
      threadgroup_barrier(mem_flags::mem_device | mem_flags::mem_threadgroup);
      continue;
    }
    for (uint k = tid; k < cfg.anchors; k += width) {
      float4 anchor = anchors[k];
      uint a = uint(anchor.x), b = uint(anchor.y);
      float3 p = (position(a, base, x) + position(b, base, x)) * .5f;
      float3 prev = (previous(a, base, old) + previous(b, base, old)) * .5f;
      float3 lo = min(p, prev) - (anchor.z + 2e-8f), hi = max(p, prev) + (anchor.z + 2e-8f);
      if (oversized(lo, hi))
        atomic_store_explicit(&invalid, 2, memory_order_relaxed);
      Hit best = {0, 0, 0, 1e-9f, -1};
      uint count = 0;
      for (uint j = 0; j < cfg.faces; j++) {
        if (any(lo > bounds[2 * j + 1].xyz) || any(hi < bounds[2 * j].xyz))
          continue;
        uint3 v = tri[j].xyz;
        Face t = {position(v.x, base, x), position(v.y, base, x), position(v.z, base, x)};
        Face before = {previous(v.x, base, old), previous(v.y, base, old),
                       previous(v.z, base, old)};
        count++;
        testFace(p, prev, t, before, anchor.z, int(j), best);
      }
      hits[k] = best;
      if (count)
        atomic_fetch_add_explicit(&candidates, count, memory_order_relaxed);
      if (best.face >= 0) {
        atomic_fetch_or_explicit(presence + k / 32, 1u << (k % 32), memory_order_relaxed);
        atomic_fetch_add_explicit(&active, 1, memory_order_relaxed);
        if (!cfg.iterations && base[a].w + base[b].w == 0)
          atomic_store_explicit(&invalid, 1, memory_order_relaxed);
      }
    }
    threadgroup_barrier(mem_flags::mem_device | mem_flags::mem_threadgroup);
    if (!tid && cfg.iterations && atomic_load_explicit(&active, memory_order_relaxed))
      applyHits(hits, anchors, tri, base, x, cfg, used, next, presence, stats);
    threadgroup_barrier(mem_flags::mem_device | mem_flags::mem_threadgroup);
  }
  for (uint i = tid; i < cfg.particles; i += width)
    state[i] = float4(x[i], base[i].w == 0 ? 1.f : 0.f);
  if (!tid) {
    uint error = atomic_load_explicit(&invalid, memory_order_relaxed);
    stats.x = error ? -float(error)
                    : stats.x + float(atomic_load_explicit(&candidates, memory_order_relaxed));
    *report = stats;
  }
}
