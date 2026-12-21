// CPU reference rasterizer. P maps world points to pixel-centre homogeneous
// coordinates. Each covariance is B B^T with all nine factors trainable.
#include <algorithm>
#include <array>
#include <cmath>
#include <vector>

namespace {
using V = std::array<float, 3>;
using Pixel = std::array<float, 4>;
struct Gaussian {
    V xyz, B[3];
    float logit;
    V rgb, sh[3];
};
static_assert(sizeof(Gaussian) == 25*sizeof(float));

float dot(V a, V b) { return a[0]*b[0]+a[1]*b[1]+a[2]*b[2]; }
struct Projection {
    int index, l, r, t, b;
    float u, v, z, xx, xy, yy, opacity;
    V J[2], A[2], dir;
    Pixel color;
};

bool project(const Gaussian &g, const float *p, const float *centre, int w, int h, Projection &s) {
    float a[3];
    for (int i=0;i<3;i++) {
        a[i]=p[4*i+3];
        for(int j=0;j<3;j++) a[i]+=p[4*i+j]*g.xyz[j];
    }
    if (a[2]<.01f) return false;
    s.z=a[2]; s.u=a[0]/s.z; s.v=a[1]/s.z;
    for(int i=0;i<2;i++) for(int j=0;j<3;j++) {
        s.J[i][j]=(p[4*i+j]-(a[i]/s.z)*p[8+j])/s.z;
        s.A[i][j]=0;
    }
    for(int i=0;i<2;i++) for(int k=0;k<3;k++)
        for(int j=0;j<3;j++) s.A[i][k]+=s.J[i][j]*g.B[j][k];
    float xx=dot(s.A[0],s.A[0])+.25f, xy=dot(s.A[0],s.A[1]), yy=dot(s.A[1],s.A[1])+.25f;
    float det=xx*yy-xy*xy;
    if(!(det>0)) return false;
    s.xx=yy/det; s.yy=xx/det; s.xy=-xy/det;
    float rx=3.5f*std::sqrt(xx), ry=3.5f*std::sqrt(yy);
    if(s.u+rx<0 || s.v+ry<0 || s.u-rx>=w || s.v-ry>=h) return false;
    s.l=int(std::max(0.f,s.u-rx)); s.t=int(std::max(0.f,s.v-ry));
    s.r=int(std::min(float(w),s.u+rx+1)); s.b=int(std::min(float(h),s.v+ry+1));
    s.opacity=1.f/(1.f+std::exp(-g.logit));
    for(int i=0;i<3;i++) s.dir[i]=g.xyz[i]-centre[i];
    float len=std::sqrt(dot(s.dir,s.dir));
    for(float &v:s.dir) v/=len;
    for(int i=0;i<3;i++) s.color[i]=g.rgb[i]+dot(g.sh[i],s.dir);
    s.color[3]=1;
    return true;
}

// Differentiate A = J B, including the dependence of the perspective Jacobian
// on the mean, and the first-order angular appearance on viewing direction.
void back(const Gaussian &g, const Projection &s, const float *p, const float *centre,
          float du, float dv, float xx, float xy, float yy, Gaussian &grad) {
    V dJ[2]={};
    for(int k=0;k<3;k++) {
        float dx=xx*s.A[0][k]+xy*s.A[1][k], dy=xy*s.A[0][k]+yy*s.A[1][k];
        for(int j=0;j<3;j++) {
            grad.B[j][k]=s.J[0][j]*dx+s.J[1][j]*dy;
            dJ[0][j]+=dx*g.B[j][k]; dJ[1][j]+=dy*g.B[j][k];
        }
    }
    float dz=-(dot(dJ[0],s.J[0])+dot(dJ[1],s.J[1]))/s.z;
    V dd={},ray;
    for(int j=0;j<3;j++) {
        du-=dJ[0][j]*p[8+j]/s.z; dv-=dJ[1][j]*p[8+j]/s.z;
        ray[j]=g.xyz[j]-centre[j];
        for(int k=0;k<3;k++) {
            grad.sh[j][k]=grad.rgb[j]*s.dir[k];
            dd[k]+=grad.rgb[j]*g.sh[j][k];
        }
    }
    for(int j=0;j<3;j++)
        grad.xyz[j]=du*s.J[0][j]+dv*s.J[1][j]+dz*p[8+j]+
            (dd[j]-s.dir[j]*dot(dd,s.dir))/std::sqrt(dot(ray,ray));
}
}

extern "C" double raster(int n, int w, int h, const Gaussian *model, const float *camera,
                         const Pixel *truth, Pixel *image, Gaussian *grad, float *activity) {
    std::vector<Projection> sorted;
    sorted.reserve(n);
    for(int i=0;i<n;i++) {
        Projection s{};
        if(project(model[i],camera,camera+12,w,h,s)) {
            s.index=i; sorted.push_back(s);
        }
    }
    std::sort(sorted.begin(),sorted.end(),[](const Projection &a,const Projection &b){
        return a.z!=b.z?a.z<b.z:a.index<b.index;
    });
    std::vector<Pixel> deriv(w*h), prefix(w*h);
    double loss=0;
    for(int pass=0;pass<(truth?2:1);pass++) {
        for(const Projection &s:sorted) {
            float gu=0,gv=0,gxx=0,gxy=0,gyy=0;
            int i=s.index;
            for(int y=s.t;y<s.b;y++) for(int x=s.l;x<s.r;x++) {
                int j=y*w+x;
                Pixel &acc=pass?prefix[j]:image[j];
                float T=1-acc[3];
                if(T<.0001f) continue;
                float u=x-s.u,v=y-s.v, px=s.xx*u+s.xy*v,py=s.xy*u+s.yy*v;
                float d=u*px+v*py;
                if(d>12.25f) continue;
                float a=s.opacity*std::exp(-.5f*d);
                if(a<.0001f) continue;
                if(pass) {
                    // (T*c - remaining)/(1-alpha) is the derivative of the
                    // composited pixel with respect to this splat's alpha.
                    float da=0;
                    for(int k=0;k<4;k++)
                        da+=deriv[j][k]*(T*s.color[k]-(image[j][k]-acc[k]));
                    da*=a/(1-a);
                    for(int k=0;k<3;k++) grad[i].rgb[k]+=deriv[j][k]*a*T;
                    grad[i].logit+=da*(1-s.opacity);
                    gu+=da*px; gv+=da*py;
                    gxx+=da*px*px; gxy+=da*px*py; gyy+=da*py*py;
                }
                for(int k=0;k<4;k++) acc[k]+=T*a*s.color[k];
            }
            if(pass) {
                activity[i]=std::hypot(gu,gv);
                back(model[i],s,camera,camera+12,gu,gv,gxx,gxy,gyy,grad[i]);
            }
        }
        if(!pass && truth) for(int j=0;j<w*h;j++) for(int k=0;k<4;k++) {
            if(truth[j][3]<0) continue; // No observation behind a known occluder.
            float e=image[j][k]-truth[j][k];
            float robust=std::sqrt(e*e+.0001f);
            float weight=k==3?.25f:1.f;
            loss+=weight*(robust-.01f+e*e);
            deriv[j][k]=weight*e*(1/robust+2);
        }
    }
    return loss;
}

extern "C" void step(int n, float *model, const float *grad, float *m, float *v,
                     const float *rates, float correction) {
    for(int i=0;i<n*25;i++) {
        const int k=i%25;
        float g=grad[i];
        m[i]=.9f*m[i]+.1f*g;
        v[i]=.999f*v[i]+.001f*g*g;
        model[i]-=rates[k]*correction*m[i]/(std::sqrt(v[i])+1e-8f);
        if (k>=3 && k<12) model[i]=std::clamp(model[i],-.025f,.025f);
        if (k==12) model[i]=std::clamp(model[i],-9.f,6.f);
        if (k>=13 && k<16) model[i]=std::clamp(model[i],0.f,1.f);
        if (k>=16) model[i]=std::clamp(model[i],-.25f,.25f);
    }
}

// Build compact, front-to-back 8x8 tile lists for the Metal compositing pass.
// Identical projection and tie-breaking to the CPU reference above.
extern "C" int tile_lists(int n,int w,int h,const Gaussian *model,const float *camera,
                           float *ellipse,int *start,int *indices,int capacity) {
    const int columns=(w+7)/8, tiles=columns*((h+7)/8);
    std::vector<Projection> sorted;
    sorted.reserve(n);
    for(int i=0;i<n;i++) {
        Projection s{};
        if(project(model[i],camera,camera+12,w,h,s) && s.opacity>=.0001f){
            s.index=i;
            sorted.push_back(s);
        }
    }
    std::sort(sorted.begin(),sorted.end(),[](const Projection &a,const Projection &b){
        return a.z!=b.z?a.z<b.z:a.index<b.index;
    });
    std::fill(start,start+tiles+1,0);
    auto each=[&](const Projection& s,auto visit){
        for(int y=s.t/8;y<=(s.b-1)/8;y++)
            for(int x=s.l/8;x<=(s.r-1)/8;x++)visit(y*columns+x);
    };
    int total=0;
    for(const auto& s:sorted) {
        each(s,[&](int tile){++start[tile+1];++total;});
        if(total>32000000)return -1;
    }
    if(total>capacity)return total;
    for(int i=0;i<tiles;i++)start[i+1]+=start[i];
    std::vector<int> cursor(start,start+tiles);
    for(int i=0;i<(int)sorted.size();i++) {
        const auto& s=sorted[i];
        const float values[]={s.u,s.v,s.xx,s.xy,s.yy,s.opacity,s.color[0],s.color[1],s.color[2]};
        std::copy(values,values+9,ellipse+9*s.index);
        each(s,[&](int tile){indices[cursor[tile]++]=s.index;});
    }
    return total;
}

// Lift the Metal compositor's derivatives back into world space.
extern "C" void lift(int n,int w,int h,const Gaussian *model,const float *camera,
                     const float *screen,Gaussian *grad) {
    for(int i=0;i<n;i++,screen+=9) {
        Projection s{};
        if(!project(model[i],camera,camera+12,w,h,s)) continue;
        grad[i].logit=screen[5]*(1-s.opacity);
        for(int k=0;k<3;k++) grad[i].rgb[k]=screen[6+k];
        back(model[i],s,camera,camera+12,screen[0],screen[1],screen[2],screen[3],screen[4],grad[i]);
    }
}
