---
name: design-panel-fe-ols
description: 无明确外生冲击、但处理变量有个体内跨期变异时使用面板固定效应。
metadata:
  family: design
  order: 10
---

# 面板双固定效应 OLS

## 适用条件

- 先查 `<dataset_profile>`，只从 role、measurement、variation 与缺陷说明选变量。
- 仅当连接器提供文档能力且题目声明外部事件时，才用 `read_documents` 找政策名称、发布机关、首次实施期和实施对象。
- 该条件成立时，再用 `search_known_findings` 核对制度解释，不从结果走势反推故事。
- 连接器无文档能力或题目未声明外部事件时，不得硬做政策取证。
- 此时改为审计 profile 中 X 的构造方式与暴露来源；若暴露由样本数据内生聚合，因果口径必须降级。
- 能命名冲击、首次实施期完整且有多个批次时，转 `design-did-staggered`。
- 能命名共同冲击且至少有 2 个事前期时，转 `design-event-study`。
- 找不到合格冲击才使用本设计，显著结论以 `conditional` 为上限。
- 不显著只能报当前规格未发现稳定条件相关，不能解释为没有因果效应。
- X 必须来自 role=treatment，且同一 role=entity 单位内存在跨期变化。
- 用 `query_panel` 分段取得实体维、时间维和候选 X，再交 `run_python` 汇总。
- 至少 30% 的实体有不少于 2 个不同 X 值，且有效变化实体不少于 100 个。
- 至少 60% 的估计实体应有不少于 2 个非缺失期；低于该值只作脆弱证据。
- X 的最高频值占比必须低于 90%；达到或超过该值视为近饱和。
- profile 若把主结果标为 measurement=binary，就不得改用同构念的计数或强度冒充主结果。
- profile 若披露文本截断，二值结果也可能漏掉首次出现在截断点后的概念。
- 此时禁止写“二值结果不受影响”，并预先登记排除截断记录的同规格敏感性。
- controls 默认为空；固定效应已吸收稳定实体差异和共同时间冲击。
- **门槛数字未跑出前不得调用 `propose_claim`。**
- 仅在“有文档能力且声明外部事件”的设计下，押注前记录文档命中数、已知发现命中数、可命名冲击数、时点缺失率、批次数。
- 连续数据内生构造的暴露不适用上述政策批次数字；改报构造公式、暴露来源、赋值层和留一或聚合规则。
- 还必须记录：变化实体占比与数量、两期以上实体占比、X 最高频值占比。
- 任何数字都从当前 profile 对应的数据指纹现算，不使用旧运行数字。

## 否决条件

- 有不同 X 值的实体占比低于 20%，或有效变化实体少于 100 个时否决。
- 20%–30% 是边界区，只能保留补充规格并申报弱组内变异。
- 否决后换 `design-cross-section-ols`，不得让固定效应吸收掉几乎全部处理。
- 可命名政策的首次实施期缺失率为 0 且至少有 2 个批次时，换 `design-did-staggered`。
- 只有一个共同事件且至少有 2 个事前期时，换 `design-event-study`。
- X 与 Y 同期互为因果且无法证明 X 先发生时，只能报 `conditional` 或 `cannot_identify`。
- 当前正式估计只支持 `feols` 与 `event_study`；其他方法的辅助结果不得提升口径。
- X 在 90% 以上样本取同一值时，换 profile 中同构念且 variation=continuous 的处理列。
- 主结果误用受长度或截断污染的替代测度时，改回 profile 指定的主测量列。
- 当 X 的 variation=continuous 且在 role=geo 层变化时，必须同时加载 `design-continuous-exposure`。
- 该 skill 的 t+1 前置项和地区特定趋势是适用性闸门，不是可选稳健性。
- 两项闸门未完成前，不得对显著结果调用 `finalize_claim`。
- profile 披露 role=excluded 的测量缺陷列时，不得把该列塞进控制变量“消掉”缺陷。

## 规格模板

```yaml
estimator: feols
y: <从 profile 选择 role=outcome 的主测量列>
x: <从 profile 选择 role=treatment 且 variation=continuous 或 discrete 的列>
controls: []
fe:
  - <role=entity 的维度列>
  - <role=time 的维度列>
cluster: <处理实际赋值层对应的列；允许 role=geo、role=sector 或 role=entity>
sample_filter: "<显式写任务期上下界与预先声明的样本条件>"
window:
  pre_years: 0
  post_years: 0
transform:
  winsorize: <二值结果填 0；连续结果按预注册规则填 0 或 0.01>
seed: <运行稳定 seed>
```

- X 与 Y 的构念配对关系从 profile 的 description 与 unit 核对，不跨构念拼接。
- `controls: []` 是默认规则，不是数据集事实。
- 只有 profile 与制度时序都证明某列先于处理，才可加入 role=control_candidate 的滞后列。
- 任何 role=outcome、role=excluded、同期或未来决定的列都不得进入 `controls`。
- 潜在处理后变量可另建 Claim 作结果，不能既作结果又作控制。
- `sample_filter` 必须显式包含任务期上下界，不得依赖上游切片隐式限期。
- `feols` 下 `window` 不截样本；`sample_filter` 缺少显式时间上下界时不得登记。
- 交错 DiD 下 `window.post_years` 是估计量定义的一部分，不是画图范围。
- 同一份规格下 `feols` 与交错 DiD 的 beta 不可直接比较，除非事件窗开满并覆盖最长处理后期。
- 聚类层级跟随处理赋值层；处理在地区期层变化时不得改成实体聚类求显著。
- `winsorize` 只作用于连续结果和连续控制，不改变二值结果。

## 必做诊断清单

- profile 有制度化诊断可识别的负控结果列时，`propose_claim.planned_diagnostics` 填 `[negative_control, multiple_testing]`。
- profile 没有该类列时，`planned_diagnostics` 不得承诺 `negative_control`，只填 `[multiple_testing]`。
- 此时改用 profile 中理论上不响应的真实结果列登记手工负控规格，并在 `caveats` 申报制度化工具边界。
- profile 连手工负控结果也不提供时，明确登记“负控结果列不可用”，不得编造诊断成功。
- 负控的可执行替代路径是：同 X、控制、固定效应、聚类和样本，只替换为理论上不响应的 Y。
- 用 `register_spec` 登记负控规格，再调用 `estimate`，以 `spec_id` 与 p 值记账。
- 制度化 `negative_control` 未执行时，必须逐字写“手工负控规格 `<spec_id>` 估计 p=…；制度化 `negative_control` 诊断未执行”。
- 只替换编号和 p 值，整条 caveat 到此结束；不得追加“通过”“未否决”“未触发降级”“支持主结论”等评价性后缀。
- 负控 p<0.10 且共同冲击无法排除时，显著结论改为 `cannot_identify`。
- 调用 `wild_cluster_bootstrap` 后，任何 fallback 一律记“未执行”，不得写 pass 或通过。
- fallback 不是独立重抽样证据，也不能覆盖小聚类风险。
- `multiple_testing` 必做；不得引用工具返回的 `p_adjusted`。
- 主假说族只含本条运行预注册的主规格；负控、截断敏感性和其他稳健性规格一律排除。
- 预注册时冻结主假说 p 向量，不得按调用时点扩缩。
- 单条运行只看到自己的主 p 值时，校正必须标为“运行内校正（下界）”。
- 批次级多重检验是归档硬闸门；运行内下界不能替代同批校正。
- 未收齐同批全部主规格 p 值时，不得把该批主结论归档为显著，也不得宣称批次校正完成。
- 收齐同批全部主规格后，用 `run_python` 统一执行 BH 或 Bonferroni，并报告向量、方法和逐项结果。
- 收集 p 向量时必须拒绝负控与敏感性规格；它们不得以任何理由进入主假说族。
- 校正后不显著时改报 `null`；方向大幅翻转且无法解释时改 `cannot_identify`。
- profile 披露截断时，必须报告主样本与排除缺陷样本的 beta、p、n 和变化百分比。
- 系数变化超过 30% 时禁止写“影响有限”；变号或绝对值变化超过 50% 时最多报 `conditional`。
- `finalize_claim` 必须按 profile 的 layer_counts 报“源层→链接层→任务筛选→完整案例→固定效应样本”逐层 n。
- 逐层 n 必须限定在共同时间范围，并同时报告总体分母与目标子群分母；不得跨年份或跨子群混算。
- 企业覆盖率、跨期行覆盖率、任务期行覆盖率必须分母分开、依次标名，不得混成一个数。
- 外推句固定为：“本结论仅适用于 profile 中完成链接并进入估计层的实体期观测，不得外推到未链接总体。”
- 用处理前 role=control_candidate 与 role=sector 列生成匹配/未匹配标准化均值差表，并并列报告两组均值、标准差与样本量。
- 任一绝对标准化均值差超过 0.25，必须写明该维度不具代表性，并把外推限制到匹配样本。
- 比较相邻两层保留率，明确点名损失比例最大的主要流失环节；并列时全部报告。
- 没有事件时点时不申报 `pre_trend` 或 `placebo`，不要为凑诊断编造时点。
- `null` 与 `cannot_identify` 的等级一律填 `NA`；普通 FE 的 `conditional` 未获 L1 前也填 `NA`。
- L3 不得绕过 L1/L2 的前置条件，诊断通过也不会自动升级识别来源。
