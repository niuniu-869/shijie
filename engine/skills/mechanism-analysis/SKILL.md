---
name: mechanism-analysis
description: 需要检验候选中间结果、分组异质性或调节差异时使用。
metadata:
  family: process
  order: 200
---

# 机制、调节与异质性分析

## 适用条件

- 先区分：中介是 X 影响中间结果，调节是 X 效应随条件变化，异质性是分组系数不同。
- 从 profile 选择 X、最终 Y、候选中间结果与分组列，逐个核对 role 和时序。
- 用 `query_panel` 检查非缺失覆盖、实体维、地区维和时间维。
- 用 `run_python` 计算 X 在处理赋值层的跨期标准差。
- 至少 80% 的赋值组应有非零变异，否则转 `design-shock-discovery`。
- 候选中间结果必须有实体内变化；至少 30% 实体有两个以上不同取值。
- 候选中间结果从 role=outcome 中选，并单独建立 Claim。
- 中间结果作 Y 时不能同时进入 `controls`。
- 对候选中间结果与最终 Y 保持同一 X、样本、固定效应和聚类。
- 当前工具能报告两条并行事实，不能自动完成中介分解。
- 经典 Baron–Kenny 三步法在缺少 Sobel 或 Bootstrap 中介检验时不能证明中介。
- 当前引擎没有正式中介检验，也没有中介分解契约字段。
- 候选中间结果与最终 Y 同期且无制度时序时，只能称“相关的中间结果”。
- 调节与异质性可用 `sample_filter` 分组估计完全相同的规格。
- 分组列只能来自 profile 中有明确含义的 role=sector、role=geo 或事前 role=control_candidate。
- 连续分组阈值必须用处理前信息预先固定，不能为每个结果重算。
- 每组至少 1,000 行、至少 30 个聚类，并保留足够 X 组内变异。
- 一组显著、另一组不显著不等于组间差异显著。
- 门槛数字未得到前不得 `propose_claim`：组规模、聚类数、组内变异和时序都要现算。

## 否决条件

- 候选中间结果不可能位于 X 与 Y 之间，或同期且无时序证据时，否决“中介成立”。
- 转为两条独立的 `design-panel-fe-ols` 结果，并申报没有中介检验。
- 把候选中间结果加入最终 Y 的控制集后观察 X 变小，不构成机制证据。
- 发现处理后控制时删除该规格，回并行结果设计。
- 任一分组少于 1,000 行，或聚类数少于 30，该组不得进入正式结论。
- 抽样查询不足以判断时，用 `run_python` 对当前 `panel.parquet` 统计。
- 分组后 X 在超过 20% 的赋值组内恒定时，否决该组固定效应结果。
- 分组阈值由显著性反推、反复移动或只保留显著组时，整组异质性作废。
- 当期测量过程变量定义的分组只能作描述性异质性，不能称调节。
- 分组超过 5 个且未覆盖全部比较做校正时，不报单组方向。
- profile 标为 role=excluded 的列不得作中间结果或调节变量。
- 无正式组间差异检验时，最多写“分组系数呈现差异”。
- 当前契约不能正式登记交互项，分组比较不能冒充调节项检验。

## 规格模板

先登记最终结果；候选中间结果另建 Claim，只替换 Y。

```yaml
estimator: feols
y: <从 profile 选择 role=outcome 的最终结果主测量列>
x: <从 profile 选择 role=treatment 的处理列>
controls: []
fe:
  - <role=entity 的维度列>
  - <role=time 的维度列>
cluster: <X 实际赋值层的 role=geo 或 role=entity 列>
sample_filter: "<显式写任务期上下界；异质性时固定一个事前分组>"
window:
  pre_years: 0
  post_years: 0
transform:
  winsorize: <按 Y 的 measurement 预注册>
seed: <各并行 Claim 使用相同 seed>
```

- 候选中间结果规格只替换 Y，其余字段保持不变。
- 每个候选中间结果和每个分组保留独立 `spec_id`。
- 分组前先读取 profile 中真实类别，不猜编码或名称。
- 连续列分组先在 `run_python` 固定处理前阈值，再写入 `sample_filter`。
- `controls` 默认空；只有明确先于处理的 role=control_candidate 滞后列才可加入。
- role=outcome、role=excluded、同期或未来形成的列不得作控制。
- 当前 Claim 的 Y 不能同时进入控制集。
- 分组规格必须报告 n、聚类数和 X 组内变异门槛。

## 必做诊断清单

`propose_claim.planned_diagnostics` 固定填写：

```yaml
planned_diagnostics:
  - wild_cluster_bootstrap
  - multiple_testing
```

- `wild_cluster_bootstrap` 真实执行后不通过：对应中间结果或分组方向降为 `null`。
- 返回 fallback 时记“未执行”，不得继续讲机制强弱。
- `multiple_testing` 覆盖本轮全部预注册构念、结果和分组主规格。
- 校正不通过时，所有未经校正的分组显著项降为 `null`。
- 两项通过也不能替代 Sobel 或 Bootstrap 中介检验。
- 任一分组触发样本或聚类否决条件时，从正式结论删除并写入 `caveats`。
- 组间比较至少报告系数差、标准误与置信区间；不能只比较各自 p 值。
- 中间结果与最终结果都显著时，仍只报告并行事实，不写“渠道成立”。
- `null` 与 `cannot_identify` 的等级填 `NA`；诊断通过不自动生成机制因果等级。
