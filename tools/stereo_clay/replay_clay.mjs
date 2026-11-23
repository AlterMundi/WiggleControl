// Offline material adapter using the owning Atelier geometry/history modules.
// No browser, sensor, deployment or stable-source mutation. Local units are mm.
import {readFile,writeFile,mkdir} from 'node:fs/promises';
import {resolve,join} from 'node:path';
import {pathToFileURL} from 'node:url';
import {createHash} from 'node:crypto';
import {gzipSync,gunzipSync} from 'node:zlib';
import {execFileSync} from 'node:child_process';
import {createMaterialResponse} from './material_core.mjs';
import {createMeshSession} from './mesh_session.mjs';

const [appArg,outputArg,...rest]=process.argv.slice(2);
if(!appArg||!outputArg)throw Error('Usage:node replay_clay.mjs SOURCE_APP NEW_OUTPUT [PROBE_POLICY_JSON PROBE_MANIFEST_JSON]');
const app=resolve(appArg),output=resolve(outputArg);await mkdir(output,{mode:0o700});
const hash=data=>createHash('sha256').update(data).digest('hex');
const bytes=a=>Buffer.from(a.buffer,a.byteOffset,a.byteLength);
const gzipDecode=compressed=>{const data=gunzipSync(compressed);return data.buffer.slice(data.byteOffset,data.byteOffset+data.byteLength);};
const geometry=await import(pathToFileURL(join(app,'src/geometry.js')).href);
const {History}=await import(pathToFileURL(join(app,'src/history.js')).href);
const THREE=await import(pathToFileURL(join(app,'node_modules/three/build/three.module.js')).href);
const {makeMesh,applyBrush,refreshGeometry,disposeMesh}=geometry;
const {volume}=createMaterialResponse(THREE,geometry);
const report={schema:'vrsculpt2cam.clay-mesh-probe/v2',sourceRevision:execFileSync('git',['-C',app,'rev-parse','HEAD'],{encoding:'utf8'}).trim(),
  sourceHashes:{},ownCode:hash(await readFile(new URL(import.meta.url))),units:'Local millimetres; object scale2; observation metres',
  node:process.version,three:THREE.REVISION,integrationCode:hash(await readFile(new URL('./time_response.mjs',import.meta.url))),
  integration:'Source-time gain and speed cap; maximum50ms substeps; gaps>100ms cancel before material updates',
  portableCoreHashes:{},
  response:'Tool response with inferred penetration/motion gains; not force or a constitutive clay solver',cases:[]};
for(const name of ['material_core.mjs','mesh_session.mjs'])report.portableCoreHashes[name]=hash(await readFile(new URL(name,import.meta.url)));
for(const name of ['geometry.js','history.js','project.js'])report.sourceHashes[name]=hash(await readFile(join(app,'src',name)));


function inspect(mesh){
  const p=mesh.geometry.attributes.position.array,ix=mesh.geometry.index.array,edges=new Map();
  let minArea=Infinity;
  for(let f=0;f<ix.length;f+=3){
    const v=[0,1,2].map(k=>new THREE.Vector3().fromArray(p,ix[f+k]*3));
    const area=v[1].clone().sub(v[0]).cross(v[2].clone().sub(v[0])).length()/2;minArea=Math.min(minArea,area);
    for(let k=0;k<3;k++){const a=ix[f+k],b=ix[f+(k+1)%3],key=a<b?`${a}:${b}`:`${b}:${a}`;edges.set(key,(edges.get(key)||0)+1);}
  }
  return {triangles:ix.length/3,vertices:p.length/3,nonTwoFaceEdges:[...edges.values()].filter(n=>n!==2).length,
    minTriangleAreaMm2:minArea,allFinite:p.every(Number.isFinite),worldVolumeMm3:volume(mesh),
    maxAbsLocalMm:p.reduce((a,v)=>Math.max(a,Math.abs(v)),0),
    limitation:'Fixed topology/finite/nondegenerate checks do not prove absence of self intersections'};
}



async function runCase(name,tool,frames,center,preserveVolume,controls={}){
  const mesh=makeMesh('sphere');mesh.scale.setScalar(2);
  const p=mesh.geometry.attributes.position.array,ix=mesh.geometry.index.array;
  // All tools receive the same controlled bump. This is source geometry, not an
  // inferred artifact from the detector; smooth has a non-flat feature to remove.
  for(let i=0;i<5;i++)applyBrush(mesh,new THREE.Vector3(40,0,0),new THREE.Vector3(1,0,0),
    {kind:'clay',radius:9,strength:.7,invert:false,symmetry:false},new Map());
  const session=createMeshSession({mesh,THREE,geometry,History,tool,center,preserveVolume,coupled:Boolean(controls.coupled)});
  const {initial,targetVolume}=session,initialHash=hash(bytes(initial)),coupledTrace=[];
  let frameCount=0;
  const input=typeof frames==='function'?frames({mesh,THREE,geometry}):frames;
  for await(const frame of input){
    frameCount++;const beforeHash=controls.coupled?hash(bytes(p)):null;
    const materialMs=session.consume(frame);
    if(controls.coupled){
      const afterHash=hash(bytes(p));
      const frozen=frame.diagnostics?.paused||frame.events.some(e=>['pause','resume'].includes(e.phase));
      if(frozen&&!frame.events.some(e=>e.phase==='cancel')&&beforeHash!==afterHash)throw Error('Paused/resume frame mutated mesh');
      if(frame.diagnostics?.mode==='ui'&&frame.events.some(e=>['start','update'].includes(e.phase)))throw Error('UI edited material');
      coupledTrace.push({...frame,beforeHash,afterHash,materialMs,
        combinedLoopMs:frame.loopStartMs===undefined?null:performance.now()-frame.loopStartMs});
    }
  }
  const {transaction,history,cancelChecks,changedVertices,sourceIntervalsMs,substeps,commits,durations,airOperationsSuppressed}=session;
  if(transaction!==null)throw Error('No terminal release or cancel');
  const finalHash=hash(bytes(p));let undoCount=0,redoCount=0;
  while(history.undo())undoCount++;
  const undoExact=hash(bytes(p))===initialHash;
  while(history.redo())redoCount++;
  const redoExact=hash(bytes(p))===finalHash;
  if(!undoExact||!redoExact||cancelChecks.some(c=>!c.byteExact))throw Error('Exact history/cancel failed');
  const inspection=inspect(mesh);
  if(!inspection.allFinite||inspection.nonTwoFaceEdges||inspection.minTriangleAreaMm2<=1e-10)throw Error('Invalid resulting mesh');
  let maxDisplacement=0;
  for(let i=0;i<p.length;i+=3)maxDisplacement=Math.max(maxDisplacement,Math.hypot(p[i]-initial[i],p[i+1]-initial[i+1],p[i+2]-initial[i+2])*2);
  const file=name+'.positions.f32le.gz';await writeFile(join(output,file),gzipSync(bytes(p)));
  const result={name,tool,preserveVolume,frames:frameCount,commits,undoCount,redoCount,undoExact,redoExact,cancelChecks,
    airOperationsSuppressed,
    changedFrameVertexVisits:changedVertices,sourceIntervalsMs,substeps,maxWorldDisplacementMm:maxDisplacement,
    initialVolumeMm3:targetVolume,relativeVolumeChange:(inspection.worldVolumeMm3-targetVolume)/targetVolume,
    initialHash,finalHash,cpuResponseMs:{p50:quantile(durations,.5),p95:quantile(durations,.95),max:Math.max(...durations)},
    inspection,export:{file,sha256:hash(await readFile(join(output,file))),format:'gzip little-endian float32 local-mm positions; index file shared'}};
  if(report.indexHash===undefined){
    const file='source.indices.u32le.gz',indices=new Uint32Array(ix);await writeFile(join(output,file),gzipSync(bytes(indices)));
    report.indexHash=hash(bytes(indices));report.indexExport={file,sha256:hash(await readFile(join(output,file)))};
  }
  if(controls.coupled){
    const traceFile=name+'.trace.json';await writeFile(join(output,traceFile),JSON.stringify(coupledTrace,null,2)+'\n');
    result.trace={file:traceFile,sha256:hash(await readFile(join(output,traceFile)))};
  }
  disposeMesh(mesh);return result;
}

function quantile(values,fraction){const ordered=[...values].sort((a,b)=>a-b);return ordered[Math.max(0,Math.ceil(fraction*ordered.length)-1)];}

function idealFrames(tool,cancel=false,reverse=false,hz=20){
  const frames=[];const both=tool==='squeeze';
  const updates=Math.round(hz*.9);
  for(let frame=0;frame<=updates;frame++){
    const events=[];
    if(frame===0)events.push({phase:'begin',transaction:1});
    for(const hand of both?['left','right']:['left']){
      const x=(hand==='left'?1:-1)*(.08+(tool==='pull'?frame/hz*.01:0));
      events.push({phase:frame===0?'start':'update',transaction:1,contact:hand,position_m:[x,0,0],gap_m:-.002});
    }
    if(reverse)events.reverse();
    // Preserve begin ahead of the reversed owner list.
    events.sort((a,b)=>(a.phase==='begin'?-1:0)-(b.phase==='begin'?-1:0));
    frames.push({frame,source_us:Math.round(frame*1e6/hz),events});
  }
  frames.push({frame:updates+1,source_us:Math.round((updates+1)*1e6/hz),events:cancel?[{phase:'cancel',transaction:1,reason:'controlled-loss',contacts:both?['left','right']:['left']}]:
    [...(both?['left','right']:['left']).map(contact=>({phase:'end',transaction:1,contact})),{phase:'commit',transaction:1}]});
  return frames;
}

if(rest[0]==='--coupled'){
  const {coupledFrames,SCENARIOS,controls:colliderControls}=await import('./coupled_frames.mjs');
  report.colliderControls=await colliderControls({THREE,geometry});
  report.coupledSourceHashes={};
  for(const name of ['coupled_frames.mjs','current_mesh_collision.mjs','contact_bridge.mjs','contact_bridge.py','contact_candidate.py'])
    report.coupledSourceHashes[name]=hash(await readFile(new URL(name,import.meta.url)));
  for(const scenario of SCENARIOS)report.cases.push(await runCase(scenario.name,scenario.tool,
    context=>coupledFrames(scenario,context),[0,0,0],scenario.tool==='squeeze',{coupled:true}));
  report.contactScope='Current outward oriented mesh, local nearest-face signed sphere gap; controlled verified owner tokens, not measured physical hands/force';
}else{
for(const tool of ['press','smooth','pinch','pull','squeeze'])report.cases.push(await runCase('ideal-'+tool,tool,idealFrames(tool),[0,0,0],tool==='squeeze'));
report.cases.push(await runCase('ideal-squeeze-reversed','squeeze',idealFrames('squeeze',false,true),[0,0,0],true));
report.cases.push(await runCase('ideal-bilateral-loss','squeeze',idealFrames('squeeze',true),[0,0,0],true));
if(report.cases.find(c=>c.name==='ideal-squeeze').finalHash!==report.cases.find(c=>c.name==='ideal-squeeze-reversed').finalHash)
  throw Error('Bilateral owner-order invariance failed');
report.cadenceComparisons=[];
for(const tool of ['press','smooth','pull','squeeze']){
  const baseline=report.cases.find(c=>c.name==='ideal-'+tool);
  const baselineData=new Float32Array(gzipDecode(await readFile(join(output,baseline.export.file))));
  for(const hz of [10,30,60]){
    const result=await runCase(`cadence-${tool}-${hz}hz`,tool,idealFrames(tool,false,false,hz),[0,0,0],tool==='squeeze');
    report.cases.push(result);
    const actual=new Float32Array(gzipDecode(await readFile(join(output,result.export.file))));
    let maximum=0,sum=0;
    for(let i=0;i<actual.length;i+=3){const error=Math.hypot(actual[i]-baselineData[i],actual[i+1]-baselineData[i+1],actual[i+2]-baselineData[i+2])*2;maximum=Math.max(maximum,error);sum+=error*error;}
    report.cadenceComparisons.push({tool,hz,baselineHz:20,durationSeconds:.9,byteEqual:result.finalHash===baseline.finalHash,
      maxPositionDifferenceMm:maximum,rmsPositionDifferenceMm:Math.sqrt(sum/(actual.length/3))});
  }
}
if(rest.length){
  const [probePath,manifestPath]=rest;const probe=JSON.parse(await readFile(resolve(probePath),'utf8'));
  const manifest=JSON.parse(await readFile(resolve(manifestPath),'utf8'));
  const frames=probe.trace.map(f=>({frame:f.frame,source_us:f.source_us,events:f.events}));
  frames.push({frame:frames.length,source_us:frames.at(-1).source_us+150000,events:probe.summary.terminal_events});
  report.inputProbeHash=hash(await readFile(resolve(probePath)));
  report.cases.push(await runCase('detector-event-replay','press',frames,manifest.object.center_m,false));
}
}
report.processPeakRssKiB=process.resourceUsage().maxRSS;
report.limits=['CPU deformation excludes capture/inference/display and is not motion-to-photon latency',
  'Ideal controls bypass perception; probe replay remains synthetic and provisional',
  'Press/smooth/pinch reuse native brushes; pull is a fixed-weight local grab response',
  'Global volume rescaling is deliberate visual redistribution, not incompressible clay physics',
  'No whole-surface self-intersection certification or human material acceptance; coupled probes have separately declared local signed-gap/ownership limits',
  'Volume/SDF comparison is in its separate companion probe; physical validation remains unexecuted'];
await writeFile(join(output,'report.json'),JSON.stringify(report,null,2)+'\n');
console.log(JSON.stringify(report.cases.map(c=>({name:c.name,commits:c.commits,maxDisplacementMm:c.maxWorldDisplacementMm,
  volumeChange:c.relativeVolumeChange,cpuMs:c.cpuResponseMs,undoExact:c.undoExact,redoExact:c.redoExact,cancels:c.cancelChecks}))));
