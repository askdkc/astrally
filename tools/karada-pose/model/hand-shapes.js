// Finger paths and the soft parts of the hand, in wrist space (mm). CC0-1.0.
import {Vector3 as V,Quaternion as Q,Triangle,Euler} from 'three'
import {frame,TOOLS,ENDS as ends} from './hold.js'

const deg=Math.PI/180,unit=p=>p.clone().normalize()
const sub=(a,b)=>a.clone().sub(b),turn=(axis,x)=>new Q().setFromAxisAngle(axis,x*deg)
const place=(p,t)=>p.clone().applyQuaternion(t.q).add(t.d)
const fixed={q:new Q(),d:new V()}

function limits(h){
  const female=h.who==='woman'
  const row=h.B.map((a,i)=>i?[a[0],a[1],ends.pip[1],ends.dip[1]]:null)
  row[1][1]=female?74:76
  if(!female)row[2][1]-=1
  row[0]=[female?43:46,16,female?17:16,ends.thumb.ip[1]-(female?1:0)]
  return row
}
const rate=x=>Math.max(0,Math.min(1,x))
export function command(h,t){
  const female=h.who==='woman',mp=rate(2*t),pip=rate(2*t-1),thumb=rate((t-.1)/.9)**2.8
  const a=limits(h).map((row,i)=>{
    if(!i)return row.map((x,j)=>x*(j===1?Math.min(1.4,t*3,1+2*(1-t)):thumb))
    const [m,p,d]=h.ds[i].bent
    const bend=p+(row[2]-p)*pip
    // Move from the rest bend to the straight-zero ratio, using the
    // actual PIP excursion. Never command DIP beyond the model limit.
    const dip=d+(bend-p)*(.8*row[2]-d)/(row[2]-p)
    return [row[0]*mp,m+(row[1]-m)*mp,bend,Math.min(row[3],dip)]
  })
  const flesh=female?1:1.04
  return {a,o:{lock:true,peak:3.8*mp**2,arch:mp,roll:3,lean:female?0:5.5,link:.2,glide:(female?1.25:2.1)*rate(t/.61),
    cover:mp**2,edge:rate(t*4),joint:pip**2,smooth:t,
    flesh:flesh*mp**2,web:1.25*pip**2,fill:flesh*pip**2,press:4*pip**3,
    axis:female?43.75:44.25,tilt:female?-.7:-.6,fold:(female?.97:.93)*rate((pip-.7)/.3)**1.5}}
}


export const target={peace:42,point:32,pinkie:23,ok:23,fingerHeart:22,flick:23}
export const mix=(a,b,u)=>a.map((x,j)=>x+(b[j]-x)*u)
export const clip=x=>Math.min(1,Math.max(0,x))
export function spec(h,name){
  const female=h.who==='woman',seed=h.seed[name],fold=seed.map((r,i)=>i>0&&r[1]>70&&r[2]>70)
  const a=seed.map((r,i)=>fold[i]?command(h,1).a[i]:r.slice())
  if(name==='peace')a[3][0]=female?2:3
  if(name==='pinkie')a[3][0]=female?12:9
  if(name==='peace'&&!female)a[0][3]+=5
  if(name==='point')a[0][3]+=female?4:8
  if(name==='flick'){a[0][3]+=6;a[0][1]-=female?2:.75}
  if(name==='fingerHeart')a[0][3]+=4
  if(name==='pinkie'){
    a[4][0]=0;a[4][1]=4
    a[0][2]+=6
    if(!female)a[0][1]+=.45
  }
  const patch=web(h,name,fold)
  const full=fold[1],any=fold.some(Boolean)
  const drive=(h,t)=>{
    const b=command(h,t),o=b.o
    const f=any?1:0
    o.webLock=name==='pinkie'
    o.support=patch(any?clip(2*t):t)
    o.arch*=any?1:0
    o.peak*=any?1:0
    o.cover*=f;o.joint*=f;o.flesh*=f
    if(!full)o.fill=o.web=o.press=o.fold=0
    if(!any){o.smooth*=.2;o.glide*=.35}
    if(!target[name])o.glide*=.45
    const r=a.map((row,i)=>{
      if(fold[i]){
        const x=b.a[i]
        x[0]=row[0]*clip(2*t)
        if(name==='peace'&&i===3)x[0]-=4*Math.min(2*t,1,(1-t)*6)
        return x
      }
      if(!i&&target[name])return mix(h.open[i],row,t**2.6)
      return mix(h.open[i],row,t)
    })
    return {a:r,o}
  }
  return {a,fold,drive}
}

// Local, smoothly tapered support over the sides of metacarpal heads and
// mixed webs. Bind coordinates in mm at the female scale. No bone scaling.
export function support(h,patches){
  const weights=[]
  for(const {i,p,fore} of h.skin){
    if(fore)continue
    const d=p.clone().setScalar(0)
    for(const [x,y,z,dx,dy,dz,r=10,s=r,b=r] of patches){
      const w=h.k*Math.exp(-(((p.x/h.k-x)/r)**2+((p.y/h.k-y)/s)**2+((p.z/h.k-z)/b)**2))
      d.x+=dx*w;d.y+=dy*w;d.z+=dz*w
    }
    if(d.lengthSq()>1e-12)weights.push([i,d])
  }
  return t=>v=>{for(const [i,d] of weights)v[i].addScaledVector(d,t)}
}
export const rim=[[43,42,15,-.32,1.28,-1.15,12],[9,20,8,-.5,.55,.35]]
export const indexHead=[[69,22,0,.42,1.86,-1.45,12,11,8]]
function web(h,name,fold){
  const p=[]
  if(!fold[1])p.push(...indexHead,[87,18,4,.3,-.6,-.9,9])
  if(['spread','claw','gun'].includes(name))p.push(...rim)
  if(name==='ok')p.push([76,23,16,0,.48,1.35],[87,3,4,-.2,.55,-.75])
  if(fold[2]&&!fold[1])p.push([81,2,18,-1.4,1.85,1.3,11,10,9])
  if(name==='peace')p.push([45,31,30,-.15,-.9,-.5],[69,0,-4,.6,-.2,-1.3],
    [87,-3,3,-.45,-2.06,-1.82,10,9,7],[77,-15,16,-1.8,2.65,1.6,10,9,8])
  if(name==='pinkie')p.push([66,-10,16,-2.3,1.42,.95,12])
  return support(h,p)
}

const handleRadius=1000*TOOLS.bat.r(.08),barRadius=15

export function toolDrive(h,name,obj){
  const ball=obj.type==='ball',w=obj.r/h.k
  // Compare the shaft with the hand at unit scale. Keep the thumb abducted
  // around a broad bar, using up to the B2 CMC glide during opposition.
  const bar=name==='bar',wide=bar?clip((w-handleRadius)/(barRadius-handleRadius)):0
  const narrow=w<handleRadius
  // On a narrow handle, flex the IP more and the MP less to meet the
  // handle on the radial side of the closed index tip.
  const thumb=ball?[42,9,12,17]:name==='bat'&&narrow?[26,6,6,42]:[49,8+13*wide,18,38]
  // Let the index pass before bringing the thumb under the shaft.
  const start=(bar||narrow) ? .76 : .4
  const s=ball?[-2,4,6,7]:[narrow?-9:-6,0,6,13]
  const patch=support(h,[...rim,...indexHead,[66,-16,-4,.25,-.45,-.95],[75,22,16,0,.6,1.1],[84,4,15,-.5,.55,.8]])
  const mps=ball?(name==='seam'?[19,18,22,24]:[24,22,29,31]):name==='batThick'?[13,19,24,20]:[41,45,43,33]
  return (h,t)=>{
    const {o}=command(h,t)
    const u=clip(t*7),mp=clip((t-.25)*3),pip=clip((t-.58)/.42)
    o.webLock=true;o.arch=obj.arch*u;o.peak*=.28;o.flesh*=.33;o.cover*=.55;o.joint*=.3
    o.web=o.fill=o.fold=o.press=0;o.smooth*=.35;o.support=patch(u)
    o.glide=command(h,1).o.glide*(.64+.36*wide)*u
    const a=h.open.map((r,i)=>{
      if(!i)return mix(mix(r,[0,23,0,0],u),thumb,clip((t-start)/(1-start)))
      const [m,p,d]=r.slice(1)
      return [s[i-1]*u,m+(mps[i-1]-m)*mp,p+(98-p)*pip,d+(65-d)*pip]
    })
    return {a,o}
  }
}

export const sides=['L','R'],D=Math.PI/180
export const amount=(p,s)=>p.fist[s]||p.grip[s]

export function overlay(p,delta){
  if(!delta)return p
  const out=p.clone()
  for(const s of sides){
    const k=s==='L'?1:-1,{wrist,elbow,shoulder}=delta[s]??{}
    if(wrist){
      const e=new Euler().setFromQuaternion(p.q['hand'+s],'YXZ')
      e.x+=wrist[0]*D;e.z+=k*wrist[1]*D;e.y+=k*wrist[2]*D
      out.q['hand'+s].setFromEuler(e)
    }
    if(elbow)out.q['foreArm'+s].multiply(new Q().setFromAxisAngle(new V(1,0,0),elbow*D))
    if(shoulder){
      const [x,y,z]=shoulder
      out.q['upperArm'+s].premultiply(new Q().setFromEuler(new Euler(x*D,k*y*D,k*z*D,'YXZ')))
    }
  }
  return out
}

export function buildHand(b,side,data,weld){
  const {who,seed,open,B}=data,k=who==='man'?1.3:1,F=frame(b,side)
  const {P,F:faces}=b.skinBase
  const unpack=a=>a.map(v=>new V(...v))
  const ds=data.ds.map(d=>({...d,axes:unpack(d.axes),pts:unpack(d.pts),dirs:unpack(d.dirs)}))
  const rest=[],v=[],labels=[],keys=[],weights=new Map()
  const skin=data[side].skin.map(([key,l,bytes,correction])=>{
    const fore=key<0,i=fore?~key:key
    const pt=new V().fromArray(P,3*i).sub(F.o)
    const src=new V(...F.c.map(a=>a.dot(pt)*1000))
    const p=rest[i]=src.clone()
    if(correction)p.add(new V(...correction))
    v[i]=new V()
    labels[i]=l
    const w=bytes.map(x=>[x>>8,(x&255)/255])
    weights.set(i,w);keys.push(i)
    return {fore,i,l,w,p,src}
  })
  const ridges=data[side].ridges.map(r=>({...r,n:new V(...r.n)}))
  const fs=[],tris=[]
  for(let j=0;j<faces.length;j+=3){
    const a=weld[faces[j]],b=weld[faces[j+1]],c=weld[faces[j+2]]
    if(!v[a]||!v[b]||!v[c]||a===b||a===c||b===c)continue
    const ids=[a,b,c],l=ids.map(i=>labels[i]).sort((x,y)=>x-y)[1]
    const t=new Triangle(v[a],v[b],v[c])
    const bind=new Triangle(rest[a],rest[b],rest[c]).getNormal(new V())
    fs.push(ids)
    tris.push(Object.assign(t,{ids,l,bind,w:ids.flatMap(i=>weights.get(i))}))
  }
  const tf=[fixed],tmp=new V(),cm={}
  // linked.js: remove the implicit axial turn before applying the coupled
  // twist. Compute both azimuths and elevations on this hand's own shaft.
  function opposition(q,d,blend){
    const u=d.dirs[0],v=u.clone().applyQuaternion(q)
    cm.flex=(Math.atan2(u.y,u.x)-Math.atan2(v.y,v.x))/deg
    cm.abduct=(Math.asin(v.z)-Math.asin(u.z))/deg
    cm.implicit=2*Math.atan2(u.dot(new V(q.x,q.y,q.z)),q.w)/deg
    cm.twist=.36*cm.flex-.43*cm.abduct
    q.multiply(turn(u,blend*(cm.twist-cm.implicit)))
  }
  const near=new Map(keys.map(i=>[i,new Set()]))
  for(const t of fs)for(const i of t)for(const j of t)if(i!==j)near.get(i).add(j)
  const ramp=x=>Math.min(1,Math.max(0,x))
  const ease=x=>ramp(x)**2*(3-2*ramp(x))
  const bell=x=>Math.exp(-x*x)
  // Restore thickness across the volar side of the metacarpal heads.
  // Use a continuous field across the webs, independent of dominant weights.
  for(const e of skin){
    const {p}=e,x=p.x/k,y=p.y/k,z=p.z/k
    const u=x+Math.max(-y-6,0)*.48
    e.press=new V(-ease((y-12)/12),0,-ease((32-y)/11))
      .multiplyScalar(k*bell((x-52)/13)*ease((y-3)/12)*ease((z-9)/10)*ease((39-y)/9))
    const index=ease((y-5)/10)
    // Support the volar web and the thin skin over the rotating hinges.
    const support=ease((z-6)/8)*ease((14-y)/7)*bell((u-67)/10)
    e.base=new V(-1.85,.42,.38).multiplyScalar(k*support)
    const ring=bell((x-98)/10)*bell((y+21)/8)
    const middle=bell((x-106)/10)*bell((y+6)/9)
    const little=bell((x-81)/9)*bell((y+33)/7)
    e.hinge=new V(-.55*ring,.25*ring,-2.15*ring-1.05*middle-.65*little)
      .multiplyScalar(k*ease((z-9)/7))
    e.hinge.addScaledVector(new V(-.6,-.24,.48),k*bell((x-122)/8)*bell((y+6)/7)*bell((z-15)/5))
    e.hinge.addScaledVector(new V(-.6,.32,.45),k*bell((x-116)/8)*bell((y+25)/8)*bell((z-14)/6))
    e.rim=new V(.3,.9,-.55).multiplyScalar(k*bell((x-68)/13)*bell((y-25)/7)*bell((z-1)/7))
    e.rim.addScaledVector(new V(-.4,.8,.4),k*bell((x-9)/7)*bell((y-19)/7)*ease(x/6))
    e.rim.addScaledVector(new V(-.2,1,-.6),k*bell((x-41)/13)*bell((y-42)/8)*bell((z-16)/9))
    e.rim.addScaledVector(new V(0,-.45,0),k*bell((x-46)/9)*bell((y-32)/6)*bell((z-31)/6))
    e.rim.addScaledVector(new V(-.6,0,0),k*bell((x-130)/7)*bell((y-25)/6)*bell((z-24)/4))
    // Keep the order of samples along the palmar PIP crease when the
    // two segments almost fold back onto one another.
    e.crease=k*(98.8-x)*bell((x-98.8)/4)*index*ease((z-12)/6)
    // The little knuckle is almost lost in the sloping dorsal contour.
    // Compensate only over the extensor side of the last two MP joints.
    e.knuckle=k*bell((z+1)/6)*(bell((y+24.5)/3.6)*bell((x-64)/10)
      +.55*bell((y+14)/4)*bell((x-76)/10))
    e.neighbors=Array.from(near.get(e.i))
    e.buf=new V()
    e.soft=e.fore?0:ease((x-15)/30)*(.035+.54*index*bell((x-98)/10)*ease((z-10)/8))
    const face=ease((z-5-.12*(u-70))/9)
    const palm=face*ease((u-54)/20)*ease((103-u)/19)*ease((37-y)/9)
    e.volar=new V(-palm*(4.7+1.1*index)*ease((u-60)/20),0,palm*(3.4+2.3*index)*bell((u-71)/14)).multiplyScalar(k)
    e.web=new V(-2.8*bell((x-91)/7)-.75*bell((x-81)/9),0,2*bell((x-69)/9))
      .multiplyScalar(index*ease((z-7-.13*(x-70))/7)*ease((37-y)/10)*k)
    // In the distal fold, restore the pad towards the interior of the curl.
    e.fill=new V(3.4*bell((x-119)/10),0,-3.4*bell((x-105)/9))
       .multiplyScalar(index*ease((z-14-.25*(x-95))/6)*ease((x-94)/10)*k)
  }
  // Linked arch, here with pivots taken from the fitted CMC ends.
  function arch(i,t,roll){
    if(!t||i<3)return fixed
    const base=new V(...data.ends[i-3]),axis=unit(sub(ds[i].pts[0],base))
    const across=axis.clone().cross(new V(0,0,1)).normalize()
    const f=i===4?t:t*.5
    const q=turn(across,8*f).multiply(turn(axis,-roll*f))
    const moved=axis.clone().applyQuaternion(q)
    const d=sub(base,base.clone().applyQuaternion(q))
      .addScaledVector(sub(moved,axis),.65).addScaledVector(moved,.55*f)
    return {q,d}
  }
  function pose(a,options={}){
    ds.forEach((d,i)=>{
      const h=a[i].map((x,j)=>i&&j?x-d.bent[j-1]:x)
      const {axes,pts}=d
      let parent=fixed
      for(let j=0;j<3;j++){
        const flex=options.lean&&i>=3?axes[1].clone().applyAxisAngle(new V(1,0,0),options.lean*(i===4?1:.5)*deg):axes[1]
        const q=j?turn(axes[2],h[j+1]):turn(axes[0],h[0]).multiply(turn(flex,h[1]))
        const p=pts[j]
        if(options.rotations)q.copy(options.rotations[i][j])
        if(!i&&!j)opposition(q,d,options.link??0)
        q.premultiply(parent.q)
        parent=tf[10*(i+1)+j+1]={q,d:place(p,parent).sub(p.clone().applyQuaternion(q))}
        // CMC gliding along the moving shaft. The entire thumb chain rides
        // on the same translation, preserving all lengths.
        if(!i&&!j&&options.glide)parent.d.addScaledVector(d.dirs[0].clone().applyQuaternion(q),k*options.glide)
      }
    })
    for(const {i,p,src,w,fore} of skin){
      v[i].copy(p)
      if(fore&&options.lock)continue
      for(const [l,s] of w)if(l)v[i].addScaledVector(tmp.copy(src).applyQuaternion(tf[l].q).add(tf[l].d).sub(src),s)
    }
    for(const {idx,par,n,peak,patch} of ridges){
      const q=tf[idx].q,r=tf[par].q,u=Math.max(0,(q.angleTo(r)-.18)/1.14)
      if(!u)continue
      const z=n.clone().applyQuaternion(q).add(tmp.copy(n).applyQuaternion(r)).normalize().multiplyScalar(peak*1000*Math.min(1.12,u**1.65))
      for(const [i,w] of patch)v[i]?.addScaledVector(z,w)
    }

    if(options.flesh)for(const e of skin)if(!e.fore)
      v[e.i].addScaledVector(e.volar,options.flesh).addScaledVector(e.fill,options.fill??options.flesh)
         .addScaledVector(e.press,options.press||0).addScaledVector(e.web,options.web||0)
    if(options.cover)for(const e of skin)if(!e.fore)
      v[e.i].addScaledVector(e.base,options.cover).addScaledVector(e.hinge,options.joint??options.cover)
        .addScaledVector(e.rim,options.edge??options.cover)
    if(options.peak)for(const e of skin)if(!e.fore){
      v[e.i].x+=options.peak*e.knuckle
      v[e.i].z-=options.peak*e.knuckle*.36
    }
    if(options.smooth)for(let n=0;n<4;n++){
      for(const {neighbors,buf,soft} of skin)if(soft){
        buf.setScalar(0)
        for(const j of neighbors)buf.add(v[j])
        buf.divideScalar(neighbors.length)
      }
      for(const {i,buf,soft} of skin)if(soft)v[i].lerp(buf,options.smooth*soft)
    }
    // Compress the soft surfaces on both sides of the radial fold.
    // Smooth, bounded approach along the normal of the sloping crease.
    if(options.fold)for(const i of keys){
      const p=v[i],x=p.x/k,y=p.y/k,z=p.z/k
      if(y<8||z<12||z>42)continue
      const u=(x-.7*z-(options.axis??44)-(options.tilt??.18)*(y-18))*.82
      const w=ease((x-48)/4)*ease((130-rest[i].x/k)/10)*ease((y-8)/7)*ease((32-y)/7)*ease((z-12)/8)*ease((42-z)/9)
      const d=options.fold*w*Math.tanh(u/4)*4*bell(u/9)*k
      p.x-=.82*d
      p.z+=.57*d
    }
    if(options.fold)for(const e of skin)if(!e.fore)
      v[e.i].x+=e.crease*options.fold*(.45)
    {
      // Always reset the two movable metacarpals, even on a return to rest.
      const transforms=[3,4].map(i=>arch(i,options.arch,options.roll))
      if(options.arch)for(const {i,p,l,fore} of skin){
        if(fore||p.x<0)continue
        const x=p.x/k,y=p.y/k
        const u=-y-.19*Math.max(0,x-65)
        const f=ease((x-72)/25)
        const index=(1-f)*ease((u-1)/12)+f*Number(l>=41)
        const little=(1-f)*ease((u-12)/12)+f*Number(l>=51)
        const z=v[i],q=z.clone(),scale=ease((x-5)/23)
        for(const [j,w] of [[0,index*(1-little)],[1,little]]){
          const T=transforms[j]
          if(w)z.addScaledVector(tmp.copy(q).applyQuaternion(T.q).add(T.d).sub(q),w*scale)
        }
      }
      for(let i=3;i<=4;i++){

        const T=tf[10*(i+1)]=transforms[i-3]
        for(let j=0;j<3;j++){
          const z=tf[11+10*i+j]
          z.d.applyQuaternion(T.q).add(T.d)
          z.q.premultiply(T.q)
        }
      }
    }
    if(options.peak)for(const {i,fore} of skin)if(!fore){
      const p=v[i]
      p.x-=options.peak*k*(who==='man'?.5:.72)*bell((p.y/k+19.4)/2.6)*ease((p.x/k-59)/9)*ease((90-rest[i].x/k)/10)*ease((9-rest[i].z/k)/6)
    }
    options.support?.(v)
    // Preserve orientation inside deep creases as well. Compare signed
    // area against the transported rest normal, then project along the
    // area gradients. The three vertex corrections sum to zero.
    if(options.lock){
      const n=new V(),ab=new V(),ac=new V(),g1=new V(),g2=new V(),g3=new V()
      const patch=tris.filter(t=>t.l>0||options.webLock&&t.ids.every(i=>rest[i].x>35*k))
      for(let j=0;j<12;j++){
        let moved=false
        for(const t of patch){
          n.setScalar(0)
          for(const [l,w] of t.w)n.addScaledVector(tmp.copy(t.bind).applyQuaternion(tf[l].q),w)
          n.normalize()
          ab.subVectors(t.b,t.a);ac.subVectors(t.c,t.a)
          tmp.crossVectors(ab,ac)
          const deficit=.09*tmp.length()-tmp.dot(n)
          if(deficit<=1e-7)continue
          g2.crossVectors(ac,n);g3.crossVectors(n,ab);g1.addVectors(g2,g3).negate()
          const gain=deficit/(g1.lengthSq()+g2.lengthSq()+g3.lengthSq())
          t.a.addScaledVector(g1,gain);t.b.addScaledVector(g2,gain);t.c.addScaledVector(g3,gain)
          moved=true
        }
        if(!moved)break
      }
    }

  }
  return {who,side,B,k,seed,open,ds,tf,pose,skin,keys,tris,v,F,labels}
}
