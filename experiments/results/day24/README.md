# Day 24 两条多轮增量

[固定合成输入与检查](../../skill_updates.py)使用本地上轮三人合计 301 元均摊，分别测试小王退出后两人上限 150.50 元，以及去掉小王火锅偏好并给小李添加不吃川菜。两例均须保留小周花生过敏。对照完整成员结构、城市、预算和下一动作。[脱敏逐项记录](updates.jsonl)本地 2/2、官方 DeepSeek Flash 2/2，均无中断。后端 306 项通过。

| 模型增量 | 耗时 ms | 输入 | 输出 |
|---|---:|---:|---:|
| 退出与均摊 | 3976 | 219 | 118 |
| 撤销与新增限制 | 4178 | 226 | 236 |

本轮与 [Day 21](../day21/README.md) 合计 10 次模型回复、4 次工具调用、输入 2647、输出 1207，共 3854 Token。三次业务请求各自计时共 28102 ms。未核账单。每例仅一次，不代表总体准确率。

```powershell
python -m pytest -p no:cacheprovider backend/tests/test_multiturn_scope.py backend/tests/test_day20.py -q
python -m experiments.skill_updates --out experiments/results/raw/updates-new.jsonl
```

付费复测需 ENABLE_DSH=1 并追加 --allow-paid，输出路径必须不存在。先跑两条本地，任一未通过即停。
