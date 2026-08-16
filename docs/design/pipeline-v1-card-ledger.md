# pipeline-v1 卡 → 提交 → 判据对照表

日期：2026-08-12（D1）
方案事实源：`docs/design/pipeline-v1.md`
起点 HEAD：`249c385`

本表记录每张卡改了什么、落在哪个提交、判据由编排者用什么命令独立复跑、以及**没有验证什么**。
实现者报告一律只作线索；下表「验收证据」全部是编排者自己跑出来的。

---

## 第 1 批（前置修缮 + 出题环 + 消费端）

| 卡 | 提交 | 改动 | 编排者独立复跑的判据 | 结果 |
|---|---|---|---|---|
| **ADJ1** | `7336ad8` | `metrics/estimate.py` 删占位；新增 `metrics/multiplicity.py`；`actor/loop.py` finalize 时算 BH 并把族落账 | ① `grep p_adjusted estimate.py` 无输出 ② scripted run 的全部 `ESTIMATE` 事件 `p_adjusted` 为 `None` ③ **自写 BH**（不 import 被测模块）与账本 `repr` 逐位相等 ④ 真实 run 上族大小 1、负控与稳健性均被排除 | **全过** |
| **ADJ2** | `e853023` | `adjudicate/adjudicator.py` 的 `_preregistration_ok` 加诊断履约检查；新增 `scripts/replay_prereg.py` | ① 15 条历史 run `total=15 flipped_true_to_false=15` ② 履约完整的 `--flagship` run `prereg_ok=true, missing=[]` | **双向全过** |
| **ENUM1** | `528ba29` | 新增 `taskgen/auto_enum.py` + `tasks/families/auto_enum_v1.yaml`；`gov_discourse.py` 提取共享样本域过滤 | ① 空队列→243 条、契约字段与 `source`/`connector` 全对 ② 去重行为判据（塞同三元组发现→该题消失、条数恰好少 1） ③ x,y ⊆ `registered_profile_column_names()` ④ 同 seed 逐字节相同 ⑤ `task_key` 与 `from_params` 的 `task_id` 5/5 逐字相等 | 五条全过，**但契约本身有致命疏漏，见下** |
| **QUEUE1** | `71d9733` | 新增 `scripts/run_queue.py`；`run_task.py` 四处接线（`--connector auto_enum`、`_task_outcome`、`_problem`、`DataAPI max_rows` 白名单）＋确定性 `source` | ① 10 条队列混入 1 条坏任务：`error` 恰好 1、其余 9 条真的产出 run 目录、退出码非零 ② 批次账与手算逐项一致 ③ `max_rows` 行为判据 ④ auto_enum 接线 dry-run | **全过** |

### 编排者自己做的（不派卡）

| 项 | 提交 | 内容 |
|---|---|---|
| D-1 微调 | 并入 `7336ad8` | `_is_discourse_task` 覆盖 `auto_enum_v1`。自动出题族与话语传导族同属真实语料轨（无 `nc_` 列、无注入事件时点），识别诊断要求应同口径为 `{wild_cluster_bootstrap, multiple_testing}`；此前会被要求补两个在该面板上做不出来的诊断。**3 行代码 + 2 行注释。** |

---

## 第 2 批（冒烟暴露的缺陷修复）

| 卡 | 提交 | 改动 | 编排者独立复跑的判据 | 结果 |
|---|---|---|---|---|
| **FIX-COMPILE** | `54c4e7f` | `actor/loop.py`：账本 `COMPILE` 事件落全量 `CompileError.detail`；给 Agent 的 FEEDBACK 对结构性错误生成可操作说明（白名单脱敏） | `tests/test_claim_compiler.py` 9 passed；正向从真实 Actor 调用链的账本读出 `main_spec_id`/`spec_path`/`estimated_spec_ids` 真值，反向断言敏感 reason 仍被改写 | **全过** |
| **FIX-ENUM** | `b050633` | `auto_enum` 参数契约补 `window`；`_panel_for` 切片从 8 列扩到覆盖 profile 全部 37 列；测试改自足 | ① 真实 scripted run：SPEC 带 `spec` 字段、`completed ESTIMATE=1`、`window_errors=0`、无 `forced_archive` ② 切片 37 == profile 37，一列不缺 ③ 不给任何 `SHIJIE_*` 环境变量，`tests/test_auto_enum.py` 7 passed 无 ERROR | **全过** |

---

## 第 3 批（排序与批次多重性）

| 卡 | 提交 | 改动 | 编排者独立复跑的判据 | 结果 |
|---|---|---|---|---|
| **FIX-MULT** | `375a898` | 批次账报跨 run BH（按 `(x, 样本域)` 分组） | 拿 batch-0b 真实账本复现编排者手算的表：原始 p=0.00604438454407874 → BH=0.05439946089670866，「校正前 3 条 / 校正后 0 条」；受保护路径零改动 | **全过** |
| **FIX-RANK** | `afacc46` | 排序改为 `log1p(usable_n) * log1p(usable_cluster_count) * (0.2*treat_within_share + 0.8*outcome_within_share)` | top-10 的 x 从 1 种变 4 种；把 count 列整体乘 1000 后分值与排名完全不变；入队仍 243 条、逐字节确定 | **全过** |
| **FIX-HERM2** | `19833d8` | `tests/test_run_queue.py` 改自足 | 藏起 `runs/` 后 19 条测试全过（`runs/` 已还原，73 个历史 run 完好） | **全过** |
| **FIX-MULT2** | `f8d6636` | 批次账加**与分组无关的保守口径**（全批次族）＋按 `(y, 样本域)` 分组 | 三口径在 batch-0b 上逐项复现（全批次 0 / 按 x 0 / 按 y **3**）；「全批次族存活数 ≤ 任一分组口径」写成测试 | **全过** |

## 第 4 批（评审机制与容器化）

| 卡 | 提交 | 改动 | 编排者独立复跑的判据 | 结果 |
|---|---|---|---|---|
| **SAMPLE1** | `68c081d` | 三道闸模板入库 `engine/review/`＋`revnow.sh` 按批次可复算抽样 | 同 seed 抽同一组、换 seed 抽不同组；三张提示词互异、占位符无残留、四条硬规则 3/3 命中 | **全过** |
| **FIX-RLIMIT** | `36e9f99` | `sandbox/executor.py` 加 2 GiB `RLIMIT_AS`＋`[MEMORY_LIMIT]` marker | **主判据实现者验不了（其 namespace 的 chown 返回 EINVAL），如实报告并列出复跑命令**。编排者在宿主环境跑：29 条沙箱测试全过；`bytearray(3*1024**3)` → exit 125、`memory_limited=True`、marker 文案正确 | **全过** |

### 编排者自己做的（不派卡）

| 项 | 提交 | 内容 |
|---|---|---|
| D-1 微调 | `7336ad8` | `_is_discourse_task` 覆盖 `auto_enum_v1`。**3 行代码 + 2 行注释。** |
| 抽检口径裁决 ×2 | `68c081d` | ① `forced_archive` 的 run 排除出抽检池——它没有 claim，若允许入池，「抽检 3 条无 A 层」可靠抽到三条没有任何主张的 run 满足，判据会被绕过；② 零候选必须炸掉（退出码 3、不生成提示词），此前它照常拼三张卡、run 列表为空、退出码 0。**13 行 shell。** |

## 两个批次的结果

| | `pipeline-batch-0` | `pipeline-batch-0b` | `pipeline-batch-1` |
|---|---|---|---|
| 状态 | 修复前现场，保留不删 | 修复后冒烟 | 正式批量 |
| 运行数 / 失败 | 10 / 0 | 10 / 0 | **20 / 0** |
| 五值 | 全 `cannot_identify` | 7 null + 3 conditional | 15 null + 3 conditional + 2 cannot_identify |
| 强制弃权 | **10/10** | 0/10 | 1/20（内存上限未恢复） |
| 平均 caveats | 1.0 | 8.8 | 8.5 |
| `prereg_ok` | — | 2/10 | 7/20 |
| 保守口径存活候选 | — | 0 | **0** |
| 抽检 | — | — | **3 条，A 层均无，批次放行** |

---

## 判据被绕过：本轮的第六个例子（**判据是编排者写的**）

前五个例子记在 `docs/rounds/round-1/README.md`，形状相同：**判据落在离目标一层之外**。
本轮又出现一个，而且这次错在编排者：

```
ENUM1 的五条 DoD 全部通过 —— 枚举、去重、只用登记列、逐字节确定、task_key 契约 ——
而那套四键参数契约连一条规格都注册不出来。
```

根因链条（10 条 LIVE 真实运行，无一例外）：

```
register_spec → ValueError: 任务卡 params.window 缺失
  ↓ 一条规格都没注册成功
无任何 status=completed 的 ESTIMATE
  ↓
编译器报 spec_path_mismatch
  ↓ 详情被 _safe_compile_error 抹成一句无信息话术，Agent 无从修
FEEDBACK → REVISE 空转四轮 → 步数预算耗尽 → forced_archive 强制弃权
```

`actor/loop.py::_task_window()` 硬要求 `params["window"]`，五个任务族里只有 `auto_enum_v1` 没有。

**为什么五条判据一条都没抓到**：没有任何一条走进过 actor 的 `register_spec`。
ENUM1 的判据止步于 `from_params`；QUEUE1 的判据用的是自带 `window` 的 mock 族；
`--dry-run` 按定义就进不了 actor 循环。

**下一轮的写法**：凡是新增任务族／新增参数契约的卡，主判据必须是
**一条真实跑完的 run 的账本**里同时出现：
① 带 `spec` 字段的 `SPEC` 事件；② `status=completed` 的 `ESTIMATE` 事件；
③ 最终 claim 的 caveats 里**没有** `forced_archive`。
FIX-ENUM 的 DoD 1 已按这个形状写死。

---

## 本轮新发现的引擎边界（记账，不在本轮修）

1. **`rank_score` 与 `y` 无关**：公式只依赖 `(x, 样本域)`，27 个候选组共 27 个分值。
   于是 top-10 是「同一个 x 打 9 个不同 y」，批次多样性低。
   且公式偏向大尺度列（raw count 的方差量级天然大于 `per_10k` 与二值），
   排在最前的 `gov_digital_economy_count` 恰恰是把「报告更长」和「更关注」混在一起的那个口径。
   **本轮刻意不修**，以免下一次冒烟无法归因。

2. **跨 run 多重性不做**：ADJ1 的 BH 只管 run 内的预注册族（族大小通常为 1）。
   一个批次里同一个 x 打 N 个 y，那 N 个显著性**没有经过跨结果校正**，
   批次账里必须原样标注，不许当成 N 条独立发现。

3. **`prereg_ok` 收紧的影响面比记账时预计的大**：真实轨 run 会普遍报 `false`，
   直到 Agent 不再计划它在该数据上做不出来的诊断（如 `negative_control`）。
   根因在 skill 侧，本轮冻结。

4. **切片加宽的运维后果**：切片从 8 列变 37 列后，`run_queue.py --concurrency 5`
   在 15GB 机器上被 OOM kill（exit 137）。**真实轨批量的并发上限降到 2。**

5. **`question_zh` 里概念名用的是英文键**（`提到「digital_economy」的次数`），
   因为连接器 `_DESCRIPTIONS` 里存的就是 dict 键而非中文标签。上站点前要处理。

---

## 运维事实（本轮实测）

- codex 沙箱有 **10 条假失败**：`os.chown(..., 65534, 65534)` 在其 user namespace 里返回 `EINVAL`，
  影响 `test_containment/test_documents_budget/test_executor/test_isolation/test_linked_track`。
  宿主环境复跑 **26 passed**。卡片里要预先告知，否则实现者会以为基线退了。
- codex 沙箱 `<DATA_MOUNT>` 只读，**默认私有库路径 `<PRIVATE_STORE>` 写不了**，
  卡里要预先授权 `SHIJIE_PRIVATE_STORE_ROOT` 重定向到 `/tmp`。
- 遗留的 Monitor 检测器在看旧的 scratchpad 路径，会误报「无最终报告」。**只信本轮自己挂的检测器。**
- 后台 Bash 有超时上限，长批次会被收走（exit 137/143）。`run_queue.py` 的断点续跑因此是刚需，实测可用。
