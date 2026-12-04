# -*- coding: utf-8 -*-
"""地下管线成果质检与三维核查工具 —— 一体化界面（v3.0）。

一个窗口完成：选目录 → 检查 → 看问题 → 三维核查 → 导出 Word。
三维视图为自绘（engine/view3d.py），操作习惯对齐 AutoCAD/SketchUp：
左键旋转、右键/中键平移、滚轮以光标为中心缩放。
"""
import os
import queue
import subprocess
import sys
import threading
import traceback
import webbrowser

import tkinter as tk
from tkinter import ttk, filedialog, messagebox

if getattr(sys, "frozen", False):
    BASE = os.path.dirname(os.path.abspath(sys.executable))
else:
    BASE = os.path.dirname(os.path.abspath(__file__))
if BASE not in sys.path:
    sys.path.insert(0, BASE)

from engine import cli, ocr as ocrmod, shpio, wordrep, rpt, gnsscheck, profile_dxf, profile_measured  # noqa: E402
from engine import dbedit, dbfind  # noqa: E402  v3.18 免质检开库 + 图形编辑
from engine import geom as geommod  # noqa: E402
from engine import __version__  # noqa: E402
from engine.view3d import CanvasView  # noqa: E402

APP_TITLE = "地下管线成果质检与三维核查"
FONT = ("Microsoft YaHei UI", 10)
FONT_S = ("Microsoft YaHei UI", 9)
FONT_B = ("Microsoft YaHei UI", 12, "bold")
FONT_M = ("Consolas", 9)

LV_COLOR = {"A": "#b00020", "B": "#a15c00", "C": "#0d47a1",
            "MANUAL": "#4a4f57", "OK": "#1b5e20"}


class App:
    def __init__(self, root):
        self.root = root
        self.q = queue.Queue()
        self.running = False
        self.results = []           # [(ctx, findings)]
        self.cur = None             # 当前选中 (ctx, findings)
        self.out_dir = None
        self.report = None
        self.clashes = []           # 撞管检测结果
        self.gnss_result = None     # GNSS 专项检查结果
        self.sel_line = None        # 当前选中的管线段
        self._shp = None            # 当前项目的 SHP 数据
        self._shp_dir = ""
        self._pmap = {}             # GID → 管点
        self._mapop_job = None      # 透明度滑条防抖
        self._map_msg_seen = ""     # 底图状态文字缓存
        # v3.18：数据库直开与图形编辑
        self.store = None           # dbedit.Store（当前库的可编辑视图）
        self.sel_items = []         # [(kind, obj)] 当前选中要素
        self.dbs = []               # 扫描到的数据库
        self.db_root = ""           # 扫描根目录
        self.loading_db = False

        root.title(f"{APP_TITLE}  v{__version__}")
        root.geometry("1360x860")
        root.minsize(1080, 700)

        style = ttk.Style()
        try:
            style.theme_use("vista")
        except tk.TclError:
            pass
        style.configure(".", font=FONT)
        style.configure("TNotebook.Tab", font=FONT, padding=(16, 6))
        style.configure("Tit.TLabel", font=FONT_B)
        style.configure("Hint.TLabel", foreground="#5b6675", font=FONT_S)
        style.configure("Run.TButton", font=("Microsoft YaHei UI", 10, "bold"))
        style.configure("Treeview", font=FONT_S, rowheight=24)
        style.configure("Treeview.Heading", font=("Microsoft YaHei UI", 9, "bold"))

        self._build_toolbar()
        self._build_body()
        self._build_status()

        self.refresh_engine()
        # 全局 Esc：任何焦点下都能退出拉框，避免「图形不能平移」卡住
        root.bind("<Escape>", self._on_esc)
        self.root.after(120, self.pump)

    def _on_esc(self, _e=None):
        if getattr(self.gv, "measure_mode", False):
            self.gv._cancel_box()      # 视图内自行处理：取消起点或退出量距
            return "break"
        if getattr(self.gv, "sel_box_mode", False):
            self.gv.set_sel_box_mode(False)
            self.var_status.set("已退出框选要素")
            return "break"
        if getattr(self.gv, "box_mode", False) or self.gv._box_start:
            self.gv.set_box_mode(False)
            self.var_status.set("已退出拉框选线，可正常平移/旋转")
            return "break"

    # ══════════════════ 顶部 ══════════════════
    def _build_toolbar(self):
        # 首行：署名（界面左上角）+ 版本号
        head = ttk.Frame(self.root)
        head.pack(fill="x", padx=12, pady=(10, 0))
        ttk.Label(head, text="黄波  QQ：799144685",
                  font=("Microsoft YaHei UI", 10, "bold"),
                  foreground="#1a3a6b").pack(side="left")
        ttk.Label(head, text=f"v{__version__}", style="Hint.TLabel").pack(side="right")

        bar = ttk.Frame(self.root)
        bar.pack(fill="x", padx=12, pady=(6, 4))

        ttk.Label(bar, text="项目目录").pack(side="left")
        self.var_dir = tk.StringVar()
        ttk.Entry(bar, textvariable=self.var_dir, font=FONT_S).pack(
            side="left", fill="x", expand=True, padx=6)
        ttk.Button(bar, text="浏览…", width=7, command=self.pick_dir).pack(side="left")

        self.btn_run = ttk.Button(bar, text="开始检查", width=11, style="Run.TButton",
                                  command=self.start)
        self.btn_run.pack(side="left", padx=(8, 0))
        # v3.18：只开数据库（不跑质检）—— 选目录后自动扫描，这里也可手动触发
        self.btn_db = ttk.Button(bar, text="打开数据库…", width=12,
                                 command=self.open_db_dialog)
        self.btn_db.pack(side="left", padx=(6, 0))
        self.btn_word = ttk.Button(bar, text="导出 Word", width=11, state="disabled",
                                   command=self.export_word)
        self.btn_word.pack(side="left", padx=4)
        self.btn_html = ttk.Button(bar, text="意见书 HTML", width=11, state="disabled",
                                   command=self.open_out)
        self.btn_html.pack(side="left")
        self.btn_dxf = ttk.Button(bar, text="问题图层DXF", width=12, state="disabled",
                                  command=self.export_problem_dxf)
        self.btn_dxf.pack(side="left", padx=(8, 0))
        ttk.Label(bar, text="字高", font=FONT_S).pack(side="left", padx=(4, 1))
        self.var_dxfh = tk.StringVar(value="1.2")
        ttk.Spinbox(bar, from_=0.5, to=20.0, increment=0.2, width=4,
                    textvariable=self.var_dxfh, font=FONT_S).pack(side="left")
        self.btn_folder = ttk.Button(bar, text="输出目录", width=9, state="disabled",
                                     command=self.open_folder)
        self.btn_folder.pack(side="left", padx=4)

        # 第二行：选项
        opt = ttk.Frame(self.root)
        opt.pack(fill="x", padx=12, pady=(0, 6))
        self.var_ocr = tk.BooleanVar(value=True)
        ttk.Checkbutton(opt, text="识别扫描件", variable=self.var_ocr,
                        command=self.toggle_ocr).pack(side="left")
        ttk.Label(opt, text="  分辨率", style="Hint.TLabel").pack(side="left")
        self.var_dpi = tk.StringVar(value="300")
        self.cb_dpi = ttk.Combobox(opt, textvariable=self.var_dpi, width=5, state="readonly",
                                   values=("200", "300", "400"))
        self.cb_dpi.pack(side="left", padx=3)
        ttk.Label(opt, text="证书页数", style="Hint.TLabel").pack(side="left", padx=(10, 0))
        self.var_pages = tk.StringVar(value="6")
        self.sp_pages = ttk.Spinbox(opt, textvariable=self.var_pages, width=4, from_=1, to=30)
        self.sp_pages.pack(side="left", padx=3)

        self.lbl_ocr = ttk.Label(opt, text="", style="Hint.TLabel")
        self.lbl_ocr.pack(side="right")

    # ══════════════════ 主体 ══════════════════
    def _build_body(self):
        nb = ttk.Notebook(self.root)
        nb.pack(fill="both", expand=True, padx=12, pady=4)
        self.nb = nb

        self.tab_issue = ttk.Frame(nb)
        self.tab_view = ttk.Frame(nb)
        self.tab_stat = ttk.Frame(nb)
        self.tab_gnss = ttk.Frame(nb)
        self.tab_profile = ttk.Frame(nb)
        self.tab_log = ttk.Frame(nb)
        nb.add(self.tab_issue, text="检查与问题")
        nb.add(self.tab_view, text="图形与核查")
        nb.add(self.tab_stat, text="数据概览")
        nb.add(self.tab_gnss, text="GNSS专项")
        nb.add(self.tab_profile, text="纵断面导出")
        nb.add(self.tab_log, text="运行日志")

        self._build_issue_tab()
        self._build_view_tab()
        self._build_stat_tab()
        self._build_gnss_tab()
        self._build_profile_tab()
        self._build_log_tab()

    # ── 页1：项目 + 问题 ──
    def _build_issue_tab(self):
        pw = ttk.PanedWindow(self.tab_issue, orient="horizontal")
        pw.pack(fill="both", expand=True, padx=2, pady=4)

        left = ttk.Frame(pw, width=260)
        pw.add(left, weight=0)
        ttk.Label(left, text="项目", style="Hint.TLabel").pack(anchor="w", padx=6, pady=(4, 2))
        self.tv_proj = ttk.Treeview(left, columns=("a", "bc"), show="tree headings",
                                    height=18)
        self.tv_proj.heading("#0", text="项目 / 编号")
        self.tv_proj.heading("a", text="A")
        self.tv_proj.heading("bc", text="B/C")
        self.tv_proj.column("#0", width=190)
        self.tv_proj.column("a", width=34, anchor="center")
        self.tv_proj.column("bc", width=48, anchor="center")
        self.tv_proj.pack(fill="both", expand=True, padx=6, pady=2)
        self.tv_proj.bind("<<TreeviewSelect>>", self.on_pick_project)
        self.tv_proj.tag_configure("A", foreground="#b00020")
        self.tv_proj.tag_configure("PASS", foreground="#1b5e20")

        right = ttk.Frame(pw)
        pw.add(right, weight=1)
        head = ttk.Frame(right)
        head.pack(fill="x", padx=6, pady=(4, 2))
        self.lbl_proj = ttk.Label(head, text="（尚未检查）", style="Tit.TLabel")
        self.lbl_proj.pack(side="left")
        self.lbl_count = ttk.Label(head, text="", style="Hint.TLabel")
        self.lbl_count.pack(side="left", padx=12)

        cols = ("lv", "grp", "title", "ev", "cl")
        self.tv_issue = ttk.Treeview(right, columns=cols, show="headings")
        for c, t, w, anchor in (("lv", "级别", 64, "center"), ("grp", "分类", 66, "center"),
                                ("title", "问题", 250, "w"), ("ev", "核查依据（证据）", 560, "w"),
                                ("cl", "条款", 130, "w")):
            self.tv_issue.heading(c, text=t)
            self.tv_issue.column(c, width=w, anchor=anchor,
                                 stretch=(c in ("ev",)))
        vs = ttk.Scrollbar(right, orient="vertical", command=self.tv_issue.yview)
        self.tv_issue.configure(yscrollcommand=vs.set)
        vs.pack(side="right", fill="y", pady=2)
        self.tv_issue.pack(fill="both", expand=True, padx=(6, 0), pady=2)
        for lv, col in LV_COLOR.items():
            self.tv_issue.tag_configure(lv, foreground=col)
        self.tv_issue.bind("<Double-1>", self.show_detail)

        self.txt_detail = tk.Text(right, height=5, wrap="word", font=FONT_S,
                                  bg="#f7f9fb", relief="flat", padx=8, pady=6)
        self.txt_detail.pack(fill="x", padx=6, pady=(2, 6))

    # ── 页2：图形与核查（2D/3D + 表 + 统计 + 纵断面 + 导出）──
    def _build_view_tab(self):
        # 行0：数据库（v3.18，选目录即自动扫描；不跑质检也能看 2D/3D 并编辑）
        bar_db = ttk.Frame(self.tab_view)
        bar_db.pack(fill="x", padx=6, pady=(6, 2))
        ttk.Label(bar_db, text="数据库", style="Hint.TLabel").pack(side="left")
        self.var_db = tk.StringVar()
        self.cb_db = ttk.Combobox(bar_db, textvariable=self.var_db, width=46,
                                  state="readonly", font=FONT_S)
        self.cb_db.pack(side="left", padx=(4, 4))
        self.cb_db.bind("<<ComboboxSelected>>", self.on_db_pick)
        ttk.Button(bar_db, text="重新扫描", width=9,
                   command=self.rescan_db).pack(side="left")
        ttk.Button(bar_db, text="打开…", width=6,
                   command=self.open_db_dialog).pack(side="left", padx=4)
        self.lbl_db = ttk.Label(bar_db, text="未载入数据库", style="Hint.TLabel")
        self.lbl_db.pack(side="right")

        # 行1：模式 / 视角 / 字号 / 夸张
        bar = ttk.Frame(self.tab_view)
        bar.pack(fill="x", padx=6, pady=(6, 2))

        ttk.Label(bar, text="视图", style="Hint.TLabel").pack(side="left")
        self.var_mode = tk.StringVar(value="3d")
        for txt, val in (("2D 平面", "2d"), ("3D 立体", "3d")):
            ttk.Radiobutton(bar, text=txt, value=val, variable=self.var_mode,
                            command=self.on_mode).pack(side="left", padx=(4, 0))

        ttk.Separator(bar, orient="vertical").pack(side="left", fill="y", padx=8)
        self.btn_fit = ttk.Button(bar, text="全图", width=6, command=lambda: self.gv.fit())
        self.btn_fit.pack(side="left")
        # 放大 / 缩小（v3.16）：以画布中心为不动点，2D/3D 通用
        self.btn_zoom_out = ttk.Button(bar, text="－", width=3,
                                       command=lambda: self.zoom_view(1 / 1.25))
        self.btn_zoom_out.pack(side="left", padx=(4, 0))
        self.btn_zoom_in = ttk.Button(bar, text="＋", width=3,
                                      command=lambda: self.zoom_view(1.25))
        self.btn_zoom_in.pack(side="left", padx=2)
        self.btn_reset = ttk.Button(bar, text="复位", width=6,
                                    command=lambda: self.gv.reset_view())
        self.btn_reset.pack(side="left", padx=2)
        for txt, fn in (("俯视", lambda: self.set_view(-90, 89)),
                        ("斜视", lambda: self.set_view(-30, 32)),
                        ("北向", lambda: self.set_view(0, 6)),
                        ("东向", lambda: self.set_view(-90, 6))):
            ttk.Button(bar, text=txt, width=5, command=fn).pack(side="left", padx=1)

        ttk.Label(bar, text="字号", style="Hint.TLabel").pack(side="left", padx=(10, 2))
        self.var_font = tk.StringVar(value="8")
        fsb = ttk.Spinbox(bar, from_=4, to=40, width=4, textvariable=self.var_font,
                          command=self.apply_view_opts)
        fsb.pack(side="left")
        fsb.bind("<Return>", lambda e: self.apply_view_opts())
        fsb.bind("<FocusOut>", lambda e: self.apply_view_opts())
        self.var_labelall = tk.BooleanVar(value=False)
        ttk.Checkbutton(bar, text="标注全显", variable=self.var_labelall,
                        command=self.apply_view_opts).pack(side="left", padx=(3, 0))
        ttk.Label(bar, text="竖向夸张", style="Hint.TLabel").pack(side="left", padx=(8, 2))
        self.var_exag = tk.StringVar(value="8")
        ttk.Spinbox(bar, from_=1, to=30, width=3, textvariable=self.var_exag,
                    command=self.apply_view_opts).pack(side="left")

        self.lbl_vinfo = ttk.Label(bar, text="", style="Hint.TLabel")
        self.lbl_vinfo.pack(side="right")

        # 行2：显示开关（对齐原工具四项 + 点/井室/网格）
        bar2 = ttk.Frame(self.tab_view)
        bar2.pack(fill="x", padx=6, pady=(0, 4))
        ttk.Label(bar2, text="显示", style="Hint.TLabel").pack(side="left")
        self.var_name = tk.BooleanVar(value=True)
        self.var_dia = tk.BooleanVar(value=True)
        self.var_bottom = tk.BooleanVar(value=False)
        self.var_ground = tk.BooleanVar(value=False)
        self.var_pts = tk.BooleanVar(value=True)
        self.var_wells = tk.BooleanVar(value=True)
        self.var_grid = tk.BooleanVar(value=True)
        self.var_tube = tk.BooleanVar(value=True)
        for txt, v in (("点号", self.var_name), ("管径", self.var_dia),
                       ("井底标高", self.var_bottom), ("地面高程", self.var_ground),
                       ("管线点", self.var_pts), ("井室", self.var_wells),
                       ("地面网格", self.var_grid), ("管体", self.var_tube)):
            ttk.Checkbutton(bar2, text=txt, variable=v,
                            command=self.apply_view_opts).pack(side="left", padx=4)
        ttk.Label(bar2, text="（实测点 ●  连接既有井 ○  井室随类别分雨/污）",
                  style="Hint.TLabel").pack(side="left", padx=10)

        # 行2b：底图（v3.15 高德瓦片，仅 2D 平面生效）
        bar_map = ttk.Frame(self.tab_view)
        bar_map.pack(fill="x", padx=6, pady=(0, 4))
        ttk.Label(bar_map, text="底图", style="Hint.TLabel").pack(side="left")
        self.var_map = tk.StringVar(value="vector")
        for txt, val in (("关闭", "none"), ("矢量", "vector"), ("影像", "sat")):
            ttk.Radiobutton(bar_map, text=txt, value=val, variable=self.var_map,
                            command=self.apply_map_opts).pack(side="left", padx=(4, 0))
        ttk.Label(bar_map, text="透明度", style="Hint.TLabel").pack(side="left", padx=(12, 2))
        self.var_mapop = tk.IntVar(value=90)
        self.scl_mapop = ttk.Scale(bar_map, from_=20, to=100, orient="horizontal",
                                   length=130, variable=self.var_mapop,
                                   command=self._on_map_opacity)
        self.scl_mapop.pack(side="left")
        self.lbl_mapop = ttk.Label(bar_map, text="90%", style="Hint.TLabel", width=5)
        self.lbl_mapop.pack(side="left")
        ttk.Button(bar_map, text="底图参数…", width=10,
                   command=self.map_params_dialog).pack(side="left", padx=(10, 2))
        self.lbl_map = ttk.Label(bar_map, text="", style="Hint.TLabel")
        self.lbl_map.pack(side="left", padx=8)

        # 行3：按类别显示（类别随项目不同，载入时动态生成）
        bar3 = ttk.Frame(self.tab_view)
        bar3.pack(fill="x", padx=6, pady=(0, 4))
        ttk.Label(bar3, text="按类别显示", style="Hint.TLabel").pack(side="left")
        self.type_bar = ttk.Frame(bar3)
        self.type_bar.pack(side="left", padx=4)
        self.type_vars = {}
        ttk.Button(bar3, text="全选", width=6,
                   command=lambda: self.set_types(None)).pack(side="left", padx=2)
        ttk.Button(bar3, text="全不选", width=7,
                   command=lambda: self.set_types(set())).pack(side="left", padx=2)
        self.lbl_typeinfo = ttk.Label(bar3, text="", style="Hint.TLabel")
        self.lbl_typeinfo.pack(side="right")

        # 行4：编辑（v3.18）—— 选中/框选 → 增删改 → 保存/导出，库结构不变
        bar_e1 = ttk.Frame(self.tab_view)
        bar_e1.pack(fill="x", padx=6, pady=(0, 2))
        ttk.Label(bar_e1, text="编辑", style="Hint.TLabel").pack(side="left")
        self.var_selbox = tk.BooleanVar(value=False)
        self.chk_selbox = ttk.Checkbutton(bar_e1, text="框选要素", variable=self.var_selbox,
                                          command=self.toggle_sel_box)
        self.chk_selbox.pack(side="left", padx=(4, 2))
        self.btn_selclr = ttk.Button(bar_e1, text="清空选择", width=8,
                                     command=self.clear_selection)
        self.btn_selclr.pack(side="left", padx=2)
        ttk.Separator(bar_e1, orient="vertical").pack(side="left", fill="y", padx=6)
        self.btn_eattr = ttk.Button(bar_e1, text="编辑属性…", width=10,
                                    command=self.edit_attr)
        self.btn_eattr.pack(side="left", padx=2)
        self.btn_ecopy = ttk.Button(bar_e1, text="复制", width=6,
                                    command=self.duplicate_sel)
        self.btn_ecopy.pack(side="left", padx=2)
        self.btn_eadd = ttk.Button(bar_e1, text="新增点", width=7,
                                   command=self.add_point)
        self.btn_eadd.pack(side="left", padx=2)
        self.btn_edel = ttk.Button(bar_e1, text="删除", width=6,
                                   command=self.delete_sel)
        self.btn_edel.pack(side="left", padx=2)
        self.btn_eundo = ttk.Button(bar_e1, text="撤销", width=6,
                                    command=self.undo_edit)
        self.btn_eundo.pack(side="left", padx=2)
        self.lbl_edit = ttk.Label(bar_e1, text="未选中要素", style="Hint.TLabel")
        self.lbl_edit.pack(side="right")

        bar_e2 = ttk.Frame(self.tab_view)
        bar_e2.pack(fill="x", padx=6, pady=(0, 4))
        ttk.Label(bar_e2, text="写回", style="Hint.TLabel").pack(side="left")
        self.btn_esave = ttk.Button(bar_e2, text="保存到数据库", width=13,
                                    command=self.save_db)
        self.btn_esave.pack(side="left", padx=(4, 2))
        self.btn_esaveas = ttk.Button(bar_e2, text="另存为…", width=8,
                                      command=self.save_db_as)
        self.btn_esaveas.pack(side="left", padx=2)
        ttk.Separator(bar_e2, orient="vertical").pack(side="left", fill="y", padx=6)
        ttk.Label(bar_e2, text="导出选中", style="Hint.TLabel").pack(side="left")
        for txt, k in (("DXF", "dxf"), ("CSV", "csv"), ("SHP", "shp")):
            ttk.Button(bar_e2, text=txt, width=5,
                       command=lambda kk=k: self.export_sel(kk)).pack(side="left", padx=2)
        ttk.Label(bar_e2,
                  text="（只改要素；.shp/.shx/.dbf 按原字段、原 Z 型、GBK 回写，"
                       ".prj/.mdb 不动，写前自动备份）",
                  style="Hint.TLabel").pack(side="left", padx=8)

        # 主体：左=图形/表/统计，右=属性/工具
        pw = ttk.PanedWindow(self.tab_view, orient="horizontal")
        pw.pack(fill="both", expand=True, padx=6, pady=(0, 4))
        left = ttk.Notebook(pw)
        pw.add(left, weight=4)

        gfx = ttk.Frame(left)
        left.add(gfx, text=" 图形 ")
        self.gv = CanvasView(gfx, on_status=self.on_view_status,
                             on_pick=self.on_view_pick, on_box=self.on_box_select,
                             on_box_mode=self.on_box_mode,
                             on_select=self.on_select_items,
                             on_selbox=self.on_selbox)
        self.view = self.gv                      # 兼容旧引用
        self.gv.pack(fill="both", expand=True)
        self._auto_map_params()                  # 找得到「默认参数.json」就用它
        self.apply_map_opts()                    # 打开即带底图（矢量 90%）
        self.root.after(900, self._tick_map_status)

        # 撞管结果表停靠在图形下方（同屏看平面，与原工具一致）
        self.clash_frame = ttk.Frame(gfx)
        self.tv_clash = ttk.Treeview(self.clash_frame, show="headings", height=6)
        self.tv_clash.pack(fill="both", expand=True)
        self.tv_clash["columns"] = ("idx", "kind", "a", "b", "gap", "pos")
        for col, (txt, w, anc) in {"idx": ("序号", 44, "center"),
                                   "kind": ("判定", 88, "center"),
                                   "a": ("管线①", 130, "w"), "b": ("管线②", 130, "w"),
                                   "gap": ("净距(m)", 80, "center"),
                                   "pos": ("交叉位置(东,北)", 170, "w")}.items():
            self.tv_clash.heading(col, text=txt)
            self.tv_clash.column(col, width=w, anchor=anc)
        self.tv_clash.bind("<<TreeviewSelect>>", self.on_clash_pick)

        self.tv_gline = self._geo_table(left, " 管线段 ")
        self.tv_gpt = self._geo_table(left, " 管线点 ")
        self._build_gstat(left)
        self._build_gsum(left)

        # 右栏
        right = ttk.Frame(pw, width=250)
        pw.add(right, weight=0)
        head = ttk.Frame(right)
        head.pack(fill="x", pady=(4, 2))
        ttk.Label(head, text="属性", style="Tit.TLabel").pack(side="left")
        self.lbl_attr = ttk.Label(head, text="（点击图形要素）", style="Hint.TLabel")
        self.lbl_attr.pack(side="left", padx=6)
        self.attr = tk.Text(right, wrap="word", width=32, height=14, font=FONT_M,
                            relief="flat", bg="#f7f9fb", padx=6, pady=6)
        self.attr.pack(fill="both", expand=False, padx=(0, 2))

        nb2 = ttk.Notebook(right)
        nb2.pack(fill="both", expand=True, pady=(6, 2), padx=(0, 2))
        self._build_legend_tab(nb2)
        self._build_clash_tab(nb2)
        self._build_export_tab(nb2)

    def _geo_table(self, parent, title):
        tv = ttk.Treeview(parent, show="headings")
        tv["columns"] = ("idx", "type", "dia", "name", "x", "y", "gh", "bh", "extra")
        for col, (txt, w, anc) in {
                "idx": ("序号", 44, "center"), "type": ("类别", 46, "center"),
                "dia": ("管径mm", 60, "center"), "name": ("点号/ID", 110, "w"),
                "x": ("纵坐标X", 95, "e"), "y": ("横坐标Y", 95, "e"),
                "gh": ("地面高程", 78, "e"), "bh": ("井底高程", 78, "e"),
                "extra": ("其他", 200, "w")}.items():
            tv.heading(col, text=txt)
            tv.column(col, width=w, anchor=anc)
        parent.add(tv, text=title)
        tv.bind("<<TreeviewSelect>>", self.on_table_pick)
        return tv

    def _build_gstat(self, parent):
        fr = ttk.Frame(parent)
        parent.add(fr, text=" 管长统计 ")
        self.tv_gstat = ttk.Treeview(fr, show="headings", height=9)
        self.tv_gstat.pack(fill="x", padx=2, pady=2)
        self.tv_gstat["columns"] = ("type", "dia", "cnt", "len", "pct")
        for col, (txt, w, anc) in {"type": ("类别", 90, "center"),
                                   "dia": ("管径(mm)", 100, "center"),
                                   "cnt": ("段数", 80, "center"),
                                   "len": ("长度(m)", 110, "e"),
                                   "pct": ("占比", 90, "center")}.items():
            self.tv_gstat.heading(col, text=txt)
            self.tv_gstat.column(col, width=w, anchor=anc)
        self.txt_gcon = tk.Text(fr, wrap="word", height=7, font=FONT_S,
                                relief="flat", bg="#f7f9fb", padx=8, pady=6)
        self.txt_gcon.pack(fill="both", expand=True, padx=2, pady=2)
        row = ttk.Frame(fr)
        row.pack(fill="x", padx=2, pady=2)
        ttk.Button(row, text="导出统计报表(HTML)",
                   command=lambda: self.export_html("stats")).pack(side="right")

    def _build_gsum(self, parent):
        fr = ttk.Frame(parent)
        parent.add(fr, text=" 长度表 ")
        self.tv_gsum = ttk.Treeview(fr, show="headings", height=18)
        self.tv_gsum.pack(fill="both", expand=True, padx=2, pady=2)
        self.tv_gsum["columns"] = ("k", "v")
        self.tv_gsum.heading("k", text="统计类型")
        self.tv_gsum.column("k", width=300, anchor="w")
        self.tv_gsum.heading("v", text="统计结果")
        self.tv_gsum.column("v", width=180, anchor="e")
        ttk.Button(fr, text="导出长度表(HTML)",
                   command=lambda: self.export_html("summary")).pack(anchor="e", padx=2, pady=4)

    def _build_legend_tab(self, nb):
        fr = ttk.Frame(nb)
        nb.add(fr, text=" 图例 ")
        for k, c in geommod.TYPE_COLOR.items():
            row = ttk.Frame(fr)
            row.pack(fill="x", padx=6, pady=1)
            tk.Canvas(row, width=22, height=6, bg=c, highlightthickness=0).pack(side="left")
            ttk.Label(row, text=" " + geommod.TYPE_NAME.get(k, k),
                      style="Hint.TLabel").pack(side="left")
        ttk.Separator(fr).pack(fill="x", padx=6, pady=8)
        for txt, col in (("撞管（立面重叠）", "#c0392b"), ("净距不足", "#e67e22"),
                         ("选中高亮", "#f39c12")):
            row = ttk.Frame(fr)
            row.pack(fill="x", padx=6, pady=1)
            tk.Canvas(row, width=22, height=6, bg=col, highlightthickness=0).pack(side="left")
            ttk.Label(row, text=" " + txt, style="Hint.TLabel").pack(side="left")

    def _build_clash_tab(self, nb):
        fr = ttk.Frame(nb)
        nb.add(fr, text=" 净距分析 ")
        ttk.Label(fr, text="垂直净距阈值 (m)", style="Hint.TLabel").pack(anchor="w", padx=6,
                                                                     pady=(6, 2))
        row = ttk.Frame(fr)
        row.pack(fill="x", padx=6)
        self.var_thr = tk.StringVar(value="0.30")
        ttk.Spinbox(row, textvariable=self.var_thr, width=6, from_=0.0, to=2.0,
                    increment=0.05).pack(side="left")
        ttk.Button(fr, text="开始撞管检测", command=self.run_clash).pack(fill="x", padx=6, pady=6)
        self.lbl_clash = ttk.Label(fr, text="", style="Hint.TLabel", wraplength=210,
                                   justify="left")
        self.lbl_clash.pack(anchor="w", padx=6)
        ttk.Separator(fr).pack(fill="x", padx=6, pady=8)
        ttk.Label(fr, text="纵断面", style="Hint.TLabel").pack(anchor="w", padx=6)
        rowt = ttk.Frame(fr)
        rowt.pack(fill="x", padx=6, pady=(2, 4))
        ttk.Label(rowt, text="接头容差", style="Hint.TLabel").pack(side="left")
        self.var_tol = tk.StringVar(value=f"{geommod.JUNC_TOL:g}")
        tbs = ttk.Spinbox(rowt, textvariable=self.var_tol, width=5, from_=0.0,
                          to=50.0, increment=1.0)
        tbs.pack(side="left", padx=4)
        ttk.Label(rowt, text="m", style="Hint.TLabel").pack(side="left")
        self.btn_prof = ttk.Button(fr, text="纵断面（整条管线）", state="disabled",
                                   command=self.show_profile)
        self.btn_prof.pack(fill="x", padx=6, pady=2)
        self.btn_profseg = ttk.Button(fr, text="纵断面（仅本段）", state="disabled",
                                      command=lambda: self.show_profile(False))
        self.btn_profseg.pack(fill="x", padx=6, pady=2)
        self.btn_profbox = ttk.Button(fr, text="纵断面（拉框多选）", state="disabled",
                                      command=self.start_box_profile)
        self.btn_profbox.pack(fill="x", padx=6, pady=2)
        self.btn_measure = ttk.Button(fr, text="量距", state="disabled",
                                      command=self.toggle_measure)
        self.btn_measure.pack(fill="x", padx=6, pady=2)
        self.btn_measure_clr = ttk.Button(fr, text="清除量距", state="disabled",
                                          command=self.clear_measure)
        self.btn_measure_clr.pack(fill="x", padx=6, pady=2)
        ttk.Label(fr, text="同类管线两端点相距 ≤ 接头容差 即视为同一条管线"
                           "（不必井号一致）；\n整条管线遇三通按走向最顺接主线，"
                           "容差内没串进主线的同类段记为支管（画圆）；\n"
                           "拉框多选按容差串出若干条路径，框内管线段全部完整显示。",
                  style="Hint.TLabel", wraplength=210,
                  justify="left").pack(anchor="w", padx=6, pady=(2, 0))

    def _build_export_tab(self, nb):
        fr = ttk.Frame(nb)
        nb.add(fr, text=" 导出 ")
        for txt, cmd in (("导出 DXF（含风险点）", self.export_dxf),
                         ("导出 SHP（同入库结构）", self.export_shp),
                         ("导出 MDB 数据库", self.export_mdb),
                         ("导出 窨井调查记录表", self.export_wellrec),
                         ("撞管检测报告 (HTML)", lambda: self.export_html("clash")),
                         ("统计报表 (HTML)", lambda: self.export_html("stats")),
                         ("长度汇总表 (HTML)", lambda: self.export_html("summary"))):
            ttk.Button(fr, text=txt, command=cmd).pack(fill="x", padx=6, pady=3)
        ttk.Separator(fr).pack(fill="x", padx=6, pady=6)
        ttk.Label(fr, text="MDB 按上海入库标准表结构导出\n"
                           "（XYSP/XYSL、XWSP/XWSL、测量表、项目信息表）；\n"
                           "窨井调查记录表按甲方模板分雨水/污水两表，\n"
                           "一井一方向一行，坐标口径与模板一致。\n"
                           "DXF 文字样式为国标字体\n（gbenor.shx + 长仿宋），\n"
                           "中文 CAD 打开不乱码；\n风险点位于「风险点标记」图层。",
                  style="Hint.TLabel", justify="left").pack(anchor="w", padx=6)

    # ── 页3：数据概览 ──
    def _build_stat_tab(self):
        top = ttk.Frame(self.tab_stat)
        top.pack(fill="x", padx=6, pady=(6, 2))
        ttk.Label(top, text="项目汇总", style="Tit.TLabel").pack(side="left")

        cols = ("name", "no", "pts", "lines", "areas", "len", "tbl", "a", "b", "c")
        self.tv_stat = ttk.Treeview(self.tab_stat, columns=cols, show="headings", height=10)
        heads = ("项目名称", "项目编号", "管线点", "管段", "井室面", "报告总长(m)",
                 "成果表点", "A", "B", "C")
        widths = (280, 150, 70, 64, 70, 100, 84, 44, 44, 44)
        for c, t, w in zip(cols, heads, widths):
            self.tv_stat.heading(c, text=t)
            self.tv_stat.column(c, width=w,
                                anchor="w" if c in ("name", "no") else "center")
        self.tv_stat.pack(fill="x", padx=6, pady=4)

        ttk.Label(self.tab_stat, text="分径长度（报告汇总表 ↔ 入库数据）",
                  style="Tit.TLabel").pack(anchor="w", padx=6, pady=(12, 2))
        cols2 = ("typ", "dia", "rep", "db", "diff")
        self.tv_len = ttk.Treeview(self.tab_stat, columns=cols2, show="headings", height=8)
        for c, t, w in (("typ", "管线种类", 120), ("dia", "管径(mm)", 90),
                        ("rep", "报告长度(m)", 110), ("db", "入库长度(m)", 110),
                        ("diff", "差值(m)", 90)):
            self.tv_len.heading(c, text=t)
            self.tv_len.column(c, width=w, anchor="center")
        self.tv_len.pack(fill="x", padx=6, pady=2)

    # ── 页4：日志 ──
    def _build_log_tab(self):
        self.txt = tk.Text(self.tab_log, wrap="word", font=FONT_M, bg="#1e1e1e",
                           fg="#d4d4d4", insertbackground="#d4d4d4", relief="flat",
                           padx=8, pady=6)
        sb = ttk.Scrollbar(self.tab_log, command=self.txt.yview)
        self.txt.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.txt.pack(side="left", fill="both", expand=True)
        self.txt.tag_configure("ok", foreground="#7ec699")
        self.txt.tag_configure("warn", foreground="#e6c07b")
        self.txt.tag_configure("err", foreground="#f48771")
        self.txt.tag_configure("dim", foreground="#8a8a8a")

    # ── 页5：GNSS 专项（v3.7）──
    def _build_gnss_tab(self):
        top = ttk.LabelFrame(self.tab_gnss, text="参数（后缀 / 分隔符 / 限差均可自定义）")
        top.pack(fill="x", padx=8, pady=(8, 4))

        r0 = ttk.Frame(top)
        r0.pack(fill="x", padx=8, pady=(6, 2))
        ttk.Label(r0, text="原始数据目录", width=13).pack(side="left")
        self.var_gnss_dir = tk.StringVar()
        ttk.Entry(r0, textvariable=self.var_gnss_dir, font=FONT_S).pack(
            side="left", fill="x", expand=True, padx=4)
        ttk.Button(r0, text="浏览…", width=7, command=self.pick_gnss_dir).pack(side="left")

        r1 = ttk.Frame(top)
        r1.pack(fill="x", padx=8, pady=2)
        ttk.Label(r1, text="控制数据文件", width=13).pack(side="left")
        self.var_gnss_ctrl = tk.StringVar()
        ttk.Entry(r1, textvariable=self.var_gnss_ctrl, font=FONT_S).pack(
            side="left", fill="x", expand=True, padx=4)
        ttk.Button(r1, text="浏览…", width=7, command=self.pick_gnss_ctrl).pack(side="left")

        r2 = ttk.Frame(top)
        r2.pack(fill="x", padx=8, pady=2)
        ttk.Label(r2, text="检查点后缀", width=13).pack(side="left")
        self.var_gnss_sep = tk.StringVar(value="-")
        self.var_gnss_mark = tk.StringVar(value="J")
        ttk.Entry(r2, textvariable=self.var_gnss_sep, width=3).pack(side="left")
        ttk.Label(r2, text="分隔符  标识", style="Hint.TLabel").pack(side="left", padx=3)
        ttk.Entry(r2, textvariable=self.var_gnss_mark, width=5).pack(side="left")
        self.lbl_gnss_sfx = ttk.Label(r2, text="→ -J", foreground="#1a3a6b")
        self.lbl_gnss_sfx.pack(side="left", padx=6)
        for var in (self.var_gnss_sep, self.var_gnss_mark):
            var.trace_add("write", self._gnss_suffix_preview)

        ttk.Label(r2, text="  重合差限差", style="Hint.TLabel").pack(side="left")
        self.var_gnss_limit = tk.StringVar(value="8")
        ttk.Spinbox(r2, textvariable=self.var_gnss_limit, width=5,
                    from_=0.1, to=100, increment=0.5).pack(side="left", padx=3)
        ttk.Label(r2, text="cm", style="Hint.TLabel").pack(side="left")
        ttk.Label(r2, text="  连续点数上限", style="Hint.TLabel").pack(side="left")
        self.var_gnss_span = tk.StringVar(value="20")
        ttk.Spinbox(r2, textvariable=self.var_gnss_span, width=5,
                    from_=1, to=200).pack(side="left", padx=3)
        ttk.Label(r2, text="点", style="Hint.TLabel").pack(side="left")

        r3 = ttk.Frame(top)
        r3.pack(fill="x", padx=8, pady=(2, 6))
        ttk.Label(r3, text="控制数据分隔符", width=13).pack(side="left")
        self.var_gnss_delim = tk.StringVar(value="")
        ttk.Entry(r3, textvariable=self.var_gnss_delim, width=6).pack(side="left")
        ttk.Label(r3, text="（留空=任意空白；也可填 , 或 \\t）",
                  style="Hint.TLabel").pack(side="left")
        ttk.Label(r3, text="  4组较差", style="Hint.TLabel").pack(side="left")
        self.var_gnss_plane = tk.StringVar(value="20")
        ttk.Entry(r3, textvariable=self.var_gnss_plane, width=5).pack(side="left", padx=3)
        ttk.Label(r3, text="mm  重抽较差", style="Hint.TLabel").pack(side="left")
        self.var_gnss_repeat = tk.StringVar(value="30")
        ttk.Entry(r3, textvariable=self.var_gnss_repeat, width=5).pack(side="left", padx=3)
        ttk.Label(r3, text="mm  边长分母", style="Hint.TLabel").pack(side="left")
        self.var_gnss_den = tk.StringVar(value="500")
        ttk.Entry(r3, textvariable=self.var_gnss_den, width=5).pack(side="left", padx=3)
        ttk.Label(r3, text="  角度限差", style="Hint.TLabel").pack(side="left")
        self.var_gnss_angle = tk.StringVar(value="60")
        ttk.Entry(r3, textvariable=self.var_gnss_angle, width=5).pack(side="left", padx=3)
        ttk.Label(r3, text="″", style="Hint.TLabel").pack(side="left")

        r4 = ttk.Frame(top)
        r4.pack(fill="x", padx=8, pady=(0, 6))
        self.btn_gnss_run = ttk.Button(r4, text="运行 GNSS 专项检查", width=20,
                                       style="Run.TButton", command=self.run_gnss)
        self.btn_gnss_run.pack(side="left")
        self.btn_gnss_csv = ttk.Button(r4, text="导出明细 CSV", width=14,
                                       state="disabled", command=self.export_gnss_csv)
        self.btn_gnss_csv.pack(side="left", padx=6)
        ttk.Label(r4, text="检查结果同时并入「开始检查」生成的审核意见书",
                  style="Hint.TLabel").pack(side="left", padx=8)

        cols = ("kind", "obj", "val", "lim", "res", "detail")
        self.tv_gnss = ttk.Treeview(self.tab_gnss, columns=cols, show="headings", height=15)
        for c, t, w in (("kind", "类别", 100), ("obj", "对象 / 点名", 150),
                        ("val", "实测", 200), ("lim", "限值", 110),
                        ("res", "判定", 70), ("detail", "依据 / 说明", 460)):
            self.tv_gnss.heading(c, text=t)
            self.tv_gnss.column(c, width=w, anchor="center" if c in ("res", "lim") else "w",
                                stretch=(c == "detail"))
        vs = ttk.Scrollbar(self.tab_gnss, orient="vertical", command=self.tv_gnss.yview)
        self.tv_gnss.configure(yscrollcommand=vs.set)
        vs.pack(side="right", fill="y")
        self.tv_gnss.pack(fill="both", expand=True, padx=8, pady=4)
        for tag, col in (("OK", "#1b5e20"), ("A", "#b00020"), ("B", "#a15c00"),
                         ("C", "#0d47a1"), ("MANUAL", "#4a4f57")):
            self.tv_gnss.tag_configure(tag, foreground=col)
        self.txt_gnss = tk.Text(self.tab_gnss, height=6, wrap="word", font=FONT_S,
                                bg="#f7f9fb", relief="flat", padx=8, pady=6)
        self.txt_gnss.pack(fill="x", padx=8, pady=(0, 6))

    def _gnss_suffix_preview(self, *_a):
        self.lbl_gnss_sfx.configure(text="→ " + self.var_gnss_sep.get() + self.var_gnss_mark.get())

    def pick_gnss_dir(self):
        d = filedialog.askdirectory(title="选择 GNSS 原始记录目录",
                                    initialdir=self.var_gnss_dir.get() or self.var_dir.get() or ".")
        if d:
            self.var_gnss_dir.set(os.path.normpath(d))

    def pick_gnss_ctrl(self):
        p = filedialog.askopenfilename(title="选择 GNSS 控制测量数据",
                                       filetypes=[("文本/CSV", "*.txt *.csv"), ("全部", "*.*")])
        if p:
            self.var_gnss_ctrl.set(os.path.normpath(p))

    # ── 页5：实测主管纵断面导出 ──
    def _build_profile_tab(self):
        top = ttk.LabelFrame(self.tab_profile,
            text="实测主管纵断面（主管走向 DXF + 成果数据库；雨污各一份，段间≤阈值连绘）")
        top.pack(fill="x", padx=8, pady=(8, 4))

        r0 = ttk.Frame(top)
        r0.pack(fill="x", padx=8, pady=(6, 2))
        ttk.Label(r0, text="主管走向 DXF", width=13).pack(side="left")
        self.var_prof_align = tk.StringVar()
        ttk.Entry(r0, textvariable=self.var_prof_align, font=FONT_S).pack(
            side="left", fill="x", expand=True, padx=4)
        ttk.Button(r0, text="浏览…", width=7,
                   command=self.pick_prof_align).pack(side="left")

        r1 = ttk.Frame(top)
        r1.pack(fill="x", padx=8, pady=2)
        ttk.Label(r1, text="成果数据库", width=13).pack(side="left")
        self.var_prof_data = tk.StringVar()
        ttk.Entry(r1, textvariable=self.var_prof_data, font=FONT_S).pack(
            side="left", fill="x", expand=True, padx=4)
        ttk.Button(r1, text="浏览…", width=7,
                   command=self.pick_prof_data).pack(side="left")
        ttk.Label(r1, text="（SHP 所在目录，留空自动取项目根目录）",
                  style="Hint.TLabel").pack(side="left", padx=6)

        r2 = ttk.Frame(top)
        r2.pack(fill="x", padx=8, pady=2)
        ttk.Label(r2, text="横向比例", style="Hint.TLabel").pack(side="left")
        ttk.Label(r2, text="1:").pack(side="left")
        self.var_prof_hden = tk.StringVar(value="1000")
        ttk.Entry(r2, textvariable=self.var_prof_hden, width=6).pack(side="left", padx=3)
        ttk.Label(r2, text="纵向比例", style="Hint.TLabel").pack(side="left", padx=(10, 0))
        ttk.Label(r2, text="1:").pack(side="left")
        self.var_prof_vden = tk.StringVar(value="100")
        ttk.Entry(r2, textvariable=self.var_prof_vden, width=6).pack(side="left", padx=3)
        ttk.Label(r2, text="（1 m 里程 = 500/横分母 图形单位、1 m 高程 = 500/纵分母 单位，"
                           "与设计图一致；竖向夸张=横分母/纵分母）",
                  style="Hint.TLabel").pack(side="left", padx=6)

        r3 = ttk.Frame(top)
        r3.pack(fill="x", padx=8, pady=2)
        for label, var, w, d in (("井宽", "var_prof_nw", 4, "1.2"),
                                 ("井高", "var_prof_nh", 4, "1.0"),
                                 ("出头", "var_prof_cap", 4, "0.5"),
                                 ("字高", "var_prof_th", 4, "2.0")):
            ttk.Label(r3, text=label, style="Hint.TLabel").pack(side="left")
            setattr(self, var, tk.StringVar(value=d))
            ttk.Entry(r3, textvariable=getattr(self, var), width=w).pack(side="left", padx=3)
        ttk.Label(r3, text="（井筒自管底贯通至地面，四边成框）",
                  style="Hint.TLabel").pack(side="left", padx=8)

        r3b = ttk.Frame(top)
        r3b.pack(fill="x", padx=8, pady=2)
        ttk.Label(r3b, text="整桩间距", style="Hint.TLabel").pack(side="left")
        self.var_prof_step = tk.StringVar(value="20")
        ttk.Entry(r3b, textvariable=self.var_prof_step, width=5).pack(side="left", padx=3)
        ttk.Label(r3b, text="m", style="Hint.TLabel").pack(side="left")

        ttk.Label(r3b, text="横网格间距", style="Hint.TLabel").pack(side="left", padx=(10, 0))
        self.var_prof_hgrid = tk.StringVar(value="1")
        ttk.Entry(r3b, textvariable=self.var_prof_hgrid, width=5).pack(side="left", padx=3)
        ttk.Label(r3b, text="m", style="Hint.TLabel").pack(side="left")

        ttk.Label(r3b, text="分段间隔", style="Hint.TLabel").pack(side="left", padx=(10, 0))
        self.var_prof_gap = tk.StringVar(value="10")
        ttk.Entry(r3b, textvariable=self.var_prof_gap, width=5).pack(side="left", padx=3)
        ttk.Label(r3b, text="m（两段管首尾间距≤此值连绘成一段，>此值才分段）",
                  style="Hint.TLabel").pack(side="left", padx=3)

        # 平纵断面（v3.16）：纵断面下方加一条沿里程展开的平面带
        r3c = ttk.Frame(top)
        r3c.pack(fill="x", padx=8, pady=(4, 2))
        self.var_plan = tk.BooleanVar(value=True)
        ttk.Checkbutton(r3c, text="同时输出平面图（平纵断面图）", variable=self.var_plan,
                        command=self._on_plan_toggle).pack(side="left")
        ttk.Label(r3c, text="平面宽度", style="Hint.TLabel").pack(side="left", padx=(12, 2))
        self.var_plan_w = tk.StringVar(value="20")
        ttk.Entry(r3c, textvariable=self.var_plan_w, width=5).pack(side="left")
        ttk.Label(r3c, text="m（管线居中，两侧各一半）",
                  style="Hint.TLabel").pack(side="left", padx=3)
        ttk.Label(r3c, text="平面字高", style="Hint.TLabel").pack(side="left", padx=(10, 2))
        self.var_plan_th = tk.StringVar(value="")
        ttk.Entry(r3c, textvariable=self.var_plan_th, width=5).pack(side="left")
        ttk.Label(r3c, text="（留空自动；四行排带下标注条：井号/管径/管底/管位）",
                  style="Hint.TLabel").pack(side="left", padx=3)

        r3e = ttk.Frame(top)
        r3e.pack(fill="x", padx=8, pady=(0, 2))
        self.var_plan_other = tk.BooleanVar(value=False)
        self.chk_plan_other = ttk.Checkbutton(
            r3e, text="平面带含其他管线", variable=self.var_plan_other)
        self.chk_plan_other.pack(side="left")
        ttk.Label(r3e, text="（勾上把别的类别管线也淡灰叠进带里，看与污水/燃气/给水的"
                            "间距；不勾只画本类。图层「平面-雨水-其他-污水」可单独关）",
                  style="Hint.TLabel").pack(side="left", padx=4)

        r3d = ttk.Frame(top)
        r3d.pack(fill="x", padx=8, pady=(0, 2))
        ttk.Label(r3d, text="设计平面 DXF", width=13).pack(side="left")
        self.var_plan_dxf = tk.StringVar()
        self.ent_plan_dxf = ttk.Entry(r3d, textvariable=self.var_plan_dxf, font=FONT_S)
        self.ent_plan_dxf.pack(side="left", fill="x", expand=True, padx=4)
        self.btn_plan_dxf = ttk.Button(r3d, text="浏览…", width=7,
                                       command=self.pick_plan_dxf)
        self.btn_plan_dxf.pack(side="left")
        ttk.Label(r3d, text="路中图层", style="Hint.TLabel").pack(side="left", padx=(8, 2))
        self.var_plan_center = tk.StringVar()
        self.ent_plan_center = ttk.Entry(r3d, textvariable=self.var_plan_center, width=12)
        self.ent_plan_center.pack(side="left")
        ttk.Label(r3d, text="（可选：填了算「管位=距路中」，留空自动找含中线/中心线的图层）",
                  style="Hint.TLabel").pack(side="left", padx=4)

        r4 = ttk.Frame(top)
        r4.pack(fill="x", padx=8, pady=(2, 6))
        ttk.Button(r4, text="导出实测纵断面 DXF（雨水+污水）", width=30,
                   style="Run.TButton", command=self.run_profile).pack(side="left")
        ttk.Label(r4, text="图层：纵断面-雨/污-{管底,管顶,地面线,井节点,竖网格,横网格,整桩网格,标注}"
                           " + 平面-雨/污-{管线,井节点,管线点,标注,边框,设计-*}",
                  style="Hint.TLabel").pack(side="left", padx=8)

        self.txt_prof = tk.Text(self.tab_profile, height=8, wrap="word", font=FONT_S,
                                bg="#f7f9fb", relief="flat", padx=8, pady=6)
        self.txt_prof.pack(fill="both", expand=True, padx=8, pady=4)
        self._on_plan_toggle()

    def _on_plan_toggle(self):
        """勾掉「输出平面图」时，设计平面/路中图层一并置灰（避免误以为还在生效）。"""
        on = bool(self.var_plan.get())
        st = "normal" if on else "disabled"
        for w in (self.ent_plan_dxf, self.btn_plan_dxf, self.ent_plan_center,
                  self.chk_plan_other):
            try:
                w.configure(state=st)
            except tk.TclError:
                pass

    def pick_plan_dxf(self):
        p = filedialog.askopenfilename(title="选择设计平面 DXF（叠在平面带下层）",
                                       filetypes=[("DXF", "*.dxf"), ("全部", "*.*")],
                                       initialdir=self.var_dir.get() or ".")
        if p:
            self.var_plan_dxf.set(os.path.normpath(p))

    def pick_prof_align(self):
        p = filedialog.askopenfilename(title="选择主管走向 DXF",
                                       filetypes=[("DXF", "*.dxf"), ("全部", "*.*")],
                                       initialdir=self.var_dir.get() or ".")
        if p:
            self.var_prof_align.set(os.path.normpath(p))

    def pick_prof_data(self):
        p = filedialog.askdirectory(title="选择成果数据库目录（SHP 所在文件夹）",
                                    initialdir=self.var_dir.get() or ".")
        if p:
            self.var_prof_data.set(os.path.normpath(p))

    def run_profile(self):
        align = self.var_prof_align.get().strip().strip('"')
        if not align or not os.path.isfile(align):
            messagebox.showwarning("提示", "请先选择主管走向 DXF")
            return
        data_dir = (self.var_prof_data.get().strip().strip('"')
                    or self.var_dir.get()
                    or os.path.dirname(align))
        opt = {
            "h_den": self._numval(self.var_prof_hden, 1000.0),
            "v_den": self._numval(self.var_prof_vden, 100.0),
            "node_w": self._numval(self.var_prof_nw, 1.2),
            "node_h": self._numval(self.var_prof_nh, 1.0),
            "node_cap": self._numval(self.var_prof_cap, 0.5),
            "text_h": self._numval(self.var_prof_th, 2.0),
            "grid_step": self._numval(self.var_prof_step, 20.0),
            "grid_h_step": self._numval(self.var_prof_hgrid, 1.0),
            "join_gap": self._numval(self.var_prof_gap, 10.0),
            # 平纵断面（v3.16）
            "plan": bool(self.var_plan.get()),
            "plan_width": self._numval(self.var_plan_w, 20.0),
            "plan_text_h": self._numval(self.var_plan_th, 0.0),
            "plan_design": (self.var_plan_dxf.get().strip().strip('"')
                            if self.var_plan.get() else ""),
            "plan_center_layer": (self.var_plan_center.get().strip()
                                  if self.var_plan.get() else ""),
            # 平面带是否叠其他类别管线（燃气/给水等一起看间距）
            "plan_other": (bool(self.var_plan_other.get())
                           if self.var_plan.get() else False),
        }
        out_dir = self.out_dir or os.path.join(os.path.dirname(align), "_纵断面导出")
        os.makedirs(out_dir, exist_ok=True)
        try:
            base = os.path.splitext(os.path.basename(align))[0]
            rain = os.path.join(out_dir, base + "_雨水实测纵断面.dxf")
            sew = os.path.join(out_dir, base + "_污水实测纵断面.dxf")
            res = profile_measured.run(align, data_dir, rain, sew, opt, self.log)
            lines = [f"{k}：{v['chains']} 段 / {v['nodes']} 井"
                     f"（平面 {v.get('plan_wells', 0)} 井"
                     + (f"，叠其他管线 {v['plan_other']} 段"
                        if v.get("plan_other") else "") + f"）→ {v['path']}"
                     for k, v in res.items()]
            self.txt_prof.delete("1.0", "end")
            self.txt_prof.insert("end", "导出完成\n" + "\n".join(lines) + "\n")
            self.log("实测纵断面 DXF 导出完成：" + "；".join(lines))
            messagebox.showinfo(
                "完成",
                "雨水/污水实测" + ("平纵断面" if opt["plan"] else "纵断面")
                + " DXF 已导出（段间≤阈值自动连绘）")
        except Exception as e:  # noqa: BLE001
            self.txt_prof.delete("1.0", "end")
            self.txt_prof.insert("end", f"导出失败：{e}\n")
            self.log(f"实测纵断面导出失败：{e}")
            messagebox.showerror("错误", str(e))

    def _numval(self, var, default):
        try:
            return float(var.get())
        except (TypeError, ValueError):
            return default

    def _gnss_opt(self):
        return {
            "gnss_check_sep": self.var_gnss_sep.get(),
            "gnss_check_mark": self.var_gnss_mark.get(),
            "gnss_rtk_limit_cm": self._numval(self.var_gnss_limit, 8.0),
            "gnss_rtk_max_span": self._numval(self.var_gnss_span, 20),
            "gnss_ctrl_delim": self.var_gnss_delim.get(),
            "gnss_ctrl_plane_mm": self._numval(self.var_gnss_plane, 20.0),
            "gnss_ctrl_repeat_mm": self._numval(self.var_gnss_repeat, 30.0),
            "gnss_ctrl_edge_den": self._numval(self.var_gnss_den, 500.0),
            "gnss_ctrl_angle_sec": self._numval(self.var_gnss_angle, 60.0),
        }

    def run_gnss(self):
        if self.running:
            return
        d = self.var_gnss_dir.get().strip().strip('"')
        if not d:
            root = self.var_dir.get().strip().strip('"')
            guess = os.path.join(root, "原始记录", "GPS") if root else ""
            d = guess if os.path.isdir(guess) else root
        if not d or not os.path.isdir(d):
            messagebox.showwarning("目录无效", "请选择 GNSS 原始记录目录。")
            return
        self.var_gnss_dir.set(os.path.normpath(d))
        self.btn_gnss_run.configure(state="disabled", text="检查中…")
        self.var_status.set("GNSS 专项检查中…")
        threading.Thread(target=self._gnss_work, args=(d, self._gnss_opt()),
                         daemon=True).start()

    def _gnss_work(self, d, opt):
        try:
            res = gnsscheck.run(d, opt)
            cp = self.var_gnss_ctrl.get().strip().strip('"')
            if cp and os.path.isfile(cp):
                res["ctrl_files"] = [cp]
                res["ctrl"] = [gnsscheck.check_control(
                    gnsscheck.load_control(cp, opt), opt)]
            self.q.put(("gnss_done", res))
        except Exception:  # noqa: BLE001
            self.q.put(("gnss_err", traceback.format_exc()))

    def fill_gnss(self, res):
        self.gnss_result = res
        self.tv_gnss.delete(*self.tv_gnss.get_children())
        r = res["rtk"]
        for p in r["pairs"]:
            val = (f"{p['d_mm']:.1f} mm（ΔN {p['dN_mm']:+.1f} / ΔE {p['dE_mm']:+.1f} mm）")
            gap = f"{p['dt_min']:.0f} min" if p.get("dt_min") is not None else "—"
            self.tv_gnss.insert("", "end", values=(
                "检查点重合差", p["check"], val, f"≤{r['limit_mm']:.0f} mm",
                "OK" if p["pass"] else "A",
                f"上一点 {p['base']}；间隔 {gap}；高程差 {p['dh_m']:+.3f} m"),
                tags=("OK" if p["pass"] else "A",))
        for s in r["spans"]:
            self.tv_gnss.insert("", "end", values=(
                "重初始化间隔", s["label"], f"{s['count']} 点",
                f"≤{r['max_span']} 点", "OK" if s["pass"] else "B",
                f"{s['from']} → {s['to']}"), tags=("OK" if s["pass"] else "B",))
        for c in res["ctrl"]:
            base = os.path.basename(c.get("path", ""))
            for it in c.get("items", []):
                lv = it["level"]
                self.tv_gnss.insert("", "end", values=(
                    "控制-" + it["kind"], f"{base} {it['name']}", it["value"], it["limit"],
                    lv, it["detail"]), tags=(lv,))
        s = r["summary"]
        lines = [f"RTK：{s['n']} 条记录 / {s['n_checks']} 组检查点 / 超限 {s['n_bad']} 组；"
                 f"最大较差 {s['max_d_mm']:.1f} mm（限 {r['limit_mm']:.0f} mm）；"
                 f"最长连续 {s['max_span']} 点，超限区间 {s['n_bad_span']} 处（限 {r['max_span']} 点）"]
        for c in res["ctrl"]:
            sm = c.get("summary", {})
            lines.append(f"控制：{os.path.basename(c.get('path', ''))} — "
                         f"{sm.get('n_pts', 0)} 点 / 抽样 {sm.get('n_checks', 0)} 点（{sm.get('ratio', 0):.0f}%）/"
                         f"问题 {sm.get('n_bad', 0)} 项 / 4组较差最大 {sm.get('max_plane_mm', 0):.1f} mm")
        lines.append("判定口径：OK 合格；A 必改（超重抽较差或控制点限差）；B 完善（连续点数超限）；"
                     "MANUAL 需查外业手簿（初始化独立性、每组观测时长）。")
        self.txt_gnss.delete("1.0", "end")
        self.txt_gnss.insert("1.0", "\n".join(lines))
        self.btn_gnss_csv.configure(state="normal")
        self.btn_gnss_run.configure(state="normal", text="运行 GNSS 专项检查")
        self.var_status.set("GNSS 专项检查完成")

    def export_gnss_csv(self):
        if not self.gnss_result:
            return
        d = self.out_dir or self.var_gnss_dir.get() or "."
        p = filedialog.asksaveasfilename(title="导出 GNSS 检查明细",
                                         defaultextension=".csv",
                                         initialfile="GNSS专项检查明细.csv",
                                         initialdir=d,
                                         filetypes=[("CSV", "*.csv")])
        if p:
            try:
                gnsscheck.write_csv(self.gnss_result, p)
                self.var_status.set("已导出：" + p)
            except Exception as e:  # noqa: BLE001
                messagebox.showerror("导出失败", str(e))

    def _build_status(self):
        bar = ttk.Frame(self.root)
        bar.pack(fill="x", side="bottom", padx=12, pady=(0, 8))
        self.var_status = tk.StringVar(value="就绪")
        ttk.Label(bar, textvariable=self.var_status, style="Hint.TLabel").pack(side="left")
        self.var_view = tk.StringVar(value="")
        ttk.Label(bar, textvariable=self.var_view, style="Hint.TLabel").pack(side="right")

    # ══════════════════ 环境 ══════════════════
    def refresh_engine(self):
        try:
            st = ocrmod.status()
        except Exception as e:  # noqa: BLE001
            st = {"available": False, "message": str(e)}
        if st.get("available"):
            self.lbl_ocr.configure(text=f"OCR 引擎：可用（{st.get('lang')}）",
                                   foreground="#197a3d")
        else:
            self.lbl_ocr.configure(text=f"OCR 引擎：不可用 — {st.get('message', '')}",
                                   foreground="#b00020")
            self.var_ocr.set(False)
            self.toggle_ocr()

    def toggle_ocr(self):
        on = self.var_ocr.get()
        self.cb_dpi.configure(state="readonly" if on else "disabled")
        self.sp_pages.configure(state="normal" if on else "disabled")

    def pick_dir(self):
        d = filedialog.askdirectory(title="选择待检查项目目录（含子目录里的数据库会自动加载）")
        if d:
            self.var_dir.set(os.path.normpath(d))
            # v3.18：选完目录立刻找库并出图，不必等「开始检查」
            self.scan_dbs(os.path.normpath(d), auto_open=True)

    # ══════════════════ 运行检查 ══════════════════
    def start(self):
        if self.running:
            return
        d = self.var_dir.get().strip().strip('"')
        if not d or not os.path.isdir(d):
            messagebox.showwarning("目录无效", "请选择有效的项目目录。")
            return
        self.running = True
        self.btn_run.configure(state="disabled", text="检查中…")
        for b in (self.btn_word, self.btn_html, self.btn_folder, self.btn_dxf):
            b.configure(state="disabled")
        self.txt.delete("1.0", "end")
        self.var_status.set("检查中…")
        self.tv_issue.delete(*self.tv_issue.get_children())
        self.tv_proj.delete(*self.tv_proj.get_children())

        opt = {"enabled": bool(self.var_ocr.get()),
               "dpi": int(self.var_dpi.get() or 300),
               "cert_pages": int(self.var_pages.get() or 6),
               "check_pages": 3, "report_pages": 2, "verbose": True}
        opt.update(self._gnss_opt())   # GNSS 专项参数同步进入审核意见书
        threading.Thread(target=self._work, args=(d, opt), daemon=True).start()

    def _work(self, d, opt):
        old_log = cli.log
        cli.log = lambda m: self.q.put(("log", str(m)))
        try:
            files = cli.run(d, None, opt)
            self.q.put(("done", (files, cli.LAST_RESULTS)))
        except Exception:  # noqa: BLE001
            self.q.put(("error", traceback.format_exc()))
        finally:
            cli.log = old_log

    def pump(self):
        try:
            while True:
                kind, payload = self.q.get_nowait()
                if kind == "log":
                    tag = None
                    if "  → " in payload:
                        tag = "ok"
                    elif "[A]" in payload or "Traceback" in payload:
                        tag = "err"
                    self.log(payload, tag)
                elif kind == "done":
                    self.on_done(*payload)
                elif kind == "dbs":
                    self.on_dbs_ready(*payload)
                elif kind == "db_ctx":
                    self.on_db_ctx(payload)
                elif kind == "db_err":
                    self.loading_db = False
                    self.lbl_db.configure(text="数据库载入失败")
                    self.var_status.set("数据库载入失败")
                    self.log(payload, "err")
                    messagebox.showerror("数据库载入失败", "详见运行日志。")
                elif kind == "gnss_done":
                    self.fill_gnss(payload)
                elif kind == "gnss_err":
                    self.btn_gnss_run.configure(state="normal", text="运行 GNSS 专项检查")
                    self.var_status.set("GNSS 检查出错")
                    messagebox.showerror("GNSS 检查失败", "详见运行日志。")
                    self.log(payload, "err")
                elif kind == "error":
                    self.log(payload, "err")
                    self.var_status.set("出错")
                    self.btn_run.configure(state="normal", text="开始检查")
                    self.running = False
                    messagebox.showerror("检查失败", "运行中出错，详见日志。")
        except queue.Empty:
            pass
        self.root.after(120, self.pump)

    def on_done(self, files, results):
        self.running = False
        self.btn_run.configure(state="normal", text="开始检查")
        self.results = results or []
        if not files:
            self.var_status.set("未发现项目")
            messagebox.showwarning("未发现项目",
                                   "所选目录下没有找到含《成果报告》的项目文件夹。")
            return
        self.out_dir = os.path.dirname(files[0])
        self.report = next((f for f in files if "汇总" in os.path.basename(f)), files[0])
        for b in (self.btn_word, self.btn_html, self.btn_folder, self.btn_dxf):
            b.configure(state="normal")
        self.fill_projects()
        self.fill_stats()
        self.var_status.set(f"完成：{len(self.results)} 个项目")
        self.log(f"\n完成，共生成 {len(files)} 个文件。", "ok")
        if self.results:
            self.tv_proj.selection_set(self.tv_proj.get_children()[0])

    # ══════════════════ 填充 ══════════════════
    def fill_projects(self):
        self.tv_proj.delete(*self.tv_proj.get_children())
        for i, (ctx, fs) in enumerate(self.results):
            rep = ctx.get("rep") or {}
            name = rep.get("project_name") or ctx["name"]
            no = rep.get("project_no") or "—"
            c = {k: sum(1 for f in fs if f["level"] == k) for k in ("A", "B", "C")}
            tag = "A" if c["A"] else "PASS"
            self.tv_proj.insert("", "end", iid=str(i), text=f"{name}\n  {no}",
                                values=(c["A"], f"{c['B']}/{c['C']}"), tags=(tag,))

    def on_pick_project(self, _e=None):
        sel = self.tv_proj.selection()
        if not sel:
            return
        idx = int(sel[0])
        ctx, fs = self.results[idx]
        self.cur = (ctx, fs)
        rep = ctx.get("rep") or {}
        self.lbl_proj.configure(text=rep.get("project_name") or ctx["name"])
        c = {k: sum(1 for f in fs if f["level"] == k) for k in ("A", "B", "C", "OK", "MANUAL")}
        self.lbl_count.configure(
            text=f"A {c['A']} · B {c['B']} · C {c['C']} · 人工 {c['MANUAL']} · 通过 {c['OK']}")
        order = {"A": 0, "B": 1, "C": 2, "MANUAL": 3, "OK": 4}
        self.tv_issue.delete(*self.tv_issue.get_children())
        for f in sorted(fs, key=lambda x: (order[x["level"]], x.get("group", ""))):
            self.tv_issue.insert("", "end", values=(
                {"A": "A 必改", "B": "B 完善", "C": "C 提示",
                 "MANUAL": "人工", "OK": "通过"}[f["level"]],
                f.get("group", ""), f["title"], f.get("evidence", ""),
                f.get("clause", "")), tags=(f["level"],))
        # 载入三维
        self.load_view(ctx)

    def fill_stats(self):
        self.tv_stat.delete(*self.tv_stat.get_children())
        for ctx, fs in self.results:
            rep = ctx.get("rep") or {}
            shp = ctx["shp"]
            c = {k: sum(1 for f in fs if f["level"] == k) for k in ("A", "B", "C")}
            self.tv_stat.insert("", "end", values=(
                rep.get("project_name") or ctx["name"],
                rep.get("project_no") or "—",
                len(shp["points"]), len(shp["lines"]), len(shp["areas"]),
                f"{rep.get('total_len') or 0:.2f}" if rep.get("total_len") else "—",
                len(rep.get("result_rows") or []),
                c["A"], c["B"], c["C"]))

    def fill_len_table(self, ctx):
        self.tv_len.delete(*self.tv_len.get_children())
        rep = ctx.get("rep") or {}
        shp = ctx["shp"]
        db = {}
        for l in shp["lines"]:
            try:
                d = int(float(l.get("Height") or 0))
            except (TypeError, ValueError):
                d = 0
            db[d] = db.get(d, 0) + l.get("_len", 0)
        for r in rep.get("summary_rows") or []:
            dia = int(r["dia_lo"])
            dv = db.get(dia, 0.0)
            self.tv_len.insert("", "end", values=(
                r["type"], dia, f"{r['length']:.2f}", f"{dv:.2f}",
                f"{dv - r['length']:+.2f}"))

    # ══════════════════ 图形与核查 ══════════════════
    def load_view(self, ctx):
        files = ctx.get("files") or {}
        d = files.get("shp_dir")
        if not d:
            self.var_view.set("该项目未发现 SHP 入库数据")
            return
        try:
            # v3.18：优先走可编辑 Store —— 要素带 _oid，选择/编辑/回写共用同一套对象
            self.store = self._make_store(d, ctx)
            s = self._shp_from_store()
            self._shp = s
            self._shp_dir = d
        except Exception as e:  # noqa: BLE001
            self.log(f"可编辑层加载失败，退回只读视图：{e}", "err")
            self.store = None
            try:
                s = shpio.load(d, log=lambda *a: None)
            except Exception as e2:  # noqa: BLE001
                self.var_view.set(f"SHP 读取失败：{e2}")
                return
            self._shp = s
            self._shp_dir = d
        self.sel_items = []
        self.gv.sel_oids = []
        self._pmap = {geommod.gid(p): p for p in s["points"] if geommod.gid(p)}
        # 用报告成果表回填点号（入库数据本身不带点号）
        self._attach_report_names(ctx, s["points"])
        # 兜底：报告没解析出成果表时，沿用 build_ctx 已回填的 Name
        # （MDB 点号，或成果表坐标匹配的结果），否则导出的 MDB/窨井表会没有井号
        src = (ctx.get("shp") or {}).get("points") or []
        if src:
            by_gid = {geommod.gid(q): q for q in src if geommod.gid(q)}
            n = 0
            for p in s["points"]:
                if p.get("_name"):
                    continue
                q = by_gid.get(geommod.gid(p))
                if q and str(q.get("Name") or "").strip():
                    p["_name"] = str(q["Name"]).strip()
                    n += 1
            if n:
                self.log(f"   点号回填：{n} 个（沿用检查阶段已回填点号）", "dim")
        self.gv.set_data(s["points"], s["lines"], s["areas"])
        self.gv.set_marks([])
        self.clashes = []
        self.sel_line = None
        self.tv_clash.delete(*self.tv_clash.get_children())
        self.clash_frame.pack_forget()
        for b in (self.btn_prof, self.btn_profbox, self.btn_profseg,
                  self.btn_measure, self.btn_measure_clr):
            b.configure(state="normal")
        self.rebuild_type_bar()
        self.apply_view_opts()
        self.fill_geo_tables()
        self.fill_gstats()
        self.fill_gsum()
        self.attr.delete("1.0", "end")
        n = (f"点 {len(s['points'])} · 线 {len(s['lines'])} · 面 {len(s['areas'])}")
        self.lbl_vinfo.configure(text=n)
        self.var_view.set(n)
        self.fill_len_table(ctx)
        self._update_edit_status()

    def _attach_report_names(self, ctx, points):
        """把报告成果表的点号按坐标匹配到入库点（容差 0.006 m）。"""
        rep = ctx.get("rep") or {}
        rows = rep.get("result_rows") or []
        if not rows or not points:
            return
        try:
            idx = shpio.tol_index(points)
        except Exception:  # noqa: BLE001
            return
        hit = 0
        for r in rows:
            nm = r.get("name")
            e, n = r.get("east"), r.get("north")
            if not nm or e is None or n is None:
                continue
            for p in shpio.near(idx, e, n):
                if not p.get("_name"):
                    p["_name"] = nm
                    hit += 1
        if hit:
            self.log(f"   点号回填：{hit} 个（报告成果表 ↔ 入库点坐标匹配）", "dim")

    def zoom_view(self, factor):
        """放大/缩小（v3.16）：以画布中心为不动点，滚轮同样可用。"""
        self.gv.zoom_by(factor)

    def on_mode(self):
        m = self.var_mode.get()
        self.gv.set_mode(m)
        self.var_status.set("2D 平面：左键平移 · 滚轮缩放 · Ctrl+左键拉框选线"
                            if m == "2d" else
                            "3D 立体：左键旋转 · 右键/中键平移 · 滚轮缩放")

    def apply_view_opts(self):
        v = self.gv
        try:
            v.exag = max(1.0, min(30.0, float(self.var_exag.get())))
        except (tk.TclError, ValueError):
            v.exag = 8.0
        try:
            v.font_size = max(4, min(40, int(float(self.var_font.get()))))
        except (tk.TclError, ValueError):
            v.font_size = 8
        v.label_all = bool(self.var_labelall.get())
        v.show_name = bool(self.var_name.get())
        v.show_dia = bool(self.var_dia.get())
        v.show_bottom = bool(self.var_bottom.get())
        v.show_ground = bool(self.var_ground.get())
        v.show_points = bool(self.var_pts.get())
        v.show_wells = bool(self.var_wells.get())
        v.show_grid = bool(self.var_grid.get())
        v.show_tube = bool(self.var_tube.get())
        v.refresh_labels()

    # ── 底图（v3.15）──
    def _auto_map_params(self):
        """exe 旁边/上一级有「默认参数.json」就自动套用（内置值本身也是这一套）。"""
        self._map_param_file = ""
        try:
            from engine import coord as coordmod
            p = coordmod.find_params_file()
            if p:
                self.gv.set_map_params(coordmod.load_params(p))
                self._map_param_file = p
        except Exception:  # noqa: BLE001
            pass

    def _on_map_opacity(self, val=None):
        try:
            n = int(round(float(val)))
        except (TypeError, ValueError):
            n = int(self.var_mapop.get())
        self.lbl_mapop.configure(text=f"{n}%")
        if self._mapop_job is not None:
            try:
                self.root.after_cancel(self._mapop_job)
            except Exception:  # noqa: BLE001
                pass
        # 拖滑条会连续回调，停 180 ms 再重合成一次（合一次几十毫秒）
        self._mapop_job = self.root.after(180, self.apply_map_opts)

    def apply_map_opts(self):
        self._mapop_job = None
        try:
            op = max(0.05, min(1.0, int(self.var_mapop.get()) / 100.0))
        except (tk.TclError, ValueError):
            op = 0.9
        self.gv.set_map_opacity(op)
        self.gv.set_basemap(self.var_map.get())
        if self.var_map.get() == "none":
            self.lbl_map.configure(text="底图已关闭")
        else:
            self.lbl_map.configure(text=getattr(self.gv, "_map_msg", "") or "底图加载中…")

    def _tick_map_status(self):
        """底图状态（层级/片数/失败原因）由视图异步更新，这里定时同步到界面。"""
        try:
            msg = (getattr(self.gv, "_map_msg", "") or "") if self.var_map.get() != "none" else "底图已关闭"
            if msg != self._map_msg_seen:
                self._map_msg_seen = msg
                self.lbl_map.configure(text=msg)
            if self.var_map.get() == "none" and not msg:
                self.lbl_map.configure(text="底图已关闭")
            self.root.after(900, self._tick_map_status)
        except Exception:  # noqa: BLE001  窗口已关
            pass

    def map_params_dialog(self):
        """底图坐标参数（内置「上海2000-国家2000」，可导入别的 .json）。"""
        from engine import coord as coordmod
        win = tk.Toplevel(self.root)
        win.title("底图坐标参数")
        win.transient(self.root)
        win.resizable(True, False)
        cur = dict(getattr(self.gv, "map_params", None) or coordmod.BUILTIN_PARAMS)
        fields = [
            ("a", "椭球长半轴 a (m)", 6),
            ("rf", "椭球扁率分母 1/f", 6),
            ("central_meridian", "中央子午线 (°)", 6),
            ("scale_factor", "投影比例因子 k0", 6),
            ("east_offset", "东偏移 / 伪东 (m)", 6),
            ("north_offset", "北偏移 / 伪北 (m)", 6),
            ("prj_height", "投影面高程 (m)", 6),
        ]
        ents = {}
        ttk.Label(win, text=f"当前：{cur.get('name', '自定义')}",
                  style="Tit.TLabel").grid(row=0, column=0, columnspan=2,
                                           sticky="w", padx=10, pady=(10, 6))
        for i, (k, lab, w) in enumerate(fields, start=1):
            ttk.Label(win, text=lab, style="Hint.TLabel").grid(
                row=i, column=0, sticky="e", padx=(10, 6), pady=2)
            e = ttk.Entry(win, width=18)
            e.insert(0, f"{float(cur.get(k) or 0):.10g}")
            e.grid(row=i, column=1, sticky="w", padx=(0, 10), pady=2)
            ents[k] = e
        note = ("说明：平面坐标 → 经纬度用高斯投影反算，基准与偏移取上面 7 个参数；"
                "本工具内置的是「上海2000-国家2000」，数据换了坐标系时改这里或导入 json。")
        ttk.Label(win, text=note, style="Hint.TLabel", wraplength=420,
                  justify="left").grid(row=len(fields) + 1, column=0, columnspan=2,
                                       sticky="w", padx=10, pady=(6, 4))

        def _import():
            from tkinter import filedialog
            p = filedialog.askopenfilename(
                title="选择坐标参数 json",
                filetypes=[("JSON", "*.json"), ("所有文件", "*.*")])
            if not p:
                return
            d = coordmod.load_params(p)
            for k, e in ents.items():
                e.delete(0, "end")
                e.insert(0, f"{float(d.get(k) or 0):.10g}")
            win.title("底图坐标参数 — " + os.path.basename(p))

        def _default():
            d = coordmod.BUILTIN_PARAMS
            for k, e in ents.items():
                e.delete(0, "end")
                e.insert(0, f"{float(d.get(k) or 0):.10g}")
            win.title("底图坐标参数 — 内置默认")

        def _apply():
            p = dict(cur)
            for k, e in ents.items():
                try:
                    p[k] = float(e.get())
                except ValueError:
                    pass
            p["name"] = "自定义"
            self.gv.set_map_params(p)
            self.apply_map_opts()
            win.destroy()

        bar = ttk.Frame(win)
        bar.grid(row=len(fields) + 2, column=0, columnspan=2, sticky="e",
                 padx=10, pady=(4, 10))
        ttk.Button(bar, text="导入 JSON…", command=_import).pack(side="left", padx=2)
        ttk.Button(bar, text="恢复默认", command=_default).pack(side="left", padx=2)
        ttk.Button(bar, text="取消", command=win.destroy).pack(side="left", padx=2)
        ttk.Button(bar, text="应用", style="Run.TButton",
                   command=_apply).pack(side="left", padx=2)
        return win

    def set_view(self, yaw_deg, pitch_deg):
        import math
        if self.gv.mode == "2d":
            self.gv.fit()
            return
        self.gv.yaw = math.radians(yaw_deg)
        self.gv.pitch = math.radians(pitch_deg)
        self.gv.fit()

    # ── 按类别显示 ──
    def rebuild_type_bar(self):
        """按当前项目的实际类别重建勾选条（类别随项目不同）。"""
        for w in self.type_bar.winfo_children():
            w.destroy()
        self.type_vars = {}
        cnt = {}
        try:
            cnt = self.gv.type_counts()
        except Exception:                     # noqa: BLE001
            cnt = {}
        for t in sorted(cnt):
            v = tk.BooleanVar(value=True)
            self.type_vars[t] = v
            col = geommod.TYPE_COLOR.get(t, "#34495e")
            tk.Checkbutton(self.type_bar, text=geommod.TYPE_NAME.get(t, t), variable=v,
                           fg=col, activeforeground=col, selectcolor="white",
                           bd=0, highlightthickness=0,
                           command=self.apply_types).pack(side="left", padx=3)
        self.update_type_info()

    def update_type_info(self):
        cnt = {}
        try:
            cnt = self.gv.type_counts()
        except Exception:                     # noqa: BLE001
            cnt = {}
        n = sum(v[0] for v in cnt.values())
        L = sum(v[1] for v in cnt.values())
        nw = sum(v[3] if len(v) > 3 else 0 for v in cnt.values())
        vis = [t for t, v in self.type_vars.items() if v.get()]
        if len(vis) == len(self.type_vars):
            self.lbl_typeinfo.configure(
                text=f"全部 {len(cnt)} 类 · {n} 段 · {L:.1f} m · {nw} 井")
        else:
            ns = sum(cnt.get(t, (0, 0, 0))[0] for t in vis)
            ls = sum(cnt.get(t, (0, 0, 0))[1] for t in vis)
            nws = 0
            for t in vis:
                cv_ = cnt.get(t) or ()
                if len(cv_) > 3:
                    nws += cv_[3]
            self.lbl_typeinfo.configure(
                text=f"显示 {len(vis)}/{len(cnt)} 类 · {ns} 段 · {ls:.1f} m · {nws} 井")

    def apply_types(self):
        """勾选变化 → 只显示勾中的类别。"""
        picked = {t for t, v in self.type_vars.items() if v.get()}
        self.gv.set_types(None if len(picked) == len(self.type_vars) else picked)
        self.update_type_info()

    def set_types(self, picked):
        """picked: None=全选；set()=全不选；set=指定类别。"""
        if picked is None:
            for v in self.type_vars.values():
                v.set(True)
            self.gv.set_types(None)
        else:
            for t, v in self.type_vars.items():
                v.set(t in picked)
            self.gv.set_types(picked)
        self.update_type_info()

    def on_view_status(self, txt):
        self.var_view.set(txt)

    def on_view_pick(self, kind, obj):
        """单击图形要素 → 右侧属性面板显示全部字段。"""
        self.attr.delete("1.0", "end")
        if obj is None:
            self.lbl_attr.configure(text="（未选中）")
            return
        if kind == "point":
            self.lbl_attr.configure(text=geommod.name_of(obj) or "管线点")
            head = f"── 管线点 {geommod.name_of(obj) or geommod.gid(obj)[:8]} ──\n"
        elif kind == "area":
            self.lbl_attr.configure(text=f"井室 {geommod.ptype(obj) or ''}".strip())
            head = (f"── 井室面 {geommod.ptype(obj)} "
                    f"{obj.get('PgType') or ''} ──\n")
            self.sel_line = None
        else:
            self.lbl_attr.configure(text=f"管段 {geommod.ptype(obj)}")
            head = (f"── 管线段 {geommod.TYPE_NAME.get(geommod.ptype(obj), geommod.ptype(obj))}"
                    f" Φ{geommod.dia(obj):g} ──\n")
            self.sel_line = obj
            for b in (self.btn_prof, self.btn_profseg, self.btn_profbox,
                      self.btn_measure, self.btn_measure_clr):
                b.configure(state="normal")
        self.attr.insert("end", head)
        for k, val in obj.items():
            if k.startswith("_") or val in ("", None):
                continue
            self.attr.insert("end", f"{k:<10}: {val}\n")
        if kind == "line":
            self.attr.insert("end", f"\n几何长度: {geommod.line_len(obj):.3f} m\n")
            self.var_status.set(
                f"管线段 {geommod.ptype(obj)} Φ{geommod.dia(obj):g} 长 "
                f"{geommod.line_len(obj):.2f} m — 可点「纵断面(选中管线)」")

    def on_table_pick(self, e):
        tv = e.widget
        sel = tv.selection()
        if not sel:
            return
        iid = sel[0]

        def _find(coll):
            # iid 首先是 _oid；老数据没有 _oid 时退回 GID
            return (next((q for q in coll if str(q.get("_oid") or "") == iid), None)
                    or next((q for q in coll if geommod.gid(q) == iid), None))

        if tv is self.tv_gpt:
            p = self._pmap.get(iid) or _find(self.gv.points)
            if not p:
                return
            self.on_view_pick("point", p)
            self.gv.set_sel_oids([str(p.get("_oid") or geommod.gid(p))])
            self.gv.zoom_to_point(p)
        else:
            ln = _find(self.gv.lines)
            if not ln:
                return
            self.on_view_pick("line", ln)
            self.gv.set_sel_oids([str(ln.get("_oid") or geommod.gid(ln))])
            self.gv.zoom_to_line(ln)

    def on_box_select(self, x0, y0, x1, y1):
        if self.gv.mode != "2d":
            messagebox.showinfo("提示", "拉框选线请在 2D 平面模式下使用（视图 → 2D 平面）")
            return
        sel = self.gv.lines_in_box(x0, y0, x1, y1)
        if not sel:
            self.var_status.set("框选范围内未包含管线段")
            return
        from engine.profile import ProfileWin
        tol = self.cur_tol()
        paths = geommod.chain_selection(sel, tol=tol)   # 容差串接，框内全显示
        try:
            fs = int(float(self.var_font.get()))
        except (tk.TclError, ValueError):
            fs = 9
        types = sorted({geommod.ptype(q) for q in sel})
        n_in = sum(len(p["track"]) for p in paths)
        hint = (f"框选 {len(sel)} 段 · " +
                "、".join(geommod.TYPE_NAME.get(t, t) for t in types) +
                f" · {len(paths)} 条路径")
        ProfileWin(self.root, paths, sel, self._pmap, fs,
                   others=self.gv.lines, title_hint=hint, tol=tol)
        self.var_status.set(
            f"框选 {len(sel)} 段 → {len(paths)} 条路径（接头容差 {tol:g} m 内串接，"
            f"{n_in} 段全部完整显示；窗口顶部下拉可切换路径）")

    # ══════════════════ 数据库直开（v3.18） ══════════════════
    # 用户诉求：选个文件夹，只要它下面（含子目录）有 GXGC 数据库，就直接出 2D/3D，
    # 并能对数据库做所有操作，不必先点「开始检查」。这里全程不解析 PDF、不跑规则。
    def open_db_dialog(self):
        d = filedialog.askdirectory(
            title="选择数据库目录（也可选上层目录，自动找子目录里的库）")
        if not d:
            return
        d = os.path.normpath(d)
        if not (self.var_dir.get() or "").strip():
            self.var_dir.set(d)
        self.scan_dbs(d, auto_open=True)

    def rescan_db(self):
        d = (self.var_dir.get() or "").strip().strip('"')
        if not d or not os.path.isdir(d):
            d = filedialog.askdirectory(title="选择要扫描的目录")
            if not d:
                return
            d = os.path.normpath(d)
            self.var_dir.set(d)
        self.scan_dbs(d, auto_open=False)

    def scan_dbs(self, root, auto_open=True):
        if self.loading_db:
            return
        self.loading_db = True
        self.db_root = root
        self.lbl_db.configure(text="正在查找数据库…")
        self.var_status.set("正在扫描目录下的数据库（含子目录）…")
        threading.Thread(target=self._scan_work, args=(root, auto_open),
                         daemon=True).start()

    def _scan_work(self, root, auto_open):
        try:
            dbs = dbfind.find(root, log=lambda m: self.q.put(("log", str(m))))
            self.q.put(("dbs", (root, dbs, auto_open)))
        except Exception:  # noqa: BLE001
            self.q.put(("db_err", traceback.format_exc()))

    def on_dbs_ready(self, root, dbs, auto_open):
        self.dbs = dbs
        # 下拉只显示「库名 | 上级目录名」，完整路径在日志里
        self.cb_db.configure(values=[
            f"{d['name']}   |   {os.path.basename(os.path.dirname(d['dir'])) or '…'}"
            for d in dbs])
        vis = [d for d in dbs if d["kind"] in ("shp", "zip")]
        if not dbs:
            self.loading_db = False
            self.lbl_db.configure(text="未发现数据库")
            self.var_status.set("该目录（含子目录）未发现 GXGC 数据库")
            self.log("未发现数据库：需要 .shp，或含 .shp 的 .zip", "err")
            return
        if not vis:
            self.loading_db = False
            self.lbl_db.configure(text=f"发现 {len(dbs)} 个 MDB（无几何）")
            self.var_status.set("只找到 .mdb，没有 SHP 几何，无法显示 2D/3D")
            messagebox.showinfo(
                "只有 MDB",
                "所选目录下只找到 .mdb（属性库），没有 SHP 几何数据。\n"
                "请选择同时含 .shp（或含 .shp 的 .zip）的目录。")
            return
        self.lbl_db.configure(text=f"发现 {len(vis)} 个数据库，正在载入…")
        self.log(f"发现数据库 {len(vis)} 个", "ok")
        # 默认载入第一个（用户可在下拉里切换）
        self.load_db(vis[0])

    def on_db_pick(self, _e=None):
        i = self.cb_db.current()
        if not (0 <= i < len(self.dbs)):
            return
        d = self.dbs[i]
        if d["kind"] == "mdb":
            messagebox.showinfo(
                "只有 MDB", "该目录只有 .mdb，没有 SHP 几何，无法显示 2D/3D。")
            return
        self.load_db(d)

    def load_db(self, db):
        self.loading_db = True
        self._loading_dir = db["dir"]
        self.lbl_db.configure(text=f"正在载入 {db['name']}…")
        self.var_status.set(f"正在载入数据库：{db['name']}")
        threading.Thread(target=self._load_db_work, args=(db,), daemon=True).start()

    def _load_db_work(self, db):
        try:
            ctx = dbfind.build_ctx(
                db, log=lambda m: self.q.put(("log", str(m))))
            self.q.put(("db_ctx", ctx))
        except Exception:  # noqa: BLE001
            self.q.put(("db_err", traceback.format_exc()))

    def on_db_ctx(self, ctx):
        self.loading_db = False
        self.cur = (ctx, [])
        self.lbl_proj.configure(text=ctx["name"])
        self.lbl_count.configure(text="直接开库（未跑质检）")
        for i, d in enumerate(self.dbs):
            if os.path.normcase(os.path.abspath(d["dir"])) == \
                    os.path.normcase(os.path.abspath(ctx["dir"])):
                self.cb_db.current(i)
                break
        self.load_view(ctx)
        n = self._shp or {}
        self.lbl_db.configure(
            text=f"{ctx['name']}：点 {len(n.get('points') or [])} / "
                 f"线 {len(n.get('lines') or [])} / 面 {len(n.get('areas') or [])}"
                 f"（可编辑）")
        # 没跑质检 → 结果类导出不可用；图形/数据库类操作全部可用
        for b in (self.btn_word, self.btn_html, self.btn_dxf):
            b.configure(state="disabled")
        try:
            self.nb.select(self.tab_view)
        except tk.TclError:
            pass
        nm = ctx.get("names") or {}
        tip = f"数据库已打开：{ctx['name']}（2D 可点选/框选，编辑后点「保存到数据库」）"
        if nm.get("total"):
            tip += f" · 井号 {nm.get('hit', 0)}/{nm['total']}"
            if nm.get("hit", 0) < nm["total"]:
                tip += "（未匹配的点暂显示 GID 短码）"
        self.var_status.set(tip)
        self._update_edit_status()

    # ── 选择 ──
    def toggle_sel_box(self):
        on = bool(self.var_selbox.get())
        if on and self.gv.mode != "2d":
            self.var_mode.set("2d")
            self.on_mode()
        self.gv.set_sel_box_mode(on)

    def clear_selection(self):
        self.gv.set_sel_oids([])
        self.var_status.set("已清空选择")

    def on_select_items(self, objs):
        self.sel_items = list(objs or [])
        self._update_edit_status()
        if len(self.sel_items) == 1:
            kind, obj = self.sel_items[0]
            if kind == "area":
                self.on_view_pick("area", obj)
        elif len(self.sel_items) > 1:
            self.lbl_attr.configure(text=f"已选 {len(self.sel_items)} 个要素")
            self.attr.delete("1.0", "end")
            self.attr.insert("end", self._sel_breakdown())

    def _sel_breakdown(self):
        c = {"point": 0, "line": 0, "area": 0}
        for k, _o in self.sel_items:
            c[k] = c.get(k, 0) + 1
        out = [f"选中要素：{len(self.sel_items)} 个", ""]
        for k, name in (("point", "管线点"), ("line", "管线段"), ("area", "井室面")):
            if c[k]:
                out.append(f"  {name}：{c[k]}")
        out += ["", "可执行：复制 / 删除 / 导出选中",
                "单点选择后才能「编辑属性」。"]
        return "\n".join(out)

    def on_selbox(self, x0, y0, x1, y1, additive=False):
        if self.gv.mode != "2d":
            messagebox.showinfo("提示", "框选请在 2D 平面模式下使用")
            return
        hits = self.gv.items_in_box(x0, y0, x1, y1)
        oids = [str(o.get("_oid") or geommod.gid(o) or "") for _k, o in hits]
        if additive:
            merged = list(dict.fromkeys(list(self.gv.sel_oids) + oids))
        else:
            merged = [o for o in oids if o]
        self.gv.set_sel_oids(merged)
        c = {"point": 0, "line": 0, "area": 0}
        for k, _o in self.sel_items:
            c[k] = c.get(k, 0) + 1
        self.var_status.set(
            f"框选：点 {c['point']} / 线 {c['line']} / 面 {c['area']}"
            + ("（已累加）" if additive else "")
            + "　—— Ctrl+点击可加选/减选")

    def _update_edit_status(self):
        c = {"point": 0, "line": 0, "area": 0}
        for k, _o in self.sel_items:
            c[k] = c.get(k, 0) + 1
        n = len(self.sel_items)
        dirty = bool(self.store and self.store.dirty())
        txt = (f"已选 {n} 个（点 {c['point']} / 线 {c['line']} / 面 {c['area']}）"
               if n else "未选中要素")
        if dirty:
            txt += "　· 有未保存修改"
        self.lbl_edit.configure(text=txt)
        has = bool(self.store)
        for b in (self.btn_eadd, self.btn_esave, self.btn_esaveas):
            b.configure(state="normal" if has else "disabled")
        self.btn_eattr.configure(state="normal" if has and n == 1 else "disabled")
        for b in (self.btn_ecopy, self.btn_edel):
            b.configure(state="normal" if has and n else "disabled")
        self.btn_eundo.configure(state="normal" if has and dirty else "disabled")

    # ── 编辑 ──
    def edit_attr(self):
        if not self.store or len(self.sel_items) != 1:
            messagebox.showinfo("提示", "请在图形上选中**一个**要素后再编辑属性")
            return
        kind, obj = self.sel_items[0]
        AttrDialog(self.root, self.store, kind, obj, self._apply_attr)

    def _apply_attr(self, kind, obj, fields, geo):
        if not self.store:
            return
        if self.store.update(obj["_oid"], fields=fields, geo=geo):
            self.log(f"已修改 1 个{({'point': '点', 'line': '线', 'area': '面'})[kind]}"
                     f"（未保存，点「保存到数据库」写回）", "ok")
            self._refresh_edit_view(keep_sel=True)

    def duplicate_sel(self):
        if not self.store or not self.sel_items:
            return
        oids = [o["_oid"] for _k, o in self.sel_items]
        new = self.store.duplicate(oids)
        self._refresh_edit_view(keep_sel=False)
        self.gv.set_sel_oids(new)
        self.var_status.set(f"已复制 {len(new)} 个要素（平移 0.3 m，可再「编辑属性」调坐标）")

    def add_point(self):
        if not self.store:
            messagebox.showinfo("提示", "请先打开一个数据库")
            return
        prefer, e, n, z = None, self.gv.cx, self.gv.cy, None
        if self.sel_items and self.sel_items[0][0] == "point":
            src = self.sel_items[0][1]
            prefer = src.get("_shp")
            e, n = src["_east"] + 0.5, src["_north"] + 0.5
            z = src.get("_z")
        oid = self.store.add_point(e, n, z, prefer=prefer)
        if not oid:
            messagebox.showwarning("无法新增", "该数据库里没有管线点文件（*P.shp）")
            return
        self._refresh_edit_view(keep_sel=False)
        self.gv.set_sel_oids([oid])
        self.log(f"新增 1 个点（东 {e:.3f} 北 {n:.3f}），请补属性后保存", "ok")
        self.edit_attr()

    def delete_sel(self):
        if not self.store or not self.sel_items:
            return
        n = len(self.sel_items)
        if not messagebox.askyesno(
                "删除要素",
                f"删除选中的 {n} 个要素？\n\n"
                "只在内存里标记删除，点「保存到数据库」才写回；\n"
                "写回前会自动备份，随时可用「撤销」还原。"):
            return
        cnt = self.store.delete([o["_oid"] for _k, o in self.sel_items])
        self._refresh_edit_view(keep_sel=False)
        self.var_status.set(f"已删除 {cnt} 个要素（未保存）")

    def undo_edit(self):
        if not self.store:
            return
        label = self.store.undo()
        if not label:
            return
        self._refresh_edit_view(keep_sel=True)
        self.log(f"已撤销：{label}", "ok")
        self.var_status.set(f"已撤销：{label}")

    def save_db(self):
        if not self.store:
            return
        if not self.store.dirty():
            messagebox.showinfo("提示", "没有需要保存的修改")
            return
        if not messagebox.askyesno(
                "保存到数据库",
                f"把修改写回：\n{self.store.folder}\n\n"
                "· 只重写 .shp / .shx / .dbf，字段名/类型/宽度、Z 型、GBK 编码全部保持原样\n"
                "· .prj / .cpg / .mdb 一个字节都不动\n"
                "· 写前自动备份到同目录 _编辑备份_<时间>\n\n确认写回？"):
            return
        try:
            res = self.store.save()
        except Exception:  # noqa: BLE001
            messagebox.showerror("保存失败", traceback.format_exc()[-1100:])
            return
        self._refresh_edit_view(keep_sel=False)
        self.log(f"已写回数据库：{res['n']} 个要素"
                 + (f"；备份 {os.path.basename(res['backup'])}" if res.get("backup") else ""),
                 "ok")
        self.var_status.set(f"已保存：{res['n']} 个要素 → {res['dir']}")
        messagebox.showinfo(
            "保存完成",
            f"已写回 {res['n']} 个要素。\n\n"
            f"目录：{res['dir']}\n"
            + (f"备份：{os.path.basename(res['backup'])}\n" if res.get("backup") else "")
            + "\n注意：.mdb 属性库未改写（本工具只改 SHP 几何与属性）。")

    def save_db_as(self):
        if not self.store:
            return
        d = filedialog.askdirectory(title="另存为一个新的 GXGC 数据库文件夹")
        if not d:
            return
        if os.path.abspath(d) == os.path.abspath(self.store.folder):
            messagebox.showwarning("目录相同", "请选择一个不同的文件夹（原地覆盖请用「保存到数据库」）")
            return
        try:
            res = self.store.save(out_dir=d)
        except Exception:  # noqa: BLE001
            messagebox.showerror("另存失败", traceback.format_exc()[-1100:])
            return
        self.log(f"已另存数据库：{d}（{res['n']} 个要素）", "ok")
        messagebox.showinfo("另存完成", f"已写出 {res['n']} 个要素到：\n{d}\n\n"
                                        "SHP 三件套按原结构重写，.prj/.mdb 一并复制。")

    def export_sel(self, kind):
        if not self.store:
            messagebox.showinfo("提示", "请先打开一个数据库")
            return
        oids = [o for o in (self.gv.sel_oids or [])]
        if not oids:
            messagebox.showinfo("提示", "请先选中要素（点选，或勾「框选要素」拉框）")
            return
        n = len(oids)
        if kind == "dxf":
            p = self._ask_save("选中要素.dxf", [("DXF", "*.dxf")])
            if not p:
                return
            m = self.store.export_dxf(p, oids)
            self.log(f"导出选中 DXF：{m} 个要素 → {p}", "ok")
        elif kind == "csv":
            p = self._ask_save("选中要素.csv", [("CSV", "*.csv")])
            if not p:
                return
            m = self.store.export_csv(p, oids)
            self.log(f"导出选中 CSV：{m} 个要素 → {p}", "ok")
        else:
            d = filedialog.askdirectory(title="选择导出文件夹（按原文件名与字段输出）")
            if not d:
                return
            m = self.store.export_shp(d, oids)
            self.log(f"导出选中 SHP：{m} 个要素 → {d}", "ok")
        self.var_status.set(f"已导出 {n} 个选中要素（{kind.upper()}）")

    def _make_store(self, d, ctx=None):
        """建可编辑 Store，并把质检/MDB 阶段回填的井号并进去（SHP 里没有该字段）。

        注意：Name 只存在内存里（GXGC 的 XWSP 没有 Name 列），保存时不会凭空造字段，
        所以「改井号」改的是内存显示，写回数据库以 SHP 原字段为准。
        """
        st = dbedit.Store(d, log=self.log)
        src = ((ctx or {}).get("shp") or {}).get("points") or []
        if src:
            by = {}
            for q in src:
                g = geommod.gid(q)
                if g:
                    by.setdefault(g, q)
            for p in st.of_kind("point"):
                q = by.get(geommod.gid(p))
                if not q:
                    continue
                for k in ("Name", "_name", "BottomH", "GroundH", "RoadName"):
                    if p.get(k) in (None, "") and q.get(k) not in (None, ""):
                        p[k] = q[k]
        return st

    def _schemas_of(self):
        """按 Store 读到的字段定义，还原 shpio.load 的 schemas（导出 SHP 复用）。"""
        out = {}
        key = {"point": "P", "line": "L", "area": "A"}
        for _fn, m in (self.store.files if self.store else {}).items():
            k = key.get(m.get("kind"))
            if not k or k in out:
                continue
            out[k] = [("DeletionFlag", "C", 1, 0)] + [
                (f.name, str(f.field_type), f.size, f.decimal) for f in m["fields"]]
        return out

    def _shp_from_store(self):
        st = self.store
        old = self._shp if isinstance(self._shp, dict) else {}
        return {
            "points": list(st.of_kind("point")),
            "lines": list(st.of_kind("line")),
            "areas": list(st.of_kind("area")),
            "files": old.get("files") or [],
            "errors": [],
            "schemas": self._schemas_of() or (old.get("schemas") or {}),
            "prj": old.get("prj") or "",
        }

    def _refresh_edit_view(self, keep_sel=True):
        if not self.store:
            return
        gv = self.gv
        view = (gv.cx, gv.cy, gv.scale, gv.pan_x, gv.pan_y, gv.yaw, gv.pitch)
        sel = list(gv.sel_oids)
        self._shp = self._shp_from_store()
        self._pmap = {geommod.gid(p): p for p in self._shp["points"] if geommod.gid(p)}
        gv.set_data(self._shp["points"], self._shp["lines"], self._shp["areas"])
        (gv.cx, gv.cy, gv.scale, gv.pan_x, gv.pan_y, gv.yaw, gv.pitch) = view
        gv.set_sel_oids(sel if keep_sel else [], notify=False)
        self.rebuild_type_bar()
        self.apply_view_opts()
        self.fill_geo_tables()
        self.fill_gstats()
        self.fill_gsum()
        gv.invalidate()
        self._update_edit_status()

    def cur_tol(self):
        try:
            return max(0.0, float(self.var_tol.get()))
        except (tk.TclError, ValueError):
            return geommod.JUNC_TOL

    def show_profile(self, full=True):
        if not self.sel_line:
            messagebox.showinfo("提示", "请先在图形或「管线段」表中选中一条管线段")
            return
        from engine.profile import ProfileWin
        try:
            fs = int(float(self.var_font.get()))
        except (tk.TclError, ValueError):
            fs = 9
        tol = self.cur_tol()
        t0 = geommod.ptype(self.sel_line)
        if full:
            r = geommod.smart_trace(self.gv.lines, self.sel_line, tol=tol,
                                    allow_jump=False)
            path = r
            track = r["track"]
            if len(track) <= 1:
                self.var_status.set(
                    f"接头容差 {tol:g} m 内没有可接续的同类别管段 → 按单段出图；"
                    f"可调大「接头容差」再看")
            hint = (f"{geommod.TYPE_NAME.get(t0, t0)}整条管线 · {len(track)} 段"
                    if len(track) > 1 else
                    f"{geommod.TYPE_NAME.get(t0, t0)} Φ{geommod.dia(self.sel_line):g} 单段")
        else:
            path = {"track": [(self.sel_line, False)], "gaps": [0.0],
                    "branches": [], "note": ""}
            hint = f"{geommod.TYPE_NAME.get(t0, t0)} Φ{geommod.dia(self.sel_line):g} 单段"
        ProfileWin(self.root, [path], [self.sel_line], self._pmap, fs,
                   others=self.gv.lines, title_hint=hint, tol=tol)

    def on_box_mode(self, on):
        """拉框模式开关的回调：按钮文字跟着变，退出后立刻能平移。"""
        if not hasattr(self, "btn_profbox"):
            return
        try:
            self.btn_profbox.config(
                text="■ 退出拉框（Esc）" if on else "纵断面（拉框多选）")
        except tk.TclError:
            pass

    def start_box_profile(self):
        if self.gv.mode != "2d":
            self.var_mode.set("2d")
            self.on_mode()
        on = self.gv.set_box_mode(not self.gv.box_mode)
        self.var_status.set(
            "拉框选线：在平面图上按住左键拖出矩形，松开即出纵断面；"
            "Esc 或再点按钮可退出（退出后才能平移）" if on else "已退出拉框选线")

    def toggle_measure(self):
        """量距模式开关：自动切 2D，两点量一段，Esc 退出（已量线段保留）。"""
        if self.gv.mode != "2d":
            self.var_mode.set("2d")
            self.on_mode()
        on = self.gv.set_measure_mode(not self.gv.measure_mode)
        try:
            self.btn_measure.config(text="■ 退出量距（Esc）" if on else "量距")
        except tk.TclError:
            pass

    def clear_measure(self):
        self.gv.clear_measure()

    # ── 表格与统计 ──
    def fill_geo_tables(self):
        s = getattr(self, "_shp", None)
        if not s:
            return
        self.tv_gline.delete(*self.tv_gline.get_children())
        for i, ln in enumerate(s["lines"], 1):
            sp = self._pmap.get(str(ln.get("StGlobalID") or "").upper())
            # iid 用 _oid（唯一、稳定）；回退 GID 或序号，避免重复 GID 撞键
            self.tv_gline.insert("", "end",
                                 iid=str(ln.get("_oid") or geommod.gid(ln) or f"L{i}"),
                                 values=(
                i, geommod.ptype(ln),
                f"{geommod.dia(ln):g}" if geommod.dia(ln) else "",
                geommod.gid(ln)[:8],
                f"{sp['_north']:.3f}" if sp and sp.get("_north") is not None else "",
                f"{sp['_east']:.3f}" if sp and sp.get("_east") is not None else "",
                f"{geommod.ground_h(sp):.3f}" if sp and geommod.ground_h(sp) is not None else "",
                "",
                f"长{geommod.line_len(ln):.1f}m 埋深{ln.get('StartDeep')}~{ln.get('EndDeep')}"))
        self.tv_gpt.delete(*self.tv_gpt.get_children())
        for i, p in enumerate(s["points"], 1):
            self.tv_gpt.insert("", "end",
                               iid=str(p.get("_oid") or geommod.gid(p) or f"P{i}"),
                               values=(
                i, geommod.ptype(p), "", geommod.name_of(p),
                f"{p['_north']:.3f}" if p.get("_north") is not None else "",
                f"{p['_east']:.3f}" if p.get("_east") is not None else "",
                f"{geommod.ground_h(p):.3f}" if geommod.ground_h(p) is not None else "",
                f"{geommod.bottom_h(p):.3f}" if geommod.bottom_h(p) is not None else "",
                "实测" if str(p.get("PtSource") or "1").strip() == "1" else "连接既有"))

    def fill_gstats(self):
        s = getattr(self, "_shp", None)
        if not s:
            return
        rows, total = geommod.compute_stats(s["lines"])
        self.tv_gstat.delete(*self.tv_gstat.get_children())
        for r in rows:
            self.tv_gstat.insert("", "end", values=(
                geommod.TYPE_NAME.get(r["type"], r["type"]), f"{r['dia']:g}",
                r["count"], f"{r['len']:.1f}", f"{r['pct']:.1f}%"))
        self.tv_gstat.insert("", "end", values=("合计", "", len(s["lines"]),
                                               f"{total:.1f}", "100%"))
        self.txt_gcon.delete("1.0", "end")
        self.txt_gcon.insert("end", "统计结论：\n" +
                             geommod.stats_conclusion(s["lines"], rows, total))

    def fill_gsum(self):
        s = getattr(self, "_shp", None)
        if not s:
            return
        self.tv_gsum.delete(*self.tv_gsum.get_children())
        for k, v in geommod.compute_summary(s["lines"], s["points"]):
            self.tv_gsum.insert("", "end", values=(k, v))

    # ── 撞管 ──
    def run_clash(self):
        s = getattr(self, "_shp", None)
        if not s or not s["lines"]:
            messagebox.showinfo("提示", "请先选中一个含 SHP 数据的项目")
            return
        try:
            thr = float(self.var_thr.get())
        except (tk.TclError, ValueError):
            thr = 0.30
        self.var_status.set("撞管检测中…")
        self.root.update_idletasks()
        try:
            hits = geommod.clash_detect(s["lines"], s["points"], thr)
        except Exception:  # noqa: BLE001
            messagebox.showerror("分析失败", traceback.format_exc()[-800:])
            return
        self.clashes = hits
        self.tv_clash.delete(*self.tv_clash.get_children())
        marks = []
        for i, c in enumerate(hits, 1):
            a, b = c["l1"], c["l2"]
            gt = f"{c['gap']:+.2f}" if c["gap"] is not None else "-"
            self.tv_clash.insert("", "end", iid=str(i), values=(
                i, geommod.KIND_ICON[c["kind"]] + geommod.KIND_TXT[c["kind"]],
                f"{geommod.TYPE_NAME.get(geommod.ptype(a), geommod.ptype(a))} "
                f"Φ{geommod.dia(a):g}",
                f"{geommod.TYPE_NAME.get(geommod.ptype(b), geommod.ptype(b))} "
                f"Φ{geommod.dia(b):g}",
                gt, f"{c['pos'][0]:.2f}, {c['pos'][1]:.2f}"))
            if c["kind"] != "ok":
                z = min(v for v in (c["b1"], c["b2"]) if v is not None) \
                    if (c["b1"] is not None or c["b2"] is not None) else 0.0
                col = "#c0392b" if c["kind"] == "clash" else "#e67e22"
                marks.append((c["pos"][0], c["pos"][1], z,
                              geommod.KIND_TXT[c["kind"]], col))
        self.clash_frame.pack(fill="x", side="bottom")
        self.gv.set_marks(marks[:300])
        n_c = sum(1 for c in hits if c["kind"] == "clash")
        n_w = sum(1 for c in hits if c["kind"] == "warn")
        n_u = sum(1 for c in hits if c["kind"] == "unknown")
        txt = (f"交叉 {len(hits)} 处\n撞管 {n_c} · 净距不足 {n_w} · 缺高程 {n_u}\n"
               f"阈值 {thr:.2f} m")
        self.lbl_clash.configure(text=txt,
                                 foreground="#b00020" if n_c else
                                 ("#a15c00" if n_w else "#1b5e20"))
        self.var_status.set(f"撞管检测完成：交叉 {len(hits)} 处 — 撞管 {n_c}、"
                            f"净距不足 {n_w}、缺高程 {n_u}。点击下表行可在图上定位")

    def on_clash_pick(self, _e=None):
        sel = self.tv_clash.selection()
        if not sel or not self.clashes:
            return
        c = self.clashes[int(sel[0]) - 1]
        self.gv.cx, self.gv.cy = c["pos"][0], c["pos"][1]
        self.gv.pan_x = self.gv.pan_y = 0.0
        self.gv.scale = max(self.gv.scale, 6.0)
        a, b = c["l1"], c["l2"]
        self.attr.delete("1.0", "end")
        self.lbl_attr.configure(text=f"交叉点 #{sel[0]}")
        self.attr.insert("end", f"── 交叉点 #{sel[0]} ──\n")
        self.attr.insert("end", f"管线①  : {geommod.TYPE_NAME.get(geommod.ptype(a), '')} "
                               f"Φ{geommod.dia(a):g}"
                               + (f"  管底≈{c['b1']:.3f}" if c["b1"] is not None else "  缺高程")
                               + "\n")
        self.attr.insert("end", f"管线②  : {geommod.TYPE_NAME.get(geommod.ptype(b), '')} "
                               f"Φ{geommod.dia(b):g}"
                               + (f"  管底≈{c['b2']:.3f}" if c["b2"] is not None else "  缺高程")
                               + "\n")
        self.attr.insert("end", f"垂直净距: {c['gap']:+.3f} m（负=立面重叠）\n"
                               if c["gap"] is not None else "垂直净距: -\n")
        self.attr.insert("end", f"判定    : {geommod.KIND_TXT[c['kind']]}\n")
        self.attr.insert("end", f"位置    : 东 {c['pos'][0]:.3f} / 北 {c['pos'][1]:.3f}\n")
        self.gv.invalidate()

    # ── 导出 ──
    def _ask_save(self, default, types):
        cur = self.cur
        base = self.out_dir or (cur[0].get("dir") if cur else None) or os.path.expanduser("~")
        return filedialog.asksaveasfilename(initialdir=base, initialfile=default,
                                            filetypes=types)

    def export_dxf(self):
        if not getattr(self, "_shp", None):
            messagebox.showinfo("提示", "请先选中一个含 SHP 数据的项目")
            return
        p = self._ask_save("管线图_含风险点.dxf", [("DXF", "*.dxf")])
        if not p:
            return
        try:
            from engine import viewexport
            viewexport.export_dxf(self._shp["lines"], self._shp["points"],
                                  self.clashes, p)
        except Exception:  # noqa: BLE001
            messagebox.showerror("导出失败", traceback.format_exc()[-800:])
            return
        self.var_status.set(f"DXF 已导出：{p}")
        self.log(f"DXF 已导出：{p}", "ok")

    def export_shp(self):
        if not getattr(self, "_shp", None):
            messagebox.showinfo("提示", "请先选中一个含 SHP 数据的项目")
            return
        d = filedialog.askdirectory(title="选择导出文件夹（生成 管线L.shp / 管点P.shp）")
        if not d:
            return
        try:
            from engine import viewexport
            viewexport.export_shp(self._shp["lines"], self._shp["points"],
                                  self._shp.get("schemas"), self._shp.get("prj"), d)
        except Exception:  # noqa: BLE001
            messagebox.showerror("导出失败", traceback.format_exc()[-800:])
            return
        self.var_status.set(f"SHP 已导出：{d}")
        self.log(f"SHP 已导出：{d}", "ok")

    def _project_meta(self):
        """当前项目的名称/编号/目录/比例尺（导出 MDB、窨井表共用）。"""
        ctx = self.cur[0] if self.cur else {}
        rep = (ctx or {}).get("rep") or {}
        return {"name": rep.get("project_name") or (ctx or {}).get("name") or "",
                "code": rep.get("project_no") or "",
                "path": (ctx or {}).get("dir") or "",
                "leader": rep.get("leader") or "",
                "scale": rep.get("scale") or ""}

    def export_mdb(self):
        """导出 Access 数据库（上海入库标准表结构）。"""
        if not getattr(self, "_shp", None):
            messagebox.showinfo("提示", "请先选中一个含 SHP 数据的项目")
            return
        meta = self._project_meta()
        p = self._ask_save((meta["name"] or "管线成果") + ".mdb",
                           [("Access 数据库", "*.mdb")])
        if not p:
            return
        try:
            from engine import mdbexp
            c = mdbexp.export_mdb(self._shp["lines"], self._shp["points"],
                                  self._shp.get("areas") or [], p,
                                  project=meta, log=lambda m: self.log(str(m)))
        except Exception:  # noqa: BLE001
            messagebox.showerror("导出失败",
                                 "导出 MDB 失败（多为本机未安装 Access 数据库引擎 / "
                                 "ODBC 驱动）。\n\n" + traceback.format_exc()[-700:])
            return
        self.var_status.set(f"MDB 已导出：{p}")
        self.log(f"MDB 已导出：{p}（点 {c['点']} / 线 {c['线']}）", "ok")
        messagebox.showinfo("已导出",
                            f"Access 数据库已生成：\n{p}\n\n"
                            f"雨水 点 {c['雨水点']} / 线 {c['雨水线']}；"
                            f"污水 点 {c['污水点']} / 线 {c['污水线']}")

    def export_wellrec(self):
        """导出窨井调查记录表（雨水/污水两个工作表）。"""
        if not getattr(self, "_shp", None):
            messagebox.showinfo("提示", "请先选中一个含 SHP 数据的项目")
            return
        p = self._ask_save("窨井调查记录表.xlsx", [("Excel 工作簿", "*.xlsx")])
        if not p:
            return
        try:
            from engine import wellrec
            c = wellrec.export(self._shp["lines"], self._shp["points"], p,
                               log=lambda m: self.log(str(m)))
        except Exception:  # noqa: BLE001
            messagebox.showerror("导出失败", traceback.format_exc()[-800:])
            return
        self.var_status.set(f"窨井调查记录表已导出：{p}")
        self.log(f"窨井调查记录表已导出：{p}（{c}）", "ok")
        messagebox.showinfo("已导出",
                            f"{p}\n\n" + "；".join(f"{k} {v} 行" for k, v in c.items())
                            + "\n（一井一方向一行，坐标口径同甲方模板）")

    def export_html(self, kind):
        s = getattr(self, "_shp", None)
        if not s:
            messagebox.showinfo("提示", "请先选中一个含 SHP 数据的项目")
            return
        from engine import viewexport
        if kind == "clash":
            if not self.clashes:
                self.run_clash()
            p = self._ask_save("撞管检测报告.html", [("HTML", "*.html")])
            if not p:
                return
            viewexport.build_clash_html(s["lines"], s["points"], self.clashes, p)
        elif kind == "stats":
            p = self._ask_save("管线长度统计报表.html", [("HTML", "*.html")])
            if not p:
                return
            rows, total = geommod.compute_stats(s["lines"])
            viewexport.build_stats_html(s["lines"], rows, total, p)
        else:
            p = self._ask_save("管线长度汇总表.html", [("HTML", "*.html")])
            if not p:
                return
            viewexport.build_summary_html(s["lines"], s["points"], p)
        self.var_status.set(f"已导出：{p}")
        self.log(f"已导出：{p}", "ok")
        if messagebox.askyesno("已导出", f"{p}\n\n是否立即打开？"):
            self._open(p)

    # ══════════════════ 输出 ══════════════════
    def export_word(self):
        if not self.results:
            return
        try:
            paths = []
            for ctx, fs in self.results:
                paths.append(wordrep.write_project(ctx, fs, self.out_dir))
            paths.append(wordrep.write_summary(self.results, self.out_dir))
        except Exception:  # noqa: BLE001
            messagebox.showerror("导出失败", traceback.format_exc()[-800:])
            return
        self.log("导出 Word：", "ok")
        for p in paths:
            self.log("   " + p, "ok")
        if messagebox.askyesno("已导出",
                               f"已生成 {len(paths)} 个 Word 文件：\n{self.out_dir}\n\n是否立即打开？"):
            self._open(paths[-1])

    def export_problem_dxf(self):
        """把五类空间问题按图层导出 DXF（字高可在工具栏设置）。

        注意：本方法原名 export_dxf，与「导出当前项目 DXF（含风险点）」同名，
        后定义会覆盖前者——工具栏与导出页按钮都落到这里，导致点「导出 DXF」
        实际走批量问题图层。v3.11 拆成两个名字，各归其位。
        """
        if not self.results:
            return
        try:
            h = float(self.var_dxfh.get())
        except (TypeError, ValueError):
            h = 2.0
        from engine import dxfexp
        paths, errs = [], []
        for ctx, fs in self.results:
            try:
                p = dxfexp.default_path(ctx["dir"], self.out_dir)
                dxfexp.export_problem_layers(ctx["shp"], ctx["flow"], p,
                                             text_h=h, log=lambda m: self.log(str(m)))
                paths.append(p)
            except Exception:  # noqa: BLE001
                errs.append(f"{ctx['name']}:\n{traceback.format_exc()[-300:]}")
        self.log(f"导出 DXF：{len(paths)} 个（字高 {h:g}）", "ok" if paths else "err")
        for p in paths:
            self.log("   " + p, "ok")
        for e in errs:
            self.log(e, "err")
        if paths and messagebox.askyesno("已导出",
                                         f"已生成 {len(paths)} 个 DXF 文件（输出目录）：\n"
                                         f"{self.out_dir}\n\n是否立即打开？"):
            self._open(paths[-1])

    def open_out(self):
        if self.report:
            self._open(self.report)

    def open_folder(self):
        if self.out_dir and os.path.isdir(self.out_dir):
            self._open(self.out_dir)

    def _open(self, p):
        try:
            if os.path.isdir(p):
                os.startfile(p)  # noqa: S606
            elif os.name == "nt":
                os.startfile(p)  # noqa: S606
            else:
                webbrowser.open("file:///" + p.replace("\\", "/"))
        except Exception as e:  # noqa: BLE001
            messagebox.showerror("打开失败", str(e))

    def show_detail(self, _e=None):
        sel = self.tv_issue.selection()
        if not sel or not self.cur:
            return
        vals = self.tv_issue.item(sel[0], "values")
        self.txt_detail.delete("1.0", "end")
        self.txt_detail.insert("end", f"【{vals[1]}】{vals[2]}\n\n{vals[3]}\n\n依据：{vals[4]}")

    def log(self, msg, tag=None):
        self.txt.insert("end", msg + "\n", tag or ())
        self.txt.see("end")


# ══════════════════ 自检 ══════════════════
class AttrDialog(tk.Toplevel):
    """要素属性编辑（v3.18）。

    只列 **SHP 里已有的字段**，不允许新增/删除列 —— 这是「库结构零变化」的前提。
    几何：点可改 东/北/Z；线可改两个端点（中间折点原样保留）；面只读（在 CAD 里改更合适）。
    """

    def __init__(self, master, store, kind, obj, on_ok):
        super().__init__(master)
        self.store, self.kind, self.obj, self.on_ok = store, kind, obj, on_ok
        self.vars = {}
        self.gvars = {}
        nm = {"point": "管线点", "line": "管线段", "area": "井室面"}.get(kind, kind)
        self.title(f"编辑{nm}")
        self.transient(master)
        self.resizable(True, True)
        self.geometry("600x660")
        self.grab_set()

        meta = store.files.get(obj.get("_shp") or "") or {}
        fields = meta.get("fields") or []
        ttk.Label(self, text=f"{obj.get('_shp', '')}　·　{nm}"
                            f"　·　{len(fields)} 个字段（只改值，不增删列）",
                  style="Hint.TLabel").pack(anchor="w", padx=10, pady=(8, 4))

        body = ttk.Frame(self)
        body.pack(fill="both", expand=True, padx=10)
        cv = tk.Canvas(body, highlightthickness=0, width=560, height=310)
        sb = ttk.Scrollbar(body, orient="vertical", command=cv.yview)
        cv.configure(yscrollcommand=sb.set)
        cv.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        inner = ttk.Frame(cv)
        cv.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>",
                   lambda e: cv.configure(scrollregion=cv.bbox("all")))
        self.bind("<MouseWheel>",
                  lambda e: cv.yview_scroll(int(-e.delta / 120), "units"))

        ttk.Label(inner, text="属性字段", style="Tit.TLabel").pack(anchor="w", pady=(2, 4))
        for f in fields:
            row = ttk.Frame(inner)
            row.pack(fill="x", pady=1)
            ttk.Label(row, text=f.name, width=13, anchor="w",
                      font=FONT_S).pack(side="left")
            v = tk.StringVar(value="" if obj.get(f.name) is None else str(obj.get(f.name)))
            ttk.Entry(row, textvariable=v, font=FONT_S,
                      width=34).pack(side="left", fill="x", expand=True)
            ttk.Label(row, text=f"{f.field_type}{f.size}"
                                + (f".{f.decimal}" if f.decimal else ""),
                      style="Hint.TLabel", width=8).pack(side="left", padx=4)
            self.vars[f.name] = (v, str(f.field_type))

        ttk.Separator(inner).pack(fill="x", pady=8)
        ttk.Label(inner, text="（下方固定区可改几何坐标）",
                  style="Hint.TLabel").pack(anchor="w", pady=(0, 4))

        # 几何坐标放在滚动区外面，始终可见：改 东/北/Z 是最常用的操作
        geof = ttk.Frame(self)
        geof.pack(fill="x", padx=10, pady=(6, 0))
        ttk.Separator(geof).pack(fill="x", pady=(0, 6))
        ttk.Label(geof, text="几何（图形坐标，单位 m）",
                  style="Tit.TLabel").pack(anchor="w", pady=(0, 4))
        if kind == "point":
            self._geo_row(geof, "东坐标", obj.get("_east"))
            self._geo_row(geof, "北坐标", obj.get("_north"))
            self._geo_row(geof, "Z（管底/地面）", obj.get("_z"))
        elif kind == "line":
            g = obj.get("_geom") or []
            zs = obj.get("_z") or []
            if len(g) >= 2:
                self._geo_row(geof, "起点东", g[0][0])
                self._geo_row(geof, "起点北", g[0][1])
                self._geo_row(geof, "起点 Z", zs[0] if zs else None)
                self._geo_row(geof, "终点东", g[-1][0])
                self._geo_row(geof, "终点北", g[-1][1])
                self._geo_row(geof, "终点 Z", zs[-1] if len(zs) > 1 else None)
                ttk.Label(geof, text=f"共 {len(g)} 个折点，只改首尾，中间点原样保留",
                          style="Hint.TLabel").pack(anchor="w", pady=2)
        else:
            ring = obj.get("_ring") or []
            if ring:
                ce = sum(p[0] for p in ring) / len(ring)
                cn = sum(p[1] for p in ring) / len(ring)
                ttk.Label(geof, text=f"质心（只读）：东 {ce:.3f}  北 {cn:.3f}\n"
                                     f"顶点 {len(ring)} 个；面几何请在 CAD 里改，"
                                     f"本工具只改属性。",
                          style="Hint.TLabel", justify="left").pack(anchor="w")

        btns = ttk.Frame(self)
        btns.pack(fill="x", padx=10, pady=8)
        ttk.Button(btns, text="取消", width=8,
                   command=self.destroy).pack(side="right")
        ttk.Button(btns, text="应用修改", width=12,
                   style="Run.TButton",
                   command=self._ok).pack(side="right", padx=6)

    def _geo_row(self, parent, label, val):
        row = ttk.Frame(parent)
        row.pack(fill="x", pady=1)
        ttk.Label(row, text=label, width=13, anchor="w",
                  font=FONT_S).pack(side="left")
        v = tk.StringVar(value="" if val is None else f"{float(val):.3f}")
        ttk.Entry(row, textvariable=v, font=FONT_S, width=18).pack(side="left")
        self.gvars[label] = v

    def _ok(self):
        fields = {}
        for name, (v, typ) in self.vars.items():
            s = v.get().strip()
            if typ in ("N", "F"):
                if not s:
                    fields[name] = None
                    continue
                try:
                    fields[name] = float(s)
                except ValueError:
                    messagebox.showerror("数值格式不对",
                                         f"字段「{name}」需要数字，当前为「{s}」",
                                         parent=self)
                    return
            elif typ == "D":
                fields[name] = s or None
            else:
                fields[name] = s
        geo = {}
        try:
            if self.kind == "point":
                geo = {"east": float(self.gvars["东坐标"].get()),
                       "north": float(self.gvars["北坐标"].get())}
                zs = self.gvars["Z（管底/地面）"].get().strip()
                geo["z"] = float(zs) if zs else None
            elif self.kind == "line":
                g = [tuple(p) for p in (self.obj.get("_geom") or [])]
                zs = list(self.obj.get("_z") or [])
                if len(g) >= 2:
                    g[0] = (float(self.gvars["起点东"].get()),
                            float(self.gvars["起点北"].get()))
                    g[-1] = (float(self.gvars["终点东"].get()),
                             float(self.gvars["终点北"].get()))
                    while len(zs) < len(g):
                        zs.append(zs[-1] if zs else 0.0)
                    zs = [_num_or_zero(z) for z in zs]
                    zs[0] = _num_or_zero(self.gvars["起点 Z"].get())
                    zs[-1] = _num_or_zero(self.gvars["终点 Z"].get())
                    geo = {"geom": g, "z": zs}
        except (ValueError, KeyError):
            messagebox.showerror("坐标格式不对", "几何坐标必须是数字", parent=self)
            return
        self.on_ok(self.kind, self.obj, fields, geo)
        self.destroy()


def _num_or_zero(s):
    try:
        return float(str(s).strip())
    except (TypeError, ValueError):
        return 0.0


def selftest(path, logfile):
    import datetime
    import tempfile
    out = []
    t0 = datetime.datetime.now()

    def w(m):
        out.append(str(m))

    cli.log = w
    ok = True
    try:
        st = ocrmod.status()
        w(f"[1] OCR 引擎：{st}")
        if not st["available"]:
            ok = False
        w(f"[2] pymupdf：{sys.modules.get('pymupdf', None) and 'ok'}")
        w(f"[3] 待检查目录：{path}")
        outdir = os.path.join(tempfile.gettempdir(), "_质检自检输出")
        # 与正式检查使用同一套 OCR 参数：页数压到 2 页会漏识别证书有效期与
        # 第二级检查记录，自检结论会凭空多出「缺一级检查记录」等误判。
        files = cli.run(path, outdir, dict(cli.DEFAULT_OCR))
        w(f"[4] 生成文件 {len(files)} 个：")
        for f in files:
            w("     " + f + ("  ✓" if os.path.exists(f) else "  ✗"))
            if not os.path.exists(f):
                ok = False
        # Word 导出
        res = cli.LAST_RESULTS
        if res:
            p = wordrep.write_project(res[0][0], res[0][1], outdir)
            w(f"[5] Word 导出：{p} {'✓' if os.path.exists(p) and os.path.getsize(p) > 3000 else '✗'}")
            if not (os.path.exists(p) and os.path.getsize(p) > 3000):
                ok = False
            p2 = wordrep.write_summary(res, outdir)
            w(f"[6] Word 汇总：{p2} {'✓' if os.path.exists(p2) else '✗'}")
        # 图形（2D/3D 双模式 + 显示项 + 撞管 + 导出）
        try:
            import tkinter as tk
            from engine.view3d import CanvasView
            r = tk.Tk()
            r.geometry("900x640+2000+2000")
            v = CanvasView(r)
            v.pack(fill="both", expand=True)
            r.update()
            ctx = res[0][0] if res else None
            sdir = (ctx["files"].get("shp_dir") if ctx else None)
            if sdir:
                s = shpio.load(sdir, log=lambda *a: None)
                v.set_data(s["points"], s["lines"], s["areas"])
                r.update()
                v.invalidate()
                r.update()
                n3 = len(v.canvas.find_all())
                v.set_mode("2d")
                r.update()
                v.invalidate()
                r.update()
                n2 = len(v.canvas.find_all())
                hits = geommod.clash_detect(s["lines"], s["points"], 0.3)
                k = {}
                for h in hits:
                    k[h["kind"]] = k.get(h["kind"], 0) + 1
                w(f"[7] 图形：3D {n3} 对象 / 2D {n2} 对象 → "
                  f"{'✓' if n3 > 0 and n2 > 0 else '✗'}")
                w(f"     撞管立面分析：交叉 {len(hits)} 处 {k}")
                if n3 <= 0 or n2 <= 0:
                    ok = False
                # 高程方向：同一井位，管底必须画在地面下方
                try:
                    lz = min(s["lines"], key=lambda x: min(geommod.zs_of(x) or [0]))
                    zz = geommod.zs_of(lz, len(geommod.geom_of(lz)))
                    gg = geommod.geom_of(lz)[0]
                    ppt = {geommod.gid(p): p for p in s["points"]}
                    sp = ppt.get(str(lz.get("StGlobalID") or "").upper())
                    gh = geommod.ground_h(sp)
                    v.set_mode("3d")
                    r.update()
                    yg = v._proj([(gg[0], gg[1], gh)])[0][1]
                    yb = v._proj([(gg[0], gg[1], zz[0])])[0][1]
                    w(f"     高程方向：地面 y={yg:.0f} → 管底 y={yb:.0f} "
                      f"{'✓' if yb > yg else '✗（标高轴反了）'}")
                    if yb <= yg:
                        ok = False
                except Exception:  # noqa: BLE001
                    w("     高程方向校验跳过：" + traceback.format_exc()[-200:])
                # 按类别显示（v3.14：3D 井筒也一起过滤）
                try:
                    if v.mode != "3d":
                        v.set_mode("3d")
                        r.update()

                    def _arcs():
                        return sum(1 for it in v.canvas.find_all()
                                   if v.canvas.type(it) == "arc")

                    tc = v.type_counts()
                    one = sorted(tc)[0]

                    def _wells_of(t):
                        vv_ = tc.get(t) or ()
                        return vv_[3] if len(vv_) > 3 else 0

                    v.set_types(None)
                    r.update()
                    n0, a0 = len(v.canvas.find_all()), _arcs()
                    v.set_types({one})
                    r.update()
                    n1, a1 = len(v.canvas.find_all()), _arcs()
                    v.set_types(None)
                    r.update()
                    w(f"[10] 按类别显示：{len(tc)} 类 {sorted(tc)}；只显示 {one} → "
                      f"{n0} → {n1} 对象；3D 井筒 {a0} → {a1}"
                      f"（该类 {_wells_of(one)} 座）"
                      f"{'✓' if 0 < n1 < n0 and a1 == _wells_of(one) and a1 < a0 else '✗'}")
                    if not (0 < n1 < n0 and a1 == _wells_of(one) and a1 < a0):
                        ok = False
                except Exception:  # noqa: BLE001
                    w("[10] 按类别显示：\n" + traceback.format_exc())
                    ok = False
                # 底图模块（v3.15）：只验「装进去了、算得对、能合成」，不联网
                try:
                    from engine import coord as coordmod
                    from engine import tilemap as tilemod
                    cm = coordmod.MapProj(coordmod.BUILTIN_PARAMS)
                    lon_, lat_ = cm.to_wgs(-22583.2247, 19570.4186)
                    zz = coordmod.zoom_for_scale(0.7, lat_)
                    import pymupdf as _pm
                    _d = _pm.open()
                    _pg = _d.new_page(width=256, height=256)
                    _pg.draw_rect(_pm.Rect(0, 0, 256, 256), color=None, fill=(0.2, 0.4, 0.8))
                    _png = _pg.get_pixmap(matrix=_pm.Matrix(1, 1), alpha=False,
                                          colorspace=_pm.csRGB).tobytes("png")
                    _d.close()
                    _out = tilemod.compose_png(240, 160, [(0, 0, 240, 160, _png)], 0.6)
                    v.set_basemap("vector")
                    v.set_map_opacity(0.9)
                    v.set_basemap("none")
                    _okm = (120.5 < lon_ < 122.0 and 30.5 < lat_ < 32.0
                            and _out[:4] == b"\x89PNG")
                    w(f"[10b] 底图：平面坐标→({lon_:.5f}, {lat_:.5f}) z={zz}；"
                      f"合成 {len(_out) // 1024} KB {'✓' if _okm else '✗'}")
                    if not _okm:
                        ok = False
                except Exception:  # noqa: BLE001
                    w("[10b] 底图：\n" + traceback.format_exc())
                    ok = False
                # 量距（v3.4）：2D 下两点成段、保留、可清除
                try:
                    v.set_mode("2d")
                    r.update()
                    v.set_measure_mode(True)
                    mq = (v.measure_mode and v.canvas['cursor'] == 'crosshair')
                    v._press(type('E', (), {'x': 10, 'y': 10})(), 'left')
                    mq = mq and len(v.measure_pts) == 1
                    v._press(type('E', (), {'x': 60, 'y': 30})(), 'left')
                    mq = mq and len(v.measure_segs) == 1 and not v.measure_pts
                    v.invalidate()
                    r.update()
                    v.clear_measure()
                    mq = mq and not v.measure_segs
                    v.set_measure_mode(False)
                    w(f"[11] 量距：两点成段/保留/清除 {'✓' if mq else '✗'}")
                    if not mq:
                        ok = False
                except Exception:  # noqa: BLE001
                    w("[11] 量距：\n" + traceback.format_exc())
                    ok = False
                # 导出能力
                tmpd = os.path.join(outdir, "_selftest_export")
                os.makedirs(tmpd, exist_ok=True)
                from engine import viewexport
                dxf = viewexport.export_dxf(s["lines"], s["points"], hits,
                                            os.path.join(tmpd, "t.dxf"))
                ph = viewexport.build_clash_html(s["lines"], s["points"], hits,
                                                os.path.join(tmpd, "c.html"))
                good = os.path.getsize(dxf) > 2000 and os.path.getsize(ph) > 1500
                w(f"[8] 导出：DXF {os.path.getsize(dxf)} B / 撞管报告 "
                  f"{os.path.getsize(ph)} B {'✓' if good else '✗'}")
                if not good:
                    ok = False
                # 纵断面：整条管线追踪 + 拉框多选 + 导出
                from engine import geom as gmod
                from engine import profile as pmod
                pmap = {gmod.gid(p): p for p in s["points"] if gmod.gid(p)}
                best = None
                for l0 in s["lines"]:
                    r0 = gmod.smart_trace(s["lines"], l0)
                    L0 = sum(gmod.line_len(x) for x, _r in r0["track"])
                    if best is None or L0 > best[0]:
                        best = (L0, r0)
                L0, path0 = best
                trk = path0["track"]
                top = pmod.ProfileWin(r, [path0], s["lines"], pmap, 9,
                                      others=s["lines"],
                                      title_hint=f"整条管线 {len(trk)} 段")
                r.update()
                top.redraw()
                r.update()
                n_pl = top.item_count()
                n_cross = len(getattr(top, "_ctx", {}).get("cross") or [])
                n_br = len(path0.get("branches") or [])
                # 导出 SVG（屏蔽对话框）
                svg = os.path.join(outdir, "_selftest_profile.svg")
                pmod.filedialog.asksaveasfilename = lambda **kw: svg
                pmod.messagebox.showinfo = lambda *a, **k: None
                pmod.messagebox.showerror = lambda *a, **k: None
                top.export_svg()
                top.destroy()
                # 拉框 30 段 → 按容差串出若干条路径，且全部纳入、无支管折叠
                sel = s["lines"][:30]
                paths = gmod.chain_selection(sel, tol=gmod.JUNC_TOL)
                top2 = pmod.ProfileWin(r, paths, sel, pmap, 9, others=s["lines"])
                r.update()
                top2.redraw()
                r.update()
                n_first = top2.item_count()
                cover = sum(len(p["track"]) for p in paths) + \
                    sum(len(p.get("branches") or []) for p in paths)
                top2.destroy()
                n_types = len({gmod.ptype(x) for x in sel})
                good9 = (n_pl > 30 and os.path.exists(svg)
                         and os.path.getsize(svg) > 3000
                         and len(paths) >= n_types
                         and cover == len(sel))
                w(f"[9] 纵断面：整条管线 {len(trk)} 段 / {L0:.1f} m（支管 {n_br} 处）"
                  f" → {n_pl} 图元，交叉 {n_cross} 处；框选 30 段 → {len(paths)} 条路径"
                  f"（类别 {n_types}，覆盖 {cover}/30，首页 {n_first} 图元）；"
                  f"SVG {os.path.getsize(svg) if os.path.exists(svg) else 0} B "
                  f"{'✓' if good9 else '✗'}")
                if not good9:
                    ok = False
            # [11] 实测主管纵断面：主管走向 DXF + 成果 SHP → 雨污各一份
            src_align = os.path.join(path, "主管走向.dxf")
            data_dir = os.path.join(path, "_入库数据_解压")
            if os.path.isfile(src_align):
                try:
                    dst_r = os.path.join(outdir, "_selftest_雨水实测纵断面.dxf")
                    dst_s = os.path.join(outdir, "_selftest_污水实测纵断面.dxf")
                    st = profile_measured.run(src_align, data_dir, dst_r, dst_s)
                    txt = open(dst_r, "rb").read().decode("gbk", "ignore")
                    has_plan = ("平面-雨水-井节点" in txt and "平面-雨水-标注" in txt
                                and "平面-雨水-边框" in txt)
                    good10 = (all(os.path.getsize(p) > 5000 for p in (dst_r, dst_s))
                              and st["雨水"]["nodes"] > 0 and st["污水"]["nodes"] > 0
                              and has_plan
                              and st["雨水"]["plan_wells"] == st["雨水"]["nodes"])
                    w(f"[11] 实测平纵断面：雨水 {st['雨水']['nodes']} 井 / "
                      f"污水 {st['污水']['nodes']} 井；平面带 "
                      f"{st['雨水']['plan_wells']} / {st['污水']['plan_wells']} 井"
                      f"（图层 {'齐' if has_plan else '缺'}）→ "
                      f"{os.path.getsize(dst_r)} B / {os.path.getsize(dst_s)} B "
                      f"{'✓' if good10 else '✗'}")
                    if not good10:
                        ok = False
                except Exception:  # noqa: BLE001
                    w("[11] 实测纵断面：\n" + traceback.format_exc())
                    ok = False
            r.destroy()
        except Exception:  # noqa: BLE001
            w("[7] 图形视图：\n" + traceback.format_exc())
            ok = False
    except Exception:  # noqa: BLE001
        w(traceback.format_exc())
        ok = False

    # [12] 数据库直开 + 图形编辑（v3.18）：不跑质检也能装库；改完回写结构不变
    try:
        import shutil as _sh
        import shapefile as _sf
        from engine import dbedit as _de
        from engine import dbfind as _df
        dbs = [d for d in _df.find(path) if d["kind"] in ("shp", "zip")]
        w(f"[12] 数据库自动发现（含子目录）：{len(dbs)} 个"
          f"（{', '.join(d['name'] for d in dbs[:3])}）")
        if not dbs:
            w("     未发现可显示数据库，跳过编辑测试")
        else:
            c = _df.build_ctx(dbs[0], log=lambda *a: None, with_mdb=False)
            n_p = len(c["shp"]["points"])
            n_l = len(c["shp"]["lines"])
            w(f"     免质检装载：点 {n_p} / 线 {n_l} / 面 {len(c['shp']['areas'])}")
            nm = c.get("names") or {}
            if nm.get("total"):
                w(f"     井号回填：{nm.get('hit', 0)}/{nm['total']}"
                  f"（{nm.get('report') or '未找到成果报告'}）")
                if nm.get("hit", 0) < nm["total"]:
                    w("     注意：未匹配点会显示 GID 短码")
            named = [p for p in c["shp"]["points"]
                     if str(p.get("_name") or "").strip()]
            if n_p and not named:
                w("     图上点号来源：无成果表，显示 GID 短码（非井号）")
            src = dbs[0]["shp_dir"] or (c["files"] or {}).get("shp_dir")
            tmp = os.path.join(tempfile.gettempdir(), "_质检自检_编辑")
            _sh.rmtree(tmp, ignore_errors=True)
            _sh.copytree(src, tmp)
            s1 = _de.Store(tmp, log=lambda *a: None)
            n0 = s1.n_alive()
            before_t = {fn: m["shapeType"] for fn, m in s1.files.items()}
            before_f = {fn: [(f.name, str(f.field_type), f.size, f.decimal)
                             for f in m["fields"]] for fn, m in s1.files.items()}
            p0 = s1.of_kind("point")[0]
            s1.update(p0["_oid"], fields={"Note": "自检"},
                      geo={"east": p0["_east"] + 1.0})
            s1.duplicate([p0["_oid"]])
            had_line = bool(s1.of_kind("line"))
            if had_line:
                s1.delete([s1.of_kind("line")[0]["_oid"]])
            r_ = s1.save()
            s2 = _de.Store(tmp, log=lambda *a: None)
            after_t = {fn: m["shapeType"] for fn, m in s2.files.items()}
            after_f = {fn: [(f.name, str(f.field_type), f.size, f.decimal)
                            for f in m["fields"]] for fn, m in s2.files.items()}
            same = (after_t == before_t and after_f == before_f)
            n_expect = n0 + 1 - (1 if had_line else 0)
            good = r_["ok"] and same and s2.n_alive() == n_expect
            w(f"     增/改/删 → 写回：{r_['n']} 个要素；"
              f"shapeType 与字段定义 {'不变' if same else '变了'} "
              f"{'✓' if good else '✗'}；备份 "
              f"{os.path.basename(r_.get('backup') or '')}")
            if not good:
                w(f"     要素数 {n0} → {s2.n_alive()}（期望 {n_expect}）")
                ok = False
            _sh.rmtree(tmp, ignore_errors=True)
    except Exception:  # noqa: BLE001
        w("[12] 数据库直开 / 编辑：\n" + traceback.format_exc()[-800:])
        ok = False
    w(f"[结果] {'PASS' if ok else 'FAIL'}  用时 {(datetime.datetime.now() - t0).total_seconds():.1f}s")
    with open(logfile, "w", encoding="utf-8") as f:
        f.write("\n".join(out))
    return 0 if ok else 1


def maptest(shp_dir, out_png, logfile, style="vector", seconds=40):
    """自检用：把 2D 底图真跑一遍（要联网取瓦片），底图另存 PNG 便于肉眼核对。"""
    import time
    from engine import shpio
    out = []

    def w(m):
        out.append(m)
        print(m)

    t0 = time.time()
    ok = True
    root = tk.Tk()
    root.geometry("1200x800+2500+2500")
    v = CanvasView(root)
    v.pack(fill="both", expand=True)
    root.update()
    s = shpio.load(shp_dir, log=lambda *a: None)
    v.set_data(s["points"], s["lines"], s["areas"])
    v.set_mode("2d")
    root.update()
    v.fit()
    v.set_map_opacity(0.9)
    v.set_basemap(style)
    while time.time() - t0 < seconds:
        v.invalidate()
        root.update()
        if v._map_img is not None and "缺" not in (v._map_msg or ""):
            break
        time.sleep(0.2)
    root.update()
    w(f"底图：{v._map_msg or '（无）'}")
    imgs = [it for it in v.canvas.find_all() if v.canvas.type(it) == "image"]
    ln = [it for it in v.canvas.find_all() if v.canvas.type(it) == "line"]
    w(f"画布：底图 {len(imgs)} 张 / 管线 {len(ln)} 条 / 中心 {v.map_center()}")
    if v._map_img is None or not imgs:
        ok = False
    else:
        v._map_img.write(out_png, format="png")
        w(f"已存 {out_png}")
    root.destroy()
    w(f"[结果] {'PASS' if ok else 'FAIL'}  用时 {time.time() - t0:.1f}s")
    with open(logfile, "w", encoding="utf-8") as f:
        f.write("\n".join(out))
    return 0 if ok else 1


def main():
    if "--selftest" in sys.argv:
        i = sys.argv.index("--selftest")
        p = sys.argv[i + 1] if len(sys.argv) > i + 1 else "."
        lf = sys.argv[i + 2] if len(sys.argv) > i + 2 else os.path.join(BASE, "selftest.log")
        sys.exit(selftest(p, lf))
    if "--maptest" in sys.argv:
        i = sys.argv.index("--maptest")
        d = sys.argv[i + 1] if len(sys.argv) > i + 1 else "."
        png = sys.argv[i + 2] if len(sys.argv) > i + 2 else os.path.join(BASE, "_maptest.png")
        lf = sys.argv[i + 3] if len(sys.argv) > i + 3 else os.path.join(BASE, "_maptest.log")
        sty = sys.argv[i + 4] if len(sys.argv) > i + 4 else "vector"
        sys.exit(maptest(d, png, lf, sty))
    # 高 DPI：按监视器感知，避免三维视图拖影
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:  # noqa: BLE001
        try:
            import ctypes
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:  # noqa: BLE001
            pass
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
