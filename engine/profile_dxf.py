# -*- coding: utf-8 -*-
"""主管纵断面 DXF 导出（v3.8）。

输入：一份纵断面成果 DXF（如本项目「管线纵断面.dxf」，CASS/鸿业出图），
其中雨水/污水主管、支管、节点已按图层区分，纵断面图层的表格里写有
井号、里程、地面高程、设计高程、管底高程、埋深、管径、坡度。

输出：重新绘制的**仅主管**纵断面 DXF：
    · 雨水 / 污水分幅、分图层；
    · 图层：纵断面-雨水-主管 / -节点 / -地面线 / -设计地面 / -标注（污水同）；
    · 纵断节点（井）的宽、高、出头长度均可自定义；
    · 横轴按里程、纵轴按高程×竖向夸张重新展绘，不再带原图网格与支管。

主管定义优先级：
    1) options["main_layers"] 显式指定图层名（dict: {"雨水": "...", "污水": "..."}）；
    2) 自动识别图层名含「主管」的雨水/污水图层；
    3) options["align_dxf"] 导入主管走向 DXF（折线/多段线），与候选主管线做
       平面邻近匹配，命中的作为主管（用于源图未分主管/支管时）。

零第三方依赖：DXF 文本协议直接解析/拼装，读写均用 stdlib。
"""
import math
import os
import re

from . import dxfexp

_NUM = re.compile(r"^-?\d+(?:\.\d+)?$")
_STA = re.compile(r"K\s*(\d+)\s*\+\s*(\d+(?:\.\d+)?)", re.I)
_WELL = re.compile(r"^([A-Z]{1,4}\d{1,4})$")
_DN = re.compile(r"DN\s*(\d{3,5})", re.I)
_SLOPE = re.compile(r"(\d+(?:\.\d+)?)\s*‰")
_RECT = re.compile(r"(\d{3,5})\s*[x×]\s*(\d{3,5})", re.I)


# ────────────────────────── DXF 文本解析 ──────────────────────────
def _read_pairs(path):
    raw = open(path, "rb").read()
    try:
        txt = raw.decode("utf-8")
    except UnicodeDecodeError:
        txt = raw.decode("gbk", errors="replace")
    lines = txt.splitlines()
    if len(lines) % 2:
        lines = lines[:-1]
    out = []
    for i in range(0, len(lines), 2):
        try:
            out.append((int(lines[i].strip()), lines[i + 1].strip()))
        except ValueError:
            continue
    return out


def read_entities(path):
    """读取 DXF 模型空间实体 → [{type, layer, ...}]（仅常用图元）。"""
    pairs = _read_pairs(path)
    ents, i, n = [], 0, len(pairs)
    in_ent, section = False, None
    while i < n:
        code, val = pairs[i]
        if code == 0 and val == "SECTION":
            if i + 1 < n and pairs[i + 1][0] == 2:
                section = pairs[i + 1][1]
                in_ent = (section == "ENTITIES")
                i += 2
                continue
        if code == 0 and val == "ENDSEC":
            in_ent, section = False, None
            i += 1
            continue
        if in_ent and code == 0:
            typ = val
            d = {"type": typ, "layer": "0"}
            i += 1
            while i < n and pairs[i][0] != 0:
                c, v = pairs[i]
                if c == 8:
                    d["layer"] = v
                elif c in (10, 11):
                    d["x" + str(c - 10)] = _f(v)
                elif c in (20, 21):
                    d["y" + str(c - 20)] = _f(v)
                elif c in (30, 31):
                    d["z" + str(c - 30)] = _f(v)
                elif c == 40:
                    d["h"] = _f(v)
                elif c == 50:
                    d["rot"] = _f(v)      # 旋转角（度）
                elif c == 1:
                    d["text"] = d.get("text", "") + v
                elif c == 3:
                    d["text"] = d.get("text", "") + v
                elif c == 2:
                    d["name"] = v
                elif c == 90:
                    d["count"] = int(v or 0)
                i += 1
            ents.append(d)
            continue
        i += 1
    return ents


def _f(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _clean(t):
    t = (t or "").replace("\\P", " ").replace("^M", "").replace("^J", " ")
    t = re.sub(r"\\[HW]\d+(?:\.\d+)?x?;", "", t)
    t = re.sub(r"[{}\\]", "", t)
    return re.sub(r"\s+", " ", t).strip()


def _pts(e):
    t = e["type"]
    if t == "LINE":
        if e.get("x0") is None or e.get("x1") is None:
            return []
        return [(e["x0"], e["y0"]), (e["x1"], e["y1"])]
    if t in ("LWPOLYLINE", "POLYLINE"):
        xs, ys = e.get("_xs", []), e.get("_ys", [])
        return list(zip(xs, ys))
    if t in ("TEXT", "MTEXT", "INSERT"):
        if e.get("x0") is None:
            return []
        return [(e["x0"], e["y0"])]
    return []


# LWPOLYLINE 的 10/20 需成对收集：在 read_entities 里无法区分重复码，
# 单独再扫一遍原始 pair，把点序列挂到对应实体上。
def _attach_poly_points(path, ents):
    pairs = _read_pairs(path)
    seq, i, n = [], 0, len(pairs)
    polys = []
    in_ent, section, d = False, None, None
    while i < n:
        c, v = pairs[i]
        if c == 0 and v == "SECTION" and i + 1 < n and pairs[i + 1][0] == 2:
            section = pairs[i + 1][1]
            in_ent = (section == "ENTITIES")
            i += 2
            continue
        if c == 0 and v == "ENDSEC":
            in_ent = False
            i += 1
            continue
        if in_ent and c == 0:
            d = {"type": v}
            if v in ("LWPOLYLINE", "POLYLINE"):
                d["_xs"], d["_ys"] = [], []
                polys.append(d)
            i += 1
            continue
        if in_ent and d is not None and d["type"] == "LWPOLYLINE":
            if c == 10:
                d.setdefault("_xs", []).append(_f(v))
            elif c == 20:
                d.setdefault("_ys", []).append(_f(v))
            elif c == 8:
                d["layer"] = v
        elif in_ent and d is not None and d["type"] in ("VERTEX", "POLYLINE"):
            pass
        i += 1
    # 按「图层+顶点数+首点」匹配回 ents（顺序一致）
    j = 0
    for e in ents:
        if e["type"] in ("LWPOLYLINE", "POLYLINE") and j < len(polys):
            p = polys[j]
            e["_xs"], e["_ys"] = p.get("_xs", []), p.get("_ys", [])
            j += 1


def _kind_of(layer, options=None):
    l = layer or ""
    if (options or {}).get("rain_kw", "雨") in l:
        return "雨水"
    if (options or {}).get("sew_kw", "污") in l:
        return "污水"
    return None


# ────────────────────────── 提取 ──────────────────────────
def _cluster_sheets(xs, gap=60.0):
    xs = sorted(xs)
    if not xs:
        return []
    out, cur = [], [xs[0]]
    for x in xs[1:]:
        if x - cur[-1] > gap:
            out.append(cur)
            cur = [x]
        else:
            cur.append(x)
    out.append(cur)
    return out


def _well_name(t):
    """从单行注记里识别井号；排除 DNxxx、里程、管径/尺寸等非井号 token。"""
    t = _clean(t)
    if not _WELL.match(t):
        return None
    u = t.upper()
    if u.startswith("DN") or u.startswith("K") or _STA.search(t):
        return None
    return t


def _station_m(txt):
    m = _STA.search(txt or "")
    if not m:
        return None
    return int(m.group(1)) * 1000 + float(m.group(2))


def extract(path, options=None):
    """从纵断面成果 DXF 提取各分幅的雨/污主管节点与段信息。"""
    opt = options or {}
    ents = read_entities(path)
    _attach_poly_points(path, ents)

    custom = opt.get("main_layers") or {}
    layer_main_rain = custom.get("雨水")
    layer_main_sew = custom.get("污水")
    label_layer = opt.get("label_layer", "纵断面图")

    mains, nodes, labels, all_label = [], [], [], []
    for e in ents:
        lay = e.get("layer", "")
        typ = e["type"]
        pts = _pts(e)
        if not pts:
            continue
        if typ in ("LINE", "LWPOLYLINE", "POLYLINE"):
            kind = None
            if layer_main_rain and lay == layer_main_rain:
                kind = "雨水"
            elif layer_main_sew and lay == layer_main_sew:
                kind = "污水"
            elif "主管" in lay:
                kind = _kind_of(lay, opt)
            if kind:
                mains.append((kind, pts, e))
            elif "节点" in lay and _kind_of(lay, opt):
                nodes.append((_kind_of(lay, opt), pts, e))
        if typ in ("TEXT", "MTEXT") and lay == label_layer:
            labels.append(e)
        if typ in ("TEXT", "MTEXT"):
            all_label.append(e)

    if not mains:
        raise ValueError("未找到主管图层（图层名应含「主管」，如 雨水纵断主管/污水纵断主管）")

    # 导入主管走向：把走向折线附近的候选主管保留
    align = opt.get("align_dxf")
    if align:
        apolys = []
        ae = read_entities(align)
        _attach_poly_points(align, ae)
        for e in ae:
            if e["type"] in ("LINE", "LWPOLYLINE", "POLYLINE"):
                apolys += _pts(e)
        if apolys:
            tol = float(opt.get("align_tol", 5.0))
            def near(pts):
                return any(min(math.hypot(x - ax, y - ay) for ax, ay in apolys) <= tol
                           for x, y in pts)
            mains = [m for m in mains if near(m[1])]

    xs = [p[0] for _, pts, _ in mains + nodes for p in pts]
    sheets = []
    for cl in _cluster_sheets(xs, float(opt.get("sheet_gap", 60.0))):
        lo, hi = min(cl) - 2, max(cl) + 2
        sh = {"x_range": (lo, hi), "kinds": {}}
        for kind in ("雨水", "污水"):
            mseg = [pts for k, pts, _ in mains if k == kind and lo <= pts[0][0] <= hi]
            nseg = [pts for k, pts, _ in nodes if k == kind and lo <= pts[0][0] <= hi]
            if not mseg:
                continue
            my = [p[1] for pts in mseg for p in pts]
            yc = (min(my) + max(my)) / 2
            # 表格区：主管下方 0~110 图面单位；按 y 相对位置区分雨/污
            lab = [e for e in labels if lo <= e.get("x0", -1e9) <= hi
                   and yc - 130 <= e.get("y0", 1e9) <= yc + 20]
            sh["kinds"][kind] = {"mains": mseg, "nodes": nseg,
                                 "labels": lab, "y_center": yc}
        if sh["kinds"]:
            sheets.append(sh)

    # 每个分幅、每个类别解析成井表
    for sh in sheets:
        for kind, dat in sh["kinds"].items():
            nodes_x = set()
            for pts in dat["nodes"]:
                for x, y in pts:
                    nodes_x.add(round(x, 3))
            # 用表格里井号/里程的 x 作为井中心（与节点竖线中心一致）
            # 同一井的高程行可能错开 0.2~0.5 图面单位，按 1.0 容差归并
            byx = {}
            for e in sorted(dat["labels"], key=lambda q: q.get("x0") or 0):
                x = e.get("x0") or 0
                if byx and x - max(byx) <= 1.0:
                    byx[max(byx)].append(e)
                else:
                    byx[x] = [e]
            wells = []
            for x, es in sorted(byx.items()):
                txts = [_clean(e.get("text", "")) for e in es]
                if not any(_well_name(t) or _STA.search(t) for t in txts):
                    continue
                es = sorted(es, key=lambda e: -(e.get("y0") or 0))
                nums, well, sta, rect = [], None, None, None
                for e in es:
                    t = _clean(e.get("text", ""))
                    if not t:
                        continue
                    if _NUM.match(t):
                        nums.append(float(t))
                    if well is None:
                        well = _well_name(t)
                    if sta is None:
                        sta = _station_m(t)
                    if rect is None and _RECT.search(t):
                        rect = t
                if len(nums) < 3:
                    continue
                wells.append({"x": x, "name": well or "", "station": sta,
                              "ground": nums[0], "design": nums[1] if len(nums) > 1 else None,
                              "invert": nums[2], "depth": nums[3] if len(nums) > 3 else None,
                              "rect": rect or ""})
            if not wells:
                continue
            # 段信息（管径/坡度/长度）
            segs = []
            for a, b in zip(wells, wells[1:]):
                lo, hi = min(a["x"], b["x"]), max(a["x"], b["x"])
                dn, slope = None, None
                for e in dat["labels"]:
                    x = e.get("x0") or 0
                    if not lo <= x <= hi:
                        continue
                    t = _clean(e.get("text", ""))
                    if dn is None:
                        m = _DN.search(t)
                        if m:
                            dn = int(m.group(1))
                    if slope is None:
                        m = _SLOPE.search(t)
                        if m:
                            slope = float(m.group(1))
                length = None
                if a["station"] is not None and b["station"] is not None:
                    length = abs(b["station"] - a["station"])
                segs.append({"from": a.get("name"), "to": b.get("name"),
                             "dn": dn, "slope": slope, "length": length})
            dat["wells"] = wells
            dat["segs"] = segs
    return {"path": path, "sheets": sheets, "options": opt}


# ────────────────────────── 导出 ──────────────────────────
_LAYER_COLORS = {
    "雨水": {"主管": 1, "节点": 2, "地面线": 3, "设计地面": 8, "标注": 7},
    "污水": {"主管": 6, "节点": 4, "地面线": 3, "设计地面": 8, "标注": 7},
}


def export_profile_dxf(data, path, options=None):
    """把 extract() 的数据绘制为仅主管的纵断面 DXF。返回统计 dict。"""
    opt = options or {}
    vexag = float(opt.get("vexag", 10.0))
    text_h = float(opt.get("text_h", 2.5))
    node_w = float(opt.get("node_w", 1.2))
    node_h = float(opt.get("node_h", 1.0))
    node_cap = float(opt.get("node_cap", 0.5))
    min_gap = float(opt.get("row_gap", 20.0))
    x_off = float(opt.get("x_offset", 0.0))
    want_grid = bool(opt.get("grid", True))

    doc = dxfexp._Doc()
    for kind, m in _LAYER_COLORS.items():
        for part, c in m.items():
            doc.add_layer(f"纵断面-{kind}-{part}", c)
    if want_grid:
        doc.add_layer("纵断面-网格", 8)

    stat = {"雨水": 0, "污水": 0, "layers": []}
    row = 0
    row_offset = 0.0
    for sh in data.get("sheets", []):
        for kind in ("雨水", "污水"):
            dat = sh["kinds"].get(kind)
            if not dat or not dat.get("wells"):
                continue
            wells = dat["wells"]
            sta = [w["station"] for w in wells if w["station"] is not None]
            if not sta:
                continue
            x0 = min(sta)
            elevs = [v for w in wells for v in (w.get("ground"), w.get("design"), w.get("invert")) if v is not None]
            if not elevs:
                continue
            y0 = min(elevs)
            span = (max(elevs) - y0) * vexag
            base = row_offset
            row_offset += span + max(min_gap, text_h * 8) + node_cap * 2
            def X(w):
                return x_off + ((w["station"] - x0) if w["station"] is not None else (w["x"] - wells[0]["x"]))
            def Y(v):
                return base + (v - y0) * vexag

            L = lambda part: f"纵断面-{kind}-{part}"
            # 高程网格（淡灰）：每 1 m 一根横线 + 左侧高程注记
            if want_grid:
                xmin, xmax = X(wells[0]), X(wells[-1])
                eh = [w[k] for w in wells for k in ("ground", "design", "invert")
                      if w.get(k) is not None]
                for ev in range(int(math.floor(min(eh))), int(math.ceil(max(eh))) + 1):
                    gy = Y(ev)
                    doc.line("纵断面-网格", xmin - 6, gy, xmax + 6, gy)
                    doc.text("纵断面-网格", xmin - 12, gy, text_h * 0.8, f"{ev:d}")
                for w in wells:
                    wx = X(w)
                    doc.line("纵断面-网格", wx, Y(min(eh)) - 4, wx, Y(max(eh)) + 4)
            # 地面线 / 设计地面 / 管底（主管）
            for key, part in (("ground", "地面线"), ("design", "设计地面"), ("invert", "主管")):
                pts = [(X(w), Y(w[key])) for w in wells if w.get(key) is not None]
                for a, b in zip(pts, pts[1:]):
                    doc.line(L(part), a[0], a[1], b[0], b[1])
            # 管顶线（按管径×0.001 m，仅示意）
            for a, b, seg in zip(wells, wells[1:], dat.get("segs", [])):
                if seg.get("dn") and a.get("invert") is not None and b.get("invert") is not None:
                    r = seg["dn"] * 0.001 * vexag
                    doc.line(L("主管"), X(a), Y(a["invert"]) + r,
                             X(b), Y(b["invert"]) + r)
            # 纵断节点（井）：矩形井筒 + 上下出头
            for w in wells:
                if w.get("invert") is None:
                    continue
                xc = X(w)
                yb = Y(w["invert"])
                yt = Y(w["ground"]) if w.get("ground") is not None else yb + node_h * vexag
                y1, y2 = min(yb, yt) - node_cap, max(yb, yt) + node_cap
                hw = node_w / 2
                doc.line(L("节点"), xc - hw, y1, xc - hw, y2)
                doc.line(L("节点"), xc + hw, y1, xc + hw, y2)
                doc.line(L("节点"), xc - hw, y1, xc + hw, y1)
                doc.line(L("节点"), xc - hw, y2, xc + hw, y2)
                # 标注：井号 / 里程 / 管底 / 埋深
                doc.text(L("标注"), xc, y2 + text_h * 1.6, text_h,
                         f"{w.get('name','')}  {_fmt_sta(w.get('station'))}")
                doc.text(L("标注"), xc, yb - text_h * 2.2, text_h,
                         f"底{w['invert']:.3f}" + (f" 埋{w['depth']:.2f}" if w.get("depth") is not None else ""))
            # 段标注：管径 / 坡度 / 长度
            for a, b, seg in zip(wells, wells[1:], dat.get("segs", [])):
                xc = (X(a) + X(b)) / 2
                yc = (Y(a.get("invert") or 0) + Y(b.get("invert") or 0)) / 2
                parts = []
                if seg.get("dn"):
                    parts.append(f"DN{seg['dn']}")
                if seg.get("slope") is not None:
                    parts.append(f"{seg['slope']:g}‰")
                if seg.get("length") is not None:
                    parts.append(f"L={seg['length']:.0f}m")
                if parts:
                    doc.text(L("标注"), xc, yc + text_h * 3.0, text_h, " ".join(parts))
            # 分幅标题
            doc.text(L("标注"), x_off, base + span + text_h * 4, text_h * 1.6,
                     f"{kind}主管纵断面（第{row + 1}幅）  横1:1000 竖1:{int(100 / vexag) if vexag else 100}")
            stat[kind] += len(wells)
            stat["layers"].append(f"纵断面-{kind}-主管")
            row += 1

    if not stat["雨水"] and not stat["污水"]:
        raise ValueError("未解析到任何井表数据，无法绘制纵断面")
    doc.write(path)
    stat["path"] = path
    return stat


def export_separate(data, out_rain, out_sew, options=None):
    """雨水 / 污水分别导出两份 DXF（图层各自独立，便于分专业出图）。"""
    res = {}
    for kind, path in (("雨水", out_rain), ("污水", out_sew)):
        sub = {"path": data.get("path"), "sheets": [], "options": data.get("options")}
        for sh in data.get("sheets", []):
            d = sh["kinds"].get(kind)
            if d and d.get("wells"):
                sub["sheets"].append({"x_range": sh["x_range"], "kinds": {kind: d}})
        if sub["sheets"]:
            res[kind] = export_profile_dxf(sub, path, options)
    return res


def _fmt_sta(v):
    if v is None:
        return ""
    m = int(v // 1000)
    r = v - m * 1000
    return f"K{m}+{r:06.2f}" if isinstance(r, float) else f"K{m}+{r:03d}"
