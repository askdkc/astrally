// All substeps share the same buffers and serial compute encoder. The two
// Lispect programs are independent modules (each exports lp_main).
#define LP_LIBRARY
#define LP_PROGRAM prediction
#include <coupled_predict.inc>
#undef LP_PROGRAM
#define LP_PROGRAM audit
#include <coupled_check.inc>
#include <mutex>

namespace {
struct Pipeline {
  id<MTLDevice> device = MTLCreateSystemDefaultDevice();
  id<MTLCommandQueue> queue;
  id<MTLComputePipelineState> predict, solve, check;
  lp::Program forecast = prediction(), guard = audit();
  std::mutex lock;
  id<MTLBuffer> buffers[12] = {};

  id<MTLComputePipelineState> build(const char *src, NSString *entry) {
    NSError *error = nil;
    auto options = [MTLCompileOptions new];
    options.mathMode = MTLMathModeSafe;
    auto lib = [device newLibraryWithSource:[NSString stringWithUTF8String:src]
                                    options:options
                                      error:&error];
    auto fn = [lib newFunctionWithName:entry];
    if (!fn)
      throw std::runtime_error(lp::reason(error));
    auto pipeline = [device newComputePipelineStateWithFunction:fn error:&error];
    if (!pipeline)
      throw std::runtime_error(lp::reason(error));
    return pipeline;
  }
  explicit Pipeline(const char *shader) {
    queue = [device newCommandQueue];
    if (!queue)
      throw std::runtime_error("No accessible Metal device");
    predict = build(forecast.source, @"lp_main");
    check = build(guard.source, @"lp_main");
    solve = build(shader, @"coupled");
  }
  id<MTLBuffer> buffer(int i, size_t bytes, const void *src = nullptr) {
    if (buffers[i].length < bytes)
      buffers[i] = [device newBufferWithLength:bytes options:MTLResourceStorageModeShared];
    if (!buffers[i])
      throw std::runtime_error("Coupled buffer allocation failed");
    if (src)
      memcpy(buffers[i].contents, src, bytes);
    return buffers[i];
  }
  void run(const uint32_t *args, const float *vertices, const float *drive, const int *pins,
           const float *links, const uint32_t *ends, const uint32_t *tri, const float *anchors,
           float *out, float *stats, double *gpuMs) {
    std::lock_guard hold(lock);
    uint32_t n = args[0], faces = args[2], samples = args[3], colours = args[4], ticks = args[7];
    const uint32_t actors = args[9];
    if (!actors || actors > 64 || n > 1024 || !n || !args[1] || args[1] >= n || n - args[1] > 512 ||
        !faces || faces > 900 || !samples || samples > 1024 || !colours || colours > 4096 ||
        !ends[colours] || ends[colours] > 8192 || !ticks || ticks > 472 || args[5] < 2 ||
        args[5] > 16 || args[6] > 2)
      throw std::runtime_error("Invalid coupled dimensions");
    uint32_t particles = n * actors;
    int total = guard.validate({int(particles * ticks)});
    forecast.validate({int(particles)});
    size_t stride = particles * 16;
    auto state = buffer(0, (ticks + 2) * stride);
    memset(state.contents, 0, 2 * stride);
    auto forces = buffer(1, stride, drive);
    auto fixed = buffer(2, particles * 4, pins);
    auto base = buffer(3, stride, vertices);
    auto edges = buffer(4, 16 * ends[colours] * actors, links);
    auto ranges = buffer(5, 4 * (colours + 1) * actors, ends);
    auto triangles = buffer(6, 16 * faces * actors, tri);
    auto locations = buffer(7, 16 * samples * actors, anchors);
    // MSL Hit: two aligned float3 vectors and three words, padded to 48 bytes.
    auto scratch = buffer(8, 48 * samples * actors);
    auto report = buffer(9, 16 * (ticks + 1) * actors);
    auto flags = buffer(10, 4 * total);
    auto bounds = buffer(11, 32 * faces * actors);
    auto cmd = [queue commandBuffer];
    auto enc = [cmd computeCommandEncoder];
    if (!enc)
      throw std::runtime_error("Coupled encoder unavailable");
    auto bind = [&](int index, id<MTLBuffer> b, size_t offset = 0) {
      [enc setBuffer:b offset:offset atIndex:index];
    };
    auto map = [&](id<MTLComputePipelineState> p, int count) {
      int params[] = {count, count};
      [enc setComputePipelineState:p];
      [enc setBytes:params length:sizeof(params) atIndex:0];
      [enc dispatchThreads:MTLSizeMake(count, 1, 1)
          threadsPerThreadgroup:MTLSizeMake(
                                    std::min<NSUInteger>(256, p.maxTotalThreadsPerThreadgroup), 1,
                                    1)];
    };
    // Slices 0 and 1 are identical rest poses, hence zero initial speed.
    // Each predict consumes disjoint earlier slices. No CPU readback until audit.
    for (uint32_t t = 0; t <= ticks; t++) {
      size_t offset = (t + 1) * stride;
      if (t) {
        bind(1, state, offset);
        bind(2, state, offset - stride);
        bind(3, state, offset - 2 * stride);
        bind(4, forces);
        bind(5, fixed);
        map(predict, particles);
      }
      uint32_t cfg[] = {n,       faces,   samples,       colours, t ? args[5] : 0,
                        args[6], args[8], ends[colours], args[1]};
      [enc setComputePipelineState:solve];
      bind(0, state, offset);
      bind(1, state, offset - stride);
      bind(2, base);
      bind(3, edges);
      bind(4, ranges);
      bind(5, triangles);
      bind(6, locations);
      bind(7, scratch);
      bind(8, report, 16 * t * actors);
      bind(10, bounds);
      [enc setBytes:cfg length:sizeof(cfg) atIndex:9];
      NSUInteger width = args[8] ? solve.threadExecutionWidth
                                 : std::min<NSUInteger>(256, solve.maxTotalThreadsPerThreadgroup);
      [enc dispatchThreadgroups:MTLSizeMake(actors, 1, 1)
          threadsPerThreadgroup:MTLSizeMake(width, 1, 1)];
    }
    bind(1, flags);
    bind(2, state, 2 * stride);
    map(check, total);
    [enc endEncoding];
    [cmd commit];
    [cmd waitUntilCompleted];
    if (cmd.status != MTLCommandBufferStatusCompleted)
      throw std::runtime_error(lp::reason(cmd.error));
    *gpuMs = (cmd.GPUEndTime - cmd.GPUStartTime) * 1000;
    for (uint32_t i = 0; i < (ticks + 1) * actors; i++) {
      float status = static_cast<float *>(report.contents)[4 * i];
      if (status < 0)
        throw std::runtime_error(
            std::string(status == -2 ? "coupled broadphase footprint exceeded"
                                     : "cloth starts on a pinned hair attachment") +
            " at tick " + std::to_string(i / actors) + " actor " + std::to_string(i % actors));
    }
    auto errors = static_cast<int *>(flags.contents);
    for (int i = 0; i < total; i++)
      if (errors[i])
        throw std::runtime_error(
            std::string(errors[i] == 1 ? "moved pin" : "nonfinite displacement") + " at tick " +
            std::to_string(i / particles + 1) + " actor " + std::to_string(i / n % actors) +
            " particle " + std::to_string(i % n));
    memcpy(out, static_cast<char *>(state.contents) + 2 * stride, stride * ticks);
    memcpy(stats, static_cast<char *>(report.contents) + 16 * actors, 16 * ticks * actors);
  }
};
} // namespace

extern "C" int coupled_run(const char *shader, const uint32_t *args, const float *vertices,
                           const float *drive, const int *pins, const float *links,
                           const uint32_t *ends, const uint32_t *tri, const float *anchors,
                           float *out, float *stats, double *gpuMs, char *message,
                           size_t capacity) {
  @autoreleasepool {
    try {
      static Pipeline pipeline(shader);
      pipeline.run(args, vertices, drive, pins, links, ends, tri, anchors, out, stats, gpuMs);
      snprintf(message, capacity, "%s", pipeline.device.name.UTF8String);
      return 0;
    } catch (const std::exception &e) {
      snprintf(message, capacity, "%s", e.what());
      return 1;
    }
  }
}
