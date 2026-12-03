# -*- coding: utf-8 -*-
"""问题图层 DXF 导出（v3.6）。

把质检发现的五类空间问题按「等级-问题名」分层导出 DXF（R12 / AC1009，
ANSI_936 简体中文码页，CASS / AutoCAD 直接 netload 或打开）：

    A-管底驼峰-孤立高点      （WS56 类，管底比所有相邻井都高）
    C-同井多值-跌水错接      （同一井位多套管底标高）
    A-倒流段-流向已赋逆坡    （FlowDirect=1 且沿流向管底抬升）
    C-倒流段-反向口径逆坡    （若 0=反向则构成逆坡的段）
    B-疑似倒流-流向未赋值    （流向≠1 但几何抬升）
    B-近邻井-高程冲突        （相邻主编号井地面高程差≥0.5 m）

图元：问题管段画 LINE，问题井位画 CIRCLE 标记 + 拉线（LEADER 样式），
问题数值写成单行 TEXT；字高由调用方传入（图面单位 = 米）。

零第三方依赖：DXF 文本协议直接拼装，写盘用 GBK 编码。
"""
import math
import os

# 等级 → AutoCAD 颜色号（A 红 / B 黄 / C 青）
GRADE_COLOR = {"A": 1, "B": 2, "C": 4}

# (图层名, 等级, 说明)
LAYERS = [
    ("A-管底驼峰-孤立高点", "A", "管底比全部相邻井高 ≥0.3 m"),
    ("C-同井多值-跌水错接", "C", "同一井位多段管底标高差 >0.5 m"),
    ("A-倒流段-流向已赋逆坡", "A", "FlowDirect=1 且沿流向抬升 >0.02 m"),
    ("B-疑似倒流-流向未赋值", "B", "流向≠1 且起点→终点抬升 >0.02 m"),
    ("C-倒流段-反向口径逆坡", "C", "若 0=终点→起点为流向则构成逆坡"),
    ("B-近邻井-高程冲突", "B", "相距 ≤2.5 m 的主编号井地面高程差 ≥0.5 m"),
]

# 拉线注记的 8 个放射方向（度），按序轮换减少压盖
_DIRS = [45, 135, 315, 225, 90, 270, 0, 180]


def _g(v):
    """数值安全转 float。"""
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _name2xy(pts):
    """点号 → CAD 坐标 (x, y)。

    测量坐标 X=北、Y=东，CAD 图面 x=东、y=北，因此这里做轴系互换：
    CAD_x = 测量 Y（东），CAD_y = 测量 X（北）。同一井名取首个带坐标的点。
    """
    m = {}
    for p in pts:
        nm = (p.get("Name") or "").strip().upper()
        nx, ey = _g(p.get("X")), _g(p.get("Y"))
        if nm and nx is not None and ey is not None:
            m.setdefault(nm, (ey, nx))
    return m


class _Doc:
    """极简 DXF R12 文档。"""

    def __init__(self):
        self.layers = []          # [(name, color)]
        self.ents = []            # 已格式化的图元行块
        self.xy = []              # 用于 EXTMIN/EXTMAX

    def add_layer(self, name, color):
        if name not in {n for n, _ in self.layers}:
            self.layers.append((name, color))

    def _rec(self, pairs):
        lines = []
        for code, val in pairs:
            lines.append(f"{code}\n{val}")
        self.ents.append("\n".join(lines))

    def line(self, layer, x1, y1, x2, y2):
        self._rec([(0, "LINE"), (8, layer),
                   (10, f"{x1:.3f}"), (20, f"{y1:.3f}"), (30, "0.0"),
                   (11, f"{x2:.3f}"), (21, f"{y2:.3f}"), (31, "0.0")])
        self.xy += [(x1, y1), (x2, y2)]

    def circle(self, layer, x, y, r):
        self._rec([(0, "CIRCLE"), (8, layer),
                   (10, f"{x:.3f}"), (20, f"{y:.3f}"), (30, "0.0"),
                   (40, f"{r:.3f}")])
        self.xy.append((x, y))

    def text(self, layer, x, y, h, s, rot=0.0):
        """单行文字。rot=旋转角（度，逆时针），桩号竖排用 90（v3.13）。"""
        s = str(s).strip()
        if not s:
            return
        # GBK 码页内无法表示的字符（如 ↔）先替换，避免 CAD 里出现问号
        s = s.encode("gbk", errors="replace").decode("gbk")
        pairs = [(0, "TEXT"), (8, layer),
                 (7, "GB"),
                 (10, f"{x:.3f}"), (20, f"{y:.3f}"), (30, "0.0"),
                 (40, f"{h:.3f}"), (1, s)]
        if rot:
            pairs.append((50, f"{rot:g}"))
        self._rec(pairs)
        self.xy.append((x, y))

    def write(self, path):
        if not self.xy:
            raise ValueError("没有任何可写的图元（井位坐标缺失？）")
        # 结构对齐 viewexport.export_dxf（现场验证可在 AutoCAD/CASS 打开）：
        # HEADER 只放 $ACADVER；TABLES 必须带 LAYER 表 + STYLE 表（GB 国标字体）。
        xs = [p[0] for p in self.xy]
        ys = [p[1] for p in self.xy]
        out = ["0", "SECTION", "2", "HEADER",
               "9", "$ACADVER", "1", "AC1009",
               "9", "$DWGCODEPAGE", "3", "ANSI_936",
               "9", "$EXTMIN",
               "10", f"{min(xs) - 1.0:.3f}", "20", f"{min(ys) - 1.0:.3f}", "30", "0.0",
               "9", "$EXTMAX",
               "10", f"{max(xs) + 1.0:.3f}", "20", f"{max(ys) + 1.0:.3f}", "30", "0.0",
               "0", "ENDSEC",
               "0", "SECTION", "2", "TABLES",
               "0", "TABLE", "2", "LAYER",
               "70", str(len(self.layers))]
        for nm, c in self.layers:
            out += ["0", "LAYER", "2", nm, "70", "0",
                    "62", str(c), "6", "CONTINUOUS"]
        out += ["0", "ENDTAB",
                "0", "TABLE", "2", "STYLE", "70", "1",
                "0", "STYLE", "2", "GB", "70", "0",
                "40", "0.0", "41", "0.8", "50", "0.0", "71", "0",
                "42", "2.5", "3", "gbenor.shx", "4", "gbcbig.shx",
                "0", "ENDTAB",
                "0", "ENDSEC",
                "0", "SECTION", "2", "ENTITIES"]
        out += self.ents
        out += ["0", "ENDSEC", "0", "EOF"]
        with open(path, "w", encoding="gbk", errors="replace") as f:
            f.write("\n".join(out))


def export_problem_layers(shp, flow, path, text_h=1.2, log=print):
    """把 flow_analysis 的问题清单画到 DXF。返回 {图层名: 图元数}。"""
    xy = _name2xy(shp.get("points") or [])
    if not xy:
        raise ValueError("入库点没有坐标（X/Y），无法定位井位")
    doc = _Doc()
    stat = {}
    lead_len = max(text_h * 8.0, 4.0)      # 拉线长度（字变小后相对拉长，留出注记空间）
    gap = text_h * 1.8                     # 注记行距（字高 1.8 倍，行间留白充足）
    r_mark = max(text_h * 0.6, 0.25)       # 井位标记半径

    def annotate(layer, grade, anchor, lines, k=0):
        """井位/中点 → 拉线 + 多行注记。k 用于轮换放射方向。"""
        doc.add_layer(layer, GRADE_COLOR[grade])
        ang = math.radians(_DIRS[k % len(_DIRS)])
        ex = anchor[0] + lead_len * math.cos(ang)
        ey = anchor[1] + lead_len * math.sin(ang)
        doc.line(layer, anchor[0], anchor[1], ex, ey)
        doc.circle(layer, anchor[0], anchor[1], r_mark)
        for i, s in enumerate(lines):
            doc.text(layer, ex, ey - i * gap, text_h, s)
        stat[layer] = stat.get(layer, 0) + 1

    # ── 1. 管段类：倒流三档 ──
    seg_groups = [("A-倒流段-流向已赋逆坡", "A", flow.get("confirmed") or []),
                  ("B-疑似倒流-流向未赋值", "B", flow.get("suspect") or []),
                  ("C-倒流段-反向口径逆坡", "C", flow.get("reverse") or [])]
    for layer, grade, segs in seg_groups:
        for i, s in enumerate(segs):
            a, b = xy.get((s["start"] or "").upper()), xy.get((s["end"] or "").upper())
            if not a or not b:
                continue
            doc.add_layer(layer, GRADE_COLOR[grade])
            doc.line(layer, a[0], a[1], b[0], b[1])
            dia = int(_g(s.get("dia")) or 0)
            annotate(layer, grade, ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2),
                     [f"{s['start']}→{s['end']} Φ{dia}",
                      f"管底 {s['z_start']:.3f}→{s['z_end']:.3f}",
                      f"沿段 {s['rise']:+.3f} m（{s['pct']:+.1f}%）"], k=i)

    # ── 2. 井位类：驼峰 / 同井多值 ──
    for i, c in enumerate(flow.get("camels") or []):
        p = xy.get((c["well"] or "").upper())
        if not p:
            continue
        peers = "  ".join(f"{n} {z:.3f}" for n, z in c["peers"][:4])
        annotate("A-管底驼峰-孤立高点", "A", p,
                 [f"★{c['well']} 管底 {c['z']:.3f}（驼峰）",
                  f"高出邻井 {c['span']:.3f} m",
                  f"邻井 {peers}"], k=i)
    for i, j in enumerate(flow.get("jumps") or []):
        p = xy.get((j["well"] or "").upper())
        if not p:
            continue
        vals = " / ".join(f"{v:.3f}" for v in j["values"][:5])
        annotate("C-同井多值-跌水错接", "C", p,
                 [f"★{j['well']} 管底多值 Δ{j['span']:.3f} m",
                  f"各段 {vals}",
                  "（跌水/错接，请核对设计）"], k=i)

    # ── 3. 近邻高程冲突 ──
    for i, cf in enumerate(flow.get("near_conflicts") or []):
        a, b = xy.get((cf["a"] or "").upper()), xy.get((cf["b"] or "").upper())
        if not a or not b:
            continue
        doc.add_layer("B-近邻井-高程冲突", GRADE_COLOR["B"])
        doc.line("B-近邻井-高程冲突", a[0], a[1], b[0], b[1])
        annotate("B-近邻井-高程冲突", "B", ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2),
                 [f"{cf['a']}~{cf['b']} 相距 {cf['dist']:.1f} m",
                  f"地面 {cf['ha']:.3f} / {cf['hb']:.3f}",
                  f"Δ{cf['dh']:.3f} m（疑同井重复编号）"], k=i)

    # 未用到的图层也要注册，方便 CAD 里直接看到全套分层
    for lay, _grade, _desc in LAYERS:
        doc.add_layer(lay, GRADE_COLOR[_grade])

    doc.write(path)
    stat["_wells_"] = len(xy)
    log(f"  → 问题图层 DXF：{path}")
    for lay, _grade, _desc in LAYERS:
        if stat.get(lay):
            log(f"      {lay}：{stat[lay]} 处")
    return stat


def default_path(project_dir, out_dir=None):
    """按项目名生成默认输出文件。"""
    base = os.path.basename(project_dir.rstrip("\\/")) or "问题图层"
    d = out_dir or project_dir
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, f"问题图层_{base}.dxf")
