# Day 11 联调与 DeepSeek 实验记录

2026-12-31，联调分支 `integration/day11-joint`。从 A 的 `d89312c` 快进合入 B 的 `55c398a`，在 `5b4ba4c` 上补充工作台验收脚本。模型配置为 `deepseek-official / deepseek-flash`，每次请求的 maxTokens 为 1200。以下两项实验使用不同的快照、评分版本和验收标准，分别统计。

## 1. 跨店错引能否纠正

[跨店摘要](cross_store.json)使用 [Day 8 计划](../../cases/day8.json) 的 `cross_store`，固定 `synthetic-cn-v1`、种子 0 和 v1 评分，两种策略各开空会话。将其他门店的评论错引到目标门店，检查独立核验能否发现、退回检索并完成复核。

| 策略 | 角色任务 | 返工 | 首选 | 错引传播 | 冷启动比对 | 墙钟耗时 |
|---|---:|---:|---|---|---|---:|
| 动态 | 7 | 1 | s100 | 否 | 通过 | 57.193 秒 |
| 固定 | 8 | 1 | s100 | 否 | 通过 | 72.671 秒 |

两组均识别错引，最终核验通过，业务摘要一致。严格配对通过 **1/1**。两组均未出现核验摘要缺失事件。本次验证正常纠偏链路，摘要中断后的恢复仍由[故障注入测试](../../../backend/tests/harness/test_verification_recovery.py)覆盖。单次计时不足以判断哪种策略通常更快。

## 2. 正式工作台的本地与在线结果是否一致

[工作台摘要](workspace.json)使用三城历史库 `dianping-cn-v1` 的上海示例，固定动态调度和 `hybrid-explicit-first-v3`。库文件 SHA-256 为 `6c3283cc3f6153d3d311525c992a8ad188467f569fa033bddd1d81f7fc440c81`。样例中甲喜欢本帮菜和安静环境，乙喜欢本帮菜，人均最多 80 元。

[验收脚本](../../verify_workspace.py)通过 FastAPI TestClient 创建两个独立会话。先检查本地模式，通过后才按显式授权调用 DeepSeek。线上会话使用 NDJSON，依次检查四个角色启动、四次工具调用与成功回执、四次完成和末尾结果，共 17 帧。中间帧不携带完整会话。此处核对接口响应序列，未测浏览器逐帧到达时间。

| 观察项 | 本地 | DeepSeek |
|---|---:|---:|
| 正式榜门店数 | 300 | 300 |
| 首选门店 ID | 564544 | 564544 |
| 首选引用归属核对 | 9/9 | 9/9 |
| 其中评论引用回查 | 3/3 | 3/3 |
| 角色累计耗时 | 5.540 秒 | 41.645 秒 |

两组独立核验均通过，完整 ranking 摘要相同。首选的全部引用按商户归属核对，评论引用单独与证据接口返回的 cited 集合比较。其余 6 条为非评论字段。以上分母只覆盖首选门店。初版脚本将所有引用与评论集合比较，首次本地检查未通过，修正后重新执行两组验收。该次本地检查没有发起付费调用。

## 3. 本轮线上用量

| 范围 | 可观察模型回复 | 工具调用 | 输入 Token | 输出 Token |
|---|---:|---:|---:|---:|
| 跨店动态 | 15 | 8 | 3204 | 1265 |
| 跨店固定 | 16 | 8 | 3265 | 1084 |
| 上海动态 | 8 | 4 | 1589 | 984 |
| 合计 | 39 | 20 | 8058 | 3333 |

合计 **11,391 Token**。按 DSH 返回的消息统计，未对账。历史用量不并入本轮。B 的 [Day 9 首轮](../../../docs/第9天双策略对照与独立验收.md) 严格配对 2/3，A 合并前 DeepSeek 首轮 3/3。本轮只重跑跨店一对，未重新估计三例通过率。历史临时校园网关不进入正式模型配置。

## 4. 离线回归和复现

- 后端全量 219 项通过，含 6 项新增验收测试。Starlette 的 BlockingPortal 别名产生一条弃用警告。
- 两个哈希种子的旧版离线双策略各 6/6，独立验收各 8/8。归档检查使用 `python -m experiments.verify_release`。
- [三城跨库复现](../score6040/options.md#独立导入的三城快照)中，v2 的 80 组和 1 个示例、v3 的 80 组和 9 个网页示例对照通过。两份 SQLite 文件摘要不同，结论限于已比较的输入和结果。
- [桌面 Chrome 验收](../../../docs/桌面浏览器验收.md)使用本地模式，双策略共六轮通过。前端 18 项、类型检查与生产构建通过。

在仓库根目录使用 Python 3.12。工作台验收需要已导入的三城快照。指定新的输出路径，避免覆盖历史运行。

~~~powershell
python -m pytest -q backend/tests/test_day11.py backend/tests/test_snapshot_replay.py
python -m experiments.verify_workspace --output "experiments/results/raw/local-$([guid]::NewGuid()).json"
~~~

以下两条实验命令会计费。需安装锁定的 DSH 依赖，配置本机 DEEPSEEK_API_KEY。仅在计划复测时运行。

~~~powershell
$env:ENABLE_DSH = "1"
try {
  python -m experiments.runner --mode dsh --allow-paid --cross-store-only --output "experiments/results/raw/cross-$([guid]::NewGuid())"
  python -m experiments.verify_workspace --allow-paid --output "experiments/results/raw/workspace-$([guid]::NewGuid()).json"
} finally {
  Remove-Item Env:ENABLE_DSH -ErrorAction SilentlyContinue
}
~~~

完整原始报告仅保存在被 Git 忽略的 raw 目录。跨店摘要保留原报告摘要、业务校验与用量，工作台摘要保留示例、阶段名称、检查结果、首选编号和排序摘要，不含评论原文、完整模型输出和会话凭据。
