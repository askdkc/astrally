#define LP_LIBRARY
#include <gnm_skin.inc>
#include <mutex>

extern "C" int gnm_skin(int n, int joints, const float *bind, const float *affine,
                        const int *indexA, const int *indexB, const float *weightA,
                        const float *weightB, float *out, char *error, size_t errorSize) {
    @autoreleasepool {
        try {
            if (joints > n) throw std::runtime_error("More joints than vertices");
            static lp::Kernel kernel(lispect_program());
            static std::mutex lock;
            std::lock_guard guard(lock);
            const size_t bytes = size_t(n) * 16;
            auto result = kernel.dispatchShared({n, joints},
                {{bind, bytes}, {affine, bytes * 4}, {indexA, bytes}, {indexB, bytes},
                 {weightA, bytes}, {weightB, bytes}});
            const auto *points = static_cast<const float *>(result.data);
            for (int i = 0; i < n; ++i) std::copy_n(points + 4 * i, 3, out + 3 * i);
            return 0;
        } catch (const std::exception &ex) {
            std::snprintf(error, errorSize, "%s", ex.what());
            return 1;
        }
    }
}
