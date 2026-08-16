---
name: literature-positioning
description: 研究结论需要检索既有发现并限定贡献与措辞边界时使用。
metadata:
  family: process
  order: 220
---

# 文献定位与贡献边界

## 适用条件

- 已从 profile 明确 X、Y、目标总体、任务期和识别档位后再做定位。
- 用 `query_panel` 验证研究问题依赖的变异确实存在。
- X 为地区层连续暴露时，至少 30 个地区应有非零跨期标准差。
- Y 必须使用 profile 指定的 role=outcome 主测量列。
- 已知受长度、截断或饱和影响的替代列只能作稳健性，不能包装成新贡献。
- 先调用一次 `search_known_findings` 做精确检索，再做一次概念扩展检索。
- 精确检索填入 X、Y 的研究构念，并加入总体、任务期和识别策略关键词。
- 扩展检索保持 X 构念不变，替换 Y 的同义概念或相邻结果。
- 只有存在可命名冲击时，才增加政策全称与首次实施层级的检索。
- 每次读取匹配类型、近邻条目、总体、时期、条件、方向和强度。
- 合成或流程测试条目只能验证检索功能，不能当外部文献证据。
- 同一 X、Y、总体、时期和设计的精确命中，应定位为重复验证。
- 同一 X、Y 但总体、时期或事先定义条件不同，才可能是边界扩展。
- 同一 X 但 Y 不同，只能说结果维度扩展。
- 方向相反只有在测量、样本和识别强度可比时才称冲突。
- 一个显著、一个不显著不等于方向冲突。
- 检索无命中只允许写“只读已知发现视图未找到近邻”。
- 不允许由此推断所有外部文献都不存在。
- 贡献边界不能超过数据与识别来源；先定档位，再写标题与摘要。
- 门槛数字和检索结果未记录前不得 `propose_claim`。

## 否决条件

- X 在少于 20% 的实体中有跨期变化，或有效变化实体少于 100 个时，否决面板 FE 定位。
- 触发后换 `design-cross-section-ols`，不要把弱组内变异写成面板贡献。
- profile 显示候选 X 的最高频值占比达到 90% 时，否决该测量。
- 换同构念且 variation=continuous 的 X；没有替代则报 `cannot_identify`。
- 找到可命名政策、至少 2 个实施批次且有合格对照时，否决普通相关问题。
- 多批次换 `design-did-staggered`；共同事件换 `design-event-study`。
- 精确命中相同总体、时期、条件与方向，且本轮无新识别或新结果时，否决“首次发现”。
- 此时改为复现，或事前选择 profile 可验证的新总体、时期或结果。
- 所谓新条件依赖 profile 中不存在的列时，立即否决。
- 检索重合后临时寻找显著分组，或按结果移动样本边界，否决异质性贡献。
- `run_speccurve` 中同号且显著规格占比低于 0.50 时，不把单一规格定位为稳定事实。
- `negative_control` 不通过时，普通相关贡献退回探索性事实。
- 事件设计的 `pre_trend` 或 `placebo` 不通过时，否决政策效果定位。
- 引擎不支持的方法只能作描述性辅助，不能写进贡献句冒充正式估计。

## 规格模板

无可命名冲击时，文献定位基准沿用面板条件相关规格：

```yaml
estimator: feols
y: <从 profile 选择 role=outcome 的主测量列>
x: <从 profile 选择 role=treatment 的处理列>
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

- X 与 Y 的构念配对从 profile 的 description、measurement 和 unit 核对。
- 未发现冲击时，规格只能支撑相关性措辞。
- 发现冲击后由对应 design skill 重新给规格，本 skill 不编造处理列。
- 贡献句必须同时写总体、时期、X、Y 与识别档位。
- 引用 `estimate` 的 beta、se、ci、p、n、method 和 `spec_id`。
- 不得引用工具返回的 `p_adjusted`；多重校正按冻结主假说族另行计算。
- `controls` 默认空；role=outcome、role=excluded、同期或未来形成的列不许作控制。
- profile 披露的测量缺陷必须进入贡献边界，而不是只放脚注。

## 必做诊断清单

- 普通面板 FE 填 `[negative_control, wild_cluster_bootstrap, multiple_testing]`。
- 可命名冲击的事件设计填 `[pre_trend, placebo, negative_control, wild_cluster_bootstrap, multiple_testing]`。
- `pre_trend` 不通过：政策效果定位改 `cannot_identify`。
- 主估计不显著时可报 `null`，但不能声称没有效应。
- `placebo` 不通过：停止“政策实施后”措辞，转 `design-shock-discovery` 复核时点。
- `negative_control` 不通过：普通 FE 降为探索性事实；事件设计无法排除共同冲击时改 `cannot_identify`。
- `wild_cluster_bootstrap` 不通过：原显著方向降为 `null`。
- 返回 fallback 时记“未执行”，不得保留更强贡献句。
- `multiple_testing` 不通过：未经校正的单项显著结果降为 `null`。
- 所有诊断通过仍服从识别措辞阶梯，诊断不能替代外生来源。
- 面板 FE 且未来项显著时只能写“同期相关”或“探索性事实”。
- 面板 FE 且未来项不显著时可写“正相关且未检出前置效应”，仍不得写因果。
- 可命名冲击且 `pre_trend`、`placebo` 通过时，可写“政策实施后”，不得写普遍或必然。
- `null` 与 `cannot_identify` 的等级填 `NA`；措辞档位不能绕过等级前置条件。
