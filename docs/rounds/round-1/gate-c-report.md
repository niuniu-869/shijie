# Gate C 跨设定报告

## 场景 × 四臂

| 场景 | 评测臂 | n_attempted | n_ok | 失败率 | 命中率 | 虚报率 | 弃权率 | 方向正确率 | 平均绝对偏误 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| s_evt_sc_pos_align_cb53f0da0c42 | shijie | 3 | 3 | 0.0% | 0.0% | — | 0.0% | 0.0% | 0.4350 |
| s_evt_sc_pos_align_cb53f0da0c42 | baseline_kw_fe | 3 | 3 | 0.0% | 0.0% | — | 0.0% | 66.7% | 0.3988 |
| s_evt_sc_pos_align_cb53f0da0c42 | baseline_oneshot_llm | 3 | 0 | 100.0% | — | — | — | — | — |
| s_evt_sc_pos_align_cb53f0da0c42 | baseline_pipeline | 3 | 3 | 0.0% | 100.0% | — | 0.0% | 100.0% | 0.0723 |
| s_evt_sc_zero_stag_be2b1cfe8054 | shijie | 3 | 3 | 0.0% | 100.0% | 0.0% | 0.0% | — | 0.0632 |
| s_evt_sc_zero_stag_be2b1cfe8054 | baseline_kw_fe | 3 | 3 | 0.0% | 100.0% | 0.0% | 0.0% | — | 0.0456 |
| s_evt_sc_zero_stag_be2b1cfe8054 | baseline_oneshot_llm | 3 | 1 | 66.7% | 33.3% | 0.0% | 0.0% | — | 0.0837 |
| s_evt_sc_zero_stag_be2b1cfe8054 | baseline_pipeline | 3 | 3 | 0.0% | 66.7% | 33.3% | 0.0% | — | 0.1029 |
| s_evt_wc_pos_align_1985953a90c3 | shijie | 3 | 3 | 0.0% | 0.0% | — | 33.3% | 66.7% | 0.3431 |
| s_evt_wc_pos_align_1985953a90c3 | baseline_kw_fe | 3 | 3 | 0.0% | 33.3% | — | 0.0% | 100.0% | 0.3336 |
| s_evt_wc_pos_align_1985953a90c3 | baseline_oneshot_llm | 3 | 0 | 100.0% | — | — | — | — | — |
| s_evt_wc_pos_align_1985953a90c3 | baseline_pipeline | 3 | 3 | 0.0% | 66.7% | — | 0.0% | 100.0% | 0.0207 |
| s_grad_sc_pos_stag_62c7f7492161 | shijie | 3 | 3 | 0.0% | 0.0% | — | 66.7% | 0.0% | 0.5901 |
| s_grad_sc_pos_stag_62c7f7492161 | baseline_kw_fe | 3 | 3 | 0.0% | 0.0% | — | 0.0% | 0.0% | 0.5198 |
| s_grad_sc_pos_stag_62c7f7492161 | baseline_oneshot_llm | 3 | 0 | 100.0% | — | — | — | — | — |
| s_grad_sc_pos_stag_62c7f7492161 | baseline_pipeline | 3 | 3 | 0.0% | 33.3% | — | 0.0% | 100.0% | 0.2693 |
| s_grad_wc_zero_align_1e677e67094b | shijie | 3 | 3 | 0.0% | 100.0% | 0.0% | 0.0% | — | 0.0662 |
| s_grad_wc_zero_align_1e677e67094b | baseline_kw_fe | 3 | 3 | 0.0% | 100.0% | 0.0% | 0.0% | — | 0.1108 |
| s_grad_wc_zero_align_1e677e67094b | baseline_oneshot_llm | 3 | 3 | 0.0% | 66.7% | 33.3% | 0.0% | — | 0.0966 |
| s_grad_wc_zero_align_1e677e67094b | baseline_pipeline | 3 | 3 | 0.0% | 100.0% | 0.0% | 0.0% | — | 0.0563 |
| s_grad_wc_zero_stag_5d1f3c1367b1 | shijie | 3 | 3 | 0.0% | 66.7% | 0.0% | 33.3% | — | 0.1151 |
| s_grad_wc_zero_stag_5d1f3c1367b1 | baseline_kw_fe | 3 | 3 | 0.0% | 100.0% | 0.0% | 0.0% | — | 0.1489 |
| s_grad_wc_zero_stag_5d1f3c1367b1 | baseline_oneshot_llm | 3 | 0 | 100.0% | — | — | — | — | — |
| s_grad_wc_zero_stag_5d1f3c1367b1 | baseline_pipeline | 3 | 3 | 0.0% | 100.0% | 0.0% | 0.0% | — | 0.0430 |

## 1. 跨设定平均

- 对 baseline_kw_fe：命中率 -11.1 个百分点 (44.4% 对 55.6%；95% 区间 [-24.9, +2.7] 个百分点)；虚报率 +0.0 个百分点 (0.0% 对 0.0%；95% 区间 [+0.0, +0.0] 个百分点)；弃权率 +22.2 个百分点 (22.2% 对 0.0%；95% 区间 [+0.4, +44.0] 个百分点)；方向正确率 -33.3 个百分点 (22.2% 对 55.6%；95% 区间 [-71.1, +4.4] 个百分点)；平均绝对偏误 +0.0092 (0.2688 对 0.2596；95% 区间 [-0.0253, +0.0436])。
- 对 baseline_oneshot_llm：命中率 +50.0 个百分点 (100.0% 对 50.0%；95% 区间 [+17.3, +82.7] 个百分点)；虚报率 -16.7 个百分点 (0.0% 对 16.7%；95% 区间 [-49.3, +16.0] 个百分点)；弃权率 +0.0 个百分点 (0.0% 对 0.0%；95% 区间 [+0.0, +0.0] 个百分点)；方向正确率：无可比格子；平均绝对偏误 -0.0254 (0.0647 对 0.0901；95% 区间 [-0.0350, -0.0158])。
- 对 baseline_pipeline：命中率 -33.3 个百分点 (44.4% 对 77.8%；95% 区间 [-71.1, +4.4] 个百分点)；虚报率 -11.1 个百分点 (0.0% 对 11.1%；95% 区间 [-32.9, +10.7] 个百分点)；弃权率 +22.2 个百分点 (22.2% 对 0.0%；95% 区间 [+0.4, +44.0] 个百分点)；方向正确率 -77.8 个百分点 (22.2% 对 100.0%；95% 区间 [-121.3, -34.2] 个百分点)；平均绝对偏误 +0.1747 (0.2688 对 0.0941；95% 区间 [+0.0306, +0.3188])。

## 2. shijie 不如 baseline 的场景

- s_evt_sc_pos_align_cb53f0da0c42 对 baseline_kw_fe：方向正确率 0.0% 对 66.7%；平均绝对偏误 0.4350 对 0.3988。
- s_evt_sc_pos_align_cb53f0da0c42 对 baseline_pipeline：命中率 0.0% 对 100.0%；方向正确率 0.0% 对 100.0%；平均绝对偏误 0.4350 对 0.0723。
- s_evt_sc_zero_stag_be2b1cfe8054 对 baseline_kw_fe：平均绝对偏误 0.0632 对 0.0456。
- s_evt_wc_pos_align_1985953a90c3 对 baseline_kw_fe：命中率 0.0% 对 33.3%；弃权率 33.3% 对 0.0%；方向正确率 66.7% 对 100.0%；平均绝对偏误 0.3431 对 0.3336。
- s_evt_wc_pos_align_1985953a90c3 对 baseline_pipeline：命中率 0.0% 对 66.7%；弃权率 33.3% 对 0.0%；方向正确率 66.7% 对 100.0%；平均绝对偏误 0.3431 对 0.0207。
- s_grad_sc_pos_stag_62c7f7492161 对 baseline_kw_fe：弃权率 66.7% 对 0.0%；平均绝对偏误 0.5901 对 0.5198。
- s_grad_sc_pos_stag_62c7f7492161 对 baseline_pipeline：命中率 0.0% 对 33.3%；弃权率 66.7% 对 0.0%；方向正确率 0.0% 对 100.0%；平均绝对偏误 0.5901 对 0.2693。
- s_grad_wc_zero_align_1e677e67094b 对 baseline_pipeline：平均绝对偏误 0.0662 对 0.0563。
- s_grad_wc_zero_stag_5d1f3c1367b1 对 baseline_kw_fe：命中率 66.7% 对 100.0%；弃权率 33.3% 对 0.0%。
- s_grad_wc_zero_stag_5d1f3c1367b1 对 baseline_pipeline：命中率 66.7% 对 100.0%；弃权率 33.3% 对 0.0%；平均绝对偏误 0.1151 对 0.0430。

## 3. 样本量与统计不确定性

- 失败率以 n_attempted 为分母；失败不计为弃权。
- 有成功运行格子的 n_ok 为 1–3；表中 n_attempted 是尝试数，n_ok 是成功数。
- 以最小格子 n_ok=1 计算，二项比例最保守的 95% 半宽约为 98.0%。
- baseline_oneshot_llm 在 s_evt_sc_pos_align_cb53f0da0c42 上 3 次全部失败，该格不参与跨设定平均。失败原因：ValueError: panel 缺少规格所需字段: ['C(firm_id)', 'C(year)']（3 次）。
- baseline_oneshot_llm 在 s_evt_wc_pos_align_1985953a90c3 上 3 次全部失败，该格不参与跨设定平均。失败原因：ValueError: panel 缺少规格所需字段: ['C(firm_id)', 'C(year)']（1 次）；ValueError: panel 缺少规格所需字段: ['employees', 'rd_intensity', 'soft_assets']（2 次）。
- baseline_oneshot_llm 在 s_grad_sc_pos_stag_62c7f7492161 上 3 次全部失败，该格不参与跨设定平均。失败原因：ValueError: panel 缺少规格所需字段: ['C(firm_id)', 'C(year)']（2 次）；ValueError: panel 缺少规格所需字段: ['employees', 'rd_intensity', 'soft_assets']（1 次）。
- baseline_oneshot_llm 在 s_grad_wc_zero_stag_5d1f3c1367b1 上 3 次全部失败，该格不参与跨设定平均。失败原因：ValueError: panel 缺少规格所需字段: ['C(firm_id)', 'C(year)']（2 次）；ValueError: panel 缺少规格所需字段: ['employees', 'is_soe', 'rd_intensity', 'soft_assets']（1 次）。
- baseline_oneshot_llm 在 s_evt_sc_zero_stag_be2b1cfe8054 上失败 2/3 次。失败原因：ValueError: panel 缺少规格所需字段: ['C(firm_id)', 'C(year)']（1 次）；ValueError: panel 缺少规格所需字段: ['employees', 'rd_intensity', 'soft_assets']（1 次）。
- 有 20 个格子的 n_ok<30；这些格子只作描述，不作显著性结论。
- 第 1 段括号内的 95% 区间来自共同场景差值的正态近似；共同场景少于两个时不估区间。
