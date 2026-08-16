# shijie/actor 状态拥有者表 v1

依据仅为 `docs/design/backend-dsh-v1.md`，盘点范围为 `shijie/actor/loop.py`、`shijie/actor/data_api.py`、`shijie/actor/tools.py` 的全部源码。本文只确定状态与副作用边界，不修改实现。

## 判定口径

- “跨 turn”指同一规范会话内跨模型 turn 或工具调用仍影响后续行为；标为“是”的状态不能只放在一次 TS `execute` 的局部变量里。
- “需真值”指计算需要 `TaskPrivate`、Oracle 或评分函数。只有裁决服务（进程 B）可以拥有这类计算。Agent 提交的 `ClaimDraft.verdict_value` 是五值主张，不是 `Verdict` 或 `Score`。
- 标为 `dsh-shijie-institution 折叠` 的状态，必须只从已经落库的 `shijie/*` 事件同步重建。表中同时写明最低事件材料；若不补齐该事件，禁止把状态留在 institution 的易失内存中。
- 卡片给出的拥有者五选一里没有 `dsh-shijie-blind`。因此隔离规则的唯一拥有者记为 `dsh 上游原生`，具体实现仍是设计稿规定的 `dsh-shijie-blind`，挂在上游模型请求接缝。
- 三个文件没有直接的 `open(..., "w")`、`write_text`、`to_csv(path)` 文件写。文件类副作用来自 `Ledger.append` 的持久化后端、`SubprocessExecutor.run` 产生的工作区/产物，以及 `result.cleanup()` 的删除。`DataFrame.to_json()` 没有传路径，只生成内存字符串。
- 下表凡标为“外部副作用”，都要求稳定 `request_id`/幂等键，并遵守“先追加意图事件并 `flush()`，再执行外部副作用，最后追加结果事件并再次 `flush()`”。单纯 `session.append()` 不算持久化完成。

## 主表

| 现有位置（文件:行号） | 状态/副作用名 | 它是什么（读/写/派生/外部副作用） | 唯一拥有者（dsh-shijie-institution 折叠 / dsh-shijie-ledger / 公共域服务(进程A) / 裁决服务(进程B) / dsh 上游原生） | 迁移风险与不许退的行为 |
|---|---|---|---|---|
| `shijie/actor/loop.py:55` | `PROMPT_VERSION` | 模块级常量；派生配置；跨 turn：是；需真值：否 | dsh 上游原生 | 版本必须进入 SessionHeader 或首个 `shijie/run-started` 事件，不能只做进程内常量，否则回放无法确定提示词版本。 |
| `shijie/actor/loop.py:56` | `prompt_version` 兼容别名 | 模块级常量别名；读；跨 turn：是；需真值：否 | dsh 上游原生 | 迁移时只能保留一个规范字段；兼容别名不得形成第二套版本来源。 |
| `shijie/actor/loop.py:57` | `_ACTOR_FORBIDDEN_TERMS` | 模块级隔离词表；读；跨 turn：是；需真值：否 | dsh 上游原生 | 由 `dsh-shijie-blind` 在模型请求接缝执行，并与 Python 共用一份配置；不得两处复制后漂移。 |
| `shijie/actor/loop.py:58` | `_PROMPT_PATH` | 模块级路径常量；派生；跨 turn：是；需真值：否 | dsh 上游原生 | 新提示词加载应归 dsh 会话配置，路径或内容哈希必须可复现。 |
| `shijie/actor/loop.py:63` | `_DispatchOutcome.content` | 单次工具结果；派生；跨 turn：否，写入消息/事件后为是；需真值：否 | dsh 上游原生 | 由 dsh `tool/result` 承载；需要结构化保存，不能只渲染为文本。 |
| `shijie/actor/loop.py:64` | `_DispatchOutcome.correction` | 单次纠错结果；派生；跨 turn：否，反馈后影响下一 turn；需真值：否 | dsh-shijie-institution 折叠 | 必须先落 `shijie/tool-correction`，包含 code 与规范化错误签名，institution 才能同步重建停重试状态。 |
| `shijie/actor/loop.py:65` | `_DispatchOutcome.feedback` | 单次制度反馈；派生；跨 turn：否，发出后影响下一 turn；需真值：否 | dsh-shijie-institution 折叠 | 必须有对应 `shijie/feedback` 事件，消息只是投影，不能成为事实源。 |
| `shijie/actor/loop.py:66` | `_DispatchOutcome.claim` | 已编译/归档 Claim 返回槽；派生；跨 turn：是；需真值：否 | dsh-shijie-ledger | Claim 与 B 输出的 `Verdict`/`Score` 必须分事件、分字段；返回值不能先于归档事件 durable。 |
| `shijie/actor/loop.py:67` | `_DispatchOutcome.force_abstain` | 单次控制信号；派生；跨 turn：否；需真值：否 | dsh-shijie-institution 折叠 | 触发原因必须先落 `shijie/forced-abstain-requested`；不能仅靠易失布尔值。 |
| `shijie/actor/loop.py:72` | `state.claim_id` | 当前预注册 Claim 标识；写/读；跨 turn：是；需真值：否 | dsh-shijie-institution 折叠 | 只从 durable `shijie/propose`/`shijie/register` 折叠；预注册后不可换 claim_id。 |
| `shijie/actor/loop.py:73` | `state.prereg` | 已锁定预注册；写/读；跨 turn：是；需真值：否 | dsh-shijie-institution 折叠 | 从完整 `shijie/register` payload 重建；预期方向锁定，不得事后改写。 |
| `shijie/actor/loop.py:74` | `state.specs` | 已登记规格表；写/读；跨 turn：是；需真值：否 | dsh-shijie-institution 折叠 | 从 `shijie/spec` 按 seq 折叠；未登记规格不得 estimate，重复 id 与数量上限行为不许退。 |
| `shijie/actor/loop.py:75` | `state.estimates` | 规格到正式估计结果的缓存；写/读；跨 turn：是；需真值：否 | 公共域服务(进程A) | A 的持久化 outbox 保存完整结果；institution 只能从 `shijie/estimate` 折叠“哪些 spec 已正式估计”，不能把 Python 查询作为守卫依赖。 |
| `shijie/actor/loop.py:76` | `state.spec_panels` | 完整规格面板缓存；写/读；跨 turn：是；需真值：否 | 公共域服务(进程A) | 缓存键至少绑定数据版本、spec 哈希和任务窗口；不得把截断的 `query_panel` 预览当主估计面板。 |
| `shijie/actor/loop.py:77` | `state.latest_panel` | 最近一次探索性面板切片；写/读；跨 turn：是；需真值：否 | 公共域服务(进程A) | 只能作为探索预览；不能被 estimate、诊断或裁决误用为完整面板。 |
| `shijie/actor/loop.py:78` | `state.diagnostics` | 诊断名到计算结果的缓存；写/读；跨 turn：是；需真值：否 | 公共域服务(进程A) | 完整结果由 A 的 outbox 持有；是否已做识别诊断另由 institution 从 durable `shijie/verify` 折叠。 |
| `shijie/actor/loop.py:79` | `state.revisions` | 已使用修订次数；写/读；跨 turn：是；需真值：否 | dsh-shijie-institution 折叠 | 只按 durable `shijie/revise` 计数；崩溃重放不能重获修订额度或重复扣减。 |
| `shijie/actor/loop.py:80` | `state.history` | Claim 修订历史中的账本引用；写/读；跨 turn：是；需真值：否 | dsh-shijie-ledger | 当前保存物理链哈希；新日志需明确用 event id/seq 还是物理 entry hash，不能由 institution 猜测或伪造。 |
| `shijie/actor/loop.py:81` | `state.last_error_signature` | 最近同错签名；写/读；跨 turn：是；需真值：否 | dsh-shijie-institution 折叠 | 每个 correction/error 都要先落带 `(tool,error_type,message)` 规范化材料的 `shijie/tool-outcome`，否则不能同步重建。 |
| `shijie/actor/loop.py:82` | `state.consecutive_error_count` | 连续同错次数；写/读；跨 turn：是；需真值：否 | dsh-shijie-institution 折叠 | 按 durable 工具结果顺序折叠；成功结果清零，第三次同错追加“停止重试”提示的行为不许退。 |
| `shijie/actor/loop.py:83` | `state.query_panel_attempts` | 探索查询尝试次数；写/读；跨 turn：是；需真值：否 | dsh-shijie-institution 折叠 | 从每次 durable `shijie/query-attempt` 折叠，包含失败尝试；第 3/5 次提醒不许因崩溃重置。 |
| `shijie/actor/loop.py:86` | `state.latest_spec` | 从规格登记顺序派生的最近规格；读/派生；跨 turn：是；需真值：否 | dsh-shijie-institution 折叠 | 必须按 durable `shijie/spec` seq 决定“最近”，不能依赖进程内 dict 插入顺序。 |
| `shijie/actor/loop.py:90` | `state.latest_estimate` | 从正式估计顺序派生的最近结果；读/派生；跨 turn：是；需真值：否 | 公共域服务(进程A) | A outbox 以规范 estimate 事件顺序索引；institution 只持完成顺序，不持 Python 结果对象。 |
| `shijie/actor/loop.py:102` | `messages` 会话消息缓冲 | 本地列表状态；写/读；跨 turn：是；需真值：否 | dsh 上游原生 | 交给 dsh Session/agent-loop 与 compaction；所有进入 provider 的消息仍必须先过 blind 检查。 |
| `shijie/actor/loop.py:104` | `max_steps` | 任务与环境预算的最小值；派生；跨 turn：是；需真值：否 | dsh 上游原生 | 两个预算来源要在会话头冻结；耗尽后必须触发 institution 的强制弃权，不得静默结束。 |
| `shijie/actor/loop.py:108` | `model.chat` | 模型外部调用；外部副作用；跨 turn：否，结果持久化后为是；需真值：否 | dsh 上游原生 | 先 flush 模型请求事件，再调用 provider；幂等键用稳定 turn/request id，并保存真实 provider request id 与 token usage。 |
| `shijie/actor/loop.py:114` | 模型异常 correction 消息 | 消息缓冲写；跨 turn：是；需真值：否 | dsh 上游原生 | 异常类型与 correction 必须进入会话事件；恢复后不能重复一次已完成的 provider 调用。 |
| `shijie/actor/loop.py:119` | 无工具调用时的 assistant 文本 | 消息缓冲写；跨 turn：是；需真值：否 | dsh 上游原生 | 保留原文本但随后强制工具调用；文本进入上下文前仍需隔离扫描。 |
| `shijie/actor/loop.py:126` | `tool_call_required` correction | 消息缓冲写；跨 turn：是；需真值：否 | dsh 上游原生 | 不能因迁移到 dsh 原生 loop 而接受纯文本作为完成条件。 |
| `shijie/actor/loop.py:129` | `call_id` | 由 step 派生的调用标识；派生；跨 turn：否，写入日志后为是；需真值：否 | dsh 上游原生 | 改用 dsh 稳定 tool call id；重放必须复用，不能每次重试生成新 id。 |
| `shijie/actor/loop.py:130` | assistant tool-call 消息 | 消息缓冲写；跨 turn：是；需真值：否 | dsh 上游原生 | 工具参数必须结构化记入 session，且在外部 execute 前 flush。 |
| `shijie/actor/loop.py:132` | tool-result 消息 | 消息缓冲写；跨 turn：是；需真值：否 | dsh 上游原生 | 结果消息必须与 `shijie/*` 领域结果用同一 request id 关联，避免“消息有结果、领域事件没有”。 |
| `shijie/actor/loop.py:141` | outcome correction 注入 | 消息缓冲写；跨 turn：是；需真值：否 | dsh-shijie-institution 折叠 | correction 的事实源是 durable `shijie/tool-correction`，消息只做投影。 |
| `shijie/actor/loop.py:143` | 制度 feedback 注入 | 消息缓冲写；跨 turn：是；需真值：否 | dsh-shijie-institution 折叠 | durable feedback 事件必须早于消息注入；用 `(claim_id,version,feedback_code)` 幂等。 |
| `shijie/actor/loop.py:152` | 第 3/5 次 `query_panel` 提醒规则 | 制度派生/消息写；跨 turn：是；需真值：否 | dsh-shijie-institution 折叠 | 由 `query_panel_attempts` 与预注册/规格/估计事件同步判定；第 3 次劝止、第 5 次强制停止文义不许丢。 |
| `shijie/actor/loop.py:169` | 查询预算提醒消息 append | 消息缓冲写；跨 turn：是；需真值：否 | dsh-shijie-institution 折叠 | 提醒决定先落 `shijie/feedback` 并 flush，再投影进消息；同一阈值只发一次，幂等键含 session 与 attempt count。 |
| `shijie/actor/loop.py:182` | step 6/12/18 预注册提醒 | 编排派生/消息写；跨 turn：是；需真值：否 | dsh 上游原生 | 依赖 dsh 原生 turn/step 计数，不得让同步 institution 去查询 Python；若保留，触发点需回放稳定。 |
| `shijie/actor/loop.py:188` | 预注册阶段提醒消息 append | 消息缓冲写；跨 turn：是；需真值：否 | dsh 上游原生 | 触发记录先进入 session 并 flush，再注入消息；幂等键为 session+step+reminder code。 |
| `shijie/actor/loop.py:196` | step 10/16/24 正式估计提醒 | 编排派生/消息写；跨 turn：是；需真值：否 | dsh 上游原生 | 估计存在性应读 institution 的事件折叠，step 由上游提供；不能读 A 的即时缓存作为守卫。 |
| `shijie/actor/loop.py:197` | 正式估计提醒消息 append | 消息缓冲写；跨 turn：是；需真值：否 | dsh 上游原生 | 触发记录先进入 session 并 flush，再注入消息；幂等键为 session+step+reminder code。 |
| `shijie/actor/loop.py:221` | `self.env` | ActorRuntime 的混合依赖容器；实例变量写；跨 turn：是；需真值：否 | dsh 上游原生 | 新架构不得重建同时暴露 ledger、connector、findings 的万能 Environment；各能力按进程和插件边界注入。 |
| `shijie/actor/loop.py:222` | `self.task` | `TaskPublic` 会话任务；实例变量写；跨 turn：是；需真值：否 | 公共域服务(进程A) | A 生成公开任务，dsh 只保存冻结副本/哈希；严禁混入 `TaskPrivate`。 |
| `shijie/actor/loop.py:223` | `self.feedback_on` | 反馈制度开关；实例变量写；跨 turn：是；需真值：否 | dsh 上游原生 | 启动配置需写入会话头；运行中不得无事件地切换。 |
| `shijie/actor/loop.py:224` | `self.state` | `_ActorState` 混合状态容器；实例变量写；跨 turn：是；需真值：否 | dsh-shijie-institution 折叠 | 该容器必须拆分：制度折叠只保留事件可重建状态，面板/估计/诊断归 A，链哈希归 ledger；不得整体照搬。 |
| `shijie/actor/loop.py:225` | `self.run_id` | 运行标识；实例变量写/派生；跨 turn：是；需真值：否 | dsh 上游原生 | 唯一来源应是 SessionHeader；不得再从首条 ledger 或 DataAPI 私有字段猜测。 |
| `shijie/actor/loop.py:226` | `self.data_api` | 公共数据能力句柄；实例变量写；跨 turn：是；需真值：否 | 公共域服务(进程A) | 变为窄 RPC client；不得携带 Ledger 对象或任意连接器逃生口。 |
| `shijie/actor/loop.py:227` | `self.executor` | Python 子进程执行器；实例变量写；跨 turn：是；需真值：否 | dsh 上游原生 | 由受控 `run_code`、`code-runtime` 与工作区替代；不得保留第二个绕过 dsh 工具管线的执行器。 |
| `shijie/actor/loop.py:228` | `self.compiler` | Claim 编译/裁决能力句柄；实例变量写；跨 turn：是；需真值：是 | 裁决服务(进程B) | B 只接收关闭的 Claim 摘要与规范日志头哈希；不得提供按需真值查询。 |
| `shijie/actor/loop.py:231` | `handlers` 工具分发表 | 单次派生映射；跨 turn：否；需真值：否 | dsh 上游原生 | 由运行时真实工具注册表取代，并在 DoD 枚举；不能与 schema 表、事件表三套手工名单继续漂移。 |
| `shijie/actor/loop.py:246` | 未知工具拒绝事件 | Ledger 写；跨 turn：是；需真值：否 | dsh-shijie-ledger | 拒绝必须落库且先于返回 correction；事件幂等键为 tool call id，写后无后续外部 effect 时仍需在 turn 结束 flush。 |
| `shijie/actor/loop.py:269` | `_TOOL_EVENTS` 查询结果 | 工具名到事件类型派生；跨 turn：否；需真值：否 | dsh 上游原生 | 与实际注册工具一源生成；未知或未申报工具不得执行。 |
| `shijie/actor/loop.py:270` | `special` 尝试记录例外集 | 单次常量；派生；跨 turn：否；需真值：否 | dsh-shijie-institution 折叠 | propose/register/finalize 当前跳过通用 started 事件；迁移后每个外部调用仍必须有 durable intent，不能因“特殊”形成审计空洞。 |
| `shijie/actor/loop.py:287` | 工具异常事件 | Ledger 写；跨 turn：是；需真值：否 | dsh-shijie-ledger | 记录规范化错误，不泄露真值；以 tool call id 幂等，结果返回前 flush。 |
| `shijie/actor/loop.py:330` | `self.state.latest_panel = ...` | 实例嵌套状态写；跨 turn：是；需真值：否 | 公共域服务(进程A) | 这是截断探索结果；必须与完整 `_spec_panel` 分型/分字段，防止主估计误用。 |
| `shijie/actor/loop.py:357` | `run_python` 输入映射 | 文件路径读与参数派生；跨 turn：否；需真值：否 | dsh 上游原生 | 新家只允许受控工作区句柄，不接受任意宿主路径字符串。 |
| `shijie/actor/loop.py:362` | `SubprocessExecutor.run` | 启动进程、读输入、写临时文件/产物；外部副作用；跨 turn：否，结果事件后为是；需真值：否 | dsh 上游原生 | 必须先 flush `shijie/exec-requested`，以 tool call id/request_id 幂等执行，再记产物哈希；不得绕过 Code Mode 每次 sub-call 的完整管线。 |
| `shijie/actor/loop.py:373` | `run_python` 完成事件 | Ledger 写；跨 turn：是；需真值：否 | dsh-shijie-ledger | 事件需含 exit code、stdout/stderr 摘要与产物哈希；append 后必须 flush，再做 cleanup。 |
| `shijie/actor/loop.py:382` | `result.cleanup()` | 删除临时文件；外部副作用；跨 turn：否；需真值：否 | dsh 上游原生 | 只有完成事件和产物已 durable 后才能清理；幂等键为 sandbox request id，重复 cleanup 必须安全。 |
| `shijie/actor/loop.py:397` | 默认 `claim_id` 哈希派生 | 确定性 ID 派生；跨 turn：是；需真值：否 | dsh-shijie-institution 折叠 | 派生口径需版本化并随 propose 事件落库；同 task 重跑是否同 claim_id 必须由 session/run 语义明确。 |
| `shijie/actor/loop.py:412` | `registered_at_seq` | 从账本长度派生的登记序号；读/派生；跨 turn：是；需真值：否 | dsh-shijie-ledger | 必须使用 dsh 已分配的事件 seq，不能先 `verify_chain()` 猜 next seq 后再竞争写入。 |
| `shijie/actor/loop.py:419` | `PROPOSE` 事件写 | Ledger 写；跨 turn：是；需真值：否 | dsh-shijie-ledger | propose 与 register 的原子边界要明确；事件 id 用 `(claim_id,version,propose)`，turn 结束前 flush。 |
| `shijie/actor/loop.py:420` | `self.state.claim_id = claim_id` | 实例嵌套状态写；跨 turn：是；需真值：否 | dsh-shijie-institution 折叠 | 只能在 durable propose/register 事件同步 append 后折叠，不得先改内存后赌持久化。 |
| `shijie/actor/loop.py:421` | `self.state.prereg = prereg` | 实例嵌套状态写；跨 turn：是；需真值：否 | dsh-shijie-institution 折叠 | 完整 prereg 必须在事件中，折叠结果只读且方向锁定。 |
| `shijie/actor/loop.py:422` | `REGISTER` 事件写 | Ledger 写；跨 turn：是；需真值：否 | dsh-shijie-ledger | 预注册锁成立以该事件 durable 为准；幂等键 `(claim_id,version,register)`。 |
| `shijie/actor/loop.py:426` | `state.history.append(register_hash)` | 实例集合写；跨 turn：是；需真值：否 | dsh-shijie-ledger | 历史引用必须从规范事件身份重建；不要把 write-behind append 的暂时返回值当 durable 证明。 |
| `shijie/actor/loop.py:446` | 规格数量上限 | 制度状态读/守卫；跨 turn：是；需真值：否 | dsh-shijie-institution 折叠 | 从 `shijie/spec` 数量同步判定，守卫中禁止 RPC；上限来自冻结配置。 |
| `shijie/actor/loop.py:469` | 默认 `spec_id` 派生 | 确定性 ID 派生；跨 turn：是；需真值：否 | dsh-shijie-institution 折叠 | 使用已折叠规格序列与 claim_id；重放必须得到相同 id，重复 id 仍拒绝。 |
| `shijie/actor/loop.py:495` | `_task_window()` 规格窗口 | TaskPublic 派生；跨 turn：是；需真值：否 | 公共域服务(进程A) | 窗口必须由公开任务冻结并写入 spec 事件；缺失继续拒绝，不得由 A 静默补默认。 |
| `shijie/actor/loop.py:497` | 主规格 `seed` | Agent 可提交或稳定默认的种子；随机数/种子派生；跨 turn：是；需真值：否 | 公共域服务(进程A) | 记录最终采用值与派生版本；Agent 可主张 seed，但一经 `shijie/spec` 登记后不可改，不能把它与裁决结果混淆。 |
| `shijie/actor/loop.py:500` | `SPEC` 事件写 | Ledger 写；跨 turn：是；需真值：否 | dsh-shijie-ledger | 先 append 并 flush 后 A 才可 estimate；幂等键为 `(claim_id,spec_id,spec_hash)`。 |
| `shijie/actor/loop.py:504` | `self.state.specs[spec_id] = spec` | 实例映射写；跨 turn：是；需真值：否 | dsh-shijie-institution 折叠 | 仅从 durable `shijie/spec` 折叠；不得与 A 的即时登记返回形成双写。 |
| `shijie/actor/loop.py:515` | `_spec_panel(spec)` 完整面板请求 | 外部读；跨 turn：是；需真值：否 | 公共域服务(进程A) | 先 flush estimate intent，以稳定 request_id 调 A；A inbox/outbox 去重，不能使用模型看到的截断切片。 |
| `shijie/actor/loop.py:516` | `estimate(spec, panel)` | 领域计算；跨 turn：否，结果持久化后为是；需真值：否 | 公共域服务(进程A) | 主估计唯一合法来源；输出绑定 spec 哈希、数据版本、seed 与 request_id。 |
| `shijie/actor/loop.py:517` | `self.state.estimates[spec_id] = result` | 实例映射写；跨 turn：是；需真值：否 | 公共域服务(进程A) | 当前在 ledger 写之前更新内存，崩溃会分叉；迁移后 A outbox 先持久化，dsh 再写 `shijie/estimate`，institution 只折叠完成标记。 |
| `shijie/actor/loop.py:525` | 主估计完成事件 | Ledger 写；跨 turn：是；需真值：否 | dsh-shijie-ledger | 结果事件按 request_id 幂等；append 后 flush，规格曲线计数与 `shijie/estimate` 条数必须满足设计 DoD。 |
| `shijie/actor/loop.py:535` | 规格曲线完整面板请求 | 外部读；跨 turn：否；需真值：否 | 公共域服务(进程A) | 与主估计使用相同全列面板构造规则和数据版本；先 flush intent，request_id 去重。 |
| `shijie/actor/loop.py:545` | `max_specs` 网格裁剪 | 派生约束；跨 turn：否；需真值：否 | 公共域服务(进程A) | Actor 请求只能收紧不能放宽环境上限；最终采用值写入结果事件。 |
| `shijie/actor/loop.py:552` | 规格曲线 seed | 稳定种子派生；跨 turn：否，结果记录后为是；需真值：否 | 公共域服务(进程A) | namespace `curve:{spec_id}` 与算法版本必须落结果；重试复用同 seed/request_id。 |
| `shijie/actor/loop.py:554` | `figure_hash` 与 `speccurve_ref` | 产物哈希/引用派生；跨 turn：是；需真值：否 | 公共域服务(进程A) | 以实际 PNG 字节算 hash；写文件属于外部副作用时，先 flush 产物意图，以 `figure_hash` 幂等落盘，再写结果事件。 |
| `shijie/actor/loop.py:560` | `result.seed` 回显 | 计算结果字段；读/派生；跨 turn：是；需真值：否 | 公共域服务(进程A) | 必须与请求采用 seed 相同并进入 `shijie/estimate`，不可只存在返回体。 |
| `shijie/actor/loop.py:564` | 规格曲线完成事件 | Ledger 写；跨 turn：是；需真值：否 | dsh-shijie-ledger | 以 request_id/speccurve_ref 幂等；A 产物已完成后写结果事件并 flush。 |
| `shijie/actor/loop.py:582` | 诊断完整面板请求 | 外部读；跨 turn：否；需真值：否 | 公共域服务(进程A) | 与 estimate 同一数据版本和全列面板；先 flush intent、稳定 request_id、A 去重。 |
| `shijie/actor/loop.py:591` | placebo seed | 稳定种子派生；跨 turn：否，结果记录后为是；需真值：否 | 公共域服务(进程A) | namespace `placebo:{spec_id}` 固定并版本化；重试不得换 seed。 |
| `shijie/actor/loop.py:607` | multiple-testing 的 p 值集合 | 从所有正式估计派生；跨 turn：是；需真值：否 | 公共域服务(进程A) | 输入必须来自同会话 durable `shijie/estimate` 对应的 A outbox，不能只读易失 dict 或漏掉崩溃前结果。 |
| `shijie/actor/loop.py:612` | `self.state.diagnostics[check] = result` | 实例映射写；跨 turn：是；需真值：否 | 公共域服务(进程A) | A outbox 是完整结果唯一来源；dsh 只记录结果事件与 institution 完成集合。 |
| `shijie/actor/loop.py:622` | 诊断完成事件 | Ledger 写；跨 turn：是；需真值：否 | dsh-shijie-ledger | 每组 checks 与结果按 request_id 幂等；写后 flush，供反馈折叠同步读取。 |
| `shijie/actor/loop.py:629` | findings matcher/view | 外部只读查询；跨 turn：否，查询事件后为是；需真值：否 | 公共域服务(进程A) | 只读视图仍要先 flush query intent并带 request_id；返回候选版本/索引哈希，不能接触 B。 |
| `shijie/actor/loop.py:637` | 已知发现查询事件 | Ledger 写；跨 turn：是；需真值：否 | dsh-shijie-ledger | 记录候选 id、视图版本与 request_id，返回模型前 flush。 |
| `shijie/actor/loop.py:660` | `finalize_claim` 提交事件 | Ledger 写；跨 turn：是；需真值：否 | dsh-shijie-ledger | 这里记录的是 Agent 提交的 ClaimDraft 和五值主张；必须先 flush，再调用 B；幂等键 `(claim_id,version,finalize)`。 |
| `shijie/actor/loop.py:679` | `verdict_value` | Agent 的五值主张；读/派生；跨 turn：是；需真值：否 | dsh-shijie-ledger | 字段名保持 `claim.verdict_value`；绝不能与 B 产出的 `Verdict`/`Score` 合并或禁止 Agent 提交。 |
| `shijie/actor/loop.py:680` | “非弃权必须有正式估计”守卫 | 制度状态读；跨 turn：是；需真值：否 | dsh-shijie-institution 折叠 | 只读 `shijie/estimate` 完成集合，同步拒绝；守卫内不许调 Python。 |
| `shijie/actor/loop.py:686` | `_significant_diagnostics_feedback` | 显著主张缺识别诊断的反馈规则；制度派生；跨 turn：是；需真值：否 | dsh-shijie-institution 折叠 | 对 `sig_pos`/`sig_neg`，无识别诊断且反馈预算可用时要求修订；与编译错误反馈是并列路径，两条都必须保留。 |
| `shijie/actor/loop.py:691` | Claim 编译与裁决调用边界 | 调 B 的外部副作用；跨 turn：否，结果持久化后为是；需真值：是 | 裁决服务(进程B) | 先 flush finalize 主张，再以稳定 request_id 调 B；B inbox/outbox 去重，只输出独立 `Verdict`/`Score`，不得把 Agent 五值改名冒充裁决结果。 |
| `shijie/actor/loop.py:694` | 编译失败事件 | Ledger 写；跨 turn：是；需真值：否 | dsh-shijie-ledger | 只记录脱敏制度错误；B 的真值、score/pass/fail 细节不得回流。按 `(claim_id,version,compile)` 幂等并 flush。 |
| `shijie/actor/loop.py:704` | 编译错误反馈事件 | Ledger 写；跨 turn：是；需真值：否 | dsh-shijie-ledger | 反馈先 durable，再增加修订次数和发消息；幂等键含 claim/version/feedback code。 |
| `shijie/actor/loop.py:706` | `self.state.revisions += 1`（编译错误） | 实例计数写；跨 turn：是；需真值：否 | dsh-shijie-institution 折叠 | 禁止直接自增成为事实源；从随后 durable `shijie/revise` 折叠。 |
| `shijie/actor/loop.py:707` | 编译错误修订事件 | Ledger 写；跨 turn：是；需真值：否 | dsh-shijie-ledger | `from_version`/`version` 连续且幂等；append 后 flush 再反馈模型。 |
| `shijie/actor/loop.py:716` | 编译错误 `history.append` | 实例集合写；跨 turn：是；需真值：否 | dsh-shijie-ledger | history 从已持久化 revise 事件身份投影，不能依赖内存 append 返回顺序。 |
| `shijie/actor/loop.py:730` | 编译成功事件 | Ledger 写；跨 turn：是；需真值：否 | dsh-shijie-ledger | Claim 编译结果与 B 的 adjudication 结果分开保存；按 claim/version 幂等并 flush。 |
| `shijie/actor/loop.py:734` | `archived` Claim 派生 | 状态派生；跨 turn：否，归档后为是；需真值：否 | dsh-shijie-ledger | `status=archived` 不能替代独立 Verdict/Score；只有归档事件 durable 后才能向调用方返回成功。 |
| `shijie/actor/loop.py:735` | 正常归档事件 | Ledger 写及后续归档外部副作用的前置；跨 turn：是；需真值：否 | dsh-shijie-ledger | 事件 append 后先 flush，再写 RunRecord/claim 文件等外部产物；幂等键 `(claim_id,version,archive)`，最终再记录完成。 |
| `shijie/actor/loop.py:758` | `_identification_diagnostics_in_ledger` | 账本读/制度派生；跨 turn：是；需真值：否 | dsh-shijie-institution 折叠 | 只从 durable `shijie/verify` 同步维护集合，不在守卫时扫 Python 或异步查账本。 |
| `shijie/actor/loop.py:763` | 诊断必需反馈事件 | Ledger 写；跨 turn：是；需真值：否 | dsh-shijie-ledger | 反馈 durable 后再修订和注入消息；幂等键 `(claim_id,version,diagnostics_required)`。 |
| `shijie/actor/loop.py:765` | `self.state.revisions += 1`（缺诊断） | 实例计数写；跨 turn：是；需真值：否 | dsh-shijie-institution 折叠 | 与编译错误共用同一修订计数，均由 `shijie/revise` 折叠，不能各维护一套。 |
| `shijie/actor/loop.py:766` | 缺诊断修订事件 | Ledger 写；跨 turn：是；需真值：否 | dsh-shijie-ledger | `diagnostics` 原因必须落库；按 claim/version 幂等并 flush。 |
| `shijie/actor/loop.py:775` | 缺诊断 `history.append` | 实例集合写；跨 turn：是；需真值：否 | dsh-shijie-ledger | 与其他 history 条目使用同一事件身份口径。 |
| `shijie/actor/loop.py:785` | 已做识别诊断集合 | 从 VERIFY 事件派生；跨 turn：是；需真值：否 | dsh-shijie-institution 折叠 | 当前要求集合为 `pre_trend`、`negative_control`，任一已观察即放行的现有语义需明确保留或另行设计决定，不能迁移时无意改成“两项都要”。 |
| `shijie/actor/loop.py:798` | `forced_abstain` 强制弃权流程 | 制度状态机及归档副作用；跨 turn：是；需真值：否 | dsh-shijie-institution 折叠 | 步数或修订预算耗尽必须产出 archived `cannot_identify` Claim；触发、合成、归档均事件化，不许返回空结果。 |
| `shijie/actor/loop.py:800` | 强制弃权默认 claim_id | 确定性 ID 派生；跨 turn：是；需真值：否 | dsh-shijie-institution 折叠 | 与正常 propose 使用同一版本化派生口径，并通过 forced propose/register 事件重建。 |
| `shijie/actor/loop.py:817` | 强制 `PROPOSE` 事件 | Ledger 写；跨 turn：是；需真值：否 | dsh-shijie-ledger | 先 append/flush，再建立本地折叠；幂等键含 task/session 与 forced 标志。 |
| `shijie/actor/loop.py:818` | 强制 `REGISTER` 事件 | Ledger 写；跨 turn：是；需真值：否 | dsh-shijie-ledger | 预注册合成内容必须完整可回放；幂等键 `(claim_id,1,forced-register)`。 |
| `shijie/actor/loop.py:822` | 强制弃权 `self.state.claim_id = claim_id` | 实例嵌套状态写；跨 turn：是；需真值：否 | dsh-shijie-institution 折叠 | 只能由 durable forced register 事件折叠得到。 |
| `shijie/actor/loop.py:823` | 强制弃权 `self.state.prereg = prereg` | 实例嵌套状态写；跨 turn：是；需真值：否 | dsh-shijie-institution 折叠 | 合成 prereg 仍必须落完整事件，不可成为恢复后的空对象。 |
| `shijie/actor/loop.py:824` | 强制弃权 `history.append` | 实例集合写；跨 turn：是；需真值：否 | dsh-shijie-ledger | 从 forced register 的规范事件身份投影。 |
| `shijie/actor/loop.py:826` | `main_spec_id` 选择 | 从已估计规格派生；跨 turn：否，归档后为是；需真值：否 | dsh-shijie-institution 折叠 | 使用 durable spec/estimate 事件顺序选择最后一个正式估计；不得依赖 A 易失 dict。 |
| `shijie/actor/loop.py:858` | 强制 finalize 事件 | Ledger 写；跨 turn：是；需真值：否 | dsh-shijie-ledger | 记录的五值是制度合成的 `cannot_identify`，不是 B Verdict；append/flush，幂等键 claim/version。 |
| `shijie/actor/loop.py:862` | 强制 compile 事件 | Ledger 写；跨 turn：是；需真值：否 | dsh-shijie-ledger | 保留 `forced_abstention` 原因；不得为了绕过 B 而用于正常 Claim。 |
| `shijie/actor/loop.py:869` | 强制 archive 事件 | Ledger 写及归档外部副作用前置；跨 turn：是；需真值：否 | dsh-shijie-ledger | append 后 flush，再幂等写归档产物；不得出现事件未 durable 但文件已标完成。 |
| `shijie/actor/loop.py:884` | `authoritative_estimate` 覆盖 | 用正式估计替换 Agent 提交 effect；派生；跨 turn：否；需真值：否 | 公共域服务(进程A) | 只能从 A outbox 中按已登记 spec 取值，并用 durable estimate 事件核对；禁止接受 Agent 自报 beta/se/p。 |
| `shijie/actor/loop.py:893` | `ClaimDraft` payload | Agent 主张的结构化草稿；派生；跨 turn：是（提交事件后）；需真值：否 | dsh-shijie-ledger | `verdict_value` 保留为 Agent 五值主张；不得与 adjudication.result、Verdict、Score 合并命名。 |
| `shijie/actor/loop.py:903` | ValidationError 后 `model_construct` 回退 | 绕过校验的派生路径；跨 turn：否；需真值：否 | 裁决服务(进程B) | 迁移时不能无声接纳无效 ClaimDraft；应返回结构化修订错误并记事件。若保留容错，B 必须重新做完整 schema 校验。 |
| `shijie/actor/loop.py:917` | `_provisional_claim` 临时 Claim | 参照检索派生对象；跨 turn：否；需真值：否 | 公共域服务(进程A) | 只能用于 findings matcher，不得被归档或冒充 finalized Claim；临时 seq/id 不应消耗正式制度状态。 |
| `shijie/actor/loop.py:925` | 临时 prereg 的 `registered_at_seq` | 账本 next-seq 派生但不写事件；跨 turn：否；需真值：否 | dsh-shijie-ledger | 当前读 seq 却不登记，迁移时改为显式临时标识或省略；不得占用/猜测正式 seq。 |
| `shijie/actor/loop.py:947` | findings view 类型分派 | 能力句柄派生；跨 turn：否；需真值：否 | 公共域服务(进程A) | RPC contract 只暴露只读 match，不传底层 store 或通用查询句柄。 |
| `shijie/actor/loop.py:957` | `_data_api()` 选择/构造 | 依赖选择与对象构造；跨 turn：是；需真值：否 | 公共域服务(进程A) | 移除 `env.data_api`/`env.connector` 双入口和内嵌 Ledger；dsh 只持一个窄 A client。 |
| `shijie/actor/loop.py:972` | `_spec_panel` 全列面板一致性 | 外部读、派生与缓存；跨 turn：是；需真值：否 | 公共域服务(进程A) | Gate 3 强制弃权 bug 修复点，绝不退化：选择同时包含 y/x/controls/FE/cluster 的表，补 sample_filter 列、`is_soe`/`non_tech`/`industry`、`rel_year` 或 `year+event_year`、全部 `nc_*`，再取完整面板供 estimate/诊断。 |
| `shijie/actor/loop.py:1009` | `variables.append("rel_year")` | 本地查询列集合写/派生；跨 turn：否；需真值：否 | 公共域服务(进程A) | schema 已有 `rel_year` 时必须直接取该列；否则才走 `year+event_year` 派生，两个路径都不能漏。 |
| `shijie/actor/loop.py:1015` | `fetch_panel` 完整面板 RPC | 外部读；跨 turn：否，缓存/事件后为是；需真值：否 | 公共域服务(进程A) | 先 flush 请求事件，稳定 request_id，A inbox/outbox；请求必须带完整 variables、year_range、filters 与数据版本。 |
| `shijie/actor/loop.py:1023` | `rel_year` 派生列写 | DataFrame 内存写；跨 turn：是（缓存后）；需真值：否 | 公共域服务(进程A) | 仅在缺 `rel_year` 且同时有 `year,event_year` 时派生；算法与 dtype 要版本化。 |
| `shijie/actor/loop.py:1024` | `self.state.spec_panels[...] = ...` | 实例映射写；跨 turn：是；需真值：否 | 公共域服务(进程A) | 缓存不能是唯一事实；重启可由相同数据版本和 spec 重算，缓存命中仍返回深拷贝。 |
| `shijie/actor/loop.py:1027` | `_nudge_repeated_error` | 连续同错反馈/停重试规则；制度派生；跨 turn：是；需真值：否 | dsh-shijie-institution 折叠 | 三次同一 `(tool,error_type,message)` 后明确要求停止重试；必须由 `shijie/tool-outcome` 顺序折叠，不能跨成功结果继续累计。 |
| `shijie/actor/loop.py:1036` | `consecutive_error_count += 1` | 实例计数写；跨 turn：是；需真值：否 | dsh-shijie-institution 折叠 | 由相邻相同错误事件折叠，不能直接自增为事实源。 |
| `shijie/actor/loop.py:1038` | `last_error_signature = signature` | 实例状态写；跨 turn：是；需真值：否 | dsh-shijie-institution 折叠 | 错误签名规范化规则必须固定，避免仅文案变化绕过停重试。 |
| `shijie/actor/loop.py:1039` | `consecutive_error_count = 1` | 实例计数写；跨 turn：是；需真值：否 | dsh-shijie-institution 折叠 | 新签名从 1 开始，重放结果一致。 |
| `shijie/actor/loop.py:1046` | `_clear_error_streak` | 成功后清除同错状态；制度派生；跨 turn：是；需真值：否 | dsh-shijie-institution 折叠 | 任何无 correction 的 durable 成功结果清零；不能在调用开始或未落结果时提前清零。 |
| `shijie/actor/loop.py:1047` | `last_error_signature = None` | 实例状态写；跨 turn：是；需真值：否 | dsh-shijie-institution 折叠 | 从成功 `shijie/tool-outcome` 同步折叠。 |
| `shijie/actor/loop.py:1048` | `consecutive_error_count = 0` | 实例计数写；跨 turn：是；需真值：否 | dsh-shijie-institution 折叠 | 与签名清空必须同一折叠步骤完成。 |
| `shijie/actor/loop.py:1050` | `_run_id()` | 从首条 ledger/DataAPI 私有字段派生；跨 turn：是；需真值：否 | dsh 上游原生 | 改为只读 SessionHeader.run_id；删除私有字段 fallback，避免 DataAPI 与 ledger run_id 冲突。 |
| `shijie/actor/loop.py:1057` | `_record_attempt` | 工具尝试计数与 Ledger 写编排；跨 turn：是；需真值：否 | dsh-shijie-institution 折叠 | 每次调用先 durable 记录 started，特别是 query_panel；外部 execute 前必须 flush，tool call id 为幂等键。 |
| `shijie/actor/loop.py:1059` | `query_panel_attempts += 1` | 实例计数写；跨 turn：是；需真值：否 | dsh-shijie-institution 折叠 | 从 durable started 事件计数，禁止本地自增先于事件。 |
| `shijie/actor/loop.py:1060` | 通用工具 started 事件 | Ledger 写；跨 turn：是；需真值：否 | dsh-shijie-ledger | append 后 flush 再执行工具；幂等键为 tool call id/request_id。 |
| `shijie/actor/loop.py:1072` | `_record_rejection` | 制度拒绝 Ledger 写；跨 turn：是；需真值：否 | dsh-shijie-ledger | 拒绝必须发生在 Python RPC 之前；append/flush 后返回，幂等键为 tool call id。 |
| `shijie/actor/loop.py:1078` | 通用 rejected 事件 | Ledger 写；跨 turn：是；需真值：否 | dsh-shijie-ledger | 保留 reason code；DoD 要用 Python RPC spy 证明拒绝调用未到达 A。 |
| `shijie/actor/loop.py:1088` | `_append` 统一账本写入口 | Ledger 写；跨 turn：是；需真值：否 | dsh-shijie-ledger | 迁移为 dsh `session.append` 加物理哈希后端；`append` 不是 durable，任何后续外部 effect 前显式 flush；事件需稳定 event/request id。 |
| `shijie/actor/loop.py:1092` | Actor 事件时间 `datetime.now(UTC)` | 时间读取；跨 turn：否，写入事件后为是；需真值：否 | dsh-shijie-ledger | 统一由 dsh 事件时钟写入；不允许 Python Actor 与 DataAPI 各取墙钟造成不可比较顺序。 |
| `shijie/actor/loop.py:1104` | `_next_seq()` | 链校验与 next-seq 派生；跨 turn：否；需真值：否 | dsh-shijie-ledger | seq 只能由持久化协调器分配；守卫不得通过 RPC/全链扫描取 seq。 |
| `shijie/actor/loop.py:1110` | `_attempt_claim_id()` | 基于 next seq 的确定性临时 id；跨 turn：是（写事件后）；需真值：否 | dsh-shijie-ledger | 用已分配 event seq/tool call id 派生，避免并发下两个调用读到同一 checked_entries。 |
| `shijie/actor/loop.py:1113` | `_task_window()` | 公开任务参数读取/派生；跨 turn：是；需真值：否 | 公共域服务(进程A) | `pre_years/post_years` 缺失继续硬失败；最终窗口随 spec 事件落库。 |
| `shijie/actor/loop.py:1122` | `_stable_seed(namespace)` | SHA-256 确定性种子派生；随机数/种子派生；跨 turn：否，采用值记录后为是；需真值：否 | 公共域服务(进程A) | 固定材料 `task_id:namespace`、截取 4 字节与大端口径并版本化；跨语言实现必须相同。 |
| `shijie/actor/loop.py:1126` | `_max_revisions()` | 环境/任务修订预算最小值；派生；跨 turn：是；需真值：否 | dsh-shijie-institution 折叠 | 上限配置写入 run-started 事件，当前计数只从 revise 事件折叠；超限触发 forced_abstain。 |
| `shijie/actor/loop.py:1130` | `_allowed_input_path` | 宿主文件路径解析与存在性读取；跨 turn：否；需真值：否 | dsh 上游原生 | 由 `fs-policy` 和受控工作区替代；不能只靠屏蔽 `oracle_store`/`.env` 两个名字，禁止任意绝对路径与穿透。 |
| `shijie/actor/loop.py:1140` | `_safe_compile_error` | 编译错误脱敏派生；跨 turn：否，反馈事件后为是；需真值：否 | 裁决服务(进程B) | `score/pass/fail` 相关原因必须在 B 内改写为通用制度错误；不得把真值或评分侧信道返回 A/模型。 |
| `shijie/actor/loop.py:1162` | `_TOOL_EVENTS` | 模块级常量；工具到事件类型映射；跨 turn：是；需真值：否 | dsh 上游原生 | 从实际工具注册声明生成，不能与 `TOOL_SCHEMAS`/handlers 手工维护三份。 |
| `shijie/actor/loop.py:1178` | 提示词文件 `read_text` | 文件读；跨 turn：否，内容进入会话后为是；需真值：否 | dsh 上游原生 | 记录 prompt version/content hash；缺文件应启动失败，不能运行中漂移。 |
| `shijie/actor/loop.py:1254` | `_actor_safe` | 键名和值的递归过滤；派生；跨 turn：否；需真值：否 | dsh 上游原生 | 由 blind 插件保留为防御层；过滤不能替代请求前对完整最终 messages 的硬拒绝。 |
| `shijie/actor/loop.py:1273` | `_assert_messages_isolated` | 每次模型请求前完整消息扫描；读/拒绝副作用；跨 turn：否；需真值：否 | dsh 上游原生 | 两轨盲测唯一机械保证。必须扫描完整最终 messages，禁词精确为 `("track","truth","dgp","oracle")`，命中即中断并记事件；真值轨未挂 blind 时拒绝启动。 |
| `shijie/actor/loop.py:1285` | `_jsonable` | 事件/消息规范化派生；跨 turn：否；需真值：否 | dsh-shijie-ledger | bytes 只出 SHA-256 引用；迁移到 RFC 8785 规范序列化，不能依赖 Python/TS 默认 JSON 差异。 |
| `shijie/actor/loop.py:1305` | `__all__` | 模块级导出常量；读；跨 turn：否；需真值：否 | dsh 上游原生 | Python Actor 删除前确认所有调用方已迁移，不能靠兼容导出继续旁路运行。 |
| `shijie/actor/data_api.py:22` | `Ledger` 直接依赖 | 模块级导入依赖；跨 turn：是；需真值：否 | dsh-shijie-ledger | DataAPI 迁入 A 时必须删除该依赖，避免公共域服务获得规范账本读写能力。 |
| `shijie/actor/data_api.py:31` | `_SCHEMA_DESCRIPTION_OVERRIDES` | 模块级字段说明常量；读；跨 turn：是；需真值：否 | 公共域服务(进程A) | 字段语义应归 connector/schema 服务并版本化；特别是 `treated_post` 说明不能与真实 schema 漂移。 |
| `shijie/actor/data_api.py:55` | `ALLOWED_METHODS` | 类级白名单常量；读；跨 turn：是；需真值：否 | 公共域服务(进程A) | RPC schema 只暴露这些数据读取能力；不能保留通用 connector 方法。 |
| `shijie/actor/data_api.py:64` | `__slots__` | 类级实例字段布局常量；跨 turn：否；需真值：否 | 公共域服务(进程A) | 迁移时字段拆分，不得把 `_ledger` 带入 A。 |
| `shijie/actor/data_api.py:92` | `self._connector` | 数据连接器实例变量写；跨 turn：是；需真值：否 | 公共域服务(进程A) | 连接器只在 A，模型/dsh 不得拿到底层句柄。 |
| `shijie/actor/data_api.py:93` | `self._ledger` | Ledger 实例变量写；跨 turn：是；需真值：否 | dsh-shijie-ledger | 必须从 DataAPI 删除；A 只返回结果与 outbox 哈希，由 dsh 写唯一规范日志。 |
| `shijie/actor/data_api.py:94` | `self._run_id` | 运行标识实例变量写；跨 turn：是；需真值：否 | dsh 上游原生 | 从 RPC request/session header 传入且校验，不得由 A 自设默认 `run_unknown`。 |
| `shijie/actor/data_api.py:95` | `self._task_id` | 任务标识实例变量写；跨 turn：是；需真值：否 | dsh 上游原生 | 一任务一会话；RPC 中与 SessionHeader 绑定，禁止跨任务复用同一 DataAPI 状态。 |
| `shijie/actor/data_api.py:96` | `self._actor` | 事件 actor 标签实例变量写；跨 turn：是；需真值：否 | dsh-shijie-ledger | 由 dsh 事件生产者身份统一写入，A 不得自报 actor 名。 |
| `shijie/actor/data_api.py:97` | `self._max_rows` | 查询行数上限实例变量写；跨 turn：是；需真值：否 | 公共域服务(进程A) | 启动配置版本化；截断状态和原始行数必须返回并落 query 事件。 |
| `shijie/actor/data_api.py:98` | `self._max_columns` | 查询列数上限实例变量写；跨 turn：是；需真值：否 | 公共域服务(进程A) | 超列继续“记录 rejected 但不返回结果”；不能只在 TS schema 做表面限制。 |
| `shijie/actor/data_api.py:99` | `self._clock` | 可注入时间源实例变量及默认 `datetime.now(UTC)`；时间读取源；跨 turn：是；需真值：否 | dsh-shijie-ledger | A 不再决定规范事件时间；A 可记录内部完成时间，但规范 ts 由 dsh ledger 写，测试时钟口径分开命名。 |
| `shijie/actor/data_api.py:100` | `self._manifest` | 数据清单及 queries 可变副本；实例变量写；跨 turn：是；需真值：否 | 公共域服务(进程A) | 基础 manifest 与查询轨迹要有明确来源；查询轨迹可由规范 query 事件投影，不能与 ledger 成为两份可独立改写的事实。 |
| `shijie/actor/data_api.py:106` | `manifest` 深拷贝返回 | 状态读/派生；跨 turn：否；需真值：否 | 公共域服务(进程A) | 继续只读返回，避免调用方直接改 A 内部 manifest。 |
| `shijie/actor/data_api.py:112` | `__getattr__` 非白名单拒绝 | 访问控制副作用；跨 turn：否；需真值：否 | 公共域服务(进程A) | RPC 层应以封闭 schema 实现，不依赖 Python 魔术方法；拒绝不能泄露底层连接器。 |
| `shijie/actor/data_api.py:118` | `list_tables()` connector 调用 | 外部读；跨 turn：否，query 事件后为是；需真值：否 | 公共域服务(进程A) | 先 flush query intent、稳定 request_id、A 去重；返回按 `max_rows` 截断并记录原始数量。 |
| `shijie/actor/data_api.py:120` | 表列表截断 | 派生；跨 turn：否；需真值：否 | 公共域服务(进程A) | `status=truncated` 与 original_rows 必须进入结果事件，不能静默截断。 |
| `shijie/actor/data_api.py:135` | `table_schema()` connector 调用 | 外部读；跨 turn：否，query 事件后为是；需真值：否 | 公共域服务(进程A) | 稳定 request_id 与 schema 版本；description override 后的完整 hash 进入查询记录。 |
| `shijie/actor/data_api.py:151` | schema 超列拒绝 | 派生及 query 记录；跨 turn：是；需真值：否 | 公共域服务(进程A) | 先记录 rejected 结果并由 dsh flush，再返回错误；原列数必须保留。 |
| `shijie/actor/data_api.py:192` | `fetch_panel()` connector 调用 | 外部读；跨 turn：否，结果事件后为是；需真值：否 | 公共域服务(进程A) | 稳定 request_id、A inbox/outbox；公开预览限额与 `_spec_panel` 完整面板 RPC 必须是不同方法/权限。 |
| `shijie/actor/data_api.py:198` | 面板行列限额 | 派生；跨 turn：否；需真值：否 | 公共域服务(进程A) | 超列 rejected、超行 truncated；状态、原始 shape、返回 hash 都要落 query 事件。 |
| `shijie/actor/data_api.py:225` | `fetch_events()` connector 调用 | 外部读；跨 turn：否，结果事件后为是；需真值：否 | 公共域服务(进程A) | 只属公开数据；先 flush intent、request_id 去重，严禁映射到 Oracle/TaskPrivate 查询。 |
| `shijie/actor/data_api.py:272` | `fetch_documents()` connector 调用 | 外部读；跨 turn：否，结果事件后为是；需真值：否 | 公共域服务(进程A) | 先 flush query intent并带 request_id；迭代器读取上限为 `max_rows+1` 以判断截断。 |
| `shijie/actor/data_api.py:285` | `excerpt_loader()` | 文档内容外部读；跨 turn：否，hash/事件后为是；需真值：否 | 公共域服务(进程A) | 文档版本和内容 hash 必须绑定 request_id；不能允许任意路径 loader 穿透到 B。 |
| `shijie/actor/data_api.py:327` | `frame.to_json()` 查询哈希材料 | 内存序列化派生，不是文件写；跨 turn：否；需真值：否 | 公共域服务(进程A) | pandas `orient=split/date_unit=ns/double_precision=15` 口径要版本化；规范账本哈希仍使用设计规定的 RFC 8785。 |
| `shijie/actor/data_api.py:358` | DataAPI 直接 `verify_chain()` | Ledger 读；跨 turn：否；需真值：否 | dsh-shijie-ledger | A 不得持有/校验规范链；由 dsh 在写 query 事件时完成，消除第二个 seq 分配者。 |
| `shijie/actor/data_api.py:362` | `ledger_seq` | 从 checked_entries 派生的查询序号；跨 turn：是；需真值：否 | dsh-shijie-ledger | 改用 dsh 已分配事件 seq/request id；不能在 A 读取链长后参与 query_id。 |
| `shijie/actor/data_api.py:363` | `timestamp = self._clock()` | 时间读取；跨 turn：否，写入记录后为是；需真值：否 | dsh-shijie-ledger | 规范 query ts 由 dsh 统一产生；A 内部时间另字段记录，不能与事件 ts 混称。 |
| `shijie/actor/data_api.py:364` | `result_hash` | 查询结果规范哈希派生；跨 turn：是；需真值：否 | 公共域服务(进程A) | A outbox 保存结果和 hash；dsh 事件核对返回 hash，跨语言 canonical JSON 口径需固定。 |
| `shijie/actor/data_api.py:365` | `normalized_params` | RPC 参数 JSON 化派生；跨 turn：是（事件后）；需真值：否 | 公共域服务(进程A) | 参数规范化必须在 request_id 和结果记录中使用同一字节口径。 |
| `shijie/actor/data_api.py:366` | `query_seed` | query id 的哈希材料派生；跨 turn：否；需真值：否 | dsh-shijie-ledger | 不再依赖 A 读取的 ledger_seq；由 dsh 使用 `session_id+seq` 生成稳定 request_id，A 原样回显。 |
| `shijie/actor/data_api.py:374` | `ManifestQuery`/`query_id` | 查询清单项及确定性 ID 派生；跨 turn：是；需真值：否 | 公共域服务(进程A) | query_id 必须与 dsh request_id 一一对应；重复请求直接返回同一 outbox 结果。 |
| `shijie/actor/data_api.py:384` | query Ledger payload | 派生；跨 turn：否，事件后为是；需真值：否 | dsh-shijie-ledger | dsh 根据 A 返回构造规范事件，A 不得自行写 actor/run/task/seq。 |
| `shijie/actor/data_api.py:392` | `self._ledger.append(...)` | 直接 Ledger 写；跨 turn：是；需真值：否 | dsh-shijie-ledger | 必须删除这条第二写入口。未来先由 dsh flush query intent，以 request_id 调 A，再由 dsh 幂等 append/flush query result。 |
| `shijie/actor/data_api.py:406` | `self._manifest.queries.append(query)` | 实例集合写；跨 turn：是；需真值：否 | 公共域服务(进程A) | 只能在 A outbox 事务完成后写；最终 DataManifest 查询轨迹应可由 request_id 与规范事件核对。 |
| `shijie/actor/data_api.py:410` | `DataAPI._jsonable` | 参数/结果规范化派生；跨 turn：否；需真值：否 | 公共域服务(进程A) | 与 dsh/RFC 8785 共享边界语料；Path、datetime、Enum、numpy scalar 的口径不能漂移。 |
| `shijie/actor/data_api.py:428` | `__all__` | 模块级导出常量；读；跨 turn：否；需真值：否 | 公共域服务(进程A) | 迁移后只导出 RPC schema/client，不再导出带 Ledger 的 DataAPI 实现。 |
| `shijie/actor/tools.py:8` | `JsonSchema` | 模块级类型别名；派生；跨 turn：否；需真值：否 | dsh 上游原生 | TS 侧使用受支持原始 JSON Schema；Python schema 是生成源，不是运行时第二份可编辑注册表。 |
| `shijie/actor/tools.py:15` | `_object_schema` 生成的 schema 对象 | 模块加载期可变字典；派生；跨 turn：是；需真值：否 | dsh 上游原生 | 注册前深冻结/复制，避免共享字典后续突变改变工具契约。 |
| `shijie/actor/tools.py:20` | `required` 字段写入 | 模块加载期字典写；跨 turn：是；需真值：否 | dsh 上游原生 | required 与 properties 同源生成并做 schema 测试，不能遗漏必填约束。 |
| `shijie/actor/tools.py:31` | `_function_schema` 工具 envelope | 模块加载期派生；跨 turn：是；需真值：否 | dsh 上游原生 | dsh 注册时还必须提供 execute 与 output.render；不能误以为只有 schema。 |
| `shijie/actor/tools.py:40` | `_register_spec_schema()` | 从 `Spec` schema 派生并修改字段说明；跨 turn：是；需真值：否 | 公共域服务(进程A) | 以公共域 Spec/RPC schema 为单一源，TS 薄壳生成；说明修改不得改变校验语义。 |
| `shijie/actor/tools.py:49` | `_YEAR_RANGE_SCHEMA` | 模块级可变常量；跨 turn：是；需真值：否 | dsh 上游原生 | 多个工具共享同一 dict，迁移时应冻结或复制，保持恰好两个整数。 |
| `shijie/actor/tools.py:57` | `TOOL_SCHEMAS` | 模块级工具注册常量与顺序；跨 turn：是；需真值：否 | dsh 上游原生 | 实际模型工具面必须在运行时枚举并与规定集合完全一致；不能只读静态文件验收。 |
| `shijie/actor/tools.py:58` | `list_data` schema | 模型工具表项；跨 turn：是；需真值：否 | dsh 上游原生 | execute 调 A 的公开 schema/list 方法，意图 flush、request_id 幂等、结果记 `shijie/query`。 |
| `shijie/actor/tools.py:63` | `query_panel` schema | 模型工具表项；跨 turn：是；需真值：否 | dsh 上游原生 | 只返回抽样/截断预览，不能成为主估计数据入口。 |
| `shijie/actor/tools.py:79` | `read_documents` schema | 模型工具表项；跨 turn：是；需真值：否 | dsh 上游原生 | execute 只调 A，封闭 doc_type，文件读取使用 request_id 和内容 hash。 |
| `shijie/actor/tools.py:97` | `run_python` schema | 模型工具表项；跨 turn：是；需真值：否 | dsh 上游原生 | 设计目标改用 dsh 原生 `run_code`；迁移后不得同时暴露 `run_python` 形成第二执行通道。 |
| `shijie/actor/tools.py:108` | `register_spec` schema | 模型工具表项；跨 turn：是；需真值：否 | dsh 上游原生 | institution 同步守卫锁定 claim/spec；A 只接收已 durable 登记的规格做后续计算。 |
| `shijie/actor/tools.py:113` | `estimate` schema | 模型工具表项；跨 turn：是；需真值：否 | dsh 上游原生 | 未登记 spec 同步拒绝且 RPC spy 必须证明未到 A；合法调用 intent flush 后再调 A。 |
| `shijie/actor/tools.py:121` | `run_speccurve` schema | 模型工具表项；跨 turn：是；需真值：否 | dsh 上游原生 | 所有规格曲线输入点都要形成 `shijie/estimate` 记录，条数与 DoD 一致。 |
| `shijie/actor/tools.py:129` | `run_diagnostics` schema | 模型工具表项；跨 turn：是；需真值：否 | dsh 上游原生 | 结果写 `shijie/verify`，供 institution 同步折叠反馈状态。 |
| `shijie/actor/tools.py:143` | `search_known_findings` schema | 模型工具表项；跨 turn：是；需真值：否 | dsh 上游原生 | 只调 A 的只读 findings 视图，不得成为通用数据库查询。 |
| `shijie/actor/tools.py:158` | `propose_claim` schema | 模型工具表项；跨 turn：是；需真值：否 | dsh 上游原生 | 预注册事件 durable 后方向锁定；schema 与当前实现额外接受的 claim_id/planned 字段差异需在 RPC 表明确。 |
| `shijie/actor/tools.py:178` | `finalize_claim`/`ClaimDraft` schema | 模型工具表项；跨 turn：是；需真值：否 | dsh 上游原生 | `ClaimDraft.verdict_value` 是 Agent 五值主张；execute 先 flush 主张，再调 B，B 独立写回 Verdict/Score。 |
| `shijie/actor/tools.py:189` | `tool_names()` 顺序投影 | 模块状态读/派生；跨 turn：否；需真值：否 | dsh 上游原生 | 只能用于生成/测试；验收必须枚举运行时实际发给模型的工具 schema。 |
| `shijie/actor/tools.py:192` | `__all__` | 模块级导出常量；读；跨 turn：否；需真值：否 | dsh 上游原生 | Python 工具表退役后确认无调用方继续把它当运行时事实源。 |

## 设计稿第 7 节初稿漏项

第 7 节初稿按方法族列了 10 组搬家项，但没有展开下面这些独立状态或副作用。遗漏任一项都会让 Gate B 在迁移时重新猜 ActorRuntime 行为。

| 漏项 | 证据位置 | 漏掉后的行为退化 |
|---|---|---|
| 模型消息缓冲、工具调用/结果/correction/feedback 注入顺序 | `shijie/actor/loop.py:102`、`:130`、`:132`、`:141`、`:143` | dsh 接回后可能出现工具已执行但消息无结果、反馈先于 durable 事件、或恢复后重复调用。 |
| 第 3/5 次查询预算提醒 | `shijie/actor/loop.py:152` | Agent 会继续用 `query_panel` 拉预览而不进入预注册/正式估计，恢复后计数还会清零。 |
| step 6/12/18 与 10/16/24 阶段提醒 | `shijie/actor/loop.py:182`、`:196` | Actor 可能在有限步数中持续探索，最后被迫弃权，复现已修复的无有效产出路径。 |
| `_ActorRuntime` 八个实例依赖及混合 `Environment` 拆分 | `shijie/actor/loop.py:221` 至 `:228` | 直接照搬会重建一个同时接触 ledger、数据、执行器、裁决器的万能 Runtime，破坏三条进程边界。 |
| `latest_panel` 与 `spec_panels` 两类面板状态 | `shijie/actor/loop.py:330`、`:1024` | 截断探索面板可能被误当完整主估计面板，重新引入 Gate 3 强制弃权 bug。 |
| 模型 provider 调用本身 | `shijie/actor/loop.py:108` | 缺失 flush/idempotency 后，崩溃恢复可能重复计费、重复模型 turn，且验收拿不到 provider request id/token usage。 |
| Python 子进程、产物写入与 cleanup 删除 | `shijie/actor/loop.py:362`、`:382` | Code Mode 审计管线可被第二执行器绕过，或 append 未刷盘就删除唯一产物。 |
| `ClaimDraft` 中 authoritative estimate 覆盖 | `shijie/actor/loop.py:884` | Agent 自报的 beta/se/p 可能进入最终 Claim，破坏“主估计只有一个合法来源”。 |
| ClaimDraft 校验失败后的 `model_construct` 绕过 | `shijie/actor/loop.py:903` | 无效结构可能进入编译/裁决；迁移时若悄悄删除又会改变修订反馈语义，必须显式定约。 |
| 编译错误脱敏 `_safe_compile_error` | `shijie/actor/loop.py:1140` | B 的 score/pass/fail 或其他裁决侧信息可能经错误文本泄露给模型，破坏盲测。 |
| DataAPI 查询行列限额与 rejected/truncated 语义 | `shijie/actor/data_api.py:97`、`:98`、`:198` | A 可能返回超量数据，或静默截断却不留下原始 shape，查询审计不可复现。 |
| DataAPI 时间、query_id、result_hash、参数规范化 | `shijie/actor/data_api.py:363` 至 `:375` | 跨进程重试无法识别同一次查询，manifest 与 ledger 无法一一核对。 |
| DataManifest 的可变 queries 轨迹 | `shijie/actor/data_api.py:100`、`:406` | 运行产物清单与规范日志会形成两份互不校验的事实源。 |
| 字段说明 override 与数据访问白名单 | `shijie/actor/data_api.py:31`、`:55`、`:112` | Actor 看到的字段语义可能变化，或 RPC 意外暴露底层连接器/通用方法。 |
| 工具 schema、dispatch handlers、事件映射三套名单 | `shijie/actor/tools.py:57`、`shijie/actor/loop.py:231`、`:1162` | 工具可能对模型可见但不可执行、可执行但不记账，静态配置检查还发现不了。 |
| 当前 `run_python` 与目标 `run_code` 的双通道风险 | `shijie/actor/tools.py:97`、`shijie/actor/loop.py:357` | 若两者同时存在，Actor 可绕过 Code Mode 每次 sub-call 的制度管线和账本计数。 |
| 统一事件时钟与 seq/attempt id 派生 | `shijie/actor/loop.py:1092`、`:1104`、`:1110`、`shijie/actor/data_api.py:362`、`:363` | Python 与 dsh 各自取时钟/链长会产生竞争、重复 id 和不可重放顺序。 |

## 状态拥有者冲突

| 冲突状态 | 当前双写/多写位置 | 唯一化决定与风险 |
|---|---|---|
| 规范账本与 seq | `shijie/actor/loop.py:1089`；`shijie/actor/data_api.py:22`、`:93`、`:358`、`:392` | 唯一写者是 `dsh-shijie-ledger`。A 不导入或持有 Ledger，不校验链，不分配 seq；否则两个 writer 都可能基于同一 checked_entries 写入。 |
| 查询事实 | `shijie/actor/data_api.py:392` 写 QUERY；`:406` 同时改 `manifest.queries` | A outbox 保存计算结果，dsh 写规范 query 事件，DataManifest 只做可核对投影；不能让 manifest 和 ledger 各自成为真相。 |
| Claim 预注册 | `shijie/actor/loop.py:419`、`:422` 写事件；`:420`、`:421` 写内存 | institution 只从 durable propose/register 事件折叠。当前 append 后立即改内存但没有 flush，崩溃可造成锁状态与磁盘不一致。 |
| 规格登记 | `shijie/actor/loop.py:500` 写事件；`:504` 写内存 dict | 规格事实以 durable `shijie/spec` 为准，institution 同步折叠；A 只消费已登记 spec。 |
| 正式估计 | `shijie/actor/loop.py:517` 先写内存；`:525` 后写 ledger | A outbox 是计算结果唯一来源，dsh 结果事件是会话事实，institution 只折叠完成集合；必须用 request_id 对齐并消除先内存后日志。 |
| 诊断结果与“已做诊断” | `shijie/actor/loop.py:612` 写内存；`:622` 写 ledger；`:788` 又扫 ledger | 完整结果归 A；institution 从 durable verify 事件维护检查集合，禁止同时信任内存 dict 与临时扫链结果。 |
| 修订次数 | `shijie/actor/loop.py:706`、`:765` 自增；`:707`、`:766` 写 REVISE | 唯一事实是 durable revise 事件数；内存计数只是同步折叠，不得先自增后 append。 |
| Claim history | `shijie/actor/loop.py:426`、`:716`、`:775`、`:824` 写内存列表；对应 REGISTER/REVISE 写账本 | 唯一事实是规范事件身份/物理链引用；归档时从 ledger 投影，不能维护第二份可丢失列表。 |
| run/task/actor 身份 | `shijie/actor/loop.py:225`、`:1050`；`shijie/actor/data_api.py:94` 至 `:96`；两处 LedgerEntry 构造 | run/task 唯一来源为 dsh SessionHeader，actor 由事件生产者写；删除默认值和私有字段 fallback。 |
| 事件时间 | `shijie/actor/loop.py:1092`；`shijie/actor/data_api.py:99`、`:363` | 规范事件 ts 只由 dsh ledger 时钟产生；A 的内部耗时/完成时刻另字段，不参与规范顺序。 |
| 工具表面 | `shijie/actor/tools.py:57`；`shijie/actor/loop.py:231`；`:1162` | 唯一事实是 dsh 运行时工具注册表，schema/execute/render/事件类型同一声明生成，并用运行时枚举验收。 |
| 数据接口入口 | `shijie/actor/loop.py:958` 的 `env.data_api` 与 `:960` 的 `env.connector` | 只保留一个窄公共域 RPC client；双入口会让测试与生产走不同路径，并可能重新把 Ledger 注入 DataAPI。 |
| 五值主张与裁决输出 | `shijie/actor/loop.py:679`、`:893` 的 `verdict_value`；`:691` 的编译/裁决边界 | 五值主张归 ClaimDraft/ledger；`Verdict` 与 `Score` 只归 B。字段、事件、权限三者都必须分开，不能用一个 `verdict` 字段双写。 |

## 覆盖结论

- `loop.py` 的 8 个顶层 `self.<name> =` 赋值点（`:221` 至 `:228`）和全部嵌套 `self.state.*` 写入点均已逐点列入主表。
- 两个实际 Ledger append 入口 `loop.py:1089` 与 `data_api.py:392` 均已列入；所有 `_append(...)` 领域写入调用也逐项列出。
- 所有模块级赋值常量、所有 seed 派生/采用点、两个墙钟来源、提示词文件读、沙箱间接文件写与 cleanup 删除均已列入。
- 任何 institution 状态都给出了可同步折叠的 `shijie/*` 事件材料；当前事件材料不足的连续同错状态明确要求先新增 durable `shijie/tool-outcome`，没有该事件时不得迁入 institution 内存。
