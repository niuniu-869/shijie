# 批次账：pipeline-batch-2-pro

批次状态从 `batch.jsonl` 读取；归档、五值、caveats、prereg_ok 与成本均从对应 `runs/` 账本重算。

| 指标 | 数值 |
|---|---:|
| 运行数 | 40 |
| 正常归档数 | 40 |
| 失败数 | 0 |
| 失败率 | 0.00% |
| 弃权数 | 3 |
| 弃权率 | 7.50% |
| 平均 caveats | 7.65 |
| prereg_ok 通过数 | 19 |
| 成本 | 未采集 |

## 五值分布

| 五值 | 数量 |
|---|---:|
| sig_pos | 0 |
| sig_neg | 0 |
| null | 32 |
| conditional | 5 |
| cannot_identify | 3 |

## 批次选取多样性与排除

| 指标 | 数值 |
|---|---:|
| 不同概念数 | 4 |
| 不同 y 数 | 10 |
| 不同样本域数 | 2 |
| 被历史批次排除条数 | 23 |

### 概念分布

| 概念 | 条数 |
|---|---:|
| gov_digital_economy | 11 |
| gov_green_transition | 14 |
| gov_specialized_innovation | 9 |
| industry_demand_shock | 6 |

### y 分布

| y | 条数 |
|---|---:|
| asset_growth | 5 |
| inventory_turnover | 2 |
| leverage | 5 |
| mda_digital_economy_says | 5 |
| mda_green_transition_says | 4 |
| mda_specialized_innovation_says | 5 |
| operating_cash_flow_growth | 2 |
| revenue_cash_content | 2 |
| roa | 5 |
| roe | 5 |

### 样本域分布

| 样本域 | 条数 |
|---|---:|
| all | 21 |
| non_financial | 19 |

## 批次层面多重性

> **结论以最保守口径为准；分组口径只用于看多重性来自哪个方向。**

| 口径 | 性质 | 校正前 p<0.05 条数 | 校正后存活条数 | 无主假说 p |
|---|---|---:|---:|---:|
| 全批次族 | **保守口径** | 6 | 0 | 4 |
| 按 (x, 样本域) 分组 | 方向诊断 | 6 | 3 | 4 |
| 按 (y, 样本域) 分组 | 方向诊断 | 6 | 3 | 4 |

### 保守口径明细

| 指标 | 数值 |
|---|---:|
| 校正前 p<0.05 条数 | 6 |
| 校正后存活条数 | 0 |
| 无主假说 p | 4 |
| 队列 x 与账本 x_concept 不一致 | 0 |

### 按 (x, 样本域) 家族

| x | 样本域 | 家族内 run 数 |
|---|---|---:|
| gov_digital_economy_count | non_financial | 3 |
| gov_digital_economy_per_10k | all | 3 |
| gov_digital_economy_per_10k | non_financial | 4 |
| gov_green_transition_count | all | 2 |
| gov_green_transition_count | non_financial | 2 |
| gov_green_transition_per_10k | all | 2 |
| gov_green_transition_per_10k | non_financial | 3 |
| gov_green_transition_says | all | 3 |
| gov_green_transition_says | non_financial | 2 |
| gov_specialized_innovation_count | all | 3 |
| gov_specialized_innovation_count | non_financial | 1 |
| gov_specialized_innovation_per_10k | all | 4 |
| gov_specialized_innovation_per_10k | non_financial | 1 |
| industry_demand_shock | all | 2 |
| industry_demand_shock | non_financial | 1 |

### 按 (y, 样本域) 家族

| y | 样本域 | 家族内 run 数 |
|---|---|---:|
| asset_growth | all | 4 |
| asset_growth | non_financial | 1 |
| inventory_turnover | all | 1 |
| leverage | all | 3 |
| leverage | non_financial | 2 |
| mda_digital_economy_says | all | 3 |
| mda_digital_economy_says | non_financial | 2 |
| mda_green_transition_says | all | 3 |
| mda_green_transition_says | non_financial | 1 |
| mda_specialized_innovation_says | non_financial | 5 |
| operating_cash_flow_growth | all | 1 |
| revenue_cash_content | non_financial | 1 |
| roa | all | 2 |
| roa | non_financial | 2 |
| roe | all | 2 |
| roe | non_financial | 3 |

> **本批有 6 条在单 run 口径下显著，经全批次族保守校正后不再显著。**

| 队列行 | task_key | x | 样本域 | y | 原始 p | 按 x BH p | 按 x 存活 | 按 y BH p | 按 y 存活 | 全批次 BH p | 全批次存活 | x 核对 |
|---:|---|---|---|---|---:|---:|---|---:|---|---:|---|---|
| 14 | t_9f06f89a7f60b9a4 | gov_specialized_innovation_per_10k | all | roe | 0.107477 | 0.1433 | 否 | 0.1075 | 否 | 0.3224 | 否 | 一致 |
| 15 | t_8537b310f4d6e9d1 | gov_specialized_innovation_count | all | roe | 0.038305 | 0.1149 | 否 | 0.0766 | 否 | 0.2694 | 否 | 一致 |
| 16 | t_2f7cf538556d0968 | gov_green_transition_says | all | roa | 0.937544 | 0.9375 | 否 | 0.9375 | 否 | 0.9643 | 否 | 一致 |
| 17 | t_ef84b605165f165f | gov_digital_economy_per_10k | all | roa | 无主假说 p | 无主假说 p | 无主假说 p | 无主假说 p | 无主假说 p | 无主假说 p | 无主假说 p | 一致 |
| 18 | t_fcd7f7328d9d833a | gov_digital_economy_count | non_financial | roe | 0.042614 | 0.0639 | 否 | 0.0674 | 否 | 0.2694 | 否 | 一致 |
| 19 | t_4352f00e8e702d51 | gov_specialized_innovation_per_10k | non_financial | roe | 0.130522 | 0.1305 | 否 | 0.1305 | 否 | 0.3614 | 否 | 一致 |
| 20 | t_a85734bf92bafed4 | gov_specialized_innovation_count | non_financial | roe | 0.044905 | 0.0449 | 是 | 0.0674 | 否 | 0.2694 | 否 | 一致 |
| 21 | t_5d85edfe5a8adf6c | gov_green_transition_says | non_financial | roa | 0.991958 | 0.9920 | 否 | 0.9920 | 否 | 0.9920 | 否 | 一致 |
| 22 | t_a23c5230d68cec7a | gov_digital_economy_per_10k | non_financial | roa | 0.404160 | 0.4969 | 否 | 0.8083 | 否 | 0.6928 | 否 | 一致 |
| 24 | t_d8a44bb76163ddad | gov_specialized_innovation_per_10k | all | roa | 0.055613 | 0.1433 | 否 | 0.1112 | 否 | 0.2860 | 否 | 一致 |
| 29 | t_ebedd7287e350be5 | gov_green_transition_per_10k | all | asset_growth | 0.665805 | 0.6658 | 否 | 0.7912 | 否 | 0.8265 | 否 | 一致 |
| 30 | t_37f3858e489aa2cd | gov_green_transition_count | all | asset_growth | 0.791190 | 0.7912 | 否 | 0.7912 | 否 | 0.8901 | 否 | 一致 |
| 31 | t_e65c874d7409aebe | gov_green_transition_says | all | asset_growth | 0.570459 | 0.8557 | 否 | 0.7912 | 否 | 0.7341 | 否 | 一致 |
| 32 | t_7590590910eaeedf | gov_digital_economy_per_10k | all | asset_growth | 0.369768 | 0.5338 | 否 | 0.7912 | 否 | 0.6656 | 否 | 一致 |
| 33 | t_7e71314627e38f11 | gov_green_transition_per_10k | non_financial | asset_growth | 0.699200 | 0.6992 | 否 | 0.6992 | 否 | 0.8390 | 否 | 一致 |
| 43 | t_3a4fad505245f0f0 | gov_green_transition_per_10k | all | leverage | 0.434597 | 0.6658 | 否 | 0.5477 | 否 | 0.7112 | 否 | 一致 |
| 44 | t_af8af40becdfa7b1 | gov_green_transition_per_10k | non_financial | leverage | 0.494759 | 0.6992 | 否 | 0.5710 | 否 | 0.7341 | 否 | 一致 |
| 45 | t_95cf4d755e47a4ac | gov_green_transition_count | all | leverage | 0.547703 | 0.7912 | 否 | 0.5477 | 否 | 0.7341 | 否 | 一致 |
| 46 | t_38866e360413e294 | gov_green_transition_count | non_financial | leverage | 0.570968 | 0.5710 | 否 | 0.5710 | 否 | 0.7341 | 否 | 一致 |
| 47 | t_7dad759da7f81bae | gov_green_transition_says | all | leverage | 0.278883 | 0.8366 | 否 | 0.5477 | 否 | 0.5949 | 否 | 一致 |
| 85 | t_2851f9476782d32a | gov_green_transition_per_10k | non_financial | mda_specialized_innovation_says | 0.090160 | 0.2705 | 否 | 0.1776 | 否 | 0.3224 | 否 | 一致 |
| 86 | t_0a03cd4ee42bc94e | gov_green_transition_count | non_financial | mda_specialized_innovation_says | 0.101324 | 0.2026 | 否 | 0.1776 | 否 | 0.3224 | 否 | 一致 |
| 87 | t_66dbfb5fbc1dec47 | gov_green_transition_says | non_financial | mda_specialized_innovation_says | 0.298539 | 0.5971 | 否 | 0.2985 | 否 | 0.5949 | 否 | 一致 |
| 88 | t_905c21f72bf02e24 | gov_digital_economy_per_10k | non_financial | mda_specialized_innovation_says | 0.161015 | 0.3220 | 否 | 0.2013 | 否 | 0.4140 | 否 | 一致 |
| 90 | t_dc1f40be8a7da181 | gov_digital_economy_count | non_financial | mda_specialized_innovation_says | 0.106586 | 0.1066 | 否 | 0.1776 | 否 | 0.3224 | 否 | 一致 |
| 111 | t_909aa42cb33d530d | gov_digital_economy_per_10k | all | mda_digital_economy_says | 0.011041 | 0.0331 | 是 | 0.0331 | 是 | 0.1768 | 否 | 一致 |
| 113 | t_2c2f8e61fb66d4ea | gov_specialized_innovation_per_10k | all | mda_digital_economy_says | 0.906649 | 0.9066 | 否 | 0.9066 | 否 | 0.9600 | 否 | 一致 |
| 115 | t_63229e0e1e582a6c | gov_digital_economy_per_10k | non_financial | mda_digital_economy_says | 0.014736 | 0.0589 | 否 | 0.0147 | 是 | 0.1768 | 否 | 一致 |
| 116 | t_5c829268688b9715 | gov_specialized_innovation_count | all | mda_digital_economy_says | 0.738250 | 0.7382 | 否 | 0.9066 | 否 | 0.8573 | 否 | 一致 |
| 117 | t_b20995ddca532279 | gov_digital_economy_count | non_financial | mda_digital_economy_says | 0.008642 | 0.0259 | 是 | 0.0147 | 是 | 0.1768 | 否 | 一致 |
| 125 | t_e848f559efe1c233 | gov_digital_economy_per_10k | all | mda_green_transition_says | 0.533809 | 0.5338 | 否 | 0.5338 | 否 | 0.7341 | 否 | 一致 |
| 127 | t_019a37b16d56a01c | gov_specialized_innovation_per_10k | all | mda_green_transition_says | 0.105041 | 0.1433 | 否 | 0.3151 | 否 | 0.3224 | 否 | 一致 |
| 128 | t_73b49d8ccee7102e | gov_specialized_innovation_count | all | mda_green_transition_says | 0.313959 | 0.4709 | 否 | 0.4709 | 否 | 0.5949 | 否 | 一致 |
| 130 | t_ad6a7ff77255199a | gov_digital_economy_per_10k | non_financial | mda_green_transition_says | 0.496922 | 0.4969 | 否 | 0.4969 | 否 | 0.7341 | 否 | 一致 |
| 190 | t_45bfbb9d62778f3d | industry_demand_shock | all | revenue_cash_content | 无主假说 p | 无主假说 p | 无主假说 p | 无主假说 p | 无主假说 p | 无主假说 p | 无主假说 p | 一致 |
| 191 | t_e8a58743c81241fa | industry_demand_shock | non_financial | revenue_cash_content | 0.182046 | 0.1820 | 否 | 0.1820 | 否 | 0.4369 | 否 | 一致 |
| 192 | t_139c0724c16a0539 | industry_demand_shock | all | inventory_turnover | 0.825563 | 0.8256 | 否 | 0.8256 | 否 | 0.9006 | 否 | 一致 |
| 193 | t_9bcf87ee73c0072f | industry_demand_shock | non_financial | inventory_turnover | 无主假说 p | 无主假说 p | 无主假说 p | 无主假说 p | 无主假说 p | 无主假说 p | 无主假说 p | 一致 |
| 194 | t_2c2c6f753c892535 | industry_demand_shock | all | operating_cash_flow_growth | 0.305690 | 0.6114 | 否 | 0.3057 | 否 | 0.5949 | 否 | 一致 |
| 195 | t_f14305fa6e4ffefe | industry_demand_shock | non_financial | operating_cash_flow_growth | 无主假说 p | 无主假说 p | 无主假说 p | 无主假说 p | 无主假说 p | 无主假说 p | 无主假说 p | 一致 |

## 运行明细

| 队列行 | task_key | 状态 | run_id / 错误 | 五值 |
|---:|---|---|---|---|
| 14 | t_9f06f89a7f60b9a4 | success | run_20260812T163710781006Z_s42_df84e8cc | null |
| 15 | t_8537b310f4d6e9d1 | success | run_20260812T163710780612Z_s42_929cab55 | conditional |
| 16 | t_2f7cf538556d0968 | success | run_20260812T164124826678Z_s42_16dd97bd | null |
| 17 | t_ef84b605165f165f | success | run_20260812T164421740799Z_s42_6be126d6 | cannot_identify |
| 18 | t_fcd7f7328d9d833a | success | run_20260812T164544721829Z_s42_8bd2f94c | conditional |
| 19 | t_4352f00e8e702d51 | success | run_20260812T164944674083Z_s42_5864882f | null |
| 20 | t_a85734bf92bafed4 | success | run_20260812T170323348413Z_s42_3bb343f7 | conditional |
| 21 | t_5d85edfe5a8adf6c | success | run_20260812T171007940668Z_s42_6eff123f | null |
| 22 | t_a23c5230d68cec7a | success | run_20260812T171358079230Z_s42_1cd4e80e | null |
| 24 | t_d8a44bb76163ddad | success | run_20260812T172241424453Z_s42_36f29515 | null |
| 29 | t_ebedd7287e350be5 | success | run_20260812T172328421643Z_s42_74ac4d7d | null |
| 30 | t_37f3858e489aa2cd | success | run_20260812T173436119422Z_s42_f1847acb | null |
| 31 | t_e65c874d7409aebe | success | run_20260812T173944114745Z_s42_68994059 | null |
| 32 | t_7590590910eaeedf | success | run_20260812T174308124356Z_s42_56bcccf2 | null |
| 33 | t_7e71314627e38f11 | success | run_20260812T174900369441Z_s42_557e22dd | null |
| 43 | t_3a4fad505245f0f0 | success | run_20260812T181539417135Z_s42_2eb823c7 | null |
| 44 | t_af8af40becdfa7b1 | success | run_20260812T181558822828Z_s42_27e8001a | null |
| 45 | t_95cf4d755e47a4ac | success | run_20260812T182547292267Z_s42_ded206f9 | null |
| 46 | t_38866e360413e294 | success | run_20260812T182646790943Z_s42_99fe0c91 | null |
| 47 | t_7dad759da7f81bae | success | run_20260812T182959924692Z_s42_2ecd4754 | null |
| 85 | t_2851f9476782d32a | success | run_20260812T183909163983Z_s42_e9c68353 | null |
| 86 | t_0a03cd4ee42bc94e | success | run_20260812T184754768765Z_s42_37ca5871 | null |
| 87 | t_66dbfb5fbc1dec47 | success | run_20260812T185218942522Z_s42_23fe3d6e | null |
| 88 | t_905c21f72bf02e24 | success | run_20260812T185602464422Z_s42_b26484ef | cannot_identify |
| 90 | t_dc1f40be8a7da181 | success | run_20260812T190229727292Z_s42_cb08ce4f | null |
| 111 | t_909aa42cb33d530d | success | run_20260812T190840675067Z_s42_a2672f8c | conditional |
| 113 | t_2c2f8e61fb66d4ea | success | run_20260812T191041055782Z_s42_1380111c | null |
| 115 | t_63229e0e1e582a6c | success | run_20260812T192545218263Z_s42_5e2d8b9c | cannot_identify |
| 116 | t_5c829268688b9715 | success | run_20260812T193518905345Z_s42_b51d67ae | null |
| 117 | t_b20995ddca532279 | success | run_20260812T193604872011Z_s42_82f14df8 | conditional |
| 125 | t_e848f559efe1c233 | success | run_20260812T194109046194Z_s42_3ecd2e4f | null |
| 127 | t_019a37b16d56a01c | success | run_20260812T194727423404Z_s42_7748f83c | null |
| 128 | t_73b49d8ccee7102e | success | run_20260812T194952155530Z_s42_201b71cb | null |
| 130 | t_ad6a7ff77255199a | success | run_20260812T195743301603Z_s42_3f59327b | null |
| 190 | t_45bfbb9d62778f3d | success | run_20260812T173730025925Z_s42_ab94fc01 | null |
| 191 | t_e8a58743c81241fa | success | run_20260812T175410984842Z_s42_657119d0 | null |
| 192 | t_139c0724c16a0539 | success | run_20260812T175615609765Z_s42_39bc0cf3 | null |
| 193 | t_9bcf87ee73c0072f | success | run_20260812T180127011348Z_s42_184d94dc | null |
| 194 | t_2c2c6f753c892535 | success | run_20260812T183109757664Z_s42_52d743aa | null |
| 195 | t_f14305fa6e4ffefe | success | run_20260812T183338320540Z_s42_99691e44 | null |
