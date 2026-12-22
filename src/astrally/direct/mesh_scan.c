// Packed, validated triangle arrays. Keep binary64 operations in the NumPy
// expression order (compile without multiply-add contraction).
#include <stdint.h>
#include <math.h>
#include <string.h>

static int bound(double v, int extent) {
    return v <= 0 ? 0 : v >= extent ? extent : (int)v;
}

static void box(const double *a, const double *b, const double *c, int w, int h,
                int *left, int *top, int *right, int *bottom) {
    *left = bound(floor(fmin(a[0], fmin(b[0], c[0]))), w);
    *right = bound(ceil(fmax(a[0], fmax(b[0], c[0]))), w);
    *top = bound(floor(fmin(a[1], fmin(b[1], c[1]))), h);
    *bottom = bound(ceil(fmax(a[1], fmax(b[1], c[1]))), h);
}

int hand_scan(int w, int h, int n, const double *xyz, const uint8_t *labels,
              int perspective, double *depth, uint8_t *ids, uint8_t *masks,
              int32_t *owners, const int32_t *face_ids) {
    for (int j = 0; j < n; ++j, xyz += 9) {
        const double *a = xyz, *b = a+3, *c = b+3;
        double dx = b[0]-a[0], dy = b[1]-a[1], dz = b[2]-a[2];
        double ex = c[0]-a[0], ey = c[1]-a[1], ez = c[2]-a[2];
        double det = dx*ey - dy*ex;
        if (fabs(det) < 1e-10) continue;
        int l, t, r, end;
        box(a,b,c,w,h,&l,&t,&r,&end);
        for (int y = t; y < end; ++y) {
            double v = y + 0.5 - a[1];
            for (int x = l; x < r; ++x) {
                double u = x + 0.5 - a[0];
                double f = (u*ey - v*ex)/det, g = (v*dx - u*dy)/det;
                double z = a[2] + f*dz + g*ez;
                if (perspective) z = z > 0 ? 1.0/z : INFINITY;
                int i = y*w + x;
                int64_t bits;
                int inside = f >= -1e-8 && g >= -1e-8 && f+g <= 1.00000001;
                if (lispect_call_hand_hit(labels[j], inside, z > 0.001, z < depth[i], &bits))
                    return 1;
                masks[i] |= bits & 31;
                if (bits & 32) {
                    depth[i] = z;
                    ids[i] = labels[j];
                    if (owners) owners[i] = face_ids[j];
                }
            }
        }
    }
    return 0;
}

static double side(const double *p, const double *q, double x, double y) {
    return (q[0]-p[0])*(y-p[1]) - (q[1]-p[1])*(x-p[0]);
}

int surface_scan(int w, int h, int n, const double *xy, const double *z,
                 double *depth, int32_t *owner, float *weights) {
    for (int j = 0; j < n; ++j, xy += 6, z += 3) {
        const double *a = xy, *b = a+2, *c = b+2;
        int l, top, r, end;
        box(a,b,c,w,h,&l,&top,&r,&end);
        for (int y = top; y < end; ++y) {
            for (int x = l; x < r; ++x) {
                double u = side(a,b,x+0.5,y+0.5), v = side(b,c,x+0.5,y+0.5);
                double t = side(c,a,x+0.5,y+0.5);
                int64_t hit;
                if (lispect_call_covered(u>0,v>0,t>0,u<0,v<0,t<0,fabs(u+v+t)>1e-10,&hit))
                    return 1;
                if (!hit) continue;
                double sum = v+t+u;
                double p = v/sum, q = t/sum, s = u/sum;
                double d = z[0]*p + z[1]*q + z[2]*s;
                int i = y*w + x;
                // NumPy assigns the last minimum, including across batch boundaries.
                if (d <= depth[i]) {
                    depth[i] = d;
                    owner[i] = j;
                    if (weights) {
                        weights[3*i] = p;
                        weights[3*i+1] = q;
                        weights[3*i+2] = s;
                    }
                }
            }
        }
    }
    return 0;
}

// A square max filter on a binary mask is the union of these clipped
// squares. Read the unmodified jump mask throughout the pass.
int hand_edges(int w, int h, const uint8_t *outline, const uint8_t *jump,
               int outer, int inner, uint8_t *ink) {
    for (int y = 0; y < h; ++y) {
        for (int x = 0; x < w; ++x) {
            int i = y*w+x;
            if (!outline[i] && !jump[i]) continue;
            int nearby = 0;
            if (!outline[i]) {
                for (int v = y-2; v <= y+2 && nearby < 3; ++v) {
                    if (v < 0 || v >= h) continue;
                    for (int u = x-2; u <= x+2; ++u)
                        if (u >= 0 && u < w) nearby += jump[v*w+u] != 0;
                }
            }
            int64_t radius;
            if (lispect_call_stroke_radius(outline[i], jump[i], nearby, outer, inner, &radius))
                return 1;
            if (radius < 0) continue;
            int r = (int)radius;
            int left = x < r ? 0 : x-r, end = x+r+1 < w ? x+r+1 : w;
            for (int v = y < r ? 0 : y-r; v <= y+r && v < h; ++v)
                memset(ink+v*w+left, 0, end-left);
        }
    }
    return 0;
}

// Projection stays with the configured camera. Match NumPy's exact order
// for both lerps and allow signed residuals outside the unit range.
void mask_samples(int w, int h, size_t n, const double *mask,
                  const double xy[][2], double outside, double *out) {
    for (size_t k = 0; k < n; ++k) {
        double x = xy[k][0], y = xy[k][1];
        if (!(x >= 0 && x < w && y >= 0 && y < h)) {
            out[k] = outside;
            continue;
        }
        x = fmin(fmax(x-0.5, 0), w-1);
        y = fmin(fmax(y-0.5, 0), h-1);
        int64_t i = (int)x, j = (int)y, u, v;
        lispect_call_tap(i+1,w,&u);
        lispect_call_tap(j+1,h,&v);
        double fx = x-i, fy = y-j;
        out[k] = (1-fy)*((1-fx)*mask[j*w+i] + fx*mask[j*w+u])
                    + fy*((1-fx)*mask[v*w+i] + fx*mask[v*w+u]);
    }
}

// Keep projection in NumPy to preserve einsum rounding on texel boundaries.
// Emit compact indices in the same order as Boolean indexing.
int atlas_visible(int n, int w, int h, const double xy[][2], const int64_t *face,
                  const int32_t *owner, const uint8_t *mask, int64_t *hits, int64_t *pixels) {
    int count = 0;
    for (int i = 0; i < n; ++i) {
        double x = xy[i][0], y = xy[i][1];
        if (!(x >= 0 && x < w && y >= 0 && y < h)) continue;
        int u = (int)(2*x), v = (int)(2*y);
        int64_t pixel = (v/2)*w + u/2, sample;
        if (lispect_call_observed(face[i],owner[v*(2*w)+u],mask[pixel],pixel,&sample))
            return -1;
        if (sample >= 0) {
            hits[count] = i;
            pixels[count++] = sample;
        }
    }
    return count;
}

int atlas_median(int views, int n, const float *votes, float *out) {
    if (views < 1 || views > 32) return 1;
    int64_t lower[33], upper[33];
    for (int count = 1; count <= views; ++count) {
        if (lispect_call_middle(count,0,&lower[count]) ||
            lispect_call_middle(count,1,&upper[count])) return 1;
    }
    for (int i = 0; i < n; ++i) {
        float sorted[32];
        int count = 0;
        for (int j = 0; j < views; ++j) {
            float x = votes[j*n+i];
            if (isnan(x)) continue;
            if (!isfinite(x)) return 1;
            int k = count++;
            while (k && x < sorted[k-1]) {
                sorted[k] = sorted[k-1];
                --k;
            }
            sorted[k] = x;
        }
        if (!count) return 1;
        int lo = (int)lower[count], hi = (int)upper[count];
        out[i] = lo == hi ? sorted[lo] : (sorted[lo]+sorted[hi])*0.5f;
    }
    return 0;
}

// Accumulate subpixels in the row order of the reference bincount.
// Missing subpixels have no weights. Never read those uninitialized rows.
int resolve_surface(int w, int h, int faces, const int32_t *owner,
                    const float weights[][3], const uint8_t colors[][3][3],
                    double *alpha, uint8_t rgb[][3]) {
    for (int y = 0; y < h; ++y) {
        for (int x = 0; x < w; ++x) {
            int i = y*w+x, a = y*4*w+2*x, b = a+2*w;
            int64_t n;
            if (lispect_call_coverage_count(owner[a],owner[a+1],owner[b],owner[b+1],&n))
                return 1;
            alpha[i] = n*0.25;
            if (!colors || !n) continue;
            double total[3] = {0};
            for (int k = 0; k < 4; ++k) {
                int p = (k < 2 ? a : b)+(k&1), j = owner[p];
                if (j < 0) continue;
                if (j >= faces) return 1;
                const float *t = weights[p];
                for (int c = 0; c < 3; ++c) {
                    total[c] += (double)t[0]*colors[j][0][c]
                              + (double)t[1]*colors[j][1][c]
                              + (double)t[2]*colors[j][2][c];
                }
            }
            for (int c = 0; c < 3; ++c) {
                double value = nearbyint(total[c]/n);
                if (!(value >= 0 && value <= 255)) return 1;
                rgb[i][c] = (uint8_t)value;
            }
        }
    }
    return 0;
}
