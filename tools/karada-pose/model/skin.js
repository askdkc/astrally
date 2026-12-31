import { BufferAttribute, Matrix3, Quaternion, Vector3 } from 'three'
import { armOf, armTurn, OVERHEAD_TURN } from './limits.js'
import { tissue } from './touch.js'

function smooth(x,a,b){
  const t=Math.min(1,Math.max(0,(x-a)/(b-a)))
  return t*t*(3-2*t)
}

// Browne 1990 supplies the overhead reference in limits.js. Intermediate
// rotation in this model's armOf gauge is an estimate for the bake only.
export const lateralTurn=up=>OVERHEAD_TURN*smooth(up,10,170)

// The bake constrains each degree using this piecewise linear interpolation.
// Ease only the first segment while the underarm surfaces are in contact.
export function lateralMix({up,head,turned},firstEase=0,step=15,count=12){
  const last=(count-1)*step,u=Math.max(0,Math.min(last,up))
  const i=Math.min(count-2,Math.floor(u/step)), phase=u/step-i
  const t=i?phase:phase*(1-firstEase*(1-phase)**2)
  const h=Math.abs(head)*smooth(up,0,6)
  const w=smooth(h,86,22)*smooth(up,180,last)
  const [inner,outer]=armTurn(up,0),centre=lateralTurn(up)
  const end=turned<centre?1:2
  const spin=smooth(Math.abs(turned-centre),0,end===1?inner+centre:outer-centre)
  return {i,a:w*(1-t),b:w*t,rest:1-w,end,spin}
}

// Detect stale vertex order, weights or rig at load time. The distribution
// manifest independently checks SHA-256 before allowing picture export.
export function skinStamp(base,body){
  function stamp(bytes){
    let hash=2166136261
    for(const b of bytes)hash=Math.imul(hash^b,16777619)
    return (hash>>>0).toString(16)
  }
  // The hands are far outside the shoulder correction, and hold.js smooths
  // their weights. Leave every vertex that moves with a hand out of the stamp.
  const hand=body.bones.map(b=>/^(wrist|finger|metacarpal)/.test(b.name)), J=[], W=[]
  for(let i=0;i<base.W.length;i+=4){
    if([0,1,2,3].some(k=>base.W[i+k]&&hand[base.J[i+k]]))continue
    J.push(i,...base.J.slice(i,i+4)); W.push(i,...base.W.slice(i,i+4))
  }
  return [stamp(new Uint8Array(base.P.buffer,base.P.byteOffset,base.P.byteLength)),stamp(new Uint32Array(J)),stamp(new Uint32Array(W)),
    stamp(new TextEncoder().encode(JSON.stringify([body.bones,body.rig])))]
}
function unpack(delta,scales,length){
  const bytes=Uint8Array.fromBase64?Uint8Array.fromBase64(delta):Uint8Array.from(atob(delta),c=>c.charCodeAt(0))
  if(bytes.length!==Math.ceil(length*scales.length/2)*3)throw Error('肩の皮膚データの長さが違います')
  const table=new Float32Array(length*scales.length)
  for(let i=0,j=0;i<table.length;i+=2,j+=3){
    const a=bytes[j]|(bytes[j+1]&15)<<8,b=(bytes[j+1]>>4)|bytes[j+2]<<4
    table[i]=(a-2048)*scales[Math.floor(i/length)]*.001
    table[i+1]=(b-2048)*scales[Math.floor((i+1)/length)]*.001
  }
  return table
}

// Both skin variants share the body coordinates, including UV duplicates.
// Index by absolute x so the right side needs no second set of shapes.
function correspondence(P,bind,ids){
  const lookup=new Int32Array(P.length/3).fill(-1)
  for(let i=0;i<P.length;i+=3){
    const x=Math.abs(P[i]),y=P[i+1],z=P[i+2]
    if(x<.018||x>.34||y<.15||y>.56)continue
    for(let k=0;k<ids.length;k++){
      const j=ids[k]*3
      if(Math.abs(bind[j]-x)<.00011&&Math.abs(bind[j+1]-y)<.00011&&Math.abs(bind[j+2]-z)<.00011){
        lookup[i/3]=k+(P[i]<0?ids.length:0)
        break
      }
    }
  }
  return lookup
}

function displace(P,base,link,delta){
  for(let k=0;k<link.length;k++){
    const row=link[k],i=row[0],j=row[1]
    P[i]=base[i]+delta[j]
    P[i+1]=base[i+1]+delta[j+1]
    P[i+2]=base[i+2]+delta[j+2]
  }
}
const links=map=>Array.from(map.keys()).filter(i=>map[i]>=0).map(i=>[3*i,3*map[i]])

// Six neighbours in bind space, including stationary neighbours near the rim.
// Same inverse-distance weights as Body.cling.
function clothLinks(P,bind,map){
  const result=[],near=[]
  for(let i=0;i<bind.length;i+=3)if(bind[i+1]>.06&&bind[i+1]<.66)near.push(i)
  for(let i=0;i<P.length;i+=3){
    if(P[i+1]<.10||P[i+1]>.61)continue
    const best=[]
    for(const j of near){
      const d=(P[i]-bind[j])**2+(P[i+1]-bind[j+1])**2+(P[i+2]-bind[j+2])**2
      if(best.length===6&&d>=best[5][0])continue
      best.push([d,map[j/3]]);best.sort((a,b)=>a[0]-b[0]);best.length=Math.min(6,best.length)
    }
    if(!best.some(([,j])=>j>=0)||best[0][0]>.055**2)continue
    const sum=best.reduce((s,[d])=>s+1/(d+1e-5),0)
    result.push([i,best.filter(([,j])=>j>=0).map(([d,j])=>[j*3,1/(d+1e-5)/sum])])
  }
  return result
}

// Transfer a fraction of the blended influence to one neighbour. Express
// that LBS weight change in pre-skin coordinates so all consumers (including
// UV copies, contact points and garments) can keep their original matrices.
export function shoulderWeights(body,base,ids,sign){
  const side=sign>0?'L':'R',socket=body.H[body.ix['upperarm01.'+side]]
  const rows=[]
  for(const [j,i] of ids.entries()){
    const p=new Vector3().fromArray(base.P,3*i),x=p.x/socket.x,y=(socket.y-p.y)/socket.x
    const flank=smooth(x,.59,.85)*smooth(x,1.04,.89)*smooth(y,.32,.62)*smooth(y,1.24,.89)
    const amount=flank*.36
    if(!amount)continue
    const by=[]
    for(let k=4*i;k<4*i+4;k++)if(base.W[k]){
      const name=body.bones[base.J[k]].name
      by.push([body.ix[sign<0?name.replace(/\.L$/,'.R'):name],base.W[k]/255])
    }
    p.x*=sign
    rows.push({p,by,j:3*j,amount,to:body.ix.spine01})
  }
  const r=new Matrix3(),a=new Vector3(),v=new Vector3()
  return (target,start,up,share=1)=>{
    const gain=share*smooth(up,0,37)*smooth(up,105,55)
    if(!gain)return
    for(const {p,by,j,amount,to} of rows){
      a.copy(p).applyMatrix4(body.m[to])
      const t=r.elements
      t.fill(0)
      for(const [bone,w] of by){
        const m=body.m[bone],e=m.elements
        a.addScaledVector(v.copy(p).applyMatrix4(m),-w)
        for(let c=0;c<9;c++)t[c]+=w*e[c+Math.floor(c/3)]
      }
      a.applyMatrix3(r.invert()).multiplyScalar(amount*gain)
      target[start+j]+=a.x;target[start+j+1]+=a.y;target[start+j+2]+=a.z
    }
  }
}

const shoulder={
  step:15,sides:[['L',1],['R',-1]],mirror:correspondence,weights:shoulderWeights,
  landmarks:body=>body.rig.marks,frame:'bladebone',parent:'spine01',
  coordinates(body,chest,s,sign){
    const q=new Quaternion().setFromRotationMatrix(body.m[body.ix['armbone.'+s]])
    return armOf(q.premultiply(chest).multiply(body.A['upperArm'+s]),sign)
  },
  blend:lateralMix
}
// The 93 samples share the 18 lateral keys from 90 through 165 degrees.
// Decode once per body type. The hot path visits at most 2 x 2 x 2 keys.
const sideIndex=up=>up<90?93+up/5:75+(up-90)/5
function directionGrid(data,stamp,ids,baseKeys){
  if(data.stamp.join()!==stamp.join()||data.ids.join()!==ids.join()||
     data.scales.length!==75||data.scales.some(v=>!(v>0&&v<1))||
     data.rows.map(r=>r[0]).join()!=='60,75,90,105,120,135,150,165,172,180')
    throw Error('肩の追加データの照合不一致')
  const n=ids.length*3,values=unpack(data.delta,data.scales,n)
  const rows=data.rows.map(([up,samples])=>{
    if(samples.length!==(up===180?1:4))throw Error('挙上面の数が違います')
    const planes=samples.map(([head,index,marks])=>{
      const side=index===-1
      const keys=side?baseKeys.map(track=>track[up/15]):Array.from({length:up<90?1:3},(_,i)=>values.subarray((index+i)*n,(index+i+1)*n))
      if(!Number.isFinite(head)||keys.some(k=>k?.length!==n)||marks.length!==3||!marks.every(p=>p.length===3&&p.every(Number.isFinite)))
        throw Error('肩の標点・変位の形式が違います')
      return {head,keys,index:side?sideIndex(up):index,marks:marks.map(p=>new Vector3(...p).multiplyScalar(.001))}
    })
    return {up,planes}
  })
  return rows
}

export function samplesAt({head,up,turned},rows,sideKeys){
  const i=up<165?Math.max(0,Math.floor((up-60)/15)):up<172?7:8
  const a=rows[i],b=rows[i+1],t=Math.max(0,Math.min(1,(up-a.up)/(b.up-a.up)))
  const parts=[]
  function pair({planes},w){
    if(!w)return
    if(planes.length===1){parts.push([planes[0],w]);return}
    const [rear,side,forward,across]=planes
    let left,right,x=head
    if(x<rear.head||x>across.head){
      // Continue around the back of the pole without a seam at ±180.
      if(x<0)x+=360
      left=across;right=rear
    }else if(x<0){left=rear;right=side}
    else if(x<60){left=side;right=forward}
    else{left=forward;right=across}
    const span=right.head-left.head
    const h=Math.min(1,(x-left.head)/(span<0?360+span:span))
    if(h<1)parts.push([left,w*(1-h)])
    if(h>0)parts.push([right,w*h])
  }
  pair(a,1-t);pair(b,t)
  if(up<60){
    const horizontal=parts.find(([p])=>p.head===0)
    if(horizontal){
      const w=horizontal[1]*(60-up)/15
      horizontal[1]-=w
      parts.push([sideKeys[3],w])
    }
  }
  const [inner,outer]=armTurn(up,head)
  let lateral=0
  for(const [p,w] of parts)if(!p.head)lateral+=w
  const centre=lateralTurn(up)*lateral+(outer-inner)*.5*(1-lateral)
  const end=turned<centre?1:2
  const spin=smooth(Math.abs(turned-centre),0,end===1?inner+centre:outer-centre)
  // A turn behind the allowed arc can change scapular orientation much
  // faster than a degree of heading. Spread that falloff to the rear.
  const rear=smooth(-head,30,65)*smooth(180+head,0,50)*smooth(up,180,172)
  return {parts,end,spin,rear}
}

// A change to the shoulder girdle independent of the arm (e.g. shrugging)
// can move the socket far outside the baked shape.
function matchMarks(pose,parts,rear=0){
  let error=0
  for(let i=0;i<pose.length;i++){
    let x=0,y=0,z=0
    for(const [sample,w] of parts){
      const p=sample.marks[i]
      x+=w*p.x;y+=w*p.y;z+=w*p.z
    }
    const q=pose[i]
    error=Math.max(error,(q.x-x)**2+(q.y-y)**2+(q.z-z)**2)
  }
  return smooth(Math.sqrt(error),.031+.028*rear,.005)
}

function accumulate(buffer,start,parts,weight,end,spin){
  for(const [{keys},w] of parts){
    const centre=keys[0],other=keys[end],gain=weight*w
    if(!gain)continue
    if(!other||!spin){
      for(let j=0;j<centre.length;j++)buffer[start+j]+=gain*centre[j]
    }else{
      const a=gain*(1-spin),b=gain*spin
      for(let j=0;j<centre.length;j++)buffer[start+j]+=a*centre[j]+b*other[j]
    }
  }
}

export function lateralSkin(base,{ids,delta,marks,tangent,firstEase,stamp,scales},joint=shoulder){
  const expected=marks.map(row=>row.map(xyz=>new Vector3(...xyz).multiplyScalar(.001)))
  const length=ids.length*3, map=joint.mirror(base.P,base.P,ids), rows=links(map)
  const packed=unpack(delta,scales,length)
  const tracks=[0,1,2].map(end=>marks.map((_,i)=>{
    const j=(end*marks.length+i)*length
    return packed.subarray(j,j+length)
  }))
  const side=expected.map((marks,i)=>({head:0,index:sideIndex(i*15),marks,keys:tracks.map(r=>r[i])}))
  let grid,fade=0,revision=0
  // Only bind information is shared. Each solver owns its correction buffer.
  function create(body){
    const offsets=new Float32Array(2*length),points={...base,P:base.P.slice(),lateral:create}
    const compatible=stamp.join()===skinStamp(base,body).join()
    if(!compatible)console.warn('皮膚補正を停止。頂点・重み・骨格の照合不一致')
    const reweight=compatible&&joint.sides.map(([,sign])=>joint.weights(body,base,ids,sign))
    let relief
    let seen=-1,seenRevision=-1,mix,soft,balls,version="full"
    const local=body.m[0].clone(),actual=joint.landmarks(body).map(()=>new Vector3())
    function current(){
      if(seen===body.count&&seenRevision===revision)return points
      seen=body.count;seenRevision=revision
      const chest=new Quaternion().setFromRotationMatrix(body.m[body.ix[joint.parent]]).invert()
      mix=joint.sides.map(([s,sign],k)=>{
        const pose=joint.coordinates(body,chest,s,sign)
        const part=create.mix && (relief??=[create.mix(),create.mix()])[k]
        if(part){part.reset();part.angle=pose}
        const m=joint.blend(pose,firstEase,joint.step,marks.length)
        const start=k*length
        offsets.fill(0,start,start+length)
        if(!compatible||version==='now')return {...m,rest:1,a:0,b:0}
        const blend=fade*smooth(pose.up,45,60)
        local.copy(body.m[body.ix[joint.parent]]).invert().multiply(body.m[body.ix[joint.frame+'.'+s]])
        for(const [i,[x,y,z]] of joint.landmarks(body).entries()){
          actual[i].set(sign*x,y,z).applyMatrix4(local)
          actual[i].x*=sign
        }
        let gain=0
        if(blend<1&&m.rest<1){
          const t=m.b/(m.a+m.b)
          const parts=[[side[m.i],1-t],[side[m.i+1],t]]
          gain=(1-blend)*(m.a+m.b)*matchMarks(actual,parts)
          if(version==='full'){accumulate(offsets,start,parts,gain,m.end,m.spin);part?.accumulate(parts,gain,m.end,m.spin)}
        }
        if(blend){
          const {parts,end,spin,rear}=samplesAt(pose,grid,side)
          const w=blend*matchMarks(actual,parts,rear)
          gain+=w
          if(version==='full'){accumulate(offsets,start,parts,w,end,spin);part?.accumulate(parts,w,end,spin)}
        }
        if(sign<0)for(let j=start;j<start+length;j+=3)offsets[j]*=-1
        reweight[k](offsets,start,pose.up,gain)
        const t=m.a+m.b?m.b/(m.a+m.b):0
        m.rest=1-gain;m.a=gain*(1-t);m.b=gain*t
        return m
      })
      displace(points.P,base.P,rows,offsets)
      return points
    }
    // Post-solve distance readout. Never feed a changed contact back into
    // clear(): its collision model is part of the fixed joint solution.
    function contacts(){
      current()
      if(!compatible||version==='now')return {soft:body.soft,count:body.count}
      if(!soft){
        soft=tissue(body);balls=[]
        for(const [name,ids] of Object.entries(tangent)){
          for(const [k,index] of ids.entries()){
            const q=soft[name].data[k],id=map[index]
            if(id<0)continue
            // These balls predate roundFold. Follow the current weights of
            // each recovered contact point, including the short anterior edge.
            q.by=[]
            for(let j=index*4;j<index*4+4;j++)if(base.W[j]){
              q.by.push([body.m[base.J[j]].elements,base.W[j]/255])
            }
            balls.push([q,q.x,q.y,q.z,id*3])
          }
        }
      }
      for(const [q,x,y,z,j] of balls){q.x=x+offsets[j];q.y=y+offsets[j+1];q.z=z+offsets[j+2]}
      return {soft,count:body.count}
    }
    function patch(P,cloth=false){
      const ref=P.slice(),row=cloth?clothLinks(P,base.P,map):links(joint.mirror(P,base.P,ids))
      return {
        ids:row.map(([i])=>i/3),
        apply(target=P,ver=version){
          if(ver!==version){seen=-1;version=ver}
          current()
          if(!cloth)displace(target,ref,row,offsets)
          else for(let r=0;r<row.length;r++){
            const i=row[r][0],near=row[r][1]
            let x=ref[i],y=ref[i+1],z=ref[i+2]
            for(let k=0;k<near.length;k++){
              const j=near[k][0],w=near[k][1]
              x+=w*offsets[j];y+=w*offsets[j+1];z+=w*offsets[j+2]
            }
            target[i]=x;target[i+1]=y;target[i+2]=z
          }
          return mix
        }
      }
    }
    return {current,contacts,patch,offsets,get relief(){return relief},get revision(){return revision},get version(){return version},
      set version(v){
        if(!['now','weight','full'].includes(v))throw Error('皮膚の種類が違います')
        if(version!==v){version=v;seen=-1}
      }}
  }
  create.track=mix=>{create.mix=mix;revision++}
  create.install=(data,initial=1)=>{
    grid=directionGrid(data,stamp,ids,tracks)
    create.progress(initial)
  }
  create.progress=t=>{if(grid){fade=smooth(t,0,1);revision++}}
  return create
}

// Compute area-weighted normals in the posed patch. Convert each back with
// the inverse of the exact blended matrix used by the Three vertex shader.
function patchNormals(g,ids,bind,original){
  const {position,skinIndex,skinWeight,normal}=g.attributes
  const F=g.index.array,keys=new Map(),vertices=[],tri=[],lookup=[]
  function vertex(i){
    if(lookup[i])return lookup[i]
    const influences=[]
    for(let j=0;j<4;j++){
      const w=skinWeight.getComponent(i,j)
      if(w)influences.push({bone:skinIndex.getComponent(i,j),w})
    }
    const v={i,influences,at:new Vector3(),r:new Matrix3()}
    vertices.push(v)
    return lookup[i]=v
  }
  const local=ids.map(i=>{
    const key=bind.subarray(i*3,i*3+3).join()
    if(!keys.has(key))keys.set(key,new Vector3())
    const v=vertex(i)
    v.sum=keys.get(key)
    v.base=new Vector3().fromBufferAttribute(original,i)
    v.side=bind[i*3]<0?1:0
    return v
  })
  for(let i=0;i<F.length;i+=3){
    if(!lookup[F[i]]?.sum&&!lookup[F[i+1]]?.sum&&!lookup[F[i+2]]?.sum)continue
    tri.push({a:vertex(F[i]),b:vertex(F[i+1]),c:vertex(F[i+2])})
  }
  const x=new Vector3(),y=new Vector3(),pos=position.array
  return (m,mix)=>{
    for(const v of vertices){
      // Form the affine transform just once. Its linear part is also the
      // transform needed to return the normal to bind space below.
      let a=0,b=0,c=0,d=0,e=0,f=0,g=0,h=0,i=0,tx=0,ty=0,tz=0
      const inf=v.influences
      for(let k=0;k<inf.length;k++){
        const {bone,w}=inf[k],r=m[bone].elements
        a+=w*r[0];b+=w*r[1];c+=w*r[2]
        d+=w*r[4];e+=w*r[5];f+=w*r[6]
        g+=w*r[8];h+=w*r[9];i+=w*r[10]
        tx+=w*r[12];ty+=w*r[13];tz+=w*r[14]
      }
      const j=v.i*3,u=pos[j],s=pos[j+1],t=pos[j+2]
      v.at.set(u*a+s*d+t*g+tx,u*b+s*e+t*h+ty,u*c+s*f+t*i+tz)
      if(v.sum){
        v.sum.setScalar(0)
        v.r.set(a,d,g,b,e,h,c,f,i)
      }
    }
    for(const {a,b,c} of tri){
      x.subVectors(b.at,a.at).cross(y.subVectors(c.at,a.at))
      a.sum?.add(x);b.sum?.add(x);c.sum?.add(x)
    }
    for(const v of local){
      const weight=1-mix[v.side].rest
      x.copy(v.sum).applyMatrix3(v.r.invert()).normalize()
      const result=weight===1?x:y.copy(v.base).lerp(x,weight).normalize()
      normal.setXYZ(v.i,result.x,result.y,result.z)
    }
    normal.needsUpdate=true
  }
}

const patches=new WeakMap()
// Comparison and thumbnail meshes start with shared geometry. Detach the
// two changing attributes before the first draw of each instance.
export function drawSkin(person,copy=person,includeSkin=false){
  const {body}=copy
  for(const source of person.parts){
    const part=copy===person?source:copy.parts.get(source)
    const u=source.userData,cloth=/^(shirt|sportsuit)$/.test(u.name)
    if(!part||(!source.visible&&!(includeSkin&&u.face))||(!cloth&&u.name!=='skin'))continue
    let record=patches.get(part)
    if(!record){
      const src=source.geometry
      const g=part===source?src:part.geometry=src.clone()
      const base=patches.get(source)?.base??{position:src.attributes.position,normal:src.attributes.normal}
      const bind=(u.dollPos??base.position).array
      const patch=body.skinSheet.patch(bind,cloth)
      g.setAttribute('position',new BufferAttribute(bind.slice(),3))
      g.setAttribute('normal',new BufferAttribute(new Float32Array(bind.length),3))
      const normal=patchNormals(g,patch.ids,bind,base.normal)
      record={base,normal,patch,position:g.attributes.position,stamp:-1}
      patches.set(part,record)
    }
    const g=part.geometry,{base,position,patch,normal}=record
    const ref=u.dollPos?(source.geometry.drawRange.count===Infinity?u.dollPos:u.clothedPos):base.position
    g.setAttribute('position',position)
    if(record.stamp===body.count&&record.revision===body.skinSheet.revision&&record.version===body.skinSheet.version&&ref===record.ref)continue
    if(record.ref!==ref){
      record.ref=ref
      position.array.set(ref.array)
      g.setDrawRange(0,source.geometry.drawRange.count)
    }
    const mix=patch.apply(position.array)
    if(ref===u.clothedPos)for(const i of patch.ids)for(let j=i*3;j<i*3+3;j++)position.array[j]+=ref.array[j]-u.dollPos.array[j]
    position.needsUpdate=true
    const N=g.attributes.normal
    if(record.stamp===-1)for(let i=0;i<N.count;i++)N.setXYZ(i,base.normal.getX(i),base.normal.getY(i),base.normal.getZ(i))
    normal(body.m,mix)
    record.version=body.skinSheet.version
    record.revision=body.skinSheet.revision
    record.stamp=body.count
  }
}

// Camera +Z points back to the viewer. Use the optical axis even for
// off-centre framing, orthographic cameras and frames rendered offscreen.
export function light(sun, camera, root, key, settle) {
  const dir = camera.getWorldDirection(new Vector3()).negate()
  const yaw = Math.atan2(dir.x, dir.z), c = Math.cos(yaw), s = Math.sin(yaw)
  const { x, z } = root
  sun.target.position.set(x, .8, z)
  sun.position.set(x + (1.6*c + 3.2*s), 4.6, z + (3.2*c - 1.6*s))
  if (!sun.castShadow) return

  // The old renderer already drew a shadow pass on every orbit frame.
  // Reuse only an unchanged caster set. Limit lag to one sub-texel step
  // (~1 mm on the floor at 2 m height), never on export or at front.
  const old = sun.userData.shadow
  const same = key != null && old?.key === key && x === old.x && z === old.z
  const delta = same ? Math.abs(yaw - old.yaw) : Infinity
  const skip = yaw !== 0 && delta < .0005 && !old.pending && settle
  sun.shadow.autoUpdate = false
  sun.shadow.needsUpdate = !(delta === 0 || skip)
  if (sun.shadow.needsUpdate) sun.userData.shadow = { key, x, z, yaw }
  else if (skip && delta) { old.pending = true; settle() }
}

// The renderer needs the immutable bind coordinates after drawSkin has
// replaced the live position attribute with the current S3b correction.
export const bindPosition = mesh => (mesh.userData.dollPos ?? patches.get(mesh)?.base.position ?? mesh.geometry.attributes.position).array
export { clothLinks }
