#include <stdint.h>
#include <math.h>
#include <string.h>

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

// Eight ordered XPBD iterations per substep. The first station is fixed.
// The two lanes are the real and imaginary components of a screen position.
int guide_project(int count, double p[][2], const double rest[][2], const double *length,
                  double bend, double stretch, const double *width, int obstacles,
                  const double capsule[][6], double rx, double ry, int fused) {
    if (count < 3 || count > 128) return 1;
    double bends[128][2] = {{0}}, stretches[128] = {0};
    for (int step = 0; step < 8; ++step) {
        for (int i = 0; i < count-2; ++i) {
            int64_t mass;
            lispect_call_guide_mass(i,1,&mass);
            for (int c = 0; c < 2; ++c) {
                double error = p[i][c]-2*p[i+1][c]+p[i+2][c]-rest[i][c];
                double delta = -(error+bend*bends[i][c])/(mass+bend);
                bends[i][c] += delta;
                if (i) p[i][c] += delta;
                p[i+1][c] -= 2*delta;
                p[i+2][c] += delta;
            }
        }
        for (int i = 0; i < count-1; ++i) {
            double dx = p[i+1][0]-p[i][0], dy = p[i+1][1]-p[i][1];
            double size = hypot(dx,dy);
            int64_t bits, stable, mass;
            memcpy(&bits,&size,sizeof(bits));
            lispect_call_stable_length(bits,&stable);
            if (!stable) return 1;
            lispect_call_guide_mass(i,0,&mass);
            double delta = (length[i]-size-stretch*stretches[i])/(mass+stretch);
            stretches[i] += delta;
            double scale = delta/size;
            if (i) {
                p[i][0] -= dx*scale;
                p[i][1] -= dy*scale;
            }
            p[i+1][0] += dx*scale;
            p[i+1][1] += dy*scale;
        }
        for (int j = 0; j < obstacles; ++j) {
            const double *a = capsule[j];
            double u = a[2]-a[0], v = a[3]-a[1];
            double denom = a[5];
            for (int i = 1; i < count; ++i) {
                double px = p[i][0]-a[0], py = p[i][1]-a[1];
                double dot = fused == 1 ? fma(px,u,py*v) :
                             fused == 2 ? fma(py,v,px*u) : px*u + py*v;
                double t = dot/denom;
                t = fmax(0,fmin(1,t));
                double x = a[0]+u*t, y = a[1]+v*t;
                double dx = p[i][0]-x, dy = p[i][1]-y;
                double size = hypot(dx,dy), radius = a[4]+width[i];
                if (size < radius) {
                    p[i][0] = x + (size ? dx/size : rx)*radius;
                    p[i][1] = y + (size ? dy/size : ry)*radius;
                }
            }
        }
    }
    return 0;
}
