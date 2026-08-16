---
name: design-did-staggered
description: 有可命名政策且地区或实体分批首次实施时使用交错双重差分。
metadata:
  family: design
  order: 30
---

# 交错 DiD（多批次政策）

## 适用条件

- 必须有可命名政策、明确实施对象和不由结果倒推的首次实施期。
- 先用 `read_documents` 记录政策名、发布机关、适用对象、生效期和证据出处。
- 再用 `search_known_findings` 核对制度背景，不能从 Y 的跳升期反推处理时点。
- 用 `query_panel` 核对处理对象在首次实施前后均有观测。
- profile 中 X 应为 role=treatment、variation=staggered_event，或由可复核事件确定性物化。
- 至少需要 2 个不同首次实施批次，才能称为交错处理。
- 每个主批次至少 10 个处理地区，并至少有 20 个尚未处理地区作对照。
- 每个处理地区至少有 2 个事前期和 1 个事后期。
- 首次实施期缺失率必须为 0；缺失对象先补证据或明确剔除。
- 实施后系统撤销的处理地区超过 5% 时，普通吸收式交错设计不适用。
- Y 从 role=outcome 的主测量列选择；profile 标为 role=excluded 的列不得使用。
- 文本结果若有截断等缺陷，主测量与稳健性顺序严格按 profile。
- 处理在 role=geo 层发生时，标准误按该层聚类。
- 批次、窗口、对照定义与结果变量必须在 `propose_claim` 前冻结。
- profile 存在 variation=staggered_event 的列，且效应可能随批次或相对期变化时，主设定用 `callaway_santanna`。
- 复制同一规格并仅把估计量改为 `sun_abraham` 做交叉验证；两条规格都必须填写 `cohort`。
- 门槛数字未跑出前不得押注：批次数、每批处理地区、可用对照、事前期、撤销率都要现算。

## 否决条件

- profile 与文档都没有首次实施时点时，转 `design-shock-discovery`，不得注册现代交错估计量。
- 不得把连续强度首次非零期冒充政策实施期。
- 构造事件状态后，用 `query_panel` 抽查处理前为 0、实施期及以后为 1。
- 首次实施期缺失率大于 0 时停止注册规格。
- 只有 1 个共同实施期时，不是交错处理；有至少 2 个事前期则换 `design-event-study`。
- 没有可用队列时，报 `cannot_identify`；若只需条件相关，换 `design-panel-fe-ols` 并用 `feols`。
- 没有从未处理或尚未处理地区时，无法形成有效对照，报 `cannot_identify`。
- 任一主批次少于 10 个处理地区，或可用对照少于 20 个地区时，不作主因果规格。
- 事前少于 2 期时不能检查政策前走势；补不到数据就报 `cannot_identify`。
- 时点由企业结果、申请或预期反应直接决定时，选择进入问题未解决，最多报 `conditional`。
- 交错处理且效应异质时，普通 TWFE 会让已处理组互作对照，系数可能偏离目标 ATT。
- 报 `feols` 时必须在 `caveats` 申报上述偏差，除非已经用 CS/SA 交叉验证且结论一致。
- 用 `run_speccurve` 比较批次、窗口与对照定义；方向同号比例低于 0.70 时不报统一平均效应。
- CS 与 SA 异号时停止统一归因；重查共同支持，仍异号则改 `cannot_identify`。
- 辅助计算不能替代 `register_spec → estimate` 的正式主估计。

## 规格模板

```yaml
estimator: callaway_santanna # 交叉验证可填 sun_abraham；条件相关路径填 feols
y: <从 profile 选择 role=outcome 的主测量列>
x: <已物化为 role=treatment 且 variation=staggered_event 的实施后状态列>
controls: []
fe:
  - <role=entity 的维度列>
  - <role=time 的维度列>
cluster: <政策赋值层的 role=geo 或 role=entity 列>
cohort: <profile 中 variation=staggered_event 的首次处理期列；feols 路径填 null>
sample_filter: "<显式写任务期上下界、批次与预先声明样本条件>"
window:
  pre_years: <共同支持的 2–5 期，默认 3>
  post_years: <共同支持的 1–4 期，默认 3>
transform:
  winsorize: <二值 Y 填 0；连续 Y 可填 0.01>
seed: <运行稳定 seed>
```

- X 必须由文档证据与首次实施期确定性生成，不是模型猜出的字段。
- 注册前抽查至少 20 个处理地区的状态方向。
- 窗口取各主批次共同支持，不得按显著性选窗口。
- `window.post_years` 是估计量定义的一部分，不是画图范围。
- 它会截断 `callaway_santanna` 与 `sun_abraham` 的事件窗，对 `feols` 则是空操作。
- 同一规格下 `feols` 的 beta 与 CS/SA 的 beta 不可直接比较，除非窗口覆盖全部处理后期。
- 主规格和交叉验证必须用相同的 Y、X、cohort、样本、窗口、固定效应与聚类。
- 换 Y 时保持同一政策 X、样本、固定效应和聚类。
- `controls` 默认空；只有明确在政策前决定的 role=control_candidate 滞后列才可加入。
- role=outcome、role=excluded、实施后形成的列不得进入 `controls`。
- 连续 Y 不能同时作控制；测量过程列只用于敏感性。
- 处理在地区层时不得改成实体聚类求更小标准误。

## 必做诊断清单

- `propose_claim.planned_diagnostics` 固定填 `[pre_trend, placebo, negative_control]`。
- `pre_trend` 检查实施前系数的联合显著性和方向，不逐个挑 p 值。
- 任一主批次不通过时不能报稳定因果效应，优先改 `cannot_identify`。
- 主估计本身不显著且只陈述当前规格时可报 `null`，但不能写成政策无效。
- `placebo` 使用提前的伪实施期；同方向复现时改 `cannot_identify`。
- `negative_control` 使用理论上不响应政策的结果，其他规格字段保持不变。
- 负控不通过时先按批次和合格对照重估；仍不通过则改 `cannot_identify`。
- 诊断未执行或 fallback 不得写成通过。
- 三项都通过后仍报告分批次结果、对照定义、事件窗和 CS/SA 交叉验证结果。
- profile 披露测量缺陷时，另跑对应共同样本敏感性并报告 beta、p、n。
- 每个批次都要单列处理地区、合格对照、窗口和估计样本量。
- `null` 或 `cannot_identify` 的等级填 `NA`；诊断通过不自动授予更高等级。
