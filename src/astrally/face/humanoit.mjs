// Run the upstream Humanoit geometry modules, using the existing Astrally assets.
import {pathToFileURL} from 'node:url';
import {resolve} from 'node:path';
import {readFileSync} from 'node:fs';

const moduleAt = name => import(pathToFileURL(resolve(process.argv[2], 'src', name)).href);
const {morph}=await moduleAt('character/morph.js');
const {activationMasks}=await moduleAt('character/anatomy.js');
const {wigPlacement}=await moduleAt('hair-studio/wig-fit.js');
const {scalpRadius}=await moduleAt('portrait/scalp.js');
const {extent}=await moduleAt('conform/import-axis.js');
const input=JSON.parse(readFileSync(0,'utf8'));
const decode=(value,Type)=>new Type(Uint8Array.from(Buffer.from(value,'base64')).buffer);
const positions=decode(input.bob.xyz,Float32Array);
const indices=decode(input.bob.tri,Uint32Array);
const placement=wigPlacement({positions,indices},true);
if(placement.up!=='z'||!placement.fit||placement.fit.yaw!==0)
  throw Error('Humanoit could not register the Z-up bob at both grid resolutions');

const rest=decode(input.female.xyz,Float32Array);
const triangles=decode(input.female.tri,Uint32Array);
const count=rest.length/3;
const channels=[],vectors=[],starts=[0];
for(let i=0;i<rest.length;i+=3){
  const x=rest[i],z=rest[i+2];
  const face=Math.min(1,Math.max(0,(z-1.4)/.05));
  const shoulder=Math.min(1,Math.max(0,(1.43-z)/.08));
  if(face>0){channels.push(0);vectors.push(-x*face,0,-(z-1.508)*.7*face)}
  if(shoulder>0){channels.push(1);vectors.push(-x*shoulder,0,0)}
  starts.push(channels.length);
}
const {regionNames,masks}=activationMasks({vertexCount:count,rawNames:['local_face','local_shoulders'],
  basisOffsets:starts,basisIds:channels,basis:vectors});
const body=morph(rest,starts,channels,vectors,input.knobs);
const anchor=body.slice();
for(let i=0;i<body.length;i+=3){
  anchor[i+1]=body[i+2]+.095;anchor[i+2]=-.049-body[i+1];
}
const radius=scalpRadius({anchor,triangles});
const radii=Array.from({length:72},(_,i)=>radius((i-36)*Math.PI/36,.45));
const active=regionNames.map((_,i)=>masks.subarray(i*count,(i+1)*count).filter(x=>x>0).length);
const fit=placement.fit;
const scale=fit.scale*.0022/extent(positions).span[0];
const hair=positions.slice();
for(let i=0;i<positions.length;i+=3){
  const x=positions[i]*scale+fit.x*.001;
  const z=-positions[i+1]*scale*1.15-.048+fit.z*.001;
  const y=positions[i+2]*scale*.94+fit.y*.001;
  const angle=Math.atan2(x,z+.043);
  const scalp=radius(angle,.45)*.001;
  const radial=Math.hypot(x,z+.043);
  const contact=Math.max(0,1-Math.abs(y-.055)/.065);
  const push=1+Math.min(.085,Math.max(0,(scalp+.003)/Math.max(.001,radial)-1))*contact;
  hair[i]=x*push-.005;hair[i+1]=y;hair[i+2]=(z+.043)*push-.043;
}
process.stdout.write(JSON.stringify({placement,regionNames,active,radii,vertices:count,
  female:Buffer.from(body.buffer).toString('base64'),bob:Buffer.from(hair.buffer).toString('base64')}));
