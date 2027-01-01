# Day 20 多轮需求

6230ae5 上新增固定测试首次 3/22 通过，失败 19 项。修复后新集 22/22，与原需求和技能测试合跑 58/58。模型由固定响应代替，没有外部费用。撤销只作用于软偏好，冲突的硬限制保留。详见[规则和边界](../../../docs/需求技能.md)。

```powershell
python -m pytest -p no:cacheprovider backend/tests/test_day20.py backend/tests/test_requirement.py backend/tests/test_requirement_skills.py -q
```
