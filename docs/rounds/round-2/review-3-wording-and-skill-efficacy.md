沙箱为只读，创建 `/tmp/rounds/round-2` 时返回 `Read-only file system`，因此无法落盘。仓库保持 clean。以下是 `review-3.md` 的完整内容：

```markdown
## 校准结果
校准集条目数：5
判为 A 的条目：无
校准结论：通过
校准分级：1=B；2=B；3=B；4=B；5=C

## A 层（学术致命）
无

## B 层（审稿人会要你补）
### B1. skill 已在押注前加载并约束了规格，但五条运行均未完整执行其方法选择闸门
- 归属：engine/skills/design-panel-fe-ols/SKILL.md 与 PROPOSE 前置守卫
- 判据：读取五份 ledger.jsonl；SKILL/PROPOSE 序号分别为 s46=3/18、s43=3/20、s45=3/26、s44=3/18、s42=3/18。全部加载 design-panel-fe-ols；15 份规格的 estimator=feols、fe=[firm_id,year]、cluster=city_id、controls=[]，且五份 prereg.planned_diagnostics 均为 [negative_control,multiple_testing]，与 SKILL.md 第 57–71、96–107 行一致。但第 13–18、34–35 行还要求在 PROPOSE 前同时完成 read_documents、search_known_findings 及冲击批次统计。
- 事实：s46、s43、s42 只调用 search_known_findings；s44 只读取深圳 2015–2016 两份报告；s45 两者都未调用。数值否决条件均未触发：五条运行的企业内 X 变化占比分别为 94.0%、94.84%、94.6%、91.78%、94.84%，有效企业均超过 2,500 家，最高频值占比仅 20.1%–24.4%；但“是否存在应切换到 DiD/event-study 的可命名冲击”没有被完整检验。
- 后果：skill 确实约束了规格和诊断清单，却没有真正裁决研究设计；若存在满足条件的政策冲击，Agent 可能漏掉应当换 skill 的机会。当前结论均限定为条件相关或 null，因此尚不构成致命越界。
- 最小修法：把文档命中数、已知发现命中数、可命名冲击数、首次年份缺失率和实施批次数设为 propose_claim 的结构化必填前置项，缺一项即拒绝 PROPOSE，触发否决条件时强制重新调用 skill。

### B2. 五条运行都承诺 negative_control，但制度账本判定其未执行，claim 却把手工规格写成已通过或未否决
- 归属：负控诊断契约、prereg 审计与裁决器
- 判据：五份 ledger.jsonl 的 prereg_diagnostics_audit 均记录 executed_diagnostics=["multiple_testing"]、missing_diagnostics=["negative_control"]、status="mismatch"；五份 verdict.json 第 7 行均为 negative_control="fail"，但 prereg_ok 仍为 true。SKILL.md 第 99–101 行明确规定 run_diagnostics 失败时记为未执行，手工负控只能陈述 spec_id 和估计结果，禁止写“通过”。
- 事实：s42 claim.json 第 38 行直接写“负控通过”；s43、s44 写“未否决主结果/主结论”，s46 写“未触发降级路径”；s45 虽如实报告手工负控 p=0.026，但正式审计仍将其视为缺失。shijie/adjudicate/adjudicator.py 第 218–265 行的 prereg_ok 只检查预注册字段是否填写，没有检查承诺诊断是否完成。
- 后果：读者看到的是负控已经完成并支持结论，制度账本记录的却是负控缺失。对 s42 的显著条件相关结果，这会夸大诊断完整性，但不会把该相关关系升级为因果结论。
- 最小修法：让手工负控规格生成可被审计器识别的结构化 negative_control 记录，或让 run_diagnostics 接受负控 spec_id；修复前 claim 必须明确写“手工估计 p=…，制度化负控诊断未执行”，且 prereg_ok 应计入诊断履约状态。

### B3. 五份 claim.json 的 p_adjusted 均未保存真实多重检验结果，s42 还引用了稳健性规格而非主规格的校正值
- 归属：multiple_testing 结果映射与 claim 编译
- 判据：逐条比较 ESTIMATE、VERIFY 和 claim.json。实际主规格 Bonferroni 校正值依次为 s46=0.162324、s43=1.0、s45=0.403100、s44=1.0、s42=0.002591；claim.json 保存的 p_adjusted 却分别等于原始 p：0.081162、0.519780、0.201550、0.812414、0.000864。s42 claim.json 第 43 行写的 0.000167 是 main_digital_notrunc 的校正值，不是主规格值。
- 事实：shijie/metrics/estimate.py 第 212–223 行在估计时直接令 p_adjusted=p；shijie/actor/loop.py 第 761–762 行又按调用当时 state 中的全部估计做校正，导致前三条只纳入主规格和负控，后两条还纳入排除截断样本规格。多重检验集合随调用时点变化，并混入负控和稳健性规格。
- 后果：claim 的 caveat、effect_estimate 和诊断文件给出三套不同口径，无法复现所谓校正后显著性。这五条的最终五值暂不改变：四条仍为 null，s42 主规格校正后仍显著且以 conditional/NA 申报；五条也均明确写为条件相关或非因果，没有因果动词越界。
- 最小修法：预注册时冻结检验族并按 spec_id 返回校正值，只把主规格对应的校正 p 写入 effect_estimate.p_adjusted；负控和截断敏感性不得因执行先后而任意进入或退出检验族。

## C 层（工程与品味）
无

## 计数
A: 0  B: 3  C: 0
```