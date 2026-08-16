#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""数字中国 · 点阵示意地图（构建期生成内联 SVG）
数据：DataV.GeoAtlas 省级 GeoJSON（34 省级单元 + 九段线要素，只读）。
投影：等距圆柱 × cos(35°)。国界内部铺均匀点阵（含海南岛、台湾岛）；
南海诸岛以质点入阵；九段线以点列画出。不画省界、不标城市。

2026-08-05（v3.1）：点阵由**单个 path 改为按省级单元分组**，每省一个 path 带
`data-u="单元名"`，供页面按年份给各省着墨深浅（热词年表）。同时新增试验区落点层：
18 个国家人工智能试验区按精确经纬度投影（**不吸附格点**——底图是像素化国土，
落点是精确针脚，二者对比即是「政策落在哪」的表达）。九段线与领土守卫原样不动。

领土完整性守卫（任一不成立即抛 AssertionError，构建失败拒绝渲染）：
  G1 省级单元数 ≥ 34（不写 ===35 之类的脆断言）
  G2 台湾、香港、澳门三单元齐备
  G3 九段线要素存在且分段 ≥ 9
  G4 南海诸岛在数据中（陆域最南纬度 < 12°N）
  G5 成阵后：台湾岛、海南岛、南海诸岛、九段线四类点位均非空
  G6 分组后每个省级单元都有自己的 path，且并集 == 分组前的全部点位（分省不丢点）
"""
import json, math
from pathlib import Path

GEO = str(Path(__file__).resolve().parents[1] / "shijie" / "demo" / "static" / "data" / "china_provinces.json")
ZONES = str(Path(__file__).resolve().parents[1] / "shijie" / "demo" / "static" / "data" / "pilot_zones.json")
COS35 = math.cos(math.radians(35.0))


def _rings(feat):
    g = feat["geometry"]
    polys = [g["coordinates"]] if g["type"] == "Polygon" else g["coordinates"]
    return polys                      # [ [outer, hole...], ... ]


def _in_ring(x, y, ring):
    inside = False
    j = len(ring) - 1
    for i in range(len(ring)):
        xi, yi = ring[i]
        xj, yj = ring[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


def build(spacing=0.80, cell=9, land_sq=5, isle_sq=3, jd_sq=3, zones=True, shade=None):
    """shade: {单元名: fill-opacity}，构建期直接写进 path。
    没有它页面在 JS 未执行时是一张同色图；有它则静态即呈现某一年的分布（渐进增强）。"""
    d = json.load(open(GEO, encoding="utf-8"))
    feats = d["features"]
    land = [f for f in feats if str(f["properties"].get("adcode")) != "100000_JD"]
    jd = [f for f in feats if str(f["properties"].get("adcode")) == "100000_JD"]

    # —— G1–G4：数据级守卫 ——
    assert len(land) >= 34, "省级单元数 %d < 34，拒绝渲染" % len(land)
    names = {f["properties"].get("name") for f in land}
    for must in ("台湾省", "香港特别行政区", "澳门特别行政区"):
        assert must in names, "缺 %s，拒绝渲染" % must
    assert jd, "九段线要素缺失，拒绝渲染"
    jd_dashes = [poly for f in jd for poly in _rings(f)]
    assert len(jd_dashes) >= 9, "九段线分段 %d < 9，拒绝渲染" % len(jd_dashes)
    min_land_lat = min(y for f in land for poly in _rings(f) for _, y in poly[0])
    assert min_land_lat < 12.0, "陆域最南纬度 %.1f 未及南海诸岛，拒绝渲染" % min_land_lat

    # —— 索引：多边形 + 包围盒（按省级单元名挂账，供 G5 用） ——
    polys = []
    for f in land:
        nm = f["properties"]["name"]
        for poly in _rings(f):
            outer = poly[0]
            xs = [p[0] for p in outer]
            ys = [p[1] for p in outer]
            polys.append((nm, poly, min(xs), min(ys), max(xs), max(ys)))

    lon0, lon1 = min(p[2] for p in polys), max(p[4] for p in polys)
    lat0, lat1 = min(p[3] for p in polys), max(p[5] for p in polys)

    def contains(x, y, poly):
        if not _in_ring(x, y, poly[0]):
            return False
        return not any(_in_ring(x, y, h) for h in poly[1:])

    # —— 均匀点阵（经向步长按 cos35 放大，使投影后为正方格） ——
    dlon, dlat = spacing / COS35, spacing
    hit = {}                                          # (i,j) -> 单元名
    per_name = {}
    j = 0
    lat = lat1
    while lat >= lat0:
        i = 0
        lon = lon0
        while lon <= lon1:
            for nm, poly, bx0, by0, bx1, by1 in polys:
                if bx0 <= lon <= bx1 and by0 <= lat <= by1 and contains(lon, lat, poly):
                    hit[(i, j)] = nm
                    per_name[nm] = per_name.get(nm, 0) + 1
                    break
            lon += dlon
            i += 1
        lat -= dlat
        j += 1

    # —— 南海诸岛：格点落不进的小岛按质点入阵（吸附到同一格网，去重） ——
    isle_cells = set()
    for nm, poly, bx0, by0, bx1, by1 in polys:
        cy = (by0 + by1) / 2
        cx = (bx0 + bx1) / 2
        if cy >= 21.0 or cx <= 108.0:
            continue
        ii = round((cx - lon0) / dlon)
        jj = round((lat1 - cy) / dlat)
        if (ii, jj) not in hit:
            isle_cells.add((ii, jj, nm))
    isle_south = [c for c in isle_cells if lat1 - c[1] * dlat < 18.0]

    # —— 零点位单元兜底：在此格距下落不进任何格点的小单元（香港、澳门）按质心入阵 ——
    # 2026-08-05 修：按省分组后发现港澳在点阵上是空的（旧版合成单个 path 时看不出来，
    # G5 也只查了台湾与海南）。领土表达不能因格距而缺项，故补点并加 G5 守卫。
    _bbox = {}
    for nm, poly, bx0, by0, bx1, by1 in polys:
        a = (bx1 - bx0) * (by1 - by0)
        if nm not in _bbox or a > _bbox[nm][0]:
            _bbox[nm] = (a, (bx0 + bx1) / 2, (by0 + by1) / 2)
    _isle_names = {nm for _, _, nm in isle_cells}
    tiny_cells = set()
    for nm in names:
        if per_name.get(nm, 0) or nm in _isle_names or nm not in _bbox:
            continue
        _, cx, cy = _bbox[nm]
        ii = round((cx - lon0) / dlon)
        jj = round((lat1 - cy) / dlat)
        while (ii, jj) in hit or (ii, jj) in {(a, b) for a, b, _ in isle_cells | tiny_cells}:
            jj += 1                       # 与已有点位错开，避免被陆域点盖住
        tiny_cells.add((ii, jj, nm))
    isle_cells |= tiny_cells

    # —— 九段线：每段沿纬向取三分位中点，成点列 ——
    jd_pts = []
    for poly in jd_dashes:
        vs = sorted(poly[0], key=lambda p: p[1])
        n = len(vs)
        for q in (0.18, 0.5, 0.82):
            k0 = int(q * n)
            seg = vs[max(0, k0 - 2):k0 + 3]
            jd_pts.append((sum(p[0] for p in seg) / len(seg),
                           sum(p[1] for p in seg) / len(seg)))

    # —— G5：成阵守卫 ——
    tw = per_name.get("台湾省", 0)
    hn = per_name.get("海南省", 0)
    assert tw >= 2, "台湾岛未入阵（%d 点），拒绝渲染" % tw
    assert hn >= 2, "海南岛未入阵（%d 点），拒绝渲染" % hn
    assert len(isle_south) >= 5, "南海诸岛点位 %d 过少，拒绝渲染" % len(isle_south)
    assert len(jd_pts) >= 27, "九段线点列 %d 过少，拒绝渲染" % len(jd_pts)
    assert len(hit) >= 800, "点阵总量 %d 异常，拒绝渲染" % len(hit)
    _placed = {nm for nm in per_name if per_name[nm]} | {nm for _, _, nm in isle_cells}
    _empty = names - _placed
    assert not _empty, "有省级单元在点阵上无任何点位，拒绝渲染：%s" % sorted(_empty)

    # —— 输出 SVG（整数坐标；按省分组，零外链） ——
    W = int(math.ceil((lon1 - lon0) / dlon)) * cell + cell
    H = int(math.ceil((lat1 - lat0) / dlat)) * cell + cell
    o_land = (cell - land_sq) // 2
    o_sm = (cell - isle_sq) // 2

    def sq(cells_ij, size, off):
        return "".join("M%d %dh%dv%dh%dz" % (i * cell + off, j * cell + off,
                                             size, size, -size)
                       for i, j in sorted(cells_ij))

    # 按单元名分组：陆域格点（5px 方）+ 该单元的小岛质点（3px 方）合并进同一 path
    by_unit = {}
    for (i, j), nm in hit.items():
        by_unit.setdefault(nm, {"land": [], "isle": []})["land"].append((i, j))
    for i, j, nm in isle_cells:
        by_unit.setdefault(nm, {"land": [], "isle": []})["isle"].append((i, j))

    # —— G6：分省不丢点 ——
    n_grouped = sum(len(v["land"]) for v in by_unit.values())
    n_isle_grouped = sum(len(v["isle"]) for v in by_unit.values())
    assert n_grouped == len(hit), "分省后陆域点 %d ≠ 分组前 %d" % (n_grouped, len(hit))
    assert n_isle_grouped == len(isle_cells), \
        "分省后岛屿点 %d ≠ 分组前 %d" % (n_isle_grouped, len(isle_cells))
    assert set(by_unit) <= names, "分组出现 GeoJSON 之外的单元名：%s" % (set(by_unit) - names)

    paths, centroids = [], {}
    for nm in sorted(by_unit):
        v = by_unit[nm]
        dd = sq(v["land"], land_sq, o_land) + sq(v["isle"], isle_sq, o_sm)
        pts = v["land"] or v["isle"]
        centroids[nm] = [round(sum(i for i, _ in pts) / len(pts) * cell + cell / 2, 1),
                         round(sum(j for _, j in pts) / len(pts) * cell + cell / 2, 1)]
        st = ('' if shade is None or nm not in shade
              else ' style="fill-opacity:%.3f"' % shade[nm])
        paths.append('<path class="mu" data-u="%s"%s d="%s"/>' % (nm, st, dd))
    land_g = '<g class="mland">%s</g>' % "".join(paths)

    jd_cells = [(int(round((x - lon0) / dlon)), int(round((lat1 - y) / dlat)))
                for x, y in jd_pts]
    jd_d = sq(jd_cells, jd_sq, o_sm)

    # —— 试验区落点：精确经纬度投影，不吸附格点 ——
    zone_g, zone_list = "", []
    if zones:
        zs = json.load(open(ZONES, encoding="utf-8"))["zones"]
        marks = []
        for z in zs:
            x = (z["lon"] - lon0) / dlon * cell + cell / 2
            y = (lat1 - z["lat"]) / dlat * cell + cell / 2
            assert 0 <= x <= W and 0 <= y <= H, "试验区 %s 投影落在图外" % z["name"]
            # 两层：可见细圈 + 透明大热区。fill:none 的图形不接收指针事件，
            # 且可见半径在小图上只有约 4px，手指点不中——热区必须单独给。
            marks.append('<g class="mzg" data-z="%s" data-ay="%s">'
                         '<circle class="mzhit" cx="%.1f" cy="%.1f" r="%.1f"/>'
                         '<circle class="mz" cx="%.1f" cy="%.1f" r="%.1f"/></g>'
                         % (z["name"], z.get("approved_year") or "",
                            x, y, cell * 1.25, x, y, cell * 0.62))
            zone_list.append({"name": z["name"], "x": round(x, 1), "y": round(y, 1),
                              "approved_year": z.get("approved_year")})
        zone_g = '<g class="mzone">%s</g>' % "".join(marks)
        assert len(zone_list) == 18, "试验区落点 %d ≠ 18" % len(zone_list)

    svg = ('<svg class="map" viewBox="0 0 %d %d" role="img" '
           'aria-label="数字中国点阵示意图：全国陆域（含海南岛、台湾岛与南海诸岛）铺满墨色点阵，'
           '南海以点列画出九段线；圈标为 18 个国家人工智能试验区所在城市">'
           '%s<path class="mjd" d="%s"/>%s</svg>' % (W, H, land_g, jd_d, zone_g))

    stats = {"units": len(land), "units_grouped": len(by_unit),
             "jd_dashes": len(jd_dashes), "min_land_lat": round(min_land_lat, 2),
             "dots_land": len(hit), "dots_taiwan": tw, "dots_hainan": hn,
             "dots_isles": len(isle_cells), "dots_isles_south": len(isle_south),
             "dots_jd": len(jd_pts), "zones": len(zone_list),
             "viewbox": [W, H], "svg_kb": round(len(svg) / 1024, 1)}
    return svg, stats, {"zones": zone_list, "centroids": centroids,
                        "viewbox": [W, H], "units": sorted(by_unit)}


if __name__ == "__main__":
    svg, st, meta = build()
    print(json.dumps(st, ensure_ascii=False))
    print(json.dumps(meta["zones"][:3], ensure_ascii=False))
    print("质心样例", {k: meta["centroids"][k] for k in list(meta["centroids"])[:3]})
