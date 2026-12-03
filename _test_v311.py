# -*- coding: utf-8 -*-
"""v3.11 自检：3D 管体渲染 / MDB 导出 / 窨井调查记录表导出。

不弹窗、不阻塞：消息框全部替换为空操作，保存路径由 _ask_save 直接给出。
用法：python _test_v311.py
"""
import os
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

import tkinter as tk  # noqa: E402

from engine import geom, mdbexp, shpio, view3d, wellrec, xlsxw  # noqa: E402
import gui_app  # noqa: E402

DATA = r"C:\Users\a\Desktop\曹治路-提交甲方\提交甲方\GXGC25041810446"
OUT = os.path.join(BASE, "_t_out_v311")
ok = True


def chk(cond, msg):
    global ok
    print(("  ✓ " if cond else "  ✗ ") + msg)
    if not cond:
        ok = False


print("[1] 3D 管体")
s = shpio.load(DATA, log=lambda *a: None)
v = view3d.CanvasView(tk.Tk())
v.canvas.configure(width=900, height=600)
v.pack()
v.update()
v.set_data(s["points"], s["lines"], s["areas"])
v.update()
chk(v.show_tube is True, "默认开启管体")
chk(len(v._seg_dia) == len(v._seg_meta), f"每段都有管径（{len(v._seg_dia)} 段）")
chk(any(d > 0.2 for d in v._seg_dia), "管径换算为米（DN800 → 0.8）")
hw = v._tube_hw(0.8, 100)
chk(2.0 <= hw <= 10.0, f"管体半宽在可读区间（{hw:.1f}px）")
v.set_mode("3d")
v.update()
kinds = {}
for it in v.canvas.find_all():
    kinds[v.canvas.type(it)] = kinds.get(v.canvas.type(it), 0) + 1
chk(kinds.get("line", 0) > 100, f"3D 下有管体母线/高光（line {kinds.get('line', 0)} 条）")
v.show_tube = False
v.invalidate()
v.update()
chk(True, "关闭管体后重绘不报错")

print("\n[1b] 3D 井室")
v.show_tube = True
v.show_wells = True
v.invalidate()
v.update()
kinds = {}
for it in v.canvas.find_all():
    kinds[v.canvas.type(it)] = kinds.get(v.canvas.type(it), 0) + 1
chk(len(v._well_a) > 0, f"有井室数据 {len(v._well_a)} 座")
chk(kinds.get("polygon", 0) >= len(v._well_a), f"井室画成筒身多边形（{kinds.get('polygon', 0)} 个）")
chk(kinds.get("arc", 0) >= len(v._well_a), f"井底画弧（{kinds.get('arc', 0)} 段）")
v.show_wells = False
v.invalidate()
v.update()
kinds0 = {}
for it in v.canvas.find_all():
    kinds0[v.canvas.type(it)] = kinds0.get(v.canvas.type(it), 0) + 1
chk(kinds0.get("arc", 0) == 0, "取消「井室」后不再画井筒")
v.show_wells = True

print("\n[1b2] 井室按类别分离（v3.14）")
from collections import Counter  # noqa: E402
_wc = Counter(a[5] for a in v._well_a)
chk(set(_wc) <= {"YS", "WS"}, f"井室带类别 {dict(_wc)}")
chk(len({a[4] for a in v._well_a if a[5] == "YS"}) > 0
    and len({a[4] for a in v._well_a if a[5] == "WS"}) > 0, "雨/污水井室分色")


def _arcs():
    return sum(1 for it in v.canvas.find_all() if v.canvas.type(it) == "arc")


for t in ("YS", "WS"):
    v.set_types({t})
    v.update()
    want_n = _wc.get(t, 0)
    chk(_arcs() == want_n, f"只显示{t}：井筒 {_arcs()} 座 / 该类 {want_n} 座")
chk(_arcs() == _wc.get("WS", 0), "过滤后不再画被隐藏类别的井筒")
v.set_types(None)
v.update()
chk(_arcs() == len(v._well_a), f"全选恢复全部井筒 {len(v._well_a)} 座")

print("\n[1c] 平面管径标注在两井中间")
v.set_mode("2d")
v.invalidate()
v.update()
calls = []
_orig = v.canvas.create_text
v.canvas.create_text = lambda *a, **k: (calls.append((a, k)), _orig(*a, **k))[1]
v._draw_dia_labels(9)
v.canvas.create_text = _orig
want = []
for ln in v.lines:
    if not geom.dia(ln):
        continue
    g = geom.geom_of(ln)
    zs = geom.zs_of(ln, len(g))
    m = len(g) // 2
    p0 = (g[m - 1][0] + g[m][0]) / 2.0 if len(g) % 2 == 0 else g[m][0]
    p1 = (g[m - 1][1] + g[m][1]) / 2.0 if len(g) % 2 == 0 else g[m][1]
    want.append(v._proj([(p0, p1, 0.0)])[0])
hit = 0
for a, _k in calls:
    x, y = a[0], a[1]
    if any(abs(x - w[0]) < 1.5 and abs(y - (w[1] - 8)) < 1.5 for w in want):
        hit += 1
chk(0 < len(calls) <= len(want),
    f"管线最多标一次、重叠自动跳过（{len(calls)}/{len(want)}）")
chk(hit >= len(calls) - 2, f"标注落在两井正中间（命中 {hit}/{len(calls)}）")
v.destroy()

print("\n[2] MDB 导出")
os.makedirs(OUT, exist_ok=True)
p = os.path.join(OUT, "测试.mdb")
cnt = mdbexp.export_mdb(s["lines"], s["points"], s["areas"], p,
                        project={"name": "曹治路测试", "code": "GXGC25041810446"},
                        log=lambda *a: None)
chk(os.path.getsize(p) > 100_000, f"生成 mdb（{os.path.getsize(p) // 1024} KB）")
chk(cnt["点"] == len(s["points"]) and cnt["线"] == len(s["lines"]),
    f"点线数一致（{cnt['点']}/{cnt['线']}）")
import tempfile  # noqa: E402

from engine import datasource  # noqa: E402

back = datasource.read_mdb(p, tempfile.mkdtemp(), log=lambda *a: None)
chk(set(["XYSP", "XWSP", "XYSL", "XWSL", "测量表"]).issubset(back),
    f"读回 {len(back)} 张表：{sorted(back)}")
chk(len(back.get("XYSP", [])) == cnt["雨水点"], f"XYSP {len(back.get('XYSP', []))} 行")
chk(len(back.get("XWSL", [])) == cnt["污水线"], f"XWSL {len(back.get('XWSL', []))} 行")

print("\n[3] 窨井调查记录表")
rows = wellrec.build_rows(s["lines"], s["points"], "YS")
chk(len(rows) > 0, f"雨水 {len(rows)} 行")
chk(all(len(r) == 12 for r in rows), "12 列")
p2 = os.path.join(OUT, "窨井调查记录表.xlsx")
c2 = wellrec.export(s["lines"], s["points"], p2, log=lambda *a: None)
chk(os.path.getsize(p2) > 3000, f"生成 xlsx（{os.path.getsize(p2) // 1024} KB）")
chk(set(c2) == {"雨水", "污水"}, f"两张表：{c2}")
import zipfile  # noqa: E402

with zipfile.ZipFile(p2) as z:
    names = z.namelist()
chk("xl/workbook.xml" in names and "xl/styles.xml" in names, "OOXML 结构完整")

print("\n[4] 界面接线")
gui_app.messagebox.showinfo = lambda *a, **k: None
gui_app.messagebox.showerror = lambda *a, **k: None
r = tk.Tk()
r.geometry("1400x880+2000+2000")
app = gui_app.App(r)
r.update()
chk(app.var_tube.get() is True, "界面「管体」勾选默认开")
app.var_tube.set(False)
app.apply_view_opts()
chk(app.gv.show_tube is False, "取消勾选生效")
app.var_tube.set(True)
app.apply_view_opts()

app._shp = s
app._shp_dir = DATA
app.cur = ({"name": "曹治路", "dir": DATA, "rep": {"project_name": "曹治路测试",
                                                   "project_no": "GXGC25041810446"}}, [])
app._ask_save = lambda default, types: os.path.join(OUT, "gui_" + default)
app.export_mdb()
chk(os.path.exists(os.path.join(OUT, "gui_曹治路测试.mdb")), "界面导出 MDB")
app.export_wellrec()
chk(os.path.exists(os.path.join(OUT, "gui_窨井调查记录表.xlsx")), "界面导出窨井表")
img = os.path.join(OUT, "3d.png")
app.nb.select(app.tab_view)      # 图形页签必须可见，否则 Canvas 尺寸为 0 不绘制
r.update()
app.gv.set_data(s["points"], s["lines"], s["areas"])
app.gv.set_mode("3d")
app.gv.fit()
app.gv.invalidate()
r.update()
kinds = {}
for it in app.gv.canvas.find_all():
    kinds[app.gv.canvas.type(it)] = kinds.get(app.gv.canvas.type(it), 0) + 1
chk(kinds.get("line", 0) > 50, f"界面 3D 管体绘制（line {kinds.get('line', 0)}）")
r.destroy()

print("\n" + ("全部通过" if ok else "存在失败项"))
sys.exit(0 if ok else 1)
