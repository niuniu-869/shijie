# 冲击发现工作流

## 范围与结论

本工作流只负责把政府工作报告中的噪声候选，经过 dsh 命名归并、公开批次名单核实和机器门槛判定后，写入 `unvetted/<acquisition_id>/`。达不到门槛就是没有找到可进入研究运行的冲击；实现没有阈值参数、环境变量或降级开关。

真实研究仍走 `scripts/run_task.py -> shijie/actor/loop.py`，不经过本发现会话。发现资产在独立审核和用户确认前始终是 `unvetted`。

## 候选抽取

`shijie/discovery/candidates.py` 直接复用 `GovReportStore.iter_documents()` 和 `city_align.normalize_city()`，逐篇读取市级报告原文。句子及字符位置不做清洗：

- `sentence` 是原文的连续切片；`char_offset` 是该句首字符在全文中的零基偏移。
- `raw_phrase` 是触发词前固定字符窗加触发词的原文切片；`phrase_offset` 记录其句内位置。
- `stated_year` 是句内离候选最近的 `19xx/20xx 年（度）`；抽不到为 null。
- `report_year` 独立保留，不把句内年份冒充报告年份或官方处理年份。

固定触发词为「试点、示范、综合改革、先行区」。固定过滤规则只丢弃：长度小于 2、长度大于 12、纯数字，以及以「个、地、其、该、等、上述」开头的短语。抽取完成必须打印接受数、丢弃数和分原因计数。字符窗故意不承担政策命名，边界切错由后续模型归并，不能靠继续堆正则假装解决。

真实库命令：

```bash
env -u DEEPSEEK_API_KEY .venv/bin/python -m shijie.discovery.candidates \
  --data-dir "<REAL_DATA_DIR>/gov_report" \
  --out "/tmp/shock-candidates.parquet"
```

## 三条机器门槛

阈值是 `shijie/discovery/gates.py` 的模块级常量，不接受调用方覆盖：

| 判据 | 常量 | 固定阈值 |
|---|---|---:|
| 覆盖 | `MIN_DISTINCT_CITIES` | 30 个有官方年份的不同城市 |
| 交错 | `MIN_DISTINCT_TREATMENT_YEARS` | 3 个不同官方处理年份 |
| 可核实 | 无数值开关 | 每条城市政策记录都有公开 HTTP/HTTPS 来源，且 URL、sha256、`raw/` 文件三者一致 |

来源是 `docs/design/v1.1-plan.md` 第 4 节中用户拍板的可用性门槛。判定返回 `GateDecision` 和逐项 `GateFailure`，包含 observed、required、shortfall、具体消息及未核实城市清单。29 个城市、2 个处理年份、缺 1 条来源都会明确报出相应数字。

总覆盖与门槛覆盖分开记录：`coverage_city_count` 是完整候选表中匹配任一
`raw_phrase` 的不同城市数；`official_year_city_count` 只数
`first_year_official` 非空的城市，并由它执行 30 城门槛。短语展开得到 40 城、
但只有 12 城能从官方名单读到年份时，必须不通过并明确报告「有官方年份的城市只有
12 个」。空年份不参与交错年份计数，也绝不以报告年份填补。

## 双源年份

最终主表主键为 `policy_name + city_normalized`，同时保存：

- `first_year_text`：该城市被归入该政策的最早报告年份。
- `first_year_official`：公开批次名单给出的官方处理年份。
- `stated_year`：证据句自己写出的年份，作为第三个可追溯字段，不覆盖前两者。
- `year_mismatch`：前两列均存在且不相等时为 true。

所有不一致行另写 `tables/year_differences.csv`，不会在归并时取平均、替换或静默删除。命令行摘要同时打印可比较城市中的不一致条数、分母和不一致率。

## 取证式落库

`shijie/discovery/acquire.py` 先写网页快照，再执行门槛：

```text
<out-root>/<acquisition_id>/
  raw/source_*.txt
  tables/discovered_shocks.csv
  tables/year_differences.csv
  tables/gate_results.csv
  derived/*.csv
  evidence.jsonl
  MANIFEST.json
  manifest.json
```

`raw/` 写入的是 `web_fetch` 返回给会话的原样 UTF-8 字节；写入过程不 strip、不换行转换、不重编码第二次。`evidence.jsonl` 逐条登记稳定的 `source_id`、请求 URL、重定向后 URL、sha256、抓取时间、字节数、状态码、截断标记和相对路径。城市政策表保存 `official_source_id`，把每行官方年份指回同一来源记录；门槛会联合核对 source id、URL、sha256，并重新读取 `raw/` 计算 sha256。

现有 `engine/scripts/vet_dataset.py` 的固定契约是大写 `MANIFEST.json` 和 `derived/`。因此 `tables/` 是本工作流的表目录，`derived/` 保存完全相同的字节供现有评分器读取；小写 `manifest.json` 与大写文件内容相同，供本卡显式 `dry_run` 检查。没有修改评分器契约。

## dsh 会话

`engine/scripts/discover_shocks.py` 固定使用 `engine/configs/discovery.cordis.yml`。真实模式会：

1. 读取完整候选表，按短语的城市覆盖与出现数排序；每个短语只抽 12 个城市样本给模型识别，样本不参与最终覆盖计算。
2. 要求模型用 `web_search` 找批次名单，并对采用的每个来源调用 `web_fetch`。找不到官方批次名单就不返回该政策。
3. 从会话 `tool/call`、`tool/result.meta.sources` 和 `web_fetch` 返回块取证，不从模型叙述反推 URL 或内容。
4. 检查每个 `request/header` 的运行时工具面严格等于规定的 10 个，并检查 `<available_skills>`。
5. 模型只返回 `policy_name`、归并后的 `raw_phrases`、一个官方来源、城市官方年份映射、可核实的统一默认年份和批次映射，不返回逐候选 assignment。
6. 程序拿 `raw_phrases` 回完整候选表展开所有匹配城市；同一政策同一城市保留最早文本证据，官方年份只取城市映射或有官方依据的统一默认值。模型没给到的年份保持 null。
7. 对确定性展开后的城市表运行三条门槛并落库。给模型看的 12 行样本上限不限制这一步，单个短语即使覆盖 50 或 142 城也会完整展开。

模型返回契约：

```json
{
  "policies": [{
    "policy_name": "政策全名",
    "raw_phrases": ["候选短语甲", "候选短语乙"],
    "official_source": "https://example.gov.cn/list",
    "first_year_official_by_city": {"临沂": 2009},
    "default_first_year_official": null,
    "batch_by_city": {"临沂": "第一批"}
  }]
}
```

真实模式不读取 `.env`，由编排者显式提供 API key。固定干跑完全不启动 dsh、不联网：

```bash
env -u DEEPSEEK_API_KEY .venv/bin/python "engine/scripts/discover_shocks.py" \
  --dry-run --out-root "/tmp/shock-discovery" --max-policies 1
```

干跑固定生成 30 个城市、3 个官方年份和 1 条双源年份差异，且两个 manifest 都显式写入 `"dry_run": true`。

## 研究运行锁定边界

本卡不能修改 `shijie/actor/` 或 `shijie/core/schemas.py`，所以“新数据不得进入已锁定运行”尚未在真实研究轨机械实现，当前只有 `engine/skills/data-acquisition/SKILL.md` 的规则。

当前取证点如下：

- `shijie/actor/data_api.py:142` 在 `DataAPI.__init__` 把 `connector.manifest()` 复制进 `_manifest`。
- `shijie/actor/loop.py:553` 的 `AgentRuntime._propose_claim` 建立预注册；`shijie/actor/loop.py:589` 把它写入锁定状态。

需要编排者接线：给 `DataAPI` 增加锁定快照指纹和 `_assert_snapshot_unchanged()`；在 `_propose_claim` 成功锁定时调用 `DataAPI.lock_snapshot()`；在 `list_tables`、`table_schema`、`fetch_panel`、`fetch_events`、`fetch_documents` 的底层读取前比较当前 `connector.manifest().snapshot_fingerprint` 与锁定值，不一致就拒绝当前运行并要求新建运行。检查应覆盖连接器实际读取入口，不能只比较最终归档的 `data_manifest.json`。

研究组合的离线边界已经结构性满足：`engine/scripts/verify_dod.py` 的 `research` 工具面只有 8 个离线工具，`web_search` / `web_fetch` 只属于 `discovery` 档。因此研究轨不存在“提交主张后继续联网”的可用工具，不再实现无调用点的时序闸门。
