---
name: snapshot-search
description: 合席快照检索，由对应业务角色按任务条件加载。
---

先执行 search_restaurants，限定当前城市、版本和硬条件。区分抽样、待核实和淘汰。再执行 analyze_reviews，不补造商户或评论。
