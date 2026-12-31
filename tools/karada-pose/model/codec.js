// One row of data/poses.json into a Pose
import { Pose, JOINTS } from './pose.js'
export function unpack({source,angles,fist='',handShape},who){
  if(!['woman','man'].includes(who))throw Error(who)
  const v=new DataView(Uint8Array.from(atob(angles),s=>s.charCodeAt(0)).buffer)
  let i=0
  const integer=()=>{i+=4;return v.getInt32(i-4,true)}
  const word=()=>{i+=2;return v.getInt16(i-2,true)}
  const mask=integer(),p=new Pose()
  p.source=[source]
  for(const s of 'LR'){
    if(handShape?.[s])p.setHand(s,handShape[s])
    else if(fist.includes(s))p.setHand(s,'fist')
  }
  for(const sex of ['woman','man']){
    p.root.y=integer()/1e6
    const pins=word()
    p.pin={L:!!(pins&1),R:!!(pins&2)}
    for(const s of 'LR'){
      p.grip[s]=word()/32767
      p.girdle[s]=[word()/100,word()/100]
    }
    JOINTS.forEach((j,k)=>{
      if(sex==='woman'||mask&(1<<k)){
        const q=p.q[j].set(word(),word(),word(),word())
        if(Math.abs(q.length()-32767)>1.01)throw Error('bad quaternion '+j)
        q.normalize()
      }
    })
    if(sex===who)return p
  }
}
