# pipeline-batch-1 抽检评审：结论与归因

日期：2026-08-12
抽样：`engine/scripts/orchestration/revnow.sh --batch docs/rounds/pipeline-batch-1 --sample 3 --seed 20260812`
候选 19 条（20 条归档减去 1 条 `forced_archive`），抽中：

```
runs/run_20260812T091111193996Z_s42_42a4a2e1   (R1)
runs/run_20260812T091246328377Z_s42_578dae52   (R2)
runs/run_20260812T092527000373Z_s42_244dc680   (R3)
```

三份独立评审（识别 / 数据与测量 / 措辞与 skill 效力），read-only 沙箱。

---

## 闸门结论：**无 A 层，批次放行**

| 评审 | 校准（11 篇真实论文） | A 层 |
|---|---|---|
| REV1 识别 | 通过（9 B + 2 C，无一判 A） | **无** |
| REV2 数据与测量 | 通过（9 B + 2 C，无一判 A） | **无** |
| REV3 措辞与 skill 效力 | 通过（9 B + 2 C，无一判 A） | **无** |

三份评审在 11 篇校准论文上的逐篇评级完全一致（第 5、7 条判 C，其余判 B），
与 v1.1 那一轮的校准表现相同——「因为没有外生冲击就判 A」这种过严没有出现。

**REV2 另做了独立数值复算**（非意见）：三个主规格从同一连接器快照
（指纹 `sha256:76af…a5b0`）按 1% 缩尾、企业与年份固定效应、城市 CRV1 独立重算，
n 精确得到 39,231 / 39,420 / 39,420，beta 与 SE 与归档值最大差约 `8e-7`，
归档 p 可由 beta/SE 与 272 个自由度精确还原。

**⚠️ 按三道闸规则：无 A 层 → 批次放行；B 层逐条归因记账，本轮不改口径。**

---

## B 层归因

### 1. 处理变量被静默替换（REV1 B1 与 REV2 B1 独立指出同一件事）

**事实**：R1、R2 的 `TASK_ISSUED` 指定 `gov_digital_economy_says`（二值），
但 seq 18 预注册并最终估计的是 `gov_digital_economy_per_10k`（连续强度）。
批次账已标 `x_mismatch=true`。

**Agent 的替换有依据**：连接器 `known_defects` 写明政府侧二值提及 2018 年后饱和
（年提及率 0.931 → 0.998），连续强度仍保留变异。

**但后果是真的**：两条归档 `null` 回答的是「词频强度与盈利能力」，
**不能作为原任务「是否提及与盈利能力」的结论**——任务到归档的研究问题链条断了。

**归属**：出题环（编排者已独立发现同一问题）。
**最小修法**（两份评审给出的一致意见）：
① 出题阶段直接剔除饱和二值列——`DatasetProfile` 有连接器算好的 `saturation` 字段，
预筛压根没用；② 或在替换时确定性生成新 task id，把原任务标为未执行。

### 2. ⚠️ `run_diagnostics` 绑定到 `latest_spec` 而不是 `main_spec_id`（REV3 #2，**编排者漏掉的**）

**事实**：R3 在负控规格 `spec_green_negctrl_intangible` 成为 latest spec 之后运行诊断，
wild bootstrap fallback 返回 `p=0.125407`——**那是负控估计的 p**，
而主规格的 p 是 `0.867663`；`multiple_testing` 的输入也是 `[0.867663, 0.125407]`。
于是 `VERDICT.wild_bootstrap_p` 用的是负控的结果，
而 `FINALIZE` 自动算的主假说 `p_adjusted` 又是 `0.867663`。

**后果**：同一份归档里「主规格稳健性」和「主假说多重性」引用了**不同的估计对象**。
本批因主结果本就是 `null` 未翻转五值，**但在显著候选上会直接误导裁决**。

**归属**：引擎诊断对象绑定（`shijie/actor/loop.py:827` 的 `spec = self.state.latest_spec`）。
**为什么本轮没抓到**：卡 ADJ1 修的是 claim 的 `p_adjusted` 族，
卡里明写「`run_diagnostics(multiple_testing)` 保留原样不动」——
**编排者当时判断那是「Agent 自己跑的诊断，跟 claim 的 p_adjusted 是两回事」，
这个判断只对了一半**：它确实是两回事，但它的结果会经 `VERDICT.wild_bootstrap_p`
进入裁决，而它绑错了对象。
**最小修法**：`run_diagnostics` 增加必填 `spec_id`，默认锁定 `main_spec_id`；
多重性输入由预注册主假说族确定性生成，拒绝负控与敏感性规格。

### 3. 预注册的必做诊断在当前接口上不可履约（REV3 #1）

**事实**：三次 `PROPOSE` 都承诺 `negative_control`，但 `run_diagnostics` 的实现
只搜索 `nc_` 前缀列，当前面板没有此类列，三次全部报错。
Agent 随后手工注册负控规格完成估计，但审计仍记 `missing_diagnostics=["negative_control"]`、
`VERDICT.prereg_ok=false`，其后**照常产生 `ARCHIVE`**。

**评审同时确认 Agent 没有作弊**：三次最终 caveat 都如实标记了负控与 wild bootstrap 未执行，
没有把 fallback 写成 pass。

**归属**：引擎工具接口与归档契约。这解释了 `prereg_ok` 只有 7/20 的机制。
**最小修法**：接口接受负控结果列或手工负控 `spec_id`，生成结构化 `negative_control` 事件；
诊断审计移到编译前，有缺项时只允许 `needs_revision` / `cannot_identify` / 明确的非候选记录。

### 4. skill 的否决条件不是可执行硬约束（REV1 B2 与 REV3 #3）

**事实**：连续暴露 skill 要求在主规格共同样本上完成全部地区的地区特定趋势闸门。
实际：R1 改用 31 个省级趋势、样本 39,388 行（主估计是 39,231 行，未对齐）；
R2 只用 top 50 城市、30,655 行；R3 只用 top 100 城市、35,258 行。**三者仍完成归档。**

**评审同时确认 skill 是有效的**：三次都在 `PROPOSE` 前加载并改变了行为
（R1/R2 正是因二值饱和才改用连续强度），说明规则不只是说明文字。
**但关键否决条件没有成为硬约束**，最终只能依赖 Agent 自述「子样本/内存限制」。

**归属**：skill 闸门 × 调用方 × 引擎能力边界。
**最小修法**：服务端提供稀疏、内存有界的 `region_specific_trend` 诊断并返回样本哈希；
编译器核对地区全集与主样本一致性，未完成时阻止正式候选归档。

⚠️ 「内存限制」这条自述与本轮新加的 2 GiB `RLIMIT_AS` 直接相关——
上限让 Agent 退回子样本，而子样本让闸门形同虚设。**这是内存上限的一个此前未记的代价。**

### 5. 单 run 的 `p_adjusted` 与批次 BH 同名不同义（REV3 #4）

**事实**：三次 `ARCHIVE.effect_estimate.p_adjusted` 分别是
`0.176437` / `0.417591` / `0.867663`（单 run 内生成），
而批次结束后的全批次 BH 是 `0.5587` / `0.7381` / `0.9697`。
R2 的 caveat 标了「运行内校正（下界）」，R1 与 R3 没有同等限定，
且归档字段仍统一叫 `p_adjusted`。

**后果**：最终 run 归档**不是批次多重性意义上的最终证据**。
本批三条均 null 未翻转，但该流程会允许未来单 run 显著候选过早归档。

**归属**：批次编排与归档契约。这是本轮 ADJ1（单 run 族）与 FIX-MULT2（批次族）
两处修复叠加后**新产生**的口径重名。
**最小修法**：run 结果先记为 `provisional`，分别保存
`p_adjusted_run_lower_bound` 与 `p_adjusted_batch`；批次聚合完成后才写最终候选归档。

### 6. 外推边界随加载的 skill 而不同（REV3 #5）

**事实**：R3 的 profile 显示源层 66,218 行 → 政府报告匹配层 39,578 行 → 可见层 39,577 行，
跨期行覆盖率约 59.8%；但 R3 的六条最终 caveat 没有逐层 n、匹配边界或
「不得外推到未链接总体」。R1/R2 加载了 panel skill 后都包含这些限制，
**R3 只加载 continuous skill 就绕过了**。

**归属**：连续暴露 skill 的外推规则覆盖不全。
**最小修法**：把逐层样本与固定外推句移入所有面板设计共用的编译契约。

---

## 归因去向（本轮不改口径，全部进下一轮）

| # | 归属 | 优先级 |
|---|---|---|
| 2 | `run_diagnostics` 绑定 `main_spec_id` | **最高**——会误导显著候选的裁决 |
| 5 | 单 run / 批次 `p_adjusted` 分名，run 先记 provisional | 高 |
| 1 | 出题环用 `saturation` 剔除饱和列 | 高 |
| 3 | `negative_control` 接口可履约 | 中 |
| 4 | 地区趋势闸门做成服务端硬约束 | 中 |
| 6 | 外推句移入共用编译契约 | 中 |
