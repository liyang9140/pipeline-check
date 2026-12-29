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

from . import dxfexp, planview, profile_dxf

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
        # 末端延伸（分叉点有多条候选时优先走最长的管段＝主管方向，支管留作另链）
        while True:
            tail = chain[-1]
            hit, best = None, -1.0
            for j in range(len(segs)):
                if used[j]:
                    continue
                a, b = segs[j]
                nxt = None
                if near(a, tail):
                    nxt = b
                elif near(b, tail):
                    nxt = a
                if nxt is None:
                    continue
                L = _dist(a[:2], b[:2])
                if L > best:
                    best, hit = L, (j, nxt)
            if not hit:
                break
            used[hit[0]] = True
            chain.append(hit[1])
        # 首端延伸（同样优先长管段）
        while True:
            head = chain[0]
            hit, best = None, -1.0
            for j in range(len(segs)):
                if used[j]:
                    continue
                a, b = segs[j]
                nxt = None
                if near(b, head):
                    nxt = a
                elif near(a, head):
                    nxt = b
                if nxt is None:
                    continue
                L = _dist(a[:2], b[:2])
                if L > best:
                    best, hit = L, (j, nxt)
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
                  f"（合并间距≤{gap:g}m；分叉处优先走长管段）")
        if len(chains) > 1:
            ds = sorted(d for d in (
                min(_dist(a[:2], b[:2]) for a in chains[i] for b in chains[j])
                for i in range(len(chains)) for j in range(i + 1, len(chains))) if d > tol)
            if ds:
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


def _short_road(v):
    """道路名截短：「嘉唐公路（树屏路-绿意路）」→「嘉唐公路」，平面图标管位用。"""
    s = str(v or "").strip()
    if not s:
        return ""
    s = re.split(r"[（(]", s)[0].strip()
    return s[:9]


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
        # 文件名区分雨/污（XYSP/XYSL=雨水，XWSP/XWSL=污水），平面图按类别取用
        up = fn.upper()
        kind = "雨水" if "_XY" in up else ("污水" if "_XW" in up else "")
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
                    "name": "",
                    "kind": kind,
                    "road": _short_road(rec(row, "RoadName")),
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
                    lines.append({"a": sh.points[0][:2], "b": sh.points[-1][:2],
                                  "dn": d, "kind": kind, "gid": gid,
                                  "geom": [(p[0], p[1]) for p in sh.points]})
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


_SKIP_REPORT = ("检查报告", "审核", "意见", "汇总", "说明")

_REPORT_COLS = ("name", "east", "north")


def _iter_result_tables(dirs):
    """逐个产出 (报告路径, 点号表)，供调用方按命中率择优。"""
    seen, cands = set(), []
    for d in dirs:
        if not d or not os.path.isdir(d):
            continue
        base = os.path.abspath(d)
        depth0 = base.count(os.sep)
        for root, _sub, files in os.walk(base):
            if os.path.abspath(root).count(os.sep) - depth0 > 1:
                _sub[:] = []
                continue
            for fn in files:
                low = fn.lower()
                if not low.endswith((".doc", ".docx", ".pdf")):
                    continue
                if any(k in fn for k in _SKIP_REPORT):
                    continue
                p = os.path.join(root, fn)
                if p in seen:
                    continue
                seen.add(p)
                cands.append(p)
    # Word 优先（有表格结构，解析快），PDF 其次
    cands.sort(key=lambda p: (0 if p.lower().endswith((".doc", ".docx")) else 1, p))
    for p in cands:
        try:
            from . import rep as repmod
            r = repmod.parse(p)
        except Exception:  # noqa: BLE001
            continue
        rows = [x for x in (r.get("result_rows") or [])
                if str(x.get("name") or "").strip()
                and x.get("east") is not None and x.get("north") is not None]
        if len(rows) >= 3:
            yield p, rows


def _match_by_coord(pts, rows, tol=0.6):
    """成果表点号按坐标一对一贴到 SHP 点：返回 {点键: 点号}。

    贪心：所有 (距离, 点, 行) 三元组按距离升序，各取一次，避免两个点抢同一个号。
    """
    pairs = []
    for k, p in pts.items():
        for i, r in enumerate(rows):
            d = math.hypot(p["x"] - r["east"], p["y"] - r["north"])
            if d <= tol:
                pairs.append((d, k, i))
    pairs.sort()
    used_p, used_c, out = set(), set(), {}
    for _d, k, i in pairs:
        if k in used_p or i in used_c:
            continue
        used_p.add(k)
        used_c.add(i)
        out[k] = str(rows[i]["name"]).strip()
    return out


def fill_names_from_report(survey, dirs, tol=0.6, log=print):
    """无 MDB 时，用项目成果报告的点号按坐标回填到 SHP 点。

    成果表列：点号 / 横坐标（东）/ 纵坐标（北）/ 管线标高 / 埋深 / 地面标高；
    SHP 的 shape 坐标就是 (东, 北)，实测 51/51 命中（≤0.6 m 一对一贪心）。
    同一目录可能混着相邻项目的成果报告（坐标对不上），按命中率择优。
    """
    pts = survey.get("pts", {})
    if not pts:
        return 0
    best = None
    for path, rows in _iter_result_tables(dirs):
        hit = _match_by_coord(pts, rows, tol)
        if not hit:
            _log(log, f"  跳过 {os.path.basename(path)}（{len(rows)} 行，坐标不匹配）")
            continue
        n = len(hit)
        if best is None or n > best[0]:
            best = (n, path, len(rows), hit)
        if n >= len(pts) * 0.9:
            break
    if not best:
        _log(log, "  未找到与本项目坐标相符的成果表点号")
        return 0
    # 只保留命中最多的那份结果（前面可能被其它报告临时写过名字，清掉重写）
    for p in pts.values():
        p["name"] = ""
    for k, nm in best[3].items():
        pts[k]["name"] = nm
    _log(log, f"  成果表点号：{os.path.basename(best[1])} → "
              f"回填 {best[0]}/{len(pts)} 个管线点（≤{tol} m）")
    return best[0]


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
                name = (names.get(str(hit.get("gid") or "").upper(), "")
                        or hit.get("name", "") or hit.get("code", ""))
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
                    "road": hit.get("road") or "",
                })
            out[kind].append({"nodes": nodes, "sta_end": sta})
    _fix_names(out, log)
    return out


def _fix_names(out, log=print):
    """InfoCode 常是图幅号（如 041083，32 个点只有 3 个值），不能当井号。

    判据：有名字的点里唯一率 < 60% 即视为无效，按管线顺序重编 YS01/WS01…；
    同一坐标（分叉井）沿用同一编号，保证图上不出现两个不同号的同一口井。
    有 MDB 的项目走真实井号，不受影响。
    """
    alln = [n for chs in out.values() for c in chs for n in c["nodes"]]
    if not alln:
        return
    named = [n["name"] for n in alln if n["name"]]
    if named and len(set(named)) / len(named) >= 0.6:
        return
    prefix = {"雨水": "YS", "污水": "WS"}
    seen = {}
    for kind, chs in out.items():
        pf = prefix.get(kind, "P")
        k = 0
        for c in chs:
            for n in c["nodes"]:
                key = (kind, round(n["x"], 1), round(n["y"], 1))
                if key not in seen:
                    k += 1
                    seen[key] = f"{pf}{k:02d}"
                n["name"] = seen[key]
    rate = f"{len(set(named)) / len(named):.0%}" if named else "0%"
    _log(log, f"  未取到真实井号（InfoCode 唯一率 {rate}，多为图幅号），"
              f"已按管线顺序编号 YS01/WS01…；提供项目 MDB 可回填真实井号")


# ────────────────── 断面绘制 ──────────────────
_LAYERS = {
    "管底": 1, "管顶": 3, "地面线": 8, "井节点": 7,
    # 网格三级、各自独立图层（任一可单独关闭）：横网格与井位竖网格同色 8 号灰，
    # 交织成统一断面网格；整桩竖网格用 253 淡一档，不抢主线（v3.13）
    "横网格": 8, "竖网格": 8, "整桩网格": 253, "标注": 2, "标题": 5,
}

# 图形单位/米（@1:1）。设计图「管线纵断面.dxf」实测：横 1:1000 时 1 m 里程 = 0.5 单位，
# 竖 1:100 时 1 m 高程 = 5 单位 —— 两者都是 500/分母，故取 500 作统一换算系数。
# v3.12 之前直接用「1 单位 = 1 m」（X 干脆没乘 h_den），出图比设计图整整大 2 倍。
U_PER_M = 500.0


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
    """粗略估算文字宽度（中文 1.0 字高、西文 0.85），用于居中定位与避让判断。

    西文原先按 0.7 估，比 CAD 里 GB 字体的实际宽度偏小，井号密集时
    会误判为不重叠（YS1001 压住 YS13），故按 0.85 取偏保守值。
    """
    return sum(h * (1.0 if ord(c) > 127 else 1.05) for c in str(s))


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


class _Sheet:
    """一份纵断面图的绘图环境：比例、字高、井筒尺寸、平面带参数，只算一次。"""

    def __init__(self, doc, kind, opt, log, dn):
        self.doc = doc
        self.kind = kind
        self.opt = opt
        self.log = log
        h_den = float(opt.get("h_den", 1000.0)) or 1000.0
        v_den = float(opt.get("v_den", 100.0)) or 100.0
        self.h_den, self.v_den = h_den, v_den
        self.hs = U_PER_M / h_den            # 横向：每米里程 → 图形单位
        self.vs = U_PER_M / v_den            # 纵向：每米高程 → 图形单位
        self.vexag = self.vs / self.hs       # = h_den / v_den
        self.node_w = float(opt.get("node_w", 1.2))
        self.node_h = float(opt.get("node_h", 1.0))
        self.cap = float(opt.get("node_cap", 0.5))
        self.text_h = float(opt.get("text_h", 2.5))
        self.grid_step = float(opt.get("grid_step", 20.0))
        self.grid_h = float(opt.get("grid_h_step", 1.0)) or 1.0
        self.dn = dn

        # ── 平面带参数（v3.16）──
        self.want_plan = bool(opt.get("plan", True))
        self.plan_w = float(opt.get("plan_width", 20.0) or 20.0)
        if self.plan_w < 4.0:
            self.plan_w = 4.0
        self.plan_h = self.plan_w * self.hs        # 带宽在图上的高度（真比例）
        # 字高：标注条已挪到带外，不再受带宽挤字；按纵断面字高的 0.5 倍、
        # 且不超过带宽的 0.13 倍（带宽给很大时字也不至于大到压住管线）
        self.plan_pt = float(opt.get("plan_text_h", 0.0) or 0.0) or min(
            self.text_h * 0.5, self.plan_h * 0.13)
        self.plan_strip = planview.strip_h(self.plan_pt)   # 带下四行标注条高度
        self.plan_pad = self.plan_strip + self.plan_pt * 1.9   # 标注条 + 转折角小字，带下留白
        self.plan_gap = self.text_h * 6.0          # 带宽上沿到纵断图底（放竖排桩号）
        self.design = opt.get("_plan_design")      # 已读好的设计平面图元（原样全量）
        self.road = opt.get("_plan_road")          # 道路中心线折线（算「管位」用）
        self.want_other = bool(opt.get("plan_other", False))   # 平面带是否叠其他类别管线
        if self.want_plan and self.design is None and str(opt.get("plan_design") or "").strip():
            # 直接调 export_measured 时自己读一遍（走 run/export_all 时已预读）
            dp = str(opt.get("plan_design")).strip().strip('"')
            if os.path.isfile(dp):
                _log(log, f"  设计平面叠底：{os.path.basename(dp)}")
                self.design = planview.read_design(dp, log=log)
                self.road = planview.center_curves(self.design, opt.get("plan_center_layer"))
            else:
                _log(log, f"  设计平面 DXF 不存在，跳过叠底：{dp}")

    def L(self, part):
        return f"纵断面-{self.kind}-{part}"


class _Chain:
    """一条连续段（链）的绘图坐标系：里程→x、高程→y，以及带边 / 留白。"""

    def __init__(self, sh, ch, ybase, zlo, zhi, plan_y):
        self.sh = sh
        self.ch = ch
        self.nodes = ch["nodes"]
        self.ybase = ybase
        self.zlo, self.zhi = zlo, zhi
        self.sta_max = ch["sta_end"] or 0.0
        self.plan_y = plan_y
        self.band_lo = plan_y - sh.plan_h / 2.0        # 平面带下沿
        self.band_hi = plan_y + sh.plan_h / 2.0        # 平面带上沿
        self.x_lo = -10.0 * sh.hs
        # 右留白：出平面时多留一点——带下标注条里最后一两座井常常挤在桩号末端，
        # 让位后标注还要再往右拖一段，留窄了就得整条丢掉（v3.16）
        self.x_hi = self.X(self.sta_max) + (20.0 * sh.hs if sh.want_plan else 10.0 * sh.hs)

    def X(self, sta):
        return sta * self.sh.hs

    def Y(self, v):
        return self.ybase + (v or 0.0) * self.sh.vs


def _layout_rows(chains, sh):
    """每条链的高程范围（含管顶）→ 自下而上排图的行基准，避免段间重叠。"""
    rows, ycursor = [], 0.0
    for ch in chains:
        es = []
        for n in ch["nodes"]:
            if n["ground"] is not None:
                es.append(n["ground"])
            if n["bottom"] is not None:
                es.append(n["bottom"])
                es.append(n["bottom"] + (n.get("dn_next") or sh.dn))
        if not es:
            es = [0.0]
        lo, hi = min(es), max(es)
        # 由下往上排：平面带在最下，其上留出桩号行，再往上才是纵断面
        floor = ycursor + (sh.plan_pad + sh.plan_h + sh.plan_gap if sh.want_plan else 0.0)
        ybase = floor - lo * sh.vs
        plan_y = ycursor + sh.plan_pad + sh.plan_h / 2.0 if sh.want_plan else 0.0
        rows.append((ybase, lo, hi, plan_y))
        ycursor = ybase + hi * sh.vs + 9.0 * sh.vs     # 段间距 ≈ 9 m 高程当量
    return rows


def _well_boxes(cc):
    """井筒几何先算一遍：网格、井壁、管段都要按它让位。"""
    sh = cc.sh
    box = {}
    for n in cc.nodes:
        if n["bottom"] is None:
            continue
        xc = cc.X(n["sta"])
        yb = cc.Y(n["bottom"])
        yt = (cc.Y(n["ground"]) if n["ground"] is not None
              else yb + sh.node_h * sh.vs)
        y1, y2 = min(yb, yt) - sh.cap, max(yb, yt) + sh.cap
        dseg = n.get("dn_next") or sh.dn
        # 管顶在断面上的 y（管道穿越井筒的那一段），井壁在此让开
        box[(round(n["sta"], 3), round(n["bottom"], 3))] = (
            xc, yb, yt, y1, y2, yb, yb + dseg * sh.vs)
    return box


def _plan_names(cc):
    """井号文字层级预排：竖网格顶端要越过最高的那层井号，先算好。"""
    sh = cc.sh
    name_plan = {}             # id(n) -> (row, left, 文字宽)
    row_end = [-1e9] * 4       # 各层右边界，用于多层错开避让
    for n in cc.nodes:
        if n["bottom"] is None:
            continue
        w_nm = _tw(n["name"] or "-", sh.text_h)
        left = cc.X(n["sta"]) + sh.text_h * 0.34
        row = None
        for r in range(len(row_end)):
            if left >= row_end[r] + sh.text_h * 0.6:
                row = r
                break
        if row is None:
            row = min(range(len(row_end)), key=lambda r: row_end[r])
        row_end[row] = left + w_nm
        name_plan[id(n)] = (row, left, w_nm)
    row_max = max((v[0] for v in name_plan.values()), default=0)
    return name_plan, row_max


def _draw_axes(cc, name_plan, row_max):
    """① 横向网格 + 左侧高程注记；② 竖网格（每井一根）+ 整桩网格与竖排桩号。"""
    sh = cc.sh
    doc, L = sh.doc, sh.L
    X, Y = cc.X, cc.Y
    text_h = sh.text_h
    grid_step, grid_h = sh.grid_step, sh.grid_h
    x_lo, x_hi = cc.x_lo, cc.x_hi
    nodes = cc.nodes
    zlo, zhi = cc.zlo, cc.zhi
    band_lo, band_hi = cc.band_lo, cc.band_hi
    want_plan = sh.want_plan
    sta_max = cc.sta_max

    # ① 横向网格：按高程等间距（默认 1 m）横贯全段 + 左侧高程注记
    #    自「不低于管底的第一根整米线」起：往下画就会伸进平面带与桩号区
    #    （v3.16 出平纵断面后尤其明显）
    e0 = math.ceil(zlo / grid_h - 1e-9) * grid_h
    e1 = math.ceil(zhi / grid_h) * grid_h
    ev = e0
    while ev <= e1 + 1e-6:
        gy = Y(ev)
        doc.line(L("横网格"), x_lo, gy, x_hi, gy)
        doc.text(L("横网格"), x_lo - text_h * 1.9, gy - text_h * 0.34,
                 text_h * 0.7, f"{ev:.0f}")
        ev += grid_h

    # ② 竖向网格：每口雨污水节点一根，自图底贯通至图顶、纵向穿过井筒，
    #    与横向网格交织成断面网格（v3.13：上版在井筒处断开，看着像没有纵网格）。
    #    单独占「竖网格」图层，可整层关掉。
    #    v3.16：出平纵断面时，网格一直贯到平面带底边，井位上下对齐一目了然。
    #    v3.16：带下是标注条，网格止于带底，免得竖线穿字。
    g_lo = band_lo if want_plan else (Y(zlo) - text_h * 1.2)
    g_hi = Y(zhi) + text_h * (1.2 + 1.45 * row_max)   # 图顶，压过最高一层井号
    well_gx = set()
    for n in nodes:
        gx = X(n["sta"])
        well_gx.add(round(gx, 3))
        doc.line(L("竖网格"), gx, g_lo, gx, g_hi)

    # 整桩竖网格：更淡的次级网格，与井位竖线重合时不重复画；
    # 桩号文字竖排（旋转 90°）：出平面时放在平面带与纵断面之间的空档里
    # （两边共用同一排桩号，正好咬合），不出平面时放在图底下方（v3.13）
    s = 0.0
    while s <= sta_max + 1e-6:
        gx = X(s)
        if round(gx, 3) not in well_gx:
            doc.line(L("整桩网格"), gx, g_lo, gx, g_hi)
        txt = _fmt_sta(s)
        h_s = text_h * 0.55
        w_s = _tw(txt, h_s)            # 竖排后占的是 y 方向长度
        y_sta = (band_hi + text_h * 0.45 if want_plan
                 else g_lo - text_h * 0.55 - w_s)
        doc.text(L("标注"), gx + h_s * 0.32, y_sta, h_s, txt, rot=90)
        s += grid_step


def _draw_pipes(cc):
    """③ 地面线；④ 管底线 + 管顶线（止于井壁外沿，井内不画管）。"""
    sh = cc.sh
    doc, L = sh.doc, sh.L
    X, Y = cc.X, cc.Y
    text_h, node_w, vs, dn = sh.text_h, sh.node_w, sh.vs, sh.dn
    nodes = cc.nodes

    # ③ 地面线（成果库 GroundH）
    gpts = [n for n in nodes if n["ground"] is not None]
    for a, b in zip(gpts, gpts[1:]):
        doc.line(L("地面线"), X(a["sta"]), Y(a["ground"]),
                 X(b["sta"]), Y(b["ground"]))

    # ④ 管底线 + 管顶线：只画两井之间的管段，止于井壁外沿——
    #    井筒内部（节点）不再画管道线，井里干净、不留穿越的线头（v3.13）
    bs = [n for n in nodes if n["bottom"] is not None]
    hw = node_w / 2.0
    for a, b in zip(bs, bs[1:]):
        dseg = a.get("dn_next") or dn
        xa, xb = X(a["sta"]), X(b["sta"])
        if xb - xa <= 2 * hw + 1e-9:            # 两井贴太近，没有管段可画
            continue
        x0, x1 = xa + hw, xb - hw
        t0 = (x0 - xa) / (xb - xa)
        t1 = (x1 - xa) / (xb - xa)
        b0 = a["bottom"] + (b["bottom"] - a["bottom"]) * t0
        b1 = a["bottom"] + (b["bottom"] - a["bottom"]) * t1
        doc.line(L("管底"), x0, Y(b0), x1, Y(b1))
        doc.line(L("管顶"), x0, Y(b0) + dseg * vs, x1, Y(b1) + dseg * vs)


def _draw_wells(cc, box, name_plan):
    """⑤ 井筒（管底贯通至地面、上下出头）+ 井号引线 + 井底/埋深两行小字。"""
    sh = cc.sh
    doc, L = sh.doc, sh.L
    X, Y = cc.X, cc.Y
    text_h, node_w, cap, vs = sh.text_h, sh.node_w, sh.cap, sh.vs
    nodes = cc.nodes

    # ⑤ 井节点：井筒自管底贯通至地面，上下出头，四边成完整矩形框
    #    （v3.13：管道线不再进井，井壁无需开口，井筒就是干净的框）
    sub_end = [-1e9] * 4      # 井筒下方「底/埋」各层右边界
    for n in nodes:
        if n["bottom"] is None:
            continue
        xc, yb, yt, y1, y2, p_lo, p_hi = box[(round(n["sta"], 3),
                                              round(n["bottom"], 3))]
        hw = node_w / 2.0
        doc.line(L("井节点"), xc - hw, y1, xc - hw, y2)
        doc.line(L("井节点"), xc + hw, y1, xc + hw, y2)
        doc.line(L("井节点"), xc - hw, y1, xc + hw, y1)
        doc.line(L("井节点"), xc - hw, y2, xc + hw, y2)
        # 井号在筒顶上方：引线 + 文字，确保不压井筒、不被竖网格划断。
        # 相邻井距离过近时逐层上移（最多 4 层），引线跟着延长（v3.10.3）
        # 井号靠竖网格右侧起笔（左端离开中线），竖线就不会从字心穿过去；
        # 引线由井筒顶斜拉到文字左下角（v3.13 纵网格贯通后新增）
        nm = n["name"] or "-"
        row, left, _w = name_plan[id(n)]
        ytxt = y2 + cap + text_h * 0.15 + row * text_h * 1.45
        doc.line(L("标注"), xc, y2, left - text_h * 0.12, ytxt - text_h * 0.16)
        doc.text(L("标注"), left, ytxt, text_h, nm)
        # 井筒下方「底 x.xxx / 埋 x.xx」两行：密集段同样分层往下让，
        # 否则 5~8 m 的小间距会糊成一团（v3.12）
        sub_h = text_h * 0.62
        t_bot = f"底{n['bottom']:.3f}"
        t_bur = (f"埋{n['ground'] - n['bottom']:.2f}"
                 if n["ground"] is not None else "")
        sub_w = max(_tw(t_bot, sub_h), _tw(t_bur, sub_h))
        sub_left = xc + text_h * 0.34          # 同样避开中线的竖网格
        sub_row = None
        for r in range(len(sub_end)):
            if sub_left >= sub_end[r] + text_h * 0.3:
                sub_row = r
                break
        if sub_row is None:
            sub_row = min(range(len(sub_end)), key=lambda r: sub_end[r])
        sub_end[sub_row] = sub_left + sub_w
        ysub = y1 - text_h * 1.15 - sub_row * sub_h * 2.35
        doc.text(L("标注"), sub_left, ysub, sub_h, t_bot)
        if t_bur:
            doc.text(L("标注"), sub_left, ysub - sub_h * 1.15, sub_h, t_bur)


def _draw_dn_labels(cc):
    """⑥ 段中标注：两井正中间标一次管径（短段往上错层）。"""
    sh = cc.sh
    doc, L = sh.doc, sh.L
    X, Y = cc.X, cc.Y
    text_h, dn, vs = sh.text_h, sh.dn, sh.vs
    nodes = cc.nodes

    # ⑥ 段中标注：两井正中间标一次管径（管顶上方，不压管线）；段太短放不下
    #    时抬到第二行，保证「两井之间只有一个 DN」（v3.12）
    dn_h = text_h * 0.55
    dn_end = [-1e9] * 3        # 管径标注 3 行，右边界；短段挨着时往上错层
    seen_x = set()
    bs = [n for n in nodes if n["bottom"] is not None]
    for a, b in zip(bs, bs[1:]):
        Lseg = b["sta"] - a["sta"]
        if Lseg <= 0:
            continue
        dseg = a.get("dn_next") or dn
        txt_dn = f"DN{int(round(dseg * 1000))}"
        xm = X((a["sta"] + b["sta"]) / 2.0)
        key = round(xm, 2)
        if key in seen_x:
            continue
        seen_x.add(key)
        ym = (Y(a["bottom"]) + Y(b["bottom"])) / 2.0 + dseg * vs
        w_dn = _tw(txt_dn, dn_h)
        r = None
        for i in range(len(dn_end)):
            if xm - w_dn / 2.0 >= dn_end[i] + dn_h * 0.5:
                r = i
                break
        if r is None:
            r = min(range(len(dn_end)), key=lambda i: dn_end[i])
        dn_end[r] = xm + w_dn / 2.0
        _ctext(doc, L("标注"), xm, ym + text_h * (0.35 + r * 1.15), dn_h, txt_dn)


def _draw_title(cc, axis, row_max):
    """⑦ 段标题（井号多层时整体抬高，避免压住编号）。"""
    sh = cc.sh
    doc, L = sh.doc, sh.L
    text_h = sh.text_h
    kind = sh.kind
    h_den, v_den, vexag = sh.h_den, sh.v_den, sh.vexag
    dn, want_plan, plan_w = sh.dn, sh.want_plan, sh.plan_w
    nodes = cc.nodes
    zhi = cc.zhi

    dns = [n.get("dn_next") for n in nodes if n.get("dn_next")]
    dn_txt = (f"DN{int(min(dns) * 1000)}~{int(max(dns) * 1000)}" if dns
              else f"DN{int(dn * 1000)}")
    brg = ""
    if axis is not None:
        az_, sect_ = axis.bearing()
        brg = f"  走向{sect_}{az_:.0f}°"
    doc.text(L("标题"), cc.x_lo,
             cc.Y(zhi) + text_h * (4.7 + row_max * 1.45), text_h * 1.35,
             f"{kind}主管{'平纵断面' if want_plan else '纵断面'}  "
             f"1:{int(h_den)}/{int(v_den)}  夸张{int(round(vexag))}×  {dn_txt}  "
             f"{len(nodes)}座{brg}"
             + (f"  平面带宽{plan_w:g}m" if want_plan else ""))


def export_measured(data, survey, path, kind, options=None, log=print):
    """把某类（雨水/污水）的全部连续段绘制到一份 DXF。

    图幅换算（v3.12）：横向 1 m 里程 = 500/h_den 图形单位，纵向 1 m 高程 =
    500/v_den 单位；竖向夸张 = 两者之比 = h_den/v_den。默认 1:1000/1:100 时
    横 0.5 单位/m、竖 5 单位/m，与设计图「管线纵断面.dxf」完全一致（旧版没乘
    分母，出图比设计图大 2 倍，且改横向比例不生效）。

    平纵断面（v3.16）：options["plan"] 为真时，每段纵断面下方再加一条
    **沿里程展开的平面带**（见 planview）：同一里程同一条竖网格上下贯通，
    井位严格对齐；带宽、字高、设计平面叠底均可选。

    v3.19：绘图步骤拆成 _draw_axes / _draw_pipes / _draw_wells / _draw_dn_labels
    / _draw_title（每段的 ①~⑦，按原顺序调用），本函数只做参数准备、排版、
    平面带与日志汇总；输出与原版逐字节一致。
    """
    opt = options or {}
    dn = float(opt.get("default_dn", 0.0)) or _chain_dn(
        [n for c in data.get(kind, []) for n in c["nodes"]], survey, opt)

    doc = dxfexp._Doc()
    sh = _Sheet(doc, kind, opt, log, dn)

    chains = data.get(kind, [])
    if not chains:
        raise ValueError(f"{kind}主管走向为空，无法导出")

    for part, color in _LAYERS.items():
        doc.add_layer(f"纵断面-{kind}-{part}", color)

    rows = _layout_rows(chains, sh)

    total_nodes = 0
    total_plan = 0
    plan_skip = 0
    plan_lead = 0
    plan_dtext = 0
    plan_dout = 0
    plan_dover = 0
    plan_opipes = 0
    for ch, (ybase, zlo, zhi, plan_y) in zip(chains, rows):
        cc = _Chain(sh, ch, ybase, zlo, zhi, plan_y)
        total_nodes += len(cc.nodes)

        box = _well_boxes(cc)
        name_plan, row_max = _plan_names(cc)
        _draw_axes(cc, name_plan, row_max)
        _draw_pipes(cc)
        _draw_wells(cc, box, name_plan)
        _draw_dn_labels(cc)
        axis = planview.Axis(cc.nodes) if sh.want_plan else None
        _draw_title(cc, axis, row_max)

        # ⑧ 平面带（v3.16）：与纵断面同一里程刻度，井位上下对齐
        if sh.want_plan:
            st = planview.draw(
                doc, kind, axis, cc.nodes, survey, plan_y, sh.hs,
                sh.plan_w / 2.0, sh.plan_pt, cc.x_lo, cc.x_hi,
                design=sh.design, road=sh.road, log=log,
                other=sh.want_other)
            total_plan += st["wells"]
            plan_skip += st["skip"]
            plan_lead += st["lead"]
            plan_dtext += st["dtext"]
            plan_dout += st["dout"]
            plan_dover += st["dover"]
            plan_opipes += st["opipes"]
            # 带宽左侧竖排小字，标明这一条是平面（带身 + 标注条整体居中标）
            doc.text(sh.L("标注"), cc.x_lo - sh.plan_pt * 1.4,
                     cc.band_lo - sh.plan_strip * 0.62, sh.plan_pt * 0.8, "平面图", rot=90)

    path = _write_or_rename(doc, path, log)
    _log(log, f"  {kind}{'平纵断面' if sh.want_plan else '纵断面'}导出："
              f"{len(chains)} 段 / {total_nodes} 井 → {os.path.basename(path)}")
    if sh.want_plan:
        _log(log, f"    平面带：带宽 {sh.plan_w:g} m（两侧各 {sh.plan_w / 2:g} m）、"
                  f"字高 {sh.plan_pt:.2f}、共 {total_plan} 井标注"
                  + (f"（{plan_lead} 口井密让位加引线）" if plan_lead else "")
                  + (f"（{plan_skip} 口井过密未标）" if plan_skip else ""))
        if plan_opipes:
            _log(log, f"    其他管线：{plan_opipes} 段（淡灰 9 号，"
                      f"图层「平面-{kind}-其他-*」，可单独关掉）")
        if plan_dtext or plan_dout:
            _log(log, f"    设计平面：带内文字 {plan_dtext} 条（灰 8 号，随图层可关）"
                      + (f"，{plan_dover} 条挤在一起已原位保留" if plan_dover else "")
                      + (f"，{plan_dout} 条在带宽/里程外" if plan_dout else ""))
    return {"kind": kind, "chains": len(chains), "nodes": total_nodes,
            "path": path, "dn": dn, "vexag": sh.vexag,
            "scale": f"1:{int(sh.h_den)} / 1:{int(sh.v_den)}",
            "unit_h": sh.hs, "unit_v": sh.vs,
            "plan": sh.want_plan, "plan_wells": total_plan, "plan_width": sh.plan_w,
            "plan_skip": plan_skip, "plan_lead": plan_lead,
            "plan_dtext": plan_dtext, "plan_dout": plan_dout,
            "plan_dover": plan_dover, "plan_other": plan_opipes}


def _write_or_rename(doc, path, log=print):
    """写 DXF；目标被 CAD 占用时自动改名，不中断导出（用户常开着图纸）。"""
    try:
        doc.write(path)
        return path
    except PermissionError:
        import time
        base, ext = os.path.splitext(path)
        alt = f"{base}_{time.strftime('%H%M%S')}{ext}"
        doc.write(alt)
        _log(log, f"  目标文件被占用（CAD 里打开着），改写到 {os.path.basename(alt)}")
        return alt


def export_all(data, survey, rain_path, sew_path, options=None, log=print):
    """雨水/污水各出一份；设计平面 DXF 只读一次，两类共用同一份（全量）。"""
    opt = options or {}
    design_all = None
    dp = str(opt.get("plan_design") or "").strip().strip('"')
    if opt.get("plan", True) and dp:
        if os.path.isfile(dp):
            _log(log, f"设计平面叠底：{os.path.basename(dp)}")
            design_all = planview.read_design(dp, log=log)   # 不再按类别过滤
        else:
            _log(log, f"设计平面 DXF 不存在，跳过叠底：{dp}")

    out = {}
    for kind, path in (("雨水", rain_path), ("污水", sew_path)):
        if not data.get(kind):
            continue
        o = dict(opt)
        if design_all:
            # v3.17：设计图「零取舍」——雨、污、燃气、给水、道路、建筑、图框文字
            # 全部照搬，两类带里都叠（图层按原名分开，不要看的自己关层）。
            # 以前按图层名带「雨」「污」过滤，用户做燃气/给水时会被整批评丢掉。
            o["_plan_design"] = design_all
            o["_plan_road"] = planview.center_curves(
                design_all, opt.get("plan_center_layer"))
        out[kind] = export_measured(data, survey, path, kind, o, log)
    return out


def run(align_path, data_dir, rain_path, sew_path, options=None, log=print):
    """一步完成：读走向 → 读成果库 → 绘制两份 DXF。"""
    opt = options or {}
    align = load_alignment(align_path, opt, log)
    survey = load_survey(data_dir, log)
    d_align = os.path.dirname(os.path.abspath(align_path))
    d_data = os.path.abspath(data_dir) if data_dir else ""
    names = load_names_from_mdb(d_align, log)
    if not names:
        # DXF 不在项目根时，再到成果库目录找 MDB
        names = load_names_from_mdb(d_data, log)
    if not names:
        # 散装 SHP 无点号字段：用项目成果报告的点号按坐标回填
        fill_names_from_report(survey, [d_align, d_data], log=log)
    data = build_nodes(align, survey, names, opt, log)
    return export_all(data, survey, rain_path, sew_path, opt, log)
