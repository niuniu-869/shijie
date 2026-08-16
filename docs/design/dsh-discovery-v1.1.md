# dsh-discovery-v1.1: IdeaCard 驱动的自主知识发现增量升级

日期：2026-08-14
基线：`f4f42f2`（`dsh-discovery-v1.0`）
项目版本：实现完成后由 `0.1.0` 升至 `0.2.0`

## 0. 目标与边界

本轮不重做 dsh、Python Actor、研究工具、账本、裁决或批次系统。在现有链路前增加
“自主形成研究主张”的能力，并在现有主回归之后增加确定性发现晋级与真实发现回写。

最终验收只有一条：**真实 dsh 在未见 X-Y 联合结果前自主形成 IdeaCard，并由系统独立
晋级、落库至少 5 条不同的正式发现。**

保留：

- dsh 负责模型循环；Python `_ActorRuntime` 负责制度与计算。
- 现有 12 个研究工具与 `propose_claim -> register_spec -> estimate -> finalize_claim` 主链。
- 现有 15 个 skill、连接器、DatasetProfile、账本、RunRecord、批次和复核脚本。
- `auto_enum_v1` 继续作为受控批次和 benchmark，不被自主发现任务族替代。

明确不做：holdout、跨库复证、多 Agent 投票、自动论文、把所有诊断升级为发现硬门。

## 1. 用户拍板

1. 知识发现的基本单元是 IdeaCard / 研究主张，不是变量组合。
2. IdeaCard 在未看 X-Y 联合结果时形成；冻结后使用完整样本执行一次正式主回归。
3. 主回归晋级条件同时满足：
   - 主系数 `p < 0.05`；
   - beta 方向符合 IdeaCard；
   - 95% CI 为有限数、顺序合法且不跨 0；
   - 主规格身份、样本筛选与聚类口径合规。
4. 方向相反但显著不能改写原 IdeaCard；本轮归档为未晋级，可成为后续新 IdeaCard 的线索。

## 2. 增量架构

```text
autonomous_discovery_v1 任务（只给数据范围，不给 X/Y）
        |
        v
dsh 加载 research-question-framing + 现有 design skill
        |
        v
propose_claim 扩展：一次性冻结 IdeaCard + 预注册
        |
        v
现有 register_spec(role=main) -> estimate -> finalize_claim
        |
        v
Python PromotionGate（不由模型裁决）
        |
        +-- pass  -> RunRecord/promotion.json + 真实发现 registry
        +-- fail  -> RunRecord/promotion.json，保留 null/opposite/invalid 原因
```

### 2.1 IdeaCard

`Preregistration` 增量增加：

- `motivation`：现实问题与重要性；
- `population`：目标总体；
- `contribution`：预期新增知识；
- `falsification`：什么结果会推翻主张；
- `idea_source`：形成主张所依据的非联合结果证据；
- `created_without_joint_xy_access=true`：由服务端写入，不接受模型覆盖。

`propose_claim` 保持原工具名，避免平行状态机。现有字段继续有效。

### 2.2 自主任务族

新增 `autonomous_discovery_v1`，参数只包含数据范围、候选样本域与固定窗口，不含 X/Y。
任务面板仍为当前 linked connector 的完整可见面板；dsh 从 DatasetProfile 中自行选择合法的
`role=treatment` 与 `role=outcome` 字段。

### 2.3 预结果访问边界

在 `autonomous_discovery_v1` 且尚未 `propose_claim` 时：

- `query_panel` 一次只能请求一个候选 treatment 或 outcome；维度列可同时请求。
- 禁止一次请求两个及以上候选研究变量，防止联合预览、分组比较和相关性扫描。
- `run_python` 同样只能取得一个候选研究变量及维度列。
- foreign `bash/read` 在预注册前出现即把运行标记为 `pre_result_boundary_breached`；该运行不得晋级。
- 其他历史任务族保持当前按任务 X/Y 的锁，不改变既有行为。

### 2.4 主规格身份

`Spec` 增加 `role = main | negative_control | robustness | sensitivity`，默认 `main` 以兼容旧调用。
每个 claim 只能有一个 `main`。它的 X/Y 必须等于 IdeaCard，且必须第一个完成正式估计。

删除 ClaimCompiler 的“最后一个估计规格”兜底。`finalize_claim` 不提交或提交错误主规格时，
服务端使用显式 `state.main_spec_id`；不存在时拒绝归档，而不是猜测。

### 2.5 PromotionGate

确定性晋级字段：

```yaml
promotion:
  passed: true
  reason: main_regression_pass
  idea_id: idea_...
  main_spec_id: spec_...
  checks:
    p_lt_0_05: true
    direction_matches: true
    ci_valid_and_excludes_zero: true
    spec_matches_protocol: true
    sample_compliant: true
    cluster_compliant: true
    pre_result_boundary_intact: true
```

样本合规首版采用可机械判定的合同：最终 main spec 的 `sample_filter` 与冻结规格一致，估计
样本 `n > 0`，所需字段无静默替换。聚类合规要求 cluster 等于 DatasetProfile 对该 treatment
声明的赋值层；首版 linked 任务固定要求城市层聚类且有效聚类数不少于 30。

### 2.6 真实发现回写

保留 `known_findings.yaml` 作为只读 fixture，不让真实运行并发修改代码资产。新增运行时 registry：

`runs/findings/real_findings.jsonl`

只由 PromotionGate 成功事务追加，字段包含 idea/run/spec、X/Y、方向、beta/CI/p/n、样本总体、
数据与词表指纹、Claim 和账本链头。以 `(x, y, population, sample_filter)` 去重；重复成功运行
更新 evidence 引用但不重复计为新发现。

## 3. 分阶段实现与单测

### 阶段 A：IdeaCard 契约

- schema 与工具参数快照；
- `propose_claim` 写入不可修改的完整 IdeaCard；
- 缺字段、空字段、非法方向拒绝；旧 scripted fixture 保持兼容。

单测：schema、tool schema、Actor propose lock、RPC 参数类型、ledger round-trip。

### 阶段 B：自主任务族与访问边界

- 新任务不含 X/Y；DatasetProfile 仍完整可见；
- 单变量查询通过，双研究变量查询拒绝；
- propose 后联合数据解锁；foreign tool breach 可审计且禁止晋级。

单测：taskgen、query_panel、run_python、foreign ledger、旧 auto_enum 回归。

### 阶段 C：主规格与晋级

- Spec role；唯一 main；显式主规格绑定；PromotionGate 全分支。

单测：p/方向/CI/spec/sample/cluster/boundary 七项逐项反例，加一条完整 pass。

### 阶段 D：真实发现 registry

- 成功事务追加；失败不写；去重；损坏尾行拒绝；并发追加不交错。

单测：store contract、幂等、并发、RunRecord promotion artifact。

### 阶段 E：端到端

- scripted dsh/RPC 轨跑出一条 pass 和一条 fail；
- 真实 dsh 单条 happy path；
- 自主批次循环直到 5 条不同发现或候选空间耗尽。

## 4. 一票否决条件

- IdeaCard 前能取得两个候选研究变量的联合数据；
- 模型能覆盖 `created_without_joint_xy_access` 或 promotion 结果；
- Claim 主估计仍依赖规格顺序猜测；
- `p >= 0.05`、方向相反、CI 跨 0、样本/聚类违规仍写入真实 findings；
- 同一发现重复运行被计成多条；
- 旧 `auto_enum_v1`、Python actor 或 dsh 研究主链回归；
- 最终没有由真实 dsh 自主形成并晋级的 5 条不同发现。

## 5. 版本规则

- 工作流：`dsh-discovery-v1.0` -> `dsh-discovery-v1.1`。
- 项目包：功能落地时 `0.1.0` -> `0.2.0`。
- dsh 工具插件：`0.0.1` -> `0.1.0`。
- skill 名称保持语义化且无版本后缀；新增 `research-question-framing`。
- task family 使用 schema 版本后缀：`autonomous_discovery_v1`。
- 工具 schema artifact 仍为 v1 格式；字段增量通过快照与兼容测试管理，不静默改语义。
