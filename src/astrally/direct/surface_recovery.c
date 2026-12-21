// Buffer traversal for the verified surface and light decisions.
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

int light_transport(size_t n, int count, const uint8_t rgba[][4], const uint8_t *maps,
                    const int32_t powers[][3], const uint16_t *linear, const uint8_t *display,
                    uint8_t out[][4], uint8_t *overlap, uint8_t *unsupported) {
    if (count < 2 || count > 16) return 1;
    int64_t full[3] = {0};
    for (int k = 0; k <= count; k++)
        for (int c = 0; c < 3; c++) full[c] += 255LL*powers[k][c];
    for (size_t i = 0; i < n; i++) {
        if (rgba[i][3] != 255) continue;
        int64_t seen[3] = {full[0],full[1],full[2]};
        for (int k = 0; k < count; k++) {
            int mask = maps[n*k+i];
            if (!mask) continue;
            overlap[i]++;
            for (int c = 0; c < 3; c++) {
                int power = powers[k+1][c];
                if (lispect_call_transmitted(seen[c]-power*255, power, mask, &seen[c])) return 1;
            }
        }
        if (!overlap[i]) continue;
        uint8_t rgb[3];
        for (int c = 0; c < 3; c++) {
            int64_t ok, num;
            if (lispect_call_recoverable(full[c],seen[c],&ok)) return 1;
            if (!ok) { unsupported[i] = 1; break; }
            if (lispect_call_unshadow(linear[rgba[i][c]],full[c],seen[c],&num)) return 1;
            rgb[c] = display[num/seen[c]];
        }
        if (!unsupported[i]) memcpy(out[i],rgb,3);
    }
    return 0;
}

static int matches(const uint8_t *a, const uint8_t *b, int64_t *hit) {
    return lispect_call_repeat_hit(a[0]-b[0],a[1]-b[1],a[2]-b[2],hit);
}

// Test candidate displacements using joint RGB at high-contrast samples.
int score_shifts(int w, int h, const uint8_t rgba[][4], const uint8_t *known,
                 int points, const int32_t *index, int count, const int32_t shifts[][2],
                 int32_t stats[][2]) {
    for (int k = 0; k < count; k++) {
        int tested=0,hits=0;
        for (int j=0;j<points;j++) {
            int i=index[j], x=i%w+shifts[k][0], y=i/w+shifts[k][1];
            if (x<0 || y<0 || x>=w || y>=h || !known[y*w+x]) continue;
            int64_t hit;
            if (matches(rgba[i],rgba[y*w+x],&hit)) return 1;
            hits+=hit;
            tested++;
        }
        int64_t accepted;
        if (lispect_call_accept_shift(tested,hits,&accepted)) return 1;
        if (accepted) { stats[k][0]=hits; stats[k][1]=tested; }
    }
    return 0;
}

// Bucket observations by lattice phase. A robust channel median is only
// admitted when several real, joint RGB samples support it.
int estimate_tile(int n, int phases, const uint8_t rgba[][4], const uint8_t *known,
                  const int32_t *phase, uint8_t tile[][3], int32_t *sample,
                  uint32_t *support) {
    int32_t *head=calloc(phases,sizeof(int32_t)), *next=malloc((size_t)n*sizeof(int32_t));
    int status=1;
    if (!head || !next) goto done;
    for (int i=0;i<n;i++) {
        int p=phase[i];
        if (p<0 || p>=phases) goto done;
        if (!known[i]) continue;
        next[i]=head[p]; head[p]=i+1;
    }
    for (int p=0;p<phases;p++) {
        int hist[3][256]={{0}}, count=0;
        for (int j=head[p]-1;j>=0;j=next[j]-1) {
            for (int c=0;c<3;c++) hist[c][rgba[j][c]]++;
            count++;
        }
        if (count < 3) continue;
        for (int c=0;c<3;c++) {
            int s=0;
            for (int b=0;b<256;b++) {
                s+=hist[c][b];
                if (2*s>count) { tile[p][c]=b; break; }
            }
        }
        int votes=0, source=-1, best=1000;
        for (int j=head[p]-1;j>=0;j=next[j]-1) {
            int64_t hit;
            if (matches(rgba[j],tile[p],&hit)) goto done;
            if (!hit) continue;
            votes++;
            int error=0;
            for (int c=0;c<3;c++) error+=abs(rgba[j][c]-tile[p][c]);
            if (error<best) { source=j; best=error; }
        }
        int64_t accepted;
        if (lispect_call_supported_phase(count,votes,&accepted)) goto done;
        if (accepted) { support[p]=votes; sample[p]=source; }
    }
    status=0;
done:
    free(head); free(next);
    return status;
}

// Flood outward from observed contact shadows only. Transparent gaps,
// protected objects and contradictory colours stop propagation.
int attached_shadows(int w, int h, const uint8_t rgba[][4], const uint8_t reference[][3],
                     const uint8_t *eligible, const uint8_t *seed, uint8_t *loss) {
    int n=w*h, end=0;
    int32_t *queue=malloc((size_t)n*sizeof(int32_t));
    uint8_t *pending=calloc(n,1);
    if (!queue || !pending) { free(queue); free(pending); return 1; }
    for (int i=0;i<n;i++) {
        if (!eligible[i]) continue;
        int64_t v;
        if (lispect_call_shadow_evidence(reference[i][0]-rgba[i][0],reference[i][1]-rgba[i][1],
                reference[i][2]-rgba[i][2],rgba[i][3]==255,&v)) {
            free(queue); free(pending); return 1;
        }
        if (seed[i] && v>=10) { queue[end++]=i; loss[i]=v; }
        else pending[i]=v;
    }
    for (int j=0;j<end;j++) {
        int i=queue[j], x=i%w, y=i/w;
        for (int dy=-1;dy<=1;dy++) for (int dx=-1;dx<=1;dx++) {
            if (x+dx<0 || x+dx>=w || y+dy<0 || y+dy>=h) continue;
            int k=i+dy*w+dx;
            if (pending[k]) {
                loss[k]=pending[k]; pending[k]=0; queue[end++]=k;
            }
        }
    }
    free(queue); free(pending);
    return 0;
}

// Complete an irregular hole in small blocks. Every donor is a complete
// original patch. Previous choices enter the seam score only, never the pool.
int quilt(int w,int h,int side,const uint8_t rgba[][4],const uint8_t *hole,
          const int32_t *sources,int count,int32_t *pick) {
    if (side < 2 || side>w || side>h || count<1) return 1;
    for (int i=0;i<count;i++)
        if (sources[i]<0 || sources[i]%w>w-side || sources[i]/w>h-side) return 1;
    for (int y=0;y<h;y+=side) for (int x=0;x<w;x+=side) {
        int endx=x+side<w?x+side:w, endy=y+side<h?y+side:h;
        int active=0;
        for (int j=y;j<endy;j++) for (int k=x;k<endx;k++) active+=hole[j*w+k];
        if (!active) continue;
        int best=INT32_MAX, donor=-1;
        uint32_t start=(uint32_t)(y*w+x)*2654435761u;
        for (int t=0; t<count && t<48; t++) {
            int src=sources[(start%count+t)%count],cost=0;
            for (int j=y;j<endy && cost<best;j++) for (int k=x;k<endx;k++) {
                int at=j*w+k;
                if (!hole[at]) continue;
                int other=src+(j-y)*w+k-x;
                int border[4]={k?at-1:-1,j?at-w:-1,k+1<w?at+1:-1,j+1<h?at+w:-1};
                for (int q=0;q<4;q++) {
                    int neighbor=border[q];
                    if (neighbor<0 || (hole[neighbor] && pick[neighbor]<0)) continue;
                    int m=hole[neighbor]?pick[neighbor]:neighbor;
                    int64_t diff;
                    if (lispect_call_seam_cost(rgba[other][0]-rgba[m][0],
                            rgba[other][1]-rgba[m][1],rgba[other][2]-rgba[m][2],&diff)) return 1;
                    cost+=(int)diff;
                }
            }
            if (cost<best) {best=cost; donor=src;}
        }
        for (int j=y;j<endy;j++) for (int k=x;k<endx;k++)
            if (hole[j*w+k]) pick[j*w+k]=donor+(j-y)*w+k-x;
    }
    return 0;
}

int grain_pass(int n,const uint8_t rgba[][4],const uint8_t means[][4],const uint8_t *target,
               const uint8_t *loss,uint8_t out[][4]) {
    for (int i=0;i<n;i++) {
        int64_t weight;
        if (lispect_call_grain_weight(loss[i],means[i][3],target[0]-means[i][0],
                                      target[1]-means[i][1],target[2]-means[i][2],&weight)) return 1;
        if (!weight) continue;
        for (int c=0;c<3;c++) {
            int seen=means[i][c];
            if (!seen || seen*3<target[c]) continue;
            int gain=(target[c]*4096+seen/2)/seen;
            int64_t result;
            if (lispect_call_grain_code(rgba[i][c],gain,weight,&result)) return 1;
            out[i][c]=(uint8_t)result;
        }
    }
    return 0;
}
