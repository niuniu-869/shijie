平台将 `/tmp` 挂载为只读，`mkdir` 与 `apply_patch` 均被拒绝，无法写入指定文件。完整报告如下：

## 校准结果
校准集条目数：5
判为 A 的条目：无
校准结论：通过

## A 层（学术致命）
无

## B 层（审稿人会要你补）
### B1. 三条企业话语运行绕过了连续暴露的前置项与城市趋势闸门，s42 只能收紧为趋势敏感的探索性相关
- 归属：engine/skills/design-panel-fe-ols/SKILL.md
- 判据：五份 `ledger.jsonl` 的 seq 3 都只加载 `design-panel-fe-ols`；检索 s42/s44/s45 的全部 `run_python` 代码，没有 `shift(-1)` 或城市线性趋势。我用 `.venv/bin/python` 和同一快照按 `design-continuous-exposure/SKILL.md` 第 28-40 行复跑 s42：主规格精确复现 β=0.003362、p=0.000864；四项共同样本 n=30,982、267 个城市簇，t+1 项 β=0.000955、p=0.309，同一回归当期项 β=0.001867、p=0.047；加入城市线性趋势后 β=0.001563、p=0.140，绝对值缩小 53.5%。
- 事实：本轮 t+1 项在当前非金融、2010-2022 样本中不显著，优于上一轮全样本结果，但这是我复跑得到的，不是 Agent 自己执行。变异本身充足：274 城，94.8% 企业有至少两个 X 取值，双向去均值后 X 标准差仍为原始值的 63.2%。
- 后果：这不推翻 s42 已明确写出的“非因果、条件相关”边界，故不升为 A；但会把“存在显著正相关”收紧为“基准规格显著、加入城市趋势后不显著的探索性相关”。s44、s45 原为 null，补检验不会把它们变成正向发现。
- 最小修法：在 `engine/skills/design-panel-fe-ols/SKILL.md` 增加一句“X 为 `gov_*_per_10k` 且 Y 为同族 `mda_*_says` 时必须转 `design-continuous-exposure`，完成 t+1 联合项和城市趋势后方可 finalize”，并按复跑结果重写 s42 caveat。

### B2. 五条预注册虽已非空，但承诺的 negative_control 全部未被正式诊断审计认定为执行
- 归属：run_diagnostics / prereg_diagnostics_audit 接口契约
- 判据：五份 `claim.json` 的 `planned_diagnostics` 都是 `[negative_control, multiple_testing]`；账本审计分别在 s46 seq 42、s43 seq 44、s45 seq 48、s44 seq 44、s42 seq 42 记录 `status=mismatch`、`missing_diagnostics=[negative_control]`。对应调用均因面板没有 `nc_*` 结果列而报错，审计只认可 `multiple_testing`。
- 事实：本轮已修复上一轮 `planned_diagnostics` 为空的问题，且五条都另行注册并估计了手工负控；但 skill 明文规定手工负控只能陈述 `spec_id` 与 p 值，不能算正式诊断通过。s42 直接写了“负控通过”，其余运行也用手工结果作了未否决或降级判断，与审计状态不一致。
- 后果：四条 null 的方向不会因此改变；s42 的手工负控 p=0.565 是有利线索，但在接口补齐前不能算预注册诊断通过。若正式负控失败，s42 还需进一步降档；若通过，则维持 B1 所述的探索性相关。
- 最小修法：让 `run_diagnostics` 接受已注册负控 `spec_id`，或让审计器把同 X、FE、聚类、样本且仅替换 Y 的已估计规格计为已执行，并禁止 final claim 把 `missing` 写成“通过”。

## C 层（工程与品味）
无

## 计数
A: 0  B: 2  C: 0