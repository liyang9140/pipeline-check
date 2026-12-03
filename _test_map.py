# -*- coding: utf-8 -*-
"""回归：2D 高德底图（坐标换算 / 瓦片合成 / 透明度 / 视图集成）。

不联网也能跑：坐标与合成都用本地合成的假瓦片；只有最后一节「在线取图」
在取不到瓦片时自动跳过（结果里标注 SKIP）。
"""
import math
import os
import sys
import time

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

import tkinter as tk  # noqa: E402

from engine import coord, shpio, tilemap, view3d  # noqa: E402

ok = True
n_pass = 0


def chk(cond, msg):
    global ok, n_pass
    print(("  ✓ " if cond else "  ✗ ") + msg)
    if cond:
        n_pass += 1
    else:
        ok = False


print("[1] 坐标换算（上海2000 → 经纬度）")
P = coord.load_params()
mp = coord.MapProj(P)
# 嘉唐公路（树屏路-绿意路）实测点：东 -22583.2247 北 19570.4186
lon, lat = mp.to_wgs(-22583.2247, 19570.4186)
chk(121.0 < lon < 121.6 and 31.0 < lat < 31.7,
    f"平面坐标落在嘉定范围 ({lon:.6f}, {lat:.6f})")
chk(abs(lon - 121.229662) < 0.0005 and abs(lat - 31.411738) < 0.0005,
    "与实测标定值一致（121.229662, 31.411738）")
glon, glat = mp.to_gcj(-22583.2247, 19570.4186)
chk(0.002 < glon - lon < 0.008 and -0.006 < glat - lat < 0.0,
    f"GCJ-02 偏移量合理 Δlon={glon - lon:+.6f} Δlat={glat - lat:+.6f}")
back = coord.gcj_to_wgs84(glon, glat)
chk(abs(back[0] - lon) < 1e-7 and abs(back[1] - lat) < 1e-7,
    "GCJ → WGS84 反解收敛")

# 正反算自洽：本测试里自己实现一遍正算，回代平面坐标应闭合到 mm 级
def tm_forward(E_lon, lat, p):
    a = p["a"] + p["prj_height"]
    f = 1 / p["rf"]
    e2 = 2 * f - f * f
    ep2 = e2 / (1 - e2)
    lon0 = math.radians(p["central_meridian"])
    phi = math.radians(lat)
    lam = math.radians(E_lon) - lon0
    N = a / math.sqrt(1 - e2 * math.sin(phi) ** 2)
    T = math.tan(phi) ** 2
    C = ep2 * math.cos(phi) ** 2
    A = math.cos(phi) * lam
    M = a * ((1 - e2 / 4 - 3 * e2 ** 2 / 64 - 5 * e2 ** 3 / 256) * phi
             - (3 * e2 / 8 + 3 * e2 ** 2 / 32 + 45 * e2 ** 3 / 1024) * math.sin(2 * phi)
             + (15 * e2 ** 2 / 256 + 45 * e2 ** 3 / 1024) * math.sin(4 * phi)
             - (35 * e2 ** 3 / 3072) * math.sin(6 * phi))
    x = p["east_offset"] + p["scale_factor"] * N * (A + (1 - T + C) * A ** 3 / 6
        + (5 - 18 * T + T * T + 72 * C - 58 * ep2) * A ** 5 / 120)
    y = p["north_offset"] + p["scale_factor"] * (M + N * math.tan(phi) * (
        A * A / 2 + (5 - T + 9 * C + 4 * C * C) * A ** 4 / 24
        + (61 - 58 * T + T * T + 600 * C - 330 * ep2) * A ** 6 / 720))
    return x, y


E, N = tm_forward(lon, lat, P)
chk(abs(E - (-22583.2247)) < 0.01 and abs(N - 19570.4186) < 0.01,
    f"反算→正算闭合 {abs(E + 22583.2247) * 1000:.1f} / {abs(N - 19570.4186) * 1000:.1f} mm")

print("\n[2] 瓦片层级与地址")
z = coord.zoom_for_scale(0.7, 31.4)
chk(14 <= z <= 19, f"0.7 px/m → z={z}")
chk(coord.zoom_for_scale(7.0, 31.4) > coord.zoom_for_scale(0.07, 31.4),
    "缩放越大层级越高")
px = coord.merc_px(lon, lat, 17)
chk(0 < px[0] < 256 * 2 ** 17 and 0 < px[1] < 256 * 2 ** 17,
    f"merc 像素在范围内 ({px[0]:.0f}, {px[1]:.0f})")
chk("style=7" in coord.tile_url("vector", 17, 1, 2), "矢量走 style=7（有底色的标准图）")
chk("style=6" in coord.tile_url("sat", 17, 1, 2), "影像走 style=6")
chk("style=8" in coord.tile_url("satlabel", 17, 1, 2), "影像注记走 style=8")

print("\n[3] 瓦片合成与透明度")
import pymupdf  # noqa: E402
doc = pymupdf.open()
page = doc.new_page(width=256, height=256)
page.draw_rect(pymupdf.Rect(0, 0, 256, 256), color=None, fill=(0.2, 0.4, 0.8))
page.draw_rect(pymupdf.Rect(64, 64, 192, 192), color=None, fill=(1, 0.6, 0.1))
fake = page.get_pixmap(matrix=pymupdf.Matrix(1, 1), alpha=False,
                       colorspace=pymupdf.csRGB).tobytes("png")
doc.close()
png_full = tilemap.compose_png(300, 200, [(0, 0, 300, 200, fake)], 1.0)
png_half = tilemap.compose_png(300, 200, [(0, 0, 300, 200, fake)], 0.5)
chk(png_full[:4] == b"\x89PNG", "合成结果是合法 PNG")


def mean_rgb(png):
    d = pymupdf.open("png", png)
    pix = d[0].get_pixmap()
    s = pix.samples
    n = len(s) // 3
    return sum(s[0::3]) / n, sum(s[1::3]) / n, sum(s[2::3]) / n


m1, m5 = mean_rgb(png_full), mean_rgb(png_half)
chk(all(b > a for a, b in zip(m1, m5)), f"透明度越低越淡 {tuple(round(x) for x in m1)} → "
    f"{tuple(round(x) for x in m5)}")
chk(120 < m5[0] < 245, "半透明仍能看出图形（不会全白）")

root = tk.Tk()
root.geometry("900x600+2500+2500")
v = view3d.CanvasView(root)
v.pack(fill="both", expand=True)
root.update()

print("\n[4] 视图集成")
chk(v.basemap == "none", "默认不联网（测试/无网环境不卡）")
v.set_map_opacity(0.5)
chk(abs(v.map_opacity - 0.5) < 1e-9, "透明度可设")
v.set_map_opacity(0.0)
chk(v.map_opacity >= 0.05, "透明度有下限（不会把地图调没）")
v.set_map_opacity(0.9)
v.set_basemap("sat")
chk(v.basemap == "sat", "可切影像")
v.set_basemap("vector")
chk(v.basemap == "vector", "可切矢量")
v.set_basemap("??")
chk(v.basemap == "none", "非法值回落为关闭")
chk(v._map_view() is None, "没数据时不画底图（不报错）")

print("\n[5] 在线取图（取不到则跳过）")
try:
    s = shpio.load(os.path.join(os.path.dirname(BASE), "_入库数据_解压"),
                   log=lambda *a: None)
except Exception:  # noqa: BLE001
    s = {"points": [], "lines": [], "areas": []}
if s["points"]:
    v.set_data(s["points"], s["lines"], s["areas"])
    v.set_mode("2d")
    root.update()
    v.fit()
    v.set_basemap("vector")
    t0 = time.time()
    while time.time() - t0 < 25:
        v.invalidate()
        root.update()
        if v._map_img is not None and "缺" not in (v._map_msg or ""):
            break
        time.sleep(0.2)
    if v._map_img is None:
        print("  … 未取到瓦片（无网络/被拦截），跳过在线项")
    else:
        chk(True, f"底图已铺上：{v._map_msg}")
        items = v.canvas.find_all()
        img = [it for it in items if v.canvas.type(it) == "image"]
        chk(len(img) == 1, "画布上只有一张底图")
        chk(items[0] == img[0], "底图是第一个元素（压在最底层，管线在上面）")
        chk(v.canvas.coords(img[0]) == [0.0, 0.0], "底图铺满画布原点")
        # 管线数量：底图不能被当成管线元素
        lines = [it for it in items if v.canvas.type(it) == "line"]
        chk(len(lines) > 0, f"管线照常画在底图之上（line {len(lines)} 条）")
        # 滚轮缩放后必须自动补高质量重绘，否则底图再也不更新（看着像「底图没了」）
        import types
        v._wheel(types.SimpleNamespace(delta=120, x=v.canvas.winfo_width() // 2,
                                      y=v.canvas.winfo_height() // 2))
        t0 = time.time()
        while time.time() - t0 < 3 and v._lq:
            root.update()
            time.sleep(0.05)
        chk(not v._lq, "滚轮停下后回到高质量渲染")
        t0 = time.time()
        while time.time() - t0 < 8:
            v.invalidate()
            root.update()
            if v._map_img is not None and "缺" not in (v._map_msg or ""):
                break
            time.sleep(0.2)
        chk(v._map_img is not None, "缩放后底图重新合成")
        # 透明度改动会让合成键变化 → 必须重新合成（否则滑条看着没反应）
        k0 = v._map_key
        v.set_map_opacity(0.45)
        v.invalidate()
        root.update()
        chk(v._map_key != k0 or v._map_img is None, "改透明度触发重新合成")
        # 关闭底图：画布上不能再有 image（否则等于关不掉）
        v.set_basemap("none")
        v.invalidate()
        root.update()
        chk(not [it for it in v.canvas.find_all()
                 if v.canvas.type(it) == "image"], "关掉底图后画布不再有底图")
else:
    print("  … 没有样例数据，跳过在线项")

root.destroy()
print(f"\n通过 {n_pass} 项" + ("" if ok else "，有失败"))
sys.exit(0 if ok else 1)
