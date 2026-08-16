# 图表规格 v1（`site/charts.py` 的事实源）

日期：2026-08-07 ｜ 状态：**已实现并落库**

本文是站点图表层的约定。它有两个读者：

1. **写页面的人**——各 build 脚本从这里取形状，不再手写 SVG；
2. **系统里的 Agent**——将来它要自己出一张图，吐一份本文描述的 JSON 就行，
   不必碰任何页面代码，也**绕不开**下面那套校验。

第二条是这一层存在的理由。图表若写死在 build 脚本里，Agent 想出图就得改代码；
写成声明式规格，它只需要产出数据。

---

## 1. 一句话用法

```python
import charts

spec = {"mark": "bar", "title": "它做过哪几类动作",
        "items": [{"label": "查数据", "value": 22, "source": "type_counts.QUERY"}]}

ch = charts.render(spec, facts=ledger_data)   # facts 是事实源那份 dict
BODY   += ch.html                             # 图（内联 HTML，零外部请求）
ALLOWED |= ch.numbers                         # 图上的数字自动登记进白名单
```

`render` 返回 `Chart(html, numbers, mark)`。`numbers` 是这张图**数据派生**的可见数字集合，
交给各 build 脚本的数字白名单。图题与图注里的数字**不在其中**——那两处是编者自己写的话，
照旧逐条登记出处。否则「自动登记」就成了「随便写个数都能上页」。

规格可以是 dict，也可以是 JSON 字符串（Agent 侧多半直接给字符串）。

---

## 2. 不可规避之处：溯源

**每一个数据点必须带 `source`**，那是它在事实源里的点分路径。`render(spec, facts=…)`
会逐个把路径解出来跟规格里的值比，对不上就抛 `SpecError`，构建当场失败。

```python
{"label": "查数据", "value": 22, "source": "type_counts.QUERY"}
```

多字段的标记（`dotrange` 的 value/lo/hi、`slope` 的 a/b）用 dict 分别给路径：

```python
{"label": "它算出来的", "value": -0.004836, "lo": -0.011378, "hi": 0.001706,
 "source": {"value": "estimate.beta", "lo": "estimate.ci.0", "hi": "estimate.ci.1"}}
```

路径支持字典键与列表下标：`estimate.ci.0`、`arms.2.n_tasks`、`diag_detail.placebo.betas`。

所以图上的数不可能是手写的：**要么解得出、跟事实源一个字不差，要么这一页构建不出来。**
`facts=None` 时跳过核对，那只给单元测试和 Agent 侧预览用；站点构建一律传 `facts`。

---

## 3. 八种标记

标记是**闭集**。认不出的 `mark` 当场抛错，不静默跳过——页面上留个空洞比报错难查得多。

| mark | 用什么时候 | 关键字段 |
|---|---|---|
| `bar` | 类目 × 一个量 | `items[{label,value,source}]`、`head`、`accent` |
| `dotplot` | 几条线 × 几个指标（小倍数） | `panels[{title,lo,hi,items[]}]`、`require_n` |
| `dotrange` | 一个点估计加它的范围 | `items[{label,value,lo,hi}]`、`zero` |
| `slope` | 两个时点之间谁涨谁跌 | `items[{label,a,b}]`、`left_label`、`right_label` |
| `swimlane` | 一条序列按类别摊成几条道 | `n`、`lanes`、`events`、`spans`、`cursor_id`、`events_source` |
| `chain` | 定长序列逐环点亮 | `n`、`n_source`、`box_id` |
| `coverage` | 二维（库 × 年）有没有 | `cols`、`rows[{label,cells,source}]` |
| `strip` | 一堆数摊成一排，标出其中一根 | `values`、`actual`、`tail`、`p`（见下） |

通用可选字段：`title` 图题、`note` 图注、`fmt` 值的格式串（如 `"{:.2f}"`）、
`accent` 点名哪几项用朱砂。

### 三个标记自带额外强制

**`dotplot` 的 `require_n`**：打开后每一项**必须**带 `n` 并显示出来。成绩单那条
「臂间数字必须与其样本量同现」的红线，在图这边由渲染层兜住，不靠自觉。

**`swimlane` 的铺满校验**：序列位置 `0..n-1` 必须每个都有事件，缺口即抛错。
缺口会被读成「这几步没记账」，那是最不该出的误解。

**`strip` 的 `tail` 与 `p`**：

- `tail` 必须显式给（`low` / `high` / `abs`），没有默认值。同一堆数按「比它更低的有几个」
  数出来是 7，按「绝对值比它更大的有几个」数出来是 21，两个数都对，
  但页面上只要出现另一套就是同页两套口径。
- 给了 `p` 与 `p_source`，本标记会**用自己数出来的尾部反推那个 p**，对不上即构建失败。
  判据取自引擎 `shijie/metrics/diagnostics.py`：`p = min(1, 2 × 单侧尾部)`，
  单侧尾部 = (计数 + 1) / (n + 1)。**图上画的和账本里记的必须是同一次计算。**

---

## 4. 形制约束（为什么图长这样）

图继承机构层档案体，下面每一条都由 `desk.py` 的构建断言强制，不是风格偏好：

- **文字一律是 HTML，SVG 只画标记。** 站里三条机器判据（最小字号 ≥12.5px、
  可见文本零拉丁标识符、数字白名单）扫的都是 HTML 文本；把标签塞进 SVG `<text>`
  这三条会一起失效，而且 SVG 里的字随 viewBox 缩放，390 视口上必然掉到 12.5px 以下。
  八种标记里只有 `slope` 真需要 SVG（要画斜线）。
- **标记是方块与线，没有圆点。** `border-radius` 只许为 0（无卡片纪律），
  圆点得靠 SVG，而那又违反上一条。方块与文武线本来也是这一档的形制。
- **朱砂稀缺。** 只给「要看的那一个」，由规格里的 `accent` 点名，不按数值大小自动挑。
  各 build 脚本的朱砂白名单从 `charts.ZHU_SELECTORS` 并进去，**那份是从 CSS 现算的**，
  不手抄。
- **零外部资源**、字重只 400/700、`transition` 只落在 `opacity` / `background` 一类属性上。

### 一个已经踩过的坑

跨行的竖线（零线、区间底纹、回放游标）要横向对齐轨道列、纵向跨过所有行。
直接定位得写 `calc(var(--x) * (100% - 9em) / 100%)`，而 **CSS 的 calc 不许除以百分比**，
那一句会被整条丢掉：线不出现，构建照样成功。

所以这类元素一律走**覆盖层**——一层与数据行共用同一套网格列的绝对定位容器，
把标记放进它的第二列，百分比于是直接落在轨道上，一处 calc 都不需要。
`charts.py` 里的 `.ovl` / `.ovt` 就是它。

---

## 5. Agent 怎么用

将来系统里的 Actor 要自己出图时，让它产出规格而不是产出 HTML：

```json
{
  "mark": "dotrange",
  "title": "三种设定下算出来的数",
  "fmt": "{:.4f}",
  "zero": true,
  "items": [
    {"label": "第二版设定", "value": -0.004836, "lo": -0.011378, "hi": 0.001706,
     "accent": true,
     "source": {"value": "estimate.beta", "lo": "estimate.ci.0", "hi": "estimate.ci.1"}}
  ]
}
```

要点：

1. **`source` 不是可选的。** Agent 报不出出处的数，本层不给画。
2. **认不出的 `mark` 直接失败。** 想要新形状就往 `charts.py` 加一种，别在别处手画一张。
3. `charts.py` **不 import 站点里的任何东西**，engine 侧可以直接引用。
4. 渲染失败抛的是 `charts.SpecError`，与别的异常分开，Agent 侧可以据此重试或改口。

---

## 6. 自检

```bash
python3 site/charts.py
```

八种标记各渲一张，并证明两件事：溯源判定拦得住手写的数、认不出的标记不会被静默放过。
