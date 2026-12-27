import { useState, useRef, useEffect } from "react";
import { createRoot } from "react-dom/client";
import {
  Soup,
  Users,
  ScanSearch,
  ChartNoAxesCombined,
  ShieldCheck,
  MapPin,
  Plus,
  History,
  SlidersHorizontal,
  ChevronRight,
  ArrowUp,
  X,
  Check,
  RotateCcw,
  BookOpen,
  MessagesSquare,
  Workflow,
  Wallet,
  Utensils,
  Volume1,
  Code2,
  CircleCheck,
  Play,
  Sparkles,
} from "lucide-react";
import {
  conflicts,
  defaults,
  describe,
  events,
  groups,
  options,
  parse,
  restrictionsFor,
  roles,
  simulate,
  titles,
  type Result,
  type RequestData,
} from "./api";
import "./style.css";
import { Workspace } from "./Workspace";

const icons = [Users, ScanSearch, ChartNoAxesCombined, ShieldCheck];
const chips = [MapPin, Users, Wallet, Utensils, Volume1];
const colors = ["blue", "orange", "purple", "green"];
type Version = { q: RequestData; message: string };
function App() {
  const [history, setHistory] = useState<Version[]>([
    {
      q: defaults,
      message:
        "帮我们在上海找一家适合朋友聚餐的餐厅，4 个人，人均 120 元以内，最好安静一点。",
    },
  ]);
  const ver = history.length,
    { q, message } = history[ver - 1];
  const [draft, setDraft] = useState(q),
    [modal, setModal] = useState(""),
    [tab, setTab] = useState(0);
  const [role, setRole] = useState(0),
    [debug, setDebug] = useState(""),
    [text, setText] = useState(""),
    [error, setError] = useState("");
  const [selected, select] = useState<Result>(),
    [step, setStep] = useState(4),
    [trace, setTrace] = useState(false);
  const [compare, setCompare] = useState(false);
  const dialog = useRef<HTMLDialogElement>(null);
  const list = simulate(q),
    log = events(q, ver),
    previous = ver > 1 ? history[ver - 2] : null;
  useEffect(() => {
    if (modal) dialog.current?.showModal();
    else dialog.current?.close();
  }, [modal]);
  useEffect(() => {
    if (step < 4) {
      const t = setTimeout(() => setStep(step + 1), 380);
      return () => clearTimeout(t);
    }
  }, [step]);
  function open(name: string) {
    setDraft(name === "新建聚餐" ? defaults : q);
    setDebug("");
    setModal(name);
  }
  function apply(next: RequestData, msg: string, fresh = false) {
    setHistory([
      ...(fresh ? [] : history),
      {
        q: { ...next, dislikes: next.dislikes.slice(0, next.count),
          restrictions: next.restrictions.slice(0, next.count), preferences: next.preferences.slice(0, next.count) },
        message: msg,
      },
    ]);
    setModal("");
    const results = simulate(next);
    setTab(results.some(r => !r.group) ? 0 : results.some(r => r.group === 1) ? 1 : 2);
    setStep(0);
    setText("");
    setError("");
    setTrace(false);
    setCompare(false);
  }
  function send() {
    if (!text.trim()) return;
    if (/距离|公里|米以内/.test(text)) {
      setError(
        "从哪里出发？当前演示未接入路线服务，可先在条件中选择城市，距离将保留为待核实。",
      );
      return;
    }
    try {
      apply(parse(text, q), text.trim());
    } catch (e) {
      setError((e as Error).message);
    }
  }
  function runRole() {
    const payload = [
      {
        original_text: message,
        city: q.city,
        target_avg_cost_cny: q.target || null,
        max_avg_cost_cny: q.budget || null,
        preference_conflicts: conflicts(q),
        members: Array.from({ length: q.count }, (_, i) => ({
          member_id: String(i + 1),
          dislikes: q.dislikes[i] ? [q.dislikes[i]] : [],
          restrictions: restrictionsFor(q, i),
          preferences:
            q.preferences[i] && q.preferences[i] !== "默认"
              ? { [q.preferences[i]]: 1 }
              : {},
        })),
        required_cuisines: q.cuisine === "不限" ? [] : [q.cuisine],
      },
      {
        candidates: list
          .filter((s) => !s.group)
          .map((s) => ({
            business_id: s.id,
            name: s.name,
            city: q.city,
            cuisine: s.cuisine,
            avg_cost_cny: s.cost,
          })),
        pending_ids: list.filter((s) => s.group === 1).map((s) => s.id),
      },
      {
        scoring_config_version: "equal-mean-min-v1",
        pending: list.filter(s => s.group === 1).map(s => ({ business_id: s.id, reason: s.reason })),
        rejected: list.filter(s => s.group === 2).map(s => ({ business_id: s.id, reason: s.reason })),
        ranking: list
          .filter((s) => !s.group)
          .map((s) => ({ business_id: s.id, group_score: s.score })),
      },
      { verdict: "PASS", issues: [] },
    ];
    setDebug(
      JSON.stringify(
        {
          agent_name: roles[role],
          success: true,
          request_version: ver,
          data: payload[role],
        },
        null,
        2,
      ),
    );
  }
  const memberSummary = (v: RequestData, i: number) =>
    [v.preferences[i] || "默认", v.dislikes[i] && "不喜欢" + v.dislikes[i], v.restrictions[i]]
      .filter(Boolean).join("、");
  const changes = previous
    ? Array.from({ length: q.count }, (_, i) =>
        memberSummary(previous.q, i) !== memberSummary(q, i)
          ? "成员 " + (i + 1) + " → " + memberSummary(q, i) : "",
      ).filter(Boolean)
    : [];
  const tradeoffs = conflicts(q);
  const best = list.find(s => !s.group);
  const editing = modal === "新建聚餐" || modal === "编辑条件";
  return (
    <>
      <header>
        <div className="wrap nav">
          <div className="brand">
            <b>
              <Soup />
            </b>
            合席
          </div>
          <a className="faint" href="./">返回本地会话</a>
          <button className="link" onClick={() => open("版本记录")}>
            <History />
            版本记录
          </button>
          <button className="primary" onClick={() => open("新建聚餐")}>
            <Plus />
            新建聚餐
          </button>
        </div>
      </header>
      <main className="wrap">
        <section className="hero">
          <div className="over">
            <span /> 多智能体协作 <em>/</em> 模拟模式
          </div>
          <h1>
            朋友聚餐<span> · </span>
            {q.city}
          </h1>
          <div className="chips">
            {describe(q).map((v, i) => {
              const Icon = chips[i];
              return (
                <button key={i} onClick={() => open("编辑条件")}>
                  <Icon />
                  {v}
                </button>
              );
            })}
            <button className="edit" onClick={() => open("编辑条件")}>
              <SlidersHorizontal />
              编辑条件
            </button>
          </div>
          <img src="/scene.svg" alt="" />
        </section>
        <div className="grid">
          <section className="panel left">
            <div className="heading">
              <h2>
                <MessagesSquare />
                协作对话
              </h2>
              <button className="faint" onClick={() => open("单独运行 Agent")}>
                <Code2 />
                单独运行
              </button>
            </div>
            <div className="chat">
              <div className="user">{message}</div>
              <div className="runline">
                <span>需求 V{ver}</span>
                <i />
                <button onClick={() => setTrace(!trace)}>
                  <Workflow />
                  {trace ? "对话视图" : "执行轨迹"}
                </button>
              </div>
              <div aria-live="polite">
                {log.slice(0, Math.min(step + 1, 4)).map((e, i) => {
                  const Icon = icons[i];
                  return (
                    <article key={e.event_id} className={"event " + colors[i]}>
                      <div className="avatar">
                        <Icon />
                      </div>
                      <div>
                        <strong>{titles[i]}</strong>
                        <small>Agent 0{i + 1}</small>
                        {step > i && <Check />}
                        <p>
                          {step === i
                            ? "处理中…"
                            : trace
                              ? e.seq +
                                " · " +
                                e.sender +
                                " → " +
                                (roles[i + 1] || "complete") +
                                " · " +
                                e.status
                              : e.action}
                        </p>
                      </div>
                    </article>
                  );
                })}
              </div>
            </div>
            <div className="send">
              {error && <p role="alert">{error}</p>}
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  send();
                }}
              >
                <input
                  aria-label="补充需求"
                  placeholder="补充需求，如「人均改为 100 元」"
                  value={text}
                  onChange={(e) => {
                    setText(e.target.value);
                    setError("");
                  }}
                />
                <button
                  className="primary"
                  disabled={step < 4 || !text.trim()}
                  aria-label="发送"
                >
                  <ArrowUp />
                </button>
              </form>
            </div>
          </section>
          <section className="right">
            <div className="heading">
              <h2>
                <Sparkles />
                推荐结果
              </h2>
              {previous && (
                <button className="faint" onClick={() => setCompare(!compare)}>
                  对比上版
                </button>
              )}
              <span className="status">
                <CircleCheck />
                {step === 4 ? "核验完成" : "协作中"}
              </span>
            </div>
            {compare && previous && (
              <div className="diff">
                V{ver - 1} → V{ver}　
                {describe(previous.q)
                  .map((v, i) =>
                    v === describe(q)[i] ? "" : v + " → " + describe(q)[i],
                  )
                  .filter(Boolean)
                  .concat(changes)
                  .join("，") || "条件未变化"}
                　入榜 {simulate(previous.q).filter((s) => !s.group).length} →{" "}
                {list.filter((s) => !s.group).length} 家
              </div>
            )}
            {step === 4 && tradeoffs.length > 0 && (
              <div className="diff">
                <strong>偏好冲突</strong>　{tradeoffs.join("；")}
                {best && <div>首选「{best.name}」 · {best.scores.map((score, i) =>
                  "成员 " + (i+1) + " " + Math.round(score) + " 分").join("，")}。冲突不另扣分。</div>}
              </div>
            )}
            {step === 4 && !best && list.some(s => s.group === 1) &&
              <div className="diff">暂无正式推荐，请先核实下列事项。</div>}
            <div className="tabs">
              {groups.map((g, i) => (
                <button
                  key={g}
                  className={tab === i ? "active" : ""}
                  onClick={() => setTab(i)}
                >
                  {g}
                  <span>
                    {step < 4 ? "…" : list.filter((s) => s.group === i).length}
                  </span>
                </button>
              ))}
            </div>
            {step < 4 ? (
              <div className="empty">正在更新餐厅与证据…</div>
            ) : (
              <>
                {list
                  .filter((s) => s.group === tab)
                  .map((s, i) => (
                    <button
                      className="card"
                      key={s.id}
                      onClick={() => {
                        select(s);
                        open("餐厅详情");
                      }}
                    >
                      <div className="photo">
                        <img src={"/food/" + s.image + ".jpg"} alt="" />
                        {!tab && <span>0{i + 1}</span>}
                      </div>
                      <div className="info">
                        <div className="row">
                          <h3>{s.name}</h3>
                          {!tab && (
                            <div className="score">
                              {Math.round(s.score)}
                              <small>%</small>
                              <label>匹配度</label>
                            </div>
                          )}
                        </div>
                        <div className="meta">
                          {s.cuisine}
                          <em />{s.cost === null ? "价格未知" : "¥" + s.cost + " / 人"}
                        </div>
                        <p>{s.reason || s.description}</p>
                        <div className="detail">
                          <BookOpen />
                          查看依据
                          <ChevronRight />
                        </div>
                      </div>
                    </button>
                  ))}
                {!list.some((s) => s.group === tab) && (
                  <div className="empty">
                    暂无{groups[tab]}
                    <button onClick={() => open("编辑条件")}>调整条件</button>
                  </div>
                )}
              </>
            )}
            <footer>合成样例 · 图片仅作示意 · 未连接实时服务</footer>
          </section>
        </div>
      </main>
      <dialog
        ref={dialog}
        onCancel={() => setModal("")}
        onClick={(e) => {
          if (e.target === dialog.current) setModal("");
        }}
      >
        <div className="inside">
          <div className="heading">
            <h2>{modal}</h2>
            <button aria-label="关闭" onClick={() => setModal("")}>
              <X />
            </button>
          </div>
          {editing && (
            <form
              className="fields"
              onSubmit={(e) => {
                e.preventDefault();
                apply(draft, describe(draft).join("，"), modal === "新建聚餐");
              }}
            >
              {(["city", "cuisine"] as const).map((key, i) => (
                <label key={key}>
                  {i ? "必选菜系" : "聚餐城市"}
                  <select
                    value={draft[key]}
                    onChange={(e) =>
                      setDraft({ ...draft, [key]: e.target.value })
                    }
                  >
                    {(i ? options : ["上海", "北京", "成都"]).map((x) => (
                      <option key={x}>{x}</option>
                    ))}
                  </select>
                </label>
              ))}
              {(["count", "target", "budget"] as const).map((key, i) => (
                <label key={key}>
                  {["人数", "期望人均（元）", "人均上限（元）"][i]}
                  <input
                    required={!i}
                    placeholder="可留空"
                    type="number"
                    min="1"
                    max={i ? 9999 : 12}
                    value={draft[key] || ""}
                    onChange={(e) =>
                      setDraft({ ...draft, [key]: Number(e.target.value) })
                    }
                  />
                </label>
              ))}
              <label className="wide">
                <input
                  type="checkbox"
                  checked={draft.quiet}
                  onChange={() => setDraft({ ...draft, quiet: !draft.quiet })}
                />{" "}
                需要安静环境
              </label>
              <h4 className="wide">成员偏好 · 模拟评分</h4>
              {Array.from({ length: Math.min(12, draft.count) }, (_, i) => (
                <fieldset key={i} className="wide member">
                  <legend>成员 {i + 1}</legend>
                  {(["preferences", "dislikes"] as const).map((field, j) => (
                    <label key={field}>
                      {["喜欢", "不喜欢"][j]}
                      <select value={draft[field][i] || ""}
                        onChange={(e) => {
                          const values = [...draft[field]];
                          values[i] = e.target.value;
                          setDraft({ ...draft, [field]: values });
                        }}>
                        <option value="">{j ? "无" : "默认"}</option>
                        {["安静", "实惠", ...options.slice(1)].map(pref => (
                          <option key={pref} disabled={pref === draft[j ? "preferences" : "dislikes"][i]}>{pref}</option>
                        ))}
                      </select>
                    </label>
                  ))}
                  <label className="wide">
                    饮食限制（多项用顿号分隔）
                    <input type="text" placeholder="例：不吃火锅、花生过敏"
                      value={draft.restrictions[i] || ""}
                      onChange={(e) => {
                        const restrictions = [...draft.restrictions];
                        restrictions[i] = e.target.value;
                        setDraft({ ...draft, restrictions });
                      }} />
                  </label>
                </fieldset>
              ))}
              <button className="primary wide">开始推荐</button>
            </form>
          )}
          {modal === "版本记录" && (
            <>
              {history.map((v, i) => (
                <div key={i} className="version">
                  <p>
                    V{i + 1} · {describe(v.q).join(" / ")}
                  </p>
                  {i === ver - 1 ? (
                    "当前版本"
                  ) : (
                    <button
                      onClick={() =>
                        apply(v.q, "恢复 V" + (i + 1) + " 的聚餐条件")
                      }
                    >
                      <RotateCcw />
                      恢复
                    </button>
                  )}
                </div>
              ))}
              <p>仅保留当前聚餐的版本，新建或刷新后重置。</p>
            </>
          )}
          {modal === "餐厅详情" && selected && (
            <>
              <h3>{selected.name}</h3>
              <p>
                {selected.cuisine} · {selected.cost === null ? "价格未知" : "¥" + selected.cost + " / 人"} ·{" "}
                {selected.reason || "符合本次条件"}
              </p>
              {!selected.group && (
                <>
                  <h4>成员匹配 · {Math.round(selected.score)}%</h4>
                  {selected.scores.map((v, i) => (
                    <div className="bar" key={i}>
                      成员 {i + 1} · {selected.summaries[i]}
                      <progress value={v} max="100" />
                      {Math.round(v)}%
                    </div>
                  ))}
                  <p>
                    成员均分与最低分各占
                    50%。未设置评分项时演示使用预设分。期望预算内得满分，超出按期望价与实际价的比值计分。未知项按下界展示。
                  </p>
                </>
              )}
              <h4>合成评论依据</h4>
              {[selected.comment, selected.taste].map((c, i) => (
                <blockquote key={i}>
                  {c}
                  <small>
                    {selected.id} / R{i + 1}
                  </small>
                </blockquote>
              ))}
              <p>同一组虚构餐厅用于三城界面演示。</p>
            </>
          )}
          {modal === "单独运行 Agent" && (
            <>
              <p>使用当前条件与合成数据预览各角色的部分输出。</p>
              <div className="roles">
                {titles.map((t, i) => (
                  <button
                    key={t}
                    className={role === i ? "primary" : ""}
                    onClick={() => {
                      setRole(i);
                      setDebug("");
                    }}
                  >
                    {t}
                  </button>
                ))}
              </div>
              <button className="primary" onClick={runRole}>
                <Play />
                运行示例
              </button>
              {debug && <pre>{debug}</pre>}
            </>
          )}
        </div>
      </dialog>
    </>
  );
}
createRoot(document.getElementById("root")!).render(new URLSearchParams(location.search).has("demo") ? <App /> : <Workspace />);
