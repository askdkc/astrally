#define LP_LIBRARY
#include <color_endpoints.inc>
#include <mutex>

extern "C" int color_metal(size_t n, const void *pixels, uint64_t *out) {
    @autoreleasepool {
        if (!pixels || !out || !n || n > 8847360) return 1;
        try {
            static lp::Kernel kernel(lispect_program());
            static std::mutex lock;
            std::lock_guard guard(lock);
            auto partial = kernel.dispatchShared({int(n)}, {{pixels, 4*n}});
            if (!partial.simdWidth || partial.simdWidth >= 64) return 2;
            auto words = static_cast<const uint32_t*>(partial.data);
            uint64_t counters[4] = {};
            for (size_t i = 0; i < partial.count; ++i)
                for (unsigned j = 0; j < 4; ++j)
                    counters[j] += (words[i] >> (6*j)) & 63;
            std::copy_n(counters, 4, out);
            return 0;
        } catch (const std::exception& ex) {
            fprintf(stderr, "Lispect color scan: %s\n", ex.what());
            return 3;
        }
    }
}
