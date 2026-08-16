# 实界智库 · 静态站点（site/）

「实界智库」对外门户的完整可复现工程：构建脚本、事实源数据、分析脚本与已构建产物。
`dist/` 里的 HTML 已随仓库提交，clone 后不构建也能直接看。

**站点自 v4 起分两层**，两层各有自己的事实源文档：

| 层 | 页面 | 受众 | 体例 | 事实源 |
|---|---|---|---|---|
| 刊物层 | `/` 首页 | 评委第一落点、领导 | 要报 | `docs/design/site-spec-v3.md` |
| 机构层 | `/runs/` 及其下逐次运行、`/bench/` `/holdings/` `/repro/` | 评委细看（**不是技术审稿人**，见「禁用词」） | 档案 · 年鉴 | `docs/design/site-spec-v4-desk.md` |

**两层各有自己的一壳（v5，2026-08-07）**：刊物层的报头长出版面导航（期号 · 版面 · 日期，
形制同报纸报眉）；机构层换成常驻顶栏（小刊头 + 四栏目 + 面包屑 + 回要报）。
两层的报头/顶栏都**钉在页顶**，滚动不消失。
两层导航语汇**刻意不同**——刊物的动词是刊发，机构的动词是运行与查阅，一套导航会把两边做拧。

**导航只有一处（v5 二稿）**。此前同一组栏目链接一页出现三遍（顶栏、左栏目次尾巴、页脚），
措辞还不一样。现在：顶栏是唯一的栏目导航，左栏只放本页目次，页脚只留披露句。
顶栏栏目**按相等判高亮**不按前缀——在 `/runs/<号>/result/` 上让「运行」亮着，
点下去却跳出这次运行回到总目，亮着的东西点了去别处比不亮更糟；层级交给面包屑。
同一次运行的四个面在面包屑末段就地摊开（`封面 · 过程 · 结果 · 校验`），四页两两可达。

**`/01/` 第一期正文 2026-08-07 整页去掉**（用户拍板）。它只有首页一个入口、
没有任何页面链回它，是条死胡同；`build_article.py` 与 `dist/01/` 一并删除。
长文形制（左栏目次 + 单声道长文 + 行内条形表）留在 `desk.py` 里，机构层四页仍在用。
连带：`e1_build_ref.py` 失去消费者（它原是给 `build_article.py` 做六项系数对账的存档），
文件保留作溯源存档，日常构建不再读它。

机构层共用 `desk.py`：顶栏与面包屑、`.toc` 目次 rail、档案体 CSS、三张禁用词表、共享构建断言。
**长文形制母本是正文页不是首页**——左侧 sticky 竖排目次 + 单声道纵向长文 + 行内条形表。

沿革：2026-08-04 落库（v3）→ 08-05 **v3.1**（16:9 通栏 + 侧栏 sticky + 会动的年表 + 思源宋体）
→ 同日 **v3.2**（首屏定义层、目录四辑、去 AI 味）→ 08-06 **v4 机构层四页**，同轮**去掉 `f1` 路径**
→ 08-07 **v5**：双壳导航、按登记号的运行页面管理、声明式图表层。

## 页面管理：一次运行占一个永久地址

v4 之前 `/run/` 是**一条运行写死的单页**，全库 106 条运行只有一条有地方可去。
v5 起每一次运行占一个登记号，过程 / 结果 / 校验挂在它下面：

```
/runs/                      总目（全库清点 + 三轨逐条全列，每条都点得进去）
/runs/<登记号>/             这一次运行：档案头 + 全程概览 + 三个去处
/runs/<登记号>/log/         过程：逐条回放、它在摸什么、做过哪几类动作
/runs/<登记号>/result/      结果：算出来的数、它做过的检查、裁决
/runs/<登记号>/check/       校验：整本账在读者自己的浏览器里重算一遍
```

**登记号 = 年-月日-六位内容指纹**，例 `2026-0802-072987`。指纹取 `sha256(run_id)` 的
前 32 位模一百万，**只由 run_id 决定**——增删别的运行不会让已发出去的号改变，
这是永久链接的前提，流水号做不到。

两处形状是被约束逼出来的，不是审美：

- **必须是纯数字**：`desk.assert_no_jargon` 规定机构层可见文本零拉丁标识符，
  `SJ-K7M2QX` 这类号一上页就构建失败。纯数字档案号本来也是档案馆、专利、国标的通行做法。
- **必须是六位**：2026-08-07 在 `runs/` 全部 107 个目录上实测（其中 106 个有账本、入注册表），
  4 位撞两组，5 位不撞但余量薄
  （最忙那天四十条挤在十万个号里）。**号发出去就不能改，位数只有第一次这一个机会定。**

`serve.py` 的路由表里，逐次运行那部分**由注册表生成**：新增运行重跑一次
`make_registry.py` 就自动进白名单，不必回来改路由。号在表里但页面没建 → 404
「这一次运行还没有开出页面」，与「构建产物缺失」的 500 分开。

**全库 106 条全部开出详情页**（2026-08-07 接口化当轮）。总目三轨全列，每一条都点得进去，
共 106×4+1 = 425 页，全量构建约 13 秒、产物约 87 MB。

在此之前只有主展一条有页面，README 当时写着「`DETAIL_CODES` 放开就多出四页，页面代码
一个字不用改」——**这句话是错的**，实测放开后 105 条全崩。根因不是数据不齐，是
`build_runs.py` 把主展那一条焊死在模块级全局量上、叙事按它一条的故事写死。
现在页面按契约 `docs/design/api-schema-v1.md` 的 RunDetail 渲染，缺数照实：

| 这一条运行缺什么 | 页面怎么办 |
|---|---|
| 没有打乱重算的明细（脚本轨、批次轨） | 「打乱重算两百次」整节不画 |
| 没有四道关诊断（对答案那一轨） | 换成「它做过的检查」，不拿四道关的框去套 |
| 没有「提出假设」这一步（批次轨参照臂） | 摸索段照实写「这条没有立题这一步」 |
| 一本账装着一批任务（批次轨） | 逐成员分列，**绝不合成一个分数** |

**署名分层是红线**：脚本轨与不带模型的参照算法，页面上一个字都不许写成
「AI 研究员自己做的」。分流在 `Run.byline()` 一处出，`_assert_byline()` 对**渲染后的
可见文本**兜底——分支写对了但模板另一处写死，只有这样判才拦得住。

## 图表：声明式规格 → 内联 HTML

图不写死在 build 脚本里，先声明成一份 JSON，再由 `site/charts.py` 渲染。
**这一层是给以后的 Agent 用的**：它要自己出图，吐一份规格就行，不必碰页面代码。
事实源是 `docs/design/chart-spec-v1.md`。

八种标记：`bar` `dotplot` `dotrange` `slope` `swimlane` `chain` `coverage` `strip`。
每个数据点**必须带 `source`**（事实源里的点分路径），渲染时逐个解出来比对，
对不上即构建失败——图上的数不可能是手写的。

## 目录

| 路径 | 作用 |
|---|---|
| `build_home.py` | 门户首页构建 → `dist/index.html`（B 版镜像 `--variant b` / `dist/b/` 2026-08-07 已删） |
| `map.py` | 数字中国点阵地图（构建期生成内联 SVG，**按省级单元分组**供年表着色，18 个试验区精确落点，领土完整性守卫 G1–G6，任一缺失即构建失败） |
| `fonts.py` | 思源宋体（Noto Serif CJK **SC face**）子集内嵌：扫成品可见文本 → `pyftsubset` → woff2 → base64 `@font-face`。授权声明从字库 name 表读出，不手抄 |
| `desk.py` | 机构层共享层：三张禁用词表、档案体 CSS、`.toc` 目次、组页与共享断言（无卡片 / 零外链 / 字重 / 溯源判定） |
| `charts.py` | **声明式图表层**（八种标记 → 内联 HTML）。每个数据点带 `source`，构建期逐个回事实源核对；渲染层自带三条强制（`dotplot` 的样本量同现、`swimlane` 的序列铺满、`strip` 的尾部反推 p 值）。不 import 站点里任何东西，engine 侧可直接引用 |
| `build_runs.py` | 运行总目与**全库 106 条**逐次运行四页 → `dist/runs/`（回放、泳道、系数区间、打乱重算、链环现算）。`--only <登记号>` 只出一条，迭代用 |
| `build_bench.py` | 成绩单 → `dist/bench/index.html`（五臂两口径 + 比输了的那几项） |
| `build_holdings.py` | 馆藏总目 → `dist/holdings/index.html`（四库现查 + 字段字典 + 边界 + 授权） |
| `build_repro.py` | 复现说明 → `dist/repro/index.html`（**构建时真跑三条命令**，贴当场输出） |
| `serve.py` | 本地/常驻预览：路由白名单（`/`、机构层四条、逐次运行四页）＋ `/api/` mock 接口，表外一律 404，默认 20033 |
| `qa.py` | 走查：对 `dist/` 自起 http.server 后用 playwright 实测**九页 × 1920/1440/390**，另抽查脚本轨/批次轨各一条运行的四页 |
| `glyph.py` / `mao_study.py` | 书法字形再生成工具（需字库，见下） |
| `glyphs.json` | 已提取的字形轮廓（毛体「实界」＋马善政「证据不足」；含 `mao.chosen` 选字标记） |
| `e1_build_ref.py` | e1 第一期构建脚本**原件逐字节存档**——`build_article.py` 解析其 `_M` 表做六项系数对账，只读不执行 |
| `analysis/make_registry.py` | 全库运行注册表 → `data/registry.json`（登记号、轨别、事件数、裁决、题目、成员数；登记号全库唯一已对账） |
| `analysis/make_ledger.py` | 逐条运行的账本现算 → `data/ledger_data.json`（主展单份，下游共用）与 `--all` 的 `data/ledger/<登记号>.json`（全库 106 份，页面数据源） |
| `data/` | 页面事实源：`data.json`（主设定）、`words_data.json`（多词）、`timing_data.json`（滞后剖面）、`map_data.json`（省×年×词的铺开数据 + 试验区落点 + 外延/内涵边际）|
| `analysis/` | 生成 `data/*.json` 的分析脚本（可再跑，见下） |
| `dist/` | 构建产物（已提交，与构建脚本输出逐字节一致） |

## 构建

**统一入口在仓库根 Makefile**（2026-08-07 加；此前 8 个 `make_*` + 5 个 `build_*` 得靠人记顺序）：

```bash
make site-data     # analysis 层：registry → ledger --all → bench → words → map
make site          # build 层：runs → home → bench → holdings → repro
make site-qa       # 走查（用系统 python3，playwright 不在 .venv 里）
```

**顺序不可换**，两处隐藏依赖：`build_runs` 必须先于 `build_home`（后者断言主展页面已建），
`make_words` 必须先于 `make_map`。`make_data` 与 `timing_lags` **刻意不进目标**，原因见
Makefile 注释与「数据再生」一节。

逐个跑的话：

```bash
python3 site/analysis/make_registry.py   # 全库清点 → site/data/registry.json
python3 site/analysis/make_ledger.py     # 主展账本对账 → site/data/ledger_data.json
python3 site/analysis/make_ledger.py --all  # 全库 106 份 → site/data/ledger/<登记号>.json
python3 site/analysis/make_bench.py      # 成绩单对账 → site/data/bench_data.json
python3 site/build_runs.py               # 总目 + 106 条 × 四页 → site/dist/runs/
python3 site/build_home.py               # 门户首页 → site/dist/index.html
python3 site/build_bench.py              # 成绩单   → site/dist/bench/
python3 site/build_holdings.py           # 馆藏总目 → site/dist/holdings/
python3 site/build_repro.py              # 复现说明 → site/dist/repro/（会真跑 replay，约一分钟）
```

**换主展 run 只改一个参数**：`make_ledger.py --run <run_id>` 再重跑 `build_runs.py`。
主展只决定首页第七期下钻到哪一条、以及封面上「要报第七期」那一句；其余 105 条不受影响。
页面上的计数、哈希、检查项、裁决段全部从账本现算，没有一处硬编码。

- 依赖 `$SHIJIE_REAL_DATA_DIR/` 挂载（构建时现查馆藏三库做硬断言，禁止手写死数）
  与本仓库 `shijie/demo/static/data/{china_provinces,pilot_zones}.json`。
- Python 依赖：`pyarrow`（现查 parquet）。所有断言是验收线，改文案前先读懂再动。

## 预览（serve.py）

```bash
python3 site/serve.py                  # 0.0.0.0:20033
python3 site/serve.py --port 20035 --bind 127.0.0.1
```

不要用 `python3 -m http.server -d site/dist`，有两个坑：

1. **页内链接按线上路径写死**（首页 → `/01/`，各页互链 → `/run/` 等），直开 dist 会掉进目录列表；
2. **裸 http.server 会把整个目录暴露出去**。历史上预览目录里堆着
   a/b/c/d1/e1/round1_old 各版实验稿，被一并挂到公网端口上过。

`serve.py` 用**路由白名单**解决，表外一律 404：

| 路径 | 内容 |
|---|---|
| `/` | 首页 |
| `/runs/` | 运行总目 |
| `/runs/<登记号>/`、`/log/`、`/result/`、`/check/` | 逐次运行四页（号取自注册表） |
| `/bench/` `/holdings/` `/repro/` | 机构层其余三页 |
| `/run/` | **302 跳转**到主展运行的登记号地址（旧路径，站点从未公开发布过，留一条只为让此前发出去的预览链接还能落地） |
| `/api/`、`/api/runs`、`/api/runs/<登记号>`、`/api/runs/<登记号>/ledger`、`/api/bench` | mock 接口（见下） |
| 其余（含已删的 `/b/`、`/01/`、旧 `/f1/`） | 404 |

**路径纪律（2026-08-06 用户拍板）**：线上路径不许出现 `f1`。那是设计迭代期的实验稿编号
（a/b/c/d1/e1/f1 一路排过来），当初只因页内链接写死才进了白名单，作为对外路径没有意义。
旧路径不做重定向——本站从未公开发布过，没有存量外链要照顾。

**B 版影子首页 2026-08-07 删除**：`--variant b`、`dist/b/`、qa.py 的 B 版用例一并去掉。
它是 A/B 版式取舍期的产物，取舍早已定下，留着就是一份跟着首页改、没人看、
还会被裸 http.server 挂上公网的副本。`qa.py` 现在反过来断言 `dist/b` **不存在**。

### `/api/`：mock 接口（后端仍在开发中）

> **真实后端（引擎的查询层）还在开发中。** 当前 `/api/` 下的全部响应由 `serve.py`
> 直接读构建期生成的 JSON 文件给出，每个响应都带
> `_meta.backend = "mock"`、`_meta.backend_status = "in_development"` 与数据来源文件路径——
> 调用方不必猜自己拿到的是不是真后端的数。

契约是 `docs/design/api-schema-v1.md`，**mock 与未来真后端共用同一份 schema**：
页面与下游只认 schema、不认数据来源，真后端就绪后逐个端点替换实现，页面代码不动。
路线是「A 起步、B 收口」——A：产物仍是纯静态 HTML，构建脚本从契约 JSON 取数；
B：真后端就绪后把「读文件」换成「读服务」，schema 不变。

### 常驻守护

线上以 PM2 守护，进程名 `shijie`：

```bash
pm2 start site/serve.py --name shijie --interpreter /usr/bin/python3 \
    --cwd <REPO_ROOT>
pm2 save                    # 持久化，开机自启已 enabled
pm2 restart shijie          # 改完 dist 后不需要重启（无缓存，直接读文件）
```

端口 20033 是本站点在原开发机上的线上端口；换机部署时按需改 `--port`。

## QA

```bash
python3 site/qa.py                       # 自起 http.server（默认端口 20035，--port 可改）
python3 site/qa.py --report out.json     # 另存机器可读结果
```

**九页 × 1920/1440/390** 实测（首页 + 机构层八页），另抽查脚本轨与批次轨各一条运行的四页
（1440 单视口，精简项）。抽查是必要的：那两轨的页面模型与主展**分的是不同的案**
（无打乱明细、无四道关、一本账多个成员），只测主展等于那两案没人测。
全库 424 页的构建期断言在 `build_runs.py` 里逐页跑过，走查补的是构建期看不见的那半边——
渲染后的 DOM。

全站共用项：零外部请求（浏览器 request 拦截逐条计数，非 grep）、
零横向溢出、最小字号 ≥12.5px、零 JS 报错、禁用词零命中、内嵌宋体真加载
（`document.fonts.check`）、刊头字形在页。

**禁用词全站全表**（三张表在 `desk.py`，qa.py 与五个 build 脚本共用一份）：

| 表 | 内容 | 范围 |
|---|---|---|
| `BAD_PUB` | 技术术语（哈希/回归/固定效应/显著/系数…） | 全站 |
| `BAD_ALL_WORDING` | 措辞禁语（导致/促进/驱动…）+ GOAI | 全站，因果动词到机构层不放宽 |
| `BAD_ALL_STALE` | 已撤下的旧口径数字（1.39 / 1.79 / 148 个 / 0.0044） | 全站，这是口径守卫不是术语守卫 |

**分层 2026-08-06 已被推翻**：机构层受众从「技术审稿人」改回「评委随手翻，看不懂就划走」，
当天五个 build 脚本就全部改走全表。分表结构留在 `desk.py`（哪天真要做技术审稿人版本
可以直接用），但没有任何调用方在用分层了——`qa.py` 里那份分层残留到 2026-08-07 才修掉，
在那之前**构建期禁的词走查这一关是放行的**，两道闸门口径相反。
另有 `assert_no_jargon` 按拉丁串白名单兜底（表外一个标识符都不许上页）。

刊物层专项：地图年表逐年重绘（着墨指纹 ≥5 个不同取值）、地图交互、侧栏 sticky 常驻，
以及首屏定义层——用 `getBoundingClientRect` 实测 `heroTop < defTop < eyeTop < cellTop`。
这条必须实测坐标：定义句写在页面底部一样能让「grep 关键词在不在 HTML 里」通过。

机构层专项（`/run/` 五项，其余三页各有必现串与禁现串）：

1. **回放真在逐条推进**，两条判据并用缺一不可。(a) 1x 播放中途扣下节点引用，结束查
   `isConnected`，身份存活率 ≥95%（拦「每帧 innerHTML 重建」）；(b) 采样 `.ev` 计数
   **单调不减 + 取值数 ≥8 + 首采样 ≤2 + 末采样 == 账本条数**（拦「一次性渲染终态」）。
   只用 (a) 是可规避的：t=0 全渲染再显隐，中途标记的节点全都还连着，照样 100% PASS。
   采样器用 `add_init_script` 从 t=0 挂进页面——回放进视口自播，等 `goto` 返回再采就晚了。
2. **拖拽真生效且能回退**：拖到 seq 19/44/19/32 比对读数，期望值来自 `ledger_data.json`
   里 Python 独立算出的那份，**不在页面里**（写进页面就成了自己考自己）。顺序刻意含一次
   倒拖 44 → 19：「只会累加不会回退」是这类页面最常见的真 bug。
3. **署名分层**：页面 run_id == 账本目录名；抽查的脚本轨页面上不许出现
   「AI 研究员自己」「它自己拿主意」「没人插手」——构建期 `_assert_byline()` 已判，
   走查在渲染后的 DOM 上复判。
4. **哈希链真被重算**：三问——原样能过、强制纯 JS 实现也能过、**把内联账本改一个字必须
   过不了**。第三问是不可规避之处：结论若是构建期烤好的，改数据它不会变脸。
5. **事件类型计数不掺假**：17 类全列，缺席的显示 0，不拿别的 run 凑数。

**改完 `build_runs.py` 必须重跑全量**（不是 `--only`）：qa.py 断言注册表里每一条运行
都有产物，只出一条会以「有 105 条没建出详情页」的形式报出来。

`qa.py` 用系统 `python3` 跑（playwright 在系统 Python 里），构建脚本用 `.venv/bin/python`
（pyarrow / matplotlib 在虚拟环境里）。两边装的东西不一样，混用会报缺包。
截图落 `site/_shots/`（`--shots` 可改；已被 .gitignore 排除，不入库）。依赖 playwright + chromium。

## 数据再生（analysis/）

```bash
python3 site/analysis/make_data.py       # → site/data/data.json
python3 site/analysis/make_words.py      # → site/data/words_data.json
python3 site/analysis/timing_lags.py     # → site/data/timing_data.json
python3 site/analysis/make_map.py        # → site/data/map_data.json（须先有 words_data.json）
```

`make_map.py` 的 X 侧口径逐点复刻 `make_words.py`，并带一条**不可规避对账**：各省逐年汇总
＋无省桶必须等于全国，且 `round(100×提及/城市,1)` 必须逐位等于 `words_data.json` 的 `gov_ext`，
不等即非零退出。地图与目录/头条因此不可能出现两套口径。

- 依赖 `$SHIJIE_REAL_DATA_DIR/`（只读挂载）与本仓库 `shijie.connectors.resset.zones`。
- **输出直接覆盖 `site/data/` 落库版**。全程确定性计算，2026-08-04 落库对账：
  `words_data.json`、`timing_data.json` 复跑输出与落库版**逐字节一致**；`data.json`
  复跑输出与落库版「剔除 robustness / palette / action_panel 三键后」逐字节一致——
  这三个键是编排者会话内后续步骤追加的，生成脚本未存档（溯源缺口，见 make_data.py
  顶部注释），`build_home.py` 断言依赖其中 robustness，**勿用重跑结果直接覆盖落库版**。
- 若复跑出现其它差异，说明底层数据变了，先查数据别改落库版。
- 各脚本顶部注释块记录了原始运行位置与日期。

## 书法字形再生成（glyph.py / mao_study.py）

毛体字库 **FZDaCao-Mao.ttf（方正大草 FZDaCaoS-R-GB，约 11MB）为商用字库、授权口径未定，
不入仓库**；页面用的是提取后的轮廓 `glyphs.json`（提取产物，已入库，日常构建不需要字库）。

再生成时通过环境变量提供字库路径，缺省时报错退出（不静默）：

```bash
SHIJIE_MAO_FONT=/path/to/FZDaCao-Mao.ttf \
SHIJIE_GLYPH_FONTS_DIR=/path/to/ofl_fonts \
python3 site/glyph.py                    # → 覆盖 site/glyphs.json

SHIJIE_MAO_FONT=/path/to/FZDaCao-Mao.ttf \
python3 site/mao_study.py                # → site/_shots/mao-study.{html,png} 选字对比样片
```

`SHIJIE_GLYPH_FONTS_DIR` 指向含 `ZhiMangXing-Regular.ttf`、`MaShanZheng-Regular.ttf`
的目录（Google Fonts OFL 字库，体积原因不随仓库分发）。选字结论（mao-study-K3：简体
「实界」＋描边 3 字库单位）已固化在 `glyphs.json` 的 `mao.chosen`，构建与 QA 都会断言它。

## 内嵌字体（fonts.py）

正文与标题用 **Noto Serif CJK SC（思源宋体）** 子集，构建期内嵌为 base64 `@font-face`，
零外部请求不破。字库取本机 `/usr/share/fonts/opentype/noto/NotoSerifCJK-{Regular,Bold}.ttc`
的 **face index 2**——face 0 是 JP，汉字字形与简体不同（实/数/经），取错构建期会断言失败。

- 子集按页面可见文本生成，两权重合计约 130 KB（woff2），内嵌后约 174 KB。
- 缓存在 `site/_fontcache/`（已 gitignore）；改文案后自动重算，无需手动清理。
- 授权 **SIL OFL 1.1**：允许子集化、嵌入、再分发，须保留版权与许可声明——声明由
  `fonts.py` 从字库 name 表读出写入产物 HTML 注释，构建期断言其在页。
- 字重只用 400/700（字库只有这两个字面，其余值会被浏览器合成加粗），构建期强制。
