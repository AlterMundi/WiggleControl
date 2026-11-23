// Serialized into Playwright. Two independent CPU models in classic WebWorkers.
export async function workerPairedInferenceInPage({input,mode,schedule,fps,width,height,pipeline=null}){
  const {selectFrame}=await import('/research/scheduling.mjs');
  const {startEventloopProbe}=await import('/research/eventloop_probe.mjs');
  if(input.length*2*width*height*4>512*1024**2)throw Error('Decoded fixture bound512MiB');
  const workers=[],bitmaps=[],initMs=[],views=[0,1].map(view=>({rows:input.map(f=>({
    ...f.views[view],frame:f.frame,view,processed:false,skipReason:'not-admitted',
    decodeDrawMs:null,inferenceMs:null,landmarks:[],worldLandmarks:[],handedness:[]}))}));
  let stopProbe=null,editor=null;
  function client(){
    const worker=new Worker('/research/stereo-model-worker.js');let sequence=0,pending=null;
    worker.onmessage=({data})=>{
      if(!pending||pending.id!==data.id)return;
      const p=pending;pending=null;clearTimeout(p.timer);
      if(data.error)p.reject(Error(data.error));else p.resolve(data);
    };
    worker.onerror=event=>{if(pending){clearTimeout(pending.timer);pending.reject(Error(event.message));pending=null;}};
    return {worker,call(message,transfer=[]){
      if(pending)throw Error('One in-flight request per view');
      return new Promise((resolve,reject)=>{
        const id=++sequence,timer=setTimeout(()=>{pending=null;reject(Error('Worker response timeout'));},20000);
        pending={id,resolve,reject,timer};worker.postMessage({...message,id},transfer);
      });
    }};
  }
  try{
    if(pipeline)editor=await(await import('/research/browser_bundle.mjs')).createPipeline(pipeline);
    for(let view=0;view<(pipeline?.modelsDisabled?0:2);view++){
      const c=client();workers.push(c);
      initMs.push((await c.call({type:'init',mode,width,height})).initMs);
    }
    const preloadStart=performance.now();
    for(const frame of input){
      const pair=[];
      for(const view of frame.views)pair.push(view.available===false?null:await createImageBitmap(await(await fetch('/images/'+view.image)).blob()));
      bitmaps.push(pair);
    }
    const preloadMs=performance.now()-preloadStart;
    const originUs=Math.min(...input[0].exposureUs);
    const availability=input.map(f=>(Math.max(...f.exposureUs)-originUs)/1000);
    if(availability.some((t,i)=>!Number.isFinite(t)||i&&t<=availability[i-1]))throw Error('Nonmonotonic paired sources');
    const endMs=availability.at(-1)+1000/fps,started=performance.now(),trace=[];
    if(editor)editor.start({started,originUs,endMs});
    stopProbe=startEventloopProbe();let last=-1;
    while(true){
      const choice=selectFrame(availability,last,performance.now()-started,schedule,endMs);
      if(choice.terminal)break;
      if(choice.waitMs!==undefined){await new Promise(r=>setTimeout(r,choice.waitMs));continue;}
      const frame=input[choice.index],serviceStart=performance.now()-started;
      await Promise.all([0,1].map(async view=>{
        const row=views[view].rows[choice.index];
        if(pipeline?.modelsDisabled){row.skipReason='model-disabled-controlled-comparison';return;}
        if(frame.views[view].available===false){row.skipReason='declared-camera-drop';return;}
        const cloneStart=performance.now(),bitmap=await createImageBitmap(bitmaps[choice.index][view]);
        const dispatchMs=performance.now();
        const result=await workers[view].call({type:'frame',bitmap,mode,sourceUs:frame.views[view].sourceUs},[bitmap]);
        const receipt=performance.now();
        const {id,...values}=result;
        Object.assign(row,values,{processed:true,skipReason:null,
          cloneMs:dispatchMs-cloneStart,decodeDrawMs:result.drawMs,
          hostLoadStartMs:cloneStart,hostResultMs:receipt,
          dispatchElapsedMs:dispatchMs-started,individualResultElapsedMs:receipt-started,
          dispatchAbsoluteMs:performance.timeOrigin+dispatchMs,receiptAbsoluteMs:performance.timeOrigin+receipt});
      }));
      const end=performance.now()-started;
      for(const view of [0,1])Object.assign(views[view].rows[choice.index],{
        pairedResultElapsedMs:end,virtualSourceAgeMs:end-(frame.exposureUs[view]-originUs)/1000,afterSourceEnd:end>=endMs});
      const editorResult=editor?await editor.onPair({frame:frame.frame,exposureUs:frame.exposureUs,
        sourceElapsedMs:availability[choice.index],rows:views.map(v=>v.rows[choice.index])}):null;
      trace.push({frame:frame.frame,sourceUs:Math.max(...frame.exposureUs),exposureUs:frame.exposureUs,
        serviceStartElapsedMs:serviceStart,serviceEndElapsedMs:end,
        oldestVirtualSourceAgeMs:end-(Math.min(...frame.exposureUs)-originUs)/1000,afterSourceEnd:end>=endMs,
        editor:editorResult,pipelineEndElapsedMs:performance.now()-started});
      last=choice.index;
      if(performance.now()-started>30000)throw Error('Finite service wall bound30s');
    }
    const editorSummary=editor?await editor.finish():null;
    const serviceWallMs=performance.now()-started,eventloop=stopProbe();stopProbe=null;
    for(const [view,c] of workers.entries()){
      const closed=await c.call({type:'close'});
      if(!closed.modelClosed)throw Error('Model close unconfirmed');
      views[view].initMs=initMs[view];views[view].modelClosed=true;
    }
    if(pipeline?.modelsDisabled)for(const view of views){view.modelCreated=false;view.modelClosed=true;}
    return {views,trace,sourceOriginUs:originUs,sourceEndVirtualMs:endMs,serviceWallMs,preloadMs,eventloop,editorSummary,
      timingMeaning:pipeline?'Actual finite combined browser service, synthetic source; GPU fence is not physical scanout':'Actual concurrent worker service/IPC against a synthetic predecoded exposure timeline; no physical capture or editor rendering'};
  }finally{
    await editor?.dispose();
    stopProbe?.();for(const c of workers)c.worker.terminate();
    for(const pair of bitmaps)for(const bitmap of pair)bitmap?.close();
  }
}
