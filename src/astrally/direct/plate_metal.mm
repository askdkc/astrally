// One command per plate. Lispect emits lp_main, the binary16 range/alpha guard.
// Lookups run concurrently with validation; invalid output is never returned.
#define LP_LIBRARY
#include <sdr_guard.inc>
#include <mutex>

namespace {
constexpr size_t limit = 67108864;
constexpr size_t entries = 15361;
const char *source = R"MSL(
kernel void convert_sdr(device const ushort4 *in [[buffer(0)]],
                        device ushort4 *out [[buffer(1)]],
                        device const ushort *lut [[buffer(2)]],
                        uint i [[thread_position_in_grid]]) {
    // Mask the sign of negative zero. Clamp even invalid input before the guard returns.
    ushort4 p=min(in[i]&ushort4(32767),ushort4(15360));
    out[i]=ushort4(lut[p.x],lut[p.y],lut[p.z],lut[15361+p.w]);
}

kernel void convert_rgb8(device const ushort4 *in [[buffer(0)]],
                         device uchar4 *out [[buffer(1)]],
                         device const uchar *lut [[buffer(2)]],
                         uint i [[thread_position_in_grid]]) {
    ushort3 p=min(in[i].xyz&ushort3(32767),ushort3(15360));
    out[i]=uchar4(lut[p.x],lut[p.y],lut[p.z],255);
}

kernel void silhouette(device const uchar4 *rgba [[buffer(0)]],
                       device uchar *edge [[buffer(1)]],
                       constant int3& shape [[buffer(2)]],
                       uint i [[thread_position_in_grid]]) {
    int x=int(i)%shape.x + shape.z;
    int y=int(i)/shape.x - 10;
    int shifted = x>=0 && x<shape.x && y>=0 ? int(rgba[y*shape.x+x].w) : 0;
    edge[i]=uchar(max(0,int(rgba[i].w)-shifted));
}

inline int reflect101(int x,int n) {
    return x<0 ? -x : x>=n ? 2*n-2-x : x;
}

// Q8 symmetric Gaussian. Keep all 16 fractional bits until both axes are complete.
kernel void blur_x(device const uchar *edge [[buffer(0)]],
                   device ushort *tmp [[buffer(1)]],
                   constant int3& shape [[buffer(2)]],
                   constant ushort *weight [[buffer(3)]],
                   uint i [[thread_position_in_grid]]) {
    int x=int(i)%shape.x;
    int base=int(i)-x;
    uint sum=0;
    for(int j=-14;j<=14;j++)
        sum+=uint(weight[j+14])*edge[base+reflect101(x+j,shape.x)];
    tmp[i]=ushort(sum);
}

kernel void rim(device uchar4 *rgba [[buffer(0)]],
                device const ushort *tmp [[buffer(1)]],
                constant int3& shape [[buffer(2)]],
                constant ushort *weight [[buffer(3)]],
                device const uchar *mul [[buffer(4)]],
                uint i [[thread_position_in_grid]]) {
    uchar4 p=rgba[i];
    if(!p.w) return;
    int y=int(i)/shape.x;
    int x=int(i)-y*shape.x;
    uint sum=32768;
    for(int j=-14;j<=14;j++)
        sum+=uint(weight[j+14])*tmp[reflect101(y+j,shape.y)*shape.x+x];
    uint a=mul[uint(p.w)*256+(sum>>16)];
    if(!a) return;
    uchar3 tint=uchar3(255,217,147);
    for(uint c=0;c<3;c++)
        p[c]+=mul[65536+uint(max(p[c],tint[c])-p[c])*256+a];
    rgba[i]=p;
}
)MSL";

struct Pipeline {
    lp::Program guard = lispect_program();
    id<MTLDevice> device = MTLCreateSystemDefaultDevice();
    id<MTLCommandQueue> queue;
    id<MTLComputePipelineState> validate, convert, convert8, edge, horizontal, light;
    id<MTLBuffer> input, result, table, sums, mask, temp, gains;
    std::mutex mutex;

    Pipeline() {
        if (!device) throw std::runtime_error("No Metal device");
        queue=[device newCommandQueue];
        NSString *code=[NSString stringWithFormat:@"%s\n%s",guard.source,source];
        NSError *error=nil;
        auto lib=[device newLibraryWithSource:code options:nil error:&error];
        if (!lib || !queue) throw std::runtime_error(lp::reason(error));
        auto build=[&](NSString *name) {
            auto fn=[lib newFunctionWithName:name];
            if (!fn) throw std::runtime_error("Missing Metal function");
            auto state=[device newComputePipelineStateWithFunction:fn error:&error];
            if (!state || state.maxTotalThreadsPerThreadgroup<256)
                throw std::runtime_error(lp::reason(error));
            return state;
        };
        validate=build(@"lp_main"); convert=build(@"convert_sdr");
        convert8=build(@"convert_rgb8");
        edge=build(@"silhouette"); horizontal=build(@"blur_x"); light=build(@"rim");
        if (!validate.threadExecutionWidth || validate.threadExecutionWidth>=256 ||
            256%validate.threadExecutionWidth) throw std::runtime_error("Unknown SIMD width");
    }
    void reserve(id<MTLBuffer> __strong &buffer,size_t bytes) {
        if (buffer.length>=bytes) return;
        buffer=[device newBufferWithLength:bytes options:MTLResourceStorageModeShared];
        if (!buffer) throw std::runtime_error("Metal allocation failed");
    }
    id<MTLComputeCommandEncoder> begin(id<MTLCommandBuffer> cmd,id<MTLComputePipelineState> fn,
                                      id<MTLBuffer> a,id<MTLBuffer> b) {
        auto enc=[cmd computeCommandEncoder];
        if (!enc) throw std::runtime_error("No Metal encoder");
        [enc setComputePipelineState:fn];
        [enc setBuffer:a offset:0 atIndex:0];
        [enc setBuffer:b offset:0 atIndex:1];
        return enc;
    }
    static void end(id<MTLComputeCommandEncoder> enc,size_t n) {
        [enc dispatchThreads:MTLSizeMake(n,1,1) threadsPerThreadgroup:MTLSizeMake(256,1,1)];
        [enc endEncoding];
    }
    static void finish(id<MTLCommandBuffer> cmd,double *ms) {
        [cmd commit]; [cmd waitUntilCompleted];
        if (cmd.status!=MTLCommandBufferStatusCompleted) throw std::runtime_error(lp::reason(cmd.error));
        *ms=(cmd.GPUEndTime-cmd.GPUStartTime)*1000;
    }
    int pack(size_t n,const void *pixels,int opaque,const void *lut,void *out,double *ms,
             bool rgb8=false) {
        std::lock_guard lock(mutex);
        if (!n || n>limit || !pixels || !lut || !out || !ms) return 1;
        guard.validate({int(n),opaque});
        size_t width=validate.threadExecutionWidth, groups=(n+width-1)/width;
        const size_t dstBytes=n*(rgb8 ? 4 : 8), lutBytes=entries*(rgb8 ? 1 : 4);
        reserve(input,n*8); reserve(result,dstBytes); reserve(table,lutBytes); reserve(sums,groups*4);
        memcpy(input.contents,pixels,n*8); memcpy(table.contents,lut,lutBytes);
        auto cmd=[queue commandBuffer];
        auto enc=[cmd computeCommandEncoder];
        if (!enc) return 1;
        int params[]={int(n),opaque,int(n)};
        [enc setComputePipelineState:validate];
        [enc setBytes:params length:sizeof(params) atIndex:0];
        [enc setBuffer:sums offset:0 atIndex:1];
        [enc setBuffer:input offset:0 atIndex:2];
        [enc dispatchThreadgroups:MTLSizeMake((n+255)/256,1,1)
            threadsPerThreadgroup:MTLSizeMake(256,1,1)];
        [enc endEncoding];
        enc=begin(cmd,rgb8 ? convert8 : convert,input,result);
        [enc setBuffer:table offset:0 atIndex:2];
        end(enc,n);
        finish(cmd,ms);
        uint32_t flags=0;
        for (size_t i=0;i<groups;i++) flags|=static_cast<uint32_t*>(sums.contents)[i];
        if (flags) return flags&255 ? 2 : 3;
        memcpy(out,result.contents,dstBytes);
        return 0;
    }
    int shade(int w,int h,int dx,void *rgba,const uint16_t *weights,const void *lut,double *ms) {
        if(w<15 || h<15 || size_t(w)*h>limit || dx < -w || dx>w ||
           !rgba || !weights || !lut || !ms) return 1;
        unsigned total=0;
        for(int j=0;j<29;j++) total+=weights[j];
        if(total!=256) return 1;
        std::lock_guard lock(mutex);
        size_t n=size_t(w)*h;
        reserve(input,n*4); reserve(mask,n); reserve(temp,n*2); reserve(gains,131072);
        memcpy(input.contents,rgba,n*4); memcpy(gains.contents,lut,131072);
        int shape[]={w,h,dx,0};
        auto cmd=[queue commandBuffer];
        auto enc=begin(cmd,edge,input,mask);
        [enc setBytes:shape length:sizeof(shape) atIndex:2];
        end(enc,n);
        enc=begin(cmd,horizontal,mask,temp);
        [enc setBytes:shape length:sizeof(shape) atIndex:2];
        [enc setBytes:weights length:58 atIndex:3];
        end(enc,n);
        enc=begin(cmd,light,input,temp);
        [enc setBytes:shape length:sizeof(shape) atIndex:2];
        [enc setBytes:weights length:58 atIndex:3];
        [enc setBuffer:gains offset:0 atIndex:4];
        end(enc,n);
        finish(cmd,ms);
        memcpy(rgba,input.contents,n*4);
        return 0;
    }
};

Pipeline& cached() { static Pipeline pipeline; return pipeline; }
}

extern "C" int metal_display(size_t n,const void *src,int opaque,const void *lut,void *out,double *ms) {
    @autoreleasepool {
        try {return cached().pack(n,src,opaque,lut,out,ms);}
        catch (const std::exception& e) {fprintf(stderr,"%s\n",e.what());return 1;}
    }
}
extern "C" int metal_rgb8(size_t n,const void *src,const void *lut,void *out,double *ms) {
    @autoreleasepool {
        try {return cached().pack(n,src,1,lut,out,ms,true);}
        catch (const std::exception& e) {fprintf(stderr,"%s\n",e.what());return 1;}
    }
}
extern "C" int metal_rim(int w,int h,int dx,void *rgba,const uint16_t *weights,const void *lut,double *ms) {
    @autoreleasepool {
        try {return cached().shade(w,h,dx,rgba,weights,lut,ms);}
        catch (const std::exception& e) {fprintf(stderr,"%s\n",e.what());return 1;}
    }
}
