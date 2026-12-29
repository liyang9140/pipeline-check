# -*- coding: utf-8 -*-
"""统一管线视图：2D 平面 / 3D 立体，同一套投影内核，可一键切换。

── 为什么能同时做到「功能不减」和「不卡不残影」────────────────────────
① 渲染数据一次成型：加载时把 SHP 字典打平成段数组（坐标/颜色/GID），
   每帧只做「投影 + 画线」，不再访问属性字典。
② 2D/3D 同一投影公式：2D 即俯仰角 90° 的特例（高程项系数自动为 0），
   不存在两套渲染路径，切模式不会丢功能。
③ 拖拽限流 60fps：实测一帧只要 8ms，若按满速重绘（125~205fps）反而
   与显示器刷新不同步，观感上就是「残影/发虚」。这里按 15ms 节流，
   每帧完整提交一次，画面稳定。
④ 拖拽期低配渲染：只画管线（1px、不排序、不带点与文字），松手补全。
⑤ 重绘请求走 after_idle 合并：一次鼠标移动里的多个事件只画一帧。
⑥ Per-Monitor DPI 感知（由上层设置），避免逻辑像素换算造成的拖影。
── 操作习惯（对齐 AutoCAD / SketchUp）──────────────────────────────
   左键拖动      2D=平移   3D=旋转
   右键/中键拖动  平移（两种模式都有）
   Shift+左键    平移
   滚轮          以光标为锚点缩放
   双击 / F      缩放到全图
   R            视角复位
   单击要素      回调完整属性
"""
import math
import time
import tkinter as tk

from . import geom
from . import coord, tilemap

BG = "#ffffff"
GRID = "#e8edf3"
WELL_FILL = "#dde7f2"
WELL_EDGE = "#8fa4bf"

THROTTLE = 0.015          # 拖拽重绘最小间隔（秒）→ 约 60fps
PICK_TOL = 13.0           # 拾取容差（像素）


class CanvasView(tk.Frame):
    def __init__(self, master, on_status=None, on_pick=None, on_box=None,
                 on_box_mode=None, on_select=None, on_selbox=None, **kw):
        super().__init__(master, **kw)
        self.canvas = tk.Canvas(self, bg=BG, highlightthickness=0, bd=0, takefocus=1)
        self.canvas.pack(fill="both", expand=True)

        self.on_status = on_status
        self.on_pick = on_pick
        self.on_box = on_box
        self.on_box_mode = on_box_mode
        # v3.18：通用选择（点/线/面）。on_select 收到 [(kind, obj)]，
        # on_selbox 收到屏幕矩形 → 由界面决定选中并高亮。
        self.on_select = on_select
        self.on_selbox = on_selbox
        self.sel_oids = []           # 当前选中要素的 _oid（多选，保序）
        self.sel_box_mode = False     # 拖框选要素（与「框选纵断面」区分）

        # 原始数据
        self.points = []
        self.lines = []
        self.areas = []
        self.marks = []              # [(east, north, z, text, color)]

        # 渲染缓存
        self._seg_xyz = []           # 扁平 [(e,n,z)]，段 i = 2i / 2i+1
        self._seg_meta = []          # [(color, gid, is_sel)]
        self._seg_dia = []           # 每段管径（m），画管体用
        self._pt_xyz = []            # 管线点三维坐标（地面）
        self._pt_meta = []           # [(color, solid, gid)]
        self._pt_label = []          # 主标签
        self._pt_sub = []            # 次标签（井底/地面高程）
        self._well_a = []            # 井室：[（e,n,ztop,zbottom,color,type）]
        self._area_xyz = []          # [(e,n,z,ring_id)]
        self._area_n = []
        self._area_t = []            # 井室面类别（与 _area_n 对齐，供按类别过滤）
        self._area_obj = []          # v3.18：面要素本体（选中/编辑用）
        self._nseg = 0

        # 视图
        self.mode = "3d"
        self.yaw = math.radians(-30.0)
        self.pitch = math.radians(32.0)
        self.scale = 1.0
        self.pan_x = 0.0
        self.pan_y = 0.0
        self.exag = 8.0
        self.cx = self.cy = self.cz = 0.0

        # 显示选项（默认值对齐原工具：点号 + 管径 开，高程 关）
        self.font_size = 8
        self.show_points = True
        self.show_name = True
        self.show_dia = True
        self.show_bottom = False
        self.show_ground = False
        self.show_grid = True
        self.show_wells = True
        self.show_marks = True
        # 3D 管体：按管径把管段画成有壁厚的圆管（v3.11 新增，默认开）
        self.show_tube = True

        # ── 2D 底图（v3.15 高德瓦片）─────────────────────────────
        # basemap: "none" 关闭 / "vector" 矢量 / "sat" 影像。
        # 默认关（无网环境启动不卡），界面按用户选择打开。
        self.basemap = "none"
        self.map_opacity = 0.75          # 底图不透明度（1=原色，越小越淡）
        self.map_params = dict(coord.BUILTIN_PARAMS)
        self.map_lonlat = False          # 数据本身就是经纬度时置 True
        self._mproj = None
        self._map_store = None
        self._map_img = None             # tk.PhotoImage
        self._map_key = None             # 合成缓存键（视图/层级/透明度/瓦片集）
        self._map_world0 = None          # 合成图左上角像素对应的世界坐标
        self._map_scale = 0.0            # 合成时的 px/m（缩放变化后旧图不能再用）
        self._map_msg = ""
        self._map_ver = -1
        self._map_polling = False
        self._map_gen_at = 0.0
        self._map_tile_n = 0
        self._proj_cache = {}        # v3.19：投影结果缓存 tag -> (视图签名, 源列表, 结果)
        self._prep_seq = 0           # _prep 每跑一次 +1，几何变了投影缓存自然失效
        self._settle_job = None

        # 按类别显示：None=全部；否则只显示集合内的类别（如 {"YS","WS"}）
        self.visible_types = None
        self._seg_keep = []           # 与 _seg_meta 对齐的可见标志
        self._pt_keep = []            # 与 _pt_meta 对齐
        # 标注防重叠：屏幕最小间距（像素）；label_all=True 时不抽稀，强制全画
        self.label_gap = 30
        self.label_all = False

        # 交互状态
        self._drag = None
        self._pending = None
        self._lq = False
        self._last_draw = 0.0
        self._sel = None
        self._sel_pt = None
        self._hover_xy = None
        self.box_mode = False
        self._box_start = None
        self._box_id = None

        # 量距模式（v3.4）：2D 平面上点两点量距离
        self.measure_mode = False
        self.measure_pts = []          # 待量距的临时点（世界坐标，0 或 1 个）
        self.measure_segs = []         # [(p0, p1)] 已量取的线段（世界坐标）

        cv = self.canvas
        cv.bind("<ButtonPress-1>", lambda e: self._press(e, "left"))
        cv.bind("<Shift-ButtonPress-1>", lambda e: self._press(e, "pan"))
        cv.bind("<Control-ButtonPress-1>", lambda e: self._press(e, "box"))
        cv.bind("<ButtonPress-2>", lambda e: self._press(e, "pan"))
        cv.bind("<ButtonPress-3>", lambda e: self._press(e, "pan"))
        cv.bind("<B1-Motion>", self._motion)
        cv.bind("<B2-Motion>", self._motion)
        cv.bind("<B3-Motion>", self._motion)
        cv.bind("<ButtonRelease-1>", self._release)
        cv.bind("<ButtonRelease-2>", self._release)
        cv.bind("<ButtonRelease-3>", self._release)
        cv.bind("<MouseWheel>", self._wheel)
        cv.bind("<Double-Button-1>", lambda e: self.fit())
        cv.bind("<Configure>", lambda e: self.invalidate())
        cv.bind("<KeyPress-f>", lambda e: self.fit())
        cv.bind("<KeyPress-r>", lambda e: self.reset_view())
        cv.bind("<Escape>", self._cancel_box)
        cv.bind("<Motion>", self._hover)
        cv.bind("<Leave>", self._leave)

    # ══════════════════ 数据 ══════════════════
    def set_data(self, points, lines, areas=None):
        self.points = [p for p in (points or []) if p.get("_east") is not None]
        self.lines = [l for l in (lines or []) if len(geom.geom_of(l)) >= 2]
        self.areas = list(areas or [])
        # 数据本身是经纬度（|经|≤180、|纬|≤90）→ 底图不必做投影反算
        pts = self.points[:400]
        self.map_lonlat = bool(pts) and all(
            abs(p["_east"]) <= 180 and abs(p["_north"]) <= 90 for p in pts)
        self._mproj = None
        self._map_key = None
        self._prep()

    def _prep(self):
        """打平成渲染数组（只做一次）。"""
        self._prep_seq += 1
        seg_xyz, seg_meta, seg_dia = [], [], []
        for ln in self.lines:
            g = geom.geom_of(ln)
            zs = geom.zs_of(ln, len(g))
            col = geom.color_of(ln)
            gid = geom.gid(ln)
            d = geom.dia(ln) / 1000.0 if geom.dia(ln) > 20 else (geom.dia(ln) or 0.0)
            for i in range(len(g) - 1):
                z0, z1 = zs[i], zs[i + 1]
                seg_xyz.append((g[i][0], g[i][1], z0 if z0 is not None else 0.0))
                seg_xyz.append((g[i + 1][0], g[i + 1][1], z1 if z1 is not None else 0.0))
                seg_meta.append((col, gid, ln))
                seg_dia.append(d)
        self._seg_xyz = seg_xyz
        self._seg_meta = seg_meta
        self._seg_dia = seg_dia
        self._nseg = len(seg_meta)

        pt_xyz, pt_meta, pt_lab, pt_sub, wells = [], [], [], [], []
        for p in self.points:
            e, n = p["_east"], p["_north"]
            gh = geom.ground_h(p)
            bh = geom.bottom_h(p)
            z = gh if gh is not None else (p.get("_z") or 0.0)
            pt_xyz.append((e, n, z))
            solid = str(p.get("PtSource") or "1").strip() == "1"
            pt_meta.append((geom.color_of(p), solid, geom.gid(p), p))
            nm = geom.name_of(p) if self.show_name else ""
            pt_lab.append(nm)
            sub = ""
            if self.show_bottom and bh is not None:
                sub = f"{bh:.2f}"
            elif self.show_ground and gh is not None:
                sub = f"{gh:.2f}"
            pt_sub.append(sub)
            if self.show_wells and gh is not None and bh is not None and abs(gh - bh) > 0.05:
                wells.append((e, n, gh, bh, geom.color_of(p), geom.ptype(p)))
        self._pt_xyz = pt_xyz
        self._pt_meta = pt_meta
        self._pt_label = pt_lab
        self._pt_sub = pt_sub
        self._well_a = wells

        area_xyz, area_n, area_t = [], [], []
        self._area_obj = []
        for a in self.areas:
            ring = a.get("_ring") or []
            if len(ring) < 3:
                continue
            z = geom.num(a.get("TopH"))
            base_z = geom.num(a.get("BottomH"))
            zz = z if z is not None else (base_z if base_z is not None else None)
            for xy in ring:
                area_xyz.append((xy[0], xy[1], zz if zz is not None else 0.0))
            area_n.append(len(ring))
            area_t.append(geom.ptype(a))
            self._area_obj.append(a)
        self._area_xyz = area_xyz
        self._area_n = area_n
        self._area_t = area_t

        self._rebuild_keep()

        xs = [p["_east"] for p in self.points] or [0.0]
        ys = [p["_north"] for p in self.points] or [0.0]
        zs = [p[2] for p in pt_xyz] or [0.0]
        self.cx = (min(xs) + max(xs)) / 2
        self.cy = (min(ys) + max(ys)) / 2
        self.cz = (min(zs) + max(zs)) / 2
        self._bbox = (min(xs), min(ys), max(xs), max(ys))
        self._zmin = min(zs)
        # 地面网格高度取「地面高程中位数」而不是最低点：取最低点会让绝大多数管线
        # 落在网格平面之上，看着像整片管线悬在空中。
        self._zgrid = sorted(zs)[len(zs) // 2] if zs else 0.0
        self.fit()

    # ══════════════════ 类别过滤 ══════════════════
    def set_types(self, types):
        """types: None=全部显示；set/list=只显示这些类别（如 {"YS","WS"}）。"""
        self.visible_types = None if types is None else {str(t) for t in types}
        self._rebuild_keep()
        self.fit()

    def _rebuild_keep(self):
        vt = self.visible_types
        if vt is None:
            self._seg_keep = [True] * len(self._seg_meta)
            self._pt_keep = [True] * len(self._pt_meta)
        else:
            self._seg_keep = [geom.ptype(m[2]) in vt for m in self._seg_meta]
            self._pt_keep = [geom.ptype(m[3]) in vt for m in self._pt_meta]

    def _well_visible(self, w):
        """井室按类别过滤：与雨污水管线同一个「按类别显示」开关。

        v3.14：原来井室不看类别，单独取消污水后污水井筒还立在那里，
        看上去像是「井室自成一个图层、雨污水没分开」。这里让井室跟着控制。
        """
        vt = self.visible_types
        return vt is None or (w[5] if len(w) > 5 else "") in vt

    def type_counts(self):
        """→ {类别: (段数, 长度, 点数, 井室数)}，供界面生成类别勾选条。"""
        out = {}
        for m, L in zip(self._seg_meta, (geom.line_len(m[2]) for m in self._seg_meta)):
            t = geom.ptype(m[2]) or "?"
            c = out.setdefault(t, [0, 0.0, 0, 0])
            c[0] += 1
            c[1] += L
        for m in self._pt_meta:
            t = geom.ptype(m[3]) or "?"
            c = out.setdefault(t, [0, 0.0, 0, 0])
            c[2] += 1
        for w in self._well_a:                 # 井室数也算进对应类别
            t = (w[5] if len(w) > 5 else "") or "?"
            c = out.setdefault(t, [0, 0.0, 0, 0])
            c[3] += 1
        return {k: tuple(v) for k, v in out.items()}

    def refresh_labels(self):
        """显示选项变化时只重建标签，不动几何。"""
        pt_lab, pt_sub, wells = [], [], []
        for p, xyz in zip(self.points, self._pt_xyz):
            gh = geom.ground_h(p)
            bh = geom.bottom_h(p)
            pt_lab.append(geom.name_of(p) if self.show_name else "")
            sub = ""
            if self.show_bottom and bh is not None:
                sub = f"{bh:.2f}"
            elif self.show_ground and gh is not None:
                sub = f"{gh:.2f}"
            pt_sub.append(sub)
            if self.show_wells and gh is not None and bh is not None and abs(gh - bh) > 0.05:
                wells.append((xyz[0], xyz[1], gh, bh, geom.color_of(p), geom.ptype(p)))
        self._pt_label = pt_lab
        self._pt_sub = pt_sub
        self._well_a = wells
        self.invalidate()

    def set_marks(self, marks):
        self.marks = list(marks or [])
        self.invalidate()

    def select(self, gid_or_pt=None, kind="line"):
        if kind == "line":
            self._sel = gid_or_pt
            self._sel_pt = None
        else:
            self._sel_pt = gid_or_pt
            self._sel = None
        # 同步多选集合（表格点选 → 图形高亮同一套）
        hit = [ln for ln in self.lines if geom.gid(ln) == gid_or_pt] if kind == "line" \
            else [p for p in self.points if geom.gid(p) == gid_or_pt]
        self.sel_oids = [_oid_of(hit[0])] if hit else []
        self.invalidate()

    def set_mode(self, mode):
        mode = "2d" if str(mode).lower().startswith("2") else "3d"
        if mode == self.mode:
            return
        self.mode = mode
        if mode == "2d":
            self.yaw = 0.0
        else:
            self.yaw = math.radians(-30.0)
            self.pitch = math.radians(32.0)
        self.fit()

    def reset_view(self):
        self.yaw = 0.0 if self.mode == "2d" else math.radians(-30.0)
        self.pitch = math.radians(90.0) if self.mode == "2d" else math.radians(32.0)
        self.exag = 8.0
        self.fit()

    # ══════════════════ 投影 ══════════════════
    def _proj_sig(self):
        """投影缓存签名：几何代数 + 全部视图参数 + 画布尺寸。"""
        return (self._prep_seq, self.mode, self.yaw, self.pitch, self.scale,
                self.pan_x, self.pan_y, self.exag, self.cx, self.cy, self.cz,
                self.canvas.winfo_width(), self.canvas.winfo_height())

    def _proj(self, pts, tag=None):
        """[(e,n,z)] → [(sx, sy, depth)]。2D 走无高程的快速分支。

        v3.19：传 tag 时按 (视图签名, 列表对象) 缓存。一次重绘里 _draw 算过的
        点/线/面投影，紧接着的 _pick / _hover / 框选直接复用，不再每个鼠标事件
        重投影一遍全量几何；视图或输入数据一变（签名不同）即失效。
        """
        w = self.canvas.winfo_width()
        h = self.canvas.winfo_height()
        sig = None
        if tag is not None:
            sig = self._proj_sig()
            hit = self._proj_cache.get(tag)
            if hit is not None and hit[0] == sig and hit[1] is pts:
                return hit[2]
        if w < 2 or h < 2:
            return [(0.0, 0.0, 0.0)] * len(pts)
        s = self.scale
        hw = w / 2 + self.pan_x
        hh = h / 2 + self.pan_y
        cx, cy, cz = self.cx, self.cy, self.cz
        ca, sa = math.cos(self.yaw), math.sin(self.yaw)
        if self.mode == "2d":
            out = []
            ap = out.append
            for e, n, _z in pts:
                de = e - cx
                dn = n - cy
                ap((hw + (de * ca - dn * sa) * s, hh - (de * sa + dn * ca) * s, 0.0))
            if tag is not None:
                self._proj_cache[tag] = (sig, pts, out)
            return out
        cp, sp = math.cos(self.pitch), math.sin(self.pitch)
        ex = self.exag
        out = []
        ap = out.append
        for e, n, z in pts:
            de = e - cx
            dn = n - cy
            uz = (z - cz) * ex
            ue = de * ca - dn * sa
            un = de * sa + dn * ca
            # 高程项必须与北向项同号相加：屏幕 y 向下为正，标高越高 y 越小（画得越上）。
            # 早期写成 (un*sp - uz*cp) 会让标高轴整体翻转——埋深最大的倒虹管反被画到
            # 最高处，看起来「过河管悬在空中」。此处不可再改回减号。
            ap((hw + ue * s, hh - (un * sp + uz * cp) * s, un * cp - uz * sp))
        if tag is not None:
            self._proj_cache[tag] = (sig, pts, out)
        return out

    def _visible_bbox(self):
        """当前可见类别（考虑过滤后的段与点）的平面包围盒。"""
        keep, keep_p = self._seg_keep, self._pt_keep
        xs, ys = [], []
        if keep and any(keep):
            for i, ok in enumerate(keep):
                if ok:
                    a, b = self._seg_xyz[2 * i], self._seg_xyz[2 * i + 1]
                    xs += [a[0], b[0]]
                    ys += [a[1], b[1]]
        elif keep_p and any(keep_p):
            for ok, p in zip(keep_p, self._pt_xyz):
                if ok:
                    xs.append(p[0])
                    ys.append(p[1])
        if not xs:
            return self._bbox
        return (min(xs), min(ys), max(xs), max(ys))

    def fit(self):
        if not self._nseg and not self._pt_xyz and not self._area_xyz:
            self.invalidate()
            return
        w = max(self.canvas.winfo_width(), 100)
        h = max(self.canvas.winfo_height(), 100)
        if self.mode == "2d":
            x0, y0, x1, y1 = self._visible_bbox()
            ca, sa = math.cos(self.yaw), math.sin(self.yaw)
            corners = [(x0, y0), (x1, y0), (x0, y1), (x1, y1)]
            us = [((x - self.cx) * ca - (y - self.cy) * sa) for x, y in corners]
            vs = [((x - self.cx) * sa + (y - self.cy) * ca) for x, y in corners]
            bw = max(max(us) - min(us), 1e-6)
            bh = max(max(vs) - min(vs), 1e-6)
            self.scale = max(1e-4, min((w - 48) / bw, (h - 48) / bh))
            self.pan_x = -((min(us) + max(us)) / 2) * self.scale
            self.pan_y = ((min(vs) + max(vs)) / 2) * self.scale
            self.invalidate()
            return
        keep = self._seg_keep
        if keep and any(keep):
            pts = [p for i, ok in enumerate(keep) if ok
                   for p in (self._seg_xyz[2 * i], self._seg_xyz[2 * i + 1])]
        else:
            pts = list(self._seg_xyz) or list(self._pt_xyz)
        # 地面点也纳入取景范围：管线埋深 10 m、竖向夸张 8 倍时，地面点会远超管底，
        # 只按管线取景会把地面点挤出画布，看着像「管线悬空、地面不见了」。
        if self.show_points and self._pt_xyz:
            keep_p = self._pt_keep
            pts = pts + [p for i, p in enumerate(self._pt_xyz)
                         if not keep_p or keep_p[i]]
        if not pts:
            self.invalidate()
            return
        # 投影对 scale 线性、对 pan 平移，故先在 scale=1/pan=0 下量取包围盒再回代
        self.scale = 1.0
        self.pan_x = self.pan_y = 0.0
        proj = self._proj(pts)
        xs = [p[0] for p in proj]
        ys = [p[1] for p in proj]
        bw = max(max(xs) - min(xs), 1e-6)
        bh = max(max(ys) - min(ys), 1e-6)
        k = min((w - 48) / bw, (h - 48) / bh)
        self.scale = max(1e-4, k)
        mx = (min(xs) + max(xs)) / 2
        my = (min(ys) + max(ys)) / 2
        self.pan_x = (w / 2 - mx) * k
        self.pan_y = (h / 2 - my) * k
        self.invalidate()

    # ══════════════════ 重绘 ══════════════════
    def invalidate(self, low_quality=None):
        if low_quality is not None:
            self._lq = low_quality
        if self._pending is None:
            self._pending = self.canvas.after_idle(self._draw)

    # ══════════════════ 2D 底图（高德瓦片） ══════════════════
    def set_basemap(self, kind):
        """none / vector（矢量）/ sat（影像）。"""
        kind = str(kind or "none").lower()
        if kind not in ("none", "vector", "sat"):
            kind = "none"
        if kind != "none" and self._map_store is None:
            self._map_store = tilemap.TileStore(log=self._map_log)
        if self._map_store is not None:
            self._map_store.reset_offline()
        changed = kind != self.basemap
        self.basemap = kind
        self._map_key = None
        if changed:
            self._map_msg = ""
        self.invalidate()

    def set_map_opacity(self, v):
        try:
            v = float(v)
        except (TypeError, ValueError):
            v = 0.75
        self.map_opacity = max(0.05, min(1.0, v))
        self._map_key = None
        self.invalidate()

    def set_map_params(self, params):
        self.map_params = dict(coord.BUILTIN_PARAMS)
        if params:
            self.map_params.update(params)
        self._mproj = None
        self._map_key = None
        self.invalidate()

    def map_proj(self):
        if self._mproj is None:
            self._mproj = coord.MapProj(self.map_params, is_lonlat=self.map_lonlat)
        return self._mproj

    def map_center(self):
        """视图中心 (经度, 纬度)，界面显示或自检用。"""
        w, h = self.canvas.winfo_width(), self.canvas.winfo_height()
        if w < 20 or self.scale <= 0:
            return None
        return self.map_proj().to_wgs(*self.to_world(w / 2, h / 2))

    def _map_log(self, s):
        self._map_msg = str(s)[:140]

    def _map_view(self):
        """当前 2D 视图下的底图参数：层级 z、merc→屏幕映射、瓦片范围。"""
        w, h = self.canvas.winfo_width(), self.canvas.winfo_height()
        if w < 20 or h < 20 or self.scale <= 0:
            return None
        if not self._nseg and not self._pt_xyz:
            return None                     # 没有数据：别去拉 (0,0) 附近的瓦片
        mp = self.map_proj()
        ce, cn = self.to_world(w / 2, h / 2)
        lat0 = mp.to_wgs(ce, cn)[1]
        z = coord.zoom_for_scale(self.scale, lat0)
        m0 = mp.to_px(ce, cn, z)
        me = mp.to_px(ce + 50.0, cn, z)
        mn = mp.to_px(ce, cn + 50.0, z)
        j11, j21 = (me[0] - m0[0]) / 50.0, (me[1] - m0[1]) / 50.0
        j12, j22 = (mn[0] - m0[0]) / 50.0, (mn[1] - m0[1]) / 50.0
        det = j11 * j22 - j12 * j21
        if abs(det) < 1e-12:
            return None

        def m2s(mx, my):
            dmx, dmy = mx - m0[0], my - m0[1]
            de = (j22 * dmx - j12 * dmy) / det
            dn = (-j21 * dmx + j11 * dmy) / det
            return w / 2 + de * self.scale, h / 2 - dn * self.scale

        xs, ys = [], []
        for sx, sy in ((0, 0), (w, 0), (0, h), (w, h)):
            px, py = mp.to_px(*self.to_world(sx, sy), z)
            xs.append(px)
            ys.append(py)
        n = 2 ** z
        tx0 = max(0, int(min(xs) // 256))
        ty0 = max(0, int(min(ys) // 256))
        tx1 = min(n - 1, int(max(xs) // 256))
        ty1 = min(n - 1, int(max(ys) // 256))
        return dict(w=w, h=h, z=z, m2s=m2s, tx0=tx0, tx1=tx1, ty0=ty0, ty1=ty1,
                    lat=lat0)

    def _settle_later(self, delay=170):
        """滚轮/连续操作停下后补一次高质量重绘（底图合成、标注、高亮都要它）。"""
        if self._settle_job is not None:
            try:
                self.canvas.after_cancel(self._settle_job)
            except Exception:  # noqa: BLE001
                pass
        self._settle_job = self.canvas.after(delay, self._settle)

    def _settle(self):
        self._settle_job = None
        self._lq = False
        self.invalidate(low_quality=False)

    def _map_poll(self):
        self._map_polling = False
        st = self._map_store
        if st is None:
            return
        if st.version != self._map_ver:
            self.invalidate()
        elif st.pending:
            self._map_schedule()

    def _map_schedule(self):
        if self._map_polling:
            return
        self._map_polling = True
        self.canvas.after(200, self._map_poll)

    def _map_hint(self, w, h):
        if not self._map_msg:
            return
        self.canvas.create_text(10, h - 28, text=self._map_msg, anchor="w",
                                fill="#8899aa", font=("Microsoft YaHei UI", 8))

    def _draw_basemap(self, w, h, lq=False):
        """把底图铺在最底层。取不到瓦片时先给提示，等下载完自动补画。"""
        if self.basemap == "none" or self.mode != "2d":
            return
        if self._map_store is None:
            self._map_store = tilemap.TileStore(log=self._map_log)
        cv = self.canvas
        stale_ok = (self._map_img is not None and self._map_world0 is not None
                    and abs(self._map_scale - self.scale) <= 1e-9)

        def _paste_old():
            if stale_ok:
                x, y, _d = self._proj([(self._map_world0[0], self._map_world0[1], 0.0)])[0]
                cv.create_image(x, y, image=self._map_img, anchor="nw")

        if lq:                                  # 拖拽期：贴旧图，不重算不下载
            _paste_old()
            return
        v = self._map_view()
        if v is None:
            return
        style = "sat" if self.basemap == "sat" else "vector"
        store = self._map_store
        # 先把这一屏的瓦片点一遍（纯字典查询，很便宜）：
        # 合成键必须含「已到手片数」，否则补下完的瓦片会因为键没变而永远不重合成。
        items, missing = [], 0
        styles = ("sat", "satlabel") if style == "sat" else ("vector",)
        for ty in range(v["ty0"], v["ty1"] + 1):
            for tx in range(v["tx0"], v["tx1"] + 1):
                x0, y0 = v["m2s"](tx * 256, ty * 256)
                x1, y1 = v["m2s"]((tx + 1) * 256, (ty + 1) * 256)
                for st in styles:
                    b = store.get(st, v["z"], tx, ty)
                    if b:
                        items.append((x0, y0, x1, y1, b))
                    else:
                        missing += 1
        self._map_tile_n = len(items)
        key = (style, v["z"], v["w"], v["h"], round(self.map_opacity, 3),
               v["tx0"], v["ty0"], v["tx1"], v["ty1"],
               round(self.scale, 9), round(self.pan_x, 3), round(self.pan_y, 3),
               len(items), missing)
        if key == self._map_key and self._map_img is not None:
            cv.create_image(0, 0, image=self._map_img, anchor="nw")
            if missing:
                self._map_ver = store.version
                self._map_schedule()
            return
        _paste_old()                             # 新图没合成好之前先顶旧图
        now = time.perf_counter()
        if self._map_img is not None and now - self._map_gen_at < 0.16:
            # 滚轮/拖动会连续触发重绘：合成一次要几十毫秒，节流到「停下来再算」
            if not self._map_msg:
                self._map_msg = "底图重新合成中…"
                self._map_hint(w, h)
            cv.after(180, self.invalidate)
            return

        if not items:
            self._map_msg = ("底图加载失败：连不上高德瓦片服务（检查网络/代理）"
                             if store.offline else "底图加载中…（正在下载瓦片）")
            self._map_hint(w, h)
            self._map_ver = store.version
            self._map_schedule()
            return
        try:
            png = tilemap.compose_png(v["w"], v["h"], items, self.map_opacity)
            img = tilemap.png_to_photo(png)
        except Exception as e:  # noqa: BLE001
            self._map_msg = f"底图合成失败：{e}"
            self._map_hint(w, h)
            return
        self._map_img = img
        self._map_key = key
        self._map_scale = self.scale
        self._map_world0 = self.to_world(0, 0)
        self._map_gen_at = now
        self._map_ver = store.version
        name = "影像" if style == "sat" else "矢量"
        self._map_msg = (f"底图：{name} z{v['z']} · {len(items)} 片"
                         + (f" · 缺 {missing} 片（继续下载）" if missing else ""))
        cv.create_image(0, 0, image=img, anchor="nw")
        self._map_hint(w, h)
        if missing:
            self._map_schedule()

    def _draw(self):
        self._pending = None
        # 拖拽期按 15ms 节流：宁可行数少一帧，也不要高帧率造成的重影
        if self._lq:
            dt = time.perf_counter() - self._last_draw
            if dt < THROTTLE:
                self._pending = self.canvas.after(
                    max(1, int((THROTTLE - dt) * 1000)), self._draw)
                return
        self._last_draw = time.perf_counter()

        cv = self.canvas
        cv.delete("all")
        w = cv.winfo_width()
        h = cv.winfo_height()
        if w < 20 or h < 20:
            return
        lq = self._lq
        s = self.scale
        fs = self.font_size

        # ⓪ 底图（2D 才有）：必须在网格/井室/管线之前铺，否则会盖住管线
        self._draw_basemap(w, h, lq)

        if not lq and self.show_grid:
            self._draw_grid(w, h)
        if not lq and self.show_wells and self._area_xyz:
            self._draw_areas()
        # ③ 井室（3D 画成有壁厚的井筒，先画管线再盖上去会让管子断开，故先画井）
        if not lq and self.mode == "3d" and self.show_wells and self._well_a:
            self._draw_well_bodies()

        # ① 管线：3D 画成有壁厚的管体（管径→像素宽度），2D/拖拽期仍画细线
        proj = self._proj(self._seg_xyz, "seg")
        lw = max(1, min(6, int(s * 0.3)))
        if lq:
            lw = 1
        keep = self._seg_keep
        # 底图上细线容易被地图吃掉：2D 带底图时至少 2 px
        if self.mode == "2d" and self.basemap != "none":
            lw = max(2, lw)
        segs = []
        for i, (col, gid, _ln) in enumerate(self._seg_meta):
            if keep and not keep[i]:
                continue
            x1, y1, d1 = proj[2 * i]
            x2, y2, d2 = proj[2 * i + 1]
            if (x1 < -60 and x2 < -60) or (x1 > w + 60 and x2 > w + 60):
                continue
            if (y1 < -60 and y2 < -60) or (y1 > h + 60 and y2 > h + 60):
                continue
            dia = self._seg_dia[i] if i < len(self._seg_dia) else 0.0
            segs.append((x1, y1, x2, y2, col, lw, (d1 + d2) * 0.5, gid, dia))
        tubes = self.mode == "3d" and self.show_tube and not lq
        # 底图上的管线加深色描边（白边），否则红/紫细线压在彩色地图上糊成一团
        if self.mode == "2d" and self.basemap != "none" and not lq:
            for x1, y1, x2, y2, _col, wid, _d, _g, _dia in segs:
                cv.create_line(x1, y1, x2, y2, fill="#ffffff", width=wid + 2)
        if self.mode == "3d" and not lq:
            segs.sort(key=lambda t: -t[6])
        if tubes:
            self._draw_tubes(segs, fs)
        else:
            for x1, y1, x2, y2, col, wid, _d, _g, _dia in segs:
                cv.create_line(x1, y1, x2, y2, fill=col, width=wid,
                               capstyle="round" if not lq else "butt")

        # ② 管径标注（沿管线中点）
        if self.show_dia and not lq:
            self._draw_dia_labels(fs)

        # ③ 管线点 + 井室立线
        if self.show_points and not lq:
            r = max(2.0, min(8.0, s * 0.25))
            pproj = self._proj(self._pt_xyz, "pt")
            keep_p = self._pt_keep
            used = _Slots(self.label_gap)      # 标签防重叠（缩到再小也保证有标注）
            for i, ((col, solid, gid, _p), (x, y, _d), lab, sub) in enumerate(zip(
                    self._pt_meta, pproj, self._pt_label, self._pt_sub)):
                if keep_p and not keep_p[i]:
                    continue
                if x < -20 or y < -20 or x > w + 20 or y > h + 20:
                    continue
                if self.mode == "2d" and self.basemap != "none":
                    cv.create_oval(x - r - 1.5, y - r - 1.5, x + r + 1.5, y + r + 1.5,
                                   fill="#ffffff", outline="")
                cv.create_oval(x - r, y - r, x + r, y + r,
                               fill=col if solid else "", outline=col,
                               width=1.0 if solid else 1.6)
                if not (lab or sub):
                    continue
                if not self.label_all and not used.take(x, y - r - 4):
                    continue
                if lab:
                    cv.create_text(x, y - r - 4, text=lab, fill="#333",
                                   font=("Microsoft YaHei UI", fs))
                if sub:
                    cv.create_text(x, y + r + 4, text=sub, fill="#666",
                                   anchor="n", font=("Microsoft YaHei UI", max(6, fs - 1)))

        # ④ 选中高亮（v3.18：多选也走这条，原来只看 _sel/_sel_pt，框选后不亮）
        if not lq and (self.sel_oids or self._sel or self._sel_pt):
            self._draw_sel(w, h, r=6)

        # ⑤ 风险点标记
        if self.marks and self.show_marks and not lq:
            self._draw_marks()
        self._draw_measure()

        self._hint(w, h)

    def _draw_grid(self, w, h):
        if not self._nseg and not self._pt_xyz:
            return
        x0, y0, x1, y1 = self._bbox
        z = self._zgrid
        n = 8
        pts = []
        for k in range(n + 1):
            ax = x0 + (x1 - x0) * k / n
            ay = y0 + (y1 - y0) * k / n
            pts.append((ax, y0, z))
            pts.append((ax, y1, z))
            pts.append((x0, ay, z))
            pts.append((x1, ay, z))
        proj = self._proj(pts)
        cv = self.canvas
        for i in range(0, len(proj), 2):
            a, b = proj[i], proj[i + 1]
            # 虚线画网格：Canvas 没有 Z 缓冲，实线网格铺满画面会把管线「压」在
            # 网格之下，产生「管线浮在地面上」的错觉；虚线弱化这层干扰。
            cv.create_line(a[0], a[1], b[0], b[1], fill=GRID, width=1, dash=(2, 4))

    def _draw_areas(self):
        vt = self.visible_types
        proj = self._proj(self._area_xyz, "area")
        cv = self.canvas
        want = set(self.sel_oids or [])
        k = 0
        for idx, cnt in enumerate(self._area_n):
            ring = [c for p in proj[k:k + cnt] for c in (p[0], p[1])]
            k += cnt
            t = self._area_t[idx] if idx < len(self._area_t) else ""
            if vt is not None and t and t not in vt:   # 井室面同样按类别过滤
                continue
            if len(ring) >= 6:
                a = self._area_obj[idx] if idx < len(self._area_obj) else None
                sel = bool(a) and _oid_of(a) in want
                cv.create_polygon(*ring, fill=WELL_FILL,
                                  outline="#f39c12" if sel else WELL_EDGE,
                                  width=3 if sel else 1)

    def _tube_hw(self, dia, L_px):
        """管体屏幕半宽（像素）：按真实管径换算，再夹到可读范围。

        真实比例下 DN800 在整条管线视角里不足 1 像素，直接按真值画等于没画，
        故用「竖向夸张 × 0.55」放大，并设下限 2px；放大到很细的局部时上限 10px，
        避免整屏糊成一条宽色带。
        """
        d = dia if dia and dia > 0.02 else 0.3
        px = d * 0.5 * self.scale * min(self.exag, 12.0) * 0.55
        return max(2.0, min(10.0, px))

    def _draw_tubes(self, segs, fs):
        """把管段画成圆管：浅色管身 + 两条母线 + 上侧高光。

        Canvas 没有 3D 引擎，用「按屏幕法向偏移」模拟圆柱侧面：
        管身用粗圆头线（接缝自然闭合），母线勾轮廓，高光偏在一侧，
        看上去就是一根根管子而不是压扁的折线。
        """
        cv = self.canvas
        for x1, y1, x2, y2, col, _lw, _d, _g, dia in segs:
            dx, dy = x2 - x1, y2 - y1
            L = math.hypot(dx, dy)
            hw = self._tube_hw(dia, L)
            if L < 0.8:
                cv.create_oval(x1 - hw, y1 - hw, x1 + hw, y1 + hw,
                               fill=_mix(col, "#ffffff", 0.62), outline=_mix(col, "#000000", 0.88))
                continue
            nx, ny = -dy / L, dx / L
            cv.create_line(x1, y1, x2, y2, width=max(2, int(round(hw * 2))),
                           fill=_mix(col, "#ffffff", 0.62), capstyle="round")
            edge = _mix(col, "#000000", 0.86)
            for sgn in (1, -1):
                cv.create_line(x1 + nx * hw * sgn, y1 + ny * hw * sgn,
                               x2 + nx * hw * sgn, y2 + ny * hw * sgn,
                               fill=edge, width=1)
            if hw >= 2.4:
                cv.create_line(x1 - nx * hw * 0.38, y1 - ny * hw * 0.38,
                               x2 - nx * hw * 0.38, y2 - ny * hw * 0.38,
                               fill=_mix(col, "#ffffff", 0.28),
                               width=max(1, int(hw * 0.45)))

    def _draw_well_bodies(self):
        """3D 井室：把每个井画成一段有壁厚的圆筒（与管体同一套画法）。

        立井在屏幕上是垂直的一段：淡色筒身 + 上下椭圆 + 两条母线。
        筒身半宽按 1.2 m 井径换算，再夹到 3.5~11 px —— 整条管网视角里
        真实井径不足 1 px，不放大就看不出是「井」；放大后也不至于糊成柱。

        v3.14：井筒按 Type 分色并跟随「按类别显示」过滤，与雨水/污水管线同层，
        取消勾选某一类时该类的井筒一起消失。
        """
        wells = [a for a in self._well_a if self._well_visible(a)]
        if not wells:
            return
        cv = self.canvas
        n = len(wells)
        pr = self._proj([(a[0], a[1], a[2]) for a in wells]
                        + [(a[0], a[1], a[3]) for a in wells])
        items = []
        for i, a in enumerate(wells):
            xt, yt, dt = pr[i]
            xb, yb, db = pr[n + i]
            hw = max(3.5, min(11.0, abs(yt - yb) * 0.12 + self.scale * 0.35))
            items.append(((dt + db) * 0.5, xt, yt, xb, yb, hw, a[4]))
        items.sort(key=lambda t: t[0])          # 远的先画，近的压在上面
        for _d, xt, yt, xb, yb, hw, col in items:
            if max(xt, xb) + hw < 0 or min(xt, xb) - hw > self.canvas.winfo_width():
                continue
            body = _mix(col, "#ffffff", 0.74)
            edge = _mix(col, "#000000", 0.72)
            eh = max(1.6, hw * 0.45)            # 椭圆短半轴（俯视压扁）
            cv.create_polygon(xt - hw, yt, xt + hw, yt, xb + hw, yb, xb - hw, yb,
                              fill=body, outline="")
            for sgn in (-1, 1):
                cv.create_line(xt + sgn * hw, yt, xb + sgn * hw, yb,
                               fill=edge, width=1)
            cv.create_oval(xt - hw, yt - eh, xt + hw, yt + eh,
                           fill=_mix(col, "#ffffff", 0.52), outline=edge, width=1)
            cv.create_arc(xb - hw, yb - eh, xb + hw, yb + eh, start=180, extent=180,
                          style="arc", outline=edge, width=1)

    def _draw_dia_labels(self, fs):
        """每条管线在**两井正中间**标一次管径（v3.12：原来标在起点，挤在井边）。"""
        cv = self.canvas
        keep = self._seg_keep
        used = _Slots(max(18, self.label_gap - 8))
        seen = set()
        for i, (col, _gid, ln) in enumerate(self._seg_meta):
            if id(ln) in seen:
                continue
            seen.add(id(ln))
            if keep and not keep[i]:
                continue
            d = geom.dia(ln)
            if not d:
                continue
            g = geom.geom_of(ln)
            if len(g) < 2:
                continue
            zs = geom.zs_of(ln, len(g))
            m = len(g) // 2
            if len(g) % 2:                       # 中间正好是一个顶点
                p = (g[m][0], g[m][1], zs[m] if zs[m] is not None else 0.0)
            else:
                z0 = zs[m - 1] if zs[m - 1] is not None else 0.0
                z1 = zs[m] if zs[m] is not None else 0.0
                p = ((g[m - 1][0] + g[m][0]) / 2.0, (g[m - 1][1] + g[m][1]) / 2.0,
                     (z0 + z1) / 2.0)
            a = self._proj([p])[0]
            if not self.label_all and not used.take(a[0], a[1] - 8):
                continue
            cv.create_text(a[0], a[1] - 8, text=f"{d:g}", fill=col,
                           font=("Microsoft YaHei UI", max(6, fs - 1)))

    def _draw_sel(self, w, h, r=6):
        cv = self.canvas
        want = set(self.sel_oids or [])
        if want:
            # 线：同一要素的连续段合并成一条折线再描边（比逐段 create_line 快得多）
            groups = {}
            keep = self._seg_keep
            for i, m in enumerate(self._seg_meta):
                if keep and not keep[i]:
                    continue
                k = _oid_of(m[2])
                if k in want:
                    groups.setdefault(k, []).extend(
                        (self._seg_xyz[2 * i], self._seg_xyz[2 * i + 1]))
            for pts in groups.values():
                proj = self._proj(pts)
                flat = [c for p in proj for c in p[:2]]
                if len(flat) >= 4:
                    cv.create_line(*flat, fill="#f39c12", width=5)
            # 点：单选给大圈（一眼看到选中了谁），多选给小圈（几十个点全画大圈会糊成一片）
            big = len(want) == 1
            rr = 13 if big else 6
            for i, ((_c, _s, _g, p), xyz) in enumerate(
                    zip(self._pt_meta, self._pt_xyz)):
                if self._pt_keep and not self._pt_keep[i]:
                    continue
                if _oid_of(p) in want:
                    q = self._proj([xyz])[0]
                    cv.create_oval(q[0] - rr, q[1] - rr, q[0] + rr, q[1] + rr,
                                   outline="#16a085", width=3 if big else 2)
            return
        # 兼容旧路径（只有 gid、没有 _oid 的数据）
        if self._sel:
            keep = self._seg_keep
            idx = [i for i, m in enumerate(self._seg_meta)
                   if m[1] == self._sel and (not keep or keep[i])]
            if idx:
                pts = []
                for i in idx:
                    pts.append(self._seg_xyz[2 * i])
                    pts.append(self._seg_xyz[2 * i + 1])
                proj = self._proj(pts)
                flat = [c for p in proj for c in p[:2]]
                if len(flat) >= 4:
                    cv.create_line(*flat, fill="#f39c12", width=5)
        if self._sel_pt:
            for i, ((_c, _s, gid, _p), xyz) in enumerate(zip(self._pt_meta, self._pt_xyz)):
                if gid == self._sel_pt and (not self._pt_keep or self._pt_keep[i]):
                    p = self._proj([xyz])[0]
                    cv.create_oval(p[0] - 14, p[1] - 14, p[0] + 14, p[1] + 14,
                                   outline="#16a085", width=3)
                    break

    def _draw_marks(self):
        cv = self.canvas
        proj = self._proj([(m[0], m[1], m[2]) for m in self.marks])
        for m, (x, y, _d) in zip(self.marks, proj):
            col = m[4] if len(m) > 4 and m[4] else "#c0392b"
            cv.create_oval(x - 10, y - 10, x + 10, y + 10, outline=col, width=2)
            cv.create_line(x - 14, y, x + 14, y, fill=col)
            cv.create_line(x, y - 14, x, y + 14, fill=col)
            if len(m) > 3 and m[3]:
                cv.create_text(x + 13, y - 11, text=m[3], anchor="w", fill=col,
                               font=("Microsoft YaHei UI", 8))

    def _hint(self, w, h):
        if self.sel_box_mode:
            txt = "框选要素中：按住左键拖矩形 · Ctrl+拖可累加 · Esc 退出（退出后才能平移）"
        elif self.box_mode:
            txt = "拉框选线中：按住左键拖出矩形 · Esc 退出（退出后才能平移）"
        else:
            txt = ("左键旋转 · 右键/中键平移 · 滚轮缩放 · 双击/F 全图 · R 复位 · "
                   "点要素选中 · Ctrl+点击累加 · Ctrl+左键拉框"
                   if self.mode == "3d" else
                   "左键平移 · 滚轮缩放 · 双击/F 全图 · 点要素选中 · "
                   "Ctrl+点击累加/减选 · Ctrl+左键拉框")
        if self._lq:
            txt = "移动中…"
        elif self.mode == "3d" and self.basemap != "none":
            txt += "　（底图只在 2D 平面显示）"
        self.canvas.create_text(10, h - 12, text=txt, anchor="w", fill="#9aa4b2",
                                font=("Microsoft YaHei UI", 8))

    # ══════════════════ 交互 ══════════════════
    def _press(self, e, kind):
        self.canvas.focus_set()
        if self.measure_mode and kind == "left" and self.mode == "2d":
            p = self.to_world(e.x, e.y)
            if self.measure_pts:
                a = self.measure_pts.pop()
                self.measure_segs.append((a, p))
                self.invalidate()
                if self.on_status:
                    self.on_status(
                        f"量距 {len(self.measure_segs)}：L = {math.dist(a, p):.3f} m"
                        "（继续点起点量下一段 · Esc 退出）")
            else:
                self.measure_pts.append(p)
                self.invalidate()
                if self.on_status:
                    self.on_status(f"量距起点：东 {p[0]:.3f}  北 {p[1]:.3f}（再点终点）")
            return
        if kind == "box" or self.box_mode or self.sel_box_mode:
            self._box_start = (e.x, e.y)
            self.canvas.config(cursor="crosshair")
            return
        if kind == "left":
            mode = "orbit" if self.mode == "3d" else "pan"
        else:
            mode = "pan"
        self._drag = (mode, e.x, e.y)
        self._lq = True

    def _motion(self, e):
        if self.measure_mode and self.measure_pts and self.mode == "2d":
            a = self.measure_pts[0]
            p = self.to_world(e.x, e.y)
            if self.on_status:
                self.on_status(f"量距预览：L = {math.dist(a, p):.3f} m（点左键定终点）")
            return
        if self._box_start:
            if self._box_id:
                self.canvas.delete(self._box_id)
            self._box_id = self.canvas.create_rectangle(
                self._box_start[0], self._box_start[1], e.x, e.y,
                outline="#1f5fa8", width=2, dash=(5, 3))
            return
        if not self._drag:
            return
        mode, px, py = self._drag
        dx, dy = e.x - px, e.y - py
        self._drag = (mode, e.x, e.y)
        if mode == "orbit":
            self.yaw += dx * 0.007
            self.pitch += dy * 0.007
            lim = math.radians(89.0)
            self.pitch = max(-lim, min(lim, self.pitch))
        else:
            self.pan_x += dx
            self.pan_y += dy
        self.invalidate(low_quality=True)

    def _release(self, e):
        if self._box_start:
            x0, y0 = self._box_start
            self._box_start = None
            self.canvas.config(cursor="crosshair"
                               if (self.box_mode or self.sel_box_mode) else "")
            if self._box_id:
                self.canvas.delete(self._box_id)
                self._box_id = None
            small = abs(e.x - x0) < 5 or abs(e.y - y0) < 5
            if small:
                # Ctrl+单击（不拖）＝ 累加选择
                if not self.box_mode:
                    self._pick(e.x, e.y, additive=bool(e.state & 0x0004))
                return
            if self.sel_box_mode and self.on_selbox:
                self.on_selbox(x0, y0, e.x, e.y, bool(e.state & 0x0004))
                return
            if self.on_box:
                self.on_box(x0, y0, e.x, e.y)
                if self.box_mode:      # 拉完一次即退出，避免占着左键不能平移
                    self.set_box_mode(False, quiet=True)
            return
        if not self._drag:
            return
        moved = abs(e.x - self._drag[1]) + abs(e.y - self._drag[2]) > 3
        self._drag = None
        self._lq = False
        if not moved:
            self._pick(e.x, e.y, additive=bool(e.state & 0x0004))
        self.invalidate(low_quality=False)

    def _wheel(self, e):
        step = 1.15 if e.delta > 0 else 1 / 1.15
        w = self.canvas.winfo_width() / 2
        h = self.canvas.winfo_height() / 2
        wx = (e.x - w - self.pan_x) / self.scale
        wy = (e.y - h - self.pan_y) / self.scale
        self.scale = max(1e-6, min(1e5, self.scale * step))
        self.pan_x = e.x - w - wx * self.scale
        self.pan_y = e.y - h - wy * self.scale
        self.invalidate(low_quality=True)
        # 滚轮没有「松手」事件，_lq 不会自己回落：不补这一下，缩放后底图永远不重合成
        self._settle_later()

    def zoom_by(self, factor, anchor=None):
        """按倍数缩放视图（界面上的 ＋/－ 按钮，v3.16）。

        默认以画布中心为不动点：pan 与 scale 等比放大，屏幕中心对应的
        投影坐标不变（2D/3D 通用）。传 anchor=(x, y) 时以该屏幕点为不动点
        （与滚轮口径一致）。
        """
        try:
            factor = float(factor)
        except (TypeError, ValueError):
            return
        if factor <= 0:
            return
        w = self.canvas.winfo_width() / 2
        h = self.canvas.winfo_height() / 2
        ax, ay = anchor if anchor else (w, h)
        ux = (ax - w - self.pan_x) / self.scale
        uy = (ay - h - self.pan_y) / self.scale
        self.scale = max(1e-6, min(1e5, self.scale * factor))
        self.pan_x = ax - w - ux * self.scale
        self.pan_y = ay - h - uy * self.scale
        self.invalidate(low_quality=True)
        self._settle_later()

    def _pick(self, mx, my, additive=False):
        best, bestd = None, PICK_TOL
        if self.show_points and self._pt_xyz:
            keep_p = self._pt_keep
            for i, ((col, solid, gid, p), (x, y, _d)) in enumerate(
                    zip(self._pt_meta, self._proj(self._pt_xyz, "pt"))):
                if keep_p and not keep_p[i]:
                    continue
                d = math.hypot(x - mx, y - my)
                if d < bestd:
                    best, bestd = ("point", p, _oid_of(p)), d
        if best is None and self._nseg:
            proj = self._proj(self._seg_xyz, "seg")
            keep = self._seg_keep
            for i, (_c, gid, ln) in enumerate(self._seg_meta):
                if keep and not keep[i]:
                    continue
                a = proj[2 * i]
                b = proj[2 * i + 1]
                d = _seg_dist((mx, my), a, b)
                if d < bestd:
                    best, bestd = ("line", ln, _oid_of(ln)), d
        # 面（井室/构筑物）：2D 下按「点是否落在环内」判，线优先于面
        if best is None and self.mode == "2d" and self._area_obj:
            e, n = self.to_world(mx, my)
            for a in self._area_obj:
                ring = a.get("_ring") or []
                if len(ring) >= 3 and geom.point_in_ring(e, n, ring):
                    best = ("area", a, _oid_of(a))
                    break
        if best is None:
            if additive:
                return
            self._sel = self._sel_pt = None
            self.sel_oids = []
            if self.on_pick:
                self.on_pick(None, None)
            if self.on_select:
                self.on_select([])
            self.invalidate()
            return
        kind, obj, key = best
        if additive:
            if key in self.sel_oids:
                self.sel_oids.remove(key)
            else:
                self.sel_oids.append(key)
        else:
            self.sel_oids = [key]
        if kind == "point":
            self._sel_pt, self._sel = geom.gid(obj), None
        elif kind == "line":
            self._sel, self._sel_pt = geom.gid(obj), None
        else:
            self._sel = self._sel_pt = None
        if self.on_pick:
            self.on_pick(kind, obj)
        if self.on_select:
            self.on_select(self.sel_objs())
        self.invalidate()

    # ── 通用多选（v3.18）──────────────────────────────
    def sel_objs(self):
        """当前选中的要素 [(kind, obj)]，按数据顺序（点→线→面）。"""
        want = set(self.sel_oids or [])
        if not want:
            return []
        out = [("point", p) for p in self.points if _oid_of(p) in want]
        out += [("line", ln) for ln in self.lines if _oid_of(ln) in want]
        out += [("area", a) for a in self.areas if _oid_of(a) in want]
        return out

    def set_sel_oids(self, oids, notify=True):
        self.sel_oids = [o for o in (oids or []) if o]
        self._sel = self._sel_pt = None
        if notify and self.on_select:
            self.on_select(self.sel_objs())
        self.invalidate()

    def clear_sel(self):
        self.set_sel_oids([])

    def _hover(self, e):
        if self._drag or not self.on_status:
            return
        self._hover_xy = (e.x, e.y)
        if self.mode == "2d":
            w = self.canvas.winfo_width() / 2
            h = self.canvas.winfo_height() / 2
            ux = (e.x - w - self.pan_x) / self.scale
            uy = (h + self.pan_y - e.y) / self.scale   # 与 to_world 同口径（y 翻转）
            ca, sa = math.cos(self.yaw), math.sin(self.yaw)
            e_ = self.cx + ux * ca + uy * sa
            n_ = self.cy - ux * sa + uy * ca
            self.on_status(f"东 {e_:.3f}  北 {n_:.3f}")
        else:
            self.on_status(f"屏幕 ({e.x}, {e.y})")

    def _leave(self, _e=None):
        self._hover_xy = None

    def _cancel_box(self, _e=None):
        """Esc：量距模式下先取消起点、再退出量距；拉框同理取消/退出。"""
        if self.measure_mode:
            if self.measure_pts:
                self.measure_pts = []
                self.invalidate()
                if self.on_status:
                    self.on_status("已取消量距起点（再按 Esc 退出量距模式）")
                return
            self.set_measure_mode(False)
            return
        if self._box_id:
            self.canvas.delete(self._box_id)
            self._box_id = None
        was = (self._box_start is not None or self.box_mode
               or self.sel_box_mode)
        self._box_start = None
        if self.box_mode:
            self.set_box_mode(False, quiet=True)
        elif self.sel_box_mode:
            self.set_sel_box_mode(False, quiet=True)
        else:
            self.canvas.config(cursor="")
        if was and self.on_status:
            self.on_status("已退出拉框，可正常平移/旋转")

    def set_sel_box_mode(self, on, quiet=False):
        """开/关「框选要素」（点/线/面）。与「框选纵断面」互斥。"""
        self.sel_box_mode = bool(on)
        if self.sel_box_mode and self.box_mode:
            self.box_mode = False
        self._box_start = None
        if self._box_id:
            self.canvas.delete(self._box_id)
            self._box_id = None
        self.canvas.config(
            cursor="crosshair" if (self.sel_box_mode or self.box_mode) else "")
        if not quiet and self.on_status:
            self.on_status("框选要素：在 2D 平面按住左键拖矩形（点/线/面全选）· Esc 退出"
                           if self.sel_box_mode else "已退出框选要素")

    def set_box_mode(self, on, quiet=False):
        """开/关拉框选线；关闭时恢复光标与平移。"""
        self.box_mode = bool(on)
        if self.box_mode and self.sel_box_mode:
            self.sel_box_mode = False
        self._box_start = None
        if self._box_id:
            self.canvas.delete(self._box_id)
            self._box_id = None
        self.canvas.config(cursor="crosshair" if self.box_mode else "")
        if self.on_box_mode:
            self.on_box_mode(self.box_mode)
        if not quiet and self.on_status:
            self.on_status("拉框选线已开启：按住左键拖出矩形（Esc 退出）"
                           if self.box_mode else "已退出拉框选线")
        return self.box_mode

    def set_measure_mode(self, on, quiet=False):
        """开/关量距模式（仅 2D 平面有效）；退出后已量线段保留。"""
        self.measure_mode = bool(on)
        self.measure_pts = []
        self.canvas.config(cursor="crosshair" if self.measure_mode else "")
        if not quiet and self.on_status:
            self.on_status("量距模式：在平面图上依次点起点、终点（Esc 退出）"
                           if self.measure_mode else "已退出量距模式（已量线段保留）")
        return self.measure_mode

    def clear_measure(self):
        """清空全部量距线段。"""
        self.measure_segs = []
        self.measure_pts = []
        self.invalidate()
        if self.on_status:
            self.on_status("已清除全部量距线段")

    def _draw_measure(self):
        """量距线段与标注（世界坐标，随缩放平移联动）。"""
        if not self.measure_segs and not self.measure_pts:
            return
        cv = self.canvas
        world = []
        for a, b in self.measure_segs:
            world += [a, b]
        pend = list(self.measure_pts)
        xyz = [(p[0], p[1], self.cz) for p in world + pend]
        proj = self._proj(xyz)
        n = len(self.measure_segs)
        for i in range(n):
            pa, pb = proj[2 * i], proj[2 * i + 1]
            L = math.dist(self.measure_segs[i][0], self.measure_segs[i][1])
            cv.create_line(pa[0], pa[1], pb[0], pb[1], fill="#c0392b", width=2,
                           dash=(6, 3))
            for p in (pa, pb):
                cv.create_oval(p[0] - 3, p[1] - 3, p[0] + 3, p[1] + 3,
                               outline="#c0392b", width=2)
            mx, my = (pa[0] + pb[0]) / 2, (pa[1] + pb[1]) / 2
            cv.create_rectangle(mx - 27, my - 10, mx + 27, my + 10,
                                fill="#ffffff", outline="#c0392b")
            cv.create_text(mx, my, text=f"{L:.2f} m", fill="#c0392b",
                           font=("Microsoft YaHei UI", max(8, self.font_size)))
        for j, _p in enumerate(pend):
            q = proj[2 * n + j]
            r = 6
            cv.create_line(q[0] - r, q[1], q[0] + r, q[1], fill="#c0392b", width=2)
            cv.create_line(q[0], q[1] - r, q[0], q[1] + r, fill="#c0392b", width=2)
            cv.create_oval(q[0] - r, q[1] - r, q[0] + r, q[1] + r,
                           outline="#c0392b", width=2)

    # ══════════════════ 屏幕 ↔ 世界（2D） ══════════════════
    def to_world(self, sx, sy):
        w = self.canvas.winfo_width() / 2
        h = self.canvas.winfo_height() / 2
        ux = (sx - w - self.pan_x) / self.scale
        # 屏幕y向下为正、世界北向向上为正：v = (hh - sy)/s，与 _proj 的 hh - v*s 严格互逆。
        # 旧写法 (sy - hh)/s 差一个负号 → 量距点位竖直镜像错位、拉框选中的也是镜像区域。
        uy = (h + self.pan_y - sy) / self.scale
        ca, sa = math.cos(self.yaw), math.sin(self.yaw)
        return (self.cx + ux * ca + uy * sa, self.cy - ux * sa + uy * ca)

    def visible_lines(self):
        """当前类别过滤下可见的管线段。"""
        if self.visible_types is None:
            return list(self.lines)
        return [ln for ln in self.lines if geom.ptype(ln) in self.visible_types]

    def lines_in_box(self, x0, y0, x1, y1):
        """2D 拉框 → 命中管线段（顶点在框内，或有线段穿过框边）。"""
        a = self.to_world(min(x0, x1), min(y0, y1))
        b = self.to_world(max(x0, x1), max(y0, y1))
        e0, e1 = min(a[0], b[0]), max(a[0], b[0])
        n0, n1 = min(a[1], b[1]), max(a[1], b[1])

        def inside(p):
            return e0 <= p[0] <= e1 and n0 <= p[1] <= n1

        corners = [(e0, n0), (e1, n0), (e1, n1), (e0, n1)]
        out = []
        for ln in self.visible_lines():
            g = geom.geom_of(ln)
            if any(inside(p) for p in g):
                out.append(ln)
                continue
            hit = False
            for k in range(len(g) - 1):
                for m in range(4):
                    if _cross_seg(g[k], g[k + 1], corners[m], corners[(m + 1) % 4]):
                        hit = True
                        break
                if hit:
                    break
            if hit:
                out.append(ln)
        return out

    def items_in_box(self, x0, y0, x1, y1):
        """2D 拉框 → 框内或穿框的点、线、面（v3.18 通用框选）。

        与 lines_in_box 的差别：那个只服务「框选纵断面」，这里三类都收，
        且不吃「按类别显示」以外的过滤（关掉的类别不该被框进来）。
        """
        a = self.to_world(min(x0, x1), min(y0, y1))
        b = self.to_world(max(x0, x1), max(y0, y1))
        e0, e1 = min(a[0], b[0]), max(a[0], b[0])
        n0, n1 = min(a[1], b[1]), max(a[1], b[1])

        def inside(p):
            return e0 <= p[0] <= e1 and n0 <= p[1] <= n1

        corners = [(e0, n0), (e1, n0), (e1, n1), (e0, n1)]
        vt = self.visible_types

        def ok(o):
            t = geom.ptype(o)
            return vt is None or not t or t in vt

        out = []
        for p in self.points:
            if ok(p) and inside((p["_east"], p["_north"])):
                out.append(("point", p))
        for ln in self.visible_lines():
            g = geom.geom_of(ln)
            if any(inside(q) for q in g):
                out.append(("line", ln))
                continue
            hit = False
            for k in range(len(g) - 1):
                for m in range(4):
                    if _cross_seg(g[k], g[k + 1], corners[m], corners[(m + 1) % 4]):
                        hit = True
                        break
                if hit:
                    break
            if hit:
                out.append(("line", ln))
        for ar in self._area_obj:
            ring = ar.get("_ring") or []
            if len(ring) < 3 or not ok(ar):
                continue
            ce = sum(p[0] for p in ring) / len(ring)
            cn = sum(p[1] for p in ring) / len(ring)
            hit = inside((ce, cn)) or any(inside(q) for q in ring)
            if not hit:
                for k in range(len(ring)):
                    for m in range(4):
                        if _cross_seg(ring[k], ring[(k + 1) % len(ring)],
                                      corners[m], corners[(m + 1) % 4]):
                            hit = True
                            break
                    if hit:
                        break
            if hit:
                out.append(("area", ar))
        return out

    def zoom_to_line(self, ln):
        g = geom.geom_of(ln)
        if not g:
            return
        self.cx = sum(p[0] for p in g) / len(g)
        self.cy = sum(p[1] for p in g) / len(g)
        self.pan_x = self.pan_y = 0.0
        self.invalidate()

    def zoom_to_point(self, p):
        self.cx, self.cy = p["_east"], p["_north"]
        self.pan_x = self.pan_y = 0.0
        self.invalidate()


class _Slots:
    """屏幕占位网格：O(1) 判断某位置是否已被别的标注占用，用于标注防重叠。

    缩到很小的时候如果一刀切不画文字，用户会觉得「一缩小字就没了」；
    这里改成抽稀而不是丢弃——保证画面上始终有可读的标注。
    """
    __slots__ = ("gap", "cells")

    def __init__(self, gap):
        self.gap = max(8, int(gap))
        self.cells = set()

    def take(self, x, y):
        g = self.gap
        cx, cy = int(x // g), int(y // g)
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                if (cx + dx, cy + dy) in self.cells:
                    return False
        self.cells.add((cx, cy))
        return True


def _oid_of(obj):
    """要素唯一键：优先编辑层给的 _oid，退回 GID（纯看图时没有 _oid）。"""
    try:
        return str(obj.get("_oid") or geom.gid(obj) or "")
    except AttributeError:
        return ""


def _mix(col, other, k):
    """颜色混合：col 占 (1-k)、other 占 k。k=0.6 即向白色提亮 60%。"""
    try:
        a = col.lstrip("#")
        b = other.lstrip("#")
        out = []
        for i in (0, 2, 4):
            ca = int(a[i:i + 2], 16)
            cb = int(b[i:i + 2], 16)
            out.append(int(round(ca * (1 - k) + cb * k)))
        return "#%02x%02x%02x" % tuple(out)
    except (ValueError, IndexError):
        return col


def _cross_seg(p, q, r, s):
    """线段 pq 与 rs 是否相交（含端点）。框选两类公用。"""
    d = (q[0] - p[0]) * (s[1] - r[1]) - (q[1] - p[1]) * (s[0] - r[0])
    if abs(d) < 1e-12:
        return False
    t = ((r[0] - p[0]) * (s[1] - r[1]) - (r[1] - p[1]) * (s[0] - r[0])) / d
    u = ((r[0] - p[0]) * (q[1] - p[1]) - (r[1] - p[1]) * (q[0] - p[0])) / d
    return 0 <= t <= 1 and 0 <= u <= 1


def _seg_dist(p, a, b):
    px, py = p
    ax, ay = a[0], a[1]
    bx, by = b[0], b[1]
    vx, vy = bx - ax, by - ay
    L = vx * vx + vy * vy
    if L <= 1e-9:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * vx + (py - ay) * vy) / L))
    return math.hypot(px - (ax + t * vx), py - (ay + t * vy))


# 兼容旧名（selftest / 外部脚本仍可用 View3D）
View3D = CanvasView
