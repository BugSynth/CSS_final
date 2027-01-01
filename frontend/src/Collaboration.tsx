import { useEffect, useState } from "react";
import {Users, ScanSearch, ChartNoAxesCombined, ShieldCheck, ChevronDown, Check, Clock3, Activity} from "lucide-react";
import {roles,titles,modelFailure,type Progress,type Role} from "./client";
import {judgmentText,type Judgment,type Session,type RunUsage} from "./session";
import "./collaboration.css";
import {RunJournal} from "./RunJournal";
import {toolNames as tools,triggers as starts,actions as next} from "./trace";

const icons=[Users,ScanSearch,ChartNoAxesCombined,ShieldCheck];
const instructions=[
  "识别每位成员的口味、预算上限与饮食限制",
  "从三城筛选餐厅，提取评论和菜品依据",
  "计算个人匹配度与群体得分，标出需要核实的餐厅",
  "独立回查评论归属与评分，决定交付、追问或返工"
];
type Step={judgment?:Judgment|null; role:Role; trigger:string; action?:string; rejected?:boolean; failed?:boolean; warning?:boolean;
  usage?:RunUsage["attempts"][number]; calls:{tool:string;ok?:boolean}[]; info?:string};
const sec=(ms:number)=>(ms/1000).toFixed(1)+" 秒";

function liveSteps(frames:Progress[]){
  const rows:Step[]=[];
  for(const e of frames){
    if(e.phase==="start") rows.push({role:e.role,trigger:e.trigger,calls:[]});
    const step=rows.at(-1);
    if(!step) continue;
    if(e.phase==="call") step.calls.push({tool:e.tool});
    if(e.phase==="receipt"){
      const call=step.calls.find(c=>c.ok===undefined);
      if(call) call.ok=e.ok;
    }
    if(e.phase==="finish"){
      step.action=e.action;step.usage=e.usage;step.rejected=e.rejected;
      step.info=e.members!=null ? "已识别 "+e.members+" 位成员" :
        e.shops!=null ? "抽样 "+e.shops+" 家，收集 "+e.evidence+" 条依据" :
        e.verdict ? "核验 "+e.verdict+"，发现 "+e.issues+" 项问题" : "已完成群体评分，等待核验";
    }
  }
  return rows;
}

function replay(v:Session):Step[]{
  return (v.usage?.attempts??[]).map(usage=>{
    const events=v.events.filter(e=>e.task_id===usage.task_id && e.attempt===usage.attempt &&
      e.trigger!=="single_agent");
    const end=events.find(e=>e.sender===usage.role && !e.trigger.startsWith("dsh/"));
    const receipts=events.filter(e=>e.trigger==="dsh/tool/result");
    const calls=events.filter(e=>e.trigger==="dsh/tool/call").map((e,i)=>({
      tool:e.action,ok:receipts[i] ? receipts[i].status==="completed" : undefined
    }));
    const failed=end?.status==="failed";
    const issue=end?.result_ref?.startsWith("repair_history/") ?
      v.repair_history[Number(end.result_ref.split("/")[1])] : undefined;
    const info=failed ? (end?.trigger==="snapshot_changed" ? "快照已变化，撤回本轮结果" : modelFailure(end?.trigger)) :
      issue ? issue.issues.map(i=>i.field+" · "+i.action).join("，") :
      v.invalidated_tasks.includes(usage.task_id) ? "该产物已撤回" :
      usage.role==="requirement" ? [v.request.city,v.request.members.length+" 人",
        v.request.max_avg_cost_cny!=null ? "人均上限 ¥"+v.request.max_avg_cost_cny : null,
        v.reuse?.reused_ids.length ? "复用 "+v.reuse.reused_ids.length+" 家分析":null].filter(Boolean).join(" · ") :
      usage.role==="restaurant" && v.insights ? "抽样 "+v.insights.candidates.length+" 家，收集 "+v.insights.evidence.length+" 条依据" :
      usage.role==="recommendation" && v.recommendation ? "正式推荐 "+v.recommendation.ranking.length+" 家，待核实 "+v.recommendation.pending.length+" 家" :
      usage.role==="verification" && v.verification ? "核验 "+v.verification.verdict+" · "+v.verification.issues.length+" 项问题" : undefined;
    return {role:usage.role as Role,trigger:events.find(e=>e.action==="dispatch")?.trigger??end?.trigger??"",
      judgment:end?.judgment,action:end?.action,rejected:end?.disposition==="rejected",usage,calls,info,failed,
      warning:events.some(e=>e.trigger==="dsh/summary/missing")};
  });
}

function DecisionFacts({view}:{view:Session}){
  if(view.verification?.verdict!=="PASS" || !view.recommendation) return null;
  const top=view.recommendation.ranking[0];
  if(!top) return <p>本轮没有正式推荐。{view.recommendation.pending.length>0?"请检查待核实项。":""}</p>;
  const shop=view.insights?.candidates.find(s=>s.business_id===top.business_id);
  return <div className="decision-facts">
    <strong>首选 · {shop?.name??top.business_id}</strong>
    {top.quality_fields&&<p>偏好分 {top.group_score?.toFixed(2)??"—"} · 质量分 {top.quality_score?.toFixed(2)??"—"} · 综合分 {top.composite_score?.toFixed(2)??"—"}</p>}
    {top.scores.map(s=><div key={s.member_id}>
      <span>{s.member_id}</span>
      <progress max="100" value={s.lower} aria-label={s.member_id+" 的匹配分下界"}/>
      <span>{Number(s.lower.toFixed(2))} 分</span>
    </div>)}
    <p>{top.reason}</p>
    <small>本地评分工具 · {top.evidence_refs.length} 条引用，点击餐厅卡片可回查</small>
  </div>;
}

function Timer(){
  const [seconds,set]=useState(0);
  useEffect(()=>{
    const start=Date.now();
    const id=setInterval(()=>set(Math.floor((Date.now()-start)/1000)),1000);
    return ()=>clearInterval(id);
  },[]);
  return <span className="clock"><Clock3 size={14}/>{seconds} 秒</span>;
}

export function Collaboration({view,frames,version,interrupted=false}:{
  version:number;view?:Session;frames?:Progress[];interrupted?:boolean
}){
  const rows=view ? replay(view) : liveSteps(frames??[]);
  const preview=!view && frames===undefined;
  const total=rows.reduce((n,s)=>n+(s.usage?.elapsed_ms??0),0);
  const pending=!!frames && !interrupted;
  const [expanded,setExpanded]=useState(false);
  const visible=expanded||!view;
  const active=rows.at(-1);
  const shown:Step[]=preview ? roles.map(role=>({role,trigger:"",calls:[]})) : rows;
  return <section className="crew" aria-label={view?.mode==="local"?"本地协作流程":"DeepSeek 协作流程"}>
    <div className="crew-head"><div><Activity size={18}/><strong>{preview?"四个角色如何协作":pending?"实时协作":interrupted?"执行中断":"本轮协作"}</strong></div>
      {pending ? <Timer/> : view ? <button aria-expanded={expanded} onClick={()=>setExpanded(!expanded)}>
        {expanded?"收起分工":"展开分工"} · {rows.length} 次执行 · {sec(total)}<ChevronDown size={15}/></button> : <span>DeepSeek Flash</span>}
    </div>
    <RunJournal view={view} version={version} frames={frames} interrupted={interrupted}/>
    {pending && <div className="crew-live" role="status">{!active?"正在连接本机调度器":active.action?"正在同步结果":
      titles[roles.indexOf(active.role)]+" · "+(tools[active.calls.find(c=>c.ok===undefined)?.tool??""]??"等待模型回复")}</div>}
    {view && expanded && <div className="crew-bars">
      {rows.map((r,i)=><button key={i} className={"job-"+r.role} onClick={()=>setExpanded(true)}
        style={{flexGrow:r.usage?.elapsed_ms||1}} title={titles[roles.indexOf(r.role)]+" "+sec(r.usage?.elapsed_ms??0)}>
        <span>{["需求","检索","推荐","核验"][roles.indexOf(r.role)]}</span></button>)}
    </div>}
    {visible && <ol>
      {shown.map((s,i)=>{
        const k=roles.indexOf(s.role),Icon=icons[k];
        const working=pending && i===rows.length-1 && !s.action;
        const error=s.failed || s.rejected || (interrupted && i===rows.length-1 && !s.action);
        return <li key={i} className={"job-"+s.role+(working?" working":"")}>
          <span className="crew-icon"><Icon size={19}/></span>
          <div className="crew-body">
            <div className="crew-title"><strong>{titles[k]}</strong>
              {!preview && <span className={error?"problem":""}>{working?"执行中":s.failed?"失败":s.rejected?"退回":s.usage?sec(s.usage.elapsed_ms):"中断"}</span>}
            </div>
            {!preview && starts[s.trigger] && <small>{starts[s.trigger]}{s.action && next[s.action]?" → "+next[s.action]:""}</small>}
            <p>{s.info??instructions[k]}</p>
            {s.judgment && <div className="crew-decision">
              <p>{judgmentText(s.judgment)}</p>
              {s.judgment.refs.length>0 && <small>依据 · {s.judgment.refs.join(" / ")}</small>}
              {s.action && next[s.action] && <small>调度 → {next[s.action]}</small>}
            </div>}
            {s.calls.length>0 && <div className="crew-tools">{s.calls.map((c,j)=><span key={j}>
              {c.ok===true?<Check size={13}/>:c.ok===false?"失败 · ":working?"调用中 · ":"未确认 · "}{tools[c.tool]??"未识别工具"}
            </span>)}</div>}
            {view && s.role==="recommendation" && !error && s.usage && !view.invalidated_tasks.includes(s.usage.task_id) &&
              <DecisionFacts view={view}/>}
            {s.usage && <small>模型回复 {s.usage.model_calls??"未知"} 次　输入 {s.usage.input_tokens??"未知"} / 输出 {s.usage.output_tokens??"未知"} Token</small>}
            {s.warning && <small>模型摘要中断，已比对完整核验回执。</small>}
          </div>
        </li>;
      })}
    </ol>}
    {preview && <footer>发送后可查看实时进度，完成后可按事件回放和导出日志。DeepSeek 解析需求并调用工具。本机检索、评分和核验，调度器按结果决定复用或返工。</footer>}
    {view?.usage && view.mode==="dsh" && <footer>角色累计耗时 · 模型回复 {view.usage.model_calls??"未知"} 次 · 工具 {view.usage.tool_calls??"未知"} 次 · 输入 / 输出 {view.usage.input_tokens??"未知"} / {view.usage.output_tokens??"未知"} Token</footer>}
  </section>;
}
