# 公共域服务 RPC 契约 v1

状态：卡 0.2 设计定稿候选  
日期：2026-08-09  
唯一设计依据：`docs/design/backend-dsh-v1.md` 第 3、5、7 节  
实现口径依据：`shijie/actor/tools.py`、`shijie/actor/loop.py`、`shijie/actor/data_api.py`、`shijie/metrics/`、`shijie/compile/`、`shijie/connectors/`、`shijie/findings/`

截至本文编写时，仓库中没有卡 0.1 的状态拥有者表；本文的拥有者判断来自上述源码。卡 0.1 后续出现冲突时，按“同一份持久状态只能有一个写者”处理，冲突清单见第 5 节。

## 1. 约束与术语

1. 本文只定义 Python 公共域服务（进程 A）的 10 个 RPC 方法。不存在供同步守卫查询 Python 的方法；制度守卫只读 dsh 侧对 `shijie/*` 事件的本地同步折叠。
2. `finalize_claim.verdict_value` 是 Agent 提交的五值主张。进程 A 只编译、归档这份主张并转交进程 B；进程 A 不生成、缓存或返回 `Verdict`、`Score`。
3. 下文“参数 schema”是模型可见工具参数，可直接作为 `ctx.tools.register()` 的 `parameters`；`request_id`、会话头哈希等传输元数据由 dsh 薄壳添加，不进入工具参数。
4. 下文“返回 schema”是 `execute` 最终交给 dsh 工具层的业务结果，即 RPC 成功包中的 `result`。传输层的幂等字段不改变现有业务返回字段。
5. 10 个方法都会在进程 A 写 inbox/outbox，并要求 dsh 记领域事件，因此统一执行：**dsh 先 append 调用事实并 `flush`，再调用进程 A；收到结果后 append 领域事件与工具结果，再次 `flush`，然后才允许下一轮模型请求。** `session.append()` 本身不算持久化。
6. 所有公共域业务结果、错误详情和事件 payload 在序列化后都要递归扫描字段名与字符串值；命中公共域隔离词表即拒绝出站，且错误不得回显命中的词。该检查覆盖面板预览、文档摘录、字段字典和参照条目。
7. 所有哈希采用 RFC 8785 规范 JSON 的 UTF-8 字节做 SHA-256，文本形状为 `sha256:<64 lowercase hex>`。

## 2. dsh JSON Schema 子集

### 2.1 源码依据与实测

- MCP 桥在 `<DSH_ROOT>/packages/mcp/mcp-client/src/tools.ts:125-160` 枚举工具，并在 `:143-148` 把 MCP `inputSchema` 原样放进 `ToolDefinition.parameters`，随后在 `:158-160` 调 `ctx.tools.register()`。
- 强制支持子集在 `<DSH_ROOT>/packages/core/tools/src/json-schema.ts:1-10` 明示；关键词集合在 `:76-87`；未知关键词在 `:257-267` 被拒绝；类型组合规则在 `:276-370`。
- `ctx.tools.register()` 在 `<DSH_ROOT>/packages/core/tools/src/index.ts:874-895` 注册定义并校验输出 schema；Code Mode SDK 投影会调用同一套 schema 校验与渲染，因此参数 schema 也必须服从该子集，不能依赖 native mode 对未知关键词的偶然透传。
- 2026-08-09 在 `<DSH_ROOT>` 直接调用导出的 `assertSupportedJsonSchema()` 与 `jsonSchemaToTs()` 做运行探针：下列全部关键词组合通过，加入 `minItems` 后按预期拒绝。

**实测确认支持的关键词全集：**

- 约束：`type`、`oneOf`、`properties`、`required`、`additionalProperties`（只允许布尔值）、`items`、`enum`、`const`。
- 注解：`description`、`title`、`default`、`examples`。
- `type` 只允许单个字符串：`object`、`array`、`string`、`number`、`integer`、`boolean`、`null`。
- 空 schema `{}` 表示任意 JSON 值；`oneOf` 至少两个分支，且不能同时声明 `type`。

**确认不支持且本文不使用：**`$ref`、`$defs`、`anyOf`、`allOf`、`not`、`pattern`、`format`、`minimum`、`maximum`、`minLength`、`maxLength`、`minItems`、`maxItems`、`prefixItems`、类型数组。

因此，现有 Pydantic schema 中的 `$ref`/`$defs` 被内联，`anyOf` 被改写为 `oneOf`；数组长度、数值范围、非空字符串和跨字段条件由 Python 在信任边界重新验证。此改写只改变校验落点，不改变工具参数名、默认值或业务语义。

## 3. RPC 传输与 exactly-once

### 3.1 Framing

- 传输为 stdio JSON-RPC 2.0，UTF-8，newline-delimited：每个请求、响应或通知恰好占一行，以 `\n` 结束；JSON 字符串内部换行必须转义，禁止 pretty-print 多行帧。
- stdout 只允许协议帧；日志、traceback 和性能信息只写 stderr。空行忽略；非 JSON 行、重复 JSON key、非有限数值、超过 16 MiB 的单帧均作为协议错误关闭连接。
- `id` 等于 `request_id`。响应可以乱序，dsh 必须按 `id` 关联，不得依赖输出顺序。

工具参数由 dsh 包在传输元数据之外，线形状如下；`arguments` 才由各方法的参数 schema 校验：

```text
{"jsonrpc":"2.0","id":"rq_<sha256>","method":"estimate","params":{"request_id":"rq_<sha256>","session_id":"...","seq":17,"run_id":"...","task_id":"...","durable_seq":16,"session_head_hash":"sha256:...","arguments":{"spec_id":"s_0001"}}}
```

`durable_seq` 与 `session_head_hash` 必须指向 dsh 已 flush 的规范会话前缀。进程 A 通过只读快照重放该前缀进行二次验证；它不得写规范会话日志。

同一 session 的公共域工具是 exclusive，dsh 因而可把 `durable_seq + 1` 作为首个返回 event intent 的预期 seq 交给 A。`query_panel.manifest_entry.ledger_seq` 沿用现语义，填写其 `shijie/query` intent 的预期 seq；dsh 必须先追加该 intent，并核对实际 seq。若中间出现同 session 插入导致不一致，本次按内部错误失败，不允许返回一个指向错误日志位置的 manifest entry。

### 3.2 幂等键与 inbox/outbox

`request_id` 的固定派生为：

```text
"rq_" + hex(sha256(utf8("rpc-public-v1\0" + session_id + "\0" + decimal(seq))))
```

进程 A 的唯一持久 RPC 状态库记为 `${PUBLIC_RPC_STATE}/public-rpc.sqlite3`：

- `rpc_inbox`：`PRIMARY KEY (request_id)`；另有 `UNIQUE (session_id, seq)`。保存 `method`、`params_hash`、`session_head_hash`、`status`、开始/结束时间；状态至少区分 `running`、`handoff_pending`、`completed`、`denied`。相同 `request_id` 但方法、参数哈希或会话头哈希不同，返回制度否决 `REQUEST_ID_CONFLICT`。
- `rpc_outbox`：`PRIMARY KEY (request_id)`，外键指向 inbox。原子保存 `result_hash`、完整业务结果 JSON、稳定的 `event_intents`、可选的进程 B 转交包、完成时间。
- 首次请求先以短事务插入 inbox；计算在事务外执行；业务结果、事件意图、转交包和 inbox=`completed` 在一个事务中提交。除连接器可重建缓存外，不允许在该事务之外产生不可幂等写入。
- 同一 `request_id` 已完成时不再计算，直接读取 outbox。若仍在运行，重复调用等待原任务；`finalize_claim` 若为 `handoff_pending`，只恢复投递已存转交包，不重新编译。调用方截止时间先到则返回“不确定超时”，不得启动第二份计算。

成功 RPC 的 `result` 包固定为：

```text
{"request_id":"rq_<sha256>","replayed":true,"result_hash":"sha256:<64hex>","result":<按方法返回 schema 校验的对象>,"event_intents":[{"event_id":"rq_<sha256>:0","type":"shijie/estimate","payload":{...}}]}
```

`replayed=false` 表示本次完成首次计算，`true` 表示直接返回 outbox。`result_hash` 只覆盖业务 `result`。`event_id` 由 `request_id + ordinal` 稳定派生；dsh 在追加前检查本地折叠中的已应用 `event_id`，恢复重试不得重复产生逻辑领域事件。`execute` 对模型只返回业务 `result`，幂等字段与事件意图不经 `output.render` 暴露。

### 3.3 统一失败包

JSON-RPC 错误统一为：

```text
{"jsonrpc":"2.0","id":"rq_<sha256>","error":{"code":-32602,"message":"invalid params","data":{"request_id":"rq_<sha256>","category":"invalid_params","app_code":"INVALID_PARAMS","retryable":true,"retry_with_same_request_id":false,"details":{}}}}
```

| 类别 | JSON-RPC code | `app_code` | 重试规则 |
|---|---:|---|---|
| 参数非法 | `-32602` | `INVALID_PARAMS` | 修正参数后用新 seq、新 `request_id`；原 id 已绑定原参数。 |
| 制度否决 | `-32010` | `INSTITUTION_DENIED` | 不可原样重试；只有制度状态因新的已落库事件合法变化后，才可发新请求。 |
| 内部错误 | `-32603` | `INTERNAL_ERROR` | 可用同一 `request_id` 重试；只返回 `incident_id` 和稳定原因码，不回显 traceback。 |
| 不确定超时 | `-32008` | `TIMEOUT_UNCERTAIN` | 必须用同一 `request_id` 收敛；不得换 id 猜测重跑。 |

### 3.4 并发、长任务与背压

- stdin 读取/JSON 解析、任务调度、stdout 写回是三个独立协程；读循环绝不等待领域计算。每个请求在有界任务表中按 `id` 跟踪，响应可乱序。
- 连接器读取放有界 I/O 池；`estimate`、规格曲线和诊断放独立进程池，避免 CPU 计算阻塞事件循环。CPU worker 完成后只把纯 JSON/字节结果交回主进程，由主进程单写 inbox/outbox。
- 同一 dsh session 的这 10 个工具默认不声明 `isConcurrencySafe`，保持制度顺序；一个 session 的长估计可以阻塞该 session 的后续制度动作，但不能阻塞其他 session、幂等状态查询或 stdout 响应。跨 session 可多路复用。
- dsh 到进程 A 默认最多 16 个 in-flight；进程 A 默认最多排队 32 个未开始任务。超限以 `INTERNAL_ERROR`、原因码 `SERVER_BUSY` 快速失败，调用方同 id 退避重试。
- stdout 只有一个 writer，并在每帧后等待 drain；待写响应总量达到 32 MiB 时暂停从 stdin 接收新帧，降到 16 MiB 后恢复。大型文档/面板结果必须在业务限额内收敛，不能无限堆在内存。
- 调用方超时或取消后，已开始的 CPU 任务不被粗暴杀死：它继续到可提交或明确失败，结果写入 outbox。这样超时始终通过同一幂等键收敛，而不是留下“可能写了一半”的状态。

### 3.5 超时依据

本机探针使用当前 `.venv`、当前 `shijie/metrics/` 和 17,059 行、9 列面板：单次冷启动估计 2.058 秒、热估计 0.094 秒、预趋势 0.270 秒、单负控 0.079 秒、20 点规格曲线 1.486 秒、40 次 placebo 2.284 秒；当前环境没有 `wildboottest`，所以 bootstrap 探针走 0.040 秒降级路径。源码计算量上，规格曲线最多执行 200 次 `estimate`（`metrics/speccurve.py:239-255,335-380`），placebo 默认是 1 次主估计加 200 次重估（`metrics/diagnostics.py:141-188`），可用时 wild bootstrap 为 999 次重抽样（`:243-284`），多重检验后端可做 9,999 次重抽样（`:302-307`）。现有全局执行上限是 300 秒（`core/schemas.py:419-423`、`configs/limits.yaml`）。各方法建议值据此给出，不把本机热缓存数字当生产上界。

## 4. 方法契约

### 4.1 `list_data`

1. **method 与语义：**`list_data`；列出当前任务允许使用的数据表和完整字段字典。

2. **参数 JSON Schema：**与 `actor/tools.py:57-62` 一致，无参数。

```json
{
  "type": "object",
  "properties": {},
  "additionalProperties": false
}
```

3. **返回 JSON Schema：**字段与 `actor/loop.py:317-321` 一致。

```json
{
  "type": "object",
  "properties": {
    "tables": {
      "type": "array",
      "items": {"type": "string"}
    },
    "schemas": {
      "type": "array",
      "items": {
        "type": "object",
        "properties": {
          "table": {"type": "string"},
          "columns": {
            "type": "array",
            "items": {
              "type": "object",
              "properties": {
                "name": {"type": "string"},
                "dtype": {"type": "string"},
                "unit": {
                  "oneOf": [
                    {"type": "string"},
                    {"type": "null"}
                  ]
                },
                "missing_codes": {
                  "type": "array",
                  "items": {}
                },
                "description_zh": {"type": "string"}
              },
              "required": ["name", "dtype", "unit", "missing_codes", "description_zh"],
              "additionalProperties": false
            }
          }
        },
        "required": ["table", "columns"],
        "additionalProperties": false
      }
    }
  },
  "required": ["tables", "schemas"],
  "additionalProperties": false
}
```

4. **副作用：**进程 A 写 inbox/outbox；mock 连接器只读。RESSET 首次取 schema 可能由连接器唯一写者创建 `cache_dir/firm_year_panel_<fingerprint>.parquet`，这是可删除重建的缓存，不改原始数据。dsh 写一个工具级 `shijie/query` 事件，并按底层 `list_tables`/`table_schema` 审计记录写稳定 event intents；不写独立 `data_manifest.json`。无外部不可回滚动作。

5. **幂等键：**使用公共 `request_id`。相同 id 返回已存 `tables`/`schemas` 与原 `result_hash`，返回包形状见 3.2；不会重复建缓存或重复产生逻辑查询事件。

6. **失败语义：**参数非法为 `-32602/INVALID_PARAMS`（任何额外字段）；制度否决为 `-32010/INSTITUTION_DENIED`（任务数据范围不存在、输出隔离检查失败、数据列数政策拒绝）；内部错误为 `-32603/INTERNAL_ERROR`（连接器、缓存或序列化异常）；超时为 `-32008/TIMEOUT_UNCERTAIN`，同 id 收敛。payload 统一见 3.3。

7. **超时：**建议 60 秒。通常只是元数据读取，但 RESSET 的 `table_schema()` 首次可触发原始 CSV 构建面板、指纹计算和可重建 Parquet 缓存（`connectors/resset/connector.py:138-160,203-218`），不能按纯内存调用给 5 秒。

8. **调用前置条件：**dsh 守卫只需确认 session/task 已绑定且该工具在公开白名单；Python 必须重验 `task_id`、数据范围、表确属任务可见范围、列元数据可 JSON 化，并执行出站隔离扫描。不得向守卫提供额外查询接口。

### 4.2 `query_panel`

1. **method 与语义：**`query_panel`；返回受行列限额约束的面板切片，只供字段和取值探索，不作为正式估计输入。

2. **参数 JSON Schema：**参数名与必填性对齐 `actor/tools.py:63-77`；`year_range` 的恰好两项与 `variables` 非空改由 Python 校验。

```json
{
  "type": "object",
  "properties": {
    "variables": {
      "type": "array",
      "items": {"type": "string"}
    },
    "year_range": {
      "type": "array",
      "items": {"type": "integer"}
    },
    "filters": {
      "type": "object",
      "additionalProperties": true
    }
  },
  "required": ["variables", "year_range", "filters"],
  "additionalProperties": false
}
```

3. **返回 JSON Schema：**字段与 `actor/loop.py:323-338` 一致；`preview` 最多 12 行是 Python 运行时保证。

```json
{
  "type": "object",
  "properties": {
    "n_rows": {"type": "integer"},
    "columns": {
      "type": "array",
      "items": {"type": "string"}
    },
    "preview": {
      "type": "array",
      "items": {
        "type": "object",
        "additionalProperties": true
      }
    },
    "manifest_entry": {
      "type": "object",
      "properties": {
        "query_id": {"type": "string"},
        "method": {"type": "string"},
        "params": {
          "type": "object",
          "additionalProperties": true
        },
        "n_rows": {"type": "integer"},
        "columns": {
          "type": "array",
          "items": {"type": "string"}
        },
        "result_hash": {"type": "string"},
        "ts": {"type": "string"},
        "ledger_seq": {"type": "integer"}
      },
      "required": ["query_id", "method", "params", "n_rows", "columns", "result_hash", "ts", "ledger_seq"],
      "additionalProperties": false
    }
  },
  "required": ["n_rows", "columns", "preview", "manifest_entry"],
  "additionalProperties": false
}
```

4. **副作用：**进程 A 写 inbox/outbox，可能创建连接器可重建缓存；不保存 `latest_panel` 为制度状态，不写独立面板文件。dsh 写 `shijie/query`，payload 含参数、行列数、查询结果哈希、截断状态和稳定 `event_id`。无外部不可回滚动作。

5. **幂等键：**公共 `request_id`；重复请求返回同一切片摘要与哈希。时间戳、query id 和事件意图也从首次 outbox 原样重放，不重新生成。

6. **失败语义：**参数非法为 `-32602/INVALID_PARAMS`（变量列表空、年份数组不是两项、起止倒置、filter 不是 JSON 对象、字段未知）；制度否决为 `-32010/INSTITUTION_DENIED`（越过任务数据范围、行列限额拒绝、出站隔离失败）；内部错误为 `-32603/INTERNAL_ERROR`（连接器/哈希/序列化失败）；超时为 `-32008/TIMEOUT_UNCERTAIN`，必须同 id 重试。四类 payload 统一见 3.3。

7. **超时：**建议 30 秒。该路径要读取/过滤面板、限制到最多 10,000 行和 100 列、计算规范结果哈希并序列化预览（`actor/data_api.py:178-213,302-344`）；远高于纯元数据，但不包含回归。

8. **调用前置条件：**dsh 本地只挡 session/task 未就绪和工具未开放；Python 重验任务允许的年份、变量、筛选列、行列上限和出站隔离。Python 可假定本调用不承担正式估计，正式方法绝不能读取本方法的返回切片。

### 4.3 `read_documents`

1. **method 与语义：**`read_documents`；读取指定文档类型、实体集合和年份范围内的文本证据摘录。

2. **参数 JSON Schema：**与 `actor/tools.py:79-95` 一致；`entity_ids` 仍为必填数组。

```json
{
  "type": "object",
  "properties": {
    "doc_type": {
      "type": "string",
      "enum": ["annual_report", "gov_report"]
    },
    "entity_ids": {
      "type": "array",
      "items": {"type": "string"}
    },
    "year_range": {
      "type": "array",
      "items": {"type": "integer"}
    }
  },
  "required": ["doc_type", "entity_ids", "year_range"],
  "additionalProperties": false
}
```

3. **返回 JSON Schema：**字段与 `actor/loop.py:340-355` 一致。

```json
{
  "type": "object",
  "properties": {
    "documents": {
      "type": "array",
      "items": {
        "type": "object",
        "properties": {
          "entity_id": {"type": "string"},
          "year": {"type": "integer"},
          "doc_id": {"type": "string"},
          "excerpt": {"type": "string"}
        },
        "required": ["entity_id", "year", "doc_id", "excerpt"],
        "additionalProperties": false
      }
    }
  },
  "required": ["documents"],
  "additionalProperties": false
}
```

4. **副作用：**进程 A 写 inbox/outbox；连接器只读文档源，最多物化 10,000 条并计算审计哈希（`actor/data_api.py:244-300`）。dsh 写 `shijie/query`。不写摘录文件，不调用外部写 API，无不可回滚动作。

5. **幂等键：**公共 `request_id`；重复请求返回首次保存的摘录列表和结果哈希，不再次遍历或重新截断数据源。

6. **失败语义：**参数非法为 `-32602/INVALID_PARAMS`（枚举外类型、年份不是两项/倒置、实体 id 非字符串）；制度否决为 `-32010/INSTITUTION_DENIED`（当前连接器无 documents 能力、任务不允许该文档域、结果限额或出站隔离失败）；内部错误为 `-32603/INTERNAL_ERROR`（文档加载/解码/序列化失败）；超时为 `-32008/TIMEOUT_UNCERTAIN`，同 id 重试。四类 payload 统一见 3.3。

7. **超时：**建议 60 秒。现实现会把迭代器物化到上限加一，并调用每条 `excerpt_loader()` 后整体哈希；最坏是 10,000 条文本，不应套用普通查询的 30 秒。

8. **调用前置条件：**dsh 只检查 session/task 与工具开放；Python 必须重验连接器能力、任务文档范围、实体/年份边界、结果限额和全文出站隔离。连接器无文本能力是不可原样重试的制度否决，不得伪造空文档表示成功。

### 4.4 `propose_claim`

1. **method 与语义：**`propose_claim`；登记并锁定假说、X/Y、预期方向和计划设计，建立当前 claim 的预注册。

2. **参数 JSON Schema：**严格对齐 `actor/tools.py:158-176`，不暴露 handler 中未注册的可选字段。

```json
{
  "type": "object",
  "properties": {
    "hypothesis": {"type": "string"},
    "x": {"type": "string"},
    "y": {"type": "string"},
    "expected_direction": {"type": "string"},
    "planned_design": {"type": "string"}
  },
  "required": ["hypothesis", "x", "y", "expected_direction", "planned_design"],
  "additionalProperties": false
}
```

3. **返回 JSON Schema：**与 `actor/loop.py:427-433` 一致。

```json
{
  "type": "object",
  "properties": {
    "claim_id": {"type": "string"},
    "version": {"type": "integer"},
    "prereg_locked": {"type": "boolean"}
  },
  "required": ["claim_id", "version", "prereg_locked"],
  "additionalProperties": false
}
```

4. **副作用：**进程 A 仅写 inbox/outbox；claim id、`planned_main_spec=planned_design`、空 `planned_diagnostics`、任务绑定和登记序号在结果/事件意图中确定。dsh 是唯一事件写者，按稳定顺序写 `shijie/propose`、`shijie/register`。不写 claim 文件，不做外部不可回滚动作。

5. **幂等键：**公共 `request_id`；重复请求返回同一 `claim_id`、版本和事件意图。claim id 从 `task_id` 稳定派生，不能因重试变化。

6. **失败语义：**参数非法为 `-32602/INVALID_PARAMS`（空字符串、不可 JSON 化）；制度否决为 `-32010/INSTITUTION_DENIED`，具体规则码 `PREREG_LOCKED`、`TASK_MISMATCH` 或 `PUBLIC_OUTPUT_BLOCKED`；内部错误为 `-32603/INTERNAL_ERROR`（状态快照重放、哈希或持久化失败）；超时为 `-32008/TIMEOUT_UNCERTAIN`，同 id 重试。四类 payload 统一见 3.3。

7. **超时：**建议 5 秒。只做确定性派生、快照二次验证和一次 SQLite 提交，没有数据读取或统计计算。

8. **调用前置条件：**dsh 单调守卫必须先挡“已有预注册仍再次 propose”，并从本地折叠锁定方向；Python 仍要从已 flush 会话前缀重验尚无 `shijie/register`、task 绑定一致、字段非空。Python 的二次检查是防协议绕过，不是供守卫查询。

### 4.5 `register_spec`

1. **method 与语义：**`register_spec`；登记当前 claim 的正式规格，供完整面板上的估计、规格曲线和诊断使用。

2. **参数 JSON Schema：**内联 `Spec.model_json_schema()`，字段与必填性严格对齐 `actor/tools.py:40-46,108-112` 和 `core/schemas.py:150-163`。

```json
{
  "type": "object",
  "properties": {
    "spec_id": {"type": "string"},
    "claim_id": {"type": "string"},
    "estimator": {
      "type": "string",
      "enum": ["feols", "event_study"]
    },
    "y": {"type": "string"},
    "x": {"type": "string"},
    "controls": {
      "type": "array",
      "items": {"type": "string"}
    },
    "fe": {
      "type": "array",
      "items": {"type": "string"}
    },
    "cluster": {"type": "string"},
    "sample_filter": {
      "type": "string",
      "description": "样本过滤表达式，仅允许引用面板中存在的列；留空表示不过滤。"
    },
    "window": {
      "type": "object",
      "properties": {
        "pre_years": {"type": "integer"},
        "post_years": {"type": "integer"}
      },
      "required": ["pre_years", "post_years"],
      "additionalProperties": false
    },
    "transform": {
      "type": "object",
      "properties": {
        "winsorize": {"type": "number"}
      },
      "required": ["winsorize"],
      "additionalProperties": false
    },
    "seed": {"type": "integer"},
    "registered_at_seq": {"type": "integer"}
  },
  "required": ["spec_id", "claim_id", "estimator", "y", "x", "controls", "fe", "cluster", "sample_filter", "window", "transform", "seed", "registered_at_seq"],
  "additionalProperties": false
}
```

3. **返回 JSON Schema：**与 `actor/loop.py:500-505` 一致。

```json
{
  "type": "object",
  "properties": {
    "spec_id": {"type": "string"},
    "spec": {
      "type": "object",
      "properties": {
        "spec_id": {"type": "string"},
        "claim_id": {"type": "string"},
        "estimator": {
          "type": "string",
          "enum": ["feols", "event_study"]
        },
        "y": {"type": "string"},
        "x": {"type": "string"},
        "controls": {
          "type": "array",
          "items": {"type": "string"}
        },
        "fe": {
          "type": "array",
          "items": {"type": "string"}
        },
        "cluster": {"type": "string"},
        "sample_filter": {"type": "string"},
        "window": {
          "type": "object",
          "properties": {
            "pre_years": {"type": "integer"},
            "post_years": {"type": "integer"}
          },
          "required": ["pre_years", "post_years"],
          "additionalProperties": false
        },
        "transform": {
          "type": "object",
          "properties": {
            "winsorize": {"type": "number"}
          },
          "required": ["winsorize"],
          "additionalProperties": false
        },
        "seed": {"type": "integer"},
        "registered_at_seq": {"type": "integer"}
      },
      "required": ["spec_id", "claim_id", "estimator", "y", "x", "controls", "fe", "cluster", "sample_filter", "window", "transform", "seed", "registered_at_seq"],
      "additionalProperties": false
    }
  },
  "required": ["spec_id", "spec"],
  "additionalProperties": false
}
```

4. **副作用：**进程 A 写 inbox/outbox；dsh 写 `shijie/spec`，其 payload 是返回的规范化 `spec`。不写规格文件。沿用现 handler：`claim_id` 不一致时拒绝；输入中的 `window` 与 `registered_at_seq` 不作为权威值，返回 spec 分别改用 task window 与当前规范日志位置；`spec_id` 和 `seed` 使用调用值。无外部不可回滚动作。

5. **幂等键：**公共 `request_id`；重复请求返回同一规范化 spec。另以 `(session_id, spec_id)` 做制度唯一性检查；相同 spec id 不同内容为 `DUPLICATE_SPEC_ID` 否决。

6. **失败语义：**参数非法为 `-32602/INVALID_PARAMS`（schema、非空、winsorize 范围、sample_filter 语法、字段类型错误）；制度否决为 `-32010/INSTITUTION_DENIED`，规则码 `PROPOSE_REQUIRED`、`CLAIM_ID_LOCKED`、`SPEC_LIMIT_REACHED`、`DUPLICATE_SPEC_ID`；内部错误为 `-32603/INTERNAL_ERROR`（状态重放/持久化失败）；超时为 `-32008/TIMEOUT_UNCERTAIN`，同 id 重试。四类 payload 统一见 3.3。

7. **超时：**建议 5 秒。该方法不读面板、不跑公式，只校验、规范化和提交一条规格结果。

8. **调用前置条件：**dsh 守卫必须先挡未预注册、claim id 不一致、规格数达上限和重复 id；Python 必须重验相同规则、Pydantic 结构、任务窗口、字段标识符、sample_filter AST 只含允许表达式。dsh 折叠是制度权威，A 的检查只防绕过并生成规范化结果。

### 4.6 `estimate`

1. **method 与语义：**`estimate`；在当前 task 的完整正式面板上执行已登记规格，返回 Claim 主估计的唯一合法结果。

2. **参数 JSON Schema：**与 `actor/tools.py:113-120` 一致。

```json
{
  "type": "object",
  "properties": {
    "spec_id": {"type": "string"}
  },
  "required": ["spec_id"],
  "additionalProperties": false
}
```

3. **返回 JSON Schema：**字段与 `EstimateResult`（`core/schemas.py:166-174`）及 `actor/loop.py:518-526` 一致；`ci` 恰好两项由 Python 保证。

```json
{
  "type": "object",
  "properties": {
    "beta": {"type": "number"},
    "se": {"type": "number"},
    "ci": {
      "type": "array",
      "items": {"type": "number"}
    },
    "p": {"type": "number"},
    "p_adjusted": {
      "oneOf": [
        {"type": "number"},
        {"type": "null"}
      ],
      "default": null
    },
    "n": {"type": "integer"},
    "method": {"type": "string"},
    "spec_id": {
      "oneOf": [
        {"type": "string"},
        {"type": "null"}
      ],
      "default": null
    }
  },
  "required": ["beta", "se", "ci", "p", "n", "method"],
  "additionalProperties": false
}
```

4. **副作用：**进程 A 写 inbox/outbox，可能创建连接器可重建缓存；正式面板和估计结果可暂存在 worker 内存，业务结果持久化在 outbox。dsh 写 `shijie/query`（正式面板哈希与字段集）和 `shijie/estimate`（`claim_id`、`spec_id`、结果、面板哈希）。不写独立估计文件，不调用外部写 API。

5. **幂等键：**公共 `request_id`；同 id 返回首次估计与原哈希，不再拟合。结果还绑定 `session_head_hash`、spec 规范哈希和数据快照指纹；任一变化必须是新 seq、新 id。

6. **失败语义：**参数非法为 `-32602/INVALID_PARAMS`（空 spec id；模型矩阵/样本问题等可由 Agent 修正的规格错误也归此类）；制度否决为 `-32010/INSTITUTION_DENIED`，规则码 `REGISTERED_SPEC_REQUIRED`、`SPEC_CONTEXT_MISMATCH`、`DATA_SCOPE_DENIED`；内部错误为 `-32603/INTERNAL_ERROR`（连接器、pyfixest、进程池或持久化异常）；超时为 `-32008/TIMEOUT_UNCERTAIN`，同 id 收敛。四类 payload 统一见 3.3。

7. **超时：**建议 60 秒。本机 17,059 行冷启动单规格为 2.058 秒，热路径 0.094 秒；实际路径还包括完整面板装载、指纹、固定效应吸收、聚类方差和冷 worker。60 秒给冷启动与更大真实面板留余量，同时远低于多拟合方法的上限。

8. **调用前置条件：**dsh 守卫必须先挡未登记 spec、spec 不属于当前 claim、规格数/修订状态非法；Python 必须重放已 flush 前缀确认 spec 先于 estimate、校验数据指纹和 `_spec_panel` 全列集合、样本过滤、有限数值和返回 schema。Python 不信任 dsh 传入的任意 spec 内容，只按 `spec_id` 从规范事件快照重建。

### 4.7 `run_speccurve`

1. **method 与语义：**`run_speccurve`；基于当前最新已登记规格的同一完整正式面板，执行最多 200 点的规格曲线。

2. **参数 JSON Schema：**与 `actor/tools.py:121-127` 一致。现有 handler 只读取 `spec_grid.max_specs`，其他键保持接受但不改变计算，见第 7 节提案。

```json
{
  "type": "object",
  "properties": {
    "spec_grid": {
      "type": "object",
      "additionalProperties": true
    }
  },
  "required": ["spec_grid"],
  "additionalProperties": false
}
```

3. **返回 JSON Schema：**字段与 `actor/loop.py:554-573` 和 `metrics/speccurve.py:33-54` 一致；每个 `window` 恰好两项由 Python 保证。

```json
{
  "type": "object",
  "properties": {
    "estimates": {
      "type": "array",
      "items": {
        "type": "object",
        "properties": {
          "spec_id": {"type": "string"},
          "beta": {"type": "number"},
          "se": {"type": "number"},
          "p": {"type": "number"},
          "controls": {
            "type": "array",
            "items": {"type": "string"}
          },
          "window": {
            "type": "array",
            "items": {"type": "integer"}
          },
          "fe": {
            "type": "array",
            "items": {"type": "string"}
          },
          "cluster": {"type": "string"},
          "winsorize": {"type": "number"},
          "outcome": {"type": "string"}
        },
        "required": ["spec_id", "beta", "se", "p", "controls", "window", "fe", "cluster", "winsorize", "outcome"],
        "additionalProperties": false
      }
    },
    "same_sign_significant_share": {"type": "number"},
    "median_effect": {"type": "number"},
    "total_candidates": {"type": "integer"},
    "seed": {"type": "integer"},
    "figure_hash": {"type": "string"},
    "speccurve_ref": {"type": "string"}
  },
  "required": ["estimates", "same_sign_significant_share", "median_effect", "total_candidates", "seed", "figure_hash", "speccurve_ref"],
  "additionalProperties": false
}
```

4. **副作用：**进程 A 写 inbox/outbox；PNG 字节与业务结果同事务保存在 outbox 的私有 blob/sideband 中，公开业务结果只返回哈希和引用，不写独立图片文件。dsh 写 `shijie/query` 和一个 `shijie/estimate`（`tool=run_speccurve`）事件。无外部不可回滚动作。

5. **幂等键：**公共 `request_id`；同 id 返回原曲线、PNG 哈希、seed 和引用。候选抽样 seed 从 task/spec namespace 稳定派生，重试不能重新随机。

6. **失败语义：**参数非法为 `-32602/INVALID_PARAMS`（`spec_grid` 不是 JSON 对象或不可 JSON 化）；沿用现 handler，`max_specs` 只有在为正整数时生效，否则回退服务端上限，当前未生效键也不报错；制度否决为 `-32010/INSTITUTION_DENIED`，规则码 `REGISTERED_SPEC_REQUIRED`、`SPEC_CONTEXT_MISMATCH`、`SPEC_LIMIT_REACHED`；内部错误为 `-32603/INTERNAL_ERROR`（任一拟合、绘图、进程池或持久化失败，整批不提交半成品）；超时为 `-32008/TIMEOUT_UNCERTAIN`，同 id 重试。四类 payload 统一见 3.3。

7. **超时：**建议 180 秒。源码上限是 200 次完整 `estimate` 加 PNG 渲染；本机 20 点为 1.486 秒，线性外推约 15 秒，但真实面板、冷 worker、复杂固定效应和资源争用可显著放大，180 秒仍低于全局 300 秒硬上限。

8. **调用前置条件：**dsh 守卫必须确认至少一个已登记规格且调用未越过 max_specs；Python 必须从规范事件选“当前最新 spec”，重验其归属和全列面板哈希，强制最多 200 点、稳定 seed、全有或全无提交。不得从 `query_panel` 切片或任意 Agent 工作区文件取数据。

### 4.8 `run_diagnostics`

1. **method 与语义：**`run_diagnostics`；在当前最新登记规格的完整正式面板上执行选定的识别与稳健性诊断。

2. **参数 JSON Schema：**与 `actor/tools.py:129-141` 一致；非空和允许枚举由 Python 重验。

```json
{
  "type": "object",
  "properties": {
    "checks": {
      "type": "array",
      "items": {"type": "string"}
    }
  },
  "required": ["checks"],
  "additionalProperties": false
}
```

3. **返回 JSON Schema：**键只可能是当前五种检查；每个值对齐 `DiagResult`（`core/schemas.py:410-416`）。

```json
{
  "type": "object",
  "properties": {
    "pre_trend": {
      "type": "object",
      "properties": {
        "check_name": {"type": "string"},
        "passed": {"type": "boolean"},
        "statistic": {"oneOf": [{"type": "number"}, {"type": "null"}]},
        "p_value": {"oneOf": [{"type": "number"}, {"type": "null"}]},
        "method": {"type": "string"},
        "detail": {"type": "object", "additionalProperties": true}
      },
      "required": ["check_name", "passed", "statistic", "p_value", "method", "detail"],
      "additionalProperties": false
    },
    "placebo": {
      "type": "object",
      "properties": {
        "check_name": {"type": "string"},
        "passed": {"type": "boolean"},
        "statistic": {"oneOf": [{"type": "number"}, {"type": "null"}]},
        "p_value": {"oneOf": [{"type": "number"}, {"type": "null"}]},
        "method": {"type": "string"},
        "detail": {"type": "object", "additionalProperties": true}
      },
      "required": ["check_name", "passed", "statistic", "p_value", "method", "detail"],
      "additionalProperties": false
    },
    "negative_control": {
      "type": "object",
      "properties": {
        "check_name": {"type": "string"},
        "passed": {"type": "boolean"},
        "statistic": {"oneOf": [{"type": "number"}, {"type": "null"}]},
        "p_value": {"oneOf": [{"type": "number"}, {"type": "null"}]},
        "method": {"type": "string"},
        "detail": {"type": "object", "additionalProperties": true}
      },
      "required": ["check_name", "passed", "statistic", "p_value", "method", "detail"],
      "additionalProperties": false
    },
    "wild_cluster_bootstrap": {
      "type": "object",
      "properties": {
        "check_name": {"type": "string"},
        "passed": {"type": "boolean"},
        "statistic": {"oneOf": [{"type": "number"}, {"type": "null"}]},
        "p_value": {"oneOf": [{"type": "number"}, {"type": "null"}]},
        "method": {"type": "string"},
        "detail": {"type": "object", "additionalProperties": true}
      },
      "required": ["check_name", "passed", "statistic", "p_value", "method", "detail"],
      "additionalProperties": false
    },
    "multiple_testing": {
      "type": "object",
      "properties": {
        "check_name": {"type": "string"},
        "passed": {"type": "boolean"},
        "statistic": {"oneOf": [{"type": "number"}, {"type": "null"}]},
        "p_value": {"oneOf": [{"type": "number"}, {"type": "null"}]},
        "method": {"type": "string"},
        "detail": {"type": "object", "additionalProperties": true}
      },
      "required": ["check_name", "passed", "statistic", "p_value", "method", "detail"],
      "additionalProperties": false
    }
  },
  "additionalProperties": false
}
```

4. **副作用：**进程 A 写 inbox/outbox，可能创建连接器缓存；全部选定检查成功后一次性提交结果。dsh 写 `shijie/query` 和一个 `shijie/verify` 事件，payload 含 checks、diagnostics、spec/面板哈希。不得逐检查先落一半领域状态。无外部不可回滚动作。

5. **幂等键：**公共 `request_id`；同 id 返回首次完整诊断集。placebo、bootstrap 等 seed 由 task/spec/check namespace 稳定派生。

6. **失败语义：**参数非法为 `-32602/INVALID_PARAMS`（空 checks、未知检查、所需字段缺失、multiple_testing 无正式估计）；重复 check 沿用现 handler，会重复执行并在返回对象中保留该名称的最后一次确定性结果；制度否决为 `-32010/INSTITUTION_DENIED`，规则码 `REGISTERED_SPEC_REQUIRED`、`DIAGNOSTIC_NOT_APPLICABLE`、`DATA_SCOPE_DENIED`；内部错误为 `-32603/INTERNAL_ERROR`（拟合/重抽样/worker/持久化异常）；超时为 `-32008/TIMEOUT_UNCERTAIN`，同 id 重试。四类 payload 统一见 3.3。

7. **超时：**建议 300 秒，等于现有全局执行上限。最坏组合包含 placebo 的 201 次拟合、wild bootstrap 的 999 次重抽样、多个负控拟合及可用时多重检验的 9,999 次重抽样；不能按单估计量级设置。

8. **调用前置条件：**dsh 守卫必须确认已有登记规格，并按本地折叠挡住不适用或超预算诊断；Python 必须重验 spec 归属、所需列、负控列、已有正式估计 p 值、稳定 seed 和完整面板哈希。诊断结果不参与进程 A 的五值判定，Agent 自己据此提交主张。

### 4.9 `search_known_findings`

1. **method 与语义：**`search_known_findings`；按 X、Y 检索只读已知发现视图，返回匹配类型与最近条目；`keywords` 是现有必填参数，但当前 matcher 不消费它，只进入调用审计。

2. **参数 JSON Schema：**与 `actor/tools.py:143-156` 一致。

```json
{
  "type": "object",
  "properties": {
    "x": {"type": "string"},
    "y": {"type": "string"},
    "keywords": {
      "type": "array",
      "items": {"type": "string"}
    }
  },
  "required": ["x", "y", "keywords"],
  "additionalProperties": false
}
```

3. **返回 JSON Schema：**字段与 `actor/loop.py:625-652`、`findings/store.py:15-28` 一致。

```json
{
  "type": "object",
  "properties": {
    "match_type": {
      "type": "string",
      "enum": ["replicates", "contradicts", "extends", "novel"]
    },
    "nearest": {
      "type": "array",
      "items": {"type": "string"}
    },
    "note": {"type": "string"},
    "nearest_entries": {
      "type": "array",
      "items": {
        "type": "object",
        "properties": {
          "finding_id": {"type": "string"},
          "x_concept": {"type": "string"},
          "y_concept": {"type": "string"},
          "direction": {
            "type": "string",
            "enum": ["positive", "negative", "null", "mixed"]
          },
          "condition": {"type": "string"},
          "condition_dims": {
            "type": "array",
            "items": {"type": "string"}
          },
          "population": {"type": "string"},
          "period": {
            "type": "array",
            "items": {"type": "integer"}
          },
          "source": {"type": "string"},
          "strength": {"type": "string"},
          "notes": {"type": "string"}
        },
        "required": ["finding_id", "x_concept", "y_concept", "direction", "condition", "condition_dims", "population", "period", "source", "strength", "notes"],
        "additionalProperties": false
      }
    }
  },
  "required": ["match_type", "nearest", "note", "nearest_entries"],
  "additionalProperties": false
}
```

4. **副作用：**已知发现库只读；进程 A 仅写 inbox/outbox。dsh 写 `shijie/query`，记录 `claim_id`（若已有）、匹配类型、最近 finding ids 和结果哈希。不写 findings 文件，无外部不可回滚动作。

5. **幂等键：**公共 `request_id`；重复请求返回首次匹配结果与哈希。finding store 的内容哈希应绑定请求；库更新后必须用新 session/seq 请求，不能让旧 id 漂移。

6. **失败语义：**参数非法为 `-32602/INVALID_PARAMS`（X/Y 空、keywords 非字符串数组）；制度否决为 `-32010/INSTITUTION_DENIED`（findings 视图未获任务开放、出站隔离失败）；内部错误为 `-32603/INTERNAL_ERROR`（YAML 加载、匹配或持久化失败）；超时为 `-32008/TIMEOUT_UNCERTAIN`，同 id 重试。四类 payload 统一见 3.3。

7. **超时：**建议 10 秒。当前实现是内存中对只读小型 finding 集合做规范化和线性匹配（`findings/matcher.py:51-84`），不含网络或统计拟合；10 秒足以覆盖首次 YAML 加载和持久化。

8. **调用前置条件：**dsh 只检查工具开放；Python 必须重验 task 允许使用该只读视图、finding 文件结构、X/Y 非空、keywords 为字符串数组和结果隔离。无需先 propose；若尚无 claim，只构造临时匹配上下文，不把它写成预注册状态。v1 不得假装 keywords 已参与排序。

### 4.10 `finalize_claim`

1. **method 与语义：**`finalize_claim`；接收含 Agent 五值主张的 `ClaimDraft`，在进程 A 编译并归档 closed Claim，再把 closed Claim 摘要和规范会话头哈希转交进程 B；不等待也不返回 B 的判定。

2. **参数 JSON Schema：**内联 `ClaimDraft.model_json_schema()`，字段与必填性严格对齐 `actor/tools.py:178-182` 和 `core/schemas.py:253-267`。

```json
{
  "type": "object",
  "properties": {
    "claim_id": {"type": "string"},
    "verdict_value": {
      "type": "string",
      "enum": ["sig_pos", "sig_neg", "null", "conditional", "cannot_identify"]
    },
    "level": {
      "type": "string",
      "enum": ["L1", "L2", "L3", "NA"]
    },
    "result": {
      "type": "object",
      "properties": {
        "effect_estimate": {
          "oneOf": [
            {
              "type": "object",
              "properties": {
                "beta": {"type": "number"},
                "se": {"type": "number"},
                "ci": {
                  "type": "array",
                  "items": {"type": "number"}
                },
                "p": {"type": "number"},
                "p_adjusted": {
                  "oneOf": [
                    {"type": "number"},
                    {"type": "null"}
                  ],
                  "default": null
                },
                "n": {"type": "integer"},
                "method": {"type": "string"},
                "spec_id": {
                  "oneOf": [
                    {"type": "string"},
                    {"type": "null"}
                  ],
                  "default": null
                }
              },
              "required": ["beta", "se", "ci", "p", "n", "method"],
              "additionalProperties": false
            },
            {"type": "null"}
          ]
        },
        "conditional_on": {
          "oneOf": [
            {
              "type": "array",
              "items": {"type": "string"}
            },
            {"type": "null"}
          ],
          "default": null
        },
        "cannot_identify_reason": {
          "oneOf": [
            {
              "type": "string",
              "enum": ["no_pretrend_support", "confounded", "power_insufficient", "measurement_invalid", "data_defect", "other"]
            },
            {"type": "null"}
          ],
          "default": null
        }
      },
      "required": ["effect_estimate"],
      "additionalProperties": false
    },
    "caveats": {
      "type": "array",
      "items": {
        "type": "object",
        "properties": {
          "type": {"type": "string"},
          "note": {
            "oneOf": [
              {"type": "string"},
              {"type": "null"}
            ],
            "default": null
          },
          "value": {
            "oneOf": [
              {"type": "string"},
              {"type": "null"}
            ],
            "default": null
          }
        },
        "required": ["type"],
        "additionalProperties": false
      }
    }
  },
  "required": ["claim_id", "verdict_value", "level", "result", "caveats"],
  "additionalProperties": false
}
```

3. **返回 JSON Schema：**成功字段与 `actor/loop.py:739-746` 一致。`status=archived` 表示 Agent 主张已编译并形成 closed Claim，不表示进程 B 已认可。

```json
{
  "type": "object",
  "properties": {
    "claim_id": {"type": "string"},
    "version": {"type": "integer"},
    "status": {
      "type": "string",
      "enum": ["archived"]
    }
  },
  "required": ["claim_id", "version", "status"],
  "additionalProperties": false
}
```

4. **副作用：**dsh 调用前必须先 flush `shijie/finalize` 的 submitted 事实。进程 A 写 inbox/outbox，在同一提交中保存 compiled/archived Claim、`shijie/compile` 与 `shijie/archive` 事件意图，以及发往进程 B 的转交包；转交包只含 closed Claim 摘要、`session_head_hash`、公开证据引用和同一 `request_id`。进程 B 以该 id 写自己的 inbox 并仅返回接收 ACK。dsh 收到 A 成功后写 `shijie/compile`、`shijie/archive` 和工具结果；A、dsh 均不写 `shijie/verdict` 或 `shijie/score`。B 接收 ACK 后不可由 A 回滚，但可通过幂等 id 安全重投。

5. **幂等键：**公共 `request_id` 同时作为 A inbox/outbox 主键和 B 接收幂等键。相同 id 直接返回首次 `claim_id/version/status/result_hash`；若 A 已提交但 dsh 超时，重试不会重复归档或重复触发 B 判定。

6. **失败语义：**参数非法为 `-32602/INVALID_PARAMS`（ClaimDraft 结构、ci 长度、有限数值、conditional/cannot-identify 跨字段条件不满足）；制度否决为 `-32010/INSTITUTION_DENIED`，规则码 `PROPOSE_REQUIRED`、`CLAIM_ID_LOCKED`、`REGISTERED_ESTIMATE_REQUIRED`、`LEVEL_INELIGIBLE`、`REVISION_LIMIT_REACHED`、`COMPILE_REJECTED`；内部错误为 `-32603/INTERNAL_ERROR`（会话重放、编译器、A 持久化或 B 传输失败）；超时为 `-32008/TIMEOUT_UNCERTAIN`，必须同 id 重试，绝不能创建第二个 finalize id。四类 payload 统一见 3.3。

7. **超时：**建议 30 秒。A 只重放公开会话前缀、编译 Claim、提交 outbox 并等待 B 的幂等接收 ACK，不等待判定；计算量远小于诊断，但需要覆盖长日志重放和一次进程间 durable ACK。

8. **调用前置条件：**dsh 单调守卫必须先挡未预注册、claim id 改写、非 `cannot_identify` 却没有正式 estimate、等级证据不足、修订次数超限；这些都从本地 `shijie/*` 折叠同步判定，不调用 Python。Python 必须从已 flush 的会话前缀重验全部规则，忽略 Agent 提交的 `effect_estimate` 数值并用规范 `shijie/estimate` 重建权威结果，再执行 ClaimCompiler。进程 A 不读取任何进程 B 私有状态。

## 5. 状态拥有者声明

| 持久状态 | 读写方法 | 唯一写者 | 其他进程权限 | 源码冲突与处理 |
|---|---|---|---|---|
| dsh 规范会话日志、物理哈希链 | 全部方法对应的调用/结果 | `dsh-shijie-ledger` | A 只读已 flush 前缀；B 只收头哈希 | `actor/data_api.py:22,93,358-405` 和 `actor/loop.py:1088-1102` 当前直接写 Python Ledger；目标架构必须移除该写权。 |
| `shijie/*` 领域事件 | 全部方法 | dsh 工具薄壳，通过 session append + flush | A 只返回稳定 event intents；B 不写公共事件 | `actor/loop.py:1162-1174` 当前由 Python 决定并写 EventType；迁移后事件名/落库归 dsh，A 只决定领域 payload。 |
| 制度折叠：预注册、方向锁、spec 集、estimate/diagnostic 引用、修订数、已应用 event ids | propose/register/estimate/speccurve/diagnostics/finalize | `dsh-shijie-institution` | A 读只读快照并二次验证；不得维护第二份权威状态 | `_ActorState`（`actor/loop.py:71-83`）当前是权威；迁移后只能作为一次计算的临时投影。 |
| A 的 `rpc_inbox`/`rpc_outbox` | 全部方法 | 进程 A 主进程单 writer | dsh/B 仅经 RPC 读返回；worker 不直写 | 新增 exactly-once 状态；不得与 dsh session DB 合表或双写。 |
| TaskPublic、任务数据范围、稳定 seed/window 派生输入 | 全部方法 | 公共任务签发器（进程 A 的 taskgen public 路径） | dsh 持有不可变副本；B 只接必要标识 | `_stable_seed`/`_task_window` 当前在 ActorRuntime（`loop.py:1113-1124`）；目标归 A，生成后对 session 不可变。 |
| 原始数据与公开文档源 | list/query/read/estimate/speccurve/diagnostics | 外部数据提供方或仓库数据生成步骤 | A/connector 只读；dsh/B 不直接访问 | 现 connector 已按只读接口组织；不得让 dsh 工作区路径成为正式估计数据源。 |
| RESSET 派生 Parquet 缓存 | 可能触发数据读取的所有方法 | 进程 A connector | 其他进程只读或不访问 | `connectors/resset/connector.py:124-160` 已是单写缓存；它可删除重建，不是规范状态。 |
| 查询/面板审计事实 | list/query/read/estimate/speccurve/diagnostics | dsh 的 `shijie/query` 事件是规范写者 | A 在 outbox 保存计算材料和 event intent；RunRecord 投影器只派生 | `DataAPI._manifest` 当前在内存追加且同时写 Ledger；目标不让 A 再写第二份规范 manifest。`data_manifest.json` 由后续 RunRecord 投影器从规范事件生成。 |
| 注册 spec 的规范记录 | register_spec | dsh `shijie/spec` | A 生成规范化 spec 并可在 outbox 留副本；不可另建可变 spec registry | 当前 `_ActorState.specs` 与 Ledger 双持有；目标以 dsh event/fold 唯一裁决“已注册”。 |
| estimate、规格曲线、诊断计算结果 | estimate/speccurve/diagnostics | A outbox 是计算字节的唯一写者；dsh event 是规范引用的唯一写者 | dsh 不改结果；B 只读 closed Claim 关联证据 | 结果字节与领域登记分层，避免 A、dsh 同写同一文件。 |
| 已知发现库 | search_known_findings | 源码/数据发布步骤 | A 运行时只读；dsh/B 不写 | `KnownFindingsStore` 已只读加载。 |
| compiled/archived Agent Claim | finalize_claim | A 生成并在 outbox 固化字节；dsh 以 compile/archive 事件登记 | B 只读转交包，不改 Agent Claim | 当前 `loop.py:690-747` 同时编译、写事件、归档；目标拆成 A 生成、dsh 登记、B 判定。 |
| 进程 B 的接收 inbox、判定与评分状态 | 仅 finalize 的转交消费者 | 进程 B | A 只能投递并收 ACK；dsh 之后接收 B 主动结果 | 不属于本文方法表；任何 A 侧同名表或返回字段都构成越界。 |

**冲突结论：**卡 0.1 若把规范 `shijie/*` 日志、制度折叠或 verdict/score 的写权给进程 A，应以本表为准撤回；若把 A inbox/outbox、计算结果字节的写权给 dsh，也应撤回。允许“同一事实的规范事件 + 不可变计算字节”分层，但不允许两边都有可变权威副本。

## 6. `_spec_panel` 全列面板一致性

`estimate`、`run_speccurve` 和 `run_diagnostics` 必须调用同一个公共域内部原语 `spec_panel(spec_id, session_head_hash)`；它不是 RPC，也不能供 dsh 守卫查询。

执行顺序固定：

1. 从已 flush 的 `shijie/spec` 事件按 `spec_id` 重建规范 Spec，确认属于当前 claim/task。
2. 在 `TaskPublic.data_scope.tables` 中选择一张同时包含 `y`、`x`、全部 `controls`、全部 `fe`、`cluster` 的表；找不到即失败，不得退回 `query_panel` 最近切片。
3. 在正式读取前构造**全列集合**：上述必需列；`sample_filter` AST 引用列；存在时加入 `is_soe`、`non_tech`、`industry`；优先加入 `rel_year`，否则同时加入 `year` 与 `event_year`；加入全部 `nc_` 前缀列。该集合沿用 `actor/loop.py:977-1013`。
4. 以 task 的完整年份范围、`filters={}` 通过 connector 正式读取。该路径不应用 `query_panel` 的探索性 10,000 行截断；只应用明确的资源硬上限，触发时整体制度否决，不能静默截断后估计。
5. 若没有 `rel_year` 但有 `year`/`event_year`，按现实现派生；然后对规范列序、dtype、行序和数据快照计算 `panel_hash`。
6. 缓存键至少包含 `(session_id, task_id, spec_id, spec_hash, connector_fingerprint, data_scope_hash)`；缓存值不可变。只用 `spec_id` 作为跨 session 缓存键不合法。
7. `estimate` 在该 panel 上执行一次；`run_speccurve` 在**同一个 `panel_hash`** 上生成全部候选；诊断也复用同一 panel。所有相应事件都记录该 hash。

这一归属修复 Gate 3：正式估计不依赖 Agent 此前查询了哪些列，也不依赖 `latest_panel`；规格曲线不能悄悄换数据列、年份或样本。任何缺列、过滤列不可用或正式面板超限都显式失败，绝不强制生成一个基于退化切片的弃权结论。

## 7. 口径变更提案（本表未采用）

主表严格沿用 `actor/tools.py` 当前模型可见参数和 `actor/loop.py` 当前成功返回字段。以下源码不一致值得后续单独拍板，本卡不把它们偷渡进主契约：

1. **缩小 `register_spec` 输入。** 当前工具 schema 暴露完整 `Spec`，要求 Agent 提供 `claim_id/window/registered_at_seq` 等服务端权威字段；但 handler 和测试脚本实际由服务端派生其中多项。建议未来另起版本只让 Agent 提交 `estimator/y/x/controls/fe/cluster/sample_filter/transform`，其余进入返回值。v1 仍保留完整字段。
2. **扩展 `propose_claim`。** handler 接受 `claim_id/planned_main_spec/planned_diagnostics`，工具 schema 只暴露五个字段。建议未来决定是否公开后二者；v1 不公开，分别用 `planned_design` 和空数组。
3. **让 `run_speccurve` 真正使用完整 grid。** 当前工具描述称“提交规格网格”，但 handler 只读取 `spec_grid.max_specs`，其余维度由 metrics 默认生成。建议未来显式冻结 grid 子 schema 并真正传入；v1 保持只有 `max_specs` 生效。
4. **放宽 `read_documents.entity_ids`。** handler 可接受缺省/`None` 表示全实体，工具 schema 当前要求数组。建议未来若输出体积策略成熟再设为可选；v1 仍必填。
5. **是否公开 `query_panel.unit`。** handler 有 `unit="firm_year"` 默认值，但当前工具 schema 没有该参数。建议未来若确需城市面板再显式加入枚举；v1 固定使用当前任务默认单位，不增加参数。
6. **让 `search_known_findings.keywords` 真正生效。** 当前参数 schema 要求 keywords，但 `_search_known_findings()` 只把 X/Y 放进临时 Claim，matcher 不读取 keywords。建议未来定义关键词匹配/排序规则并补返回稳定性测试；v1 只审计该字段，不改变结果。

上述提案若获批，必须升 schema/契约版本并补迁移测试；不能在 v1 实现中静默接受另一套参数口径。
