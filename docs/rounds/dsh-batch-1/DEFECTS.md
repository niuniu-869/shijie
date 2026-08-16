# dsh-batch-1 一轮里挖出的引擎缺陷

按发现顺序记。前七条已修并有测试，后两条是本轮实测到、**刻意留到批次之后再动**
的——批次跑到一半改工具描述或提示词会让批次不同质。

## 已修

| # | 缺陷 | 后果（实测） | 判据 |
|---|---|---|---|
| 1 | RPC 请求超时 120s < 沙箱执行上限 300s | 任何跑过 2 分钟的 `run_python` 先把 RPC 打超时，插件重启公共域服务、另建 run 目录。同一道题连开 3 个目录、事件数 11/6/10，一个都没归档 | `tests/test_config_timeout_ordering.py`，连插件默认值一起查——省略配置键时继承的就是那个坏默认值 |
| 2 | `RLIMIT_AS` 2 GiB 限的是虚拟地址空间 | 单线程下 `import pandas` 322MB → 读 parquet 1497MB → `import statsmodels` 1672MB，真实 RSS 只有 220MB。一条运行连开 22 个 `run_python` 排查 `[MEMORY_LIMIT]`，一个诊断没做成 | `tests/test_executor.py` 新增读 parquet + statsmodels 的真实工序；旧判据只 import numpy/pandas |
| 3 | runner 靠「运行前后 `runs/` 目录集合作差」认领 run | 4 并发下认到兄弟进程的目录：两条已正常归档的运行被记成 `ARCHIVE 无、rc=1` | 服务把 run_id 写 `SHIJIE_RUN_ID_FILE`；归属唯一可信来源是账本首行 `RUN_START.task_id`，`reconcile_batch.py` 按它重建 |
| 4 | `pgrep -fc` 把并发数报成两倍 | `timeout` 包装与 python 各匹配一次，`MAX=4` 实际只跑 2 条 | 改成锚定 args 开头的 `ps` 计数 |
| 5 | 被 kill 的运行在 `/tmp` 留下全量面板 | 16 个残留目录、其中 14 份是 37 列联合面板，一句 `find` 就绕过预注册锁 | `shijie/sandbox/workspace.py` 按创建者 pid 存活清扫；检测器拿已知偷看过的历史运行反验过 |
| 6 | `skill` 错误路径违反自己声明的 outputSchema | 返回字符串 `error` 且无 `ok`，模型收到「服务结果不符合契约」而不是可执行的纠正 | `tests/test_actor_skills.py` 改判 `ok=False` + `correction` |
| 7 | DoD 8 规定工具清单比被判系统旧 | 还停在研究接缝打通前的 8 个，每条 dsh 研究运行都把 `propose_claim`/`estimate` 报成「未申报」 | `tests/test_dod_tool_profile.py` 锁住它与公共域方法同步 |
| 8 | `caveats` 读错层级 | 统计脚本从 `claim.caveats` 取，实际在 `claim.result.caveats`；`forced_archive` 的判据永远匹配空列表，**「强制弃权 0」是结构性的不是量出来的**。batch-2 真实值是 4（pro 臂 1） | 已更正 `docs/rounds/pipeline-batch-2/findings.md` |
| 9 | `toolTasks` 改名后成静默无效键 | job 工具悄悄回到工具面（19 个而非 16 个），它带的系统提示 "Track every background job id you start." 里的 `track` 把真值隔离禁词检查打成 FAIL | 逐条核 `request/header.tools` 的个数 |

## 最严重的一条：主规格被绑成最后一个估计过的规格

`shijie/compile/claim_compiler.py:239` 的兜底是
`next(spec_id for spec_id in reversed(estimated_spec_ids) if spec_id in spec_path)`
——**最后一个**估计过的规格当主规格。而 Agent 在 `finalize_claim` 里从不提交
`effect_estimate`（本批 19/19 全是 `None`），所以这条兜底**永远生效**，
`claim.result.effect_estimate` 报的是最后跑的那个规格，不是预注册主规格。

实测 19 条归档里 **5 条被绑错**：

| run | 预注册主规格（首个估计） | 被绑成 | 主假说 p | 归档 p |
|---|---|---|---:|---:|
| `b001172f` | `main_green_roe_fe` | **`negctrl_green_intangible`** | 0.848 | **0.042** |
| `9cee4a0c` | `main_gt2spin_fe` | **`negctrl_gt2roa`** | 0.856 | 0.867 |
| `df616643` | `gov_specinnov_roa_main` | `gov_specinnov_roa_notrunc` | 0.0093 | 0.0067 |
| `c4a63876` | `govde_main_fe` | `govde_main_notrunc` | 0.838 | 0.770 |
| `8e57d896` | `main_govdig_leverage` | `sens_notrunc_govdig_leverage` | 0.742 | 0.714 |

最坏的 `b001172f`：归档的 β/CI/p 描述的是**负控规格**，结果变量是
`intangible_ratio`——`docs/design/asset-boundaries.md` 明令禁止用它作结果变量
（89–92% 是土地使用权）。主假说本身 p=0.848，归档里却躺着一个 p=0.042 的显著负效应。

**没有造成虚报**：五值仍是 `null`，Agent 自己在 caveats 里写清了「负控显著，
本设计未通过负控」。但任何从 `claim.result.effect_estimate` 取数的下游
（站点、报告、候选发现表）都会拿到错的规格。

**重建规则**：首个完成估计的规格。本批 19/19 条该规格的 `y` 都等于任务指定的 `y`，
而引擎选的最后一个不满足这条。`engine/scripts/batch_candidates.py` 已按此纠正并逐条标注。

**正确的结构性改法**（批次后做）：给 `register_spec` 加 `role` 字段
（`main` / `negative_control` / `sensitivity` / `robustness`），主规格靠身份认，
不靠顺序猜；并让 `finalize_claim` 缺 `effect_estimate` 时**报错而不是兜底**。
现在 `prereg.planned_main_spec` 是自由文本描述、不是规格 ID，
所以没有任何机械判据能检查「最终主规格是不是预注册的那个」。

## 独立评审抓到、编排者漏掉的（REV1，A 层 0 / B 层 4 / C 层 1）

评审独立复算了三条抽检运行的账本哈希链（67 / 60 / 53 个事件全部通过），
独立发现了上面那条主规格绑错，另外多抓四条：

### R1. 诊断状态只有 pass/fail 两个值，把「未执行」和「不适用」都压成了 fail

三条抽检运行的 `wild_cluster_bootstrap` 都是 `crv1_fallback`，归档 caveat 也写明
「未执行」，但 `VERDICT` 仍给 `prereg_ok=true`，并且把**普通 CRV1 的主规格 p 值
写进了 `wild_bootstrap_p`**。同一份 verdict 还把并未计划、也不适用于无事件 FE
设计的 `pre_trend` 和 `placebo` 标成 `fail`。

后果：结构化裁决把未执行的重抽样当成 bootstrap 证据；`prereg_ok` 这条判据
再一次名不副实——承诺了却没真跑的诊断，仍然给 true。
（PREREG1 卡修的是「承诺的诊断集要 ⊇ 制度必做集」，没修「承诺了要真跑」。）

改法：诊断状态拆成 `pass / fail / unavailable / not_applicable`；
fallback 不填 bootstrap p；承诺的诊断未真实完成时 `prereg_ok=false`。

### R2. `multiple_testing: pass` 在单假说族上是空的

实测 `e7a5f9ed`：`family_spec_ids` 只有主规格一个，
`method=bonferroni_fallback`，校正前后都是 0.008524——**这个 pass 不含信息**。
本批 5 条 `multiple_testing: pass` 全部是这种单假说族。
批次级多重性只能在批次层算（本文档第 2 节的族内 BH 与全批次 BH），
运行内那个不能当证据引用。

### R3. 地区趋势闸门的辅助回归与主规格不同源

`8e57d896` 主规格对 leverage 做 1% 缩尾、估计 n=38,605，
其趋势辅助回归却用未缩尾 leverage、38,762 行，没剔除主模型丢掉的 157 个 singleton，
却在 caveat 里写成闸门已完成。`3dfd71c7` 的趋势程序直接输出 `n FE model: n/a`。
后果：必做的趋势诊断不具可审计的同规格可比性。

### R4. 负控的选取本身不可信——拿企业话语给政府话语当负控

本批 24 条里 **6 条根本没登记负控规格**（走 `run_diagnostics` 的
`negative_control_outcome` 结果列路径），其余 18 条中有 **10 条**用企业话语
（`mda_*_says`）作负控。企业话语可能与政府话语共同响应地方议程或城市共同趋势，
**这类负控通过不能提供排除共同冲击的证据，失败也无法区分设计污染与真实跨域传导**。

实测最要紧的一处：`e7a5f9ed`（本批 p 最小的运行，发现 1 的主力）
用 `negative_control_outcome=mda_green_transition_says`，p=0.189 判通过——
正是这一类。它的复现运行 `df616643` 用的是 `net_assets_ps`（财务变量，p=0.857），
是可信得多的负控。两条的证据强度不一样，发现 1 里必须分开写。

改法：预先给出「为什么这个 Y 不该响应 X」的理论依据；数据里没有合格负控时
登记「负控不可用」，不得输出通过或失败的识别评价。

### C1. 截断敏感性被套用在与截断无关的 X-Y 对上

`8e57d896` 的 X 是政府报告每万字词频、Y 是资产负债率，两者都不依赖 MD&A 文本，
却仍按 `mda_is_truncated==0` 排样本并称为截断敏感性——归档自己也承认不受影响。
（本批还有 3 条同样如此。）

## 留到批次之后再改（会让批次不同质）

### A. `run_python` 的调用约定没有任何文档，模型只能反向工程

工具描述只有一句「仅作轻量探索……不能替代正式主估计」，`inputs` 在 schema 里是
裸 `object`，没有说明：单元格里会被注入一个 `inputs` 字典、请求的列会以
`panel.parquet` 落到 cwd、预注册前要用 `inputs.panel_columns` 分开请求单列。

实测代价：每条运行要烧 4–6 个工具调用去试 `__inputs__` / `dir()` / `eval('panel')`
才能找到约定。**更糟的是它把模型推向 `bash`**——本批次前 6 个会话里有 **11 次**
预注册前的 `bash` 调用在满机器找 parquet，其中一次是字面的
`find / -name "panel.parquet"`。

改法：把约定写进 `shijie/actor/tools.py` 里 `run_python` 的 description 与
`inputs` 属性描述，再跑 `engine/scripts/gen_tool_schemas.py` 重生成
`engine/plugins/dsh-shijie-tools/lib/tool-schemas.json`。
`description` 在 `_DSH_SUPPORTED_KEYWORDS` 白名单里（`shijie/service/tool_schemas.py:164`），
不会被 `_flatten_for_dsh` 剥掉，两条轨同时受益。

### B. `bash` 以 root 运行，是预注册锁与真值隔离之外的一条明路

预注册锁装在公共域服务上，管得住 `run_python` 要哪些列；`bash` 是上游工具、
不进研究账本、能读整台机器。本轮已把检测挪到 dsh 会话日志上
（`verify_batch.py` 的 `_bash_peek`），**本批次实测 0 次成功读到他人面板**——
探测到的都是仓库里公开的 `data/mock_v1/firm_year_panel.parquet`。

但这是「没被用成」而不是「用不成」：并发运行的活动窗口内，兄弟运行的
`shijie-exec-*/panel.parquet` 确实可读。三条路：把 bash 移出研究工具面、
给 bash 套沙箱、或把 bash 调用也写进研究账本并当作可裁决事实。
**需要用户拍板**——移出 bash 会明显削弱模型的自查能力。
