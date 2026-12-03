# -*- coding: utf-8 -*-
"""高德底图瓦片：下载 / 缓存 / 合成（零第三方依赖）。

三层结构
--------
① **TileStore**：内存 + 磁盘两级缓存；后台线程下载，主线程只取现成的，
   取不到就先给空、等 `version` 变了再重绘（绝不阻塞界面）。
② **compose_png**：把若干瓦片按屏幕矩形拼成一张画布大小的图。
   用 PyMuPDF 的 PDF 渲染做**任意比例插值**——Tk 的 PhotoImage 只能整数缩放，
   而底图必须跟管线严格同比例，差 1% 就会整体错位几十米。
③ **tint_png**：透明度 = 与白色按比例混合（逐字节查表，1 MB 图 < 20 ms）；
   底图调淡了管线才看得清，调浓了地图才看得见——这就是界面上的「透明度」滑条。
"""
import io
import os
import queue
import tempfile
import threading
import time
import urllib.error
import urllib.request

from . import coord

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")

# 缓存文件名里带上「样式号」，以后换样式不会把旧图当新图用
_TAG = {"vector": "vec7", "sat": "sat6", "satlabel": "lab8"}


def cache_dir():
    base = os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()
    d = os.path.join(base, "管线质检工具", "mapcache")
    try:
        os.makedirs(d, exist_ok=True)
        return d
    except Exception:  # noqa: BLE001
        d = os.path.join(tempfile.gettempdir(), "管线质检地图缓存")
        os.makedirs(d, exist_ok=True)
        return d


class TileStore:
    """瓦片仓库。`get()` 立即返回（命中→bytes，否则 None 并排队下载）。"""

    def __init__(self, root=None, workers=4, log=None):
        self.root = root or cache_dir()
        self.log = log or (lambda *a: None)
        self.mem = {}
        self.pending = set()
        self.failed = {}
        self.version = 0            # 每完成一片 +1，界面据此判断要不要重绘
        self.offline = False        # 连续失败 → 认为没网，暂时停止排队（30 s 后自愈）
        self._fails = 0
        self._offline_at = 0.0
        self._q = queue.Queue()
        for _ in range(max(1, workers)):
            t = threading.Thread(target=self._work, daemon=True)
            t.start()

    # ── 路径 ──
    def _path(self, style, z, x, y):
        tag = _TAG.get(style, style)
        return os.path.join(self.root, f"{tag}_{z}_{x}_{y}.img")

    def get(self, style, z, x, y):
        key = (style, z, x, y)
        hit = self.mem.get(key)
        if hit is not None:
            return hit
        p = self._path(style, z, x, y)
        try:
            if os.path.getsize(p) > 0:
                with open(p, "rb") as f:
                    b = f.read()
                self.mem[key] = b
                return b
        except OSError:
            pass
        if self.offline and time.time() - self._offline_at > 30:
            self.offline = False        # 断网/限流只当临时状态，过一会儿再试
            self._fails = 0
        if key in self.pending or self.offline:
            return None
        if key in self.failed and time.time() - self.failed[key] < 30:
            return None
        self.pending.add(key)
        self._q.put(key)
        return None

    def stats(self):
        return len(self.pending), self.offline

    # ── 下载线程 ──
    def _work(self):
        while True:
            style, z, x, y = self._q.get()
            try:
                b = self._fetch(style, z, x, y)
                self.mem[(style, z, x, y)] = b
                try:
                    with open(self._path(style, z, x, y), "wb") as f:
                        f.write(b)
                except OSError:
                    pass
                self._fails = 0
            except Exception as e:  # noqa: BLE001
                self.failed[(style, z, x, y)] = time.time()
                self._fails += 1
                if self._fails >= 20:
                    self.offline = True
                    self._offline_at = time.time()
                self.log(f"底图瓦片失败 {style}/{z}/{x}/{y}: {e}")
            finally:
                self.pending.discard((style, z, x, y))
                self.version += 1

    def _fetch(self, style, z, x, y):
        last = None
        for srv in (1, 2, 3, 4):
            url = coord.tile_url(style, z, x, y, srv)
            req = urllib.request.Request(url, headers={
                "User-Agent": UA,
                "Referer": "https://www.amap.com/",
                "Accept": "image/avif,image/webp,image/png,image/*,*/*;q=0.8",
            })
            try:
                with urllib.request.urlopen(req, timeout=8) as r:
                    b = r.read()
                if len(b) < 200:
                    raise ValueError("瓦片过小")
                return b
            except Exception as e:  # noqa: BLE001
                last = e
        raise last or RuntimeError("下载失败")

    def reset_offline(self):
        self.offline = False
        self._fails = 0
        self.failed.clear()


# ────────────────────────── 合成 ──────────────────────────
def compose_png(w, h, items, opacity=0.75):
    """items = [(x0, y0, x1, y1, bytes)]，按顺序叠放（底图 → 注记），返回 PNG bytes。"""
    import pymupdf
    w = max(1, int(round(w)))
    h = max(1, int(round(h)))
    doc = pymupdf.open()
    try:
        page = doc.new_page(width=w, height=h)
        for x0, y0, x1, y1, data in items:
            if x1 - x0 < 0.6 or y1 - y0 < 0.6:
                continue
            try:
                page.insert_image(pymupdf.Rect(x0, y0, x1, y1),
                                  stream=data, keep_proportion=False)
            except Exception:  # noqa: BLE001  单片坏图不该拖垮整幅底图
                continue
        pix = page.get_pixmap(matrix=pymupdf.Matrix(1, 1), alpha=False,
                              colorspace=pymupdf.csRGB)
        return _tint(pix, opacity)
    finally:
        doc.close()


def _tint(pix, opacity):
    """与白色混合：out = 255 - (255-in)*op —— 每通道独立，可查表加速。"""
    op = max(0.0, min(1.0, float(opacity)))
    if op > 0.999:
        return pix.tobytes("png")
    lut = bytes(int(round(255 - (255 - i) * op)) for i in range(256))
    raw = bytes(pix.samples).translate(lut)
    import pymupdf
    out = pymupdf.Pixmap(pymupdf.csRGB, pix.width, pix.height, raw, False)
    try:
        return out.tobytes("png")
    finally:
        del out


def png_to_photo(png_bytes):
    """PNG bytes → tk.PhotoImage（Tk 8.6 原生支持 PNG）。"""
    from tkinter import PhotoImage
    import base64
    return PhotoImage(data=base64.b64encode(png_bytes).decode("ascii"))
