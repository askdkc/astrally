#include <stdint.h>
#include <math.h>

// Quantization is monotone. It can add candidates but cannot separate
// intersecting intervals. Refuse to cull outside the numerical budget.
static int64_t microns(double x) { return (int64_t)(x * 1000000.0); }

// Each component of the moving normal is a quadratic in time. Only
// cull if a component stays clear of zero throughout the sweep. The
// margin also excludes ill-conditioned Gram determinants in nearest().
static int sign_outside(double x, double margin) {
    return x > margin ? 1 : x < -margin ? -1 : 0;
}

static int stable_face(const double *a, const double *b) {
    double u[3], v[3], r[3], s[3], size = 1;
    for (int k = 0; k < 3; ++k) {
        u[k] = a[k+3]-a[k]; v[k] = a[k+6]-a[k];
        r[k] = b[k+3]-b[k]; s[k] = b[k+6]-b[k];
        size += u[k]*u[k]+v[k]*v[k]+r[k]*r[k]+s[k]*s[k];
    }
    double margin = 1e-7*size;
    for (int i = 0; i < 3; ++i) {
        int j = (i+1)%3;
        double first = u[i]*v[j]-u[j]*v[i];
        double last = r[i]*s[j]-r[j]*s[i];
        double mid = 0.5*(u[i]*s[j]-u[j]*s[i]+r[i]*v[j]-r[j]*v[i]);
        int64_t ok;
        if (!lispect_call_stable_axis(sign_outside(first,margin),sign_outside(mid,margin),
                                      sign_outside(last,margin),&ok) && ok) return 1;
    }
    return 0;
}

int swept_candidates(int n, const double *p, const double *q, const double *tri,
                     const double *old, double thickness, int precise, uint8_t *keep) {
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
            if (!overlap) {
                if (!precise || stable_face(tri, old)) keep[i] = 0;
                break;
            }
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
