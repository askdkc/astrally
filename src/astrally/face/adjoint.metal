// Each SIMD group walks one ordered tile list. Do not diverge at an edge:
// lanes that have terminated contribute zero to the remaining reductions.
uint2 p = thread_position_in_grid.xy;
uint width = sizes[0], k = (p.y*width+p.x)*4;
uint tile = (p.y>>3)*((width+7)>>3)+(p.x>>3);
float4 finalColor = float4(image[k],image[k+1],image[k+2],image[k+3]);
float4 label = float4(truth[k],truth[k+1],truth[k+2],truth[k+3]);
float4 error = finalColor-label; error.xyz -= background[0]*error.w;
float4 derivative = float4(1,1,1,.25f)*error*(metal::rsqrt(error*error+.0001f)+2.f);
derivative.w -= background[0]*(derivative.x+derivative.y+derivative.z); float4 prefix=0;
if(label.a<0)prefix.a=1;
for(int i=ranges[tile];i<ranges[tile+1];i++){
    float T=1-prefix.a;
    if(!metal::simd_any(T>=.0001f)) break;
    uint j=9*order[i];
    float u=float(p.x)-ellipse[j],v=float(p.y)-ellipse[j+1];
    float px=ellipse[j+2]*u+ellipse[j+3]*v,py=ellipse[j+3]*u+ellipse[j+4]*v;
    float d=u*px+v*py;
    float alpha=ellipse[j+5]*metal::exp(-.5f*d);
    bool active=T>=.0001f && d<=12.25f && alpha>=.0001f;
    if(!metal::simd_any(active))continue;
    if(!active)alpha=0;
    float4 color=float4(ellipse[j+6],ellipse[j+7],ellipse[j+8],1);
    float da=metal::dot(derivative,T*color-(finalColor-prefix))*alpha/(1-alpha);
    float3 rgb=derivative.xyz*(T*alpha);
    prefix+=T*alpha*color;
    float g[9]={da*px,da*py,da*px*px,da*px*py,da*py*py,da,rgb.x,rgb.y,rgb.z};
    for(int c=0;c<9;c++){
        float s=metal::simd_sum(g[c]);
        if(metal::simd_is_first())metal::atomic_fetch_add_explicit(grad+j+c,s,metal::memory_order_relaxed);
    }
}
