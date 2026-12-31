import './three.mjs'
import test from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
const {Figure}=await import('../model/figure.js')
const {load}=await import('../model/detail.js')
const {light}=await import('../model/skin.js')
const {DirectionalLight,PerspectiveCamera,Vector3}=await import('three')
const file=n=>new URL('../data/'+n,import.meta.url)
for(const who of ['woman','man'])test(who+' published mannequin and shelf use the verified draw-only mesh',async t=>{
  const hashes={},jobs=[]
  const read=n=>{
    const bytes=readFileSync(file(n))
    hashes[n]=crypto.subtle.digest('SHA-256',bytes)
    return JSON.parse(bytes)
  }
  t.mock.method(globalThis,'fetch',async url=>new Response(readFileSync(url)))
  const old=globalThis.requestAnimationFrame
  globalThis.requestAnimationFrame=fn=>jobs.push(fn)
  t.after(()=>{if(old)globalThis.requestAnimationFrame=old;else delete globalThis.requestAnimationFrame})
  const f=await Figure.load(who,read)
  f.setPose({key:'armsup'});f.update()
  assert(!f.relief)
  await load(f,read,file,hashes,()=>{})
  assert.equal(f.relief.progress,0)
  const small=f.twin()
  for(const time of [0,500])for(const fn of jobs.splice(0))fn(time)
  for(const copy of [f,small]){
    copy.update()
    const original=copy.skin.geometry,points=copy.points(),saved=JSON.stringify(copy)
    copy.update()
    f.relief.render([copy],()=>{
      assert.equal(copy.skin.geometry.index.count/3,who==='woman'?31288:30734)
      assert(copy.skin.geometry.attributes.position.array.every(Number.isFinite))
    })
    assert.equal(copy.skin.geometry,original)
    assert.deepEqual(copy.points(),points)
    assert.equal(JSON.stringify(copy),saved)
  }
  const cam=new PerspectiveCamera(),sun=new DirectionalLight()
  cam.position.set(0,.3,-1);cam.lookAt(0,0,0)
  light(sun,cam,new Vector3())
  assert(sun.position.distanceTo(new Vector3(-1.6,4.6,-3.2))<1e-12)
  hashes['rig.json']=Promise.resolve(new Uint8Array(32))
  await assert.rejects(load(f,read,file,hashes,()=>{}),/rig.json/)
})
