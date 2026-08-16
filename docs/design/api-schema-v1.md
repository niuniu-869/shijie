# 实界智库 · 站点接口契约 v1（api-schema-v1）

状态：2026-08-07 拍板，实施中。路线「A 起步、B 收口」。

> **后端状态：真实后端（引擎查询层）仍在开发中。**
> 当前 `/api/` 下的全部响应由 `site/serve.py` 以构建期生成的 JSON 文件提供（mock）。
> 本契约是 mock 与未来真后端的**共同接口**：双方按同一 schema 出数，
> 页面与下游只认 schema、不认数据来源。真后端就绪后按本契约逐个端点替换实现，
> 页面代码不动（B 收口）。

## 为什么有这份契约

站点此前的病灶：页面模板为单条数据写死叙事（`build_runs.py` 绑死主展运行，
六处断言写死、文案按一条运行的故事写死），导致「换一条运行就崩」。
接口化治这个病：**页面只认 schema，不认具体某条运行**。

- A 起步：产物仍是纯静态 HTML；构建脚本从契约 JSON 取数，模板数据驱动。
- B 收口：真后端（`shijie/` 引擎的查询层）开发完成后，构建/运行时任一端点
  从读文件换成读服务，schema 不变。

## 原则

1. **缺数照实**。字段允许缺省（本文明示 optional 的），缺就是缺，
   生产者不得编造，消费者按缺失渲染（整块不画），不得静默填假数。
2. **响应自描述**。每个响应带 `_meta`：`backend`（`mock`/`engine`）、
   `backend_status`（当前恒为 `in_development`）、`source`（mock 期：文件路径）。
3. **只加不改**。已发布的字段只许新增、不许改义改型；登记号规则不动
   （见 site-spec-v4-desk / site/README.md：年-月日-六位指纹，发出不改）。
4. 页面上的一切文案红线（禁用词、零拉丁标识符、署名分层）不因接口化放松——
   接口出的是数据，上页措辞仍过 `desk.py` 断言体系。

## 端点

基础路径 `/api/`，全部 GET，JSON，utf-8。mock 实现：`site/serve.py`。

| 端点 | 内容 | mock 数据源 |
|---|---|---|
| `/api/` | 端点索引 + 后端状态声明 | — |
| `/api/runs` | 全库运行总目 | `site/data/registry.json` |
| `/api/runs/<code>` | 单次运行详情 | `site/data/ledger/<code>.json` |
| `/api/runs/<code>/ledger` | 该次运行账本原文（校验用） | 同上响应的 `raw_lines` 段 |
| `/api/bench` | 成绩单（臂级聚合 + 逐运行表） | `site/data/bench_data.json` |
| `/api/holdings` | 馆藏总目 | 待定（现构建期现查原始库，暂无 JSON 快照） |

`/api/holdings` 与首页要报 payload 列入 v1.1，不在本期。

## 资源

### Run（总目条目，`/api/runs` 的 `entries[]`）

现行 `registry.json` 条目为契约初稿：

| 字段 | 型 | 说明 |
|---|---|---|
| `code` | str | 登记号，`2026-0802-072987` 形，永久 |
| `run_id` | str | 运行库目录名 |
| `track` | str | `real` / `scripted` / `batch` |
| `track_cn` | str | 轨别人话 |
| `arm` | str | 臂（`shijie` 等） |
| `model_id` | str \| null | 模型署名；`scripted` 轨为 null，**页面署名依此分流，红线** |
| `family_id` | str | 任务家族（拉丁标识符，不上页面可见文本） |
| `date_cn` | str | 日期人话 |
| `n_events` | int | 账本条数 |
| `question` | str | 题目原文 |
| `verdict` | str | `null` / `sig_pos` / `cannot_identify` |
| `verdict_cn` | str \| null | 裁决人话。2026-08-07 补齐 `sig_pos`／`sig_neg`（此前缺失，77 条运行被总目错标成「没跑到裁决那一步」）。**批次轨恒为 null**，见下 |
| `n_members` | int | 这条账本里各自裁决过的成员任务数。非批次轨恒为 1 |
| `seed` | int | 随机种子 |
| `budget` | obj | `max_steps` / `max_revisions` |

**批次轨（成员数 >1）的 `verdict` / `verdict_cn` 为 null**（2026-08-07）：一条批次账本装的是多个
成员任务各自的裁决，没有「这一批的一个裁决」这回事。此前这两个字段取的是**最后一个成员**
的裁决值——`2026-0722-256583` 有 13 个「识别不出」、4 个「证据不足」、3 个「看到了明显的
正向变化」，总目却按最后一条印成「证据不足」。消费者遇到批次轨请改用 `n_members`，
逐成员明细在 `/api/runs/<code>` 的 `verdict.members[]`。

另：每条带 `has_detail`（bool）——详情数据是否已生成；mock 期由
`data/ledger/<code>.json` 是否存在决定。

### RunDetail（`/api/runs/<code>`）

现行 `ledger_data.json` 为契约初稿，逐 run 一份。顶层键：
`run_id` `family_id` `question` `spec_cn` `check_cn` `check_short` `meta`
`budget` `n_events` `events` `event_cn` `event_types` `type_counts`
`types_present` `types_absent` `genesis_hash` `chain` `verdict` `estimate`
`diag_detail` `probe` `expected_readout` `raw_lines` `checks_requested`。

`checks_requested`（2026-08-07 加）：这次运行**张口要做过**的检查项名单（取自 VERIFY 事件
的工具调用参数），与 `events[].checks`（**做出了结论**的那些）分开记。结果页要把
「做了没过」「要了但没做成」「压根没试过」分成三种说法——只看有结论的那一份，
后两种会一起被写成「没过」，那是替它遮。

optional 规则（缺数照实的落点）：

| 字段 | 何时缺省 | 页面行为 |
|---|---|---|
| `diag_detail` | scripted 轨无 placebo 明细 | 「打乱重算」整块不画 |
| `probe` 内摸索叙事字段 | 该运行零摸索报错 | 「它在摸什么」段照实写「没踩坑」 |
| `expected_readout` | 短账本（事件数少于写死序号） | 按实际条数截断 |
| `verdict.diagnostics` 单项 | 该轨裁决结构无此项 | 四道关该格写「未评」 |
| `estimate` | 无估计产出 | 结果首段不画点估计 |

`meta` 内 `connector`、`model_version`、`prompt_version` 等以运行库
`run.yaml` 实载为准，同样适用缺数照实。

### Bench（`/api/bench`）

现行 `bench_data.json` 为契约初稿（臂级聚合，15 个顶层键）。**v1 新增**：
`runs[]` 逐运行表——每行 `run_id` `code` `arm` `score_total` `n_tasks`
`pass_rate` `false_discovery_rate`，由 `make_bench.py` join 注册表产出，
供成绩单页链进 `/runs/<code>/`。臂级聚合口径不变。
只跑了真实轨（truth 任务数为 0）的行，`pass_rate` / `false_discovery_rate`
为 null（0/0 的副产物不是实测值，缺数照实），页面该格写「未评」。

同批新增 `runs_scope_note`（str）——逐运行表与臂级聚合的口径差说明：
逐运行表收运行库当前全部已计分运行（现 47 条），臂级聚合是
benchmark.json 的 2026-07-22 的 32 条快照（冻结，未随新运行刷新）。
页面把这句照实显示。

## 错误形态

- 路径不在白名单：404。
- `code` 在注册表但详情数据未生成：404，payload 说明「该运行的详情数据尚未生成」
  （与页面路由「这一次运行还没有开出页面」同口径）。
- mock 数据源文件缺失：500，说明缺哪个文件、跑哪个脚本补上。

## 演进

- 加端点/加字段：直接加，写进本文件并升小版本。
- 改字段含义、改登记号规则、去字段：**不许**，另起 v2。
- 真后端接管某个端点时，在 `_meta.backend` 体现，并在本文件登记日期。

### 已登记的变更

| 日期 | 变更 | 类型 |
|---|---|---|
| 2026-08-07 | 契约立，`/api/` 五个端点由 `serve.py` 以 mock 提供 | 立 |
| 2026-08-07 | Bench 新增 `runs[]` 逐运行表与 `runs_scope_note` | 加字段 |
| 2026-08-07 | Run 新增 `n_members`；补齐 `verdict_cn` 的 `sig_pos`／`sig_neg`；批次轨 `verdict` 改为照实留空 | 加字段 + 修缺陷 |
| 2026-08-07 | RunDetail 新增 `checks_requested` | 加字段 |
