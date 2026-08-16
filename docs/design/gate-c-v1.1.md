# Gate C v1.1：跨设定参照系

## 判据为什么改

旧判据只问“在同一种面板生成方式上是否强于 baseline”。增加同构任务只能缩小同一设定里的抽样误差，不能说明方法换一种数据形态后是否仍然工作。

v1.1 改为两部分同时交付：

1. 对六个不同设定作等权平均，逐项比较 `shijie` 与三条 baseline。
2. 单独列出 `shijie` 落后的场景和指标。落后不是失败；不披露才是失败。若四臂在所有场景都没有拉开差异，报告必须提示这很可疑。

## 四条轴

| 轴 | 档位 1 | 档位 2 | 构造口径 |
|---|---|---|---|
| 冲击 | 可命名冲击 | 连续暴露 | 前者保持二值组×期处理；后者使用分阶段增长的连续强度 |
| 混淆 | 弱 | 强 | 同一城市因子同时进入处理分配和结果，载荷使用锁定常数 |
| 效应 | 正效应 | 零效应 | 目标系数分别为 `0.40` 与 `0.00` |
| 处理时点 | 整齐 | 交错 | 首次处理年分别为共同年份与三个队列年份 |

场景参数只保存在外部私有目录的 `scenario_private/<task_id>.yaml`。公开的 `task_public.yaml` 仍只含普通题面参数，不含场景标签、混淆强度或首次处理年。

## 最小场景集合

没有展开 16 个全因子格子。六个场景已经让每条轴的每一档出现三次，任一场景故障都不会让整档失去对照。

| `scenario_id` | 冲击 | 混淆 | 效应 | 时点 |
|---|---|---|---|---|
| `s_evt_wc_pos_align_1985953a90c3` | 可命名冲击 | 弱 | 正效应 | 整齐 |
| `s_evt_sc_zero_stag_be2b1cfe8054` | 可命名冲击 | 强 | 零效应 | 交错 |
| `s_grad_wc_zero_align_1e677e67094b` | 连续暴露 | 弱 | 零效应 | 整齐 |
| `s_grad_sc_pos_stag_62c7f7492161` | 连续暴露 | 强 | 正效应 | 交错 |
| `s_evt_sc_pos_align_cb53f0da0c42` | 可命名冲击 | 强 | 正效应 | 整齐 |
| `s_grad_wc_zero_stag_5d1f3c1367b1` | 连续暴露 | 弱 | 零效应 | 交错 |

覆盖计数：冲击 `3/3`，混淆 `3/3`，效应 `3/3`，处理时点 `3/3`。

`scenario_id` 由全部场景参数的规范化 JSON 计算 SHA-256，并保留 12 位摘要。同参数得到同一 ID；任一轴、目标系数或噪声参数变化都会改变 ID。

## 混淆常数校准

锁定值：

- 弱混淆：`0.05`
- 强混淆：`0.30`

两个值不是手填阈值。校准在零效应、二值冲击、整齐时点下进行；朴素双向固定效应 OLS 不纳入共同因子。处理分配和结果同时使用该因子，随后比较遗漏它时的 p 值。

复跑命令：

```bash
env -u DEEPSEEK_API_KEY .venv/bin/python scripts/calibrate_dgp.py --mode confounding --panel "data/mock_v1" --n-tasks 20 --seed 7
```

2026-08-10 的锁定输出：弱档中位 p 值 `0.466015`、5% 阈值命中率 `0.0%`、平均偏误 `0.001271`；强档中位 p 值 `0.0181454`、5% 阈值命中率 `75.0%`、平均偏误 `0.071959`。前者推不动零效应，后者能推过 5% 阈值。

这两个常数属于校准值。后续卡不得修改；若需重校准，必须另开任务并保留旧值和替代关系。

## 四臂与产物

四臂固定为：

- `shijie`
- `baseline_kw_fe`
- `baseline_oneshot_llm`
- `baseline_pipeline`

三条 baseline 没有因新场景改逻辑。`scripts/run_batch.py --scenario-set gate-c-v1.1` 只切换任务队列；`--n` 在该模式下表示每个场景的重复数。每个运行额外生成 `gate_c_rows.jsonl`，供报告器读取，不改变既有 `scorecard.yaml` schema。

`engine/scripts/gate_c_report.py` 输出：场景×四臂五项指标表、跨设定平均差、落后场景清单，以及每格 n 和差值区间。n 小于 30 的格子只作描述，不写强结论。

## 失败怎么记

单条任务抛异常时，批次不再中断。该次尝试会以 `status="error"` 落盘，记录任务 ID、场景 ID、评测臂、异常类型和异常消息前 200 字；`gate_c_rows.jsonl` 同时写入 `error=true`、`hit=false`、`abstained=false`。批次继续执行其余任务，结束时打印 `n_error`；只要 `n_error>0`，命令退出码就非零，避免把带故障的批次误认成干净完成。

失败与弃权是两类结果。弃权表示 Agent 完成了研究流程并判断现有证据不足；失败表示该次运行没有完成。失败不能计入弃权率，也不能用“谨慎”解释。

报告表同时给出 `n_attempted`、`n_ok` 和失败率，其中失败率固定为 `error / n_attempted`。某格有尝试但 `n_ok=0` 时，报告在第 3 段点名“该格全部失败，不参与跨设定平均”，并列出异常类型和消息。某一臂在全部场景都没有成功运行时，报告标题后立即显示醒目警告：`<臂> 本次没有任何成功运行，四臂对照实际只有 N 臂`，不再把整臂消失写成普通的“无可比格子”。

## 编排者一条命令

以下命令会运行真实四臂并生成报告；它会调用付费模型，只能由编排者执行：

```bash
RUN_ROOT="<DATA_MOUNT>/shijie_gate_c/gate-c-v1.1-$(date -u +%Y%m%dT%H%M%SZ)"; for ARM in shijie baseline_kw_fe baseline_oneshot_llm baseline_pipeline; do .venv/bin/python scripts/run_batch.py --arm "$ARM" --n 10 --seed 7 --model deepseek --scenario-set gate-c-v1.1 --output-root "$RUN_ROOT"; done; .venv/bin/python engine/scripts/gate_c_report.py --runs-root "$RUN_ROOT/runs" --output "$RUN_ROOT/gate-c-v1.1.md"
```

报告的核心判读不是“四个设定全赢”，而是跨设定平均差以及第二段如实列出的弱项。真实四臂结果由编排者运行，本卡只用 `scripted` fixture 验证执行路径。
