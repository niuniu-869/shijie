#!/usr/bin/env python3
# ── 落库说明（2026-08-05 新建 site/analysis/）───────────────────────────────
# 数据依赖：$SHIJIE_REAL_DATA_DIR/gov_report（云盘挂载，只读，不随仓库分发）
#           本仓库 shijie.connectors.resset.zones.normalize_city
#           本仓库 shijie/demo/static/data/{china_provinces,pilot_zones}.json
"""数字中国地图 · 省×年热词铺开数据（确定性计算，无 LLM）。

产出 site/data/map_data.json，供 build_home.py 生成可交互的点阵中国年表。

口径**逐点复刻** make_words.py 的 X 侧构建，一个字都不许改：
  · city_reports 与 province_reports 合并，正文 <4000 字剔除
  · normalize_city 归一化，同 (city, year) 只取首条（先 city_reports 后 province_reports）
  · 一条记录「提及」= 该年该市报告正文出现目标词（count > 0），与 x_bin 同义

本脚本只多做一件事：给每条 (city, year) 记录挂上省级归属，从而把 make_words.py
已经算过的全国 gov_ext 分解到省。因此有一条**不可规避的对账**：

  各省逐年 (提及数, 城市数) 汇总 + 无省归属桶  ==  全国 (提及数, 城市数)
  且 round(100 × 提及数 / 城市数, 1)            ==  words_data.json 的 gov_ext

两者任一不等即非零退出——页面上地图与目录/头条的数字同源，不允许出现两套口径。

省级归属规则（与数据表结构一致，不做任何猜测）：
  · city_reports    行 → 该行 province_name 字段
  · province_reports 行 → 该行 province_name 自身（直辖市即由此进入）
  · province_name 为 '全国'（中央报告）或空 → 无省归属桶，计入全国分母但不上地图

试验区落点直接取 pilot_zones.json，approved_year 为空的 4 个原样保留 null，
页面须如实显示「批复年份不详」——这是能力边界，不许填补。
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from shijie.connectors.resset.zones import normalize_city  # noqa: E402

# 真实数据由使用者自备并只读挂载，不随本仓库分发（见 README「数据不开源」）。
REAL_DATA = os.environ.get("SHIJIE_REAL_DATA_DIR", "")
GOV = f"{REAL_DATA}/gov_report/government_reports_cleaned_2002_2025_fixed.db"
REPO = Path(__file__).resolve().parents[2]
GEO = REPO / "shijie/demo/static/data/china_provinces.json"
ZONES = REPO / "shijie/demo/static/data/pilot_zones.json"
WORDS_JSON = HERE.parent / "data" / "words_data.json"

MIN_CHARS = 4000
TL_YEARS = list(range(2002, 2026))          # 与 make_words.py 一致
WORDS = {                                   # 与 make_words.py 同表同序
    "ai": "人工智能",
    "zjtx": "专精特新",
    "szjj": "数字经济",
    "tzh": "碳中和",
    "xzscl": "新质生产力",
}

# db 短省名 → GeoJSON 省级单元名。显式表，不做后缀猜测；缺口即失败。
PROV_MAP = {
    "北京": "北京市", "天津": "天津市", "上海": "上海市", "重庆": "重庆市",
    "河北": "河北省", "山西": "山西省", "辽宁": "辽宁省", "吉林": "吉林省",
    "黑龙江": "黑龙江省", "江苏": "江苏省", "浙江": "浙江省", "安徽": "安徽省",
    "福建": "福建省", "江西": "江西省", "山东": "山东省", "河南": "河南省",
    "湖北": "湖北省", "湖南": "湖南省", "广东": "广东省", "海南": "海南省",
    "海南省": "海南省", "四川": "四川省", "贵州": "贵州省", "云南": "云南省",
    "陕西": "陕西省", "甘肃": "甘肃省", "青海": "青海省",
    "内蒙古": "内蒙古自治区", "广西": "广西壮族自治区", "西藏": "西藏自治区",
    "宁夏": "宁夏回族自治区", "宁夏回族自治区": "宁夏回族自治区",
    "新疆": "新疆维吾尔自治区",
}
NO_PROV = {"全国", "", None}                # 中央报告：计入全国分母，不上地图

# ---------------------------------------------------------------- 扫库（只扫一遍，一次 count 五词）
con = sqlite3.connect(f"file:{GOV}?mode=ro", uri=True)
city_rows = con.execute(
    "select city_name, province_name, year, content from city_reports "
    f"where content is not null and length(content) >= {MIN_CHARS}"
).fetchall()
prov_rows = con.execute(
    "select province_name, province_name, year, content from province_reports "
    f"where content is not null and length(content) >= {MIN_CHARS}"
).fetchall()
con.close()

recs: dict[tuple[str, int], dict] = {}
for name, prov, y, t in list(city_rows) + list(prov_rows):   # 顺序同 make_words.py
    k = (normalize_city(name), int(y))
    if k in recs:                                            # 同 (city,year) 只取首条
        continue
    recs[k] = {"prov": prov, "cnt": {kk: t.count(w) for kk, w in WORDS.items()}}
print(f"记录 {len(recs)} 个城市-年，{len({c for c, _ in recs})} 城，"
      f"{min(y for _, y in recs)}–{max(y for _, y in recs)}")

# ---------------------------------------------------------------- 省级归属
unmapped_names: set[str] = set()
for r in recs.values():
    p = r["prov"]
    if p in NO_PROV:
        r["unit"] = None
    elif p in PROV_MAP:
        r["unit"] = PROV_MAP[p]
    else:
        r["unit"] = None
        unmapped_names.add(p)
assert not unmapped_names, f"省名无映射（补 PROV_MAP 后重跑）：{sorted(unmapped_names)}"

geo_units = {f["properties"]["name"] for f in json.load(open(GEO, encoding="utf-8"))["features"]
             if str(f["properties"].get("adcode")) != "100000_JD"}
missing = set(PROV_MAP.values()) - geo_units
assert not missing, f"PROV_MAP 指向 GeoJSON 不存在的单元：{sorted(missing)}"

# ---------------------------------------------------------------- 省×年×词 聚合
# 桶 = [该年该单元有报告的城市数, 其中提及的城市数, 提及者的提及次数之和]
# 第三位供「提及者的平均次数」用（sum / n_hit），是「内涵边际」的度量。
by_prov: dict[str, dict[str, dict[int, list[int]]]] = {}     # unit → word → year → 桶
no_prov: dict[str, dict[int, list[int]]] = {kk: {} for kk in WORDS}
nation: dict[str, dict[int, list[int]]] = {kk: {} for kk in WORDS}

for (city, year), r in recs.items():
    unit = r["unit"]
    for kk in WORDS:
        c = r["cnt"][kk]
        h = 1 if c > 0 else 0
        for b in (nation[kk].setdefault(year, [0, 0, 0]),
                  no_prov[kk].setdefault(year, [0, 0, 0]) if unit is None else
                  by_prov.setdefault(unit, {}).setdefault(kk, {}).setdefault(year, [0, 0, 0])):
            b[0] += 1
            b[1] += h
            b[2] += c if h else 0

# ---------------------------------------------------------------- 不可规避对账
W = json.load(open(WORDS_JSON, encoding="utf-8"))
mismatch = []
for kk, w in WORDS.items():
    tl = {t["year"]: t["gov_ext"] for t in W["words"][w]["timeline"]}
    for year in TL_YEARS:
        n_city, n_hit, _ = nation[kk].get(year, [0, 0, 0])
        # 分解无遗漏：各省 + 无省桶 == 全国
        s_city = sum(by_prov[u][kk].get(year, [0, 0, 0])[0] for u in by_prov if kk in by_prov[u])
        s_hit = sum(by_prov[u][kk].get(year, [0, 0, 0])[1] for u in by_prov if kk in by_prov[u])
        s_city += no_prov[kk].get(year, [0, 0, 0])[0]
        s_hit += no_prov[kk].get(year, [0, 0, 0])[1]
        if (s_city, s_hit) != (n_city, n_hit):
            mismatch.append(f"{w} {year} 分解 {s_city}/{s_hit} ≠ 全国 {n_city}/{n_hit}")
        # 与 words_data.json 的 gov_ext 逐位相等
        want = tl.get(year)
        got = round(100 * n_hit / n_city, 1) if n_city else None
        if want != got:
            mismatch.append(f"{w} {year} gov_ext 本脚本 {got} ≠ words_data.json {want}")
if mismatch:
    print("!! 对账失败，口径已偏离 make_words.py，输出作废：")
    for m in mismatch[:20]:
        print("   ", m)
    sys.exit(1)
print(f"对账通过：{len(WORDS)} 词 × {len(TL_YEARS)} 年，省级分解与全国 gov_ext 逐位一致")

# ---------------------------------------------------------------- 外延/内涵边际（第五期用）
# 补 make_data.py 的溯源缺口：margins_note 那句话的四个数原是硬编码字符串，
# 且混用了「仅市级」口径与三个不同年份（148=2020、75=2023、1.39=2018）。
# 此处一律用主口径（市＋省，与回归 X 变量同源）重算，年份由数据自己定，不写死。
def _margin(kk: str, year: int) -> dict:
    n_city, n_hit, s_cnt = nation[kk][year]
    return {"year": year, "n_city": n_city, "n_hit": n_hit,
            "ext_pct": round(100 * n_hit / n_city, 1),
            "int_mean": round(s_cnt / n_hit, 2) if n_hit else None}


_ai_ext = {y: nation["ai"][y][1] / nation["ai"][y][0] for y in TL_YEARS if nation["ai"][y][0]}
PEAK_Y = max((y for y in _ai_ext if y <= 2023), key=lambda y: _ai_ext[y])
TROUGH_Y = 2023                        # 第五期问的就是「2023 年降温了吗」
LATEST_Y = max(_ai_ext)
margins = {"peak": _margin("ai", PEAK_Y), "trough": _margin("ai", TROUGH_Y),
           "latest": _margin("ai", LATEST_Y)}
assert PEAK_Y < TROUGH_Y < LATEST_Y, (PEAK_Y, TROUGH_Y, LATEST_Y)
assert margins["trough"]["n_hit"] < margins["peak"]["n_hit"], "2023 未见回落，第五期前提不成立"
assert margins["latest"]["ext_pct"] > margins["peak"]["ext_pct"], "最新年未创新高，第五期结尾不成立"
_d_int = margins["trough"]["int_mean"] - margins["peak"]["int_mean"]
# 「留下的谈得更狠」在主口径下是否成立：由数据裁决，不由文案裁决
margins["intensity_verdict"] = ("up" if _d_int >= 0.10 else
                                "down" if _d_int <= -0.10 else "flat")
print(f"边际：峰 {PEAK_Y} {margins['peak']['n_hit']}/{margins['peak']['n_city']} "
      f"({margins['peak']['ext_pct']}%, 均次 {margins['peak']['int_mean']}) → "
      f"{TROUGH_Y} {margins['trough']['n_hit']}/{margins['trough']['n_city']} "
      f"({margins['trough']['ext_pct']}%, 均次 {margins['trough']['int_mean']}) → "
      f"{LATEST_Y} {margins['latest']['n_hit']}/{margins['latest']['n_city']} "
      f"({margins['latest']['ext_pct']}%)  内涵边际裁决={margins['intensity_verdict']}")

# ---------------------------------------------------------------- 试验区落点
zones_raw = json.load(open(ZONES, encoding="utf-8"))
zones = [{"name": z["name"], "lon": z["lon"], "lat": z["lat"],
          "approved_year": z.get("approved_year")} for z in zones_raw["zones"]]
n_null = sum(1 for z in zones if not z["approved_year"])
print(f"试验区 {len(zones)} 个，批复年不详 {n_null} 个（如实保留 null）")

# ---------------------------------------------------------------- 输出
out = {
    "generated_by": "site/analysis/make_map.py（X 侧口径逐点复刻 make_words.py；确定性计算，无 LLM）",
    "spec": {
        "unit": "省级行政单元（GeoJSON china_provinces.json 的 name）",
        "value": "[当年该单元有政府工作报告的城市数, 其中正文提及目标词的城市数, 提及者的提及次数之和]",
        "source": "市级政府工作报告 + 省级政府工作报告，正文 >=4000 字，同(城市,年)取首条",
        "no_province": "province_name 为「全国」的中央报告：计入全国分母，不落省",
        "reconciled": "各省+无省桶逐年汇总 == 全国；round(100×提及/城市,1) == words_data.json 的 gov_ext",
        "no_data_units": "台湾省 / 香港特别行政区 / 澳门特别行政区 无本数据集报告，地图上为无数据态",
        "margins": "外延边际=提及城市数；内涵边际=提及者的平均提及次数。峰值年由数据取，"
                   "不写死；替代 make_data.py 中无生成脚本、且混用仅市级口径与三个年份的 margins_note",
    },
    "years": TL_YEARS,
    "margins": margins,
    "words": {WORDS[kk]: {
        "nation": {str(y): nation[kk].get(y, [0, 0]) for y in TL_YEARS},
        "no_province": {str(y): no_prov[kk][y] for y in sorted(no_prov[kk])},
        "provinces": {u: {str(y): by_prov[u][kk][y] for y in sorted(by_prov[u][kk])}
                      for u in sorted(by_prov) if kk in by_prov[u]},
    } for kk in WORDS},
    "pilot_zones": {
        "total": len(zones),
        "approved_year_unknown": n_null,
        "authority": zones_raw.get("authority"),
        "as_of": zones_raw.get("as_of"),
        "zones": zones,
    },
}
(HERE.parent / "data" / "map_data.json").write_text(
    json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
print(f"→ map_data.json（{len(by_prov)} 个省级单元 × {len(TL_YEARS)} 年 × {len(WORDS)} 词）")
