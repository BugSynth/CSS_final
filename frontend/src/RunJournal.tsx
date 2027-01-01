import {useEffect,useMemo,useRef,useState} from "react";
import {Users,ScanSearch,ChartNoAxesCombined,ShieldCheck,Download,ListTree,Pause,Play,X,ChevronLeft,ChevronRight,ArrowRight} from "lucide-react";
import {httpClient,roles,titles,type Progress} from "./client";
import {skillText,usageText,verified,type Session} from "./session";
import {auditLines,streamLines,checkedEvents,versions,handoffs,triggers,type Line} from "./trace";
import "./journal.css";

const api=httpClient();
const icons=[Users,ScanSearch,ChartNoAxesCombined,ShieldCheck];
const filters=["全部","工具","异常与返工","单独运行"];
const fmt=(i:number)=>String(i).padStart(2,"0");
const modes={dynamic:"动态调度",fixed:"固定轮询"};
const outcomes={completed:"已交付",waiting:"等你补充",failed:"执行失败",running:"执行中",cancelled:"已取消"};

function Route({lines,current,preview,live,onPick}:{
  lines:Line[];current:number;preview?:boolean;live:boolean;onPick?:(n:number)=>void;
}){
  const path=lines.slice(0,current+1);
  return <div className="journal-route" aria-label="角色进度">
    {roles.map((role,i)=>{
      const all=path.filter(l=>l.role===role&&!l.probe);
      const last=all.at(-1);
      const target=lines.findIndex(l=>l.role===role&&!l.probe);
      const active=role===lines[current]?.role;
      const reused=role==="restaurant" && (last?.raw?.action==="reuse_insights"||(!last&&path.some(l=>l.title===triggers.insights_reused)));
      const finished=last?.usage||last?.raw?.result_ref;
      const Icon=icons[i];
      const status=last?.problem?last.status:reused?"已复用":last?.withdrawn?"已撤回":finished?"已完成":last&&live?"执行中":last?"已记录":preview?"":target>=0?"待回放":live?"待调度":"未执行";
      return <button type="button" key={role} className={"job-"+role+(active?" focus":"")+(!preview&&!last&&!reused?" idle":"")}
        disabled={!onPick||target<0} onClick={()=>onPick?.(target)}>
        <span><Icon size={19}/></span><strong>{titles[i]}</strong>
        {status&&<small>{status}</small>}
      </button>;
    })}
  </div>;
}

function saveLog(lines:Line[],version:number,id?:string){
  const file=new Blob([JSON.stringify({format:"hexi-events-v1",version,run_id:id,
    source:id?"recorded":"stream",events:lines},null,2)],{type:"application/json"});
  const url=URL.createObjectURL(file);
  const a=document.createElement("a");
  a.href=url;a.download="hexi-v"+version+"-"+(id?.slice(0,8)??"partial")+".json";
  a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
}

function Inspector({lines,live,version,id,view,interrupted,initial}:{
  initial?:number;
  lines:Line[];live:boolean;version:number;id?:string;view?:Session;interrupted:boolean
}){
  const [filter,setFilter]=useState(0);
  const [cursor,setCursor]=useState<number|undefined>(initial);
  const [playing,play]=useState(false);
  const list=useRef<HTMLDivElement>(null);
  const items=lines.filter(l=>[true,l.tool,l.problem||l.withdrawn||l.raw?.trigger==="verification_failed"||l.raw?.trigger==="retry",l.probe][filter]);
  const pos=cursor===undefined?items.length-1:Math.min(cursor,items.length-1);
  const item=items[pos];
  const picked=lines.indexOf(item);
  function jump(i:number){play(false);setCursor(i);}
  useEffect(()=>{
    if(!playing)return;
    if(pos>=items.length-1){play(false);return;}
    const timer=setTimeout(()=>setCursor(pos+1),1050);
    return ()=>clearTimeout(timer);
  },[playing,pos,items.length]);
  useEffect(()=>{
    list.current?.querySelector('[aria-current="step"]')?.scrollIntoView({block:"nearest"});
  },[pos,filter,playing]);
  const rec=view&&verified(view);
  const selected=item?.raw;
  const hops=handoffs(lines);
  const marker=hops.find(h=>h.index>=picked);
  const hopStrip=useRef<HTMLDivElement>(null);
  useEffect(()=>{
    hopStrip.current?.querySelector('[aria-current="step"]')?.scrollIntoView({block:"nearest",inline:"nearest"});
  },[marker?.index]);
  const roleInfo=selected&&view&&!item.probe&&!item.withdrawn&&!item.problem&&selected.result_ref&&({
    requirement:[view.request.city,view.request.members.length+" 位成员",
      view.request.max_avg_cost_cny!=null?"人均上限 ¥"+view.request.max_avg_cost_cny:null].filter(Boolean).join(" · "),
    restaurant:view.insights?"抽样 "+view.insights.candidates.length+" 家，收集 "+view.insights.evidence.length+" 条依据。":null,
    recommendation:"已生成推荐草稿，交给独立核验角色检查。",
    verification:view.verification?"核验 "+view.verification.verdict+" · "+view.verification.issues.length+" 项问题":null
  } as Record<string,string|null>)[item.role];
  return <>
    <Route lines={lines} current={picked} live={live} onPick={i=>{setFilter(0);jump(i);}}/>
    {hops.length>0&&<div className="journal-hops" ref={hopStrip} aria-label="实际任务路径">
      {hops.map((h,i)=><button key={h.index} className={"job-"+h.role+(h.problem?" issue":"")}
        aria-current={marker===h?"step":undefined} onClick={()=>{setFilter(0);jump(h.index);}}>
        {i>0&&<ArrowRight size={13}/>}<span>{h.name}
        {lines[h.index].usage&&<small> {lines[h.index].usage!.elapsed_ms} ms</small>}</span>
      </button>)}
    </div>}
    <div className="journal-tools">
      <div>{filters.map((f,i)=><button key={f} aria-pressed={filter===i}
        onClick={()=>{setFilter(i);jump(0);if(live)setCursor(undefined);}}>{f}</button>)}</div>
      <button disabled={!lines.length} onClick={()=>saveLog(lines,version,id)}><Download size={15}/>导出全部 JSON</button>
    </div>
    <div className="journal-main">
      <div ref={list} className="journal-list" aria-label="事件时间线">
        {items.map((l,i)=><button key={l.seq} className={"job-"+l.role+(l.problem?" issue":"")}
          aria-current={pos===i?"step":undefined} onClick={()=>jump(i)}>
          <span>{fmt(l.seq)}</span><i/><div><strong>{l.title}</strong><small>{l.route}{l.probe?" · 单独运行":""}</small></div>
          <em>{l.status}</em>
        </button>)}
        {!items.length&&<p>{live&&!lines.length?"等待调度器返回进度":"没有符合条件的事件"}</p>}
      </div>
      <div className="journal-detail" key={item?.seq}>
        {item&&<>
          <small>事件 {fmt(item.seq)}　{item.route}</small>
          <h3>{item.title}</h3>
          {roleInfo&&<p>{roleInfo}</p>}
          {!!item.usage?.skills?.length && <p>已加载技能 · {skillText(item.usage.skills)}</p>}
          {item.usage&&<p>{item.usage.elapsed_ms} ms · {usageText(item.usage)}</p>}
          {selected&&<details className="journal-raw"><summary>查看事件字段与任务编号</summary><dl>
            <dt>触发</dt><dd>{selected.trigger}</dd>
            <dt>动作</dt><dd>{selected.action}</dd>
            <dt>状态</dt><dd>{selected.status} · {selected.disposition}</dd>
            <dt>任务</dt><dd>{selected.task_id}</dd>
            <dt>尝试</dt><dd>第 {selected.attempt} 次</dd>
            {selected.result_ref&&<><dt>产物</dt><dd>{selected.result_ref}{item.withdrawn?" · 已撤回":""}</dd></>}
            {!!item.references&&<><dt>引用</dt><dd>{item.references} 条</dd></>}
          </dl></details>}
        </>}
        {view&&<div className="journal-outcome">
          <strong>本轮结果 · {outcomes[view.status]}</strong>
          {view.insights&&<p>抽样 {view.insights.candidates.length} 家 · 收集 {view.insights.evidence.length} 条依据</p>}
          {view.reuse&&<p>复用 {view.reuse.reused_ids.length} 家 · 重新分析 {view.reuse.analyzed_ids.length} 家</p>}
          {!!view.repair_history.length&&<p>退回 {view.repair_history.length} 次 · 失效任务 {view.invalidated_tasks.length} 个</p>}
          {rec&&<p>推荐 {rec.ranking.length} · 待核实 {rec.pending.length}</p>}
          {view.stop_reason&&<small>{view.stop_reason}</small>}
        </div>}
        <p>{id?"按记录顺序回放，每步约 1 秒。仅查看日志，不调用模型。":interrupted?"连接中断，仅保留当前页已收到的进度。":"正在接收实时进度，完成后载入完整日志。"}</p>
        {id&&<small>运行 {id}</small>}
      </div>
    </div>
    <div className="journal-player">
      <button aria-label="上一步" disabled={pos<=0} onClick={()=>jump(pos-1)}><ChevronLeft size={18}/></button>
      {live?<button onClick={()=>setCursor(undefined)} disabled={cursor===undefined}>跟随最新</button>:
        <button disabled={items.length<2} onClick={()=>{if(!playing&&pos===items.length-1)setCursor(0);play(!playing);}}>
          {playing?<Pause size={15}/>:<Play size={15}/>}{playing?"暂停":"回放"}</button>}
      <button aria-label="下一步" disabled={pos>=items.length-1} onClick={()=>jump(pos+1)}><ChevronRight size={18}/></button>
      <input type="range" aria-label="回放进度" min={0} max={Math.max(0,items.length-1)} value={Math.max(0,pos)}
        disabled={items.length<2} onChange={e=>jump(+e.target.value)}/>
      <span>{pos+1} / {items.length}</span>
    </div>
  </>;
}

export function RunJournal({view,frames,interrupted,version}:{
  view?:Session;frames?:Progress[];interrupted:boolean;version:number
}){
  const dialog=useRef<HTMLDialogElement>(null);
  const [open,show]=useState(false);
  const [initial,setInitial]=useState<{index:number;run?:string}>();
  const [older,select]=useState<number>();
  const [stored,setStored]=useState<{id:string;lines:Line[]}|null>(null);
  const [error,warn]=useState("");
  const lines=useMemo(()=>view?auditLines(view.events,view):streamLines(frames??[]),[view,frames]);
  const options=useMemo(()=>view?versions(view,sessionStorage):[],[view]);
  const past=options.find(o=>o.version===older&&o.version!==version);
  const live=!!frames&&!interrupted;
  const preview=!view&&!frames;
  useEffect(()=>{
    if(!past||!view)return;
    let cancelled=false;
    warn("");setStored(null);
    api.events(past.id).then(page=>{
      if(!cancelled)setStored({id:past.id,lines:auditLines(checkedEvents(page,view.session_id,past.id,past.version))});
    }).catch(()=>{if(!cancelled)warn("无法读取该版本的完整日志，请检查服务或切回当前轮。");});
    return ()=>{cancelled=true;};
  },[past,view]);
  function launch(index?:number){setInitial(index===undefined?undefined:{index,run:view?.run_id});show(true);dialog.current?.showModal();}
  return <div className="journal">
    <Route lines={lines} current={lines.length-1} preview={preview} live={live} onPick={preview?undefined:launch}/>
    {!preview&&<button className="journal-open" onClick={()=>launch()}>
      <ListTree size={17}/>完整流程与日志<span>{lines.length} 条{view?"事件":"进度"}</span><ArrowRight size={15}/>
    </button>}
    <dialog className="journal-modal" ref={dialog} aria-label="完整流程与日志"
      onClose={()=>{show(false);select(undefined);}} onClick={e=>{if(e.target===dialog.current)dialog.current.close();}}>
      {open&&<div className="journal-wrap">
        <header><h2>完整流程与日志</h2>
          {view&&<span>{modes[view.strategy]} · {view.mode==="dsh"?"AI 多智能体":"离线规则"}</span>}
          {options.length>1?<select aria-label="日志版本" value={past?.version??version}
            onChange={e=>{setInitial(undefined);select(+e.target.value);}}>{options.map(o=><option key={o.id} value={o.version}>需求 V{o.version}{o.version===version?" · 当前":""}</option>)}</select>:
            <span>需求 V{version}</span>}
          <button aria-label="关闭流程日志" onClick={()=>dialog.current?.close()}><X size={19}/></button>
        </header>
        {past&&stored?.id!==past.id?<p>{error||"正在读取历史日志…"}</p>:
          <Inspector key={past?.id??view?.run_id??"stream"} lines={past?stored!.lines:lines} version={past?.version??version}
            initial={view?.run_id===initial?.run?initial?.index:undefined} live={live} id={past?.id??view?.run_id} view={past?undefined:view} interrupted={interrupted}/>}
      </div>}
    </dialog>
  </div>;
}
