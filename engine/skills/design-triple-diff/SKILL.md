---
name: design-triple-diff
description: 有可命名冲击与稳定事前暴露，且需吸收地区期冲击时使用。
metadata:
  family: design
  order: 50
---

# 三重差分

## 适用条件

- 必须同时有地区级可命名冲击、冲击前已确定的实体暴露组和冲击前后时期。
- 先用 `design-shock-discovery` 得到政策名、生效期、覆盖地区和证据句。
- 事前暴露必须在冲击至少两期前确定，冲击后不得重算。
- 用 `query_panel` 核对暴露组在 role=entity 内是否稳定。
- 超过 1% 的实体在样本期切换暴露组时，重新定义或否决。
- 每个处理地区期必须同时有高、低暴露实体。
- 用 `run_python` 统计每个地区期各暴露组观测；每组至少 20 个实体。
- 任一组低于 20 时剔除该地区期并重新计算支持。
- 至少需要 3 个处理地区、3 个未处理或尚未处理地区。
- 至少需要 3 个冲击前期和 2 个冲击后期。
- 所有处理地区同一期发生时，仍须证明暴露组内有有效对照。
- 目标项是“冲击后状态 × 事前暴露”，并需吸收地区期共同冲击。
- profile 必须提供或允许确定性物化事件状态、事前暴露和交互所需字段。
- 不得把普通连续强度冒充可命名政策冲击。
- 门槛数字未得到前不得 `propose_claim`：组切换率、地区数、前后期和组规模都要现算。

## 否决条件

- 找不到政策名、地区级生效期或原文证据时，转 `design-shock-discovery`。
- 候选冲击只覆盖 1–2 个地区时，转 `design-panel-fe-ols` 并限制为相关性。
- 事前暴露在冲击后定义、受冲击影响或切换率超过 1% 时，重新寻找暴露。
- 任一处理地区期只有一个暴露组，或任一组少于 20 个实体时，该地区期不能识别。
- 用 `run_python` 检查处理前暴露组差异趋势。
- 处理前交互项联合检验 p<0.10 时，因果口径改 `cannot_identify`。
- 当前 `fe[]` 是真实列名列表，不能直接表达地区×时间高维固定效应。
- 当前契约也只有单个 X，不能正式登记三重交互项。
- 因此精确三重差分在当前引擎不受支持，只能运行预先声明的分层近似。
- 分层近似不是同一回归中的三重交互，结果不得命名为精确三重差分。
- 两层系数方向相反或差异很大时，只能报异质性线索。
- 未能吸收地区期共同冲击时，不得继续给出 `sig_pos` 或 `sig_neg` 因果结论。
- 其他不受支持的方法只能作描述性辅助，并必须在 `caveats` 申报。

## 规格模板

当前契约只能登记分层近似；两组规格除筛选条件外必须完全相同。

```yaml
estimator: feols
y: <从 profile 选择 role=outcome 的主测量列>
x: <从 profile 选择 role=treatment 的冲击状态或暴露列>
controls: []
fe:
  - <role=entity 的维度列>
  - <role=time 的维度列>
cluster: <冲击赋值层的 role=geo 列>
sample_filter: "<固定到事前定义的低暴露组；另建高暴露组规格>"
window:
  pre_years: <共同支持的事前期数>
  post_years: <共同支持的事后期数>
transform:
  winsorize: <按 Y 的 measurement 预先确定>
seed: <两组相同的 seed>
```

- 两份规格必须使用同一 X、Y、时期、固定效应、聚类和缩尾。
- 分组阈值只能来自处理前信息，并在看到结果前冻结。
- `planned_design` 必须写“分层近似”，不得写成精确三重差分。
- 若未来 profile 已物化三重交互与地区期固定效应列，应在新运行重新登记。
- `controls` 默认为空；只有明确先于冲击的 role=control_candidate 滞后列才可加入。
- role=outcome、role=excluded、冲击后形成或重算的列不得作控制变量。
- Y 不能同时进入控制集；测量过程列只用于敏感性。
- 所有分层规格保留独立 `spec_id` 并报告各自 n。

## 必做诊断清单

`propose_claim.planned_diagnostics` 固定填写：

```yaml
planned_diagnostics:
  - pre_trend
  - placebo
```

- `pre_trend` 通过：继续安慰剂，但不能弥补地区期固定效应缺失。
- `pre_trend` 不通过：因果 claim 改 `cannot_identify`，不得用普通 `null` 掩盖识别失败。
- `placebo` 通过：只说明伪冲击未复现主结果，仍需满足事前暴露和支持条件。
- `placebo` 不通过：转 `design-shock-discovery` 复核冲击期与覆盖地区。
- 任一诊断未执行、缺 p 值或 fallback 均不能写成通过。
- 两项都通过但只能运行分层近似时，只能形成探索性异质性事实。
- 分层组间差异必须报告系数、标准误、置信区间和样本量。
- 一组显著另一组不显著，不等于组间差异显著。
- 多组比较还需加载 `robustness-suite` 并执行 `multiple_testing`。
- `cannot_identify` 与 `null` 的等级填 `NA`，诊断不自动生成更高等级。
