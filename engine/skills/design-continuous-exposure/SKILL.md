---
name: design-continuous-exposure
description: 地区连续暴露有充分跨期变异且可检验前置项与趋势时使用。
metadata:
  family: design
  order: 60
---

# 连续暴露

## 适用条件

- 从 `<dataset_profile>` 选择 role=treatment、variation=continuous 的 X。
- X 应在 role=geo 层赋值，并在该层存在跨期变化。
- Y 从 role=outcome 中选择与研究构念一致的主测量列。
- profile 若将二值列列入 saturation，不得用该饱和列作主 X。
- profile 若说明计数或强度结果受文本长度影响，只能把它们放到稳健性规格。
- 用 `query_panel` 取地区维、时间维、X 和 Y，再用 `run_python` 检查变异。
- 至少应有 30 个地区、8 个时期，且不少于 80% 的地区有非零组内标准差。
- 超过 20% 的地区全期 X 恒定时，转 `design-shock-discovery`。
- 对地区和时期分别去均值；双向去均值后的 X 标准差须大于原始值的 10%。
- Y 必须存在实体内变化；二值 Y 至少 5% 的实体发生过状态切换。
- 主规格使用实体与时间固定效应，标准误按 X 的赋值层聚类。
- 本策略默认只支持条件相关，不能用“连续”替代外生来源。
- **门槛数字未跑出前不得调用 `propose_claim`。**
- 押注前记录地区数、时期数、非零组内变异地区占比、双向去均值标准差比例、Y 切换实体占比。
- 依次用 30、8、80%、10%、5% 作门槛；任一不满足就执行下述否决分支。
- 所有取数都使用当前 profile 的数据指纹，不得引用旧快照路径或旧运行数字。

## 否决条件

- 在共同样本中同时放入 X 的 t+1、t、t−1、t−2 项，检查方向与前置反应。
- t+1 项 p<0.10 时，因果解释不成立；降为探索性相关或转 `design-shock-discovery`。
- 不许只在 `caveats` 提一句后继续报 `sig_pos` 或 `sig_neg`。
- t+1 项满足 `0.10 <= p <= 0.20` 时属于边缘区。
- 边缘区必须报告 p 值，并把措辞降为“趋势敏感的探索性相关”。
- `register_spec` 只有单个 X，联合前置项检验应在 `run_python` 完成。
- `run_python` 必须读取本次任务默认提供的 `panel.parquet`，不得混用其他指纹。
- 先在 role=geo 与 role=time 的唯一组合上去重排序；t+1 前置项必须在地区内用 `.shift(-1)` 生成，禁止全样本或实体内移动。
- 合并回实体期面板后，只保留四项与 Y 都非缺失的共同样本。
- 辅助回归仍吸收 role=entity 与 role=time；CRV1 必须显式传入实际地区列，不能依赖默认聚类。
- 辅助输出必须含实际地区列名与有效聚类数；有效聚类数少于 30 时只作小聚类敏感性。
- 辅助检验只决定设计是否被否决，不能替代 `register_spec → estimate` 主估计。
- 辅助样本与主规格不同就先重建共同样本，不能比较不同样本的 p 值。
- 负控显著、加入趋势后变号或绝对值缩小超过 50%，同样否决因果措辞。
- 当前 `fe[]` 只接收真实列，不能直接表达地区特定线性趋势。
- 把地区维和时间维各放一次，不等于给每个地区一条独立斜率。
- 在 `run_python` 先固定共同样本，再生成“中心化时间 = 时间值 − 样本中点”。
- 为每个地区生成“地区指示 × 中心化时间”交互列，并留一个参照地区。
- 把其余交互列与主 X 同时放入辅助回归，继续吸收实体与时间固定效应。
- 输出参照地区、交互列数、共同样本量、主系数、p 值和变化百分比。
- 无论主估计是否显著，地区特定趋势未成功产出主系数、p 值和变化百分比前，不得 `finalize_claim`。
- 辅助回归退出码非 0、输出缺项或样本未与主规格对齐，都视为闸门未完成，不能用 `null` 绕过。
- 趋势规格 p>=0.10、变号或绝对值缩小超过 50% 时，只能报探索性相关。
- 引擎不支持的其他估计方法只能作描述性辅助，且不得提升最终口径。

## 规格模板

```yaml
estimator: feols
y: <从 profile 选择 role=outcome 的主测量列>
x: <从 profile 选择 role=treatment 且 variation=continuous 的列>
controls: []
fe:
  - <role=entity 的维度列>
  - <role=time 的维度列>
cluster: <X 实际赋值层的 role=geo 列>
sample_filter: "<显式写任务期上下界与预先声明条件>"
window:
  pre_years: 0
  post_years: 0
transform:
  winsorize: <二值 Y 填 0；连续 Y 按预注册规则填值>
seed: <运行稳定 seed>
```

- X 与 Y 的构念配对从 profile 的 description、unit 和 measurement 核对。
- `controls` 默认留空；只有明确先于处理的 role=control_candidate 滞后列才可加入。
- role=outcome、role=excluded、同期或未来形成的列都不得作控制变量。
- profile 标为测量过程的长度、截断或来源层级列不得进入主控制集。
- `sample_filter` 必须显式写任务期上下界，不依赖任务切片隐式限期。
- 先用 `estimate` 得到正式主效应，再完成前置项、趋势与计划诊断。

## 必做诊断清单

- `propose_claim.planned_diagnostics` 固定填 `[negative_control, wild_cluster_bootstrap, multiple_testing]`。
- 手工负控规格保持同 X、控制、固定效应、聚类和样本，只替换理论上不响应的 Y。
- 用 `register_spec → estimate` 执行，并在 `caveats` 记录负控 `spec_id` 与 p 值。
- 负控 p<0.10 时必须立即调用 `skill('design-shock-discovery')`。
- 新的 `SKILL` 事件出现前不得 `finalize_claim`，显著因果 claim 改为 `cannot_identify`。
- 唯一例外是主估计本身为 `null` 且选择不换方法。
- 该例外必须逐字写“负控显著（p=…），本设计未通过负控，结论仅作为该设计下的 null 记录，不构成对该假说的否证”。
- 制度化诊断未执行时，必须逐字写“手工负控规格 `<spec_id>` 估计 p=…；制度化 `negative_control` 诊断未执行”。
- 禁止用“未否决”“未触发降级”“支持主结论”等等价改写。
- `wild_cluster_bootstrap` 的任何 fallback 一律记“未执行”，不得写 pass 或通过。
- 只有后端真实执行且诊断不通过时，原显著结果才按规则降为 `null`。
- `multiple_testing` 不通过时改 `null`；主假说族不得混入负控或敏感性规格。
- profile 披露截断时，排除缺陷记录的同规格敏感性必须报告 beta、p、n 与变化百分比。
- 二值结果也可能漏掉截断点后的首次出现，禁止写“二值不受影响”。
- 变号或绝对值变化超过 50% 时，显著结论最多报 `conditional`。
- t+1 硬否决不因三个计划诊断通过而失效；趋势辅助证据也不能升级识别来源。
- `null` 或 `cannot_identify` 的等级填 `NA`；普通 FE 的 `conditional` 未获 L1 前也填 `NA`。
- L3 不得绕过 L1/L2 的前置条件。
