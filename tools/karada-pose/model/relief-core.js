// Draw-only, millimetres. Reconstruct the UV cuts once from the stamped
// original position (metres) and triangle buffers. No imports or frame allocations.
const edge=(i,j)=>i<j?65536*i+j:65536*j+i
function topology(P,F,{core,mirror,ids}){
  const count=P.length/3, weld=[],seen=new Map(),adj=[],opposite=new Map()
  for(let i=0;i<count;i++){
    const key=P[3*i]+','+P[3*i+1]+','+P[3*i+2]
    if(!seen.has(key))seen.set(key,i)
    weld.push(seen.get(key))
    adj.push(new Set())
  }
  const reflected=new Map(mirror),inverse=new Map(mirror.map(([i,j])=>[j,i]))
  const active=new Set(core.map(i=>weld[i]))
  const left=i=>inverse.get(i)??i
  const on=i=>active.has(left(i))
  const cuts=[],mid=new Map(),unique=new Map(),both=[new Map(),new Map()]
  const faces=[],uvFaces=[],parent=[],vertices=[[],[]],duplicates=[]
  const length=(i,j)=>Math.hypot(P[3*i]-P[3*j],P[3*i+1]-P[3*j+1],P[3*i+2]-P[3*j+2])
  for(let at=0;at<F.length;at+=3){
    const tri=[F[at],F[at+1],F[at+2]],centres=[]
    for(let r=0;r<3;r++){
      const i=tri[r],j=tri[(r+1)%3],a=weld[i],b=weld[j],c=weld[tri[(r+2)%3]]
      adj[a].add(b);adj[b].add(a)
      if(!on(a)&&!on(b)){centres.push(0);continue}
      const k=edge(a,b),uv=edge(i,j)
      if(!opposite.has(k))opposite.set(k,[])
      opposite.get(k).push(c)
      if(!mid.has(uv)){
        const v=weld.length
        mid.set(uv,v)
        if(!unique.has(k)){
          unique.set(k,v)
          both[inverse.has(on(a)?a:b)?1:0].set(edge(left(a),left(b)),v)
        }
        weld.push(unique.get(k))
        cuts.push([i,j])
      }
      centres.push(mid.get(uv))
    }
    function emit(i,j,k){uvFaces.push([i,j,k]);faces.push([weld[i],weld[j],weld[k]]);parent.push(at/3)}
    const n=centres.filter(Boolean).length
    if(!n)emit(...tri)
    else if(n===3){
      const [i,j,k]=tri,[l,m,o]=centres
      emit(i,l,o);emit(j,m,l);emit(k,o,m);emit(l,m,o)
    }else{
      const r=centres.findIndex((v,i)=>v&&!centres[(i+2)%3])
      const i=tri[r],j=tri[(r+1)%3],k=tri[(r+2)%3],l=centres[r],m=centres[(r+1)%3]
      if(!m){emit(i,l,k);emit(l,j,k)}
      else{
        emit(j,m,l)
        if(length(i,j)>length(k,j)){emit(i,l,k);emit(l,m,k)}
        else{emit(i,l,m);emit(i,m,k)}
      }
    }
  }
  const weight=i=>!on(i)?0:[...adj[i]].some(j=>!on(j))?.45:1
  const originals=[...active].sort((a,b)=>a-b)
  const table=originals.concat([...both[0].values()])
  if(table.length!==ids.length)throw Error('relief topology '+[ids.length,originals.length,both[0].size,both[1].size,cuts.length])
  for(let j=0;j<table.length;j++){
    const v=table[j]
    // Left midpoints retain the bake order even when right cuts precede them.
    const e=v<count?null:cuts[v-count].map(i=>weld[i])
    for(let k=0;k<2;k++){
      const i=k?(e?both[1].get(edge(...e)):reflected.get(v)):v
      if(i===undefined)throw Error('relief mirror')
      if(e){
        const [a,b]=cuts[i-count].map(t=>weld[t]),row=opposite.get(edge(a,b))
        if(row.length!==2)throw Error('open edge')
        vertices[k].push({i,row:[...row,a,b],beta:(weight(a)+weight(b))/16,mid:true})
      }else{
        const row=[...adj[i]],n=row.length
        vertices[k].push({i,row,beta:weight(i)*(5/8-(3/8+.25*Math.cos(2*Math.PI/n))**2)/n,mid:false})
      }
    }
  }
  const local=new Set(vertices.flat().map(v=>v.i))
  for(let i=0;i<weld.length;i++)if(i!==weld[i]&&local.has(weld[i]))duplicates.push([i,weld[i]])
  const patch=faces.filter(t=>t.some(i=>local.has(i))).flat()
  return {count,cuts,weld,faces,uvFaces,parent,vertices,duplicates,patch}
}
export function decodeRelief(bytes,expected){
  const size=new DataView(bytes.buffer,bytes.byteOffset,bytes.byteLength).getUint32(0,true)
  const meta=JSON.parse(new TextDecoder().decode(bytes.subarray(4,4+size)))
  const n=meta.ids.length,raw=bytes.subarray(4+size)
  const extra=raw.length-222*n
  const valid=meta.format==='S3c4'?extra===0:
    meta.format==='S3c5'&&extra>0&&extra%(n+1)===0&&extra<=111*(n+1)
  if(!valid || !expected || !Object.keys(expected).length ||
     Object.keys(meta.sha).length!==Object.keys(expected).length ||
     Object.keys(meta.sha).some(k=>expected[k]!==meta.sha[k]))return null
  let hash=2166136261
  for(let i=4+size;i<bytes.length;i++)hash=Math.imul(hash^bytes[i],16777619)
  if((hash>>>0)!==meta.check)return null
  const lift=new Int8Array(n*111),mask=new Uint8Array(n*111)
  for(let i=0;i<n;i++)for(let k=0;k<111;k++){
    const at=k*n+i
    lift[at]=raw[i*111+k]
    mask[at]=raw[(i+n)*111+k]
  }
  // S3c5 appends only the rows shared with forward elevation. Each
  // signed difference is in eighths of a millimetre, like the base lift.
  const forward=extra?lift.slice():null
  if(extra){
    const seen=new Set()
    for(let j=222*n;j<raw.length;j+=n+1){
      const key=raw[j]
      if(key>=111||seen.has(key))return null
      seen.add(key)
      for(let i=0;i<n;i++){
        const at=key*n+i,h=lift[at]+(raw[j+1+i]<<24>>24)
        if(Math.abs(h)>72||h*lift[at]<0||Math.abs(h)<Math.abs(lift[at]))return null
        forward[at]=h
      }
    }
  }
  return {meta,lift,mask,forward}
}
function smooth(x){
  const t=Math.max(0,Math.min(1,x))
  return t*t*(3-2*t)
}
// Use the measured arm direction. At rest all planes share one shape.
export function forwardBlend(angle){
  if(!angle)return 0
  // Keep the return to the forward shape inside the central third
  // of the 30 degree gap to the nearest oblique sample.
  return smooth(angle.up)*smooth(1-Math.abs(angle.head-90)/10)
}
export function relief(bytes,sha,P,F){
  try{
    const data=decodeRelief(bytes,sha)
    if(!data)return null
    const {meta,lift,mask,forward}=data,net=topology(P,F,meta)
    const {vertices,cuts,count,weld,duplicates,patch}=net,n=meta.ids.length
    const pos=new Float64Array(weld.length*3),normal=new Float64Array(pos.length)
    const height=new Float64Array(weld.length)
    function update(base,mix){
      pos.set(base)
      for(let k=0;k<cuts.length;k++){
        const a=3*cuts[k][0],b=3*cuts[k][1],p=3*(count+k)
        for(let c=0;c<3;c++)pos[p+c]=(base[a+c]+base[b+c])*.5
      }
      for(let k=0;k<2;k++){
        const parts=mix[k].parts,blend=forward?forwardBlend(mix[k].angle):0
        for(let j=0;j<n;j++){
          const {i,row,beta,mid}=vertices[k][j]
          let h=0,w=0
          for(let r=0;r<parts.length;r++){
            const at=parts[r][0]*n+j,t=parts[r][1]
            h+=(blend?lift[at]+blend*(forward[at]-lift[at]):lift[at])*t
            w+=mask[at]*t
          }
          height[i]=h/8
          if(!w)continue
          for(let c=0;c<3;c++){
            const p=3*i+c
            let d=0
            if(mid)d=base[3*row[0]+c]+base[3*row[1]+c]-base[3*row[2]+c]-base[3*row[3]+c]
            else for(let l=0;l<row.length;l++)d+=base[3*row[l]+c]-base[p]
            pos[p]+=d*beta*w/255
          }
        }
      }
      normal.fill(0)
      for(let t=0;t<patch.length;t+=3){
        const i=3*patch[t],j=3*patch[t+1],k=3*patch[t+2]
        const a=pos[j]-pos[i],b=pos[j+1]-pos[i+1],c=pos[j+2]-pos[i+2]
        const d=pos[k]-pos[i],e=pos[k+1]-pos[i+1],f=pos[k+2]-pos[i+2]
        const x=b*f-c*e,y=c*d-a*f,z=a*e-b*d
        for(let r=t;r<t+3;r++){
          const o=3*patch[r]
          normal[o]+=x;normal[o+1]+=y;normal[o+2]+=z
        }
      }
      for(let k=0;k<2;k++)for(let j=0;j<n;j++){
        const i=vertices[k][j].i,o=i*3
        if(!height[i])continue
        const x=normal[o],y=normal[o+1],z=normal[o+2],w=height[i]/(Math.sqrt(x*x+y*y+z*z)||1)
        pos[o]+=x*w;pos[o+1]+=y*w;pos[o+2]+=z*w
      }
      for(let j=0;j<duplicates.length;j++){
        const d=duplicates[j]
        for(let c=0;c<3;c++)pos[3*d[0]+c]=pos[3*d[1]+c]
      }
      return pos
    }
    return {net,update,height,meta}
  }catch{return null}
}

// Optional adapter for lateralSkin.current. Tag samples once at grid load
// with the index of their centre key. All scratch pairs survive reset().
export function keyIndex(up,index=-1){
  return index>=0?index:up<90?93+3*(up/15):75+3*((up-90)/15)
}
export function reliefMix(){
  const pool=Array.from({length:16},()=>[0,0])
  const parts=[]
  let gain=0
  function put(key,w){
    if(!w)return
    const row=pool[parts.length]
    row[0]=key;row[1]=w
    parts.push(row)
  }
  return {
    parts,get gain(){return gain},
    reset(){parts.length=0;gain=0},
    accumulate(rows,weight,end,spin){
      for(let j=0;j<rows.length;j++){
        const sample=rows[j][0],w=weight*rows[j][1]
        const t=sample.keys[end]?spin:0
        put(sample.index,w*(1-t))
        put(sample.index+end,w*t)
        gain+=w
      }
    }
  }
}
// Subdividing a flat parent gives its three edge midpoints three new
// face-normal averages, even when every position stayed on the parent.
// In the posterior fold interpolate the endpoint normals of the *deformed*
// surface at those midpoints after a single adjacent-edge average.
const ease=(x,a,b)=>{
  const t=Math.min(1,Math.max(0,(x-a)/(b-a)))
  return t*t*(3-2*t)
}
export function foldEdges(P,net,keys,mix){
  const {cuts,count,weld}=net
  // Bind-pose vertices along the rear wall of the axilla, shared by
  // both bodies. Distances use metres and mirror across the midline.
  const wall=[8787,8786,9014,9002,8992,8962,8961,9015,11432,11424,11426]
  const weights=mix.map(({parts,angle})=>(1-forwardBlend(angle))*parts.reduce((w,[k,t])=>{
    const {up,head}=keys[k]
    return w+t*ease(up,120,90)*(1-ease(up,75,90)*ease(head,0,60))
  },0))
  const edges=[]
  for(let j=0;j<cuts.length;j++){
    const i=j+count
    if(weld[i]!==i)continue
    const a=weld[cuts[j][0]],b=weld[cuts[j][1]]
    const x=(P[3*a]+P[3*b])/2,y=(P[3*a+1]+P[3*b+1])/2,z=(P[3*a+2]+P[3*b+2])/2
    let r2=Infinity
    for(const k of wall){
      const dx=Math.abs(x)-P[k*3],dy=y-P[k*3+1],dz=z-P[k*3+2]
      r2=Math.min(r2,dx*dx+dy*dy+dz*dz)
    }
    const w=weights[x<0?1:0]*ease(Math.sqrt(r2),.070,.034)
    if(w>1e-12)edges.push([i,a,b,w])
  }
  return edges
}
export function interpolateNormals(ns,edges){
  // Weight by normal agreement so a compressed fold does not mix the
  // opposite wall into the visible surface.
  const sums=new Map()
  function add(i,j,w){
    const p=ns[i],q=ns[j]
    const t=Math.max(0,p[0]*q[0]+p[1]*q[1]+p[2]*q[2])**2
    if(!sums.has(i))sums.set(i,[0,0,0,0])
    const v=sums.get(i)
    for(let c=0;c<3;c++)v[c]+=t*w*(q[c]-p[c])
    v[3]+=t
  }
  for(const [,a,b,w] of edges){add(a,b,w);add(b,a,w)}
  for(const [i,v] of sums){
    const n=ns[i]
    for(let c=0;c<3;c++)n[c]+=.68*v[c]/Math.max(3,v[3])
    const r=Math.hypot(...n)||1
    for(let c=0;c<3;c++)n[c]/=r
  }
  for(const [i,a,b,w] of edges){
    for(let c=0;c<3;c++)ns[i][c]+=w*((ns[a][c]+ns[b][c])*.5-ns[i][c])
  }
}
