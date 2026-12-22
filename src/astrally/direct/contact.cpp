// Double-precision sequential contact projection, matching
// surface/hair_cloth.py. All indices, rest lengths and masses come from the
// checked Python solver.
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstring>

namespace {
constexpr double eps = 1e-11;
struct Vec {
  double x, y, z;
  Vec operator+(Vec b) const { return {x + b.x, y + b.y, z + b.z}; }
  Vec operator-(Vec b) const { return {x - b.x, y - b.y, z - b.z}; }
  Vec operator*(double b) const { return {x * b, y * b, z * b}; }
  double dot(Vec b) const { return x * b.x + y * b.y + z * b.z; }
  Vec cross(Vec b) const {
    return {y * b.z - z * b.y, z * b.x - x * b.z, x * b.y - y * b.x};
  }
  double length() const { return std::sqrt(dot(*this)); }
};
Vec low(Vec a, Vec b) {
  return {std::min(a.x, b.x), std::min(a.y, b.y), std::min(a.z, b.z)};
}
Vec high(Vec a, Vec b) {
  return {std::max(a.x, b.x), std::max(a.y, b.y), std::max(a.z, b.z)};
}
Vec cell(Vec p) {
  return {std::floor(p.x / .035), std::floor(p.y / .035),
          std::floor(p.z / .035)};
}
struct Box {
  Vec lo, hi;
  bool valid() const {
    Vec n = cell(hi) - cell(lo);
    return (n.x + 1) * (n.y + 1) * (n.z + 1) <= 4096;
  }
  bool overlaps(Box b) const {
    return lo.z <= b.hi.z && hi.z >= b.lo.z && lo.y <= b.hi.y &&
           hi.y >= b.lo.y && lo.x <= b.hi.x && hi.x >= b.lo.x;
  }
};
struct Face {
  Vec a, b, c;
  Vec normal() const { return (b - a).cross(c - a); }
  Vec at(Vec w) const { return a * w.x + b * w.y + c * w.z; }
  Box bounds() const { return {low(low(a, b), c), high(high(a, b), c)}; }
  bool nearest(Vec p, Vec &w) const {
    Vec u = b - a, v = c - a, d = p - a;
    double aa = u.dot(u), bb = u.dot(v), cc = v.dot(v), det = aa * cc - bb * bb;
    if (det <= eps * eps)
      return false;
    double r = (d.dot(u) * cc - d.dot(v) * bb) / det,
           s = (d.dot(v) * aa - d.dot(u) * bb) / det;
    w = {1 - r - s, r, s};
    if (std::min({w.x, w.y, w.z}) >= 0)
      return true;
    double best = INFINITY;
    auto edge = [&](Vec x, Vec y, Vec left, Vec right) {
      Vec e = y - x;
      double t =
          std::clamp((p - x).dot(e) / std::max(e.dot(e), eps * eps), 0., 1.);
      Vec delta = p - (x + e * t);
      double dist = delta.dot(delta);
      if (dist < best) {
        best = dist;
        w = left * (1 - t) + right * t;
      }
    };
    Vec A{1, 0, 0}, B{0, 1, 0}, C{0, 0, 1};
    edge(a, b, A, B);
    edge(b, c, B, C);
    edge(c, a, C, A);
    return true;
  }
};
struct Hit {
  Vec weights, normal;
  double depth = 1e-9;
  int face = -1;
};
void test(Vec p, Vec prev, Face t, Face old, double radius, int j, Hit &best) {
  Vec n = t.normal(), n0 = old.normal(), w;
  double size = n.length();
  if (size < eps || !t.nearest(p, w))
    return;
  n = n * (1 / size);
  double d0 = (prev - old.a).dot(n0) / std::max(n0.length(), eps),
         d1 = (p - t.a).dot(n);
  if (d0 * d1 < 0 && std::abs(d0 - d1) > eps) {
    double f = d0 / (d0 - d1);
    Vec q = prev + (p - prev) * f, weights;
    Face mid{old.a + (t.a - old.a) * f, old.b + (t.b - old.b) * f,
             old.c + (t.c - old.c) * f};
    if (mid.nearest(q, weights) &&
        (mid.at(weights) - q).length() <= std::max(radius * .25, 1e-8)) {
      if (d0 < 0)
        n = n * (-1);
      double depth = radius - (p - t.at(weights)).dot(n);
      if (depth > best.depth)
        best = {weights, n, depth, j};
      return;
    }
  }
  Vec diff = p - t.at(w);
  double len = diff.length(), depth = radius - (len <= eps ? 0 : len);
  if (depth > best.depth)
    best = {w, len <= eps ? n * (d0 < 0 ? -1 : 1) : diff * (1 / len), depth, j};
}
struct Triangle {
  int32_t a, b, c;
  Face get(const Vec *v) const { return {v[a], v[b], v[c]}; }
};
struct Edge {
  double a, b, rest, divisor;
};
// Preserve face order even when many triangles share an edge. The boxes
// include both ends of the sweep. An impulse can move just three vertices;
// track their actual displacement from this iteration's snapshot. The max
// on each axis contains every later vertex and its entire linear sweep.
struct ContactIndex {
  static constexpr int width = 16;
  Box blocks[(900 + width - 1) / width];
  Vec start[512], motion;
  bool bounded;

  static bool local(Vec v) {
    return std::abs(v.x) <= 1024 && std::abs(v.y) <= 1024 &&
           std::abs(v.z) <= 1024;
  }

  void build(const Box *boxes, int faces, const Vec *cloth, int vertices) {
    std::memcpy(start, cloth, vertices * sizeof(Vec));
    motion = {};
    bounded = true;
    for (int j = 0; j < faces; j++) {
      Box box = boxes[j];
      bounded &= local(box.lo) && local(box.hi);
      auto &block = blocks[j / width];
      block =
          j % width ? Box{low(block.lo, box.lo), high(block.hi, box.hi)} : box;
    }
  }

  void update(int i, Vec p) {
    bounded &= local(p);
    Vec d = p - start[i];
    motion = high(motion, {std::abs(d.x), std::abs(d.y), std::abs(d.z)});
  }

  Box query(Vec p, Vec prev, double radius, Box original) const {
    if (!bounded || !local(p) || !local(prev) || !(radius >= 0 && radius <= 1))
      return original;
    // test() can also accept a crossing within max(r/4, 1e-8). The 20 nm
    // guard covers that floor and rounding of interpolated convex points
    // in the bounded domain. Always intersect with the original filter.
    double r = radius + 2e-8;
    Vec pad = motion + Vec{r, r, r};
    return {high(original.lo, low(p, prev) - pad),
            low(original.hi, high(p, prev) + pad)};
  }
};

// Project one substep. Anchors are stations, then segment midpoints. Refresh
// affected face positions before the next impulse, including shared edges.
template <bool indexed>
int project(Vec *x, const Vec *old, const double *mass, int hair, int stations,
            const double *radius, const Triangle *tri, int faces,
            const Edge *edges, int count, int iterations, double *stats,
            int vertices) {
  if (hair < 1 || hair > 512 || stations < 2 || faces < 1 || faces > 900)
    return -1;
  Box boxes[900];
  ContactIndex index;
  Vec *cloth = x + hair;
  const Vec *before = old + hair;
  for (int iter = 0; iter < std::max(1, iterations); iter++) {
    for (int i = 0; iterations && i < count; i++) {
      auto edge = edges[i];
      int a = int(edge.a), b = int(edge.b);
      Vec diff = x[a] - x[b];
      double len = diff.length();
      Vec delta =
          diff * (((edge.rest - len) / edge.divisor) / std::max(len, eps));
      x[a] = x[a] + delta * mass[a];
      x[b] = x[b] - delta * mass[b];
    }
    for (int j = 0; j < faces; j++) {
      Box a = tri[j].get(cloth).bounds(), b = tri[j].get(before).bounds();
      boxes[j] = {low(a.lo, b.lo), high(a.hi, b.hi)};
      if (!boxes[j].valid())
        return -1;
    }
    if constexpr (indexed)
      index.build(boxes, faces, cloth, vertices);
    // Keep a conservative bound for vertices displaced by earlier impulses.
    double padding = 2e-8;
    int anchor = 0;
    for (int mid = 0; mid < 2; mid++)
      for (int i = 0; i < hair; i++) {
        if (mid && (i + 1) % stations == 0)
          continue;
        Vec p = (x[i] + x[i + mid]) * .5, prev = (old[i] + old[i + mid]) * .5;
        double r = radius[anchor++], margin = r + padding;
        Vec pad{margin, margin, margin};
        Box sweep{low(p, prev) - pad, high(p, prev) + pad};
        if (!sweep.valid())
          return -1;
        Hit hit{};
        auto visit = [&](int j) {
          stats[0]++;
          test(p, prev, tri[j].get(cloth), tri[j].get(before), r, j, hit);
        };
        if constexpr (indexed) {
          Box bounds = index.query(p, prev, r, sweep);
          for (int first = 0; first < faces; first += ContactIndex::width) {
            if (!bounds.overlaps(index.blocks[first / ContactIndex::width]))
              continue;
            int end = std::min(first + ContactIndex::width, faces);
            for (int j = first; j < end; j++)
              if (bounds.overlaps(boxes[j]))
                visit(j);
          }
        } else {
          for (int j = 0; j < faces; j++)
            if (sweep.overlaps(boxes[j]))
              visit(j);
        }
        if (hit.face < 0)
          continue;
        if (!iterations) {
          if (mass[i] + mass[i + mid] == 0)
            return -2;
          continue;
        }
        auto [a, b, c] = tri[hit.face];
        Vec w = hit.weights;
        Vec cw{mass[hair + a] * w.x, mass[hair + b] * w.y,
               mass[hair + c] * w.z};
        double h0 = mass[i] * (mid ? .5 : 1), h1 = mid ? mass[i + 1] * .5 : 0;
        double total = (h0 + h1) * (mid ? .5 : 1) + cw.dot(w);
        if (total <= eps)
          continue;
        double mag = hit.depth / total;
        Vec delta = hit.normal * mag;
        x[i] = x[i] + delta * h0;
        if (mid)
          x[i + 1] = x[i + 1] + delta * h1;
        cloth[a] = cloth[a] - delta * cw.x;
        cloth[b] = cloth[b] - delta * cw.y;
        cloth[c] = cloth[c] - delta * cw.z;
        if constexpr (indexed) {
          index.update(a, cloth[a]);
          index.update(b, cloth[b]);
          index.update(c, cloth[c]);
        }
        padding += mag * std::max({cw.x, cw.y, cw.z});
        stats[1]++;
        stats[2] += mag * (h0 + h1);
        stats[3] += mag * (cw.x + cw.y + cw.z);
      }
  }
  return 0;
}

} // namespace

extern "C" int project_step(Vec *x, const Vec *old, const double *mass,
                            int hair, int stations, const double *radius,
                            const Triangle *tri, int faces, const Edge *edges,
                            int count, int iterations, double *stats) {
  return project<false>(x, old, mass, hair, stations, radius, tri, faces, edges,
                        count, iterations, stats, 0);
}

// A cast consists of independent fixed-pin contact systems. Keep projection
// order identical to project_step, including the refresh after every hit.
#ifdef __aarch64__
#include <arm_neon.h>
#endif
#ifdef __APPLE__
#include <dispatch/dispatch.h>
#endif

namespace {
using Audit = int (*)(int64_t, int64_t, int64_t, int64_t, int64_t, int64_t *);
struct Batch {
  int n, hair, stations, faces, links, ticks, substeps, iterations;
  double dt;
  const Vec *rest, *forces;
  const double *mass, *radii;
  const Triangle *triangles;
  const Edge *edges;
  Audit audit;
  Vec *poses;
  double *stats;
  int *errors;
  bool indexed;
};

int64_t bits(double value) {
  int64_t word;
  std::memcpy(&word, &value, sizeof(word));
  return word;
}

Vec predict(Vec x, Vec velocity, Vec drive, double dt) {
#ifdef __aarch64__
  float64x2_t v = {velocity.x, velocity.y};
  float64x2_t a = {drive.x, drive.y};
  float64x2_t p = {x.x, x.y};
  auto pair = vaddq_f64(p, vaddq_f64(vmulq_n_f64(v, dt), a));
  return {pair[0], pair[1], x.z + (velocity.z * dt + drive.z)};
#else
  return x + (velocity * dt + drive);
#endif
}

void simulateActor(void *context, size_t actor) {
  auto &b = *static_cast<Batch *>(context);
  const Vec *rest = b.rest + actor * b.n;
  const double *mass = b.mass + actor * b.n;
  const double *radius = b.radii + actor * (2 * b.hair - b.hair / b.stations);
  Vec x[1024], old[1024], velocity[1024] = {};
  std::memcpy(x, rest, b.n * sizeof(Vec));
  for (int tick = 0; tick <= b.ticks; tick++) {
    std::memcpy(old, x, b.n * sizeof(Vec));
    if (tick) {
      for (int j = 0; j < b.n; j++)
        if (mass[j] > 0)
          x[j] = predict(x[j], velocity[j], b.forces[2 * actor + (j >= b.hair)],
                         b.dt);
    }
    double metrics[4] = {};
    auto step = b.indexed ? project<true> : project<false>;
    int code =
        step(x, old, mass, b.hair, b.stations, radius,
             b.triangles + actor * b.faces, b.faces, b.edges + actor * b.links,
             b.links, tick ? b.iterations : 0, metrics, b.n - b.hair);
    if (code) {
      b.errors[actor] = code;
      return;
    }
    if (!tick)
      continue;
    for (int j = 0; j < b.n; j++) {
      auto p = x[j], r = rest[j];
      int64_t valid = 0;
      bool moved = p.x != r.x || p.y != r.y || p.z != r.z;
      if (b.audit(bits(p.x), bits(p.y), bits(p.z), mass[j] == 0, moved,
                  &valid) ||
          !valid) {
        b.errors[actor] = tick;
        return;
      }
      velocity[j] = (p - old[j]) * ((j < b.hair ? .87 : .90) / b.dt);
    }
    auto frame = actor * (b.ticks / b.substeps) + (tick - 1) / b.substeps;
    for (int i = 0; i < 4; i++)
      b.stats[4 * frame + i] += metrics[i];
    if (tick % b.substeps == 0)
      std::memcpy(b.poses + frame * b.n, x, b.n * sizeof(Vec));
  }
}
} // namespace

extern "C" int project_cast(const int *args, double dt, const Vec *rest,
                            const Vec *forces, const double *mass,
                            const double *radii, const Triangle *triangles,
                            const Edge *edges, Audit audit, Vec *poses,
                            double *stats, int *errors) {
  int count = args[0];
  Batch b{args[1], args[2], args[3], args[4], args[5], args[6],     args[7],
          args[8], dt,      rest,    forces,  mass,    radii,       triangles,
          edges,   audit,   poses,   stats,   errors,  args[9] != 0};
  if (count < 1 || count > 64 || b.n > 1024 || b.hair < 1 || b.hair >= b.n ||
      b.n - b.hair > 512 || b.stations < 2 || b.hair % b.stations ||
      b.substeps < 1 || b.ticks < 1 || b.ticks % b.substeps || !audit)
    return -1;
#ifdef __APPLE__
  dispatch_apply_f(count, DISPATCH_APPLY_AUTO, &b, simulateActor);
#else
  for (int i = 0; i < count; i++)
    simulateActor(&b, i);
#endif
  return 0;
}
