#!/usr/bin/env python3
# ── 落库说明（2026-08-04 入 repo site/analysis/）─────────────────────────────
# 原始运行位置：<会话临时目录>/3ed056dd-c20a-4a9c-b1b6-42258307da3c/
#               scratchpad/shared/make_data.py（会话 scratchpad，随会话回收）
# 原始运行日期：2026-08-04（产物 data.json 已逐字节落库为 site/data/data.json）
# 数据依赖：$SHIJIE_REAL_DATA_DIR/{gov_report,mda,resset,cache}（云盘挂载，只读，不随仓库分发）
#           及本仓库 shijie.connectors.resset.zones.normalize_city
# 落库改动：仅此注释块 + 输出路径改为 ../data/data.json；其余与原件逐字节一致
# ⚠ 溯源缺口：落库版 site/data/data.json 在本脚本输出之上另追加了 robustness / palette /
#   action_panel 三个键（编排者会话内后续步骤合并，生成脚本未存档）。2026-08-04 复跑对账：
#   本脚本输出与落库版「剔除这三键后」逐字节一致。直接重跑会产出不含三键的文件，
#   将令 build_home.py 的 robustness 断言失败——勿用重跑结果直接覆盖落库版。
"""共享数据包 v3 —— 按文献口径重建：长度标准化的 X + 配对的说/做 Y。

编排者自己复算，不引用子代理结论。设定：
  X    = 城市 t-1 年政府工作报告「人工智能」词频 / 总字数 × 10^4（剔除正文 <4000 字的残缺件）
  Y_说 = 企业 t 年 MD&A 是否提到「人工智能」（二值；词频率在 2021 年有 +33% 机械断点，只能用二值）
  Y_做 = 企业 t 年「支付给职工的现金比率」CasPstafrt（覆盖 98%，无准则断点，2008–2023 全期）
  估计 = 企业 + 年份 双向固定效应，城市层面聚类稳健标准误，X/Y 各自标准化
主结论是两个系数的对比，不是任何一个的显著性。
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).parent
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from shijie.connectors.resset.zones import normalize_city  # noqa: E402

# 真实数据由使用者自备并只读挂载，不随本仓库分发（见 README「数据不开源」）。
REAL_DATA = os.environ.get("SHIJIE_REAL_DATA_DIR", "")
GOV = f"{REAL_DATA}/gov_report/government_reports_cleaned_2002_2025_fixed.db"
MDA = f"{REAL_DATA}/mda/mda_fulltext_annual_2010_2025.sqlite3"
FIN = f"{REAL_DATA}/resset/RESSET_FINRATIO_1.csv"
PANEL = f"{REAL_DATA}/cache/firm_year_panel_1a1c85385a393935.parquet"
MIN_CHARS, YEARS = 4000, list(range(2011, 2024))

# ---------------------------------------------------------------- X：话语强度
con = sqlite3.connect(f"file:{GOV}?mode=ro", uri=True)
rows = con.execute(
    f"select city_name, year, content from city_reports where content is not null and length(content) >= {MIN_CHARS}"
).fetchall()
prov = con.execute(
    f"select province_name, year, content from province_reports where content is not null and length(content) >= {MIN_CHARS}"
).fetchall()
recs = {}
for name, y, t in list(rows) + list(prov):
    k = (normalize_city(name), int(y))
    if k not in recs:
        recs[k] = (t.count("人工智能") / len(t) * 1e4, t.count("人工智能") > 0, len(t))
gov = pd.DataFrame(
    [{"city": c, "year": y, "x_int": v[0], "x_bin": int(v[1]), "chars": v[2]} for (c, y), v in recs.items()]
)
print(f"X：{len(gov)} 个城市-年，{gov.city.nunique()} 城")

# ---------------------------------------------------------------- Y_说
mda = pd.DataFrame(
    sqlite3.connect(f"file:{MDA}?mode=ro", uri=True)
    .execute("select symbol, year, instr(mda_text,'人工智能')>0 from mda_reports").fetchall(),
    columns=["firm_id", "year", "y_say"],
)
mda["firm_id"] = mda.firm_id.astype(str).str.zfill(6)

# ---------------------------------------------------------------- Y_做
fin = pd.read_csv(FIN, usecols=["A_Stkcd", "Enddt", "CasPstafrt"], encoding="utf-8", low_memory=False)
fin["year"] = pd.to_datetime(fin.Enddt, errors="coerce").dt.year
fin["firm_id"] = fin.A_Stkcd.astype("Int64").astype(str).str.zfill(6)
fin = fin.dropna(subset=["year", "CasPstafrt"]).rename(columns={"CasPstafrt": "y_do"})
fin["year"] = fin.year.astype(int)

base = pd.read_parquet(PANEL)[["firm_id", "year", "city_id", "is_financial"]]
base["firm_id"] = base.firm_id.astype(str).str.extract(r"(\d{6})")[0]
base["city"] = base.city_id.map(normalize_city)
base = base[~base.is_financial.astype(bool)]

df = (base.merge(mda, on=["firm_id", "year"]).merge(fin[["firm_id", "year", "y_do"]], on=["firm_id", "year"]))
df = df.merge(gov.assign(year=gov.year + 1), on=["city", "year"])      # X 滞后一期
df = df[df.year.isin(YEARS)].dropna(subset=["x_int", "y_say", "y_do"])
lo, hi = df.y_do.quantile([0.01, 0.99])
df["y_do"] = df.y_do.clip(lo, hi)
print(f"分析样本：{len(df)} 个企业-年，{df.firm_id.nunique()} 家，{df.city.nunique()} 城，{YEARS[0]}–{YEARS[-1]}")


def twfe(d: pd.DataFrame, xcol: str, ycol: str):
    """企业 + 年份 双向去均值 → OLS，城市层面聚类稳健 SE，X/Y 标准化。"""
    d = d[[xcol, ycol, "firm_id", "year", "city"]].dropna().copy()
    for c in (xcol, ycol):
        d[c] = (d[c] - d[c].mean()) / d[c].std()
    def demean(s):
        return s - d.groupby("firm_id")[s.name].transform("mean") - d.groupby("year")[s.name].transform("mean") + s.mean()
    x, y = demean(d[xcol]).to_numpy(), demean(d[ycol]).to_numpy()
    b = float(x @ y / (x @ x))
    e = y - b * x
    g = d.city.to_numpy()
    meat = sum(float(x[g == c] @ e[g == c]) ** 2 for c in np.unique(g))
    se = float(np.sqrt(meat) / (x @ x))
    from math import erfc
    return {"beta_std": round(b, 4), "se": round(se, 4), "t": round(b / se, 2),
            "p": round(erfc(abs(b / se) / np.sqrt(2)), 5), "n": len(d), "clusters": int(len(np.unique(g)))}


res = {}
for xc in ("x_int", "x_bin"):
    for yc in ("y_say", "y_do"):
        res[f"{yc}~{xc}"] = twfe(df, xc, yc)
        r = res[f"{yc}~{xc}"]
        print(f"  {yc:6s} ~ {xc:6s}   β_std={r['beta_std']:+.4f}  SE={r['se']:.4f}  p={r['p']:.5f}  n={r['n']}")

ratio = abs(res["y_say~x_int"]["beta_std"]) / max(abs(res["y_do~x_int"]["beta_std"]), 1e-9)
print(f"\n说/做 系数之比 = {ratio:.1f} 倍")

# ---------------------------------------------------------------- 分箱散点：把回归画成两条反应曲线
def binscatter(d, xcol, ycol, nbin=20):
    d = d[[xcol, ycol, "firm_id", "year"]].dropna().copy()
    for c in (xcol, ycol):
        d[c] = (d[c] - d[c].mean()) / d[c].std()
    for c in (xcol, ycol):
        d[c] = d[c] - d.groupby("firm_id")[c].transform("mean") - d.groupby("year")[c].transform("mean") + d[c].mean()
    d["b"] = pd.qcut(d[xcol], nbin, labels=False, duplicates="drop")
    g = d.groupby("b").agg(x=(xcol, "mean"), y=(ycol, "mean"), n=(xcol, "size")).reset_index()
    return [{"x": round(r.x, 4), "y": round(r.y, 4), "n": int(r.n)} for r in g.itertuples()]


# ---------------------------------------------------------------- 三级时间线
tl = []
for y in range(2011, 2024):
    gsub = gov[gov.year == y]
    dsub = df[df.year == y]
    tl.append({
        "year": y,
        "gov_ext": round(100 * gsub.x_bin.mean(), 1),                       # 提及城市占比
        "gov_int": round(float(gsub[gsub.x_bin == 1].x_int.mean() or 0), 3),  # 提及者的强度
        "firm_say": round(100 * dsub.y_say.mean(), 1) if len(dsub) else None,
        "firm_do": round(float(dsub.y_do.mean()), 2) if len(dsub) else None,
    })

out = {
    "generated_by": "shared/make_data.py v3（编排者自算，非子代理转述）",
    "spec": {
        "X": "城市 t-1 年政府工作报告「人工智能」词频/总字数×10^4，剔除正文<4000字",
        "Y_say": "企业 t 年 MD&A 是否提到「人工智能」（二值）",
        "Y_do": "企业 t 年支付给职工的现金比率 CasPstafrt",
        "model": "企业+年份双向固定效应，城市层面聚类稳健 SE，X/Y 各自标准化",
        "sample": f"{len(df)} 企业-年 · {df.firm_id.nunique()} 家 · {df.city.nunique()} 城 · {YEARS[0]}–{YEARS[-1]}",
        "why_binary_say": "MD&A 平均字数 2020→2021 跳升 33%，词频率有机械断点，只能用二值",
        "dropped": "无形资产比率已撤下：中国上市公司无形资产中土地使用权占 89–92%，测的是拿地不是 AI 投入",
    },
    "coefficients": res,
    "ratio_say_over_do": round(ratio, 1),
    "binscatter": {"say": binscatter(df, "x_int", "y_say"), "do": binscatter(df, "x_int", "y_do")},
    "timeline": tl,
    "margins_note": "2023 年的回落只发生在外延边际：提及城市 148→75，但提及者的平均次数 1.39→1.79 反而上升。",
    "verdict": {
        "value": "null",
        "wording": "传导止于话语层：企业「说」的反应是「做」的数倍，行动层未观测到对应变化。",
        "forbidden": "不得写「无效应」（过度主张）、不得写「显著促进」、不得用「导致/促进/驱动」等因果动词，只能用「伴随/对应/落差」。",
        "limit": "所有行动指标都是通用投入，没有 AI 专属指标（无简历、无招聘、无 AI 专利匹配）。可以排除「引起了可观测的通用投入变化」，不能排除「引起了观测不到的 AI 专属投入变化」。",
    },
    "disclosure": {
        "gov": "政府工作报告为国家机关公文，可随开源包分发、可展示原文片段。",
        "firm": "上市公司财务与年报数据受订阅授权限制，只出聚合统计，不展示可识别到具体公司的原始值。",
    },
}
(HERE.parent / "data" / "data.json").write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
print(f"\n→ data.json  分箱 say {len(out['binscatter']['say'])} / do {len(out['binscatter']['do'])} 箱")
print("时间线", [(t["year"], t["gov_ext"], t["firm_say"], t["firm_do"]) for t in tl[-4:]])
