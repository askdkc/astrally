// Appended to Lispect's checked C translation. The host owns array bounds,
// row iteration and buffer layout. All filter and coverage arithmetic is Lispect.
#define CHECK(expression) do { if ((expression) != 0) return 1; } while (0)
#define TAPS(v) (v)[0],(v)[1],(v)[2],(v)[3],(v)[4],(v)[5],(v)[6],(v)[7]

int crop_spans(int w, int h, int samples, size_t n, const int64_t *rows,
               const int64_t *spans, int32_t *out) {
    for (size_t i = 0; i < n; i++) {
        int64_t y = rows[i], a = spans[2*i], b = spans[2*i+1];
        if (y < 0 || y >= h || a < 0 || b < a || b > ((int64_t)w << 20)) return 1;
        for (int x = a >> 20; x < (b+1048575) >> 20; x++) {
            int64_t weight;
            CHECK(lispect_call_covered(a,b,x,&weight));
            int32_t *pixel = &out[y*w+x];
            if (*pixel + weight > (int64_t)samples*1048576) return 1;
            *pixel += (int32_t)weight;
        }
    }
    return 0;
}

int crop_resample(int sw, int sh, int channels, int w, int h,
                  const int32_t *src, const int64_t *m, const int32_t *lut, int32_t *out) {
    for (int j=0; j<h; j++) for (int i=0; i<w; i++) {
        int64_t u,v,x[8],y[8];
        CHECK(lispect_call_sample_axis(i,j,m[0],m[1],m[2],&u));
        CHECK(lispect_call_sample_axis(i,j,m[3],m[4],m[5],&v));
        const int32_t *wx = lut + 8*(u & 4095), *wy = lut + 8*(v & 4095);
        for (int k=0;k<8;k++) {
            CHECK(lispect_call_tap_index(u,k,sw,&x[k]));
            CHECK(lispect_call_tap_index(v,k,sh,&y[k]));
            y[k] *= sw;
        }
        for (int c=0;c<channels;c++) {
            int64_t col[8], value, bounded;
            for (int r=0;r<8;r++) {
                int64_t p[8];
                for (int k=0;k<8;k++) p[k] = src[(y[r]+x[k])*channels+c];
                CHECK(lispect_call_filter_eight(TAPS(p),TAPS(wx),&col[r]));
            }
            CHECK(lispect_call_filter_eight(TAPS(col),TAPS(wy),&value));
            CHECK(lispect_call_limited(value,src[(y[3]+x[3])*channels+c],
                src[(y[3]+x[4])*channels+c],src[(y[4]+x[3])*channels+c],
                src[(y[4]+x[4])*channels+c],&bounded));
            *out++ = (int32_t)bounded;
        }
    }
    return 0;
}

int crop_over(size_t n, const int32_t *fg, const int32_t *alpha,
              const int32_t *bg, int32_t *out) {
    for (size_t i=0;i<n;i++) for(int c=0;c<3;c++) {
        int64_t value;
        CHECK(lispect_call_composite(*fg++,alpha[i],*bg++,&value));
        *out++ = (int32_t)value;
    }
    return 0;
}
