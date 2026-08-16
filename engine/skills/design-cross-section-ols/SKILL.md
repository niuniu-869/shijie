---
name: design-cross-section-ols
description: 只有一期数据或处理变量缺乏实体内变异时使用截面回归与分组比较。
metadata:
  family: design
  order: 20
---

# 截面回归与分组比较

## 适用条件

- 先读 `<dataset_profile>`，确认当前任务只有一个时期，或问题明确比较同一期实体差异。
- 用 `list_data` 核对表与字段，再用 `query_panel` 取得实体维、时间维、地区维和候选 X。
- 筛选后 role=time 只有 1 个取值时，截面条件成立。
- 若有多个时期，用 `run_python` 按 role=entity 计算 X 的不同取值数。
- 有不同 X 值的实体占比低于 20%，或有效变化实体少于 100 个时，可退到截面。
- 截面时期必须在分析前确定，不得查看各期显著性后挑一期。
- 任务指定时期时遵从任务；未指定时按 profile 选择覆盖最完整的时期。
- 选择规则与实际时期写入 `caveats`，不得依赖旧数据集的默认年份。
- X 在 role=geo 层变化时，至少需要 30 个有非缺失 X 的地区。
- 地区少于 30 个时只作描述性分组，不报稳定聚类回归结论。
- 每个主要分组至少保留 100 个实体；低于该值不解释组间系数差异。
- 分组前检查 role=sector 与预先声明分组列的频数，避免空组或单地区组。
- X 从 role=treatment 中选择，优先使用 profile 中未饱和且有变异的测量列。
- Y 从 role=outcome 的主测量列中选择，不用已知受测量缺陷影响的替代列冒充。
- 本设计比较可观测条件相同后的横截面相关，显著结果以 `conditional` 为上限。
- `caveats` 必须申报遗漏变量、选择偏差和无法吸收稳定实体差异。
- 门槛数字未得到前不得 `propose_claim`：时期数、地区数、组规模和 X 最高频值占比都要现算。

## 否决条件

- 数据含面板结构且至少 30% 实体有不少于 2 个不同 X 值时，不得退化成截面。
- 达到该阈值转 `design-panel-fe-ols`，保留实体固定效应。
- 至少 60% 实体有 3 个及以上非缺失期时，截面明显浪费信息，也必须转面板。
- 存在可命名、时点明确的政策冲击时，不用普通截面解释政策效果。
- 多批次冲击转 `design-did-staggered`；共同冲击且至少 2 个事前期转 `design-event-study`。
- X 的最高频值占比超过 90% 时，截面缺少有效处理变异。
- 此时换 profile 中同构念且 variation=continuous 的列；没有可用替代则报 `cannot_identify`。
- 非缺失地区少于 30 个时，只保留均值、分位数与分布描述。
- 截面不能靠增加内生控制解决反向因果。
- 当前正式估计只支持 `feols` 与 `event_study`；其他辅助方法不得提升因果口径。
- profile 把候选 Y 标为 role=excluded 时，立即停止，不得靠重命名继续估计。
- 分组阈值若由结果显著性反推，整组异质性结果作废。

## 规格模板

```yaml
estimator: feols
y: <从 profile 选择 role=outcome 的主测量列>
x: <从 profile 选择 role=treatment 且在截面有变异的列>
controls: []
fe:
  - <可选 role=sector 维度>
  - <role=time 的维度列>
cluster: <X 实际赋值层的 role=geo 或 role=entity 列>
sample_filter: "<固定到预先选定时期，并写明预先声明的样本条件>"
window:
  pre_years: 0
  post_years: 0
transform:
  winsorize: <二值 Y 填 0；连续 Y 可填 0.01>
seed: <运行稳定 seed>
```

- 单一期仍保留时间维固定效应占位，使注册形式一致；它不提供额外识别。
- 不需要行业内比较时可只保留时间维；需要时加入 role=sector 维度。
- 标准误按 X 的赋值层聚类，不能把实体数误当独立处理数。
- X 与 Y 的构念配对从 profile 的 description 和 unit 核对。
- `controls` 默认为空；只有明确先于处理的 role=control_candidate 才能加入。
- role=outcome、role=excluded、同期或未来形成的列不得作控制变量。
- 连续 Y 作结果时，不能同时把同一列放入控制集。
- 只比较组均值时仍注册主规格，组均值只作辅助描述。

## 必做诊断清单

- `propose_claim.planned_diagnostics` 固定填 `[negative_control, multiple_testing]`。
- `negative_control` 选择理论上不应响应 X 的 role=outcome 列，并保持其他字段不变。
- 负控 p<0.10 说明共同横截面因素可能同时驱动 X 与 Y。
- 无法解释时改 `cannot_identify`；能限定明确条件时最多报 `conditional`。
- 制度化负控未执行时，不得把手工负控写成“通过”。
- `multiple_testing` 覆盖预注册的全部概念、结果和分组主规格。
- 校正后不显著时改报 `null`，不得保留未校正显著措辞。
- 分组只有一个小组通过校正时，不得概括为总体关系。
- 截面没有事件前期，`pre_trend` 不适用。
- 没有处理时点时 `placebo` 也不适用，不要虚构年份补诊断。
- 两项诊断通过仍只能说相关，不能把 `conditional` 写成处理导致结果。
- `null` 与 `cannot_identify` 的等级填 `NA`；诊断不自动生成更高等级。
