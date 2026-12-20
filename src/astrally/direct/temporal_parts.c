// Linked in the same translation unit as the verified Lispect functions.
#include <stdint.h>
#include <string.h>

// Equality of two copies offset by one proves that the entire run is
// constant. Stop at either ownership boundary, including lost pixels.
static inline int run_end(const uint32_t *a, const uint32_t *b, int x, int width) {
    int end = x + 1;
    while (end + 16 <= width &&
           !memcmp(a + end - 1, a + end, 16 * sizeof(*a)) &&
           !memcmp(b + end - 1, b + end, 16 * sizeof(*b)))
        end += 16;
    while (end < width && a[end] == a[x] && b[end] == b[x]) ++end;
    return end;
}

// Each output row is count, twice the x moment, y moment, update flag.
// Index zero is background. Inputs have matching dimensions and uint32 IDs.
int temporal_parts(int width, int height, int limit, const uint32_t *ids,
                   const uint32_t *prior, const uint8_t *rgba, const uint8_t *old,
                   int64_t (*out)[4]) {
    for (int y = 0; y < height; ++y) {
        for (int x = 0, end; x < width; x = end) {
            uint32_t id = ids[x], prev = prior[x];
            if (id > (uint32_t)limit || prev > (uint32_t)limit) return 1;
            end = run_end(ids, prior, x, width);
            if (!id && !prev) continue;
            int n = end - x;
            int64_t sx, sy, update;
            int diff = id == prev && !out[id][3] && memcmp(rgba + 4*x, old + 4*x, 4*n);
            if (lispect_call_changed(id, prev, diff, &update) ||
                lispect_call_twice_x(x, end, &sx) ||
                lispect_call_sum_y(x, end, y, &sy)) return 2;
            out[id][0] += n;
            out[id][1] += sx;
            out[id][2] += sy;
            out[id][3] |= update;
            out[prev][3] |= update;
        }
        ids += width;
        prior += width;
        rgba += 4 * width;
        old += 4 * width;
    }
    return 0;
}
