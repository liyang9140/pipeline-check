# -*- coding: utf-8 -*-
"""数据源接入层 v3.5：ZIP 内 SHP + Access MDB + 点号回填 + 倒流/底标高分析。

背景（v3.4 及以前的实测缺陷）：
  上海 GXGC 入库成果常见交付形态是「一个 .mdb + 一个含 5 个 SHP 的 .zip」，
  散落的 .shp 一个都没有。旧版 scan.classify 只认散落 SHP、cli.build_ctx
  也从不去读 .mdb，于是整库被判成「点 0 / 线 0 / 面 0」，
  下游 18 组规则里所有数据库判定全部空转，甚至把「0 段均自洽」「无逆坡」
  报成 OK —— 这是最危险的假通过。

  另外 SHP 导出时丢掉了「点号」字段（只剩 GlobalID），而 mdb 的
  XWSP/XYSP 里保留着点号。没有点号就无法按井号核查倒流、无法定位 WS56。

本模块做四件事：
  1. prepare()  把 ZIP 里的 SHP 解压到项目内缓存目录，返回可用的 shp_dir
  2. read_mdb() 用 Windows 自带 ACE/Jet OLEDB 把 mdb 导出为 CSV 后读回，
     纯标准库 + PowerShell，不引入 pyodbc/win32com 等新依赖
  3. enrich()   按 GlobalID 把 mdb 的点号、井底高程、敷设/测绘日期回填进 SHP
  4. flow_analysis() 按井号链 + 流向 + 线端点 Z 做倒流/跌水/孤立驼峰分析

口径说明（重要，判定前须确认数据标准）：
  线要素 Z = 管底标高；StartDeep/EndDeep = 地面高程 − 管底标高。
  FlowDirect=1 视为「起点→终点为流向」；本项目 FlowDirect=0 的段占多数，
  无法断定是「未赋值」还是「反向流向」，故分三档输出，不武断判 A：
    confirmed  已赋流向(1) 且沿流向管底抬升        → 明确逆坡
    suspect    流向非 1 且起点→终点管底抬升        → 疑似倒流（几何口径）
    reverse    若 0 实为「终点→起点」则构成逆坡的段 → 口径提示
"""
import csv
import datetime
import math
import os
import re
import shutil
import subprocess
import sys
import zipfile
from collections import Counter, defaultdict

from . import shpio

EXTRACT_DIR = "_入库数据_解压"
MDB_DIR = "_mdb缓存"

# PowerShell：脚本内不含中文（路径经环境变量传 Unicode），避免 -Command 编码坑。
# 遍历所有普通表导出为 tN.csv，另写 index.txt 记录「序号→表名」映射。
_PS_MDB = r"""
$ErrorActionPreference = "Stop"
$mdb = $env:QC_MDB
$out = $env:QC_OUT
New-Item -ItemType Directory -Path $out -Force | Out-Null
$providers = @("Microsoft.ACE.OLEDB.12.0", "Microsoft.ACE.OLEDB.16.0", "Microsoft.Jet.OLEDB.4.0")
$conn = $null
foreach ($p in $providers) {
  try {
    $c = New-Object System.Data.OleDb.OleDbConnection("Provider=$p;Data Source=$mdb;")
    $c.Open(); $conn = $c; break
  } catch { }
}
if ($null -eq $conn) { Write-Output "NO_DRIVER"; exit 2 }
$idx = @()
$i = 0
foreach ($row in $conn.GetSchema("Tables").Rows) {
  $t = $row["TABLE_NAME"].ToString()
  if ($row["TABLE_TYPE"].ToString() -ne "TABLE") { continue }
  if ($t -like "MSys*") { continue }
  try {
    $cmd = $conn.CreateCommand()
    $cmd.CommandText = "SELECT * FROM [$t]"
    $da = New-Object System.Data.OleDb.OleDbDataAdapter($cmd)
    $dt = New-Object System.Data.DataTable
    $da.Fill($dt) | Out-Null
    $dt | Export-Csv -Path (Join-Path $out ("t" + $i + ".csv")) -NoTypeInformation -Encoding UTF8
    $idx += ($i.ToString() + "`t" + $t + "`t" + $dt.Rows.Count)
    $i++
  } catch { }
}
[System.IO.File]::WriteAllText((Join-Path $out "index.txt"),
    ($idx -join "`n"), (New-Object System.Text.UTF8Encoding($false)))
$conn.Close()
Write-Output ("OK " + $i)
"""


def _log(log, msg):
    try:
        log(msg)
    except Exception:
        pass


def _zip_names(z):
    """ZIP 内文件名可能是 GBK（被 zipfile 按 cp437 解），做一次还原。"""
    out = []
    for n in z.namelist():
        nn = n
        try:
            cand = n.encode("cp437").decode("gbk")
            if not any(ord(c) < 32 for c in cand):
                nn = cand
        except (UnicodeError, ValueError):
            pass
        out.append((n, nn))
    return out


def extract_zip_shp(project_dir, zips, log=print):
    """把含 SHP 的 ZIP 解压到项目内缓存目录，返回 (目录, 解压文件数)。

    只解压 .shp/.shx/.dbf/.prj，PDF 等检查报告不解压（避免污染资料分类）。
    幂等：同名同大小文件跳过。
    """
    target = os.path.join(project_dir, EXTRACT_DIR)
    n = 0
    for zpath in zips or []:
        try:
            z = zipfile.ZipFile(zpath)
        except Exception as e:                       # noqa: BLE001
            _log(log, f"  [ZIP 打开失败] {os.path.basename(zpath)}: {e}")
            continue
        with z:
            names = _zip_names(z)
            if not any(nn.lower().endswith(".shp") for _, nn in names):
                continue
            os.makedirs(target, exist_ok=True)
            for raw, nn in names:
                if not nn.lower().endswith((".shp", ".shx", ".dbf", ".prj")):
                    continue
                dst = os.path.join(target, os.path.basename(nn))
                try:
                    if os.path.exists(dst) and os.path.getsize(dst) == z.getinfo(raw).file_size:
                        continue
                    with z.open(raw) as src, open(dst, "wb") as fh:
                        shutil.copyfileobj(src, fh)
                    n += 1
                except Exception:                    # noqa: BLE001
                    continue
    if n:
        _log(log, f"  入库数据解压：{os.path.basename(target)}/ 释放 {n} 个文件")
    return (target if os.path.isdir(target) and
            any(f.lower().endswith(".shp") for f in os.listdir(target)) else None), n


def read_mdb(mdb_path, project_dir, log=print):
    """读 Access MDB，返回 {表名: [dict行]}；无驱动/无 mdb 时返回 {}。

    结果缓存在项目内 _mdb缓存/，同一 mdb 指纹不变则复用，避免每轮都起 PowerShell。
    """
    if not mdb_path or not os.path.isfile(mdb_path):
        return {}
    cache = os.path.join(project_dir, MDB_DIR)
    os.makedirs(cache, exist_ok=True)
    idx = os.path.join(cache, "index.txt")
    stamp = "%d_%d" % (os.path.getsize(mdb_path), int(os.path.getmtime(mdb_path)))
    mark = os.path.join(cache, "stamp.txt")
    if os.path.exists(idx) and os.path.exists(mark):
        try:
            if open(mark, encoding="utf-8").read().strip() == stamp:
                return _load_csv_cache(cache)
        except OSError:
            pass
    ps = shutil.which("powershell") or shutil.which("pwsh")
    if not ps:
        _log(log, "  [MDB] 未找到 PowerShell，跳过数据库读取")
        return {}
    env = os.environ.copy()
    env["QC_MDB"] = os.path.abspath(mdb_path)
    env["QC_OUT"] = os.path.abspath(cache)
    try:
        r = subprocess.run([ps, "-NoProfile", "-NonInteractive", "-Command", _PS_MDB],
                           capture_output=True, text=True, timeout=120, env=env,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if r.returncode != 0 or "NO_DRIVER" in (r.stdout or ""):
            _log(log, "  [MDB] 本机无 Access OLEDB 驱动，跳过数据库读取")
            return {}
        open(mark, "w", encoding="utf-8").write(stamp)
    except Exception as e:                            # noqa: BLE001
        _log(log, f"  [MDB] 读取失败：{e}")
        return {}
    data = _load_csv_cache(cache)
    _log(log, f"  MDB 读取：{len(data)} 张表（" +
         "、".join(f"{k}×{len(v)}" for k, v in list(data.items())[:6]) + "）")
    return data


def _load_csv_cache(cache):
    idx = os.path.join(cache, "index.txt")
    if not os.path.exists(idx):
        return {}
    out = {}
    for line in open(idx, encoding="utf-8").read().splitlines():
        bits = line.split("\t")
        if len(bits) < 2:
            continue
        p = os.path.join(cache, "t%s.csv" % bits[0])
        if not os.path.exists(p):
            continue
        try:
            with open(p, encoding="utf-8-sig", errors="replace") as fh:
                out[bits[1]] = list(csv.DictReader(fh))
        except OSError:
            continue
    return out


def _f(v):
    try:
        if v is None or str(v).strip() == "":
            return None
        return float(v)
    except (TypeError, ValueError):
        return None


def _date(v):
    s = str(v or "").strip()
    for fmt in ("%Y/%m/%d %H:%M:%S", "%Y/%m/%d", "%Y-%m-%d", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.datetime.strptime(s[:19], fmt).date()
        except ValueError:
            continue
    return None


def enrich(shp, mdb, log=print):
    """把 MDB 的点号 / 井底高程 / 元数据按 GlobalID 回填进 SHP。

    SHP 点：GID ↔ MDB GlobalID；线：StGlobalID/EdGlobalID 同理。
    回填字段统一写成 Name / MDB_BottomH / MDB_BuildDate / MDB_ProTime，
    不覆盖 SHP 原有字段，图形层与导出层不受影响。
    """
    pts_mdb, lines_mdb, project, survey = {}, {}, {}, {}
    for t, rows in (mdb or {}).items():
        up = t.upper()
        if up in ("XWSP", "XYSP"):
            for r in rows:
                g = (r.get("GlobalID") or "").strip()
                if g:
                    pts_mdb[g] = r
        elif up in ("XWSL", "XYSL"):
            for r in rows:
                g = (r.get("GlobalID") or "").strip()
                if g:
                    lines_mdb[g] = r
        elif "项目信息" in t and rows:
            project = rows[0]
        elif "测量表" in t:
            survey = {(r.get("管点编号") or "").strip().upper(): r for r in rows}

    n = 0
    for p in shp.get("points", []):
        g = (p.get("GID") or "").strip()
        r = pts_mdb.get(g)
        if not r:
            continue
        p["Name"] = (r.get("点号") or "").strip()
        p["MDB_BottomH"] = _f(r.get("井底高程"))
        p["MDB_GroundH"] = _f(r.get("地面高程"))
        p["MDB_BuildDate"] = _date(r.get("敷设日期"))
        p["MDB_ProTime"] = _date(r.get("测绘日期"))
        p["MDB_InfoCode"] = (r.get("点符号代码") or "").strip()
        n += 1
    for l in shp.get("lines", []):
        g = (l.get("GID") or "").strip()
        r = lines_mdb.get(g)
        if r:
            l["MDB_FlowDirect"] = (r.get("流向") or "").strip()
            l["MDB_BuildDate"] = _date(r.get("敷设日期"))
            l["MDB_ProTime"] = _date(r.get("测绘日期"))
        sg, eg = (l.get("StGlobalID") or "").strip(), (l.get("EdGlobalID") or "").strip()
        l["NameStart"] = (pts_mdb.get(sg, {}).get("点号") or "").strip()
        l["NameEnd"] = (pts_mdb.get(eg, {}).get("点号") or "").strip()
    shp["mdb"] = {"points": pts_mdb, "lines": lines_mdb, "project": project,
                  "survey": survey, "tables": list((mdb or {}).keys())}
    _log(log, f"  点号回填：{n}/{len(shp.get('points', []))} 个管线点")
    return shp


def enrich_from_result_table(shp, result_rows, log=print, tol=0.6):
    """无 MDB 时的点号回填兜底：成果表按坐标匹配 SHP 点。

    成果表 east=横坐标（东）、north=纵坐标（北）；SHP 属性 X=北、Y=东。
    一对一贪心匹配（距离 ≤tol 米），命中后回填 Name / REP_PipeH（管线标高=
    管底）/ REP_AppH（附属物标高）/ REP_Depth（埋深），供驼峰与近邻冲突分析用。
    """
    cands = []
    for r in result_rows or []:
        nm = (r.get("name") or "").strip()
        e, no = _f(r.get("east")), _f(r.get("north"))
        if nm and e is not None and no is not None:
            cands.append([e, no, nm, _f(r.get("pipe_h")),
                          _f(r.get("app_h")), _f(r.get("depth")), None])
    if not cands:
        _log(log, "  成果表无可用点位，跳过坐标回填")
        return 0
    pts = [p for p in shp.get("points", [])
           if _f(p.get("X")) is not None and _f(p.get("Y")) is not None]
    pairs = []
    for pi, p in enumerate(pts):
        nx, ey = _f(p.get("X")), _f(p.get("Y"))
        for ci, c in enumerate(cands):
            d = math.hypot(ey - c[0], nx - c[1])
            if d <= tol:
                pairs.append((d, pi, ci))
    pairs.sort()
    used_p, used_c = set(), set()
    for d, pi, ci in pairs:
        if pi in used_p or ci in used_c:
            continue
        used_p.add(pi)
        used_c.add(ci)
        p, c = pts[pi], cands[ci]
        p["Name"] = c[2]
        p["REP_PipeH"] = c[3]
        p["REP_AppH"] = c[4]
        p["REP_Depth"] = c[5]
        p["REP_Match"] = round(d, 3)
    n = len(used_p)
    g2n = {(p.get("GID") or "").strip(): (p.get("Name") or "").strip()
           for p in shp.get("points", [])}
    g2n = {k: v for k, v in g2n.items() if v}
    for l in shp.get("lines", []):
        if not (l.get("NameStart") or "").strip():
            l["NameStart"] = g2n.get((l.get("StGlobalID") or "").strip(), "")
        if not (l.get("NameEnd") or "").strip():
            l["NameEnd"] = g2n.get((l.get("EdGlobalID") or "").strip(), "")
    _log(log, f"  成果表坐标回填点号：{n}/{len(shp.get('points', []))} 个管线点（≤{tol} m）")
    return n


def prepare(project_dir, files, log=print):
    """返回 (shp_dir, mdb_data)。兼容三种交付形态：
       ① 散落 SHP  ② ZIP 内 SHP  ③ 只有 MDB（无 SHP 时仍需读元数据）
    """
    shp_dir = files.get("shp_dir")
    if not shp_dir:
        shp_dir, _ = extract_zip_shp(project_dir, files.get("zip_files") or [], log)
    mdb = read_mdb(files.get("mdb"), project_dir, log)
    return shp_dir, mdb


# ────────────────────── 倒流 / 底标高连续性 ──────────────────────
def flow_analysis(shp, log=print):
    """按井号链 + 流向 + 线端点 Z 做三种判定。返回结构化结果供规则层出意见。"""
    pts = shp.get("points", [])
    lines = shp.get("lines", [])
    gid2name = {(p.get("GID") or "").strip(): (p.get("Name") or "").strip() for p in pts}
    gid2name = {k: v for k, v in gid2name.items() if v}
    known = bool(gid2name)

    segments, confirmed, suspect, reverse = [], [], [], []
    for l in lines:
        z = l.get("_z") or []
        if len(z) < 2 or z[0] is None or z[-1] is None:
            continue
        a, b = float(z[0]), float(z[-1])
        rise = b - a
        flow = str(l.get("MDB_FlowDirect", l.get("FlowDirect") or "")).strip()
        a_name = (l.get("NameStart") or gid2name.get((l.get("StGlobalID") or "").strip(), "")).strip()
        b_name = (l.get("NameEnd") or gid2name.get((l.get("EdGlobalID") or "").strip(), "")).strip()
        seg = {"type": (l.get("Type") or "").strip() or ("WS" if "WS" in (a_name + b_name) else "YS"),
               "start": a_name, "end": b_name, "dia": l.get("Height"),
               "flow": flow, "z_start": a, "z_end": b, "rise": rise,
               "length": l.get("_len") or 0.0,
               "pct": rise / max(l.get("_len") or 0.1, 0.1) * 100,
               "gid": (l.get("GID") or "")[:8]}
        segments.append(seg)
        if flow == "1" and rise > 0.02:
            confirmed.append(seg)
        elif flow != "1" and rise > 0.02:
            suspect.append(seg)
        elif flow == "0" and rise < -0.02:
            reverse.append(seg)

    # 同一井位的多段管底（跌水 / 错接 / 一井多管）
    at_well = defaultdict(list)
    for s in segments:
        # (本井管底, 相邻井名, 相邻井管底, 段)；相邻井管底必须取段的另一端 Z
        for nm, v, other, pz in ((s["start"], s["z_start"], s["end"], s["z_end"]),
                                 (s["end"], s["z_end"], s["start"], s["z_start"])):
            if nm:
                at_well[nm].append((v, other, pz, s))
    jumps = []
    for nm, vs in at_well.items():
        zs = [v[0] for v in vs]
        if len(zs) > 1 and max(zs) - min(zs) > 0.5:
            jumps.append({"well": nm, "span": max(zs) - min(zs),
                          "values": [round(z, 3) for z in zs],
                          "peers": [v[1] for v in vs]})

    # 孤立驼峰：本井管底比所有相邻井都高（重力管不可能，倒虹也只能单向升）
    camels = []
    for nm, vs in at_well.items():
        own = [v[0] for v in vs]
        if not own or max(own) - min(own) > 0.3:
            continue
        v = own[0]
        peer_zs = [x[2] for x in vs]
        if len(peer_zs) >= 2 and all(v - p > 0.3 for p in peer_zs):
            camels.append({"well": nm, "z": v,
                           "peers": sorted(((x[1], round(x[2], 3)) for x in vs),
                                           key=lambda x: x[1]),
                           "span": v - min(peer_zs)})

    # 主编号井位近邻高程冲突：两口井相距很近却给出不同地面高程。
    # 主编号 = WS/YS+数字 或 纯数字（沪南类成果表点号），排除带字母后缀的井室附属点
    #（本项目 2 m 内近邻对 575 组，绝大多数是同一井室的轮廓采样点，不能当重复点报）。
    main_pts = [p for p in pts
                if re.fullmatch(r"(?:(?:WS|YS)\d+|\d{1,5})",
                                (p.get("Name") or "").strip().upper())
                and p.get("X") is not None and p.get("Y") is not None]
    conflicts = []
    for i, a in enumerate(main_pts):
        for b in main_pts[i + 1:]:
            try:
                dist = math.hypot(float(a["X"]) - float(b["X"]),
                                  float(a["Y"]) - float(b["Y"]))
            except (TypeError, ValueError):
                continue
            ga = a.get("MDB_GroundH") or a.get("REP_AppH") or _f(a.get("GroundH"))
            gb = b.get("MDB_GroundH") or b.get("REP_AppH") or _f(b.get("GroundH"))
            if dist <= 2.5 and ga is not None and gb is not None and abs(ga - gb) >= 0.5:
                conflicts.append({"a": (a.get("Name") or "").strip(),
                                  "b": (b.get("Name") or "").strip(),
                                  "dist": dist, "ha": ga, "hb": gb,
                                  "dh": abs(ga - gb)})
    conflicts.sort(key=lambda x: -x["dh"])

    return {"segments": segments, "confirmed": confirmed, "suspect": suspect,
            "reverse": reverse, "jumps": jumps, "camels": camels,
            "near_conflicts": conflicts,
            "at_well": at_well, "known_names": known,
            "n_lines": len(lines), "n_named": len(gid2name)}


def seg_text(s):
    return (f"{s['start']}→{s['end']} Φ{int(_f(s['dia']) or 0)} "
            f"管底 {s['z_start']:.3f}→{s['z_end']:.3f} "
            f"（沿段变化 {s['rise']:+.3f} m，{s['pct']:+.1f}%）")
