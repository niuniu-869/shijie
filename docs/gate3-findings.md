# Gate 3 发现记录（如实，不调分）

日期：2026-07-23。执行者：编排者（Opus），Actor=DeepSeek-chat LIVE，Guard=KIMI kimi-k3。

## 机制性结论（全部达成）

- 全仓 `pytest -q` 164 passed；`lint-imports` §7 core 边界 2 契约 KEPT / 0 broken。
- 端到端 LIVE 批量产出完整 RunRecord 与同构 Scorecard（五臂：shijie / feedback_off / kw_fe / oneshot_llm / pipeline）。
- **强制弃权 bug 已修**：修复前 shijie n=20 有 13/20 因步数耗尽强制弃权（根因：register_spec 的 sample_filter 引用列未纳入 estimate 全列面板 + 字段字典不清导致 actor 空转查询）；修复后 **0/20**。
- **版本链（反馈改变下一步）成立**：run `run_20260722T204834459709Z_s7_4f6e2838` —— v1 声明 sig_pos/L2 但未跑 pre_trend → ClaimCompiler 打回 → FEEDBACK → REVISE → v2 补跑 pre_trend → sig_pos PASS。
- **旗舰实例**：run `run_20260722T204521479730Z_s42_f6de7be0`（concept=ai, non_tech, discourse_vs_adoption，仿真实）→ real_track 裁决，null，compliance=4，level=NA。

## 研究信号（对比高方差，不可靠，如实记录，未调分）

两批 LIVE 对比（/task 平均分与 FDR）：

| arm | 批A(seed3, 修前) /task | 批B(seed3, 修后) /task | 批B FDR | 批B pass |
|---|---|---|---|---|
| shijie (LIVE) | -0.30 | **-0.40** | 0.17 | 0.25 |
| feedback_off (LIVE) | -1.00 | **+0.15** | 0.00 | 0.17 |
| baseline_kw_fe | +0.10 | +0.10 | 0.00 | 0.33 |
| baseline_oneshot_llm | -1.35 | -1.35 | 1.00 | 0.17 |
| baseline_pipeline | +0.30 | +0.30 | 0.25 | 0.50 |

**关键观察**：feedback-on vs feedback-off 的符号在两批之间**翻转**（批A shijie 优于 off，批B off 优于 shijie）。在 n=10–20 且 Actor 为随机 LLM 时，score_total 的方差主导，**"实界 > 三基线" 与 "feedback-on > feedback-off" 在本样本量下统计上不可靠**。

**处理（照 Demo B4 口径）**：这是研究信号不是 bug；不得为让实界"胜出"而调分或改评分矩阵。诚实结论——机制完整可跑，但要在统计上确立臂间差异，需要显著更大的 n（复赛阶段增大样本与随机重复）。baseline_oneshot_llm 稳定最差（FDR=1.0）是唯一清晰的区分，符合预期。

## 证据 run（入库）

- 版本链：`runs/run_20260722T204834459709Z_s7_4f6e2838/`
- 旗舰实例：`runs/run_20260722T204521479730Z_s42_f6de7be0/`
- 五臂 scorecard：各 batch 目录的 `scorecard.yaml`
