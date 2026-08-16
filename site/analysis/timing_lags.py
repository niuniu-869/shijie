#!/usr/bin/env python3
# ── 落库说明（2026-08-04 入 repo site/analysis/）─────────────────────────────
# 原始运行位置：<会话临时目录>/17484b0b-2f52-4423-8df7-9fe9c0fd26f0/
#               scratchpad/timing/timing_lags.py（会话 scratchpad，随会话回收）
# 原始运行日期：2026-08-04（产物 timing_data.json 已逐字节落库为 site/data/timing_data.json）
# 数据依赖：$SHIJIE_REAL_DATA_DIR/{gov_report,mda,resset,cache}（云盘挂载，只读，不随仓库分发）
#           及本仓库 shijie.connectors.resset.zones.normalize_city
# 落库改动：仅此注释块 + 输出路径改为 ../data/timing_data.json；其余与原件逐字节一致
"""滞后剖面：检验「说/做」差距是否被三类数据的编制时间错位驱动。

口径逐点照抄模板 multiword/make_words.py（其本身复刻 shared/make_data.py v3）：
  X    = 城市 t-k 年政府工作报告目标词词频/总字数×10^4（剔正文<4000字；city+province 合并，
         normalize_city 归一化，同 (city,year) 首条优先，顺序先 city 后 province）
  Y_说 = 企业 t 年 MD&A 是否提到目标词（二值 instr）
  Y_做 = 企业 t 年 CasPstafrt 支付职工现金比率，1%/99% 缩尾（分位数在各回归样本内算，与模板一致）
  估计 = twfe 函数逐字照抄：企业+年份双向去均值 OLS、城市聚类 SE、X/Y 各自标准化
  样本 = 企业年 2011–2023，剔金融企业
唯一改动：X 的滞后期 k 从固定 1 扩展为 0/1/2/3（gov 表按 year+k 偏移 merge 四次，语料只扫一遍）。

== 对齐逻辑（本脚本核心）==
政府工作报告在 g 年 1–2 月宣读（时点 ≈ g+0.1）。企业财年 t 覆盖 t 年 1–12 月：
  · y_do 在财年内持续发生，重心 ≈ t+0.5 → 讲话→做 的实际间隔 ≈ (t+0.5)-(g+0.1) = k+0.4 年
  · MD&A 在次年 3–4 月撰写（≈ t+1.25）   → 讲话→说 的实际间隔 ≈ k+1.15 年
同一名义 k 下「说」比「做」多出约 0.75–1 年反应窗口。要求实际间隔近似相等：
  interval_say(k) ≈ k+1.15 ≈ interval_do(k+1) ≈ k+1.4 → 比较 β_say(k) vs β_do(k+1)，k=0,1,2。
另给 max_k β_do(k) (k=0..3) 与 β_say(1)（主口径的名义滞后）之比：把「做」放宽到 0.4–3.4 年
任选最优窗口，仍不及「说」一个点，则机械错位不能解释差距。

== 两个样本口径 ==
  full   : 每个 k 各自的最大可用样本（inner-merge 后 dropna，缩尾分位数各自算）。
  common : 同一企业-年在 k=0..3 四个滞后都有 X 的行级交集（缩尾一次），跨 k 严格同样本可比。
           注：政府报告库 2002–2025 每年均有 ~300 城 ≥4000 字（实测），按年份区间取公共窗口是
           空操作；真正的约束是城市层面零星缺口，故用行级交集，比年份区间更严格。

锚点自检：k=1 full 必须复现模板「人工智能」β_say=+0.1257 SE=0.0173、β_do=+0.0408 SE=0.0105。
数据库一律 mode=ro。全程确定性计算（词频+回归），无任何 LLM 调用。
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
LAGS = [0, 1, 2, 3]

WORDS = {"ai": "人工智能", "zjtx": "专精特新", "szjj": "数字经济", "tzh": "碳中和"}
ANCHOR = {  # 模板输出（k=1 full 必须逐位复现）
    "y_say~x_int": (0.1257, 0.0173),
    "y_do~x_int": (0.0408, 0.0105),
}

# ---------------------------------------------------------------- X：政府报告只扫一遍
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
    if k not in recs:  # 同 (city,year) 只取首条，与模板一致
        n = len(t)
        recs[k] = {f"x_int_{kk}": t.count(w) / n * 1e4 for kk, w in WORDS.items()}
gov = pd.DataFrame([{"city": c, "year": y, **v} for (c, y), v in recs.items()])
print(f"X：{len(gov)} 个城市-年，{gov.city.nunique()} 城，年份 {gov.year.min()}–{gov.year.max()}", flush=True)

# ---------------------------------------------------------------- Y_说：MD&A 一条 SQL 出四个 instr 列
say_cols = [f"y_say_{kk}" for kk in WORDS]
sql = "select symbol, year, " + ", ".join(
    f"instr(mda_text,'{w}')>0" for w in WORDS.values()
) + " from mda_reports"
mcon = sqlite3.connect(f"file:{MDA}?mode=ro", uri=True)
mda = pd.DataFrame(mcon.execute(sql).fetchall(), columns=["firm_id", "year"] + say_cols)
mcon.close()
mda["firm_id"] = mda.firm_id.astype(str).str.zfill(6)
print(f"Y_说：{len(mda)} 条 MD&A", flush=True)

# ---------------------------------------------------------------- Y_做
fin = pd.read_csv(FIN, usecols=["A_Stkcd", "Enddt", "CasPstafrt"], encoding="utf-8", low_memory=False)
fin["year"] = pd.to_datetime(fin.Enddt, errors="coerce").dt.year
fin["firm_id"] = fin.A_Stkcd.astype("Int64").astype(str).str.zfill(6)
fin = fin.dropna(subset=["year", "CasPstafrt"]).rename(columns={"CasPstafrt": "y_do_raw"})
fin["year"] = fin.year.astype(int)

base = pd.read_parquet(PANEL)[["firm_id", "year", "city_id", "is_financial"]]
base["firm_id"] = base.firm_id.astype(str).str.extract(r"(\d{6})")[0]
base["city"] = base.city_id.map(normalize_city)
base = base[~base.is_financial.astype(bool)]

# ---------------------------------------------------------------- 合并：gov 按 year+k 偏移左连四次
bm = base.merge(mda, on=["firm_id", "year"]).merge(
    fin[["firm_id", "year", "y_do_raw"]], on=["firm_id", "year"]
)
bm = bm[bm.year.isin(YEARS)]
xcols_by_lag: dict[int, list[str]] = {}
for k in LAGS:
    ren = {f"x_int_{kk}": f"x_int_{kk}_l{k}" for kk in WORDS}
    g = gov.rename(columns=ren).assign(year=gov.year + k)  # 企业年 t ↔ 政府报告年 t-k
    bm = bm.merge(g, on=["city", "year"], how="left")
    xcols_by_lag[k] = list(ren.values())


def make_sample(xcols: list[str]) -> pd.DataFrame:
    """dropna（x 各滞后列 + 全部 y_say + y_do）→ 在该样本内算 1%/99% 分位并缩尾（模板顺序）。"""
    d = bm.dropna(subset=xcols + say_cols + ["y_do_raw"]).copy()
    lo, hi = d.y_do_raw.quantile([0.01, 0.99])
    d["y_do"] = d.y_do_raw.clip(lo, hi)
    return d


def twfe(d: pd.DataFrame, xcol: str, ycol: str):
    """企业 + 年份 双向去均值 → OLS，城市层面聚类稳健 SE，X/Y 标准化。（照抄模板，唯一新增：
    零方差防护——碳中和在 k=3 时 X 于样本内全为 0（该词 2021 年才进入政府话语，仅广元 2012/
    哈密 2020 两份早期报告提及且两城无样本内企业），标准化除以 0 会出 NaN，显式返回 null。）"""
    d = d[[xcol, ycol, "firm_id", "year", "city"]].dropna().copy()
    for c in (xcol, ycol):
        s = d[c].std()
        if not np.isfinite(s) or s == 0:
            return {"beta_std": None, "se": None, "t": None, "p": None, "n": len(d),
                    "clusters": int(d.city.nunique()),
                    "degenerate": f"{c} 在该样本内零方差，不可识别"}
        d[c] = (d[c] - d[c].mean()) / s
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


samples = {("full", k): make_sample(xcols_by_lag[k]) for k in LAGS}
common = make_sample([c for k in LAGS for c in xcols_by_lag[k]])
for k in LAGS:
    samples[("common", k)] = common
sample_info = {
    "full": {str(k): {"n": len(samples[("full", k)]), "firms": samples[("full", k)].firm_id.nunique(),
                      "cities": samples[("full", k)].city.nunique()} for k in LAGS},
    "common": {"n": len(common), "firms": common.firm_id.nunique(), "cities": common.city.nunique(),
               "years": f"{common.year.min()}–{common.year.max()}",
               "note": "同一企业-年在 k=0..3 四个滞后都有 X 的行级交集；缩尾一次；跨 k 严格同样本"},
}
print(f"full 样本 n：{ {k: len(samples[('full', k)]) for k in LAGS} }", flush=True)
print(f"common 样本：{len(common)} 企业-年 · {common.firm_id.nunique()} 家 · {common.city.nunique()} 城", flush=True)

# ---------------------------------------------------------------- 回归电池：词 × k × {say,do} × {full,common}
def fmt(r: dict) -> str:
    if r["beta_std"] is None:
        return "β=null(零方差)"
    return f"β={r['beta_std']:+.4f}(SE {r['se']:.4f})"


results: dict[str, dict] = {}
for kk, w in WORDS.items():
    results[w] = {}
    print(f"\n== {w} ==", flush=True)
    for k in LAGS:
        results[w][str(k)] = {}
        for yc_name, ycol_fn in (("say", lambda kk=kk: f"y_say_{kk}"), ("do", lambda: "y_do")):
            results[w][str(k)][yc_name] = {}
            for scope in ("full", "common"):
                r = twfe(samples[(scope, k)], f"x_int_{kk}_l{k}", ycol_fn())
                results[w][str(k)][yc_name][scope] = r
        rs, rd = results[w][str(k)]["say"], results[w][str(k)]["do"]
        print(f"  k={k}  say full {fmt(rs['full'])} common {fmt(rs['common'])} | "
              f"do full {fmt(rd['full'])} common {fmt(rd['common'])}", flush=True)

# ---------------------------------------------------------------- 锚点核对：k=1 full 的「人工智能」
anchor_report, anchor_ok = {}, True
got_map = {"y_say~x_int": results["人工智能"]["1"]["say"]["full"],
           "y_do~x_int": results["人工智能"]["1"]["do"]["full"]}
for key, (eb, es) in ANCHOR.items():
    got = got_map[key]
    ok = (got["beta_std"] == eb) and (got["se"] == es)
    anchor_ok &= ok
    anchor_report[key] = {"expected_beta_std": eb, "expected_se": es,
                          "got_beta_std": got["beta_std"], "got_se": got["se"], "match": ok}
    print(f"锚点 {key}: 期望 β={eb:+.4f} SE={es:.4f} | 实得 β={got['beta_std']:+.4f} SE={got['se']:.4f} → {'一致' if ok else '不一致'}", flush=True)
if not anchor_ok:
    print("!! 锚点不一致：滞后扩展改坏了口径，输出作废，必须排查。", flush=True)
    sys.exit(1)

# ---------------------------------------------------------------- 对齐比较（公共样本为主口径）
alignment: dict[str, dict] = {}
for kk, w in WORDS.items():
    pairs = []
    for k in (0, 1, 2):
        bs = results[w][str(k)]["say"]["common"]
        bd = results[w][str(k + 1)]["do"]["common"]
        both = bs["beta_std"] is not None and bd["beta_std"] is not None and bd["beta_std"] != 0
        pairs.append({
            "k_say": k, "k_do": k + 1,
            "interval_say_yr": round(k + 1.15, 2), "interval_do_yr": round(k + 1 + 0.4, 2),
            "beta_say": bs["beta_std"], "se_say": bs["se"], "p_say": bs["p"],
            "beta_do": bd["beta_std"], "se_do": bd["se"], "p_do": bd["p"],
            "ratio_say_over_do": round(bs["beta_std"] / bd["beta_std"], 2) if both else None,
        })
    do_by_k = {k: results[w][str(k)]["do"]["common"]["beta_std"] for k in LAGS}
    valid = {k: v for k, v in do_by_k.items() if v is not None}
    k_best = max(valid, key=valid.get)
    say1 = results[w]["1"]["say"]["common"]["beta_std"]
    alignment[w] = {
        "aligned_pairs": pairs,
        "max_do": {"k": k_best, "beta_std": valid[k_best], **{f"beta_do_k{k}": v for k, v in do_by_k.items()}},
        "beta_say_k1": say1,
        "ratio_maxdo_over_say1": round(valid[k_best] / say1, 3) if say1 else None,
    }
    print(f"{w}: max_k β_do={valid[k_best]:+.4f}@k={k_best}  β_say(1)={say1:+.4f}  "
          f"max_do/say1={alignment[w]['ratio_maxdo_over_say1']}", flush=True)

out = {
    "generated_by": "timing/timing_lags.py（口径照抄 multiword/make_words.py，仅扩展 X 滞后 k=0..3；确定性计算，无 LLM）",
    "spec": {
        "X": "城市 t-k 年政府工作报告目标词词频/总字数×10^4，剔正文<4000字，k=0..3",
        "Y_say": "企业 t 年 MD&A 是否提到目标词（二值）",
        "Y_do": "企业 t 年 CasPstafrt 支付职工现金比率，1%/99% 缩尾（分位数在各回归样本内算）",
        "model": "企业+年份双向固定效应（双向去均值 OLS），城市聚类稳健 SE，X/Y 各自标准化（x_int 版）",
        "alignment_logic": "讲话≈g+0.1；y_do 重心≈t+0.5 → 间隔 k+0.4；MD&A 撰写≈t+1.25 → 间隔 k+1.15。"
                           "实际间隔拉平 → 比较 β_say(k) vs β_do(k+1)，k=0,1,2；另给 max_k β_do 对 β_say(1) 之比",
        "common_sample": "同一企业-年在 k=0..3 都有 X 的行级交集（政府报告 2002–2025 年覆盖连续，"
                         "按年份区间取窗是空操作，约束在城市缺口）；主结论口径",
    },
    "anchor_check": anchor_report,
    "samples": sample_info,
    "results": results,
    "alignment": alignment,
    "anomalies": {
        "碳中和_k3_null": "k=3 时 X（政府报告年 2008–2020）在样本内零方差：该词 2020-09 才提出，"
                          "政府报告 1–2 月宣读，2021 年才进入政府话语（117/332 城）；2020 年及以前全库仅"
                          "广元 2012、哈密 2020 两份报告提及，两城均无样本内上市企业。不可识别，非缺陷。",
        "碳中和_k2_thin": "k=2 的 X 变异几乎全部来自政府报告 2021 年 ↔ 企业年 2023 单个横截面（年固定效应内"
                          "的跨城市变异），估计有效但识别薄，解读需谨慎。",
    },
}
(HERE.parent / "data" / "timing_data.json").write_text(
    json.dumps(out, ensure_ascii=False, indent=1, allow_nan=False), encoding="utf-8"
)
print("\n→ timing_data.json", flush=True)
