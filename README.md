# 合席 · 多智能体多人聚餐推荐系统

四个角色依次解析多人需求、检索餐厅和评论、计算群体推荐、独立回查证据。用户可以继续修改条件，或指定角色单独执行。当前集成版默认使用北京、上海、成都的大众点评历史快照，价格和营业信息仅供课程研究。

Windows 工作台右上角「设置」可以启用本机 DeepSeek 配置或临时输入密钥。点「收藏」可跨页选择最多六家餐厅，比较价格、偏好和位置。点击「对比本页位置」可比较餐厅间的直线距离。点击推荐餐厅，展开「查看位置」后可打开高德地图。详见[工作台说明](frontend/README.md)和[桌面验收记录](experiments/results/day15/README.md)。

新聚餐检测到 DeepSeek 已启用时优先「AI 多智能体」，提交或单独执行按量计费。可选「离线规则」或打开「模拟演示」。运行模式与动态或固定调度可以分别选择。详见[运行模式、验收证据与下一阶段](docs/运行模式与下一阶段.md)。

| 想完成的事 | 入口 |
|---|---|
| 核对角色判断与补证 | [三城库独立调用](experiments/results/day30/README.md) · [三组配对与补证对照](experiments/results/day31/README.md) · `python -m experiments.verify_judgments` |
| 了解需求 Skill 与增量修改 | [技能说明](docs/需求技能.md) · [DeepSeek 对照记录](experiments/results/day19/README.md) |
| 启动并试用 | [前端启动与演示](frontend/README.md) · [环境版本](docs/环境版本确认.md) |
| 找代码和数据结构 | [技术框架与目录](docs/技术框架冻结.md) · [公共模型](backend/app/schemas/contracts.py) · [OpenAPI](docs/openapi.json) |
| 追踪一轮请求 | [流程、分工和纠偏](docs/项目流程与双人分工.md) · [调度回放](docs/第7天纠错与增量重算.md) |
| 理解门店去留与得分 | [检索](docs/餐厅检索与抽样.md) · [多人评分](docs/多人偏好评分.md) · [分阶段检索和排序](docs/折中排序与分阶段检索.md) |
| 查看实验报告 | [评分对照、双策略实验与评论补充回放](experiments/results/README.md) |
| 复核进度和未完成项 | [验收记录与实验清单](docs/课程验收与A侧复现.md) · [原十天计划](docs/十天开发计划.md) |

## A 侧当前验收

- [四角色技能与多轮更新](docs/需求技能.md)包含按需路由、增量校验、旧提示配置和已知局限。工作台的「本轮执行」和「完整流程与日志」可查看技能。单独运行支持在保留群聊原结果的同时试改需求。
- [八组 v3 双策略](experiments/results/day25/README.md)覆盖均摊、过敏、跨店引用、分数和理由纠偏。运行 `python -m experiments.verify_skills` 可离线复算本轮模型用量并比对 v3 回放，不向模型发请求。
- [最新隔离复现](experiments/results/day28/README.md) · [桌面与独立角色](experiments/results/day26/README.md) · [实验全索引](experiments/results/README.md)

## Windows 工作台

前端构建和三城快照就绪后，在仓库根目录运行 `python -m backend.workbench start`。浏览器打开 [合席工作台](http://127.0.0.1:5177/)，可用 ?mode=local 指定离线规则。结束演示运行 `python -m backend.workbench stop`。详见[启停与独立环境复现](docs/Windows启停与独立复现.md)。开发热更新仍按下方两个终端的方式启动。

## Day 13 课程验收入口

[设计与实验报告](docs/设计与实验报告.md) · [任务书逐项核对](docs/课程验收与A侧复现.md) · [十分钟演示](docs/课堂演示与换输入.md) · [单项到群聊的运行记录](experiments/results/day13/trace.json)

在项目 Python 环境中运行 `python -m experiments.defense --role verification --changed`，可单独核验跨店错引。再运行 `python -m experiments.defense` 查看完整纠偏记录。两条命令只使用合成数据，无需 API 密钥。

## Day 12 三城桌面验收

[三城与多轮记录](experiments/results/day12/README.md) · [课堂演示与换输入](docs/课堂演示与换输入.md)

北京、成都各一轮，上海连续三轮。在线组与本地组的完整排名摘要、角色顺序和复用数逐轮一致。调权重后复用 280 家分析，跳过检索，重新推荐和核验。另用模拟响应验证超时、限流和断流。日常回归可只核对脱敏档案，无需调用付费服务。

## Day 11 联调

[实验记录与复现命令](experiments/results/day11/README.md)涵盖两项 DeepSeek Flash 验证。合成快照跨店纠偏通过 1/1 对。正式 v3 上海示例的本地与线上正式榜均为 300 家，排序摘要一致。后端 219 项、前端 18 项通过。三城库独立导入时可使用[跨库对照](experiments/results/score6040/options.md#独立导入的三城快照)。

## 交付后更新

[四角色联合验收](docs/课程验收与A侧复现.md)已接入 A 的桌面工作台及独立验收记录。运行下方复现命令即可检查双方原始档案和各角色的默认、变化输入。

[会话与证据一致性](docs/会话与证据一致性.md)记录核验前隐藏草稿、快照变更处理、并发读取和两版接口耗时对照。

[核验角色故障修复与验收](docs/核验角色故障修复与验收.md)说明摘要中断时的回执校验、失败拦截与线上实测结果。

[需求解析修复与性能对照](docs/交付后优化与对照.md)涵盖多人忌口、预算硬上限、评论批量读取和模型故障分类。下方第 10 天文档记录原始验收基线。

## Day 10 交付与复现

[最终验收报告](docs/第10天交付与复现.md) · [Day 9 线上与离线对照](docs/第9天双策略对照与独立验收.md) · [脱敏归档](experiments/results/day9/)

在仓库根目录使用 Python 3.12 和 uv（实测 0.11.26）。以下命令按 [uv.lock](uv.lock) 创建独立环境，重跑三例双策略、四角色独立测试，并核对 OpenAPI 和历史实验记录。不需要数据库、Node 或模型密钥。首次安装需要下载依赖。

```powershell
uv sync --python 3.12 --locked --extra test --no-install-project
.\.venv\Scripts\python.exe -m experiments.verify_release
```

预期本地摘要以 `79e245e5` 开头，`joint_acceptance` 覆盖 4/4 角色、8/8 项通过，归档首轮线上核验 5/6、跨店单独复测 2/2。检查程序不会重新调用线上模型。完整测试、生产构建与演示见[验收步骤](docs/第10天交付与复现.md)。

## Day 8 双策略对照

[三组用例与复核记录](docs/第8天统一运行器与成本统计.md)覆盖正常推荐、预算变化和跨店纠偏。用已安装项目依赖的 Python 从根目录运行以下命令即可复现，不需要历史快照或模型密钥。输出目录含 report.json 和 usage.json，原始记录保留在本地。

```powershell
.\.venv\Scripts\python.exe -m experiments.runner --output "experiments/results/raw/day8-$([guid]::NewGuid())"
```

## 从本地快照启动

在仓库根目录运行。已有依赖和数据库时，直接启动两个终端中的服务。两个 Node 项目各自使用锁文件，根目录依赖用于 DSH 和相关回环测试。

```powershell
# 首次准备
uv sync --python 3.12 --locked --extra test --no-install-project
corepack pnpm@11.28.5 install --frozen-lockfile --ignore-scripts
Push-Location frontend
corepack pnpm@11.28.5 install --frozen-lockfile --ignore-scripts
Pop-Location
Test-Path data/processed/dianping.sqlite3
```

缺少数据库时先按下节构建。终端一运行后端。

```powershell
.\.venv\Scripts\python.exe -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8017
```

终端二从根目录进入前端并指定代理目标。

```powershell
Set-Location frontend
$env:HEXI_API = "http://127.0.0.1:8017"
corepack pnpm@11.28.5 dev --host 127.0.0.1 --port 5177 --strictPort
```

打开[合席首页](http://127.0.0.1:5177/)，选择“朋友聚餐”并发送。依次提交“人均上限调整到120元”和“甲把安静权重改为4”，在执行轨迹中查看任务变化。也可打开[后端联调页](http://127.0.0.1:8017/inspect)或[健康检查](http://127.0.0.1:8017/api/health)。

| 入口 | 数据与调用方式 |
|---|---|
| React 首页 | 显式提交 `mode=local`，请求 FastAPI 和 SQLite，不需要模型密钥 |
| [模拟演示](http://127.0.0.1:5177/?demo) | 仅前端合成样例，允许编辑条件和查看模拟版本 |
| API 省略 mode | 使用后端合成样例，如 `{"message":"normal"}` |
| API 指定 `mode=dsh` | 需显式启用并配置密钥，可能产生费用。见[业务工具与证据回查](docs/第6天业务工具与证据回查.md) |

## 构建数据

1. A、B 分别从[作者网盘](https://pan.baidu.com/s/1dDxkY0x)获取 dianping.zip，提取码 `t23c`，解压密码 `yongfeng.me`。原包和解压目录保存在仓库外。使用含 businesses.txt、reviews.txt、city.txt、readme.txt 的目录。
2. 按[环境说明](docs/环境版本确认.md)使用 Python 3.12 项目环境。在仓库根目录执行下面的 PowerShell 命令，将示例目录替换为实际路径。也可通过 `--raw` 直接指定目录。
3. 导入器对照[版本清单](data/manifests/dianping.json)校验每个输入文件，检查三城统计，成功后替换 `data/processed/dianping.sqlite3`。该文件约 916 MB，不随 Git 同步。重新导入前关闭占用旧文件的连接。

```powershell
$env:DIANPING_DIR = 'D:\datasets\dianping'
.\.venv\Scripts\python.exe -m backend.app.services.dianping
```

| dianping-cn-v1 | 基础候选 | 非空评论 |
|---|---:|---:|
| 北京 | 12,511 | 639,286 |
| 上海 | 16,672 | 911,012 |
| 成都 | 1,601 | 60,234 |
| 合计 | 30,784 | 1,610,532 |

运行 `.\.venv\Scripts\python.exe -m pytest -q -rs backend/tests` 可用合成样例测试，无需原包。没有历史快照时跳过两项依赖该库的过敏测试。原始物理行号作为 review_id，不能对原文件排序、转码或删除表头。商户 ID 为字符串。业务调用规则见[技术框架第 8 节](docs/技术框架冻结.md)。

## 双方同步前检查

先核对 [API 定义](backend/app/schemas/api.py)、[合成样例](backend/tests/fixtures/day1.json)和[验收范围](docs/课程验收与A侧复现.md)。本地快照回放、模拟模型回环和线上模型运行分别记录。

提交前双方分别确认以下内容。

- `python --version` 满足 `>=3.12,<3.13`，并运行 `python -m pytest -q backend/tests`
- Node 为 24.22.3，或满足 DSH 明确范围的 `>=26.13.1`
- pnpm 为 11.28.5，或项目锁定的同一 11.x 版本
- `git diff --check` 通过，`git status --ignored` 确认原始数据、数据库、日志和密钥被排除
- 公共 Schema、接口和 `data/manifests/dianping.json` 发生变化时，在同一提交中更新样例与说明

依赖版本相同是可复现验收的要求。满足兼容范围的版本只适用于明确写入文档并通过完整测试的情况。

## Git 提交流程

双方各自使用带前缀的功能分支，A 使用 `a/<模块>-<任务>`，B 使用 `b/<模块>-<任务>`。禁止直接向 `main` 推送业务代码。功能完成后推送自己的分支并创建 Pull Request，另一方检查接口、测试和数据边界后合并。合并后两边删除已完成的功能分支，再从 `main` 拉取最新基线。详细命令和冲突处理见[双人分工](docs/项目流程与双人分工.md)。

- [项目流程与双人分工](docs/项目流程与双人分工.md)规定接口、分支、纠偏与实验验收。
- [数据复核与选型](docs/数据复核与选型.md)说明历史数据边界与高德实时扩展。
- [原版调查](docs/大众点评原版调查.md)记录学术使用说明、论文引用、校验结果与筛选口径。评论年代为 2003–2012，不能据此判断当前营业状态。
- 仅提交源码、版本清单、文档和合成样例。原始数据、派生库、真实评论、日志、个人路径、工具包和密钥不提交。

## Day 30 角色判断

「展开分工」可查看检索依据、成员区间、独立核验与实际下一步。AI 模式可以申请一次同店补证。模型不能直接改分、放行失败草稿或解除过敏待核实。详见[判断协议](docs/需求技能.md#day-30-角色判断)。
