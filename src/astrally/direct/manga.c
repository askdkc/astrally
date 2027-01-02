// Platform adapter for scheduling the Lispect filter's independent rows.
#ifdef __APPLE__
#include <dispatch/dispatch.h>
#endif

typedef struct {
    size_t w, h;
    const uint8_t *src;
    uint8_t *dst;
    const int32_t *weights;
    uint8_t *errors;
} Filter;

static void horizontal(void *ctx, size_t y) {
    Filter *filter = ctx;
    if (horizontal_row(filter->w, y, filter->src, filter->dst, filter->weights))
        filter->errors[y] = 1;
}

static void vertical(void *ctx, size_t y) {
    Filter *filter = ctx;
    if (vertical_row(filter->w, filter->h, y, filter->src, filter->dst, filter->weights))
        filter->errors[y] = 1;
}

int half_rgb(size_t w, size_t h, const uint8_t *src, uint8_t *tmp, uint8_t *dst,
             const int32_t *x, const int32_t *y, uint8_t *errors) {
    Filter a = {w, h, src, tmp, x, errors}, b = {w, h, tmp, dst, y, errors};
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
