// Finite offline comparison worker. Never opens a sensor or emits OS input.
let model=null,canvas=null,context=null;
self.onmessage=async({data})=>{
  const {id,type}=data;
  try{
    if(type==='init'){
      if(model)throw Error('Model already initialized');
      const started=performance.now();
      const {FilesetResolver,HandLandmarker}=await import('/assets/vision_bundle.mjs');
      const files=await FilesetResolver.forVisionTasks('/assets');
      canvas=new OffscreenCanvas(data.width,data.height);context=canvas.getContext('2d');
      model=await HandLandmarker.createFromOptions(files,{
        baseOptions:{modelAssetPath:'/assets/hand_landmarker.task',delegate:'CPU'},
        canvas:new OffscreenCanvas(1,1),runningMode:data.mode,numHands:2,
        minHandDetectionConfidence:.5,minHandPresenceConfidence:.5,minTrackingConfidence:.5});
      self.postMessage({id,initMs:performance.now()-started});
    }else if(type==='frame'){
      try{
        if(!model)throw Error('Model unavailable');
        const receivedAbsoluteMs=performance.timeOrigin+performance.now();
        const drawStart=performance.now();context.drawImage(data.bitmap,0,0);
        const begin=performance.now();
        const result=data.mode==='VIDEO'?model.detectForVideo(canvas,data.sourceUs/1000):model.detect(canvas);
        const end=performance.now();
        self.postMessage({id,drawMs:begin-drawStart,inferenceMs:end-begin,
          workerReceivedAbsoluteMs:receivedAbsoluteMs,
          workerInferenceStartAbsoluteMs:performance.timeOrigin+begin,
          workerInferenceEndAbsoluteMs:performance.timeOrigin+end,
          landmarks:result.landmarks,worldLandmarks:result.worldLandmarks,handedness:result.handedness});
      }finally{data.bitmap.close();}
    }else if(type==='close'){
      model?.close();model=null;self.postMessage({id,modelClosed:true});
    }else throw Error('Unknown request');
  }catch(error){self.postMessage({id,error:String(error)});}
};
