// Compiled with the verified Lispect byte function, allowing Clang to vectorize.
#include <stdint.h>

int muse_rgb(uint32_t n, const uint8_t *current, const uint8_t *previous, uint32_t *out) {
    if (n > 960 * 960 * 3) return 1;
    uint32_t diff = 0, total = 0;
    for (uint32_t i = 0; i < n; ++i) {
        int64_t delta;
        if (lispect_call_channel_delta(current[i], previous[i], &delta)) return 2;
        diff += (uint32_t)delta;
        total += current[i];
    }
    out[0] = diff;
    out[1] = total;
    return 0;
}
