# dsh Web 组合

## 组合边界

`engine/configs/shijie.cordis.yml` 是生产研究组合，保持离线，规定工具面严格为 8 个：

```text
bash, read, write, edit, list_data, query_panel, read_documents, skill
```

`engine/configs/discovery.cordis.yml` 只服务冲击发现支线，规定工具面严格为 10 个：

```text
bash, read, write, edit, list_data, query_panel, read_documents, skill,
web_search, web_fetch
```

发现组合没有替代或扩张生产研究组合。`verify_dod.py` 默认按 `research` 清单验收；验收发现组合时必须显式传 `--tool-profile discovery`，也可用 `--expect-tools` 提供一次性的完整清单。

## Web 包与配置

包名和版本直接取自 `<DSH_ROOT>/packages/web/*/package.json`：

| 包 | 版本 | 职责 |
|---|---:|---|
| `@deepseek-ai/dsh-web` | `0.0.1` | `ctx.web` 搜索与抓取服务 |
| `@deepseek-ai/dsh-web-search-deepseek` | `0.0.1` | DeepSeek 原生搜索 provider |
| `@deepseek-ai/dsh-web-fetch-local` | `0.0.1` | 匿名公共 HTTP(S) 抓取 provider |
| `@deepseek-ai/dsh-tool-web` | `0.0.1` | 向模型注册 `web_search` 与 `web_fetch` |

DeepSeek 搜索走 `https://api.deepseek.com/anthropic/v1`，模型为 `deepseek-v4-flash`，单次 provider 请求最多使用原生搜索 5 次。它读取 `DEEPSEEK_API_KEY`，不读取聊天补全使用的 `DEEPSEEK_BASE_URL`。

发现组合显式固定以下工具层配额，不依赖默认值：

| 配额 | 值 | 理由 |
|---|---:|---|
| `searchMaxResults` | `10` | 给冲击发现保留足够候选来源，同时限制证据面大小 |
| `searchTimeoutMs` | `30000` | 搜索失败在 30 秒内明确结束 |
| `fetchTimeoutMs` | `30000` | 与搜索预算一致，避免单页长期占用会话 |
| `fetchMaxOutputChars` | `200000` | 保留上游工具的有界完整输出上限 |

`web-fetch-local.timeoutMs` 也固定为 `30000`，使 provider 与工具层预算一致。当前 `link-dsh.mjs --check` 已确认上述四个包都已链接进 `engine/node_modules`，因此本次不需要改链接脚本或重写 `engine/dsh-link.json`。

## 首帧修复

旧实现进入 `dsh-shijie-tools.apply()` 后，第一处 `await` 是本地 skill 发现。JSON-RPC 前门可以在该 Promise 完成前收到 `initialize`，所以首条 `request/header` 只能看到已经同步注册的 5 个基础工具，且系统提示词没有 `<available_skills>`；skill 发现和 3 个实界工具完成后才生成第二条完整 header。

修复包含两层：

1. `dsh-shijie-tools` 在第一次 `await` 之前同步注册 3 个实界工具，并先注册一个动态 skill 目录段。目录发现尚未完成时，该段仍包含 `<available_skills>` 包装；发现完成后，同一 provider 输出完整目录。
2. `shijie.cordis.yml` 与 `discovery.cordis.yml` 都把 `@deepseek-ai/dsh-jsonrpc` 放在组合末尾。前门开放时，前面的同步工具和提示词 provider 已经发布；发现组合的两个 web 工具也已经注册。

没有修改 dsh core 或 `agent-loop`。`verify_dod.py` 现在枚举全部 `request/header`，逐条检查工具面和 skill 目录，失败时报告具体 `seq`、多出项和缺少项。

## 编排者 Smoke

脚本只接受启动环境中显式设置的 key，不读取仓库 `.env`，也不会伪造搜索结果：

```bash
.venv/bin/python engine/scripts/smoke_web.py \
  --config engine/configs/discovery.cordis.yml \
  --query "<一句中文查询>"
```

脚本创建唯一的 `engine/.web-smoke-sessions/<UTC run id>/`，运行一次 dsh 会话并要求模型恰好调用一次 `web_search`。输出包括：

- 每条 `request/header` 的 `seq` 和工具名单；
- `web_search` 的结构化入参与 `meta.sources` 条数；
- 每条来源的 URL、结构化结果块 SHA-256 和工具结果事件时间；
- 规范 `session.jsonl` 与同目录 `web-evidence.jsonl` 的路径。

`web-evidence.jsonl` 每行保留 `session_id`、`call_id`、`query`、`url`、`sha256`、`fetched_at` 和完整结构化来源块。验收工具面可继续运行：

```bash
.venv/bin/python engine/scripts/verify_dod.py \
  <session.jsonl> --tool-profile discovery
```
