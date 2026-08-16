# v2 skill 长跑：卡 → 提交 → 判据对照表（2026-08-10 01:00–04:20）

编排者独立复跑的结果记在「我怎么验的」一栏。**实现者的完成报告一律不作为证据。**

## 一、阻塞项与机制卡

| 卡 | 做了什么 | 落在哪个 commit | 我怎么验的 |
|---|---|---|---|
| **PR（=B2）** | 预注册闸门：`propose_claim` 的 `planned_diagnostics` 改成必填、`minItems:1`、枚举限定为源码真实存在的五个诊断；归档时若「声明了却没执行」写一条 `EXEC/prereg_diagnostics_audit`，不进 `VERIFY`、不改裁决分数 | `eff9eb6`（基线提交时已在树内） | 真跑 scripted 与 LIVE 各一条，`verdict.json` 的 `real_track.prereg_ok` 从 `false` 变 `true`；三轮 15 条真实运行 15/15 为真 |
| **SKLOAD2** | Python actor 侧的 skill 机制：`shijie/actor/skills.py` 目录发现与 `<available_skills>` 渲染、`skill(name)` 工具、`EventType.SKILL` 账本留证、`actor_system.md` 升 v6 删掉写死配方 | `0e0c812` | 真跑 LIVE 一条：`SKILL` 事件早于 `PROPOSE`；payload 的 sha256 与 `design-panel-fe-ols` 正文 lstrip 后实算值逐位相等（`b62cb1d8…`，3309 字符）；注册的规格逐字段等于该 skill 的规格模板 |
| **B5** | `verify_dod.py` 补「正常归档」判据，只从结构化运行时事件枚举工具调用 | `55af995` | 拿本轮的 dsh smoke 会话喂进去：**`[FAIL] DoD 9 正常研究归档 缺少环节：propose_claim, register_spec, estimate, finalize_claim`**。改之前这种会话拿 7/7 满分 |
| **B6** | 文档接口 50 篇 / 40 万字符预算、`entity_ids=[]` 返回零篇、正文只加载一次、缓存原子写且默认不落 `<DATA_MOUNT>`、缓存命中路径补 sidecar 覆盖报告、`run_python` 自动注入任务切片 `panel.parquet` | `55af995` | `<REAL_DATA_DIR>/cache/` 两个文件的大小与 mtime 在本轮前后完全不变；三轮共 15 条并发真实运行无一 OOM |
| **B134（=B1+B3+B4）** | `query_panel` 两侧 schema 由 `shijie/service/tool_schemas.py` 单一生成；公共域从「静默改写证据」改成「结构化字段命中即拒绝、文档正文原样放行」；两份 cordis.yml 合一并打开 skill 机制 | `87743d8` / `d72b83b`（并发派工期间被基线提交扫入，commit message 未反映，此表即更正） | 自费跑了一次 dsh LIVE smoke：会话里出现 **1 条 `shijie/query` 且非错误**——`query_panel` 在 dsh 轨上第一次被真正调通；`_replace_isolated_terms` 全库零命中；`engine/configs/` 只剩三份 |
| **SKC1–SKC5** | 15 份 SKILL.md + 评审校准集 + `vet_dataset.py` + 两级数据资产库骨架 | `d81839b` / `ce68cbe` / `87743d8` | `check_skills.py` 逐 token 核对 15 份（列名、诊断名、估计器无一编造）；`vet_dataset.py` 用四类构造目录实测：合法 exit=0、缺 `known_defects` 不通过、sha256 对不上不通过、目录名与 `acquisition_id` 不符不通过 |

## 二、三轮闭环

| 卡 | 落在哪个 commit |
|---|---|
| R1FIX（9 条归因） | `d72b83b` |
| R2FIX（5 条归因） | `6beaa70` |
| R3FIX（6 条归因） | `9b7e797` |

三轮总账见 `docs/rounds/README.md`。

## 三、本轮**没有**做的与新发现的缺陷

### 没做（用户/方案明令另开一轮）
- Gate C 参照系重跑、Gate D 站点接回、`dsh-shijie-institution` 与 `dsh-shijie-blind` 插件。
- `shijie/adjudicate/` 一行未动。
- 文件系统隔离（`fs-local` 的 `cwd` 只是路径解析基准不是 containment）——本轮全走真实轨、无真值，不阻塞。

### 编排者独立验收时新发现的缺陷（有证据，未修）

1. **dsh 侧第一次请求的工具面只有 5 个。**
   证据：本轮 smoke 会话 `engine/.smoke-sessions/…/session-ae5a6143763448ccabaab62df2d2ff4f/session.jsonl`
   里两条 `request/header`——
   - `seq=7`：`tools = [bash, edit, read, skill, write]`（5 个），`system` **不含** `<available_skills>`；
   - `seq=464`：`tools = [bash, edit, list_data, query_panel, read, read_documents, skill, write]`（8 个），含 `<available_skills>`。

   根因是 `engine/plugins/dsh-shijie-tools/lib/index.js:404-409` 那段注释自己承认的窗口：
   JSON-RPC 前门可能在 Loader 树完成前就收到 `initialize`，插件先挂定义再做握手。
   **后果：DoD 8「运行时工具面与规定清单完全一致」在第一次请求上不成立。**
   卡 B134 报的「运行时工具面严格为八个」只对稳态成立，对首帧不成立。

2. **`p_adjusted` 口径不可靠**（`shijie/metrics/estimate.py:212-223` 令 `p_adjusted = p`；
   `shijie/actor/loop.py:761-762` 又按调用时点现算并混入负控与稳健性规格）。
   skill 侧已改成禁止引用该字段，但字段本身还错着。

3. **`prereg_ok` 不检查诊断履约**：三轮 15 条运行的 `prereg_diagnostics_audit` 每次都判
   `negative_control` 缺失，`prereg_ok` 仍为真。属 `shijie/adjudicate/`，本轮明令不许动。

4. **`run_diagnostics(negative_control)` 需要一个它自己推不出来的负控结果变量**，
   15 条运行全部调用失败；`wildboottest` 后端不可用一律回退 CRV1。

5. **假时间戳仍在**：`task_public.yaml` 的 `issued_at` 由 `shijie/taskgen/registry.py:750`
   的确定性假时钟生成，本轮出现 2026-10-23 / 09-07 / 11-25 三个未来时间戳。
   账本主时间线 `ledger.jsonl` 的 `ts` 是真实墙钟，污染范围仅限任务卡与数据清单。

6. **任务窗口静默丢掉 2023 年**：`shijie/taskgen/gov_discourse.py:170` 用「面板中点 ± 窗口」
   截样本，三轮 15 条全部止于 2022，而面板有效到 2023。本轮刻意没改——三轮要同口径可比。
