import test from 'node:test';
import assert from 'node:assert/strict';
import {selectFrame} from './scheduling.mjs';
const times=[0,50,100,150,200,250];
test('latest selects only already exposed source, including exact boundary',()=>{
  assert.deepEqual(selectFrame(times,-1,49.9,'latest-pair',300),{index:0});
  assert.deepEqual(selectFrame(times,0,50,'latest-pair',300),{index:1});
  assert.deepEqual(selectFrame(times,0,49,'latest-pair',300),{waitMs:1});
});
test('overload skips intervening exposures while FIFO retains their backlog',()=>{
  assert.deepEqual(selectFrame(times,0,180,'latest-pair',300),{index:3});
  assert.deepEqual(selectFrame(times,0,180,'fifo-pair',300),{index:1});
});
test('latest refuses admission after producer end but FIFO can measure drain age',()=>{
  assert.deepEqual(selectFrame(times,2,300,'latest-pair',300),{terminal:true});
  assert.deepEqual(selectFrame(times,2,500,'fifo-pair',300),{index:3});
});
test('terminal inventory and missing clock do not manufacture another source',()=>{
  assert.deepEqual(selectFrame(times,5,299,'latest-pair',300),{terminal:true});
  assert.throws(()=>selectFrame(times,0,NaN,'latest-pair',300));
});
