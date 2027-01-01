# V3 与 V4 离线配对实验

**建议保留 V3。** 两版在同一批已核验的餐厅中选择首选。按 V3 的共同口径，V4 在三组用例中都减少了明确偏好全部得到支持的次数。实验只比较离线排序，未接入正式产品，也未测量真实用户满意度。

| 样本 | 可比较首选的组数 | V3 全匹配 | V4 全匹配 | 明细 |
|---|---:|---:|---:|---|
| 历史 80 组 | 60 | 50 | 40 | [历史配对](original/results/historical80.csv) |
| 网页 9 个示例 | 8 | 8 | 6 | [网页配对](original/results/web9.csv) |
| 新增 12 条需求 × 5 个种子 | 60 | 59 | 53 | [新增配对](validation/results/paired60.csv) |

历史组另有 10 组追问和 10 组过敏待核实。网页另有 1 组过敏待核实。这些组单独检查保护规则。新增需求的[评论过滤敏感性检查](validation/sensitivity/paired60.csv)沿用同一批 60 组，不重复计入样本量。

- [历史与网页试验报告](original/报告.md)记录评分规则、指标去重、备选差异及限制。
- [新增 60 组验证报告](validation/实验报告.md)记录价格对照、留出评论检查及过滤误判。[试验计划](plan.json)固定需求、种子和评分脚本摘要。
- [A 表](validation/blind/A.csv)和 [B 表](validation/blind/B.csv)分别包含 7 组待评样例，尚无人工结论。请独立填写副本后再查看 [对照表](validation/blind/key.csv)。

## 复现

在仓库根目录运行。实测 Python 3.12.3。以下命令均离线执行，复算文件写入临时目录。

### 仅使用公开归档

~~~sh
python -B experiments/results/v4-pilot/replay.py
~~~

使用标准库核对 [SHA256SUMS](SHA256SUMS)，从逐组记录重新计算历史、网页、新增和敏感性检查的总体指标。此步骤不重新检索或排序。

### 从三城历史库重建

准备独立的基线工作树，安装基线项目依赖，将已有三城快照放在该工作树的 `data/processed/dianping.sqlite3`。快照 SHA-256 为 `ad3de41d6f2372846f98e0759fe60b282973ab0bb2b00997bc82a3cf58cd7b3e`。基线的受版本控制文件须保持干净。以下命令使用当前归档中的脚本读取基线。

~~~sh
git worktree add --detach ../css-v3-base cabef815a8d254c2fb3a0d6d6665d759df0723be
# 在 ../css-v3-base 中准备上述快照，使用装有基线依赖的 Python 运行
python -B experiments/results/v4-pilot/replay.py --repo ../css-v3-base --workers 3
~~~

脚本依次生成历史与网页、验证、过滤修正三份输入，核对解压后字节的 SHA-256，再重算并逐字节比对 14 份 CSV 和 JSON。三份输入摘要分别记录在[首轮汇总](original/results/summary.json)的 `source`、[验证汇总](validation/results/summary.json)和[敏感性汇总](validation/sensitivity/summary.json)的 `input_sha256` 中。

如已有本地输入，可将 `frozen.json.gz`、`inputs.json.gz` 和 `check.json.gz` 放在同一目录，执行 `python -B experiments/results/v4-pilot/replay.py --inputs 目录路径` 跳过提取，直接核对输入并重算。公开归档不含数据库、原始评论或这三份完整候选统计包。
