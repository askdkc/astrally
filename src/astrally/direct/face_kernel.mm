// One device and immutable pipelines for a single CLI batch. Every dispatch
// reads fresh pass data. There is no model, mask, score or render cache.
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstring>

static const char *source = R"msl(
#include <metal_stdlib>
using namespace metal;

struct Entry { uint id, bits; };
struct Params { uint width, height, lines, halfwidth[17]; };

kernel void visible(device const float2 *crypto [[buffer(0)]],
                    device const Entry *table [[buffer(1)]],
                    constant uint &size [[buffer(2)]],
                    device ushort *mask [[buffer(3)]],
                    device atomic_uint *invalid [[buffer(4)]],
                    uint i [[thread_position_in_grid]]) {
    float mass[15] = {};
    for (uint rank = 0; rank < 8; ++rank) {
        float2 pair = crypto[i * 8 + rank];
        if (pair.y == 0.0f) continue;
        uint id = as_type<uint>(pair.x);
        uint lo = 0, hi = size;
        while (lo < hi) {
            uint mid = (lo + hi) / 2;
            if (table[mid].id < id) lo = mid + 1;
            else hi = mid;
        }
        if (lo == size || table[lo].id != id || !isfinite(pair.y) ||
            pair.y < 0.0f || pair.y > 1.0f) {
            atomic_store_explicit(invalid, 1u, memory_order_relaxed);
            return;
        }
        for (uint bits = table[lo].bits; bits; bits &= bits - 1)
            mass[ctz(bits)] += pair.y;
    }
    uint result = 0;
    for (uint p = 0; p < 15; ++p) result |= uint(mass[p] >= 0.5f) << p;
    mask[i] = ushort(result);
}

kernel void boundary(device const ushort2 *masks [[buffer(0)]],
                     device ushort2 *edges [[buffer(1)]],
                     constant Params &p [[buffer(2)]],
                     uint i [[thread_position_in_grid]]) {
    const uint w = p.width, x = i % w, y = i / w;
    ushort2 value = masks[i];
    if (x && x+1<w && y && y+1<p.height) {
        ushort2 inside = masks[i-1] & masks[i+1] & masks[i-w] & masks[i+w];
        value &= ~inside | ushort2(p.lines);
    }
    edges[i] = value;
}

// One packed neighbourhood query covers all fifteen parts on both images.
// Keep exact integer counts through the reduction. Compute ratios on the host.
kernel void score(device const ushort2 *masks [[buffer(0)]],
                  device const ushort2 *edges [[buffer(1)]],
                  constant Params &p [[buffer(2)]],
                  device atomic_uint *counts [[buffer(3)]],
                  uint i [[thread_position_in_grid]],
                  uint lane [[thread_index_in_simdgroup]]) {
    uint2 pair = 0, edge = 0, found = 0;
    if (i < p.width * p.height) {
        pair = uint2(masks[i]);
        edge = uint2(edges[i]);
        found = edge & edge.yx;
        if (any(found != edge)) {
            int x = int(i % p.width), y = int(i / p.width);
            int radius = int(p.halfwidth[0]);
            for (int v = max(-radius,-y); v <= min(radius,int(p.height)-1-y); ++v) {
                int span = int(p.halfwidth[abs(v)]);
                int start = max(0,x-span), end = min(int(p.width)-1,x+span);
                uint row = uint(y+v)*p.width;
                for (int u=start; u<=end; ++u)
                    found |= edge & uint2(edges[row + uint(u)].yx);
                if (all(found == edge)) break;
            }
        }
    }
    uint flags[6] = {pair.x & pair.y, pair.x | pair.y, edge.x, edge.y, found.x, found.y};
    for (uint c=0; c<6; ++c) {
        uint bits = simd_or(flags[c]);
        while (bits) {
            uint bit = ctz(bits);
            uint total = simd_sum((flags[c] >> bit) & 1u);
            if (lane == 0) atomic_fetch_add_explicit(counts+6*bit+c,total,memory_order_relaxed);
            bits &= bits-1;
        }
    }
}
)msl";

namespace {
id<MTLDevice> device;
id<MTLCommandQueue> queue;
id<MTLComputePipelineState> visible, boundary, score;
struct Params { uint32_t width, height, lines, halfwidth[17]; };

id<MTLBuffer> buffer(size_t n, const void *src = nullptr) {
    if (n > device.maxBufferLength) return nil;
    if (src) return [device newBufferWithBytes:src length:n options:MTLResourceStorageModeShared];
    return [device newBufferWithLength:n options:MTLResourceStorageModeShared];
}

void run(id<MTLComputeCommandEncoder> enc, id<MTLComputePipelineState> pipeline, size_t n) {
    [enc setComputePipelineState:pipeline];
    [enc dispatchThreads:MTLSizeMake(n,1,1) threadsPerThreadgroup:MTLSizeMake(128,1,1)];
    [enc endEncoding];
}

bool complete(id<MTLCommandBuffer> cmd, double *ms) {
    [cmd commit];
    [cmd waitUntilCompleted];
    if (cmd.status != MTLCommandBufferStatusCompleted) return false;
    *ms = (cmd.GPUEndTime - cmd.GPUStartTime)*1000.0;
    return true;
}
}

extern "C" int face_init(char *message, size_t length) {
    @autoreleasepool {
        device = MTLCreateSystemDefaultDevice();
        queue = [device newCommandQueue];
        if (!queue) return 1;
        NSError *error = nil;
        MTLCompileOptions *options = [MTLCompileOptions new];
        if (@available(macOS 15.0, *)) options.mathMode = MTLMathModeSafe;
        else options.fastMathEnabled = NO;
        auto library = [device newLibraryWithSource:[NSString stringWithUTF8String:source]
                                            options:options error:&error];
        auto build = [&](NSString *name) {
            return [device newComputePipelineStateWithFunction:[library newFunctionWithName:name]
                                                         error:&error];
        };
        if (!library || !(visible=build(@"visible")) || !(boundary=build(@"boundary")) ||
            !(score=build(@"score"))) {
            snprintf(message,length,"%s",error.localizedDescription.UTF8String ?: "Metal build failed");
            return 2;
        }
        snprintf(message,length,"%s",device.name.UTF8String);
        return 0;
    }
}

extern "C" int face_coverage(const float *rgba, const float *crypto, const uint32_t *ids,
                             uint32_t size, uint32_t n, uint16_t *out, double *ms) {
    @autoreleasepool {
        if (!size || !n || n>12000000) return 1;
        for (uint32_t j=0;j<size;++j)
            if (ids[2*j+1] >= (1u<<15) || (j && ids[2*j-2]>=ids[2*j])) return 1;
        // Match the eight-element pairwise float32 reduction in the CPU verifier.
        for (uint32_t i=0;i<n;++i) {
            const float *v=crypto+i*16;
            float mass=((v[1]+v[3])+(v[5]+v[7]))+((v[9]+v[11])+(v[13]+v[15]));
            float alpha=rgba[i*4+3];
            if (!std::isfinite(alpha) || !std::isfinite(mass) ||
                std::abs(mass-alpha)>1e-5f+1e-5f*std::abs(alpha)) return 2;
        }
        auto raw=buffer(n*64,crypto), table=buffer(size_t(size)*8,ids);
        auto result=buffer(n*2), invalid=buffer(4);
        if (!raw || !table || !result || !invalid) return 3;
        memset(invalid.contents,0,4);
        auto cmd=[queue commandBuffer];
        auto enc=[cmd computeCommandEncoder];
        if (!enc) return 3;
        [enc setBuffer:raw offset:0 atIndex:0];
        [enc setBuffer:table offset:0 atIndex:1];
        [enc setBytes:&size length:sizeof(size) atIndex:2];
        [enc setBuffer:result offset:0 atIndex:3];
        [enc setBuffer:invalid offset:0 atIndex:4];
        run(enc,visible,n);
        if (!complete(cmd,ms)) return 3;
        if (*static_cast<uint32_t *>(invalid.contents)) return 4;
        memcpy(out,result.contents,n*2);
        return 0;
    }
}

extern "C" int face_scores(const uint16_t *images, uint32_t w, uint32_t h, uint32_t lines,
                           double radius, uint32_t *out, double *ms) {
    @autoreleasepool {
        if (!w || !h || size_t(w)*h>12000000 || !(radius>=2 && radius<=16)) return 1;
        Params params={w,h,lines,{}};
        for (int y=0; y<=int(radius); ++y)
            params.halfwidth[y]=int(std::sqrt(std::max(0.0,radius*radius-y*y)));
        size_t n=size_t(w)*h;
        for (size_t i=0;i<2*n;++i) if (images[i]&0x8000u) return 1;
        constexpr size_t bytes=15*6*sizeof(uint32_t);
        auto masks=buffer(n*4,images), edges=buffer(n*4), counts=buffer(bytes);
        if (!masks || !edges || !counts) return 3;
        memset(counts.contents,0,bytes);
        auto cmd=[queue commandBuffer];
        for (int pass=0;pass<2;++pass) {
            auto enc=[cmd computeCommandEncoder];
            if (!enc) return 3;
            [enc setBuffer:masks offset:0 atIndex:0];
            [enc setBuffer:edges offset:0 atIndex:1];
            [enc setBytes:&params length:sizeof(params) atIndex:2];
            if (pass) [enc setBuffer:counts offset:0 atIndex:3];
            run(enc,pass?score:boundary,pass?((n+127)/128)*128:n);
        }
        if (!complete(cmd,ms)) return 3;
        memcpy(out,counts.contents,bytes);
        return 0;
    }
}
