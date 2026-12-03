# -*- coding: utf-8 -*-
"""核验：3D 井室是否按雨/污水分类显示（v3.14）。

输出三张图：全部 / 只雨水 / 只污水，同一视角局部放大，直观看分色与过滤。
用法：python _snap_wells.py [数据目录]
"""
import math
import os
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

import tkinter as tk  # noqa: E402

import _snap  # noqa: E402
from engine import shpio  # noqa: E402
from engine.view3d import CanvasView  # noqa: E402

D = (sys.argv[1] if len(sys.argv) > 1 else
     os.path.join(os.path.dirname(BASE), "_入库数据_解压"))


def main():
    s = shpio.load(D, log=lambda *a: None)
    print(f"点 {len(s['points'])} 线 {len(s['lines'])} 面 {len(s['areas'])}")
    r = tk.Tk()
    r.geometry(f"{_snap.W}x{_snap.H}+3000+3000")
    v = CanvasView(r)
    v.pack(fill="both", expand=True)
    r.update()
    v.set_data(s["points"], s["lines"], s["areas"])
    v.set_mode("3d")
    r.update()

    ys = [a for a in v._well_a if a[5] == "YS"]
    ws = [a for a in v._well_a if a[5] == "WS"]
    print(f"井室 雨 {len(ys)} / 污 {len(ws)}")
    # 找一对最近的雨/污井，一屏内同时看到两种颜色
    best = min(((math.dist((a[0], a[1]), (b[0], b[1])), a, b)
                for a in ys for b in ws), key=lambda t: t[0])
    cx = (best[1][0] + best[2][0]) / 2
    cy = (best[1][1] + best[2][1]) / 2
    print(f"取景于雨污最近井对：间距 {best[0]:.1f} m")

    def shot(tag, types):
        v.set_types(types)
        v.cx, v.cy = cx, cy
        v.pan_x = v.pan_y = 0.0
        v.scale = 14.0
        v.exag = 8.0
        v.invalidate()
        r.update()
        p = os.path.join(BASE, f"_v314_{tag}.png")
        kinds = _snap.snap(v.canvas, p)
        print(f"{tag}: 井筒 {kinds.get('arc', 0)} 座 · polygon {kinds.get('polygon', 0)}"
              f" → {p}")

    shot("全部", None)
    shot("只雨水", {"YS"})
    shot("只污水", {"WS"})
    r.destroy()
    return 0


if __name__ == "__main__":
    sys.exit(main())
