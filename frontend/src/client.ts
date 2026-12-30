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
        ? { signal }
        : {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(body),
          },
    );
    if (!response.ok) {
      let message = "接口错误 " + response.status;
      if (path.includes("/evidence/")) {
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
    agent: (role: Role, input: object) =>
      call("/agents/" + role + "/runs?mode=local&from_session=true", input),
    evidence: (run: string, shop: string, signal?: AbortSignal) =>
      call("/runs/" + id(run) + "/evidence/" + id(shop), undefined, signal),
    health: () => call("/health"),
  };
}
