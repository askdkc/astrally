// MLX supplies the device buffers and dispatches one thread per output pixel.
uint2 p = thread_position_in_grid.xy;
uint width = sizes[0];
uint tile = (p.y >> 3) * ((width + 7) >> 3) + (p.x >> 3);
float4 acc = 0;
for (int i = ranges[tile]; i < ranges[tile + 1]; ++i) {
    uint j = order[i] * 9;
    float u = float(p.x) - ellipse[j], v = float(p.y) - ellipse[j + 1];
    float xx = ellipse[j + 2], xy = ellipse[j + 3], yy = ellipse[j + 4];
    float d = u * (xx*u + xy*v) + v * (xy*u + yy*v);
    if (d > 12.25f) continue;
    float alpha = ellipse[j + 5] * metal::exp(-0.5f*d);
    if (alpha < 0.0001f) continue;
    acc += (1.0f - acc.w) * alpha * float4(ellipse[j+6],ellipse[j+7],ellipse[j+8],1);
    if (1.0f - acc.w < 0.0001f) break;
}
uint k = (p.y*width + p.x)*4;
output[k] = acc.x;
output[k+1] = acc.y;
output[k+2] = acc.z;
output[k+3] = acc.w;
