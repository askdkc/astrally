#include <stdint.h>

// Mix in the authored order, without contraction. Separate planar blocks
// avoid rereading a strided stereo channel for each early reflection.
int score_mix(int n, int count, const double *dry, const double *reflected,
              const int32_t *lags, const double *gains, double out[][2]) {
    if (n < 1 || n > 288000 || count < 3 || count > 35) return 1;
    for (int channel = 0; channel < 2; ++channel) {
        for (int base = 0; base < n; base += 1024) {
            double block[1024];
            int stop = base+1024 < n ? base+1024 : n;
            for (int j = base; j < stop; ++j) block[j-base] = dry[j]*gains[0];
            for (int i = 1; i < count; ++i) {
                int64_t start;
                int delay = lags[i];
                if (delay < 0 || lispect_call_echo_start(base,stop,delay,&start)) return 1;
                const double *source = i == 1 ? reflected : dry;
                for (int j = (int)start; j < stop; ++j)
                    block[j-base] += gains[i]*source[j-delay];
            }
            for (int j = base; j < stop; ++j) out[j][channel] = block[j-base];
        }
        lags += count;
        gains += count;
    }
    return 0;
}
