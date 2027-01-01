export type Strategy = "dynamic" | "fixed";
export type Shop = {
  business_id: string; name: string; cuisine: string;
  avg_cost_cny: number | null; distance_m: number | null;
};
export const qualityNames = {flavor:"口味", service:"服务", environment:"环境"};
export type QualityField = keyof typeof qualityNames;
export type Decision = {
  quality_score?: number | null;
  composite_score?: number | null;
  quality_fields?: Partial<Record<QualityField,number|null>>;
  business_id: string; reason: string; group_score: number | null;
  constraints: Record<string, string>;
  scores: { member_id: string; lower: number; upper: number; coverage: number }[];
  evidence_refs: string[];
  allergy?: {
    source_ref: string; dish_count: number; explicit_count: number; possible_count: number;
    review_count?: number;
    review_dishes?: Record<string, number[]>;
    ingredient_mentions?: Record<string, number[]>;
    alerts: { member_id: string; allergen: string; explicit: string[]; possible: string[] }[];
  } | null;
};
export const buckets = ["ranking", "pending"] as const;
export type Bucket = typeof buckets[number];
export type Recommendation = Record<Bucket | "rejected", Decision[]>;
export type Judgment = {
  action:"focus"|"challenge"|"expand"|"invalid"; basis:string; refs:string[];
  business_id?:string|null; repair_role?:string|null;
};
export function judgmentText(j:Judgment){
  const label={focus:"关注",challenge:"质疑",expand:"申请同店补证",invalid:"判断未采纳"}[j.action];
  const target=j.repair_role==="restaurant"?"交检索修复":j.repair_role==="recommendation"?"交推荐修复":null;
  return [label, j.business_id && "门店 "+j.business_id, j.basis, target].filter(Boolean).join(" · ");
}
export type RunEvent = {
  judgment?: Judgment|null;
  session_id?: string; evidence_refs?: string[]; event_id: string; run_id: string; request_version: number; seq: number;
  action: string; sender: string; recipient: string; trigger: string;
  status: string; disposition: string; task_id: string; attempt: number; result_ref: string | null;
};
type ReviewReport = { verdict: string; issues: {field: string; action: string; business_id?: string}[] };
type Usage = {
  elapsed_ms: number;
  model_calls: number | null;
  tool_calls: number | null;
  input_tokens: number | null;
  output_tokens: number | null;
};
export type RunUsage = Usage & {
  attempts: (Usage & {task_id: string; role: string; attempt: number; skills?: string[]})[];
};

export function usageText(usage: Usage) {
  return [
    "模型回复 " + (usage.model_calls ?? "未知"),
    "DSH 工具 " + (usage.tool_calls ?? "未知"),
    "输入 / 输出 Token " + (usage.input_tokens ?? "未知") + " / " + (usage.output_tokens ?? "未知"),
  ].join(" · ");
}

type ReviewFeature = {
  business_id:string; aspect:string; positive?:number; negative?:number; mixed?:number; limited?:number;
};

type Match = {
  business_id: string; member_id: string; preference: string;
  verdict: "PASS" | "UNKNOWN" | "FAIL"; evidence_refs: string[];
};

export type Session = {
  parent_run_id?: string | null; usage?: RunUsage | null;
  session_id: string; run_id: string; request_version: number; snapshot_id: string;
  mode: string; strategy: Strategy; status: "running" | "waiting" | "completed" | "failed" | "cancelled";
  stop_reason: string | null; events: RunEvent[]; completed_tasks: string[]; invalidated_tasks: string[];
  request: {
    city: string | null; original_text: string; target_avg_cost_cny: number | null;
    max_avg_cost_cny: number | null; max_distance_m?:number|null; required_cuisines: string[];
    members: {member_id: string; preferences: Record<string, number>; dislikes: string[]; restrictions: string[]}[];
    preference_conflicts: string[]; pending_questions: string[];
  };
  insights: {review_features?:ReviewFeature[]; matches?: Match[]; candidates: Shop[]; filtered?: Shop[]; evidence: unknown[]} | null;
  verification: ReviewReport | null; recommendation: Recommendation | null; repair_history: ReviewReport[];
  reuse: {reused_ids: string[]; analyzed_ids: string[]} | null;
};
export type Detail = {
  address?: string | null;
  latitude?: number | null; longitude?: number | null;
  dish_highlights?: {name:string; count:number; source:"dishes"|"reviews"}[];
  business: Shop; run_id: string; snapshot_id: string; task_ids: string[];
  reviews: { evidence_id: string; review_id: number; excerpt: string; cited: boolean; signals?: Record<string,"positive"|"negative"|"mixed"|"limited"> }[];
};

export function verified(view: Session) {
  return ["completed", "waiting"].includes(view.status) && view.verification?.verdict === "PASS"
    ? view.recommendation : null;
}

export function scoreSummary(d: Decision) {
  if (!d.quality_fields) return null;
  const fields = (Object.keys(qualityNames) as QualityField[]).filter(k=>k in d.quality_fields!);
  const missing = fields.filter(k=>d.quality_fields![k]==null);
  const weight = (f:QualityField)=>f==="flavor"?2:1;
  const total=fields.reduce((n,k)=>n+weight(k),0);
  return {
    fields:fields.map(k=>({name:qualityNames[k],value:d.quality_fields![k],weight:weight(k)/total})),
    missing:missing.map(k=>qualityNames[k]),
    excluded:(Object.keys(qualityNames) as QualityField[]).filter(k=>!fields.includes(k)).map(k=>qualityNames[k]),
    fallback:!fields.length,
    primary:d.group_score,
    quality:d.quality_score,
    combined:d.composite_score
  };
}

const aspects: Record<string,string> = {
  "好吃":"口味","味道好":"口味","服务好":"服务","环境好":"环境","不用排队":"少排队","性价比高":"性价比"
};

function reviewNote(f?:ReviewFeature) {
  if (!f || f.positive==null || f.negative==null || f.mixed==null || f.limited==null) return "";
  const {positive:p,negative:n,mixed:m,limited:l}=f;
  const size=p+n+m;
  const counts=size ? [p+" 正", n+" 负", ...(m?[m+" 混合"]:[])].join(" / ") : "无直接评价";
  const scope=l ? "，另有 "+l+" 条受场景或跨店比较限制" : "";
  const note=size<2 ? "证据不足" : size<5 ? "样本较少" : "正向占 "+Math.round(100*p/size)+"%";
  return counts+" · "+note+scope;
}

// Use the same verified references as the decision. Repeated wishes share a
// single observation count, even when the whole party wants the same thing.
export function matchFacts(view:Session, d:Decision) {
  const features = new Map((view.insights?.review_features??[])
    .filter(f=>f.business_id===d.business_id).map(f=>[f.aspect,f]));
  const cited = new Set(d.evidence_refs);
  const byWish = new Map<string, {people:string[]; label:string; state:Match["verdict"]; source:string; divided:boolean}>();
  for (const m of view.insights?.matches ?? []) {
    if (m.business_id !== d.business_id) continue;
    const person = view.request.members.find(p=>p.member_id===m.member_id);
    if (!person) continue;
    const negative = person.dislikes.includes(m.preference);
    if (!negative && !person.preferences[m.preference]) continue;
    const grounded = m.evidence_refs.length && m.evidence_refs.every(ref=>cited.has(ref));
    const raw = grounded ? m.verdict : "UNKNOWN";
    const state = negative && raw!=="UNKNOWN" ? (raw==="PASS"?"FAIL":"PASS") : raw;
    const label = (negative?"避开":"")+m.preference;
    const count = new Set(m.evidence_refs.filter(ref=>ref.includes(":content:"))).size;
    const feature = features.get(aspects[m.preference]??m.preference);
    const note = grounded && reviewNote(feature);
    const divided = !!note && ((feature?.mixed??0)>0 || (!!feature?.positive && !!feature.negative));
    const source = !grounded ? "" : note || (state==="UNKNOWN" ? (count ? count+" 条评论，证据不足或有分歧" : "无有效证据") :
      count ? count+" 条评论" : m.evidence_refs.some(ref=>ref.includes(":cuisine:")) ? "门店分类" : "历史标签");
    const key = JSON.stringify([label,state,source]);
    const group = byWish.get(key) ?? {people:[] as string[],label,state,source,divided};
    group.people.push(m.member_id);
    byWish.set(key,group);
  }
  return Array.from(byWish.values()).map(f=>({
    ...f, who:f.people.length===view.request.members.length && f.people.length>1?"全员":f.people.join("、")
  }));
}

export function matchTier(d:Decision) {
  if (!d.scores.length) return "neutral";
  if (d.scores.every(s=>s.lower===100)) return "full";
  if (d.scores.some(s=>s.lower===0 || s.upper<100)) return "tradeoff";
  return "partial";
}

// Alternatives are links into the verified list. Never add points for a scenario,
// use a pending shop, or change the ranking returned by the verifier.
export function diningChoices(view:Session) {
  const ranking=verified(view)?.ranking ?? [];
  const first=ranking[0];
  if (!first || first.group_score==null || ["tradeoff","neutral"].includes(matchTier(first))) return [];
  const shops=new Map(view.insights?.candidates.map(s=>[s.business_id,s]));
  const base=shops.get(first.business_id);
  if (!base) return [];
  const count=view.request.members.length;
  const price=base.avg_cost_cny;
  const target=view.request.target_avg_cost_cny;
  const quality=first.quality_score;
  const hasDissent=matchFacts(view,first).some(f=>f.divided);
  const choices=[{row:first,shop:base,title:"偏好优先",note:matchTier(first)!=="full" ?
    "仍需确认部分偏好" : hasDissent ? "偏好均有支持，部分评价有分歧" : "每位成员的明确偏好都有依据"}];
  const cited=new Map(ranking.map(r=>[r.business_id,new Set(r.evidence_refs)]));
  const wishes=new Map<string,Set<string>>();
  for (const m of view.insights?.matches??[]) {
    const person=view.request.members.find(p=>p.member_id===m.member_id);
    if (!person || !m.evidence_refs.length || !m.evidence_refs.every(r=>cited.get(m.business_id)?.has(r))) continue;
    const dislike=person.dislikes.includes(m.preference);
    if ((!dislike && !person.preferences[m.preference]) || m.verdict!==(dislike?"FAIL":"PASS")) continue;
    const supported=wishes.get(m.business_id)??new Set<string>();
    supported.add(JSON.stringify([m.member_id,m.preference]));
    wishes.set(m.business_id,supported);
  }
  const required=wishes.get(first.business_id);
  if (!required?.size || quality==null || !base.cuisine || ["未知","其他","其它"].includes(base.cuisine)) return choices;
  const pool=ranking.slice(1).flatMap(row=>{
    const shop=shops.get(row.business_id);
    if (!shop || shop.cuisine!==base.cuisine || matchTier(row)==="tradeoff" || !row.scores.length ||
        row.group_score==null || row.quality_score==null || shop.avg_cost_cny==null ||
        (target!=null && shop.avg_cost_cny>target)) return [];
    const retained=[...required].every(k=>wishes.get(row.business_id)?.has(k));
    return [{row,shop,retained,cost:shop.avg_cost_cny,q:row.quality_score,p:row.group_score}];
  });
  const better=pool.filter(x=>x.q>quality && x.row.composite_score!=null && first.composite_score!=null &&
    x.row.composite_score>first.composite_score && (x.retained ||
      (x.p>=75 && x.row.scores.every(s=>s.lower>=50) && x.p>=first.group_score!-25)))
    .sort((a,b)=>b.row.composite_score!-a.row.composite_score!)[0];
  const saving=price==null ? undefined : pool.filter(x=>x.retained && x.cost<=price-10 && x.q>=quality-20)
    .sort((a,b)=>a.cost-b.cost)[0];
  // A disagreement on an explicitly requested aspect is useful context.
  // Keep the verified order and expose a peer with no such split in its sample.
  const consistent=hasDissent && matchTier(first)==="full" ? pool.find(x=>{
    if (!x.retained || matchTier(x.row)!=="full" || x.q<quality-20) return false;
    const facts=matchFacts(view,x.row);
    return facts.length>0 && facts.every(f=>f.state==="PASS" && !f.divided);
  }) : undefined;
  for (const item of new Set([better,saving,consistent])) {
    if (!item) continue;
    const {row,shop,q,cost}=item;
    const diff=Number((q-quality).toFixed(2));
    const notes=[diff===0?"质量分相同":"质量分"+(diff>0?"高 ":"低 ")+Math.abs(diff)];
    if (price!=null && price!==cost) notes.push(count+" 人约"+(price>cost?"省":"多花")+" ¥"+
      Number((Math.abs(price-cost)*count).toFixed(2)));
    const title=item===saving ? (item===better?"高分又省钱":"同菜系更省钱") :
      item===better ? "综合分更高" : "偏好评价分歧较少";
    if (item===consistent) notes.push("所需偏好的抽样评价未见分歧");
    choices.push({row,shop,title,note:notes.join(" · ")});
  }
  return choices;
}

export function sceneAdvice(view:Session) {
  const text=view.request.original_text;
  if (/约会|叙旧|聊天/.test(text)) return "想安静聊天，建议确认用餐时段的大厅噪声和座位间距。";
  if (/生日|庆生/.test(text)) return "生日聚餐可先确认包间、最低消费和自带蛋糕的要求。";
  if (/午餐|午饭/.test(text)) return "午休时间有限，建议确认等位和出餐时间。";
  if (/家庭|一家|家人/.test(text)) return "家庭聚餐可先确认桌型和菜品份量，再按人数估算花费。";
  if (/下班/.test(text)) return "下班聚餐可先确认晚高峰等位情况和最后点单时间。";
  return "";
}

export function compareTop(view:Session, rows:Decision[], first?:Shop, second?:Shop) {
  const [a,b]=rows;
  if (!a || !b || !first || !second || a.business_id!==first.business_id ||
      b.business_id!==second.business_id || a.group_score==null || b.group_score==null ||
      matchTier(a)==="tradeoff" || matchTier(b)==="tradeoff") return "";
  const x=first.avg_cost_cny, y=second.avg_cost_cny, target=view.request.target_avg_cost_cny;
  const diff=x!=null && y!=null ? Number((x-y).toFixed(2)) : null;
  const price=diff==null ? "" : diff===0 ? "两家人均消费相同。" :
    "首选人均"+(diff>0?"多花":"少花")+" ¥"+Math.abs(diff)+"。";
  const num=(n:number)=>Number(n.toFixed(2));
  let reason="";
  if (num(a.group_score)>num(b.group_score)) {
    const gap=matchFacts(view,b).filter(f=>f.state==="UNKNOWN").find(f=>
      matchFacts(view,a).some(g=>g.label===f.label && g.who===f.who && g.state==="PASS"));
    reason=gap ? "首选有证据支持「"+gap.label+"」，第二家还无法确认。" :
      "首选偏好分更高（"+num(a.group_score)+" 对 "+num(b.group_score)+"）。";
  } else if (a.group_score===b.group_score && matchTier(a)==="full" && matchTier(b)==="full") {
    if (target!=null && x!=null && y!=null && x<y && y>target && a.quality_score!=null) {
      reason="两家都满足偏好，首选更符合期望人均 ¥"+target+"。";
    } else if (a.quality_score!=null && a.quality_score===b.quality_score && diff!=null && diff<0) {
      reason="两家偏好分、质量分相同，优先选人均更低的一家。";
    } else if (a.quality_score!=null && b.quality_score!=null && num(a.quality_score)>num(b.quality_score)) {
      reason="两家都满足偏好，首选质量分更高（"+num(a.quality_score)+" 对 "+num(b.quality_score)+"）。";
    }
  }
  return reason ? "与"+second.name+"相比，"+reason+price : "";
}

export function costNote(view:Session, shop?:Shop) {
  const price = shop?.avg_cost_cny;
  if (price==null) return "人均消费未知";
  const {members,max_avg_cost_cny:cap,target_avg_cost_cny:target} = view.request;
  const amount = (n:number)=>Number(n.toFixed(2));
  const notes = [members.length+" 人约 ¥"+amount(price*members.length)];
  if (cap!=null && price<=cap) notes.push(price===cap?"刚好达到上限":"人均比上限低 ¥"+amount(cap-price));
  if (target!=null) notes.push(price>target?"人均超过期望 ¥"+amount(price-target):"符合期望人均");
  return notes.join(" · ");
}

export function dishSummary(info: Decision["allergy"]) {
  if (!info) return null;
  if (info.review_count) {
    return info.dish_count
      ? `评论候选菜名 ${info.dish_count} 个，明确命中 ${info.explicit_count} 个，可能命中 ${info.possible_count} 个。评论无法确认在售情况或配料。`
      : "评论中未识别到可靠菜名，仍需向商家核实。";
  }
  if (!info.dish_count) return "没有推荐菜数据，仍需向商家核实。";
  return `推荐菜共 ${info.dish_count} 道，菜名明确命中 ${info.explicit_count} 道，可能命中 ${info.possible_count} 道。菜名不能确认配料。`;
}

export function exclusionExamples(rows: Decision[]) {
  const examples = new Map<string, Decision>();
  for (const row of rows) {
    if (!examples.has(row.reason)) examples.set(row.reason, row);
    if (examples.size === 3) break;
  }
  return [...examples.values()];
}

export function firstBucket(rec: Recommendation | null): Bucket {
  return buckets.find(key => rec?.[key].length) ?? "ranking";
}

export function appendEvents(view: Session, page: {run_id: string; next_seq: number; events: RunEvent[]}) {
  if (page.run_id !== view.run_id) return view;
  const events = [...view.events];
  const seen = new Set(events.map(e => e.event_id));
  for (const e of page.events) {
    if (e.run_id !== view.run_id || e.request_version !== view.request_version || seen.has(e.event_id)) continue;
    if (e.seq !== (events.at(-1)?.seq ?? 0) + 1) throw Error("执行记录不连续，请刷新会话");
    seen.add(e.event_id);
    events.push(e);
  }
  if (page.next_seq !== (events.at(-1)?.seq ?? 0)) throw Error("事件游标异常，请刷新会话");
  return { ...view, events };
}

export function context(view: Session) {
  const {session_id, run_id, request_version, snapshot_id} = view;
  return { session_id, run_id, request_version, snapshot_id, task_id: "probe-" + crypto.randomUUID() };
}


export function clarificationOptions(questions:string[]) {
  const options = new Set<string>();
  for(const q of questions) {
    if(q.includes("请确认用餐人数和成员名单") || q.includes("本轮加入或退出")) options.add("保留原名单");
    if(q.includes("请说明新的预算上限")) options.add("保留原预算");
    if(q.includes("是否接受部分匹配")) options.add("接受部分匹配");
    if(q.includes("这次优先") && q.includes("两种都可以")) options.add("两种都可以");
    if(q.includes("距离筛选需要") || q.includes("距离上限是多少") || q.includes("未能唯一定位起点") ||
       q.includes("无法核验交通路线")) options.add("取消距离限制");
    if(q.includes("是否只看历史")) options.add("只看历史");
    if(q.includes("是否按人数均摊")) options.add("按人数均摊");
    if(q.includes("是人均预算还是总预算")) {
      options.add("人均预算");
      options.add("总预算，按人数均摊");
    }
    if(q.includes("必选菜系没有交集") || q.includes("请调整必选菜系")) options.add("取消必选菜系");
  }
  return [...options];
}

export function tradeoffNote(row:Decision) {
  if(row.group_score==null || row.scores.length<2 || !row.evidence_refs.length) return "";
  const lows=row.scores.map(s=>s.lower);
  const min=Math.min(...lows);
  const mean=lows.reduce((x,y)=>x+y,0)/lows.length;
  const num=(v:number)=>Number(v.toFixed(2));
  const summary="成员下界平均 "+num(mean)+" 分，最低 "+num(min)+" 分，群体偏好分 "+num(row.group_score)+"。";
  if(min===Math.max(...lows)) return summary;
  const least=row.scores.filter(s=>s.lower===min);
  return summary+"建议先和"+least.map(s=>s.member_id).join("、")+
    (least.some(s=>s.upper>s.lower)?"核对缺少证据的偏好。":"确认能否接受这项取舍。");
}

const skillNames:Record<string,string>={
  "intent-understanding":"聚餐意图","conversation-update":"多轮修改",
  "member-management":"成员管理","dietary-restrictions":"饮食限制",
  "snapshot-search":"快照检索","review-counterexamples":"评论与反例",
  "group-tradeoff":"多人取舍","grounded-decision":"评分与引用",
  "independent-audit":"独立回查","dietary-uncertainty":"饮食风险核对"
};

export function skillText(names:string[]) {
  return names.map(name=>Object.hasOwn(skillNames,name)?skillNames[name]:"未识别技能").join("、");
}

type Probe = {
  judgment?: Judgment|null;
  agent_name: string; success:boolean; summary_interrupted?:boolean; usage?: RunUsage["attempts"][number];
  data?: Partial<Session["request"] & NonNullable<Session["insights"]> & Recommendation & ReviewReport> | null;
};

export function probeSummary(result:Probe) {
  const {agent_name:role,success,usage,data}=result;
  const lines:string[]=[];
  if(!success || !data) lines.push("未能完成，请查看结构化产物中的错误。");
  else if(role==="requirement") {
    lines.push([data.city||"城市待确认",(data.members?.length??0)+" 人",
      data.max_avg_cost_cny!=null?"人均上限 ¥"+data.max_avg_cost_cny:"",
      data.target_avg_cost_cny!=null?"期望 ¥"+data.target_avg_cost_cny:""].filter(Boolean).join(" · "));
    lines.push(...(data.pending_questions??[]));
  } else if(role==="restaurant") {
    lines.push("抽样 "+data.candidates?.length+" 家，收集 "+data.evidence?.length+" 条依据。");
  } else if(role==="recommendation") {
    lines.push("推荐草稿 "+data.ranking?.length+" 家，待核实 "+data.pending?.length+" 家。单独评分未经过本次独立核验。");
  } else if(role==="verification") {
    lines.push("核验 "+data.verdict+"，发现 "+data.issues?.length+" 个问题。");
    for(const issue of data.issues?.slice(0,3)??[]) lines.push(issue.field+" · "+issue.action);
  }
  if(result.judgment) lines.push(judgmentText(result.judgment));
  if(result.summary_interrupted) lines.push("模型摘要中断，已核对工具回执。");
  if(usage?.skills?.length) lines.push("已加载技能 · "+skillText(usage.skills));
  if(usage) lines.push(usage.elapsed_ms+" ms · "+usageText(usage));
  return lines.join("\n");
}
