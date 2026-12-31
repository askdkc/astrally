import './three.mjs'
import test from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
const {Figure}=await import('../model/figure.js')
const {create,validate}=await import('../model/hands.js')
const {unpack}=await import('../model/codec.js')
const json=n=>JSON.parse(readFileSync(new URL('../data/'+n,import.meta.url)))
const data=json('hands.json'),{poses}=json('poses.json')
const kit=create(validate(data))
await kit.rows(poses.filter(r=>r.angles).map(r=>({source:r.id,angles:r.angles,fist:r.fist,handShape:r.handShape})))
const row=n=>poses.find(r=>r.id==='lib/'+n.padStart(4,'0'))

test('every repair of a single pose belongs to the pose as it is on this shelf',()=>{
  for(const [n,entry] of Object.entries(data.rows))for(const who of ['woman','man'])if(entry[who]){
    assert(row(n),n)
    const pose=unpack({source:row(n).id,angles:row(n).angles,fist:row(n).fist,handShape:row(n).handShape},who)
    assert.deepEqual(Object.keys(kit.state(who,pose,false).d??{}),Object.keys(entry[who]),n)
  }
})
for(const who of ['woman','man'])test(who+': the new hands are drawn on the skin and the skeleton, and leave the pose alone',async()=>{
  const f=await Figure.load(who,json,{bones:true}),plain=f.controls('handL').at(-1)
  f.useHands(kit)
  const small=f.twin()
  for(const copy of [f,small]){
    let used=0
    for(const n of ['0049','0268','1086']){
      copy.setPose(row(n),{quick:true})
      const saved=JSON.stringify(copy)
      copy.update()
      used+=Object.keys(kit.state(who,copy.pose,null).d??{}).length
      const own=copy.skin.geometry
      f.render([copy],()=>{
        assert.notEqual(copy.skin.geometry,own)
        for(const p of [copy.skin,copy===f&&f.bones].filter(Boolean))assert(p.geometry.attributes.position.array.every(Number.isFinite))
      })
      assert.equal(copy.skin.geometry,own)
      assert.equal(JSON.stringify(copy),saved)
      copy.mirror();copy.update()
      assert.equal(Object.keys(kit.state(who,copy.pose,null).d??{}).length>0,Object.keys(data.rows[+n]?.[who]??{}).length>0,n)
    }
    assert(used)
  }
  f.setPose({key:'stand'})
  const grip=f.controls('handL').at(-1)
  assert(!plain.step&&grip.step)
  for(const v of [0,20,60,100]){grip.set(v);assert(Math.abs(grip.get()-v)<.6,v+' '+grip.get())}
})
