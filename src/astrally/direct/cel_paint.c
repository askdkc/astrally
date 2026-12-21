#include <stdint.h>

// Palette records are indexed by uint16 semantic ID. Row zero is transparent.
int paint_rgba(size_t n, const uint16_t *ids, const uint16_t *owners,
               const uint8_t *ink, const uint8_t palette[][6],
               const uint8_t shade[][4], uint8_t rgba[][4]) {
    for (size_t i = 0; i < n; ++i) {
        uint16_t id = ids[i], owner = owners[i];
        const uint8_t *base = shade && shade[i][3] ? shade[i] : palette[id];
        uint8_t alpha = ink[i];
        rgba[i][3] = id ? 255 : (owner ? alpha : 0);
        for (int c = 0; c < 3; ++c) {
            if (!owner || !alpha) rgba[i][c] = base[c];
            else if (!id) rgba[i][c] = palette[owner][3+c];
            else {
                int64_t value;
                if (lispect_call_paint_code(base[c], palette[owner][3+c], alpha, &value))
                    return 1;
                rgba[i][c] = value;
            }
        }
    }
    return 0;
}

// Count all region pixels plus the stable, changed and peak interior values.
int paint_stats(size_t n, const uint16_t *ids, const uint8_t *line, const uint8_t rgb[][4],
                const uint16_t *old, const uint8_t *prev, const uint8_t prior[][4],
                uint64_t rows[][4]) {
    for (size_t i = 0; i < n; ++i) {
        uint64_t *row = rows[ids[i]];
        ++row[0];
        if (!old || !ids[i]) continue;
        int64_t delta;
        if (lispect_call_interior_change(ids[i], old[i], line[i], prev[i],
                rgb[i][0]-prior[i][0], rgb[i][1]-prior[i][1], rgb[i][2]-prior[i][2], &delta))
            return 1;
        if (delta < 0) continue;
        ++row[1];
        row[2] += delta != 0;
        if ((uint64_t)delta > row[3]) row[3] = delta;
    }
    return 0;
}

// Boyer-Moore per group. Count zero-valued prior pixels as votes too.
// The caller supplies zero-filled workspace and checks identical plane sizes.
typedef struct { uint32_t balance, matches, total; } Votes;

int paint_majorities(size_t n, size_t groups, const int32_t *labels, const uint16_t *prior,
                     Votes *rows, uint16_t *out) {
    if (n > UINT32_MAX) return 1;
    for (size_t i = 0; i < n; ++i) {
        uint32_t g = labels[i];
        if (g >= groups) return 1;
        if (!g) continue;
        Votes *row = &rows[g];
        if (!row->balance) out[g] = prior[i];
        int64_t next;
        if (lispect_call_vote_balance(row->balance, out[g] == prior[i], &next)) return 1;
        row->balance = next;
        ++row->total;
    }
    for (size_t i = 0; i < n; ++i) {
        uint32_t g = labels[i];
        if (g) rows[g].matches += out[g] == prior[i];
    }
    for (size_t g = 1; g < groups; ++g) {
        int64_t id;
        if (lispect_call_majority_id(out[g], rows[g].matches, rows[g].total, &id)) return 1;
        out[g] = id;
    }
    return 0;
}
