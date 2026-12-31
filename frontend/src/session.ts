export type Strategy = "dynamic" | "fixed";
export type Shop = {
  business_id: string; name: string; cuisine: string;
  avg_cost_cny: number | null; distance_m: number | null;
};
export type Decision = {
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
export const buckets = ["ranking", "pending", "rejected"] as const;
export type Bucket = typeof buckets[number];
export type Recommendation = Record<Bucket, Decision[]>;
export type RunEvent = {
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
  attempts: (Usage & {task_id: string; role: string; attempt: number})[];
};

export function usageText(usage: Usage) {
  return [
    "模型回复 " + (usage.model_calls ?? "未知"),
    "DSH 工具 " + (usage.tool_calls ?? "未知"),
    "输入 / 输出 Token " + (usage.input_tokens ?? "未知") + " / " + (usage.output_tokens ?? "未知"),
  ].join(" · ");
}

export type Session = {
  parent_run_id?: string | null; usage?: RunUsage | null;
  session_id: string; run_id: string; request_version: number; snapshot_id: string;
  mode: string; strategy: Strategy; status: "running" | "waiting" | "completed" | "failed" | "cancelled";
  stop_reason: string | null; events: RunEvent[]; completed_tasks: string[]; invalidated_tasks: string[];
  request: {
    city: string | null; original_text: string; target_avg_cost_cny: number | null;
    max_avg_cost_cny: number | null; required_cuisines: string[];
    members: {member_id: string; preferences: Record<string, number>; dislikes: string[]; restrictions: string[]}[];
    preference_conflicts: string[]; pending_questions: string[];
  };
  insights: {candidates: Shop[]; filtered?: Shop[]; evidence: unknown[]} | null;
  verification: ReviewReport | null; recommendation: Recommendation | null; repair_history: ReviewReport[];
  reuse: {reused_ids: string[]; analyzed_ids: string[]} | null;
};
export type Detail = {
  business: Shop; run_id: string; snapshot_id: string; task_ids: string[];
  reviews: { evidence_id: string; review_id: number; excerpt: string; cited: boolean }[];
};

export function verified(view: Session) {
  return ["completed", "waiting"].includes(view.status) && view.verification?.verdict === "PASS"
    ? view.recommendation : null;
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
