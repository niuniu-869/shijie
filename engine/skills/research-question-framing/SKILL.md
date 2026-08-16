---
name: research-question-framing
description: 数据范围已给定但 X/Y 未指定，需要在未查看联合结果前形成并冻结 IdeaCard 时使用。
metadata:
  family: process
  order: 5
---

# 研究问题形成

## 适用条件

- 用于任务只给数据范围、年份与样本域，但没有预先指定 X 和 Y 的情况。
- 目标是在任何联合结果可见前，形成一条可证伪的 IdeaCard。
- 先调用 `list_data`，读取表、字段角色、口径和数据画像。
- 先理解总体、时期、处理赋值层、缺陷与测量边界，再选择变量。
- X 只能从 role=treatment 的字段选择。
- Y 只能从 role=outcome 的字段选择。
- role=excluded 的字段不能进入正式主张。
- role=control_candidate 的字段不能冒充处理或结果。
- IdeaCard 前可以查看一个候选研究变量及维度列。
- 维度列包括 role=entity、role=time、role=geo 与 role=sector。
- 可用 `query_panel` 核对单变量的缺失、取值、分布与时间覆盖。
- 可用 `run_python` 核对单变量的描述统计，但不能载入第二个研究变量。
- 不得计算候选 X 与 Y 的相关、分组均值、回归、交叉表或散点关系。
- 不得根据显著性、系数符号或拟合优度决定 IdeaCard。
- 动机应说明现实问题为何值得知道，而不是复述字段名。
- population 应与任务样本域和数据画像可见总体一致。
- contribution 应说明支持结果会增加什么知识。
- contribution 不能只写“首次使用该数据”或“样本很大”。
- falsification 应明确哪些结果不支持主张。
- 至少包括主系数不显著、方向不符或置信区间跨零。
- idea source 只能来自字段定义、单变量覆盖、缺陷和领域逻辑。
- idea source 不得引用任何 X-Y 联合结果。
- expected direction 必须在看联合结果前给定为 positive 或 negative。
- 观察性面板主张默认描述系统性关系，不使用因果动词。
- 根据 X 的 variation 选择匹配的 design skill。
- variation=continuous 通常加载 `skill` 对应的连续暴露或面板固定效应说明。
- variation=staggered_event 才考虑交错处理设计。
- 完成设计选择后，一次性调用 `propose_claim` 冻结 IdeaCard 与预注册。
- 冻结后才允许联合查看 X/Y，并进入完整样本正式估计。

## 否决条件

- IdeaCard 前一次请求两个及以上 treatment/outcome 字段，立即停止该次请求。
- IdeaCard 前让 `run_python` 默认载入完整面板，视为联合访问尝试。
- IdeaCard 前使用外部命令或文件读取旁路查看联合数据，当前运行不得晋级。
- X 或 Y 不在数据画像登记的合法角色中，不能进入 `propose_claim`。
- 变量只有名字吸引人、没有可说明的现实动机时，不形成主张。
- 总体无法由任务数据范围表达时，不形成主张。
- 贡献依赖未知文献结论但没有可核对来源时，应收缩为数据内贡献。
- 无法写出清楚证伪条件时，不形成正式主张。
- 预期方向只能在看到结果后决定时，应归档为探索线索。
- 已知缺陷直接破坏构念含义时，换变量或停止。
- 数据画像显示变量没有有效变异时，换变量或停止。
- 处理赋值层无法对应合法聚类字段时，停止正式估计。
- 样本域过滤后没有有效观测时，不注册规格。
- 方向相反但显著时，不得反写 IdeaCard 或改 expected direction。
- 主系数不显著时，不得搜索新样本直到显著。
- 置信区间跨零时，不得只报告点估计方向。
- 冻结后不得替换 X、Y、population 或主样本口径。
- 冻结后不得把稳健性规格改称主规格。
- `query_panel` 或 `run_python` 的回归不能替代 `estimate`。
- 无法满足上述边界时，诚实归档而不是编造主张。

## 规格模板

IdeaCard 冻结后，加载匹配的 design skill，再按其约束补全主规格：

```yaml
estimator: feols
y: <IdeaCard 冻结的 role=outcome 字段>
x: <IdeaCard 冻结的 role=treatment 字段>
controls: []
fe:
  - <role=entity 的字段>
  - <role=time 的字段>
cluster: <处理赋值层对应的 role=geo 字段>
sample_filter: "<与 population 一致的冻结样本口径>"
window:
  pre_years: 3
  post_years: 1
transform:
  winsorize: true
seed: <任务稳定 seed>
```

- 调 `register_spec` 前再次核对 X、Y、样本与聚类均与 IdeaCard 一致。
- 正式主回归必须使用完整任务切片，不得使用抽样 preview。
- 主规格应是第一个完成 `estimate` 的正式规格。
- 主估计返回后不再调用 `run_python` 或 `run_speccurve` 做自定义规格搜索。
- controls 默认空；只加入有事前理由且不在处理后的候选控制。
- 固定效应和聚类口径由 design skill 与数据画像共同决定。
- sample filter 只表达冻结总体，不用于寻找显著子样本。
- 后续负控、稳健性和敏感性规格不得覆盖主规格身份。
- `finalize_claim` 应诚实反映主结果，晋级由确定性门决定。

## 必做诊断清单

- 计划诊断必须在 `propose_claim` 时明确并在主估计后执行。
- 连续观察性关系的最低起点通常为：

```yaml
planned_diagnostics: [negative_control, multiple_testing]
```

- 具体 design skill 要求更多诊断时，以更严格要求为准。
- 本自主发现任务只执行后端 `run_diagnostics` 已支持且在 IdeaCard 中承诺的诊断。
- `negative_control` 需要事前说明为什么该结果本不应响应。
- `multiple_testing` 必须覆盖本运行声明的主假说族。
- 承诺但未执行的诊断不能记为通过。
- fallback 方法不能冒充承诺的方法。
- 诊断失败不允许改写 IdeaCard，只能降低结论或归档。
- 完成诊断后调用 `finalize_claim`，保留限制与失败原因。
- PromotionGate 只认可正式主规格的 beta、p、ci 与 n。
- p 不小于 0.05 时不晋级。
- beta 方向与 expected direction 不符时不晋级。
- ci 非有限数、顺序错误或跨零时不晋级。
- 样本、规格、聚类或预结果边界不合规时不晋级。
- 未晋级运行仍是可审计证据，可作为以后新 IdeaCard 的线索。
