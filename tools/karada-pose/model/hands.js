// The drawn hands: skin, bones and grips. CC0-1.0. The pose and its file format stay the same.
import {Vector3 as V, Matrix4, Triangle} from 'three'
import {handShapes,handOf,occupied,TOOLS} from './hold.js'
import {GIVE} from './grip.js'
import {bindPosition} from './skin.js'
import {unpack} from './codec.js'
import {buildHand,command,spec,toolDrive,overlay,amount,sides,clip} from './hand-shapes.js'

const sha256=async b=>Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',b)),x=>x.toString(16).padStart(2,'0')).join('')
const requireValue=x=>{if(!x)throw Error('Invalid hand data')}
const vector=(a,n)=>Array.isArray(a)&&a.length===n&&a.every(Number.isFinite)
export function validate(data){
  requireValue(data.version===1&&data.base==='hf2b3-fist'&&data.rows)
  for(const who of ['woman','man']){
    const rig=data[who]
    requireValue(rig.who===who&&rig.ds.length===5)
    for(let size=15;size<=70;size++)if(size!==30)requireValue(rig.widths[size]?.object)
    for(const name of [...handShapes,'bar','bat','ball','seam',...Object.keys(rig.widths)]){
      const path=rig.paths[name]??rig.widths[name]
      requireValue(path.a.length===5&&path.a.every(a=>vector(a,4)))
      if(!path.object||['bat','bar'].includes(name)){
        requireValue(vector(path.map,101)&&path.map[0]===0&&path.map[100]===100&&vector(path.stop,5))
        requireValue(path.map.every((x,i,a)=>!i||x>=a[i-1]))
      }
    }
    for(const s of sides)requireValue(rig[s].skin.length===1843&&rig[s].skin.every(([key,l,w])=>
      Number.isInteger(key)&&(key<0?~key:key)<14517&&Number.isInteger(l)&&w.reduce((a,x)=>a+(x&255),0)===255))
  }
  for(const [id,row] of Object.entries(data.rows)){
    requireValue(/^\d+$/.test(id)&&/^[a-f0-9]{64}$/.test(row.sha256))
    for(const who of ['woman','man'])for(const [s,d] of Object.entries(row[who]??{})){
      const max=id==='1086'?10:5
      requireValue(sides.includes(s)&&Object.keys(d).every(k=>['shape','grip','blend','elbow','wrist','shoulder','fingers'].includes(k)))
      for(const key of ['wrist','shoulder'])if(d[key])requireValue(vector(d[key],3)&&d[key].every(x=>Math.abs(x)<=max))
      if(d.elbow!==undefined)requireValue(Number.isFinite(d.elbow)&&Math.abs(d.elbow)<=max)
      if(d.grip!==undefined)requireValue(Number.isFinite(d.grip)&&Math.abs(d.grip)<=1)
      if(d.shape)requireValue(['bar','bat','flat'].includes(d.shape))
      if(d.blend)requireValue(vector(d.blend,2)&&d.blend[1]>0)
      for(const [i,a] of Object.entries(d.fingers??{}))requireValue(/^[0-4]$/.test(i)&&vector(a,4))
    }
  }
  return data
}
const key=(p,i)=>p[3*i]+','+p[3*i+1]+','+p[3*i+2]
function rigFor(b,data){
  const P=b.skinBase.P,index=new Map()
  const weld=Array.from({length:P.length/3},(_,i)=>{
    const id=key(P,i)
    if(!index.has(id))index.set(id,i)
    return index.get(id)
  })
  const hands={}
  for(const s of sides){
    const h=hands[s]=buildHand(b,s,data,weld)
    h.drives=new Map()
    h.data=data
    h.base=new Matrix4().makeBasis(...h.F.c).setPosition(h.F.o)
    h.inverse=h.base.clone().invert()
    h.normals=[]
    h.positions=[]
    h.lookup=new Map()
    for(const e of h.skin){
      h.normals[e.i]=new V()
      if(e.fore)continue
      h.positions[e.i]=new V()
      h.lookup.set(key(P,e.i),e.i)
    }
  }
  return {hands,weld,data}
}

function sample(h,name,g,fingers){
  const width=typeof name==='number',type=width?'bar':name
  const path=width?h.data.widths[name]:h.data.paths[name]
  let drive=h.drives.get(name)
  if(!drive){
    drive=path.object?toolDrive(h,type,path.object):name==='fist'?command:spec(h,name).drive
    h.drives.set(name,drive)
  }
  if(g>=1&&!fingers)return {a:path.a,o:drive(h,1).o}
  const t=clip(g)*100,n=Math.min(99,Math.floor(t))
  const x=path.map[n]+(path.map[n+1]-path.map[n])*(t-n),m=Math.min(99,Math.floor(x))
  const a=drive(h,m/100).a,next=drive(h,(m+1)/100).a
  for(let i=0;i<5;i++)for(let j=0;j<4;j++){
    const end=path.a[i][j],stop=path.stop[i]
    const y=m>=stop?end:a[i][j],z=m+1>=stop?end:next[i][j]
    let v=y+(z-y)*(x-m)
    if(fingers?.[i]){
      const d=h.ds[i],bias=i&&j?d.bent[j-1]:0
      v=Math.max(d.low[j]+bias,Math.min(d.high[j]+bias,v+fingers[i][j]))
    }
    a[i][j]=v
  }
  return {a,o:drive(h,x/100).o}
}
function shape(p,s,d,saved){
  let g=amount(p,s),name=p.handName(s)||'fist'
  if(occupied(p,s)){
    const {tool,size,way}=p.tool
    name=way==='seam'?'seam':tool==='bar'&&Math.round(size)!==30?Math.max(15,Math.min(70,Math.round(size))):tool
    g=1
  }else if(d?.grip!==undefined&&saved){
    g=clip(g/saved*(saved+d.grip))
    if(d.shape){
      name=d.shape
      if(name!=='flat')g=g<.91?g*.97/.91:1-(1-g)/3
    }
  }
  return {name,g,fingers:d?.fingers}
}
// F1 switches from the named branch back to an ordinary grip at 25%.
// Meet that branch continuously at release without changing stored values.
function local(h,input,p){
  const {name,g,fingers}=input
  const release=p?.fist[h.side]&&!p.tool&&g<.2?clip(1-g/.2):0
  const signature=JSON.stringify([name,g,fingers,release,release&&p.grip[h.side]])
  if(signature===h.signature)return
  const {a,o}=sample(h,name,g,fingers)
  if(release){
    const open=sample(h,'fist',Math.min(p.grip[h.side],.1))
    a.forEach((r,i)=>r.forEach((x,j)=>r[j]+=release*(open.a[i][j]-x)))
    for(const k in o)if(typeof o[k]==='number')o[k]+=release*(open.o[k]-o[k])
  }
  h.pose(a,o)
  const x=new V(),y=new V()
  for(const i of h.keys)h.normals[i].setScalar(0)
  for(const t of h.tris){
    x.subVectors(t.b,t.a).cross(y.subVectors(t.c,t.a)).multiplyScalar(h.F.flip)
    for(const i of t.ids)h.normals[i].add(x)
  }
  for(const e of h.skin)if(!e.fore){
    h.positions[e.i].subVectors(h.v[e.i],e.p).multiplyScalar(.001)
    h.normals[e.i].transformDirection(h.base)
  }
  h.signature=signature
}
function fade(p,source,d){
  // C1 deltas have a short envelope. New wrist offsets stay fixed along
  // the whole grasp, including per-hand edits and asymmetric endpoints.
  const [hold,width]=(d.L??d.R).blend??[0,12]
  const gap=Math.max(...Object.keys(d).map(s=>Math.abs(amount(p,s)-amount(source,s))))
  const w=clip(1-(gap*200-hold)/width)
  if(!w)return
  const result={}
  for(const [s,row] of Object.entries(d)){
    const r=result[s]={}
    if(row.wrist)r.wrist=row.wrist.map(x=>x*w)
    if(row.fingers)r.fingers=Object.fromEntries(Object.entries(row.fingers).map(([i,a])=>[i,a.map(x=>x*w)]))
  }
  return result
}
// Exported pose-frame/1 and earlier saved entries have no mirror flag.
// Infer it once on import by comparing the original arm orientations.
function reflected(item,p){
  const error=ref=>sides.reduce((d,s)=>d+['upperArm','foreArm','hand'].reduce((sum,k)=>
    sum+p.q[k+s].angleTo(ref.q[k+s]),0),0)
  return error(item.reflected)+1e-5<error(item.saved)
}
function choose(registered,who,p,mirror){
  const item=registered.get(p.source[0])?.[who]
  if(!item||p.tool)return {}
  if(mirror==null)mirror=reflected(item,p)
  const source=mirror?item.reflected:item.saved
  let d=mirror?item.mirror:item.delta
  if(item.fade)d=fade(p,source,d)
  else if(Object.keys(d).some(s=>p.handName(s)!==source.handName(s))){
    // Choosing an explicit new preset overrides only that hand.
    d=Object.fromEntries(Object.entries(d).filter(([s])=>p.handName(s)===source.handName(s)))
  }
  return {d,source}
}
function poseHands(rig,p,state){
  for(const s of sides){
    const input=shape(p,s,state.d?.[s],state.source&&amount(state.source,s))
    local(rig.hands[s],input,p)
  }
}

// F1's 25% release point is shared by both paths. The former ordinary
// grip scale stopped at 100/260, clipping shelf values such as 0.84.
// Span the rest of the stored [0,1] interval without changing the codec.
function slider(current,s){
  const start=25/260,scale=(1-start)/75
  return {
    get(){
      const p=current()
      if(p.fist[s]||occupied(p,s)||p.grip[s]<=start)return p.gripPercent(s)
      return 25+(p.grip[s]-start)/scale
    },
    set(v){
      const p=current()
      if(p.fist[s]||occupied(p,s)||v<=25)p.setGripPercent(s,v)
      else p.grip[s]=clip(start+(v-25)*scale)
    }
  }
}
export function create(data){
  const registered=new Map(),cache=new WeakMap(),pickerCache=new WeakMap()
  const entries=new Map(Object.entries(data.rows).map(([n,r])=>['lib/'+n.padStart(4,'0'),r]))
  async function rows(list){
    await Promise.all(list.map(async row=>{
      const entry=entries.get(row.source)
      if(!entry)return
      registered.delete(row.source)
      if(await sha256(new TextEncoder().encode(JSON.stringify(row)))!==entry.sha256)return
      const record={}
      for(const who of ['woman','man'])if(entry[who]){
        const saved=unpack(row,who),delta=entry[who]
        const mirror=Object.fromEntries(Object.entries(delta).map(([s,d])=>[s==='L'?'R':'L',d]))
        record[who]={saved,reflected:saved.mirror(),delta,mirror,fade:!!entry.fade}
      }
      registered.set(row.source,record)
    }))
  }
  function rig(b,who){
    if(!cache.has(b))cache.set(b,rigFor(b,data[who]))
    return cache.get(b)
  }
  function present(b,who,p,mirror=false){
    const r=rig(b,who),state=choose(registered,who,p,mirror)
    b.solve(overlay(p,state.d))
    poseHands(r,p,state)
    return r
  }
  // The comparison owns the two arm poses and offsets. Both figures use
  // the editor's selected hand, including unmarked shelf grips.
  function comparison(b,who,p,mirror){
    const r=rig(b,who)
    poseHands(r,p,choose(registered,who,p,mirror))
    return r
  }
  function changed(who,p,mirror,frame){
    const ref=registered.get(p.source[0])?.[who]
    if(ref)return (mirror?ref.reflected:ref.saved).handKey()!==p.handKey()
    if(!p.source[0]?.startsWith('lib/')||!frame?.make)return false
    const raw=frame.make(who)
    return (mirror?raw.mirror():raw).handKey()!==p.handKey()
  }
  function picker(me,mirror){
    // The shared picker creates its own Body. Give that one a private,
    // mutable surface in the same wrist coordinates as the GPU patch.
    let info=pickerCache.get(me)
    if(!info){
      const base=me.body.skinBase
      const surface={...base,lateral:b=>{
        const view={...base,P:base.P.slice(),J:base.J.slice(),W:base.W.slice()}
        const sheet={current:()=>view}
        const solve=b.solve.bind(b)
        b.solve=p=>{
          const result=solve(p),r=rig(b,me.who)
          poseHands(r,p,choose(registered,me.who,p,info.mirror))
          for(const s of sides){
            const h=r.hands[s],id=b.ix['wrist.'+s]
            for(const [i,j] of r.weld.entries())if(h.positions[j]){
              point(b,h,j).toArray(view.P,3*i)
              view.J[i*4]=id;view.W.set([255,0,0,0],i*4)
            }
          }
          return result
        }
        return sheet
      }}
      info={made:me.made,body:{flesh:surface}}
      pickerCache.set(me,info)
    }
    info.mirror=mirror
    return info
  }
  function mirrored(who,p){
    const item=registered.get(p.source[0])?.[who]
    return !!item&&reflected(item,p)
  }
  return {rows,present,picker,comparison,slider,changed,mirrored,has:id=>entries.has(id),pro:id=>entries.get(id)?.pro,
    attach:(b,who)=>plans(b,rig(b,who)),render,geometry,
    state:(who,p,mirror)=>choose(registered,who,p,mirror)}
}

// Return the bind-space position for one rigid wrist weight. Mixed vertices
// retain their original forearm contribution in wrist coordinates.
const temp=new V(),v=new V(),u=new V(),inv=new Matrix4()
function point(b,h,i){
  const {P,J,W}=b.skinBase,wrist=b.ix['wrist.'+h.side],m=b.m[wrist]
  v.fromArray(P,3*i)
  u.copy(h.positions[i]).applyMatrix4(h.base).sub(h.F.o).add(v)
  for(let j=4*i;j<4*i+4;j++)if(W[j]&&J[j]!==wrist&&!b.bones[J[j]].name.startsWith('finger')){
    temp.copy(v).applyMatrix4(b.m[J[j]]).applyMatrix4(inv.copy(m).invert()).sub(v)
    u.addScaledVector(temp,W[j]/255)
  }
  return u
}
function patch(g,bind,rig,b,bones){
  const out=g.clone(),{skinIndex:J,skinWeight:W}=out.attributes,rows=[],boneRows=[]
  for(const s of sides){
    const h=rig.hands[s],wrist=b.ix['wrist.'+s]
    function rigid(i){
      J.setXYZW(i,wrist,0,0,0)
      W.setXYZW(i,1,0,0,0)
    }
    if(!bones){
      for(let i=0;i<bind.length/3;i++){
        const j=h.lookup.get(key(bind,i))
        if(j===undefined)continue
        rigid(i)
        rows.push([i,h,j])
      }
    }else{
      for(let i=0;i<J.count;i++){
        const m=/^finger(\d)-(\d)\.([LR])$/.exec(b.bones[J.getX(i)].name)
        if(!m||m[3]!==s)continue
        boneRows.push([i,h,10*m[1]+Number(m[2])])
        rigid(i)
      }
      for(const [j,[start,count]] of rig.data.bones.entries()){
        const first=start+(s==='L'?0:count)
        for(let i=first;i<first+count;i++){
          boneRows.push([i,h,40+j*10])
          rigid(i)
        }
      }
    }
  }
  return {out,rows,boneRows}
}
function geometry(source,part,copy){
  const g=part.geometry,bones=source.userData.name==='bones',r=copy.handRig
  if(!r||!bones&&source.userData.name!=='skin')return g
  const buffers=r.buffers??=new WeakMap()
  if(!buffers.has(g))buffers.set(g,patch(g,bones?null:bindPosition(source),r,copy.body,bones))
  const {out,rows,boneRows}=buffers.get(g)
  const {position:P,normal:N}=out.attributes
  const {position,normal}=g.attributes
  P.array.set(position.array);N.array.set(normal.array)
  out.setDrawRange(g.drawRange.start,g.drawRange.count)
  for(const [i,h,j] of rows){
    const p=point(copy.body,h,j),n=h.normals[j]
    P.setXYZ(i,p.x,p.y,p.z);N.setXYZ(i,n.x,n.y,n.z)
  }
  for(const [i,h,id] of boneRows){
    const {q,d}=h.tf[id]
    v.fromBufferAttribute(position,i).applyMatrix4(h.inverse).applyQuaternion(q).addScaledVector(d,.001).applyMatrix4(h.base)
    u.fromBufferAttribute(normal,i).transformDirection(h.inverse).applyQuaternion(q).transformDirection(h.base)
    P.setXYZ(i,v.x,v.y,v.z);N.setXYZ(i,u.x,u.y,u.z)
  }
  P.needsUpdate=N.needsUpdate=true
  return out
}
function render(me,copies,draw,highlight){
  const saved=[]
  let original
  try{
    for(const copy of copies)for(const source of me.parts){
      const part=copy===me?source:copy.parts.get(source)
      if(!part?.visible)continue
      const g=geometry(source,part,copy)
      if(g===part.geometry)continue
      saved.push([part,part.geometry])
      part.geometry=g
    }
    if(highlight?.visible){
      const skin=me.parts[0],g=skin.visible?skin.geometry:geometry(skin,skin,me)
      original={...highlight.geometry.attributes}
      for(const name of ['position','skinWeight','skinIndex'])highlight.geometry.setAttribute(name,g.attributes[name])
    }
    return draw()
  }finally{
    if(original)for(const [name,attr] of Object.entries(original))highlight.geometry.setAttribute(name,attr)
    for(const [part,g] of saved)part.geometry=g
  }
}

// Populate hold.js's existing per-body plan and contact caches. Both hands
// use the same shaft with the B3 spacing. All positions in hold.js are metres.
function plans(b,rig){
  const {data,hands}=rig
  const add=(options,name,from=0)=>{
    const {a,object}=typeof name==='number'?data.widths[name]:data.paths[name]
    const axis=new V(...object.a),center=new V(...object.c),ball=object.type==='ball'
    const angles=a.map((row,i)=>row.map((v,j)=>v-(i&&j?data.ds[i].bent[j-1]:0)))
    const c=object.c.map((x,i)=>x*.001-from*object.a[i])
    const plan={...options,c,a:object.a,angles,from}
    for(const s of sides){
      const h=hands[s],H=handOf(b,s)
      local(h,{name,g:1})
      const gaps=Array.from({length:5},()=>[1,1,1]),on=new Set()
      let palm=1
      for(const [i,j] of rig.weld.entries())if(h.positions[j]){
        v.subVectors(h.v[j],center)
        if(!ball)v.addScaledVector(axis,-v.dot(axis))
        const gap=(v.length()-object.r)*.001
        if(gap<GIVE)on.add(i)
        const code=h.labels[j]
        if(!code)palm=Math.min(palm,gap)
        else{
          const r=gaps[Math.floor(code/10)-1],k=code%10-1
          r[k]=Math.min(r[k],gap)
        }
      }
      // A thin handle may touch the interior of a single coarse triangle
      // without reaching all three corners. In that case highlight the
      // closest face under the same tolerance. Keep numeric gaps unchanged.
      if(!h.tris.some(t=>t.ids.every(i=>on.has(i)))){
        const tri=new Triangle(),zero=new V(),projected=[tri.a,tri.b,tri.c]
        let nearest=GIVE*1000,best
        for(const t of h.tris){
          if(!t.ids.every(i=>h.positions[i]))continue
          for(let k=0;k<3;k++){
            const p=projected[k].subVectors(h.v[t.ids[k]],center)
            if(!ball)p.addScaledVector(axis,-p.dot(axis))
          }
          const gap=tri.closestPointToPoint(zero,v).length()-object.r
          if(gap<nearest){nearest=gap;best=t}
        }
        if(best)for(const [i,j] of rig.weld.entries())if(best.ids.includes(j))on.add(i)
      }
      const result={gaps,palm,on,deep:-Math.min(0,palm,...gaps.flat())}
      ;(H.contacts??=new WeakMap()).set(plan,result)
      plan.gaps=gaps
      plan.onFinger=!ball&&gaps[0][2]>GIVE
    }
    return plan
  }
  class Plans extends Map{
    has(key){
      if(super.has(key))return true
      const o=JSON.parse(key)
      if(!TOOLS[o.tool])return false
      const size=Math.max(15,Math.min(70,Math.round(o.size??30)))
      const name=o.way==='seam'?'seam':o.tool==='bar'&&size!==30?size:o.tool
      const station=o.tool==='bat'?data.bat[o.from?1:0]/1000:o.tool==='bar'?.25:0
      this.set(key,add(o,name,station))
      return true
    }
  }
  b.plans=new Plans()
}
