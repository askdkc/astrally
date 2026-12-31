// The shoulder surface and the armpit. CC0-1.0. Loaded after the first picture.
import { BufferAttribute, BufferGeometry, Matrix4, Vector3 } from 'three'
import { relief, reliefMix, keyIndex, foldEdges, interpolateNormals } from './relief-core.js'
import { bindPosition, clothLinks } from './skin.js'

export async function install(person, grid, served, files, load, frame, refresh, original = served) {
  const { who, body } = person, { P, F, lateral } = body.skinBase
  const file = 'body-relief-' + who + '.bin.gz'
  const input = ['body-' + who, 'rig', 'body-lateral', 'body-lateral-' + who, 'bones-' + who]
  const stamp = {}
  for (const id of input) {
    const name = id + '.json'
    // Bones are lazy too. Check the manifest without requesting the skeleton.
    if (!served[name] || (files[name] !== served[name] && !(id.startsWith('bones-') && !files[name]))) throw Error(name)
    stamp[id] = original[name]
  }
  const bytes = await load(file, false)
  if (!served[file] || files[file] !== served[file]) throw Error(file)
  const stream = new Blob([bytes]).stream().pipeThrough(new DecompressionStream('gzip'))
  const fine = relief(new Uint8Array(await new Response(stream).arrayBuffer()), stamp, P, F)
  if (fine?.meta.format !== 'S3c5' || fine.meta.sex !== who) throw Error(file)
  const keys = []
  for (let up=0; up<=165; up+=15) for (let j=0; j<3; j++) keys[keyIndex(up)+j] = { up, head:0 }
  for (const [up,row] of grid.rows) for (const [head,i] of row) {
    if (i >= 0) for (let j=0; j<(up<90 ? 1 : 3); j++) keys[i+j] = { up, head }
  }
  const detail = display(person, fine, keys)
  detail.file = file
  lateral.track(reliefMix)
  person.relief = detail
  connect(detail,person,fine,keys,served,files,load,refresh)
  let start
  frame(function blend(now) {
    start ??= now
    const t = Math.min(1, (now-start)/300)
    detail.progress = t*t*(3-2*t)
    refresh()
    if (t<1) frame(blend)
  })
}

// Posed space in mm, in exactly the order used to bake the correction.
function pose({ P, J, W }, m, out) {
  for (let i=0, j=0; i<P.length; i+=3, j+=4) {
    const x=P[i], y=P[i+1], z=P[i+2]
    let a=0, b=0, c=0
    for (let k=j; k<j+4; k++) if (W[k]) {
      const r=m[J[k]].elements, w=W[k]/255
      a+=w*(x*r[0]+y*r[4]+z*r[8]+r[12])
      b+=w*(x*r[1]+y*r[5]+z*r[9]+r[13])
      c+=w*(x*r[2]+y*r[6]+z*r[10]+r[14])
    }
    out[i]=1000*a; out[i+1]=1000*b; out[i+2]=1000*c
  }
}

// Both face variants have the same triangles at the shoulder. Match them
// once in bind space. Keep their own UV seams, face order and garment cut.
const key = (P,i) => P[3*i]+','+P[3*i+1]+','+P[3*i+2]
const edge = (i,j) => i<j ? 65536*i+j : 65536*j+i
const triangle = (i,j,k) => [i,j,k].sort((a,b)=>a-b).join()
function chart({ P, F }, net, extension) {
  const lookup=new Map(), splits=new Map(), children=new Map()
  if (extension) for (const i of extension.extra) if (i<net.count) lookup.set(key(P,i),i)
  for (const [j,[a,b]] of net.cuts.entries()) {
    for (const i of [a,b]) lookup.set(key(P,i),net.weld[i])
    splits.set(net.weld[net.count+j],[net.weld[a],net.weld[b]])
  }
  for (let j=0; j<net.parent.length; j++) {
    const face=net.faces[j]
    if (!face.some(i=>i>=net.count)) continue
    const p=3*net.parent[j], id=triangle(net.weld[F[p]],net.weld[F[p+1]],net.weld[F[p+2]])
    if (!children.has(id)) children.set(id,[])
    children.get(id).push(face)
  }
  return (g,bind,shown) => {
    const index=[], cuts=[], mid=new Map(), original=g.index.array
    const map=Array.from({length:bind.length/3},(_,i)=>lookup.get(key(bind,i)))
    let visible=0, matched=0
    for (let p=0; p<original.length; p+=3) {
      if (p===shown) visible=index.length
      const a=original[p],b=original[p+1],c=original[p+2]
      const faces=map[a]!=null && map[b]!=null && map[c]!=null && children.get(triangle(map[a],map[b],map[c]))
      if (!faces) { index.push(a,b,c); continue }
      matched++
      const corner=i=>map[a]===i?a:map[b]===i?b:c
      for (const face of faces) for (const i of face) {
        if (i<net.count) { index.push(corner(i)); continue }
        const ends=splits.get(i), u=corner(ends[0]), v=corner(ends[1]), id=edge(u,v)
        if (!mid.has(id)) { mid.set(id,map.length); map.push(i); cuts.push([u,v]) }
        index.push(mid.get(id))
      }
    }
    if (matched!==children.size) throw Error('Shoulder triangles')
    return {map,cuts,index,visible}
  }
}

// Preserve the garment's existing shading and seams. Add only the
// change of normal on faces whose three corners follow the patch.
function fabricNormals(draw,rows) {
  const {position,normal}=draw.attributes, before=position.clone()
  const local=new Set(rows.map(([i])=>i)), F=draw.index.array, faces=[]
  for (let i=0;i<F.length;i+=3) {
    if (local.has(F[i]) && local.has(F[i+1]) && local.has(F[i+2])) faces.push(F[i],F[i+1],F[i+2])
  }
  const make=p=>new BufferGeometry().setAttribute('position',p).setIndex(faces)
  const a=make(before), b=make(position), p=new Vector3(), change=new Vector3()
  return {before:before.array, update() {
    a.computeVertexNormals()
    b.computeVertexNormals()
    for (const i of local) {
      change.fromBufferAttribute(b.attributes.normal,i).sub(p.fromBufferAttribute(a.attributes.normal,i))
      p.fromBufferAttribute(normal,i).add(change).normalize()
      normal.setXYZ(i,p.x,p.y,p.z)
    }
  }}
}

function display(person, fine, keys, extension) {
  const {net}=fine, {skinBase}=person.body, {P}=skinBase
  const base=new Float64Array(P.length), layout=chart(skinBase,net,extension)
  const cache=new WeakMap(), links=new WeakMap()
  const surface=new BufferGeometry(), xyz=new Float32Array(3*net.weld.length)
  const local=new Set(net.cuts.flat().map(i=>net.weld[i]))
  for (const i of net.vertices.flat()) local.add(i.i)
  if (extension) for (const i of extension.extra) local.add(i)
  surface.setAttribute('position',new BufferAttribute(xyz,3))
  surface.setIndex(net.faces.filter(t=>t.some(i=>local.has(i))).flat())
  const ns=[]
  for (const i of local) ns[i]=[0,0,0]
  const inverse=new Matrix4(), v=new Vector3(), n=new Vector3()
  let pos
  function update(body) {
    const mix=body.skinSheet.relief
    pose(body.flesh,body.m,base)
    pos=fine.update(base,mix)
    if (extension) extension.update(pos,mix,body.m[body.ix.spine01])
    for (let j=0;j<xyz.length;j++) xyz[j]=pos[j]*.001
    surface.computeVertexNormals()
    const normal=surface.attributes.normal.array
    for (const i of local) for (let j=0;j<3;j++) ns[i][j]=normal[3*i+j]
    interpolateNormals(ns,foldEdges(P,net,keys,mix))
    inverse.copy(body.m[0]).invert()
  }
  function build(source, part, cloth) {
    const g=part.geometry, bind=bindPosition(source), draw=new BufferGeometry()
    const count=g.attributes.position.count, {shown}=source.userData
    let rows=[], cuts=[], visible
    if (cloth) {
      if (!links.has(source)) {
        const map=net.weld.slice(0,net.count).map(i=>local.has(i)?i:-1)
        // Six-point averaging underestimates movement at the raised
        // collar. Restore clearance on the cloth only, tapering into
        // the shoulder and chest. Distances are in bind-space metres.
        const rows=clothLinks(bind,P,map)
        for (const [i,near] of rows) {
          const u=Math.min(1,Math.max(0,(Math.abs(bind[i])-.09)/.03))
          const h=Math.min(1,Math.max(0,(bind[i+1]-.51)/.04))
          for (const pair of near) pair[1]*=1+.6*(1-u*u*(3-2*u))*h*h*(3-2*h)
        }
        links.set(source,rows)
      }
      rows=links.get(source).map(([i,near])=>[i/3,near])
      draw.setIndex(g.index)
    } else {
      const table=layout(g,bind,shown)
      for (let i=0; i<table.map.length; i++) if (table.map[i]!=null) rows.push([i,table.map[i]])
      cuts=table.cuts; visible=table.visible
      draw.setIndex(table.index)
    }
    for (const [name,a] of Object.entries(g.attributes)) {
      const data=new a.array.constructor((count+cuts.length)*a.itemSize)
      data.set(a.array)
      draw.setAttribute(name,new BufferAttribute(data,a.itemSize,a.normalized))
    }
    const {skinIndex,skinWeight,uv}=draw.attributes
    // These vertices are already posed. One rigid joint provides the
    // comparison's translation while preserving the normal skinning shader.
    for (const [i] of rows) {
      skinIndex.setXYZW(i,0,0,0,0); skinWeight.setXYZW(i,1,0,0,0)
      if (uv && i>=count) {
        const [a,b]=cuts[i-count]
        uv.setXY(i,(uv.getX(a)+uv.getX(b))/2,(uv.getY(a)+uv.getY(b))/2)
      }
    }
    return {draw,rows,cuts,visible,count,fabric:cloth && fabricNormals(draw,rows)}
  }

  function prepare(source,part,body,t) {
    const cloth=source.userData.name!=='skin'
    if (!cache.has(part)) cache.set(part,build(source,part,cloth))
    const {draw,rows,cuts,visible,count,fabric}=cache.get(part)
    const {position,normal,skinWeight,skinIndex}=part.geometry.attributes
    const output=draw.attributes, covered=part.geometry.drawRange.count!==Infinity
    draw.setDrawRange(0,covered?visible:Infinity)
    output.position.array.set(position.array)
    output.normal.array.set(normal.array)
    const r=new Vector3(), q=new Vector3()
    function original(i,scale) {
      r.fromBufferAttribute(position,i); q.fromBufferAttribute(normal,i)
      for (let k=0;k<4;k++) {
        const w=skinWeight.getComponent(i,k)*scale
        if (!w) continue
        const e=body.m[skinIndex.getComponent(i,k)].elements
        for (let j=0;j<3;j++) {
          v.setComponent(j,v.getComponent(j)+w*(r.x*e[j]+r.y*e[j+4]+r.z*e[j+8]+e[j+12]))
          n.setComponent(j,n.getComponent(j)+w*(q.x*e[j]+q.y*e[j+4]+q.z*e[j+8]))
        }
      }
    }
    for (const [i,id] of rows) {
      v.setScalar(0); n.setScalar(0)
      const border=!cloth && extension?.border[id]
      if (border || cloth || covered || t<1) {
        if (i<count) original(i,1)
        else { const [a,b]=cuts[i-count]; original(a,.5); original(b,.5) }
      }
      if (cloth) {
        r.copy(v).applyMatrix4(inverse).toArray(fabric.before,i*3)
        for (const [j,w] of id) for (let k=0;k<3;k++)
          v.setComponent(k,v.getComponent(k)+.001*t*w*(pos[j+k]-base[j+k]))
      } else {
        for (let k=0;k<3;k++) {
          const end=.001*pos[id*3+k]
          let start=v.getComponent(k)
          if (covered) {
            const pair=id<net.count?null:net.cuts[id-net.count]
            const old=pair?(base[pair[0]*3+k]+base[pair[1]*3+k])*.5:base[id*3+k]
            start-=t*.001*old
          } else start*=1-t
          v.setComponent(k,start+t*end)
          n.setComponent(k,border ? n.getComponent(k)+t*(ns[id][k]-extension.saved[3*id+k]) : (1-t)*n.getComponent(k)+t*ns[id][k])
        }
      }
      v.applyMatrix4(inverse); n.transformDirection(inverse)
      output.position.setXYZ(i,v.x,v.y,v.z); output.normal.setXYZ(i,n.x,n.y,n.z)
    }
    if (cloth) fabric.update()
    output.position.needsUpdate=output.normal.needsUpdate=true
    return draw
  }
  function active(copy) {
    return detail.progress>0 && copy.body.skinSheet.version==='full' &&
      copy.body.skinSheet.relief?.some(m=>m.gain>0) &&
      person.parts.some(m=>m.userData.name==='skin' && (copy===person?m:copy.parts.get(m))?.visible)
  }
  // Limit the lifetime of each swap to the synchronous WebGL pass, even
  // if a renderer throws. Cloud, solver and export framing always see S3b.
  const detail={progress:0,active,render(copies,render) {
    const saved=[]
    try {
      for (const copy of copies) if (active(copy)) {
        update(copy.body)
        for (const source of person.parts) {
          const part=copy===person?source:copy.parts.get(source)
          if (!part?.visible || !/^(skin|shirt|sportsuit)$/.test(source.userData.name)) continue
          saved.push([part,part.geometry])
          part.geometry=prepare(source,part,copy.body,detail.progress)
        }
      }
      return render()
    } finally {
      for (const [part,g] of saved) part.geometry=g
    }
  }}
  return detail
}

// Private extension of S3c. Inlined by build.mjs. Never gate the first
// frame, rig solve or existing relief on this optional download.
function connect(detail,person,fine,keys,served,files,load,refresh){
  const name='body-axilla-'+person.who+'.bin.gz'
  const {net}=fine
  const base=detail.render
  detail.ready=(async()=>{
    const bytes=await load(name,false)
    if(!served[name]||files[name]!==served[name])throw Error(name)
    const stream=new Blob([bytes]).stream().pipeThrough(new DecompressionStream('gzip'))
    const patch=axilla(new Uint8Array(await new Response(stream).arrayBuffer()),net)
    const extra=new Set(patch.ids.flatMap(side=>Array.from(side)))
    for(const i of extra)if(net.weld[i]!==i)throw Error('A3 topology')
    // Include the full normal fan even beyond the subdivided area.
    const near=net.faces.filter(t=>t.some(i=>extra.has(i))).flat()
    for(const i of near)extra.add(i)
    const extended=display(person,fine,keys,boundary(net,extra,patch))
    detail.axilla=name
    detail.uses=copy=>detail.active(copy)&&copy.body.skinSheet.relief.some(m=>m.angle.up>60+1e-9&&m.angle.head<125)
    detail.render=(copies,render)=>{
      if(!copies.some(detail.uses))return base(copies,render)
      extended.progress=detail.progress
      return extended.render(copies,render)
    }
    refresh()
  })().catch(()=>{detail.render=base})
}

// Beyond the S3c cuts the original skin still has artist/rig normals.
// Transfer only the change of the welded normal at these vertices.
// A compact fan avoids a second whole-body normal pass.
function boundary(net,extra,patch){
  const native=new Set(net.cuts.flat().map(i=>net.weld[i]))
  const border=new Uint8Array(net.weld.length)
  for(const i of extra)if(i<net.count&&!native.has(i))border[i]=1
  const ids=new Map()
  const faces=net.faces.filter(t=>t.some(i=>border[i])).flat().map(i=>{
    if(!ids.has(i))ids.set(i,ids.size)
    return ids.get(i)
  })
  const index=Uint32Array.from(ids.keys(),i=>i*3)
  const xyz=new Float32Array(3*ids.size)
  const fan=new BufferGeometry().setIndex(faces).setAttribute('position',new BufferAttribute(xyz,3))
  const saved=new Float32Array(3*net.weld.length)
  function update(pos,mix,chest){
    for(let j=0;j<index.length;j++){
      const a=index[j]
      for(let k=0;k<3;k++)xyz[j*3+k]=.001*pos[a+k]
    }
    fan.computeVertexNormals()
    const n=fan.attributes.normal.array
    for(let j=0;j<index.length;j++)for(let k=0;k<3;k++)saved[index[j]+k]=n[j*3+k]
    patch.apply(pos,mix,chest)
  }
  return {extra,border,saved,update}
}

// CC0. Draw-only addition to S3c. Millimetres in the chest frame.
// Reuse the actual shoulder weights (including scapular tracking loss).
function ease(x,a,b){
 const t=Math.min(1,Math.max(0,(x-a)/(b-a)))
 return t*t*(3-2*t)
}
export function axilla(bytes,net=null){
 const header=new DataView(bytes.buffer,bytes.byteOffset,bytes.length)
 const n=header.getUint16(0,true),count=header.getUint16(2,true)
 const size=4+n*4+count*(1+n*3)
 const trimmed=count===139&&bytes.length===size+n*count
 if(!n||(count!==128&&count!==139)||(!trimmed&&bytes.length!==size))throw Error('A3 size')
 const ids=[0,1].map(k=>Uint16Array.from({length:n},(_,i)=>header.getUint16(4+2*(k*n+i),true)))
 // When called directly on the S3c buffer, propagate the same displacement
 // to every UV copy, including original vertices outside its relief core.
 const duplicates=[]
 if(net){
   const chosen=new Set([...ids[0],...ids[1]])
   for(let i=0;i<net.weld.length;i++){
     const j=net.weld[i]
     if(i!==j&&chosen.has(j))duplicates.push([i*3,j*3])
   }
 }
 const scales=bytes.slice(4+n*4,4+n*4+count)
 const offsets=new Int8Array(bytes.buffer,bytes.byteOffset+4+n*4+count,n*count*3)
 // One scalar per vertex and direction. Decode once, outside the frame loop.
 const data=trimmed?Float64Array.from(offsets,(v,i)=>v*(bytes[size+Math.floor(i/3)]/255)):offsets
 const delta=new Float64Array(n*3)
 function weights({parts,angle:{up,head}}){
   if(up<=60+1e-9)return []
   const result=[]
   // At rotation limits use only the contact-safe solution. In the open
   // lateral sector blend in the approved profiles and intermediate keys continuously.
   let axial=0,full=0
   for(const [key,w] of parts)if(key>=6&&key<93||key>=108){
     full+=w
     if(key%3!==0)axial+=w
   }
   const lateral=ease(Math.abs(head),28,0)*ease(axial/(full||1),.26,0)
   const start=ease(up,60,65)*(count>128?ease(up,178,173):1)
   // Additional true forward keys between 60 and the moving across limit.
   const forward=ease(head,60,90)*ease(head,126,90)
   const closure=ease(head,125,96)*ease(head,-180,-110)
   for(const [id,w] of parts){
     if(w<1e-12||id>=93&&id<108)continue
     const k=id>=108?id-15:id
     const row=id<6?id<3?0:1:id<60?2+Math.floor((id-6)/9):id<72?8:0
     const f=row>0?forward:0
     const gain=w*start*closure
     if(gain*(1-f)){
       const j=[75,81,87,90,63,93,78,84].indexOf(k)
       const t=j<0?0:lateral
       if(t<1)result.push([k,gain*(1-f)*(1-t)])
       if(t){
         const release=j===2?ease(up,150,158):0
         if(release<1)result.push([118+j,gain*(1-f)*t*(1-release)*(count>128&&j===4?ease(up,166,169):1)])
         if(release)result.push([126,gain*(1-f)*t*release])
         if(j===2){
           // The posterior margin has less than 0.3 mm of play.
           const open=ease(up,145,150)*ease(up,155,150)*ease(axial/(full||1),.0008,0)
           if(open)result.push([127,gain*(1-f)*t*open])
         }
       }
     }
     if(gain*f)result.push([row===1?96:97+3*(row-2)+id%3,gain*f])
   }
   if(count>128){
     // A partly closed arm and a freely moving one have different clearance.
     // Share the same pose axes, but interpolate the open sector separately.
     const spin=axial/(full||1)
     const neutral=ease(spin,.45,.10)
     const oblique=neutral*ease(head,0,38)*ease(head,81,60)
     const front=neutral*ease(head,68,88)*ease(head,106,90)
     const end=ease(spin,.45,.92)*ease(Math.abs(head),21,0)
     const keys=[9,18,27,36,97,100,103,106,76,77,83]
     for(let i=result.length-1;i>=0;i--){
       const pair=result[i],j=keys.indexOf(pair[0])
       if(j<0)continue
       const factor=j<4?oblique:j<8?front:end
       if(factor===1)pair[0]=128+j
       else if(factor>0){
         result.push([128+j,pair[1]*factor])
         pair[1]*=1-factor
       }
     }
   }
   return result
 }
 function apply(p,mix,chest){
   if(mix[0].angle.up<=60+1e-9&&mix[1].angle.up<=60+1e-9)return p
   for(let k=0;k<2;k++){
     const list=weights(mix[k])
     if(!list.length)continue
     delta.fill(0)
     for(const [key,w] of list){
       const a=key*delta.length,g=w*scales[key]/16
       for(let j=0;j<delta.length;j++)delta[j]+=g*data[a+j]
     }
     const r=chest.elements,side=ids[k],sign=k?-1:1
     for(let j=0;j<n;j++){
       const i=side[j]*3,x=sign*delta[3*j],y=delta[3*j+1],z=delta[3*j+2]
       p[i]+=x*r[0]+y*r[4]+z*r[8]
       p[i+1]+=x*r[1]+y*r[5]+z*r[9]
       p[i+2]+=x*r[2]+y*r[6]+z*r[10]
     }
   }
   for(const [i,j] of duplicates)for(let c=0;c<3;c++)p[i+c]=p[j+c]
   return p
 }
 return {ids,apply,weights}
}
