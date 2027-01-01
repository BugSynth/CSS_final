# 实验报告与结果

| 实验 | 报告 | 结果 |
|---|---|---|
| V4 新增 60 组验证 | [验证与敏感性检查](v4-pilot/validation/实验报告.md) | [逐组结果](v4-pilot/validation/results/paired60.csv) · [复现与盲评](v4-pilot/README.md) |
| V3 与 V4 离线对照 | [历史与网页试验报告](v4-pilot/original/报告.md) | [历史 80 组](v4-pilot/original/results/historical80.csv) · [网页 9 例](v4-pilot/original/results/web9.csv) |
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
