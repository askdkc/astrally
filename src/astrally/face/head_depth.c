// Orthographic z-buffer. Return the dominant vertex of the nearest triangle.
// Material boundaries can run through a shared mesh, so also return face ownership.
#include <math.h>
#include <stdint.h>

void raster(int w, int h, int n, const int32_t *tri, const float *p,
            float *depth, int32_t *vertex, int32_t *face) {
    for (int k = 0; k < n; ++k) {
        int a = tri[3*k], b = tri[3*k+1], c = tri[3*k+2];
        const float *A = p+3*a, *B = p+3*b, *C = p+3*c;
        float bx = B[0]-A[0], by = B[1]-A[1], cx = C[0]-A[0], cy = C[1]-A[1];
        float det = bx*cy-by*cx;
        if (fabsf(det) < 1e-8f) continue;
        int x0 = fmaxf(0,ceilf(fminf(A[0],fminf(B[0],C[0]))));
        int x1 = fminf(w-1,floorf(fmaxf(A[0],fmaxf(B[0],C[0]))));
        int y0 = fmaxf(0,ceilf(fminf(A[1],fminf(B[1],C[1]))));
        int y1 = fminf(h-1,floorf(fmaxf(A[1],fmaxf(B[1],C[1]))));
        for (int y=y0;y<=y1;y++) for (int x=x0;x<=x1;x++) {
            float dx=x-A[0], dy=y-A[1];
            float v=(dx*cy-dy*cx)/det, t=(bx*dy-by*dx)/det, u=1-v-t;
            if (u < -1e-6f || v < -1e-6f || t < -1e-6f) continue;
            float z=u*A[2]+v*B[2]+t*C[2];
            int i=y*w+x;
            if (z <= depth[i]) continue;
            depth[i]=z;
            if (face) face[i]=k/2;
            vertex[i]=(u>=v && u>=t) ? a : (v>=t ? b : c);
        }
    }
}
