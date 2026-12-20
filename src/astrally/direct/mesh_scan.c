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
