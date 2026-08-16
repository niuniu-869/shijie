# 批次账：pipeline-batch-0b

批次状态从 `batch.jsonl` 读取；归档、五值、caveats、prereg_ok 与成本均从对应 `runs/` 账本重算。

| 指标 | 数值 |
|---|---:|
| 运行数 | 10 |
| 正常归档数 | 10 |
| 失败数 | 0 |
| 失败率 | 0.00% |
| 弃权数 | 0 |
| 弃权率 | 0.00% |
| 平均 caveats | 8.80 |
| prereg_ok 通过数 | 2 |
| 成本 | 未采集 |

## 五值分布

| 五值 | 数量 |
|---|---:|
| sig_pos | 0 |
| sig_neg | 0 |
| null | 7 |
| conditional | 3 |
| cannot_identify | 0 |

## 运行明细

| 队列行 | task_key | 状态 | run_id / 错误 | 五值 |
|---:|---|---|---|---|
| 1 | t_0f078be262e96ae5 | success | run_20260812T065841091854Z_s42_77dbf44b | null |
| 2 | t_25104f31372bb82a | success | run_20260811T195049048867Z_s42_e9c2cf39 | null |
| 3 | t_33f23e3ee90f9b23 | success | run_20260811T195049044663Z_s42_6fccd884 | null |
| 4 | t_463becee61263222 | success | run_20260811T195050257415Z_s42_a6849f51 | null |
| 5 | t_6acdf48e87be7531 | success | run_20260812T065841092687Z_s42_aac8a737 | conditional |
| 6 | t_8f1dfee93146c638 | success | run_20260812T070006141467Z_s42_6110002c | conditional |
| 7 | t_96ecdf9e9582c6f3 | success | run_20260812T070234537651Z_s42_4e5a202f | conditional |
| 8 | t_e0e83fe1554dd8de | success | run_20260812T070516335321Z_s42_1a03c229 | null |
| 9 | t_fbc6fa69c001b2ae | success | run_20260812T070607362901Z_s42_9daa8dd7 | null |
| 10 | t_002093dd555e3dfb | success | run_20260812T070623079020Z_s42_c09b00ef | null |
