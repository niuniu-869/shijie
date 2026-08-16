平台只读沙箱拒绝写入 `/tmp/rounds/round-1/review-1.md`。完整报告如下：

## 校准结果
校准集条目数：5
判为 A 的条目：无
校准结论：通过

## A 层（学术致命）
无

## B 层（审稿人会要你补）
### B1. 五条运行都预注册了 negative_control，但没有一条通过 run_diagnostics 正式完成
- 归属：run_diagnostics / prereg_diagnostics_audit 接口契约
- 判据：五份 `ledger.jsonl` 的 `prereg_diagnostics_audit`，s42 seq 56、s43 seq 45、s44 seq 43、s45 seq 34、s46 seq 47 均为 `status=mismatch`、`missing_diagnostics=[negative_control]`；对应调用均报“negative_control 至少需要一个负控结果变量”。
- 事实：五份 `claim.json` 的 `planned_diagnostics` 均非空；s42、s43、s44、s46 虽另行估计负控规格，p 分别为 0.565、0.565、0.938、0.137，但审计器不计为已执行；s45 没有负控规格。
- 后果：s42 不能按正式审计口径写“三项诊断均通过”；补齐后若负控失败，需进一步降档，若通过则维持当前 `conditional`。其余四条本来就是 `null`，补齐主要改变证据完整性。
- 最小修法：让 `run_diagnostics` 自动解析已注册的负控规格，或允许传入负控 `spec_id`；`finalize_claim` 只能引用审计器确认执行的诊断。

### B2. s42 已完成 t+1 检验并因城市趋势降档，但 verdict 将这段证据笼统记为 fail
- 归属：engine/skills/design-continuous-exposure/SKILL.md 与 verdict 诊断汇总
- 判据：我在同一快照上按该 skill 第 27–39 行独立复跑。四项共同样本 n=26,963、262 个城市簇，t+1 β=0.001678、SE=0.001044、p=0.10897；城市趋势样本 n=34,486、272 个城市簇，主效应 β=0.001563、p=0.14013，与 s42 ledger seq 32–39、49–50 一致。双向固定效应后数字、绿色、专精特新 X 分别保留原方差的 30.9%、57.0%、66.7%，不存在被固定效应近乎吸收的问题。
- 事实：s42 `claim.json` 第 60 行写明 t+1 不显著，第 42、65–81 行因城市趋势使系数缩小约 54%且 p=0.14，最终报 `conditional`；但 `verdict.json` 第 7–9 行仍把 `negative_control`、`placebo`、`pre_trend` 全写成 `fail`。Agent 确实遵守否决条件降了口径，没有继续报 `sig_pos`。
- 后果：若下游把 `pre_trend=fail` 当成 t+1 显著，会错误地将已经正确降档的结果判为 A；若理解为未运行，又会抹掉账本中的真实辅助检验。
- 最小修法：诊断汇总区分 `pass`、`fail`、`missing`、`not_applicable`，并单列连续暴露 skill 的前置项与趋势辅助证据。

### B3. s44、s45、s46 使用当期 net_assets_ps 与 revenue_ps，却没有证明它们先于处理
- 归属：engine/skills/design-panel-fe-ols/SKILL.md
- 判据：s44 `green_panel_fe_main.yaml`、s45 `spec_specinnov_main.yaml`、s46 `spec_si_roa_main.yaml` 第 3–5 行均把 `net_assets_ps`、`revenue_ps` 放入 controls；该 skill 第 77–78 行要求只有能说明先于处理时才可使用，否则 controls 应为空。
- 事实：X 是对齐到企业年度 t 的上一年政府报告，两个控制变量则是企业年度 t 的财务量；产物没有证明它们在政府报告之前测量。s43 的最终主规格 `controls=[]`，不在此问题内。
- 后果：当期规模和收入可能是处理后的变量，控制后可能产生过度控制或碰撞偏误；空 controls 重跑后若结果改变，当前 `null` 只能解释为“在当期财务量条件下为 null”；若不变，null 才更可信。
- 最小修法：三条主规格改为空 controls；只有存在明确的 t−1 财务列时，才将滞后控制作为补充规格。

## C 层（工程与品味）
无

## 计数
A: 0  B: 3  C: 0