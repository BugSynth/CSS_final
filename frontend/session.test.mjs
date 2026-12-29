import test from "node:test";
import assert from "node:assert/strict";
import { appendEvents, firstBucket, verified, usageText } from "./src/session.ts";
import { httpClient } from "./src/client.ts";

const prior = {event_id:"e1",seq:1,run_id:"r",request_version:2};
const next = {...prior,event_id:"e2",seq:2};
const session = {run_id:"r",request_version:2,events:[prior],status:"waiting",
  verification:{verdict:"PASS"},recommendation:{ranking:[],pending:[{}],rejected:[{}]}};

test("等待取舍时保留已核验结果，缺证或失败时不展示草案",()=>{
  assert.equal(firstBucket(verified(session)), "pending");
  assert.equal(verified({...session,verification:null}),null);
  assert.equal(verified({...session,status:"failed"}),null);
  assert.equal(verified({...session,verification:{verdict:"FAIL"}}),null);
  assert.equal(firstBucket({...session.recommendation,pending:[]}),"rejected");
});
test("增量事件去重、隔离运行与版本，拒绝游标跳跃",()=>{
  const page={run_id:"r",next_seq:2,events:[prior,{...next,request_version:1},{...next,run_id:"old"},next,next]};
  const fresh=appendEvents(session,page);
  assert.deepEqual(fresh.events,[prior,next]);
  assert.equal(appendEvents(session,{...page,run_id:"old"}),session);
  assert.throws(()=>appendEvents(session,{...page,next_seq:3}));
  assert.throws(()=>appendEvents(session,{...page,events:[{...next,seq:3}]}));
});

test("本地请求显式带策略、版本和角色上下文，409 保留冲突状态",async t=>{
  const calls=[];
  t.mock.method(globalThis,"fetch",async (url,init)=>{
    calls.push([url,init.body && JSON.parse(init.body)]);
    return new Response("{}", {status:url.endsWith("/messages")?409:200});
  });
  const api=httpClient();
  await api.create("上海两人","fixed");
  await api.agent("restaurant",{context:{}});
  await api.evidence("a/b","s 80");
  await assert.rejects(api.update("abc","改预算",2),{status:409});
  assert.deepEqual(calls[0][1],{message:"上海两人",strategy:"fixed",mode:"local",snapshot_id:"dianping-cn-v1"});
  assert.equal(calls[1][0],"/api/agents/restaurant/runs?mode=local&from_session=true");
  assert.equal(calls[2][0],"/api/runs/a%2Fb/evidence/s%2080");
  assert.equal(calls[3][1].request_version,2);
});

test("用量区分离线零值、未知和已计量的回复", () => {
  const text = usageText({model_calls: 0, tool_calls: null, input_tokens: 56, output_tokens: 32});
  assert.equal(text, "模型回复 0 · DSH 工具 未知 · 输入 / 输出 Token 56 / 32");
});
