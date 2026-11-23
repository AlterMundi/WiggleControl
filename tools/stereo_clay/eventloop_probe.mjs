// Main-page scheduling only: not a physical display/input-latency measurement.
export function startEventloopProbe(){
  const started=performance.now(),timer=[],raf=[];let running=true,lastTimer=started,lastRaf=null;
  const interval=setInterval(()=>{
    const now=performance.now();timer.push(now-lastTimer);lastTimer=now;
    if(timer.length>4096)throw Error('Finite timer sample bound');
  },8);
  let rafId=requestAnimationFrame(function tick(now){
    if(!running)return;
    if(lastRaf!==null)raf.push(now-lastRaf);lastRaf=now;
    if(raf.length>2048)throw Error('Finite RAF sample bound');
    rafId=requestAnimationFrame(tick);
  });
  return ()=>{
    running=false;clearInterval(interval);cancelAnimationFrame(rafId);
    return {timerRequestedMs:8,timerIntervalsMs:timer,rafIntervalsMs:raf,wallMs:performance.now()-started,
      meaning:'Actual headless main-page callbacks during model service; no editor render, scanout or physical capture'};
  };
}
