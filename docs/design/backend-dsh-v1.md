# 实界引擎规格 v2（以 dsh 为骨架重建）

状态：设计稿第二版，v1 已被两轮独立审查推翻，推翻清单见第 13 节
日期：2026-08-09
上游：DeepSeek Harness 快照 `snapshots/20260808T121140Z-7f25d3e98c`（commit `1a2be98`），检出于 `<DSH_ROOT>`

## 0. 这份文档管什么

引擎层重建的唯一事实源。取代 `实界_系统架构_v1.md` 中关于 Actor 循环、账本实现、沙箱与 API 层的部分。

站点两层的事实源不变：刊物层 `site-spec-v3.md`、机构层 `site-spec-v4-desk.md`、接口契约 `api-schema-v1.md`。

**本版与 v1 的根本差别是重心**。v1 按「环境即产品」写，优化账本保真与评测基准。v2 按用户 2026-08-09 的定位拍板重写：**产品是智库，环境是让智库结论可信的机制，评测基准是比赛展示。**

## 1. 项目定位（决定后面每一条取舍）

按用户拍板，三个身份的优先级是：

1. **智库产品**——AI 持续产出可发表的社科发现，给人读。
2. **比赛作品**——复赛窗口约至 2026-08-24。
3. **评测基准**——为前两者服务的可信度论证与展示，不是独立目标。

### 由此确立的第一优先级

已交付的初赛文档在图 1 脚注写明：说做落差 3.1 倍这个结果「由确定性管线计算，**非 Agent 自主产出**」。而 Agent 自主完成的首个真实数据运行 `run_20260802T180321026967Z_s42_60cc3e6e` 的结论是 `verdict=null`。

**即：至今没有任何一条可发表的发现是 Agent 自主产出的。**

这是重建的首要目标，也是唯一的成败判据。所有其他工作——账本、复现、参照系——都是为「这条发现可信」服务的证据层，不能反客为主。

### 由此确立的取舍原则

- 凡是能提高 Agent 真实产出能力的，优先。
- 凡是只服务于「评测基准」叙事的，降级到展示层，不占 Gate。
- 既有代码全部视为占位符（用户拍板），按该怎么建来建，不按怎么少改来建。

## 2. 决策台账

用户 2026-08-09 拍板十一项：

1. 后端整体重做，`runs/` 运行产物真删（已执行）。
2. dsh 作主进程。
3. dsh 未来会开源，本项目拉取使用合规；复赛审核前会开源，初赛不需要交代码。
4. 真实数据为自购，**完全没有授权红线**；此前记忆中的「CSMAR 版权红线」是错误事实，已删除。
5. 数据**不进 GitHub 仓库**——这是我们的选择（体积与不公开原始数据），**不是外部授权强制**。
6. 环境层同样是从零建，既有实现是占位符与设计稿。
7. 既有参照系数字与全部运行产物作废。
8. 本轮要做：后端重做、参照系重跑、站点接回。路演材料半天，不占 Gate。
9. 新 Actor **放得很开，靠制度兜底**（挂载 Code Mode 与受控工作区）。
10. 定位：智库产品 + 比赛作品；评测基准是展示。
11. 魔改落在插件层，不动 `agent-loop`（编排者建议，用户未反对；理由见第 12 节）。

### 需要在复赛材料中更正的口径

初赛已交文档 2.1 固定规则第 3 条与 4.3 节称真实数据「受订阅授权限制」。按拍板 4，该表述不成立。复赛材料改为：数据不入仓库是本项目的选择（体积、不公开原始数据），并保留个人信息列不读取这一条作为处理规范。**不得再把不存在的外部约束写成环境设计规则。**

## 3. 目标架构

```
dsh 进程（configs/shijie.cordis.yml）
├─ agent-loop / compaction / 会话 / 工作区 / Code Mode      [上游原生]
├─ dsh-shijie-ledger       持久化后端，物理记录层算链        [魔改点 ①]
├─ dsh-shijie-institution  领域事件族 + 同步折叠 + 单调守卫  [魔改点 ②]
├─ dsh-shijie-blind        真值隔离：模型请求前扫禁词        [魔改点 ③]
├─ dsh-shijie-tools        研究工具集                        [魔改点 ④]
│     └─ 工具 execute（异步）调 Python 领域服务
└─ 不挂载：telemetry、web、lsp

Python 公共域服务（进程 A，模型可达）
└─ taskgen(public) / connectors / metrics / compile / findings

Python 裁决服务（进程 B，模型不可达，见 3.2）
└─ TaskPrivate / Oracle / Guard / Scorer
```

### 3.1 三条边界

**边界一：制度检查在 dsh 侧同步完成，领域计算在 Python 侧异步完成。**

这是 v1 最大的错误来源。dsh 的单调守卫（`ctx.tools.guard()`）是**同步函数**，跨进程 RPC 必然异步，因此「守卫调 Python 判断能不能做」不可实现。

正确划法：

- **守卫只做本地可判定的检查。** 制度状态（预注册了什么、登记了哪些规格、当前修订版本）由 `dsh-shijie-institution` 从已落库的 `shijie/*` 事件**同步折叠**得到，守卫读这份本地折叠。「未登记规格不得估计」是纯本地判定，不需要问 Python。
- **裁决走工具执行路径，不走守卫。** Agent 调 `finalize_claim` → 工具 `execute`（异步，可以调 Python）→ 裁决服务编译并判定 → 结果回写 `shijie/verdict`。守卫在这条路上的职责只是「没预注册不许 finalize」。

**边界二：五值是 Agent 的主张，不是裁决器的输出。**

v1 写了「模型不得写入五值」，这会删掉系统的核心机制。实际语义是：

- Agent 通过 `finalize_claim` 提交 `ClaimDraft`，其中**包含它主张的五值**；
- 裁决器判定这个主张对不对，产出的是 `Verdict` 与 `Score`。

两者必须在数据结构上分开命名（`claim.verdict_value` 与 `adjudication.result`），不得混用一个字段。Agent 能写前者，永远写不了后者。

**边界三：真值与公共域分进程。**

`TaskPrivate`、Oracle 真值、评分函数放进程 B，与模型可达的公共域进程 A 物理隔离，不同 RPC schema、不同文件权限。进程 B 只接受已关闭的 Claim 摘要与规范日志头哈希，不暴露任何按需查询接口。

工具白名单不是隔离——一个通用 RPC、一个调试端点、一次路径穿透就能读到真值。

### 3.2 放开工具后，制度靠什么兜住

按拍板 9，挂载 Code Mode 与受控工作区。担心的是 p-hacking：Agent 把一个规格拆成一百次调用，挑一个好看的报。

核查结论是**放开反而让制度更有牙**（`packages/core/tools/src/code-mode.ts:564` 与 `tests/code-mode.spec.ts:970` 已核实）：Code Mode 里每一次 sub-call 都重新走完 `prepare/dispatch/finalize/finish`，即重新进入 pre-execute、guard、around、post、finalize、result 全管线。

因此一百次调用就是账本里一百条记录。制度的承压点变成三条，全部是既有机制的加强而非新增：

1. **预注册锁死方向**——押注在前，结果在后，事后不能改。
2. **规格曲线**——本来就是为「你走了多少条路径、同号比例多少」设计的。放开工具后它从抽查变成全量：账本记下的每一次估计都进规格曲线。
3. **主估计只有一个合法来源**——Agent 在工作区里随便算，但作数的估计必须由公共域服务在完整面板上执行并记账。

**新增的 DoD：**在 Code Mode 下跑一条运行，账本中 `shijie/estimate` 的条数必须等于规格曲线的输入点数。两者对不上，说明有估计绕过了记账。

## 4. 魔改点 ①：账本

### 位置

哈希链放在**具体持久化后端的物理记录编解码层**，位于 `PersistenceCoordinator` 之下，不在 Session 事件层。

**不采用 v1 的「包装 JSONL 后端」方案。** `SessionPersistenceJsonl` 同时是 Cordis Service、`PersistenceBackend`，并在构造时创建自己的 coordinator 与监听器，文件原语是私有方法；外面套一层 service wrapper 会产生重复服务、重复监听和两套 coordinator。

采用：**新建后端，实现公开的 `PersistenceBackend`（`packages/session-persistence/session-persistence/src/coordinator.ts:90`），复用 `PersistenceCoordinator`（同文件 :538）。**

### 上游提供的三条前提（已逐条核实）

1. Append-only，已刷盘事件永不重写。
2. seq 连续；`append` 首个 seq 必须等于已存 next-seq；`load` 拒绝中段缺口。
3. `appendBatch` 返回即该批 durable。

### 六条实现约束

1. **不得把哈希字段加进 `SessionEvent` envelope**——`restore` 明确拒绝多余的 envelope key（`packages/core/session/src/index.ts:229`）。哈希属于物理存储行，不属于逻辑事件。
2. **哈希对象是逻辑事件的规范序列化**，不是 zstd 帧、不是文件字节。修复会重新编码帧，chunk 打包会把多个逻辑事件压进一个物理行。
3. **关闭 `packChunks`**，或为行内每个逻辑 chunk 分别保存与重建哈希。首版取关闭，简单可验。
4. **`compression: 'none'`**——机构层 `/repro/` 的判据是浏览器现算哈希，需要明文 JSONL。代价是体积上升，在 `/repro/` 页面注明。
5. **崩溃修复续链，不断链。** 截断到最后一个已验证条目，从该条目的 `entry_hash` 继续为 recovered events 与合成闭合事件算链。**v1 的 `shijie/chain-reanchor` 方案作废**——它既不必要（上游允许 `commitRepair` 重算），又是洗链入口（攻击者可删改历史后插入伪造重锚）。修复本身作为普通事件记录：截断字节偏移、被丢弃字节的哈希、修复原因。
6. **不用旁挂 sidecar 文件。** `commitRepair` 不保证原子，日志与 sidecar 之间崩溃会产生不可判定状态。

### 跨语言哈希口径

浏览器要现算校验，因此序列化必须跨语言一致。Python 现用的 `json.dumps(sort_keys=True)`（`shijie/core/hashing.py:8`）与 TS/浏览器的 `JSON.stringify` 在浮点（`1.0` / `-0` / 指数形式）、Unicode 排序、非法数值上都不等价。

规定：采用 **RFC 8785（JSON Canonicalization Scheme）**，并建立 Python / TypeScript / 浏览器三端共享的边界值语料库（含 `1.0`、`-0`、`1e21`、`NaN` 拒绝、代理对、中文键排序），三端产出必须逐字节相同。此语料库进仓库，作为构建期断言。

链材料另须绑定：哈希算法版本号、genesis 与 `SessionHeader` 的绑定。否则 header 可被整体替换而事件链仍校验通过。

### 诚实边界

链只能发现「改了内容但没有重算后续哈希」的篡改；能重算整条链的攻击者可以伪造完整历史。因此对外表述必须是**内部一致性校验**，除非把最终链头签名或发布到独立位置。机构层 `/repro/` 页面的措辞按此修正。

## 5. 魔改点 ②：制度

### 领域事件

插件通过声明合并向 `SessionEventMap` 追加 `shijie/*` 事件。已核实这类事件自动是 log-only：`SurfaceEventType` 是封闭的三个核心类型，新增类型不能携带 `surfaceOp`，不进入 `deriveMessages()`（`packages/core/session/src/types.ts:307`/`:315`、`index.ts:723`）。因此领域事件不会污染模型上下文。

崩溃修复只识别 core 的 turn / step / tool 边界，未知插件事件走 `default` 分支不被改写（`packages/core/session/src/repair.ts:52`/`:90`）。

### 同步折叠 + 单调守卫

`dsh-shijie-institution` 维护一份从 `shijie/*` 事件同步折叠出的制度状态，守卫读它：

| 规则 | 判定 | 位置 |
|---|---|---|
| 未预注册不得 finalize | 本地折叠 | 单调守卫 |
| 未登记规格不得 estimate | 本地折叠 | 单调守卫 |
| 预注册方向已锁定，不得改写 | 本地折叠 | 单调守卫 |
| 修订次数超限 | 本地折叠 | 单调守卫 |
| 结论对不对 | 需要真值 | **不是守卫**，走裁决服务 |

守卫的性质已核实：`ToolGuard` 只能返回拒绝原因或 `undefined`，没有 allow 返回值，首个拒绝即结束扫描，后续守卫无法翻案（`packages/core/tools/src/index.ts:662`/`:698`/`:935`）。

**不把制度放 `tools/pre-execute`**：它是可重排瀑布，外层监听器可以不调 `next()` 直接覆盖内层 deny——上游自己的测试证明了这一点（`tests/scoped.spec.ts:239`）。

### 两条必须自己补的保证

**invariant companion 不是自动生效的。** 已核实它必须显式挂载，且 invariant 服务可被关闭或过滤；`agent-spine-demo` 启用 goals 时并没有挂 goal 的 invariant（`packages/examples/agent-spine-demo/src/index.ts:226`、`packages/support/invariants/src/index.ts:112`）。因此 `dsh-shijie-institution/invariant` 必须写进组合，并加一条启动自检：未挂载即拒绝启动。

**`session.append()` 不等于已持久化。** 上游 `GoalService` 的先例显示变更返回时只做同步 append，不做 flush（`packages/goal/goal/src/index.ts:541`）。因此裁决、评分、归档这类产生外部副作用的事件，写入后必须显式 `ctx.sessions.flush()` 再执行副作用，并为每个决定带幂等 id。

### 跨进程 exactly-once

工具 `execute` 调 Python 会遇到：Python 已算完并落盘，dsh 在记 `tool/result` 前崩溃；恢复后重试则重复执行。规定：

- 每次调用带稳定 `request_id`（由 dsh 侧从 `session_id + seq` 派生，可重放）；
- Python 侧持久化 inbox/outbox，同一 `request_id` 直接返回上次结果哈希；
- 有外部副作用的调用（写产物、裁决）必须「先 flush 日志、再执行副作用、再记结果」。

## 6. 魔改点 ③：真值隔离

现有实现 `_assert_messages_isolated`（`shijie/actor/loop.py:1273`）在每次模型请求前扫描全部消息，命中 `("track","truth","dgp","oracle")` 即抛错。**这是两轨盲测成立的唯一机械保证。**

dsh 组装消息，因此该守卫必须重做成 `dsh-shijie-blind` 插件，挂在模型请求接缝上，行为不变：命中即中断本次请求并记事件。禁词表与 Python 侧共用一份配置文件，不许两处各写一份。

启动自检：未挂载 `dsh-shijie-blind` 时拒绝启动真值轨任务。

## 7. 魔改点 ④：工具集

`ctx.tools.register()` 接受受支持的原始 JSON Schema，MCP 工具即如此注册（`packages/mcp/mcp-client/src/tools.ts:125`/`:143`）。因此参数类型可以从 Python 侧 schema 生成。

但**不是「只交 schema 就够」**：仍必须提供 `execute` 与 `output.render`。每个工具的 TS 侧是一层薄壳，负责 schema、渲染意图、调用公共域服务、写 `shijie/*` 事件。

工具清单沿用现有语义：`list_data` / `query_panel` / `read_documents` / `propose_claim` / `register_spec` / `estimate` / `run_speccurve` / `run_diagnostics` / `search_known_findings` / `finalize_claim`，加上 dsh 原生的 `run_code` 与受控工作区读写。

### 从 `actor/loop.py` 搬家的清单

v1 声称「删 `actor/` 2,333 行、领域实现零重写」，不成立。`loop.py` 1,305 行里只有约 250 行是模型循环（`run_actor` 骨架与四个消息构造函数），其余是必须搬家的领域编排：

| 现有位置 | 内容 | 新家 |
|---|---|---|
| `_propose_claim` / `_register_spec` | 预注册与规格登记状态机 | `dsh-shijie-institution` 折叠 + 公共域服务 |
| `_estimate` / `_run_speccurve` / `_run_diagnostics` | 领域计算入口 | 公共域服务 |
| `_spec_panel` | 全列面板一致性（Gate 3 强制弃权 bug 的修复点） | 公共域服务，**不许退化** |
| `_finalize_claim` / `_claim_draft` / `_provisional_claim` | 定稿与编译 | 工具 execute + 裁决服务 |
| `_significant_diagnostics_feedback` / `_identification_diagnostics_in_ledger` | 反馈规则 | `dsh-shijie-institution` |
| `forced_abstain` | 强制弃权 | `dsh-shijie-institution` |
| `_nudge_repeated_error` / `_clear_error_streak` | 连续同错停重试 | `dsh-shijie-institution` |
| `_append` / `_next_seq` / `_record_attempt` / `_record_rejection` | 账本写入 | dsh 会话日志 + `dsh-shijie-ledger` |
| `_assert_messages_isolated` / `_actor_safe` | 真值隔离 | `dsh-shijie-blind` |
| `_stable_seed` / `_task_window` / `_attempt_claim_id` | 确定性派生 | 公共域服务 |

`shijie/actor/data_api.py` 同样不是纯工具层——它直接持有并写入 `Ledger`（`:22`、`:93`、`:358`），拆分时必须把记账职责剥离。

**Gate A 之前必须先产出 RPC 方法表**：每个方法的参数、返回、副作用、幂等键、失败语义，以及每项状态的唯一拥有者。没有这张表，Gate B 会变成「重写 ActorRuntime」而不是「工具迁移」。

## 8. 运行产物与站点

### RunRecord 不只是账本

站点与复现还依赖 `run.yaml`、`scorecard.yaml`、`data_manifest.json`、claim / verdict / spec / diagnostics 等产物。现有归档逻辑在将被替换的 `scripts/run_task.py:546`。

规定：定义完整的 RunRecord manifest 与**原子完成标记**。站点只消费带 `COMPLETED` 标记且全部哈希匹配的运行。

### 批次运行

现有批次多个任务共用一条账本、每条事件带不同 `task_id`；dsh 的 `SessionHeader` 只有一个 task 概念。规定：**一任务一规范会话**；批次只保存一份 manifest，引用各任务的最终链头。不做事后拼日志。

站点侧「一账本多成员」的渲染改为读批次 manifest。

### 投影器

引擎侧提供投影器，把规范会话日志投影成站点消费的 `ledger.jsonl` 形态。

**必须写清楚它是什么：投影是派生视图，不是账本。** 投影产物的 seq 与哈希是重新编号的，与规范链不是同一条链。站点页面上凡出现「链校验」字样，校验的必须是**规范日志**，不是投影。`/repro/` 的浏览器现算判据一律指向规范日志文件。

投影器不做裁剪或美化；规范日志里放不下旧形态的信息（如 `assistant/chunk` 全量）作为附加文件提供，不塞进 `ledger.jsonl`。

## 9. 组合清单

`configs/shijie.cordis.yml` 以 `examples/jsonrpc-agent/cordis.yml` 为模板。

挂载：`jsonrpc`、`llm-deepseek`、`agent-spine`、`dsh-shijie-ledger`、`dsh-shijie-institution`（含 `/invariant`）、`dsh-shijie-blind`、`dsh-shijie-tools`、`session-checkpoints`、`token-meter`、`compact-basic`、`code-runtime`、受控工作区 `fs-local` + `fs-policy`。

不挂载：`telemetry`、`web`、`lsp`。

**「不挂载即不存在」不成立，不能只读 YAML 判断。** 已核实三条：配置含 `!!js` 可执行表达式；列表项可以是 bundle，bundle 内部继续 `ctx.plugin()` 挂载大量子插件（`packages/examples/agent-spine-demo/src/index.ts:190`）；任意插件都可以程序化调用 `ctx.plugin()`（`vendor/cordis/src/registry.ts:304`）。

因此工具暴露面必须**在运行时枚举实际发给模型的完整工具 schema**，不能靠读配置文件。这条写进 DoD。

遥测的准确口径：OTel 会话遥测默认模式是 `FULL`，但必须配置 `exporter.url` 才能上传（否则加载失败），上传的是会话日志的投影而非完整原始日志。我们不挂载它，并在 DoD 中用运行时枚举证明。

## 10. 复现路径

1. **有密钥重跑**：`make run` 起 dsh，落规范日志，独立脚本校验链。
2. **无密钥回放**：`packages/support/llm-replay` 支持无密钥重放**已录制**的日志。**录制本身需要密钥**（`packages/support/llm-replay/README.md:13`，`test:snapshot:record` 调真实 API）。对外表述必须是「我们录制，评委无密钥可回放」，不能说成「全程无密钥」。

## 11. 不可规避 DoD

历史教训：可被 `rg` 或一次性渲染满足的验收会被合法地满足而功能没做。以下判据要求运行时证据，且**第 1、4、5、8、9、10、11 条必须由同一条不可变的验收运行贯穿**——不允许每条 DoD 各用一条特制运行。

**账本**

1. 独立脚本（不复用引擎代码）从规范 `.jsonl` 逐行重算全链，三个哈希与文件内值全等。脚本同时用 Python、TS、浏览器三端跑边界值语料库，逐字节相同。
2. 改写日志任意一个字节，脚本报出**首个失配 seq**，且等于被改行。另测：改写后重算整条链的伪造日志能通过校验——据此在 `/repro/` 上如实写明这是内部一致性校验。
3. 强杀进程制造 torn tail，重新加载后链**连续无断点**，修复事件记录了截断偏移与被丢弃字节哈希。
4. 验收运行的事件类型取值数 ≥ 12 且 `assistant/chunk` 计数 > 0。

**制度**

5. 未 `register_spec` 直接 `estimate`：守卫否决；日志有否决记录；**Python 侧 RPC spy 证明该调用从未到达公共域服务**（只证明「没产生事件」不够——可能先执行了再返回否决）。
6. 挂一个试图在 `tools/post-execute` 翻案的测试插件，第 5 条行为不变。
7. 启动时故意不挂 `dsh-shijie-institution/invariant` 与 `dsh-shijie-blind`，进程必须拒绝启动。
8. **运行时枚举**实际发给模型的完整工具 schema（不是读配置），集合与规定清单完全一致，不含 `lsp` / `web_search` / 未申报工具。

**替换真实性**

9. 验收运行带真实 provider request id 与 token usage，`model_id ≠ scripted`，且**是正常归档不是强制弃权**。
10. Code Mode 下运行：账本 `shijie/estimate` 条数 = 规格曲线输入点数。

**站点**

11. 在**空临时目录**中，从指定的新 run id 依次执行 `site-data → site → site-qa`，断言产物内嵌的 run id、链头与输入 manifest 与验收运行一致。**不允许在现有 `site/data/` 上跑**——那里还留着 106 份旧 JSON 与 429 页旧产物，`runs/` 已删也能构建成功。

**基线**

12. `pytest` 全绿，且**固定测试收集数与关键测试名清单**。现有 `make test` 把 pytest「零测试」退出码 5 当成功（`Makefile:40`），必须先修。`ruff` 零新增，`import-linter` 契约 kept 数不减。

## 12. 排期

今日 2026-08-09（星期日）。8-14~8-16 初赛占用。到 8-24 实际 **10 个工作日**：8/10–13（4 天）、8/17–21（5 天）、8/24（1 天）。

按拍板 8，三条工作线都要做，路演材料半天不占 Gate。

- **Gate A（8/10–8/11，2 天）· 可行性与接缝**
  产出 RPC 方法表与状态拥有者表；组合能起；四个插件骨架就位；一条合成轨任务跑完；DoD 1、5、7、8 通过。
  **此 Gate 不过则整体方案重议。** `shijie/actor/` 在此之前不删。
- **Gate B（8/12–8/13 + 8/17–8/19，5 天）· 制度完备与真实产出**
  工具全量迁移；DoD 2、3、4、6、9、10、12 通过；**跑出第一条 Agent 自主产出的、非 null 的真实轨结论**。这一条是本项目的主目标，不是加分项。
- **Gate C（8/20–8/21，2 天）· 参照系**
  新基准批次。样本量必须足以支撑臂间比较；不足则如实披露，不调分。
- **Gate D（8/24，1 天）· 站点接回**
  DoD 11 通过，机构层四页主展换到新运行。

**风险直说**：Gate D 只有一天，Gate B 承担了迁移与产出两件事。若 Gate A 延期，最先牺牲的应当是 Gate C（参照系是展示层，按第 1 节的取舍原则降级），不是 Gate B。

每个 Gate 由编排者独立复跑 DoD，不接受实现者报告作为证据。

## 13. v1 推翻清单

两轮独立审查（codex 对本仓库、codex 对 dsh 源码）推翻的 v1 结论：

| v1 说法 | 实际 | 依据 |
|---|---|---|
| 模型不得写入五值，工具表不含此入口 | 五值是 Agent 用 `finalize_claim` 提交的**主张**，裁决器判它对不对 | `core/schemas.py:195`、`actor/tools.py:178` |
| 领域实现零重写，删 `actor/` 2,333 行 | `loop.py` 只有约 250 行是模型循环，其余是领域编排，**搬家不是删除** | `actor/loop.py` 方法清单、`data_api.py:22` |
| 制度用单调守卫调 Python 判断 | 守卫是**同步**函数，跨进程 RPC 异步，不可实现 | `packages/core/tools/src/index.ts:137`/`:662` |
| 崩溃修复写 `chain-reanchor` 重锚 | 既不必要（`commitRepair` 可重算续链）又是洗链入口 | `session/src/repair.ts:46`、`ledger.py:142` |
| 包装 JSONL 后端，200 行以内 | `SessionPersistenceJsonl` 同时是 Service 与 Backend 并自建 coordinator，套壳会产生双 coordinator | `session-persistence-jsonl/src/index.ts:120`/`:145` |
| invariant companion 是 dsh 的天然保证 | 必须**显式挂载**，可被关闭或过滤 | `agent-spine-demo/src/index.ts:226` |
| `session.append()` 即持久化 | write-behind，需显式 `flush()` | `goal/src/index.ts:541` |
| 无密钥录制—回放 | 回放无密钥，**录制需要密钥** | `llm-replay/README.md:13` |
| Python SDK 反向 request 可用 | 客户端有 `next_request/respond`，但默认 runtime 的 server **没有实现**反向 request | `packages/ui/jsonrpc/src/server.ts:65`/`:190` |
| 遥测默认全量上传会话日志 | 需配 `exporter.url` 否则加载失败；上传的是投影，每 step 只发首条 chunk | `session-telemetry-otel/src/index.ts:158`、`session-telemetry/src/coordinator.ts:179` |
| 不挂载即不存在，读 YAML 即可判断 | 含 `!!js`；bundle 会挂子插件；插件可程序化 `ctx.plugin()` | `agent-spine-demo/src/index.ts:190`、`vendor/cordis/src/registry.ts:304` |
| 无法 rebase 到新快照 | orphan 快照使自动识别基线失败，但可用 `--onto` / patch / cherry-pick 搬运 | git 历史核查 |
| FEEDBACK 两个触发条件从未同时成立 | 两条是**并列路径**，措辞错误；应为「两条都未曾触发」 | `actor/loop.py:686`/`:758` |
| 13/20 强制弃权源于无上下文压缩 | 根因是环境切片 bug，修复后 0/20 | `docs/gate3-findings.md:9` |
| 排期 13 个工作日 | 8-09 是星期日，实际 **10 个工作日** | 历法 |
| 组件盘点 10,891 行 | 漏了 `baselines/` 578 与 `report/` 418，共 996 行；Gate C 仍依赖 baselines | 目录统计 |

审查未能验证、需在 Gate A 用运行证据确认的：跨进程 RPC 往返延迟、Code Mode 下账本体积、三端 canonical JSON 的实际一致性。

## 14. 本轮不做 / 已知风险

不做：fork 上游 core；把计量迁往 TypeScript；改评分口径；为「无密钥全程复现」做录制端改造。

已知风险：

- **dsh 开源时点**。按拍板 3，复赛审核前会开源。若届时未开源，评委 clone 后无法运行——**Gate A 结束时必须确定一个兜底方案**（例如提供录制回放包，使评审无需 dsh 也能核验账本与结论）。
- 上游是内部测试期快照，接口可能在下一快照变动。缓解：改动全部落在文档化接缝，并在仓库记录所依赖接缝的确切文件与行号（本文件已记）。
- Gate B 同时承担迁移与首条真实产出，是全程最可能滑期的一段。
- 参照系数字全部更新后，路演 deck 与复赛材料需按新数字重核，特别是「跨臂求和不可比」这一既有陷阱。
