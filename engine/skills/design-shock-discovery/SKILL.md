---
name: design-shock-discovery
description: 连续相关受共同趋势威胁，需要从制度文本发现地区政策冲击时使用。
metadata:
  family: design
  order: 70
---

# 冲击发现

## 适用条件

- 连续暴露前置项显著、地区趋势削弱主效应，或研究尚无可命名冲击时使用。
- 本阶段先产出候选清单，不在当前锁定运行直接消化新冲击。
- 候选清单至少包含政策全称、生效期、覆盖地区、首次本地落地证据和出处。
- 只接受能区分地区首次落地时间的政策，不把全国口号首次出现当地区冲击。
- 先用 `list_data` 查看可用文档源、字段、时期与 profile 的 known_defects。
- 再用 `read_documents` 检索政策名、获批、入选、启动、实施等本地动作。
- 若需结构化扫描，可用 `run_python` 读取当前运行明确允许的只读输入。
- 先检查实际 schema，再引用字段；不得预设外部数据库表名或路径。
- 初筛结果必须回到 `read_documents` 复核原始文本，不能只信抽取句。
- 对每个候选地区核对候选前一期无同一政策本地落地表述。
- 候选期必须存在明确本地启动、获批、入选或实施表述。
- “可命名”同时要求：政策名明确、时期明确、地区时点有差异、至少 3 个地区重复识别。
- 同一政策至少应有 2 个不同首次实施期，才推荐交错设计。
- 每个地区至少保留一条原文摘录、报告期和可复核来源引用。
- 冲击前分层变量只能使用严格早于首次实施期的最近可得值。
- 候选发现的门槛数字未跑出前不得 `propose_claim`：地区数、时点数、证据覆盖率都要现算。

## 否决条件

- 候选句只有“推进试点”等泛称，没有可定位政策名时直接丢弃。
- 原文只转述上级政策，未声明本地获批、入选、启动或实施时不认定处理。
- 候选前一期已有同一政策本地落地表述时，继续向前查找并修正首次期。
- 所有地区同一期发生、没有横截面时点差异时，回 `design-panel-fe-ols`。
- 只在 1–2 个地区发生时样本不足；继续找其他政策，找不到则回面板相关设计。
- 覆盖不少于 3 个地区但只有一个首次期时，只能推荐 `design-event-study` 的共同事件版本。
- 同名政策在不同地区含义明显不同，必须拆分后重新检查支持数。
- profile 的 period_range 无法提供至少 3 个事前期和 2 个事后期时，暂不进入估计。
- 冲击前分层没有滞后值时，不得补用同期或事后值。
- 用事后履约、文本或企业表现定义暴露属于处理后变量，发现后删除并重启预注册。
- **新提取冲击不许塞进已经成功 `propose_claim` 的运行。**
- 当前运行已锁定时，完成候选清单后停止，不调用 `register_spec`、`estimate` 或 `finalize_claim`。
- 候选只能用于新的运行，并由下游 design skill 重新给规格与诊断。
- 当前引擎不支持的方法只能作描述性辅助，且不得提升因果口径。

## 规格模板

候选确认后，在新运行按变异形态选择下游设计；下面是事件研究骨架。

```yaml
estimator: event_study
y: <从 profile 选择 role=outcome 的主测量列>
x: <由已确认首次实施期物化的 role=treatment 状态列>
controls: []
fe:
  - <role=entity 的维度列>
  - <role=time 的维度列>
cluster: <冲击赋值层的 role=geo 列>
sample_filter: "<显式写共同支持期、覆盖地区与合格对照>"
window:
  pre_years: <共同支持且至少 2 期>
  post_years: <共同支持且至少 1 期>
transform:
  winsorize: <按 Y 的 measurement 预注册>
seed: <新运行稳定 seed>
```

- 政策全称必须能在每条证据摘录中逐字定位，不能由模型另造名称。
- 生效期使用各地区首次本地落地期，不用全国发布日期替代。
- 覆盖地区去重后至少 3 个，并报告不同首次期数量。
- 同一地区有冲突时期时列出冲突，暂缓推荐。
- 交错时点优先下游 `design-did-staggered` 与 `design-event-study` 联用。
- 稳定事前暴露可用且需要第三维时推荐 `design-triple-diff`。
- `controls` 默认空；严格早于冲击的 role=control_candidate 才能加入。
- role=outcome、role=excluded、冲击后形成的变量不得作控制。

## 必做诊断清单

- 当前发现阶段不调用 `propose_claim`，因此不在锁定运行填写新的 `planned_diagnostics`。
- 候选质量检查固定为：政策名可定位、首次期可复核、覆盖地区不少于 3、至少 2 个首次期。
- 任一检查不通过，候选留在“未采用”列表，不进入新估计运行。
- 新运行使用事件设计时，`propose_claim.planned_diagnostics` 填 `[pre_trend, placebo, negative_control]`。
- 推荐 `design-triple-diff` 时，至少填 `[pre_trend, placebo]`。
- `pre_trend` 不通过：新运行改 `cannot_identify`，并复核时点与预告效应。
- `placebo` 不通过：停止政策效果措辞，回到候选清单重新取证。
- `negative_control` 不通过：检查共同地区冲击，无法排除时改 `cannot_identify`。
- 新运行原文复核推翻时点时，停止估计并重新生成候选，不在锁定 claim 内改期。
- 任何诊断未执行、缺 p 值或 fallback 都不能写成通过。
