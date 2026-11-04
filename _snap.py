# -*- coding: utf-8 -*-
"""离屏核验：把 tk.Canvas 当前内容光栅化成 PNG（纯标准库，无第三方依赖）。

用途：开发期确认 2D/3D 渲染是否真的“能看”（元素是否越界、是否挤成一团、
颜色是否区分开）。文字只画成小方块占位，不做字体渲染。
用法：python _snap.py            # 输出 _snap_2d.png / _snap_3d.png
"""
import os
import struct
import sys
import zlib

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

import tkinter as tk  # noqa: E402

from engine import shpio  # noqa: E402
from engine.view3d import CanvasView  # noqa: E402

W, H = 1100, 760
DIR = (sys.argv[1] if len(sys.argv) > 1 else
       r"C:\Users\a\Desktop\项目管线质检\待检查项目\GXGC23042506059 沪南公路污水总管支线改建工程-一期")


def _rgb(spec):
    if not spec:
        return None
    spec = spec.strip()
    if spec.startswith("#"):
        v = spec[1:]
        if len(v) == 3:
            v = "".join(c * 2 for c in v)
        try:
            return (int(v[0:2], 16), int(v[2:4], 16), int(v[4:6], 16))
        except ValueError:
            return None
    return {"white": (255, 255, 255), "black": (0, 0, 0),
            "red": (255, 0, 0), "green": (0, 128, 0),
            "blue": (0, 0, 255)}.get(spec.lower())


class Buf:
    def __init__(self, w, h):
        self.w, self.h = w, h
        self.px = bytearray(b"\xff" * (w * h * 3))

    def set(self, x, y, c):
        if 0 <= x < self.w and 0 <= y < self.h:
            i = (y * self.w + x) * 3
            self.px[i:i + 3] = bytes(c)

    def dot(self, x, y, c, r=1):
        for dy in range(-r + 1, r):
            for dx in range(-r + 1, r):
                self.set(x + dx, y + dy, c)

    def line(self, x0, y0, x1, y1, c, w=1):
        x0, y0, x1, y1 = int(round(x0)), int(round(y0)), int(round(x1)), int(round(y1))
        dx, dy = abs(x1 - x0), abs(y1 - y0)
        sx = 1 if x0 < x1 else -1
        sy = 1 if y0 < y1 else -1
        err = dx - dy
        r = max(1, (w + 1) // 2)
        n = 0
        while True:
            self.dot(x0, y0, c, r)
            if x0 == x1 and y0 == y1:
                break
            e2 = 2 * err
            if e2 > -dy:
                err -= dy
                x0 += sx
            if e2 < dx:
                err += dx
                y0 += sy
            n += 1
            if n > 400000:
                break

    def oval(self, x0, y0, x1, y1, fill, outline, wd=1):
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        rx, ry = max(abs(x1 - x0) / 2, 0.6), max(abs(y1 - y0) / 2, 0.6)
        if fill:
            for y in range(int(cy - ry), int(cy + ry) + 1):
                for x in range(int(cx - rx), int(cx + rx) + 1):
                    if ((x - cx) / rx) ** 2 + ((y - cy) / ry) ** 2 <= 1.0:
                        self.set(x, y, fill)
        if outline:
            import math
            steps = max(16, int(2 * math.pi * max(rx, ry)))
            prev = None
            for k in range(steps + 1):
                a = 2 * math.pi * k / steps
                p = (int(cx + rx * math.cos(a)), int(cy + ry * math.sin(a)))
                if prev:
                    self.line(prev[0], prev[1], p[0], p[1], outline, wd)
                prev = p

    def polygon(self, pts, fill, outline):
        if len(pts) < 3:
            return
        ys = [p[1] for p in pts]
        for y in range(int(min(ys)), int(max(ys)) + 1):
            xs = []
            for i in range(len(pts)):
                x1, y1 = pts[i]
                x2, y2 = pts[(i + 1) % len(pts)]
                if (y1 > y) != (y2 > y):
                    xs.append(x1 + (y - y1) * (x2 - x1) / (y2 - y1))
            xs.sort()
            for i in range(0, len(xs) - 1, 2):
                for x in range(int(xs[i]), int(xs[i + 1]) + 1):
                    if fill:
                        self.set(x, y, fill)
        if outline:
            for i in range(len(pts)):
                a, b = pts[i], pts[(i + 1) % len(pts)]
                self.line(a[0], a[1], b[0], b[1], outline)


def png(path, buf):
    raw = bytearray()
    stride = buf.w * 3
    for y in range(buf.h):
        raw.append(0)
        raw += buf.px[y * stride:(y + 1) * stride]

    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data +
                struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    hdr = struct.pack(">IIBBBBB", buf.w, buf.h, 8, 2, 0, 0, 0)
    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n")
        f.write(chunk(b"IHDR", hdr))
        f.write(chunk(b"IDAT", zlib.compress(bytes(raw), 6)))
        f.write(chunk(b"IEND", b""))


def snap(cv, path):
    buf = Buf(W, H)
    kinds = {}
    for it in cv.find_all():
        t = cv.type(it)
        kinds[t] = kinds.get(t, 0) + 1
        co = cv.coords(it)
        if t == "line":
            fill = _rgb(cv.itemcget(it, "fill")) or (0, 0, 0)
            wd = int(float(cv.itemcget(it, "width") or 1))
            for i in range(0, len(co) - 2, 2):
                buf.line(co[i], co[i + 1], co[i + 2], co[i + 3], fill, wd)
        elif t == "oval":
            fill = _rgb(cv.itemcget(it, "fill"))
            out = _rgb(cv.itemcget(it, "outline"))
            wd = int(float(cv.itemcget(it, "width") or 1))
            buf.oval(co[0], co[1], co[2], co[3], fill, out, wd)
        elif t == "polygon":
            fill = _rgb(cv.itemcget(it, "fill"))
            out = _rgb(cv.itemcget(it, "outline"))
            buf.polygon([(co[i], co[i + 1]) for i in range(0, len(co) - 1, 2)], fill, out)
        elif t == "text":
            fill = _rgb(cv.itemcget(it, "fill")) or (120, 120, 120)
            buf.oval(co[0] - 2, co[1] - 2, co[0] + 2, co[1] + 2, None, fill, 1)
    png(path, buf)
    return kinds


def main():
    d = DIR
    if not os.path.isdir(d):
        print("目录不存在：", d)
        return 1
    # SHP 往往在项目下的数据子目录里，递归找一个含 *_L.shp 的目录
    from glob import glob
    hit = sorted(glob(os.path.join(d, "**", "*.shp"), recursive=True))
    if hit:
        d = os.path.dirname(hit[0])
    print("数据目录：", d)
    s = shpio.load(d, log=lambda *a: None)
    print(f"点 {len(s['points'])} 线 {len(s['lines'])} 面 {len(s['areas'])}")
    if s["errors"]:
        print("错误：", s["errors"][:3])
    r = tk.Tk()
    r.geometry(f"{W}x{H}+2000+2000")
    v = CanvasView(r)
    v.pack(fill="both", expand=True)
    r.update()
    v.set_data(s["points"], s["lines"], s["areas"])
    r.update()

    for mode in ("2d", "3d"):
        v.set_mode(mode)
        r.update()
        v.fit()
        v.invalidate()
        r.update()
        p = os.path.join(BASE, f"_snap_{mode}.png")
        kinds = snap(v.canvas, p)
        print(f"{mode}: {kinds} → {p} ({os.path.getsize(p) // 1024} KB)")
    r.destroy()
    return 0


if __name__ == "__main__":
    sys.exit(main())
