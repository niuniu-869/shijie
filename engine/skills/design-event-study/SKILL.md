---
name: design-event-study
description: 有明确事件时点且至少两期事前数据时使用动态事件研究与平行趋势检验。
metadata:
  family: design
  order: 40
---

# 事件研究与平行趋势

## 适用条件

- 必须有可命名事件和不由结果变量倒推的明确事件时点。
- 先用 `read_documents` 取得事件名称、对象、生效期、来源层级和原文证据。
- 用 `search_known_findings` 核对制度背景；新闻热度或文本首次提及不算事件时点。
- profile 没有事件状态时，先走 `design-shock-discovery`，确认后在新运行物化。
- 每个处理对象至少需要 2 个事前期，推荐 3–5 个。
- 每个处理对象至少需要 1 个事后期，推荐在共同支持内取 2–4 个。
- 用 `query_panel` 检查事件前后覆盖，再用 `run_python` 统计各相对期支持数。
- 每个保留相对期至少应有 10 个处理地区和 20 个对照地区。
- 尾部支持低于阈值时缩短窗口，不让少数地区决定动态系数。
- 共同事件和分批事件都可画动态路径；分批事件还要加载 `design-did-staggered`。
- 分批时按批次拆样本，并限制到从未处理或当期尚未处理地区。
- Y 从 profile 的 role=outcome 主测量列选择。
- profile 披露文本截断、饱和或来源切换时，必须预先登记对应敏感性。
- 事件窗口、基准期、Y、处理对象和对照定义在 `propose_claim` 前冻结。
- 门槛数字未得到前不得押注：时点缺失率、前后期数和各相对期支持数都要现算。

## 否决条件

- 时点无法命名、只能从 X 或 Y 折点猜测时，否决本设计。
- 没有可用外生冲击时回 `design-panel-fe-ols`，结论降为条件相关。
- 事件时点缺失率大于 0 时先补齐或明确剔除，不能随意填期。
- 任一主批次事前少于 2 期时，不能运行有意义的 `pre_trend`。
- 补不到事前数据时用 `cannot_identify`，不能把窗口改成只有事后期。
- 相对期处理地区少于 10 个或对照地区少于 20 个时，删除该尾部期。
- 缩短后仍无连续 2 个事前期时，回描述性面板分析或报 `cannot_identify`。
- 超过 20% 的处理地区在正式时点前已有制度预告与响应时，原时点不是清晰起点。
- 用 `read_documents` 查预告期；触发后前移时点或停止因果解释。
- 分批事件的普通动态 TWFE 可能使用已处理组作对照并产生负权重。
- 当前引擎只支持 `feols` 与 `event_study`，不能运行现代交错动态估计量。
- 只能用分批次子样本、缩短窗口和限制合格对照作补救。
- 无法执行的方法必须在 `caveats` 申报，不能写成已完全稳健。
- 任何辅助计算都不得替代正式 `register_spec → estimate`。

## 规格模板

```yaml
estimator: event_study
y: <从 profile 选择 role=outcome 的主测量列>
x: <已物化为 role=treatment 且 variation=staggered_event 的实施后状态列>
controls: []
fe:
  - <role=entity 的维度列>
  - <role=time 的维度列>
cluster: <事件赋值层的 role=geo 或 role=entity 列>
sample_filter: "<显式写任务期上下界、批次与合格对照条件>"
window:
  pre_years: <共同支持的 2–5 期，默认 3>
  post_years: <共同支持的 1–4 期，默认 3>
transform:
  winsorize: <二值 Y 填 0；连续 Y 可填 0.01>
seed: <运行稳定 seed>
```

- 估计数据还需物化相对期列；其值等于当前期减首次事件期。
- 基准期固定为事件前 1 期，不得按显著性移动。
- 注册前抽查至少 20 个处理地区，确认事件前为负、事件期为 0、事后为正。
- 不得因远期显著延长窗口，也不得因前趋势失败删除特定事前期。
- X 满足注册契约并核对处理状态；动态系数由相对期列生成。
- `controls` 默认空；只有明确先于事件的 role=control_candidate 滞后列才可加入。
- role=outcome、role=excluded、事件后形成的列不得作控制变量。
- 事件在地区层时必须按地区聚类，同地区实体不算独立处理。

## 必做诊断清单

- `propose_claim.planned_diagnostics` 固定填 `[pre_trend, placebo, negative_control]`。
- `pre_trend` 检查至少 2 个事前系数的联合显著性，不逐个挑 p 值。
- `pre_trend` 不通过时必须降为 `null` 或 `cannot_identify`。
- 默认用 `cannot_identify` 表示平行趋势缺乏支持。
- 主估计不显著且只陈述描述性结果时可用 `null`，但不能写成无效应。
- `placebo` 用提前的伪事件期检查机械趋势；不通过时改 `cannot_identify`。
- `negative_control` 选理论上不响应事件的 Y；不通过时先查共同地区冲击。
- 负控在分批次合格对照样本中仍不通过，最终用 `cannot_identify`。
- 任何诊断未执行、缺 p 值或 fallback 都不能写成通过。
- 三项通过也不能消除分批事件比较权重限制。
- 最终报告窗口、基准期、各相对期支持数、剔除尾部和未支持的方法。
- profile 披露测量缺陷时，敏感性规格保持共同样本并报告 beta、p、n。
- `null` 与 `cannot_identify` 的等级填 `NA`；诊断通过不自动升级识别来源。
