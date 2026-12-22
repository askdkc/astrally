// Appended to Lispect's verified shared C translation. Only the integer
// damage transition is proved. These loops and the floating point solve
// are checked against the NumPy implementation.
#include <math.h>

int update_damage(size_t n, int64_t *state, const int64_t *load,
                  const int64_t *fatigue, const int64_t *abrasion) {
    for (size_t i = 0; i < n; i++)
        if (lispect_call_damage(state[i], load[i], fatigue[i], abrasion[i], state+i))
            return 1;
    return 0;
}

void project_links(size_t count, int iterations, double *xyz, const int32_t *pairs,
                   const double *length, const double *gain, const double *mass_inv) {
    for (int k = 0; k < iterations; k++) {
        for (size_t i = 0; i < count; i++) {
            if (!gain[i]) continue;
            int a = pairs[2*i], b = pairs[2*i+1];
            double wa = mass_inv[a], wb = mass_inv[b];
            if (!(wa + wb)) continue;
            double *p = xyz + 3*a, *q = xyz + 3*b;
            double x = q[0]-p[0], y = q[1]-p[1], z = q[2]-p[2];
            double distance = sqrt(x*x + y*y + z*z);
            double scale = (distance-length[i]) * gain[i] /
                           (fmax(distance, 1e-15) * (wa+wb));
            for (int j = 0; j < 3; j++) {
                double d = (q[j]-p[j])*scale;
                p[j] += wa*d;
                q[j] -= wb*d;
            }
        }
    }
}

// Use the same policy before and after contact. Keep peak strain across
// retries but integrate abrasion and fatigue just once from the old state.
int evaluate_edges(size_t n, const double *x, const int32_t *edges,
                   const double *length, const double *limit, double fatigue_step,
                   const int64_t *abrasion, const int64_t *prior, int64_t *damage,
                   double *peak, const double *before, int projected) {
    int breaks = 0;
    for (size_t i = 0; i < n; i++) {
        if (damage[i] == 1000000) continue;
        const double *a = x + 3*edges[2*i], *b = x + 3*edges[2*i+1];
        double dx=a[0]-b[0], dy=a[1]-b[1], dz=a[2]-b[2];
        double squared = dx*dx + dy*dy + dz*dz;
        if (projected) {
            const double *p = before + 3*edges[2*i], *q = before + 3*edges[2*i+1];
            double u=p[0]-q[0], v=p[1]-q[1], w=p[2]-q[2];
            if (squared <= u*u + v*v + w*w) continue;
        }
        double strain = sqrt(squared) / length[i] - 1.;
        if (strain <= peak[i] && !abrasion[i]) continue;
        peak[i] = fmax(peak[i], strain);
        double load = fmin(peak[i] / limit[i], 1.);
        double excess = fmax(load-.25, 0.) / .75;
        double fatigue = fmin(fatigue_step*(excess*excess), 1.);
        if (lispect_call_damage(prior[i], (int64_t)nearbyint(load*1000000.),
                                (int64_t)nearbyint(fatigue*1000000.), abrasion[i],
                                damage+i)) return -1;
        breaks += damage[i] == 1000000;
    }
    return breaks;
}

int contact_cells(int rows, int cols, const int64_t *damage, uint8_t *keep) {
    const int64_t *v = damage + rows*(cols-1);
    for (int y=0; y<rows-1; y++) {
        for (int x=0; x<cols-1; x++) {
            int u=y*(cols-1)+x, j=y*cols+x;
            int64_t alive;
            if (lispect_call_supported(damage[u], damage[u+cols-1], v[j], v[j+1], &alive))
                return 1;
            keep[u] = (uint8_t)alive;
        }
    }
    return 0;
}
