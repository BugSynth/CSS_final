import { memo, useCallback, useEffect, useId, useMemo, useRef, useState, type FormEvent, type ReactNode } from "react";
import { ShortlistPanel } from "./ShortlistPanel";
import { availablePicks, limit, restorePicks } from "./shortlist";
import { LocationCompare } from "./LocationCompare";
import { Map as MapIcon, Settings, ArrowUp, BookOpen, Cake, Flame, Heart, House, ChevronRight, Code2, History, MessagesSquare, Plus, RefreshCw, Soup, Sparkles, Workflow, X, CircleCheck, CircleHelp, ListChecks, MapPin, Wallet, Users, ScanSearch, ChartNoAxesCombined, ShieldCheck } from "lucide-react";
import { versions } from "./trace";
import { Collaboration } from "./Collaboration";
import { groups, runFailure, httpClient, roles, titles, type Role, type Progress } from "./client";
import { probeSummary, skillText, clarificationOptions, tradeoffNote, appendEvents, compareTop, costNote, diningChoices, sceneAdvice, matchFacts, matchTier, scoreSummary, buckets, context, dishSummary, exclusionExamples, firstBucket, verified, usageText, type Bucket, type Decision, type Detail, type Session, type Shop, type Strategy } from "./session";
import "./workspace.css";

const api = httpClient();
type Mode = "local"|"dsh";
const preferenceKey = "hexi.mode";
function preferredMode(): Mode|undefined {
  const value=new URLSearchParams(location.search).get("mode");
  if(value==="deepseek" || value==="dsh") return "dsh";
  if(value==="local") return "local";
  const saved=sessionStorage.getItem(preferenceKey);
  return saved==="local" || saved==="dsh" ? saved : undefined;
}
const examples = [
  ["朋友聚餐", "上海两人聚餐，甲喜欢本帮菜权重2和安静权重1，乙喜欢本帮菜，人均最多80元。", Users],
  ["同事午餐", "我们三个人在成都吃午饭，小林想吃川菜，小周喜欢性价比高，小陈喜欢服务好，每人最多60元。", Wallet],
  ["周末约会", "北京两个人约会，想吃西餐，喜欢环境好和安静，人均不超过180元。", Heart],
  ["一家三口", "成都三人家庭聚餐，小林爱吃川菜，小陈喜欢环境好，小周喜欢服务好，人均最多100元。", House],
  ["下班聚一聚", "北京四个人下班聚餐，大家都想吃烧烤，总预算400元，四人平摊。", Flame],
  ["过敏与忌口", "上海两人聚餐，甲花生过敏，乙不吃火锅，人均最多120元。", ShieldCheck],
  ["生日聚餐", "上海四个人过生日，大家想吃粤菜，喜欢环境好和服务好，人均最多160元。", Cake],
  ["老友叙旧", "北京两人聚餐，小李喜欢安静，小张喜欢味道好，期望人均80元，最高120元。", MessagesSquare],
  ["旅行尝鲜", "我们两个人来成都旅游，都想吃火锅，喜欢性价比高，人均最多100元。", Soup],
] as const;
const samplePageSize = 3;
const samplePages = Math.ceil(examples.length / samplePageSize);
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
const bucketIcons = {ranking: CircleCheck, pending: CircleHelp};

function Dialog({title, close, children}: {title:string; close:()=>void; children:ReactNode}) {
  const ref = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  useEffect(() => { ref.current?.showModal(); }, []);
  return <dialog className="local-dialog" ref={ref} aria-labelledby={titleId} onCancel={close} onClick={e=>{if(e.target===ref.current) close()}}>
    <div className="inside"><div className="heading"><h2 id={titleId}>{title}</h2><button aria-label="关闭" onClick={close}><X/></button></div>
    {children}</div>
  </dialog>;
}

function ModelSettings({ready, update, close}:{ready?:boolean; update:(value:boolean)=>void; close:()=>void}) {
  const input=useRef<HTMLInputElement>(null);
  const [saving,setSaving]=useState(false);
  const [message,setMessage]=useState("");
  async function configure(action:"temporary"|"local"|"disable") {
    setSaving(true);
    setMessage("");
    const body=action==="temporary" ? input.current?.value.trim() : undefined;
    if(input.current) input.current.value="";
    try {
      const response=await fetch("/api/settings/deepseek?action="+action,{
        method:"POST", cache:"no-store", redirect:"error", headers:{"X-Hexi-Settings":"1"}, body
      });
      const result=await response.json();
      if(!response.ok || typeof result.enabled!=="boolean") {
        const problems:Record<string,string>={
          model_busy:"仍有 DeepSeek 任务在运行，请等待完成后再修改设置。",
          local_only:"请使用本机工作台地址打开设置。",
          missing_runtime:"缺少 DeepSeek 运行组件，请先安装项目依赖。",
          missing_key:"未找到本机密钥，请在上方输入。",
          invalid_key:"密钥格式有误，请重新输入完整的 API Key。"
        };
        setMessage(problems[result.detail] || "设置失败，请检查本机服务。");
        return;
      }
      update(result.enabled);
      setMessage(action==="disable" ? "已停用并清除临时密钥。" :
        (action==="local"?"已使用本机配置。":"已保存临时密钥。")+"新聚餐可选择 DeepSeek 模式。");
    } catch {
      setMessage("无法确认设置结果，请刷新工作台检查。");
    } finally { setSaving(false); }
  }
  return <Dialog title="模型设置" close={close}>
    <form className="model-settings" onSubmit={e=>{e.preventDefault();void configure("temporary");}}>
      <strong>DeepSeek Flash · {ready===undefined?"检查中":ready?"已启用":"已停用"}</strong>
      <p>临时密钥仅在本机服务运行期间有效，所有连接此服务的页面共用。重启后清除，不改写 .env。</p>
      <label>DeepSeek API Key
        <input type="password" autoComplete="off" ref={input} required disabled={saving}
          placeholder="输入新密钥，已配置的密钥不会回显"/>
      </label>
      <p>保存时不验证余额或连通性。选择 DeepSeek 并发送需求后按量计费。</p>
      <div>
        <button className="primary" disabled={saving}>保存并启用</button>
        <button type="button" className="faint" disabled={saving} onClick={()=>configure("local")}>使用本机配置</button>
        <button type="button" className="faint" disabled={saving||!ready} onClick={()=>configure("disable")}>停用并清除临时密钥</button>
      </div>
      <p role="status">{saving?"保存中…":message}</p>
    </form>
  </Dialog>;
}

function ScorePanel({row,detail=false}:{row:Decision;detail?:boolean}) {
  const scores=scoreSummary(row);
  if(!scores) return null;
  const metrics=[["偏好分",scores.primary],["质量分",scores.quality],["综合分",scores.combined]] as const;
  const strip=<span className="dining-scores">
    {metrics.map(([label,value])=><span className="dining-metric" key={label}>
      <span>{label}</span><b>{value==null?"—":score(value)}</b>
      <span className="dining-track" aria-hidden="true">{value!=null&&<i style={{width:value+"%"}}/>}</span>
    </span>)}
  </span>;
  if(!detail) return <>{strip}{scores.fallback&&<span className="score-caption">质量项均已计入偏好，沿用原排序</span>}</>;
  return <section className="score-detail">
    <h3>评分依据</h3>{strip}
    {scores.fallback?<p>口味、服务和环境均已纳入偏好。质量分不再单算，综合分沿用偏好分，同分沿用原排序。</p>:<>
      <p>{scores.primary==null?"未设置个人偏好，仅展示质量分。":
        "综合分 = 偏好分 × 60% + 质量分 × 40%。按未舍入数值计算，优先满足偏好，同等条件下才比较综合分。正式推荐综合分再相同时优先人均较低的店。"}</p>
      <strong>质量分 · 同城百分位</strong>
      {scores.fields.map(f=><div key={f.name} className="quality-line"><span>{f.name}</span>
        <span>权重 {score(f.weight*100)}%</span><b>{f.value==null?"缺数据":score(f.value)}</b></div>)}
      {!!scores.excluded.length&&<p>已从质量分剔除{scores.excluded.join("、")}，避免重复计算。安静也归入环境。</p>}
      {!!scores.missing.length&&<p>{scores.missing.join("、")}缺少数据，按下界 0 计入，其他项权重不变。</p>}
    </>}
  </section>;
}

function RecommendationFacts({view,row,shop}:{view:Session;row:Decision;shop?:Shop}) {
  const facts=matchFacts(view,row);
  const allergy=row.allergy;
  const metrics=scoreSummary(row)?.fields.filter(f=>f.value!=null).sort((a,b)=>b.value!-a.value!);
  const strongest=metrics?.[0];
  const hits=allergy?.alerts.flatMap(a=>[...a.explicit,...a.possible])??[];
  const mentioned=Object.keys(allergy?.ingredient_mentions??{});
  return <span className="recommend-facts">
    <span className="budget-line">{costNote(view,shop)}</span>
    {facts.map((f,i)=><span key={i} data-state={f.state}>
      <b>{f.state==="PASS"?(f.divided?"多数支持":"符合"):f.state==="FAIL"?(f.divided?"多数不符":"不符"):"待确认"}</b>
      {f.who} · {f.label}{f.source && <small> · {f.source}</small>}
    </span>)}
    {strongest && <span className="quality-tip">{strongest.name}在同城第 {score(strongest.value!)} 百分位</span>}
    {allergy && <span className="allergen-line">
      {allergy.review_count?"评论提取":"推荐菜"} · {allergy.dish_count} 道
      {hits.length>0?"，需核对 "+Array.from(new Set(hits)).join("、"):
        allergy.dish_count?"，菜名未命中，配料仍未知":"，缺少菜名依据"}
      {!!mentioned.length && "。评论另提及 "+mentioned.join("、")}
      {"。请核实 "+Array.from(new Set(allergy.alerts.map(a=>a.allergen||"过敏原"))).join("、")+" 及交叉接触。"}
    </span>}
    {!facts.length && !allergy && !strongest && <span>{row.reason}</span>}
  </span>;
}

async function loadDetail(run:string,snapshot:string,id:string,cache:Map<string,Detail>,signal:AbortSignal):Promise<Detail> {
  const cached=cache.get(id);
  if(cached) return cached;
  const data:Detail=await api.evidence(run,id,signal);
  signal.throwIfAborted();
  if(data.run_id!==run || data.business.business_id!==id || data.snapshot_id!==snapshot)
    throw Error("证据与门店或快照不一致");
  if(cache.size>=24) cache.delete(cache.keys().next().value!);
  cache.set(id,data);
  return data;
}

function Evidence({view, row, shop, sampled, cache, close, useOrigin}: {
  useOrigin?:(id:string)=>void;
  view: Session; row: Decision; shop?: Shop; sampled: boolean; cache: Map<string, Detail>; close: () => void;
}) {
  const [detail, setDetail] = useState(() => cache.get(row.business_id));
  const [error, setError] = useState("");
  const [expanded, expand] = useState(false);
  const info=row.allergy;
  const names=Object.entries(info?.review_dishes??{});
  const terms=Object.entries(info?.ingredient_mentions??{});
  const support=new Set([...names,...terms].flatMap(([,ids])=>ids));
  const used=(r:Detail["reviews"][number])=>r.cited||support.has(r.review_id);
  const cited = detail?.reviews.filter(used) ?? [];
  const [selectedSource,focusSource]=useState<string>();
  const entries=[...terms,...names];
  const selectedIds=entries.find(([name])=>name===selectedSource)?.[1];
  const remaining = (detail?.reviews.length ?? 0) - cited.length;
  const {run_id, snapshot_id} = view;
  const {business_id} = row;

  useEffect(() => {
    if (!sampled || cache.has(business_id)) return;
    const request = new AbortController();
    loadDetail(run_id,snapshot_id,business_id,cache,request.signal).then(data=>{
      if(!request.signal.aborted) setDetail(data);
    }).catch(e => { if (!request.signal.aborted) setError(failure(e)); });
    return () => request.abort();
  }, [run_id, snapshot_id, business_id, sampled, cache]);

  function review(r: Detail["reviews"][number]) {
    const labels=[r.cited?"评分引用":"",support.has(r.review_id)?"菜品线索":""].filter(Boolean);
    for(const [aspect,signal] of Object.entries(r.signals??{})) {
      const direction={positive:"正向",negative:"反例",mixed:"正反并存",limited:"有条件或跨店，未计票"}[signal];
      labels.push(aspect+" · "+direction);
    }
    return <blockquote key={r.review_id}>{r.excerpt}<small>{labels.join(" · ")||"抽样未引用"} · 评论 {r.review_id}</small></blockquote>;
  }

  return <Dialog title={shop?.name || row.business_id} close={close}>
    <div className="evidence-meta">{shop?.cuisine && <span>{shop.cuisine}</span>}
      <span><Wallet/>{price(shop)}</span>
      {shop?.distance_m!=null && <span>距起点直线约 {Math.round(shop.distance_m)} 米，非路线里程</span>}</div>
    <div className="shop-location">
      {detail?.address && <span>{detail.address}</span>}
      {detail?.latitude!=null && detail.longitude!=null && <details className="shop-map">
        <summary><MapPin size={15}/>查看位置<ChevronRight size={15}/></summary>
        <div>
          <span>东经 {detail.longitude}° · 北纬 {detail.latitude}°</span>
          <a target="_blank" rel="noopener noreferrer"
            href={`https://uri.amap.com/marker?position=${detail.longitude},${detail.latitude}&name=${encodeURIComponent(detail.business.name)}&callnative=0`}>
            在高德地图打开 ↗
          </a>
          <small>坐标系未标明，定位可能偏移，请核对地址。</small>
          {useOrigin && <button className="faint" onClick={()=>useOrigin(business_id)}>设为起点，填写直线距离筛选</button>}
        </div>
      </details>}
    </div>
    {sampled && <p>{costNote(view,shop)}。</p>}
    {!!detail?.dish_highlights?.length && <section className="dish-highlights">
      <h3>{detail.dish_highlights[0].source==="reviews"?"抽样评论多次提到的菜":"推荐菜"}</h3>
      <div>{detail.dish_highlights.map(d=><span key={d.name}>{d.name} · {d.count}{d.source==="reviews"?" 条评论":" 次"}</span>)}</div>
      {row.allergy && <small>菜名无法确认配料，不能据此判断过敏风险。</small>}
    </section>}
    <ScorePanel row={row} detail/>
    {row.scores.length>0 && view.insights?.review_features?.some(f=>f.business_id===row.business_id && f.positive!=null) && <section>
      <h3>偏好与分歧</h3>
      <RecommendationFacts view={view} row={row} shop={shop}/>
      <p>正负指对该方面的评价。每条去重评论每项只计一次，混合评价单列。跨店比较和有条件的安静描述不参与表决。</p>
      <p>至少 2 条直接评价才判断方向。少于 5 条须一致，达到 5 条后同向占比至少 80%。样本只反映历史记录。</p>
    </section>}
    <p className="decision-reason">{row.reason}</p>
    {row.allergy && <p>{dishSummary(row.allergy)}</p>}
    {!!info?.review_count && entries.length>0 && <section className="dish-clues">
      <h3>评论线索 · {info.review_count} 条去重样本</h3>
      <p>数字为提及该词的评论数。点击可查看对应的评论摘录。</p>
      {!!terms.length&&<strong>仅提到过敏原，未计入菜品数</strong>}
      {([terms,names]).map((group,i)=>group.length>0&&<div key={i}>
        {group.map(([name,ids])=>{
          const label=i===0?"单独提及":info.alerts.some(a=>a.explicit.includes(name))?"明确命中":
            info.alerts.some(a=>a.possible.includes(name))?"可能命中":"";
          return <button key={name} data-risk={!!label} aria-pressed={selectedSource===name}
            onClick={()=>focusSource(selectedSource===name?undefined:name)}>
            {name} · {ids.length} 条{label?" · "+label:""}</button>;
        })}
      </div>)}
      {selectedIds&&<aside>
        <b>{selectedSource} · 评论编号 {selectedIds.join("、")}</b>
        {detail?.reviews.filter(r=>selectedIds.includes(r.review_id)).map(review)}
        {error&&<p role="alert">{error}</p>}
      </aside>}
    </section>}
    {row.scores.length > 0 && <section className="member-scores">
      <h3>成员匹配度</h3>
      {tradeoffNote(row) && <p>{tradeoffNote(row)}</p>}
      {row.scores.map(s => <div className="member-line" key={s.member_id}>
        <strong>{s.member_id}</strong><span>{score(s.lower)}–{score(s.upper)} 分</span>
        <progress aria-label={s.member_id + " 的匹配分下界"} value={s.lower} max={100}/>
        <small>证据覆盖 {Math.round(s.coverage * 100)}%</small>
      </div>)}
      <p>群体分取成员下界均值与最低值各一半。待核实分数只表示偏好匹配。</p>
    </section>}
    <h3>评论依据</h3>
    {!sampled ? <p>该店在硬约束检查阶段已分流，未抽取评论。</p> : error ? <p role="alert">{error}</p> :
      !detail ? <p role="status">正在查询门店信息…</p> : <>
        <p>已引用 {cited.length} 条，共抽样 {detail.reviews.length} 条</p>
        {cited.some(r=>Object.keys(r.signals??{}).length>0) &&
          <small>方向按整条评论识别，摘录可能省略部分内容。存在反例时，单条好评不能代表共识。</small>}
        {cited.map(review)}
        {remaining > 0 && <details onToggle={e => expand(e.currentTarget.open)}>
          <summary>查看未引用的抽样评论（{remaining}）</summary>
          {expanded && detail.reviews.filter(r => !used(r)).map(review)}
        </details>}
      </>}
    <details><summary>快照与引用编号</summary><pre>{JSON.stringify({snapshot: snapshot_id, run: run_id, business_id,
      constraints: row.constraints, evidence: row.evidence_refs, dishes: row.allergy?.source_ref,
      cited_reviews: detail && cited.map(r=>r.evidence_id), tasks: detail?.task_ids}, null, 2)}</pre></details>
  </Dialog>;
}

const Results = memo(function Results({view,originDraft}: {view:Session;originDraft:(id:string)=>void}) {
  const rec = verified(view);
  const [tab,setTab] = useState<Bucket>(()=>firstBucket(rec));
  const [page,setPage] = useState(0);
  const [includeTradeoffs,showTradeoffs] = useState(false);
  const [selected,select] = useState<Decision>();
  const cache = useRef(new Map<string, Detail>());
  const [locations,compare]=useState<string[]>();
  const [showPicks,openPicks]=useState(false);
  const available=useMemo(()=>availablePicks(view),[view]);
  const storageKey="hexi.picks."+view.session_id;
  const [picks,setPicks]=useState<string[]>(()=>{
    try {return restorePicks(sessionStorage.getItem(storageKey),available);}
    catch {return [];}
  });
  useEffect(()=>{
    if(!rec) return;
    try {sessionStorage.setItem(storageKey,JSON.stringify(picks));}
    catch { /* Keep the active selection in memory when storage is unavailable. */ }
  },[picks,rec,storageKey]);
  function togglePick(id:string) {
    const next=picks.includes(id)?picks.filter(item=>item!==id):[...picks,id];
    if(next.length>limit) return;
    setPicks(next);
    if(!next.length) openPicks(false);
  }
  const locate=useCallback((id:string,signal:AbortSignal)=>
    loadDetail(view.run_id,view.snapshot_id,id,cache.current,signal),[view.run_id,view.snapshot_id]);
  const candidates = view.insights?.candidates;
  const filtered = view.insights?.filtered;
  const shops = useMemo(() => {
    const index = new Map<string, {shop: Shop; sampled: boolean}>();
    for (const shop of candidates ?? []) index.set(shop.business_id, {shop, sampled: true});
    for (const shop of filtered ?? []) {
      if (!index.has(shop.business_id)) index.set(shop.business_id, {shop, sampled: false});
    }
    return index;
  }, [candidates, filtered]);
  const exclusions = useMemo(()=>exclusionExamples(rec?.rejected ?? []),[rec]);
  if (!rec) return <div className="empty">{view.status==="waiting"?"补充信息后再检索餐厅。":"暂无通过核验的结果。"}</div>;
  const preferred = rec.ranking.filter(d=>matchTier(d)!=="tradeoff");
  const full = preferred.filter(d=>matchTier(d)==="full").length;
  const others = rec.ranking.length-preferred.length;
  const allergy = rec.pending.find(d=>d.allergy)?.allergy;
  const rows = tab==="ranking" && preferred.length && !includeTradeoffs ? preferred : rec[tab];
  const pages = Math.ceil(rows.length/pageSize);
  const choices = tab==="ranking" && !page ? diningChoices(view) : [];
  const scene = sceneAdvice(view);
  const visible=rows.slice(page*pageSize,(page+1)*pageSize);
  const locatedIds=visible.filter(row=>shops.get(row.business_id)?.sampled).map(row=>row.business_id);
  const comparison = tab==="ranking" && !page && preferred.length>=2 ?
    compareTop(view,preferred,shops.get(preferred[0].business_id)?.shop,shops.get(preferred[1].business_id)?.shop) : "";
  return <>
    {view.request.max_distance_m!=null && <p className="ranking-note">
      按同源起点筛选 · 直线距离上限 {view.request.max_distance_m} 米。实际路程与耗时需另行确认。
    </p>}
    {view.request.preference_conflicts.length>0 && <div className="diff"><strong>偏好冲突</strong><p>{view.request.preference_conflicts.join("；")}</p>
      {rec.ranking[0] && <p>首选取舍 · {rec.ranking[0].scores.map(s=>s.member_id+" "+score(s.lower)+" 分").join("，")}</p>}</div>}
    {!rec.ranking.length && !!rec.pending.length && (allergy ? <aside className="check-first">
      <strong>有 {rec.pending.length} 家待核实，尚不能确认过敏要求</strong>
      <p>以下门店仅供联系核实。菜名和评论不能确认配料，分数也不反映过敏风险。</p>
      <p>可询问商家：“有人对{Array.from(new Set(allergy.alerts.map(a=>a.allergen||"相关食材"))).join("、")}过敏，菜品、酱料或用油里是否含有？备餐时是否会共用锅具或厨具？”</p>
    </aside> : <div className="diff">暂无正式推荐。请逐店核实下列事项，待核实餐厅尚未确认符合全部要求。</div>)}
    {!rec.ranking.length && !rec.pending.length ? <div className="diff">暂时没有符合条件的餐厅。可以调整预算或菜系后再试。</div> : <>
    <div className="tabs" role="group" aria-label="结果分类">{buckets.map((key, i) => {
      const Icon = bucketIcons[key];
      return <button key={key} data-bucket={key} className={tab === key ? "active" : ""} aria-pressed={tab === key}
        onClick={() => { setTab(key); setPage(0); }}>
        <Icon/><span className="tab-label">{key==="ranking" && !preferred.length && others ? "需取舍" : groups[i]}</span><span className="count">{key==="ranking" && preferred.length && !includeTradeoffs ? preferred.length : rec[key].length}</span>
      </button>;
    })}</div>
    {tab==="ranking" && rec.ranking.length>0 && <div className="choice-summary">
      <strong>{full ? full+" 家各项偏好均有依据" : preferred.length ? "符合硬性条件" : "暂未找到能兼顾每个人的餐厅"}</strong>
      {preferred.length>full && preferred.some(d=>matchTier(d)==="partial") && <span>{full>0?"另有 ":""}{preferred.length-full} 家部分匹配</span>}
      {!!others && !!preferred.length && <button className="faint" aria-pressed={includeTradeoffs}
        onClick={()=>{showTradeoffs(!includeTradeoffs);setPage(0);}}>
        {includeTradeoffs?"收起需取舍的餐厅":"查看另 "+others+" 家需取舍的餐厅"}</button>}
    </div>}
    {choices.length>0 && <section className="choice-guide" aria-label="选店对比">
      {choices.length>1 && <div className="choice-grid">{choices.map(({row,shop,title,note})=>{
        const facts=matchFacts(view,row);
        const unknown=facts.filter(f=>f.state==="UNKNOWN").map(f=>f.who+" · "+f.label);
        const divided=facts.filter(f=>f.divided).map(f=>f.label);
        return <button type="button" key={row.business_id} onClick={()=>select(row)}>
          <b>{title}</b><strong>{shop.name}</strong>
          <span>{price(shop)} · {costNote(view,shop).split(" · ")[0]}</span>
          <span>{note}</span>
          {unknown.length>0 && <em>待确认 · {unknown.join("、")}</em>}
          {divided.length>0 && <em>评价有分歧 · {divided.join("、")}</em>}
        </button>;
      })}</div>}
      {matchTier(choices[0].row)==="partial" && <p className="choice-warning">首选仍需确认
        {matchFacts(view,choices[0].row).filter(f=>f.state==="UNKNOWN").map(f=>f.who+"的"+f.label).join("、")}。
        {scene}</p>}
      {scene && matchTier(choices[0].row)!=="partial" && <p>{scene}</p>}
    </section>}
    {picks.length>0 && <div className="pick-bar">
      <span><Heart size={16}/>已收藏 {picks.length} 家{picks.length===limit?" · 已满，请先移除一家":""}</span>
      <button className="primary" onClick={()=>openPicks(true)}>{picks.length===1?"查看收藏":"对比收藏"}</button>
    </div>}
    {locatedIds.length>=2 && <button className="faint compare-locations" onClick={()=>compare(locatedIds)}>
      <MapIcon size={16}/>对比本页位置
    </button>}
    {rows.some(d=>d.quality_fields&&d.group_score!=null)&&<p className="ranking-note">
      优先满足每个人的偏好，同等条件下再看综合分。{tab==="pending"?"分数不代表已满足限制。":"点击查看菜品和评论依据。"}
    </p>}
    <div className="result-list" data-bucket={tab}>
      {visible.map((d, i) => {
        const shop = shops.get(d.business_id)?.shop;
        const Icon = bucketIcons[tab];
        const picked=picks.includes(d.business_id);
        return <div className="pick-card" key={d.business_id}>
          <button type="button" className="card" onClick={() => select(d)}>
          <span className="place" aria-hidden="true">{tab === "ranking" ? page * pageSize + i + 1 : <Icon/>}</span>
          <span className="info">
            <span className="row">
              <strong className="shop-name">{shop?.name || d.business_id}</strong>
              {tab==="ranking" && matchTier(d)!=="neutral" && <span className={"fit-tag "+matchTier(d)}>
                {matchTier(d)==="full"?"偏好全匹配":matchTier(d)==="partial"?"部分匹配":"需取舍"}</span>}
              {!d.quality_fields && d.group_score != null && <span className="score">{score(d.group_score)}<small>偏好分</small></span>}
            </span>
            <span className="meta">{shop?.cuisine && <span>{shop.cuisine}</span>}<span><Wallet/>{price(shop)}</span>
              {shop?.distance_m!=null && <span><MapPin/>距起点直线约 {Math.round(shop.distance_m)} 米</span>}</span>
            <ScorePanel row={d}/>
            {tab==="ranking" || (d.allergy && shops.get(d.business_id)?.sampled) ?
              <RecommendationFacts view={view} row={d} shop={shop}/> : <span className="reason">{d.reason}</span>}
            {comparison && !i && <span className="top-comparison"><b>为什么排第一</b>{comparison}</span>}
            <span className="detail"><BookOpen/>{tab === "ranking" ? "查看依据" : "查看待确认事项"}<ChevronRight/></span>
          </span>
          </button>
          {available.has(d.business_id) && <button className="pick-toggle" aria-pressed={picked}
            disabled={!picked && picks.length>=limit} aria-label={(picked?"取消收藏":"收藏")+shop?.name}
            onClick={()=>togglePick(d.business_id)}>
            <Heart fill={picked?"currentColor":"none"}/>{picked?"已收藏":"收藏"}
          </button>}
        </div>;
      })}
    </div>
    {!rows.length && <div className="empty">本组暂无餐厅</div>}
    {pages>1 && <div className="pager"><button className="faint" disabled={!page} onClick={()=>setPage(page-1)}>上一页</button>
      <label>第 <input aria-label="结果页码" key={page} type="number" defaultValue={page+1} min={1} max={pages}
        onKeyDown={e=>{if(e.key==="Enter" && e.currentTarget.validity.valid && e.currentTarget.value) setPage(+e.currentTarget.value-1)}}/> / {pages} 页</label>
      <button className="faint" disabled={page+1>=pages} onClick={()=>setPage(page+1)}>下一页</button></div>}
    </>}
    {exclusions.length>0 && <details className="screening">
      <summary>为什么有些餐厅没有入选？</summary>
      <p>以下是按本次要求筛选的例子，点击餐厅可查看依据。</p>
      {exclusions.map(d=><button key={d.business_id} onClick={()=>select(d)}>
        <span>{shops.get(d.business_id)?.shop.name || "查看示例"}</span>
        <span>{d.reason.replace(/^未满足硬约束 /,"不符合要求 · ")}</span><ChevronRight size={15}/>
      </button>)}
    </details>}
    {showPicks && <Dialog title="我的收藏" close={()=>openPicks(false)}>
      <ShortlistPanel ids={picks} available={available} view={view} load={locate}
        remove={togglePick} inspect={id=>select(available.get(id)?.row)}/>
    </Dialog>}
    {locations && <Dialog title={tab==="pending"?"待核实餐厅位置":"餐厅位置对比"} close={()=>compare(undefined)}>
      <LocationCompare ids={locations} run={view.run_id} snapshot={view.snapshot_id} inspect={id=>{
        compare(undefined);
        select(visible.find(d=>d.business_id===id));
      }}/>
    </Dialog>}
    {selected && <Evidence key={selected.business_id} view={view} row={selected} shop={shops.get(selected.business_id)?.shop}
      useOrigin={available.has(selected.business_id) ? id=>{
        select(undefined);openPicks(false);originDraft(id);
      } : undefined}
      sampled={shops.get(selected.business_id)?.sampled ?? false} cache={cache.current} close={()=>select(undefined)}/>}
  </>;
});

const Log = memo(function Log({view}: {view:Session}) {
  const [trace,toggle]=useState(false);
  const [usageOpen, setUsageOpen] = useState(false);
  const q=view.request, rec=verified(view);
  const lines=[
    q.members.map(m=>m.member_id+" · "+[...Object.entries(m.preferences).filter(([,w])=>w>0).map(([p,w])=>p+" ×"+w),
      ...m.dislikes.map(d=>"不喜欢"+d), ...m.restrictions].join("、").trim().replace(/^$/, "无个人偏好")).join("；") || "尚需确认成员",
    "抽样 "+(view.insights?.candidates.length??0)+" 家，收集 "+(view.insights?.evidence.length??0)+" 条证据引用。",
    rec ? "正式推荐 "+rec.ranking.length+" 家，待核实 "+rec.pending.length+" 家。" : "暂无已核验的推荐。",
    view.verification?.verdict==="PASS" ? "已通过独立核验。" : view.verification ? "核验未通过。" : "本轮尚未核验。",
  ];
  return <>
    <div className="user">{q.original_text}</div>
    <div className="runline"><span>需求 V{view.request_version} · {view.completed_tasks.length} 个任务</span><i/>
      <button type="button" className="faint" aria-pressed={trace} onClick={()=>toggle(!trace)}><Workflow/>{trace?"对话视图":"执行轨迹"}</button></div>
    {view.usage && <details className="usage" onToggle={e => setUsageOpen(e.currentTarget.open)}>
      <summary>本轮执行 {view.usage.attempts.length} 次 · 角色累计 {view.usage.elapsed_ms} ms</summary>
      <p>{usageText(view.usage)}</p>
      <small>{view.mode==="dsh"?"DeepSeek Flash · 用量按收到的模型回执统计。":"本地模式不调用外部模型。"}单独运行不计入本轮。</small>
      {usageOpen && view.usage.attempts.map(a=><div key={a.task_id + "/" + a.attempt}>
        <b>{label(a.role)} · 第 {a.attempt} 次尝试</b>　{a.elapsed_ms} ms
        {a.skills?.length ? <p>已加载技能 · {skillText(a.skills)}</p> : null}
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
        <div><strong>{titles[i]}</strong>
          <p>{e.disposition==="rejected"?"未通过，退回 "+label(e.action):view.invalidated_tasks.includes(e.task_id)?"该次结果已撤回。":lines[i]}</p></div>
      </article>;
    })}
    {view.repair_history.map((report,i)=><details key={i}><summary>第 {i+1} 次纠错 · {report.issues.length} 项</summary>
      {report.issues.map((issue,j)=><p key={j}>{issue.business_id} · {issue.field} · {issue.action}</p>)}</details>)}
    {view.status==="failed" && <p role="alert">{runFailure(view)}</p>}
  </>;
});

export function Workspace() {
  const [view,setView]=useState<Session>();
  const [choice,setChoice]=useState(preferredMode);
  const [probeFailed,setProbeFailed]=useState(false);
  function choose(value:Mode) {
    const url=new URL(location.href);
    url.searchParams.delete("mode");
    window.history.replaceState(window.history.state,"",url);
    sessionStorage.setItem(preferenceKey,value);
    setChoice(value);setFrames(undefined);warn("");
  }
  const [ready,setReady]=useState<boolean>();
  const [settings,setSettings]=useState(false);
  const [frames,setFrames]=useState<Progress[]>();
  const mode:Mode=view ? (view.mode==="dsh"?"dsh":"local") : choice ?? (ready?"dsh":"local");
  const checking=!view && !choice && ready===undefined;
  const online=mode==="dsh";
  useEffect(()=>{
    // Other tabs share the service. Ignore stale probes after a settings change.
    let version=0;
    function refresh() {
      const current=++version;
      void api.model().then(value=>{
        if(current===version) {setProbeFailed(false);setReady(value);}
      }).catch(()=>{
        if(current===version) {setProbeFailed(true);setReady(false);}
      });
    }
    if(settings) return;
    refresh();
    window.addEventListener("focus",refresh);
    return ()=>{++version;window.removeEventListener("focus",refresh);};
  },[settings]);
  const [samplePage,setSamplePage] = useState(0);
  const sampleStart = samplePage * samplePageSize;
  const [strategy,setStrategy]=useState<Strategy>("dynamic");
  const [text,write]=useState("");
  const [error,warn]=useState("");
  const [busy,setBusy]=useState(false);
  const [panel,open]=useState(false);
  const [history,showHistory]=useState(false);
  const [recent,setRecent]=useState(recentSessions);
  const [output,show]=useState("");
  const [rawProbe,setRawProbe]=useState("");
  const [probeEdit,setProbeEdit]=useState("");
  const ticket=useRef(0);
  const composer = useRef<HTMLTextAreaElement>(null);
  const originDraft=useCallback((id:string)=>{
    write(old=>(old.trim()?old.trim()+"，":"")+"以门店编号"+id+"为起点，直线距离不超过2公里");
    requestAnimationFrame(()=>{
      const input=composer.current;
      if(input) {
        input.focus();
        const pos=input.value.lastIndexOf("2公里");
        if(pos>=0) input.setSelectionRange(pos,pos+1);
      }
    });
  },[]);

  async function load(task:()=>Promise<Session>, clear=false) {
    const id=++ticket.current;
    setBusy(true);warn("");
    try {
      const next=await task();
      if(id!==ticket.current) return;
      if((next.mode!=="local" && next.mode!=="dsh") || next.snapshot_id!=="dianping-cn-v1") throw Error("会话来源不匹配，已停止展示。");
      setFrames(undefined);
      setView(next);setStrategy(next.strategy);
      versions(next,sessionStorage,true);
      sessionStorage.setItem(saved,next.session_id);
      const entry = {
        id: next.session_id,
        title: [next.request.city || "待确认城市", next.request.members.length + " 人",
          next.mode==="dsh"?"AI 多智能体":"离线规则", names[next.strategy], "V"+next.request_version, statuses[next.status]].join(" · "),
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
    setFrames(undefined);ticket.current++;sessionStorage.removeItem(saved);setView(undefined);write("");warn("");setBusy(false);open(false);
  }
  async function probe(role:Role){
    if(!view || busy || (online && !ready)) return;
    const id=++ticket.current;
    setBusy(true);setRawProbe("");show("正在单独执行…");
    try{
      const input = {context:context(view), message:role==="requirement" ? probeEdit.trim()||undefined : undefined};
      const result=await api.agent(role,input,mode);
      if(id!==ticket.current) return;
      show(titles[roles.indexOf(role)]+" · "+probeSummary(result));
      const raw = JSON.stringify({role, success:result.success, errors:result.errors, judgment:result.judgment, data:result.data},null,2);
      setRawProbe(raw.slice(0,8000)+(raw.length>8000?"\n… 输出较长，仅显示前 8000 字符":""));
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
  const rec = view ? verified(view) : null;
  const questions = view?.status === "waiting" ? view.request.pending_questions : [];
  const promptId = useId();
  function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const msg = text.trim();
    if(checking) return;
    if (!busy && msg && online) {
      if(!ready) return;
      const id=ticket.current+1;
      setFrames([]);
      void load(()=>api.live(msg,strategy,view,step=>{
        if(id===ticket.current) setFrames(old=>[...(old??[]),step]);
      }), true);
    } else if (!busy && msg) {
      void load(() => view ? api.update(view.session_id, msg, view.request_version) : api.create(msg, strategy), true);
    }
  }

  return <>
    <header className="workspace-header"><div className="wrap nav">
      <div className="brand"><b><Soup/></b>合席</div><span className="sub">多人聚餐助手</span>
      <a className="link" href="?demo">模拟演示</a>
      <button className="local-history" disabled={busy} aria-label="设置" onClick={()=>setSettings(true)}><Settings/><span>设置</span></button>
      {recent.length>0 && <button className="local-history" aria-label="最近会话" disabled={busy}
        onClick={()=>showHistory(true)}><History/><span>最近会话</span></button>}
      <button className="primary" disabled={busy && online} onClick={reset}><Plus/>新建聚餐</button>
    </div></header>
    <main className="wrap local">
      <section className="hero workspace-hero">
        <div className="hero-copy">
          <div className="over"><span/>{checking?"检查运行模式…":online?"AI 多智能体 · DeepSeek Flash":"离线规则"}<em>/</em>{names[strategy]}</div>
          <h1>{q?.city && q.members.length ? q.city + " · " + q.members.length + " 人聚餐" : "这顿饭，一起选"}</h1>
          {q ? <div className="chips">
            {q.city && <span><MapPin/>{q.city}</span>}
            {q.target_avg_cost_cny != null && <span>期望 ¥{q.target_avg_cost_cny} / 人</span>}
            {q.max_avg_cost_cny != null && <span>上限 ¥{q.max_avg_cost_cny} / 人</span>}
            {[...new Set(q.required_cuisines)].map(cuisine => <span key={cuisine}>{cuisine}</span>)}
          </div> : <p>把大家的口味、预算和忌口放在一起。<br className="mobile-break"/>从北京、上海、成都的餐厅里找选择。</p>}
        </div>
      </section>
      <div className="grid">
        <section className="panel left" aria-labelledby="collaboration-title">
          <div className="heading">
            <h2 id="collaboration-title"><MessagesSquare/>协作工作台</h2>
            {!view && <div className="engines" role="group" aria-label="运行模式">
              <button disabled={busy} aria-pressed={!online} onClick={()=>choose("local")}>离线规则</button>
              <button disabled={busy} aria-pressed={online} onClick={()=>choose("dsh")}>AI 多智能体</button>
            </div>}
            {view && <div className="panel-actions">
              <button className="faint icon-button" aria-label="刷新会话" title="刷新会话" disabled={busy}
                onClick={() => void load(() => api.session(view.session_id))}><RefreshCw/></button>
              <button className="faint" disabled={busy} onClick={() => { show(""); setRawProbe(""); setProbeEdit(""); open(true); }}><Code2/>单独运行</button>
            </div>}
          </div>
          {probeFailed && <div role="alert" className="model-note">无法读取本机模型状态，请检查服务或刷新。可新建离线聚餐。</div>}
          {online && !probeFailed && <div className="model-note">
            {ready===false ? <strong role="alert">请在右上角「设置」中启用 DeepSeek。</strong> :
             ready===undefined ? "检查本机配置中…" : <>
              <strong>按量计费</strong> 需求、历史需求和工具摘要（含门店与证据编号、成员分数）会发给 DeepSeek，原始评论留在本机。
             </>}
          </div>}
          <div className={view ? (questions.length ? "chat has-run has-question" : "chat has-run") : "chat"}>
            {view ? <Log key={view.run_id} view={view}/> : <>
              <fieldset className="strategy">
                <legend>调度策略</legend>
                <div>
                  {(["dynamic", "fixed"] as const).map(s => <label key={s}>
                    <input type="radio" name="strategy" value={s} checked={strategy === s} disabled={busy}
                      onChange={() => setStrategy(s)}/><span>{names[s]}</span>
                  </label>)}
                </div>
              </fieldset>
              <div className="sample-heading">
                <h3 className="sample-title">试试这些需求</h3>
                <span aria-live="polite">第 {samplePage+1} / {samplePages} 组</span>
                <button type="button" disabled={busy} aria-controls="request-samples"
                  onClick={() => setSamplePage(page => (page+1) % samplePages)}>
                  <RefreshCw aria-hidden="true"/>换一组
                </button>
              </div>
              <div className="samples" id="request-samples">
                {examples.slice(sampleStart, sampleStart + samplePageSize).map(([name, msg, Icon]) => {
                  return <button className="sample" disabled={busy} key={name} onClick={() => {
                    write(msg);
                    composer.current?.focus();
                  }}><span className="sample-icon"><Icon/></span>
                    <span><strong>{name}</strong><small>{msg}</small></span><ChevronRight/></button>;
                })}
              </div>
            </>}
          </div>
          <div className="send">
            {questions.length > 0 && <div className="diff followup" role="status" id={promptId}>
              <strong>请补充</strong>
              {questions.map(question => <div key={question}>{question}</div>)}
              {clarificationOptions(questions).map(reply=><button key={reply} type="button"
                className="reply-option" disabled={busy} title="填入草稿，确认后再发送"
                onClick={()=>{write(text.trim() ? text.trim()+"，"+reply : reply); composer.current?.focus()}}>
                {reply}</button>)}
            </div>}
            <form onSubmit={submit}>
              <textarea ref={composer} aria-label="聚餐需求" aria-describedby={questions.length ? promptId : undefined} rows={2} disabled={busy} value={text} onChange={e => write(e.target.value)}
                placeholder={questions.length ? "回复上方问题，或修改需求" : view ? "补充需求，例如人均上限调整到 120 元" : "输入城市、人数、预算和每个人的偏好"}
                onKeyDown={e => {
                  if (e.key === "Enter" && (e.ctrlKey || e.metaKey) && !e.nativeEvent.isComposing) e.currentTarget.form?.requestSubmit();
                }}/>
              <button className="primary" aria-label={online?"发送给 DeepSeek，按量计费":"发送"} disabled={checking || busy || !text.trim() || (online && !ready)}><ArrowUp/><span>{online?"发送 · 计费":"发送"}</span></button>
            </form>
            {busy && <p role="status">{online && frames?"DeepSeek 执行中，请勿刷新或重复提交。":"正在处理请求…"}</p>}
            {error && <p role="alert">{error}</p>}
            {error && !view && sessionStorage.getItem(saved) && <button className="refresh" disabled={busy}
              onClick={() => {
                const key = sessionStorage.getItem(saved);
                if (key) void load(() => api.session(key));
              }}><RefreshCw/>重试加载会话</button>}
            {rec && <a className="jump-results" href="#recommendations">查看本轮结果<ChevronRight/></a>}
          </div>
        </section>
        <section className="right" id="recommendations" tabIndex={-1} aria-labelledby="results-title">
          <div className="heading">
            <h2 id="results-title"><Sparkles/>{online && (!view || frames)?"协作过程":"推荐结果"}</h2>
            <span className="status" data-state={busy ? "running" : view?.status ?? "idle"}>
              {busy ? "处理中" : view ? statuses[view.status] : "等待需求"}
            </span>
          </div>
          {(online||view) && <Collaboration version={frames?(view?.request_version??0)+1:view?.request_version??1} view={frames?undefined:view}
            frames={frames} interrupted={!!frames && !busy}/>}
          {view ? <>
            {(busy || frames) && rec && <p className="updating" role="status">{busy?"正在处理请求，当前显示上次核验结果。":"本轮未完成，以下为上次核验结果。"}</p>}
            <Results key={view.run_id + "/" + view.status} view={view} originDraft={originDraft}/>
          </> : online ? null : busy ? <div className="empty">正在读取核验结果…</div> :
            <div className="panel intro">
              <div className="intro-icon"><ListChecks/></div>
              <h3>提交需求后查看推荐</h3>
              <p>按成员查看匹配分，打开餐厅即可核对评论和待确认事项。</p>
              <div className="intro-groups">
                {buckets.map((key, i) => {
                  const Icon = bucketIcons[key];
                  return <span key={key} data-bucket={key}><Icon/>{groups[i]}</span>;
                })}
              </div>
            </div>}
        </section>
      </div>
      <footer>数据来自大众点评三城历史快照，仅供课程研究。价格、菜品与营业状态以门店为准。</footer>
    </main>
    {settings && <ModelSettings ready={ready} update={setReady} close={()=>setSettings(false)}/>}
    {history && <Dialog title="最近会话" close={()=>showHistory(false)}>
      <p>保留当前标签页最近 10 次聚餐，打开时读取最新版本。</p>
      {recent.map(r=><button className="recent" key={r.id} onClick={()=>{
        showHistory(false);
        void load(()=>api.session(r.id),true);
      }}><span>{r.title}<small>会话 {r.id.slice(0,8)}</small></span><ChevronRight/></button>)}
    </Dialog>}
    {panel && <Dialog title="单独运行角色" close={()=>open(false)}>
      <p>{online && <strong>点击角色将调用 DeepSeek，按量计费。</strong>}使用当前版本的输入。执行记录会追加到轨迹，群聊结果保持不变。</p>
      <label className="probe-edit">需求分析试改（仅用于需求角色）
        <input value={probeEdit} disabled={busy} placeholder="例如人均上限改为 120 元，留空使用原文"
          onChange={e=>setProbeEdit(e.target.value)}/>
      </label>
      <div className="roles">{roles.map((role,i)=><button key={role} disabled={busy || (online && !ready)} className="faint" onClick={()=>probe(role)}>{titles[i]}</button>)}</div>
      {output && <p role="status" className="probe-summary">{output}</p>}
      {rawProbe && <details><summary>查看结构化产物</summary><pre>{rawProbe}</pre></details>}
    </Dialog>}
  </>;
}
