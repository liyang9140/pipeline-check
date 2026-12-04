# -*- coding: utf-8 -*-
"""数据库目录自动发现（v3.18）

用户诉求：**选一个文件夹，只要它下面（含子文件夹）有 GXGC 数据库，就直接把 2D/3D
显示出来，并能对数据库做所有操作，不必先点「开始检查」。**

所以这里只做「找库 + 轻量装载」，绝不解析 PDF、不跑 18 组规则：

    find(root)       递归找数据库目录（散落 SHP / 含 SHP 的 ZIP / 只有 MDB）
    build_ctx(db)    装成与质检上下文同构的 ctx（rep 为空），界面复用同一套渲染与导出

判定顺序有讲究：
  · 目录内有 .shp          → 直接可显示（最准，优先）
  · 目录内有含 .shp 的 zip → 解压后可显示（上海交付常见形态）
  · 只有 .mdb              → 登记但不可显示（Access 里没有几何，得配 SHP）
缓存目录（`_`/`.` 开头、build/dist 等）默认跳过，避免把解压缓存当成交付库；
但用户直接选中缓存目录时，root 自身仍会判定，不会被跳过。
"""
import os
import time
import zipfile

from . import datasource, shpio

_SKIP = {"build", "dist", "__pycache__", ".git", ".venv", "venv", "node_modules",
         "site-packages", "build3", "build4", "build5", "build6",
         "dist3", "dist4", "dist5", "dist6"}


def _zip_shp(zpath):
    try:
        with zipfile.ZipFile(zpath) as z:
            return [n for n in z.namelist() if n.lower().endswith(".shp")]
    except Exception:  # noqa: BLE001
        return []


def probe(dirpath, files=None):
    """判一个目录是不是数据库目录；返回 dict 或 None。"""
    try:
        names = files if files is not None else os.listdir(dirpath)
    except OSError:
        return None
    low = [f for f in names if not f.startswith("~$")]
    shps = [f for f in low if f.lower().endswith(".shp")]
    mdbs = [f for f in low if f.lower().endswith(".mdb")]
    zips = [f for f in low if f.lower().endswith(".zip")]
    name = os.path.basename(os.path.abspath(dirpath)) or dirpath
    if name.startswith("_") or name.startswith("."):     # 缓存/隐藏目录取父目录名
        name = os.path.basename(os.path.dirname(os.path.abspath(dirpath))) or name
    if shps:
        return {"dir": dirpath, "name": name, "kind": "shp",
                "shp_dir": dirpath, "shp_files": sorted(shps),
                "zips": [], "mdb": (os.path.join(dirpath, sorted(mdbs)[0])
                                    if mdbs else None)}
    for z in sorted(zips):
        inner = _zip_shp(os.path.join(dirpath, z))
        if inner:
            return {"dir": dirpath, "name": name, "kind": "zip",
                    "shp_dir": None, "shp_files": [], "zips": [os.path.join(dirpath, z)],
                    "mdb": (os.path.join(dirpath, sorted(mdbs)[0]) if mdbs else None)}
    if mdbs:
        return {"dir": dirpath, "name": name, "kind": "mdb",
                "shp_dir": None, "shp_files": [], "zips": [],
                "mdb": os.path.join(dirpath, sorted(mdbs)[0])}
    return None


def find(root, log=None, max_n=60):
    """递归找数据库（含子目录）。root 自身也判。"""
    root = os.path.abspath(root or "")
    out = []
    if not os.path.isdir(root):
        return out

    def _take(d, files=None):
        r = probe(d, files)
        if r:
            out.append(r)

    # 子目录里跳过 `_` 开头的缓存（_入库数据_解压 / _mdb缓存 / _编辑备份_*），
    # 否则同一个库会被缓存目录重复列一遍；但 root 自身仍判（用户直接选缓存目录时）。
    for dirpath, dirnames, files in os.walk(root):
        dirnames[:] = [d for d in dirnames
                       if d.lower() not in _SKIP and not d.startswith(".")
                       and not d.startswith("_")]
        for d in list(dirnames):
            _take(os.path.join(dirpath, d), None)
        if len(out) >= max_n:
            break
    if not out:                       # 兜底：根源目录本身就是库（或含 zip 的交付目录）
        _take(root)
    # 同一目录只留一条；可显示的（shp/zip）在前
    seen, uniq = set(), []
    for r in sorted(out, key=lambda x: (0 if x["kind"] in ("shp", "zip") else 1,
                                        len(x["dir"]))):
        key = os.path.normcase(os.path.abspath(r["dir"]))
        if key in seen:
            continue
        seen.add(key)
        uniq.append(r)
    if log:
        vis = [r for r in uniq if r["kind"] in ("shp", "zip")]
        log(f"发现数据库 {len(vis)} 个"
            + (f"（另有 {len(uniq) - len(vis)} 个只有 MDB，无法显示几何）"
               if len(uniq) > len(vis) else ""))
        for r in vis:
            log(f"    · {r['name']}（{r['kind']}）{r['dir']}")
    return uniq


_EMPTY_FILES = {
    "report": None, "check_records": [], "check_report": [], "certs": [],
    "sketch": [], "maps": [], "survey": [], "raw_obs": [], "gnss_control": [],
    "mdb": None, "shp_dir": None, "shp_files": [], "zip_files": [],
    "design": [], "licence": [], "photos": 0, "all_pdf": [], "word_reports": [],
    "extra_xls": [],
}


# ── 点号回填（v3.18.1）──────────────────────────────────────────────
# GXGC 的 SHP 点表里**没有点号字段**（只有 GID），图上的 YS1/WS2 全部来自
# 成果报告的「管线点成果表」按坐标回填。只开库时若不同时解析报告，图上就
# 只能退回显示 GID 前 8 位（BEC14164 之类），这不是井号。所以免质检开库也
# 要沿库目录向上找成果报告，只取成果表做坐标匹配，不跑任何检查规则。

_REPORT_CACHE = {}                       # (path, mtime, size) -> result_rows
_REPORT_EXT = (".doc", ".docx", ".pdf")
_REPORT_SKIP = ("图集", "规范", "标准", "设计图", "图纸", "管立得", "量表")


def _report_candidates(db_dir, max_up=3, limit=6):
    """库目录本身 + 向上 max_up 级里找可能的成果报告，近的、Word 的优先。"""
    base = os.path.abspath(db_dir or "")
    chain, cur = [], base
    while cur and len(chain) <= max_up:
        chain.append(cur)
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
    out, seen = [], set()
    for lvl, d in enumerate(chain):
        try:
            names = os.listdir(d)
        except OSError:
            continue
        hit = []
        for fn in names:
            if fn.startswith("~$") or fn.startswith("_") or fn.startswith("."):
                continue
            if not fn.lower().endswith(_REPORT_EXT):
                continue
            if any(k in fn for k in _REPORT_SKIP):
                continue
            p = os.path.join(d, fn)
            if not os.path.isfile(p):
                continue
            try:
                if os.path.getsize(p) > 20 * 1024 * 1024:   # 别去啃 30 MB 图集
                    continue
            except OSError:
                continue
            hit.append(p)
        # Word 报告通常带成果表；自检报告 PDF 里只有结论，排后面
        hit.sort(key=lambda p: (0 if p.lower().endswith((".doc", ".docx")) else 1,
                                0 if ("成果" in p or "报告" in p) else 1, p))
        for p in hit:
            k = os.path.normcase(p)
            if k not in seen:
                seen.add(k)
                out.append(p)
    return out[:limit]


def _report_rows(path, log):
    try:
        from . import rep
        st = os.stat(path)
        key = (os.path.normcase(path), int(st.st_mtime), st.st_size)
        if key not in _REPORT_CACHE:
            _REPORT_CACHE[key] = list(rep.parse(path).get("result_rows") or [])
        return _REPORT_CACHE[key]
    except Exception as e:  # noqa: BLE001
        log(f"   报告解析失败：{os.path.basename(path)}（{e}）")
        return []


def _has_name(p):
    return bool(str(p.get("_name") or p.get("Name") or p.get("Exp_No") or "").strip())


def attach_report_names(ctx, log=print):
    """免质检开库时把井号回填到点要素，返回 {hit,total,report}。

    只解析成果表，不跑规则、不写库；按坐标 0.006 m 匹配（与检查阶段同一口径）。
    多份报告取成果表行数最多的那份，避免库目录里的「成果检查报告.pdf」
    （常常只有自检结论、0 行成果表）把上级目录的真成果报告挡掉。
    """
    shp = ctx.get("shp") or {}
    pts = shp.get("points") or []
    total = len(pts)
    if not total:
        return {"hit": 0, "total": 0, "report": ""}
    need = sum(1 for p in pts if not _has_name(p))
    if not need:
        return {"hit": 0, "total": total, "report": ""}

    db = ctx.get("db") or {}
    idx = shpio.tol_index(pts)
    best_hit, best_path, best_map, best_rows = 0, "", {}, []
    for path in _report_candidates(ctx.get("dir") or db.get("dir") or ""):
        rows = _report_rows(path, log)
        if not rows:
            continue
        found = {}
        for r in rows:
            nm = str(r.get("name") or "").strip()
            e, n = r.get("east"), r.get("north")
            if not nm or e is None or n is None:
                continue
            for p in shpio.near(idx, e, n):
                if _has_name(p):
                    continue
                found.setdefault(id(p), (p, nm))
        # 按「真正匹配上的点数」选报告，而不是按成果表行数：
        # 同目录可能有别的项目报告，行数多却一个点对不上。
        if len(found) > best_hit:
            best_hit, best_path, best_map, best_rows = len(found), path, found, rows
        if best_hit >= need:
            break
    if not best_hit:
        log("   点号回填：未找到带成果表的报告（图上只能显示 GID 短码）")
        return {"hit": 0, "total": total, "report": ""}

    hit = 0
    for p, nm in best_map.values():
        p["_name"] = nm
        p["Name"] = nm
        hit += 1
    ctx["names"] = {"hit": hit, "total": total,
                    "report": os.path.basename(best_path), "rows": len(best_rows)}
    log(f"   点号回填：{hit}/{total} 个（{os.path.basename(best_path)} 成果表"
        f" {len(best_rows)} 行 ↔ 入库点坐标）")
    return ctx["names"]


def build_ctx(db, log=print, with_mdb=True):
    """把 find() 的一条结果装成 ctx（与 build_ctx 同构，只是没有报告/规则）。

    with_mdb=False 时跳过 Access 读取（PowerShell 导出较慢），先出图，
    井号稍后由 GUI 后台补回填。
    """
    files = dict(_EMPTY_FILES)
    files["dir"] = db["dir"]
    files["shp_dir"] = db.get("shp_dir")
    files["shp_files"] = list(db.get("shp_files") or [])
    files["zip_files"] = list(db.get("zips") or [])
    files["mdb"] = db.get("mdb")
    log(f"装载数据库：{db.get('name')}（{db.get('kind')}）")
    shp_dir, mdb = datasource.prepare(
        db["dir"], files if with_mdb else dict(files), log)
    if not with_mdb:
        mdb = {}
    shp = shpio.load(shp_dir, log) if shp_dir else \
        {"points": [], "lines": [], "areas": [], "files": [], "errors": []}
    if mdb:
        datasource.enrich(shp, mdb, log)
    flow = datasource.flow_analysis(shp, log)
    # 井号不在 SHP 里；只开库也要按报告成果表回填，否则图上标的是 GID 短码
    names = attach_report_names(
        {"dir": db["dir"], "db": db, "shp": shp}, log=log)
    ctx = {
        "dir": db["dir"], "name": db.get("name") or os.path.basename(db["dir"]),
        "files": files, "rep": {}, "shp": shp, "mdb": mdb, "flow": flow,
        "db_mode": True, "db": db, "names": names,
        "checks": [], "check_reports": [], "cert_text": {}, "cert_fields": [],
        "cert_meta": {}, "cert_dates": [], "licence": None,
        "ocr": {"enabled": False, "status": {}, "inventory": [], "texts": {}},
        "rtk": {"recs": [], "summary": {}, "files": [], "keys": set()},
        "rtk_dates": None, "rtk_dates_all": [], "gnss": {"cfg": {}, "rtk": {}, "ctrl": []},
        "pro_times": [], "all_rtk": [], "all_checks": [],
        "base": os.path.basename,
    }
    log(f"数据库就绪（免质检）：点 {len(shp['points'])} / 线 {len(shp['lines'])}"
        f" / 面 {len(shp['areas'])}")
    return ctx
