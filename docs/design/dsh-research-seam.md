# dsh 研究接缝契约：让 dsh 真正跑完一条研究任务

日期：2026-08-13
缘由：用户要的是**让 dsh 拿着这套数据集自己给出发现**。现状是 dsh 侧只有
`list_data` / `query_panel` / `read_documents` 三个研究方法
（`shijie/service/methods.py` 的 `ServiceMethods.METHOD_NAMES`），
`register_spec` / `estimate` / `finalize_claim` 等 9 个只存在于 Python actor 里，
**dsh 至今跑不完一条研究任务**。本文件把接缝定死，供三张卡并行实现。

---

## 0. 唯一的架构决定（不许改）

> **dsh 只负责模型循环；预注册状态机、强制弃权、步数预算、账本、真值隔离全部留在 Python。**

理由（`shijie/actor/loop.py` 的实测结构）：该文件约 1,900 行里只有约 250 行是模型循环，
其余是预注册状态机、`_spec_panel` 面板一致性、强制弃权、连续同错停重试、账本写入与真值隔离。
**搬家不是删除**——把状态机重写到 JS 侧等于把制度重做一遍，而制度是这个平台唯一的护城河。

接缝正好落在 `_ActorRuntime.dispatch(call) -> _DispatchOutcome`：它持有全部 12 个 handler
与状态机。**把它作为会话对象暴露给 dsh 驱动即可，不要复制它的任何逻辑。**

## 1. 进程模型

**一条研究任务 = 一个服务进程**（与 `scripts/run_task.py` 今天的做法同构）：

```
python -m shijie.service --workdir <dir> \
    --connector <auto_enum|auto_enum_finratio|linked|...> \
    --task-params-json '<generator_params>' --seed 42
```

服务在启动时构造 `Environment` / `TaskPublic` / skills，并据此构造 `_ActorRuntime`。
**不做多任务会话注册表**——一个进程一条任务，生命周期与 dsh 会话一一对应，是最少状态的做法。

## 2. RPC 方法面：12 个，方法名 == 工具名

现有约定是 `method: spec.name`（`engine/plugins/dsh-shijie-tools/lib/index.js` 的
`createDefinition`），沿用不变。新增 9 个方法：

```
skill  run_python  register_spec  estimate  run_speccurve
run_diagnostics  search_known_findings  propose_claim  finalize_claim
```

每个方法体只做一件事：把 `{name, arguments}` 包成 `ToolCall` 交给 `runtime.dispatch`，
把 `_DispatchOutcome` 转成 RPC 响应。**不许在服务层重新实现任何校验、排序或裁决。**

既有 3 个方法的行为**逐字节不变**（它们已在 batch 里用过，回归即整卡不通过）。

## 3. 制度在服务侧的三条硬约束

1. **步数预算**：服务自己计数。超过 `task.budget.max_steps` 后，任何工具调用一律返回终止错误，
   不再进入 `dispatch`。dsh 的循环是 dsh 的，**不能指望它自觉停**。
2. **关闭即归档**：会话结束（显式 `close` 控制方法或进程收到终止信号）时，
   若尚无 `finalize_claim`，必须走与 Python 循环**同一条** `forced_archive` 路径，
   写出 run 目录。**不许出现「跑了但没有账本」的运行。**
3. **真值隔离**：RPC 层现有的 `_assert_public_payload` / `_contains_isolated_term`
   继续守住返回体；此外**服务交给 dsh 的初始材料（系统提示词素材、dataset profile）
   必须过同一套检查**。Python 侧 `_assert_messages_isolated` 守的是它自己组装的消息，
   dsh 组装消息时那条保证不自动成立——这是 v1 设计稿被推翻的 16 条之一，别再踩。

## 4. 工具 schema 的单一来源

`shijie/service/tool_schemas.py` 的 `TOOL_PARAMETER_SCHEMAS` 是唯一来源，
JS 侧的 `TOOL_SPECS` 由 `engine/scripts/gen_tool_schemas.py` 生成。
**不许在 JS 里手写第二份 schema。**

## 5. 不可规避判据（三张卡共用的总判据）

一条**真实**研究任务在 dsh 上跑完后，从产出的账本里同时读到：

1. `TASK_ISSUED` 存在且 `source` 正确；
2. **每一条** `request/header.tools` 的运行时枚举**严格等于 12 个**
   （⚠️ v1.1 修过「首帧只有 5 个」的启动窗口，不许回归；**要枚举每一条 header，不是第一条**）；
3. 带 `spec` 字段的 `SPEC` 事件、`status=completed` 的 `ESTIMATE` 事件；
4. `ARCHIVE` 事件存在，`caveats` 里没有 `forced_archive`；
5. 账本链校验通过（`ledger_chain_ok`）。

**用 `--dry-run`、scripted 模型或只调 3 个老方法都不算通过。**
（v1.1 与 pipeline-v1 各有一次「五条 DoD 全过而整条链路是死的」，形状都是判据没走进真实调用。）

## 6. 三张卡的边界

| 卡 | 负责 | 可改文件 |
|---|---|---|
| **DSH1** | 服务侧：任务绑定、12 个方法委派、步数预算、关闭即归档 | `shijie/service/**`、`tests/test_dsh_research_methods.py` |
| **DSH2** | 插件侧：12 个工具定义（schema 生成）、每条 header 严格 12 个 | `engine/plugins/**`、`engine/scripts/gen_tool_schemas.py` |
| **DSH3** | 运行器：起服务 + 起 dsh、跑完一条任务、写出 run 目录 | `engine/scripts/run_dsh_research.py`、`engine/configs/**` |

三张卡的文件互斥，可并行。DSH3 按本契约写，不等前两张。
