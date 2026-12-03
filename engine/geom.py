# -*- coding: utf-8 -*-
"""管线几何计算：立面撞管分析、管长统计、纵断面路径串接。

口径与原「GXGC 管线数据库可视化与撞管分析系统 v2.1」完全一致，
区别只在数据载体：本工具用 shpio.load 的 dict（键 _east/_north/_geom/_z），
原工具用 Line/Pt 类。**坐标统一为 (东, 北)**。

撞管判定原理（原工具口径，逐字保留）：
  平面求交 → 排除窨井内共享节点交汇 → 交叉点按"端点地面高程−埋深"线性内插管底标高
  → 管顶 = 管底 + 管径 → 立面区间比较：
      两管顶均高于对方管底 → 撞管（立面重叠）
      否则垂直净距 < 阈值 → 净距不足
      端点缺地面高程 → 缺高程
"""
import math

TYPE_NAME = {"YS": "雨水", "WS": "污水", "JS": "给水", "GS": "给水", "RQ": "燃气",
             "DL": "电力", "TX": "通信", "RM": "热力", "GY": "工业"}
# 沿用原工具制图配色（雨水红 / 污水紫 / 给水蓝 / 燃气橙 / 电力黄 / 通信青）
TYPE_COLOR = {"YS": "#e74c3c", "WS": "#8e44ad", "JS": "#2980b9", "GS": "#e67e22",
              "RQ": "#e67e22", "DL": "#f1c40f", "TX": "#16a085", "RM": "#7f8c8d",
              "GY": "#7f8c8d"}
# AutoCAD 颜色索引（DXF 分层用）
TYPE_ACI = {"YS": 1, "WS": 6, "JS": 5, "GS": 30, "RQ": 30, "DL": 2, "TX": 4, "RM": 8,
            "GY": 8}
KIND_TXT = {"clash": "撞管", "warn": "净距不足", "ok": "正常", "unknown": "缺高程"}
KIND_ICON = {"clash": "⚠ ", "warn": "△ ", "ok": "", "unknown": "? "}


def num(v):
    try:
        if v is None or v == "":
            return None
        return float(v)
    except (TypeError, ValueError):
        return None


def gid(d):
    return str(d.get("GID") or d.get("GlobalID") or "").strip().upper()


def ptype(d):
    return str(d.get("Type") or "").strip()


def dia(d):
    return num(d.get("Height")) or 0.0


def ground_h(d):
    v = num(d.get("GroundH"))
    return v


def bottom_h(d):
    return num(d.get("BottomH"))


def color_of(d):
    return TYPE_COLOR.get(ptype(d), "#34495e")


def name_of(d):
    """管线点显示名：优先报告成果表回填的点号，其次 Exp_No，最后 GID 短码。"""
    for k in ("_name", "Name", "Exp_No", "PointNo", "点号"):
        v = d.get(k)
        if v:
            return str(v).strip()
    g = gid(d)
    return g[:8] if g else ""


def geom_of(line):
    return line.get("_geom") or []


def zs_of(line, n=None):
    """把线的 Z 数组对齐到几何点数（PDB 可能是单值、两端值或逐点值）。"""
    geom = geom_of(line)
    n = n if n is not None else len(geom)
    z = line.get("_z") or []
    if not n:
        return []
    if not z:
        return [None] * n
    if len(z) == n:
        return list(z)
    if len(z) == 1:
        return [z[0]] * n
    return [z[0] + (z[-1] - z[0]) * i / (n - 1) for i in range(n)]


def seg_lens(pts):
    return [math.dist(pts[i], pts[i + 1]) for i in range(len(pts) - 1)]


def line_len(line):
    v = line.get("_len")
    if v is not None:
        return v
    return sum(seg_lens(geom_of(line)))


def seg_int(p1, p2, p3, p4):
    x1, y1 = p1
    x2, y2 = p2
    x3, y3 = p3
    x4, y4 = p4
    den = (x2 - x1) * (y4 - y3) - (y2 - y1) * (x4 - x3)
    if abs(den) < 1e-12:
        return None
    t = ((x3 - x1) * (y4 - y3) - (y3 - y1) * (x4 - x3)) / den
    u = ((x3 - x1) * (y2 - y1) - (y3 - y1) * (x2 - x1)) / den
    if 0 <= t <= 1 and 0 <= u <= 1:
        return t, u
    return None


def line_ends(line, pmap):
    """→ ((起管底, 终管底), (起地面, 终地面))；缺地面高程则对应项为 None。"""
    def end(node, deep):
        p = pmap.get(node)
        if p is not None:
            g = ground_h(p)
            if g is not None:
                return g - (deep or 0.0), g
        return None, None

    b0, g0 = end(str(line.get("StGlobalID") or "").upper(), num(line.get("StartDeep")))
    b1, g1 = end(str(line.get("EdGlobalID") or "").upper(), num(line.get("EndDeep")))
    return (b0, b1), (g0, g1)


def interp(v0, v1, t):
    if v0 is None and v1 is None:
        return None
    if v0 is None:
        return v1
    if v1 is None:
        return v0
    return v0 + (v1 - v0) * t


def _bbox(line):
    geom = geom_of(line)
    xs = [p[0] for p in geom]
    ys = [p[1] for p in geom]
    return min(xs), min(ys), max(xs), max(ys)


def clash_detect(lines, points, warn_gap=0.3):
    """立面撞管分析。返回逐交叉点明细（kind: clash/warn/ok/unknown）。"""
    pmap = {gid(p): p for p in points if gid(p)}
    ends = {gid(ln): line_ends(ln, pmap) for ln in lines}
    lens = {gid(ln): seg_lens(geom_of(ln)) for ln in lines}
    boxes = [_bbox(ln) for ln in lines]
    order = sorted(range(len(lines)), key=lambda i: boxes[i][0])

    def share_node(a, b):
        sa = str(a.get("StGlobalID") or "").upper()
        ea = str(a.get("EdGlobalID") or "").upper()
        return (sa and sa in (str(b.get("StGlobalID") or "").upper(),
                              str(b.get("EdGlobalID") or "").upper())) or \
               (ea and ea in (str(b.get("StGlobalID") or "").upper(),
                              str(b.get("EdGlobalID") or "").upper()))

    results = []
    n = len(lines)
    for oi in range(n):
        i = order[oi]
        a = lines[i]
        ax0, ay0, ax1, ay1 = boxes[i]
        (ab0, ab1), _ = ends[gid(a)]
        ga = geom_of(a)
        la = lens[gid(a)]
        for oj in range(oi + 1, n):
            j = order[oj]
            bx0, by0, bx1, by1 = boxes[j]
            if bx0 > ax1:                     # x 序扫描剪枝
                break
            if by1 < ay0 or by0 > ay1:
                continue
            b = lines[j]
            if share_node(a, b):
                continue
            (bb0, bb1), _ = ends[gid(b)]
            gb = geom_of(b)
            lb = lens[gid(b)]
            for k in range(len(ga) - 1):
                for m in range(len(gb) - 1):
                    r = seg_int(ga[k], ga[k + 1], gb[m], gb[m + 1])
                    if not r:
                        continue
                    ta, ua = r
                    eps = 0.003
                    if ta < eps or ta > 1 - eps or ua < eps or ua > 1 - eps:
                        continue
                    t_a = (sum(la[:k]) + ta * la[k]) / (sum(la) or 1)
                    t_b = (sum(lb[:m]) + ua * lb[m]) / (sum(lb) or 1)
                    z1 = interp(ab0, ab1, t_a)
                    z2 = interp(bb0, bb1, t_b)
                    pos = (ga[k][0] + (ga[k + 1][0] - ga[k][0]) * ta,
                           ga[k][1] + (ga[k + 1][1] - ga[k][1]) * ta)
                    item = {"l1": a, "l2": b, "pos": pos, "b1": z1, "b2": z2,
                            "t1": None, "t2": None, "gap": None, "kind": "unknown"}
                    if z1 is not None and z2 is not None:
                        d1 = dia(a) / 1000.0
                        d2 = dia(b) / 1000.0
                        t1, t2 = z1 + d1, z2 + d2
                        if z1 < t2 - 1e-9 and z2 < t1 - 1e-9:
                            item["kind"] = "clash"
                            item["gap"] = -(min(t1, t2) - max(z1, z2))
                        else:
                            item["gap"] = max(z1, z2) - min(t1, t2)
                            item["kind"] = "warn" if item["gap"] < warn_gap else "ok"
                        item["t1"], item["t2"] = t1, t2
                    results.append(item)
    return results


# ───────────────────────── 统计 ─────────────────────────

def compute_stats(lines):
    agg = {}
    for ln in lines:
        L = line_len(ln)
        key = (ptype(ln), dia(ln))
        cnt, tot = agg.get(key, (0, 0.0))
        agg[key] = (cnt + 1, tot + L)
    total = sum(v[1] for v in agg.values())
    rows = []
    for (t, d), (cnt, L) in sorted(agg.items(), key=lambda kv: (kv[0][0], -kv[0][1])):
        rows.append({"type": t, "dia": d, "count": cnt, "len": L,
                     "pct": (L / total * 100) if total else 0})
    return rows, total


def stats_conclusion(lines, rows, total):
    if not rows:
        return "数据库为空。"
    by_type = {}
    for r in rows:
        t = by_type.setdefault(r["type"], {"n": 0, "len": 0.0, "dias": []})
        t["n"] += r["count"]
        t["len"] += r["len"]
        t["dias"].append(r["dia"])
    depths = [d for ln in lines for d in
              (num(ln.get("StartDeep")), num(ln.get("EndDeep"))) if d]
    parts = [f"数据库共包含管线段 {len(lines)} 条，总长度 {total:.1f} m。"]
    for t, v in sorted(by_type.items()):
        ds = sorted(v["dias"])
        dr = f"Φ{ds[0]:g}" if ds[0] == ds[-1] else f"Φ{ds[0]:g}~Φ{ds[-1]:g}"
        parts.append(f"其中{TYPE_NAME.get(t, t)}管 {v['n']} 段共 {v['len']:.1f} m"
                     f"（占 {v['len'] / total * 100:.1f}%），管径 {dr}；")
    if depths:
        parts.append(f"管道埋深范围 {min(depths):.2f} ~ {max(depths):.2f} m。")
    big = max(rows, key=lambda r: r["len"])
    parts.append(f"最大单项为{TYPE_NAME.get(big['type'], big['type'])} Φ{big['dia']:g}，"
                 f"共 {big['len']:.1f} m，占管线总长的 {big['pct']:.1f}%。")
    return "".join(parts)


def compute_summary(lines, points):
    """汇总长度表（统计类型 / 统计结果），行序同汇总报表惯例。"""
    rows, total = compute_stats(lines)
    out = [("管点个数总计", f"{len(points)}")]
    by_type = {}
    for r in rows:
        by_type[r["type"]] = by_type.get(r["type"], 0.0) + r["len"]
    for t, L in sorted(by_type.items(), key=lambda kv: -kv[1]):
        out.append((TYPE_NAME.get(t, t), f"{L:.2f}米"))
    out.append(("管线长度总计", f"{total:.2f}米"))
    out.append(("管线段数总计", f"{len(lines)}"))
    for r in rows:
        out.append((f"{TYPE_NAME.get(r['type'], r['type'])}-管径: {r['dia']:g}",
                    f"{r['len']:.2f}米"))
    return out


# ───────────────────────── 纵断面 ─────────────────────────

JUNC_TOL = 10.0     # 默认接头容差 (m)：两端点平面距离 ≤ 此值即视为同一口井/同一条管线
DROP_MAX = 8.0      # 接头处管底高差上限 (m)：超过即判为两条不同管线，宁可断档


def _ends2(ln):
    g = geom_of(ln)
    if len(g) < 2:
        return None, None
    return g[0], g[-1]


def _node_end(ln):
    """→ (起点号, 终点号)，统一大写。"""
    return (str(ln.get("StGlobalID") or "").upper(),
            str(ln.get("EdGlobalID") or "").upper())


def _out_dir(ln, at_start):
    """从该端点「离开」这条线的单位方向（指向线内部）。"""
    g = geom_of(ln)
    if len(g) < 2:
        return None
    p, q = (g[0], g[1]) if at_start else (g[-1], g[-2])
    dx, dy = q[0] - p[0], q[1] - p[1]
    L = math.hypot(dx, dy) or 1.0
    return dx / L, dy / L


def _fwd_dir(ln, rev):
    """按 (rev) 指定的行进方向，在「出口端」的前进方向（指向行进方向）。"""
    g = geom_of(ln)
    if len(g) < 2:
        return None
    p, q = (g[1], g[0]) if rev else (g[-2], g[-1])
    dx, dy = q[0] - p[0], q[1] - p[1]
    L = math.hypot(dx, dy) or 1.0
    return dx / L, dy / L


def _head_dir(ln, rev):
    """按 (rev) 指定的行进方向，在「入口端」的前进方向（指向行进方向）。"""
    g = geom_of(ln)
    if len(g) < 2:
        return None
    p, q = (g[-2], g[-1]) if rev else (g[0], g[1])
    dx, dy = q[0] - p[0], q[1] - p[1]
    L = math.hypot(dx, dy) or 1.0
    return dx / L, dy / L


def _near_ends(ln, pt, tol):
    """→ [(at_start, dist)]：落在容差内的端点。"""
    p0, p1 = _ends2(ln)
    out = []
    if p0 is None:
        return out
    d = math.dist(p0, pt)
    if d <= tol:
        out.append((True, d))
    d = math.dist(p1, pt)
    if d <= tol:
        out.append((False, d))
    return out


def _z_at(ln, at_start):
    """该端点的管底标高（取线要素 Z，与纵断面同一数据源）。"""
    g = geom_of(ln)
    if len(g) < 2:
        return None
    zs = zs_of(ln, len(g))
    if not zs:
        return None
    return zs[0] if at_start else zs[-1]


def _pick_next(pool, used, node, fwd, tol, max_turn_deg, z_cur=None,
               max_dz=DROP_MAX):
    """在 node 处选「最顺」的后续段。

    评分以走向为主（dot 越大越接近直行），距离与长度只做微调——
    实际数据里管段常止于井壁而非井心，同一条管线的相邻段可以有 2~6 m 错位，
    纯按节点号/纯按距离都会把支管或隔壁平行管拐进来。「支管」就是在这里被
    判为不如主线顺、从而不予采信的那些段。

    另加一条高程守卫：接头处管底高差超过 max_dz 米，说明不是同一条管线
    （常见于同一条街上不同埋深的两套污水），宁可断开也不能连出一个尖峰。
    """
    cos_lim = math.cos(math.radians(max_turn_deg))
    best = None
    for ln in pool:
        if id(ln) in used:
            continue
        for at_start, dist in _near_ends(ln, node, tol):
            od = _out_dir(ln, at_start)
            if od is None:
                continue
            dot = od[0] * fwd[0] + od[1] * fwd[1]
            if dot < cos_lim:
                continue
            zc = _z_at(ln, at_start)
            if z_cur is not None and zc is not None:
                dz = abs(zc - z_cur)
                if dz > max_dz:
                    continue
                pen = max(0.0, dz - 2.0) * 0.12
            else:
                pen = 0.0
            L = line_len(ln)
            score = (dot + 0.0004 * min(L, 120.0)
                     - 0.03 * (dist / max(tol, 1e-6)) - pen)
            if best is None or score > best["score"]:
                best = {"line": ln, "rev": not at_start, "dot": dot,
                        "dist": dist, "score": score}
    return best


def _pick_jump(pool, used, node, fwd, gap_max=0.0):
    """没有容差内可接续段时，跳接到最近的剩余段（断档续接）。"""
    for relax in (False, True):
        best = None
        for ln in pool:
            if id(ln) in used:
                continue
            p0, p1 = _ends2(ln)
            if p0 is None:
                continue
            for at_start, p in ((True, p0), (False, p1)):
                dist = math.dist(p, node)
                if gap_max and dist > gap_max:
                    continue
                od = _out_dir(ln, at_start)
                if od is None:
                    continue
                dot = od[0] * fwd[0] + od[1] * fwd[1]
                if not relax and dot < -0.2:      # 首轮不接大角度折返
                    continue
                sc = -dist + 40.0 * dot
                if best is None or sc > best["score"]:
                    best = {"line": ln, "rev": not at_start, "dot": dot,
                            "dist": dist, "score": sc}
        if best is not None:
            return best
    return None


def _branches_at(pool, used, node, tol, exclude):
    """落在同一接头容差内、但未被选为后续段的同类管段 → 支管。"""
    out = []
    for ln in pool:
        if id(ln) in used or ln is exclude:
            continue
        ne = _near_ends(ln, node, tol)
        if ne:
            out.append((ln, min(ne, key=lambda z: z[1])[0]))
    return out


def smart_trace(lines, seed, tol=JUNC_TOL, same_type=True, same_dia=False,
                max_turn_deg=100.0, allow_jump=False, gap_max=0.0,
                collect_branches=True, max_branch=200):
    """智能串接「整条管线」：容差接头 + 走向优先，支管只记不串。

    返回 dict：
      track    [(line, rev), ...]    上游 → 下游
      gaps     [0.0, ...]            与 track 等长；gaps[i] = 第 i 段之前的断档距离
      branches [{line, d, pt, at_start}]  沿途支管（剖面里画成圆）
      note     处理说明
    """
    res = {"track": [], "gaps": [], "branches": [], "note": "", "tol": tol}
    if seed is None:
        return res
    pool = [ln for ln in lines if ln is not seed]
    if same_type:
        t0 = ptype(seed)
        pool = [ln for ln in pool if ptype(ln) == t0]
    if same_dia:
        d0 = dia(seed)
        pool = [ln for ln in pool if abs(dia(ln) - d0) < 1e-9]
    used = {id(seed)}

    fwd, fgaps, marks = [(seed, False)], [0.0], []

    def note_branches(node, chosen):
        if not collect_branches or len(marks) >= max_branch:
            return
        for bl, at_start in _branches_at(pool, used, node, tol, chosen):
            marks.append((node, bl, at_start))
            used.add(id(bl))          # 支管不参与主线串接

    while True:
        ln, rev = fwd[-1]
        p0, p1 = _ends2(ln)
        if p0 is None:
            break
        node = p0 if rev else p1
        fwdv = _fwd_dir(ln, rev)
        if fwdv is None:
            break
        c = _pick_next(pool, used, node, fwdv, tol, max_turn_deg,
                       _z_at(ln, rev))
        if c is None:
            if not allow_jump:
                break
            c = _pick_jump(pool, used, node, fwdv, gap_max)
            if c is None:
                break
            fgaps.append(c["dist"])
        else:
            fgaps.append(0.0)
        note_branches(node, c["line"])
        used.add(id(c["line"]))
        fwd.append((c["line"], c["rev"]))

    back, bgaps = [], []
    while True:
        cur = back[0] if back else (seed, False)
        ln, rev = cur
        p0, p1 = _ends2(ln)
        if p0 is None:
            break
        node = p1 if rev else p0
        fwdv = _head_dir(ln, rev)
        if fwdv is None:
            break
        fwdv = (-fwdv[0], -fwdv[1])
        c = _pick_next(pool, used, node, fwdv, tol, max_turn_deg,
                       _z_at(ln, not rev))
        if c is None:
            if not allow_jump:
                break
            c = _pick_jump(pool, used, node, fwdv, gap_max)
            if c is None:
                break
            bgaps.insert(0, c["dist"])
        else:
            bgaps.insert(0, 0.0)
        note_branches(node, c["line"])
        used.add(id(c["line"]))
        # 向上游延伸：新段排在路径头部，行进方向必须「远端 → 接头」，
        # 与 _pick_next 按「接头 → 远端」给出的 rev 相反。
        back.insert(0, (c["line"], not c["rev"]))

    track = back + fwd
    gaps = bgaps + fgaps
    if len(gaps) != len(track):
        gaps = [0.0] * len(track)

    # 支管定位：以路径各端点的接头里程为锚（跳接不计里程，与 track_profile 一致）
    if track:
        junc = []
        d = 0.0
        for i, (ln, rev) in enumerate(track):
            g = geom_of(ln)
            if rev:
                g = g[::-1]
            junc.append((d, g[0]))
            d += line_len(ln)
            junc.append((d, g[-1]))
        ids = {id(ln) for ln, _r in track}
        for node, bl, at_start in marks:
            if id(bl) in ids:
                continue
            best = min(junc, key=lambda z: math.dist(z[1], node))
            res["branches"].append({"line": bl, "d": best[0], "pt": best[1],
                                    "at_start": at_start})
            used.add(id(bl))
        # 兜底扫尾（v3.4）：凡端点落在接头容差内、却因走向/高程守卫没串进
        # 主线的同类管段，一律记为支管显示——此前这些段不进主线又不进支管，
        # 剖面上凭空消失，用户以为漏画。支管画圆（管底+管径），不算断档。
        if collect_branches:
            for ln in pool:
                if id(ln) in used:
                    continue
                p0, p1 = _ends2(ln)
                if p0 is None:
                    continue
                for at_start, p in ((True, p0), (False, p1)):
                    best = min(junc, key=lambda z: math.dist(z[1], p))
                    if math.dist(best[1], p) <= tol:
                        res["branches"].append({"line": ln, "d": best[0],
                                                "pt": best[1],
                                                "at_start": at_start})
                        used.add(id(ln))
                        break
    res["track"], res["gaps"] = track, gaps
    ng = sum(1 for v in gaps if v > 0.05)
    if ng:
        res["note"] = f"{ng} 处断档续接（共 {sum(v for v in gaps if v > 0.05):.0f} m）"
    if res["branches"]:
        res["note"] = (res["note"] + "，" if res["note"] else "") + \
                      f"{len(res['branches'])} 处支管"
    return res


def chain_selection(lines, tol=JUNC_TOL, gap_max=0.0):
    """把一组线按类别各自串成若干条路径（拉框多选用）。v3.4 口径：

    · 容差接头 + 走向优先串接，但**不做断档跳接**——两端点相距超过接头容差
      就是另一条管线，绝不并成一条（旧行为 gap_max=0 时跳接无距离上限，
      把相距几十米的两条管也串成了一条，不符合口径）；
    · 串不进任何路径的段每段自成一条路径，保证「框到哪里就显示哪里」；
    · 框内管线段全部以完整剖面显示，不再折叠成支管圆点
      （只要类别勾的是污水，框内的污水段就都出剖面，不看数据库点连通性）。

    返回 [smart_trace 结果, ...]，按路径总长降序；路径数 ≥ 类别数。
    """
    by_type = {}
    for ln in lines:
        by_type.setdefault(ptype(ln) or "?", []).append(ln)
    out = []
    for _t, group in by_type.items():
        unused = sorted(group, key=lambda x: -line_len(x))
        while unused:
            r = smart_trace(unused, unused[0], tol=tol, allow_jump=False,
                            collect_branches=False)
            used_ids = {id(x) for x, _v in r["track"]}
            unused = [x for x in unused if id(x) not in used_ids]
            out.append(r)
    out.sort(key=lambda r: -sum(line_len(x) for x, _v in r["track"]))
    return out


def chain_tracks(lines):
    """把选中的管线段按共享节点串接成若干条路径。返回 [[(line, rev), ...], ...]"""
    unused = list(lines)
    tracks = []

    def tail_end(t):
        ln, rev = t
        return str(ln.get("StGlobalID") or "").upper() if rev \
            else str(ln.get("EdGlobalID") or "").upper()

    def head_end(t):
        ln, rev = t
        return str(ln.get("EdGlobalID") or "").upper() if rev \
            else str(ln.get("StGlobalID") or "").upper()

    while unused:
        a = unused.pop(0)
        track = [(a, False)]
        while True:
            fe = tail_end(track[-1])
            k = next((k for k, u in enumerate(unused)
                      if fe and fe in (str(u.get("StGlobalID") or "").upper(),
                                       str(u.get("EdGlobalID") or "").upper())), None)
            if k is None:
                break
            u = unused.pop(k)
            track.append((u, str(u.get("StGlobalID") or "").upper() != fe))
        while True:
            fh = head_end(track[0])
            k = next((k for k, u in enumerate(unused)
                      if fh and fh in (str(u.get("StGlobalID") or "").upper(),
                                       str(u.get("EdGlobalID") or "").upper())), None)
            if k is None:
                break
            u = unused.pop(k)
            track.insert(0, (u, str(u.get("EdGlobalID") or "").upper() != fh))
        tracks.append(track)
    return tracks


def group_tracks(lines, sort_by_len=True):
    """按管线类别分组后各自串接，避免不同类别被误串成一条路径。

    返回 [[(line, rev), ...], ...]，默认按路径总长降序（最长的一条排第一，
    多页签时用户第一眼看到的就是主干）。
    """
    by_type = {}
    for ln in lines:
        by_type.setdefault(ptype(ln) or "?", []).append(ln)
    tracks = []
    for _t, group in by_type.items():
        tracks.extend(chain_tracks(group))
    if sort_by_len:
        tracks.sort(key=lambda tr: -sum(line_len(ln) for ln, _r in tr))
    return tracks


# ───────────────────── 整条管线追踪（兼容旧接口） ─────────────────────

def trace_chain(lines, seed, same_type=True, same_dia=False, max_turn_deg=100.0,
                tol=JUNC_TOL):
    """从一条管线段出发追踪「整条管线」，只回 track（旧接口）。

    内部走 smart_trace：按容差接头 + 走向优先，遇井内支管只认最顺的那条。
    """
    return smart_trace(lines, seed, tol=tol, same_type=same_type,
                       same_dia=same_dia, max_turn_deg=max_turn_deg,
                       allow_jump=False, collect_branches=True)["track"]


def track_profile(track, pmap, gaps=None):
    """路径 → 纵断面数据。

    返回 dict：
      d      里程列表 (m)
      g      地面标高（无则 None）
      b      管底标高
      t      管顶标高（管底 + 管径）
      node   该点是否为井位（管段端点）
      name   井/点号
      seg    所属管段序号（用于着色）
      brk    该点与上一点之间是否有断档（断档处折线要断开）
      gapd   [(里程, 断档长度, 段序号)]  断档位置，用于标注「断档 x m」
    管底优先取线要素自带的 Z（实测内插值），缺失才用「端点地面高程 − 埋深」推算。
    gaps[i] = 第 i 段之前的断档距离（与 track 等长，第 0 项恒为 0）。
    """
    out = {"d": [], "g": [], "b": [], "t": [], "node": [], "name": [], "seg": [],
           "brk": [], "gapd": [], "len_seg": []}
    d = 0.0
    for si, (ln, rev) in enumerate(track):
        jump = 0.0
        if gaps and si < len(gaps):
            jump = float(gaps[si] or 0.0)
        if si and jump > 0.05:
            # 断档不累加里程：剖面横轴始终是「实际管长」，跳接只做标记，
            # 否则一个 5 km 的断档会把整条剖面压成一条线。
            out["gapd"].append((d, jump, si))
        gpts = list(geom_of(ln))
        zs = zs_of(ln, len(gpts))
        b_first = b_last = None
        if rev:
            gpts = gpts[::-1]
            zs = zs[::-1]
        sp = pmap.get(_node_end(ln)[0])
        ep = pmap.get(_node_end(ln)[1])
        if rev:
            sp, ep = ep, sp
        g0 = ground_h(sp) if sp else None
        g1 = ground_h(ep) if ep else None
        sd = num(ln.get("StartDeep")) or 0.0
        ed = num(ln.get("EndDeep")) or 0.0
        if rev:
            sd, ed = ed, sd
        b0 = (g0 - sd) if g0 is not None else None
        b1 = (g1 - ed) if g1 is not None else None
        dd = dia(ln) / 1000.0
        lens = seg_lens(gpts)
        total_l = sum(lens) or 1.0
        acc = 0.0
        for i, _p in enumerate(gpts):
            frac = acc / total_l
            gv = interp(g0, g1, frac)
            zv = zs[i]
            bv = zv if zv is not None else interp(b0, b1, frac)
            # 先记本段首末管底，再判断是否跳过路径内部节点——否则每段的首点被
            # continue 跳过，bf 永远是 None，坡度会全部算成 0.00%。
            if bv is not None:
                if b_first is None:
                    b_first = bv
                b_last = bv
            if out["d"] and i == 0 and jump <= 0.05:
                # 正常接头（同井）：两段管底一致时只记一次；不一致（跌水井，
                # 如浅管接入深埋微顶管）必须把本段起点也记上——否则上一段的
                # 末端标高会被一条斜线一路"拉"到本段末端，真实的跌水竖坎消失，
                # 深管段在剖面上只剩一个尖角，看起来像没画。
                pb = out["b"][-1] if out["b"] else None
                pg = out["g"][-1] if out["g"] else None
                same = ((bv is None or pb is None or abs(bv - pb) < 0.02) and
                        (gv is None or pg is None or abs(gv - pg) < 0.02))
                if same:
                    acc += lens[0] if lens else 0.0
                    continue
            out["d"].append(d + acc)
            out["g"].append(gv)
            out["b"].append(bv)
            out["t"].append(bv + dd if bv is not None else None)
            out["node"].append(i == 0 or i == len(gpts) - 1)
            p = sp if i == 0 else (ep if i == len(gpts) - 1 else None)
            out["name"].append(name_of(p) if p else "")
            out["seg"].append(si)
            # 断档：本段首点与新段之间要断开，折线不能连过去
            out["brk"].append(bool(si) and jump > 0.05 and i == 0)
            acc += lens[i] if i < len(lens) else 0.0
        out["len_seg"].append((d, total_l, ln, b_first, b_last, rev))
        d += total_l
    return out


def branch_points(track, pmap, branches, gaps=None):
    """支管 → 剖面标记点 [{d, zb, zt, type, dia, line}]；zb 为支管在该接头处的管底。"""
    out = []
    for b in branches or []:
        ln = b.get("line")
        if ln is None:
            continue
        sp = pmap.get(_node_end(ln)[0])
        ep = pmap.get(_node_end(ln)[1])
        p = sp if b.get("at_start") else ep
        g = ground_h(p) if p else None
        deep = num(ln.get("StartDeep") if b.get("at_start") else ln.get("EndDeep")) or 0.0
        zb = (g - deep) if g is not None else (num(ln.get("BottomH")) or None)
        if zb is None:                     # v3.4 兜底：退回线要素自带的端点 Z
            zb = _z_at(ln, bool(b.get("at_start")))
        if zb is None:
            continue
        dd = dia(ln) / 1000.0
        out.append({"d": b.get("d", 0.0), "zb": zb, "zt": zb + dd,
                    "type": ptype(ln), "dia": dia(ln), "line": ln,
                    "name": name_of(p) if p else ""})
    out.sort(key=lambda z: z["d"])
    return out


def _track_nodes(track, gaps=None):
    """路径 → 平面折线 [(d, x, y, line, rev, brk)]，供交叉求交。

    brk=True 表示该点与上一点之间是断档（平面位置不连续），求交时必须跳过这一段，
    否则会在两个不相关的管段之间凭空「连」出一条假边。
    """
    pts = []
    d = 0.0
    for si, (ln, rev) in enumerate(track):
        jump = float(gaps[si] or 0.0) if (gaps and si < len(gaps)) else 0.0
        g = list(geom_of(ln))
        if rev:
            g = g[::-1]
        lens = seg_lens(g)
        acc = 0.0
        for i, p in enumerate(g):
            if pts and i == 0 and jump <= 0.05:
                acc += lens[0] if lens else 0.0
                continue
            pts.append((d + acc, p[0], p[1], ln, rev, bool(si) and jump > 0.05 and i == 0))
            acc += lens[i] if i < len(lens) else 0.0
        d += sum(lens)
    return pts


def crossings_on_track(track, pmap, others, max_n=600, node_tol=0.6, gaps=None,
                       skip=None):
    """求与纵断面路径平面交叉的其他管线，返回按里程排序的交叉点。

    每条：{d 里程, line 交叉管线, type, dia, zb 其管底, zt 其管顶,
           x,y 平面位置, same 是否同类, at_node 是否在共享井内接入}

    注意：不能像撞管分析那样把「端点相交」一律排除。管线数据是按井分段存储的，
    支管接入主干时交点必然落在主干的某个管段端点上；全排除会让纵断面永远是空的。
    这里改为「照收，但标出是否落在共享井内」，由界面用不同样式区分：
    井内接入（三通/接户） vs 真穿越（上下两层立体交叉）。
    """
    nodes = _track_nodes(track, gaps)
    if len(nodes) < 2:
        return []
    self_gids = {gid(ln) for ln, _r in track}
    ends = {gid(o): line_ends(o, pmap) for o in others}
    out = []
    seen = set()

    def near_end(ln, px, py):
        g = geom_of(ln)
        return (math.dist(g[0], (px, py)) < node_tol or
                math.dist(g[-1], (px, py)) < node_tol)

    for o in others:
        og = geom_of(o)
        if len(og) < 2 or gid(o) in self_gids:
            continue
        if skip and id(o) in skip:      # 支管单独画标记，不再重复画竖条
            continue
        (b0, b1), _ = ends.get(gid(o), ((None, None), (None, None)))
        ol = seg_lens(og)
        otot = sum(ol) or 1.0
        od = dia(o) / 1000.0
        ogid = gid(o)
        for i in range(len(nodes) - 1):
            d0, x0, y0, l0, _r0, _b0 = nodes[i]
            d1, x1, y1, _l1, _r1, b1 = nodes[i + 1]
            if b1:                       # 断档处的两点在平面上不连续，不参与求交
                continue
            for k in range(len(og) - 1):
                r = seg_int((x0, y0), (x1, y1), og[k], og[k + 1])
                if not r:
                    continue
                t, u = r
                px = x0 + (x1 - x0) * t
                py = y0 + (y1 - y0) * t
                key = (ogid, round(px, 1), round(py, 1))
                if key in seen:
                    continue
                seen.add(key)
                zb = interp(b0, b1, (sum(ol[:k]) + u * ol[k]) / otot)
                out.append({
                    "d": d0 + (d1 - d0) * t,
                    "line": o, "type": ptype(o), "dia": dia(o),
                    "zb": zb, "zt": (zb + od) if zb is not None else None,
                    "x": px, "y": py,
                    "same": ptype(o) == ptype(track[0][0]),
                    "at_node": near_end(o, px, py) and near_end(l0, px, py),
                })
                if len(out) >= max_n:
                    out.sort(key=lambda z: z["d"])
                    return out
    out.sort(key=lambda z: z["d"])
    return out


def track_data(track, pmap):
    """路径 → (里程列表, 地面高程列表, 管底高程列表)"""
    ds, gs, bs = [], [], []
    d = 0.0
    for ln, rev in track:
        sp = pmap.get(str(ln.get("StGlobalID") or "").upper())
        ep = pmap.get(str(ln.get("EdGlobalID") or "").upper())
        g0 = ground_h(sp) if sp else None
        g1 = ground_h(ep) if ep else None
        sd = num(ln.get("StartDeep")) or 0.0
        ed = num(ln.get("EndDeep")) or 0.0
        b0 = (g0 - sd) if g0 is not None else None
        b1 = (g1 - ed) if g1 is not None else None
        if rev:
            g0, g1, b0, b1 = g1, g0, b1, b0
        vpts = geom_of(ln)[::-1] if rev else geom_of(ln)
        lens = seg_lens(vpts)
        total_l = sum(lens) or 1
        acc = 0.0
        for i, _p in enumerate(vpts):
            if ds and i == 0:            # 路径内部节点只取一次
                acc += lens[0] if lens else 0.0
                continue
            ds.append(d + acc)
            gs.append(interp(g0, g1, acc / total_l))
            bs.append(interp(b0, b1, acc / total_l))
            acc += lens[i] if i < len(lens) else 0.0
        d += total_l
    return ds, gs, bs
