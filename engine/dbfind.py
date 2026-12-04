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
    ctx = {
        "dir": db["dir"], "name": db.get("name") or os.path.basename(db["dir"]),
        "files": files, "rep": {}, "shp": shp, "mdb": mdb, "flow": flow,
        "db_mode": True, "db": db,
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
