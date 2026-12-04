# -*- coding: utf-8 -*-
"""v3.18 数据库直接打开 + 图形编辑 测试。

真实库一律复制到临时目录再改，绝不碰交付数据。
"""
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import shapefile

from engine import dbedit, dbfind, shpio

PASS = FAIL = 0


def chk(name, cond, info=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ✓ {name}" + (f"（{info}）" if info else ""))
    else:
        FAIL += 1
        print(f"  ✗ {name}" + (f"  ← {info}" if info else ""))


ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SRC = os.path.join(ROOT, "GXGC25063010938")

print("== 1. 数据库自动发现 ==")
dbs = dbfind.find(ROOT, log=lambda *a: None)
vis = [d for d in dbs if d["kind"] in ("shp", "zip")]
names = [os.path.basename(d["dir"]) for d in vis]
chk("项目根下发现可显示数据库 ≥2 个", len(vis) >= 2, f"{len(vis)} 个：{names}")
chk("发现 GXGC25063010938 数据库文件夹",
    any("GXGC25063010938" in n for n in names), str(names))
chk("不重复列缓存目录（_入库数据_解压 等）",
    not any(n.startswith("_") for n in names), str(names))
chk("可显示库默认排在 mdb-only 之前",
    all(d["kind"] in ("shp", "zip") for d in dbs[:len(vis)]))
one = dbfind.find(SRC)
chk("直接选中数据库文件夹也只认它自己",
    len(one) == 1 and one[0]["kind"] == "shp" and one[0]["shp_dir"] == SRC,
    f"{len(one)} 个 / {one[0]['kind'] if one else ''}")

cache = os.path.join(ROOT, "_入库数据_解压")
if os.path.isdir(cache):
    c = dbfind.find(cache)
    chk("缓存目录作为根时自身不被 `_` 前缀跳过", len(c) >= 1 and c[0]["shp_dir"] == cache)

tmp = tempfile.mkdtemp(prefix="db18_")
dbcopy = os.path.join(tmp, "GXGC25063010938")
shutil.copytree(SRC, dbcopy)

ctx = dbfind.build_ctx(dbfind.find(dbcopy)[0], log=lambda *a: None, with_mdb=False)
chk("免质检 ctx：点/线/面都读进来",
    len(ctx["shp"]["points"]) > 0 and len(ctx["shp"]["lines"]) > 0
    and len(ctx["shp"]["areas"]) > 0,
    f"{len(ctx['shp']['points'])} / {len(ctx['shp']['lines'])} / {len(ctx['shp']['areas'])}")
chk("免质检 ctx 没有报告但键齐全", ctx["rep"] == {} and "files" in ctx and ctx["db_mode"])

print("\n== 2. 载入与唯一键 ==")
st = dbedit.Store(dbcopy, log=lambda *a: None)
base = st.stats()
raw = shapefile.Reader(os.path.join(dbcopy, "GXGC25063010938_XWSP.shp"),
                       encoding="gbk", encodingErrors="replace")
n_pts = len(raw)
_orig_recs = [list(x) for x in raw.records()]
_orig_shape = raw.shapes()[0]
raw.close()
chk("XWSP 记录数被完整读入",
    sum(1 for it in st.of_kind("point")
        if it["_shp"] == "GXGC25063010938_XWSP.shp") == n_pts,
    f"{n_pts} 条")
oids = [it["_oid"] for it in st.alive()]
chk("oid 唯一", len(oids) == len(set(oids)), f"{len(oids)} 条")
chk("每个要素都记了来源文件", all(it.get("_shp") for it in st.alive()))
chk("文件元信息带原 shapeType", st.files["GXGC25063010938_XWSP.shp"]["shapeType"] == 11
    and st.files["GXGC25063010938_XWSL.shp"]["shapeType"] == 13
    and st.files["GXGC25063010938_XWSA.shp"]["shapeType"] == 15)

print("\n== 3. 改属性 / 改几何 ==")
p = st.of_kind("point")[0]
oid = p["_oid"]
st.update(oid, fields={"Note": "测试井-A"})
chk("改属性生效", st.get(oid).get("Note") == "测试井-A")
e0, n0 = p["_east"], p["_north"]
st.update(oid, geo={"east": e0 + 1.5, "north": n0 + 2.5, "z": 4.25})
q = st.get(oid)
chk("改点坐标与 Z 生效",
    abs(q["_east"] - (e0 + 1.5)) < 1e-9 and abs(q["_north"] - (n0 + 2.5)) < 1e-9
    and abs(q["_z"] - 4.25) < 1e-9,
    f"东{q['_east']:.3f} 北{q['_north']:.3f} Z{q['_z']:.3f}")
chk("X 字段=北、Y 字段=东（GXGC 口径）",
    abs(float(q["X"]) - q["_north"]) < 1e-3 and abs(float(q["Y"]) - q["_east"]) < 1e-3,
    f"X={q['X']} Y={q['Y']}")

ln = st.of_kind("line")[0]
g = list(ln["_geom"])
g[1] = (g[1][0] + 0.5, g[1][1])
st.update(ln["_oid"], geo={"geom": g})
chk("改线几何端点生效", st.get(ln["_oid"])["_geom"][1][0] == g[1][0])
chk("改线后长度已重算", st.get(ln["_oid"])["_len"] > 0)

print("\n== 4. 删除 / 撤销 / 复制 / 新增 ==")
two = [it["_oid"] for it in st.of_kind("point")[1:3]]
st.delete(two)
chk("删除 2 个点", st.n_alive("point") == base["point"] - 2,
    f"{st.n_alive('point')} / {base['point']}")
chk("删除是软删（items 仍保留，可撤销）",
    sum(1 for it in st.items if it["_deleted"]) == 2)
label = st.undo()
chk("撤销恢复删除", st.n_alive("point") == base["point"], f"{label}")

dup = st.duplicate([st.of_kind("point")[0]["_oid"]], dx=0.3, dy=0.3)
chk("复制要素 +1", len(dup) == 1 and st.n_alive("point") == base["point"] + 1)
d0 = st.get(dup[0])
chk("复制件坐标平移 0.3 m",
    abs(d0["_east"] - (st.of_kind("point")[0]["_east"] + 0.3)) < 1e-6)

newid = st.add_point(e0 + 100, n0 + 100, z=3.5, fields={"Note": "新增井-X"})
np_ = st.get(newid)
chk("新增点落进点文件", np_ and np_["_shp"] == "GXGC25063010938_XWSP.shp")
chk("新增点 X/Y 自动同步", abs(float(np_["Y"]) - (e0 + 100)) < 1e-3,
    f"Y={np_['Y']} 期望{e0 + 100:.3f}")

print("\n== 5. 保存回写（结构零变化）==")
before = {}
for fn in os.listdir(dbcopy):
    if fn.lower().endswith((".prj", ".cpg")):
        before[fn] = open(os.path.join(dbcopy, fn), "rb").read()
fields_before = {fn: [(f.name, str(f.field_type), f.size, f.decimal)
                      for f in m["fields"]] for fn, m in st.files.items()}
res = st.save()
chk("保存成功", res["ok"], str(res.get("files")))
chk("写前自动备份", bool(res["backup"]) and os.path.isdir(res["backup"]),
    os.path.basename(res["backup"] or ""))
bk = res["backup"]
chk("备份里有原始三件套",
    all(os.path.isfile(os.path.join(bk, fn)) for fn in
        ("GXGC25063010938_XWSP.shp", "GXGC25063010938_XWSP.dbf",
         "GXGC25063010938_XWSP.shx")))

for fn in ("GXGC25063010938_XWSP", "GXGC25063010938_XWSL", "GXGC25063010938_XWSA"):
    for ext in (".shp", ".shx", ".dbf"):
        chk(f"{fn}{ext} 仍在", os.path.isfile(os.path.join(dbcopy, fn + ext)))
for fn, data in before.items():
    chk(f"{fn} 未被改动", open(os.path.join(dbcopy, fn), "rb").read() == data)

r = shapefile.Reader(os.path.join(dbcopy, "GXGC25063010938_XWSP.shp"),
                     encoding="gbk", encodingErrors="replace")
recs = [(list(x), s) for x, s in zip(r.records(), r.shapes())]
chk("回写后仍为 POINTZ", r.shapeTypeName == "POINTZ", r.shapeTypeName)
chk("回写后字段定义完全一致",
    [(f.name, str(f.field_type), f.size, f.decimal) for f in r.fields[1:]]
    == fields_before["GXGC25063010938_XWSP.shp"])
chk("回写后记录数 = 原 +1 复制 +1 新增",
    len(r) == n_pts + 2, f"{len(r)} / {n_pts + 2}")
fnames = [f.name for f in r.fields[1:]]
names = [(x[fnames.index("Note")] if "Note" in fnames else "")
         for x in r.records()]
chk("改过的属性写回文件",
    "测试井-A" in names or "新增井-X" in names, str(names[:3]))
# Z 与坐标：找到测试井
idx = names.index("测试井-A") if "测试井-A" in names else -1
if idx >= 0:
    s = r.shapes()[idx]
    chk("改过的坐标与 Z 写回文件",
        abs(s.points[0][0] - (e0 + 1.5)) < 1e-3 and abs(s.z[0] - 4.25) < 1e-3,
        f"东{s.points[0][0]:.3f} Z{s.z[0]:.3f}")
# 未编辑的要素：字段值逐条完全一致（结构零变化的硬证据）
recs_new = [list(x) for x in r.records()]
chk("未编辑要素的字段值一字不差",
    recs_new[1:3] == _orig_recs[1:3],
    f"第2条 {recs_new[1][:5]} vs {_orig_recs[1][:5]}")
_empt = sum(1 for a, b in zip(_orig_recs, recs_new)
            for x, y in zip(a, b) if x is None and y is None)
chk("原空值仍为空（没被写成 0）",
    all((x is None) == (y is None) for a, b in zip(_orig_recs, recs_new)
        for x, y in zip(a, b)), f"空值对 {_empt}")
r.close()

for fn in ("GXGC25063010938_XWSL.shp", "GXGC25063010938_XWSA.shp"):
    rr = shapefile.Reader(os.path.join(dbcopy, fn), encoding="gbk",
                          encodingErrors="replace")
    chk(f"{fn} 类型未变", rr.shapeTypeName in ("POLYLINEZ", "POLYGONZ"),
        rr.shapeTypeName)
    rr.close()

print("\n== 6. 保存后重载 / 导出 ==")
st2 = dbedit.Store(dbcopy, log=lambda *a: None)
chk("重载后要素数一致", st2.n_alive("point") == base["point"] + 2,
    f"{st2.n_alive('point')}")
chk("重载后仍是未修改状态", not st2.dirty())

csvp = os.path.join(tmp, "选中.csv")
sel = [it["_oid"] for it in st2.of_kind("point")[:5]]
n = st2.export_csv(csvp, sel)
lines = open(csvp, encoding="utf-8-sig").read().strip().split("\n")
chk("导出 CSV 只含选中要素", n == 5 and len(lines) == 6, f"{n} 行 / 共 {len(lines)} 行")
chk("CSV 表头含东/北/Z", "东坐标" in lines[0] and "北坐标" in lines[0])

dxfp = os.path.join(tmp, "选中.dxf")
m = st2.export_dxf(dxfp, sel + [it["_oid"] for it in st2.of_kind("line")[:2]]
                   + [it["_oid"] for it in st2.of_kind("area")[:1]])
txt = open(dxfp, encoding="gbk", errors="replace").read()
chk("导出 DXF 含点/线/面", m >= 8 and "\nCIRCLE" in txt and "\nLINE" in txt,
    f"{m} 个要素")

shpd = os.path.join(tmp, "shp导出")
n2 = st2.export_shp(shpd, sel)
chk("导出 SHP 子集", n2 == 5 and os.path.isfile(
    os.path.join(shpd, "GXGC25063010938_XWSP.shp")), f"{n2} 个")
rr = shapefile.Reader(os.path.join(shpd, "GXGC25063010938_XWSP.shp"),
                      encoding="gbk", encodingErrors="replace")
chk("导出 SHP 保留原字段/类型",
    len(rr) == 5 and rr.shapeTypeName == "POINTZ"
    and [(f.name, f.size) for f in rr.fields[1:]]
    == [(f.name, f.size) for f in
        shapefile.Reader(os.path.join(dbcopy, "GXGC25063010938_XWSP.shp"),
                         encoding="gbk").fields[1:]])
rr.close()

print("\n== 7. 全删也保留空表结构 ==")
d3 = os.path.join(tmp, "empty")
shutil.copytree(SRC, d3)
s3 = dbedit.Store(d3, log=lambda *a: None)
s3.delete([it["_oid"] for it in s3.of_kind("point")])
s3.save()
rr = shapefile.Reader(os.path.join(d3, "GXGC25063010938_XWSP.shp"),
                      encoding="gbk", encodingErrors="replace")
chk("点全删 → 仍有 0 条 POINTZ 与完整字段",
    len(rr) == 0 and rr.shapeTypeName == "POINTZ"
    and len(rr.fields) == len(fields_before["GXGC25063010938_XWSP.shp"]) + 1,
    f"{len(rr)} 条 / {len(rr.fields) - 1} 字段")
rr.close()

print("\n== 8. 免质检开库的井号回填（v3.18.1）==")
from engine import geom as _geom  # noqa: E402

REAL = os.path.join(os.path.dirname(os.path.dirname(ROOT)),
                    "曹治路-提交甲方", "提交甲方")
if os.path.isdir(REAL):
    dbs8 = dbfind.find(REAL, log=lambda *a: None)
    ctx8 = dbfind.build_ctx(dbs8[0], log=lambda *a: None, with_mdb=False)
    nm8 = ctx8.get("names") or {}
    pts8 = ctx8["shp"]["points"]
    chk("免质检开库自动回填井号（全部点）",
        nm8.get("hit") == nm8.get("total") == len(pts8) == 51,
        f"{nm8.get('hit')}/{nm8.get('total')}")
    chk("选的是上级目录的真成果报告，不是库里 0 行的自检报告",
        nm8.get("report", "").endswith(".doc"), nm8.get("report", ""))
    names8 = [p.get("_name") for p in pts8]
    chk("点号是 YS1/WS2 这类井号，不是 GID 短码",
        "YS1" in names8 and "WS2" in names8
        and not any(len(str(x)) == 8 and str(x).isupper() for x in names8),
        str(names8[:5]))
    chk("视图标注（geom.name_of）走的是井号",
        _geom.name_of(pts8[0]) == pts8[0]["_name"], _geom.name_of(pts8[0]))
    # 直接选数据库文件夹 opens 同样能拿到上级报告
    db8 = dbfind.find(dbs8[0]["dir"], log=lambda *a: None)
    ctx8b = dbfind.build_ctx(db8[0], log=lambda *a: None, with_mdb=False)
    chk("直接打开库文件夹也能回填井号",
        (ctx8b.get("names") or {}).get("hit") == 51,
        str(ctx8b.get("names")))
else:
    print("  - 跳过（本机没有曹治路实测目录）")

print(f"\n通过 {PASS} 项，失败 {FAIL} 项")
shutil.rmtree(tmp, ignore_errors=True)
sys.exit(1 if FAIL else 0)
