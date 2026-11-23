// Source-time integration for the offline material adapter, never wall-clock gain.
export function integrationSteps(previousUs,currentUs,maxStepUs=50000){
  if(!Number.isSafeInteger(previousUs)||!Number.isSafeInteger(currentUs)||previousUs<0||currentUs<previousUs)
    throw Error('Invalid/regressing material source clock');
  const delta=currentUs-previousUs;
  if(delta>100000)throw Error('Material source gap exceeds100ms; cancel/rearm before applying');
  const count=Math.max(1,Math.ceil(delta/maxStepUs));
  return Array.from({length:count},(_,i)=>({fraction:(i+1)/count,seconds:delta/count/1e6}));
}
