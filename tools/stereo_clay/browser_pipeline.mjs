// Actual browser material/render fixture. Same portable core as Node controls.
import * as THREE from 'three';
import * as geometry from 'native-geometry';
import {History} from 'native-history';
import {createMeshSession,byteEqual} from './mesh_session.mjs';
import {currentMeshSphere} from './current_mesh_collision.mjs';

export async function createPipeline(config){
  if(!['controlled','detector'].includes(config.input))throw Error('Pipeline input');
  const initialized=performance.now(),mesh=geometry.makeMesh('sphere');mesh.scale.setScalar(2);
  for(let i=0;i<5;i++)geometry.applyBrush(mesh,new THREE.Vector3(40,0,0),new THREE.Vector3(1,0,0),
    {kind:'clay',radius:9,strength:.7,invert:false,symmetry:false},new Map());
  const session=createMeshSession({mesh,THREE,geometry,History,tool:'squeeze',preserveVolume:true,coupled:true});
  const canvas=document.createElement('canvas');canvas.id='sculpt-render';document.body.append(canvas);
  const renderer=new THREE.WebGLRenderer({canvas,antialias:false,preserveDrawingBuffer:true});renderer.setPixelRatio(1);renderer.setSize(640,480);
  renderer.setClearColor('#252832');
  const scene=new THREE.Scene();scene.add(mesh,new THREE.HemisphereLight(0xffffff,0x444455,2));
  const light=new THREE.DirectionalLight(0xffffff,3);light.position.set(150,200,250);scene.add(light);
  const camera=new THREE.PerspectiveCamera(42,640/480,1,1500);camera.position.set(240,140,270);camera.lookAt(0,0,0);
  const gl=renderer.getContext(),debug=gl.getExtension('WEBGL_debug_renderer_info');
  const backend=debug?gl.getParameter(debug.UNMASKED_RENDERER_WEBGL):gl.getParameter(gl.RENDERER);
  const hash=async array=>Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',new Uint8Array(array.buffer,array.byteOffset,array.byteLength))),v=>v.toString(16).padStart(2,'0')).join('');
  async function render(){
    const waitStart=performance.now();await new Promise(r=>requestAnimationFrame(r));
    const begin=performance.now();renderer.render(scene,camera);const submitted=performance.now();
    const fence=gl.fenceSync(gl.SYNC_GPU_COMMANDS_COMPLETE,0);if(!fence)throw Error('No WebGL2 fence');gl.flush();
    try{
      while(true){
        const status=gl.clientWaitSync(fence,0,0);
        if(status===gl.ALREADY_SIGNALED||status===gl.CONDITION_SATISFIED)break;
        if(status===gl.WAIT_FAILED||performance.now()-submitted>2000)throw Error('GPU fence failed/timeout');
        await new Promise(r=>setTimeout(r,1));
      }
    }finally{gl.deleteSync(fence);}
    return {rafWaitMs:begin-waitStart,renderSubmitMs:submitted-begin,gpuFenceWaitMs:performance.now()-submitted,
      gpuCompletePageMs:performance.now(),drawCalls:renderer.info.render.calls,triangles:renderer.info.render.triangles};
  }
  await render();await render();
  const configured=await globalThis.researchRPC({type:'configure-perception',cameras:config.cameras});
  config.objectCenterM=configured.scene_center_m;
  const initialHash=await hash(mesh.geometry.attributes.position.array),records=[],watchdog=[];
  const support=[1,-1].map(side=>currentMeshSphere(mesh,[side*.2,0,0],.006,THREE).nearest_m[0]);
  const initMs=performance.now()-initialized;
  let started=null,originUs=null,endMs=null,timer=null,busy=false,idle=null,resolveIdle=null,stopping=false,fatal=null;
  let timerSkipped=0,previousTimer=null,lastSourceUs=0;
  const nowUs=()=>originUs+Math.round((performance.now()-started)*1000);
  async function action(fn){
    while(busy)await idle;
    if(fatal)throw fatal;
    busy=true;idle=new Promise(r=>{resolveIdle=r;});
    try{return await fn();}finally{busy=false;resolveIdle();}
  }
  function consume(reply,source_us){
    lastSourceUs=Math.max(lastSourceUs,source_us);
    return session.consume({source_us:lastSourceUs,events:reply.events});
  }
  function controlled(t){
    const clear=t<600||!config.heldStop&&t>=2300,gap=clear?.012:-.003;
    return [1,-1].map((side,i)=>{
      const position=[support[i]+side*(.006+gap),0,0],query=currentMeshSphere(mesh,position,.006,THREE);
      const quality=!(side===-1&&t>=1250&&t<(config.loss==='long'?1550:1300));
      return {id:`controlled-${side}:index`,owner_token:`declared-control-epoch:${side}`,position_m:position,
        gap_m:quality?query.gap_m:null,quality};
    });
  }
  return {
    start(t){
      ({started,originUs,endMs}=t);previousTimer=performance.now();
      timer=setInterval(()=>{
        const at=performance.now(),intervalMs=at-previousTimer;previousTimer=at;
        if(stopping)return;
        if(busy){timerSkipped++;watchdog.push({atElapsedMs:at-started,intervalMs,skipped:'editor-action-in-flight'});return;}
        void action(async()=>{
          const requestUs=nowUs(),reply=await globalThis.researchRPC({type:'tick',now_us:requestUs});
          const resultUs=nowUs();
          const materialMs=reply.events.length?consume(reply,lastSourceUs):0;
          const materialAppliedUs=nowUs();
          const draw=reply.events.length?await render():null;
          watchdog.push({atElapsedMs:at-started,intervalMs,requestUs,resultUs,materialAppliedUs,
            gpuCompleteUs:draw?nowUs():null,events:reply.events,materialMs,draw});
          if(watchdog.length>1024)throw Error('Finite watchdog bound');
        }).catch(e=>{fatal=e;clearInterval(timer);});
      },8);
    },
    async onPair(pair){return action(async()=>{
      if(nowUs()-originUs>=endMs*1000){records.push({frame:pair.frame,ignored:'after-source-end'});return {ignored:'after-source-end'};}
      const begin=performance.now();let observation=null,perceptionMs=0,samples=[];
      if(config.input==='detector'){
        const at=performance.now(),reply=await globalThis.researchRPC({type:'perceive',now_us:nowUs(),exposure_us:pair.exposureUs,
          pixels:pair.rows.map(r=>r.landmarks.map(hand=>hand.map(p=>[p.x*config.width,p.y*config.height])))});
        observation=reply.observation;perceptionMs=performance.now()-at;
        for(const hand of observation.tracks)for(const j of [4,8,12,16,20]){
          const point=hand.points[j].position_m,local=point?.map((v,k)=>v-config.objectCenterM[k]);
          const query=local?currentMeshSphere(mesh,local,.006,THREE):null;
          samples.push({id:`track-${hand.id}:${j}`,owner_token:`provisional-tracker-epoch1:${hand.id}`,position_m:local,
            gap_m:query?.gap_m??null,quality:local!==null&&local!==undefined});
        }
      }else samples=controlled(pair.sourceElapsedMs);
      const queryEnd=performance.now(),sourceUs=Math.min(...pair.exposureUs);
      if(nowUs()-originUs>=endMs*1000){
        const record={frame:pair.frame,ignored:'source-ended-before-contact',observation};records.push(record);return record;
      }
      const reply=await globalThis.researchRPC({type:'observe',now_us:nowUs(),source_us:sourceUs,samples,mode:'material'});
      const contactEnd=performance.now(),before=new Float32Array(mesh.geometry.attributes.position.array);
      if(nowUs()-originUs>=endMs*1000){
        const stopUs=nowUs(),stopReply=await globalThis.researchRPC({type:'observe',now_us:stopUs,source_us:stopUs,samples:[],mode:'stop'});
        const events=session.transaction===null?[]:[{phase:'cancel',transaction:session.transaction,reason:'source-ended-before-editor-apply'}];
        const materialMs=consume({events},lastSourceUs),draw=await render();
        const record={frame:pair.frame,ignored:'source-ended-before-editor-apply',discardedContactEvents:reply.events,
          producerStopEvents:stopReply.events,editorCancelEvents:events,materialMs,draw};records.push(record);return record;
      }
      const materialMs=consume(reply,sourceUs),changed=!byteEqual(before,mesh.geometry.attributes.position.array);
      const draw=await render(),now=performance.now();
      const record={frame:pair.frame,sourceUs,sourceElapsedMs:pair.sourceElapsedMs,observation,samples,events:reply.events,
        paused:reply.paused,active:reply.active,changed,perceptionMs,queryAndPerceptionMs:queryEnd-begin,
        contactRPCMs:contactEnd-queryEnd,materialMs,draw,
        sourceToGpuCompleteMs:now-started-(sourceUs-originUs)/1000,editorWallMs:now-begin};
      records.push(record);return record;
    });},
    async finish(){
      stopping=true;clearInterval(timer);if(busy)await idle;
      if(fatal)throw fatal;
      const stopUs=nowUs();
      const terminal=await globalThis.researchRPC({type:'observe',now_us:stopUs,source_us:stopUs,samples:[],mode:'stop'});
      const terminalMaterialMs=consume(terminal,Math.max(lastSourceUs,terminal.source_us??lastSourceUs));
      const terminalDraw=await render(),finalPositions=new Float32Array(mesh.geometry.attributes.position.array),finalHash=await hash(finalPositions);
      while(session.history.undo()){}
      const undoExact=byteEqual(mesh.geometry.attributes.position.array,session.initial);
      while(session.history.redo()){}
      const redoExact=byteEqual(mesh.geometry.attributes.position.array,finalPositions);
      if(!undoExact||!redoExact||session.transaction!==null)throw Error('Browser history or terminal ownership failed');
      globalThis.pipelinePreview={initialHash,finalHash,records};
      return {input:config.input,backend,initMs,objectCenterM:config.objectCenterM,
        rendererSize:[640,480],triangles:mesh.geometry.index.count/3,initialHash,finalHash,
        commits:session.commits,cancelChecks:session.cancelChecks,undoExact,redoExact,records,watchdog,timerSkipped,
        terminalEvents:terminal.events,terminalMaterialMs,terminalDraw,
        finalPositions:Array.from(finalPositions),indices:Array.from(mesh.geometry.index.array),
        previewPngBase64:canvas.toDataURL('image/png').split(',')[1],
        meaning:'Actual browser WebGL2 submission/fence, native material and Python perception/contact on synthetic source; no physical capture or scanout'};
    },
    async dispose(){stopping=true;clearInterval(timer);if(busy)await idle;geometry.disposeMesh(mesh);renderer.dispose();canvas.remove();}
  };
}
