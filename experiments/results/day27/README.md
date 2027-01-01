# Day 27 追问与分发检查

复现了首轮模型只列成员、遗漏显式偏好，否定忌口仍返回限制，修改预算后未决名单直接消失，以及“十一人”按“一人”均摊。新增模拟模型和本地单测覆盖修复。运行 python -m pytest -p no:cacheprovider backend/tests/test_multiturn_scope.py -q。工作台新增保留原名单、保留原预算的草稿选项，不自动发送。

项目运行以源码目录为准。pyproject.toml 补列两个 Skill 目录下的 Markdown。Python wheel 仅用于验证 Python 包资源，完整工作台还依赖仓库中的数据清单、测试样例、前端构建、快照和 DSH。
