// One stream of CPython Random words, including rejected candidates. Return
// only complete rows so the caller can advance the generator exactly.
#include <math.h>
#include <stdint.h>
#include <string.h>

typedef struct { const uint8_t *bytes; int pos, count; } Words;

static uint32_t word(Words *s) {
    uint32_t value;
    memcpy(&value, s->bytes + 4*s->pos++, sizeof(value));
    return value;
}

static double draw(Words *s) {
    int64_t bits;
    uint32_t a = word(s), b = word(s);
    lispect_call_fraction_bits(a,b,&bits);
    return (double)bits * 0x1p-53;
}

static int choose(Words *s, int n, int shift) {
    while (s->pos < s->count) {
        int value = (int)(word(s) >> shift);
        if (value < n) return value;
    }
    return -1;
}

static int cell(const int *p, const int *shape) {
    int64_t result;
    lispect_call_cell_index(p[0],p[1],p[2],shape[0],shape[1],shape[2],&result);
    return (int)result;
}

// Each bucket has at most one resident. Neighbours suffice because the
// per-axis bucket widths are the exact swept clearances.
static int occupied(const int *p, const int *shape, const int32_t *grid,
                    const double rows[][5], const double *xyz, const double *gap) {
    for (int i = -1; i <= 1; ++i)
        for (int j = -1; j <= 1; ++j)
            for (int k = -1; k <= 1; ++k) {
                int q[3] = {p[0]+i,p[1]+j,p[2]+k};
                int slot = cell(q,shape);
                if (slot < 0 || !grid[slot]) continue;
                const double *a = rows[grid[slot]-1];
                int64_t hit;
                lispect_call_blocked(fabs(a[0]-xyz[0]) < gap[0],
                                     fabs(a[1]-xyz[1]) < gap[1],
                                     fabs(a[2]-xyz[2]) < gap[2], &hit);
                if (hit) return 1;
            }
    return 0;
}

int place_school(int cloud, int n, int start, const uint8_t *bytes, int count,
                 const int32_t *shape, const double *size, const double *gap,
                 double gradient, int32_t *grid, double rows[][5], int *consumed) {
    Words s = {bytes,0,count};
    int shift[3];
    double step[3], jitter[3];
    for (int k = 0; k < 3; ++k) {
        shift[k] = __builtin_clz((unsigned)shape[k]);
        step[k] = size[k]/shape[k];
        jitter[k] = fmax(0,(step[k]-gap[k])*0.5);
    }
    for (int i = start; i < n; ++i) {
        int limit = cloud ? 512 : 128;
        int attempt;
        for (attempt = 0; attempt < limit; ++attempt) {
            if (s.count-s.pos < 10) return i;
            int p[3], slot;
            double *xyz = rows[i];
            if (cloud) {
                double u = -1+2*draw(&s), v = -1+2*draw(&s), w = -1+2*draw(&s);
                if (u*u+v*v+w*w > 1) continue;
                double density = 0.78+0.21*sin(8*u+4*w+sin(v*6));
                density *= 1-0.67*fmax(0,1-fabs(w+0.22*sin(6*u+2*v))/0.28);
                if (draw(&s) > density) continue;
                double coord[3] = {u,v,w};
                for (int k = 0; k < 3; ++k) {
                    xyz[k] = 0.5*size[k]*coord[k];
                    double bucket = xyz[k]/gap[k];
                    // Near an exact multiple, defer to Python's float //.
                    if (fabs(bucket-nearbyint(bucket)) < 1e-9) return -1;
                    p[k] = (int)floor(bucket) + shape[k]/2;
                }
                slot = cell(p,shape);
                if (slot < 0) return -1;
                if (occupied(p,shape,grid,rows,xyz,gap)) continue;
            } else {
                for (int k = 0; k < 3; ++k) {
                    p[k] = choose(&s,shape[k],shift[k]);
                    if (p[k] < 0) return i;
                }
                if (s.count-s.pos < 8) return i;
                slot = cell(p,shape);
                if (slot < 0) return -1;
                if (grid[slot]) continue;
                double mag = 0;
                for (int k = 0; k < 3; ++k) {
                    double d = (2.0*p[k]+1)/shape[k]-1;
                    mag += d*d;
                }
                if (mag > 1) continue;
                for (int k = 0; k < 3; ++k)
                    xyz[k] = (p[k]+0.5)*step[k]-size[k]*0.5 + (-jitter[k]+2*jitter[k]*draw(&s));
            }
            grid[slot] = i+1;
            xyz[3] = 0.8+(1.2-0.8)*draw(&s);
            xyz[4] = xyz[1]*gradient;
            *consumed = s.pos;
            break;
        }
        if (attempt == limit) return -1;
    }
    return n;
}
