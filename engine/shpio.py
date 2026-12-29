# -*- coding: utf-8 -*-
"""SHP 入库数据读取（按几何类型正确分流：面/线/点）。

上海 GXGC 入库数据约定（实测确认）：
  XWSA.shp  POLYGONZ  井室/构筑物面   字段 TopH/BottomH
  XWSL.shp  POLYLINEZ 管线段          端点 Z = 管底标高；StartDeep/EndDeep = 地面-管底
  XWSP.shp  POINTZ    管线点          X 字段=纵坐标(北)，Y 字段=横坐标(东)，几何 (东,北)
注意：v1 工具按文件名后缀 L/P 判断，把 *A.shp（面）当成点读入，
      其 X/Y 字段为空 → 全部落在 (0,0) → 误报“100 组坐标重复”、点数多算井室数。
"""
import math
import os
import shapefile

# 坐标字段约定（v3.19 显式常量）：点表 *P.shp 的属性 X=北坐标、Y=东坐标，
# 与几何 (东, 北) 正好相反；线/面几何与属性同序。全工具（坐标回填、属性编辑
# 回显、SHP 写回）都按这一条换算，改之前先确认调用链，别把 X/Y 对调。
COORD_X_IS_NORTH = True

MATERIAL = {1: "砼", 2: "混凝土", 3: "钢", 4: "铸铁", 5: "钢", 6: "光纤", 7: "塑料",
            8: "玻璃钢", 9: "石棉水泥", 10: "陶瓷", 11: "砼石沟", 0: "其他", -1: "暂缺"}

# InfoCode → 点的含义（据本批数据推断，可由 rules 配置覆盖）
INFOCODE = {
    "041103": "连接既有管线点",
    "041105": "排水井边点",
    "041106": "排水管线点",
    "041183": "排水井盖",
    "041186": "排水井室中心",
}


def info_label(code):
    return INFOCODE.get(str(code), str(code))


def geom_kind(reader, fname):
    up = fname.upper()
    if up.endswith("A.SHP"):
        return "area"
    if up.endswith("L.SHP"):
        return "line"
    if up.endswith("P.SHP"):
        return "point"
    t = reader.shapeTypeName.upper()
    if "POLYGON" in t:
        return "area"
    return "line" if "LINE" in t else "point"


def _f(v):
    try:
        if v is None or v == "":
            return None
        return float(v)
    except (TypeError, ValueError):
        return None


def load(folder, log=print):
    out = {"points": [], "lines": [], "areas": [], "files": [], "errors": [],
           "schemas": {}, "prj": ""}
    if not folder or not os.path.isdir(folder):
        return out
    for fn in sorted(os.listdir(folder)):
        if not fn.lower().endswith(".shp"):
            continue
        path = os.path.join(folder, fn)
        try:
            r = shapefile.Reader(path, encoding="gbk", encodingErrors="replace")
        except Exception:
            try:
                r = shapefile.Reader(path, encoding="utf-8", encodingErrors="replace")
            except Exception as e:
                out["errors"].append(f"{fn}: {e}")
                continue
        kind = geom_kind(r, fn)
        fields = [x[0] for x in r.fields[1:]]
        # 记录字段定义（供 SHP 按原结构回写）
        key = "L" if kind == "line" else ("P" if kind == "point" else "A")
        if key not in out["schemas"]:
            out["schemas"][key] = list(r.fields)
        out["files"].append({"name": fn, "kind": kind, "shape": r.shapeTypeName, "count": len(r)})
        try:
            for shp, rec in zip(r.shapes(), r.records()):
                d = dict(zip(fields, list(rec)))
                d["_shp"] = fn
                d["_kind"] = kind
                if kind == "line":
                    pts = [(p[0], p[1]) for p in shp.points]
                    d["_geom"] = pts
                    d["_len"] = sum(math.dist(pts[i], pts[i + 1]) for i in range(len(pts) - 1))
                    zz = getattr(shp, "z", None) or []   # 非 Z 型 SHP 无 z 属性
                    d["_z"] = [_f(z) for z in zz]
                    out["lines"].append(d)
                elif kind == "area":
                    d["_ring"] = [(p[0], p[1]) for p in shp.points]
                    # v3.18：面也要 Z（井室顶/底），编辑后回写 POLYGONZ 用
                    zz = getattr(shp, "z", None) or []
                    d["_z"] = [_f(z) for z in zz]
                    out["areas"].append(d)
                else:
                    x, y = shp.points[0][0], shp.points[0][1]
                    d["_east"], d["_north"] = x, y        # 几何：东, 北
                    zz = getattr(shp, "z", None) or []
                    d["_z"] = _f(zz[0]) if zz else None
                    out["points"].append(d)
        except Exception as e:
            out["errors"].append(f"{fn}: {e}")
        finally:
            r.close()
    # 坐标系定义（导出 SHP 时回写）
    for fn in sorted(os.listdir(folder)):
        if fn.lower().endswith(".prj"):
            try:
                with open(os.path.join(folder, fn), "r", encoding="utf-8",
                          errors="ignore") as f:
                    out["prj"] = f.read().strip()
            except Exception:  # noqa: BLE001
                pass
            break
    return out


def point_index(points, nd=3):
    idx = {}
    for p in points:
        idx.setdefault((round(p["_east"], nd), round(p["_north"], nd)), []).append(p)
    return idx


def tol_index(points, tol=0.006):
    """容差索引：报告坐标取 3 位、SHP 存 3 位，四舍五入后可能差 0.001~0.002 m，
    精确相等会大面积误判“表中有、库中无”，故按 tol 做网格近邻匹配。"""
    step = max(tol * 2, 0.01)
    g = {}
    for p in points:
        k = (int(math.floor(p["_east"] / step)), int(math.floor(p["_north"] / step)))
        g.setdefault(k, []).append(p)
    return {"grid": g, "step": step, "tol": tol}


def near(idx, x, y):
    """返回与 (x, y) 相距 ≤ tol 的所有点。"""
    if idx is None or x is None or y is None:
        return []
    step, tol, g = idx["step"], idx["tol"], idx["grid"]
    cx, cy = int(math.floor(x / step)), int(math.floor(y / step))
    out = []
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            for p in g.get((cx + dx, cy + dy), ()):
                if abs(p["_east"] - x) <= tol and abs(p["_north"] - y) <= tol:
                    out.append(p)
    return out


def point_in_ring(x, y, ring):
    c = False
    n = len(ring)
    for i in range(n):
        x1, y1 = ring[i]
        x2, y2 = ring[(i + 1) % n]
        if (y1 > y) != (y2 > y):
            if x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
                c = not c
    return c
