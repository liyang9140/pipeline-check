# -*- coding: utf-8 -*-
"""界面联通性自检（v3.1）：页签、表格、2D/3D 切换、撞管、属性面板。
用法：python _test_gui.py
不弹任何对话框（避免阻塞）。
"""
import os
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

import faulthandler  # noqa: E402

faulthandler.dump_traceback_later(45, repeat=True)   # 卡住时打印堆栈便于定位

import tkinter as tk  # noqa: E402

from engine import cli  # noqa: E402
import gui_app  # noqa: E402

ok = True


def chk(cond, msg):
    global ok
    print(("  ✓ " if cond else "  ✗ ") + msg)
    if not cond:
        ok = False


r = tk.Tk()
r.geometry("1400x880+2000+2000")
app = gui_app.App(r)
r.update()
print("[0] 主窗口：", r.title())

logs = []
old = cli.log
cli.log = lambda m: logs.append(str(m))
files = cli.run(os.path.join(os.path.dirname(BASE), "待检查项目"), None,
                {"enabled": False, "dpi": 200, "cert_pages": 1,
                 "check_pages": 1, "report_pages": 1})
cli.log = old
app.on_done(files, cli.LAST_RESULTS)
r.update()

print("\n[1] 项目列表")
projs = app.tv_proj.get_children()
chk(len(projs) == 3, f"项目 {len(projs)} 个")

app.nb.select(app.tab_view)
for iid in projs:
    app.tv_proj.selection_set(iid)
    r.update()
    ctx, _fs = app.results[int(iid)]
    no = (ctx.get("rep") or {}).get("project_no") or ctx["name"]
    print(f"\n[2] 载入 {no}")
    chk(app._shp is not None, "SHP 已挂载")
    nl = len(app.tv_gline.get_children())
    np_ = len(app.tv_gpt.get_children())
    chk(nl == len(app._shp["lines"]), f"管线段表 {nl} 行")
    chk(np_ == len(app._shp["points"]), f"管线点表 {np_} 行")
    chk(len(app.tv_gstat.get_children()) >= 2, "统计表含分项与合计")
    chk(len(app.tv_gsum.get_children()) >= 4, "长度表含汇总项")
    con = app.txt_gcon.get("1.0", "end").strip()
    chk("总长度" in con, "统计结论已生成")

    # 3D
    app.var_mode.set("3d")
    app.on_mode()
    r.update()
    app.gv.invalidate()
    r.update()
    n3 = len(app.gv.canvas.find_all())
    chk(n3 > 50, f"3D 画布对象 {n3}")

    # 2D
    app.var_mode.set("2d")
    app.on_mode()
    r.update()
    app.gv.invalidate()
    r.update()
    n2 = len(app.gv.canvas.find_all())
    chk(n2 > 50, f"2D 画布对象 {n2}")

    # 显示项
    app.var_pts.set(False)
    app.var_grid.set(False)
    app.apply_view_opts()
    r.update()
    app.gv.invalidate()
    r.update()
    n_off = len(app.gv.canvas.find_all())
    chk(n_off < n3, f"关显示项后 {n3} → {n_off}")
    app.var_pts.set(True)
    app.var_grid.set(True)
    app.apply_view_opts()

    # 撞管
    app.var_mode.set("3d")
    app.on_mode()
    app.run_clash()
    r.update()
    cnt = len(app.tv_clash.get_children())
    print(f"     撞管表 {cnt} 行；{app.lbl_clash.cget('text').replace(chr(10), ' | ')}")
    if cnt:
        app.tv_clash.selection_set(app.tv_clash.get_children()[0])
        r.update()
        chk("垂直净距" in app.attr.get("1.0", "end"), "点撞管行后属性面板有明细")

    # 表格点选定位
    ch = app.tv_gline.get_children()
    if ch:
        app.tv_gline.selection_set(ch[0])
        r.update()
        txt = app.attr.get("1.0", "end")
        chk("── 管线段" in txt, "点管线段表后属性面板显示全字段")
        chk(app.sel_line is not None, "纵断面按钮已具备选中段")

    ch = app.tv_gpt.get_children()
    if ch:
        app.tv_gpt.selection_set(ch[0])
        r.update()
        chk("── 管线点" in app.attr.get("1.0", "end"), "点管线点表后属性面板显示全字段")

    # 左侧 Notebook 宽度（保证图形区不被右栏挤没）
    app.nb.select(app.tab_view)
    r.update()
    cw = app.gv.canvas.winfo_width()
    chk(cw > 500, f"图形画布宽 {cw} px")

r.destroy()
print("\n" + ("PASS" if ok else "FAIL"))
sys.exit(0 if ok else 1)
