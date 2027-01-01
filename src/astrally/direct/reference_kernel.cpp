// Accelerate the reference-score neighbourhood search and separable convolution.
// Preserve the NumPy accumulation order, including first-cell wins for ties.
#include <algorithm>
#include <cmath>
#include <cstdint>
#ifdef __APPLE__
#include <dispatch/dispatch.h>
#endif

namespace {
template<class F> void rows(int height, F f) {
#ifdef __APPLE__
    dispatch_apply_f(height, DISPATCH_APPLY_AUTO, &f, [](void* fn, size_t y) {
        (*static_cast<F*>(fn))(int(y));
    });
#else
    for (int y = 0; y < height; ++y) f(y);
#endif
}

double square(double x) { return x * x; }
}

extern "C" void assign_cells(int h, int w, int gh, int gw, int reach, double far,
                             int height, int width, int top, int left,
                             const double* pixels, const double* colors,
                             const double* positions, int64_t* labels) {
    rows(h, [=](int y) {
        int cy = (y + top) * gh / height;
        for (int x = 0; x < w; ++x) {
            int cx = (x + left) * gw / width, best = 0;
            const double* p = pixels + (y*w + x)*3;
            double distance = INFINITY;
            for (int i = std::max(0, cy-reach); i <= std::min(gh-1, cy+reach); ++i) {
                for (int j = std::max(0, cx-reach); j <= std::min(gw-1, cx+reach); ++j) {
                    int k = i*gw + j;
                    double spatial = far*far * (square(y+top-positions[2*k]) +
                                                 square(x+left-positions[2*k+1]));
                    if (spatial >= distance) continue;
                    auto c = colors + k*3;
                    double d = square(p[0]-c[0]) + square(p[1]-c[1]) + square(p[2]-c[2]) + spatial;
                    if (d < distance) {
                        best = k;
                        distance = d;
                    }
                }
            }
            labels[y*w + x] = best;
        }
    });
}

extern "C" void convolve(int h, int w, int n, const double* kernel,
                         const double* padded, double* output, int vertical) {
    int stride = 3 * (vertical ? w : w+n-1);
    rows(h, [=](int y) {
        double* dest = output + y*w*3;
        std::fill_n(dest, w*3, 0.);
        for (int i = 0; i < n; ++i) {
            const double* src = padded + y*stride + i*(vertical ? stride : 3);
            for (int j = 0; j < w*3; ++j) dest[j] += kernel[i] * src[j];
        }
    });
}
