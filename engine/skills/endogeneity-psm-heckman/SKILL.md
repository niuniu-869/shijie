---
name: endogeneity-psm-heckman
description: 怀疑处理选择或样本选择，并需评估匹配与选择校正边界时使用。
metadata:
  family: endogeneity
  order: 110
---

# 匹配与样本选择校正边界

## 适用条件

- 先确认能力边界：正式估计只支持 `feols` 与 `event_study`。
- `register_spec` 没有倾向得分、匹配权重、选择方程或逆米尔斯比字段。
- 当前引擎不能正式执行 PSM、Heckman、2SLS 或双重机器学习。
- `run_python` 可算均衡表、共同支持和描述性选择方程，但不是 Claim 主估计。
- 本 skill 用于量化选择问题并据此降级结论或缩小目标总体。
- 先从 profile 读取 X 的 role、measurement、variation 与饱和信息。
- PSM 原生要求二值处理；X 为 variation=continuous 时不得事后二值化。
- 若研究样本选择，先统计 X、Y 和 profile 标注测量过程列的缺失或缺陷率。
- 用 role=sector、role=geo 和预先声明分组比较进入样本概率。
- 任一预先定义层的进入率差异超过 10 个百分点，记为选择警报。
- 描述性选择方程只能使用明确先于处理的 role=control_candidate。
- 选择方程报告边际、拟合概率与分层覆盖，不能生成正式校正项进入规格。
- 有事先定义且有制度含义的二值组时，计算处理前协变量标准化差异。
- 绝对标准化差异低于 0.10 才称表面均衡。
- 拟合概率低于 0.05 或高于 0.95 的记录超过 10% 时，视为重叠不足。
- 所有均衡与重叠阈值只判断辅助证据质量，不能证明不可观测混杂消失。
- 门槛数字未得到前不得 `propose_claim`：处理分布、组规模、聚类数、均衡和重叠都要现算。

## 否决条件

- 不得按样本中位数、显著性最强切点或事后分位数把连续 X 强行二值化。
- profile 若把候选二值处理列列入 saturation，直接否决其作为 PSM 处理。
- 此时回 `design-continuous-exposure`，保留连续处理形态。
- 二值组没有事前制度定义时也否决 PSM，不用数据驱动切点制造处理组。
- 任一组少于 1,000 行或少于 30 个处理赋值组时，均衡表只作内部检查。
- 匹配后任一处理前协变量绝对标准化差异超过 0.10，视为均衡失败。
- 重叠不足记录超过 10% 时，停止总体平均处理效应比较。
- 缩小到共同支持样本时必须明确外部效度如何改变。
- Heckman 要求选择方程及至少一个只影响入样、不直接影响 Y 的排除变量。
- 找不到有制度依据的排除变量时，不得仅靠非线性识别硬跑选择校正。
- 选择方程的拟合概率或边际只能作描述性辅助，不能伪装成正式 Heckman。
- 选择同时与 X、Y 强相关且无法限定目标总体时，用 `cannot_identify`。
- 找不到可执行校正时，回 `design-panel-fe-ols` 并降为条件相关。
- role=outcome、role=excluded、同期或未来形成的列不能作匹配协变量。

## 规格模板

选择问题无法由当前引擎校正时，登记以下降级规格：

```yaml
estimator: feols
y: <从 profile 选择 role=outcome 的主测量列>
x: <从 profile 选择 role=treatment 的原处理列>
controls: []
fe:
  - <role=entity 的维度列>
  - <role=time 的维度列>
cluster: <X 实际赋值层的 role=geo 或 role=entity 列>
sample_filter: "<显式写任务期上下界与共同支持或实际可观测样本>"
window:
  pre_years: 0
  post_years: 0
transform:
  winsorize: <按 Y 的 measurement 预注册>
seed: <运行稳定 seed>
```

- 这份 `feols` 只估计实际可观测样本中的条件相关。
- `event_study` 只有在另有真实事件与合格对照时适用，不能替代匹配或选择模型。
- 缩小样本时，`sample_filter` 只能引用 profile 真实列并报告目标总体变化。
- `controls` 默认空；只允许明确先于处理的 role=control_candidate 滞后列。
- role=outcome、role=excluded、同期或未来决定的列不得作控制或匹配协变量。
- profile 标为测量过程的列不能通过控制回归“消掉”选择缺陷。
- 辅助均衡表与选择方程保留样本数、组数、阈值和代码输出。
- 正式结果不得声称 PSM 或 Heckman 已成功执行。

## 必做诊断清单

`propose_claim.planned_diagnostics` 固定填写：

```yaml
planned_diagnostics:
  - wild_cluster_bootstrap
  - multiple_testing
```

- `wild_cluster_bootstrap` 真实执行后不通过：正式显著结果降为 `null`。
- 返回 fallback 时记“未执行”，并保留小聚类与选择限制。
- `multiple_testing` 不通过：分组、构念或结果中的单项显著结论降为 `null`。
- 两项通过也不能证明不可观测选择已被消除。
- 均衡失败、重叠不足与排除变量缺失不是新的制度化诊断名。
- `caveats` 至少写“方法未实现”“辅助结果不是主估计”“外部效度限于实际样本”。
- 匹配与未匹配样本任一处理前协变量绝对标准化差异超过 0.25 时，明确写不具代表性。
- 选择问题足以破坏方向解释时用 `cannot_identify`，不以 `null` 掩盖。
- `null` 与 `cannot_identify` 的等级填 `NA`；诊断通过不自动升级识别来源。
