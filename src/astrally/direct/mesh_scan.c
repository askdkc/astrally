// Packed, validated triangle arrays. Keep binary64 operations in the NumPy
// expression order (compile without multiply-add contraction).
#include <stdint.h>
#include <math.h>
#include <string.h>

static int bound(double v, int extent) {
    return v <= 0 ? 0 : v >= extent ? extent : (int)v;
}

static void box(const double *a, const double *b, const double *c, int w, int h,
                int *left, int *top, int *right, int *bottom) {
    *left = bound(floor(fmin(a[0], fmin(b[0], c[0]))), w);
    *right = bound(ceil(fmax(a[0], fmax(b[0], c[0]))), w);
    *top = bound(floor(fmin(a[1], fmin(b[1], c[1]))), h);
    *bottom = bound(ceil(fmax(a[1], fmax(b[1], c[1]))), h);
}

int hand_scan(int w, int h, int n, const double *xyz, const uint8_t *labels,
              int perspective, double *depth, uint8_t *ids, uint8_t *masks,
              int32_t *owners, const int32_t *face_ids) {
    for (int j = 0; j < n; ++j, xyz += 9) {
        const double *a = xyz, *b = a+3, *c = b+3;
        double dx = b[0]-a[0], dy = b[1]-a[1], dz = b[2]-a[2];
        double ex = c[0]-a[0], ey = c[1]-a[1], ez = c[2]-a[2];
        double det = dx*ey - dy*ex;
        if (fabs(det) < 1e-10) continue;
        int l, t, r, end;
        box(a,b,c,w,h,&l,&t,&r,&end);
        for (int y = t; y < end; ++y) {
            double v = y + 0.5 - a[1];
            for (int x = l; x < r; ++x) {
                double u = x + 0.5 - a[0];
                double f = (u*ey - v*ex)/det, g = (v*dx - u*dy)/det;
                double z = a[2] + f*dz + g*ez;
                if (perspective) z = z > 0 ? 1.0/z : INFINITY;
                int i = y*w + x;
                int64_t bits;
                int inside = f >= -1e-8 && g >= -1e-8 && f+g <= 1.00000001;
                if (lispect_call_hand_hit(labels[j], inside, z > 0.001, z < depth[i], &bits))
                    return 1;
                masks[i] |= bits & 31;
                if (bits & 32) {
                    depth[i] = z;
                    ids[i] = labels[j];
                    if (owners) owners[i] = face_ids[j];
                }
            }
        }
    }
    return 0;
}

static double side(const double *p, const double *q, double x, double y) {
    return (q[0]-p[0])*(y-p[1]) - (q[1]-p[1])*(x-p[0]);
}

int surface_scan(int w, int h, int n, const double *xy, const double *z,
                 double *depth, int32_t *owner, float *weights) {
    for (int j = 0; j < n; ++j, xy += 6, z += 3) {
        const double *a = xy, *b = a+2, *c = b+2;
        int l, top, r, end;
        box(a,b,c,w,h,&l,&top,&r,&end);
        for (int y = top; y < end; ++y) {
            for (int x = l; x < r; ++x) {
                double u = side(a,b,x+0.5,y+0.5), v = side(b,c,x+0.5,y+0.5);
                double t = side(c,a,x+0.5,y+0.5);
                int64_t hit;
                if (lispect_call_covered(u>0,v>0,t>0,u<0,v<0,t<0,fabs(u+v+t)>1e-10,&hit))
                    return 1;
                if (!hit) continue;
                double sum = v+t+u;
                double p = v/sum, q = t/sum, s = u/sum;
                double d = z[0]*p + z[1]*q + z[2]*s;
                int i = y*w + x;
                // NumPy assigns the last minimum, including across batch boundaries.
                if (d <= depth[i]) {
                    depth[i] = d;
                    owner[i] = j;
                    if (weights) {
                        weights[3*i] = p;
                        weights[3*i+1] = q;
                        weights[3*i+2] = s;
                    }
                }
            }
        }
    }
    return 0;
}

// A square max filter on a binary mask is the union of these clipped
// squares. Read the unmodified jump mask throughout the pass.
int hand_edges(int w, int h, const uint8_t *outline, const uint8_t *jump,
               int outer, int inner, uint8_t *ink) {
    for (int y = 0; y < h; ++y) {
        for (int x = 0; x < w; ++x) {
            int i = y*w+x;
            if (!outline[i] && !jump[i]) continue;
            int nearby = 0;
            if (!outline[i]) {
                for (int v = y-2; v <= y+2 && nearby < 3; ++v) {
                    if (v < 0 || v >= h) continue;
                    for (int u = x-2; u <= x+2; ++u)
                        if (u >= 0 && u < w) nearby += jump[v*w+u] != 0;
                }
            }
            int64_t radius;
            if (lispect_call_stroke_radius(outline[i], jump[i], nearby, outer, inner, &radius))
                return 1;
            if (radius < 0) continue;
            int r = (int)radius;
            int left = x < r ? 0 : x-r, end = x+r+1 < w ? x+r+1 : w;
            for (int v = y < r ? 0 : y-r; v <= y+r && v < h; ++v)
                memset(ink+v*w+left, 0, end-left);
        }
    }
    return 0;
}

// Projection stays with the configured camera. Match NumPy's exact order
// for both lerps and allow signed residuals outside the unit range.
void mask_samples(int w, int h, size_t n, const double *mask,
                  const double xy[][2], double outside, double *out) {
    for (size_t k = 0; k < n; ++k) {
        double x = xy[k][0], y = xy[k][1];
        if (!(x >= 0 && x < w && y >= 0 && y < h)) {
            out[k] = outside;
            continue;
        }
        x = fmin(fmax(x-0.5, 0), w-1);
        y = fmin(fmax(y-0.5, 0), h-1);
        int64_t i = (int)x, j = (int)y, u, v;
        lispect_call_tap(i+1,w,&u);
        lispect_call_tap(j+1,h,&v);
        double fx = x-i, fy = y-j;
        out[k] = (1-fy)*((1-fx)*mask[j*w+i] + fx*mask[j*w+u])
                    + fy*((1-fx)*mask[v*w+i] + fx*mask[v*w+u]);
    }
}

// Keep projection in NumPy to preserve einsum rounding on texel boundaries.
// Emit compact indices in the same order as Boolean indexing.
int atlas_visible(int n, int w, int h, const double xy[][2], const int64_t *face,
                  const int32_t *owner, const uint8_t *mask, int64_t *hits, int64_t *pixels) {
    int count = 0;
    for (int i = 0; i < n; ++i) {
        double x = xy[i][0], y = xy[i][1];
        if (!(x >= 0 && x < w && y >= 0 && y < h)) continue;
        int u = (int)(2*x), v = (int)(2*y);
        int64_t pixel = (v/2)*w + u/2, sample;
        if (lispect_call_observed(face[i],owner[v*(2*w)+u],mask[pixel],pixel,&sample))
            return -1;
        if (sample >= 0) {
            hits[count] = i;
            pixels[count++] = sample;
        }
    }
    return count;
}

int atlas_median(int views, int n, const float *votes, float *out) {
    if (views < 1 || views > 32) return 1;
    int64_t lower[33], upper[33];
    for (int count = 1; count <= views; ++count) {
        if (lispect_call_middle(count,0,&lower[count]) ||
            lispect_call_middle(count,1,&upper[count])) return 1;
    }
    for (int i = 0; i < n; ++i) {
        float sorted[32];
        int count = 0;
        for (int j = 0; j < views; ++j) {
            float x = votes[j*n+i];
            if (isnan(x)) continue;
            if (!isfinite(x)) return 1;
            int k = count++;
            while (k && x < sorted[k-1]) {
                sorted[k] = sorted[k-1];
                --k;
            }
            sorted[k] = x;
        }
        if (!count) return 1;
        int lo = (int)lower[count], hi = (int)upper[count];
        out[i] = lo == hi ? sorted[lo] : (sorted[lo]+sorted[hi])*0.5f;
    }
    return 0;
}

// Accumulate subpixels in the row order of the reference bincount.
// Missing subpixels have no weights. Never read those uninitialized rows.
int resolve_surface(int w, int h, int faces, const int32_t *owner,
                    const float weights[][3], const uint8_t colors[][3][3],
                    double *alpha, uint8_t rgb[][3]) {
    for (int y = 0; y < h; ++y) {
        for (int x = 0; x < w; ++x) {
            int i = y*w+x, a = y*4*w+2*x, b = a+2*w;
            int64_t n;
            if (lispect_call_coverage_count(owner[a],owner[a+1],owner[b],owner[b+1],&n))
                return 1;
            alpha[i] = n*0.25;
            if (!colors || !n) continue;
            double total[3] = {0};
            for (int k = 0; k < 4; ++k) {
                int p = (k < 2 ? a : b)+(k&1), j = owner[p];
                if (j < 0) continue;
                if (j >= faces) return 1;
                const float *t = weights[p];
                for (int c = 0; c < 3; ++c) {
                    total[c] += (double)t[0]*colors[j][0][c]
                              + (double)t[1]*colors[j][1][c]
                              + (double)t[2]*colors[j][2][c];
                }
            }
            for (int c = 0; c < 3; ++c) {
                double value = nearbyint(total[c]/n);
                if (!(value >= 0 && value <= 255)) return 1;
                rgb[i][c] = (uint8_t)value;
            }
        }
    }
    return 0;
}

// Three registered binary elevations. Split on every transition so that
// one sample represents an entire cell, including narrow through-holes.
enum { HULL_N = 32, HULL_PIXELS = 4096 };
static int cuts(const double *mask, int n, uint8_t *horizontal, uint8_t *vertical) {
    for (int row = 0; row < n; ++row) {
        const double *p = mask + row*n;
        if (row && memcmp(p, p-n, n*sizeof(double))) vertical[n-row] = 1;
        for (int col = 0; col < n; ++col) {
            if (p[col] != 0 && p[col] != 1) return 0;
            if (col && p[col] != p[col-1]) horizontal[col] = 1;
        }
    }
    return 1;
}

// Reject diagonal contact along an edge or only at a vertex. The link of
// each boundary vertex must be a single loop.
static int regular(const uint8_t *p, const int stride[3]) {
    int sum = 0;
    for (int a = 0; a < 3; ++a) {
        int u = stride[(a+1)%3], v = stride[(a+2)%3];
        for (int i = 0; i < 2; ++i) {
            const uint8_t *q = p - i*stride[a];
            if (q[0] == q[-u-v] && q[-u] == q[-v] && q[0] != q[-u]) return 0;
            if (!a) sum += q[0]+q[-u]+q[-v]+q[-u-v];
        }
    }
    if (sum == 2 || sum == 6) {
        int d = stride[0]+stride[1]+stride[2];
        for (int i = 0; i < 4; ++i) {
            int k = i ? stride[i-1] : 0;
            if (p[-k] == (sum == 2) && p[k-d] == (sum == 2)) return 0;
        }
    }
    return 1;
}

int orthogonal_hull(int n, const double *front, const double *side, const double *top,
                    int (*points)[3], int (*faces)[4], int *counts) {
    if (n < 2 || n > HULL_PIXELS) return 0;
    uint8_t split[3][HULL_PIXELS+1] = {0};
    if (!cuts(front,n,split[0],split[2]) || !cuts(side,n,split[1],split[2]) ||
        !cuts(top,n,split[0],split[1])) return 0;
    int axis[3][HULL_N], size[3], stride[3] = {1};
    for (int a = 0; a < 3; ++a) {
        int m = 0;
        split[a][0] = split[a][n] = 1;
        for (int i = 0; i <= n; ++i) if (split[a][i]) {
            if (m == HULL_N-1) return 0;
            axis[a][m++] = i;
        }
        size[a] = m;
        if (a) stride[a] = stride[a-1]*(size[a-1]+1);
    }
    // Padding on both sides supplies the empty exterior.
    uint8_t solid[HULL_N*HULL_N*HULL_N];
    int ids[HULL_N*HULL_N*HULL_N];
    int length = stride[2]*(size[2]+1);
    memset(solid,0,length);
    memset(ids,0,length*sizeof(int));
    uint8_t observed[3][HULL_N][HULL_N] = {0};
    for (int z=1; z<size[2]; ++z) for (int y=1; y<size[1]; ++y)
        for (int x=1; x<size[0]; ++x) {
            int i=axis[0][x-1], j=axis[1][y-1], k=axis[2][z-1];
            int64_t hit;
            if (lispect_call_hull_cell(front[(n-1-k)*n+i],side[(n-1-k)*n+j],
                                       top[(n-1-j)*n+i],&hit)) return -1;
            if (hit) {
                solid[x+y*stride[1]+z*stride[2]]=1;
                observed[0][z][x]=observed[1][z][y]=observed[2][y][x]=1;
            }
        }
    // Incompatible views cannot be resolved by discarding a constraint.
    const double *views[3]={front,side,top};
    for (int a=0; a<3; ++a) {
        int h=a==2 ? 1 : 2, w=a==1 ? 1 : 0;
        for (int j=1; j<size[h]; ++j) for (int i=1; i<size[w]; ++i)
            if (observed[a][j][i] != views[a][(n-1-axis[h][j-1])*n+axis[w][i-1]])
                return 0;
    }
    int nv=0, nf=0;
    for (int z=1; z<=size[2]; ++z) for (int y=1; y<=size[1]; ++y)
        for (int x=1; x<=size[0]; ++x) {
            int index=x+y*stride[1]+z*stride[2];
            if (!regular(solid+index,stride)) return 0;
            for (int a=0; a<3; ++a) {
                int64_t normal;
                if (lispect_call_hull_wall(solid[index-stride[a]],solid[index],&normal)) return -1;
                if (!normal) continue;
                int u=(a+1)%3, v=(a+2)%3;
                for (int c=0; c<4; ++c) {
                    int pos[3]={x-1,y-1,z-1};
                    pos[u]+=c==1 || c==2;
                    pos[v]+=c>=2;
                    int *id=&ids[pos[0]+pos[1]*stride[1]+pos[2]*stride[2]];
                    if (!*id) {
                        for (int d=0; d<3; ++d) points[nv][d]=axis[d][pos[d]];
                        *id=++nv;
                    }
                    faces[nf][normal>0 ? c : 3-c]=*id-1;
                }
                ++nf;
            }
        }
    counts[0]=nv;
    counts[1]=nf;
    return nf>0;
}

// Preserve the original triangle fan for positions, UVs and visibility.
// Only smooth shading uses one unit vector per authored quad.
static void unit_vector(double v[3]) {
    double length = sqrt(v[0]*v[0] + v[1]*v[1] + v[2]*v[2]);
    if (length > 0) for (int k = 0; k < 3; ++k) v[k] /= length;
}

int quad_normals(int n, int count, const double (*points)[3], const int64_t (*faces)[4],
                 int64_t (*tri)[3], double (*normals)[3]) {
    int64_t opposite[2];
    for (int k = 0; k < 2; ++k)
        if (lispect_call_opposite_corner(k, &opposite[k])) return -1;
    for (int i = 0; i < count; ++i) {
        const int64_t *f = faces[i];
        int64_t ok;
        if (lispect_call_quad_indices(f[0], f[1], f[2], f[3], n, &ok)) return -1;
        if (!ok) return 1;
        double u[3], v[3];
        for (int k = 0; k < 3; ++k) {
            u[k] = points[f[opposite[0]]][k] - points[f[0]][k];
            v[k] = points[f[opposite[1]]][k] - points[f[1]][k];
        }
        double normal[3] = {u[1]*v[2]-u[2]*v[1], u[2]*v[0]-u[0]*v[2], u[0]*v[1]-u[1]*v[0]};
        unit_vector(normal);
        for (int j = 0; j < 4; ++j)
            for (int k = 0; k < 3; ++k)
                normals[f[j]][k] += normal[k];
        memcpy(tri[2*i], f, 3*sizeof(int64_t));
        tri[2*i+1][0] = f[0];
        tri[2*i+1][1] = f[2];
        tri[2*i+1][2] = f[3];
    }
    for (int i = 0; i < n; ++i) unit_vector(normals[i]);
    return 0;
}
