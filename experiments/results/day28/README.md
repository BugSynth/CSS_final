# Day 28 同机隔离复现与 Windows 数据库权限

从 A 的 4f8d60e 导出已提交源码目录与锁文件，未引入工作台凭据、会话库、旧虚拟环境和 node_modules。原始资料来自已有三城数据。本轮在同一隔离目录加入导入修正、错误提示、回执核对脚本及测试后重新验证。属于同一台 Windows 机器的独立目录实测，不能代替异机验收。

## 结果

| 检查 | 观测 |
|---|---|
| Python | 3.12.8，uv 0.11.26，离线冻结安装 19 个依赖，uv pip check 通过 |
| 打包 | 用已有构建工具构建 wheel，10 份 SKILL.md 全部存在。完整部署仍以源码为准 |
| Node | 24.22.3，pnpm 11.28.5，分别安装根目录 657 包与前端 22 包。默认离线缓存缺包，显式指定本机已有 store 解决，没有下载 |
| 三城 | 上海 16672、北京 12511、成都 1601 家，评论 1610532 条。两次导入均为 915976192 字节，SHA256 为 6c3283cc3f6153d3d311525c992a8ad188467f569fa033bddd1d81f7fc440c81 |
| 回归 | 补丁前后端 322 项，补丁后 325 项全部通过。Starlette 的 BlockingPortal 别名有一条弃用警告。前端 29 项、TypeScript 与生产构建通过 |
| 课程 | 四角色 8/8，历史合成双策略 6/6，当前 v3 16/16，回放摘要与归档相同 |
| 工作台 | 隔离启动、健康 200 和关闭通过。Chrome 三城修正后 5/5，跨页收藏与地图、四角色抽测、真实 DSH 本机回环和日志导出均通过。没有付费请求 |

## 导入故障

[原始失败与复测摘要](desktop.json)分别保留 before 和 after。首轮三个城市均在检索两次后停止，没有推荐。导入账户的直接会话可完成，浏览器验收进程使用同一 Python 路径只读打开 SQLite 则报 unable to open database file。旧成品的 Windows ACL 受保护，没有继承项。将暂存位置改为目标目录本身，关闭 SQLite 后执行原子替换，异常清理只处理新建的暂存文件。再次重建后成品可继承目标目录权限，浏览器验收环境只读查到 30784 家。复测正式榜、角色路径和复用数与 Day 22 一致。两次都没有改动原工作树中的数据文件。

## 复现

在新目录中使用从 Git 导出的源码。以下命令假设已有离线依赖缓存、原始资料路径 $raw、Node 24、uv 和安装了 Playwright 的 $browserPython。Windows 下如缓存路径不同，可给 pnpm install 指定 --store-dir。导入会替换当前目录的派生库。只在独立副本运行。

```powershell
uv sync --offline --frozen --extra test --python 3.12
uv pip check --offline
$py = (Resolve-Path .venv/Scripts/python.exe).Path
corepack pnpm@11.28.5 install --offline --frozen-lockfile --ignore-scripts
Push-Location frontend
corepack pnpm@11.28.5 install --offline --frozen-lockfile --ignore-scripts
node --test *.test.mjs
corepack pnpm@11.28.5 build
Pop-Location
& $py -m backend.app.services.dianping --raw $raw
& $py -m pytest -p no:cacheprovider -q
& $py -m experiments.verify_release
& $py -m experiments.verify_skills
& $browserPython -m experiments.desktop_cities --backend-python $py --output experiments/results/raw/isolated-cities
& $browserPython -m experiments.desktop_workflow --backend-python $py
& $browserPython -m experiments.desktop_workflow --backend-python $py --loopback
```

verify_skills 重跑合成 v3，并核对归档的桌面摘要与付费计量。它不会启动浏览器或向官方模型发请求。新代码只校验已归档样例，实际账单和组队确认仍需单独核对。
