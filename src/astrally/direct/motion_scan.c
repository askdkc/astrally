#include <stdint.h>
#include <math.h>

// Quantization is monotone. It can add candidates but cannot separate
// intersecting intervals. Refuse to cull outside the numerical budget.
static int64_t microns(double x) { return (int64_t)(x * 1000000.0); }

int swept_candidates(int n, const double *p, const double *q, const double *tri,
                     const double *old, double thickness, uint8_t *keep) {
    double margin = fmax(thickness, 1e-8) + 1e-9;
    if (!isfinite(margin) || margin > 1) return 1;
    for (int k = 0; k < 3; ++k)
        if (!(fabs(p[k]) <= 1000 && fabs(q[k]) <= 1000)) return 1;
    for (int i = 0; i < n; ++i, tri += 9, old += 9) {
        keep[i] = 1;
        for (int k = 0; k < 3; ++k) {
            double lo = INFINITY, hi = -INFINITY;
            for (int j = k; j < 9; j += 3) {
                if (!(fabs(tri[j]) <= 1000 && fabs(old[j]) <= 1000)) return 1;
                lo = fmin(lo, fmin(tri[j], old[j]));
                hi = fmax(hi, fmax(tri[j], old[j]));
            }
            int64_t overlap;
            if (lispect_call_overlaps(microns(p[k]), microns(q[k]), microns(lo-margin),
                                      microns(hi+margin), &overlap)) return 1;
            if (!overlap) { keep[i] = 0; break; }
        }
    }
    return 0;
}

static void cross3(const double *a, const double *b, double *out) {
    out[0] = a[1]*b[2] - a[2]*b[1];
    out[1] = a[2]*b[0] - a[0]*b[2];
    out[2] = a[0]*b[1] - a[1]*b[0];
}

static double dot4(const double *a, const double *b) {
    return (a[0]*b[0]+a[2]*b[2]) + (a[1]*b[1]+a[3]*b[3]);
}

static void product4(const double *a, const double *b, double *out) {
    cross3(a,b,out);
    for (int k = 0; k < 3; ++k) out[k] += a[3]*b[k]+b[3]*a[k];
    out[3] = a[3]*b[3] - (a[0]*b[0]+a[1]*b[1]+a[2]*b[2]);
}

static int normalize4(double *q) {
    double length = sqrt(dot4(q,q));
    if (!(length >= 1e-9 && isfinite(length))) return 1;
    for (int k = 0; k < 4; ++k) q[k] /= length;
    return 0;
}

// XYZ translation, XYZW rotation. Rotations supplied as targets are absolute.
int pose_globals(int n, const int32_t *parent, const double local[][7],
                 const uint8_t *absolute, double points[][3], double rot[][4]) {
    for (int i = 0; i < n; ++i) {
        int64_t source;
        int j = parent[i];
        if (lispect_call_rotation_source(i,j,absolute[i],&source) || source == -2) return 1;
        const double *v = local[i], *q = v+3;
        if (j < 0) {
            for (int k = 0; k < 3; ++k) points[i][k] = v[k];
        } else {
            double t[3], u[3];
            cross3(rot[j],v,t);
            for (int k = 0; k < 3; ++k) t[k] += rot[j][3]*v[k];
            cross3(rot[j],t,u);
            for (int k = 0; k < 3; ++k) points[i][k] = points[j][k] + (v[k]+2*u[k]);
        }
        if (source < 0) {
            for (int k = 0; k < 4; ++k) rot[i][k] = q[k];
        } else product4(rot[source],q,rot[i]);
        if (normalize4(rot[i])) return 1;
    }
    return 0;
}

int pose_keys(int n, const int32_t *parent, const double rot[][4],
              const double previous[][4], double out[][4]) {
    for (int i = 0; i < n; ++i) {
        int j = parent[i];
        if (j < -1 || j >= i) return 1;
        if (j < 0) {
            for (int k = 0; k < 4; ++k) out[i][k] = rot[i][k];
        } else {
            double inverse[4] = {-rot[j][0],-rot[j][1],-rot[j][2],rot[j][3]};
            product4(inverse,rot[i],out[i]);
        }
        int64_t sign;
        if (lispect_call_key_sign(previous != NULL,
                previous && dot4(out[i],previous[i]) < 0,&sign)) return 1;
        if (normalize4(out[i])) return 1;
        for (int k = 0; k < 4; ++k)
            out[i][k] = fmin(1.0,fmax(-1.0,sign*out[i][k]));
    }
    return 0;
}
