# -*- coding: utf-8 -*-
"""GNSS-RTK 专项测试（v3.7）"""
import datetime
import math
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from engine import gnsscheck as G, rules  # noqa: E402

GPS = r"C:/Users/a/Desktop/嘉唐公路/嘉唐公路（树屏路-绿意路）改扩建工程提交质监站/原始记录/GPS"
ok = fail = 0


def T(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print(f"  [OK] {name}" + (f" — {extra}" if extra else ""))
    else:
        fail += 1
        print(f"  [FAIL] {name} {extra}")


def rec(name, n, e, h=5.0, minute=0):
    return {"name": name, "north": n, "east": e, "h": h,
            "dt": datetime.datetime(2026, 10, 14, 10, minute), "raw": name}


print("== 1. 碎部点检查点 ==")
rs = [rec("A1", 1000.000, 2000.000), rec("A1-J", 1000.030, 2000.020, minute=1)]
r = G.check_rtk(rs)
T("默认后缀 -J 识别 1 组", r["summary"]["n_checks"] == 1)
T("dN/dE 按毫米计算", abs(r["pairs"][0]["dN_mm"] - 30) < 1e-6 and
  abs(r["pairs"][0]["dE_mm"] - 20) < 1e-6)
T("平面较差 36.1 mm 在 8 cm 内", r["pairs"][0]["pass"] and abs(r["pairs"][0]["d_mm"] - 36.0555) < 0.01,
  f"{r['pairs'][0]['d_mm']:.1f} mm")
rs2 = [rec("A1", 1000.0, 2000.0), rec("A1-J", 1000.09, 2000.02)]
T("超过 8 cm 判超限", not G.check_rtk(rs2)["pairs"][0]["pass"])
rs3 = [rec("A1_C", 1000.0, 2000.0), rec("A1_C_C", 1000.01, 2000.0)]
r3 = G.check_rtk(rs3, {"check_sep": "_", "check_mark": "C"})
T("自定义后缀 _C 生效", r3["summary"]["n_checks"] == 1 and r3["suffix"] == "_C")
rs4 = [rec("A1.检", 1000.0, 2000.0), rec("A1.检.检", 1000.01, 2000.0)]
T("自定义后缀 .检 生效", G.check_rtk(rs4, {"check_sep": ".", "check_mark": "检"})["summary"]["n_checks"] == 1)

print("== 2. 重新初始化间隔 ==")
many = [rec(f"P{i}", 1000 + i, 2000) for i in range(20)]
r = G.check_rtk(many + [rec("P19-J", 1019, 2000)])
T("20 点内首段合规", r["summary"]["n_bad_span"] == 0, str(r["summary"]))
many21 = [rec(f"P{i}", 1000 + i, 2000) for i in range(21)]
r = G.check_rtk(many21 + [rec("P20-J", 1020, 2000)])
T("21 点超限", r["summary"]["n_bad_span"] == 1 and r["summary"]["max_span"] == 21)
r = G.check_rtk(many21 + [rec("P20-J", 1020, 2000)], {"rtk_max_span": 25})
T("上限可自定义为 25", r["summary"]["n_bad_span"] == 0)

print("== 3. 控制数据 ==")
ctrl_txt = """点名,N,E,h
K1-1,-100.000,200.000,4.5
K1-2,-100.004,200.001,4.5
K1-3,-100.001,200.003,4.5
K1-4,-100.006,200.004,4.5
K1-M,-100.003,200.002,4.5
K1-J,-100.005,200.003,4.5
K2-1,-200.000,200.000,4.6
K2-2,-200.002,200.001,4.6
K2-3,-200.001,200.003,4.6
K2-4,-200.004,200.004,4.6
K2-M,-200.002,200.002,4.6
K2-J,-200.003,200.002,4.6
K3-1,-300.000,200.000,4.7
K3-2,-300.002,200.001,4.7
K3-3,-300.001,200.003,4.7
K3-4,-300.003,200.004,4.7
K3-M,-300.002,200.002,4.7
K3-J,-300.002,200.003,4.7
"""
with tempfile.TemporaryDirectory() as td:
    p = os.path.join(td, "ctrl.csv")
    with open(p, "w", encoding="gbk") as fh:
        fh.write(ctrl_txt)
    d = G.load_control(p, {"ctrl_delim": ","})
    T("自定义逗号分隔符解析 3 组", len(d["groups"]) == 3, str(list(d["groups"])))
    T("M/J 分组正确", all(g["M"] and g["J"] and len(g["obs"]) == 4 for g in d["groups"].values()))
    c = G.check_control(d, {"ctrl_delim": ","})
    kinds = {x["kind"] for x in c["items"]}
    T("平面/重抽/边长/角度均已检查",
      {"平面较差", "重抽较差", "边长较差", "角度较差"} <= kinds, str(sorted(kinds)))
    T("合成合格数据无 A/B", c["summary"]["n_bad"] == 0)

    # 超限：把 K3 第 4 组挪开 30 mm，平面较差应超 20 mm
    bad = ctrl_txt.replace("K3-4,-300.003,200.004", "K3-4,-300.030,200.004")
    p2 = os.path.join(td, "bad.csv")
    with open(p2, "w", encoding="gbk") as fh:
        fh.write(bad)
    c2 = G.check_control(p2, {"ctrl_delim": ","})
    T("平面较差超 20 mm 报 A",
      any(x["kind"] == "平面较差" and x["name"] == "K3" and x["level"] == "A" for x in c2["items"]))
    T("looks_like_control 识别控制文件", G.looks_like_control(p))

print("== 4. 真实数据 ==")
res = G.run(GPS)
s = res["rtk"]["summary"]
T("识别碎部点记录与控制数据各 1 份",
  len(res["rtk_files"]) == 1 and len(res["ctrl_files"]) == 1,
  str([os.path.basename(x) for x in res["rtk_files"] + res["ctrl_files"]]))
T("实算 18 组检查点 / 0 组重合差超限", s["n_checks"] == 18 and s["n_bad"] == 0)
T("最大重合差 11.2 mm", abs(s["max_d_mm"] - 11.2) < 0.1, f"{s['max_d_mm']:.1f} mm")
T("4 段超过 20 点（21/25/29/21）",
  s["n_bad_span"] == 4 and sorted(x["count"] for x in res["rtk"]["spans"] if not x["pass"]) == [21, 21, 25, 29])
c = res["ctrl"][0]
T("控制点 4 组 / 抽查 3 点（75%）",
  c["summary"]["n_pts"] == 4 and c["summary"]["n_checks"] == 3 and c["summary"]["ratio"] == 75.0)
T("4 组平面较差最大 17.1 mm（<20）",
  abs(c["summary"]["max_plane_mm"] - 17.1) < 0.1 and c["summary"]["n_bad"] == 0)
T("边长/角度检核已完成",
  any(x["kind"] == "边长较差" for x in c["items"]) and any(x["kind"] == "角度较差" for x in c["items"]))

print("== 5. 规则库接入 ==")
ctx = {"gnss": res}
f_rtk = rules.r_gnss_rtk(ctx)
f_ctl = rules.r_gnss_control(ctx)
T("RTK 规则产出重合差通过 + 间隔超限 B",
  any(x["level"] == "OK" for x in f_rtk) and any(x["level"] == "B" for x in f_rtk))
T("控制点规则产出通过 + 人工核实项",
  any(x["level"] == "OK" for x in f_ctl) and any(x["level"] == "MANUAL" for x in f_ctl))
T("r_gnss_* 已注册进 RULES",
  rules.r_gnss_rtk in rules.RULES and rules.r_gnss_control in rules.RULES)

print(f"\n通过 {ok} 项，失败 {fail} 项")
sys.exit(1 if fail else 0)
