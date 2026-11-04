# -*- coding: utf-8 -*-
"""原始观测记录（RTK 导出 txt）解析。

上海 SHCORS/RTK 导出为“点号 北坐标 东坐标 高程 … 时间”，编码可能是 UTF-16/GBK/UTF-8，
列分隔可能是 TAB 或空格，坐标可能带引号或经纬度带度分秒，故做统一容错解析。
"""
import datetime
import re

NUM = re.compile(r"[+-]?\d+(?:\.\d+)?")


def _read(path):
    raw = open(path, "rb").read()
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16", errors="replace")
    for enc in ("utf-8-sig", "utf-8", "gbk"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("gbk", errors="replace")


def load(path):
    text = _read(path)
    header = _csv_header(text)
    if header:
        return _load_csv(text, header)
    recs = []
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith(("点号", "#")):
            continue
        # 点号后接两个坐标
        m = re.match(r"^\s*([\w\-]{1,12})\s+([+-]?\d{1,7}\.\d+)\s+([+-]?\d{1,7}\.\d+)"
                     r"(?:\s+([+-]?\d{1,4}\.\d+))?", s)
        if not m:
            # 兼容 TAB 且坐标在引号内
            parts = re.split(r"\t+|\s{2,}", s)
            if len(parts) < 3:
                continue
            try:
                name = parts[0].strip().strip('"')
                north = float(parts[1]); east = float(parts[2])
            except (ValueError, IndexError):
                continue
            h = None
            m2 = NUM.fullmatch(parts[3].strip()) if len(parts) > 3 else None
            if m2:
                h = float(parts[3])
            dt = _find_dt(s)
        else:
            name = m.group(1)
            north = float(m.group(2)); east = float(m.group(3))
            h = float(m.group(4)) if m.group(4) else None
            dt = _find_dt(s)
        recs.append({"name": name, "north": north, "east": east, "h": h, "dt": dt, "raw": s})
    return recs


# ───────── CSV 导出格式（华测 / 中海达等）：点名,代码,北坐标N,东坐标E,高程h,… ─────────
_CSV_KEYS = {
    "name": ("点名", "点号", "name"),
    "code": ("代码", "编码", "code"),
    "north": ("北坐标", "N坐标", "north"),
    "east": ("东坐标", "E坐标", "east"),
    "h": ("高程", "h高程", "height", "elev"),
    "time": ("测量时间", "观测时间", "时间", "time"),
    "sol": ("解类型", "解状态", "solution"),
    "hrms": ("HRMS", "hrms"),
    "vrms": ("VRMS", "vrms"),
}


def _csv_header(text):
    """若首行是带表头的 CSV，返回 {字段: 列号}。"""
    for line in text.splitlines()[:8]:
        s = line.strip().lstrip("\ufeff")
        if "," not in s:
            continue
        cols = [c.strip().strip('"') for c in s.split(",")]
        idx = {}
        for key, names in _CSV_KEYS.items():
            for i, c in enumerate(cols):
                if any(n.lower() in c.lower() for n in names):
                    idx[key] = i
                    break
        if {"name", "north", "east"} <= set(idx):
            # 防止把“北坐标”误配到“东坐标”（包含关系）
            if idx.get("north") != idx.get("east"):
                return idx
    return None


def _load_csv(text, idx):
    recs = []
    for line in text.splitlines():
        s = line.strip().lstrip("\ufeff")
        if not s or "," not in s:
            continue
        cols = [c.strip().strip('"') for c in s.split(",")]
        try:
            name = cols[idx["name"]]
            north = float(cols[idx["north"]])
            east = float(cols[idx["east"]])
        except (ValueError, IndexError, KeyError):
            continue
        if not name or name in ("点名", "点号"):
            continue
        h = None
        if "h" in idx and idx["h"] < len(cols):
            try:
                h = float(cols[idx["h"]])
            except ValueError:
                h = None
        when = cols[idx["time"]] if "time" in idx and idx["time"] < len(cols) else ""
        sol = cols[idx["sol"]] if "sol" in idx and idx["sol"] < len(cols) else ""
        hrms = None
        if "hrms" in idx and idx["hrms"] < len(cols):
            try:
                hrms = float(cols[idx["hrms"]])
            except ValueError:
                hrms = None
        recs.append({"name": name, "north": north, "east": east, "h": h,
                     "dt": _find_dt(when), "sol": sol, "hrms": hrms, "raw": s})
    return recs


def _find_dt(s):
    m = re.search(r"(20\d{2})[-/](\d{1,2})[-/](\d{1,2})\s+(\d{1,2}):(\d{1,2})(?::(\d{1,2}))?", s)
    if m:
        try:
            return datetime.datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)),
                                     int(m.group(4)), int(m.group(5)), int(m.group(6) or 0))
        except ValueError:
            return None
    return None


def summary(recs):
    ds = sorted(r["dt"].date() for r in recs if r["dt"])
    names = [r["name"] for r in recs]
    return {
        "n": len(recs),
        "unique": len(set(names)),
        "dates": (ds[0], ds[-1]) if ds else (None, None),
        "n_days": len(set(ds)),
        "night": sum(1 for r in recs if r["dt"] and (r["dt"].hour >= 21 or r["dt"].hour < 6)),
    }


def fingerprint(recs):
    """点号+坐标集合的指纹，用于识别两个项目是否共用同一份原始记录"""
    keys = sorted(f"{r['name']}|{round(r['north'],3)}|{round(r['east'],3)}" for r in recs)
    return hash(tuple(keys)), len(keys)
