import test from 'node:test';
import assert from 'node:assert/strict';
import {integrationSteps} from './time_response.mjs';
test('equal gesture duration integrates equal time at10/20/30/60Hz',()=>{
  for(const hz of [10,20,30,60]){
    let total=0,previous=0;
    for(let i=1;i<=hz*.9;i++){
      const now=Math.round(i*1e6/hz),steps=integrationSteps(previous,now);
      assert.ok(steps.every(s=>s.seconds<=.05&&s.seconds>=0));
      assert.equal(steps.at(-1).fraction,1);
      total+=steps.reduce((v,s)=>v+s.seconds,0);previous=now;
    }
    assert.ok(Math.abs(total-.9)<1e-12);
  }
});
test('initial zero time is neutral and stale/regressing time needs cancellation',()=>{
  assert.deepEqual(integrationSteps(0,0),[{fraction:1,seconds:0}]);
  assert.throws(()=>integrationSteps(100,99));
  assert.throws(()=>integrationSteps(0,100001));
  assert.throws(()=>integrationSteps(0,NaN));
});
