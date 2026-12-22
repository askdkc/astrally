// Array storage and traversal for the verified Lispect edge and merge decisions.
// A negative parent holds the root's area. Non-roots point towards larger trees.
#include <stdint.h>

static int32_t root_of(int32_t *parent, int32_t i) {
    while (parent[i] >= 0) {
        if (parent[parent[i]] >= 0) parent[i] = parent[parent[i]];
        i = parent[i];
    }
    return i;
}

// Retain only the largest areas at each cut. Flat fields usually have very
// few roots. Even a noisy field stops inserting once the last slot is full.
static int64_t score_cut(int n, int limit, const int32_t *parent) {
    int top[255] = {0}, visible = 0;
    for (int i = 0; i < n; ++i) {
        if (parent[i] >= 0) continue;
        int size = -parent[i];
        visible += size;
        if (size <= top[limit-1]) continue;
        int j = limit-1;
        while (j && top[j-1] < size) {
            top[j] = top[j-1];
            --j;
        }
        top[j] = size;
    }
    int64_t sum = 0;
    for (int i = 0; i < limit; ++i) {
        int64_t value;
        if (lispect_call_separation_score(top[i], visible, &value)) return -1;
        sum += value;
    }
    return sum;
}

int split_parts(int width, int height, int edge, int area, int limit, const uint8_t rgba[][4],
                uint8_t *marked, int32_t *parent, int32_t *next, int32_t *labels) {
    if (width < 1 || height < 1 || (int64_t)width*height > 8847360 || limit < 1 || limit > 255) return -1;
    int n = width * height, visible = 0, keep = 0;
    int32_t head[256];
    for (int c = 0; c < 256; ++c) head[c] = -1;
    // Encode a right/down edge in the low bit. Reverse scan gives a stable
    // row-major tie break without sorting millions of individual pairs.
    for (int i = n-1; i >= 0; --i) {
        parent[i] = rgba[i][3] ? -1 : 0;
        if (!rgba[i][3]) continue;
        ++visible;
        for (int down = 1; down >= 0; --down) {
            if (down ? i >= n-width : i%width == width-1) continue;
            int j = i + (down ? width : 1);
            int64_t cost;
            if (lispect_call_boundary_cost(rgba[i][0]-rgba[j][0], rgba[i][1]-rgba[j][1],
                                           rgba[i][2]-rgba[j][2], rgba[i][3], rgba[j][3],
                                           &cost) || cost > 255) return -1;
            if (cost < 0) continue;
            int k = 2*i + down;
            next[k] = head[cost];
            head[cost] = k;
        }
    }
    // Sweep weak boundaries once, then replay the winning cut with the
    // authored seed protection and area policy. No copies of the image graph.
    if (edge < 0) {
        // The smaller side must reach half the mean layer area, and the
        // larger the full mean. Small fragments can still coalesce.
        keep = (visible + 2*limit - 1) / (2*limit);
        if (keep < area) keep = area;
        int64_t best = -1;
        for (int cost = 0; cost <= 32; ++cost) {
            for (int k = head[cost]; k >= 0; k = next[k]) {
                int i = k/2;
                int a = root_of(parent, i), b = root_of(parent, i + ((k & 1) ? width : 1));
                if (a == b) continue;
                if (parent[a] > parent[b]) { int tmp = a; a = b; b = tmp; }
                parent[a] += parent[b];
                parent[b] = a;
            }
            if (cost < 3 || (cost > 3 && head[cost] < 0)) continue;
            int64_t score = score_cut(n, limit, parent);
            if (score < 0) return -1;
            if (score > best) { best = score; edge = cost; }
        }
        for (int i = 0; i < n; ++i) parent[i] = -1;
    }
    for (int cost = 0; cost < 256; ++cost) {
        for (int k = head[cost]; k >= 0; k = next[k]) {
            int i = k/2, j = i + ((k & 1) ? width : 1);
            int a = root_of(parent, i), b = root_of(parent, j);
            if (a == b) continue;
            int64_t join;
            if (lispect_call_join_regions(cost, edge, area, -parent[a], -parent[b],
                                           marked[a], marked[b], keep, &join)) return -1;
            if (!join) continue;
            if (join < 0) { int tmp = a; a = b; b = tmp; }
            parent[a] += parent[b];
            parent[b] = a;
            marked[a] |= marked[b];
        }
    }
    for (int i = 0; i < n; ++i)
        labels[i] = rgba[i][3] ? root_of(parent, i)+1 : 0;
    return edge;
}
