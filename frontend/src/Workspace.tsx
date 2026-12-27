import { useEffect, useRef, useState, type ReactNode } from "react";
import { ArrowUp, BookOpen, ChevronRight, Code2, History, MessagesSquare, Plus, RefreshCw, Soup, Sparkles, Workflow, X, Users, ScanSearch, ChartNoAxesCombined, ShieldCheck } from "lucide-react";
import { groups, httpClient, roles, titles, type Role } from "./api";
import { appendEvents, buckets, context, firstBucket, verified, usageText, type Bucket, type Decision, type Detail, type Session, type Shop, type Strategy } from "./session";
import "./workspace.css";

const api = httpClient();
const examples = [
  ["朋友聚餐", "上海两人聚餐，甲喜欢本帮菜权重2和安静权重1，乙喜欢本帮菜，人均最多80元。"],
  ["偏好不同", "上海两人聚餐，甲喜欢火锅，乙不喜欢火锅，人均最多120元。"],
  ["过敏与忌口", "上海两人聚餐，甲花生过敏，乙不吃火锅，人均最多120元。"],
];
const names = { dynamic: "动态调度", fixed: "固定轮询" };
const statuses = { completed: "已完成", waiting: "等你补充", failed: "执行失败", cancelled: "已取消", running: "执行中" };
const icons = [Users, ScanSearch, ChartNoAxesCombined, ShieldCheck];
const colors = ["blue", "orange", "purple", "green"];
const label = (key: string) => titles[roles.indexOf(key as Role)] || ({user:"用户",scheduler:"调度器"} as Record<string,string>)[key] || key;
const price = (s?: Shop) => s?.avg_cost_cny == null ? "价格未知" : "¥" + s.avg_cost_cny + " / 人";
const score = (n:number) => Number(n.toFixed(2));
const failure = (e:unknown) => e instanceof TypeError ? "无法连接本地服务，请检查后端和代理。" : e instanceof Error ? e.message : "请求失败";
const saved = "hexi.local.session";
const recentKey = "hexi.local.recent";
type Recent = { id: string; title: string };
function recentSessions(): Recent[] {
  try { return JSON.parse(sessionStorage.getItem(recentKey) || "[]"); }
  catch { return []; }
}
const pageSize = 6;

function Dialog({title, close, children}: {title:string; close:()=>void; children:ReactNode}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => { ref.current?.showModal(); }, []);
  return <dialog className="local-dialog" ref={ref} onCancel={close} onClick={e=>{if(e.target===ref.current) close()}}>
    <div className="inside"><div className="heading"><h2>{title}</h2><button aria-label="关闭" onClick={close}><X/></button></div>
    {children}</div>
  </dialog>;
}

function Evidence({view, row, shop, close}: {view:Session; row:Decision; shop?:Shop; close:()=>void}) {
  const [detail,setDetail] = useState<Detail>();
  const [error,setError] = useState("");
  const sampled = view.insights?.candidates.some(s=>s.business_id===row.business_id);
  useEffect(()=>{
    if (!sampled) return;
    let active = true;
    api.evidence(view.run_id, row.business_id).then((d:Detail)=>{
      if(d.run_id!==view.run_id || d.business.business_id!==row.business_id || d.snapshot_id!==view.snapshot_id)
        throw Error("证据与门店或快照不一致");
      if(active) setDetail(d);
    }).catch(e=>{if(active) setError(failure(e))});
    return ()=>{active=false};
  }, [view.run_id, view.snapshot_id, row.business_id, sampled]);
  return <Dialog title={shop?.name || row.business_id} close={close}>
    <p>{shop?.cuisine} · {price(shop)} · 门店 {row.business_id}</p>
    <p>{row.reason}</p>
    {row.scores.map(s=><div className="member-line" key={s.member_id}>
      <strong>{s.member_id}</strong>　匹配 {score(s.lower)}–{score(s.upper)} 分　证据覆盖 {Math.round(s.coverage*100)}%
      <progress value={s.lower} max={100}/>
    </div>)}
    {row.scores.length>0 && <p>群体分取成员下界均值与最低值各一半。待核实分数只表示偏好匹配。</p>}
    <h3>评论依据</h3>
    {!sampled ? <p>该店在硬约束检查阶段已分流，未抽取评论。</p> : error ? <p role="alert">{error}</p> :
      !detail ? <p>正在回查原始快照…</p> : <>
        <p>已引用 {detail.reviews.filter(r=>r.cited).length} 条，共抽样 {detail.reviews.length} 条</p>
        {detail.reviews.map(r=><blockquote key={r.review_id}>{r.excerpt}<small>{r.cited?"评分引用":"抽样未引用"} · 评论 {r.review_id}</small></blockquote>)}
      </>}
    <details><summary>快照与引用编号</summary><pre>{JSON.stringify({snapshot:view.snapshot_id,run:view.run_id,
      constraints:row.constraints, evidence:row.evidence_refs,tasks:detail?.task_ids},null,2)}</pre></details>
  </Dialog>;
}

function Results({view}: {view:Session}) {
  const rec = verified(view);
  const [tab,setTab] = useState<Bucket>(()=>firstBucket(rec));
  const [page,setPage] = useState(0);
  const [selected,select] = useState<Decision>();
  if (!rec) return <div className="empty">{view.status==="waiting"?"补充信息后再检索餐厅。":"暂无通过核验的结果。"}</div>;
  const shops = new Map([...(view.insights?.candidates ?? []), ...(view.insights?.filtered ?? [])].map(s=>[s.business_id,s]));
  const rows = rec[tab], pages = Math.ceil(rows.length/pageSize);
  return <>
    {view.request.preference_conflicts.length>0 && <div className="diff"><strong>偏好冲突</strong><p>{view.request.preference_conflicts.join("；")}</p>
      {rec.ranking[0] && <p>首选取舍 · {rec.ranking[0].scores.map(s=>s.member_id+" "+score(s.lower)+" 分").join("，")}</p>}</div>}
    {!rec.ranking.length && !!rec.pending.length && <div className="diff">暂无正式推荐。请逐店核实下列事项，待核实餐厅尚未确认符合全部要求。</div>}
    <div className="tabs">{buckets.map((key,i)=><button key={key} className={tab===key?"active":""}
      onClick={()=>{setTab(key);setPage(0)}}>{groups[i]}<span>{rec[key].length}</span></button>)}</div>
    {rows.slice(page*pageSize,(page+1)*pageSize).map((d,i)=>{
      const shop=shops.get(d.business_id);
      return <button key={d.business_id} className="card" onClick={()=>select(d)}>
        <span className="place">{String(page*pageSize+i+1).padStart(2,"0")}</span>
        <div className="info"><div className="row"><h3>{shop?.name || d.business_id}</h3>
          {d.group_score!=null && <div className="score">{score(d.group_score)}<label>偏好分</label></div>}</div>
          <div className="meta">{shop?.cuisine}<em/>{price(shop)}<em/>#{d.business_id}</div>
          <p className={tab==="ranking"?"clip":""}>{d.reason}</p>
          <div className="detail"><BookOpen/>查看依据<ChevronRight/></div>
        </div></button>;
    })}
    {!rows.length && <div className="empty">本组暂无餐厅</div>}
    {pages>1 && <div className="pager"><button className="faint" disabled={!page} onClick={()=>setPage(page-1)}>上一页</button>
      <label>第 <input aria-label="结果页码" key={page} type="number" defaultValue={page+1} min={1} max={pages}
        onKeyDown={e=>{if(e.key==="Enter" && e.currentTarget.validity.valid && e.currentTarget.value) setPage(+e.currentTarget.value-1)}}/> / {pages} 页</label>
      <button className="faint" disabled={page+1>=pages} onClick={()=>setPage(page+1)}>下一页</button></div>}
    {selected && <Evidence view={view} row={selected} shop={shops.get(selected.business_id)} close={()=>select(undefined)}/>}
  </>;
}

function Log({view}: {view:Session}) {
  const [trace,toggle]=useState(false);
  const q=view.request, rec=verified(view);
  const lines=[
    q.members.map(m=>m.member_id+" · "+[...Object.entries(m.preferences).filter(([,w])=>w>0).map(([p,w])=>p+" ×"+w),
      ...m.dislikes.map(d=>"不喜欢"+d), ...m.restrictions].join("、").trim().replace(/^$/, "无个人偏好")).join("；") || "尚需确认成员",
    "抽样 "+(view.insights?.candidates.length??0)+" 家，收集 "+(view.insights?.evidence.length??0)+" 条证据引用。",
    rec ? "正式推荐 "+rec.ranking.length+" 家，待核实 "+rec.pending.length+" 家，淘汰 "+rec.rejected.length+" 家。" : "暂无已核验的推荐。",
    view.verification?.verdict==="PASS"?"已通过独立核验。":"核验未通过。",
  ];
  return <>
    <div className="user">{q.original_text}</div>
    <div className="runline"><span>需求 V{view.request_version} · {view.completed_tasks.length} 个任务</span><i/>
      <button onClick={()=>toggle(!trace)}><Workflow/>{trace?"对话视图":"执行轨迹"}</button></div>
    {view.usage && <details className="usage">
      <summary>本轮执行 {view.usage.attempts.length} 次 · 角色累计 {view.usage.elapsed_ms} ms</summary>
      <p>{usageText(view.usage)}</p>
      <small>本地模式不调用外部模型。单独运行不计入本轮。</small>
      {view.usage.attempts.map(a=><div key={a.task_id + "/" + a.attempt}>
        <b>{label(a.role)} · 第 {a.attempt} 次尝试</b>　{a.elapsed_ms} ms
        <p>{usageText(a)}</p>
      </div>)}
    </details>}
    {view.reuse && <div className="diff">沿用 {view.reuse.reused_ids.length} 家分析 · 重新分析 {view.reuse.analyzed_ids.length} 家</div>}
    {trace ? <div className="timeline">
      <small>运行 {view.run_id} · 失效任务 {view.invalidated_tasks.length}</small>
      {view.events.map(e=><p key={e.event_id}><b>{e.seq} · {label(e.sender)} → {label(e.recipient)}</b>
        <br/>{e.trigger} · {e.action} · {e.status} · {e.disposition}<br/><small>{e.task_id}</small></p>)}
    </div> : view.events.map(e=>{
      const i=roles.indexOf(e.sender as Role), Icon=icons[i];
      if (i<0 || !e.result_ref || e.trigger==="single_agent") return null;
      return <article className={"event "+colors[i]} key={e.event_id}><div className="avatar"><Icon/></div>
        <div><strong>{titles[i]}</strong><small>Agent 0{i+1}</small>
          <p>{e.disposition==="rejected"?"未通过，退回 "+label(e.action):view.invalidated_tasks.includes(e.task_id)?"该次结果已撤回。":lines[i]}</p></div>
      </article>;
    })}
    {view.repair_history.map((report,i)=><details key={i}><summary>第 {i+1} 次纠错 · {report.issues.length} 项</summary>
      {report.issues.map((issue,j)=><p key={j}>{issue.business_id} · {issue.field} · {issue.action}</p>)}</details>)}
    {q.pending_questions.map(question=><div className="diff" key={question}><b>请补充</b>　{question}</div>)}
    {view.status==="failed" && <p role="alert">执行失败 · {view.stop_reason}</p>}
  </>;
}

export function Workspace() {
  const [view,setView]=useState<Session>();
  const [strategy,setStrategy]=useState<Strategy>("dynamic");
  const [text,write]=useState("");
  const [error,warn]=useState("");
  const [busy,setBusy]=useState(false);
  const [panel,open]=useState(false);
  const [history,showHistory]=useState(false);
  const [recent,setRecent]=useState(recentSessions);
  const [output,show]=useState("");
  const ticket=useRef(0);

  async function load(task:()=>Promise<Session>, clear=false) {
    const id=++ticket.current;
    setBusy(true);warn("");
    try {
      const next=await task();
      if(id!==ticket.current) return;
      if(next.mode!=="local" || next.snapshot_id!=="dianping-cn-v1") throw Error("收到非本地快照会话，已停止展示。");
      setView(next);setStrategy(next.strategy);
      sessionStorage.setItem(saved,next.session_id);
      const entry = {
        id: next.session_id,
        title: [next.request.city || "待确认城市", next.request.members.length + " 人",
          names[next.strategy], "V"+next.request_version, statuses[next.status]].join(" · "),
      };
      const updated = [entry, ...recent.filter(r=>r.id!==entry.id)].slice(0,10);
      setRecent(updated);
      sessionStorage.setItem(recentKey, JSON.stringify(updated));
      if(clear) write("");
    } catch(e) {
      if(id!==ticket.current) return;
      if ((e as {status?:number}).status===409 && view) {
        await load(()=>api.session(view.session_id));
        warn(prev=>prev || "已加载最新会话，请核对后重新发送。");
      } else warn(failure(e));
    } finally { if(id===ticket.current) setBusy(false); }
  }

  useEffect(()=>{
    const last=sessionStorage.getItem(saved);
    if(last) void load(()=>api.session(last));
    return ()=>{ticket.current++};
  },[]);
  function reset(){
    ticket.current++;sessionStorage.removeItem(saved);setView(undefined);write("");warn("");setBusy(false);open(false);
  }
  async function probe(role:Role){
    if(!view) return;
    const id=++ticket.current;
    setBusy(true);show("正在单独执行…");
    try{
      const result=await api.agent(role,{context:context(view)});
      if(id!==ticket.current) return;
      const summary = JSON.stringify({role, success:result.success, errors:result.errors, data:result.data},null,2);
      show(summary.slice(0,8000)
        +(summary.length>8000?"\n… 输出较长，仅显示前 8000 字符":""));
      const page=await api.events(view.run_id,view.events.at(-1)?.seq??0);
      if(id===ticket.current) setView(appendEvents(view,page));
    }catch(e){
      if(id!==ticket.current) return;
      if ((e as {status?:number}).status===409) {
        open(false);
        await load(()=>api.session(view.session_id));
        warn(prev=>prev || "版本已变更，请核对最新会话后重试。");
      } else show(failure(e));
    }
    finally{if(id===ticket.current) setBusy(false)}
  }
  const q=view?.request;
  return <>
    <header><div className="wrap nav">
      <div className="brand"><b><Soup/></b>合席</div><span className="sub">多人聚餐助手</span>
      <a className="link" href="?demo">模拟演示</a>
      {recent.length>0 && <button className="local-history" aria-label="最近会话" disabled={busy}
        onClick={()=>showHistory(true)}><History/><span>最近会话</span></button>}
      <button className="primary" onClick={reset}><Plus/>新建聚餐</button>
    </div></header>
    <main className="wrap local">
      <section className="hero"><div className="over"><span/>本地快照 <em>/</em> {names[strategy]}</div>
        <h1>{q?.city || "朋友聚餐"}<span> · </span>{q?.members.length ? q.members.length+" 人同行":"一起选餐厅"}</h1>
        {q ? <div className="chips">{[
          q.target_avg_cost_cny && "期望 ¥"+q.target_avg_cost_cny,
          q.max_avg_cost_cny && "上限 ¥"+q.max_avg_cost_cny,
          ...q.required_cuisines, "人均历史价格"
        ].filter(Boolean).map(s=><span key={s}>{s}</span>)}</div> :
        <p>支持上海、北京、成都 · 2003–2012 年大众点评历史数据</p>}
        <img src="/scene.svg" alt=""/>
      </section>
      <div className="grid"><section className="panel left">
        <div className="heading"><h2><MessagesSquare/>协作对话</h2>
          {view && <button className="faint" disabled={busy} onClick={()=>{show("");open(true)}}><Code2/>单独运行</button>}
        </div>
        <div className="chat" aria-live="polite">
          {view ? <Log key={view.run_id} view={view}/> : <>
            <h3>这次想怎么吃？</h3><p>告诉我城市、人数、预算和每个人的偏好。可以先选一个例子，再修改或发送。</p>
            <div className="roles">{(["dynamic","fixed"] as const).map(s=><button key={s} disabled={busy}
              className={strategy===s?"primary":""} onClick={()=>setStrategy(s)}>{names[s]}</button>)}</div>
            {examples.map(([name,msg])=><button className="sample" disabled={busy} key={name} onClick={()=>write(msg)}>
              <div><strong>{name}</strong><p>{msg}</p></div><ChevronRight/></button>)}
          </>}
        </div>
        <div className="send">
          {busy && <p role="status">正在处理本地请求…</p>}
          {error && <p role="alert">{error}</p>}
          {(view || error) && <button className="refresh" disabled={busy} onClick={()=>{
            const key=view?.session_id || sessionStorage.getItem(saved);
            if(key) void load(()=>api.session(key)); else warn("");
          }}><RefreshCw/>{view || sessionStorage.getItem(saved)?"刷新会话":"重新编辑"}</button>}
          <form onSubmit={e=>{e.preventDefault();const msg=text.trim();
            if(!busy && msg) void load(()=>view ? api.update(view.session_id,msg,view.request_version) : api.create(msg,strategy),true)}}>
            <input aria-label="聚餐需求" disabled={busy} value={text} onChange={e=>write(e.target.value)}
              placeholder={view?"补充需求，如「人均上限调整到120元」":"输入聚餐需求，或选择上方例子"}/>
            <button className="primary" aria-label="发送" disabled={busy || !text.trim()}><ArrowUp/></button>
          </form>
        </div>
      </section>
      <section className="right"><div className="heading"><h2><Sparkles/>推荐结果</h2>
        <span className="status">{busy?"处理中":view?statuses[view.status]:"等待需求"}</span></div>
        {busy ? <div className="empty">正在读取快照与核验结果…</div> : view ? <Results key={view.run_id} view={view}/> :
         <div className="panel intro"><History/><h3>从一条聚餐需求开始</h3>
           <p>四个角色会依次解析需求、检索餐厅、计算成员匹配度并核验证据。这里将展示正式推荐、待核实和已排除的餐厅。</p></div>}
        <footer>历史快照仅供课程研究 · 价格与营业信息需另行确认</footer>
      </section></div>
    </main>
    {history && <Dialog title="最近会话" close={()=>showHistory(false)}>
      <p>保留当前标签页最近 10 次聚餐，打开时读取最新版本。</p>
      {recent.map(r=><button className="recent" key={r.id} onClick={()=>{
        showHistory(false);
        void load(()=>api.session(r.id),true);
      }}><span>{r.title}<small>会话 {r.id.slice(0,8)}</small></span><ChevronRight/></button>)}
    </Dialog>}
    {panel && <Dialog title="单独运行角色" close={()=>open(false)}>
      <p>使用当前版本的输入。执行记录会追加到轨迹，群聊结果保持不变。</p>
      <div className="roles">{roles.map((role,i)=><button key={role} disabled={busy} className="faint" onClick={()=>probe(role)}>{titles[i]}</button>)}</div>
      {output && <pre>{output}</pre>}
    </Dialog>}
  </>;
}
