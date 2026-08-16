# 批次账：pipeline-batch-1

批次状态从 `batch.jsonl` 读取；归档、五值、caveats、prereg_ok 与成本均从对应 `runs/` 账本重算。

| 指标 | 数值 |
|---|---:|
| 运行数 | 20 |
| 正常归档数 | 20 |
| 失败数 | 0 |
| 失败率 | 0.00% |
| 弃权数 | 2 |
| 弃权率 | 10.00% |
| 平均 caveats | 8.50 |
| prereg_ok 通过数 | 7 |
| 成本 | 未采集 |

## 五值分布

| 五值 | 数量 |
|---|---:|
| sig_pos | 0 |
| sig_neg | 0 |
| null | 15 |
| conditional | 3 |
| cannot_identify | 2 |

## 批次层面多重性

> **结论以最保守口径为准；分组口径只用于看多重性来自哪个方向。**

| 口径 | 性质 | 校正前 p<0.05 条数 | 校正后存活条数 | 无主假说 p |
|---|---|---:|---:|---:|
| 全批次族 | **保守口径** | 4 | 0 | 1 |
| 按 (x, 样本域) 分组 | 方向诊断 | 4 | 4 | 1 |
| 按 (y, 样本域) 分组 | 方向诊断 | 4 | 1 | 1 |

### 保守口径明细

| 指标 | 数值 |
|---|---:|
| 校正前 p<0.05 条数 | 4 |
| 校正后存活条数 | 0 |
| 无主假说 p | 1 |
| 队列 x 与账本 x_concept 不一致 | 3 |

### 按 (x, 样本域) 家族

| x | 样本域 | 家族内 run 数 |
|---|---|---:|
| gov_digital_economy_count | all | 1 |
| gov_digital_economy_per_10k | all | 3 |
| gov_digital_economy_per_10k | non_financial | 1 |
| gov_digital_economy_says | non_financial | 1 |
| gov_green_transition_count | all | 2 |
| gov_green_transition_count | non_financial | 2 |
| gov_green_transition_per_10k | all | 2 |
| gov_green_transition_per_10k | non_financial | 2 |
| gov_green_transition_says | all | 1 |
| gov_green_transition_says | non_financial | 1 |
| gov_specialized_innovation_says | all | 2 |
| gov_specialized_innovation_says | non_financial | 1 |

### 按 (y, 样本域) 家族

| y | 样本域 | 家族内 run 数 |
|---|---|---:|
| roa | all | 4 |
| roa | non_financial | 3 |
| roe | all | 7 |
| roe | non_financial | 5 |

> **本批有 4 条在单 run 口径下显著，经全批次族保守校正后不再显著。**

| 队列行 | task_key | x | 样本域 | y | 原始 p | 按 x BH p | 按 x 存活 | 按 y BH p | 按 y 存活 | 全批次 BH p | 全批次存活 | x 核对 |
|---:|---|---|---|---|---:|---:|---|---:|---|---:|---|---|
| 1 | t_5dd8a4b9c8f65a55 | gov_digital_economy_per_10k | all | roe | 0.176437 | 0.2647 | 否 | 0.3088 | 否 | 0.5587 | 否 | 不一致：队列=gov_digital_economy_says；账本=gov_digital_economy_per_10k |
| 2 | t_9a88dd363abdbd3e | gov_digital_economy_says | non_financial | roe | 0.375588 | 0.3756 | 否 | 0.9270 | 否 | 0.7381 | 否 | 一致 |
| 3 | t_f30042132076ba11 | gov_digital_economy_per_10k | all | roa | 0.417591 | 0.4176 | 否 | 0.5960 | 否 | 0.7381 | 否 | 不一致：队列=gov_digital_economy_says；账本=gov_digital_economy_per_10k |
| 4 | t_84baebdb5120b154 | gov_digital_economy_per_10k | non_financial | roa | 0.404160 | 0.4042 | 否 | 0.6150 | 否 | 0.7381 | 否 | 不一致：队列=gov_digital_economy_says；账本=gov_digital_economy_per_10k |
| 5 | t_898a36fe9881567c | gov_green_transition_per_10k | all | roe | 0.972161 | 0.9722 | 否 | 0.9722 | 否 | 0.9801 | 否 | 一致 |
| 6 | t_db6e5ec436d95001 | gov_green_transition_count | all | roe | 0.568256 | 0.5683 | 否 | 0.6630 | 否 | 0.7712 | 否 | 一致 |
| 7 | t_9fa20359ae43bd87 | gov_green_transition_per_10k | non_financial | roe | 0.980123 | 0.9801 | 否 | 0.9801 | 否 | 0.9801 | 否 | 一致 |
| 8 | t_3950bfeaa5ecf497 | gov_green_transition_count | non_financial | roe | 0.556194 | 0.5562 | 否 | 0.9270 | 否 | 0.7712 | 否 | 一致 |
| 9 | t_976af31417d9c213 | gov_specialized_innovation_says | all | roe | 0.015721 | 0.0157 | 是 | 0.1100 | 否 | 0.1067 | 否 | 一致 |
| 10 | t_d52e6610c89d197e | gov_green_transition_per_10k | all | roa | 0.867663 | 0.9722 | 否 | 0.8677 | 否 | 0.9697 | 否 | 一致 |
| 11 | t_401fba5d87e18e27 | gov_green_transition_count | all | roa | 0.447008 | 0.5683 | 否 | 0.5960 | 否 | 0.7381 | 否 | 一致 |
| 12 | t_ad1d075ebabf0d18 | gov_specialized_innovation_says | non_financial | roe | 0.016843 | 0.0168 | 是 | 0.0842 | 否 | 0.1067 | 否 | 一致 |
| 13 | t_567ff867bba9fee6 | gov_green_transition_per_10k | non_financial | roa | 0.827179 | 0.9801 | 否 | 0.8272 | 否 | 0.9697 | 否 | 一致 |
| 14 | t_12a81dff2a42635c | gov_digital_economy_per_10k | all | roe | 0.176437 | 0.2647 | 否 | 0.3088 | 否 | 0.5587 | 否 | 一致 |
| 15 | t_9fdc92610741e85d | gov_green_transition_says | all | roe | 0.466140 | 0.4661 | 否 | 0.6526 | 否 | 0.7381 | 否 | 一致 |
| 16 | t_3944f6098186f61e | gov_green_transition_count | non_financial | roa | 0.410003 | 0.5562 | 否 | 0.6150 | 否 | 0.7381 | 否 | 一致 |
| 17 | t_65305bd15505b946 | gov_specialized_innovation_says | all | roa | 0.009133 | 0.0157 | 是 | 0.0365 | 是 | 0.1067 | 否 | 一致 |
| 18 | t_575ab9fa8fba5a6e | gov_digital_economy_per_10k | non_financial | roe | 无主假说 p | 无主假说 p | 无主假说 p | 无主假说 p | 无主假说 p | 无主假说 p | 无主假说 p | 一致 |
| 19 | t_36d6f677aca5ac05 | gov_green_transition_says | non_financial | roe | 0.752363 | 0.7524 | 否 | 0.9405 | 否 | 0.9530 | 否 | 一致 |
| 20 | t_96ecdf9e9582c6f3 | gov_digital_economy_count | all | roe | 0.045874 | 0.0459 | 是 | 0.1606 | 否 | 0.2179 | 否 | 一致 |

## 运行明细

| 队列行 | task_key | 状态 | run_id / 错误 | 五值 |
|---:|---|---|---|---|
| 1 | t_5dd8a4b9c8f65a55 | success | run_20260812T091111193996Z_s42_42a4a2e1 | null |
| 2 | t_9a88dd363abdbd3e | success | run_20260812T091111169155Z_s42_3e3d597e | null |
| 3 | t_f30042132076ba11 | success | run_20260812T091246328377Z_s42_578dae52 | null |
| 4 | t_84baebdb5120b154 | success | run_20260812T091345187997Z_s42_29419902 | null |
| 5 | t_898a36fe9881567c | success | run_20260812T091751135458Z_s42_1cd9c004 | null |
| 6 | t_db6e5ec436d95001 | success | run_20260812T092034655926Z_s42_d435445f | null |
| 7 | t_9fa20359ae43bd87 | success | run_20260812T092211116263Z_s42_8e52ea29 | null |
| 8 | t_3950bfeaa5ecf497 | success | run_20260812T092302491778Z_s42_1c5de4c1 | null |
| 9 | t_976af31417d9c213 | success | run_20260812T092447289862Z_s42_1667271b | conditional |
| 10 | t_d52e6610c89d197e | success | run_20260812T092527000373Z_s42_244dc680 | null |
| 11 | t_401fba5d87e18e27 | success | run_20260812T092810952517Z_s42_fea3f026 | null |
| 12 | t_ad1d075ebabf0d18 | success | run_20260812T092901093187Z_s42_c5d9dbd9 | conditional |
| 13 | t_567ff867bba9fee6 | success | run_20260812T093130467942Z_s42_4b1a61ad | null |
| 14 | t_12a81dff2a42635c | success | run_20260812T093158253597Z_s42_974df793 | null |
| 15 | t_9fdc92610741e85d | success | run_20260812T093348671026Z_s42_77f05d1a | null |
| 16 | t_3944f6098186f61e | success | run_20260812T093514355424Z_s42_fe6924b7 | null |
| 17 | t_65305bd15505b946 | success | run_20260812T093612616048Z_s42_d3e85d31 | conditional |
| 18 | t_575ab9fa8fba5a6e | success | run_20260812T093735368750Z_s42_746c6825 | cannot_identify |
| 19 | t_36d6f677aca5ac05 | success | run_20260812T094345799890Z_s42_cb7fca45 | null |
| 20 | t_96ecdf9e9582c6f3 | success | run_20260812T094512549518Z_s42_4e5a202f | cannot_identify |
