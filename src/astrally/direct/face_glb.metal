// Compiled with the same boundary and score kernels as the Cycles verifier.
struct Vertex { packed_float3 pos, normal; float2 uv; uint object; };
struct Material { float4 color; float roughness, specular; int textureIndex; uint mask; };
struct Camera { float4 right, up, toward; float4 center; float4 frame; };
struct Fragment {
    float4 position [[position]];
    float3 normal;
    float2 uv;
    uint object [[flat]];
};
struct Sample { float4 color [[color(0)]]; uint object [[color(1)]]; };

vertex Fragment projectGLB(const device Vertex *vertices [[buffer(0)]],
                           constant Camera &cam [[buffer(1)]], uint id [[vertex_id]]) {
    Vertex v = vertices[id];
    float3 d = float3(v.pos) - cam.center.xyz;
    float u = dot(cam.right.xyz,d)*cam.center.w + cam.frame.z;
    float t = cam.frame.w - dot(cam.up.xyz,d)*cam.center.w;
    float z = (4.9f-dot(cam.toward.xyz,d))/999.9f;
    return {float4(2*u/cam.frame.x-1, 1-2*t/cam.frame.y,z,1),
            float3(v.normal),v.uv,v.object};
}

fragment Sample shadeGLB(Fragment in [[stage_in]], bool front [[front_facing]],
                         constant Camera &cam [[buffer(1)]],
                         const device Material *materials [[buffer(2)]],
                         array<texture2d<float>,32> maps [[texture(0)]]) {
    const Material m = materials[in.object];
    constexpr sampler linearRepeat(filter::linear,mip_filter::linear,address::repeat);
    float3 pigment=m.color.rgb;
    if (m.textureIndex>=0) pigment*=maps[m.textureIndex].sample(linearRepeat,in.uv).rgb;
    float3 n=normalize(in.normal)*(front?1.f:-1.f);
    float3 v=cam.toward.xyz;
    // Fixed three-light studio, linear RGB. No painted reference is a shader input.
    float3 l=normalize(float3(-0.52f,-0.64f,0.76f));
    float3 h=normalize(l+v);
    float nl=saturate(dot(n,l)), nv=saturate(dot(n,v)), nh=saturate(dot(n,h));
    float a=max(0.035f,m.roughness*m.roughness);
    float denom=1.f+nh*nh*(a*a-1.f);
    float k=(1.f+a)*(1.f+a)*0.125f;
    float f0=0.04f*m.specular;
    float f=f0+(1.f-f0)*powr(1.f-saturate(dot(h,v)),5.f);
    float highlight=a*a*f*nl/(4.f*denom*denom*mix(k,1.f,nl)*mix(k,1.f,nv));
    float fill=saturate(dot(n,normalize(float3(0.85f,-0.7f,0.3f))));
    float rim=saturate(dot(n,normalize(float3(.2f,.8f,.7f))));
    float3 radiance=pigment*(.34f+.59f*nl+.27f*fill+.47f*rim)+highlight;
    return {float4(radiance,1),in.object};
}

// Four hardware samples on each half of a native pixel. Resolve membership
// after occlusion, retaining the actual winning object at all eight sites.
kernel void resolveGLB(texture2d_ms<float,access::read> color [[texture(0)]],
                       texture2d_ms<uint,access::read> id [[texture(1)]],
                       const device Material *materials [[buffer(0)]],
                       device uint2 *visibleSamples [[buffer(1)]],
                       device uchar4 *rgba [[buffer(2)]],
                       device uint *owners [[buffer(3)]],
                       uint i [[thread_position_in_grid]]) {
    uint width=color.get_width()/2;
    uint2 origin=uint2((i%width)*2,i/width);
    float4 sum=0;
    uint2 raw=0;
    uint sample[8];
    uint candidates=0,common=0x7fff;
    for(uint j=0;j<8;j++){
        uint2 at=origin+uint2(j/4,0);
        uint o=id.read(at,j%4).x;
        sample[j]=o;
        raw[j/4] |= o << (8*(j%4));
        sum+=color.read(at,j%4);
        uint m=materials[o].mask;
        candidates|=m;
        common&=m;
    }
    uint mode=sample[0],best=0;
    if(raw.x!=raw.y || raw.x!=mode*0x01010101u){
        for(uint j=0;j<8;j++){
            uint count=0;
            for(uint k=0;k<8;k++) count+=uint(sample[k]==sample[j]);
            if(count>best){best=count;mode=sample[j];}
        }
    }
    uint bits=common;
    for(uint b=candidates&~common;b;b&=b-1){
        uint bit=b & (0u-b),count=0;
        for(uint j=0;j<8;j++) count+=uint((materials[sample[j]].mask&bit)!=0);
        if(count>=4) bits|=bit;
    }
    owners[i]=bits|(mode<<16);
    visibleSamples[i]=raw;
    float3 c=sum.rgb/max(1.f,sum.a);
    float3 encoded=select(1.055f*powr(c,float3(1.f/2.4f))-.055f,12.92f*c,c<=.0031308f);
    rgba[i]=uchar4(round(saturate(float4(encoded,sum.a/8.f))*255));
}

kernel void partsGLB(device const uint *owner [[buffer(0)]],
                     device const ushort *ref [[buffer(1)]],
                     device ushort2 *masks [[buffer(2)]],
                     constant Camera &cam [[buffer(3)]],
                     device ushort *lines [[buffer(4)]],
                     constant uint &jawStart [[buffer(5)]],
                     uint i [[thread_position_in_grid]]){
    uint w=uint(cam.frame.x),h=uint(cam.frame.y),x=i%w,y=i/w;
    uint o=owner[i],m=o&0xffff;
    if(x && y && (m&4096u)){
        uint a=owner[i-1], b=owner[i-w];
        if(((a&4096u) && ((a^o)>>16)) || ((b&4096u) && ((b^o)>>16))) m|=8192u;
    }
    // The new registration selects the visible face, including face/ear seams.
    // Only legacy geometry uses the outer head contour and camera origin.
    bool legacy=jawStart==0xffffffffu;
    uint region=legacy ? 16384u : 2048u;
    if((m&2048u) && (legacy ? float(y)>=cam.frame.w : y>=jawStart) &&
       (!x || x+1==w || !y || y+1==h ||
       !(owner[i-1]&owner[i+1]&owner[i-w]&owner[i+w]&region))) m|=1024u;
    masks[i]=ushort2(ref[i],m);
    lines[i]=ushort(m&0x2400u);
}

kernel void inspectGLB(device const uchar4 *rgba [[buffer(0)]],
                       device const uchar4 *art [[buffer(1)]],
                       device const ushort2 *edges [[buffer(2)]],
                       device const ushort2 *masks [[buffer(3)]],
                       device uchar4 *overlay [[buffer(4)]],
                       device atomic_uint *stats [[buffer(5)]],
                       uint i [[thread_position_in_grid]],
                       uint lane [[thread_index_in_simdgroup]]){
    uchar4 pixel=rgba[i];
    ushort2 edge=edges[i];
    uchar3 c=pixel.rgb/2;
    if(edge.x) c=uchar3(255,108,82);
    if(edge.y) c=uchar3(64,185,255);
    if(edge.x && edge.y) c=uchar3(255);
    overlay[i]=uchar4(c,255);
    uint different=simd_sum(uint(any(pixel!=art[i])));
    uint l=uint(dot(float3(pixel.rgb),float3(.299f,.587f,.114f))+.5f);
    uint lo=simd_min(masks[i].y?l:255u),hi=simd_max(masks[i].y?l:0u);
    if(!lane){
        atomic_fetch_add_explicit(stats,different,memory_order_relaxed);
        atomic_fetch_min_explicit(stats+1,lo,memory_order_relaxed);
        atomic_fetch_max_explicit(stats+2,hi,memory_order_relaxed);
    }
}
