// Both entry points and the embedded shaders are emitted by Lispect.
#define LP_LIBRARY
#define LP_PROGRAM rangeProgram
#include <finish_range.inc>
#undef LP_PROGRAM
#define LP_PROGRAM checkProgram
#include <finish_check.inc>
#include <mutex>

namespace {
struct Finish {
    lp::Kernel range{rangeProgram()}, check{checkProgram()};
    std::mutex lock;
};
Finish& pipelines() {
    static Finish instance;
    return instance;
}
}

// Four independent six-bit fields. Never add packed subtotals across groups.
extern "C" int finish_scan(size_t n, const void *input, const void *saved,
                           const void *previous, uint64_t *out, double *gpuMs) {
    @autoreleasepool {
        try {
            auto& f = pipelines();
            if (!n) return 0; // Explicit warmup.
            if (!input || !out || n > 268435456 || (!!saved != !!previous)) return 1;
            std::lock_guard guard(f.lock);
            auto result = saved
                ? f.check.dispatchShared({int(n)}, {{input,8*n},{saved,8*n},{previous,8*n}},gpuMs)
                : f.range.dispatchShared({int(n)}, {{input,16*n}},gpuMs);
            if (result.simdWidth >= 64) return 2;
            auto words = static_cast<const uint32_t*>(result.data);
            uint64_t outside=0, transparent=0;
            uint32_t flags=0;
            for (size_t i=0; i<result.count; ++i) {
                uint32_t v=words[i];
                outside += v & 63;
                transparent += (v >> 6) & 63;
                flags |= v;
            }
            out[0]=outside; out[1]=transparent;
            out[2]=(flags & (63u<<12)) != 0;
            out[3]=(flags >> 18) != 0;
            return 0;
        } catch (const std::exception& ex) {
            fprintf(stderr,"Lispect Metal: %s\n",ex.what());
            return 3;
        }
    }
}
