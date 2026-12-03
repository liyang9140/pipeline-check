# -*- coding: utf-8 -*-
"""GNSS-RTK 专项检查（v3.7）。

两类检查：
  1) 碎部点：连续测定 20 个管线点应重新初始化并复测 1 点，
     检查点（默认点名后缀 "-J"）与上一点的北/东坐标较差 ≤ 8 cm；
  2) 控制点：按 CJJ/T 73 或相应规范 4.1.7 —— 每点 2 次独立初始化 × 每组 2 组
     共 4 组平面点位较差 < 20 mm；同测区 ≥ 3 点；重复抽样检查 ≥ 10% 且 ≥ 3 点；
     抽查点与初次成果较差 < 30 mm；边长较差 ≤ 1/(2×500)×d；角度较差 ≤ 60″。

所有后缀、分隔符、限差均可配置，适应 "-J" / "_C" / ".检" 等不同习惯。
"""
import math
import os
import re
import sys

if __package__:
    from . import rtki
else:  # 直接运行本文件：python engine/gnsscheck.py <目录>
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import rtki  # type: ignore

# ── 默认参数（GUI / CLI 均可覆盖）──────────────────────────────
DEFAULTS = {
    "check_sep": "-",       # 检查点后缀分隔符："-J" 中的 "-"
    "check_mark": "J",      # 检查点标识（大小写不敏感）
    "rtk_limit_cm": 8.0,    # 与上一点坐标重合较差限差（cm）
    "rtk_max_span": 20,     # 连续测定管线点数上限
    "ctrl_delim": "",       # 控制数据分隔符；"" = 任意空白
    "ctrl_plane_mm": 20.0,  # 4 组平面点位较差限差
    "ctrl_repeat_mm": 30.0, # 重复抽样检查点与初次成果较差限差
    "ctrl_min_pts": 3,      # 同测区最少控制点数
    "ctrl_min_checks": 3,   # 最少重复抽样检查点数
    "ctrl_min_ratio": 10.0, # 重复抽样检查最低比例（%）
    "ctrl_edge_den": 500.0, # 边长较差 ≤ 1/(2×den)×d
    "ctrl_hard_edge_mm": 20.0,  # 困难地区相邻边长较差提示值
    "ctrl_angle_sec": 60.0, # 角度较差限差（″）
}


def cfg_of(options=None):
    cfg = dict(DEFAULTS)
    for k, v in (options or {}).items():
        if k.startswith("gnss_"):
            cfg[k[5:]] = v
        elif k in cfg:
            cfg[k] = v
    for k in ("rtk_limit_cm", "rtk_max_span", "ctrl_plane_mm", "ctrl_repeat_mm",
              "ctrl_min_pts", "ctrl_min_checks", "ctrl_min_ratio", "ctrl_edge_den",
              "ctrl_hard_edge_mm", "ctrl_angle_sec"):
        try:
            cfg[k] = float(cfg[k])
        except (TypeError, ValueError):
            cfg[k] = DEFAULTS[k]
    for k in ("check_sep", "check_mark", "ctrl_delim"):
        cfg[k] = "" if cfg[k] is None else str(cfg[k]).strip()
    return cfg


def suffix_of(cfg):
    return f"{cfg['check_sep']}{cfg['check_mark']}"


def is_check_name(name, cfg):
    sfx = suffix_of(cfg)
    return bool(sfx) and str(name or "").upper().endswith(sfx.upper())


def _num(s):
    try:
        return float(str(s).strip().strip('"').strip("'"))
    except (TypeError, ValueError):
        return None


# ────────────────────────────────────────────────────────────────
# 1) 碎部点：检查点较差 + 重新初始化间隔
# ────────────────────────────────────────────────────────────────
def check_rtk(recs, options=None):
    """recs 为 rtki.load() 的记录（按外业文件顺序）。"""
    cfg = cfg_of(options)
    lim_mm = cfg["rtk_limit_cm"] * 10.0
    max_span = int(cfg["rtk_max_span"])
    pairs, spans = [], []
    idxs = []

    for i, r in enumerate(recs):
        if not is_check_name(r.get("name"), cfg):
            continue
        idxs.append(i)
        prev = recs[i - 1] if i > 0 else None
        if not prev:
            continue
        dn = (r["north"] - prev["north"]) * 1000.0
        de = (r["east"] - prev["east"]) * 1000.0
        d = math.hypot(dn, de)
        dt = None
        if r.get("dt") and prev.get("dt"):
            dt = abs((r["dt"] - prev["dt"]).total_seconds()) / 60.0
        pairs.append({
            "base": prev.get("name", ""), "check": r.get("name", ""),
            "dN_mm": dn, "dE_mm": de, "d_mm": d,
            "dh_m": (r.get("h") or 0) - (prev.get("h") or 0),
            "dt_min": dt, "pass": d <= lim_mm,
        })

    bad = [p for p in pairs if not p["pass"]]
    # 相邻检查点之间的“新测点数”，以及首段/末段（末段也算连续作业）
    # idxs 是检查点在记录序列中的下标，区间内的普通记录数 = 右下标 - 左下标 - 1
    segs = []
    if idxs:
        segs.append(("首段（开工 → 首次检查点）", 0, idxs[0]))
        for k in range(len(idxs) - 1):
            segs.append((f"第 {k + 1} 段", idxs[k], idxs[k + 1]))
        segs.append(("末段（末次检查点 → 收测）", idxs[-1], len(recs)))
    else:
        segs.append(("全段（未见检查点）", 0, len(recs)))
    for label, a, b in segs:
        cnt = b - a - 1 if a in idxs else b - a
        if cnt <= 0:
            continue
        spans.append({"label": label, "count": cnt, "pass": cnt <= max_span,
                      "from": recs[a].get("name", "") if a < len(recs) else "",
                      "to": recs[min(b - 1, len(recs) - 1)].get("name", "")})

    return {
        "cfg": cfg, "suffix": suffix_of(cfg), "limit_mm": lim_mm,
        "max_span": max_span, "pairs": pairs, "spans": spans,
        "summary": {
            "n": len(recs), "n_checks": len(pairs), "n_bad": len(bad),
            "max_d_mm": max((p["d_mm"] for p in pairs), default=0.0),
            "max_span": max((s["count"] for s in spans), default=0),
            "n_bad_span": sum(1 for s in spans if not s["pass"]),
        },
    }


# ────────────────────────────────────────────────────────────────
# 2) 控制点数据
# ────────────────────────────────────────────────────────────────
def _read_text(path):
    raw = open(path, "rb").read()
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16", errors="replace")
    for enc in ("utf-8-sig", "utf-8", "gbk"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("gbk", errors="replace")


def _split(line, delim):
    s = line.strip().lstrip("\ufeff")
    if not delim or delim in ("auto", "空白"):
        return re.split(r"\s+", s)
    d = "\t" if delim.lower() in ("\\t", "tab", "制表符") else delim
    return s.split(d)


def load_control(path, options=None):
    """解析控制点观测文件 → {组名: {'obs':[(N,E,h)...], 'M':(...), 'J':(...), 'order':[...]}}

    分隔符留空时自动尝试：空白 → 逗号 → TAB → 分号 → 竖线，取解析出的组最多者。
    """
    cfg = cfg_of(options)
    sep = cfg["check_sep"] or "-"
    text = _read_text(path)

    def parse(delim):
        groups, order = {}, []
        for line in text.splitlines():
            if not line.strip():
                continue
            cols = _split(line, delim)
            if len(cols) < 3:
                continue
            name = cols[0].strip().strip('"')
            if not name or name.upper() in ("点名", "点号", "NAME", "POINT"):
                continue
            nums = []
            for c in cols[1:]:
                v = _num(c)
                if v is not None:
                    nums.append(v)
            if len(nums) < 2:
                continue
            n, e = nums[0], nums[1]
            h = nums[2] if len(nums) > 2 else None
            # 以分隔符拆出组名与后缀；兼容 H1-1 / H1-j / H1_M
            if sep and sep in name:
                stem, suf = name.rsplit(sep, 1)
            else:
                stem, suf = name, ""
            suf_u = suf.upper()
            g = groups.setdefault(stem, {"obs": [], "M": None, "J": None, "order": []})
            if stem not in order:
                order.append(stem)
            if suf_u == cfg["check_mark"].upper():
                g["J"] = (n, e, h)
                g["order"].append("J")
            elif suf_u == "M":
                g["M"] = (n, e, h)
                g["order"].append("M")
            elif suf.isdigit():
                g["obs"].append((n, e, h))
                g["order"].append(suf)
            else:
                g["order"].append(suf)
        return {"groups": groups, "order": order, "path": path, "cfg": cfg,
                "delimiter": delim}

    if cfg["ctrl_delim"]:
        return parse(cfg["ctrl_delim"])
    best = None
    for d in ("", ",", "\t", ";", "|"):
        x = parse(d)
        usable = sum(1 for g in x["groups"].values() if g["obs"] and (g["M"] or g["J"]))
        if usable >= 3 and (best is None or len(x["groups"]) > len(best["groups"])):
            best = x
    return best if best is not None else parse("")


def looks_like_control(path):
    """内容判定：至少 3 组、每组含数字编号 + M/J 之一，避免把碎部点记录当控制数据。"""
    try:
        d = load_control(path)
    except Exception:  # noqa: BLE001
        return False
    g = d["groups"]
    if len(g) < 3:
        return False
    return sum(1 for x in g.values() if x["obs"] and (x["M"] or x["J"])) >= 3


def _dist(a, b):
    return math.dist(a[:2], b[:2])


def _angle_deg(a, b, c):
    """∠abc，度。"""
    v1 = (a[0] - b[0], a[1] - b[1])
    v2 = (c[0] - b[0], c[1] - b[1])
    dot = v1[0] * v2[0] + v1[1] * v2[1]
    crs = v1[0] * v2[1] - v1[1] * v2[0]
    return math.degrees(math.atan2(abs(crs), dot))


def check_control(data, options=None):
    """按 4.1.7 检查控制数据，返回 items / summary。"""
    cfg = cfg_of(options)
    if isinstance(data, (str, bytes, os.PathLike)):
        data = load_control(data, cfg)
    groups, order = data["groups"], data["order"]
    items = []

    def add(level, kind, name, value, limit, detail):
        items.append({"level": level, "kind": kind, "name": name,
                      "value": value, "limit": limit, "detail": detail})

    n_pts = len(groups)
    if n_pts < cfg["ctrl_min_pts"]:
        add("A", "点数", "全测区", n_pts, cfg["ctrl_min_pts"],
            f"同一测区控制点不得少于 {int(cfg['ctrl_min_pts'])} 点")
    else:
        add("OK", "点数", "全测区", n_pts, cfg["ctrl_min_pts"], "同测区布点数量满足要求")

    n_chk = sum(1 for g in groups.values() if g["J"])
    ratio = n_chk / max(1, n_pts) * 100.0
    if n_chk < cfg["ctrl_min_checks"] or ratio < cfg["ctrl_min_ratio"]:
        add("A", "抽样", "全测区", f"{n_chk} 点 / {ratio:.0f}%",
            f"≥{int(cfg['ctrl_min_checks'])} 点且 ≥{cfg['ctrl_min_ratio']:.0f}%",
            "重复抽样检查应在临近收测时或隔日进行，并重新独立初始化")
    else:
        add("OK", "抽样", "全测区", f"{n_chk} 点 / {ratio:.0f}%",
            f"≥{int(cfg['ctrl_min_checks'])} 点且 ≥{cfg['ctrl_min_ratio']:.0f}%",
            "重复抽样检查点数与比例满足要求")

    for stem in order:
        g = groups[stem]
        obs = g["obs"]
        if len(obs) < 4:
            add("B", "组数", stem, len(obs), 4,
                "应独立初始化 2 次、每次采集 2 组共 4 组数据")
            continue
        spread = max(_dist(a, b) for a in obs for b in obs) * 1000.0
        lv = "OK" if spread <= cfg["ctrl_plane_mm"] else "A"
        add(lv, "平面较差", stem, round(spread, 1), cfg["ctrl_plane_mm"],
            "4 组数据的平面点位较差（最大两点间距）")
        m1 = ((obs[0][0] + obs[1][0]) / 2, (obs[0][1] + obs[1][1]) / 2)
        m2 = ((obs[2][0] + obs[3][0]) / 2, (obs[2][1] + obs[3][1]) / 2)
        add("MAN", "初始化", stem, round(_dist(m1, m2) * 1000.0, 1), "—",
            "第 1、2 组与第 3、4 组均值差（辅助参考）；两次初始化是否独立需查观测手簿")

        first = g["M"] or obs[0]
        if g["J"]:
            d = _dist(g["J"], first) * 1000.0
            lv = "OK" if d <= cfg["ctrl_repeat_mm"] else "A"
            add(lv, "重抽较差", stem, round(d, 1), cfg["ctrl_repeat_mm"],
                "重复抽样检查点与初次成果平面点位较差")

    # 边长 / 角度检核：需相邻两点都有 J 与 M（或首组成果）
    for i in range(len(order) - 1):
        a, b = groups[order[i]], groups[order[i + 1]]
        if not (a["J"] and b["J"]):
            continue
        am, bm = a["M"] or a["obs"][0], b["M"] or b["obs"][0]
        d1 = _dist(am, bm)
        d2 = _dist(a["J"], b["J"])
        diff = abs(d1 - d2) * 1000.0
        lim = d1 * 1000.0 / (2 * cfg["ctrl_edge_den"])
        if diff > lim:
            lv = "A"
        elif diff > cfg["ctrl_hard_edge_mm"]:
            lv = "C"
        else:
            lv = "OK"
        add(lv, "边长较差", f"{order[i]}-{order[i + 1]}", round(diff, 1),
            round(lim, 1), f"边长 {d1:.3f} m，两次独立观测边长差（限 1/{int(2 * cfg['ctrl_edge_den'])}×d）")

    for i in range(len(order) - 2):
        a, b, c = (groups[order[i]], groups[order[i + 1]], groups[order[i + 2]])
        if not (a["J"] and b["J"] and c["J"]):
            continue
        am = a["M"] or a["obs"][0]
        bm = b["M"] or b["obs"][0]
        cm = c["M"] or c["obs"][0]
        diff = abs(_angle_deg(am, bm, cm) - _angle_deg(a["J"], b["J"], c["J"])) * 3600.0
        lv = "OK" if diff <= cfg["ctrl_angle_sec"] else "A"
        add(lv, "角度较差", f"{order[i]}-{order[i + 1]}-{order[i + 2]}",
            round(diff, 1), cfg["ctrl_angle_sec"], "顶点为中间点，两次独立观测角度差（″）")

    add("MAN", "观测时间", "全测区", "无时间列", "每组 ≥10 s",
        "本文件未含观测时长列，需查原始手簿确认每组采集时间不少于 10 s")
    return {
        "cfg": cfg, "items": items, "path": data.get("path", ""),
        "summary": {
            "n_pts": n_pts, "n_checks": n_chk, "ratio": ratio,
            "n_bad": sum(1 for x in items if x["level"] in ("A", "B")),
            "max_plane_mm": max((x["value"] for x in items
                                 if x["kind"] == "平面较差" and isinstance(x["value"], (int, float))),
                                default=0.0),
        },
    }


# ────────────────────────────────────────────────────────────────
# 3) 目录级一键运行 / 明细导出
# ────────────────────────────────────────────────────────────────
def find_inputs(directory, options=None):
    """在目录（含子目录）中找碎部点原始记录与控制点文件。"""
    cfg = cfg_of(options)
    rtk, ctrl = [], []
    for dirpath, dirnames, files in os.walk(directory):
        dirnames[:] = [d for d in dirnames
                       if not d.startswith("_") and d not in ("build", "dist", "__pycache__")]
        for f in files:
            if not f.lower().endswith((".txt", ".csv")) or f.startswith("~$"):
                continue
            p = os.path.join(dirpath, f)
            try:
                if ("控制" in f or "GNSS" in f.upper()) and looks_like_control(p):
                    ctrl.append(p)
                    continue
                if len(rtki.load(p)) >= 5:
                    rtk.append(p)
            except Exception:  # noqa: BLE001
                continue
    # 同名 txt / csv 只留一份
    out, seen = [], set()
    for p in sorted(rtk):
        k = os.path.splitext(os.path.basename(p))[0].strip().lower()
        if k not in seen:
            seen.add(k)
            out.append(p)
    return out, ctrl


def run(directory, options=None):
    cfg = cfg_of(options)
    rtk_files, ctrl_files = find_inputs(directory, cfg)
    from . import rtki
    recs = []
    for p in rtk_files:
        recs += rtki.load(p)
    res = {"rtk": check_rtk(recs, cfg), "rtk_files": rtk_files,
           "ctrl_files": ctrl_files, "ctrl": []}
    for p in ctrl_files:
        try:
            res["ctrl"].append(check_control(load_control(p, cfg), cfg))
        except Exception as e:  # noqa: BLE001
            res["ctrl"].append({"path": p, "items": [], "summary": {"n_bad": 1},
                                "error": str(e)})
    return res


def write_csv(result, path):
    """导出检查明细 CSV（GBK，Excel 可直接打开）。"""
    import csv
    cfg = result["rtk"]["cfg"]
    with open(path, "w", newline="", encoding="gbk") as fh:
        w = csv.writer(fh)
        w.writerow(["类别", "项目/点名", "上一点", "dN(mm)", "dE(mm)", "较差",
                    "限值", "判定", "说明"])
        for p in result["rtk"]["pairs"]:
            w.writerow(["RTK重抽", p["check"], p["base"], f"{p['dN_mm']:.1f}",
                        f"{p['dE_mm']:.1f}", f"{p['d_mm']:.1f} mm",
                        f"{result['rtk']['limit_mm']:.0f} mm",
                        "合格" if p["pass"] else "超限", "检查点与上一点坐标重合差"])
        for s in result["rtk"]["spans"]:
            w.writerow(["重新初始化", s["label"], s["from"], "", "", f"{s['count']} 点",
                        f"≤{result['rtk']['max_span']} 点", "合格" if s["pass"] else "超限",
                        f"至 {s['to']}"])
        for c in result["ctrl"]:
            for it in c.get("items", []):
                w.writerow(["控制点", it["name"], it["kind"], "", "", it["value"],
                            it["limit"], it["level"], it["detail"]])
    return path


if __name__ == "__main__":
    import argparse
    import json
    ap = argparse.ArgumentParser(description="GNSS-RTK 专项检查（重初始化/重合差/控制点）")
    ap.add_argument("path", help="原始记录目录（含碎部点 txt/csv 与控制数据）")
    ap.add_argument("--check-sep", default="-", help="检查点后缀分隔符（默认 -）")
    ap.add_argument("--check-mark", default="J", help="检查点标识（默认 J）")
    ap.add_argument("--rtk-limit-cm", type=float, default=8.0)
    ap.add_argument("--rtk-span", type=int, default=20)
    ap.add_argument("--ctrl-delim", default="", help="控制数据分隔符，默认任意空白")
    ap.add_argument("--csv", default=None, help="导出明细 CSV 路径")
    a = ap.parse_args()
    opt = {"check_sep": a.check_sep, "check_mark": a.check_mark,
           "rtk_limit_cm": a.rtk_limit_cm, "rtk_max_span": a.rtk_span,
           "ctrl_delim": a.ctrl_delim}
    res = run(a.path, opt)
    print(json.dumps({
        "rtk": res["rtk"]["summary"], "rtk_files": res["rtk_files"],
        "ctrl_files": res["ctrl_files"],
        "ctrl": [c.get("summary", {}) for c in res["ctrl"]],
    }, ensure_ascii=False, indent=2))
    if a.csv:
        print("CSV:", write_csv(res, a.csv))
