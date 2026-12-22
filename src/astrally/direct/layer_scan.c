#include <math.h>
#include <stdint.h>
#include <string.h>

#define DECODE(NAME, TYPE, MAXIMUM) \
void NAME(size_t n, int channels, const TYPE *src, const float *rgb, \
          const float *alpha, float out[][4]) { \
    for (size_t i = 0; i < n; ++i, src += channels) { \
        for (int c = 0; c < 3; ++c) { \
            int64_t lane; \
            lispect_call_source_lane(c,&lane); \
            out[i][c] = rgb[src[lane]]; \
        } \
        out[i][3] = alpha[channels == 4 ? src[3] : MAXIMUM]; \
    } \
}
DECODE(decode8, uint8_t, 255)
DECODE(decode16, uint16_t, 65535)

void blend_layers(size_t n, const float a[][4], const float b[][4],
                  float weight, float rest, int over, float out[][4]) {
    for (size_t i = 0; i < n; ++i) {
        float wb = b[i][3]*weight, wa = a[i][3]*(over ? 1.0f-wb : rest);
        float alpha = wa+wb;
        uint32_t bits;
        int64_t limited;
        memcpy(&bits,&alpha,4);
        lispect_call_denominator(bits,&limited);
        bits = (uint32_t)limited;
        float denom;
        memcpy(&denom,&bits,4);
        for (int c = 0; c < 3; ++c) out[i][c] = (a[i][c]*wa + b[i][c]*wb)/denom;
        out[i][3] = alpha;
    }
}

// Gather pixel centres in row-major order. NumPy still multiplies the
// complex values because its fused rounding affects exact pixel boundaries.
void layer_write(size_t n, int width, const int64_t *pixels, uint32_t id, float z,
                 uint32_t *ids, float *depth, float motion[][2], uint8_t *invalid,
                 double here[][2]) {
    for (size_t k = 0; k < n; ++k) {
        int i = (int)pixels[k];
        ids[i] = id;
        depth[i] = z;
        invalid[i] = 1;
        motion[i][0] = motion[i][1] = 0;
        if (here) {
            here[k][0] = i%width + 0.5;
            here[k][1] = i/width + 0.5;
        }
    }
}

void layer_history(size_t n, int w, int h, const int64_t *pixels, uint32_t id,
                   const double here[][2], const double prev[][2],
                   const uint32_t *last, float motion[][2], uint8_t *invalid) {
    for (size_t k = 0; k < n; ++k) {
        int i = (int)pixels[k];
        double x = prev[k][0], y = prev[k][1];
        motion[i][0] = x-here[k][0];
        motion[i][1] = y-here[k][1];
        int64_t index;
        lispect_call_history_index(x >= 0 && x < w ? (int)x : -1,
                                   y >= 0 && y < h ? (int)y : -1,w,h,&index);
        invalid[i] = index < 0 || last[index] != id;
    }
}

// Verified index conversion for the entire half domain. RGB uses the
// display transfer table, alpha the linear table. Never clip HDR masters.
int pack_sdr(size_t n, const uint16_t src[][4], const uint16_t *rgb,
             const uint16_t *alpha, int retain_alpha, uint16_t dst[][4]) {
    for (size_t i = 0; i < n; ++i) {
        for (unsigned c = 0; c < 4; ++c) {
            int64_t index;
            if (lispect_call_sdr_index(src[i][c], &index) || index < 0) return 1;
            if (c == 3 && !retain_alpha && index != 15360) return 2;
            dst[i][c] = (c == 3 ? alpha : rgb)[index];
        }
    }
    return 0;
}

// Convert the display table, not an entire master, once per worker.
int display_bytes(size_t n, const uint16_t *codes, uint8_t *out) {
    for (size_t i=0; i<n; ++i) {
        int64_t q;
        if (lispect_call_display_byte(codes[i], &q)) return 1;
        out[i] = (uint8_t)q;
    }
    return 0;
}

int pack_rgb8(size_t n, const uint16_t src[][4], const uint8_t *table, uint8_t dst[][4]) {
    for (size_t i=0; i<n; ++i) {
        if (src[i][3]!=15360) return 2;
        for (int c=0; c<3; ++c) {
            int64_t index;
            if (lispect_call_sdr_index(src[i][c], &index) || index<0) return 1;
            dst[i][c] = table[index];
        }
        dst[i][3]=255;
    }
    return 0;
}
