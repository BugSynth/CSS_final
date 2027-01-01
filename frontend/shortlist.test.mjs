import test from "node:test";
import assert from "node:assert/strict";
import { availablePicks, restorePicks } from "./src/shortlist.ts";

const rows=Array.from({length:9},(_,i)=>({business_id:String(i)}));
const view={status:"completed", verification:{verdict:"PASS"},insights:{candidates:rows.slice(0,8)},
  recommendation:{ranking:rows.slice(0,6),pending:[rows[6],rows[8]],rejected:[rows[7]]}};

test("只从本轮已核验、可回查的推荐或待核实结果恢复收藏",()=>{
  const allowed=availablePicks(view);
  assert.equal(allowed.get("6").pending,true);
  assert.deepEqual(restorePicks('["8","7","6","0","0"]',allowed),["6","0"]);
  assert.deepEqual(restorePicks("broken",allowed),[]);
  assert.deepEqual(restorePicks("{}",allowed),[]);
  assert.deepEqual(restorePicks(JSON.stringify([...allowed.keys()]),allowed),["0","1","2","3","4","5"]);
  assert.equal(availablePicks({...view,status:"failed"}).size,0);
  assert.equal(availablePicks({...view,verification:{verdict:"FAIL"}}).size,0);
});
