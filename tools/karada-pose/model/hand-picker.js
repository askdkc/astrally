// Loaded only when the picker opens. Pose a separate skeleton so drawing
// the choices never changes the stage, its camera or the undo stack.
import { Vector3 } from 'three'
import { Body, Pose } from './pose.js'
import { frame, handShapes, occupied, paired } from './hold.js'

const profiles = { ok: 76, fingerHeart: 86, flick: 90, heart: 84, claw: 38, clasp: 24 }
const element = (tag,props={}) => Object.assign(document.createElement(tag),props)
const button = (id,onclick) => element('button',{type:'button',id,onclick})
const picture = width => {
  const c=element('canvas',{width,height:width})
  c.setAttribute('aria-hidden','true')
  return c
}

// Small orthographic views of the same weighted vertices as the full figure.
// Keep only the hand triangles. The frame is always relative to the wrist.
function view(body,s) {
  const {J,W,P,F,id}=body.flesh, hand='hand'+s, indices=[], triangles=[]
  const {o,c,flip}=frame(body,s), v=new Vector3(), sum=new Vector3(), temp=new Vector3()
  const index=new Map()
  for (let i=0;i<id.length;i++) if (id[i]===hand || (id[i]==='arm'+s && v.fromArray(P,3*i).distanceTo(o)<.05)) {
    index.set(i,indices.length)
    indices.push(i)
  }
  for (let k=0;k<F.length;k+=3) {
    const a=index.get(F[k]), b=index.get(F[k+1]), c=index.get(F[k+2])
    if (a!==undefined && b!==undefined && c!==undefined) triangles.push([a,b,c])
  }
  // UV seams duplicate vertices. Share their normal, even when a seam
  // runs down the centre of a fingertip.
  const welded=new Map()
  const normals=indices.map(i=>{
    const key=v.fromArray(P,3*i).toArray().join()
    if(!welded.has(key))welded.set(key,new Vector3())
    return welded.get(key)
  })
  return (canvas,p,yaw) => {
    body.solve(p)
    const inverse=body.m[body.ix['wrist.'+s]].clone().invert()
    const rad=-flip*yaw*Math.PI/180, cos=Math.cos(rad), sin=Math.sin(rad)
    const points=indices.map(i=>{
      v.fromArray(P,3*i)
      sum.setScalar(0)
      for(let j=4*i;j<4*i+4;j++)if(W[j])sum.addScaledVector(temp.copy(v).applyMatrix4(body.m[J[j]]),W[j]/255)
      sum.applyMatrix4(inverse).sub(o)
      const x=-flip*sum.dot(c[1]), y=sum.dot(c[0]), z=sum.dot(c[2])
      return new Vector3(x*cos-z*sin,y,x*sin+z*cos)
    })
    // Cut through the forearm, not along the jagged skin-weight border.
    const wrist=-.003
    const cropped=triangles.filter(t=>t.some(i=>points[i].y>wrist))
    raster(canvas,points,cropped,wrist,flip,normals)
  }
}

function raster(canvas,points,triangles,wrist,flip,normals) {
  const size=canvas.width, ctx=canvas.getContext('2d')
  const px=ctx.createImageData(size,size), depth=new Float32Array(size*size).fill(-Infinity)
  const lo=new Vector3(Infinity,Infinity,Infinity), hi=lo.clone().negate()
  for (const t of triangles) for(const i of t) { lo.min(points[i]); hi.max(points[i]) }
  lo.y=wrist
  const scale=.94*size/Math.max(hi.x-lo.x,hi.y-lo.y)
  const center=lo.add(hi).multiplyScalar(.5)
  for(const p of points)p.sub(center).multiplyScalar(scale).addScalar(size/2)
  const n=new Vector3(), edge=new Vector3(), light=new Vector3(-.4*flip,.65,.8).normalize()
  for(const q of normals)q.setScalar(0)
  for(const [i,j,k] of triangles){
    n.subVectors(points[j],points[i]).cross(edge.subVectors(points[k],points[i]))
    normals[i].add(n)
    normals[j].add(n)
    normals[k].add(n)
  }
  for(const q of normals)q.normalize()
  for (const [i,j,k] of triangles) {
    const a=points[i], b=points[j], c=points[k]
    const det=(b.x-a.x)*(c.y-a.y)-(c.x-a.x)*(b.y-a.y)
    if(det<=0)continue
    const x1=Math.ceil(Math.min(a.x,b.x,c.x)), x2=Math.max(a.x,b.x,c.x)
    const y1=Math.ceil(Math.max((wrist-center.y)*scale+size/2,Math.min(a.y,b.y,c.y))), y2=Math.max(a.y,b.y,c.y)
    for(let y=y1;y<=y2;y++)for(let x=x1;x<=x2;x++){
      const u=((x-a.x)*(c.y-a.y)-(y-a.y)*(c.x-a.x))/det
      const v=((b.x-a.x)*(y-a.y)-(b.y-a.y)*(x-a.x))/det
      if(u<0 || v<0 || u+v>1)continue
      const z=a.z+(b.z-a.z)*u+(c.z-a.z)*v, at=(size-1-y)*size+x
      if(z<=depth[at])continue
      depth[at]=z
      n.copy(normals[i]).multiplyScalar(1-u-v).addScaledVector(normals[j],u).addScaledVector(normals[k],v)
      const shade=.43+.57*Math.max(0,n.normalize().dot(light))
      const offset=4*at
      px.data[offset]=241*shade
      px.data[offset+1]=202*shade
      px.data[offset+2]=156*shade
      px.data[offset+3]=255
    }
  }
  ctx.putImageData(px,0,0)
}

export function picker(root,{choose,apply,close}) {
  const bar=element('div',{className:'handBar'}), grid=element('div',{className:'handGrid'})
  const pair=element('div',{className:'handPair'}), note=element('p',{id:'handHint'})
  const status=element('span'), preview=button('handView',()=>{angle=(angle+1)%3; paint()})
  const large=picture(192)
  preview.append(large)
  status.setAttribute('role','status')
  const sides=[...'LR'].map(s=>button('hand'+s,()=>choose(s)))
  const controls=element('div',{className:'handControls'})
  controls.append(...sides,status)
  bar.append(preview,controls)
  const choices=handShapes.map(name=>{
    const b=button('hand-'+name,()=>apply(name)), icon=picture(112), label=element('span')
    b.append(icon,label)
    if (paired(name)) b.setAttribute('aria-describedby',note.id)
    const group=paired(name)?pair:grid
    group.append(b)
    return {b,name,icon,label}
  })
  root.replaceChildren(bar,grid,note,pair)
  root.onkeydown=e=>{
    if(e.key==='Escape'){ e.preventDefault(); e.stopPropagation?.(); close() }
  }
  let source,side,render,angle,paint,previous
  return (person,pose,s,text)=>{
    const blocked=occupied(pose,s), active=blocked?'':pose.handName(s)
    const rebuild=source!==person.body || s!==side
    if (rebuild) {
      source=person.body
      side=s
      const body=new Body(...person.made)
      body.flesh=source.flesh
      render=view(body,s)
    }
    if(rebuild || previous!==active) angle=0
    previous=active
    sides.forEach((b,i)=>{
      b.textContent=text(i?'R':'L')
      b.setAttribute('aria-pressed',s==='LR'[i])
    })
    preview.setAttribute('aria-label',text('rotate'))
    note.textContent=text('pair')
    const bothFree=!occupied(pose,'L') && !occupied(pose,'R')
    for(const {b,name,icon,label} of choices) {
      b.disabled=paired(name)?!bothFree:blocked
      b.setAttribute('aria-pressed',!b.disabled && active===name && (!paired(name) || pose.handName(s==='L'?'R':'L')===name))
      label.textContent=text(name)
      if (rebuild) {
        const p=new Pose()
        p.selectHand(s,name)
        render(icon,p,profiles[name]??10)
      }
    }
    const caption=[text(s),text(blocked?'busy':active||'grip')].join(' · ')
    if(status.textContent!==caption)status.textContent=caption
    const first=profiles[active]??10
    paint=()=>render(large,pose,[first,175,first>60?10:85][angle])
    paint()
  }
}
