#define LP_LIBRARY
#include <edge_min.inc>
#include <mutex>
#include <arm_neon.h>

namespace {
struct Box { uint32_t first, last; };
static_assert(sizeof(Box)==8);

// Parallel CPU path for small jobs: use the same exact rectangles
// and input preparation, distributing independent query tiles across cores.
void cpuMin(const uint32_t *points, int n, const Box *boxes, int runs, int64_t *out) {
    dispatch_apply((n+255)/256, DISPATCH_APPLY_AUTO, ^(size_t tile) {
        int start=int(tile)*256, end=std::min(start+256,n);
        int32_t best[256];
        std::fill_n(best,end-start,INT32_MAX);
        for (int k=0;k<runs;++k) {
            int l=boxes[k].first&65535, t=boxes[k].first>>16;
            int r=boxes[k].last&65535, b=boxes[k].last>>16;
            for (int i=start;i<end;++i) {
                int x=points[i]&65535, y=points[i]>>16;
                int dx=x-std::clamp(x,l,r), dy=y-std::clamp(y,t,b);
                best[i-start]=std::min(best[i-start],dx*dx+dy*dy);
            }
        }
        std::copy_n(best,end-start,out+start);
    });
}

// Merge identical horizontal runs only on consecutive rows. Every site
// inside every rectangle is a real hit, including isolated one-pixel holes.
bool compress(const uint8_t *mask, int w, int h, std::vector<Box>& boxes) {
    std::vector<int> at(w,-1);
    for (int y=0; y<h; ++y) {
        auto row=mask+size_t(y)*w;
        for (int x=0; x<w;) {
            // NumPy bool views can contain any nonzero byte.
            while (x+64<=w) {
                auto a=vld1q_u8_x4(row+x);
                auto lo=vorrq_u8(a.val[0],a.val[1]), hi=vorrq_u8(a.val[2],a.val[3]);
                if (vmaxvq_u8(vorrq_u8(lo,hi))) break;
                x+=64;
            }
            while (x<w && !row[x]) ++x;
            if (x==w) break;
            int start=x++;
            while (x<w && row[x]) ++x;
            uint32_t last=(y<<16)|(x-1);
            int index=at[start];
            if (index>=0 && boxes[index].last+65536==last)
                boxes[index].last=last;
            else {
                if (boxes.size()==4096) return false;
                at[start]=int(boxes.size());
                boxes.push_back({uint32_t((y<<16)|start),last});
            }
        }
    }
    return !boxes.empty();
}
}

extern "C" int edge_distances(int w, int h, const uint8_t *mask, int n,
                              const int64_t *indices, int64_t *out, int mode, double *gpuMs) {
    @autoreleasepool {
        try {
            if (w<1 || h<1 || w>32767 || h>32767 || n<1 || n>w*h || n>4194304
                || !indices || !out || !mask) return 1;
            std::vector<Box> boxes;
            if (!compress(mask,w,h,boxes)) return 1;
            int runs=int(boxes.size());
            if (int64_t(runs)*n>268435456) return 1;
            // Lispect buffers share the grid extent. Pad the shorter input
            // and return only the requested prefix of the output.
            int count=std::max(n,runs);
            std::vector<uint32_t> points(count);
            for (int i=0;i<n;++i) {
                if (indices[i]<0 || indices[i]>=w*h) return 1;
                int p=int(indices[i]);
                points[i]=(p/w<<16)|(p%w);
            }
            // The fixed cost of submission dominates small reductions.
            if (mode==1 || (mode==2 && int64_t(runs)*n <= 16000000)) {
                cpuMin(points.data(),n,boxes.data(),runs,out);
                return 0;
            }
            boxes.resize(count);
            static lp::Kernel kernel(lispect_program());
            static std::mutex lock;
            std::lock_guard guard(lock);
            auto view=kernel.dispatchShared({count,runs},
                {{points.data(),points.size()*4},{boxes.data(),boxes.size()*8}},gpuMs);
            auto values=static_cast<const int32_t*>(view.data);
            std::copy_n(values,n,out);
            return 0;
        } catch (const std::exception& ex) {
            fprintf(stderr,"Lispect Metal: %s\n",ex.what());
            return 2;
        }
    }
}
