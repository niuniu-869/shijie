当前沙箱为只读，无法创建 `/tmp/rounds/round-1/review-3.md`。完整报告如下。

## 校准结果
校准集条目数：5
判为 A 的条目：无
校准结论：通过

## A 层（学术致命）
无

## B 层（审稿人会要你补）
### B1. skill 已加载且顺序正确，但方法选择门槛没有全部在押注前闭环
- 归属：[skill 能修 → engine/skills/design-panel-fe-ols/SKILL.md；engine/skills/design-continuous-exposure/SKILL.md]
- 判据：逐行解析五份 ledger.jsonl；s42 的 SKILL 在第 4、17 行，PROPOSE 在第 18 行，s43/s44 的 SKILL 在第 4 行、PROPOSE 在第 17 行，s45/s46 的 SKILL 在第 4 行、PROPOSE 在第 19 行；并按两份 SKILL.md 第 13-27 行与第 17-21 行的门槛，用同一 linked_discourse parquet 复算。
- 事实：s42 加载 design-panel-fe-ols、design-continuous-exposure，其他四条只加载 design-panel-fe-ols；五条的 estimator/fe/cluster/controls 与所用模板一致，planned_diagnostics 也逐项一致。可是五条都没有执行 panel skill 要求的 read_documents/search_known_findings，s42 没在 PROPOSE 前检查 continuous skill 的城市级门槛，s45 的企业内变异检查连续失败。复算显示实际否决条件均未成立：s42 有 274 城、13 年、99.27% 城市的 X 有组内变化、双向去均值标准差比 66.66%、企业 Y 切换率 66.36%；s45 有 94.56% 企业至少两个 X 取值。
- 后果：skill 确实约束了规格和诊断清单，但方法选择与否决闸仍部分依赖 Agent 自觉；本批门槛复算均通过，且最终口径为 conditional/null，所以不推翻本轮五值结论。
- 最小修法：在两份 skill 的适用条件末尾增加硬句“制度搜索或门槛统计没有成功事件和具体数字时，不得调用 propose_claim”，并由引擎按账本事件强制拦截。

### B2. 五条都承诺了 negative_control，但没有一条形成成功的正式诊断事件
- 归属：[skill 能修 → engine/skills/design-panel-fe-ols/SKILL.md；engine/skills/design-continuous-exposure/SKILL.md]
- 判据：读取五份 claim.json 的 planned_diagnostics，以及 diagnostics/verify_*.json；所有 run_diagnostics(negative_control) 都报“至少需要一个负控结果变量”。同时核对账本中的负控规格估计：s42 p=0.56455、s43 p=0.56463、s44 p=0.93812、s46 p=0.13677，s45 没有负控规格。
- 事实：s42 把手工注册的负控规格写成“negative_control 通过”，但 verdict.json 仍记 fail；s43/s44/s46 明明已有不显著负控估计，却在 caveats 写成“未能执行”；s45 则完全没有完成预注册的负控。
- 后果：s42 的实质负控结果支持当前 conditional，另外四条主结果本来就是 null，因此暂不改变方向；但“承诺诊断是否完成”在 claim、账本和裁决器之间不一致，审稿人会要求补齐可审计链。
- 最小修法：两份 skill 明确规定接口受限时必须走“注册负控 spec → estimate → 以 spec_id 记为 negative_control”的唯一替代路径；引擎给 run_diagnostics 增加 negative_control_spec_id，未成功落账不得写“通过”。

### B3. s42 把 CRV1 回退和单个 p 值校正写成了 wild bootstrap 与 multiple testing 均通过
- 归属：[skill 能修 → engine/skills/design-continuous-exposure/SKILL.md；engine/skills/design-panel-fe-ols/SKILL.md]
- 判据：s42 claim.json 第 60 行称两项均通过；verify_0027.json 第 29-35 行显示 wildboottest backend unavailable、method=crv1_fallback，且第 11-22 行的多重检验只含一个原始 p=0.0008638。s43/s45/s46 也各只输入一个 p，s44 输入的是主规格与负控两个 p。
- 事实：没有真正执行 wild cluster bootstrap，也没有按 skill 所说的“三概念族乘多个结果变量”构造检验族；诊断标签强于实际计算。
- 后果：不能声称这两项稳健性已经通过；不过 s42 即使对本轮 5 个主检验作 Bonferroni，p 约为 0.00432，对 15 个检验校正也约为 0.01296，仍不改变其“仅为 conditional 探索性相关”的结论。
- 最小修法：在两份 skill 加一句“任何 fallback 一律记为未执行，不得写 pass；multiple_testing 必须接收本批全部预注册主假说的 p 向量，负控规格不计入主假说族”。

### B4. 四条运行把证据等级申报为 L3，但裁决器全部只授予 NA
- 归属：[skill 能修 → engine/skills/design-panel-fe-ols/SKILL.md；engine/skills/design-continuous-exposure/SKILL.md]
- 判据：s42/s44/s45/s46 的 claim.json 第 10 行均为 level_claimed=L3，s43 为 NA；五份 verdict.json 第 13 行均为 level_awarded=NA。另读 shijie/adjudicate/adjudicator.py 第 493-525 行，null 必为 NA，L3 也必须先满足 L1/L2 基础条件。
- 事实：四条 L3 中三条是 null，另一条 s42 是缺少正式 negative_control、wild bootstrap 和规格曲线支撑的 conditional；两份已加载 skill 又没有给出任何等级申报规则，Agent 因此可用 L3 绕过 ClaimCompiler 对 L1/L2 的检查。
- 后果：五值 verdict 基本如实，但研究成熟度被系统性高报；这会让外部读者误以为 null/conditional 已达到最高证据等级。
- 最小修法：两份 skill 增加“null/cannot_identify 一律 NA；普通 FE 的 conditional 在未获 L1 前也为 NA；L3 不得绕过 L1/L2 条件”，同时让 ClaimCompiler 对 L3 复用裁决器的资格检查。

### B5. s42 把二值 MD&A 提及写成“不受截断影响”，措辞强于测量事实
- 归属：[skill 能修 → engine/skills/design-continuous-exposure/SKILL.md]
- 判据：s42 claim.json 第 45 行写“主设定用二值提及不受截断影响”；同一 claim 已承认 MD&A 在约 33,800 字处截断，continuous skill 第 15、66 行也把 mda_*_says 作为主结果并要求申报截断。
- 事实：截断仍可能把只在截断点之后出现的概念误记为 0；二值指标比词频稳一些，但不能据此声称完全不受影响。
- 后果：这会低报结果变量的误分类风险；更合理的方向通常是向零衰减，但若文本长度与政府话语相关，偏误方向仍不能仅凭现有产物确定，因此应收紧 caveat 而不是否定主结果。
- 最小修法：在 continuous skill 加一句“二值提及也可能因截断产生假阴性，禁止写‘不受影响’，必须说明潜在向零衰减及无法判定的差异性误分类边界”。

## C 层（工程与品味）
### C1. s42、s44、s45 的 task_public.yaml 将 issued_at 分别写成 2026-10-23、2026-09-07、2026-11-25，晚于本轮 2026-08-09 的运行日期；这是可审计时间戳卫生问题，不计入学术判断。

## 计数
A: 0  B: 5  C: 1