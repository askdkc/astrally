#include <stdint.h>
#ifdef __APPLE__
#include <dispatch/dispatch.h>
#endif

int apply_repair(size_t n, const uint8_t *a, const uint8_t *b, const uint8_t *mask,
                 const uint8_t *guard, uint8_t *out) {
    for (size_t i = 0; i < n; ++i) {
        for (unsigned c = 0; c < 3; ++c) {
            size_t k = i * 3 + c;
            int64_t v;
            if (lispect_call_repair_code(a[k], b[k], mask[i], guard[i], &v)) return 1;
            out[k] = v;
        }
    }
    return 0;
}

int ink_mask(size_t n, const uint8_t *sketch, const uint8_t *alpha, uint8_t *out) {
    for (size_t i = 0; i < n; ++i) {
        int64_t v;
        if (lispect_call_ink_code(sketch[i], alpha[i], &v)) return 1;
        out[i] = v;
    }
    return 0;
}

typedef struct {
    size_t w, h;
    const uint8_t *src;
    uint8_t *dst;
    const int32_t (*weights)[12];
    uint8_t *errors;
} Filter;

// The first and last three pixels have truncated, renormalized filters.
// Zero coefficients outside the source are skipped, never sampled.
static void horizontal(void *ctx, size_t y) {
    Filter *f = ctx;
    const uint8_t *src = f->src + y * 6 * f->w;
    uint8_t *dst = f->dst + y * 3 * f->w;
    for (size_t x = 0; x < f->w; ++x) {
        const int32_t *k = f->weights[x];
        int32_t acc[3] = {0};
        int lo = x < 3 ? 5 - 2 * (int)x : 0;
        int hi = f->w - x <= 3 ? 5 + 2 * (int)(f->w - x) : 12;
        for (int j = lo; j < hi; ++j) {
            const uint8_t *p = src + 3 * (2*x + j - 5);
            for (int c = 0; c < 3; ++c) acc[c] += p[c] * k[j];
        }
        for (int c = 0; c < 3; ++c) {
            int64_t v;
            if (lispect_call_filter_byte(acc[c], &v)) { f->errors[y] = 1; return; }
            dst[3*x+c] = v;
        }
    }
}

static void vertical(void *ctx, size_t y) {
    Filter *f = ctx;
    const size_t stride = 3 * f->w;
    const int32_t *k = f->weights[y];
    int lo = y < 3 ? 5 - 2 * (int)y : 0;
    int hi = f->h - y <= 3 ? 5 + 2 * (int)(f->h - y) : 12;
    for (size_t x = 0; x < stride; ++x) {
        int32_t sum = 0;
        for (int j = lo; j < hi; ++j)
            sum += f->src[(2*y+j-5)*stride+x] * k[j];
        int64_t v;
        if (lispect_call_filter_byte(sum, &v)) { f->errors[y] = 1; return; }
        f->dst[y*stride+x] = v;
    }
}

int half_rgb(size_t w, size_t h, const uint8_t *src, uint8_t *tmp, uint8_t *dst,
             const int32_t x[][12], const int32_t y[][12], uint8_t *errors) {
    Filter a = {w,h,src,tmp,x,errors}, b = {w,h,tmp,dst,y,errors};
#ifdef __APPLE__
    dispatch_apply_f(2*h, DISPATCH_APPLY_AUTO, &a, horizontal);
    dispatch_apply_f(h, DISPATCH_APPLY_AUTO, &b, vertical);
#else
    for (size_t i = 0; i < 2*h; ++i) horizontal(&a, i);
    for (size_t i = 0; i < h; ++i) vertical(&b, i);
#endif
    for (size_t i = 0; i < 2*h; ++i) if (errors[i]) return 1;
    return 0;
}
