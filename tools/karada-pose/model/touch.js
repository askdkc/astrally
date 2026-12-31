// How far bones are apart. Every bone is filled with balls (build_touch.py), true to its shape within 2 to 4 mm. Two bones touch where two balls meet.
import { Vector3 as V } from 'three'

const SIDES = 'LR', LONG = ['upperArm', 'ulna', 'radius', 'hand'], LEG = ['thigh', 'cap', 'shin', 'foot']
/** Pairs that can meet. Not in it: neighbours at a joint. How close they come depends on the exact shape of the joint, which a scaled skeleton does not have. */
export const PAIRS = (() => {
  const out = [], trunk = ['skull', 'neck', 'ribs', 'loin', 'pelvis']
  for (const s of SIDES) {
    const o = s === 'L' ? 'R' : 'L'
    for (const a of LONG) { for (const b of trunk) out.push([a + s, b]); for (const b of LEG) for (const t of SIDES) out.push([a + s, b + t]); out.push([a + s, 'blade' + o], [a + s, 'collar' + o]); if (a !== 'upperArm') out.push([a + s, 'blade' + s], [a + s, 'collar' + s]) }
    out.push(['hand' + s, 'upperArm' + s])
    for (const a of LEG) for (const b of ['ribs', 'skull']) out.push([a + s, b])
    out.push(['shin' + s, 'pelvis'], ['foot' + s, 'pelvis'], ['foot' + s, 'thigh' + s], ['skull', 'collar' + s])
  }
  for (const a of LONG) for (const b of LONG) out.push([a + 'L', b + 'R']); for (const a of LEG) for (const b of LEG) out.push([a + 'L', b + 'R'])
  out.push(['skull', 'ribs']); return out
})()

/** The balls of one body, in metres, sorted into parts. */
export function balls(body, paired=false) {
  const parts = {}, from = body.rig.balls; if (!from) return parts
  for (const [name, rows] of Object.entries(from)) {
    const both = !['skull', 'neck', 'ribs', 'loin', 'pelvis'].includes(name), to = name.startsWith('finger') ? 'hand' : name === 'toes' ? 'foot' : name
    for (const s of both ? SIDES : ['L', 'R']) for (const [x, y, z, r, ...w] of rows) {
      if (!both && s === 'R' && x < 1 && !paired) continue // on the middle line there is no second one
      const k = s === 'L' ? 1 : -1, p = parts[both ? to + s : to] ??= { rest: [], r: [], by: [], at: null, seen: -1 }, by = []
      for (let i = 0; i < w.length; i += 2) by.push([body.ix[both && s === 'R' ? w[i].replace(/\.L$/, '.R') : w[i]], w[i + 1] ?? 1])
      p.rest.push(new V(k * x / 1000, y / 1000, z / 1000)); p.r.push(r / 1000); p.by.push(by)
    }
  }
  for (const p of Object.values(parts)) { p.at = new Float64Array(p.rest.length * 3); p.mid = new V(); p.big = 0 }
  return parts
}
const v = new V(), u = new V()
function lay(body, p) {
  if (p.seen === body.count) return p
  p.seen = body.count; p.mid.set(0, 0, 0)
  p.rest.forEach((c, i) => { u.set(0, 0, 0); for (const [b, w] of p.by[i]) u.addScaledVector(v.copy(c).applyMatrix4(body.m[b]), w); p.at[i * 3] = u.x; p.at[i * 3 + 1] = u.y; p.at[i * 3 + 2] = u.z; p.mid.add(u) })
  p.mid.divideScalar(p.r.length); p.big = 0; for (let i = 0; i < p.r.length; i++) p.big = Math.max(p.big, Math.hypot(p.at[i * 3] - p.mid.x, p.at[i * 3 + 1] - p.mid.y, p.at[i * 3 + 2] - p.mid.z) + p.r[i])
  return p
}
/** The closest place of two parts if they are nearer than `limit` (m): { a, b, gap (below 0 = into each other), at, way (from b to a), i, j }. */
export function closest(body, a, b, limit = Infinity, parts=body.balls) {
  const A = lay(body, parts[a]), B = lay(body, parts[b]); if (A.mid.distanceTo(B.mid) - A.big - B.big > limit) return null
  let gap = limit, I = -1, J = -1; const P = A.at, Q = B.at
  for (let i = 0; i < A.r.length; i++) {
    const x = P[i * 3], y = P[i * 3 + 1], z = P[i * 3 + 2], r = A.r[i], f = B.big + r + gap, mx = x - B.mid.x, my = y - B.mid.y, mz = z - B.mid.z; if (mx * mx + my * my + mz * mz > f * f) continue
    for (let j = 0; j < B.r.length; j++) { const dx = x - Q[j * 3], dy = y - Q[j * 3 + 1], dz = z - Q[j * 3 + 2], s = r + B.r[j] + gap; if (s <= 0) continue; const d = dx * dx + dy * dy + dz * dz; if (d < s * s) { gap = Math.sqrt(d) - r - B.r[j]; I = i; J = j } }
  }
  if (I < 0) return null
  const way = new V(P[I * 3] - Q[J * 3], P[I * 3 + 1] - Q[J * 3 + 1], P[I * 3 + 2] - Q[J * 3 + 2]); if (way.lengthSq() < 1e-12) way.set(0, 0, 1); way.normalize()
  return { a, b, gap, way, at: new V(Q[J * 3], Q[J * 3 + 1], Q[J * 3 + 2]).addScaledVector(way, B.r[J] + gap / 2), i: I, j: J }
}
/** All pairs nearer than `limit`, the closest first. The body must have been solved. */
export const near = (body, limit = 0, pairs = PAIRS, parts=body.balls) => parts ? pairs.map(([a, b]) => closest(body, a, b, limit,parts)).filter(Boolean).sort((x, y) => x.gap - y.gap) : []

// Keep the ball sets separate: near(), closest() and the red rings are bone-only.
export const fleshPairs = []
for (const s of SIDES) {
  const other = s === 'L' ? 'R' : 'L'
  for (const n of ['upper','fore','palm']) {
    for (const t of ['chest','belly','hip','face','legL','legR','shoulder'+other]) fleshPairs.push([n+s,t])
    if (s==='L') for (const t of ['upper','fore','palm']) fleshPairs.push([n+s,t+other])
  }
  fleshPairs.push(['palm'+s,'upper'+s],['palm'+s,'shoulder'+s])
}

const lower=['leg','calf','sole']
export const legPairs=lower.flatMap(a=>lower.map(b=>[a+'L',b+'R']))
fleshPairs.push(...legPairs)

// Allow resting contact per tangent ball, even when its nearest partner changes.
// One proximal pair at the groin already overlaps by 25 mm in standing.
export function restLegs(body){
  for(const [a,b] of legPairs){
    const A=place(body,body.soft[a]),B=place(body,body.soft[b]),rest={left:new Float64Array(A.at.length),right:new Float64Array(B.at.length)}
    const P=A.at,Q=B.at
    for(let i=0;i<P.length;i+=4)for(let j=0;j<Q.length;j+=4){
      const d2=(P[i]-Q[j])**2+(P[i+1]-Q[j+1])**2+(P[i+2]-Q[j+2])**2
      const r=P[i+3]+Q[j+3]
      if(d2<r*r){
        const half=(r-Math.sqrt(d2))*.5
        rest.left[i]=Math.max(rest.left[i],half)
        rest.right[j]=Math.max(rest.right[j],half)
      }
    }
    body.allow[a+b]=rest
  }
}

// Group neighbouring balls once in bind space. Refit the boxes in the current pose.
function boxes(rows) {
  if(rows.length<=16)return [rows]
  const span=[0,1,2].map(i=>Math.max(...rows.map(r=>r[i]))-Math.min(...rows.map(r=>r[i])))
  const k=span.indexOf(Math.max(...span)), mid=rows.length>>1
  rows.sort((a,b)=>a[k]-b[k])
  return [...boxes(rows.slice(0,mid)),...boxes(rows.slice(mid))]
}
const box = () => ({x:Infinity,y:Infinity,z:Infinity,X:-Infinity,Y:-Infinity,Z:-Infinity})
// Saved poses have no leading hand. Also sample the same pair on the
// reflected body, using identical joint matrices in reflected bind space.
const opposite = n=>n.replace(/[LR]$/,s=>s==='L'?'R':'L')
export function tissue(body, mirror=false) {
  const parts={}
  for (const [name,rows] of Object.entries(body.rig.flesh)) {
    const groups=boxes(rows.slice()), data=groups.flat().map(([x,y,z,r,...w])=>{
      const by=[]
      for(let i=0;i<w.length;i+=2)by.push([body.m[body.ix[mirror?opposite(w[i]):w[i]]].elements,w[i+1]/255])
      const knee=name.startsWith('leg') && w.some((v,i)=>i%2===0 && v.startsWith('lowerleg'))
      return {x:(mirror?-x:x)/1000,y:y/1000,z:z/1000,r:r/1000,by,knee}
    })
    let end=0
    parts[mirror?opposite(name):name]={...box(),data,at:new Float64Array(4*data.length),seen:-1,groups:groups.map(g=>({...box(),start:end,end:end+=g.length*4}))}
  }
  return parts
}
function place(body,p) {
  if(p.seen===body.count)return p
  p.seen=body.count
  p.x=p.y=p.z=Infinity; p.X=p.Y=p.Z=-Infinity
  const at=p.at
  for(const g of p.groups){
    let x0=Infinity,y0=Infinity,z0=Infinity,x1=-Infinity,y1=-Infinity,z1=-Infinity
    for(let i=g.start;i<g.end;i+=4){
      const {x,y,z,r:radius,by,knee}=p.data[i>>2]
      let a=0,b=0,c=0
      for(let j=0;j<by.length;j++){
        const m=by[j][0],w=by[j][1]
        a+=(x*m[0]+y*m[4]+z*m[8]+m[12])*w
        b+=(x*m[1]+y*m[5]+z*m[9]+m[13])*w
        c+=(x*m[2]+y*m[6]+z*m[10]+m[14])*w
      }
      // The blend across a bent knee contracts the skin in the plane of
      // flexion. Use half the loss along the shin, bounded for sparse regions.
      let r=radius
      if(knee && by.length>1){
        let u=0,v=0,w=0
        for(const [m,k] of by){u+=m[4]*k; v+=m[5]*k; w+=m[6]*k}
        r-=Math.min(.0025,.5*r*(1-Math.min(1,Math.sqrt(u*u+v*v+w*w))))
      }
      at[i]=a; at[i+1]=b; at[i+2]=c; at[i+3]=r
      x0=Math.min(x0,a-r); y0=Math.min(y0,b-r); z0=Math.min(z0,c-r)
      x1=Math.max(x1,a+r); y1=Math.max(y1,b+r); z1=Math.max(z1,c+r)
    }
    p.x=Math.min(p.x,g.x=x0); p.y=Math.min(p.y,g.y=y0); p.z=Math.min(p.z,g.z=z0)
    p.X=Math.max(p.X,g.X=x1); p.Y=Math.max(p.Y,g.Y=y1); p.Z=Math.max(p.Z,g.Z=z1)
  }
  return p
}
const apart=(p,q,d)=>p.x>q.X+d||q.x>p.X+d||p.y>q.Y+d||q.y>p.Y+d||p.z>q.Z+d||q.z>p.Z+d
export function skinGap(body,a,b,limit=Infinity,parts=body.soft,rest,reverse=false) {
  const A=place(body,parts[a]), B=place(body,parts[b])
  if(apart(A,B,limit))return null
  let gap=limit,I=-1,J=-1
  const P=A.at,Q=B.at
  for(const g of A.groups){
    if(apart(g,B,gap))continue
    for(const h of B.groups){
      if(apart(g,h,gap))continue
      for(let i=g.start;i<g.end;i+=4){
        const x=P[i], y=P[i+1], z=P[i+2], r=P[i+3]
        if(x+r+gap<h.x||x-r-gap>h.X||y+r+gap<h.y||y-r-gap>h.Y||z+r+gap<h.z||z-r-gap>h.Z)continue
        for(let j=h.start;j<h.end;j+=4){
          const offset=rest?(reverse?rest.left[j]+rest.right[i]:rest.left[i]+rest.right[j]):0,s=r+Q[j+3]+gap-offset
          if(s<=0)continue
          const dx=x-Q[j],dy=y-Q[j+1],dz=z-Q[j+2],d=dx*dx+dy*dy+dz*dz
          if(d<s*s){gap=Math.sqrt(d)-r-Q[j+3]+offset;I=i;J=j}
        }
      }
    }
  }
  if(I<0)return null
  const way=new V(P[I]-Q[J],P[I+1]-Q[J+1],P[I+2]-Q[J+2]).normalize()
  if(!way.lengthSq())way.z=1
  return {a,b,gap,skin:true,way,at:new V().fromArray(Q,J).addScaledVector(way,Q[J+3]+gap/2)}
}
export function skinNear(body,limit=0,both=false){
  if(!body.soft)return []
  const out=[]
  if(both)body.reflected??=tissue(body,true)
  for(const [a,b] of fleshPairs){
    const allowance=body.allow?.[a+b]
    if(allowance?.left){
      // Leave 2 mm of the 10 mm thigh budget for sphere sampling error.
      const slack=a==='legL' && b==='legR' ? .007 : .001
      let c=skinGap(body,a,b,limit-slack,body.soft,allowance)
      if(both)c=skinGap(body,a,b,c?.gap??limit-slack,body.reflected,body.allow[opposite(b)+opposite(a)],true)??c
      if(c){c.gap+=slack;c.legs=true;out.push(c)}
      continue
    }
    const rest=allowance??0
    let c=skinGap(body,a,b,limit-rest)
    if(both)c=skinGap(body,a,b,c?.gap??limit-rest,body.reflected)??c
    if(c){c.gap+=rest;out.push(c)}
  }
  return out.sort((x,y)=>x.gap-y.gap)
}

// Deeply buried balls can change their nearest neighbour within microns.
// Keep the exact worst gap, but take the normal and lever from the contact
// patch. Weight the more deeply overlapping samples more strongly.
export function patchNormal(body,c){
  const {a,b,skin}=c
  let weight=0
  const way=new V(),at=new V()
  function add(P,Q,i,j,r,s){
    const x=P[i]-Q[j],y=P[i+1]-Q[j+1],z=P[i+2]-Q[j+2],d2=x*x+y*y+z*z
    if(d2>=(r+s)**2||d2<1e-16)return
    const d=Math.sqrt(d2),w=(r+s-d)**3,k=w/d,h=(s-r+d)*.5
    weight+=w
    way.x+=k*x;way.y+=k*y;way.z+=k*z
    at.x+=w*Q[j]+k*x*h;at.y+=w*Q[j+1]+k*y*h;at.z+=w*Q[j+2]+k*z*h
  }
  if(skin)for(const parts of [body.soft,body.reflected]){
    const A=parts[a],B=parts[b],P=A.at,Q=B.at
    for(const g of A.groups)for(const h of B.groups)if(!apart(g,h,0))
      for(let i=g.start;i<g.end;i+=4)for(let j=h.start;j<h.end;j+=4)add(P,Q,i,j,P[i+3],Q[j+3])
  }else{
    const A=body.paired[a],B=body.paired[b]
    for(let i=0;i<A.r.length;i++)for(let j=0;j<B.r.length;j++)add(A.at,B.at,3*i,3*j,A.r[i],B.r[j])
  }
  if(weight && way.length()>weight*.01){c.at=at.divideScalar(weight);c.way=way.normalize()}
}

/** A long pointer jump may end on the far side even if reach() only makes a
 *  short first move. Test the whole wrist target segment against the current body. */
export function blocked(body, from, goal, side) {
  const d=goal.clone().sub(from), length=d.lengthSq()
  if (!body.soft || length<.08*.08) return null
  const other=side==='L'?'R':'L'
  let first=Infinity, part
  for(const name of ['chest','belly','hip','face','legL','legR','fore'+other,'upper'+other,'palm'+other,'shoulder'+other]){
    const P=place(body,body.soft[name]).at
    for(let i=0;i<P.length;i+=4){
      const x=P[i]-from.x, y=P[i+1]-from.y, z=P[i+2]-from.z
      const t=Math.min(1,(d.x*x+d.y*y+d.z*z)/length)
      if(t<=0 || t>=first)continue
      if((x-d.x*t)**2+(y-d.y*t)**2+(z-d.z*t)**2<P[i+3]**2){first=t;part=name}
    }
  }
  return part
}
