// Serialized into the offline browser by Playwright; no outer closure or sensor.
export async function pairedInferenceInPage({input,mode,schedule,fps,width,height}){
  const {selectFrame}=await import('/research/scheduling.mjs');
  const {startEventloopProbe}=await import('/research/eventloop_probe.mjs');
  const {FilesetResolver,HandLandmarker}=await import('/assets/vision_bundle.mjs');
  if(input.length*2*width*height*4>512*1024**2)throw Error('Decoded fixture bound512MiB');
  const files=await FilesetResolver.forVisionTasks('/assets'),models=[],bitmaps=[],initMs=[];
  const views=[0,1].map(view=>({rows:input.map(f=>({...f.views[view],frame:f.frame,view,processed:false,
    skipReason:'not-admitted',decodeDrawMs:null,inferenceMs:null,landmarks:[],worldLandmarks:[],handedness:[]}))}));
  const canvas=document.getElementById('frame'),ctx=canvas.getContext('2d');
  canvas.width=width;canvas.height=height;
  let stopProbe=null;
  try{
    for(let view=0;view<2;view++){
      const started=performance.now();
      models.push(await HandLandmarker.createFromOptions(files,{baseOptions:{modelAssetPath:'/assets/hand_landmarker.task',delegate:'CPU'},
        runningMode:mode,numHands:2,minHandDetectionConfidence:.5,minHandPresenceConfidence:.5,minTrackingConfidence:.5}));
      initMs.push(performance.now()-started);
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
    stopProbe=startEventloopProbe();let last=-1;
    while(true){
      const now=performance.now()-started,choice=selectFrame(availability,last,now,schedule,endMs);
      if(choice.terminal)break;
      if(choice.waitMs!==undefined){await new Promise(r=>setTimeout(r,choice.waitMs));continue;}
      const frame=input[choice.index],serviceStart=performance.now()-started;
      for(const view of [0,1]){
        if(frame.views[view].available===false){views[view].rows[choice.index].skipReason='declared-camera-drop';continue;}
        const loadStart=performance.now();ctx.drawImage(bitmaps[choice.index][view],0,0);
        const inferenceStart=performance.now();
        const result=mode==='VIDEO'?models[view].detectForVideo(canvas,frame.views[view].sourceUs/1000):models[view].detect(canvas);
        const inferenceEnd=performance.now();
        views[view].rows[choice.index]={...views[view].rows[choice.index],processed:true,skipReason:null,
          decodeDrawMs:inferenceStart-loadStart,inferenceMs:inferenceEnd-inferenceStart,
          hostLoadStartMs:loadStart,hostResultMs:inferenceEnd,
          individualResultElapsedMs:inferenceEnd-started,
          landmarks:result.landmarks,worldLandmarks:result.worldLandmarks,handedness:result.handedness};
      }
      const end=performance.now()-started;
      for(const view of [0,1])Object.assign(views[view].rows[choice.index],{
        pairedResultElapsedMs:end,virtualSourceAgeMs:end-(frame.exposureUs[view]-originUs)/1000,
        afterSourceEnd:end>=endMs});
      trace.push({frame:frame.frame,sourceUs:Math.max(...frame.exposureUs),exposureUs:frame.exposureUs,
        serviceStartElapsedMs:serviceStart,serviceEndElapsedMs:end,
        oldestVirtualSourceAgeMs:end-(Math.min(...frame.exposureUs)-originUs)/1000,afterSourceEnd:end>=endMs});
      last=choice.index;
    }
    for(const [view,result] of views.entries()){result.initMs=initMs[view];result.modelClosed=true;}
    const eventloop=stopProbe();stopProbe=null;
    return {views,trace,eventloop,sourceOriginUs:originUs,sourceEndVirtualMs:endMs,
      serviceWallMs:performance.now()-started,preloadMs,
      timingMeaning:'Actual sequential model service in wall time against a synthetic prerecorded exposure timeline; not real capture latency'};
  }finally{
    stopProbe?.();
    for(const model of models)model.close();
    for(const pair of bitmaps)for(const bitmap of pair)bitmap?.close();
  }
}
