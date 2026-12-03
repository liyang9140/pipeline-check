# -*- coding: utf-8 -*-
"""平纵断面图的「平」——沿管线里程展开的带状平面图（v3.16）。

为什么这么画（关键取舍）
--------------------------------
纵断面的横轴是「沿管线的累计里程」。平面图要与它上下对齐（同一口井在两张
图上必须同一个 x），就只有一个自洽做法：**平面图也按里程展绘**——

    x = 里程（与纵断面同一比例、同一原点，井位严格对齐）
    y = 距管线中线（里程基线）的垂距，比例与 x 相同（真比例，不夸张）

若把平面图整体刚性旋转到水平，遇到「先北西、再东北」的折线管线，全长会按
弦长缩短，与纵断面里程越走越差（用户实测反馈）。展开带则把每段折线拉直，
转折点在下方标注「转 xx° 左/右」，里程一分不多一分不少。

带宽（默认 20 m）以管线为中心两侧各半，超出带宽的图元一律裁掉，
所以图面不会出现与纵断面无关的多余长度。

图层
----
    平面-{雨水|污水}-管线      实测管线段（真几何投影，含支管）
    平面-{雨水|污水}-井节点    本段主管上的井（与纵断面同一里程）
    平面-{雨水|污水}-管线点    该类别全部管线点（淡色小点，可单独关）
    平面-{雨水|污水}-标注      井号 / 管径 / 管底标高 / 管位
    平面-{雨水|污水}-边框      带宽边框 + 指北针 + 起终点
    平面-{雨水|污水}-设计-{原图层}  设计平面 DXF 叠底（灰 8 号，按原图层分开）

只画同类：雨水纵断面只有雨水平面，另一类管线即使同图也不画。
返回统计供界面/日志显示。
"""
import math

from . import profile_dxf

# 各类别配色（AutoCAD 颜色号，与 2D 视图一致：雨水红 / 污水紫）
LAYER_COLOR = {
    "雨水": {"管线": 1, "井节点": 1, "管线点": 253, "标注": 2, "边框": 8, "标题": 5},
    "污水": {"管线": 6, "井节点": 6, "管线点": 253, "标注": 4, "边框": 8, "标题": 5},
}

_SECT = ("北", "东北", "东", "东南", "南", "西南", "西", "西北")
_BEND_MIN = 3.0          # 折角 ≥3° 才标注（1° 的小摆动是测量噪声，标了满屏都是）
_BEND_GAP = 8.0          # 相邻两个转折标注至少隔开 8 个图形单位


def _tw(s, h):
    """文字宽度粗估（中文 1.0 字高、西文 0.65，略偏保守）。

    v3.16：原来西文按 1.05 估，宽了一倍，标注条空得离谱还平白多出引线；
    改成 0.65 后仍留 10% 余量，够挡叠字。
    """
    return sum(h * (1.0 if ord(c) > 127 else 0.65) for c in str(s))


def _log(log, msg):
    try:
        log(msg)
    except Exception:  # noqa: BLE001
        pass


# ────────────────────────── 里程基线 ──────────────────────────
class Axis:
    """由主管节点序列构成的里程基线：任意平面点 → (里程, 垂距)。"""

    def __init__(self, nodes):
        self.pts = [(float(n["x"]), float(n["y"]), float(n["sta"])) for n in nodes]
        self.segs = []            # (x0, y0, ux, uy, s0, L)
        for a, b in zip(self.pts, self.pts[1:]):
            L = math.hypot(b[0] - a[0], b[1] - a[1])
            if L <= 1e-9:
                continue
            ux, uy = (b[0] - a[0]) / L, (b[1] - a[1]) / L
            self.segs.append((a[0], a[1], ux, uy, a[2], L))
        self.s_max = self.pts[-1][2] if self.pts else 0.0
        self.start = self.pts[0] if self.pts else (0.0, 0.0, 0.0)

    def project(self, x, y):
        """→ (里程 s, 垂距 t)。t 为正表示在该段前进方向的左侧。"""
        if not self.segs:
            return (0.0, 0.0)
        best = None
        for (x0, y0, ux, uy, s0, L) in self.segs:
            dx, dy = x - x0, y - y0
            u = dx * ux + dy * uy
            uc = 0.0 if u < 0.0 else (L if u > L else u)
            d = math.hypot(dx - ux * uc, dy - uy * uc)
            if best is None or d < best[0] - 1e-9:
                best = (d, s0 + uc, -dx * uy + dy * ux)   # 左法向 = (-uy, ux)
        return (best[1], best[2])

    def bends(self):
        """内部节点的转折 → [(里程, 角度°, '左'|'右')]。"""
        out = []
        for i in range(1, len(self.pts) - 1):
            a, b, c = self.pts[i - 1], self.pts[i], self.pts[i + 1]
            L1 = math.hypot(b[0] - a[0], b[1] - a[1])
            L2 = math.hypot(c[0] - b[0], c[1] - b[1])
            if L1 <= 1e-9 or L2 <= 1e-9:
                continue
            u1 = ((b[0] - a[0]) / L1, (b[1] - a[1]) / L1)
            u2 = ((c[0] - b[0]) / L2, (c[1] - b[1]) / L2)
            cross = u1[0] * u2[1] - u1[1] * u2[0]
            dot = max(-1.0, min(1.0, u1[0] * u2[0] + u1[1] * u2[1]))
            ang = math.degrees(math.acos(dot))
            if ang >= _BEND_MIN:
                out.append((b[2], ang, "左" if cross > 0 else "右"))
        return out

    def bearing(self):
        """首段方位角（自北顺时针，度）与象限名。"""
        if not self.segs:
            return (0.0, "北")
        _x0, _y0, ux, uy, _s0, _L = self.segs[0]
        az = math.degrees(math.atan2(ux, uy)) % 360.0
        return (az, _SECT[int((az + 22.5) // 45) % 8])


# ────────────────────────── 设计平面 DXF ──────────────────────────
def _kind_of_layer(name):
    n = name or ""
    if "雨" in n:
        return "雨水"
    if "污" in n:
        return "污水"
    return None


def _arc_pts(cx, cy, r, a1, a2, n=14):
    """圆弧 → 折线点（角度为度，逆时针 a1→a2）。"""
    if r is None or r <= 0:
        return []
    if a1 is None:
        a1 = 0.0
    if a2 is None or abs(a2 - a1) < 1e-9:
        a2 = a1 + 360.0
    while a2 <= a1:
        a2 += 360.0
    step = (a2 - a1) / n
    return [(cx + r * math.cos(math.radians(a1 + step * i)),
             cy + r * math.sin(math.radians(a1 + step * i))) for i in range(n + 1)]


def _circle_pts(cx, cy, r, n=16):
    return [(cx + r * math.cos(2 * math.pi * i / n),
             cy + r * math.sin(2 * math.pi * i / n)) for i in range(n + 1)]


def _entity_pts(e):
    """DXF 实体 → 折线点列（只取能在平面上画的）。"""
    t = e.get("type")
    if t == "LINE":
        if e.get("x0") is None or e.get("x1") is None:
            return []
        return [(e["x0"], e["y0"]), (e["x1"], e["y1"])]
    if t in ("LWPOLYLINE", "POLYLINE"):
        xs, ys = e.get("_xs") or [], e.get("_ys") or []
        return list(zip(xs, ys)) if len(xs) >= 2 else []
    if t == "CIRCLE":
        if e.get("x0") is None:
            return []
        return _circle_pts(e["x0"], e["y0"], e.get("h"))
    if t == "ARC":
        if e.get("x0") is None:
            return []
        return _arc_pts(e["x0"], e["y0"], e.get("h"),
                        e.get("rot"), e.get("rot2"))
    return []


def read_design(path, kind=None, log=print):
    """读设计平面 DXF → [(原图层名, 折线点列)]。

    kind 给定时，图层名带「雨」「污」的按类别过滤（另一类不画），
    道路、建筑、地形等中性图层两类平面都叠。
    """
    ents = profile_dxf.read_entities(path)
    try:
        profile_dxf._attach_poly_points(path, ents)
    except Exception:  # noqa: BLE001
        pass
    out, n_skip = [], 0
    for e in ents:
        lay = (e.get("layer") or "0").strip()
        k = _kind_of_layer(lay)
        if kind and k and k != kind:
            n_skip += 1
            continue
        pts = _entity_pts(e)
        if len(pts) >= 2:
            out.append((lay, pts))
    _log(log, f"  设计平面叠底：{len(out)} 条图元"
              + (f"（跳过另一类管线 {n_skip} 条）" if n_skip else ""))
    return out


def center_curves(design, want=None):
    """从设计图元里挑出「道路中心线」：图层名含 中线/中心线/路中。

    want 为指定图层名（可逗号分隔多个关键字）时按它挑。
    """
    keys = ["中线", "中心线", "路中"]
    if want:
        keys = [s.strip() for s in str(want).replace("，", ",").split(",") if s.strip()]
    out = [pts for lay, pts in (design or [])
           if any(k in (lay or "") for k in keys)]
    return out


# ────────────────────────── 几何裁剪 ──────────────────────────
def _clip(x0, y0, x1, y1, xmin, xmax, ymin, ymax):
    """线段按矩形裁剪（Liang–Barsky）；完全在外 → None。"""
    dx, dy = x1 - x0, y1 - y0
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, x0 - xmin), (dx, xmax - x0),
                 (-dy, y0 - ymin), (dy, ymax - y0)):
        if abs(p) < 1e-12:
            if q < 0:
                return None
            continue
        r = q / p
        if p < 0:
            if r > t1:
                return None
            if r > t0:
                t0 = r
        else:
            if r < t0:
                return None
            if r < t1:
                t1 = r
    return (x0 + t0 * dx, y0 + t0 * dy, x0 + t1 * dx, y0 + t1 * dy)


def _nearest(x, y, curves):
    """点到折线组的最短垂距 → (距离, dx, dy)。"""
    best = None
    for pts in curves:
        for a, b in zip(pts, pts[1:]):
            ex, ey = b[0] - a[0], b[1] - a[1]
            L2 = ex * ex + ey * ey
            if L2 < 1e-12:
                continue
            u = ((x - a[0]) * ex + (y - a[1]) * ey) / L2
            u = 0.0 if u < 0.0 else (1.0 if u > 1.0 else u)
            qx, qy = a[0] + u * ex, a[1] + u * ey
            d = math.hypot(x - qx, y - qy)
            if best is None or d < best[0] - 1e-12:
                best = (d, x - qx, y - qy)
    return best


def pos_text(x, y, curves, tol=0.3):
    """管位文字：有中心线 → 距路中（北/南/东/西 + 距离），否则回退。"""
    if not curves:
        return None
    hit = _nearest(x, y, curves)
    if hit is None:
        return None
    d, dx, dy = hit
    if d <= tol:
        return "中"
    if abs(dy) >= abs(dx):
        return ("北" if dy > 0 else "南") + f"{d:.1f}"
    return ("东" if dx > 0 else "西") + f"{d:.1f}"


def sane_road(road, nodes, limit=25.0):
    """路中线离管线普遍太远，多半是自动认错图层了 → 不用它算管位。

    判据用中位数：个别支管井离得远不算错，过半井都远才算。
    """
    if not road or not nodes:
        return road
    ds = []
    for n in nodes:
        hit = _nearest(n["x"], n["y"], road)
        if hit:
            ds.append(hit[0])
    if not ds:
        return road
    ds.sort()
    return road if ds[len(ds) // 2] <= limit else None


# ────────────────────── 带下标注条（v3.16）──────────────────────
# 四行固定行距：井号 / 管径 / 管底标高 / 管位。行距与留白都以字高为单位，
# draw() 画的高度必须和调用方预留的高度一模一样，所以口径只在这里定义一次。
_ROW_PITCH = 1.05          # 行距（倍字高）
_LAB_CORR = 0.32           # 带底到第一行字顶之间留的引线走廊（倍字高）
_LAB_TOP = 1.00            # 带底到井号行基线（倍字高）
_LAB_BOT = 0.45            # 管位行基线到标注条底（倍字高）


def strip_h(pt):
    """标注条高度（图形单位）。draw() 与纵断面版面预留共用这一口径。"""
    return float(pt) * (_LAB_CORR + _LAB_TOP + _ROW_PITCH * 3 + _LAB_BOT)


# ────────────────────────── 绘制 ──────────────────────────
def draw(doc, kind, axis, nodes, survey, y_mid, hs, half_w, text_h,
         x_lo, x_hi, design=None, road=None, log=print):
    """在 (里程, 垂距) 空间里画一条平面带，返回统计。

    doc       dxfexp._Doc
    axis      Axis（由本段主管节点构成）
    nodes     本段主管节点（sta/x/y/name/bottom/dn_next/road）
    survey    load_survey() 结果（lines/pts 已带 kind）
    y_mid     管线中线在图上的 y
    hs        1 m → 图形单位（与纵断面横向同一比例）
    half_w    半带宽（m）
    text_h    标注字高（图形单位）；带下标注条高 = strip_h(text_h)
    x_lo/x_hi 图幅横向范围（与纵断面对齐）
    design    read_design() 结果，可空
    road      道路中心线折线组，用于「管位」标注，可空
    """
    pref = f"平面-{kind}-"
    for part, c in LAYER_COLOR.get(kind, LAYER_COLOR["雨水"]).items():
        doc.add_layer(pref + part, c)

    def L(part):
        return pref + part

    road = sane_road(road, nodes)

    half = max(0.5, float(half_w)) * hs
    y0, y1 = y_mid - half, y_mid + half
    pt = max(0.25, float(text_h))
    # 标注已移到带下，字高不再受带宽死约束；只留一个软上限，免得带很窄时字压住管线
    pt = min(pt, max(0.9, 2.0 * half * 0.55))
    h_name = pt * 1.0
    h_sm = pt * 0.72
    stat = {"pipes": 0, "wells": 0, "design": 0, "pts": 0,
            "bends": 0, "skip": 0, "lead": 0}

    def seg(layer, s0, t0, s1, t1):
        """(里程, 垂距) → 图上线段，越界即裁。"""
        r = _clip(s0 * hs, y_mid + t0 * hs, s1 * hs, y_mid + t1 * hs,
                  x_lo, x_hi, y0, y1)
        if r:
            doc.line(layer, *r)
            return True
        return False

    # ① 设计平面叠底（最底层，灰 8 号，按原图层分开，便于逐个开关）
    for lay, pts in (design or []):
        nm = (pref + "设计-" + (lay or "0"))[:31]
        doc.add_layer(nm, 8)
        q = [axis.project(px, py) for px, py in pts]
        for (s0, t0), (s1, t1) in zip(q, q[1:]):
            if seg(nm, s0, t0, s1, t1):
                stat["design"] += 1

    # ② 实测管线（同类全部，含支管）
    for ln in survey.get("lines") or []:
        k = ln.get("kind")
        if k and k != kind:
            continue
        pts = ln.get("geom") or [ln.get("a"), ln.get("b")]
        pts = [p for p in (pts or []) if p]
        if len(pts) < 2:
            continue
        q = [axis.project(px, py) for px, py in pts]
        for (s0, t0), (s1, t1) in zip(q, q[1:]):
            if seg(L("管线"), s0, t0, s1, t1):
                stat["pipes"] += 1

    # ③ 该类别全部管线点（淡色小点；井边点/井盖会重叠，正常）
    r_pt = max(0.18, hs * 0.30)
    for p in (survey.get("pts") or {}).values():
        k = p.get("kind")
        if k and k != kind:
            continue
        s, t = axis.project(p["x"], p["y"])
        if abs(t) > half_w * 1.2 or not (x_lo <= s * hs <= x_hi):
            continue
        doc.circle(L("管线点"), s * hs, y_mid + t * hs, r_pt)
        stat["pts"] += 1

    # ④ 边框 + 指北针
    doc.line(L("边框"), x_lo, y0, x_hi, y0)
    doc.line(L("边框"), x_lo, y1, x_hi, y1)
    az, sect = axis.bearing()
    _draw_north(doc, L("边框"), L("标注"), x_hi + pt * 0.6, y_mid - pt * 1.3,
                az, pt)

    # ⑤ 井节点 + 带下标注条：井号 / 管径 / 管底 / 管位，四行行距固定
    #    v3.16 起不再把四行挤在带里「两层错开」——两井只差 1~2 m（同井多值、
    #    跌水井）时上下两层会斜向交错，分不清哪行属于哪口井，排不下时还会把
    #    管底/管位整段丢掉。现在标注条在带下方，行距固定、四行必齐；井密时标签
    #    向右让位，并在带底走廊拉一条折线回指井位。圆圈始终钉在真实里程上，
    #    与上方纵断面的井位仍严格上下对齐。
    r_w = max(0.30, hs * 0.45)
    lab_top = y0 - pt * _LAB_CORR          # 引线走廊下沿＝第一行字顶
    y_name = y0 - pt * _LAB_TOP
    y_dn = y_name - pt * _ROW_PITCH
    y_bt = y_dn - pt * _ROW_PITCH
    y_pos = y_bt - pt * _ROW_PITCH
    y_c = y0 - pt * (_LAB_CORR * 0.5)      # 引线走走廊中线，不压字
    occ = x_lo                             # 已排标签的右边界
    for n in nodes:
        if n.get("bottom") is None:
            continue
        xs = n["sta"] * hs                       # 用桩号，与纵断面严格同 x
        doc.circle(L("井节点"), xs, y_mid, r_w)
        stat["wells"] += 1

        nm = n.get("name") or "-"
        dseg = n.get("dn_next")
        t_dn = f"DN{int(round(dseg * 1000))}" if dseg else ""
        t_bt = f"底{n['bottom']:.3f}"
        t_pos = n.get("pos")
        if not t_pos:
            t_pos = pos_text(n["x"], n["y"], road) if road else None
            t_pos = t_pos or (n.get("road") or "中")[:10]
        w = max(max(_tw(nm, h_name), _tw(t_dn, h_sm)),
                max(_tw(t_bt, h_sm), _tw(t_pos, h_sm)))

        l0 = xs + pt * 0.45                      # 避开穿过井心的竖网格
        lx = max(l0, occ + pt * 0.5)
        if lx + w > x_hi - pt * 0.3:
            lx = xs - pt * 0.45 - w              # 靠带右端放不下，改挂到井位左侧
            if lx < occ + pt * 0.5 or lx < x_lo:
                stat["skip"] += 1                # 左右都挤不下，宁可不标也不叠成一团
                continue
        if lx > l0 + 1e-9:                       # 让过位：折线引线回指真实井位
            stat["lead"] += 1
            doc.line(L("标注"), xs, y_c, lx - pt * 0.22, y_c)
            doc.line(L("标注"), lx - pt * 0.22, y_c,
                     lx - pt * 0.22, y_name + h_name * 0.45)
        occ = max(occ, lx + w)
        doc.text(L("标注"), lx, y_name, h_name, nm)
        if t_dn:
            doc.text(L("标注"), lx, y_dn, h_sm, t_dn)
        doc.text(L("标注"), lx, y_bt, h_sm, t_bt)
        doc.text(L("标注"), lx, y_pos, h_sm, t_pos)

    # ⑥ 转折角（展开带里折线被拉直，靠这行小字交代真实转角）
    last = -1e9
    for s_, ang, side in axis.bends():
        xb = s_ * hs
        if xb - last < _BEND_GAP:
            continue
        last = xb
        doc.text(L("标注"), xb + pt * 0.3, y_pos - pt * 1.10, pt * 0.62,
                 f"转{ang:.0f}°{side}")
        stat["bends"] += 1

    return stat


def _draw_north(doc, layer_line, layer_txt, x, y, az, pt):
    """指北针：展开带里「上」不一定是北，画出来免得误读。

    az = 首段方位角（自北顺时针）。北向量在 (里程, 垂距) 坐标里的分量为
    (cos az, sin az)：横轴分量 = 轴北分量，纵轴分量 = 轴东分量。
    """
    L = pt * 2.6
    vx, vy = math.cos(math.radians(az)), math.sin(math.radians(az))
    doc.line(layer_line, x, y, x + vx * L, y + vy * L)
    for k in (-1, 1):
        a = math.atan2(vy, vx) + k * math.radians(152)
        doc.line(layer_line, x + vx * L, y + vy * L,
                 x + vx * L + math.cos(a) * L * 0.32,
                 y + vy * L + math.sin(a) * L * 0.32)
    doc.text(layer_txt, x + vx * L + pt * 0.25, y + vy * L - pt * 0.35,
             pt * 0.8, "北")

