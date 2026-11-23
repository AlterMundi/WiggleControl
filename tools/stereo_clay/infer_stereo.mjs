// Offline real-model inference on retained synthetic images, never a camera.
import {createServer} from 'node:http';
import {readFile,writeFile,mkdir,stat} from 'node:fs/promises';
import {resolve,join,basename} from 'node:path';
import {pathToFileURL} from 'node:url';
import {createHash} from 'node:crypto';
import {pairedInferenceInPage} from './paired_inference.mjs';
import {workerPairedInferenceInPage} from './workers_paired_inference.mjs';
import {contactClient} from './contact_bridge.mjs';

const [datasetArg,outputArg,...rest]=process.argv.slice(2);
const options=Object.fromEntries(rest.reduce((a,v,i)=>i%2?a:(a.push([v,rest[i+1]]),a),[]));
if(!datasetArg||!outputArg||!options['--assets']||!options['--lock']||!options['--playwright'])
  throw Error('Usage:node infer_stereo.mjs DATASET NEW_OUTPUT --assets ASSET_DIRECTORY --lock ASSET_LOCK --playwright PLAYWRIGHT_INDEX_MJS [--mode VIDEO|IMAGE]');
const mode=options['--mode']||'VIDEO';
const schedule=options['--schedule']||'all';
const execution=options['--execution']||'sequential';
const pipelineInput=options['--pipeline']||null;
const modelsDisabled=options['--pipeline-models']==='off';
const pipelineLoss=options['--pipeline-loss']||'short';
const heldStop=options['--pipeline-held-stop']==='1';
if(!['short','long'].includes(pipelineLoss)||options['--pipeline-held-stop']&&!['0','1'].includes(options['--pipeline-held-stop']))throw Error('Invalid controlled pipeline case');
if((pipelineLoss!=='short'||heldStop)&&pipelineInput!=='controlled')throw Error('Controlled case parameters require controlled input');
if(options['--pipeline-models']&&!['on','off'].includes(options['--pipeline-models']))throw Error('Expected pipeline-models on/off');
if(modelsDisabled&&pipelineInput!=='controlled')throw Error('No-model comparison requires controlled pipeline input');
if(pipelineInput&&(!['detector','controlled'].includes(pipelineInput)||execution!=='workers'||schedule!=='latest-pair'||!options['--app']))
  throw Error('Pipeline requires detector/controlled,workers,latest-pair and --app SOURCE_APP');
if(!['sequential','workers'].includes(execution))throw Error('Expected sequential/workers');
if(execution==='workers'&&schedule==='all')throw Error('Workers comparison requires a paired timeline schedule');
const pixelAudit=options['--pixel-audit']==='1';
if(!['VIDEO','IMAGE'].includes(mode))throw Error('Expected VIDEO or IMAGE');
if(!['all','latest-pair','fifo-pair'].includes(schedule))throw Error('Expected all/latest-pair/fifo-pair');
if(options['--pixel-audit']!==undefined&&!['0','1'].includes(options['--pixel-audit']))throw Error('Expected pixel-audit0/1');
if(pixelAudit&&schedule!=='all')throw Error('Pixel audit currently supported for all-source inference only');
const dataset=resolve(datasetArg),output=resolve(outputArg),assets=resolve(options['--assets']);
await mkdir(output,{mode:0o700});
const hash=data=>createHash('sha256').update(data).digest('hex');
const jsonFile=async path=>JSON.parse(await readFile(path,'utf8'));
const atomic=async(name,data)=>writeFile(join(output,name),JSON.stringify(data,null,2)+'\n',{flag:'wx'});
const manifest=await jsonFile(join(dataset,'manifest.json'));
if(manifest.offline_all_source_only&&schedule!=='all')throw Error('Exposure approximation requires all-source inference; timed integration-end admission is not implemented');
const completion=await jsonFile(join(dataset,'complete.json'));
if(!completion.terminal||hash(await readFile(join(dataset,'manifest.json')))!==completion.manifest_sha256)
  throw Error('Expected completed hash-bound render dataset');
const lock=await jsonFile(resolve(options['--lock']));
const assetHashes={};
for(const [name,pin] of Object.entries(lock.package.files)){
  if(!name.startsWith('package/wasm/')&&!name.endsWith('vision_bundle.mjs'))continue;
  const data=await readFile(join(assets,basename(name)));
  if(data.length!==pin.bytes||hash(data)!==pin.sha256)throw Error('Asset pin mismatch:'+name);
  assetHashes[basename(name)]=pin.sha256;
}
const model=await readFile(join(assets,'hand_landmarker.task'));
if(model.length!==lock.model.bytes||hash(model)!==lock.model.sha256)throw Error('Model pin mismatch');
assetHashes['hand_landmarker.task']=hash(model);
const frames=[];const images=new Map();
for(const item of completion.frames){
  const bytes=await readFile(join(dataset,item.labels));
  if(hash(bytes)!==item.sha256)throw Error('Render labels hash mismatch');
  const frame=JSON.parse(bytes);
  frames.push(frame);
  for(const view of frame.views){
    const image=await readFile(join(dataset,view.image));
    if(hash(image)!==view.image_sha256)throw Error('Render image hash mismatch');
    images.set(view.image,image);
  }
}
if(frames.length>61||images.size>122)throw Error('Finite61frame122image bound');
let bundle=null,bundleMeta=null;
if(pipelineInput){
  const app=resolve(options['--app']);
  const esbuild=await import(pathToFileURL(join(app,'node_modules/esbuild/lib/main.js')).href);
  const built=await esbuild.build({entryPoints:[new URL('./browser_pipeline.mjs',import.meta.url).pathname],
    bundle:true,format:'esm',platform:'browser',write:false,metafile:true,absWorkingDir:app,nodePaths:[join(app,'node_modules')],
    alias:{'native-geometry':join(app,'src/geometry.js'),'native-history':join(app,'src/history.js')}});
  bundle=Buffer.from(built.outputFiles[0].contents);
  if(bundle.length>4*1024**2)throw Error('4MiB browser bundle bound');
  bundleMeta={sha256:hash(bundle),bytes:bundle.length,inputs:{},input:pipelineInput,modelsDisabled,loss:pipelineLoss,heldStop,backend:'WebGL2 requested software ANGLE/SwiftShader'};
  for(const name of Object.keys(built.metafile.inputs))bundleMeta.inputs[name]=hash(await readFile(resolve(app,name)));
  await writeFile(join(output,'browser_pipeline.mjs'),bundle,{flag:'wx'});
}
const run={schema:'vrsculpt2cam.offline-detector/v1',mode,dataset_manifest_sha256:completion.manifest_sha256,
  schedule,helper_sha256:hash(await readFile(new URL('./paired_inference.mjs',import.meta.url))),
  decodedCanvasPixelAudit:pixelAudit,
  execution,workerFiles:Object.fromEntries(await Promise.all(['workers_paired_inference.mjs','stereo-model-worker.js','eventloop_probe.mjs'].map(async n=>[n,hash(await readFile(new URL(n,import.meta.url)))]))),
  pipeline:bundleMeta,
  schedule_sha256:hash(await readFile(new URL('./scheduling.mjs',import.meta.url))),
  code_sha256:hash(await readFile(new URL(import.meta.url))),asset_lock_sha256:hash(await readFile(resolve(options['--lock']))),
  asset_hashes:assetHashes,source_fps:manifest.source_fps,node:process.version,
  delegate:'CPU',numHands:2,minHandDetectionConfidence:.5,minHandPresenceConfidence:.5,minTrackingConfidence:.5,
  sensors_opened:false,real_time_playback:false,view_processing:'Fresh independent model per view; ascending source timestamps',
  limits:['VM CPU browser timings are not Mac/Pi/C920 capture-to-result or render latency',
    'Source times are synthetic exposure times; host performance times have a different origin',
    'World landmarks are model hand-centered estimates, not calibrated scene coordinates',
    'Landmark outputs have no independently measured surface-contact confidence']};
const requests=[],failures=[],consoleErrors=[];
const server=createServer(async(req,res)=>{
  try{
    if(req.method!=='GET')throw Error('Read-only local fixture');
    const path=new URL(req.url,'http://localhost').pathname;
    if(path==='/'){res.setHeader('Content-Type','text/html');res.end('<!doctype html><meta charset="utf-8"><title>Offline stereo model fixture</title><canvas id="frame"></canvas>');return;}
    if(path==='/research/browser_bundle.mjs'&&bundle){res.setHeader('Content-Type','text/javascript');res.end(bundle);return;}
    if(['/research/scheduling.mjs','/research/eventloop_probe.mjs','/research/stereo-model-worker.js'].includes(path)){
      res.setHeader('Content-Type','text/javascript');res.end(await readFile(new URL('./'+basename(path),import.meta.url)));return;
    }
    if(path.startsWith('/assets/')&&Object.hasOwn(assetHashes,path.slice(8))){
      const name=path.slice(8);res.setHeader('Content-Type',name.endsWith('.wasm')?'application/wasm':name.endsWith('.mjs')||name.endsWith('.js')?'text/javascript':'application/octet-stream');
      res.end(await readFile(join(assets,name)));return;
    }
    if(path.startsWith('/images/')&&images.has(path.slice(8))){res.setHeader('Content-Type','image/png');res.end(images.get(path.slice(8)));return;}
    res.writeHead(404);res.end();
  }catch(error){failures.push(String(error));res.writeHead(500);res.end();}
});
await new Promise(r=>server.listen(0,'127.0.0.1',r));
const origin=`http://127.0.0.1:${server.address().port}`;
const {chromium}=await import(pathToFileURL(resolve(options['--playwright'])).href);
let browser,contact;
let sampler, sampling=false;
const resourceSamples=[];
try{
  browser=await chromium.launch({executablePath:process.env.BROWSER_PATH||'/usr/bin/chromium',headless:true,
    args:['--no-sandbox','--disable-dev-shm-usage',...(pipelineInput?['--use-gl=angle','--use-angle=swiftshader','--enable-unsafe-swiftshader']:[])]});
  run.browser=browser.version();
  const browserSession=await browser.newBrowserCDPSession();
  const sample=async()=>{
    if(sampling)return;
    sampling=true;
    try{
      const {processInfo}=await browserSession.send('SystemInfo.getProcessInfo');
      if(processInfo.length>64)throw Error('Browser process inventory exceeds64');
      let sumRssKiB=0;
      const processes=[];
      for(const process of processInfo){
        if(!Number.isSafeInteger(process.id)||process.id<=0)throw Error('Invalid browser process ID');
        let rssKiB=null;
        try{
          const status=await readFile(`/proc/${process.id}/status`,'utf8');
          rssKiB=Number(status.match(/^VmRSS:\s+(\d+) kB$/m)?.[1]||0);
          sumRssKiB+=rssKiB;
        }catch{}
        processes.push({pid:process.id,type:process.type,cpuSeconds:process.cpuTime,rssKiB});
      }
      resourceSamples.push({hostMs:performance.now(),sumRssKiB,processes});
    }catch(error){failures.push('resource-sample:'+String(error));}
    finally{sampling=false;}
  };
  await sample();
  sampler=setInterval(sample,100);
  const context=await browser.newContext({permissions:[]});
  await context.route('**/*',route=>{
    const url=route.request().url();requests.push(url.replace(origin,'LOCAL'));
    return url.startsWith(origin+'/')?route.continue():route.abort();
  });
  const page=await context.newPage();
  if(pipelineInput){contact=contactClient('pause');await page.exposeFunction('researchRPC',request=>contact.call(request));}
  page.on('pageerror',error=>consoleErrors.push(String(error)));
  await page.addInitScript(()=>{
    if(navigator.mediaDevices)navigator.mediaDevices.getUserMedia=()=>{throw Error('Sensor access forbidden in offline fixture');};
  });
  await page.goto(origin);
  const started=performance.now();
  if(schedule!=='all'){
    const input=frames.map(f=>({frame:f.frame,exposureUs:f.exposure_us,views:f.views.map((v,i)=>({sourceUs:f.exposure_us[i],image:v.image,sha256:v.image_sha256,available:v.available!==false}))}));
    const result=await page.evaluate(execution==='workers'?workerPairedInferenceInPage:pairedInferenceInPage,{input,mode,schedule,fps:manifest.source_fps,width:manifest.image_size[0],height:manifest.image_size[1],
      pipeline:pipelineInput?{input:pipelineInput,modelsDisabled,loss:pipelineLoss,heldStop,cameras:manifest.cameras,width:manifest.image_size[0],height:manifest.image_size[1]}:null});
    if(result.editorSummary){
      const e=result.editorSummary;
      const positions=Buffer.from(new Float32Array(e.finalPositions).buffer),indices=Buffer.from(new Uint32Array(e.indices).buffer);
      await writeFile(join(output,'editor-final.positions.f32le'),positions,{flag:'wx'});
      await writeFile(join(output,'editor-source.indices.u32le'),indices,{flag:'wx'});
      await writeFile(join(output,'editor-final.png'),Buffer.from(e.previewPngBase64,'base64'),{flag:'wx'});
      e.exports={positions_sha256:hash(positions),indices_sha256:hash(indices),png_sha256:hash(await readFile(join(output,'editor-final.png')))};
      delete e.finalPositions;delete e.indices;delete e.previewPngBase64;
      run.contactChildTerminal=await contact.close();contact=null;
    }
    for(const view of [0,1])await atomic(`view-${view}.json`,result.views[view]);
    const {views,...timeline}=result;await atomic('timeline.json',timeline);
    run.pairedTimelineSha256=hash(await readFile(join(output,'timeline.json')));
    run.real_time_playback=modelsDisabled?'Finite synthetic timeline, controlled colliders, actual material/render and no model processing; images predecoded':'Finite synthetic exposure timeline with actual model processing; frames predecoded';
    run.view_processing=modelsDisabled?'No model instantiated; controlled editor-only comparison':`Two independent models, selected source pairs, ${execution==='workers'?'concurrent CPU WebWorkers':'sequential views'}, no physical sensors`;
    console.log(JSON.stringify({schedule,processedPairs:timeline.trace.length,sourceFrames:frames.length,serviceWallMs:timeline.serviceWallMs}));
  }else{
  for(const view of [0,1]){
    const input=frames.map(f=>({frame:f.frame,sourceUs:f.exposure_us[view],image:f.views[view].image,sha256:f.views[view].image_sha256,available:f.views[view].available!==false}));
    const result=await page.evaluate(async({view,input,mode,pixelAudit})=>{
      const {FilesetResolver,HandLandmarker}=await import('/assets/vision_bundle.mjs');
      const initStart=performance.now();
      const files=await FilesetResolver.forVisionTasks('/assets');
      const detector=await HandLandmarker.createFromOptions(files,{baseOptions:{modelAssetPath:'/assets/hand_landmarker.task',delegate:'CPU'},
        runningMode:mode,numHands:2,minHandDetectionConfidence:.5,minHandPresenceConfidence:.5,minTrackingConfidence:.5});
      const initMs=performance.now()-initStart;
      const canvas=document.getElementById('frame');const ctx=canvas.getContext('2d');const rows=[];
      try{
        for(const frame of input){
          if(!frame.available){
            rows.push({...frame,view,processed:false,skipReason:'declared-camera-drop',inferenceMs:null,decodeDrawMs:null,
              landmarks:[],worldLandmarks:[],handedness:[]});continue;
          }
          const loadStart=performance.now();
          const image=await createImageBitmap(await (await fetch('/images/'+frame.image)).blob());
          canvas.width=image.width;canvas.height=image.height;ctx.drawImage(image,0,0);image.close();
          const auditStart=performance.now();let decodedRGBA_SHA256=null;
          if(pixelAudit){
            const pixels=ctx.getImageData(0,0,canvas.width,canvas.height).data;
            const digest=await crypto.subtle.digest('SHA-256',pixels);
            decodedRGBA_SHA256=Array.from(new Uint8Array(digest),v=>v.toString(16).padStart(2,'0')).join('');
          }
          const inferenceStart=performance.now();
          const result=mode==='VIDEO'?detector.detectForVideo(canvas,frame.sourceUs/1000):detector.detect(canvas);
          const inferenceEnd=performance.now();
          rows.push({...frame,view,decodeDrawMs:auditStart-loadStart,pixelAuditMs:inferenceStart-auditStart,decodedRGBA_SHA256,
            inferenceMs:inferenceEnd-inferenceStart,
            hostLoadStartMs:loadStart,hostResultMs:inferenceEnd,
            landmarks:result.landmarks,worldLandmarks:result.worldLandmarks,handedness:result.handedness});
        }
      }finally{detector.close();}
      return {initMs,rows,modelClosed:true};
    },{view,input,mode,pixelAudit});
    await atomic(`view-${view}.json`,result);
    console.log(JSON.stringify({view,rows:result.rows.length,counts:result.rows.map(r=>r.landmarks.length),modelClosed:result.modelClosed}));
  }
  }
  run.wallMs=performance.now()-started;
  run.requests=requests;run.serverErrors=failures;run.pageErrors=consoleErrors;
  run.closedModels=modelsDisabled?0:2;
  clearInterval(sampler);sampler=null;
  while(sampling)await new Promise(r=>setTimeout(r,10));
  await sample();
  run.browserResourceSamples=resourceSamples;
  run.sampledBrowserSumRssPeakKiB=Math.max(...resourceSamples.map(s=>s.sumRssKiB));
  run.resourceScope='CDP-owned browser PIDs only,100ms requested samples; summed RSS double-counts shared pages; transient peak may be missed; Node excluded';
  if(failures.length||consoleErrors.length)throw Error('Offline pipeline errors retained in run output');
  await atomic('run.json',run);
  await atomic('complete.json',{terminal:true,run_sha256:hash(await readFile(join(output,'run.json'))),
    views:await Promise.all([0,1].map(async view=>({view,sha256:hash(await readFile(join(output,`view-${view}.json`)))})))});
}catch(error){await writeFile(join(output,'failure.json'),JSON.stringify({error:String(error),run,failures,consoleErrors},null,2)+'\n');throw error;}
finally{if(sampler)clearInterval(sampler);if(contact)await contact.abort();if(browser)await browser.close();await new Promise(r=>server.close(r));}
