# yf_dianping 数据集核验记录

核验日期：2026-12-20
**现行方案**　使用[原版大众点评](https://yongfeng.me/dataset/)三城快照。[原包全量核验](大众点评原版调查.md)已确认商户元数据和评论归属。本文仅记录整理版，以下字段缺失与下载状态只适用于该版本。无需合并两版。

## 实测版本与校验

[整理版说明](https://github.com/SophonPlus/ChineseNlpCorpus/blob/master/datasets/yf_dianping/intro.ipynb)提供的[百度网盘分享页](https://pan.baidu.com/s/1yMNvHLl6QYsGbjT7u51Nfg)可访问，未取得原包。以下结果仅针对两处公开镜像合并的 yf_dianping-repacked.zip。文件只在讨论目录保存，未确认再分发或远程模型使用许可。

- [评分评论表](https://huggingface.co/datasets/dirtycomputer/yf_dianping/tree/50cab63d6567d7900287799aff75797d30eb3556)经 hf-mirror 下载，yf_dianping.csv 入包时命名为 ratings.csv。SHA-256 与 LFS 一致，为 f676623ae5d328f3a6afbd707adf2afaad5ec5efce9c0eabd2aac86fbd9be2f8。
- [餐馆表和映射表](https://github.com/bingoo247/dianping-rating-analysis/tree/df1e2166ae014c704e851144d6c2456fa0324dd8/data)均通过 Git blob ID 校验。
- ZIP 共 681,269,524 字节，CRC 与解压流逐文件 SHA-256 校验通过。包 SHA-256 为 b1628fe2a08fb9317c704994dd937e81b5478c6c9154145905168834c7f3c12a。

| 全表检查 | 结果 |
|---|---|
| 餐馆与映射 | 均为 243,247 个唯一 restId，集合相同，34,115 家无名 |
| 评分记录 | 3,293,893 行，412,216 个用户，213,241 家店。按 8 列完整内容查重未发现重复。15 条总体评分为 0，统计 1–5 星时排除 |
| 关联 | 孤立评分 0 行，702,232 行指向无名商户 |
| 评论 | 去首尾空白后 2,979,641 条非空，87 条不足 20 字符，8 条含 Unicode 替换字符 |
| 字符数 | 非空评论 P10 / 中位数 / P90 为 60 / 96 / 274，最长 2,000，无法排除上游截断 |
| 取样 | 178,497 家有名商户有评论，50,910 家有名商户至少有 10 条非空评论 |

评分表比整理版少 1,128,580 行。有效总评分数 3,293,878 与整理版一致，可能过滤了缺总体评分的记录，未确认具体加工过程。整理版示例的餐馆和映射各 20 行均吻合。评分示例按原行号未对齐，按用户、商户与四项评分匹配 9/10，未找到的样例缺总体评分。结果支持开发测试，不能证明两个镜像逐行同源。

建议按快照版本和 CSV 逻辑记录序号生成证据编号，保留 restId 回查，排除无名商户和空评论后取样。环境评分不能证明安静，缺失的城市、价格、坐标和菜系保持未知。

## 1. 可追溯来源

### 原始发布页

Yongfeng Zhang 的公开数据页：

https://yongfeng.me/dataset/

页面明确写明这是从大众点评抓取的用户评论和商户元数据，原始数据包含：

- 3,605,300 条评论
- 510,071 名用户
- 209,132 家商户

页面同时给出 2013 至 2014 年相关论文和百度网盘下载入口。数据页没有给出开放许可证，页面提供的是学术数据下载，不应自动理解为允许公开再分发、上传 GitHub 或发送给第三方模型。

### 中文语料库整理版

SophonPlus/ChineseNlpCorpus 的 datasets/yf_dianping/intro.ipynb 给出整理版说明：

- 243,247 个 restId
- 542,706 个 userId
- 4,422,473 条评分记录
- 4,107,409 条记录含评论文本

整理版把数据改成 MovieLens 兼容格式并做脱敏。它的公开说明列出了下载链接，但没有补充独立的数据再分发许可证。

入口：

https://github.com/SophonPlus/ChineseNlpCorpus/tree/master/datasets/yf_dianping

## 2. 已核实的字段

整理版说明中可确认：

### restaurants.csv

字段：restId、name。

说明中统计约 209,132 个有名称的餐馆和 34,115 个名称为空的记录，总计 243,247 个 restId。

### ratings.csv

字段：userId、restId、rating、rating_env、rating_flavor、rating_service、timestamp、comment。

rating 是总体评分，另外提供环境、口味和服务评分。comment 有约 410 万条非空记录。

### links.csv

字段：restId、dianpingId。

因此它确实具备 restId 连接商户和评论的结构，适合验证项目中的候选、评论证据和评分逻辑。

## 3. 与 Yelp 项目的映射

| Yelp 业务概念 | yf_dianping 字段 |
|---|---|
| business_id | restId |
| review.business_id | ratings.restId |
| review.user_id | ratings.userId |
| review.stars | rating |
| review.text | comment |
| review.date | timestamp |
| business.name | restaurants.name |
| 评论级分项评分 | rating_env、rating_flavor、rating_service |
| business categories | 暂无可确认的等价字段 |
| latitude、longitude | 暂无 |
| hours、is_open | 暂无 |
| price range | 暂无可确认的商户字段 |

它比 ASAP 更适合验证商户—评论连接，因为 restId 存在。它仍然不是 Yelp 的完全替代品，因为城市、坐标、菜系、营业时间和价格档没有在公开字段说明中出现。
