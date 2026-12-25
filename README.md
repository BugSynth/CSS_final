# 多智能体多人聚餐推荐系统

## B 端开发入口

[第 6 天四角色业务工具与证据回查](docs/第6天业务工具与证据回查.md)已接通 DSH 和真实业务工具。启动 FastAPI 后打开 /inspect 查看商户、评论及任务。默认使用本地模式，线上模式需显式启用。

[第 4、5 天会话调度与独立核验](docs/第4至5天会话与核验.md)已支持本地四角色流程。创建会话时在 JSON 中指定 `"mode": "local"`，使用三城快照和持久会话，无需模型密钥。省略 mode 仍使用第 2 天固定样例。

[第 3 天 Agent 1 联调](docs/第3天需求解析.md)支持独立解析多人需求、预算追问与起点校验。默认保留固定样例，离线解析使用 `mode=local`，启用模型后可选 `mode=dsh`。

第 2 天的六个接口已提供固定响应。按[接口联调说明](docs/第2天接口联调.md)启动本地服务，或直接使用 [OpenAPI](docs/openapi.json)。联调无需密钥、Node 和真实数据库。

查看[十天计划与明日任务](docs/十天开发计划.md)、[第 1 天验证记录](docs/第1天验证记录.md)、[公共数据结构](backend/app/schemas/contracts.py)和[合成样例](backend/tests/fixtures/day1.json)。仓库根目录使用 Python 3.12 和约定的 Node、pnpm 版本。

```powershell
python -m pip install -e ".[test]"
python -m pytest -q backend/tests
pnpm install --frozen-lockfile --ignore-scripts
pnpm run dsh:version
```

联网验证需在环境变量或本地 `.env` 设置 `DEEPSEEK_API_KEY`。在根目录运行 `python -m backend.tests.harness.check_dsh` 将调用 DeepSeek 并产生模型费用。该验证通过 FastAPI TestClient 调用 DSH，业务工具使用合成返回值。日常 pytest 不调用模型。

A、B 共用[原版大众点评 Dianping Review Dataset](https://yongfeng.me/dataset/)的三城历史快照。当前已实现 SQLite 导入、商户与评论只读回查。Agent、调度、API 和前端按[技术框架](docs/技术框架冻结.md)并行开发。高德 API 作为可选实时补充，尚未接入，快照构建和测试无需网络或密钥。

## 构建数据

1. A、B 分别从[作者网盘](https://pan.baidu.com/s/1dDxkY0x)获取 dianping.zip，提取码 `t23c`，解压密码 `yongfeng.me`。原包和解压目录保存在仓库外。使用含 businesses.txt、reviews.txt、city.txt、readme.txt 的目录。
2. 按[环境说明](docs/环境版本确认.md)使用 Python 3.12.8。在仓库根目录执行下面的 PowerShell 命令，将示例目录替换为实际路径。也可通过 `--raw` 直接指定目录。
3. 导入器对照[版本清单](data/manifests/dianping.json)校验每个输入文件，检查三城统计，成功后替换 `data/processed/dianping.sqlite3`。该文件约 916 MB，不随 Git 同步。重新导入前关闭占用旧文件的连接。

```powershell
conda activate CCS_final_py312
$env:DIANPING_DIR = 'D:\datasets\dianping'
python -m backend.app.services.dianping
```

| dianping-cn-v1 | 基础候选 | 非空评论 |
|---|---:|---:|
| 北京 | 12,511 | 639,286 |
| 上海 | 16,672 | 911,012 |
| 成都 | 1,601 | 60,234 |
| 合计 | 30,784 | 1,610,532 |

运行 `python -m pytest -q backend/tests` 即可用合成样例测试，无需原包。原始物理行号作为 review_id，不能对原文件排序、转码或删除表头。商户 ID 为字符串。业务调用规则见[技术框架第 8 节](docs/技术框架冻结.md)。

## 协作与来源

## 双方同步前检查

双方可用同一份合成样例开发接口。第 1 天已提供 DSH 能力验证入口与外部路由规则。第 2 天的 FastAPI 服务支持会话、事件轮询和单角色调用，真实模型与评分工具按十天计划逐步接通。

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
