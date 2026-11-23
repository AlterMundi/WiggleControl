// Independent lineage/window and decoded-pixel readback of exposure controls.
import {createServer} from 'node:http';
import {readFile,writeFile} from 'node:fs/promises';
import {resolve,join} from 'node:path';
import {pathToFileURL} from 'node:url';
import {createHash} from 'node:crypto';
const [parentArg,dataArg,outputArg,playwrightArg]=process.argv.slice(2);
if(!playwrightArg)throw Error('Usage:node verify_blur_case.mjs PARENT DATASET NEW_REPORT PLAYWRIGHT_INDEX');
const parent=resolve(parentArg),data=resolve(dataArg),hash=b=>createHash('sha256').update(b).digest('hex');
const json=async p=>JSON.parse(await readFile(p,'utf8')),sha=async p=>hash(await readFile(p));
const m=await json(join(data,'manifest.json')),c=await json(join(data,'complete.json')),pc=await json(join(parent,'complete.json'));
if(!c.terminal||m.parent_complete_sha256!==await sha(join(parent,'complete.json'))||c.manifest_sha256!==await sha(join(data,'manifest.json'))||!pc.terminal)
  throw Error('Incomplete/changed lineage');
const originals=[];for(const p of pc.frames){if(await sha(join(parent,p.labels))!==p.sha256)throw Error('Changed original labels');originals.push(await json(join(parent,p.labels)));}
function checkGeometry(f,i){
  const mid=2*i+1,original=originals[mid],indices=m.variant==='sharp'?[mid]:[mid-1,mid,mid+1];
  if(JSON.stringify(f.hands)!==JSON.stringify(original.hands)||f.source_us!==original.source_us||JSON.stringify(f.exposure_us)!==JSON.stringify(original.exposure_us))throw Error('Midpoint truth changed');
  for(const v of [0,1]){
    if(JSON.stringify(f.views[v].hands)!==JSON.stringify(original.views[v].hands))throw Error('View marker truth changed');
    if(f.camera_available_us[v]!==originals[indices.at(-1)].source_us||
      JSON.stringify(f.exposure_window_us[v])!==JSON.stringify([originals[indices[0]].source_us,originals[indices.at(-1)].source_us]))throw Error('Exposure boundary changed');
  }
  if(f.integration_samples.length!==indices.length)throw Error('Missing exposure sample');
  for(let k=0;k<indices.length;k++){
    const o=originals[indices[k]],s=f.integration_samples[k];
    if(s.parent_frame!==indices[k]||s.source_us!==o.source_us||s.views.some((v,j)=>v.image!==o.views[j].image||v.sha256!==o.views[j].image_sha256))throw Error('Exposure constituent changed');
  }
}
const requests=[],frames=[];
for(let i=0;i<c.frames.length;i++){
  const item=c.frames[i];if(await sha(join(data,item.labels))!==item.sha256)throw Error('Changed derived labels');
  const f=await json(join(data,item.labels));checkGeometry(f,i);frames.push(f);
  for(const h of f.hands)if(await sha(join(data,h.surface.file))!==h.surface.sha256)throw Error('Changed midpoint skin');
  for(const v of [0,1]){
    const inputs=f.integration_samples.map(s=>s.views[v]);
    for(const x of inputs)if(await sha(join(parent,x.image))!==x.sha256)throw Error('Changed constituent pixels');
    if(await sha(join(data,f.views[v].image))!==f.views[v].image_sha256)throw Error('Changed output pixels');
    requests.push({output:'o/'+f.views[v].image,inputs:inputs.map(x=>'s/'+x.image),center:'s/'+originals[2*i+1].views[v].image});
  }
}
const negative=structuredClone(frames[0]);negative.exposure_window_us[1][1]+=1000;
let rejected=false;try{checkGeometry(negative,0);}catch{rejected=true;}if(!rejected)throw Error('Second-view window mutation accepted');
const server=createServer(async(req,res)=>{
  const p=new URL(req.url,'http://localhost').pathname;
  if(p==='/'){res.setHeader('Content-Type','text/html');res.end('<!doctype html><title>Exposure readback</title>');return;}
  if(!/^\/[so]\/[\w.-]+\.png$/.test(p)){res.writeHead(404);res.end();return;}
  try{res.setHeader('Content-Type','image/png');res.end(await readFile(join(p[1]==='s'?parent:data,p.slice(3))));}catch{res.writeHead(404);res.end();}
});
await new Promise(r=>server.listen(0,'127.0.0.1',r));const origin=`http://127.0.0.1:${server.address().port}`;
const {chromium}=await import(pathToFileURL(resolve(playwrightArg)));let browser;
try{
  browser=await chromium.launch({executablePath:'/usr/bin/chromium',headless:true,args:['--no-sandbox','--disable-dev-shm-usage']});
  const page=await browser.newPage();await page.route('**/*',r=>r.request().url().startsWith(origin+'/')?r.continue():r.abort());await page.goto(origin);
  const pixels=await page.evaluate(async requests=>{
    let checkedChannels=0,maxDifference8bit=0,changedFromCenterChannels=0,maximumChange8bit=0;
    const linear=Array.from({length:256},(_,i)=>{const x=i/255;return x>.04045?Math.pow((x+.055)/1.055,2.4):x/12.92;});
    const load=async path=>{
      const b=await createImageBitmap(await(await fetch('/'+path)).blob());
      try{const c=document.createElement('canvas');c.width=b.width;c.height=b.height;const ctx=c.getContext('2d');ctx.drawImage(b,0,0);return ctx.getImageData(0,0,c.width,c.height).data;}finally{b.close();}
    };
    for(const r of requests){
      const output=await load(r.output),inputs=[];for(const p of r.inputs)inputs.push(await load(p));const center=await load(r.center);
      if(inputs.some(x=>x.length!==output.length)||center.length!==output.length)throw Error('Decoded length mismatch');
      for(let k=0;k<output.length;k++){
        if(k%4===3){if(output[k]!==255)throw Error('Output alpha');continue;}
        const mean=inputs.reduce((s,x)=>s+linear[x[k]],0)/inputs.length;
        const expected=Math.round(255*(mean>.0031308?1.055*Math.pow(mean,1/2.4)-.055:12.92*mean));
        maxDifference8bit=Math.max(maxDifference8bit,Math.abs(expected-output[k]));
        const difference=Math.abs(output[k]-center[k]);changedFromCenterChannels+=difference!==0;
        maximumChange8bit=Math.max(maximumChange8bit,difference);checkedChannels++;
      }
    }
    return {checkedChannels,maxDifference8bit,changedFromCenterChannels,maximumChange8bit};
  },requests);
  if(pixels.maxDifference8bit!==0||m.variant==='sharp'&&pixels.changedFromCenterChannels!==0||m.variant==='temporal3'&&!pixels.changedFromCenterChannels)
    throw Error('Decoded exposure pixel control failed');
  const result={terminal:true,verifier_sha256:hash(await readFile(new URL(import.meta.url))),
    dataset_complete_sha256:await sha(join(data,'complete.json')),variant:m.variant,frames:frames.length,images:requests.length,
    ...pixels,second_view_window_mutation_rejected:rejected,
    scope:'All constituent/output hashes, midpoint truth/surface hashes, exposure windows and every decoded RGB channel; no physical exposure certification'};
  await writeFile(resolve(outputArg),JSON.stringify(result,null,2)+'\n',{flag:'wx'});console.log(JSON.stringify(result));
}finally{if(browser)await browser.close();await new Promise(r=>server.close(r));}
