---
name: manuscript-drafting
description: 需要按实证期刊体例把结构化估计与诊断结果写成稿件时使用。
metadata:
  family: process
  order: 230
---

# 实证论文成稿

## 适用条件

- 只在主 Claim 已完成 `propose_claim`、`register_spec`、`estimate` 和计划诊断后起稿。
- 起稿前读取 `<dataset_profile>`，锁定字段角色、样本层级、缺陷与饱和区间。
- 用 `list_data` 核对表与 schema，用 `query_panel` 复核任务样本边界。
- 先建数字清单：每个数字记录工具、返回字段、`spec_id` 和用途。
- 正文只从数字清单取值，不口算、不凭图估读、不拼接不同规格。
- 关键数字来自 `estimate`、`run_diagnostics`、`run_speccurve` 和确定性 `run_python` 输出。
- 样本行数、实体数、地区数、时期范围与逐层损失从 profile 和当前任务现算。
- 期刊体例可以参照政策冲击、面板、机制、异质性和稳健性结构。
- 体例不是识别来源；没有可命名冲击时不得包装成准自然实验。
- 起稿前加载 `literature-positioning`，确定复现、边界扩展或相邻结果。
- 用 `read_documents` 保存政策名、发布机关、实施对象、生效期和原文。
- 用 `search_known_findings` 保存近邻条目和总体、时期、条件差异。
- 摘要中的 beta、se、ci、p、n 逐字取自同一 `estimate`。
- 制度背景只写有文档证据的政策与时点。
- 数据与变量段引用 profile 的 role、measurement、unit、known_defects 和 saturation。
- 识别策略引用注册规格的窗口、固定效应、聚类、筛选、缩尾与 seed。
- 主结果每行绑定同一 `spec_id` 的 beta、se、ci、p、n 和 method。
- 机制候选另建 Claim；两条显著事实不自动构成中介。
- 异质性报告分组规格与正式组间差异证据，不能只比较 p 值。
- 稳健性引用诊断的 passed、p、method 和必要 detail。
- 结论只重述结构化结果与失败诊断，不新增数字或方向。
- 门槛、数字清单和缺陷披露未齐前不得交稿。

## 否决条件

- 未完成主规格估计或计划诊断时，只能保留章节提纲和待取数字清单。
- `estimate` 缺 beta、se、ci、p 或 n 时，停止写主结果，不自行补算。
- 表格混用不同 `spec_id` 的样本量和系数时，整表重做。
- 自称政策冲击但 `read_documents` 缺政策全称、时点或处理对象时，转 `design-shock-discovery`。
- 没有可验证处理时点时，否决 DiD 叙事，回适用的面板或连续暴露设计。
- 共同事件与多批次事件按变异形态分别加载相应 design skill。
- t+1 前置项显著，或 `pre_trend` 不通过时，否决推动、导致、影响等因果措辞。
- `placebo` 不通过时删除政策实施效果段，当前 Claim 改 `cannot_identify`。
- `negative_control` 不通过且共同因素无法排除时，主结论改 `cannot_identify`。
- `wild_cluster_bootstrap` 真实执行后不通过时，显著结论降为 `null`。
- `multiple_testing` 不通过时，删除未经校正的单项方向句。
- 规格曲线同号且显著占比低于 0.50 时，否决“结果稳健”。
- 机制变量同期且无时序时，否决“渠道成立”。
- 一组显著另一组不显著但无正式差异证据时，否决“显著更强”。
- profile 已知缺陷只放脚注、外推越过实际样本或省略匹配口径时，稿件不得交付。
- 引擎不支持的方法只能作辅助证据，不能写成正式稳健性。

## 规格模板

没有可命名冲击时，稿件只能沿用条件相关骨架：

```yaml
estimator: feols
y: <从 profile 选择 role=outcome 的主测量列>
x: <从 profile 选择 role=treatment 的处理列>
controls: []
fe:
  - <role=entity 的维度列>
  - <role=time 的维度列>
cluster: <X 实际赋值层的 role=geo 或 role=entity 列>
sample_filter: "<显式写任务期上下界与预先声明样本>"
window:
  pre_years: 0
  post_years: 0
transform:
  winsorize: <按 Y 的 measurement 预注册>
seed: <运行稳定 seed>
```

- X 与 Y 的构念配对从 profile 核对，不跨构念拼接。
- 有可命名冲击时，必须采用对应 design skill 已登记的规格。
- 每个机制、异质性和稳健性结果保留独立 `spec_id`。
- `run_speccurve` 报总候选数、实际执行数、中位效应和方向稳定性。
- `controls` 默认空；只允许明确先于处理的 role=control_candidate 滞后列。
- role=outcome、role=excluded、同期或未来形成的列不得作控制。
- profile 的测量过程列不能进入控制回归掩盖缺陷。
- 数据缺陷段必须引用 profile 的原句、影响方向和当前任务实际比例。

## 必做诊断清单

- 普通面板 FE 填 `[negative_control, wild_cluster_bootstrap, multiple_testing]`。
- 可命名冲击的事件设计填 `[pre_trend, placebo, negative_control, wild_cluster_bootstrap, multiple_testing]`。
- `pre_trend` 不通过：政策效果改 `cannot_identify`，不能写成无效应。
- `placebo` 不通过：删除政策实施效果措辞，回到冲击时点复核。
- `negative_control` 不通过：能限定共同因素时最多报 `conditional`，否则改 `cannot_identify`。
- `wild_cluster_bootstrap` 不通过：显著结果降为 `null`，同步修改摘要、表题、正文和结论。
- 任何 fallback 记“未执行”，不能写基本通过。
- `multiple_testing` 不通过：未通过校正的机制、分组和构念结果降为 `null`。
- 诊断返回 `data_insufficient` 或缺 p 值时按未执行或不通过处理。
- `run_speccurve` 不是新的诊断名，不得填入 `planned_diagnostics`。
- profile 披露截断或饱和时，必须报告对应敏感性 beta、p、n 与变化幅度。
- `finalize_claim` 与稿件都要报告 layer_counts 的逐层 n 和三类覆盖率。
- 全部诊断通过仍不能补足缺失的外生冲击、正式中介分解或现代交错估计量。
- `null` 与 `cannot_identify` 的等级填 `NA`；稿件措辞不得高于归档 Claim。
