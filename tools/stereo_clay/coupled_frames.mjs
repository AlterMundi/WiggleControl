// Deterministic metric probe paths, not a claim of actual hand perception.
import {contactClient} from './contact_bridge.mjs';
import {currentMeshSphere} from './current_mesh_collision.mjs';

export const SCENARIOS=[];
for(const policy of ['cancel','pause']){
  for(const tool of ['press','smooth','pinch','pull','squeeze'])SCENARIOS.push({name:`coupled-${tool}-${policy}`,tool,policy,kind:'normal'});
  for(const kind of ['short-loss','long-loss','owner-change','owner-change-direct','large-jump','ui','unknown-onset','air','palm'])
    SCENARIOS.push({name:`coupled-${kind}-${policy}`,tool:kind==='palm'?'press':'squeeze',policy,kind});
}
SCENARIOS.push({name:'coupled-squeeze-reversed',tool:'squeeze',policy:'pause',kind:'normal',reverse:true});
SCENARIOS.push({name:'coupled-pull-short-loss-pause',tool:'pull',policy:'pause',kind:'short-loss'});

export async function controls({THREE,geometry}){
  const g=new THREE.BufferGeometry();g.setAttribute('position',new THREE.Float32BufferAttribute([0,-100,-100,0,100,-100,0,0,100],3));g.setIndex([0,1,2]);
  const prepared=geometry.prepareGeometry(g,false),mesh=new THREE.Mesh(prepared,new THREE.MeshBasicMaterial());mesh.scale.setScalar(2);
  const outside=currentMeshSphere(mesh,[.01,0,0],.006,THREE).gap_m,inside=currentMeshSphere(mesh,[-.01,0,0],.006,THREE).gap_m;
  const tangent=currentMeshSphere(mesh,[.006,0,0],.006,THREE).gap_m;
  if(Math.abs(outside-.004)>1e-12||Math.abs(inside+.016)>1e-12||Math.abs(tangent)>1e-12)throw Error('Plane/sign/scale control failed');
  geometry.disposeMesh(mesh);g.dispose();return {planeOutsideGapM:outside,planeInsideGapM:inside,planeTangentGapM:tangent};
}

export async function* coupledFrames(scenario,{mesh,THREE,geometry}){
  const client=contactClient(scenario.policy),radius=scenario.kind==='palm'?.012:.006;
  const frozen=mesh.clone();frozen.geometry=geometry.prepareGeometry(mesh.geometry,false);
  const sides=scenario.tool==='squeeze'?[1,-1]:[1];
  const support=Object.fromEntries(sides.map(side=>[side,currentMeshSphere(mesh,[side*.2,0,0],radius,THREE).nearest_m[0]]));
  const count=32,lossFrame=10;let lastSource=0,requestCount=0,closed=false;
  try{
    for(let i=0;i<count;i++){
      const loopStartMs=performance.now(),source=1+i*50000;lastSource=source;
      const samples=[],gaps=[],beginQuery=performance.now();
      for(const side of sides){
        const key=(side===1?'left':'right')+(scenario.kind==='palm'?':palm':':index');
        let gap=i<4||i>=27?.012:-.003;
        if(scenario.kind==='air'&&i>=17&&i<24)gap=.002;
        let outward=scenario.tool==='pull'&&i>=7&&i<24?(i-7)*.00025:0;
        const y=scenario.tool==='smooth'&&i>=7&&i<24?Math.sin((i-7)/17*Math.PI)*.006:0;
        const position=[support[side]+side*(radius+gap+outward),y,0];
        if(scenario.kind==='large-jump'&&i===11&&side===-1)position[1]+=.03;
        const collision=currentMeshSphere(mesh,position,radius,THREE),stale=currentMeshSphere(frozen,position,radius,THREE);
        const lost=(scenario.kind==='short-loss'&&i===lossFrame||scenario.kind==='long-loss'&&i>=lossFrame&&i<15||['owner-change','large-jump'].includes(scenario.kind)&&i===lossFrame)&&side===sides.at(-1);
        const quality=!(lost||scenario.kind==='unknown-onset'&&i<8);
        const owner=side===-1&&(scenario.kind==='owner-change'&&i>=11||scenario.kind==='owner-change-direct'&&i>=10)?'other-person-epoch':'controlled-'+side+'-epoch1';
        samples.push({id:key,owner_token:owner,position_m:position,gap_m:quality?collision.gap_m:null,quality});
        gaps.push({id:key,quality,position_m:position,radius_m:radius,current:collision,frozen_gap_m:stale.gap_m});
      }
      if(scenario.reverse)samples.reverse();
      const queryMs=performance.now()-beginQuery,mode=scenario.kind==='ui'&&i>=10&&i<15?'ui':'material';
      const before=performance.now(),reply=await client.call({type:'observe',now_us:source,source_us:source,samples,mode});requestCount++;
      yield {frame:i,source_us:source,events:reply.events,loopStartMs,
        diagnostics:{kind:scenario.kind,policy:scenario.policy,mode,paused:reply.paused,active:reply.active,
          gaps,queryMs,bridgeRoundtripMs:performance.now()-before,ownership:'Declared controlled tokens; no real-model owner correctness implied'}};
      if(scenario.kind==='long-loss'&&i===11){
        const now=1+lossFrame*50000+80000,start=performance.now();
        const tick=await client.call({type:'tick',now_us:now});requestCount++;
        yield {frame:'deadline',source_us:source,events:tick.events,loopStartMs:start,
          diagnostics:{kind:'independent-deadline',policy:scenario.policy,mode:'material',paused:tick.paused,active:tick.active,now_us:now,gaps:[]}};
      }
    }
    const result=await client.close();closed=true;requestCount++;
    yield {frame:'stop',source_us:lastSource,events:result.events,
      diagnostics:{kind:'terminal-stop',mode:'stop',paused:false,active:result.active,gaps:[],requests:requestCount}};
  }finally{
    if(!closed)await client.abort();frozen.geometry.dispose();
  }
}
