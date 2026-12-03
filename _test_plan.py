# -*- coding: utf-8 -*-
"""平纵断面（v3.16）回归：里程展开、井位对齐、带宽、设计叠底、管位、缩放按钮。

不依赖真实项目数据，全部合成：
    python _test_plan.py
"""
import math
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from engine import dxfexp, planview  # noqa: E402
from engine import profile_measured as pm  # noqa: E402

PASS, FAIL = 0, 0


def chk(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [OK] {name}" + (f" — {detail}" if detail else ""))
    else:
        FAIL += 1
        print(f"  [FAIL] {name}" + (f" — {detail}" if detail else ""))


def _txt_color(path, name):
    """LAYER 表里某图层的 AutoCAD 颜色号。"""
    s = open(path, "rb").read().decode("gbk", "ignore")
    lines = [x.strip() for x in s.splitlines()]
    pairs = list(zip(lines[0::2], lines[1::2]))
    for i, (c, v) in enumerate(pairs):
        if c == "0" and v == "LAYER":
            nm, col = None, None
            for c2, v2 in pairs[i + 1:i + 8]:
                if c2 == "0":
                    break
                if c2 == "2":
                    nm = v2
                elif c2 == "62":
                    col = int(v2)
            if nm == name:
                return col
    return None


def layers_of(path):
    """DXF → [(type, layer, {code: [值]})]，够用的极简解析。"""
    s = open(path, "rb").read().decode("gbk", "ignore")
    lines = [x.strip() for x in s.splitlines()]
    pairs = list(zip(lines[0::2], lines[1::2]))
    ent, cur = [], None
    for code, val in pairs:
        if code == "0":
            if cur:
                ent.append(cur)
            cur = {"type": val, "layer": "", "d": {}}
        elif cur is not None:
            if code == "8":
                cur["layer"] = val
            cur["d"].setdefault(code, []).append(val)
    if cur:
        ent.append(cur)
    return ent


print("== 1. 里程基线投影（折线展开）==")
# 先向东 100 m，再向北 100 m（「先北西再东北」这类折线同理）
NODES = [{"x": 0.0, "y": 0.0, "sta": 0.0, "name": "A", "bottom": 1.0,
          "ground": 5.0, "dn_next": 0.6},
         {"x": 100.0, "y": 0.0, "sta": 100.0, "name": "B", "bottom": 0.8,
          "ground": 5.0, "dn_next": 0.6},
         {"x": 100.0, "y": 100.0, "sta": 200.0, "name": "C", "bottom": 0.6,
          "ground": 5.0, "dn_next": None}]
ax = planview.Axis(NODES)
s, t = ax.project(50.0, 5.0)
chk("第一段中间、左侧 5 m → (50, +5)", abs(s - 50) < 1e-6 and abs(t - 5) < 1e-6,
    f"s={s:.3f} t={t:.3f}")
s, t = ax.project(105.0, 50.0)
chk("第二段中间、右侧 5 m → (150, −5)", abs(s - 150) < 1e-6 and abs(t + 5) < 1e-6,
    f"s={s:.3f} t={t:.3f}")
s, t = ax.project(-10.0, 3.0)
chk("起点之前的点按端点外推（里程 0）", abs(s) < 1e-6 and abs(t - 3) < 1e-6,
    f"s={s:.3f} t={t:.3f}")
s, t = ax.project(100.0, 110.0)
chk("终点之后的点落在末段延长线上（里程=全长）",
    abs(s - 200) < 1e-6 and abs(t) < 1e-6, f"s={s:.3f} t={t:.3f}")
chk("展开后总里程 = 折线长度（不是弦长 141.4）", abs(ax.s_max - 200) < 1e-6,
    f"{ax.s_max:.1f}")

b = ax.bends()
chk("折点识别：里程 100 处转 90° 左", len(b) == 1 and abs(b[0][0] - 100) < 1e-6
    and abs(b[0][1] - 90) < 1e-6 and b[0][2] == "左", str(b))
az, sect = ax.bearing()
chk("首段方位：向东 90°、象限「东」", abs(az - 90) < 1e-6 and sect == "东",
    f"{az:.1f}° {sect}")

print("== 2. 线段裁剪 ==")
chk("完全在内 → 原样返回",
    planview._clip(0, 0, 10, 10, -5, 20, -5, 20) is not None)
chk("完全在外 → None", planview._clip(0, 100, 10, 110, -5, 20, -5, 20) is None)
r = planview._clip(-10, 0, 10, 0, 0, 5, -1, 1)
chk("跨界线段被裁到右边界", r is not None and abs(r[0] - 0) < 1e-6
    and abs(r[2] - 5) < 1e-6, str(r))

print("== 3. 管位（距路中）==")
road = [[(0.0, 5.0), (100.0, 5.0), (100.0, 105.0)]]   # 道路中线，管线以北 5 m
chk("管线在中心线以南 5 m → 南5.0", planview.pos_text(50, 0, road) == "南5.0",
    str(planview.pos_text(50, 0, road)))
chk("管线在中心线以北 5 m → 北5.0", planview.pos_text(50, 10, road) == "北5.0",
    str(planview.pos_text(50, 10, road)))
chk("点在中心线上 → 中", planview.pos_text(50, 5.0, road) == "中",
    str(planview.pos_text(50, 5.0, road)))
chk("中心线以东的偏移按东西标注",
    planview.pos_text(0, 5.0, [[(5.0, 5.0), (5.0, 100.0)]]) == "西5.0",
    str(planview.pos_text(0, 5.0, [[(5.0, 5.0), (5.0, 100.0)]])))

print("== 4. 设计平面叠底（v3.17 零取舍：导入什么画什么）==")
tmp = tempfile.mkdtemp(prefix="plan_")
dsg = os.path.join(tmp, "设计平面.dxf")
d = dxfexp._Doc()
d.add_layer("W-雨水", 1)
d.add_layer("W-污水", 6)
d.add_layer("道路中心线", 7)
for i in range(0, 210, 10):                  # 沿管线的一串短线，便于裁剪测试
    d.line("W-雨水", 0, 0, 0, 0)             # 占位，下面重写
d.ents = []
for i in range(0, 200, 10):
    d.line("W-雨水", i, 0, i + 10, 0)
    d.line("W-污水", i, 20, i + 10, 20)
    if i < 100:                             # 道路中线跟着管线折：先东后北，偏北 5 m
        d.line("道路中心线", i, 5, i + 10, 5)
    else:
        d.line("道路中心线", 95, i - 95, 95, i - 85)
d.write(dsg)
curves = planview.read_design(dsg, None, log=lambda *_: None)
chk("读设计平面：默认不过滤，3 个图层共 60 条",
    len(curves) == 60
    and sum(1 for lay, _p in curves if "污水" in lay) == 20,
    f"{len(curves)} 条")
rain_only = planview.read_design(dsg, "雨水", log=lambda *_: None, only=True)
n_rain = sum(1 for lay, _p in rain_only if "雨水" in lay)
n_sew = sum(1 for lay, _p in rain_only if "污水" in lay)
n_road = sum(1 for lay, _p in rain_only if "道路" in lay)
chk("only=True（旧行为）仍可按类别过滤：雨留、污剔、路留",
    n_rain == 20 and n_sew == 0 and n_road == 20,
    f"雨{n_rain} 污{n_sew} 路{n_road}")
chk("路中线离管线几十米 → 判定认错图层，退回「中」",
    planview.sane_road([[(0.0, 200.0), (200.0, 200.0)]], NODES) is None, "")
chk("路中线贴着管线 → 照常用来算管位",
    planview.sane_road(road, NODES) is not None, "")
cc = planview.center_curves(curves)
chk("自动认「中心线」图层 → 道路中线 20 段", len(cc) == 20, f"{len(cc)} 段")

print("== 4b. 设计平面图的文字（v3.16.1）==")
# TEXT + 带格式码的 MTEXT + 块内 TEXT（INSERT）：三种都要搬到带里
dsg2 = os.path.join(tmp, "设计平面_文字.dxf")
_pairs = [
    (0, "SECTION"), (2, "ENTITIES"),
    (0, "TEXT"), (8, "设计-注记"), (10, "40.0"), (20, "6.0"),
    (40, "2.0"), (1, "嘉唐公路"),
    (0, "MTEXT"), (8, "设计-注记"), (10, "150.0"), (20, "-6.0"),
    (40, "2.0"), (1, r"\fSimSun|b0|i0;雨水管 DN1000"),
    (0, "INSERT"), (8, "设计-井"), (2, "井块"), (10, "30.0"), (20, "4.0"),
    (0, "ENDSEC"),
    (0, "SECTION"), (2, "BLOCKS"),
    (0, "BLOCK"), (2, "井块"), (10, "0.0"), (20, "0.0"), (70, "0"),
    (0, "TEXT"), (8, "0"), (10, "0.0"), (20, "0.0"), (40, "2.0"),
    (1, "YS-块内井号"),
    (0, "ENDBLK"),
    (0, "ENDSEC"), (0, "EOF"),
]
with open(dsg2, "w", encoding="utf-8") as f:
    f.write("\n".join(f"{c}\n{v}" for c, v in _pairs) + "\n")
dv = planview.read_design(dsg2, None, log=lambda *_: None)
_tx = [x[4] for x in dv.texts]
chk("设计图文字读全：TEXT + MTEXT + 块内 TEXT", len(dv.texts) == 3, str(_tx))
chk("MTEXT 的 \\f…; 格式码清掉了（否则 CAD 里满屏反斜杠）",
    "雨水管 DN1000" in _tx and not any("\\f" in t for t in _tx), str(_tx))
chk("块内文字按插入点平移（30,4）",
    any(abs(x[1] - 30.0) < 1e-6 and abs(x[2] - 4.0) < 1e-6 for x in dv.texts), "")
chk("only_kind 过滤时文字跟着走（污水层文字不进雨水平面）",
    len(planview.only_kind(planview.Design(
        [("W-污水", [(0.0, 0.0), (1.0, 0.0)])],
        [("W-污水", 0, 0, 2.0, "污", 0.0),
         ("W-雨水", 0, 0, 2.0, "雨", 0.0)]), "雨水").texts) == 1, "")
_doc2 = dxfexp._Doc()
_ax2 = planview.Axis([{"x": 0.0, "y": 0.0, "sta": 0.0},
                      {"x": 100.0, "y": 0.0, "sta": 100.0}])
_st2 = planview.draw(_doc2, "雨水", _ax2, [dict(NODES[0])],
                     {"lines": [], "pts": {}}, 10.0, 0.5, 10.0, 1.0,
                     -5.0, 60.0, design=dv, log=lambda *_: None)
_p2 = os.path.join(tmp, "plan_文字.dxf")
_doc2.write(_p2)
_te = [e for e in planview.profile_dxf.read_entities(_p2) if e["type"] == "TEXT"]
_tx2 = {e.get("text"): e for e in _te}
chk("带内设计文字画出来了（嘉唐公路 / 块内井号）",
    "嘉唐公路" in _tx2 and "YS-块内井号" in _tx2 and _st2["dtext"] == 2,
    f"dtext={_st2['dtext']} {list(_tx2)}")
chk("带外（里程 150 > 图幅 60）的设计文字没画", "雨水管 DN1000" not in _tx2, "")
chk("设计文字按原图层单独成层，灰 8 号",
    _tx2["嘉唐公路"]["layer"] == "平面-雨水-设计-注记"
    and _txt_color(_p2, "平面-雨水-设计-注记") == 8, "")
chk("设计文字字高随图比例缩放（2 m @1:1000 → 1.0 单位）",
    abs((_tx2["嘉唐公路"].get("h") or 0) - 1.0) < 0.05, str(_tx2["嘉唐公路"].get("h")))

# 中性层注记：v3.17 起不再判归属——两类带都照画（要少看就关图层）
_ax3 = planview.Axis([{"x": 0.0, "y": 0.0, "sta": 0.0},
                      {"x": 100.0, "y": 0.0, "sta": 100.0}])
_sv3 = {"pts": {}, "lines": [
    {"a": (0, 0), "b": (100, 0), "kind": "雨水", "geom": [(0, 0), (100, 0)]},
    {"a": (0, 6), "b": (100, 6), "kind": "污水", "geom": [(0, 6), (100, 6)]}]}
_ds3 = planview.Design([], [("注记", 50.0, 5.5, 2.0, "WS9→WS10 Φ600", 0.0)])
_dw, _dr = dxfexp._Doc(), dxfexp._Doc()
_stw = planview.draw(_dw, "污水", _ax3, [dict(NODES[0])], _sv3, 10.0, 0.5, 10.0, 1.0,
                     -5.0, 60.0, design=_ds3, log=lambda *_: None)
_str = planview.draw(_dr, "雨水", _ax3, [dict(NODES[0])], _sv3, 10.0, 0.5, 10.0, 1.0,
                     -5.0, 60.0, design=_ds3, log=lambda *_: None)
chk("中性层注记不判归属：雨/污两个带都照画（零取舍）",
    _stw["dtext"] == 1 and _str["dtext"] == 1,
    f"污水 {_stw['dtext']} / 雨水 {_str['dtext']}")

# 其他类别管线：默认不画；勾上后淡灰单独成层
_sv4 = {"pts": {(30.0, -8.0): {"x": 30.0, "y": -8.0, "kind": "污水"}},
        "lines": [
            {"a": (0, 0), "b": (100, 0), "kind": "雨水", "geom": [(0, 0), (100, 0)]},
            {"a": (30, 0), "b": (30, -8), "kind": "污水", "geom": [(30, 0), (30, -8)]}]}
_da, _db = dxfexp._Doc(), dxfexp._Doc()
_sa = planview.draw(_da, "雨水", _ax3, [dict(NODES[0])], _sv4, 10.0, 0.5, 10.0, 1.0,
                    -5.0, 60.0, log=lambda *_: None)
_sb = planview.draw(_db, "雨水", _ax3, [dict(NODES[0])], _sv4, 10.0, 0.5, 10.0, 1.0,
                    -5.0, 60.0, other=True, log=lambda *_: None)
chk("其他管线默认不画（other=False）",
    _sa["opipes"] == 0 and not [lay for lay, _c in _da.layers if "其他" in lay],
    f"opipes={_sa['opipes']} {[lay for lay, _c in _da.layers]}")
chk("other=True 时叠进来，单独成层「平面-雨水-其他-污水」淡灰 9 号",
    _sb["opipes"] == 1 and _sb["opts"] == 1
    and ("平面-雨水-其他-污水", 9) in _db.layers,
    f"opipes={_sb['opipes']} opts={_sb['opts']} {_db.layers}")

# 设计文字：挤在一处也不丢（v3.16.1 会丢，v3.17 原位保留）
_ds5 = planview.Design([], [("注记", 10.0, 2.0, 2.0, f"T{i}", 0.0) for i in range(4)])
_dc = dxfexp._Doc()
_sc = planview.draw(_dc, "雨水", _ax3, [dict(NODES[0])], {"pts": {}, "lines": []},
                    10.0, 0.5, 10.0, 1.0, -5.0, 60.0, design=_ds5,
                    log=lambda *_: None)
chk("四条同名位置的设计文字一条都不丢（挤也照画）",
    _sc["dtext"] == 4 and _sc["dover"] >= 1, f"dtext={_sc['dtext']} dover={_sc['dover']}")

print("== 5. 平纵断面导出：平面带与纵断面上下对齐 ==")
out = os.path.join(tmp, "雨水.dxf")
survey = {"pts": {}, "dn": {}, "lines": [
    {"a": (0, 0), "b": (100, 0), "dn": 0.6, "kind": "雨水", "geom": [(0, 0), (100, 0)]},
    {"a": (100, 0), "b": (100, 100), "dn": 0.6, "kind": "雨水",
     "geom": [(100, 0), (100, 100)]},
    {"a": (50, 0), "b": (50, 12), "dn": 0.4, "kind": "雨水",   # 支管，往北 12 m
     "geom": [(50, 0), (50, 12)]},
    {"a": (30, 0), "b": (30, -8), "dn": 0.4, "kind": "污水",   # 另一类，不该出现
     "geom": [(30, 0), (30, -8)]}]}
data = {"雨水": [{"nodes": [dict(n) for n in NODES], "sta_end": 200.0}]}
st = pm.export_measured(data, survey, out, "雨水",
                        {"h_den": 1000, "v_den": 100, "text_h": 2.0,
                         "grid_step": 20.0, "grid_h_step": 1.0,
                         "plan": True, "plan_width": 20.0,
                         "plan_design": dsg}, log=lambda *_: None)
ents = layers_of(out)
cnt = {}
for e in ents:
    cnt[e["layer"]] = cnt.get(e["layer"], 0) + 1


def circles(layer):
    return [(float(e["d"]["10"][0]), float(e["d"]["20"][0]), float(e["d"]["40"][0]))
            for e in ents if e["layer"] == layer and e["type"] == "CIRCLE"]


def lines(layer):
    return [tuple(float(e["d"][k][0]) for k in ("10", "20", "11", "21"))
            for e in ents if e["layer"] == layer and e["type"] == "LINE"]


hs = 500.0 / 1000.0
wells = circles("平面-雨水-井节点")
chk("平面带井位圆 3 个", len(wells) == 3, f"{len(wells)} 个")
xs = sorted(round(w[0], 3) for w in wells)
chk("平面井位 x = 里程×比例（0 / 50 / 100）",
    xs == [0.0, 50.0, 100.0], str(xs))

grid = [round(s[0], 3) for s in lines("纵断面-雨水-竖网格")]
miss = [x for x in xs if x not in grid]
chk("每个平面井位在纵断面都有同 x 的竖网格（上下贯通）", not miss, str(miss))

band = [b for b in lines("平面-雨水-边框") if abs(b[1] - b[3]) < 1e-6]
ys = sorted({round(b[1], 3) for b in band})
chk("平面带高 = 带宽 20 m × 0.5 = 10 单位", len(ys) >= 2 and abs(ys[-1] - ys[0] - 10) < 1e-6,
    f"{ys}")

prof_lo = min(s[1] for s in lines("纵断面-雨水-管底"))
chk("平面带整体在纵断面之下（不重叠）", ys[-1] < prof_lo,
    f"带顶 {ys[-1]:.1f} vs 管底 {prof_lo:.1f}")

grid_lo = min(min(s[1], s[3]) for s in lines("纵断面-雨水-竖网格"))
chk("竖网格一直贯到平面带里（不相连就谈不上对齐）", grid_lo <= ys[0] + 1e-6,
    f"网格底 {grid_lo:.2f} vs 带底 {ys[0]:.2f}")

pipe = lines("平面-雨水-管线")
chk("平面管线画了实测线段（含支管）", len(pipe) >= 3, f"{len(pipe)} 段")
chk("平面只画同类：没有污水的平面管线",
    not any(l.startswith("平面-污水") for l in cnt), str(sorted(cnt)))

chk("设计平面全量照搬、按原图层分开（雨水/污水/道路都在，可各自关层）",
    cnt.get("平面-雨水-设计-W-雨水", 0) > 0
    and cnt.get("平面-雨水-设计-W-污水", 0) > 0
    and cnt.get("平面-雨水-设计-道路中心线", 0) > 0,
    str([k for k in cnt if "设计" in k]))

texts = [(e["layer"], str(e["d"].get("1", [""])[0]), float(e["d"]["10"][0]),
          float(e["d"]["20"][0])) for e in ents if e["type"] == "TEXT"]
names = [t for t in texts if t[0] == "平面-雨水-标注" and t[1] in ("A", "B", "C")]
chk("每口井都标了井号", len(names) == 3, str([t[1] for t in names]))
pos = sorted(t[1] for t in texts if t[0] == "平面-雨水-标注"
             and t[1] in ("南5.0", "东5.0", "中"))
chk("管位按距路中标注（南5.0 ×2 + 东5.0，东西南北分得开）",
    pos == ["东5.0", "南5.0", "南5.0"], str(pos))
dns = [t for t in texts if t[0] == "平面-雨水-标注" and t[1].startswith("DN")]
chk("标了管径", len(dns) >= 2, str([t[1] for t in dns][:4]))
bots = [t for t in texts if t[0] == "平面-雨水-标注" and t[1].startswith("底")]
chk("标了管底标高", len(bots) == 3, str([t[1] for t in bots]))

chk("纵断面标题改成「平纵断面」并写明带宽",
    any("平纵断面" in t[1] and "带宽20m" in t[1] for t in texts),
    str([t[1] for t in texts if t[0] == "纵断面-雨水-标题"]))
chk("左侧有竖排「平面图」标识",
    any(t[1] == "平面图" for t in texts), "")

print("== 6. 关掉平面 → 不出平面图层 ==")
out2 = os.path.join(tmp, "雨水_noplan.dxf")
pm.export_measured(data, survey, out2, "雨水",
                   {"h_den": 1000, "v_den": 100, "text_h": 2.0, "plan": False},
                   log=lambda *_: None)
cnt2 = {}
for e in layers_of(out2):
    cnt2[e["layer"]] = cnt2.get(e["layer"], 0) + 1
chk("plan=False：一个平面图层都没有",
    not any(k.startswith("平面-") for k in cnt2), str([k for k in cnt2 if k.startswith("平面")]))
chk("plan=False：标题回到「纵断面」",
    any("主管纵断面" in str(e["d"].get("1", [""])[0]) for e in layers_of(out2)
        if e["type"] == "TEXT"))

print("== 7. 带宽可自定义 ==")
out3 = os.path.join(tmp, "雨水_w40.dxf")
pm.export_measured(data, survey, out3, "雨水",
                   {"h_den": 1000, "v_den": 100, "text_h": 2.0,
                    "plan": True, "plan_width": 40.0}, log=lambda *_: None)
band3 = [tuple(float(e["d"][k][0]) for k in ("10", "20", "11", "21"))
         for e in layers_of(out3) if e["layer"] == "平面-雨水-边框"
         and e["type"] == "LINE"]
band3 = [b for b in band3 if abs(b[1] - b[3]) < 1e-6]
ys3 = sorted({round(b[1], 3) for b in band3})
chk("带宽 40 m → 带高 20 单位", len(ys3) >= 2 and abs(ys3[-1] - ys3[0] - 20) < 1e-6,
    f"{ys3}")

print("== 8. 放大/缩小按钮 ==")
try:
    import tkinter as tk
    from engine.view3d import CanvasView

    root = tk.Tk()
    root.geometry("400x300+3000+3000")
    v = CanvasView(root)
    v.pack(fill="both", expand=True)
    root.update()
    v.scale, v.pan_x, v.pan_y = 2.0, 30.0, -10.0
    v.zoom_by(2.0)
    chk("放大 2 倍 → scale 4.0", abs(v.scale - 4.0) < 1e-9, f"{v.scale:.3f}")
    chk("放大后画布中心对应位置不变（pan 同倍）",
        abs(v.pan_x - 60.0) < 1e-9 and abs(v.pan_y + 20.0) < 1e-9,
        f"pan=({v.pan_x:.1f},{v.pan_y:.1f})")
    v.zoom_by(1 / 4.0)
    chk("缩小 4 倍 → scale 1.0", abs(v.scale - 1.0) < 1e-9, f"{v.scale:.3f}")
    v.zoom_by(0)
    chk("非法倍数（0）不改视图", abs(v.scale - 1.0) < 1e-9, f"{v.scale:.3f}")
    root.destroy()
except Exception as e:  # noqa: BLE001
    print(f"  [skip] Tk 不可用：{e}")

print("== 9. 密井：四行必齐 + 让位引线 ==")
# 两口井只差 1.5 m（同井多值/跌水井的典型间距），四行标注必须都留、且不叠字
dense = {"雨水": [{"sta_end": 60.0, "nodes": [
    {"x": 0.0, "y": 0.0, "sta": 0.0, "name": "D1", "bottom": 1.0,
     "ground": 5.0, "dn_next": 0.6, "pos": "南3.0"},
    {"x": 1.5, "y": 0.0, "sta": 1.5, "name": "D2", "bottom": 0.8,
     "ground": 5.0, "dn_next": 0.6, "pos": "南3.0"},
    {"x": 60.0, "y": 0.0, "sta": 60.0, "name": "D3", "bottom": 0.6,
     "ground": 5.0, "dn_next": None, "pos": "南3.0"}]}]}
out4 = os.path.join(tmp, "雨水_密井.dxf")
st4 = pm.export_measured(dense, {"pts": {}, "dn": {}, "lines": [
    {"a": (0, 0), "b": (60, 0), "dn": 0.6, "kind": "雨水",
     "geom": [(0, 0), (60, 0)]}]}, out4, "雨水",
    {"h_den": 1000, "v_den": 100, "text_h": 2.0, "plan": True,
     "plan_width": 20.0}, log=lambda *_: None)
e4 = layers_of(out4)
t4 = [(str(e["d"].get("1", [""])[0]), float(e["d"]["10"][0]),
       float(e["d"]["20"][0])) for e in e4
      if e["type"] == "TEXT" and e["layer"] == "平面-雨水-标注"
      and not str(e["d"].get("1", [""])[0]).startswith("转")
      and str(e["d"].get("1", [""])[0]) not in ("平面图", "北")]
rows = {}
for txt, x, y in t4:
    rows.setdefault(round(y, 3), []).append((txt, x))
chk("密井也一个都没丢（3 井全标）", st4["plan_wells"] == 3 and st4["plan_skip"] == 0,
    f"{st4['plan_wells']} 井 / 跳过 {st4['plan_skip']}")
chk("标注条正好四行（井号/管径/管底/管位各一行）", len(rows) == 4,
    str({y: len(v) for y, v in rows.items()}))
name_row = max(rows)                       # 井号在最上一行
bt_row = [y for y in sorted(rows)
          if any(t.startswith("底") for t, _x in rows[y])][0]
pos_row = [y for y in sorted(rows)
           if any(t in ("南3.0", "北3.0", "中") for t, _x in rows[y])][0]
chk("每口井的井号/管底/管位都没缺（各 3 条）",
    len(rows[name_row]) == 3 and len(rows[bt_row]) == 3 and len(rows[pos_row]) == 3,
    str({y: len(v) for y, v in rows.items()}))
_xs = sorted(x for _t, x in rows[name_row])
chk("同行的两口密井标注不重叠（右让后仍分开）",
    _xs[1] - _xs[0] >= 3.0, f"间距 {_xs[1] - _xs[0]:.2f}")
chk("让位的那口井有折线引线（标在「标注」图层的短线段）",
    st4["plan_lead"] >= 1
    and sum(1 for e in e4 if e["type"] == "LINE"
            and e["layer"] == "平面-雨水-标注") >= 2,
    f"lead={st4['plan_lead']}")
chk("四行标注整体排在平面带下方（带底以下）",
    max(rows) < min(float(e["d"]["20"][0]) for e in e4
                    if e["type"] == "CIRCLE"
                    and e["layer"] == "平面-雨水-井节点") , str(max(rows)))

print(f"\n通过 {PASS} 项，失败 {FAIL} 项")
sys.exit(0 if FAIL == 0 else 1)
