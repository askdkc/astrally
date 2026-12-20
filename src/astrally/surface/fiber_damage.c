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
