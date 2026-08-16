# 编排者独立复跑发现的缺陷（2026-08-09 引擎重建首夜）

按验收纪律，每张卡的 DoD 由编排者独立复跑，实现者报告不作证据。下面是**复跑中查出、实现者报告里没有的**问题。

## 已确认的缺陷

### F1 · 公共域服务把仓库资产按 workdir 解析（卡 P1）

`python -m shijie.service --workdir <非仓库根>` 启动失败：

```
service startup failed: FileNotFoundError: 试验区名单不存在: /tmp/tmp.XXXX/shijie/demo/static/data/pilot_zones.json
```

`pilot_zones.json` 是随包资产，应当从包内定位（`Path(__file__)` 向上），不是从 `--workdir` 拼。卡 P1 自己的测试用仓库根当 workdir，把这条掩掉了。

**后果**：服务只能在仓库根启动。dsh 侧工具插件以子进程方式拉起它时若给了独立 workdir，会直接起不来。

**最小修法**：`pilot_zones.json` 走包内相对路径；`--workdir` 只用于 `rpc_state.sqlite3` 这类运行期状态。

### F2 · 城市对齐把真实缺失误判为脏值（卡 D2）

`build_alignment` 的 `dirty_panel_keys` 返回 `['昌江黎族自治县', '纺织业', '阿勒泰地区']`。

只有 `纺织业` 是脏值（RESSET CINFO 列宽漂移的产物，`firm_id='600630'`，16 行）。`昌江黎族自治县`（海南）与 `阿勒泰地区`（新疆）是**真实地名**，只是公文库确实没有它们的报告，属「真实缺失」而非「脏值」。

**后果**：披露表会把两个正常城市说成数据脏值，是对外表述的事实错误。

**最小修法**：脏值判据改为「归一化后既不在城市表也不在省表，**且**不符合中国政区命名形态」，或直接维护一张已知缺失名单。

### F3 · `resset/loader.py` 的自校验漏掉了列宽漂移（既有缺陷，非本轮引入）

`firm_id='600630'` 的 `city_id` 是 `'纺织业'`、`province` 是一段经营范围文本，共 16 行。`MANIFEST.md` 声称加载器「按字段格式自校验，识别出真正不可信的 3 行并丢弃」——这 16 行漏网了。

**后果**：面板里有 16 行的城市与省份是垃圾值，会静默进入任何按城市分组的统计。

**最小修法**：加载器对 `city_id` / `province` 做政区名形态校验，不符即计数丢弃并留证。

## 已更正的事实错误

### C1 · 「数据受订阅授权限制」是不存在的外部约束

用户 2026-08-09 拍板：真实数据为自购，**完全没有授权红线**；不入仓库是本项目自己的选择（体积与不公开原始数据）。此前记忆中的「CSMAR 版权红线」是错误事实。

本轮已改：
- `shijie/connectors/resset/connector.py` 的 `resolve_data_dir` 报错文案
- `shijie/connectors/resset/__init__.py` 的模块文档字符串

**尚未改（Gate D 待办，本轮受「不动 site/ 构建脚本」约束）**：
- `site/analysis/make_data.py:165`
- `site/e1_build_ref.py:533`
- `<REAL_DATA_DIR>/MANIFEST.md` 第 2.1 节（数据盘上的清单，不在仓库内）

### C2 · 「真实数据没有年报全文」已不成立

`tasks/families/real_pilot_did.yaml` 与 `shijie/connectors/resset/connector.py` 的文档字符串都写着真实数据没有文本、不支持话语层任务。接入年报 MD&A 全文库（58,406 条）与政府工作报告语料（7,297 篇市级 + 759 篇省级）后，两层都能算。

新的话语传导轨见 `tasks/families/gov_discourse_transmission.yaml` 与 `shijie/connectors/linked/`。
`ResSetConnector` 的表述仍然正确——**它自己**确实不提供文本，能力在新的 `LinkedDiscourseConnector` 上。

## 运维事实

### O1 · 同机另一项目的 PM2 崩溃重启循环把根盘写满

本机上与实界无关的另一个 Node 服务陷入崩溃重启循环，重启计数 **173,479**，实时把崩溃栈写进日志，约 25 分钟吃掉 6 GB，导致 `/` 100% 满并阻断本轮工作。

已在用户确认后停掉该进程并截断其日志。**崩溃根因未查**——这属于另一个项目，本轮不越界处理。

另：`~/.codex/sessions/2026/{04,05,06,07}` 共 5.6 GB 已**搬移**（非删除）至 `<DATA_MOUNT>/codex_sessions_archive/` 并软链回原路径，一条不丢。
