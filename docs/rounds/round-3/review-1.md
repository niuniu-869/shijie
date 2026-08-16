当前会话受只读沙箱硬限制，无法创建 `/tmp/rounds/round-3/review-1.md`；仓库保持干净、未修改任何文件。报告内容如下：

## 校准结果
校准集条目数：5
判为 A 的条目：无
校准结论：通过

## A 层（学术致命）
无

## B 层（审稿人会要你补）
### B1. 五条运行都预注册了 negative_control，但制度化诊断均未实际完成
- 归属：engine/skills/design-continuous-exposure/SKILL.md 与 shijie/actor/loop.py
- 判据：五个 claim.json 的 prereg.planned_diagnostics 均含 negative_control；ledger.jsonl 的 prereg_diagnostics_audit 在 s45/s42/s43/s44/s46 的 seq 49/59/61/55/47 均记录 missing_diagnostics=["negative_control"]。shijie/actor/loop.py 第 747–757 行只寻找 nc_ 前缀列，本轮面板没有此类列。
- 事实：Agent 均估计了手工负控规格，也如实声明制度化诊断未执行，但不能消除预注册差异。独立按 skill 四项共同样本复跑数字话语 t+1 检验，得到 beta=0.0016784、p=0.108974，与 s42 的 p=0.109 一致；Agent 确实执行了核心闸门，并在趋势失败后降为探索性 conditional，上一轮相关 A 层问题已消失。
- 后果：不改变本轮四条 null 和一条探索性 conditional，但正式预注册没有闭环，审稿人会要求修正诊断承诺与工具能力的矛盾。
- 最小修法：引擎支持负控结果列前，从 planned_diagnostics 固定清单移除 negative_control，但继续强制手工注册并估计负控规格；或为 run_diagnostics 增加 negative_control_outcomes 参数。

### B2. s43 与 s46 的“城市线性趋势”代码不是城市特定趋势
- 归属：engine/skills/design-continuous-exposure/SKILL.md
- 判据：s43 ledger seq 56–57、s46 seq 21–22 均构造 category.codes * year_c，只加入一个连续变量。我在同一快照和样本上改用 pyfixest.feols 的 city_id*year_c 完整交互重跑。
- 事实：s43 正确趋势规格 beta=0.000666、p=0.622，相对主规格 beta=-0.000519 变号，但 claim.json 第 34 行写“系数未变号，通过”；s46 正确结果 beta=0.000320、p=0.568，相对主规格 beta=0.001048 缩小 69.4%，但第 59 行写“趋势稳健”。
- 后果：两条趋势通过/稳健表述不成立；但正确重跑后两条 verdict 仍为 null，因此不是 A 层。
- 最小修法：skill 明确增加“禁止用 category.codes * year_c；必须使用 city_id*year_c 或完整城市哑变量与中心化年份交互”，并改写两条 caveat。

### B3. 数字话语的 t+1 闸门仅以很窄余量未触发 10% 否决
- 归属：engine/skills/design-continuous-exposure/SKILL.md
- 判据：独立复跑 t+1、t、t-1、t-2 四项共同样本规格，输入 27,253 行、固定效应样本 26,963 行，t+1 beta=0.0016784、p=0.108974；城市趋势后主效应 beta=0.001563、p=0.140，缩小 53.5%。
- 事实：本轮 Agent 的 p=0.109 可复现；上一轮 p=0.044 不能在当前规定规格下复现。Agent 已按趋势失败正确降为探索性 conditional，没有无视诊断。
- 后果：不会改变“仅探索性相关、不能因果解释”的结论，只需避免把接近阈值的不显著解释为不存在预趋势的正证据。
- 最小修法：改写为“未在预定规格中于 10% 水平拒绝，但 p=0.109 接近阈值；不据此主张无预趋势”，保留 conditional verdict。

## C 层（工程与品味）
无

## 计数
A: 0  B: 3  C: 0