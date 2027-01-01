// Built in the same translation unit as the Lispect numeric leaves.
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

static inline uint8_t rank5(uint8_t a, uint8_t b, uint8_t c, uint8_t d, uint8_t e, int high) {
    int64_t v;
    // Total, contract-free leaf with a non-null result slot.
    lispect_call_extreme(a, b, c, d, e, high, &v);
    return (uint8_t)v;
}

static inline int clamp_index(int x, int n) {
    return x < 0 ? 0 : x < n ? x : n - 1;
}

// Contiguous inner loops for both axes. Replicate the outermost pixels.
static void filter5(int w, int h, const uint8_t *src, uint8_t *tmp, uint8_t *dst, int high) {
    for (int y = 0; y < h; ++y) {
        const uint8_t *row = src + y*w;
        uint8_t *out = tmp + y*w;
        for (int x = 2; x < w-2; ++x)
            out[x] = rank5(row[x-2], row[x-1], row[x], row[x+1], row[x+2], high);
        for (int i = 0; i < 4; ++i) {
            int x = i < 2 ? i : w-4+i;
            out[x] = rank5(row[clamp_index(x-2,w)], row[clamp_index(x-1,w)], row[x],
                           row[clamp_index(x+1,w)], row[clamp_index(x+2,w)], high);
        }
    }
    for (int y = 0; y < h; ++y) {
        const uint8_t *a = tmp + clamp_index(y-2,h)*w, *b = tmp + clamp_index(y-1,h)*w;
        const uint8_t *c = tmp + y*w;
        const uint8_t *d = tmp + clamp_index(y+1,h)*w, *e = tmp + clamp_index(y+2,h)*w;
        for (int x = 0; x < w; ++x)
            dst[y*w+x] = rank5(a[x], b[x], c[x], d[x], e[x], high);
    }
}

int review_lines(int w, int h, const uint8_t *gray, const uint8_t *alpha,
                 uint8_t *tmp, uint8_t *paper, uint8_t *interior) {
    if (w < 5 || h < 5 || (int64_t)w*h > INT32_MAX) return 1;
    filter5(w, h, gray, tmp, paper, 1);
    filter5(w, h, paper, tmp, paper, 0);
    filter5(w, h, alpha, tmp, interior, 0);
    return 0;
}

static inline uint32_t add_product(uint32_t sum, uint8_t x, uint8_t y) {
    int64_t v;
    lispect_call_moment(sum, x, y, &v);
    return (uint32_t)v;
}

// Row-major 8x8 blocks in the same layout as the Metal moments kernel.
int review_moments(int w, int h, const uint8_t *a, const uint8_t *b, uint32_t *out) {
    if (w < 1 || h < 1 || (int64_t)w*h > INT32_MAX/3) return 1;
    for (int y = 0; y < h; y += 8) {
        for (int x = 0; x < w; x += 8, out += 15) {
            uint32_t sums[15] = {0};
            for (int j = 0; j < 8; ++j) {
                int row = clamp_index(y+j,h)*w;
                for (int i = 0; i < 8; ++i) {
                    int k = 3*(row + clamp_index(x+i,w));
                    for (int c = 0; c < 3; ++c) {
                        uint8_t u = a[k+c], v = b[k+c];
                        sums[c] = add_product(sums[c], u, 1);
                        sums[c+3] = add_product(sums[c+3], v, 1);
                        sums[c+6] = add_product(sums[c+6], u, u);
                        sums[c+9] = add_product(sums[c+9], v, v);
                        sums[c+12] = add_product(sums[c+12], u, v);
                    }
                }
            }
            for (int i = 0; i < 15; ++i) out[i] = sums[i];
        }
    }
    return 0;
}

// 65535 is farther than any diagonal on the supported canvases.
static uint16_t *row_distances(int w, int h, const uint8_t *mask) {
    uint16_t *dx = malloc((size_t)w*h*sizeof(*dx));
    if (!dx) return NULL;
    for (int i = 0; i < w*h; i += w) {
        int left = -65535, right = w+65535;
        for (int x = 0; x < w; ++x) {
            if (mask[i+x]) left = x;
            dx[i+x] = left < 0 ? 65535 : x-left;
        }
        for (int x = w-1; x >= 0; --x) {
            if (mask[i+x]) right = x;
            if (right-x < dx[i+x]) dx[i+x] = right-x;
        }
    }
    return dx;
}

int review_distances(int w, int h, const uint8_t *mask, int n, const int64_t *indices,
                     int64_t *out) {
    if (w < 1 || h < 1 || w > 32767 || h > 32767 || n < 0) return 1;
    uint16_t *dx = NULL;
    for (int i = 0; i < n; ++i) {
        if (indices[i] < 0 || indices[i] >= w*h) { free(dx); return 1; }
        int pos = (int)indices[i], x = pos%w, y = pos/w;
        if (mask[pos]) { out[i] = 0; continue; }
        // A one-pixel shift needs no global distance map.
        if ((x && mask[pos-1]) || (x+1 < w && mask[pos+1]) ||
            (y && mask[pos-w]) || (y+1 < h && mask[pos+w])) {
            out[i] = 1;
            continue;
        }
        if (!dx && !(dx = row_distances(w,h,mask))) return 1;
        int64_t best = INT32_MAX;
        lispect_call_nearer(best, dx[pos], 0, &best);
        for (int r = 1; r*r < best && (r <= y || y+r < h); ++r) {
            if (r <= y) lispect_call_nearer(best, dx[pos-r*w], r, &best);
            if (y+r < h) lispect_call_nearer(best, dx[pos+r*w], r, &best);
        }
        if (best == INT32_MAX) { free(dx); return 1; }
        out[i] = best;
    }
    free(dx);
    return 0;
}

int review_edge_hits(int w, int h, const uint8_t *source, const uint8_t *target,
                     int limit, uint8_t *out) {
    if (w < 1 || h < 1 || w > 32767 || h > 32767 || limit < 0 || limit > 256) return 1;
    uint16_t *dx = NULL;
    for (int p = 0; p < w*h; ++p) {
        out[p] = 0;
        if (!source[p]) continue;
        if (target[p]) {
            out[p] = 1;
            continue;
        }
        if (!dx && !(dx = row_distances(w,h,target))) return 1;
        int y = p/w;
        int64_t within = 0;
        if (lispect_call_within_edge(dx[p], 0, limit, &within)) goto failed;
        for (int r = 1; !within && r*r <= limit && (r <= y || y+r < h); ++r) {
            if (r <= y && lispect_call_within_edge(dx[p-r*w], r, limit, &within)) goto failed;
            if (!within && y+r < h &&
                lispect_call_within_edge(dx[p+r*w], r, limit, &within)) goto failed;
        }
        out[p] = within;
    }
    free(dx);
    return 0;
failed:
    free(dx);
    return 1;
}

// Display RGB only. Alpha integrity for lossless exports is checked separately.
// 3 * 2^27 * 131070^2 fits in uint64_t, even for the worst temporal residual.
int review_rgb16(size_t n, const uint16_t master[][4], const uint16_t decoded[][4],
                 int32_t history[][3], int first, uint64_t sums[3]) {
    if (n > (1u << 27)) return 1;
    uint64_t spatial = 0, temporal = 0, peak = 0;
    for (size_t i = 0; i < n; ++i) {
        for (unsigned c = 0; c < 3; ++c) {
            int64_t error, change = 0;
            if (lispect_call_residual(decoded[i][c], master[i][c], &error)) return 1;
            if (!first && lispect_call_residual(error, history[i][c], &change)) return 1;
            spatial += error * error;
            uint64_t magnitude = error < 0 ? -error : error;
            if (magnitude > peak) peak = magnitude;
            temporal += change * change;
            history[i][c] = (int32_t)error;
        }
    }
    sums[0] = spatial;
    sums[1] = temporal;
    sums[2] = peak;
    return 0;
}

// Compare packed RGBA8 without assuming alignment or a byte order.
int review_difference(size_t n, const uint8_t *a, const uint8_t *b, uint8_t *mask) {
    size_t count = 0;
    for (size_t i = 0; i < n; ++i) {
        uint32_t x, y;
        memcpy(&x, a + 4*i, sizeof x);
        memcpy(&y, b + 4*i, sizeof y);
        int64_t value;
        if (lispect_call_changed(x, y, &value)) return -1;
        mask[i] = (uint8_t)value;
        count += value != 0;
    }
    return (int)count;
}
