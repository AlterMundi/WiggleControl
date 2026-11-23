// Three-sample exposure approximation, from already retained rendered pixels.
// This is neither a camera nor an exact physical C920 exposure simulation.
import {createServer} from 'node:http';
import {readFile,writeFile,mkdir,copyFile,stat} from 'node:fs/promises';
import {resolve,join} from 'node:path';
import {pathToFileURL} from 'node:url';
import {createHash} from 'node:crypto';
const [sourceArg,outArg,variant,playwrightArg]=process.argv.slice(2);
if(!sourceArg||!outArg||!['sharp','temporal3'].includes(variant)||!playwrightArg)
  throw Error('Usage:node build_blur_case.mjs SOURCE_60HZ NEW_OUTPUT sharp|temporal3 PLAYWRIGHT_INDEX');
const source=resolve(sourceArg),out=resolve(outArg),hash=b=>createHash('sha256').update(b).digest('hex');
const json=async p=>JSON.parse(await readFile(p,'utf8'));
const write=(p,v)=>writeFile(p,JSON.stringify(v,null,2)+'\n',{flag:'wx'});
const manifest=await json(join(source,'manifest.json')),complete=await json(join(source,'complete.json'));
if(!complete.terminal||manifest.source_fps!==60||complete.frames.length!==61||complete.manifest_sha256!==hash(await readFile(join(source,'manifest.json'))))
  throw Error('Expected verified61-frame60Hz rendered reference');
const frames=[],images=new Map();
for(const item of complete.frames){
  const data=await readFile(join(source,item.labels));if(hash(data)!==item.sha256)throw Error('Changed labels');
  const f=JSON.parse(data);frames.push(f);
  for(const v of f.views){const data=await readFile(join(source,v.image));if(hash(data)!==v.image_sha256)throw Error('Changed pixels');images.set(v.image,data);}
}
await mkdir(out,{mode:0o700});
const server=createServer((req,res)=>{
  const name=new URL(req.url,'http://localhost').pathname.slice(1);
  if(!name){res.setHeader('Content-Type','text/html');res.end('<!doctype html><title>Offline exposure integration</title>');}
  else if(images.has(name)){res.setHeader('Content-Type','image/png');res.end(images.get(name));}
  else{res.writeHead(404);res.end();}
});
await new Promise(r=>server.listen(0,'127.0.0.1',r));
const origin=`http://127.0.0.1:${server.address().port}`,{chromium}=await import(pathToFileURL(resolve(playwrightArg)));
let browser;const entries=[],copied=new Set();let totalBytes=0;
try{
  browser=await chromium.launch({executablePath:'/usr/bin/chromium',headless:true,args:['--no-sandbox','--disable-dev-shm-usage']});
  const page=await browser.newPage();await page.route('**/*',r=>r.request().url().startsWith(origin+'/')?r.continue():r.abort());await page.goto(origin);
  const control=await page.evaluate(()=>{
    const linear=x=>x<=.04045?x/12.92:((x+.055)/1.055)**2.4;
    const encode=x=>x<=.0031308?12.92*x:1.055*x**(1/2.4)-.055;
    let maxRoundtrip=0;for(let i=0;i<256;i++)maxRoundtrip=Math.max(maxRoundtrip,Math.abs(255*encode(linear(i/255))-i));
    return {blackWhiteMean8bit:Math.round(255*encode((linear(0)+linear(1))/2)),maxRoundtrip8bit:maxRoundtrip};
  });
  if(control.blackWhiteMean8bit!==188||control.maxRoundtrip8bit>1e-8)throw Error('sRGB numerical control failed');
  for(let i=0;i<30;i++){
    const center=i*2+1,indices=variant==='sharp'?[center]:[center-1,center,center+1];
    const f=structuredClone(frames[center]);f.frame=i;f.views=structuredClone(frames[center].views);
    f.parent_frame_indices=[center,center];f.exposure_window_us=[0,1].map(()=>[frames[indices[0]].source_us,frames[indices.at(-1)].source_us]);
    f.camera_available_us=[0,1].map(()=>frames[indices.at(-1)].source_us);
    f.integration_samples=indices.map(k=>({parent_frame:k,source_us:frames[k].source_us,views:frames[k].views.map(v=>({image:v.image,sha256:v.image_sha256}))}));
    for(let v=0;v<2;v++){
      const names=indices.map(k=>frames[k].views[v].image),name=`${String(i).padStart(3,'0')}-integrated-view-${v}.png`;
      const result=await page.evaluate(async names=>{
        const bitmaps=[];for(const n of names)bitmaps.push(await createImageBitmap(await(await fetch('/'+n)).blob()));
        try{
          const canvas=document.createElement('canvas');canvas.width=bitmaps[0].width;canvas.height=bitmaps[0].height;
          const ctx=canvas.getContext('2d',{willReadFrequently:true}),sum=new Float64Array(canvas.width*canvas.height*3);
          const lut=Float64Array.from({length:256},(_,v)=>{const x=v/255;return x<=.04045?x/12.92:((x+.055)/1.055)**2.4;});
          for(const b of bitmaps){
            if(b.width!==canvas.width||b.height!==canvas.height)throw Error('Input size mismatch');
            ctx.drawImage(b,0,0);const raw=ctx.getImageData(0,0,canvas.width,canvas.height).data;
            for(let p=0;p<raw.length/4;p++){if(raw[p*4+3]!==255)throw Error('Opaque reference required');for(let c=0;c<3;c++)sum[p*3+c]+=lut[raw[p*4+c]];}
          }
          const output=ctx.createImageData(canvas.width,canvas.height);
          for(let p=0;p<sum.length/3;p++){
            for(let c=0;c<3;c++){const x=sum[p*3+c]/bitmaps.length;output.data[p*4+c]=Math.round(255*(x<=.0031308?12.92*x:1.055*x**(1/2.4)-.055));}
            output.data[p*4+3]=255;
          }
          ctx.putImageData(output,0,0);return canvas.toDataURL('image/png').split(',')[1];
        }finally{for(const b of bitmaps)b.close();}
      },names);
      const bytes=Buffer.from(result,'base64');await writeFile(join(out,name),bytes,{flag:'wx'});totalBytes+=bytes.length;
      f.views[v].image=name;f.views[v].image_sha256=hash(bytes);f.views[v].available=true;
    }
    for(const h of f.hands){
      if(copied.has(h.surface.file))continue;
      const bytes=await readFile(join(source,h.surface.file));if(hash(bytes)!==h.surface.sha256)throw Error('Changed midpoint surface');
      await copyFile(join(source,h.surface.file),join(out,h.surface.file));copied.add(h.surface.file);totalBytes+=bytes.length;
    }
    const labels=`${String(i).padStart(3,'0')}-labels.json`;await write(join(out,labels),f);
    entries.push({frame:i,labels,sha256:hash(await readFile(join(out,labels)))});
    if(totalBytes>64*1024**2)throw Error('64MiB output bound');
  }
  const record={...manifest,schema:'vrsculpt2cam.exposure-approximation/v1',source_fps:30,frames:30,
    split:'controlled-exposure-approximation',variant,offline_all_source_only:true,
    parent_manifest_sha256:complete.manifest_sha256,parent_complete_sha256:hash(await readFile(join(source,'complete.json'))),
    builder_sha256:hash(await readFile(new URL(import.meta.url))),browser:browser.version(),controls:control,
    pixel_transform:variant==='sharp'?'sRGB decode/encode roundtrip of central image':'Equal-weight linearized-sRGB average of three rendered60Hz samples spanning33.333ms',
    truth_definition:'Retained midpoint joints/skin. Exposure constituents retain times/hashes; not a sharp composite surface.',
    limits:['Rendered tone-mapped8bit input, assumed sRGB transfer; not raw camera radiometry or exact continuous exposure',
      'camera_available_us is end of integration; source_us/exposure_us is midpoint. Timed runner must not admit at midpoint.',
      'No C920 exposure/noise/rolling-shutter behavior or real hands measured'],sensors_opened:false};
  await write(join(out,'manifest.json'),record);await write(join(out,'complete.json'),{
    terminal:true,manifest_sha256:hash(await readFile(join(out,'manifest.json'))),frames:entries,camera_opened:false});
  console.log(JSON.stringify({variant,frames:entries.length,totalBytes,controls:control}));
}finally{if(browser)await browser.close();await new Promise(r=>server.close(r));}
