# 初赛达标证据清单

核对日期：2026-07-23。核对范围：项目总纲 v2 第十四节与 T5.3 任务卡。

状态口径：

- **完整**：当前已有直接运行证据或可执行复现入口。
- **部分**：机制或部分结果已存在，但尚未同时满足该项全部条件。
- **待复赛**：当前样本不足以支持稳定的统计结论，需要扩大样本与随机重复。

## 核对结果

| # | 第十四节要求 | 状态 | 证据指针 | 核对结论与缺项 |
|---|---|---|---|---|
| 1 | 公开 mock 环境一键跑通出题、运行、账本与成绩单 | **完整** | 命令：`source .venv/bin/activate && make tasks N=10 SEED=7`；`source .venv/bin/activate && make run SEED=7`。入口：`Makefile`、`scripts/run_task.py`、`scripts/run_batch.py` | `make tasks` 生成公开任务；`make run` 使用 scripted mock 完成单任务运行，并写出 RunRecord、链式账本及 `scorecard.yaml`。 |
| 2 | 旗舰实例在 mock 上端到端运行一次并冻结主结果 | **完整** | run_id：`run_20260722T204521479730Z_s42_f6de7be0`；目录：`runs/run_20260722T204521479730Z_s42_f6de7be0/` | real track 已归档；主结论为 `null`，`compliance=4.0`，`level=NA`。冻结结果可由该目录下 `run.yaml`、`ledger.jsonl`、`scorecard.yaml`、`verdict.json` 交叉核对。 |
| 3 | 账本存在 v1 FAIL -> 修改 -> v2 PASS 的 Claim 版本链 | **完整** | run_id：`run_20260722T204834459709Z_s7_4f6e2838`；目录：`runs/run_20260722T204834459709Z_s7_4f6e2838/` | v1 以 `sig_pos/L2` 归档前缺少 `pre_trend`，账本记录 `FEEDBACK` 与 `REVISE`；v2 补跑 `pre_trend` 后以 `sig_pos` 通过并归档。关键事件见 `ledger.jsonl`，最终版本见 `claim_v2.json`。 |
| 4 | 至少 10 个真值任务，含一次正确弃权和一次先验对抗任务通过 | **完整** | 12 个真值任务：`batch_20260722T202003879774Z_shijie_s3_02c3fb81`；正确弃权：`run_20260722T220933305107Z_s17_6b480e14`；先验对抗：`run_20260722T220941531975Z_s31_bb6cdc00`。复跑：`source .venv/bin/activate && python3 scripts/run_task.py --task-type unidentified --seed 17 --model scripted --script tests/fixtures/scripts/unidentified_correct_abstention.yaml`；`source .venv/bin/activate && python3 scripts/run_task.py --task-type prior_adversarial --seed 31 --model scripted --script tests/fixtures/scripts/prior_adversarial_data_direction.yaml` | 批次成绩单已有 12 个真值任务。正确弃权 run 经正式估计与诊断后提交 `cannot_identify`、`reason=confounded`，`truth_track=PASS`，弃权 `precision=1.0`、`recall=1.0`，得分 2。先验对抗 run 的合成参照方向为负，正式估计与结论均为正，`truth_track=PASS`，得分 3（方向正确 2 + “听数据不听先验” 1）。 |
| 5 | feedback-off 对比可复跑 | **完整** | 命令：`source .venv/bin/activate && python3 scripts/run_batch.py --arm shijie_feedback_off --n 10 --seed 3 --model deepseek`。已有 run_id：`batch_20260722T191138848504Z_shijie_feedback_off_s3_e7b687a7`、`batch_20260722T203709727132Z_shijie_feedback_off_s3_7c0d8de9`。研究记录：`docs/gate3-findings.md` | 关闭反馈的独立 arm、批量入口和成绩单均存在，可按相同 seed 重跑。只确认“可复跑”，不声称某一 arm 稳定更优：Gate 3 两批结果中 feedback-on 与 feedback-off 的优劣符号翻转，n=10-20 时方差较高。**臂间差异结论：待复赛。** |
| 6 | 账本可重放核验 | **完整** | 命令：`source .venv/bin/activate && python3 scripts/replay.py --run run_20260722T204834459709Z_s7_4f6e2838 --verify-chain --re-execute`；等价入口：`make replay RUN_ID=run_20260722T204834459709Z_s7_4f6e2838` | `scripts/replay.py` 同时提供哈希链校验、账本状态重建和估计重执行核对；该指针选用单任务 `truth_positive` run，符合当前重放器支持范围。 |
| 7 | 现场 demo 断网可完成 | **完整**（v3 要报体站点） | `site/qa.py` 实测：三页（首页 A/B + 第一期正文）× 1440/390 双视口，外部请求 0（浏览器 request 拦截计数，非 grep）、零横向溢出、无 JS 报错；`site/dist/*.html` 自包含单文件；机读结果 `docs/site_evidence/20260804_v3/qa_metrics.json` + 截图同目录。后端侧证据不变：`tests/test_demo_api.py`、离线回放 fixtures。 | 2026-08-04 晚前端第三版（要报体静态刊物）落库，本项由「待重建」恢复「完整」。范围=静态刊物三页，评委自翻场景断网可完整浏览；LIVE 运行页不在本版范围（见 `docs/design/site-spec-v3.md` §10），若复赛恢复运行页须按 shijie-frontend-lessons 的回放 1x/节点存活率判据重新走查。 |

## 总结

第十四节共 7 项：**7 项完整**（更新于 2026-08-04 晚：要报体站点 v3 落库并按 `site/qa.py` 实测，第 7 项由"待重建"恢复"完整"；当日早间的回落记录保留在 git 历史——账面跟着代码走，回落与恢复都记账）。第 4 项现已有 12 个真值任务成绩单、正确弃权 PASS run 和先验对抗 PASS run 三类证据。Gate 3 的臂间对比仅作为高方差研究信号记录，稳定差异留待复赛扩大样本后检验。


## 智库门面阶段（发现流 + 提问器，site-spec-v2）

> **注（更新于 2026-08-04）**：本节描述的前端页面**已全部不存在**。呈现层先后被删除三次：`eaf5bd8`（第一次）→ React 重建（`3b97d5d`→`5d98725`）→ 2026-08-04 第二次整体移除（推倒重做）。**本节仅保留后端与数据管线成果**（弹药 run、`export_feed.py` 不可规避校验、`family_schema.json`），这些自始有效、与前端形态无关；一切前端侧走查数字与截图指针已随证据目录删除，**不得再被引用为达标证据**。旧实现可从 git `5d98725` 取回参考。

本阶段产出的**后端与数据管线**成果（前端已删，以下与呈现形态无关，重建时直接对接）：

- **发现流弹药**：15 个 real-track LIVE run（DeepSeek Actor v5 / Guard kimi-k3，串行执行），全部 verdict=null，如实呈现“政策话语热、企业行动滞后”。口径与 run 清单见 `docs/disclosure.md`「发现流口径」节。
- **不可规避校验**：`scripts/export_feed.py` 逐条核对 answer 措辞域 / verdict / n / 系数方向与 run 真实账本一致，错配非零退出并指明 run_id（负向测试 `tests/test_export_feed.py`）。
- **任务参数契约**：`data/family_schema.json` 数据驱动（值域从任务族 YAML 读、中文标签从 `shijie.taskgen.registry` import，防漂移）；≥8 组合 dry-run 可生成任务（`tests/test_run_task_params.py`）。

**⚠ 逐卡合成标注待办——随 2026-08-04 前端删除重新打开**：
用户 2026-07-28 拍板**每张发现卡须带「合成面板」标注**（理由：GOAI 初赛提交即"正式对外"，触发原定重审门槛）。该标注实现在已删除的前端里，**当前无任何前端标注存在**。前端重建时**必须重新落实**：发现卡元信息行带「合成面板」字样 + 页脚常驻一行合成声明，覆盖率须以 DOM 计数实测（非抽样目测）。`docs/disclosure.md` 的文档侧声明不受影响，仍然有效。
