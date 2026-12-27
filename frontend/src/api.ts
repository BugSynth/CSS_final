export const roles = [
  "requirement",
  "restaurant",
  "recommendation",
  "verification",
] as const;
export type Role = (typeof roles)[number];
export const titles = ["需求分析", "餐厅检索", "协同推荐", "独立核验"];
export type RequestData = {
  city: string;
  count: number;
  budget: number;
  target: number;
  dislikes: string[];
  restrictions: string[];
  cuisine: string;
  quiet: boolean;
  preferences: string[];
};
export const defaults: RequestData = {
  city: "上海",
  count: 4,
  budget: 120,
  target: 0,
  dislikes: [],
  restrictions: [],
  cuisine: "不限",
  quiet: true,
  preferences: [],
};
export const options = ["不限", "本帮菜", "川菜", "粤菜", "日料", "火锅"];
const rows = [
  [
    "南风里 · 江南小馆",
    "本帮菜",
    98,
    0,
    "招牌小笼包、红烧肉适合分享，独立小厅方便聊天。",
    "小厅比较安静，四个人坐一桌刚好。",
    "小笼皮薄，红烧肉浓油赤酱。",
  ],
  [
    "竹隐 · 川味小院",
    "川菜",
    86,
    2,
    "香酥鸡和家常小炒很受欢迎，辣度可以单独调整。",
    "有隔断，坐里面说话很舒服。",
    "小炒可以选微辣，香酥鸡外脆里嫩。",
  ],
  [
    "云笺 · 粤式茶楼",
    "粤菜",
    112,
    7,
    "手工点心选择丰富，适合慢慢喝茶叙旧。",
    "午后人少，茶座很清静。",
    "虾饺和云吞都是现做的。",
  ],
  [
    "禾木食堂",
    "日料",
    76,
    1,
    "主打拉面和小食，餐区安静程度待确认。",
    "吧台和散桌都有。",
    "拉面汤底清爽。",
  ],
  [
    "巷口小馆",
    "本帮菜",
    null,
    4,
    "家常菜和主食丰富，缺少环境评价。",
    "工作日来吃午饭。",
    "炒饭粒粒分明。",
  ],
  [
    "青陶 · 鲜味锅",
    "火锅",
    158,
    3,
    "汤底和配菜可以自由组合。",
    "靠窗座位很安静。",
    "汤头鲜，配菜多。",
  ],
  [
    "十里灶",
    "川菜",
    136,
    8,
    "特色炒面和川味热菜适合多人分享。",
    "有独立小间，环境安静。",
    "面条很有锅气。",
  ],
] as const;
export const shops = rows.map(
  ([name, cuisine, cost, image, description, comment, taste], i) => ({
    id: "demo-" + i,
    name,
    cuisine,
    cost,
    image,
    description,
    comment,
    taste,
    quiet: ![3, 4].includes(i),
    scores: [
      [100, 96, 96, 92],
      [96, 92, 92, 88],
      [88, 92, 88, 84],
      [84, 80, 88, 80],
      [80, 76, 84, 76],
      [96, 100, 92, 92],
      [88, 92, 92, 88],
    ][i],
  }),
);
export const groups = ["推荐餐厅", "待核实", "已排除"];
export function restrictionsFor(q: RequestData, i: number) {
  return [...new Set((q.restrictions[i] || "").split(/[、，,；;]/).map(v => v.trim()).filter(Boolean))];
}

export function conflicts(q: RequestData) {
  const result: string[] = [];
  q.preferences.slice(0, q.count).forEach((pref, i) => {
    if (!pref || pref === "默认") return;
    q.dislikes.slice(0, q.count).forEach((avoid, j) => {
      if (i !== j && pref === avoid)
        result.push(`成员 ${i+1} 喜欢${pref}，成员 ${j+1} 不喜欢${pref}`);
    });
  });
  return result;
}

export function simulate(q: RequestData) {
  return shops.map((s) => {
    const failures: string[] = [], pending: string[] = [];
    if (q.budget && s.cost === null) pending.push("人均价格未知，需确认是否超限");
    if (q.budget && s.cost !== null && s.cost > q.budget) failures.push("超过人均上限");
    if (q.cuisine !== "不限" && s.cuisine !== q.cuisine) failures.push("菜系不符");
    if (q.quiet && !s.quiet) pending.push("需确认安静程度");
    const summaries: string[] = [];
    const scores = Array.from({ length: q.count }, (_, i) => {
      for (const restriction of restrictionsFor(q, i)) {
        if (restriction === "不吃" + s.cuisine) failures.push(`成员 ${i+1} ${restriction}`);
        if (restriction && !options.slice(1).some(c => restriction === "不吃" + c))
          pending.push(`成员 ${i+1} ${restriction}，请向店家核实原料和交叉接触风险`);
      }
      const votes: (number | null)[] = [];
      const labels: string[] = [];
      function vote(label: string, value: number | null) {
        labels.push(label + (value === null ? "未知" : Math.round(value) + "分"));
        votes.push(value);
      }
      function match(pref: string) {
        if (pref === "安静") return s.quiet ? 100 : null;
        if (pref === "实惠") return s.cost === null ? null : Math.max(0, 100 - 50*s.cost/(q.target || q.budget || 120));
        return s.cuisine === pref ? 100 : 0;
      }
      const pref = q.preferences[i], avoid = q.dislikes[i];
      if (pref && pref !== "默认") vote(pref, match(pref));
      if (avoid) {
        const value = match(avoid);
        vote("不喜欢" + avoid, value === null ? null : 100-value);
      }
      if (q.target) vote("期望预算", s.cost === null ? null : 100*Math.min(1, q.target/s.cost));
      if (!votes.length) vote("预设", s.scores[i % 4]);
      if (votes.every(v => v === null)) pending.push(`成员 ${i+1} 需核实${labels.join("、")}`);
      summaries.push(labels.join("、"));
      return votes.reduce<number>((sum, v) => sum + (v ?? 0), 0) / votes.length;
    });
    const group = failures.length ? 2 : pending.length ? 1 : 0;
    const score = (Math.min(...scores) + scores.reduce((a,b) => a+b,0)/scores.length)/2;
    return { ...s, scores, summaries, group, score,
      reason: (failures.length ? failures : pending).join("；") };
  }).sort((a,b) => a.group-b.group || b.score-a.score || a.id.localeCompare(b.id));
}
export type Result = ReturnType<typeof simulate>[number];
export function parse(text: string, q: RequestData) {
  const target = text.match(/(?:期望|目标)(?:人均|预算|消费|价)*\s*(\d+)/);
  const rest = text.replace(target?.[0] || "", "").replace(/^\s*[元块]/, "");
  const price = rest.match(/(?:上限|最高|最多|不超过)\D{0,5}(\d+)/)
    || rest.match(/(?:人均|预算)\D{0,6}(\d+)|(\d+)\s*[元块]/);
  const member = text.match(/(?:成员\s*(\d+)\s*)?(不喜欢|喜欢|不吃)(本帮菜|川菜|粤菜|日料|火锅|安静)/);
  const allergy = text.match(/(?:成员\s*(\d+)\s*)?([\u4e00-\u9fa5]{1,6}过敏)/);
  if ((text.includes("过敏") && !allergy) || (/不吃|不喜欢/.test(text) && !member) ||
      (text.match(/不喜欢|(?<!不)喜欢|不吃|过敏/g) || []).length > 1)
    throw Error("请在编辑条件中逐人填写偏好与饮食限制。");
  const next = { ...q };
  if (member || allergy) {
    const index = Number(member?.[1] || allergy?.[1] || 1) - 1;
    if (index < 0 || index >= q.count) throw Error("请核对成员编号。");
    const field = member?.[2] === "喜欢" ? "preferences" :
      member?.[2] === "不喜欢" ? "dislikes" : "restrictions";
    next[field] = [...q[field]];
    if (field === "restrictions") {
      const added = allergy?.[2] || "不吃" + member?.[3];
      next[field][index] = [...new Set([...restrictionsFor(q, index), added])].join("、");
    } else if (member) {
      next[field][index] = member[3];
      const opposite = field === "preferences" ? "dislikes" : "preferences";
      if (q[opposite][index] === member[3]) {
        next[opposite] = [...q[opposite]];
        next[opposite][index] = "";
      }
    }
  }
  const people = text.match(/(\d+)\s*[人位](?!均)/);
  const city = ["上海", "北京", "成都"].find((c) => text.includes(c));
  const cuisine = text.includes("菜系不限")
    ? "不限"
    : member || allergy ? undefined : options.slice(1).find((c) => text.includes(c));
  const quiet = member ? undefined : /不要求安静|不限环境|取消安静/.test(text)
    ? false
    : text.includes("安静")
      ? true
      : undefined;
  const budget = Number(price?.[1] || price?.[2]);
  if (!target && !member && !allergy && !city && !cuisine && quiet === undefined && !budget && !people)
    throw Error(
      "演示支持修改城市、人数、人均预算、菜系或安静要求，也可点击上方条件编辑。",
    );
  if (
    (target && (+target[1] < 1 || +target[1] > 9999)) ||
    (price && (!budget || budget > 9999)) ||
    (people && (+people[1] < 1 || +people[1] > 12))
  )
    throw Error("请填写 1–12 人，人均 1–9999 元。");
  return {
    ...next,
    target: target ? +target[1] : q.target,
    city: city || q.city,
    cuisine: cuisine || q.cuisine,
    quiet: quiet ?? q.quiet,
    budget: budget || q.budget,
    count: people ? +people[1] : q.count,
  };
}
export function describe(q: RequestData) {
  return [
    q.city,
    q.count + " 人",
    (q.target ? "期望 ¥" + q.target + " · " : "") + (q.budget ? "人均 ≤ ¥" + q.budget : "不限上限"),
    q.cuisine === "不限" ? "菜系不限" : q.cuisine,
    q.quiet ? "环境安静" : "环境不限",
  ];
}
export function events(q: RequestData, version: number) {
  const list = simulate(q),
    good = list.filter((r) => !r.group);
  const texts = [
    "已确认" +
      q.city +
      " " +
      q.count +
      " 人聚餐，" + describe(q)[2] + "。" +
      (q.quiet ? "优先考虑适合聊天的安静环境。" : "对环境没有特殊要求。"),
    "检索了 " +
      list.length +
      " 家示例餐厅，结合人均消费、菜系和评论，筛出 " +
      good.length +
      " 家符合条件的餐厅。",
    good.length
      ? "综合每位成员的偏好，首选「" +
        good[0].name +
        "」，群体匹配度 " +
        Math.round(good[0].score) +
        "%。"
      : list.some(r => r.group === 1) ? "暂无正式推荐，请查看待核实餐厅及确认事项。" : "没有符合全部条件的餐厅，建议调整预算或菜系。",
    "已核对示例预算与评分，" +
      good.length +
      " 家通过，" +
      list.filter((r) => r.group === 1).length +
      " 家仍需补充证据。",
  ];
  return roles.map((sender, i) => ({
    sender,
    seq: i + 1,
    event_id: version + "-" + i,
    request_version: version,
    status: "completed",
    action: texts[i],
  }));
}
// Keep transport separate from the local demo. No network requests on initial load.
export function httpClient(base = "/api") {
  async function call(path: string, body?: unknown) {
    const response = await fetch(
      base + path,
      body === undefined
        ? {}
        : {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(body),
          },
    );
    if (!response.ok)
      throw Object.assign(Error(
        response.status === 409
          ? "需求已更新，请重新获取会话"
          : "接口错误 " + response.status,
      ), { status: response.status });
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
    evidence: (run: string, shop: string) =>
      call("/runs/" + id(run) + "/evidence/" + id(shop)),
    health: () => call("/health"),
  };
}
