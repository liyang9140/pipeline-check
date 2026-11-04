# -*- coding: utf-8 -*-
"""图形功能回归（v3.1）：2D/3D 渲染、撞管四分类、统计、纵断面、三类导出。
用法：python _test_view.py
"""
import os
import sys
import tempfile
import time
import traceback

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

from engine import geom, shpio, viewexport  # noqa: E402

ROOT = r"C:\Users\a\Desktop\项目管线质检\待检查项目"
CASES = [
    ("嘉唐公路（树屏路-绿意路）改扩建工程", "GXGC25063010938"),
    ("GXGC23042506059 沪南公路污水总管支线改建工程-一期", "GXGC23042506059"),
    ("GXGC24082908979 沪南公路污水总管支线改建工程-二期", "GXGC24082908979"),
]

ok = True
fails = []


def chk(cond, msg):
    global ok
    print(("  ✓ " if cond else "  ✗ ") + msg)
    if not cond:
        ok = False
        fails.append(msg)


def find_dir(name, no):
    p = os.path.join(ROOT, name)
    for r, _ds, fs in os.walk(p):
        if any(f.lower().endswith(no.lower() + "_xwsl.shp") for f in fs):
            return r
    return p


print("[1] 数据与统计")
data = {}
for name, no in CASES:
    d = find_dir(name, no)
    s = shpio.load(d, log=lambda *a: None)
    data[no] = s
    total = sum(geom.line_len(l) for l in s["lines"])
    rows, tot = geom.compute_stats(s["lines"])
    print(f"  {no}: 点 {len(s['points'])} 线 {len(s['lines'])} 面 {len(s['areas'])} "
          f"总长 {tot:.2f} m")
    chk(abs(tot - total) < 1e-6, f"{no} 统计总长与逐段求和一致")
    chk(bool(s["schemas"].get("L")), f"{no} 记录到线层字段定义（SHP 回写用）")
    summ = geom.compute_summary(s["lines"], s["points"])
    chk(summ[0][0] == "管点个数总计", f"{no} 长度汇总表首行为管点个数")

s = data["GXGC25063010938"]
rows, tot = geom.compute_stats(s["lines"])
chk(any(r["type"] == "YS" for r in rows), "含雨水类别统计行")

print("\n[2] 撞管立面分析（四分类）")
t0 = time.perf_counter()
hits = geom.clash_detect(s["lines"], s["points"], 0.3)
dt = time.perf_counter() - t0
kinds = {}
for h in hits:
    kinds[h["kind"]] = kinds.get(h["kind"], 0) + 1
print(f"  交叉 {len(hits)} 处 {kinds}  用时 {dt * 1000:.0f} ms")
chk(set(kinds) <= {"clash", "warn", "ok", "unknown"}, "判定只有四类")
chk(all(h["kind"] != "ok" or (h["gap"] is not None and h["gap"] >= 0.3) for h in hits),
    "ok 类净距均 ≥ 阈值")
chk(all(h["kind"] != "clash" or h["gap"] < 0 for h in hits), "clash 类净距为负")
# 窨井内共享节点不应被判为交叉
bad = [h for h in hits if (str(h["l1"].get("StGlobalID")) in
                           (str(h["l2"].get("StGlobalID")), str(h["l2"].get("EdGlobalID")))
                           and str(h["l1"].get("StGlobalID")))]
chk(not bad, "共享节点（窨井内交汇）未误报")

print("\n[3] 纵断面路径串接")
tracks = geom.chain_tracks(s["lines"][:20])
chk(len(tracks) >= 1, f"串接出 {len(tracks)} 条路径")
ds, gs, bs = geom.track_data(tracks[0], {geom.gid(p): p for p in s["points"]})
chk(len(ds) == len(gs) == len(bs), "里程/地面/管底三序列等长")
chk(all(ds[i] <= ds[i + 1] + 1e-9 for i in range(len(ds) - 1)), "里程单调递增")

print("\n[4] 导出（DXF / SHP / HTML×3）")
out = os.path.join(tempfile.gettempdir(), "_gv_test")
os.makedirs(out, exist_ok=True)
dxf = viewexport.export_dxf(s["lines"], s["points"], hits, os.path.join(out, "t.dxf"))
chk(os.path.getsize(dxf) > 2000, f"DXF 已生成 {os.path.getsize(dxf)} 字节")
txt = open(dxf, "rb").read().decode("gbk", "replace")
chk("gbenor.shx" in txt and "gbcbig.shx" in txt, "DXF 含国标字体样式")
chk("风险点标记" in txt, "DXF 含风险点图层")
chk(txt.rstrip().endswith("EOF"), "DXF 以 EOF 收尾")

shpd = viewexport.export_shp(s["lines"], s["points"], s.get("schemas"),
                             s.get("prj"), os.path.join(out, "shp"))
chk(os.path.exists(os.path.join(shpd, "管线L.shp")), "SHP 线层已生成")
chk(os.path.exists(os.path.join(shpd, "管点P.shp")), "SHP 点层已生成")
back = shpio.load(shpd, log=lambda *a: None)
chk(len(back["lines"]) == len(s["lines"]), f"SHP 回读段数一致 {len(back['lines'])}")
chk(len(back["points"]) == len(s["points"]), f"SHP 回读点数一致 {len(back['points'])}")

p1 = viewexport.build_clash_html(s["lines"], s["points"], hits, os.path.join(out, "a.html"))
p2 = viewexport.build_stats_html(s["lines"], rows, tot, os.path.join(out, "b.html"))
p3 = viewexport.build_summary_html(s["lines"], s["points"], os.path.join(out, "c.html"))
for p, nm in ((p1, "撞管报告"), (p2, "统计报表"), (p3, "长度表")):
    chk(os.path.exists(p) and os.path.getsize(p) > 2000, f"{nm} {os.path.getsize(p)} 字节")

print("\n[5] 2D/3D 渲染与显示项")
try:
    import tkinter as tk
    from engine.view3d import CanvasView

    r = tk.Tk()
    r.geometry("1000x700+2000+2000")
    v = CanvasView(r)
    v.pack(fill="both", expand=True)
    r.update()

    s2 = data["GXGC23042506059"]
    v.set_data(s2["points"], s2["lines"], s2["areas"])
    r.update()

    def objects():
        r.update()
        v.invalidate()
        r.update()
        return len(v.canvas.find_all())

    n3 = objects()
    chk(n3 > 100, f"3D 渲染对象 {n3} 个（点 {len(s2['points'])} 线 {len(s2['lines'])}）")

    v.set_mode("2d")
    r.update()
    n2 = objects()
    chk(n2 > 100, f"2D 渲染对象 {n2} 个")

    v.var_probe = True
    v.show_name = False
    v.show_dia = False
    v.show_points = False
    v.show_grid = False
    v.refresh_labels()
    n_off = objects()
    chk(n_off < n3, f"关闭显示项后对象减少 {n3} → {n_off}")

    v.show_name = True
    v.show_dia = True
    v.show_points = True
    v.show_grid = True
    v.show_bottom = True
    v.refresh_labels()
    n_bot = objects()
    chk(n_bot != n_off, f"开启井底标高后对象变化 {n_off} → {n_bot}")

    v.set_mode("3d")
    r.update()

    # 视图自适应的数值校验：fit 后要素应铺满画布且不越界
    def inside(frac=1.02):
        w = v.canvas.winfo_width()
        h = v.canvas.winfo_height()
        proj = v._proj(v._seg_xyz) + v._proj(v._pt_xyz)
        xs = [p[0] for p in proj]
        ys = [p[1] for p in proj]
        inside_ok = (min(xs) >= -w * (frac - 1), max(xs) <= w * frac,
                     min(ys) >= -h * (frac - 1), max(ys) <= h * frac)
        cover = max((max(xs) - min(xs)) / w, (max(ys) - min(ys)) / h)
        return inside_ok, cover, (w, h)

    for mode in ("3d", "2d"):
        v.set_mode(mode)
        r.update()
        v.fit()
        r.update()
        flags, cover, (w, h) = inside()
        chk(all(flags), f"{mode} fit 后要素全部落在画布内 {w}×{h}")
        chk(0.55 < cover <= 1.0, f"{mode} fit 后图像充满画布 {cover * 100:.0f}%")

    # 拖拽真实帧耗时（临时关掉 60fps 节流再测）
    import engine.view3d as vmod
    old_th, vmod.THROTTLE = vmod.THROTTLE, 0.0
    v.set_mode("3d")
    r.update()
    v.exag = 20
    v._lq = True
    t0 = time.perf_counter()
    for _ in range(30):
        v._draw()
    low = (time.perf_counter() - t0) / 30 * 1000
    v._lq = False
    t0 = time.perf_counter()
    for _ in range(15):
        v._draw()
    full = (time.perf_counter() - t0) / 15 * 1000
    vmod.THROTTLE = old_th
    print(f"  921 点/245 线：拖拽 {low:.1f} ms/帧  完整 {full:.1f} ms")
    chk(low < 16.0, f"拖拽单帧 < 16 ms（可稳 60fps）{low:.1f} ms")
    chk(full < 100.0, f"完整渲染 < 100 ms {full:.1f} ms")

    # 拾取
    v._pick(500, 350)
    chk(True, "拾取调用未异常")
    # 拉框
    v.set_mode("2d")
    r.update()
    boxed = v.lines_in_box(100, 100, 900, 600)
    chk(len(boxed) > 0, f"2D 全视图拉框命中 {len(boxed)} 段")
    r.destroy()
except Exception:  # noqa: BLE001
    traceback.print_exc()
    chk(False, "图形渲染测试异常")

print("\n" + ("PASS" if ok else "FAIL"))
if fails:
    for f in fails:
        print("  失败：" + f)
sys.exit(0 if ok else 1)
