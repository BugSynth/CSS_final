import {roles, titles, type Role, type Progress} from "./client.ts";
import type {RunEvent, Session, RunUsage} from "./session.ts";

export const toolNames: Record<string,string> = {
  search_restaurants:"筛选餐厅", analyze_reviews:"分析评论",
  score_restaurants:"计算群体分", verify_recommendation:"回查证据与评分"
};
export const triggers: Record<string,string> = {
  evidence_gap:"同店证据不足，扩大样本", user_request:"收到新需求", user_reply:"收到补充条件", request_ready:"需求已确认",
  insights_ready:"餐厅分析就绪", insights_reused:"沿用上轮餐厅分析",
  recommendation_ready:"草稿待核验", verification_failed:"核验未通过，重新执行",
  retry:"上次执行失败，重试", prior_verified:"使用上一轮已核验数据",
  single_agent:"单独运行", snapshot_changed:"餐厅快照已变化",
};
export const actions: Record<string,string> = {
  ask_user:"等你补充", complete:"交付结果", requirement:"重新解析", restaurant:"餐厅检索",
  recommendation:"协同推荐", verification:"独立核验", retry:"重试", unresolved:"无法继续",
  repair_limit:"达到返工上限", stop:"停止执行", cancel:"取消本轮",
  reuse_insights:"复用餐厅分析", reuse_resample:"复用部分分析并重新抽样"
};
const roleName=(key:string)=>titles[roles.indexOf(key as Role)]??({user:"用户",scheduler:"调度器"} as Record<string,string>)[key]??key;
type Attempt=RunUsage["attempts"][number];
export type Line={
  seq:number; role:string; title:string; route:string; status:string; tool:boolean; problem:boolean;
  probe?:boolean; usage?:Attempt; withdrawn?:boolean;
  raw?:Pick<RunEvent,"event_id"|"trigger"|"action"|"sender"|"recipient"|"attempt"|"task_id"|"status"|"disposition"|"result_ref">;
  references?:number;
};
export function auditLines(events:RunEvent[], view?:Session):Line[]{
  const probes=new Set(events.filter(e=>e.trigger==="single_agent").map(e=>e.task_id));
  return events.map(e=>{
    const {sender,recipient,action,trigger,attempt,task_id,status,disposition,result_ref}=e;
    const tool=trigger.startsWith("dsh/tool/");
    const failed=status==="failed" || status==="task_limit";
    const problem=failed || disposition==="rejected";
    const probe=probes.has(task_id);
    const role=trigger==="prior_verified"&&action==="reuse_insights"?"restaurant":sender==="scheduler"?recipient:sender;
    const name=toolNames[action]??"未知工具";
    const model: Record<string,string>={
      "dsh/request/header":"发起模型请求", "dsh/turn/end":"模型轮次结束",
      "dsh/tool/call":"调用 · "+name, "dsh/tool/result":"回执 · "+name,
      "dsh/summary/missing":"模型摘要缺失", "dsh/turn/failed":"模型调用失败"
    };
    const finish=sender!=="scheduler" && !trigger.startsWith("dsh/") && !probe;
    const withdrawn=finish && !!result_ref && !!view?.invalidated_tasks.includes(task_id);
    const title=model[trigger]??(probe?(problem?"单独运行未通过":"单独运行完成"):action==="dispatch"?
      (triggers[trigger]??"分派任务"):trigger==="prior_verified"?actions[action]??action:
      (failed?"执行失败 · ":problem?"退回 · ":roles.includes(action as Role)?"交给":"")+(actions[action]??action));
    const report=result_ref?.startsWith("repair_history/")?view?.repair_history[Number(result_ref.split("/")[1])]:null;
    return {seq:e.seq,role,title,tool,problem,probe,withdrawn,
      status:failed?"失败":status==="stale"?"失效":problem?"退回":withdrawn?"已撤回":action==="dispatch"?"派发":"完成",
      route:roleName(sender)+" → "+roleName(recipient)+(report?" · "+report.issues.length+" 项问题":""),
      usage:finish?view?.usage?.attempts.find(a=>a.task_id===task_id&&a.attempt===attempt):undefined,
      references:e.evidence_refs?.length,
      raw:{event_id:e.event_id,trigger,action,sender,recipient,attempt,task_id,status,disposition,result_ref}};
  });
}

export function streamLines(frames:Progress[]):Line[]{
  const calls:string[]=[];
  let role:Role="requirement";
  return frames.map((f,i)=>{
    if(f.phase==="start"){ role=f.role; calls.length=0; }
    const base={seq:i+1,role,route:roleName(role),tool:false,problem:false};
    if(f.phase==="start") return {...base,title:triggers[f.trigger]??"开始执行",status:"开始"};
    if(f.phase==="finish") return {...base,title:actions[f.action]??f.action,status:f.rejected?"退回":"完成",problem:f.rejected,usage:f.usage};
    if(f.phase==="call"){
      calls.push(f.tool);
      return {...base,title:"调用 · "+(toolNames[f.tool]??"未知工具"),tool:true,status:"调用"};
    }
    return {...base,title:"回执 · "+(toolNames[calls.shift()??""]??"未知工具"),tool:true,status:f.ok?"完成":"失败",problem:!f.ok};
  });
}

// Remember pointers only. The server remains the source of event records.
type Pointers=Record<string,Record<number,string>>;
const key="hexi.run-index.v1";
export function versions(view:Session,storage:Storage,save=false){
  let index:Pointers={};
  try { index=JSON.parse(storage.getItem(key)??"{}")??{}; } catch { /* storage disabled */ }
  const known={...index[view.session_id],[view.request_version]:view.run_id};
  if(view.parent_run_id) known[view.request_version-1]=view.parent_run_id;
  if(save){
    delete index[view.session_id];
    index[view.session_id]=known;
    try { storage.setItem(key,JSON.stringify(Object.fromEntries(Object.entries(index).slice(-10)))); } catch { /* optional */ }
  }
  return Object.entries(known).map(([v,id])=>({version:Number(v),id}))
    .filter(v=>v.version>0&&v.version<=view.request_version).sort((a,b)=>b.version-a.version);
}
export function checkedEvents(page:{run_id:string;events:RunEvent[];next_seq:number},session:string,id:string,version:number){
  if(page.run_id!==id || !page.events.length || page.events.length!==page.next_seq ||
    page.events.some((e,i)=>e.session_id!==session||e.run_id!==id||e.request_version!==version||e.seq!==i+1))
    throw Error("历史日志不完整或与本次聚餐不匹配");
  return page.events;
}

export function handoffs(lines:Line[]){
  return lines.flatMap((line,index)=>{
    const e=line.raw;
    if(!e || e.trigger.startsWith("dsh/")||e.action==="dispatch")return [];
    if(e.action==="reuse_insights")return [{index,role:"restaurant",name:"复用检索",problem:false}];
    if(e.trigger==="prior_verified")return [{index,role:"restaurant",name:"部分复用",problem:false}];
    const name=(line.probe?"单跑 · ":"")+roleName(line.role)+(line.problem?" · "+line.status:"");
    return [{index,role:line.role,name,problem:line.problem}];
  });
}
