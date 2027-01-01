import {usageText, type Session, type RunUsage, type Strategy} from "./session.ts";

export type Progress =
  | { phase:"start"; role:Role; trigger:string }
  | { phase:"call"; tool:string }
  | { phase:"receipt"; ok:boolean }
  | { phase:"finish"; action:string; rejected:boolean; usage:RunUsage["attempts"][number];
      members?:number; shops?:number; evidence?:number; verdict?:string; issues?:number };

export function modelFailure(code?:string) {
  switch (code) {
    case "stale_context": return "需求已更新，请重新获取会话。";
    case "dsh_disabled": return "当前服务未开启 DeepSeek，请切换本地模式或检查后端配置。";
    case "model_rate_limited": return "DeepSeek 请求过于频繁，请稍后再试。";
    case "model_timeout": return "DeepSeek 响应超时，请稍后再试。";
    case "model_request_rejected": return "模型服务拒绝了请求，请检查密钥、余额和模型配置。";
    case "invalid_model_response": return "需求解析结果格式异常，请简化描述后重试。";
    case "invalid_local_input": return "请检查人数、预算和距离。";
    default: return "本轮未完成，请核对执行记录或后端配置。";
  }
}

export function runFailure(view:Session) {
  switch(view.stop_reason) {
    case "snapshot_changed": return "处理期间餐厅快照发生变化，本轮推荐已撤回。请重新提交需求。";
    case "repair_limit": return "返工后仍未通过核验，已撤回草稿。请在流程日志中查看退回原因。";
    case "task_limit": return "本轮已达到任务次数上限，暂时没有可交付的推荐。";
    case "requirement_drift": return "重新解析的需求与原条件不一致。请核对成员、限制和预算后再提交。";
  }
  const end=[...view.events].reverse().find(e=>e.status==="failed" && e.trigger!=="single_agent" && !e.trigger.startsWith("dsh/"));
  if(end?.trigger==="snapshot_unreadable") return "无法打开餐厅快照。请检查数据库文件是否存在、当前账户能否读取，再重新提交。";
  if(end?.trigger==="search_unavailable" || end?.trigger==="scoring_snapshot_unavailable")
    return "餐厅数据读取或校验失败。请检查快照版本和完整性。";
  if(view.mode==="dsh") return modelFailure(end?.trigger);
  return "本轮未通过核验，请查看流程日志中的异常与返工记录。";
}

async function live(path:string, body:object, onProgress:(step:Progress)=>void):Promise<Session> {
  const response=await fetch(path,{method:"POST",headers:{"Content-Type":"application/json",
    Accept:"application/x-ndjson"},body:JSON.stringify(body)});
  if (!response.ok) {
    const data=await response.json().catch(()=>null);
    throw Object.assign(Error(modelFailure(data?.detail)),{status:response.status});
  }
  if (!response.body || !response.headers.get("content-type")?.includes("application/x-ndjson"))
    throw Error("服务未返回执行流，请检查版本。请勿重复提交。");
  const reader=response.body.pipeThrough(new TextDecoderStream()).getReader();
  let tail="";
  try {
    while (true) {
      const {value,done}=await reader.read();
      if(done) break;
      const lines=(tail+value).split("\n");
      tail=lines.pop()!;
      for(const line of lines) {
        if(!line.trim()) continue;
        const item=JSON.parse(line);
        if(item.phase==="error") throw Object.assign(Error(modelFailure(item.code)),
          {status:item.code==="stale_context"?409:502});
        if(item.phase==="result") {
          if(item.view?.mode!=="dsh") throw Error("运行模式不符，已停止展示。");
          return item.view;
        }
        onProgress(item);
      }
    }
    throw Error("连接已中断，本轮可能仍在运行。请勿重复提交。");
  } finally { reader.releaseLock(); }
}

export const roles = [
  "requirement",
  "restaurant",
  "recommendation",
  "verification",
] as const;
export type Role = (typeof roles)[number];
export const titles = ["需求分析", "餐厅检索", "协同推荐", "独立核验"];
export const groups = ["推荐餐厅", "待核实", "已排除"];
// Keep transport separate from the local demo. No network requests on initial load.
export function httpClient(base = "/api") {
  async function call(path: string, body?: unknown, signal?: AbortSignal) {
    const response = await fetch(
      base + path,
      body === undefined
        ? { signal, ...(path.includes("/locations?") ? {cache:"no-store" as const} : {}) }
        : {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(body),
          },
    );
    if (!response.ok) {
      let message = "接口错误 " + response.status;
      if (path.includes("/evidence/") || path.includes("/locations?")) {
        // A conflict here concerns the evidence, not the editable session head.
        if (response.status === 409) {
          const body = await response.json().catch(() => null);
          message = body?.detail === "review_owner_mismatch"
            ? "评论归属与本轮门店不一致，已停止展示。请重新发起推荐。"
            : "餐厅快照已变化，无法回查本轮证据。请重新发起推荐。";
        } else if (response.status === 503) {
          message = "暂时无法读取餐厅快照，请检查本地数据库后重试。";
        } else if (response.status === 404) {
          message = "本轮没有可回查的已核验证据。";
        }
      } else if (response.status === 409) {
        message = "需求已更新，请重新获取会话";
      }
      if (path.includes("mode=dsh") && response.status!==409) {
        const data = await response.json().catch(()=>null);
        message = response.status===422 ? "当前缺少角色输入，请先补充需求。" : modelFailure(data?.detail);
        if(data?.usage) message += "\n"+data.usage.elapsed_ms+" ms · "+usageText(data.usage);
      }
      throw Object.assign(Error(message), { status: response.status });
    }
    return response.json();
  }
  const id = encodeURIComponent;
  return {
    create: (message: string, strategy: "dynamic" | "fixed" = "dynamic") =>
      call("/sessions", { mode: "local", strategy, message, snapshot_id: "dianping-cn-v1" }),
    session: (session: string) => call("/sessions/" + id(session)),
    update: (session: string, message: string, request_version: number) =>
      call("/sessions/" + id(session) + "/messages", {
        message,
        request_version,
      }),
    events: (run: string, after_seq = 0) =>
      call("/runs/" + id(run) + "/events?after_seq=" + after_seq),
    model: async () => {
      const response=await fetch(base+"/health",{cache:"no-store"});
      if(!response.ok) throw Error("模型状态不可用");
      return response.headers.get("X-Hexi-Model")==="deepseek-flash";
    },
    live: (message:string, strategy:Strategy, previous:Session|undefined, step:(e:Progress)=>void) =>
      previous ? live(base+"/sessions/"+id(previous.session_id)+"/messages",
          {message, request_version:previous.request_version},step)
        : live(base+"/sessions",{mode:"dsh",message,strategy,snapshot_id:"dianping-cn-v1"},step),
    agent: (role: Role, input: object, mode:"local"|"dsh"="local") =>
      call("/agents/" + role + "/runs?mode="+mode+"&from_session=true", input),
    evidence: (run: string, shop: string, signal?: AbortSignal) =>
      call("/runs/" + id(run) + "/evidence/" + id(shop), undefined, signal),
    locations: async (run:string, snapshot:string, ids:string[], signal?:AbortSignal) => {
      if(!ids.length || ids.length>6 || new Set(ids).size!==ids.length) throw Error("请选择 1 到 6 家不同餐厅");
      const params=new URLSearchParams(ids.map(key=>["business_id",key]));
      const batch=await call("/runs/"+id(run)+"/locations?"+params,undefined,signal);
      signal?.throwIfAborted();
      let last=-1;
      if(batch.run_id!==run || batch.snapshot_id!==snapshot || !Array.isArray(batch.places) ||
          !batch.places.every((place:{business_id:string;name:string;pending:boolean})=>{
            const index=ids.indexOf(place.business_id);
            if(index<=last || typeof place.pending!=="boolean" || !place.name) return false;
            last=index;
            return true;
          })) throw Error("位置与本轮门店或快照不一致");
      return batch.places;
    },
    health: () => call("/health"),
  };
}
