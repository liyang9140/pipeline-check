# -*- coding: utf-8 -*-
"""成果导出：DXF（国标字体 + 风险点标记）/ SHP（字段结构同入库）/ HTML 报表。

DXF 为 R12 ASCII，图层按管线类别分色，文字样式 GB = gbenor.shx + gbcbig.shx，
中文 AutoCAD 打开不乱码（与原工具一致）。
"""
import datetime
import math
import os

import shapefile

from . import geom


# ══════════════════════ DXF ══════════════════════

def export_dxf(lines, points, clashes, path, areas=None):
    """R12 DXF。v3.18：areas 可选，把井室面/选中面也画出来（闭合 LINE 环）。"""
    def LAYER(name, color):
        return ["0", "LAYER", "2", name, "70", "0", "62", str(color),
                "6", "CONTINUOUS"]

    def LINE(lay, x1, y1, x2, y2):
        return ["0", "LINE", "8", lay,
                "10", f"{x1:.3f}", "20", f"{y1:.3f}", "30", "0.0",
                "11", f"{x2:.3f}", "21", f"{y2:.3f}", "31", "0.0"]

    def CIRCLE(lay, x, y, r):
        return ["0", "CIRCLE", "8", lay, "10", f"{x:.3f}", "20", f"{y:.3f}",
                "30", "0.0", "40", f"{r:.3f}"]

    def TEXT(lay, x, y, h, s):
        return ["0", "TEXT", "8", lay, "7", "GB", "10", f"{x:.3f}", "20", f"{y:.3f}",
                "30", "0.0", "40", f"{h:.3f}", "1", s]

    layers = {}
    for ln in lines:
        layers.setdefault(geom.TYPE_NAME.get(geom.ptype(ln), geom.ptype(ln)),
                          geom.TYPE_ACI.get(geom.ptype(ln), 7))
    layers["管线点"] = 7
    layers["标注"] = 7
    layers["井室"] = 8
    layers["风险点标记"] = 1

    out = ["0", "SECTION", "2", "HEADER", "9", "$ACADVER", "1", "AC1009",
           "0", "ENDSEC",
           "0", "SECTION", "2", "TABLES", "0", "TABLE", "2", "LAYER",
           "70", str(len(layers))]
    for name, color in layers.items():
        out += LAYER(name, color)
    out += ["0", "ENDTAB",
            "0", "TABLE", "2", "STYLE", "70", "1",
            "0", "STYLE", "2", "GB", "70", "0",
            "40", "0.0", "41", "0.8", "50", "0.0", "71", "0",
            "42", "2.5", "3", "gbenor.shx", "4", "gbcbig.shx",
            "0", "ENDTAB",
            "0", "ENDSEC", "0", "SECTION", "2", "ENTITIES"]

    for ln in lines:                      # DXF: x=东, y=北
        lay = geom.TYPE_NAME.get(geom.ptype(ln), geom.ptype(ln))
        g = geom.geom_of(ln)
        for i in range(len(g) - 1):
            out += LINE(lay, g[i][0], g[i][1], g[i + 1][0], g[i + 1][1])

    for p in points:
        e, n = p.get("_east"), p.get("_north")
        if e is None:
            continue
        out += CIRCLE("管线点", e, n, 0.25)
        nm = geom.name_of(p)
        if nm:
            out += TEXT("标注", e, n + 0.4, 1.0, nm)

    for a in (areas or []):
        ring = a.get("_ring") or []
        if len(ring) < 3:
            continue
        for i in range(len(ring)):
            x1, y1 = ring[i]
            x2, y2 = ring[(i + 1) % len(ring)]
            out += LINE("井室", x1, y1, x2, y2)

    for c in clashes:
        if c["kind"] == "ok":
            continue
        e, n = c["pos"][0], c["pos"][1]
        tag = "撞管" if c["kind"] == "clash" else "净距不足"
        out += CIRCLE("风险点标记", e, n, 0.8)
        out += LINE("风险点标记", e - 1.0, n, e + 1.0, n)
        out += LINE("风险点标记", e, n - 1.0, e, n + 1.0)
        gap = f"{c['gap']:+.2f}m" if c["gap"] is not None else "?"
        a, b = c["l1"], c["l2"]
        out += TEXT("风险点标记", e + 1.2, n, 0.9,
                    f"{tag}:{geom.ptype(a)}{geom.dia(a):g}/{geom.ptype(b)}"
                    f"{geom.dia(b):g} 净距{gap}")

    out += ["0", "ENDSEC", "0", "EOF"]
    with open(path, "w", encoding="gbk", errors="replace") as f:
        f.write("\n".join(out))
    return path


# ══════════════════════ SHP ══════════════════════

def export_shp(lines, points, schemas, prj_txt, folder):
    """按入库原始字段结构导出 管线L.shp / 管点P.shp，并回写 .prj。"""
    os.makedirs(folder, exist_ok=True)

    def _write(path, key, shp_type, items):
        w = shapefile.Writer(target=path, shapeType=shp_type, encoding="gbk")
        spec = []
        for f in (schemas or {}).get(key, [])[1:]:
            name, ftype = f[0], f[1]
            size = f[2] if len(f) > 2 and f[2] else (50 if ftype == "C" else 18)
            dec = f[3] if len(f) > 3 and f[3] else 0
            try:
                w.field(name, ftype, size, dec)
            except Exception:  # noqa: BLE001
                w.field(name, "C", 50)
            spec.append((name, ftype))
        if not spec:
            w.field("GID", "C", 50)
            w.field("Type", "C", 8)
            spec = [("GID", "C"), ("Type", "C")]
        for draw, rec in items:
            draw(w)
            vals = []
            for name, ftype in spec:
                v = rec.get(name)
                if v is None or v == "":
                    v = 0 if ftype in ("N", "F") else ""
                vals.append(v)
            w.record(*vals)
        w.close()

    _write(os.path.join(folder, "管线L.shp"), "L", shapefile.POLYLINE,
           [(lambda w, pts=[(p[0], p[1]) for p in geom.geom_of(ln)]: w.line([pts]), ln)
            for ln in lines])
    _write(os.path.join(folder, "管点P.shp"), "P", shapefile.POINT,
           [(lambda w, x=p.get("_east"), y=p.get("_north"): w.point(x, y), p)
            for p in points if p.get("_east") is not None])
    if prj_txt:
        for fn in ("管线L.prj", "管点P.prj"):
            with open(os.path.join(folder, fn), "w", encoding="utf-8") as f:
                f.write(prj_txt)
    return folder


# ══════════════════════ HTML ══════════════════════

CSS = """:root{--ink:#1a2433;--line:#d8dee8;--a:#c0392b;--b:#d35400;--ok:#1e8449;--blue:#1f5fa8}
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:"Microsoft YaHei",SimSun,serif;color:var(--ink);line-height:1.7;font-size:14px;
  background:#f4f6fa}.page{max-width:960px;margin:0 auto;padding:28px 34px;background:#fff;
  box-shadow:0 0 14px rgba(0,0,0,.06)}
h1{font-size:22px;text-align:center;letter-spacing:.3em;margin:6px 0 2px}
.sub{text-align:center;color:#5a6678;font-size:13px;margin-bottom:16px}
.band{display:flex;justify-content:space-between;border-top:3px solid var(--ink);
  border-bottom:1px solid var(--line);padding:8px 2px;margin-bottom:18px;font-size:13px;
  color:#5a6678;flex-wrap:wrap}
h2{font-size:16px;border-left:5px solid var(--blue);padding-left:10px;margin:24px 0 10px;
  background:linear-gradient(90deg,#eef4fb,transparent)}
table{width:100%;border-collapse:collapse;margin:8px 0 14px;font-size:13px}
th,td{border:1px solid var(--line);padding:6px 9px;text-align:left}
th{background:#eef2f8;font-weight:600}tr:nth-child(even) td{background:#fafbfd}
.tag{display:inline-block;padding:1px 9px;border-radius:3px;color:#fff;font-size:12px;
  font-weight:600}
.tA{background:var(--a)}.tB{background:var(--b)}.tOk{background:var(--ok)}
.num{font-family:Consolas,monospace}.foot{margin-top:30px;border-top:1px solid var(--line);
  padding-top:12px;font-size:12.5px;color:#5a6678}
.warn{border:2px solid var(--a);padding:14px 18px;margin:14px 0;background:#fdf6f5}"""


def _e(s):
    return (str(s if s is not None else "").replace("&", "&amp;")
            .replace("<", "&lt;").replace(">", "&gt;"))


def _meta(lines):
    road = proj = owner = ""
    for ln in lines:
        road = ln.get("RoadName") or road
        proj = ln.get("Project") or proj
        owner = ln.get("Owner") or owner
        if road and proj:
            break
    return road, proj, owner


def _head(title, sub, band):
    return ['<!DOCTYPE html><html lang="zh-CN"><head><meta charset="UTF-8">',
            f"<title>{_e(title)}</title>", f"<style>{CSS}</style></head><body>",
            '<div class="page">', f"<h1>{_e(title)}</h1>",
            f'<div class="sub">{_e(sub)}</div>', '<div class="band">',
            "".join(f"<span>{s}</span>" for s in band), "</div>"]


def build_clash_html(lines, points, clashes, path):
    road, proj, owner = _meta(lines)
    rows, total = geom.compute_stats(lines)
    n_clash = [c for c in clashes if c["kind"] == "clash"]
    n_warn = [c for c in clashes if c["kind"] == "warn"]
    n_unk = [c for c in clashes if c["kind"] == "unknown"]
    today = datetime.date.today().isoformat()

    h = _head("管线撞管检测报告", f"{proj or '管线数据库'} · 自动化立面净距分析",
              [f"所属道路：{_e(road or '-')}", f"权属：{_e(owner or '-')}",
               f"检测日期：{today}"])
    h.append("<h2>一、检测概况</h2><table>")
    h.append(f'<tr><th>管线段</th><td class="num">{len(lines)} 条</td>'
             f'<th>管线点</th><td class="num">{len(points)} 个</td>'
             f'<th>管线总长</th><td class="num">{total:.1f} m</td></tr>')
    h.append(f'<tr><th>交叉检测点</th><td class="num">{len(clashes)} 处</td>'
             f'<th>撞管（立面重叠）</th><td><b style="color:#c0392b">{len(n_clash)} 处</b></td>'
             f'<th>净距不足</th><td><b style="color:#d35400">{len(n_warn)} 处</b></td></tr>'
             f'<tr><th>缺高程</th><td class="num">{len(n_unk)} 处</td>'
             f'<th>正常</th><td class="num">{len(clashes) - len(n_clash) - len(n_warn) - len(n_unk)} 处</td>'
             f'<th></th><td></td></tr></table>')

    h.append("<h2>二、结论</h2>")
    if n_clash:
        h.append(f'<div class="warn"><b>检出 {len(n_clash)} 处撞管（立面重叠）</b>，'
                 f"{len(n_warn)} 处净距不足。撞管位置建议现场开挖核实或复核测量数据；"
                 f"净距不足位置应结合相关规范（一般管线间垂直净距≥0.15m）评估是否需要保护措施。</div>")
    elif n_warn:
        h.append(f'<div class="warn"><b>未检出立面重叠，但存在 {len(n_warn)} 处净距不足</b>，'
                 f"建议结合规范复核最小垂直净距要求，必要时现场核实。</div>")
    elif clashes:
        h.append('<p><b>全部交叉点立面净距满足要求。</b></p>')
    else:
        h.append("<p>未发现管线平面交叉（窨井内交汇属正常连接，不参与判定）。</p>")

    h.append("<h2>三、交叉点明细</h2>")
    if clashes:
        h.append("<table><tr><th>序号</th><th>判定</th><th>管线①</th><th>管底①</th>"
                 "<th>管线②</th><th>管底②</th><th>垂直净距(m)</th><th>位置(东,北)</th></tr>")
        for i, c in enumerate(clashes, 1):
            a, b = c["l1"], c["l2"]
            tag = {"clash": '<span class="tag tA">撞管</span>',
                   "warn": '<span class="tag tB">净距不足</span>',
                   "ok": '<span class="tag tOk">正常</span>',
                   "unknown": "缺高程"}[c["kind"]]
            gp = f'{c["gap"]:+.3f}' if c["gap"] is not None else "-"
            b1 = f'{c["b1"]:.3f}' if c["b1"] is not None else "-"
            b2 = f'{c["b2"]:.3f}' if c["b2"] is not None else "-"
            h.append(f'<tr><td class="num">{i}</td><td>{tag}</td>'
                     f"<td>{_e(geom.TYPE_NAME.get(geom.ptype(a), geom.ptype(a)))} "
                     f"Φ{geom.dia(a):g}</td><td class=\"num\">{b1}</td>"
                     f"<td>{_e(geom.TYPE_NAME.get(geom.ptype(b), geom.ptype(b)))} "
                     f"Φ{geom.dia(b):g}</td><td class=\"num\">{b2}</td>"
                     f'<td class="num">{gp}</td>'
                     f'<td class="num">{c["pos"][0]:.2f}, {c["pos"][1]:.2f}</td></tr>')
        h.append("</table>")
    else:
        h.append("<p>（无交叉点）</p>")

    h.append("<h2>四、管长统计</h2><table>"
             "<tr><th>类别</th><th>管径(mm)</th><th>段数</th><th>长度(m)</th><th>占比</th></tr>")
    for r in rows:
        h.append(f'<tr><td>{_e(geom.TYPE_NAME.get(r["type"], r["type"]))}</td>'
                 f'<td class="num">{r["dia"]:g}</td><td class="num">{r["count"]}</td>'
                 f'<td class="num">{r["len"]:.1f}</td><td class="num">{r["pct"]:.1f}%</td></tr>')
    h.append(f'<tr><th colspan="3">合计</th><th class="num">{total:.1f}</th>'
             f"<th>100%</th></tr></table>")
    h.append('<div class="foot">检测方法：管线平面求交（窨井内共享节点交汇视为正常连接）→ '
             "交叉点按起终点「地面高程−埋深」线性内插管底标高，管顶=管底+管径，立面区间分析。"
             "<br>管底标高为内插概略值（未计坡度折点与壁厚），判定结果供排查参考，"
             f"精确结论以实测断面为准。DXF 图形（含风险点标记）可由系统同步导出。"
             f"<br>生成时间：{datetime.datetime.now():%Y-%m-%d %H:%M:%S} · "
             "地下管线成果质检工具 v3.1</div></div></body></html>")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(h))
    return path


def build_stats_html(lines, rows, total, path):
    road, proj, _owner = _meta(lines)
    con = geom.stats_conclusion(lines, rows, total)
    h = _head("管线长度统计报表", proj or "管线数据库",
              [f"所属道路：{_e(road or '-')}", f"生成日期：{datetime.date.today().isoformat()}"])
    h.append("<h2>一、统计结论</h2>")
    h.append(f'<p style="background:#f7fafd;padding:12px 16px;border-left:4px solid #1f5fa8">'
             f"{_e(con)}</p>")
    h.append("<h2>二、分项统计</h2><table>"
             "<tr><th>类别</th><th>管径(mm)</th><th>段数</th><th>长度(m)</th><th>占比</th></tr>")
    for r in rows:
        h.append(f'<tr><td>{_e(geom.TYPE_NAME.get(r["type"], r["type"]))}</td>'
                 f'<td class="num">{r["dia"]:g}</td><td class="num">{r["count"]}</td>'
                 f'<td class="num">{r["len"]:.1f}</td><td class="num">{r["pct"]:.1f}%</td></tr>')
    h.append(f'<tr><th colspan="3">合计</th><th class="num">{total:.1f}</th>'
             "<th>100%</th></tr></table></div></body></html>")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(h))
    return path


def build_summary_html(lines, points, path):
    road, proj, _owner = _meta(lines)
    rows_sum = geom.compute_summary(lines, points)
    rows, total = geom.compute_stats(lines)
    h = _head("管线长度汇总表", proj or "管线数据库",
              [f"所属道路：{_e(road or '-')}", f"生成日期：{datetime.date.today().isoformat()}"])
    h.append('<table><tr><th style="width:55%">统计类型</th><th>统计结果</th></tr>')
    for k, v in rows_sum:
        h.append(f'<tr><td>{_e(k)}</td><td class="num" style="text-align:right">{_e(v)}</td></tr>')
    h.append("</table>")
    h.append("<h2>分类明细</h2><table>"
             "<tr><th>类别</th><th>管径(mm)</th><th>段数</th><th>长度(m)</th><th>占比</th></tr>")
    for r in rows:
        h.append(f'<tr><td>{_e(geom.TYPE_NAME.get(r["type"], r["type"]))}</td>'
                 f'<td class="num">{r["dia"]:g}</td><td class="num">{r["count"]}</td>'
                 f'<td class="num">{r["len"]:.1f}</td><td class="num">{r["pct"]:.1f}%</td></tr>')
    h.append(f'<tr><th colspan="3">合计</th><th class="num">{total:.1f}</th>'
             "<th>100%</th></tr></table>")
    h.append('<div class="foot">统计口径：按管线属性（类别 Type、管径 Height）汇总几何长度，'
             "管点个数按管点表记录数统计。"
             f"<br>生成时间：{datetime.datetime.now():%Y-%m-%d %H:%M:%S} · "
             "地下管线成果质检工具 v3.1</div></div></body></html>")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(h))
    return path
