#define LP_LIBRARY
#include <depth_tiles.inc>
#include <mutex>

// Recover exact layer bounds from Lispect SIMD group occupancy. Only the
// boundary groups that could extend a box need individual CPU reads.
extern "C" int depth_bounds(int planes, int width, int height, const uint32_t *words,
                            int *bounds, double *ms) {
    @autoreleasepool {
        if (planes<1 || planes>256 || width<1 || width>65536 || height<1 || height>65536 ||
            !words || !bounds || !ms || uint64_t(planes)*width*height>67108864) return 1;
        try {
            static lp::Kernel kernel(lispect_program());
            static std::mutex lock;
            std::lock_guard guard(lock);
            int length=width*height, count=length*planes;
            auto result=kernel.dispatchShared({count},{{words,size_t(count)*4}},ms);
            auto totals=static_cast<const uint32_t*>(result.data);
            for (int k=0;k<planes;k++) {
                int *b=bounds+4*k;
                b[0]=width; b[1]=height; b[2]=b[3]=0;
            }
            for (size_t g=0;g<result.count;g++) {
                if (!totals[g]) continue;
                int pos=int(g*result.simdWidth), stop=std::min(count,pos+int(result.simdWidth));
                while(pos<stop) {
                    int k=pos/length, y=pos%length/width, x=pos%width;
                    int *b=bounds+4*k;
                    int end=std::min(stop,pos+width-x);
                    if (x<b[0] || x+end-pos>b[2] || y<b[1] || y>=b[3]) {
                        int first=pos,last=end;
                        while(first<end && !(words[first]&0x7fffffffu)) ++first;
                        if (first<end) {
                            while(!(words[last-1]&0x7fffffffu)) --last;
                            b[0]=std::min(b[0],x+first-pos); b[1]=std::min(b[1],y);
                            b[2]=std::max(b[2],x+last-pos); b[3]=std::max(b[3],y+1);
                        }
                    }
                    pos=end;
                }
            }
            return 0;
        } catch (const std::exception& ex) {
            fprintf(stderr,"Lispect depth scan: %s\n",ex.what());
            return 2;
        }
    }
}
