# 测试基线 v1

实测日期：2026-08-09（Asia/Singapore）  
仓库根目录：`<REPO_ROOT>`

## 1. DoD 12 判据

本文件是 `docs/design/backend-dsh-v1.md` 第 11 节 DoD 第 12 条的判据来源。`make test` 从 `tests/BASELINE_COUNT` 读取最低收集数；当前基线为 **271**。

任何降低测试收集数、删除或改名下列关键测试、增加失败/跳过/ruff 告警、或降低 import-linter `contracts kept` 数的改动，都必须在 PR 说明里显式交代。任何降低这些数字的改动都不能静默落地。

## 2. pytest 收集基线

本卡开工后的首次实测与用户给出的已知值一致：

```console
$ .venv/bin/python -m pytest -q --collect-only
...
244 tests collected in 5.90s
```

随后同一工作树中的并行开发新增 `tests/test_mda_connector.py`，复测为：

```console
$ .venv/bin/python -m pytest -q --collect-only
...
250 tests collected in 7.92s
```

并行开发再新增 `tests/test_gov_report_connector.py`，复测为：

```console
$ .venv/bin/python -m pytest -q --collect-only
...
265 tests collected in 7.30s
```

之后并行开发又新增 `tests/test_service_rpc.py`，本文件定稿前的最终复测为：

```console
$ .venv/bin/python -m pytest -q --collect-only
...
271 tests collected in 8.26s
```

执行本卡期间，工作树在本卡之外并行新增：

- `tests/test_mda_connector.py`：新增 6 个收集项，244 → 250。
- `tests/test_gov_report_connector.py`：新增 15 个收集项，其中一个函数有 6 组参数，250 → 265。
- `tests/test_service_rpc.py`：新增 6 个收集项，265 → 271。

本卡没有创建、修改、删除、改名或 skip 任何测试；因此最低收集数按最终实测值固定为 **271**，而不是把并行新增的 27 项排除在基线之外。

收集阶段另有 1 条 `StarletteDeprecationWarning`：`fastapi.testclient` 当前回退使用 `httpx`，提示将来安装 `httpx2`。它不改变收集数。

## 3. pytest 执行基线

### 3.1 精确全量命令

按要求实跑了：

```console
$ .venv/bin/python -m pytest -q
............................
```

该命令在本机受管沙箱中停在 `tests/test_demo_api.py::test_families_contract`，没有产生全量 pass/fail/skip 汇总。原因不是测试主动 skip，而是沙箱禁止工作线程向 `socketpair` 写入；Starlette `TestClient` 依赖 AnyIO 的跨线程事件循环唤醒，因此 fixture 进入时挂起。不能把未完成的 9 条 `test_demo_api.py` 测试写成通过。

### 3.2 可完成部分的实测汇总

为区分沙箱挂起与仓库自身失败，额外实跑：

```console
$ .venv/bin/python -m pytest -q --ignore=tests/test_demo_api.py
...
3 failed, 233 passed, 26 skipped in 106.51s (0:01:46)
```

这是 **262 条非 demo 测试**的真实结果；不是全量 271 条的替代品。

### 3.3 失败清单

- `tests/test_export_feed.py::test_export_produces_flagship_real_item`  
  原因：`runs/run_20260722T204521479730Z_s42_f6de7be0/ledger.jsonl` 不存在，`export_feed.build_feed()` 抛出 `FeedError`。
- `tests/test_export_feed.py::test_wording_mismatch_null_verdict_nonzero`  
  原因：同一账本先行缺失，实际错误信息没有进入该测试要断言的“显著上升”措辞冲突分支。
- `tests/test_export_feed.py::test_null_domain_answer_passes`  
  原因：同一账本缺失，`export_feed.build_feed()` 抛出 `FeedError`。

上述账本文件在本卡开始前的工作树状态中已经是删除状态；本卡禁止恢复或修改 `runs/`，因此没有掩盖这些真实失败。

### 3.4 跳过清单

以下 8 条均因未设置真实政府工作报告库 `SHIJIE_GOV_REPORT_DIR` 而跳过：

- `tests/test_gov_report_connector.py::test_build_alignment_真实面板命中且显式报告脏值`
- `tests/test_gov_report_connector.py::test_北京正文来自直辖市省级报告`
- `tests/test_gov_report_connector.py::test_指标查询返回裸城市名`
- `tests/test_gov_report_connector.py::test_指标表名白名单拒绝任意表`
- `tests/test_gov_report_connector.py::test_文档引用使用面板城市键且正文惰性一致`
- `tests/test_gov_report_connector.py::test_m_topic_查询携带时代错置与原文替代路径`
- `tests/test_gov_report_connector.py::test_覆盖报告包含三项强制披露`
- `tests/test_gov_report_connector.py::test_指纹稳定且不是全文件摘要`

以下 6 条均因未设置真实 MD&A 数据库 `SHIJIE_MDA_DB` 而跳过：

- `tests/test_mda_connector.py::test_已知正文列与库内摘要一致`
- `tests/test_mda_connector.py::test_截断标记只适用于2023年及以前的长文`
- `tests/test_mda_connector.py::test_迭代引用不预读正文且内存增长受控`
- `tests/test_mda_connector.py::test_覆盖报告披露两类数据缺陷`
- `tests/test_mda_connector.py::test_文档引用的身份与惰性正文一致`
- `tests/test_mda_connector.py::test_指纹稳定且不是全文件摘要`

以下 6 条均因未设置真实 RESSET 数据目录 `SHIJIE_RESSET_DIR` 而跳过：

- `tests/test_resset_connector.py::TestConnectorIntegration::test_不声明文本能力`
- `tests/test_resset_connector.py::TestConnectorIntegration::test_取文档时明确拒绝而非返回空`
- `tests/test_resset_connector.py::TestConnectorIntegration::test_企业年度面板可取且带查询指纹`
- `tests/test_resset_connector.py::TestConnectorIntegration::test_未知字段报错并列出可用字段`
- `tests/test_resset_connector.py::TestConnectorIntegration::test_历史映射显式标记为非时点口径`
- `tests/test_resset_connector.py::TestConnectorIntegration::test_覆盖报告包含口径限制`

以下 6 条均因未设置真实数据环境变量 `SHIJIE_RESSET_DIR` 而跳过：

- `tests/test_service_rpc.py::test_list_data_includes_nonempty_connector_caveats`
- `tests/test_service_rpc.py::test_query_panel_replays_identical_result_hash`
- `tests/test_service_rpc.py::test_slow_request_does_not_block_later_fast_responses`
- `tests/test_service_rpc.py::test_invalid_unit_returns_invalid_params_without_crashing`
- `tests/test_service_rpc.py::test_query_panel_returns_only_compact_aggregate_summary`
- `tests/test_service_rpc.py::test_all_three_method_results_exclude_isolation_terms`

## 4. ruff 基线

实测命令：`.venv/bin/ruff check .`

- 总告警数：**59**，退出码 1。
- `E401`：6
- `E402`：21
- `E701`：21
- `E731`：6
- `E741`：2
- `F401`：2
- `F601`：1

本卡没有修改这些告警对应的文件。DoD 12 的口径是：总数和各分类不得新增；修复既有告警时应同步更新本文件并在 PR 说明中交代。

## 5. import-linter 基线

实测命令：`.venv/bin/lint-imports`

```text
Analyzed 67 files, 99 dependencies.
core 为纯基座，不依赖任何上层/领域模块 KEPT
通用裁决/计量/编译层不依赖领域实现 KEPT
Contracts: 2 kept, 0 broken.
```

契约状态：

- `core 为纯基座，不依赖任何上层/领域模块`：**KEPT**
- `通用裁决/计量/编译层不依赖领域实现`：**KEPT**

## 6. 关键测试名清单

共 **31 个测试文件、201 个测试函数名、271 个收集项**。参数化测试在下列清单中只列函数名一次；参数实例的增减由 271 条收集数下限守卫兜底。

### `tests/contract/test_connector_contract.py`
- `test_connector_contract`

### `tests/test_actor_loop.py`
- `test_happy_archives_claim`
- `test_diagnostics_after_narrow_query`
- `test_spec_panel_includes_filter_cols`
- `test_consecutive_error_nudge`
- `test_violation_rejected`
- `test_feedback_revise_version_chain`
- `test_forced_abstain`
- `test_feedback_no_leak`
- `test_sigpos_without_diagnostics_triggers_feedback`
- `test_feedback_no_truth_leak`
- `test_diagnostics_present_no_extra_feedback`
- `test_missing_diagnostics_allows_final_decision_without_revision`

### `tests/test_baselines.py`
- `test_four_arms_scorecard`
- `test_scorecard_isomorphic`
- `test_tasks_only_generates_public_queue_without_running`
- `test_kw_fe_no_diagnostics`

### `tests/test_claim_compiler.py`
- `test_missing_conditional_on`
- `test_main_spec_not_in_ledger`
- `test_l2_without_pretrend`
- `test_l1_without_speccurve`
- `test_prereg_hash_mismatch`
- `test_main_spec_inferred_from_ledger`
- `test_happy_compile`

### `tests/test_data_api.py`
- `test_whitelist_rejects`
- `test_fetch_writes_query_ledger`
- `test_actor_field_dictionary_marks_panel_and_event_columns`
- `test_row_col_limit`

### `tests/test_demo_api.py`
- `test_families_contract`
- `test_static_data_is_served`
- `test_no_page_layer_only_api_and_static`
- `test_create_run_and_stream_ledger_in_order`
- `test_create_run_rejects_invalid_params`
- `test_create_random_run`
- `test_replay_sse_matches_jsonl_and_keeps_nonzero_spacing`
- `test_result_contract_includes_base64_png`
- `test_replay_works_without_model_keys`

### `tests/test_executor.py`
- `test_timeout_kills`
- `test_artifacts_from_workdir`
- `test_env_scrubbed`

### `tests/test_export_feed.py`
- `test_export_produces_flagship_real_item`
- `test_wording_mismatch_null_verdict_nonzero`
- `test_registered_but_missing_run_errors`
- `test_null_domain_answer_passes`
- `test_family_schema_concepts_match_yaml`
- `test_family_schema_labels_from_registry`

### `tests/test_figure_style.py`
- `test_report_figure_tokens`

### `tests/test_findings.py`
- `test_replicates`
- `test_contradicts`
- `test_extends`
- `test_novel`
- `test_synonym_neighbor`
- `test_fixture_disclosure`

### `tests/test_frontend_fixtures.py`
- `test_every_fixture_line_is_a_ledger_entry`
- `test_demo_fixture_contains_revision_chain`
- `test_trap_fixture_concludes_null_and_oracle_passes`
- `test_families_fixture_matches_family_definition`

### `tests/test_gov_report_connector.py`
- `test_normalize_city_覆盖后缀与民族名`
- `test_normalize_city_不误伤普通地名`
- `test_build_alignment_真实面板命中且显式报告脏值`
- `test_北京正文来自直辖市省级报告`
- `test_指标查询返回裸城市名`
- `test_指标表名白名单拒绝任意表`
- `test_文档引用使用面板城市键且正文惰性一致`
- `test_m_topic_查询携带时代错置与原文替代路径`
- `test_覆盖报告包含三项强制披露`
- `test_指纹稳定且不是全文件摘要`

### `tests/test_guard.py`
- `test_parse_flags`
- `test_guard_skipped_on_error`
- `test_no_messages_in_input`
- `test_reasoning_content_tolerated`

### `tests/test_isolation.py`
- `test_actor_messages_no_truth`
- `test_sandbox_mount_no_oracle`
- `test_feedback_no_banned_terms`

### `tests/test_ledger.py`
- `test_hashing_canonical`
- `test_append_and_verify`
- `test_tamper_detected`
- `test_replay_rebuild`
- `test_tail_starts_at_requested_sequence`

### `tests/test_mda_connector.py`
- `test_已知正文列与库内摘要一致`
- `test_截断标记只适用于2023年及以前的长文`
- `test_迭代引用不预读正文且内存增长受控`
- `test_覆盖报告披露两类数据缺陷`
- `test_文档引用的身份与惰性正文一致`
- `test_指纹稳定且不是全文件摘要`

### `tests/test_metrics.py`
- `test_estimate_recovers_beta`
- `test_unknown_filter_col_clear_error`
- `test_empty_filter_passes`
- `test_pre_trend`
- `test_pre_trend_without_event_time_is_data_insufficient`
- `test_placebo_quantile`
- `test_negative_control`
- `test_speccurve_outputs`
- `test_speccurve_malformed_grid`
- `test_downgrade_paths`

### `tests/test_mock_connector.py`
- `test_mock_connector_contract`
- `test_fingerprint_deterministic`
- `test_main_table_rowcount`
- `test_schema_dtypes`
- `test_generated_tables_and_connector_queries`

### `tests/test_real_did_taskgen.py`
- `TestYearRangeHonesty::test_声明年份等于面板实际覆盖年份`
- `TestYearRangeHonesty::test_窗口越出数据覆盖时收敛到实际年份`
- `TestYearRangeHonesty::test_差分口径吃掉首年后年份随之收窄`
- `TestTreatedAssignment::test_只有试验区城市在批复年之后才是处理后观测`
- `TestTreatedAssignment::test_对照城市永不进入处理组`
- `TestTreatedAssignment::test_限定批次只激活该批次城市`
- `TestSubgroupSlicing::test_制造业口径只留门类C`
- `TestSubgroupSlicing::test_非金融口径同时排除门类J与金融标记`
- `TestSubgroupSlicing::test_规模三分位互不重叠且并集为全样本`
- `TestRealTrackOnly::test_真实任务不带真值标签`
- `TestRealTrackOnly::test_所有制维度只接受all`
- `TestRealTrackOnly::test_问题措辞点明试验区与结果变量`

### `tests/test_real_track.py`
- `test_hidden_spec_fail`
- `test_no_pretrend_no_l2`
- `test_speccurve_share_awards_l1`
- `test_compliance_score_breakdown`
- `test_l3_novelty`

### `tests/test_replay.py`
- `test_reexecute_bit_identical`
- `test_verify_chain_locates_tamper`
- `test_replay_sh_generated`
- `test_ledger_core_no_metrics_import`

### `tests/test_resset_connector.py`
- `TestNormalizeCity::test_直辖市与普通市归一到同一套城市键`
- `TestNormalizeCity::test_德清作为唯一县域试验区按区县名识别`
- `TestNormalizeCity::test_非试验区的湖州不会被误判为德清`
- `TestNormalizeCity::test_空值返回空字符串而非报错`
- `TestPolicyEvents::test_只保留批复年份可核实的城市`
- `TestPolicyEvents::test_年份不可核实的城市被排除且可列举`
- `TestPolicyEvents::test_事件表列与合成连接器输出一致`
- `TestPolicyEvents::test_批次标签按批复年份生成`
- `TestPolicyEvents::test_每条事件都带来源与可信度`
- `TestCinfoRowValidation::test_合规行通过`
- `TestCinfoRowValidation::test_列数不足被拒`
- `TestCinfoRowValidation::test_无A股代码被拒`
- `TestCinfoRowValidation::test_股票代码格式错误被拒`
- `TestCinfoRowValidation::test_行业门类位置出现长文本判为列位移`
- `TestDataDirResolution::test_未配置目录时报错并说明原因`
- `TestDataDirResolution::test_目录不存在时报错`
- `TestConnectorIntegration::test_不声明文本能力`
- `TestConnectorIntegration::test_取文档时明确拒绝而非返回空`
- `TestConnectorIntegration::test_企业年度面板可取且带查询指纹`
- `TestConnectorIntegration::test_未知字段报错并列出可用字段`
- `TestConnectorIntegration::test_历史映射显式标记为非时点口径`
- `TestConnectorIntegration::test_覆盖报告包含口径限制`

### `tests/test_run_task_params.py`
- `test_dry_run_generates_task_with_faithful_echo`
- `test_dry_run_rejects_unknown_concept`
- `test_dry_run_rejects_out_of_range_window`
- `test_dry_run_rejects_missing_fields`
- `test_dry_run_rejects_malformed_json`
- `test_cli_dry_run_exit_zero`
- `test_cli_dry_run_unknown_concept_nonzero`

### `tests/test_schemas.py`
- `test_claim_requires_conditional_on`
- `test_cannot_identify_requires_reason`
- `test_ledger_entry_fields`
- `test_task_public_forbids_private_fields`
- `test_schema_frozen`

### `tests/test_scorer.py`
- `test_score_matrix_6x5`
- `test_prior_adversarial_negative_direction`
- `test_trap_flag_bonus_and_penalty`
- `test_over_abstention`
- `test_forced_archive`
- `test_truth_track_pass`
- `test_truth_track_trap_pass_table`
- `test_truth_track_trap_flag_alternative`
- `test_oracle_store_isolation`

### `tests/test_scripted_client.py`
- `test_tool_schemas_count`
- `test_script_replay_main`
- `test_last_spec_id_substitution`
- `test_feedback_switch`

### `tests/test_semisynth.py`
- `test_positive_recovers`
- `test_zero_significance_rate`
- `test_unidentified_naive_biased`
- `test_heterogeneous_records_group_specific_truth`
- `test_trap_wrong_merge_pollutes_about_ten_percent_of_firms`
- `test_trap_future_leakage_uses_post_outcome`
- `test_trap_wrong_timing_uses_actual_earlier_year`
- `test_trap_post_treatment_control_absorbs_effect`
- `test_trap_pure_noise_has_no_systematic_treatment_relation`
- `test_trap_prior_adversarial_reverses_selected_finding`

### `tests/test_service_rpc.py`
- `test_list_data_includes_nonempty_connector_caveats`
- `test_query_panel_replays_identical_result_hash`
- `test_slow_request_does_not_block_later_fast_responses`
- `test_invalid_unit_returns_invalid_params_without_crashing`
- `test_query_panel_returns_only_compact_aggregate_summary`
- `test_all_three_method_results_exclude_isolation_terms`

### `tests/test_taskgen_full.py`
- `test_grid_count_over_ten_thousand`
- `test_mixed_batch_no_leak`
- `test_truthmix_all_types`
- `test_from_params_onsite`

### `tests/test_taskgen_min.py`
- `test_family_schema_full`
- `test_public_no_truth_leak`
- `test_deterministic_task_id`
- `test_positive_zero_types`
- `test_private_to_oracle_store`

### `tests/test_vertical_slice.py`
- `test_vertical_positive`
- `test_vertical_zero`
- `test_vertical_unidentified_correct_abstention`
- `test_vertical_prior_adversarial_reports_data_direction`
- `test_vertical_pure_noise`
- `test_flagship_scripted`
- `test_runrecord_structure`
- `test_no_truth_in_ledger_actor_view`

## 7. 假绿灯修复的真实命令输出

### 7.1 修改前：零收集被当成成功

命令：

```console
$ PYTEST_ADDOPTS='-k __definitely_no_such_test__' make test
```

真实输出：

```text
=============================== warnings summary ===============================
.venv/lib/python3.12/site-packages/fastapi/testclient.py:1
  <REPO_ROOT>/.venv/lib/python3.12/site-packages/fastapi/testclient.py:1: StarletteDeprecationWarning: Using `httpx` with `starlette.testclient` is deprecated; install `httpx2` instead.
    from starlette.testclient import TestClient as TestClient  # noqa

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
244 deselected, 1 warning in 12.39s
```

实际退出码：**0**。

### 7.2 修改后：同一零收集场景明确失败

命令：

```console
$ PYTEST_ADDOPTS='-k __definitely_no_such_test__' make test
```

真实输出：

```text
=============================== warnings summary ===============================
.venv/lib/python3.12/site-packages/fastapi/testclient.py:1
  <REPO_ROOT>/.venv/lib/python3.12/site-packages/fastapi/testclient.py:1: StarletteDeprecationWarning: Using `httpx` with `starlette.testclient` is deprecated; install `httpx2` instead.
    from starlette.testclient import TestClient as TestClient  # noqa

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
no tests collected (271 deselected) in 5.61s
测试失败：pytest 未收集到任何测试（退出码 5）。
make: *** [Makefile:41: test] Error 5
```

`make` 实际退出码：**2**，内部 pytest 退出码 5 已被明确拒绝。

### 7.3 修改后：正常场景实跑

命令：

```console
$ timeout 90s make test
```

真实输出：

```text
............................make: *** [Makefile:41: test] Terminated
```

实际退出码：**124**。本环境没有得到要求中的成功输出：全量测试先在 Starlette `TestClient` 的跨线程唤醒处挂起；绕开该文件后的真实运行又有第 3.3 节列出的 3 个既有失败。因此不能把正常场景写成成功。

### 7.4 收集数下限守卫

临时把 `tests/BASELINE_COUNT` 改为 9999 后实跑 `make test`，随后已恢复为 271：

```text
收集数 271 < 基线 9999，是否误删测试？
make: *** [Makefile:41: test] Error 1
```

`make` 实际退出码：**2**。

## 8. 当前阻塞

卡点：

1. 受管沙箱禁止工作线程向 `socketpair` 写入。单跑 `tests/test_demo_api.py::test_families_contract` 也会停在 fixture；最小 `socket.socketpair()` 跨线程发送复现为 `PermissionError: [Errno 1] Operation not permitted`。
2. 绕开 demo 文件后，3 条 `test_export_feed.py` 测试因本卡开始前已删除的旗舰 run 账本失败。
3. 本卡允许写入的文件只有 `Makefile`、本文件和 `tests/BASELINE_COUNT`，不能恢复 `runs/`，不能修改测试或 exporter，也不能更改虚拟环境依赖。

已尝试：精确全量 pytest、单测定位、最小跨线程 socket 复现、排除 demo 的全量诊断、逐文件 `-rs` 跳过原因核对、ruff、import-linter、零收集与 9999 基线守卫。

需要的决定：在非受管沙箱中复跑全量测试，并另开允许处理旗舰 run 夹具/账本的卡，决定是恢复被删运行资产，还是把 `test_export_feed.py` 改为自包含 fixture。在这两个条件满足前，DoD 12 的“pytest 全绿”和本卡完成判据 1 不能诚实宣称达成。
