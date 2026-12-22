// Buffer adapter for the Lispect leaves. A tile has n pixels per layer.
// Optional ordered IDs retain even hits behind fully opaque samples.
#include <stdint.h>

int pixel_tile(size_t n, int count, int selection, const uint8_t rgba[][4],
               const uint32_t *depth_bits, const int32_t *owners,
               const int64_t *linear, int64_t light[][4], uint8_t *front,
               uint8_t *order) {
    if (count < 1 || count > 255) return 1;
    int64_t keys[255];
    for (size_t i = 0; i < n; ++i) {
        int hits = 0;
        for (int j = 0; j < count; ++j) {
            size_t k = n*j + i;
            int64_t key;
            if (lispect_call_sample_key(depth_bits[k], j+1, owners[j], rgba[k][3],
                                        selection, &key)) return 1;
            if (!key) continue;
            int at = hits++;
            while (at && keys[at-1] > key) {
                keys[at] = keys[at-1];
                --at;
            }
            keys[at] = key;
        }
        front[i] = hits ? (uint8_t)keys[0] : 0;
        if (order)
            for (int j = 0; j < hits; ++j) order[i*count+j] = (uint8_t)keys[j];

        int64_t room = 1073741824;
        for (int j = 0; j < hits && room; ++j) {
            const uint8_t *color = rgba[n*((uint8_t)keys[j]-1) + i];
            int64_t weight;
            if (lispect_call_coverage(room, color[3], &weight) || weight < 0 || weight > room)
                return 1;
            for (int c = 0; c < 3; ++c)
                if (lispect_call_add_light(light[i][c], weight, linear[color[c]], &light[i][c]))
                    return 1;
            room -= weight;
        }
        light[i][3] = 1073741824 - room;
    }
    return 0;
}

// Keep the first plane's invisible RGB for byte-exact RGBA round trips.
// It never contributes coverage or a part ID.
int visible_plane(size_t n, int layer, const uint8_t src[][4], uint8_t *ids, uint8_t dst[][4]) {
    for (size_t i = 0; i < n; ++i) {
        int64_t owner;
        if (lispect_call_visible_owner(ids[i], layer, src[i][3], &owner) || owner < 0)
            return 1;
        ids[i] = (uint8_t)owner;
        if (layer == 1 || owner == layer)
            for (int c = 0; c < 4; ++c) dst[i][c] = src[i][c];
    }
    return 0;
}
