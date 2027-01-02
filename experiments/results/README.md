# 实验报告与结果

查阅[运行模式与证据边界](../../docs/运行模式与下一阶段.md)区分离线回放、DSH 回环与真实模型。Day 25 的八组配对为离线实验，Day 21 和 Day 24 的真实调用另计。

| 实验 | 报告 | 结果 |
|---|---|---|
| Day 32 · V3 官方三对验收 | [实验与无效交接](day32/README.md) | [逐例用量](day32/acceptance.csv) · [官方记录](day32/official.jsonl) · [脱敏诊断](day32/handoff.jsonl) |
| 评分稳定性与补查 | [对照、反例和复现](stable-preferences/README.md) | [149 组结果](stable-preferences/checked.csv) · [逐店证据](stable-preferences/checked.jsonl) |
| 方案四与价格取舍 | [比较、复算与证据](price-benefit/README.md) | [149 组逐例](price-benefit/paired-10.csv) · [候选与引用](price-benefit/decisions.jsonl) · [答辩核对](price-benefit/course.md) |
| 动态偏好证据离线试算 | [公式、对照与局限](dynamic-preferences.md) | [四种排序逐组明细](dynamic-preferences.csv) · [脚本](../dynamic_preferences.py) |
| V3 正餐检索、补查与同分选择 | [反例与复现](meals.md) | [128 组首选配对](meals-paired.csv) · [对比脚本](../compare_meals.py) |
| V3 评论与选店修复、地图联调 | [规则、限制与复现](choices-map.md) | [离线回放](../replay_choices.py) · [页面决策检查](../check_choices.mjs) |
| V4 新增 60 组验证 | [验证与敏感性检查](v4-pilot/validation/实验报告.md) | [逐组结果](v4-pilot/validation/results/paired60.csv) · [复现与盲评](v4-pilot/README.md) |
| V3 与 V4 离线对照 | [历史与网页试验报告](v4-pilot/original/报告.md) | [历史 80 组](v4-pilot/original/results/historical80.csv) · [网页 9 例](v4-pilot/original/results/web9.csv) |
| Day 28 同机隔离复现 | [环境、版本和命令](day28/README.md) | [只读归档核对](../verify_skills.py) |
| Day 27 未决问题 | [首轮遗漏与追问](day27/README.md) | [固定输入](../../backend/tests/test_multiturn_scope.py) |
| Day 26 独立执行 | [四角色与浏览器回环](day26/README.md) | [三城摘要](day26/cities.json) |
| Day 25 v3 双策略 | [八对任务](day25/README.md) | [逐次回放](day25/current.json) |
| Day 24 增量实测 | [两条合成需求](day24/README.md) | [本地与官方回执](day24/updates.jsonl) |
| Day 23 门店热读 | [修改前后对照](day23/README.md) | [计时脚本](../benchmark_reads.py) |
| Day 22 桌面 | [Chrome 与故障模拟](day22/README.md) | [五轮数据](day22/desktop.json) |
| Day 21 业务技能 | [DSH 调用与校验](day21/README.md) | [合成对照](day21/smoke.jsonl) |
| Day 20 多轮状态 | [首次复现与修复](day20/README.md) | [22 项固定测试](../../backend/tests/test_day20.py) |
| Day 19 需求技能 | [四组比较](day19/README.md) | [历史逐项结果](day19/comparison.jsonl) |
| Day 13 课程抽测与追溯 | [设计与实验报告](../../docs/设计与实验报告.md) | [独立角色结果](day13/roles.json) · [单项到群聊](day13/trace.json) |
| Day 12 三城桌面验收 | [多轮结果、异常与复现](day12/README.md) | [本地及 DeepSeek 五轮对照](day12/desktop.json) · [演示清单](../../docs/课堂演示与换输入.md) |
| Day 11 合并后实测 | [实验口径、用量与复现](day11/README.md) | [跨店双策略](day11/cross_store.json) · [上海四角色](day11/workspace.json) |
| v3 多家备选与推荐理由 | [对照报告与复现](score6040/options.md) | [80 组及网页示例](score6040/options.json) |
| v2 偏好优先三分排序 | [规则与复现](score6040/production.md) | [80 组核验](score6040/production.json) |
| 60/40 去重计权试验 | [方法、结论和复现](score6040/README.md) | [80 组明细](score6040/paired.csv) · [汇总](score6040/summary.json) |
| 评分模型初步对照 | [评分模型对照报告](scoring-pilot/评分模型对照报告.md) | [配对结果](scoring-pilot/评分模型配对结果.csv) |
| 折中排序与追问 | [探索试验](scoring-pilot/折中排序与追问试验.md) | [80 组试算](scoring-pilot/折中推荐80组结果.csv) |
| 双策略对照 | [Day 9 报告](../../docs/第9天双策略对照与独立验收.md) | [汇总](day9/Day9汇总.csv) · [原始分组报告](day9/) |
| 网页联调 | [桌面浏览器验收](../../docs/桌面浏览器验收.md) | [验收清单](../../docs/课程验收与A侧复现.md) |
| 评论补充与正式版回放 | [方法与复现](../../docs/评论补充菜品与复现.md) | [覆盖率](review-dishes-v1/coverage.json) · [80 组正式回放](review-dishes-v1/hybrid.json) |

早期探索报告保留当时的结论和命令，其中提及的独立试验包未随报告上传。当前排序回放使用 [v3 复现命令](score6040/options.md#复现)，旧版群聊和评论菜品覆盖率分别使用 `python -m backend.tests.replay_hybrid` 和 `python -m backend.tests.replay_review_dishes`。校验文件摘要时使用 LF 换行。
