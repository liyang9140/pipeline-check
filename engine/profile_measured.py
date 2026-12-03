# -*- coding: utf-8 -*-
"""实测主管纵断面 DXF（v3.10）。

数据源（不再依赖「纵断面源 DXF」那份设计样式图）：
  1) 主管走向 DXF：图层名含「雨/污」+「主管走向」，LINE 的 (x,y) 是平面位置，
     Z 就是成果库里的管底标高（已验证与 XYSL/XWSL 的 Z 完全一致）；
  2) 成果数据库：SHP/MDB（XYP/XWP 点表、XYL/XWL 线表），按坐标/GlobalID
     回填井号、地面高程、管底高程、管径、埋深。

输出：
  雨水、污水各一份**连续**纵断面 DXF，图层：
    纵断面-{kind}-管底 / -管顶 / -地面线 / -井节点 / -竖网格 / -横网格 / -整桩网格 / -标注
  横轴按累计里程、纵轴按高程×竖向夸张展绘。

连续绘制规则（v3.10）：
  主管走向 DXF 里首尾相接的 LINE 先拼成链；若两条链首尾平面间距
  ≤ join_gap（默认 10 m，界面可改），视为同一段连续管线，合并为一条断面、
  里程连续累计；只有间距 > join_gap 才另起一段。这样仅仅因为主管走向
  DXF 拆成多段折线，不会被误画成多幅。

样式对齐设计图（管线纵断面.dxf）：
  · 纵横双向网格：竖网格每井一根 + 整桩淡线，横网格按高程等间距（默认 1 m）
    横贯全段，左侧注记高程；
  · 井节点为井筒：井壁自管底贯通至地面，上下各出头 node_cap，四边成框；
  · 管底 / 管顶 / 地面线分三层，逐段按成果线表管径。

比例：横向 1:h_den、纵向 1:v_den，竖向夸张 = h_den / v_den（默认 1000/100 = 10）。
"""
import math
import os
import re

from . import dxfexp, profile_dxf

_KIND_RE = re.compile(r"(雨|污)")


def _dist(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


# ────────────────── 主管走向 DXF ──────────────────
def _join_chains(segs, tol):
    """把首尾相接的 LINE 拼成连续链；不相接的各自成链。"""
    segs = [list(s) for s in segs]
    used, chains = [False] * len(segs), []

    def near(p, q):
        return _dist(p, q) <= tol

    for i in range(len(segs)):
        if used[i]:
            continue
        used[i] = True
        chain = [segs[i][0], segs[i][1]]
        # 末端延伸
        while True:
            tail = chain[-1]
            hit = None
            for j in range(len(segs)):
                if used[j]:
                    continue
                a, b = segs[j]
                if near(a, tail):
                    hit = (j, b)
                    break
                if near(b, tail):
                    hit = (j, a)
                    break
            if not hit:
                break
            used[hit[0]] = True
            chain.append(hit[1])
        # 首端延伸
        while True:
            head = chain[0]
            hit = None
            for j in range(len(segs)):
                if used[j]:
                    continue
                a, b = segs[j]
                if near(b, head):
                    hit = (j, a)
                    break
                if near(a, head):
                    hit = (j, b)
                    break
            if not hit:
                break
            used[hit[0]] = True
            chain.insert(0, hit[1])
        chains.append(chain)
    return chains


def load_alignment(path, options=None, log=print):
    """读主管走向 DXF → {'雨水': [[(x,y,z),...], ...], '污水': [...]}

    interval ≤ join_gap 的链会合并为同一条连续断面（见 _merge_chains）。
    """
    opt = options or {}
    tol = float(opt.get("align_tol", 0.5))
    gap = float(opt.get("join_gap", 10.0))
    ents = profile_dxf.read_entities(path)
    by = {"雨水": [], "污水": []}
    for e in ents:
        if e.get("type") != "LINE":
            continue
        lay = e.get("layer", "")
        if "雨" in lay and "主管" in lay:
            kind = "雨水"
        elif "污" in lay and "主管" in lay:
            kind = "污水"
        elif "雨" in lay:
            kind = "雨水"
        elif "污" in lay:
            kind = "污水"
        else:
            continue
        if e.get("x0") is None or e.get("x1") is None:
            continue
        a = (e["x0"], e["y0"], e.get("z0") or 0.0)
        b = (e["x1"], e["y1"], e.get("z1") or 0.0)
        by[kind].append((a, b))
    out = {}
    for kind, segs in by.items():
        chains = _join_chains(segs, tol)
        chains = _merge_chains(chains, gap, tol)
        out[kind] = chains
        _log(log, f"  {kind}主管走向：{len(segs)} 条线 → {len(chains)} 段连续断面"
                  f"（合并间距≤{gap:g}m）")
        if len(chains) > 1:
            ds = sorted(min(_dist(a[:2], b[:2]) for a in chains[i] for b in chains[j])
                        for i in range(len(chains)) for j in range(i + 1, len(chains)))
            _log(log, f"    段间最近间距 {ds[0]:.1f}~{ds[-1]:.1f} m；"
                      f"若要把相邻碎段并进来，把「分段间隔」调到 > {ds[0]:.0f} m")
    return {"chains": out, "path": path}


def _merge_chains(chains, gap, tol=0.5):
    """把首尾间距 ≤ gap 的链合并成一条连续断面；> gap 才分段。

    合并时保留真实平面间距，里程由 build_nodes 沿点序累加，跨接段自然计入。
    重复绘制（同一条线画两遍、方向相反）的链先剔除，避免合并后折返。
    """
    segs = _drop_duplicates([list(c) for c in chains if len(c) >= 2], tol)
    if gap <= 0 or len(segs) < 2:
        return segs
    changed = True
    while changed and len(segs) > 1:
        changed = False
        for i in range(len(segs)):
            if changed:
                break
            for j in range(len(segs)):
                if i == j:
                    continue
                A, B = segs[i], segs[j]
                cands = {
                    "tail-head": (_dist(A[-1][:2], B[0][:2]), A + B),
                    "tail-tail": (_dist(A[-1][:2], B[-1][:2]), A + B[::-1]),
                    "head-head": (_dist(A[0][:2], B[0][:2]), A[::-1] + B),
                    "head-tail": (_dist(A[0][:2], B[-1][:2]), B + A),
                }
                _key, (d, new) = min(cands.items(), key=lambda kv: kv[1][0])
                if d > gap:
                    continue
                if d <= tol:
                    # 端点重合：去掉重复的接缝点，避免同一井位画两次
                    new = _dedup(new, tol)
                segs[i] = new
                segs.pop(j)
                changed = True
                break
    return segs


def _dedup(pts, tol):
    out = [pts[0]]
    for p in pts[1:]:
        if _dist(p[:2], out[-1][:2]) > tol:
            out.append(p)
    return out


def _drop_duplicates(chains, tol):
    """剔除完全重复的链（同一条线画了两遍，含方向相反的情况）。

    判据：两端点重合 且 链长相差 <5%（只看端点会把环形两路径误判为重复）。
    """
    def plen(c):
        return sum(_dist(a[:2], b[:2]) for a, b in zip(c, c[1:]))

    keep = []
    for c in chains:
        lc = plen(c)
        dup = False
        for k in keep:
            lk = plen(k)
            if abs(lk - lc) > max(1.0, 0.05 * max(lk, lc)):
                continue
            same = (_dist(k[0][:2], c[0][:2]) <= tol and _dist(k[-1][:2], c[-1][:2]) <= tol)
            rev = (_dist(k[0][:2], c[-1][:2]) <= tol and _dist(k[-1][:2], c[0][:2]) <= tol)
            if same or rev:
                dup = True
                break
        if not dup:
            keep.append(c)
    return keep


# ────────────────── 成果库回填 ──────────────────
def _f(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def load_survey(data_dir, log=print):
    """读成果 SHP 点/线表 → 点空间索引 + 井号映射。"""
    try:
        import shapefile
    except ImportError:
        _log(log, "  未安装 pyshp，井号/地面高程将由主管走向 DXF 的 Z 代替")
        return {"pts": {}, "names": {}, "dn": {}}

    pts, names, dn, lines = {}, {}, {}, []
    if not data_dir or not os.path.isdir(data_dir):
        return {"pts": {}, "names": {}, "dn": {}, "lines": []}

    for fn in sorted(os.listdir(data_dir)):
        low = fn.lower()
        if not low.endswith(".shp"):
            continue
        is_pt = low.endswith("p.shp")
        is_ln = low.endswith("l.shp")
        if not (is_pt or is_ln):
            continue
        try:
            r = shapefile.Reader(os.path.join(data_dir, fn), encoding="gbk")
        except Exception as e:  # noqa: BLE001
            _log(log, f"  读取 {fn} 失败：{e}")
            continue
        fields = [f[0] for f in r.fields[1:]]

        def rec(row, key, default=None):
            if key not in fields:
                return default
            return row[fields.index(key)]

        if is_pt:
            for row, sh in zip(r.records(), r.shapes()):
                if not sh.points:
                    continue
                x, y = sh.points[0][:2]
                k = (round(x, 1), round(y, 1))
                pts[k] = {
                    "x": x, "y": y,
                    "ground": _f(rec(row, "GroundH")),
                    "bottom": _f(rec(row, "BottomH")),
                    "code": str(rec(row, "InfoCode") or "").strip(),
                    "gid": str(rec(row, "GID") or "").strip(),
                    "z": (sh.z[0] if getattr(sh, "z", None) else None),
                }
            _log(log, f"  {fn}：{len(r)} 点")
        else:
            for row, sh in zip(r.records(), r.shapes()):
                gid = str(rec(row, "GID") or "").strip()
                h = _f(rec(row, "Height"))
                w = _f(rec(row, "Width"))
                d = max([v for v in (h, w) if v] or [0]) / 1000.0
                dn[gid] = d
                if len(sh.points) >= 2 and d:
                    lines.append({"a": sh.points[0][:2], "b": sh.points[-1][:2], "dn": d})
    return {"pts": pts, "names": names, "dn": dn, "lines": lines}


def load_names_from_mdb(project_dir, log=print):
    """从项目 MDB 的 XWSP/XYSP 按 GlobalID 取点号。"""
    if not project_dir or not os.path.isdir(project_dir):
        return {}
    mdb = None
    for root, _dirs, files in os.walk(project_dir):
        for f in files:
            if f.lower().endswith(".mdb"):
                mdb = os.path.join(root, f)
                break
        if mdb:
            break
    if not mdb:
        return {}
    try:
        from . import datasource
        tables = datasource.read_mdb(mdb, project_dir, log=lambda *_: None)
    except Exception as e:  # noqa: BLE001
        _log(log, f"  MDB 点号读取跳过：{e}")
        return {}
    out = {}
    for t, rows in (tables or {}).items():
        if t.upper() not in ("XWSP", "XYSP"):
            continue
        for r in rows:
            g = str(r.get("GlobalID") or "").strip()
            nm = str(r.get("点号") or "").strip()
            if g and nm:
                out[g.upper()] = nm
    _log(log, f"  MDB 点号：{len(out)} 条")
    return out


def build_nodes(align, survey, names, options=None, log=print):
    """给每条链的节点回填属性，累计里程。"""
    tol = float((options or {}).get("match_tol", 0.6))
    pts = survey.get("pts", {})
    out = {"雨水": [], "污水": []}
    for kind, chains in align["chains"].items():
        for chain in chains:
            sta = 0.0
            nodes = []
            for i, (x, y, z) in enumerate(chain):
                if i:
                    sta += _dist(chain[i - 1][:2], (x, y))
                hit, bestd = None, 1e9
                for (px, py), p in pts.items():
                    d = _dist((x, y), (px, py))
                    if d < bestd:
                        bestd, hit = d, p
                if hit is None or bestd > tol:
                    hit = {"ground": None, "bottom": None, "code": "", "gid": "", "z": z}
                bottom = hit.get("bottom")
                if bottom is None:
                    bottom = z if z else hit.get("z")
                name = names.get(str(hit.get("gid") or "").upper(), "") or hit.get("code", "")
                # 下一段管径：按线段端点匹配成果线表
                dn_next = None
                if i + 1 < len(chain):
                    nx, ny, _ = chain[i + 1]
                    for ln in survey.get("lines", []):
                        if (_dist((x, y), ln["a"]) <= tol and _dist((nx, ny), ln["b"]) <= tol) or \
                           (_dist((x, y), ln["b"]) <= tol and _dist((nx, ny), ln["a"]) <= tol):
                            dn_next = ln["dn"]
                            break
                nodes.append({
                    "x": x, "y": y, "sta": sta, "name": name,
                    "ground": hit.get("ground"), "bottom": bottom,
                    "gid": str(hit.get("gid") or "").upper(),
                    "dn_next": dn_next,
                })
            out[kind].append({"nodes": nodes, "sta_end": sta})
    return out


# ────────────────── 断面绘制 ──────────────────
_LAYERS = {
    "管底": 1, "管顶": 3, "地面线": 8, "井节点": 7,
    "竖网格": 8, "横网格": 8, "整桩网格": 253, "标注": 2, "标题": 5,
}


def _log(log, msg):
    try:
        log(msg)
    except Exception:  # noqa: BLE001
        pass


def _fmt_sta(v):
    k = int(v // 1000)
    m = v - k * 1000
    return f"K{k}+{m:06.2f}"


def _tw(s, h):
    """粗略估算文字宽度（中文按 1.0 字高、西文按 0.58），用于居中定位。"""
    return sum(h * (1.0 if ord(c) > 127 else 0.58) for c in str(s))


def _ctext(doc, layer, xc, y, h, s):
    """以 xc 为中线写单行文字（DXF TEXT 默认左下角对齐，这里手动左移）。"""
    s = str(s).strip()
    if s:
        doc.text(layer, xc - _tw(s, h) / 2.0, y, h, s)


def _chain_dn(nodes, survey, options):
    """链的平均管径（m）；可从 options['default_dn'] 覆盖。"""
    d = (options or {}).get("default_dn")
    if d:
        return float(d)
    vals = [n.get("dn_next", 0) for n in nodes]
    vals = [v for v in vals if v]
    return sum(vals) / len(vals) if vals else 0.6


def export_measured(data, survey, path, kind, options=None, log=print):
    """把某类（雨水/污水）的全部连续段绘制到一份 DXF。"""
    opt = options or {}
    h_den = float(opt.get("h_den", 1000.0))
    v_den = float(opt.get("v_den", 100.0))
    vexag = h_den / v_den if v_den else 10.0
    node_w = float(opt.get("node_w", 1.2))
    node_h = float(opt.get("node_h", 1.0))
    cap = float(opt.get("node_cap", 0.5))
    text_h = float(opt.get("text_h", 2.5))
    grid_step = float(opt.get("grid_step", 20.0))
    grid_h = float(opt.get("grid_h_step", 1.0)) or 1.0
    dn = float(opt.get("default_dn", 0.0)) or _chain_dn(
        [n for c in data.get(kind, []) for n in c["nodes"]], survey, opt)

    doc = dxfexp._Doc()
    for part, color in _LAYERS.items():
        doc.add_layer(f"纵断面-{kind}-{part}", color)
    L = lambda part: f"纵断面-{kind}-{part}"  # noqa: E731

    chains = data.get(kind, [])
    if not chains:
        raise ValueError(f"{kind}主管走向为空，无法导出")

    # 先算每条链的高程范围（含管顶），决定行偏移，避免段间重叠
    rows, ycursor = [], 0.0
    for ch in chains:
        es = []
        for n in ch["nodes"]:
            if n["ground"] is not None:
                es.append(n["ground"])
            if n["bottom"] is not None:
                es.append(n["bottom"])
                es.append(n["bottom"] + (n.get("dn_next") or dn))
        if not es:
            es = [0.0]
        lo, hi = min(es), max(es)
        rows.append((ycursor, lo, hi))
        ycursor += (hi - lo) * vexag + 85.0

    total_nodes = 0
    for ch, (ybase, zlo, zhi) in zip(chains, rows):
        nodes = ch["nodes"]
        total_nodes += len(nodes)
        escale = vexag
        X = lambda s: s                      # noqa: E731
        Y = lambda v: ybase + (v or 0) * escale  # noqa: E731
        sta_max = ch["sta_end"] or 0.0
        x_lo, x_hi = -8.0, sta_max + 8.0

        # ① 横向网格：按高程等间距（默认 1 m）横贯全段 + 左侧高程注记
        e0 = math.floor(zlo / grid_h) * grid_h
        e1 = math.ceil(zhi / grid_h) * grid_h
        ev = e0
        while ev <= e1 + 1e-6:
            gy = Y(ev)
            doc.line(L("横网格"), x_lo, gy, x_hi, gy)
            doc.text(L("横网格"), x_lo - text_h * 2.2, gy - text_h * 0.34,
                     text_h * 0.7, f"{ev:.0f}")
            ev += grid_h

        # ② 竖向网格：每井一根（主网格）+ 整桩淡线 + 里程注记
        for n in nodes:
            gg = n["ground"] if n["ground"] is not None else n["bottom"]
            bb = n["bottom"] if n["bottom"] is not None else gg
            doc.line(L("竖网格"), X(n["sta"]), Y(zhi) + text_h,
                     X(n["sta"]), Y(zlo) - text_h)
        s = 0.0
        while s <= sta_max + 1e-6:
            doc.line(L("整桩网格"), X(s), Y(zlo) - text_h * 1.2,
                     X(s), Y(zlo) - text_h * 3.0)
            doc.text(L("标注"), X(s) + text_h * 0.3, Y(zlo) - text_h * 4.2,
                     text_h * 0.75, _fmt_sta(s))
            s += grid_step

        # ③ 地面线（成果库 GroundH）
        gpts = [n for n in nodes if n["ground"] is not None]
        for a, b in zip(gpts, gpts[1:]):
            doc.line(L("地面线"), X(a["sta"]), Y(a["ground"]),
                     X(b["sta"]), Y(b["ground"]))

        # ④ 管底线 + 管顶线（逐段按成果线表管径，始终绘制）
        bs = [n for n in nodes if n["bottom"] is not None]
        for a, b in zip(bs, bs[1:]):
            dseg = a.get("dn_next") or dn
            doc.line(L("管底"), X(a["sta"]), Y(a["bottom"]),
                     X(b["sta"]), Y(b["bottom"]))
            doc.line(L("管顶"), X(a["sta"]), Y(a["bottom"]) + dseg * escale,
                     X(b["sta"]), Y(b["bottom"]) + dseg * escale)

        # ⑤ 井节点：井筒自管底贯通至地面（地面缺失时按 node_h），上下出头，四边成框
        for n in nodes:
            if n["bottom"] is None:
                continue
            xc = X(n["sta"])
            yb = Y(n["bottom"])
            yt = (Y(n["ground"]) if n["ground"] is not None
                  else yb + node_h * escale)
            y1, y2 = min(yb, yt) - cap, max(yb, yt) + cap
            hw = node_w / 2.0
            doc.line(L("井节点"), xc - hw, y1, xc - hw, y2)
            doc.line(L("井节点"), xc + hw, y1, xc + hw, y2)
            doc.line(L("井节点"), xc - hw, y1, xc + hw, y1)
            doc.line(L("井节点"), xc - hw, y2, xc + hw, y2)
            # 井号在筒顶（里程在下方整桩标尺上，不重复标）；管底/埋深在筒底
            _ctext(doc, L("标注"), xc, y2 + text_h * 0.4, text_h,
                   n["name"] or "-")
            _ctext(doc, L("标注"), xc, y1 - text_h * 1.5, text_h * 0.7,
                   f"底{n['bottom']:.3f}")
            if n["ground"] is not None:
                _ctext(doc, L("标注"), xc, y1 - text_h * 2.55, text_h * 0.66,
                       f"埋{n['ground'] - n['bottom']:.2f}")

        # ⑥ 段中标注：DN / 坡度 / 长度（贴管顶）
        for a, b in zip(bs, bs[1:]):
            Lseg = b["sta"] - a["sta"]
            if Lseg <= 0:
                continue
            dseg = a.get("dn_next") or dn
            xm = (a["sta"] + b["sta"]) / 2.0
            ym = (Y(a["bottom"]) + Y(b["bottom"])) / 2.0 + dseg * escale
            _ctext(doc, L("标注"), xm, ym + text_h * 0.3, text_h * 0.6,
                   f"DN{int(dseg * 1000)}")

        # ⑦ 段标题
        dns = [n.get("dn_next") for n in nodes if n.get("dn_next")]
        dn_txt = (f"DN{int(min(dns) * 1000)}~{int(max(dns) * 1000)}" if dns
                  else f"DN{int(dn * 1000)}")
        doc.text(L("标题"), x_lo, Y(zhi) + text_h * 3.4, text_h * 1.5,
                 f"{kind}主管实测纵断面  横1:{int(h_den)} 竖1:{int(v_den)}"
                 f"  竖向夸张{int(vexag)}×  管径{dn_txt}  井{len(nodes)} 座")

    doc.write(path)
    _log(log, f"  {kind}纵断面导出：{len(chains)} 段 / {total_nodes} 井 → {os.path.basename(path)}")
    return {"kind": kind, "chains": len(chains), "nodes": total_nodes,
            "path": path, "dn": dn, "vexag": vexag, "scale": f"1:{int(h_den)} / 1:{int(v_den)}"}


def export_all(data, survey, rain_path, sew_path, options=None, log=print):
    out = {}
    for kind, path in (("雨水", rain_path), ("污水", sew_path)):
        if data.get(kind):
            out[kind] = export_measured(data, survey, path, kind, options, log)
    return out


def run(align_path, data_dir, rain_path, sew_path, options=None, log=print):
    """一步完成：读走向 → 读成果库 → 绘制两份 DXF。"""
    opt = options or {}
    align = load_alignment(align_path, opt, log)
    survey = load_survey(data_dir, log)
    names = load_names_from_mdb(os.path.dirname(align_path), log)
    data = build_nodes(align, survey, names, opt, log)
    return export_all(data, survey, rain_path, sew_path, opt, log)
