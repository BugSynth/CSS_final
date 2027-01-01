# Day 26 单独执行与 Chrome 回环

[五轮三城回归](cities.json)与 Day 22 的正式榜摘要、首家、复用数和角色路径一致。桌面本地工作流四个角色逐个执行，需求试改 120 元后群聊保留 80 元和首选。结构化产物默认折叠。另以本机模拟提供方驱动真实 DSH、FastAPI 与 Chrome，验证四角色技能折叠、导出日志中的技能与回复数、原文和调试标记未进入导出、需求试改与群聊隔离。模拟回执不计入付费统计。

在仓库根目录用装有 Playwright 的 Python 运行，$py 指向后端 Python，DSH_NODE 指向 Node 24，需已构建 frontend/dist。

```powershell
python -m experiments.desktop_workflow --backend-python $py
python -m experiments.desktop_workflow --backend-python $py --loopback
python -m experiments.desktop_cities --backend-python $py --output experiments/results/raw/fresh-cities
& $py -m pytest -p no:cacheprovider -q
& $py -m experiments.verify_release
```

后端 307 项通过，Starlette 测试客户端 1 条弃用警告。历史归档与独立验收通过。前端 28 项测试、类型检查、生产构建通过。单独角色的本次用量仅随响应返回，过往运行的事件不能恢复该用量。详见[接口](../../../docs/技术框架冻结.md#单独角色计量)。
