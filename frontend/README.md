# 合席 · 多人聚餐工作台

A 维护此目录。前端使用独立 package.json 和 pnpm-lock.yaml。按仓库环境约定启用 Node 24.22.3 和 pnpm 11.28.5，在 frontend 目录运行以下命令。

```powershell
corepack pnpm@11.28.5 install --frozen-lockfile --ignore-scripts
```

## 本地会话

在集成仓库根目录用项目 Python 环境启动服务，确认 data/processed/dianping.sqlite3 存在。

```powershell
python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8017
```

另开终端，从仓库根目录进入 frontend，选择后端地址并启动前端。Vite 的开发和预览服务器会代理 /api，未指定 HEXI_API 时使用 http://127.0.0.1:8000。独立部署 dist 时需配置同源 /api 代理。

```powershell
Set-Location frontend
$env:HEXI_API="http://127.0.0.1:8017"
corepack pnpm@11.28.5 dev --host 127.0.0.1 --port 5177 --strictPort
```

[打开本地会话](http://127.0.0.1:5177/)。默认 mode=local，不使用模型密钥。会话提交为同步请求，完成后展示本轮真实事件。四个独立角色沿用当前上下文，追加探测事件，按游标读取新增记录。会话运行中或失败时隐藏推荐。核验 PASS 且仍需确认偏好取舍时保留结果。若请求失败，页面显示错误，不回退到模拟演示。

- 选择朋友聚餐并发送，查看首选店的成员分、引用评论与快照编号。依次输入“人均上限调整到120元”“甲把安静权重改为4”。动态调度第三轮复用 100 家分析，执行 3 个任务。新建会话选择固定轮询，重复输入即可比较。
- 选择偏好不同并发送，查看甲乙分数与追问，回复“接受部分匹配”。在单独运行中逐个选择四个角色，然后打开执行轨迹核对追加事件。单独输出预览最多显示 8000 个字符。
- 选择过敏与忌口，核对空榜自动选中待核实及过敏信息。各组每页 6 家，输入页码按回车跳转。分页在浏览器执行，后端仍传完整结果。预筛阶段未抽样的门店只展示约束和原因。
- 当前标签页在 sessionStorage 保存最近 10 个会话的编号和简短标题。刷新恢复当前会话，最近会话读取各自最新版本。新建聚餐不删除服务端历史。遇到版本冲突后刷新服务器状态，保留输入供核对。
- [模拟演示](http://127.0.0.1:5177/?demo) 沿用独立表单和合成数据，无需后端。此模式的规则和分数仅供交互演示。

展开“本轮执行”可查看角色累计耗时和逐次尝试的模型回复、工具及 Token 统计。单独运行不计入本轮。缺少 usage 的历史会话仍可读取。

## 前端验证

```powershell
node --test rules.test.mjs session.test.mjs
corepack pnpm@11.28.5 build
```
