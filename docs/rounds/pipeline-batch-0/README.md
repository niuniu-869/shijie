# 批次账：pipeline-batch-0

批次状态从 `batch.jsonl` 读取；归档、五值、caveats、prereg_ok 与成本均从对应 `runs/` 账本重算。

| 指标 | 数值 |
|---|---:|
| 运行数 | 10 |
| 正常归档数 | 10 |
| 失败数 | 0 |
| 失败率 | 0.00% |
| 弃权数 | 10 |
| 弃权率 | 100.00% |
| 平均 caveats | 1.00 |
| prereg_ok 通过数 | 0 |
| 成本 | 未采集 |

## 五值分布

| 五值 | 数量 |
|---|---:|
| sig_pos | 0 |
| sig_neg | 0 |
| null | 0 |
| conditional | 0 |
| cannot_identify | 10 |

## 运行明细

| 队列行 | task_key | 状态 | run_id / 错误 | 五值 |
|---:|---|---|---|---|
| 1 | t_480e7bfe82ad878d | success | run_20260811T185129944581Z_s42_48b38e01 | cannot_identify |
| 2 | t_4920d906728c2c4c | success | run_20260811T185129892683Z_s42_e49119ac | cannot_identify |
| 3 | t_657de0e0b8262132 | success | run_20260811T185130336500Z_s42_a894e4fb | cannot_identify |
| 4 | t_a465a56af35d9885 | success | run_20260811T185130613635Z_s42_9342a5fd | cannot_identify |
| 5 | t_cc60da53963e1266 | success | run_20260811T185130663319Z_s42_0ef7a0ac | cannot_identify |
| 6 | t_d92131eda228124e | success | run_20260811T185420771735Z_s42_915a3651 | cannot_identify |
| 7 | t_dddc78ac13865a99 | success | run_20260811T185706375095Z_s42_30a71417 | cannot_identify |
| 8 | t_eb2e80ead2ed5355 | success | run_20260811T185929905600Z_s42_5b071b77 | cannot_identify |
| 9 | t_f45bdfcfdb7e1da2 | success | run_20260811T191916177709Z_s42_b5317177 | cannot_identify |
| 10 | t_0d4d949c49bffaeb | success | run_20260811T190851326144Z_s42_e6c0b0c1 | cannot_identify |
