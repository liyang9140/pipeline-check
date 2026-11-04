# -*- coding: utf-8 -*-
"""纵断面窗口：整条管线 / 单段 / 拉框多选，支持交叉管线、支管剖面与矢量导出。

口径（v3.3）
────────────
· 接头容差：同类别管段两端点平面距离 ≤ 容差（默认 10 m）即视为同一条管线，
  不再要求井号（GlobalID）完全一致——实际数据里管段常止于井壁而非井心；
· 走向优先：同一接头有多条可接续段时，取与当前走向最顺的一条作主线，
  其余记为「支管」，剖面里只画一个圆（管底 + 管径），不串进主线；
· 一条到底：拉框多选同一类别只出一条路径，中间断档用「断」标记跳接，
  断档不累加里程，横轴始终等于实际管长；
· 图元先建成列表，再分别渲染到 Canvas 与 SVG —— 导出的图与屏幕完全一致。
"""
import math
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

from . import geom

BG = "#ffffff"
GRID = "#e6ebf2"
AXIS = "#8a97a8"
GROUND_C = "#1e8449"
BOTTOM_C = "#c0392b"
TOP_C = "#e59866"
FILL = "#eef3fa"
WELL_C = "#9aa7b8"
CROSS_ALPHA = "#7f8c8d"
BREAK_C = "#b0bac7"
BRANCH_C = "#2c3e50"

CROSS_MODES = (("全部显示", "all"), ("仅同类", "same"),
               ("仅不同类", "diff"), ("不显示", "none"))


def _nice_step(span, target=8):
    """取一个「好看」的刻度间隔（1/2/5 × 10^n）。"""
    if span <= 0:
        return 1.0
    raw = span / max(target, 1)
    e = 10 ** math.floor(math.log10(raw))
    for m in (1, 2, 2.5, 5, 10):
        if raw <= m * e:
            return m * e
    return 10 * e


def _tw(txt, fs):
    """估文字像素宽：字号是磅值，96 DPI 下 1 pt ≈ 1.33 px，中文约 1 em。"""
    px = fs * 1.34
    w = 0.0
    for ch in str(txt):
        w += px * (1.0 if ord(ch) > 0x2E80 else 0.56)
    return w


class ProfileWin(tk.Toplevel):
    def __init__(self, master, tracks, sel_lines, pmap, font_size=9,
                 others=None, title_hint=None, vexag=1.0, cross_mode="all",
                 gaps=None, tol=geom.JUNC_TOL):
        super().__init__(master)
        self.pmap = pmap or {}
        # tracks 可传 [(line, rev), ...]（单路径）或 [ {track,gaps,branches}, ...]
        self.paths = []
        for t in (tracks or []):
            if isinstance(t, dict):
                self.paths.append(t)
            elif t:
                self.paths.append({"track": list(t), "gaps": [0.0] * len(t),
                                   "branches": [], "note": ""})
        self.sel_lines = list(sel_lines or [])
        self.others = list(others or [])
        self.fs = max(4, int(font_size))
        self.vexag = float(vexag or 1.0)
        self.cross_mode = cross_mode or "all"
        self.title_hint = title_hint
        self.tol = tol
        self.cross_cache = {}
        self.zoom0, self.zoom1 = None, None     # 里程视图范围（None=全图）
        self._drag = None
        self._items = []
        self._legend = []
        self._ctx = None

        self.title(("纵断面 — " + title_hint) if title_hint else "纵断面")
        self.geometry("1120x580")
        self.minsize(760, 400)
        self._build_ui()
        self._after_id = self.after(60, self.redraw)
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.bind("<Escape>", lambda e: self._on_close())

    def _on_close(self):
        try:
            self.after_cancel(self._after_id)
        except Exception:                     # noqa: BLE001
            pass
        self.destroy()

    # ══════════════════ 界面 ══════════════════
    def _build_ui(self):
        bar = ttk.Frame(self)
        bar.pack(fill="x", padx=8, pady=(6, 2))

        ttk.Label(bar, text="路径").pack(side="left")
        self.var_track = tk.StringVar()
        self.cb_track = ttk.Combobox(bar, textvariable=self.var_track, width=36,
                                     state="readonly")
        self.cb_track.pack(side="left", padx=(4, 6))
        self.cb_track.bind("<<ComboboxSelected>>", lambda e: self._switch_track())

        ttk.Label(bar, text="字号").pack(side="left")
        self.var_fs = tk.StringVar(value=str(self.fs))
        sp = ttk.Spinbox(bar, from_=4, to=40, width=3, textvariable=self.var_fs,
                         command=self._apply_font)
        sp.pack(side="left", padx=2)
        sp.bind("<Return>", lambda e: self._apply_font())
        sp.bind("<FocusOut>", lambda e: self._apply_font())

        ttk.Label(bar, text="竖向夸张").pack(side="left", padx=(6, 0))
        self.var_vex = tk.StringVar(value=f"{self.vexag:g}")
        sp2 = ttk.Spinbox(bar, from_=0.2, to=8, increment=0.5, width=3,
                          textvariable=self.var_vex, command=self._apply_vex)
        sp2.pack(side="left", padx=2)
        sp2.bind("<Return>", lambda e: self._apply_vex())
        sp2.bind("<FocusOut>", lambda e: self._apply_vex())

        ttk.Label(bar, text="交叉管线").pack(side="left", padx=(6, 0))
        self.var_cross = tk.StringVar(value="全部显示")
        cb = ttk.Combobox(bar, textvariable=self.var_cross, width=9, state="readonly",
                          values=[m[0] for m in CROSS_MODES])
        cb.pack(side="left", padx=2)
        cb.bind("<<ComboboxSelected>>", lambda e: self._apply_cross())

        ttk.Button(bar, text="退出 (Esc)", command=self._on_close).pack(side="right", padx=2)
        ttk.Button(bar, text="导出 CSV", command=self.export_csv).pack(side="right", padx=2)
        ttk.Button(bar, text="导出图片", command=self.export_svg).pack(side="right", padx=2)

        self.cv = tk.Canvas(self, bg=BG, highlightthickness=0)
        self.cv.pack(fill="both", expand=True, padx=8, pady=(2, 2))
        self.cv.bind("<Configure>", lambda e: self.redraw())
        self.cv.bind("<MouseWheel>", self._wheel)
        self.cv.bind("<ButtonPress-1>", self._press)
        self.cv.bind("<B1-Motion>", self._motion)
        self.cv.bind("<ButtonRelease-1>", self._release)
        self.cv.bind("<Double-Button-1>", lambda e: self._reset_zoom())
        self.cv.bind("<Motion>", self._on_hover)
        self.cv.bind("<Leave>", lambda e: self._set_readout(""))

        # 底部：图例 + 读数
        foot = ttk.Frame(self)
        foot.pack(fill="x", padx=8, pady=(0, 6))
        self.leg = tk.Canvas(foot, height=24, bg=BG, highlightthickness=0)
        self.leg.pack(side="left", fill="x", expand=True)
        self.var_read = tk.StringVar(value="滚轮缩放里程 · 左键拖动平移 · 双击全图")
        ttk.Label(foot, textvariable=self.var_read, style="Hint.TLabel").pack(side="right")

        self._fill_track_list()

    def _fill_track_list(self):
        names = []
        for k, p in enumerate(self.paths):
            tr = p["track"]
            if not tr:
                names.append(f"路径{k + 1} · 空")
                continue
            L = sum(geom.line_len(x) for x, _r in tr)
            t = geom.ptype(tr[0][0]) if tr else "?"
            ds = sorted({geom.dia(x) for x, _r in tr if geom.dia(x)})
            dr = "" if not ds else (f" Φ{ds[0]:g}" if len(ds) == 1
                                    else f" Φ{ds[0]:g}~Φ{ds[-1]:g}")
            nb = len(p.get("branches") or [])
            ng = sum(1 for g in (p.get("gaps") or []) if g > 0.05)
            extra = (f" · 断档{ng}" if ng else "") + (f" · 支管{nb}" if nb else "")
            names.append(f"路径{k + 1} · {geom.TYPE_NAME.get(t, t)}{dr} · "
                         f"{len(tr)} 段 · {L:.1f} m{extra}")
        self.cb_track["values"] = names
        if names:
            self.cb_track.current(0)
        self._legend_names = names

    def _switch_track(self):
        self.zoom0 = self.zoom1 = None
        self.redraw()

    def _apply_font(self):
        try:
            self.fs = max(4, min(40, int(float(self.var_fs.get()))))
        except (tk.TclError, ValueError):
            self.fs = 9
        self.var_fs.set(str(self.fs))
        self.redraw()

    def _apply_vex(self):
        try:
            self.vexag = max(0.2, min(8.0, float(self.var_vex.get())))
        except (tk.TclError, ValueError):
            self.vexag = 1.0
        self.var_vex.set(f"{self.vexag:g}")
        self.redraw()

    def _apply_cross(self):
        lab = self.var_cross.get()
        self.cross_mode = dict(CROSS_MODES).get(lab, lab)
        self.cross_cache.clear()
        self.redraw()

    # ══════════════════ 数据 ══════════════════
    def cur_path(self):
        if not self.paths:
            return {"track": [], "gaps": [], "branches": []}
        try:
            i = self.cb_track.current()
        except tk.TclError:
            i = 0
        return self.paths[max(0, min(i, len(self.paths) - 1))]

    def cur_track(self):
        return self.cur_path()["track"]

    def crossings(self, path):
        key = id(path)
        if key in self.cross_cache:
            return self.cross_cache[key]
        if not self.others or self.cross_mode == "none":
            self.cross_cache[key] = []
            return []
        skip = {id(b["line"]) for b in (path.get("branches") or []) if b.get("line")}
        try:
            hits = geom.crossings_on_track(path["track"], self.pmap, self.others,
                                           gaps=path.get("gaps"), skip=skip)
        except Exception:                     # noqa: BLE001
            hits = []
        if self.cross_mode == "same":
            hits = [h for h in hits if h["same"]]
        elif self.cross_mode == "diff":
            hits = [h for h in hits if not h["same"]]
        self.cross_cache[key] = hits
        return hits

    # ══════════════════ 排版 ══════════════════
    def _legend_items(self, cross, branches):
        """→ [(kind, label, color, dash)]，kind: line/fill/circle/bar"""
        out = [("line", "地面线", GROUND_C, None),
               ("line", "管底线", BOTTOM_C, None),
               ("line", "管顶线", TOP_C, (4, 3)),
               ("fill", "埋深填充", FILL, None),
               ("line", "井位", WELL_C, (3, 3))]
        if branches:
            out.append(("circle", "支管（管底/管径）", BRANCH_C, None))
        if cross:
            if any(not h.get("at_node") for h in cross):
                out.append(("bar", "穿越管线", CROSS_ALPHA, None))
            if any(h.get("at_node") for h in cross):
                out.append(("line", "井内接入", CROSS_ALPHA, (2, 2)))
            seen = []
            for h in cross:
                if h["type"] not in seen:
                    seen.append(h["type"])
            for t in seen:
                out.append(("bar", geom.TYPE_NAME.get(t, t),
                            geom.TYPE_COLOR.get(t, CROSS_ALPHA), None))
        return out

    def _legend_width(self, entries):
        w = 30 + max((_tw(lab, max(6, self.fs - 2)) for _k, lab, _c, _d in entries),
                     default=40)
        return w

    def _layout(self, W, H):
        path = self.cur_path()
        track = path["track"]
        d = geom.track_profile(track, self.pmap, path.get("gaps"))
        if not d["d"]:
            return None
        cross = self.crossings(path)
        brs = geom.branch_points(track, self.pmap, path.get("branches"),
                                 path.get("gaps"))
        legend = self._legend_items(cross, brs)
        lw = self._legend_width(legend)
        mr = max(126, min(int(W * 0.32), lw + 22))
        ml, mt, mb = 78, 88, 62

        total = d["d"][-1] or 1.0
        d0, d1 = (0.0, total) if self.zoom0 is None else (self.zoom0, self.zoom1)
        d1 = max(d1, d0 + 1e-6)

        vals = [v for v in d["b"] if v is not None] + [v for v in d["g"] if v is not None]
        if not vals:
            return {"err": "所选管线缺少端点地面高程，无法绘制纵断面", "d": d}
        cvals = [h["zb"] for h in cross if h["zb"] is not None]
        cvals += [b["zb"] for b in brs if b["zb"] is not None]
        if cvals:
            ext = (max(vals) - min(vals)) or 1.0
            lo, hi = min(min(vals), min(cvals)), max(max(vals), max(cvals))
            if hi - lo <= ext * 3:
                vals = vals + cvals
        vlo, vhi = min(vals), max(vals)
        pad = max(0.4, (vhi - vlo) * 0.12)
        vlo, vhi = vlo - pad, vhi + pad
        vmid = (vlo + vhi) / 2
        span_draw = max((vhi - vlo) / max(self.vexag, 1e-6), 1e-6)

        def X(x):
            return ml + (x - d0) / (d1 - d0) * (W - ml - mr)

        def Y(v):
            return (mt + H - mb) / 2 - (v - vmid) / span_draw * (H - mt - mb)

        return {"d": d, "total": total, "d0": d0, "d1": d1, "vlo": vlo, "vhi": vhi,
                "X": X, "Y": Y, "ml": ml, "mr": mr, "mt": mt, "mb": mb,
                "W": W, "H": H, "cross": cross, "path": path, "brs": brs,
                "legend": legend, "lw": lw}

    # ══════════════════ 图元构建 ══════════════════
    def build_items(self):
        """→ (图元列表, 排版上下文)。图元 = (kind, args, opts)。"""
        W = max(self.cv.winfo_width(), 420)
        H = max(self.cv.winfo_height(), 280)
        ctx = self._layout(W, H)
        items = []
        if ctx is None:
            return items, None
        if ctx.get("err"):
            items.append(("text", (W / 2, H / 2), {"text": ctx["err"], "fill": "#999",
                                                   "font": 13, "anchor": "center"}))
            return items, ctx

        d = ctx["d"]
        X, Y = ctx["X"], ctx["Y"]
        ml, mr, mt, mb = ctx["ml"], ctx["mr"], ctx["mt"], ctx["mb"]
        fs = self.fs
        H_ = ctx["H"]
        brk = d.get("brk") or [False] * len(d["d"])

        def runs_of(key):
            """把采样点按「断档」切成若干连续段，返回 [[i, ...], ...]。"""
            segs, cur = [], []
            for i in range(len(d["d"])):
                if i and brk[i] and cur:
                    segs.append(cur)
                    cur = []
                if d[key][i] is not None:
                    cur.append(i)
                elif cur:
                    segs.append(cur)
                    cur = []
            if cur:
                segs.append(cur)
            return segs

        # ── 断档提示带（最底层）──
        for dm, jd, _si in (d.get("gapd") or []):
            x = X(dm)
            if ml - 4 <= x <= W - mr + 4:
                items.append(("line", (x, mt, x, H_ - mb),
                              {"fill": "#f5f7fa", "width": 7}))
                items.append(("line", (x, mt, x, H_ - mb),
                              {"fill": BREAK_C, "width": 1, "dash": (4, 4)}))

        # ── 网格与刻度（刻度文字最后画，先画会被填充盖住）──
        axis_items = []
        vs = _nice_step(ctx["vhi"] - ctx["vlo"], 5)
        v = math.ceil(ctx["vlo"] / vs) * vs
        while v <= ctx["vhi"] + 1e-9:
            y = Y(v)
            if mt - 2 <= y <= H_ - mb + 2:
                items.append(("line", (ml, y, W - mr, y), {"fill": GRID, "width": 1}))
                axis_items.append(("text", (ml - 6, y), {"text": f"{v:.2f}", "fill": AXIS,
                                                         "font": max(6, fs - 2),
                                                         "anchor": "e"}))
            v += vs
        ds = _nice_step(ctx["d1"] - ctx["d0"], 8)
        dec = 0 if ds >= 1 else (1 if ds >= 0.1 else 2)
        xv = math.ceil(ctx["d0"] / ds) * ds
        while xv <= ctx["d1"] + 1e-9:
            x = X(xv)
            items.append(("line", (x, mt, x, H_ - mb), {"fill": "#f1f4f9", "width": 1}))
            axis_items.append(("text", (x, H_ - mb + 8), {"text": f"{xv:.{dec}f}",
                                                          "fill": AXIS,
                                                          "font": max(6, fs - 2),
                                                          "anchor": "n"}))
            xv += ds
        items.append(("line", (ml, H_ - mb, W - mr, H_ - mb), {"fill": AXIS, "width": 1}))
        items.append(("line", (ml, mt, ml, H_ - mb), {"fill": AXIS, "width": 1}))
        axis_items.append(("text", ((ml + W - mr) / 2, H_ - 18),
                           {"text": "里程 (m)", "fill": "#555", "font": fs,
                            "anchor": "center"}))
        axis_items.append(("text", (16, (mt + H_ - mb) / 2),
                           {"text": "标高 (m)", "fill": "#555", "font": fs,
                            "anchor": "center", "angle": 90}))

        # ── 埋深填充（逐段闭合，断档处不连）──
        for gi in runs_of("g"):
            bi = [i for i in runs_of("b") if i and i[0] <= gi[-1] and i[-1] >= gi[0]]
            if not bi:
                continue
            # 只取与地面段重叠的那个底段
            seg = max(bi, key=len)
            lo, hi = max(gi[0], seg[0]), min(gi[-1], seg[-1])
            ii = [i for i in gi if lo <= i <= hi]
            jj = [i for i in seg if lo <= i <= hi]
            if len(ii) < 2 or len(jj) < 2:
                continue
            poly = []
            for i in ii:
                poly += [X(d["d"][i]), Y(d["g"][i])]
            for i in reversed(jj):
                poly += [X(d["d"][i]), Y(d["b"][i])]
            items.append(("polygon", tuple(poly), {"fill": FILL, "outline": ""}))

        # ── 井位竖线（地面 → 管底）──
        for i in range(len(d["d"])):
            if not d["node"][i]:
                continue
            g, b = d["g"][i], d["b"][i]
            if g is None or b is None:
                continue
            x = X(d["d"][i])
            if not (ml - 2 <= x <= W - mr + 2):
                continue
            items.append(("line", (x, Y(g), x, Y(b)), {"fill": WELL_C, "width": 1,
                                                       "dash": (3, 3)}))

        # ── 交叉管线（竖条）──
        xprev = -1e9
        for h in ctx["cross"]:
            if h["zb"] is None:
                continue
            x = X(h["d"])
            if not (ml - 2 <= x <= W - mr + 2):
                continue
            col = geom.TYPE_COLOR.get(h["type"], CROSS_ALPHA)
            y0, y1 = Y(h["zb"]), Y(h["zt"] if h["zt"] is not None else h["zb"])
            y0 = max(mt, min(H_ - mb, y0))
            y1 = max(mt, min(H_ - mb, y1))
            if abs(y1 - y0) < 3:
                y1 = y0 + 3
            if x - xprev < 4:            # 同一口井多条接入，避免叠成一团
                continue
            xprev = x
            if h.get("at_node"):
                items.append(("line", (x, y0, x, y1),
                              {"fill": col, "width": 1, "dash": (2, 2)}))
            else:
                items.append(("line", (x, y0 - 1, x, y1 + 1), {"fill": "#ffffff",
                                                               "width": 6}))
                items.append(("line", (x, y0, x, y1), {"fill": col, "width": 4}))

        # ── 支管（圆：管底 + 管径竖条 + 标注）──
        # 圆点多时按 60 px 抽稀标注，避免糊成一片；圆本身全部保留。
        blabels = 0
        blastx = -1e9
        for b in ctx["brs"]:
            x = X(b["d"])
            if not (ml - 2 <= x <= W - mr + 2):
                continue
            col = geom.TYPE_COLOR.get(b["type"], BRANCH_C)
            yb, yt = Y(b["zb"]), Y(b["zt"])
            items.append(("line", (x, min(yb, yt), x, max(yb, yt) + 1),
                          {"fill": col, "width": 1}))
            items.append(("oval", (x - 3.5, yb - 3.5, x + 3.5, yb + 3.5),
                          {"fill": BG, "outline": col, "width": 1}))
            if self.fs >= 6 and blabels < 24 and x - blastx >= 62:
                items.append(("text", (x + 5, yb + 4),
                              {"text": f"支{geom.TYPE_NAME.get(b['type'], b['type'])}"
                                       f"Φ{b['dia']:g}",
                               "fill": col, "font": max(5, fs - 3), "anchor": "nw"}))
                blastx = x
                blabels += 1

        # ── 地面线 / 管顶线 / 管底线（断档处分段）──
        def polylines(key):
            for seg in runs_of(key):
                if len(seg) < 2:
                    continue
                flat = []
                for i in seg:
                    flat += [X(d["d"][i]), Y(d[key][i])]
                yield tuple(flat)

        for flat in polylines("g"):
            items.append(("line", flat, {"fill": GROUND_C, "width": 2}))
        for flat in polylines("t"):
            items.append(("line", flat, {"fill": TOP_C, "width": 1, "dash": (4, 3)}))
        for flat in polylines("b"):
            items.append(("line", flat, {"fill": BOTTOM_C, "width": 3}))

        # ── 轴刻度 ──
        items.extend(axis_items)

        # ── 断档标注（底部，标在里程轴上方，抽稀）──
        blast = -1e9
        for dm, jd, _si in (d.get("gapd") or []):
            x = X(dm)
            if not (ml + 4 <= x <= W - mr - 4):
                continue
            if x - blast < max(38, fs * 4.2):
                continue
            blast = x
            items.append(("text", (x, H_ - mb - 4),
                          {"text": f"断{jd:.0f}m" if jd >= 1 else "断",
                           "fill": "#8a97a8", "font": max(5, fs - 3), "anchor": "s"}))

        # ── 井号 / 点号（顶部斜排，按文字宽度抽稀）──
        lastx = -1e9
        for i in range(len(d["d"])):
            if not d["node"][i]:
                continue
            x = X(d["d"][i])
            nm = d["name"][i]
            if not nm or x < ml + 6 or x > W - mr - 6:
                continue
            need = max(26, _tw(nm, max(6, fs - 1)) * 0.72 + 6)
            if x - lastx < need:
                continue
            lastx = x
            items.append(("line", (x, mt - 4, x, mt), {"fill": GROUND_C, "width": 1}))
            items.append(("text", (x, mt - 6), {"text": nm, "fill": "#2c3e50",
                                                "font": max(6, fs - 2),
                                                "anchor": "s", "angle": 45}))

        # ── 管底标高（沿管底线，抽稀）──
        lastx = -1e9
        for i in range(len(d["d"])):
            b = d["b"][i]
            if b is None:
                continue
            x = X(d["d"][i])
            if x - lastx < max(46, fs * 5.2):
                continue
            lastx = x
            items.append(("text", (x, Y(b) + 9), {"text": f"{b:.2f}", "fill": BOTTOM_C,
                                                  "font": max(6, fs - 2), "anchor": "n"}))

        # ── 跌水标注（同一井内管底突变，倒虹/跌水井）──
        ndrop = 0
        for i in range(1, len(d["d"])):
            b0, b1 = d["b"][i - 1], d["b"][i]
            if b0 is None or b1 is None:
                continue
            dz = b1 - b0
            if abs(dz) < 1.2:
                continue
            ndrop += 1
            x = X(d["d"][i])
            if not (ml + 8 <= x <= W - mr - 8):
                continue
            items.append(("text", (x + 4, (Y(b0) + Y(b1)) / 2),
                          {"text": f"跌{abs(dz):.2f}m", "fill": "#a04000",
                           "font": max(5, fs - 3), "anchor": "w"}))

        # ── 逐段坡度 ──
        # FlowDirect=1 的段，若沿实际流向管底反而抬升 → 逆坡，标红并加箭头。
        slastx = -1e9
        for item in d["len_seg"]:
            sd0, L, ln_s, bf, bl, rev = item
            if bf is None or bl is None or L < 2:
                continue
            if X(sd0 + L) - X(sd0) < max(46, fs * 5.0):   # 段太窄不标，免得糊成一片
                continue
            g = (bl - bf) / L * 100.0
            rising = (g > 0) if not rev else (g < 0)
            known = str(ln_s.get("FlowDirect") or "").strip() == "1"
            x = X(sd0 + L / 2)
            if not (ml <= x <= W - mr):
                continue
            if x - slastx < max(44, fs * 4.6):             # 再按屏幕间距抽稀
                continue
            slastx = x
            y = Y(max(bf, bl)) - 9
            if known and rising:
                txt, col = f"↑{abs(g):.2f}%逆", "#c0392b"
            else:
                txt = f"{abs(g):.2f}%"
                col = "#d35400" if abs(g) >= 5.0 else "#7f8c8d"
            items.append(("text", (x, y), {"text": txt, "fill": col,
                                          "font": max(5, fs - 3), "anchor": "s"}))

        # ── 标题 ──
        tr = ctx["path"]["track"]
        L = sum(geom.line_len(x) for x, _r in tr)
        t0 = geom.ptype(tr[0][0])
        bvals = [q for q in d["b"] if q is not None]
        brange = f"{min(bvals):.2f} ~ {max(bvals):.2f} m" if bvals else "缺高程"
        ng = sum(1 for _a, _b, _c in (d.get("gapd") or []))
        extra = []
        if ng:
            extra.append(f"断档 {ng} 处")
        if ctx["brs"]:
            extra.append(f"支管 {len(ctx['brs'])} 处")
        head = (f"{geom.TYPE_NAME.get(t0, t0)}管纵断面 · 全长 {L:.2f} m · "
                f"{len(tr)} 段 · 管底 {brange}"
                + ("　|　" + "　".join(extra) if extra else ""))
        items.append(("text", ((ml + W - mr) / 2, 20), {"text": head,
                                                        "fill": "#1f2d3d",
                                                        "font": fs + 1,
                                                        "anchor": "center"}))
        sub = (f"接头容差 {self.tol:g} m · 交叉 {len(ctx['cross'])} 处 · "
               f"竖向夸张 ×{self.vexag:g} · 双击复位")
        if ndrop:
            sub = f"跌水>{1.2:g}m {ndrop} 处 · " + sub
        items.append(("text", (W - 6, 40), {"text": sub, "fill": "#8a97a8",
                                            "font": max(6, fs - 2), "anchor": "e"}))

        # ── 图例面板（右上角留白区，白底 + 细框，最后画不被压盖）──
        rows = ctx["legend"]
        lh = max(15, self.fs + 6)
        pw = ctx["lw"] + 10
        ph = lh * len(rows) + 12
        lx = min(W - mr + 8, W - pw - 4)
        ly = mt + 2
        if ph > H_ - mt - mb:
            ly = max(mt + 2, H_ - mb - ph)
        items.append(("rect", (lx, ly, lx + pw, ly + ph),
                      {"fill": "#ffffff", "outline": "#dbe3ee", "width": 1}))
        yy = ly + 6 + lh / 2
        for kind, lab, col, dash in rows:
            if kind == "line":
                items.append(("line", (lx + 8, yy, lx + 22, yy),
                              {"fill": col, "width": 3 if col == BOTTOM_C else 2,
                               "dash": dash}))
            elif kind == "fill":
                items.append(("rect", (lx + 8, yy - 4, lx + 22, yy + 4),
                              {"fill": col, "outline": "#c9d6e6", "width": 1}))
            elif kind == "circle":
                items.append(("oval", (lx + 11, yy - 4, lx + 19, yy + 4),
                              {"fill": BG, "outline": col, "width": 2}))
            elif kind == "bar":
                items.append(("line", (lx + 14, yy - 4, lx + 14, yy + 4),
                              {"fill": col, "width": 4}))
            items.append(("text", (lx + 24, yy), {"text": lab, "fill": "#3b4a5a",
                                                  "font": max(6, fs - 2),
                                                  "anchor": "w"}))
            yy += lh

        self._legend = [e for e in rows if e[0] in ("line", "fill", "circle", "bar")]
        self._ctx = ctx
        return items, ctx

    # ══════════════════ 渲染 ══════════════════
    def redraw(self):
        try:
            if not self.winfo_exists():
                return
        except tk.TclError:
            return
        items, ctx = self.build_items()
        self._items = items
        self._ctx = ctx
        cv = self.cv
        cv.delete("all")
        for kind, args, opt in items:
            self._draw_item(cv, kind, args, opt)
        self._draw_legend()

    def _draw_item(self, cv, kind, args, opt):
        f = ("Microsoft YaHei UI", opt.get("font", 9))
        if kind == "line":
            kw = {"fill": opt.get("fill", "#000"), "width": opt.get("width", 1)}
            if opt.get("dash"):
                kw["dash"] = opt["dash"]
            if opt.get("capstyle"):
                kw["capstyle"] = opt["capstyle"]
            cv.create_line(*args, **kw)
        elif kind == "polygon":
            cv.create_polygon(*args, fill=opt.get("fill", ""),
                              outline=opt.get("outline", ""))
        elif kind == "rect":
            cv.create_rectangle(*args, fill=opt.get("fill", ""),
                                outline=opt.get("outline", ""),
                                width=opt.get("width", 1))
        elif kind == "oval":
            cv.create_oval(*args, fill=opt.get("fill", ""),
                           outline=opt.get("outline", ""),
                           width=opt.get("width", 1))
        elif kind == "text":
            kw = {"text": opt.get("text", ""), "fill": opt.get("fill", "#000"),
                  "font": f, "anchor": opt.get("anchor", "center")}
            if opt.get("angle"):
                kw["angle"] = opt["angle"]
            cv.create_text(*args, **kw)

    def _draw_legend(self):
        cv = self.leg
        cv.delete("all")
        x, fs = 4, max(7, self.fs - 2)
        for kind, lab, col, dash in getattr(self, "_legend", [])[:14]:
            if kind == "line":
                cv.create_line(x, 12, x + 16, 12, fill=col, width=3,
                               dash=dash or ())
            elif kind == "fill":
                cv.create_rectangle(x, 7, x + 16, 17, fill=col, outline="#c9d6e6")
            elif kind == "circle":
                cv.create_oval(x + 4, 8, x + 12, 16, fill=BG, outline=col, width=2)
            elif kind == "bar":
                cv.create_line(x + 8, 6, x + 8, 18, fill=col, width=4)
            cv.create_text(x + 20, 12, text=lab, anchor="w",
                           font=("Microsoft YaHei UI", fs), fill="#3b4a5a")
            x += 26 + _tw(lab, fs) + 12

    # ══════════════════ 交互 ══════════════════
    def _reset_zoom(self):
        self.zoom0 = self.zoom1 = None
        self.redraw()

    def _wheel(self, e):
        ctx = self._ctx
        if not ctx or ctx.get("err"):
            return
        d0, d1 = ctx["d0"], ctx["d1"]
        ml, mr, W = ctx["ml"], ctx["mr"], ctx["W"]
        frac = min(0.98, max(0.02, (e.x - ml) / max(W - ml - mr, 1)))
        cur = d0 + (d1 - d0) * frac
        k = 1 / 1.25 if e.delta > 0 else 1.25
        nd = max(1.0, (d1 - d0) * k)
        nd = min(nd, ctx["total"])
        a = cur - nd * frac
        b = a + nd
        if a < 0:
            a, b = 0.0, nd
        if b > ctx["total"]:
            a, b = ctx["total"] - nd, ctx["total"]
        self.zoom0, self.zoom1 = max(0.0, a), min(ctx["total"], b)
        self.redraw()

    def _press(self, e):
        if self.zoom0 is None:
            ctx = self._ctx
            if ctx and not ctx.get("err"):
                self.zoom0, self.zoom1 = 0.0, ctx["total"]
        self._drag = (e.x, self.zoom0, self.zoom1)

    def _motion(self, e):
        if not self._drag or self.zoom0 is None:
            return
        ctx = self._ctx
        if not ctx:
            return
        x0, z0, z1 = self._drag
        span = z1 - z0
        px = (ctx["W"] - ctx["ml"] - ctx["mr"]) or 1
        shift = (e.x - x0) / px * span
        a = max(0.0, z0 - shift)
        b = min(ctx["total"], a + span)
        a = max(0.0, b - span)
        self.zoom0, self.zoom1 = a, b
        self.redraw()

    def _release(self, _e):
        self._drag = None

    def _set_readout(self, txt):
        self.var_read.set(txt or "滚轮缩放里程 · 左键拖动平移 · 双击全图")

    def _on_hover(self, e):
        ctx = self._ctx
        d = ctx.get("d") if ctx else None
        if not d or not d["d"]:
            return
        if not (ctx["ml"] <= e.x <= ctx["W"] - ctx["mr"]):
            self._set_readout("")
            return
        dval = ctx["d0"] + (e.x - ctx["ml"]) / max(ctx["W"] - ctx["ml"] - ctx["mr"], 1) \
            * (ctx["d1"] - ctx["d0"])
        best, bi = 1e18, 0
        for i, x in enumerate(d["d"]):
            if abs(x - dval) < best:
                best, bi = abs(x - dval), i
        if best > (ctx["d1"] - ctx["d0"]) * 0.06:
            self._set_readout(f"里程 {dval:.2f} m")
            return
        g, b = d["g"][bi], d["b"][bi]
        txt = f"里程 {d['d'][bi]:.2f} m"
        if g is not None:
            txt += f" · 地面 {g:.3f}"
        if b is not None:
            txt += f" · 管底 {b:.3f}"
            if g is not None:
                txt += f" · 埋深 {g - b:.3f}"
        if d["name"][bi]:
            txt += f" · {d['name'][bi]}"
        self._set_readout(txt)

    # ══════════════════ 导出 ══════════════════
    def _default_name(self, ext):
        hint = (self.title_hint or "纵断面").replace("/", "_").replace("\\", "_")
        return f"{hint}{ext}"

    def export_svg(self):
        ctx = self._ctx
        if not ctx or ctx.get("err") or not self._items:
            messagebox.showinfo("提示", "当前没有可导出的纵断面内容")
            return
        path = filedialog.asksaveasfilename(
            title="导出纵断面 SVG", defaultextension=".svg",
            initialfile=self._default_name(".svg"),
            filetypes=[("SVG 矢量图", "*.svg"), ("所有文件", "*.*")])
        if not path:
            return
        W, H = ctx["W"], ctx["H"]
        esc = lambda s: (str(s).replace("&", "&amp;").replace("<", "&lt;")
                         .replace(">", "&gt;"))
        out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" '
               f'viewBox="0 0 {W} {H}">',
               f'<rect width="{W}" height="{H}" fill="#ffffff"/>',
               '<style>text{font-family:"Microsoft YaHei","SimHei",sans-serif;'
               'dominant-baseline:middle}</style>']
        for kind, args, opt in self._items:
            if kind in ("line", "polygon"):
                flat = list(args)
                pts = " ".join(f"{flat[i]:.1f},{flat[i + 1]:.1f}"
                               for i in range(0, len(flat) - 1, 2))
                if kind == "line":
                    dash = opt.get("dash")
                    da = f' stroke-dasharray="{dash[0]},{dash[1]}"' if dash else ""
                    out.append(f'<polyline points="{pts}" fill="none" '
                               f'stroke="{opt.get("fill", "#000")}" '
                               f'stroke-width="{opt.get("width", 1)}"{da} '
                               f'stroke-linejoin="round" stroke-linecap="round"/>')
                else:
                    out.append(f'<polygon points="{pts}" fill="{opt.get("fill", "none")}" '
                               f'stroke="{opt.get("outline") or "none"}"/>')
            elif kind in ("rect", "oval"):
                x0, y0, x1, y1 = args
                if kind == "rect":
                    out.append(f'<rect x="{x0:.1f}" y="{y0:.1f}" width="{x1 - x0:.1f}" '
                               f'height="{y1 - y0:.1f}" fill="{opt.get("fill") or "none"}" '
                               f'stroke="{opt.get("outline") or "none"}"/>')
                else:
                    out.append(f'<ellipse cx="{(x0 + x1) / 2:.1f}" cy="{(y0 + y1) / 2:.1f}" '
                               f'rx="{(x1 - x0) / 2:.1f}" ry="{(y1 - y0) / 2:.1f}" '
                               f'fill="{opt.get("fill") or "none"}" '
                               f'stroke="{opt.get("outline") or "none"}" '
                               f'stroke-width="{opt.get("width", 1)}"/>')
            elif kind == "text":
                x, y = args[0], args[1]
                anchor = {"e": "end", "w": "start", "center": "middle",
                          "n": "middle", "s": "middle", "nw": "start"}.get(
                              opt.get("anchor", "center"), "middle")
                dy = {"n": opt.get("font", 9) * 0.7, "s": -opt.get("font", 9) * 0.7,
                      "nw": opt.get("font", 9) * 0.7}.get(opt.get("anchor"), 0)
                tr = f' transform="rotate({-opt["angle"]} {x:.1f} {y:.1f})"' \
                    if opt.get("angle") else ""
                out.append(f'<text x="{x:.1f}" y="{y + dy:.1f}" fill="{opt.get("fill", "#000")}" '
                           f'font-size="{opt.get("font", 9)}" text-anchor="{anchor}"{tr}>'
                           f'{esc(opt.get("text", ""))}</text>')
        out.append("</svg>")
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write("\n".join(out))
            messagebox.showinfo("已导出", f"矢量图已保存：\n{path}\n\n"
                                          f"可直接用浏览器打开，或插入 Word（插入→图片）")
        except OSError as e:
            messagebox.showerror("导出失败", str(e))

    def export_csv(self):
        ctx = self._ctx
        if not ctx or ctx.get("err"):
            messagebox.showinfo("提示", "当前没有可导出的纵断面内容")
            return
        path = filedialog.asksaveasfilename(
            title="导出纵断面数据", defaultextension=".csv",
            initialfile=self._default_name(".csv"),
            filetypes=[("CSV", "*.csv"), ("所有文件", "*.*")])
        if not path:
            return
        d = ctx["d"]
        try:
            with open(path, "w", encoding="utf-8-sig", newline="") as f:
                f.write("里程(m),地面标高(m),管底标高(m),管顶标高(m),埋深(m),"
                        "是否井位,点号,断档\n")
                for i in range(len(d["d"])):
                    g, b, t = d["g"][i], d["b"][i], d["t"][i]
                    dep = (g - b) if (g is not None and b is not None) else None
                    f.write(f"{d['d'][i]:.3f},"
                            f"{'' if g is None else f'{g:.3f}'},"
                            f"{'' if b is None else f'{b:.3f}'},"
                            f"{'' if t is None else f'{t:.3f}'},"
                            f"{'' if dep is None else f'{dep:.3f}'},"
                            f"{'是' if d['node'][i] else ''},{d['name'][i]},"
                            f"{'断' if i and (d.get('brk') or [])[i] else ''}\n")
            messagebox.showinfo("已导出", f"纵断面数据已保存：\n{path}")
        except OSError as e:
            messagebox.showerror("导出失败", str(e))

    # ══════════════════ 自检辅助 ══════════════════
    def item_count(self):
        return len(self._items)
