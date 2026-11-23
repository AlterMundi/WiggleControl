// Portable native-history/material seam, extracted from the offline replay.
import {integrationSteps} from './time_response.mjs';
import {createMaterialResponse} from './material_core.mjs';
export function byteEqual(a,b){
  const x=new Uint8Array(a.buffer,a.byteOffset,a.byteLength),y=new Uint8Array(b.buffer,b.byteOffset,b.byteLength);
  return x.length===y.length&&x.every((v,i)=>v===y[i]);
}
export function createMeshSession({mesh,THREE,geometry,History,tool,center=[0,0,0],preserveVolume=false,coupled=true}){
  const {refreshGeometry}=geometry,{volume,applyFrame}=createMaterialResponse(THREE,geometry);
  const p=mesh.geometry.attributes.position.array,initial=new Float32Array(p),targetVolume=volume(mesh);
  const history=new History(),grips=new Map(),previousOperations=new Map();
  const s={initial,targetVolume,history,transaction:null,snapshot:null,previousSourceUs:0,
    commits:0,airOperationsSuppressed:0,durations:[],cancelChecks:[],changedVertices:[],sourceIntervalsMs:[],substeps:[]};
  const restore=data=>{p.set(data);refreshGeometry(mesh);};
  s.consume=frame=>{
    const start=performance.now();
    for(const event of frame.events){
      if(event.phase==='begin'){
        if(s.transaction!==null)throw Error('Overlapping object transactions');
        s.transaction=event.transaction;s.snapshot=new Float32Array(p);
      }
      if(['start','update','end','commit','cancel','pause','resume'].includes(event.phase)&&event.transaction!==s.transaction)
        throw Error('Contact transaction does not own object');
      if(event.phase==='pause')previousOperations.clear();
      if(event.phase==='resume')for(const sample of event.samples){
        const position=new THREE.Vector3(...sample.position_m.map((v,i)=>(v-center[i])*1000/2));
        grips.get(sample.id)?.position.copy(position);previousOperations.set(sample.id,position.toArray());
      }
    }
    const operations=frame.events.filter(e=>['start','update'].includes(e.phase)).map(e=>{
      const op={contact:e.contact,localMm:e.position_m.map((v,i)=>(v-center[i])*1000/2)};
      if(!coupled)return op;
      const gain=tool==='pull'?1:Math.max(0,Math.min(1,-e.gap_m/.006));
      if(gain===0)s.airOperationsSuppressed++;
      return {...op,gain,radiusWorldMm:op.contact.includes('palm')?28:14};
    });
    if(operations.length&&s.transaction===null)throw Error('Material mutation without transaction');
    if(!Number.isSafeInteger(frame.source_us)||frame.source_us<s.previousSourceUs)throw Error('Missing/regressing frame source time');
    s.sourceIntervalsMs.push((frame.source_us-s.previousSourceUs)/1000);
    if(operations.length){
      const steps=integrationSteps(s.previousSourceUs,frame.source_us);let visits=0;
      for(const step of steps){
        const interpolated=operations.map(op=>{
          const before=previousOperations.get(op.contact)||op.localMm;
          return {...op,localMm:op.localMm.map((v,i)=>before[i]+(v-before[i])*step.fraction)};
        });
        visits+=applyFrame(mesh,interpolated,tool,grips,targetVolume,preserveVolume,step.seconds);
      }
      s.changedVertices.push(visits);s.substeps.push(steps.length);
      for(const op of operations)previousOperations.set(op.contact,op.localMm);
    }
    s.previousSourceUs=frame.source_us;
    for(const event of frame.events){
      if(event.phase==='end'){grips.delete(event.contact);previousOperations.delete(event.contact);}
      if(event.phase==='cancel'){
        const snapshot=s.snapshot;restore(snapshot);
        s.cancelChecks.push({reason:event.reason,byteExact:byteEqual(p,snapshot)});
        s.transaction=null;s.snapshot=null;grips.clear();previousOperations.clear();
      }
      if(event.phase==='commit'){
        const before=s.snapshot,after=new Float32Array(p);
        history.push({bytes:before.byteLength+after.byteLength,undo:()=>restore(before),redo:()=>restore(after)});
        s.transaction=null;s.snapshot=null;grips.clear();previousOperations.clear();s.commits++;
      }
    }
    const elapsed=performance.now()-start;s.durations.push(elapsed);return elapsed;
  };
  return s;
}
