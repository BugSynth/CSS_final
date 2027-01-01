# Day 22 桌面工作台与课程复核

[本地 Chrome 五轮](desktop.json)均通过。只读库上海 16,672、北京 12,511、成都 1,601 家，评论 1,610,532 条。上海首轮 300 家正式入选，改上限复用 197 家，改权重复用 280 家并跳过检索。桌面另测 1366×768 和 1440×900，均摊草稿确认、详情评分和正向引用、跨页收藏、位置点选及详情、刷新恢复、移除和会话隔离均通过。未联网取地图瓦片。桌面首轮超时、限流、断流及追加超时、断流、版本冲突共 6 项模拟通过。

后端 Python 3.12，浏览器脚本使用另装 Playwright 且能启动 Chrome 的 Python。从仓库根执行，$py 为后端 Python.exe。Windows 工作台无浏览器启动两次，健康检查 200，已正常关闭。启动前请确认没有正在使用的工作台实例。

```powershell
python -m experiments.desktop_cities --backend-python $py --output experiments/results/raw/desktop-fresh
python -m experiments.desktop_errors --backend-python $py
python -m experiments.desktop_workflow --backend-python $py
& $py -m experiments.verify_release
& $py -m experiments.defense --output experiments/results/raw/defense-fresh.json
& $py -m backend.workbench start --no-browser
& $py -m backend.workbench stop
```

四角色独立验收 8/8，离线双策略 6/6，历史归档校验通过。群聊返工追踪通过。verify_release 的 online 和 retest 统计来自历史档案。本阶段外部模型调用 0。前端 26 项测试、类型检查及生产构建通过。
