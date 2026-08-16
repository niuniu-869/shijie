# Dataset Profile 契约与运行时注入

## 决策

dataset profile 由连接器生成，并在 Actor 第一轮调用模型前写入系统提示词的 `<dataset_profile>` 段。

选择开局注入而不是只放进 `list_data`，理由是：方法说明书的规格模板要求按 role、measurement、variation 选列；Agent 在加载 skill 时就必须看到字段角色和已知缺陷，不能先猜到要调用哪个探索工具。

profile 使用规范 JSON 排序后计算 sha256。Actor 同时写一条 `EXEC` 账本事件：

```json
{
  "tool": "dataset_profile",
  "status": "prepared",
  "dataset_id": "<connector>@<version>",
  "sha256": "sha256:<64 hex>",
  "rows": 0,
  "entities": 0,
  "periods": 0
}
```

提示词标签上的 sha256、账本 payload 和 profile 规范 JSON 的实算值必须逐位一致。

⚠️ **复核这个哈希时有一道坑，编排者实测踩过一次**：

`<dataset_profile>` 标签里**渲染出来的那段 JSON 不是被哈希的那串字节**。
渲染用的是 `json.dumps` 的默认分隔符（`", "` / `": "`，带空格），
而 `DatasetProfile.sha256()` 哈希的是**规范形式**（`separators=(",", ":")` + `sort_keys=True`）。
直接对着提示词里看到的正文算 sha256 会得到一个对不上的值——这不是哈希错了，是复核方式错了。

正确的复核方式是**先 `json.loads` 再按规范形式重新序列化**：

```python
canon = json.dumps(json.loads(body), ensure_ascii=False, separators=(",", ":"), sort_keys=True)
assert declared == "sha256:" + hashlib.sha256(canon.encode("utf-8")).hexdigest()
```

实测（运行 `run_20260810T055547014641Z_s42_96b06c8f`）：
账本 `4cf5a629…` = 提示词声明值 = 规范 JSON 实算值；而按原样正文算是 `9c310731…`。

**注意这与 `SKILL` 事件的约定不同**：skill 的 sha256 哈希的是 **lstrip 后的正文原文**，
对着看到的文字直接算就对得上。同一份账本里有两种约定，复核前先看清是哪一种。

另外：profile 是**按任务作用域现算**的，不是整个数据集的。同一个连接器，
任务筛选不同 → `rows` / `layer_counts` 的末层 / sha256 都不同
（本例任务作用域 `rows=34692`，连接器全量是 `39578`）。**离线复算时必须复现同一个任务作用域。**

## 封闭枚举

`shijie/connectors/profile.py` 定义三个封闭枚举，连接器不得自由发明字符串。

| 字段 | 允许值 |
|---|---|
| role | `entity`、`time`、`geo`、`sector`、`outcome`、`treatment`、`control_candidate`、`excluded` |
| measurement | `binary`、`count`、`ratio`、`intensity`、`text_length`、`categorical` |
| variation | `continuous`、`discrete`、`staggered_event`、`none` |

## 数据结构

profile 至少包含：

- dataset_id：连接器名与版本。
- rows、entities、periods、period_range：当前连接器向任务暴露的面板规模。
- columns：每列的 name、role、measurement、variation、unit、description。
- known_defects：一句缺陷说明和 impact_direction。
- layer_counts：逐层名称、行数、相对上一层删除数和筛选规则。
- saturation：饱和列、起止期、判据、年度最高频值占比区间。

`dataset_profile(sample_filter="...")` 会在连接器当前面板上重新执行筛选，并追加 sample_filter 层。筛选表达式变化后 rows、entities、periods 与 layer_counts 同步变化，不能复制旧报告数字。

## 连接器职责

- mock：公开合成面板的字段角色，明确其只用于流程与方法验证。
- resset：公开当前企业年度面板角色，披露注册地非时点、公司信息行校验、结果变量时序和无形资产口径问题。
- linked：公开三库合流字段角色，披露企业侧主测量、文本截断及向零偏、无形资产口径、潜在处理后财务结果、注册地错配、直辖市来源层级和政府二值测量饱和。

`DataConnector.dataset_profile()` 提供保守的通用后备实现，避免测试连接器和第三方连接器因新增契约立刻失效；三个内置连接器都覆盖该方法并给出领域口径。

## Skill 静态检查

`engine/scripts/check_skills.py` 从三个内置连接器声明的 profile 列名集合做反向检查：

- 任一 skill 出现具体连接器列名即失败，并打印文件、行号和命中列。
- `_calibration/` 不参与扫描。
- role、measurement、variation 的占位值必须属于封闭枚举。
- estimator 必须来自当前 `Spec` 契约。
- planned_diagnostics 只能使用五个已实现诊断。
- 工具与 skill 引用必须真实存在。
- 每份正文必须保留四个小节，正文 80–150 行。

## 既有 20 条方法规则迁移表

| # | 既有规则 | 去数据集化后的所在位置 |
|---:|---|---|
| 1 | 制度化负控不可用时，登记同 X 换 Y 的手工负控规格并以编号和 p 值记账 | `design-panel-fe-ols`、`design-continuous-exposure` 的“必做诊断清单” |
| 2 | 任一 wild bootstrap fallback 都记为未执行，不得写通过 | `design-panel-fe-ols`、`design-continuous-exposure`、`robustness-suite` 的“必做诊断清单” |
| 3 | 多重检验必须使用冻结的完整主假说 p 向量，辅助规格不进入该族 | `design-panel-fe-ols`、`robustness-suite` 的“必做诊断清单” |
| 4 | `null` 与 `cannot_identify` 申报 NA；普通 FE 的 `conditional` 未获 L1 前也申报 NA | `design-panel-fe-ols`、`design-continuous-exposure` 的“必做诊断清单” |
| 5 | 二值提及也可能漏掉截断点后的首次出现，必须做排除缺陷记录的敏感性 | `design-panel-fe-ols`、`design-continuous-exposure` 的“适用条件”和“必做诊断清单” |
| 6 | controls 默认空；只有明确先于处理的滞后候选才可加入 | `design-panel-fe-ols` 的“规格模板” |
| 7 | 最终报告源层、链接层、任务筛选、完整案例和固定效应样本的逐层 n | `design-panel-fe-ols` 的“必做诊断清单” |
| 8 | sample_filter 必须显式写任务期上下界，不能依赖上游切片 | `design-panel-fe-ols` 的“规格模板” |
| 9 | 方法门槛数字未跑出前不得 `propose_claim` | `design-panel-fe-ols`、`design-continuous-exposure` 的“适用条件” |
| 10 | X 为连续暴露时必须同时加载连续暴露 skill，并执行前置项和地区趋势闸门 | `design-panel-fe-ols` 的“否决条件” |
| 11 | 制度化负控未执行时使用唯一固定措辞，禁止“未否决”等改写 | `design-panel-fe-ols`、`design-continuous-exposure` 的“必做诊断清单” |
| 12 | 不引用工具返回的 `p_adjusted`，由 Agent 对冻结向量自行校正 | `design-panel-fe-ols`、`robustness-suite` 的“必做诊断清单” |
| 13 | 外推必须固定限制到完成链接并进入估计层的实体期观测 | `design-panel-fe-ols` 的“必做诊断清单” |
| 14 | 缺陷敏感性同时报告两组 beta、p、n 和变化百分比；变化超过 30% 禁止弱化措辞 | `design-panel-fe-ols` 的“必做诊断清单” |
| 15 | 负控 p<0.10 必须立即加载冲击发现；主估计为 null 时只有一个固定措辞例外 | `design-continuous-exposure` 的“必做诊断清单” |
| 16 | 地区特定趋势用“地区指示 × 中心化时间”逐列生成，并报告参照组和变化幅度 | `design-continuous-exposure` 的“否决条件” |
| 17 | t+1 前置项 p 在 0.10–0.20 时进入边缘区，结论降为趋势敏感的探索性相关 | `design-continuous-exposure` 的“否决条件” |
| 18 | 主假说族只含各运行预注册主规格；单运行校正只能标为下界 | `design-panel-fe-ols`、`robustness-suite` 的“必做诊断清单” |
| 19 | 企业覆盖率、跨期行覆盖率、任务期行覆盖率分别定义和报告 | `design-panel-fe-ols` 的“必做诊断清单” |
| 20 | 匹配与未匹配样本做处理前标准化均值差；绝对值超过 0.25 时限制外推 | `design-panel-fe-ols` 的“必做诊断清单” |

