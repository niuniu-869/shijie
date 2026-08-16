#!/usr/bin/env python3
# ── 落库说明（2026-08-04 入 repo site/analysis/）─────────────────────────────
# 原始运行位置：<会话临时目录>/17484b0b-2f52-4423-8df7-9fe9c0fd26f0/
#               scratchpad/multiword/make_words.py（会话 scratchpad，随会话回收）
# 原始运行日期：2026-08-04（产物 words_data.json 已逐字节落库为 site/data/words_data.json）
# 数据依赖：$SHIJIE_REAL_DATA_DIR/{gov_report,mda,resset,cache}（云盘挂载，只读，不随仓库分发）
#           及本仓库 shijie.connectors.resset.zones.normalize_city
# 落库改动：仅此注释块 + 输出路径改为 ../data/words_data.json；其余与原件逐字节一致
"""多词推广：把 shared/make_data.py（v3）的「说/做」管线从「人工智能」推广到多词。

口径逐点复刻模板 <会话临时目录>/3ed056dd-.../scratchpad/shared/make_data.py：
  X    = 城市 t-1 年政府工作报告目标词词频 / 总字数 × 10^4（剔除正文 <4000 字；
         city_reports 与 province_reports 合并，normalize_city 归一化，同 (city,year) 只取首条，
         顺序与模板一致：先 city_reports 后 province_reports，首条优先）
  Y_说 = 企业 t 年 MD&A 是否提到目标词（二值，SQLite instr）
  Y_做 = 企业 t 年支付给职工的现金比率 CasPstafrt，1%/99% 缩尾（在 merged 样本上算分位数，与模板一致）
  估计 = 企业+年份双向去均值 OLS，城市层面聚类稳健 SE，X/Y 各自标准化（twfe 函数照抄模板）
  样本 = 2011–2023，X 滞后一期 merge，剔除金融企业（is_financial）

效率纪律：政府报告只扫一遍（循环内一次 count 全部五词）；MD&A 一条 SQL 同时出五个 instr 列。
同样本纪律：所有词共用同一 merged 样本，只换 x/y_say 列（同一词的说/做也在同一样本上跑）。
数据库一律 mode=ro 只读。全程确定性计算，无 LLM 调用。

锚点自检：「人工智能」四个系数必须与模板输出一致
  y_say~x_int β_std=+0.1257 SE=0.0173；y_do~x_int β_std=+0.0408 SE=0.0105。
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

# 数据路径：与模板完全一致
# 真实数据由使用者自备并只读挂载，不随本仓库分发（见 README「数据不开源」）。
REAL_DATA = os.environ.get("SHIJIE_REAL_DATA_DIR", "")
GOV = f"{REAL_DATA}/gov_report/government_reports_cleaned_2002_2025_fixed.db"
MDA = f"{REAL_DATA}/mda/mda_fulltext_annual_2010_2025.sqlite3"
FIN = f"{REAL_DATA}/resset/RESSET_FINRATIO_1.csv"
PANEL = f"{REAL_DATA}/cache/firm_year_panel_1a1c85385a393935.parquet"
MIN_CHARS, YEARS = 4000, list(range(2011, 2024))
TL_YEARS = list(range(2002, 2026))  # 时间线年份范围（政府报告库覆盖 2002–2025）

# 目标词：key 为列名后缀（ASCII），word 为原文关键词
WORDS = {
    "ai": "人工智能",      # 对照锚点，必须复现模板系数
    "zjtx": "专精特新",
    "szjj": "数字经济",
    "tzh": "碳中和",
    "xzscl": "新质生产力",  # 仅统计不回归（2024 年才首现，与 2011–2023 面板无重叠）
}
REG_KEYS = ["ai", "zjtx", "szjj", "tzh"]   # 参与回归的词
ANCHOR = {  # 模板输出的锚点值（β_std, se）
    "y_say~x_int": (0.1257, 0.0173),
    "y_do~x_int": (0.0408, 0.0105),
}

# ---------------------------------------------------------------- X：话语强度（政府报告只扫一遍）
con = sqlite3.connect(f"file:{GOV}?mode=ro", uri=True)
rows = con.execute(
    f"select city_name, year, content from city_reports where content is not null and length(content) >= {MIN_CHARS}"
).fetchall()
prov = con.execute(
    f"select province_name, year, content from province_reports where content is not null and length(content) >= {MIN_CHARS}"
).fetchall()
con.close()
recs = {}
for name, y, t in list(rows) + list(prov):
    k = (normalize_city(name), int(y))
    if k not in recs:                      # 同 (city,year) 只取首条，与模板一致
        n = len(t)
        cnt = {kk: t.count(w) for kk, w in WORDS.items()}   # 每词只 count 一次
        recs[k] = {f"x_int_{kk}": cnt[kk] / n * 1e4 for kk in WORDS} | {
            f"x_bin_{kk}": int(cnt[kk] > 0) for kk in WORDS
        }
gov = pd.DataFrame([{"city": c, "year": y, **v} for (c, y), v in recs.items()])
print(f"X：{len(gov)} 个城市-年，{gov.city.nunique()} 城，年份 {gov.year.min()}–{gov.year.max()}")

# ---------------------------------------------------------------- Y_说（MD&A 一条 SQL 出五个 instr 列）
say_cols = [f"y_say_{kk}" for kk in WORDS]
sql = "select symbol, year, " + ", ".join(
    f"instr(mda_text,'{w}')>0" for w in WORDS.values()
) + " from mda_reports"
mcon = sqlite3.connect(f"file:{MDA}?mode=ro", uri=True)
mda = pd.DataFrame(mcon.execute(sql).fetchall(), columns=["firm_id", "year"] + say_cols)
mcon.close()
mda["firm_id"] = mda.firm_id.astype(str).str.zfill(6)
print(f"Y_说：{len(mda)} 条 MD&A")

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

# ---------------------------------------------------------------- merged 样本（所有词共用，只换 x/y 列）
df = base.merge(mda, on=["firm_id", "year"]).merge(fin[["firm_id", "year", "y_do"]], on=["firm_id", "year"])
df = df.merge(gov.assign(year=gov.year + 1), on=["city", "year"])      # X 滞后一期
# 模板 dropna(subset=["x_int","y_say","y_do"])：x 列 merge 后无缺失，y_say 各列缺失模式相同
# （instr 只在 mda_text 为 NULL 时返回 NULL，与词无关），故按全部列 dropna 与按单词 dropna 等价。
df = df[df.year.isin(YEARS)]
n_anchor_rule = len(df.dropna(subset=["x_int_ai", "y_say_ai", "y_do"]))   # 模板口径（仅锚点词的列）
df = df.dropna(subset=[f"x_int_{k}" for k in WORDS] + say_cols + ["y_do"])
assert len(df) == n_anchor_rule, "各词缺失模式不一致，dropna 后样本与模板口径不同！"
lo, hi = df.y_do.quantile([0.01, 0.99])
df["y_do"] = df.y_do.clip(lo, hi)
print(f"分析样本：{len(df)} 个企业-年，{df.firm_id.nunique()} 家，{df.city.nunique()} 城，{YEARS[0]}–{YEARS[-1]}")


def twfe(d: pd.DataFrame, xcol: str, ycol: str):
    """企业 + 年份 双向去均值 → OLS，城市层面聚类稳健 SE，X/Y 标准化。（照抄模板，未改实现）"""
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


# ---------------------------------------------------------------- 回归：每词四个系数（同一 merged 样本）
coefs: dict[str, dict] = {}
for kk in REG_KEYS:
    w = WORDS[kk]
    coefs[kk] = {}
    print(f"\n== {w} ==")
    for xc in ("x_int", "x_bin"):
        for yc in ("y_say", "y_do"):
            r = twfe(df, f"{xc}_{kk}", f"{yc}_{kk}" if yc == "y_say" else "y_do")
            coefs[kk][f"{yc}~{xc}"] = r
            print(f"  {yc:6s} ~ {xc:6s}   β_std={r['beta_std']:+.4f}  SE={r['se']:.4f}  "
                  f"t={r['t']:+.2f}  p={r['p']:.5f}  n={r['n']}  clusters={r['clusters']}")

# ---------------------------------------------------------------- 锚点核对：人工智能必须复现模板
anchor_report = {}
anchor_ok = True
for key, (eb, es) in ANCHOR.items():
    got = coefs["ai"][key]
    ok = (got["beta_std"] == eb) and (got["se"] == es)
    anchor_ok &= ok
    anchor_report[key] = {"expected_beta_std": eb, "expected_se": es,
                          "got_beta_std": got["beta_std"], "got_se": got["se"], "match": ok}
    print(f"锚点 {key}: 期望 β={eb:+.4f} SE={es:.4f} | 实得 β={got['beta_std']:+.4f} SE={got['se']:.4f} → {'一致' if ok else '不一致'}")
if not anchor_ok:
    print("!! 锚点不一致：推广改坏了口径，输出作废，必须排查。")
    sys.exit(1)

# ---------------------------------------------------------------- 时间线 / 首现年 / 峰值
def word_stats(kk: str) -> dict:
    """每年：提及城市占比 gov_ext（%）、提及者平均强度 gov_int；2011–2023 加 firm_say（%）。"""
    xb, xi = f"x_bin_{kk}", f"x_int_{kk}"
    tl = []
    for y in TL_YEARS:
        gsub = gov[gov.year == y]
        row = {"year": y}
        if len(gsub):
            row["gov_ext"] = round(100 * gsub[xb].mean(), 1)
            mention = gsub[gsub[xb] == 1]
            row["gov_int"] = round(float(mention[xi].mean()), 3) if len(mention) else None
        else:
            row["gov_ext"], row["gov_int"] = None, None
        if y in YEARS:
            dsub = df[df.year == y]
            row["firm_say"] = round(100 * dsub[f"y_say_{kk}"].mean(), 1) if len(dsub) else None
        tl.append(row)
    mentioned = gov[gov[xb] == 1]
    first_year = int(mentioned.year.min()) if len(mentioned) else None
    ext_by_year = {t["year"]: t["gov_ext"] for t in tl if t["gov_ext"] is not None}
    peak_year = max(ext_by_year, key=ext_by_year.get) if ext_by_year else None
    return {"timeline": tl, "first_year": first_year,
            "peak": {"year": peak_year, "gov_ext": ext_by_year.get(peak_year)}}


words_out = {}
for kk, w in WORDS.items():
    stats = word_stats(kk)
    obj = dict(stats) if kk not in REG_KEYS else {"coefficients": coefs[kk], **stats}
    words_out[w] = obj
    print(f"{w}: first_year={stats['first_year']}  peak={stats['peak']}")

out = {
    "generated_by": "multiword/make_words.py（口径逐点复刻 shared/make_data.py v3；确定性计算，无 LLM）",
    "spec": {
        "X": "城市 t-1 年政府工作报告目标词词频/总字数×10^4，剔除正文<4000字",
        "Y_say": "企业 t 年 MD&A 是否提到目标词（二值）",
        "Y_do": "企业 t 年支付给职工的现金比率 CasPstafrt，1%/99% 缩尾",
        "model": "企业+年份双向固定效应（双向去均值 OLS），城市层面聚类稳健 SE，X/Y 各自标准化",
        "sample": f"{len(df)} 企业-年 · {df.firm_id.nunique()} 家 · {df.city.nunique()} 城 · {YEARS[0]}–{YEARS[-1]}（所有词共用同一 merged 样本）",
        "timeline": "gov_ext=提及城市占比%（含省级报告，>=4000字），gov_int=提及者的词频强度均值（/万字），firm_say=分析样本内企业提及率%（2011–2023）",
        "not_regressed": "新质生产力 2024 年才首现，与 2011–2023 面板无重叠，只出时间线",
    },
    "anchor_check": anchor_report,
    "words": words_out,
}
(HERE.parent / "data" / "words_data.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
print(f"\n→ words_data.json（{len(words_out)} 词）")
