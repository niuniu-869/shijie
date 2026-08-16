# 第 2 轮（2026-08-10 03:19–03:21）

任务集与种子与第 1 轮完全相同（seed 42–46），唯一变化是三份 skill 按第 1 轮归因改过。

## 第 1 轮改 skill 带来的行为变化（可核查）

| 指标 | 第 1 轮 | 第 2 轮 |
|---|---|---|
| 注册排除截断样本的 `*_notrunc` 敏感性规格 | 0/5 | **5/5** |
| 注册负控规格 | 4/5 | **5/5** |
| `level_claimed` 报 L3（裁决器一律只给 NA） | 4/5 | **0/5** |
| `controls` 里塞当期 `net_assets_ps` / `revenue_ps` | 3/5 | **0/5** |
| `caveats` 条数 | 5–6 | 6–9 |

## 评审（三份独立，全部通过真实已发表论文校准）

| 评审 | A | B | C |
|---|---:|---:|---:|
| REV1 识别 | 0 | 2 | 0 |
| REV2 数据与测量 | 0 | 3 | 0 |
| REV3 措辞与 skill 效力 | 0 | 3 | 0 |
| **合计** | **0** | **8** | **0** |

对比第 1 轮：A 0→0，**B 12→8**，**C 2→0**。

## 本轮查出的一条回退

第 1 轮 s42 同时加载了 `design-panel-fe-ols` 与 `design-continuous-exposure`，
并据此跑了 t+1 前置项与城市趋势闸门；**第 2 轮五条全部只加载了 panel-fe-ols，
闸门整个被绕过**。根因是没有任何规则要求「X 是连续暴露形态时必须加载哪一份」。
已写死路由规则，第 3 轮验证。

## 归到「引擎给不了」的（不进 skill）

1. `p_adjusted` 口径不可靠：`shijie/metrics/estimate.py:212-223` 估计时直接令
   `p_adjusted = p`；`shijie/actor/loop.py:761-762` 又按调用当时 state 里的全部估计
   现算，检验族随调用时点变化并混入负控与截断敏感性规格。**skill 侧只能绕**
   （禁止引用该字段、要求 Agent 自己在 `run_python` 里对冻结的主假说 p 向量做校正）。
2. `prereg_ok` 只检查预注册字段是否填写，不检查承诺的诊断是否真的执行——五条
   `prereg_diagnostics_audit` 都判 `negative_control` 缺失，`prereg_ok` 仍为 true。
   **本轮明令不许动 `shijie/adjudicate/`，故只记账。**
3. `run_diagnostics(negative_control)` 要一个它自己推不出来的负控结果变量，
   `wildboottest` 后端不可用一律回退 CRV1。
