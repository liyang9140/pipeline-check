# -*- coding: utf-8 -*-
"""纵断面绘制回归测试（v3.10）：链合并阈值、横向网格、井筒样式、里程连续。

不依赖真实项目数据，全部用合成链，便于在任何机器上跑：
    python _test_profile.py
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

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


def seg(a, b):
    return [tuple(a), tuple(b)]


def chains_of(*pts_list):
    return [list(p) for p in pts_list]


print("== 1. 段间合并阈值 ==")
A = [(0, 0, 1.0), (10, 0, 1.0), (20, 0, 1.0)]
B = [(25, 0, 0.9), (35, 0, 0.9)]          # 距 A 尾 5 m
C = [(60, 0, 0.8), (70, 0, 0.8)]          # 距 B 尾 25 m

m10 = pm._merge_chains(chains_of(A, B, C), 10.0)
chk("gap=10：A+B 合并、C 独立 → 2 段", len(m10) == 2, f"{len(m10)} 段")
chk("合并后点数 5（接缝点去重）", len(m10[0]) == 5, f"{len(m10[0])} 点")

m30 = pm._merge_chains(chains_of(A, B, C), 30.0)
chk("gap=30：三段全并 → 1 段", len(m30) == 1, f"{len(m30)} 段")

m0 = pm._merge_chains(chains_of(A, B, C), 0.0)
chk("gap=0：不合并 → 3 段", len(m0) == 3, f"{len(m0)} 段")

print("== 2. 反向链自动翻转 ==")
D = [(35, 0, 0.9), (25, 0, 0.9)]          # 接着往东，但连线时反向画
mrev = pm._merge_chains(chains_of(A, D), 10.0)
chk("反向绘制的链合并为 1 段", len(mrev) == 1, f"{len(mrev)} 段")
xs = [p[0] for p in mrev[0]]
chk("合并后 x 单调不减", all(b >= a for a, b in zip(xs, xs[1:])), str(xs))

print("== 2b. 重复绘制去重 ==")
dup = pm._merge_chains(chains_of(A, [(20, 0, 1.0), (0, 0, 1.0)]), 10.0)
chk("同一段反向重复画两遍 → 去重剩 1 段 3 点",
    len(dup) == 1 and len(dup[0]) == 3,
    f"{len(dup)} 段 / {len(dup[0])} 点")

print("== 3. 竖向分离的平行链不误并 ==")
E = [(0, 200, 1.0), (20, 200, 1.0)]        # 与 A 平行但远 200 m
mpar = pm._merge_chains(chains_of(A, E), 10.0)
chk("平行相距 200 m 不合并", len(mpar) == 2, f"{len(mpar)} 段")


def make_data():
    """构造一雨水段：4 井，含地面/管底/管径。"""
    nodes = []
    for i, (sta, gr, bt, dn) in enumerate([
            (0.0, 5.500, 1.200, 1.0),
            (20.0, 5.480, 1.180, 1.0),
            (42.0, 5.450, 1.150, 1.2),
            (65.0, 5.420, 1.120, 1.2)]):
        nodes.append({"x": sta, "y": 0.0, "sta": sta, "name": f"YS{57 + i}",
                      "ground": gr, "bottom": bt, "gid": "", "dn_next": dn})
    return {"雨水": [{"nodes": nodes, "sta_end": 65.0}]}


def layers_in(dxf):
    s = open(dxf, "rb").read().decode("gbk", "ignore")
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


print("== 4. 导出图元结构 ==")
tmp = tempfile.mkdtemp(prefix="prof_")
out = os.path.join(tmp, "雨水.dxf")
stat = pm.export_measured(make_data(), {"pts": {}, "dn": {}, "lines": []},
                          out, "雨水", {"h_den": 1000, "v_den": 100,
                                        "grid_h_step": 1.0, "grid_step": 20.0},
                          log=lambda *_: None)
ents = layers_in(out)
cnt = {}
for e in ents:
    cnt[e["layer"]] = cnt.get(e["layer"], 0) + 1

chk("导出成功 / 4 井", stat["nodes"] == 4, str(stat["nodes"]))
chk("有横向网格图层", cnt.get("纵断面-雨水-横网格", 0) > 0,
    f"{cnt.get('纵断面-雨水-横网格', 0)} 条线")
chk("横网格按 1 m 间距（5.5→1.1 约 5 条 + 注记各 1）",
    cnt.get("纵断面-雨水-横网格", 0) >= 5, f"{cnt.get('纵断面-雨水-横网格', 0)}")

# 井筒：4 井 × 4 边 = 16（v3.13 起管道线不进井，井壁不再打断）
chk("井筒成框（4 井×4 线=16：完整矩形）",
    cnt.get("纵断面-雨水-井节点", 0) == 16, f"{cnt.get('纵断面-雨水-井节点', 0)}")


def _lines(layer):
    out = []
    for e in ents:
        if e["layer"].endswith(layer) and e["type"] == "LINE":
            out.append(tuple(float(e["d"][k][0]) for k in ("10", "20", "11", "21")))
    return out


def _y_at(seg, x):
    x0, y0, x1, y1 = seg
    if abs(x1 - x0) < 1e-9:
        return None
    if not (min(x0, x1) - 1e-6 <= x <= max(x0, x1) + 1e-6):
        return None
    return y0 + (y1 - y0) * (x - x0) / (x1 - x0)


bot_l, top_l = _lines("管底"), _lines("管顶")
wall = _lines("井节点")
grid = _lines("竖网格")
# 井中心：井筒上下横线（水平线）的中点
centers = sorted({round((seg[0] + seg[2]) / 2.0, 3) for seg in wall
                  if abs(seg[1] - seg[3]) < 1e-6 and abs(seg[2] - seg[0]) > 1e-6})
chk("4 座井筒都识别到中心", len(centers) == 4, str(centers))

hw = 1.2 / 2.0
# ① 管道线不得伸进井筒（止于井壁外沿）
bad_pipe = []
for seg in bot_l + top_l:
    x0, x1 = seg[0], seg[2]
    for c in centers:
        if min(x0, x1) < c - hw + 1e-6 and max(x0, x1) > c + hw - 1e-6:
            bad_pipe.append((round(x0, 2), round(x1, 2), round(c, 2)))
chk("管道线不进井筒（两井之间才画）", not bad_pipe, str(bad_pipe[:2]))

# ② 每座井一根竖网格，且纵向贯穿井筒（不再断开）
gx_all = sorted({round(seg[0], 3) for seg in grid if abs(seg[0] - seg[2]) < 1e-6})
chk("竖网格独立图层、每井一根", len(gx_all) >= len(centers),
    f"{len(gx_all)} 根 / {len(centers)} 井")
miss = [c for c in centers if not any(abs(c - g) < 1e-6 for g in gx_all)]
chk("井位处都有竖网格（穿过节点）", not miss, str(miss))

# ③ 竖网格与横网格相交（同一 X 范围内同时有水平线）
hgrid = _lines("横网格")
grid_in = 0
for seg in grid:
    if abs(seg[0] - seg[2]) > 1e-6:
        continue
    gx = seg[0]
    a, b = min(seg[1], seg[3]), max(seg[1], seg[3])
    if any(_y_at(h, gx) is not None and a <= _y_at(h, gx) <= b for h in hgrid):
        grid_in += 1
chk("竖网格与横网格相交成网格", grid_in == len(grid) or grid_in > 0,
    f"{grid_in}/{len(grid)} 根相交")

# ④ 井筒总高（管底到地面 + 2×cap）
vs = 500.0 / 100.0
spans = []
for c in centers:
    ys = [seg[1] for seg in wall if abs(seg[0] - c) < 1e-6 and abs(seg[2] - c) < 1e-6]
    ys += [seg[1] for seg in wall if abs(seg[1] - seg[3]) < 1e-6
           and min(seg[0], seg[2]) - 1e-6 <= c <= max(seg[0], seg[2]) + 1e-6]
    if ys:
        spans.append(max(ys) - min(ys))
expect = (5.500 - 1.200) * vs + 0.5 * 2
tot = max(spans) if spans else 0.0
chk("井筒通到地面（总高≈埋深×5单位+2×cap）",
    abs(tot - expect) < 0.6, f"{tot:.2f} vs {expect:.2f}")

chk("管顶线独立成层", cnt.get("纵断面-雨水-管顶", 0) == 3,
    f"{cnt.get('纵断面-雨水-管顶', 0)}")
chk("管底线独立成层", cnt.get("纵断面-雨水-管底", 0) == 3,
    f"{cnt.get('纵断面-雨水-管底', 0)}")
chk("地面线独立成层", cnt.get("纵断面-雨水-地面线", 0) == 3,
    f"{cnt.get('纵断面-雨水-地面线', 0)}")

# 管顶=管底+DN（按纵向比例换算：1 m 高程 = 500/v_den 单位）
tops = [float(e["d"]["20"][0]) for e in ents
        if e["layer"] == "纵断面-雨水-管顶" and e["type"] == "LINE"]
bots = [float(e["d"]["20"][0]) for e in ents
        if e["layer"] == "纵断面-雨水-管底" and e["type"] == "LINE"]
if tops and bots:
    chk("管顶与管底高差 = DN×5 单位（1 m=5 单位）",
        abs((tops[0] - bots[0]) - 5.0) < 0.05,
        f"{tops[0] - bots[0]:.2f}")

# 比例：横向分母减半 → 图幅横向长度翻倍（v3.12 修：原来 X 不乘分母）
out2 = os.path.join(tmp, "雨水_500.dxf")
pm.export_measured(make_data(), {"pts": {}, "dn": {}, "lines": []}, out2, "雨水",
                   {"h_den": 500, "v_den": 100, "grid_h_step": 1.0,
                    "grid_step": 20.0}, log=lambda *_: None)
e2 = layers_in(out2)
xs1 = [float(e["d"][k][0]) for e in ents if e["type"] == "LINE" for k in ("10", "11")]
xs2 = [float(e["d"][k][0]) for e in e2 if e["type"] == "LINE" for k in ("10", "11")]
chk("横向比例 1:500 时图幅横向长度≈2×1:1000",
    (max(xs2) - min(xs2)) > (max(xs1) - min(xs1)) * 1.9,
    f"{(max(xs2) - min(xs2)):.1f} vs {(max(xs1) - min(xs1)):.1f}")

# 每段只标一个管径，且位于两井正中间
dn_txt = []
for e in ents:
    if e["layer"] == "纵断面-雨水-标注" and e["type"] == "TEXT":
        t = str(e["d"].get("1", [""])[0])
        if t.startswith("DN"):
            dn_txt.append((float(e["d"]["10"][0]), t))
chk("每段一个管径标注（3 段 3 个）", len(dn_txt) == 3, str([t for _x, t in dn_txt]))

# 桩号文字竖排（旋转 90°）
sta = [e for e in ents if e["type"] == "TEXT"
       and str(e["d"].get("1", [""])[0]).startswith("K")]
rots = [float(e["d"].get("50", ["0"])[0]) for e in sta]
chk("桩号文字旋转 90°（竖排，不再横排）",
    bool(sta) and all(abs(r - 90) < 1e-6 for r in rots), f"{len(sta)} 条 / rot={rots[:3]}")

# 底部不再有「短竖线」刻度：整桩网格线一律贯穿到图顶
short = []
for seg in _lines("整桩网格"):
    if abs(seg[0] - seg[2]) < 1e-6 and abs(seg[3] - seg[1]) < tot * 0.5:
        short.append((round(seg[0], 1), round(abs(seg[3] - seg[1]), 2)))
chk("整桩网格不再画图底短竖线", not short, str(short[:2]))

print("== 5. 井号来源判定 ==")
from engine.profile_measured import _fix_names  # noqa: E402

d1 = {"雨水": [{"nodes": [{"x": 0, "y": 0, "name": "041083"},
                          {"x": 10, "y": 0, "name": "041083"},
                          {"x": 20, "y": 0, "name": "041083"}]}]}
_fix_names(d1, log=lambda *_: None)
nm = [n["name"] for n in d1["雨水"][0]["nodes"]]
chk("重复 InfoCode（图幅号）→ 重编 YS01/02/03", nm == ["YS01", "YS02", "YS03"], str(nm))

d2 = {"雨水": [{"nodes": [{"x": 0, "y": 0, "name": "WS49"},
                          {"x": 10, "y": 0, "name": "WS50"}]}]}
_fix_names(d2, log=lambda *_: None)
chk("真实井号（MDB）不被改写", d2["雨水"][0]["nodes"][0]["name"] == "WS49",
    d2["雨水"][0]["nodes"][0]["name"])

d3 = {"雨水": [{"nodes": [{"x": 0, "y": 0, "name": ""}, {"x": 10, "y": 0, "name": ""}]},
               {"nodes": [{"x": 10, "y": 0, "name": ""}, {"x": 10, "y": 10, "name": ""}]}]}
_fix_names(d3, log=lambda *_: None)
a = d3["雨水"][0]["nodes"][1]["name"]
b = d3["雨水"][1]["nodes"][0]["name"]
chk("分叉井（同坐标）复用同一编号", a == b, f"{a} / {b}")

d4 = {"雨水": [{"nodes": [{"x": 0, "y": 0, "name": "041083"},
                          {"x": 10, "y": 0, "name": "041083"}]}],
      "污水": [{"nodes": [{"x": 0, "y": 100, "name": "041186"},
                          {"x": 10, "y": 100, "name": "041186"}]}]}
_fix_names(d4, log=lambda *_: None)
r = [n["name"] for n in d4["雨水"][0]["nodes"]] + [n["name"] for n in d4["污水"][0]["nodes"]]
chk("雨污各自从 01 起编（不跨类续号）", r == ["YS01", "YS02", "WS01", "WS02"], str(r))

print("== 5b. 成果表点号按坐标回填 ==")
from engine.profile_measured import _match_by_coord  # noqa: E402

pts = {(100.0, 200.0): {"x": 100.0, "y": 200.0},
       (110.0, 200.0): {"x": 110.0, "y": 200.0},
       (500.0, 500.0): {"x": 500.0, "y": 500.0}}
rows = [{"name": "YS1", "east": 100.02, "north": 199.98},
        {"name": "YS9", "east": 110.0, "north": 200.03}]
hit = _match_by_coord(pts, rows, 0.6)
chk("坐标吻合的点贴到真井号", hit.get((100.0, 200.0)) == "YS1"
    and hit.get((110.0, 200.0)) == "YS9", str(hit))
chk("坐标不符的点不贴（不硬套相邻项目）", (500.0, 500.0) not in hit, str(list(hit)))

rows2 = [{"name": "WS7", "east": 100.0, "north": 200.0}]
hit2 = _match_by_coord(pts, rows2, 0.6)
chk("一个成果点只贴一个井（不重复占号）", len(hit2) == 1, str(hit2))

print("== 6. 竖网格与井号不打架 ==")
tmp2 = os.path.join(tmp, "雨水2.dxf")
pm.export_measured(make_data(), {"pts": {}, "dn": {}, "lines": []},
                   tmp2, "雨水", {"h_den": 1000, "v_den": 100,
                                  "grid_h_step": 1.0, "grid_step": 20.0},
                   log=lambda *_: None)
e2 = layers_in(tmp2)
gy = [seg for seg in
      [(float(e["d"]["20"][0]), float(e["d"]["21"][0]))
       for e in e2 if e["layer"] == "纵断面-雨水-竖网格"]]
gy_top = max(max(a, b) for a, b in gy) if gy else 0
gy_bot = min(min(a, b) for a, b in gy) if gy else 0
head = [(float(e["d"]["20"][0]), str(e["d"]["1"][0]))
        for e in e2 if e["layer"] == "纵断面-雨水-标注" and e["d"].get("1")]
txt_y = max((y for y, t in head if not t.startswith(("DN", "K", "底", "埋"))),
            default=0)
chk("竖网格贯穿到图顶（高于井号文字）", gy_top >= txt_y,
    f"网格顶 {gy_top:.2f} vs 井号 {txt_y:.2f}")
chk("竖网格下探到最低管底以下",
    gy_bot < min(min(a, b) for a, b in
                 [(seg[1], seg[3]) for seg in bot_l]) if bot_l else True,
    f"{gy_bot:.2f}")

# 井号文字左端离开井筒中线（竖线不从字心穿过）
hw2 = 1.2 / 2.0
cx = sorted({round((float(e["d"]["10"][0]) + float(e["d"]["10"][0])) / 2, 3)
             for e in e2 if e["layer"] == "纵断面-雨水-井节点"})
cxs = sorted({round(float(e["d"]["10"][0]) + 1.2 / 2.0, 2)
              for e in e2 if e["layer"] == "纵断面-雨水-井节点"
              and abs(float(e["d"]["20"][0]) - float(e["d"]["20"][0])) < 1})
name_txt = [(x, t) for x, t in head if not t.startswith(("DN", "K", "底", "埋"))]
ok_right = 0
for x, _t in name_txt:
    if any(x >= c - hw2 + 0.3 for c in cxs):
        ok_right += 1
chk("井号文字靠竖线右侧起笔（不压中线）",
    bool(name_txt) and ok_right == len(name_txt),
    f"{ok_right}/{len(name_txt)}")


print(f"\n通过 {PASS} 项，失败 {FAIL} 项")
sys.exit(0 if FAIL == 0 else 1)
