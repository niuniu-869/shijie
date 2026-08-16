"""三库合流：企业财务面板 × 年报 MD&A 话语 × 政府工作报告话语。

这个模块存在的理由是一句已经过时的注释。`tasks/families/real_pilot_did.yaml`
的开头写着「真实数据没有年报全文，话语层/行为层打分无从计算」——2026-08-09
接入 MD&A 全文库与政府工作报告语料后，两层都能算了。

合流后的面板是 `gov_discourse_transmission` 任务族的底座：同一个自变量
（政府话语），同一套固定效应，只切换结果层，就能把「说做落差」摆出来。

三条口径，改之前先读完理由：

1. **「说」用提没提到，不用词频。** 年报平均长度 2020→2021 涨了 33%；
   且 MD&A 库 2010–2023 在约 33,800 字处硬截断（实测：2021–2023 的字符
   长度直方在 32,000–33,999 档堆了 4,683 条，34,000 以上只有 1 条，
   36,000 以上 0 条；2024 起换了来源，36,000 以上有 4,143 条）。
   词频会被长度与截断双重污染，是非只在「该词只出现在截断点之后」时才漏。
   词频列仍然算出来，但只作稳健性，不作主设定。

2. **无形资产比率不进结果变量。** 该口径 89–92% 是土地使用权。

3. **四个直辖市的政府报告在 province_reports 里**，取用时标 `gov_source_level`，
   不许混进市级口径不作声明。
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pandas as pd

# 政策概念词族。三族共用一套构造，保证跨概念可比——这是「四词推广」的前提。
#
# 命名必须与词表实际抓到的东西一致，不能拿领头词给整族命名。
# 2026-08-14 在 47,568 条 2010–2023 年报正文上逐词实测：
#
#   族名                     命中全样本   领头词自己   不含领头词却被判入该族
#   specialized_innovation    89.9%      专精特新 10.8%      88.0%
#   digital_economy           53.1%      数字经济  7.1%      86.7%
#   green_transition          30.9%      碳中和   11.1%      64.0%
#
# 「研发投入」一个词就出现在 84.3% 的年报里——原来的 `specialized_innovation`
# 实际测的是「提没提研发」，不是专精特新政策话语，两者不是一回事；
# `digital_economy` 同理，真正撑起命中率的是「数字化 / 大数据 / 人工智能」。
# 这两族因此改名为词表真正覆盖的构念。`green_transition` 保留原名：
# 四个词（碳中和 / 碳达峰 / 绿色低碳 / 节能减排）都确实是绿色转型词汇，只是偏宽。
CONCEPT_WORDS: dict[str, tuple[str, ...]] = {
    "digital_technology": ("数字经济", "数字化", "智能制造", "人工智能", "大数据", "工业互联网"),
    "green_transition": ("碳中和", "碳达峰", "绿色低碳", "节能减排"),
    "rnd_innovation": ("专精特新", "研发投入", "技术创新"),
}

# 每族名下真正抓的构念，写给人看，随 coverage_report 一路传到模型眼前。
CONCEPT_GLOSS: dict[str, str] = {
    "digital_technology": "数字化与智能技术披露（含数字经济、数字化、智能制造、人工智能、大数据、工业互联网；「数字经济」本身只占该族 13.3%）",
    "green_transition": "绿色低碳与节能披露（含碳中和、碳达峰、绿色低碳、节能减排；「碳中和」本身只占该族 36.0%）",
    "rnd_innovation": "研发与技术创新披露（含专精特新、研发投入、技术创新；「专精特新」本身只占该族 12.0%，不能当作专精特新政策话语）",
}


def concept_dictionary_hash() -> str:
    """词表内容的哈希。词表一改，指纹就变，历史结论不会被静默地当成同口径。"""

    material = "\0".join(
        f"{name}\x1f" + "\x1f".join(words)
        for name, words in sorted(CONCEPT_WORDS.items())
    )
    return "sha256:" + hashlib.sha256(material.encode("utf-8")).hexdigest()

# 政府话语领先企业一年：t 年的报告写在年初，影响的是企业当年的年报（次年披露）。
# 实测口径与 site/ 上已发布的结论同源，改这个数要同步改站点。
GOV_LEAD_YEARS = 1

# MD&A 截断判据。阈值取 33000 而不是 33800：触顶记录的字符数在 33,3xx–33,8xx
# 之间散布，不是单一值，取 33000 能把整个悬崖罩住而不误伤正常长文。
MDA_TRUNCATION_CHARS = 33_000
MDA_TRUNCATION_LAST_YEAR = 2023


def coverage_caveats(truncated_share: float) -> list[str]:
    """返回无论现建还是读缓存都必须公开的数据口径限制。"""

    return [
        "「说」按提没提到计，不按词频：年报平均长度 2020→2021 涨 33%，"
        f"且 MD&A 库 {MDA_TRUNCATION_LAST_YEAR} 年及以前在约 33,800 字处硬截断。",
        f"被截断样本占本面板 {truncated_share:.1%}；词频列只作稳健性，不作主设定。",
        "无形资产比率不作结果变量：该口径 89–92% 是土地使用权。",
        "概念族按词表命中判定，族名不等于领头词：`rnd_innovation` 里「专精特新」"
        "只占该族 12.0%，真正撑起命中的是「研发投入」（占全样本 84.3%）；"
        "`digital_technology` 里「数字经济」只占 13.3%。用二值 says 列衡量"
        "「有没有谈某政策」会严重高估——`rnd_innovation` 命中 89.9% 的年报。",
        "本面板对年报做 left join：结果变量不取自年报文本时，样本不因年报缺失而缩小；"
        "取 mda_* 列的规格会因缺失自然掉行，两类规格的 n 不同是预期行为。",
        "企业话语不作自变量：会说的企业本来就在扩张，说→做是同期相关不是因果。",
        "四个直辖市的政府报告取自省级库，行内以 gov_source_level 标记。",
        "注册地为当前口径，迁址企业的城市归属可能错误。",
        "真实数据没有注入的已知效应，只能驱动合规裁决，不参与识破类计分。",
    ]


@dataclass(slots=True)
class LinkReport:
    """合流的可核查记录。任何一步丢了多少行，都要说得出来。"""

    panel_rows: int
    panel_firms: int
    panel_cities: int
    mda_matched_rows: int
    gov_matched_rows: int
    final_rows: int
    final_firms: int
    final_cities: int
    year_range: tuple[int, int]
    truncated_share: float
    unmatched_cities: list[str] = field(default_factory=list)
    dirty_city_keys: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "panel_rows": self.panel_rows,
            "panel_firms": self.panel_firms,
            "panel_cities": self.panel_cities,
            "mda_matched_rows": self.mda_matched_rows,
            "gov_matched_rows": self.gov_matched_rows,
            "final_rows": self.final_rows,
            "final_firms": self.final_firms,
            "final_cities": self.final_cities,
            "year_range": list(self.year_range),
            "row_coverage": round(self.final_rows / max(self.panel_rows, 1), 4),
            "truncated_share": round(self.truncated_share, 4),
            "unmatched_cities": self.unmatched_cities,
            "dirty_city_keys": self.dirty_city_keys,
        }


def count_concepts(text: str) -> dict[str, int]:
    """一段正文里三族概念各出现多少次。词表是唯一来源，别在别处再写一份。"""
    return {concept: sum(text.count(word) for word in words) for concept, words in CONCEPT_WORDS.items()}


def reduce_documents(rows: Iterable[tuple[Any, int, str, int]], prefix: str) -> pd.DataFrame:
    """把 (key, year, text, chars) 流式归约成话语列，**正文不留在内存里**。

    MD&A 全库 3.87 GB。早先的版本让调用方先 `pd.read_sql` 把正文全读进来
    再算，实测直接把进程 OOM 掉了。归约必须发生在读的那一刻。

    prefix 决定列名前缀：`mda`（企业年报）或 `gov`（政府工作报告）。
    刻意不用 `firm` 作前缀——那会和主键 `firm_id` 撞名，merge 时报
    「column label not unique」。前缀取数据来源名，键取实体名，互不越界。
    """
    records: list[dict[str, Any]] = []
    key_name = "firm_id" if prefix == "mda" else "city_name"
    for key, year, text, chars in rows:
        text = text or ""
        counts = count_concepts(text)
        record: dict[str, Any] = {
            key_name: key,
            "year": int(year),
            f"{prefix}_chars": int(chars if chars else len(text)),
        }
        for concept, count in counts.items():
            record[f"{prefix}_{concept}_says"] = 1 if count > 0 else 0
            record[f"{prefix}_{concept}_count"] = count
        records.append(record)
    frame = pd.DataFrame(records)
    if frame.empty:
        return frame
    for concept in CONCEPT_WORDS:
        frame[f"{prefix}_{concept}_per_10k"] = (
            frame[f"{prefix}_{concept}_count"] / frame[f"{prefix}_chars"].clip(lower=1) * 10_000
        )
    return frame


class LinkedPanelBuilder:
    """把三个真实数据源合成一张可估计的企业—年度面板。

    刻意不实现 `DataConnector`：那个接口按「一个数据源一个连接器」设计，
    而这里是三源合流的派生产物。公共域服务把它当一张额外的表暴露，
    连接器接口保持不动（开闭原则：扩展靠新增，不改已有签名）。
    """

    name = "linked_panel"
    version = "0.1.0"

    def __init__(
        self,
        *,
        panel: pd.DataFrame,
        mda_mentions: pd.DataFrame,
        gov_mentions: pd.DataFrame,
        gov_source_levels: pd.DataFrame,
        normalize_city: Any,
    ) -> None:
        """
        参数全部是**已经归约过**的 DataFrame——正文绝不进这里。
        取数与归约归连接器（用 `reduce_documents`），合流归本类，职责不混。

        panel          需要列 firm_id / year / city_id，以及结果变量列。
        mda_mentions   `reduce_documents(..., "mda")` 的产物，含 mda_chars。
        gov_mentions   `reduce_documents(..., "gov")` 的产物。
        gov_source_levels  列 city_name / year / source_level。
        normalize_city 城市名归一化函数，由 documents.city_align 提供。
        """
        self._panel = panel
        self._mda = mda_mentions
        self._gov = gov_mentions
        self._gov_levels = gov_source_levels
        self._normalize_city = normalize_city
        self._built: pd.DataFrame | None = None
        self._report: LinkReport | None = None

    def build(self) -> pd.DataFrame:
        if self._built is not None:
            return self._built

        panel = self._panel.copy()
        panel["city"] = panel["city_id"].map(self._normalize_city)

        mda = self._mda.copy()
        mda["mda_is_truncated"] = (
            (mda["year"] <= MDA_TRUNCATION_LAST_YEAR) & (mda["mda_chars"] >= MDA_TRUNCATION_CHARS)
        ).astype("int8")
        mda_cols = ["firm_id", "year", "mda_chars", "mda_is_truncated"] + [
            column for column in mda.columns if column.startswith("mda_") and column not in {"mda_chars", "mda_is_truncated"}
        ]
        # **left 而不是 inner**：政府话语是处理变量的来源，必须有；年报只在
        # 结果变量真的取自年报文本时才需要。2026-08-14 实测，原来的无条件 inner
        # 把样本从约 60,000 行砍到约 39,000 行（丢 35%），而 MD&A 可得性与企业
        # 规模、上市年限、披露质量相关——这是一层选择，不是随机缺失。后果实测：
        # 三条被报成「精确零」的融资端关系，去掉这层筛选后全部变成显著负相关
        # （最强的一条 p<0.0001）。用 left 之后，取 mda_* 列的规格会因为 NaN
        # 自然掉行，不取的规格拿到完整样本，各得其所。
        merged = panel.merge(mda[mda_cols], on=["firm_id", "year"], how="left")
        mda_matched = int(merged["mda_chars"].notna().sum())

        gov = self._gov.merge(self._gov_levels, on=["city_name", "year"], how="left")
        gov["city"] = gov["city_name"].map(self._normalize_city)
        gov_cols = ["city", "year", "gov_chars", "source_level"] + [
            column for column in gov.columns if column.startswith("gov_") and column != "gov_chars"
        ]
        # 同城同年可能有多份（省级与市级），按城市—年度取一份：
        # 有市级取市级，只有省级（直辖市）才用省级，来源层级如实记录。
        gov = gov.sort_values("source_level").drop_duplicates(["city", "year"], keep="first")
        gov = gov[gov_cols].rename(columns={"source_level": "gov_source_level"})
        # 政府话语领先一年。
        gov["year"] = gov["year"] + GOV_LEAD_YEARS

        merged = merged.merge(gov, on=["city", "year"], how="inner")

        panel_cities = set(panel["city"].dropna())
        gov_cities = set(self._gov["city_name"].map(self._normalize_city).dropna())
        unmatched = sorted(panel_cities - gov_cities)
        # 面板里混进了非城市的脏值（RESSET CINFO 的列宽漂移漏过了加载器自校验），
        # 显式报出来，不静默丢弃。
        dirty = [key for key in unmatched if key in {"纺织业"} or len(key) > 12]

        self._report = LinkReport(
            panel_rows=len(panel),
            panel_firms=int(panel["firm_id"].nunique()),
            panel_cities=int(panel["city"].nunique()),
            mda_matched_rows=mda_matched,
            gov_matched_rows=len(merged),
            final_rows=len(merged),
            final_firms=int(merged["firm_id"].nunique()),
            final_cities=int(merged["city"].nunique()),
            year_range=(int(merged["year"].min()), int(merged["year"].max())),
            # 截断率只在真有年报的行上算——left join 之后 NaN 行不该拉低它。
            truncated_share=float(merged["mda_is_truncated"].mean(skipna=True))
            if merged["mda_is_truncated"].notna().any()
            else 0.0,
            unmatched_cities=unmatched,
            dirty_city_keys=dirty,
        )
        self._built = merged.reset_index(drop=True)
        return self._built

    @property
    def link_report(self) -> LinkReport:
        if self._report is None:
            self.build()
        assert self._report is not None
        return self._report

    def fingerprint(self) -> str:
        frame = self.build()
        digest = hashlib.sha256()
        digest.update("\0".join(map(str, frame.columns)).encode("utf-8"))
        digest.update(pd.util.hash_pandas_object(frame, index=False).values.tobytes())
        return f"sha256:{digest.hexdigest()}"

    def coverage_report(self) -> dict[str, Any]:
        """覆盖与口径限制。这些话必须一路传到模型眼前，不许在渲染层被吞掉。"""
        return {
            "connector": self.name,
            "connector_version": self.version,
            "snapshot_fingerprint": self.fingerprint(),
            "link_report": self.link_report.as_dict(),
            "concepts": {name: list(words) for name, words in CONCEPT_WORDS.items()},
            "concept_gloss": dict(CONCEPT_GLOSS),
            "concept_dictionary_hash": concept_dictionary_hash(),
            "gov_lead_years": GOV_LEAD_YEARS,
            "caveats": coverage_caveats(self.link_report.truncated_share),
        }


def build_from_paths(
    *,
    panel_path: str | Path,
    mda_mentions: pd.DataFrame,
    gov_mentions: pd.DataFrame,
    gov_source_levels: pd.DataFrame,
    normalize_city: Any,
) -> LinkedPanelBuilder:
    """便捷入口：面板走 parquet，两个话语源由调用方归约好后传入。"""
    return LinkedPanelBuilder(
        panel=pd.read_parquet(panel_path),
        mda_mentions=mda_mentions,
        gov_mentions=gov_mentions,
        gov_source_levels=gov_source_levels,
        normalize_city=normalize_city,
    )


__all__ = [
    "CONCEPT_GLOSS",
    "CONCEPT_WORDS",
    "GOV_LEAD_YEARS",
    "concept_dictionary_hash",
    "LinkReport",
    "LinkedPanelBuilder",
    "MDA_TRUNCATION_CHARS",
    "build_from_paths",
    "coverage_caveats",
    "count_concepts",
    "reduce_documents",
]
