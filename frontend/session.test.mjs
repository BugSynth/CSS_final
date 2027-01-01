import test from "node:test";
import assert from "node:assert/strict";
import { judgmentText, appendEvents, dishSummary, exclusionExamples, firstBucket, verified, usageText } from "./src/session.ts";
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
  assert.equal(firstBucket({...session.recommendation,pending:[]}),"ranking");
});
test("筛选说明只取不同原因的代表门店，保留完整核验数据",()=>{
  const rows = Array.from({length:16000},(_,i)=>({business_id:String(i),reason:"预算"}));
  rows.push({reason:"菜系"},{reason:"距离"},{reason:"其他"});
  assert.deepEqual(exclusionExamples(rows),[rows[0],rows[16000],rows[16001]]);
  assert.equal(rows.length,16003);
  assert.deepEqual(exclusionExamples([]),[]);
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

test("证据冲突与会话版本冲突分开处理，未知错误不泄露正文", async t => {
  let detail = "snapshot_changed";
  t.mock.method(globalThis, "fetch", async () => new Response(JSON.stringify({detail}), {status:409}));
  const api = httpClient();
  await assert.rejects(api.evidence("run", "s80"), /快照已变化/);
  detail = "review_owner_mismatch";
  await assert.rejects(api.evidence("run", "s80"), /评论归属/);
  detail = "private error text";
  await assert.rejects(api.evidence("run", "s80"), e => e.status === 409 && !e.message.includes(detail));
  await assert.rejects(api.update("abc", "改预算", 2), /需求已更新/);
});

test("过敏统计使用去重后的菜品数，缺数据或零命中均保留提示", () => {
  assert.equal(dishSummary(null), null);
  assert.match(dishSummary({dish_count:0}), /没有推荐菜数据/);
  assert.match(dishSummary({dish_count:3, explicit_count:0, possible_count:0}), /不能确认配料/);
  assert.match(dishSummary({dish_count:6, explicit_count:1, possible_count:2}),
    /共 6 道，菜名明确命中 1 道，可能命中 2 道/);
});

test("DeepSeek 流处理中文跨块、角色交接与付费模式选择",async t=>{
  const lines=[{phase:"start",role:"requirement",trigger:"user_request"},
    {phase:"finish",action:"restaurant",label:"检索"},{phase:"result",view:{mode:"dsh"}}];
  const calls=[];
  t.mock.method(globalThis,"fetch",async (url,init)=>{
    calls.push({url,accept:init.headers.Accept,body:JSON.parse(init.body)});
    const bytes=new TextEncoder().encode(lines.map(l=>JSON.stringify(l)+"\n").join(""));
    return new Response(new ReadableStream({start(c){
      for(const byte of bytes)c.enqueue(Uint8Array.of(byte));
      c.close();
    }}),{headers:{"Content-Type":"application/x-ndjson"}});
  });
  const events=[],api=httpClient();
  assert.equal((await api.live("上海两人","dynamic",undefined,e=>events.push(e))).mode,"dsh");
  assert.deepEqual(events,lines.slice(0,2));
  await api.live("改预算","dynamic",{session_id:"a",request_version:2},()=>{});
  assert.equal(calls[0].body.mode,"dsh");
  assert.equal(calls[0].accept,"application/x-ndjson");
  assert.equal(calls[1].url,"/api/sessions/a/messages");
  assert.deepEqual(calls[1].body,{message:"改预算",request_version:2});
});

test("流中断和版本冲突均不自动重发付费请求",async t=>{
  let count=0;
  t.mock.method(globalThis,"fetch",async ()=>new Response(
    ++count===1?"":'{"phase":"error","code":"stale_context"}\n',
    {headers:{"Content-Type":"application/x-ndjson"}}));
  const api=httpClient();
  await assert.rejects(api.live("测试","dynamic",undefined,()=>{}),/中断/);
  await assert.rejects(api.live("测试","dynamic",undefined,()=>{}),{status:409});
  assert.equal(count,2);
});

test("用量区分离线零值、未知和已计量的回复", () => {
  const text = usageText({model_calls: 0, tool_calls: null, input_tokens: 56, output_tokens: 32});
  assert.equal(text, "模型回复 0 · DSH 工具 未知 · 输入 / 输出 Token 56 / 32");
});

import {auditLines,checkedEvents,streamLines,versions,handoffs} from "./src/trace.ts";

test("完整日志区分角色、复用、失败重试与单独运行，导出不带需求或评论",()=>{
  const common={session_id:"s",run_id:"r",task_id:"r:2",request_version:1,attempt:1,
    status:"completed",disposition:"accepted",recipient:"scheduler",sender:"restaurant",
    content:"私密内容",evidence_refs:["评论原文"]};
  const events=[
    {trigger:"prior_verified",action:"reuse_resample",sender:"scheduler",recipient:"restaurant"},
    {trigger:"dsh/tool/call",action:"search_restaurants"},
    {trigger:"dsh/tool/result",action:"search_restaurants",status:"failed",disposition:"rejected"},
    {trigger:"search_unavailable",action:"retry",status:"failed",disposition:"rejected"},
    {trigger:"retry",action:"dispatch",sender:"scheduler",recipient:"restaurant",attempt:2},
    {trigger:"retry",action:"recommendation",attempt:2,result_ref:"insights"},
    {trigger:"dsh/tool/call",action:"search_restaurants",task_id:"probe-3"},
    {trigger:"single_agent",action:"recommendation",task_id:"probe-3"}
  ].map((e,i)=>({...common,...e,seq:i+1}));
  const lines=auditLines(events,{invalidated_tasks:["r:2"],usage:{attempts:[{task_id:"r:2",attempt:2,elapsed_ms:20}]}});
  assert.equal(lines[0].role,"restaurant");
  assert.deepEqual(handoffs(lines).map(h=>h.index),[0,3,5,7]);
  assert.equal(handoffs(lines)[1].problem,true);
  assert.deepEqual(lines.filter(e=>e.problem).map(e=>e.seq),[3,4]);
  assert.equal(lines[3].usage,undefined);
  assert.equal(lines[5].usage.elapsed_ms,20);
  assert.equal(lines[5].withdrawn,true);
  assert.equal(lines.filter(e=>e.probe).length,2);
  assert.doesNotMatch(JSON.stringify(lines),/私密内容|评论原文/);
});

test("实时日志保持调用与回执顺序，跨角色不串接工具",()=>{
  const lines=streamLines([{phase:"start",role:"restaurant",trigger:"request_ready"},
    {phase:"call",tool:"search_restaurants"},{phase:"receipt",ok:true},
    {phase:"start",role:"verification",trigger:"recommendation_ready"},{phase:"receipt",ok:false}]);
  assert.equal(lines[2].title,"回执 · 筛选餐厅");
  assert.equal(lines[4].problem,true);
  assert.equal(lines[4].role,"verification");
  assert.doesNotMatch(lines[4].title,/筛选餐厅/);
});

test("版本索引只保留运行编号，历史读取隔离会话及轮次，拒绝缺页",()=>{
  let data;
  const storage={getItem:()=>data,setItem:(_,value)=>{data=value;}};
  const v={session_id:"s",run_id:"a",request_version:1,request:"私密需求"};
  versions(v,storage,true);
  const newer={...v,run_id:"c",parent_run_id:"b",request_version:3};
  assert.deepEqual(versions(newer,storage,true).map(x=>x.id),["c","b","a"]);
  assert.doesNotMatch(data,/私密需求/);
  const page={run_id:"a",events:[{...v,seq:1}],next_seq:1};
  assert.equal(checkedEvents(page,"s","a",1).length,1);
  assert.throws(()=>checkedEvents(page,"t","a",1));
  assert.throws(()=>checkedEvents(page,"s","a",2));
  assert.throws(()=>checkedEvents({...page,next_seq:2},"s","a",1));
});

test("评论补充标明来源，单列食材不冒充菜品",()=>{
  assert.match(dishSummary({review_count:3,dish_count:2,explicit_count:1,possible_count:1}),/评论候选菜名 2 个，明确命中 1 个，可能命中 1 个/);
  assert.match(dishSummary({review_count:3,dish_count:0,ingredient_mentions:{"花生":[2]}}),/未识别到可靠菜名/);
});

import {scoreSummary} from "./src/session.ts";
test("三分卡片只展示服务端核验值，区分缺项、零分、旧会话和无剩余项",()=>{
  assert.equal(scoreSummary({group_score:75}),null);
  const row={group_score:75,quality_score:60,composite_score:69,quality_fields:{flavor:90,service:null}};
  const data=scoreSummary(row);
  assert.deepEqual(data.excluded,["环境"]);
  assert.deepEqual(data.missing,["服务"]);
  assert.equal(data.fields[0].weight,2/3);
  assert.equal(data.combined,69);
  const fallback=scoreSummary({group_score:0,quality_score:null,composite_score:0,quality_fields:{}});
  assert.equal(fallback.quality,null);
  assert.equal(fallback.combined,0);
  assert.equal(fallback.fallback,true);
});


test("推荐依据按店、成员和喜恶方向核对，区分证据不足和明确不符",async()=>{
  const {matchFacts,matchTier,costNote}=await import("./src/session.ts");
  const match={business_id:"s",preference:"安静",verdict:"PASS",evidence_refs:["d:s:content:1","d:s:content:2"]};
  const view={request:{members:["甲","乙"].map(member_id=>({member_id,preferences:{"安静":1},dislikes:[]})),
    target_avg_cost_cny:80,max_avg_cost_cny:120},insights:{matches:[{...match,member_id:"甲"},{...match,member_id:"乙"},
    {...match,member_id:"甲",business_id:"other"}]}};
  const row={business_id:"s",evidence_refs:match.evidence_refs,scores:[{lower:100,upper:100}]};
  assert.equal(matchTier(row),"full");
  assert.equal(matchTier({scores:[{lower:75,upper:100}]}),"partial");
  assert.equal(matchTier({scores:[{lower:75,upper:75}]}),"tradeoff");
  assert.equal(matchFacts(view,row).length,1);
  assert.equal(matchFacts(view,{...row,evidence_refs:[]})[0].state,"UNKNOWN");
  assert.equal(matchFacts(view,row)[0].source,"2 条评论");
  view.request.members[1].dislikes=["安静"];
  assert.equal(matchFacts(view,row)[1].state,"FAIL");
  assert.equal(costNote(view,{avg_cost_cny:85}),"2 人约 ¥170 · 人均比上限低 ¥35 · 人均超过期望 ¥5");
});


test("首选对比限定为同榜已知的两家，预算和质量区分解释",async()=>{
  const {compareTop}=await import("./src/session.ts");
  const view={request:{target_avg_cost_cny:80}};
  const a={business_id:"a",name:"首店",avg_cost_cny:75};
  const b={business_id:"b",name:"备选",avg_cost_cny:95};
  const rows=[a,b].map((s,i)=>({...s,scores:[{lower:100,upper:100}],group_score:100,quality_score:90-i}));
  assert.match(compareTop(view,rows,a,b),/符合期望人均.*少花 ¥20/);
  view.request.target_avg_cost_cny=null;
  assert.match(compareTop(view,rows,a,b),/质量分更高/);
  rows[1].quality_score=rows[0].quality_score;
  assert.match(compareTop(view,rows,a,b),/质量分相同.*少花 ¥20/);
  assert.equal(compareTop(view,rows,b,a),"");
  assert.equal(compareTop(view,rows.slice(0,1),a,b),"");
});

test("从已核验的同菜系正式榜给出不同取舍，不改序也不重复计入偏好",async()=>{
  const {diningChoices,matchFacts}=await import("./src/session.ts");
  const candidates=[80,52,50,20,18].map((avg_cost_cny,i)=>({
    business_id:String(i),name:String(i),cuisine:i===3?"西餐":"本帮菜",avg_cost_cny
  }));
  const ranking=candidates.map(({business_id:k},i)=>({
    business_id:k,evidence_refs:["s:"+k+":content:1"],group_score:i===1?75:100,quality_score:[41,98,36,40,10][i],
    composite_score:[76,84,74,76,64][i],scores:[{lower:i===1?50:100,upper:100},{lower:100,upper:100}]
  }));
  const matches=ranking.flatMap(({business_id:k})=>["本帮菜","安静"].map(preference=>({
    business_id:k,member_id:"甲",preference,evidence_refs:["s:"+k+":content:1"],
    verdict:preference==="安静" && k==="1"?"UNKNOWN":"PASS"
  })));
  const view={...session,request:{members:[{member_id:"甲",preferences:{本帮菜:2,安静:1},dislikes:[]},{}]},
    insights:{matches,candidates,review_features:[{business_id:"1",aspect:"安静",positive:1,negative:0,mixed:0,limited:2}]},
    recommendation:{ranking,pending:[],rejected:[]}};
  const before=structuredClone(view);
  const choices=diningChoices(view);
  assert.deepEqual(choices.map(x=>x.row.business_id),["0","1","2"]);
  assert.match(choices[1].note,/省 ¥56/);
  assert.match(matchFacts(view,ranking[1])[1].source,/证据不足.*2 条/);
  assert.deepEqual(view,before);
  ranking[0].quality_score=null;
  assert.equal(diningChoices(view).length,1);
  view.verification={verdict:"FAIL"};
  assert.deepEqual(diningChoices(view),[]);
});

test("澄清草稿仅提供已知回复，不代替用户解除过敏限制",async()=>{
  const {clarificationOptions}=await import("./src/session.ts");
  assert.deepEqual(clarificationOptions(["距离筛选需要同源起点","是否按人数均摊？","请确认过敏限制"]),
    ["取消距离限制","按人数均摊"]);
  assert.deepEqual(clarificationOptions(["用户输入","她是谁？"]),[]);
  assert.deepEqual(clarificationOptions(["请确认用餐人数和成员名单。","请说明新的预算上限是多少元。"]),
    ["保留原名单","保留原预算"]);
});
test("取舍解释直接读取群体分，缺少引用则不展示",async()=>{
  const {tradeoffNote}=await import("./src/session.ts");
  const row={scores:[{member_id:"甲",lower:100,upper:100},{member_id:"乙",lower:50,upper:90}],
    group_score:62.5,evidence_refs:["e"]};
  assert.match(tradeoffNote(row),/75.*50.*62.5.*乙.*缺少证据/);
  assert.equal(tradeoffNote({...row,evidence_refs:[]}),"");
});

test("独立核验区分请求成功和核验失败，用量缺失不会显示为零",async()=>{
  const {probeSummary}=await import("./src/session.ts");
  const text=probeSummary({agent_name:"verification", success:true,summary_interrupted:true,
    data:{verdict:"FAIL",issues:[{field:"group_score",action:"复算"}]},
    usage:{skills:["independent-audit"],elapsed_ms:222,model_calls:null,tool_calls:1}});
  assert.match(text,/FAIL.*1 个问题/);
  assert.match(text,/独立回查/);
  assert.match(text,/摘要中断/);
  assert.match(text,/模型回复 未知/);
});
test("独立推荐标为草稿，需求试改显示新上限",async()=>{
  const {probeSummary}=await import("./src/session.ts");
  assert.match(probeSummary({agent_name:"recommendation",success:true,data:{ranking:[{}],pending:[]}}),/草稿 1 家/);
  assert.match(probeSummary({agent_name:"requirement",success:true,data:{city:"上海",max_avg_cost_cny:120}}),/¥120/);
});

test("找不到数据库和无候选分开说明，不泄露系统错误详情",async()=>{
  const {runFailure}=await import("./src/client.ts");
  const view={stop_reason:"tool_failure",mode:"local",events:[
    {trigger:"snapshot_unreadable",status:"failed"},{trigger:"single_agent",status:"failed"}]};
  assert.match(runFailure(view),/当前账户/);
  assert.match(runFailure({...view,stop_reason:"repair_limit"}),/撤回草稿/);
  view.events[0].trigger="private diagnostic";
  assert.doesNotMatch(runFailure(view),/private/);
});

test("模型质疑保留门店和责任角色",()=>{
  assert.equal(judgmentText({action:"challenge",basis:"review.business_id",business_id:"s80",repair_role:"restaurant"}),
    "质疑 · 门店 s80 · review.business_id · 交检索修复");
});

test("位置只读本轮，批量查询拒绝重复、错店、错快照和乱序响应",async t=>{
  const places=["a","b"].map(business_id=>({business_id,name:business_id,pending:false}));
  const reply={run_id:"r",snapshot_id:"s",places};
  let result=reply;
  const fetchMock=t.mock.method(globalThis,"fetch",async(url,init)=>{
    assert.equal(url,"/api/runs/r/locations?business_id=a&business_id=b");
    assert.equal(init.cache,"no-store");
    return Response.json(result);
  });
  const load=(ids=["a","b"])=>httpClient().locations("r","s",ids);
  await assert.rejects(load(["a","a"]));
  await assert.rejects(load(Array.from("1234567")));
  assert.equal(fetchMock.mock.callCount(),0);
  assert.deepEqual(await load(),places);
  for(const part of [{run_id:"wrong"},{snapshot_id:"other"},{places:[...places].reverse()},
      {places:[places[0],places[0]]},{places:[{...places[0],business_id:"c"}]}]) {
    result={...reply,...part};
    await assert.rejects(load(),/不一致/);
  }
});

test("同样满足明确诉求时提供评价分歧较少的备选，不能把未知当成无分歧",async()=>{
  const {diningChoices}=await import("./src/session.ts");
  const candidates=["a","b","c"].map((business_id,i)=>({business_id,cuisine:"火锅",avg_cost_cny:44+4*i}));
  const ranking=candidates.map(({business_id:k},i)=>({
    business_id:k,group_score:i===1?80:100,quality_score:85-i*6,composite_score:90-i*5,
    evidence_refs:[k+":content:1"],scores:[{lower:i===1?80:100,upper:100}]
  }));
  const matches=ranking.map((r,i)=>({business_id:r.business_id,member_id:"甲",evidence_refs:r.evidence_refs,
    preference:"性价比高",verdict:i===1?"UNKNOWN":"PASS"}));
  const review_features=candidates.map(({business_id},i)=>({
    business_id,aspect:"性价比",positive:i===1?1:4,negative:i===0?1:0,mixed:0,limited:0
  }));
  const view={...session,request:{members:[{member_id:"甲",preferences:{性价比高:1},dislikes:[]}]},
    insights:{matches,candidates,review_features},recommendation:{ranking,pending:[],rejected:[]}};
  const choices=diningChoices(view);
  assert.deepEqual(choices.map(c=>c.row.business_id),["a","c"]);
  assert.match(choices[1].note,/多花 ¥8.*未见分歧/);
  review_features[2].mixed=1;
  assert.equal(diningChoices(view).length,1);
});
