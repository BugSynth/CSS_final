# Day 21 业务技能

新增[六份业务技能](../../../backend/app/skills/business/)，[路由与工具边界](../../../docs/需求技能.md#业务角色)。后端 287 项通过，包括本地假模型、真实 DSH 回环、伪造参数和步骤、核验摘要丢失与跨店返工。初次回环的进度泄露断言命中技能标识中的 ranking，改用 grounded-decision 并保留原断言。

[本轮唯一一组真实会话及其本地对照](smoke.jsonl)使用原双策略实验 normal 合成样例和历史计分配置，动态调度。两行各 7 项通过，首选 s80，业务产物摘要相同。DeepSeek Flash 用时 19,948 ms，角色累计 19,872 ms，8 次模型回复，工具 4 次，输入 2,202、输出 853 Token。中断与业务失败均无，账单金额未知。未混入 Day 19 记录。只验证一次正常流程，不能推断总体成功率或真实快照模型表现。

```powershell
python -m pytest -p no:cacheprovider backend/tests/harness backend/tests/test_business_skills.py -q
python -m experiments.skill_smoke --out experiments/results/raw/skills-local.jsonl
```

仅在需要付费复测时设置 ENABLE_DSH=1 并为第二条命令增加 --allow-paid，指定另一个尚不存在的文件。脚本先跑本地，失败不联网。外部只执行一次合成群聊，工具只传汇总。
