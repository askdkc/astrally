// Traverse runs along four axes. Only original observations can be donors.
// Pass 1 collects ordered enclosure counts. Pass 2 uses the resolved ranks.
#include <stdint.h>
#include <stdlib.h>

typedef struct {
    const uint8_t *ids;
    const uint8_t (*rgb)[4];
    const uint8_t *rank;
    uint32_t (*votes)[256];
    uint8_t (*plate)[4], *donor, *method;
    int32_t *best;
    int residual;
} Rays;

static int line_pass(Rays *s, int start, int stride, int count, int diagonal) {
    for (int lo = 0, hi; lo < count; lo = hi) {
        int id = s->ids[start + lo*stride];
        hi = lo + 1;
        while (hi < count && s->ids[start + hi*stride] == id) ++hi;
        if (!id || id == s->residual) continue;
        // Step over at most two unclassified edge samples. Transparent
        // space is always a barrier, even when no residual layer exists.
        int l = lo-1, r = hi;
        if (s->residual) {
            while (l >= 0 && lo-l <= 2 && s->ids[start+l*stride] == s->residual) --l;
            while (r < count && r-hi < 2 && s->ids[start+r*stride] == s->residual) ++r;
        }
        int a = l < 0 ? -1 : start+l*stride, b = r >= count ? -1 : start+r*stride;
        int left = a < 0 ? 0 : s->ids[a], right = b < 0 ? 0 : s->ids[b];
        if (s->votes) {
            if (left && left == right && left != id && left != s->residual)
                ++s->votes[id][left];
            continue;
        }
        int jump = 0;
        if (left && left == right)
            for (int c = 0; c < 3; ++c) jump += abs(s->rgb[a][c]-s->rgb[b][c]);
        for (int j = lo; j < hi; ++j) {
            int p = start+j*stride;
            int64_t pick, cost;
            if (lispect_call_backing(s->rank[id], s->rank[left], s->rank[right],
                                      j-l, r-j, &pick)) return 1;
            if (!pick) continue;
            if (lispect_call_support_cost(pick, j-l, r-j, jump, diagonal, &cost)) return 1;
            if (cost >= s->best[p]) continue;
            int u = pick == 2 ? b : a, v = pick == 1 ? a : b;
            if (u < 0 || v < 0) return 1;
            int64_t t = ((int64_t)(j-l)*65536 + (r-l)/2)/(r-l);
            for (int c = 0; c < 4; ++c) {
                int64_t q;
                if (lispect_call_interpolate(s->rgb[u][c], s->rgb[v][c], t, &q)) return 1;
                s->plate[p][c] = (uint8_t)q;
            }
            s->best[p] = (int32_t)cost;
            s->method[p] = pick == 3 ? 2 : 1;
            s->donor[p] = s->ids[u];
        }
    }
    return 0;
}

static int trace_lines(Rays *s, int w, int h) {
    for (int y = 0; y < h; ++y) {
        if (line_pass(s, y*w, 1, w, 0)) return 1;
        int n = w < h-y ? w : h-y;
        if (line_pass(s, y*w, w+1, n, 1) || line_pass(s, y*w+w-1, w-1, n, 1)) return 1;
    }
    for (int x = 0; x < w; ++x) {
        if (line_pass(s, x, w, h, 0)) return 1;
        if (x) {
            int n = h < w-x ? h : w-x;
            if (line_pass(s, x, w+1, n, 1) || line_pass(s, w-1-x, w-1, n, 1)) return 1;
        }
    }
    return 0;
}

int enclosures(int w, int h, int residual, const uint8_t *ids, uint32_t votes[][256]) {
    Rays s = {.ids=ids, .votes=votes, .residual=residual};
    return trace_lines(&s,w,h);
}

int estimate(int w, int h, int residual, const uint8_t *ids, const uint8_t rgba[][4],
             const uint8_t *rank, const uint8_t *role, const int32_t box[][4],
             int32_t *best, uint8_t plate[][4], uint8_t *donor, uint8_t *method,
             uint32_t *depth) {
    Rays s = {.ids=ids, .rgb=rgba, .rank=rank, .best=best, .plate=plate,
              .donor=donor, .method=method, .residual=residual};
    for (int i = 0; i < w*h; ++i) {
        int id = ids[i];
        if (!rank[id]) continue;
        const int32_t *b = box[id];
        if (b[2] <= b[0] || b[3] <= b[1]) return 1;
        int u = (int64_t)(2*(i%w-b[0])+1)*256/(b[2]-b[0])-256;
        int v = (int64_t)(2*(i/w-b[1])+1)*256/(b[3]-b[1])-256;
        int64_t z;
        if (lispect_call_relief(role[id], u, v, &z)) return 1;
        depth[i] = (rank[id]-1)*1024 + (uint32_t)z;
    }
    return trace_lines(&s,w,h);
}

// Red/black Gauss-Seidel relaxation. Known samples stay pinned at each scale.
int relax_sheet(int w, int h, const uint8_t *fixed, uint16_t pixels[][3]) {
    for (int step = 0; step < 32; ++step) {
        for (int y = 0; y < h; ++y) {
            for (int x = (step+y)&1; x < w; x += 2) {
                int p = y*w+x;
                if (fixed[p]) continue;
                for (int c = 0; c < 3; ++c) {
                    int64_t q;
                    if (lispect_call_harmonic(0, pixels[p][c], pixels[x ? p-1 : p][c],
                            pixels[x+1<w ? p+1 : p][c], pixels[y ? p-w : p][c],
                            pixels[y+1<h ? p+w : p][c], &q)) return 1;
                    pixels[p][c] = (uint16_t)q;
                }
            }
        }
    }
    return 0;
}

// RGB intensity in display codes. Compare ratios on the same receiver only.
static inline int light_q8(const uint8_t *p) {
    return 54*p[0] + 183*p[1] + 19*p[2];
}

static inline int intensity(const uint8_t *p) {
    return (light_q8(p) + 128) >> 8;
}

int reflection_codes(size_t n, const uint8_t pixels[][4], const uint8_t *base, uint8_t *out) {
    int b = intensity(base);
    for (size_t i = 0; i < n; ++i) {
        int hi = 0, lo = 255, chroma = 0;
        const uint8_t *p = pixels[i];
        int y = intensity(p);
        for (int c = 0; c < 3; ++c) {
            if (p[c] > hi) hi = p[c];
            if (p[c] < lo) lo = p[c];
            int delta = abs((p[c]-y)-(base[c]-b));
            if (delta > chroma) chroma = delta;
        }
        int64_t kind;
        if (lispect_call_reflection_class(hi,lo,y,b,chroma,&kind)) return 1;
        out[i] = (uint8_t)kind;
    }
    return 0;
}

int relight(size_t n, int flat, uint8_t pixels[][4], const uint8_t reference[][3],
            const uint16_t *window, uint16_t *out) {
    for (size_t i = 0; i < n; ++i) {
        uint8_t *p = pixels[i];
        const uint8_t *q = reference[i];
        int y = intensity(p), b = intensity(q), error = 0;
        if (!b) continue;
        for (int c = 0; c < 3; ++c) {
            int delta = abs(p[c] - (q[c]*y+b/2)/b);
            if (delta > error) error = delta;
        }
        int64_t weight;
        if (lispect_call_shadow_weight(p[3]==255,light_q8(p),light_q8(q),error,window[i],
                                       flat,&weight)) return 1;
        if (!weight) continue;
        out[i] = (uint16_t)weight;
        for (int c = 0; c < 3; ++c) {
            int64_t v;
            if (lispect_call_relight_byte(p[c],q[c],weight,&v)) return 1;
            p[c] = (uint8_t)v;
        }
    }
    return 0;
}
