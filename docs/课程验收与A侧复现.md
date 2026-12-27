# 课程验收与 A 侧复现

依据任务书第 3–8 页。动态调度 30 分、证据链与讨论控制 25 分、对照实验 15 分。答辩抽查要求更换输入、独立交付、回查证据和展示实际修订。地图和界面复杂度没有独立分值。

## 1. 集成验收总表

2026-12-28，A 侧 day8 集成工作树。以下是该版已有运行记录。不同测试覆盖范围有重叠，不累加成总案例数。

| 验收范围 | 实测 | 复核入口 |
|---|---|---|
| 后端 | 154 项通过，1 条依赖弃用警告 | [测试目录](../backend/tests/) |
| 前端 | 7 项通过，类型检查和生产构建通过 | [启动与测试](../frontend/README.md) |
| 浏览器 | 无头 Chrome 验证多轮、最近会话、四角色单独执行、证据、分页、409 与过敏空榜。Day 8 新增逐角色用量和刷新恢复检查 | [工作台](../frontend/src/Workspace.tsx) |
| 历史快照 | 8 场景各 10 个种子。两次新版摘要一致，按旧格式复核与 day7 摘要相同 | [回放说明](折中排序与分阶段检索.md) |
| 调度回放 | 同一上海需求三个版本分别走两种策略，六轮均与冷启动结果一致 | [调度记录](第7天纠错与增量重算.md) |

完整回归需要三城快照及根目录的 DSH 依赖。套件中的 DSH 测试使用本地回环响应。缺依赖时查看跳过项，报告中单独标出。以下命令从仓库根目录执行。

```powershell
python -m pytest -q -rs backend/tests --basetemp=".pytest_cache/run-$([guid]::NewGuid())"
Push-Location frontend
node --test rules.test.mjs session.test.mjs
corepack pnpm@11.28.5 build
Pop-Location
python -m backend.tests.replay_day7
python -m backend.tests.replay_hybrid --workers 3
```

## 2. A 侧独立与局部链路验收

从仓库根目录使用 Python 3.12 和项目测试依赖。无需真实快照、模型密钥或前端。独立调用只运行指定角色。预设用例及判定在 [a_acceptance.py](../experiments/cases/a_acceptance.py)，输入来自 [day1.json](../backend/tests/fixtures/day1.json)。

```powershell
python -m experiments.cases.a_acceptance restaurant
python -m experiments.cases.a_acceptance recommendation
python -m experiments.cases.a_acceptance restaurant --budget 120
python -m experiments.cases.a_acceptance recommendation --budget 70
python -m experiments.cases.a_acceptance all
python -m pytest -q backend/tests/test_acceptance.py
```

默认独立任务使用 80 元预算。Agent 2 应返回 s80、待核实 s0，安静引用 2 和 3。Agent 3 独立读取固定洞察，s80 得 100 分。换输入时输出 MANUAL，120 元检索应新增 s100，70 元评分应淘汰 s80。固定洞察中的 filtered 可能包含预筛门店，但没有为这些店采集评论，单独复算不能扩大正式召回。报告路径为 experiments/results/raw/，同名文件重跑会覆盖，正式实验须另行归档。

### 合成案例结果

此脚本独立验收角色 2 和 3，两项都通过。浏览器四角色调用另计。以下为合成数据上的业务链回归，未调用 LLM，输入输出 Token 和模型调用均为 0。单项记录与联动案例用 case 区分。

| 案例 | 观察结果 | 最终可定位且有确定判断的偏好项 |
|---|---|---|
| normal | s80 入榜，s0 待核实 | 2/2 |
| budget_change | 80 调至 120，新增 s100，保留 s80 评论 2 和 3，s100 缺安静证据 | 3/4 |
| weights | 同一洞察复算，甲的本帮菜和海景权重由 1:3 改为 3:1，群体分 43.75 → 81.25 | 2/3 |
| cross_store | 在评分前回查发现评论 4 属于 s100，丢弃受污染副本，重查后评分 | 2/2 |
| wrong_aspect | 把安静特征错标为口味，评分拒绝并要求 restaurant 返工，重查后评分 | 2/2 |

从 all.json 的 trace 按 business_id 定位最终引用，使用 events 中的输入、输出、触发原因和处理动作回溯，按 review_id 到合成样例核对原文。change 记录失效项、保留和变化的候选。相同引用可来自重新检索，只有权重案例复用整个洞察。match_audit 按入选商户、成员、正权重偏好逐项计数。仅计来源字段可定位、归属正确且判定非 UNKNOWN 的项。它不评价评论语义正确性，也不覆盖整个系统的调度与约束判断。

## 3. 现场演示与判定

| 输入或操作 | 应观察到的结果 |
|---|---|
| 首页选择“朋友聚餐”并发送 | 上海上限 80 元，抽样 200 家，首选 564544。打开详情可回查引用评论 |
| 提交“人均上限调整到120元” | 抽样 100 家，其中沿用 71 家分析，首选 1897951 |
| 再提交“甲把安静权重改为4” | 沿用 100 家分析，动态调度 3 个任务，固定轮询 4 个任务。切换策略须新建会话 |
| 新建“偏好不同” | 两位成员分别得分，展示冲突与取舍。已核验的等待状态仍显示结果 |
| 新建“过敏与忌口” | 正式 0、待核实 23、淘汰 2183。抽样店的菜名提示不能证明过敏安全 |
| 在已核验会话单独执行四个角色 | 每次追加 single_agent 记录，群聊排名不被覆盖 |

以上数字对应 A 本地历史快照、默认种子和本轮实现。完整合格池与最终抽样数不同，预算放宽后可能更早找到匹配而停止扩样。模拟页只用于独立交互演示。

## 4. 课程对照实验更新

2026-12-28 已用 [Day 8 统一运行器](第8天统一运行器与成本统计.md)完成下列三组离线对照，两个哈希种子各六次通过。线上模型实测与正式归档仍需分开记录。

| 独立场景 | 对照设计 | 判定依据 |
|---|---|---|
| 正常协作 | 相同需求、相同快照，各策略从空会话开始 | 核验通过，首选依据可回查 |
| 用户改变条件 | 两种策略都按同一顺序修改上限和权重 | 比较重查、复用、任务数和全量重算一致性 |
| 讨论中出现错误 | 在隔离测试中于首次核验前注入同一跨店错引 | 能否识别、撤回、定向修复并复核，错误是否进入最终结果 |

Day 7 的六轮调度回放只覆盖第二类的版本变化。历史快照的 80 组回放验证抽样和排序。两者均不能替代上述三类独立实验。故障注入示例见 [test_day7.py](../backend/tests/test_day7.py)。

每例记录 case、策略、角色、输入、预设通过条件、实际结果、证据编号、调度依据、修订、终止原因、耗时、模型调用与 Token。逐项说明未采集的指标。保留四个角色的独立换输入记录。正式归档前确认实验版本、数据使用范围和模型费用。
