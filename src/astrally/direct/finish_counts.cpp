// Lispect 0.7, finish_counts.lisp. Only flags is a production entry point.
// This numeric leaf has no calls to user functions, heap objects or GC roots.
// Supply only its integer primitives and use a private stack frame per call.
// tests/test_finish_counts.py checks the body against verified emit-c output.
#include <cstdint>
#include <cstring>

namespace {
struct V { int64_t n; };
constexpr V num(int64_t n) { return {n}; }
constexpr V p_gt(V a, V b) { return {a.n > b.n}; }
constexpr V p_ge(V a, V b) { return {a.n >= b.n}; }
constexpr V p_lt(V a, V b) { return {a.n < b.n}; }
constexpr V p_le(V a, V b) { return {a.n <= b.n}; }
constexpr V p_eq(V a, V b) { return {a.n == b.n}; }
constexpr V p_not(V a) { return {!a.n}; }
constexpr V p_bor(V a, V b) { return {a.n | b.n}; }
constexpr V p_band(V a, V b) { return {a.n & b.n}; }
constexpr V p_shr(V a, V b) { return {a.n >> (b.n & 63)}; }
constexpr V p_add(V a, V b) { return num(uint64_t(a.n) + uint64_t(b.n)); }
void clear(V *s, size_t n) { std::memset(s, 0, n * sizeof(V)); }

// BEGIN Lispect flags
inline V flags(const V *a) { V s[54]{};
s[1]=num(1);
if(s[1].n){
s[2]=num(1065353216);
s[3]=p_gt(a[0],s[2]);
s[1]=s[3];
}
if(s[1].n){
s[4]=num(2147483648);
s[5]=p_eq(a[0],s[4]);
s[6]=p_not(s[5]);
s[1]=s[6];
}
if(s[1].n){
s[7]=num(1);
s[8]=s[7];
}else{
s[9]=num(0);
s[8]=s[9];
}
s[10]=num(1);
if(s[10].n){
s[11]=num(1065353216);
s[12]=p_gt(a[1],s[11]);
s[10]=s[12];
}
if(s[10].n){
s[13]=num(2147483648);
s[14]=p_eq(a[1],s[13]);
s[15]=p_not(s[14]);
s[10]=s[15];
}
if(s[10].n){
s[16]=num(1);
s[17]=s[16];
}else{
s[18]=num(0);
s[17]=s[18];
}
s[19]=num(1);
if(s[19].n){
s[20]=num(1065353216);
s[21]=p_gt(a[2],s[20]);
s[19]=s[21];
}
if(s[19].n){
s[22]=num(2147483648);
s[23]=p_eq(a[2],s[22]);
s[24]=p_not(s[23]);
s[19]=s[24];
}
if(s[19].n){
s[25]=num(1);
s[26]=s[25];
}else{
s[27]=num(0);
s[26]=s[27];
}
s[28]=num(0);
s[29]=p_bor(s[17],s[26]);
s[30]=p_bor(s[8],s[29]);
s[31]=p_add(s[28],s[30]);
s[32]=num(0);
if(!s[32].n){
s[33]=num(15360);
s[34]=p_lt(a[3],s[33]);
s[32]=s[34];
}
if(!s[32].n){
s[35]=num(32768);
s[36]=p_ge(a[3],s[35]);
s[32]=s[36];
}
if(s[32].n){
s[37]=num(4294967296);
s[38]=s[37];
}else{
s[39]=num(0);
s[38]=s[39];
}
s[40]=p_add(s[31],s[38]);
s[0]=s[40];
clear(s+1,40);
s[41]=num(1);
if(s[41].n){
s[42]=num(4294967295);
s[43]=p_band(s[0],s[42]);
s[44]=num(1);
s[45]=p_le(s[43],s[44]);
s[41]=s[45];
}
if(s[41].n){
s[46]=num(0);
s[47]=num(32);
s[48]=p_shr(s[0],s[47]);
s[49]=p_le(s[46],s[48]);
s[41]=s[49];
}
if(s[41].n){
s[50]=num(32);
s[51]=p_shr(s[0],s[50]);
s[52]=num(1);
s[53]=p_le(s[51],s[52]);
s[41]=s[53];
}
if(!s[41].n)return num(-1);
return s[0];}
// END Lispect flags
}

// Read-only, native-endian RGBA32F and RGBA16F. memcpy permits unaligned views.
// Each flag adds at most one per pixel, so the low count cannot carry into
// the high count. Reserve UINT64_MAX for a failed Lispect postcondition.
extern "C" uint64_t astrally_finish_counts(const unsigned char *frame,
                                            const unsigned char *half,
                                            uint32_t pixels) noexcept {
    uint64_t total = 0;
    for (uint32_t i = 0; i < pixels; ++i) {
        uint32_t rgb[3];
        uint16_t alpha;
        std::memcpy(rgb, frame + size_t(i) * 16, sizeof(rgb));
        std::memcpy(&alpha, half + size_t(i) * 8 + 6, sizeof(alpha));
        const V args[] = {num(rgb[0]), num(rgb[1]), num(rgb[2]), num(alpha)};
        const V contribution = flags(args);
        if (contribution.n < 0) return UINT64_MAX;
        total += uint64_t(contribution.n);
    }
    return total;
}
