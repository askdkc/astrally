// One immutable bind cloud. Rebuild absolute positions and covariance frames
// on every pose so reset, seeking and dropped network frames do not accumulate drift.
const bind=data.slice(), twists=new Float32Array(n*3);
const targets=Object.entries(rig.targets).map(([name,t])=>({
  name,scale:t.scale,records:new Int16Array(Uint8Array.from(atob(t.records),c=>c.charCodeAt(0)).buffer)
}));

function rotate(j,x,y,z,head){
  const angle=Math.hypot(x,y,z);
  if(angle<1e-7)return;
  const s=Math.sin(angle)/angle, c=(1-Math.cos(angle))/(angle*angle);
  const a=1-c*(y*y+z*z),b=c*x*y-s*z,d=c*x*z+s*y;
  const e=c*x*y+s*z,f=1-c*(x*x+z*z),g=c*y*z-s*x;
  const h=c*x*z-s*y,l=c*y*z+s*x,m=1-c*(x*x+y*y);
  if(head){
    const u=data[j],v=data[j+1]+.065,w=data[j+2]+.045;
    data[j]=a*u+b*v+d*w;
    data[j+1]=e*u+f*v+g*w-.065;
    data[j+2]=h*u+l*v+m*w-.045;
  }
  for(let k=j+3;k<j+6;k++){
    const u=data[k],v=data[k+3],w=data[k+6];
    data[k]=a*u+b*v+d*w; data[k+3]=e*u+f*v+g*w; data[k+6]=h*u+l*v+m*w;
  }
  // The degree-one color coefficients are directional vectors in world space.
  for(let k=j+16;k<j+25;k+=3){
    const u=data[k],v=data[k+1],w=data[k+2];
    data[k]=a*u+b*v+d*w;data[k+1]=e*u+f*v+g*w;data[k+2]=h*u+l*v+m*w;
  }
}
function pose(weights){
  data.set(bind);
  twists.fill(0);
  for(const [name,lid] of Object.entries(rig.lids||{})){
    const blink=weights[name]||0;
    if(!blink)continue;
    const [start,end]=lid.range;
    for(let i=start;i<end;i++){
      data[25*i+1]-=lid.travel[i-start]*blink;
      data[25*i+2]+=lid.depth*blink*(2-blink);
    }
  }
  for(const {name,scale,records:r} of targets){
    const weight=weights[name];
    if(!weight)continue;
    for(let j=0;j<r.length;j+=7){
      const id=r[j]&65535;
      for(let k=0;k<3;k++){
        data[id*25+k]+=r[j+1+k]*scale[k]*weight;
        twists[id*3+k]+=r[j+4+k]*scale[k+3]*weight;
      }
    }
  }
  const pitch=weights.headPitch||0,yaw=weights.headYaw||0,roll=weights.headRoll||0;
  for(let i=0;i<n;i++){
    const j=i*25,t=i*3;
    if(twists[t]||twists[t+1]||twists[t+2])rotate(j,twists[t],twists[t+1],twists[t+2],false);
    if(pitch||yaw||roll){
      const neck=Math.max(0,Math.min(1,(bind[j+1]+.16)/.095));
      const hair=rig.parts?.bob,locks=rig.parts?.locks;
      const rigid=(hair && i>=hair[0] && i<hair[1])||(locks && i>=locks[0] && i<locks[1]);
      const influence=rigid ? 1 : neck*neck*(3-2*neck);
      if(pitch)rotate(j,influence*pitch,0,0,true);
      if(yaw)rotate(j,0,influence*yaw,0,true);
      if(roll)rotate(j,0,0,influence*roll,true);
    }
  }
  draw();
}
const panel=document.createElement("section");
panel.innerHTML=`
<div class="row"><small>Performance</small><output id="status">Neutral</output></div>
<div id="playback" style="margin:10px 0">
  <div class="row"><button id="speak">Play voice</button><output id="clock"></output></div>
  <input type="range" id="timeline" min="0" value="0" step=".001" aria-label="Speech time">
</div>
<div class="row" style="margin:10px 0"><button id="blink">Blink</button><button id="smile">Smile</button>
<button id="clear">Rest</button></div>
<label for="channel">Facial control</label><select id="channel"></select>
<input id="weight" type="range" min="0" max="1" step=".01" value="0" aria-label="Control weight">
<button id="live" hidden>Connect Live Link Face</button>`;
document.querySelector("aside").prepend(panel);
document.querySelector("aside p").textContent=rig.parts?.vest?
 "Drag to orbit. The profile cameras show the fitted hair, collar and vest. The centre back is inferred.":
 "Drag to orbit. Rear details are inferred from the portrait and the head template.";
document.querySelector("footer span:last-child").textContent=rig.parts?.vest?"Multi-view fit · Animated Gaussians":"Single portrait · Animated Gaussians";
for(const {name} of targets)$("channel").add(new Option(name,name));
$("channel").value="jawOpen";
const voice=rig.speech?new Audio("data:audio/wav;base64,"+rig.speech.audio):null;
let raf=0, stream=null, last=0, watchdog=0;
function stop(){
  cancelAnimationFrame(raf);raf=0;
  voice?.pause();$("speak").textContent="Play voice";
  stream?.close();stream=null;clearInterval(watchdog);
  $("live").textContent="Connect Live Link Face";
}
function manual(weights,label){
  stop();$("status").value=label;pose(weights);
}
$("weight").oninput=()=>manual({[$("channel").value]:+$("weight").value},$("weight").value);
$("channel").onchange=()=>{$("weight").value=0;manual({},"Neutral")};
$("clear").onclick=()=>{
  $("weight").value=0;$("timeline").value=0;
  if(voice){voice.currentTime=0;$("clock").value="0.00 s"}
  manual({},"Neutral");
};
$("blink").onclick=()=>manual({eyeBlinkLeft:1,eyeBlinkRight:1},"Blink");
$("smile").onclick=()=>manual({mouthSmileLeft:.85,mouthSmileRight:.85,cheekSquintLeft:.25,cheekSquintRight:.25},"Smile");
function speech(t){
  const weights={};
  let phone="Rest",total=0;
  // Blend adjacent phonemes for up to 35 ms either side of a boundary.
  for(const cue of rig.speech.cues){
    if(cue.start>t+.035)break;
    if(t>=cue.end+.035)continue;
    const amount=Math.max(0,Math.min(1,(t-cue.start+.035)/.07,(cue.end-t+.035)/.07));
    if(t>=cue.start&&t<cue.end)phone=cue.phone;
    for(const [key,v] of Object.entries(cue.weights))weights[key]=(weights[key]||0)+v*amount;
    total+=amount;
  }
  if(total>1)for(const k in weights)weights[k]/=total;
  $("timeline").value=t;$("clock").value=t.toFixed(2)+" s";$("status").value=phone;
  pose(weights);
}
if(voice){
  $("timeline").max=rig.speech.duration;
  $("clock").value="0.00 s";
  $("timeline").oninput=()=>{stop();voice.currentTime=+$("timeline").value;speech(voice.currentTime)};
  $("speak").onclick=async()=>{
    if(!voice.paused){stop();return}
    stop();
    if(voice.ended)voice.currentTime=0;
    try{await voice.play()}catch(e){$("error").textContent=e.message;return}
    $("speak").textContent="Pause";
    function step(){
      if(voice.paused)return;
      speech(voice.currentTime);
      raf=requestAnimationFrame(step);
    }
    step();
  };
  voice.onended=()=>{$("speak").textContent="Play voice";$("status").value="Rest";pose({})};
}else $("playback").hidden=true;
if(location.protocol==="http:" && location.hostname==="127.0.0.1"){
  $("live").hidden=false;
  $("live").onclick=()=>{
    if(stream){manual({},"Neutral");return}
    stop();last=0;pose({});
    $("live").textContent="Disconnect";$("status").value="Waiting";
    stream=new EventSource("/events");
    let latest;
    stream.onmessage=event=>{
      latest=JSON.parse(event.data);last=performance.now();
      if(!raf)raf=requestAnimationFrame(()=>{
        raf=0;$("status").value="Live "+latest.frame;pose(latest.pose);
      });
    };
    watchdog=setInterval(()=>{
      if(last && performance.now()-last>400){
        last=0;$("status").value="Waiting";pose({});
      }
    },100);
  };
}
