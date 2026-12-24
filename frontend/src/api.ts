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
  cuisine: string;
  quiet: boolean;
  preferences: string[];
};
export const defaults: RequestData = {
  city: "上海",
  count: 4,
  budget: 120,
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
    68,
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
export function simulate(q: RequestData) {
  return shops
    .map((s) => {
      const scores = Array.from({ length: q.count }, (_, i) => {
        const preference = q.preferences[i];
        if (!preference || preference === "默认") return s.scores[i % 4];
        if (preference === "安静") return s.quiet ? 100 : 0;
        if (preference === "实惠")
          return Math.max(0, Math.round(100 - (50 * s.cost) / q.budget));
        return s.cuisine === preference ? 100 : 0;
      });
      const reason =
        s.cost > q.budget
          ? "超过人均预算"
          : q.cuisine !== "不限" && s.cuisine !== q.cuisine
            ? "菜系不符"
            : (q.quiet || q.preferences.slice(0, q.count).includes("安静")) &&
                !s.quiet
              ? "缺少安静程度的证据"
              : "";
      const group = reason ? (reason.startsWith("缺少") ? 1 : 2) : 0;
      return {
        ...s,
        scores,
        reason,
        group,
        score: Math.round(
          (Math.min(...scores) +
            scores.reduce((a, b) => a + b) / scores.length) /
            2,
        ),
      };
    })
    .sort((a, b) => a.group - b.group || b.score - a.score);
}
export type Result = ReturnType<typeof simulate>[number];
export function parse(text: string, q: RequestData) {
  const price = text.match(
    /(?:人均|预算|上限)\D{0,6}(\d{1,5})|([0-9]+)\s*[元块]/,
  );
  const people = text.match(/(\d+)\s*[人位](?!均)/);
  const city = ["上海", "北京", "成都"].find((c) => text.includes(c));
  const cuisine = text.includes("菜系不限")
    ? "不限"
    : options.slice(1).find((c) => text.includes(c));
  const quiet = /不要求安静|不限环境|取消安静/.test(text)
    ? false
    : text.includes("安静")
      ? true
      : undefined;
  const budget = Number(price?.[1] || price?.[2]);
  if (!city && !cuisine && quiet === undefined && !budget && !people)
    throw Error(
      "演示支持修改城市、人数、人均预算、菜系或安静要求，也可点击上方条件编辑。",
    );
  if (
    (price && (!budget || budget > 9999)) ||
    (people && (+people[1] < 1 || +people[1] > 12))
  )
    throw Error("请填写 1–12 人，人均 1–9999 元。");
  return {
    ...q,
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
    "人均 ≤ ¥" + q.budget,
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
      " 人聚餐，人均不超过 " +
      q.budget +
      " 元。" +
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
        good[0].score +
        "%。"
      : "没有符合全部条件的餐厅，建议调整预算或菜系。",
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
      throw Error(
        response.status === 409
          ? "需求已更新，请重新获取会话"
          : "接口错误 " + response.status,
      );
    return response.json();
  }
  const id = encodeURIComponent;
  return {
    create: (message: string) =>
      call("/sessions", { message, snapshot_id: "dianping-cn-v1" }),
    session: (session: string) => call("/sessions/" + id(session)),
    update: (session: string, message: string, request_version: number) =>
      call("/sessions/" + id(session) + "/messages", {
        message,
        request_version,
      }),
    events: (run: string, after_seq = 0) =>
      call("/runs/" + id(run) + "/events?after_seq=" + after_seq),
    agent: (role: Role, input: object) =>
      call("/agents/" + role + "/runs", input),
    health: () => call("/health"),
  };
}
