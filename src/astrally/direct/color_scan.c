#include <stdint.h>
#include <stddef.h>

// At most 255 contributions per byte, so no carry crosses a counter.
static int scan_range(size_t n, const uint8_t *rgba, uint64_t out[4]) {
    while (n) {
        size_t batch = n > UINT8_MAX ? UINT8_MAX : n;
        uint32_t sum = 0;
        for (size_t i = 0; i < batch; ++i, rgba += 4) {
            int64_t flags;
            if (lispect_call_endpoints(rgba[0], rgba[1], rgba[2], rgba[3], &flags)) return 1;
            sum += (uint32_t)flags;
        }
        for (unsigned j = 0; j < 4; ++j) out[j] += (sum >> (8*j)) & UINT8_MAX;
        n -= batch;
    }
    return 0;
}

#ifdef __APPLE__
#include <dispatch/dispatch.h>

enum { STRIPES = 32 };
typedef struct {
    size_t n;
    const uint8_t *rgba;
    uint64_t bins[STRIPES][4];
    int status[STRIPES];
} Scan;

static void stripe(void *context, size_t index) {
    Scan *scan = context;
    size_t first = scan->n * index / STRIPES;
    size_t end = scan->n * (index + 1) / STRIPES;
    scan->status[index] = scan_range(end - first, scan->rgba + 4*first, scan->bins[index]);
}
#endif

int color_counts(size_t n, const uint8_t *rgba, uint64_t out[4]) {
#ifdef __APPLE__
    if (n >= 262144 && n <= SIZE_MAX / STRIPES) {
        Scan scan = {.n = n, .rgba = rgba};
        dispatch_apply_f(STRIPES, DISPATCH_APPLY_AUTO, &scan, stripe);
        for (unsigned i = 0; i < STRIPES; ++i) {
            if (scan.status[i]) return 1;
            for (unsigned j = 0; j < 4; ++j) out[j] += scan.bins[i][j];
        }
        return 0;
    }
#endif
    return scan_range(n, rgba, out);
}
