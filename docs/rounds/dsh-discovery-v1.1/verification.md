# dsh-discovery-v1.1 验收记录

日期：2026-08-14

## 结论

`dsh-discovery-v1.1` 已在当前 linked 数据口径上由真实 dsh 自主形成并晋级 5 条唯一发现。
每条运行均满足：IdeaCard 先于 X-Y 联合结果、显式唯一主规格、主系数 `p < 0.05`、
方向符合 IdeaCard、95% CI 有效且不跨 0、样本与城市聚类口径合规、预结果边界完整。

运行时 registry：`runs/findings/real_findings.jsonl`

## 五条发现

| run_id | X | Y | beta | 95% CI | p | n |
|---|---|---|---:|---|---:|---:|
| `run_20260814T133350980711Z_s103_182d107c` | `gov_rnd_innovation_per_10k` | `asset_growth` | 0.004992 | [0.001058, 0.008925] | 0.013055 | 55,886 |
| `run_20260814T134714424743Z_s104_7c51c750` | `gov_rnd_innovation_per_10k` | `leverage` | -0.003295 | [-0.004718, -0.001873] | 0.00000759 | 59,464 |
| `run_20260814T140218940072Z_s106_fbbfd4ab` | `gov_digital_technology_per_10k` | `net_assets_ps` | 0.020731 | [0.004845, 0.036617] | 0.010720 | 59,462 |
| `run_20260814T141059005856Z_s109_17fad0aa` | `gov_green_transition_count` | `mda_green_transition_per_10k` | 0.005451 | [0.000761, 0.010141] | 0.022897 | 38,605 |
| `run_20260814T142305434142Z_s111_a4470a11` | `gov_digital_technology_count` | `mda_digital_technology_count` | 0.053475 | [0.005660, 0.101290] | 0.028523 | 34,061 |

## 独立机械核验

- registry 唯一发现数：5；去重键 `(x, y, population, sample_filter)` 两两不同。
- 5/5 个 `promotion.json` 的七项检查全部为 `true`。
- 5/5 条账本哈希链有效。
- 5/5 条 IdeaCard 的 `created_without_joint_xy_access=true`。
- 5/5 条运行在 PROPOSE 前无 foreign tool，且未完成包含冻结 X 与 Y 的联合查询。
- 5/5 个 claim 恰有一个 `role=main` 规格，且与 IdeaCard 的 X/Y 一致。
- 5/5 个 dsh session 的两次 `request/header` 均暴露恰好 16 个工具。

## 解释边界

这 5 条是按用户指定的“主回归晋级门”产生的观察性面板发现，不等于独立因果复现。
固定效应、城市聚类和预结果边界已通过，但共同趋势、构念效度、跨样本复证和多批次多重性
仍属于后续研究升级，而不是本轮晋级硬门。
