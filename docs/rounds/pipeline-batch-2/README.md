# 批次账：pipeline-batch-2

批次状态从 `batch.jsonl` 读取；归档、五值、caveats、prereg_ok 与成本均从对应 `runs/` 账本重算。

| 指标 | 数值 |
|---|---:|
| 运行数 | 40 |
| 正常归档数 | 40 |
| 失败数 | 0 |
| 失败率 | 0.00% |
| 弃权数 | 4 |
| 弃权率 | 10.00% |
| 平均 caveats | 7.65 |
| prereg_ok 通过数 | 33 |
| 成本 | 未采集 |

## 五值分布

| 五值 | 数量 |
|---|---:|
| sig_pos | 1 |
| sig_neg | 0 |
| null | 32 |
| conditional | 3 |
| cannot_identify | 4 |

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
| 全批次族 | **保守口径** | 5 | 0 | 4 |
| 按 (x, 样本域) 分组 | 方向诊断 | 5 | 2 | 4 |
| 按 (y, 样本域) 分组 | 方向诊断 | 5 | 3 | 4 |

### 保守口径明细

| 指标 | 数值 |
|---|---:|
| 校正前 p<0.05 条数 | 5 |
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
| gov_specialized_innovation_count | all | 2 |
| gov_specialized_innovation_per_10k | all | 4 |
| gov_specialized_innovation_per_10k | non_financial | 1 |
| industry_demand_shock | all | 2 |
| industry_demand_shock | non_financial | 3 |

### 按 (y, 样本域) 家族

| y | 样本域 | 家族内 run 数 |
|---|---|---:|
| asset_growth | all | 3 |
| asset_growth | non_financial | 1 |
| inventory_turnover | all | 1 |
| inventory_turnover | non_financial | 1 |
| leverage | all | 3 |
| leverage | non_financial | 2 |
| mda_digital_economy_says | all | 2 |
| mda_digital_economy_says | non_financial | 2 |
| mda_green_transition_says | all | 3 |
| mda_green_transition_says | non_financial | 1 |
| mda_specialized_innovation_says | non_financial | 5 |
| operating_cash_flow_growth | all | 1 |
| operating_cash_flow_growth | non_financial | 1 |
| revenue_cash_content | non_financial | 1 |
| roa | all | 3 |
| roa | non_financial | 2 |
| roe | all | 2 |
| roe | non_financial | 2 |

> **本批有 5 条在单 run 口径下显著，经全批次族保守校正后不再显著。**

| 队列行 | task_key | x | 样本域 | y | 原始 p | 按 x BH p | 按 x 存活 | 按 y BH p | 按 y 存活 | 全批次 BH p | 全批次存活 | x 核对 |
|---:|---|---|---|---|---:|---:|---|---:|---|---:|---|---|
| 14 | t_9f06f89a7f60b9a4 | gov_specialized_innovation_per_10k | all | roe | 0.107476 | 0.1433 | 否 | 0.1075 | 否 | 0.3517 | 否 | 一致 |
| 15 | t_8537b310f4d6e9d1 | gov_specialized_innovation_count | all | roe | 0.038305 | 0.0766 | 否 | 0.0766 | 否 | 0.3068 | 否 | 一致 |
| 16 | t_2f7cf538556d0968 | gov_green_transition_says | all | roa | 0.937545 | 0.9375 | 否 | 0.9375 | 否 | 0.9643 | 否 | 一致 |
| 17 | t_ef84b605165f165f | gov_digital_economy_per_10k | all | roa | 0.417591 | 0.5338 | 否 | 0.6264 | 否 | 0.7112 | 否 | 一致 |
| 18 | t_fcd7f7328d9d833a | gov_digital_economy_count | non_financial | roe | 0.042614 | 0.0639 | 否 | 0.0852 | 否 | 0.3068 | 否 | 一致 |
| 19 | t_4352f00e8e702d51 | gov_specialized_innovation_per_10k | non_financial | roe | 0.130522 | 0.1305 | 否 | 0.1305 | 否 | 0.3916 | 否 | 一致 |
| 20 | t_a85734bf92bafed4 | gov_specialized_innovation_count | non_financial | roe | 无主假说 p | 无主假说 p | 无主假说 p | 无主假说 p | 无主假说 p | 无主假说 p | 无主假说 p | 一致 |
| 21 | t_5d85edfe5a8adf6c | gov_green_transition_says | non_financial | roa | 0.991958 | 0.9920 | 否 | 0.9920 | 否 | 0.9920 | 否 | 一致 |
| 22 | t_a23c5230d68cec7a | gov_digital_economy_per_10k | non_financial | roa | 0.404160 | 0.4969 | 否 | 0.8083 | 否 | 0.7112 | 否 | 一致 |
| 24 | t_d8a44bb76163ddad | gov_specialized_innovation_per_10k | all | roa | 0.055612 | 0.1433 | 否 | 0.1668 | 否 | 0.3337 | 否 | 一致 |
| 29 | t_ebedd7287e350be5 | gov_green_transition_per_10k | all | asset_growth | 0.665805 | 0.6658 | 否 | 0.7912 | 否 | 0.8265 | 否 | 一致 |
| 30 | t_37f3858e489aa2cd | gov_green_transition_count | all | asset_growth | 0.791190 | 0.7912 | 否 | 0.7912 | 否 | 0.9188 | 否 | 一致 |
| 31 | t_e65c874d7409aebe | gov_green_transition_says | all | asset_growth | 0.570459 | 0.8557 | 否 | 0.7912 | 否 | 0.7341 | 否 | 一致 |
| 32 | t_7590590910eaeedf | gov_digital_economy_per_10k | all | asset_growth | 无主假说 p | 无主假说 p | 无主假说 p | 无主假说 p | 无主假说 p | 无主假说 p | 无主假说 p | 一致 |
| 33 | t_7e71314627e38f11 | gov_green_transition_per_10k | non_financial | asset_growth | 0.699200 | 0.6992 | 否 | 0.6992 | 否 | 0.8390 | 否 | 一致 |
| 43 | t_3a4fad505245f0f0 | gov_green_transition_per_10k | all | leverage | 0.434597 | 0.6658 | 否 | 0.5477 | 否 | 0.7112 | 否 | 一致 |
| 44 | t_af8af40becdfa7b1 | gov_green_transition_per_10k | non_financial | leverage | 0.494759 | 0.6992 | 否 | 0.5710 | 否 | 0.7341 | 否 | 一致 |
| 45 | t_95cf4d755e47a4ac | gov_green_transition_count | all | leverage | 0.547703 | 0.7912 | 否 | 0.5477 | 否 | 0.7341 | 否 | 一致 |
| 46 | t_38866e360413e294 | gov_green_transition_count | non_financial | leverage | 0.570968 | 0.5710 | 否 | 0.5710 | 否 | 0.7341 | 否 | 一致 |
| 47 | t_7dad759da7f81bae | gov_green_transition_says | all | leverage | 0.432965 | 0.8557 | 否 | 0.5477 | 否 | 0.7112 | 否 | 一致 |
| 85 | t_2851f9476782d32a | gov_green_transition_per_10k | non_financial | mda_specialized_innovation_says | 0.090160 | 0.2705 | 否 | 0.1776 | 否 | 0.3517 | 否 | 一致 |
| 86 | t_0a03cd4ee42bc94e | gov_green_transition_count | non_financial | mda_specialized_innovation_says | 0.101325 | 0.2026 | 否 | 0.1776 | 否 | 0.3517 | 否 | 一致 |
| 87 | t_66dbfb5fbc1dec47 | gov_green_transition_says | non_financial | mda_specialized_innovation_says | 0.298539 | 0.5971 | 否 | 0.2985 | 否 | 0.6649 | 否 | 一致 |
| 88 | t_905c21f72bf02e24 | gov_digital_economy_per_10k | non_financial | mda_specialized_innovation_says | 0.161015 | 0.3220 | 否 | 0.2013 | 否 | 0.4459 | 否 | 一致 |
| 90 | t_dc1f40be8a7da181 | gov_digital_economy_count | non_financial | mda_specialized_innovation_says | 0.106586 | 0.1066 | 否 | 0.1776 | 否 | 0.3517 | 否 | 一致 |
| 111 | t_909aa42cb33d530d | gov_digital_economy_per_10k | all | mda_digital_economy_says | 0.011041 | 0.0331 | 是 | 0.0221 | 是 | 0.1768 | 否 | 一致 |
| 113 | t_2c2f8e61fb66d4ea | gov_specialized_innovation_per_10k | all | mda_digital_economy_says | 0.906649 | 0.9066 | 否 | 0.9066 | 否 | 0.9600 | 否 | 一致 |
| 115 | t_63229e0e1e582a6c | gov_digital_economy_per_10k | non_financial | mda_digital_economy_says | 0.014737 | 0.0589 | 否 | 0.0147 | 是 | 0.1768 | 否 | 一致 |
| 116 | t_5c829268688b9715 | gov_specialized_innovation_count | all | mda_digital_economy_says | 无主假说 p | 无主假说 p | 无主假说 p | 无主假说 p | 无主假说 p | 无主假说 p | 无主假说 p | 一致 |
| 117 | t_b20995ddca532279 | gov_digital_economy_count | non_financial | mda_digital_economy_says | 0.008642 | 0.0259 | 是 | 0.0147 | 是 | 0.1768 | 否 | 一致 |
| 125 | t_e848f559efe1c233 | gov_digital_economy_per_10k | all | mda_green_transition_says | 0.533809 | 0.5338 | 否 | 0.5338 | 否 | 0.7341 | 否 | 一致 |
| 127 | t_019a37b16d56a01c | gov_specialized_innovation_per_10k | all | mda_green_transition_says | 0.105041 | 0.1433 | 否 | 0.3151 | 否 | 0.3517 | 否 | 一致 |
| 128 | t_73b49d8ccee7102e | gov_specialized_innovation_count | all | mda_green_transition_says | 0.313959 | 0.3140 | 否 | 0.4709 | 否 | 0.6649 | 否 | 一致 |
| 130 | t_ad6a7ff77255199a | gov_digital_economy_per_10k | non_financial | mda_green_transition_says | 0.496922 | 0.4969 | 否 | 0.4969 | 否 | 0.7341 | 否 | 一致 |
| 190 | t_45bfbb9d62778f3d | industry_demand_shock | all | revenue_cash_content | 无主假说 p | 无主假说 p | 无主假说 p | 无主假说 p | 无主假说 p | 无主假说 p | 无主假说 p | 一致 |
| 191 | t_e8a58743c81241fa | industry_demand_shock | non_financial | revenue_cash_content | 0.177620 | 0.5329 | 否 | 0.1776 | 否 | 0.4567 | 否 | 一致 |
| 192 | t_139c0724c16a0539 | industry_demand_shock | all | inventory_turnover | 0.825563 | 0.8256 | 否 | 0.8256 | 否 | 0.9288 | 否 | 一致 |
| 193 | t_9bcf87ee73c0072f | industry_demand_shock | non_financial | inventory_turnover | 0.882399 | 0.8824 | 否 | 0.8824 | 否 | 0.9600 | 否 | 一致 |
| 194 | t_2c2c6f753c892535 | industry_demand_shock | all | operating_cash_flow_growth | 0.305690 | 0.6114 | 否 | 0.3057 | 否 | 0.6649 | 否 | 一致 |
| 195 | t_f14305fa6e4ffefe | industry_demand_shock | non_financial | operating_cash_flow_growth | 0.386565 | 0.5798 | 否 | 0.3866 | 否 | 0.7112 | 否 | 一致 |

## 运行明细

| 队列行 | task_key | 状态 | run_id / 错误 | 五值 |
|---:|---|---|---|---|
| 14 | t_9f06f89a7f60b9a4 | success | run_20260812T142934240910Z_s42_421de964 | null |
| 15 | t_8537b310f4d6e9d1 | success | run_20260812T142934239031Z_s42_0111b82e | conditional |
| 16 | t_2f7cf538556d0968 | success | run_20260812T143147744406Z_s42_1628d0a6 | null |
| 17 | t_ef84b605165f165f | success | run_20260812T143212531078Z_s42_a2b9c516 | null |
| 18 | t_fcd7f7328d9d833a | success | run_20260812T143347779901Z_s42_0638a605 | null |
| 19 | t_4352f00e8e702d51 | success | run_20260812T143513852224Z_s42_02518ddd | null |
| 20 | t_a85734bf92bafed4 | success | run_20260812T143630911261Z_s42_79cbc720 | cannot_identify |
| 21 | t_5d85edfe5a8adf6c | success | run_20260812T143730354650Z_s42_ca7a387b | null |
| 22 | t_a23c5230d68cec7a | success | run_20260812T143854543602Z_s42_b93b7ae2 | null |
| 24 | t_d8a44bb76163ddad | success | run_20260812T144046169232Z_s42_da0f7890 | null |
| 29 | t_ebedd7287e350be5 | success | run_20260812T144326510827Z_s42_a0a24b30 | null |
| 30 | t_37f3858e489aa2cd | success | run_20260812T144548365087Z_s42_9ca0c587 | null |
| 31 | t_e65c874d7409aebe | success | run_20260812T144837870994Z_s42_c1ffa820 | null |
| 32 | t_7590590910eaeedf | success | run_20260812T145030802452Z_s42_d26709de | cannot_identify |
| 33 | t_7e71314627e38f11 | success | run_20260812T145258339411Z_s42_359b7de8 | null |
| 43 | t_3a4fad505245f0f0 | success | run_20260812T145827665555Z_s42_e88ae5f9 | null |
| 44 | t_af8af40becdfa7b1 | success | run_20260812T145937808279Z_s42_078e4c3a | null |
| 45 | t_95cf4d755e47a4ac | success | run_20260812T150100281485Z_s42_8329a773 | null |
| 46 | t_38866e360413e294 | success | run_20260812T150159233221Z_s42_06471c65 | null |
| 47 | t_7dad759da7f81bae | success | run_20260812T150459262728Z_s42_3d703825 | null |
| 85 | t_2851f9476782d32a | success | run_20260812T150759822975Z_s42_bc3b4837 | null |
| 86 | t_0a03cd4ee42bc94e | success | run_20260812T150858562867Z_s42_c965747c | null |
| 87 | t_66dbfb5fbc1dec47 | success | run_20260812T150959607642Z_s42_61dc160d | null |
| 88 | t_905c21f72bf02e24 | success | run_20260812T151114498350Z_s42_4b71082b | null |
| 90 | t_dc1f40be8a7da181 | success | run_20260812T151146122148Z_s42_56118fcb | null |
| 111 | t_909aa42cb33d530d | success | run_20260812T151402166932Z_s42_dc93bcc6 | sig_pos |
| 113 | t_2c2f8e61fb66d4ea | success | run_20260812T151440580353Z_s42_80d6c2fe | null |
| 115 | t_63229e0e1e582a6c | success | run_20260812T151700855617Z_s42_be5bd94c | conditional |
| 116 | t_5c829268688b9715 | success | run_20260812T151840021879Z_s42_67ade763 | cannot_identify |
| 117 | t_b20995ddca532279 | success | run_20260812T151954333693Z_s42_bfd1eec2 | conditional |
| 125 | t_e848f559efe1c233 | success | run_20260812T152242613360Z_s42_4cc9bea3 | null |
| 127 | t_019a37b16d56a01c | success | run_20260812T152330746133Z_s42_bb7bd235 | null |
| 128 | t_73b49d8ccee7102e | success | run_20260812T152548199192Z_s42_165bc17e | null |
| 130 | t_ad6a7ff77255199a | success | run_20260812T152857774481Z_s42_7b084d70 | null |
| 190 | t_45bfbb9d62778f3d | success | run_20260812T144754658112Z_s42_38466c66 | cannot_identify |
| 191 | t_e8a58743c81241fa | success | run_20260812T145552826743Z_s42_bf335fc9 | null |
| 192 | t_139c0724c16a0539 | success | run_20260812T145615823611Z_s42_06f5bf80 | null |
| 193 | t_9bcf87ee73c0072f | success | run_20260812T145756354105Z_s42_954d268b | null |
| 194 | t_2c2c6f753c892535 | success | run_20260812T150553471683Z_s42_406349a2 | null |
| 195 | t_f14305fa6e4ffefe | success | run_20260812T150609347192Z_s42_450339eb | null |
