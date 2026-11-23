// Task-owned, bounded child; calls existing contact semantics rather than a JS copy.
import {spawn} from 'node:child_process';
import {fileURLToPath} from 'node:url';
import {createInterface} from 'node:readline';
export function contactClient(policy){
  const child=spawn('python3',[fileURLToPath(new URL('./contact_bridge.py',import.meta.url)),policy],{stdio:['pipe','pipe','pipe']});
  let sequence=0,pending=null,stderr='',closed=false;
  const fail=error=>{if(pending){clearTimeout(pending.timer);pending.reject(error);pending=null;}};
  child.on('error',fail);child.stderr.on('data',b=>{stderr+=b.toString();if(stderr.length>8192)child.kill('SIGTERM');});
  const terminal=new Promise(resolve=>child.on('exit',(code,signal)=>{closed=true;fail(Error(`Contact child terminal:${code}/${signal}`));resolve({code,signal});}));
  const lines=createInterface({input:child.stdout});
  lines.on('line',line=>{
    try{
      if(line.length>32768)throw Error('Bridge response bound');
      const r=JSON.parse(line);if(!pending||pending.id!==r.id)throw Error('Unexpected bridge response');
      const p=pending;pending=null;clearTimeout(p.timer);p.resolve(r);
    }catch(e){fail(e);child.kill('SIGTERM');}
  });
  async function call(request){
    if(closed||pending)throw Error('Closed or overlapping contact request');
    return new Promise((resolve,reject)=>{
      const id=++sequence,timer=setTimeout(()=>{fail(Error('Contact bridge timeout'));child.kill('SIGTERM');},3000);
      pending={id,timer,resolve,reject};child.stdin.write(JSON.stringify({...request,id})+'\n');
    });
  }
  return {call,async close(){
    let acknowledgement=null;
    if(!closed){acknowledgement=await call({type:'close'});child.stdin.end();}
    const result=await terminal;lines.close();if(result.code!==0)throw Error('Contact bridge failed:'+stderr);
    if(!acknowledgement)throw Error('No terminal bridge acknowledgement');
    return {...result,...acknowledgement};
  },async abort(){if(!closed)child.kill('SIGTERM');await terminal;lines.close();}};
}
