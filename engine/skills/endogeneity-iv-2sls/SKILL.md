---
name: endogeneity-iv-2sls
description: 怀疑反向因果或遗漏变量，并需判断工具变量路线是否可行时使用。
metadata:
  family: endogeneity
  order: 100
---

# 工具变量与两阶段最小二乘边界

## 适用条件

- 先确认能力边界：正式估计只支持 `feols` 与 `event_study`。
- `register_spec` 没有工具变量、第一阶段或排除变量字段。
- 当前引擎不能正式执行 2SLS、PSM、Heckman 或双重机器学习。
- `run_python` 只能提供描述性辅助证据，不能替代 Claim 主估计。
- 本 skill 用于判断内生性是否存在且仍未解决，并据此降低结论口径。
- 只有存在明确反向因果、遗漏变量或测量误差通道时才加载。
- 先用 `read_documents` 与 `search_known_findings` 写出具体内生性通道。
- 不能只因主规格不显著就临时寻找工具变量。
- 从 profile 选择 role=treatment 的 X、role=outcome 的 Y 和候选外生来源。
- 用 `query_panel` 核对 X、Y、实体维、地区维和时间维的覆盖。
- 用 `run_python` 保持与主规格相同的样本、固定效应和聚类层级。
- 候选工具必须在时间上先于 Y，并有可核查制度来源。
- 仅凭与 X 的相关系数高，不足以支持工具变量路线。
- 描述性第一阶段报告部分相关系数、方向、聚类稳健标准误和排除工具 F 值。
- F 值至少 10、有效处理赋值组至少 30，才值得继续讨论相关性。
- 把样本期按事前规则分成早晚两段；任一段 F<10 或方向翻转，视为弱且不稳。
- 排除性约束必须由制度材料说明候选工具为何不会直接影响 Y。
- 即使辅助第一阶段较强，正式结果仍只能回到合适的 design skill。
- 门槛数字未得到前不得 `propose_claim`：F 值、组数、分段方向和制度证据都要记录。

## 否决条件

- 找不到有制度来源的候选工具，或只能从现有结果反推候选时，停止该路线。
- 转 `design-panel-fe-ols`，显著结果最多报 `conditional`。
- 内生性足以破坏解释且不能限定条件时，直接报 `cannot_identify`。
- 第一阶段 F<10，或有效处理赋值组少于 30，否决候选工具。
- 分段第一阶段系数变号，或绝对值相差超过 50%，否决稳定相关性。
- 缺少排除性约束制度证据时，即使第一阶段很强也必须否决。
- 不得把 X 自身滞后项机械当工具；序列相关可能让其直接延续影响 Y。
- 不得用同一制度议程下的相邻处理构念作工具；它可能直接影响 Y。
- 不得用地区标识、来源层级或稳定分类标识作工具；它们承载直接制度差异。
- 不得用 role=outcome、role=excluded 或潜在处理后变量作工具。
- 不得用 Y 的替代测量列或测量过程列作工具。
- 候选工具放进 `controls` 不会变成 2SLS，发现后立即删除。
- 辅助回归不得写成正式两阶段估计，也不得据此升级因果措辞。

## 规格模板

工具变量路线被否决后，只能登记降级的条件相关规格：

```yaml
estimator: feols
y: <从 profile 选择 role=outcome 的主测量列>
x: <从 profile 选择 role=treatment 的原处理列>
controls: []
fe:
  - <role=entity 的维度列>
  - <role=time 的维度列>
cluster: <X 实际赋值层的 role=geo 或 role=entity 列>
sample_filter: "<显式写任务期上下界与预先声明条件>"
window:
  pre_years: 0
  post_years: 0
transform:
  winsorize: <按 Y 的 measurement 预注册>
seed: <运行稳定 seed>
```

- 这不是 2SLS，`caveats` 必须写明工具变量方法未实现、内生性未解决。
- X 与 Y 的构念配对依据 profile，不因候选工具失败而改换结果。
- 聚类跟随 X 的赋值层，不能通过更细聚类制造精度。
- `event_study` 只在另有真实事件时点时适用，不能替代工具变量字段。
- `controls` 默认空；只有明确先于处理的 role=control_candidate 滞后列才可加入。
- role=outcome、role=excluded、同期或未来形成的列不得作控制。
- 候选工具本身也不得塞入控制集冒充第一阶段。
- 辅助第一阶段的样本、固定效应和聚类必须与主规格完全一致。

## 必做诊断清单

`propose_claim.planned_diagnostics` 固定填写：

```yaml
planned_diagnostics:
  - wild_cluster_bootstrap
  - multiple_testing
```

- `wild_cluster_bootstrap` 真实执行后不通过：原显著方向降为 `null`。
- 返回 fallback 时一律记“未执行”，不得写通过。
- `multiple_testing` 不通过：未经校正的单项显著结果降为 `null`。
- 两项都通过也不能补上排除性约束，更不能把 `feols` 升格为 2SLS。
- 辅助第一阶段 F 值与分段稳定性不是五个制度化诊断的新名称。
- 最终 `caveats` 至少写“内生性未解决”“方法未实现”“辅助结果不是主估计”。
- 若制度证据直接否决排除性约束，最终优先用 `cannot_identify`。
- `null` 与 `cannot_identify` 的等级填 `NA`；诊断通过不自动升级识别来源。
