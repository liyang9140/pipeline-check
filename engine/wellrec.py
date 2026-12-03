# -*- coding: utf-8 -*-
"""窨井调查记录表（.xlsx）——按项目实测数据生成，雨水/污水各一个工作表。

表样对齐甲方模板（曹治路 窨井调查记录表.xlsx 实测）：
  12 列：现场点号 / 管种名称 / 特征点名 / 管径 / 横坐标 / 纵坐标 /
         地面高程 / 管底高程 / 井底高程 / 管底埋深 / 井底埋深 / 方向点号
  一井多行：每个「本井 → 相邻井」的方向一行，同一井号逐行重复（扁平明细）。

坐标口径与原表一致（已核对曹治路 YS1：表内 横坐标 −24819.053 = 属性 X = 北，
纵坐标 16862.1 = 属性 Y = 东）——即 横坐标列填北、纵坐标列填东，不要按字面调换。

派生量：
  管底埋深 = 地面高程 − 管底高程
  井底埋深 = 地面高程 − 井底高程
管底高程取管段在本井端的 Z（入库约定 线 Z = 管底标高）；Z 缺失时用 地面 − 起点/终点埋深。
"""
import datetime
import os
import re

from . import geom, xlsxw

HEAD = ["现场点号", "管种名称", "特征点名", "管    径", "横 坐 标", "纵 坐 标",
        "地面高程", "管底高程", "井底高程", "管底埋深", "井底埋深", "方向点号"]
WIDTHS = [10, 8, 12, 8, 12, 12, 9, 9, 9, 9, 9, 9]
FMTS = ["s", "s", "s", "i", "f3", "f3", "f3", "f2", "f2", "f2", "f2", "s"]

# InfoCode → 特征点名（上海入库点符号代码）
FEATURE = {"041081": "窨井", "041083": "窨井", "041183": "窨井", "041186": "窨井",
           "041103": "连接既有管线点", "041105": "排水井边点", "041106": "排水管线点",
           "041101": "进出水口", "041102": "预留口"}


def _name(p):
    n = geom.name_of(p)
    return n or ""


def _r(v, n):
    """四舍五入到 n 位；None 原样返回（避免 2.1530000000000005 这类浮点噪声进表）。"""
    return None if v is None else round(float(v), n)


def _natkey(s):
    """井号自然排序：YS9 < YS12（纯字典序会排成 YS12 < YS9）。"""
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", str(s))]


def _feature(p):
    code = str(p.get("InfoCode") or "").strip()
    if code in FEATURE:
        return FEATURE[code]
    return "窨井" if geom.bottom_h(p) is not None else "管线点"


def build_rows(lines, points, kind, tol=0.35):
    """→ [(现场点号, 管种, 特征点, 管径, 北, 东, 地面, 管底, 井底, 埋深管底, 埋深井底, 方向)]"""
    pmap = {}
    for p in points:
        g = geom.gid(p)
        if g:
            pmap[g] = p

    def _nearest(x, y):
        best, bd = None, tol
        for p in points:
            e, n = p.get("_east"), p.get("_north")
            if e is None:
                continue
            d = max(abs(e - x), abs(n - y))
            if d <= bd:
                best, bd = p, d
        return best

    def _end(ln, at_start):
        g = str(ln.get("StGlobalID" if at_start else "EdGlobalID") or "").strip().upper()
        p = pmap.get(g)
        if p is not None:
            return p
        geo = geom.geom_of(ln)
        if not geo:
            return None
        xy = geo[0] if at_start else geo[-1]
        return _nearest(xy[0], xy[1])

    rows, seen = [], set()
    for ln in lines:
        if geom.ptype(ln) != kind:
            continue
        zs = geom.zs_of(ln)
        dia = geom.dia(ln)
        for at_start, other_start in ((True, False), (False, True)):
            a = _end(ln, at_start)
            b = _end(ln, other_start)
            if a is None:
                continue
            gh = geom.ground_h(a)
            bh = geom.bottom_h(a)
            z = zs[0] if at_start else zs[-1]
            if z is None and gh is not None:
                deep = geom.num(ln.get("StartDeep" if at_start else "EndDeep"))
                if deep is not None:
                    z = gh - deep
            nm = _name(a)
            dn = _name(b) if b is not None else ""
            key = (nm, dn, dia, round(z, 2) if z is not None else None)
            if key in seen:
                continue
            seen.add(key)
            rows.append([
                nm, geom.TYPE_NAME.get(kind, kind), _feature(a),
                int(round(dia)) if dia else "",
                _r(a.get("_north"), 3), _r(a.get("_east"), 3), _r(gh, 3), _r(z, 3), _r(bh, 3),
                round(gh - z, 2) if (gh is not None and z is not None) else "",
                round(gh - bh, 2) if (gh is not None and bh is not None) else "",
                dn,
            ])
    # 没有任何相连管线的孤立井也列出来（方向留空），避免漏井
    used = {r[0] for r in rows}
    for p in points:
        if geom.ptype(p) != kind:
            continue
        nm = _name(p)
        if not nm or nm in used:
            continue
        gh, bh = geom.ground_h(p), geom.bottom_h(p)
        rows.append([nm, geom.TYPE_NAME.get(kind, kind), _feature(p), "",
                     _r(p.get("_north"), 3), _r(p.get("_east"), 3),
                     _r(gh, 3), None, _r(bh, 3), "", "", ""])
    rows.sort(key=lambda r: (_natkey(r[0]), _natkey(r[11])))
    return rows


def export(lines, points, path, kinds=("YS", "WS"), log=print):
    """生成 窨井调查记录表.xlsx（雨水/污水分表），返回 {工作表: 行数}。"""
    book = xlsxw.Book()
    book.title = "窨井调查记录表"
    counts = {}
    for k in kinds:
        sh = xlsxw.Sheet(geom.TYPE_NAME.get(k, k), WIDTHS)
        sh.header(HEAD)
        rows = build_rows(lines, points, k)
        for r in rows:
            sh.row(r, FMTS)
        book.sheets.append(sh)
        counts[geom.TYPE_NAME.get(k, k)] = len(rows)
    d = os.path.dirname(os.path.abspath(path))
    if d:
        os.makedirs(d, exist_ok=True)
    book.save(path)
    if log:
        log("  窨井调查记录表：%s（%s）" % (
            path, "、".join("%s %d 行" % (k, v) for k, v in counts.items())))
    return counts
