# 实界 SHIJIE

**一个让 AI 做实证研究、但不许它自己宣布对错的科学环境。**

Apache-2.0 · Python ≥ 3.11 · 默认路径不需要真实数据，也不需要商业 API 密钥

## 架构

实界把真实世界做成 AI 的科学环境：任务生成器混合下发仿真实任务与带隐藏答案的半合成真值任务，研究 Agent 在可插拔数据连接器上自由查询、设计、执行和修订，并把每次正式主张写入链式哈希账本；检查器负责反馈，Oracle 与真实轨审计负责裁决，最终留下可评分、可追溯、可重放的五值结论。AI 可以提出规律，但不能自行宣布对错。

## ⚠️ 数据不随本仓库开源

**本仓库不含任何真实数据。** 代码、方法、判定规则、运行账本全部开源；数据本身不开源。这是本项目自己的选择——体积，以及不公开原始数据。

**仓库里没有的（三个真实数据源，需自备）**

| 数据源 | 内容 | 环境变量 |
|---|---|---|
| RESSET 上市公司库 | 企业标识与年度财务比率（商业订阅，项目方自购） | `SHIJIE_RESSET_DIR`、`SHIJIE_FIRM_PANEL_PARQUET` |
| 年报 MD&A 语料 | 上市公司管理层讨论与分析全文 | `SHIJIE_MDA_DB` |
| 市级政府工作报告库 | 2002–2025 年地方政府工作报告全文 | `SHIJIE_GOV_REPORT_DIR` |

以上路径统一可由 `SHIJIE_REAL_DATA_DIR` 派生，见 [`.env.example`](.env.example)。**未配置时连接器明确报错，不静默降级成假数据。**

**仓库里有的（都不是真实数据）**

- `data/mock_v1/fingerprint.json` — 合成面板的哈希指纹基线。面板本身（四张 parquet）不入库，由 `panelgen` 按固定 seed 生成，见下方「快速开始」第 2 步。
- `shijie/findings/data/` — 参照库 8 条 `strength=fixture` 合成示例条目，**非真实文献**。
- `shijie/demo/static/data/` — 省级地理边界、试验区名单（科技部公开批复）等公开数据。
- `site/data/` — 站点事实源：运行账本与聚合统计。账本记录的是**事件流与列名**（如 `QUERY` 请求了哪些列），不含任何行级数据。
- `tests/fixtures/` — 测试夹具，全部合成。

**派生产物的边界**：站点与文档只呈现聚合统计与方法，不展示可识别到具体公司的财务数值；加载器的列白名单刻意停在第 27 列，个人信息字段（董秘、法人代表等的姓名电话邮箱）不读取、不落盘、不展示。完整口径见 [docs/disclosure.md](docs/disclosure.md)。

**一个例外，特此说明**：`site/data/ledger/` 下两份账本的错误消息里留有生成当时的工作目录路径。账本是链式哈希证据，**改内容就断链**，因此原样保留未做脱敏改写。

## 快速开始

默认路径使用 scripted Actor 与合成轨，不需要真实数据，也不需要商业 API 密钥。

**1. 装环境**

```bash
git clone https://github.com/niuniu-869/shijie.git
cd shijie
python3 -m venv .venv
. .venv/bin/activate
pip install -e .
```

**2. 生成合成面板**（仓库只存指纹，面板本身不入库；固定 seed，一次即可）

```bash
make mock-data        # 等价于 python -m shijie.connectors.mock.panelgen --seed 42 --out data/mock_v1
```

四张表的**数据内容**由 seed 完全决定，与环境无关；但 `fingerprint.json` 记的是 parquet 的**文件字节** sha256，会随 pyarrow 版本变化，重新生成后可能与仓库内的基线指纹不同——这不影响复现，连接器的指纹是运行时现算并写进 `run.yaml` 的。跳过这一步会看到 `FileNotFoundError: mock 数据目录缺少文件`。

**3. 跑起来**

五个公开入口如下。`make run` 会打印可供回放的 `run_id`；下面的 shell 片段也会自动选取刚生成的单任务运行。`make demo` 启动 demo 后端（默认 `http://127.0.0.1:30030`），按 `Ctrl-C` 停止——demo 后端只提供 `/api/*` 与 `static/{data,fixtures}` 静态服务（访问 `/` 返回 404，不伪装 200）。页面层由独立的静态刊物承载：**「实界智库」要报体站点**源码在 `site/`、构建产物 `site/dist/` 已入库（clone 后免构建可预览），预览与验收方式见 [site/README.md](site/README.md)，设计规格见 [docs/design/site-spec-v3.md](docs/design/site-spec-v3.md)。端口约定：后端 30030 / 站点预览 20035。

```bash
make tasks
make run
make scoreboard
RUN_ID="$(basename "$(ls -dt runs/run_* | head -n 1)")"
make replay RUN_ID="$RUN_ID"
make demo
```

`make tasks` 只生成 20 个公开任务，不启动 Agent、裁决或评分；可用 `N=2 SEED=7 make tasks` 覆盖默认数量和 seed。`make run` 以 seed 42 和 scripted Actor 跑一条默认真值任务。完整复现命令见 [docs/reproduce.md](docs/reproduce.md)，商业端点与结果边界见 [docs/disclosure.md](docs/disclosure.md)。

## 数据轨边界

环境有两条数据轨，**默认是合成轨**。

**合成轨（默认，`--connector mock`）**：真值流使用 mock 协变量面板加已知 DGP 注入，由 Oracle 硬评分；“仿真实”流在同一面板上不注入真值，只验证预注册、规格路径审计、诊断和分级制度能够完整运行，不验证科学结论。半合成对照沿用 Monte Carlo 与 LaLonde（1986）一类评估传统；此阶段把真实协变量也临时仿真，DataConnector 接口与真值机制保持不变。我们不声称 mock 与真实数据不可分辨。参照库当前也仅含 8 条 `strength=fixture` 的合成示例条目，未录入真实文献。

**真实轨（`--connector resset`，2026-08-03 起）**：接入 RESSET 上市公司数据（5,672 家企业 × 2008–2023，66,218 行企业—年度面板），处理组来自科技部公开批复的国家新一代人工智能创新发展试验区名单。该轨**只跑 real_track**——真实数据没有注入真值，因此不参与 truth_track 的 FDR 与陷阱识破计分，Benchmark 五臂数字仍全部来自合成轨。真实数据**不随本仓库分发**（见上文「数据不随本仓库开源」），也不下载或清洗真实年报（该数据源无全文，`fetch_documents` 显式抛错）。使用者须自备副本并设置 `SHIJIE_RESSET_DIR`。数据边界、能力缺口与口径限制见 [docs/disclosure.md](docs/disclosure.md) 的「真实上市公司数据接入」一节。

## 运行边界：哪些部分开箱可跑

| 部分 | 开箱可跑 | 说明 |
|---|---|---|
| 合成轨全链路（`make tasks/run/scoreboard/replay`） | ✅ | 无需数据与密钥。`replay` 的哈希链校验每次都过，位级重执行有已知偶发失败（十次一到两次，碰到重跑即可），见 [docs/reproduce.md](docs/reproduce.md) |
| 静态站点预览（`site/dist/` 已入库） | ✅ | clone 后免构建 |
| 测试套件 `pytest` | ✅ | 须先跑 `make mock-data`；需真实数据、历史 run 或 dsh 的用例自动 skip |
| 真实轨（`--connector resset`） | ❌ | 需自备三个真实数据源 |
| LIVE Actor / Guard | ❌ | 需 DeepSeek 与 Moonshot 密钥，见 `.env.example` |
| `engine/`（dsh 主进程链路） | ❌ | 依赖未公开发行的 dsh 运行时，见下 |

**关于 `engine/`**：该目录是把研究循环搬到 dsh 主进程上的接缝层——插件（`engine/plugins/`）、配置与编排脚本全部开源，但它们的宿主 dsh 运行时（`@deepseek-ai/dsh-tools`）不是公开发行包，外部环境无法直接 `npm install` 起来。`DSH_ROOT` 默认指向仓库同级的 `../dsh`。**没有 dsh 不影响主链路**：合成轨、真实轨与站点都走 Python 侧（`shijie/actor/loop.py`），与 `engine/` 无关。
