// Pure source-admission policy shared by browser experiment and inert controls.
export function selectFrame(availableMs,lastIndex,nowMs,schedule,endMs){
  if(!['latest-pair','fifo-pair'].includes(schedule)||!Number.isFinite(nowMs))throw Error('Invalid schedule/clock');
  if(schedule==='latest-pair'&&nowMs>=endMs)return {terminal:true};
  const next=lastIndex+1;
  if(next>=availableMs.length)return {terminal:true};
  if(availableMs[next]>nowMs)return {waitMs:availableMs[next]-nowMs};
  let index=next;
  if(schedule==='latest-pair')while(index+1<availableMs.length&&availableMs[index+1]<=nowMs)index++;
  return {index};
}
