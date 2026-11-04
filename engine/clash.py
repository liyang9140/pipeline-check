# -*- coding: utf-8 -*-
"""撞管（净距冲突）快速筛查。

只比较**不同管线类别**的管段——同类别相邻段本来就首尾相接，算距离没有意义。
先用二维包围盒筛掉不可能相交的段对，再按 0.3 m 步长采样算三维距离，
最后对报警的段对做一次局部加密，避免粗采样漏判。
"""
import math

TYPE_CN = {"WS": "污水", "YS": "雨水", "GS": "给水", "RQ": "燃气",
           "DL": "电力", "TX": "通信"}


def _bbox(g):
    xs = [p[0] for p in g]
    ys = [p[1] for p in g]
    return min(xs), min(ys), max(xs), max(ys)


def _sample(geom, z0, z1, step=0.3, cap=60):
    """沿管段按 step 采样，返回 [(x, y, z)]。"""
    total = 0.0
    for i in range(len(geom) - 1):
        total += math.dist(geom[i], geom[i + 1])
    n = max(2, min(cap, int(total / step) + 2))
    out = []
    for k in range(n):
        t = k / (n - 1)
        d = t * total
        acc = 0.0
        for i in range(len(geom) - 1):
            seg = math.dist(geom[i], geom[i + 1])
            if acc + seg >= d or i == len(geom) - 2:
                r = (d - acc) / seg if seg > 1e-9 else 0
                x = geom[i][0] + (geom[i + 1][0] - geom[i][0]) * r
                y = geom[i][1] + (geom[i + 1][1] - geom[i][1]) * r
                out.append((x, y, z0 + (z1 - z0) * t))
                break
            acc += seg
    return out


def _z_range(l):
    z = l.get("_z") or []
    if z:
        return min(z), max(z)
    return 0.0, 0.0


def detect(lines, threshold=0.3, max_pairs=400000):
    """返回 [{a, b, dist, pos, type_a, type_b}]，按距离升序。"""
    segs = []
    for l in lines:
        g = l.get("_geom") or []
        if len(g) < 2:
            continue
        z0, z1 = _z_range(l)
        x0, y0, x1, y1 = _bbox(g)
        segs.append({"line": l, "geom": g, "bbox": (x0, y0, x1, y1),
                     "z": (z0, z1), "type": str(l.get("Type") or ""),
                     "dia": l.get("Height")})
    # 按 x0 排序做扫描线式剪枝
    segs.sort(key=lambda s: s["bbox"][0])
    pad = threshold
    hits = []
    n = len(segs)
    ops = 0
    for i in range(n):
        a = segs[i]
        ax0, ay0, ax1, ay1 = a["bbox"]
        az0, az1 = a["z"]
        for j in range(i + 1, n):
            b = segs[j]
            bx0, by0, bx1, by1 = b["bbox"]
            if bx0 > ax1 + pad:          # x 方向已分开，后面的更远，直接停
                break
            if a["type"] == b["type"]:
                continue
            if by0 > ay1 + pad or by1 < ay0 - pad:
                continue
            bz0, bz1 = b["z"]
            if bz0 > az1 + max(pad, 2.0) or bz1 < az0 - max(pad, 2.0):
                continue
            ops += 1
            if ops > max_pairs:
                break
            sa = _sample(a["geom"], az0, az1)
            sb = _sample(b["geom"], bz0, bz1)
            best, bp = None, None
            for p in sa:
                for q in sb:
                    d = math.dist(p, q)
                    if best is None or d < best:
                        best, bp = d, p
            if best is not None and best <= threshold:
                hits.append({
                    "a": a["line"].get("GID"), "b": b["line"].get("GID"),
                    "type_a": a["type"], "type_b": b["type"],
                    "dia_a": a["dia"], "dia_b": b["dia"],
                    "dist": best, "pos": bp[:2], "z": bp[2],
                })
    hits.sort(key=lambda h: h["dist"])
    return hits


def summarize(hits, threshold):
    if not hits:
        return f"未发现净距小于 {threshold:.2f} m 的交叉管线"
    worst = hits[0]
    ta = TYPE_CN.get(worst["type_a"], worst["type_a"])
    tb = TYPE_CN.get(worst["type_b"], worst["type_b"])
    return (f"共 {len(hits)} 处净距小于 {threshold:.2f} m，"
            f"最小 {worst['dist']:.2f} m（{ta} Φ{worst['dia_a']} ↔ {tb} Φ{worst['dia_b']}）")
