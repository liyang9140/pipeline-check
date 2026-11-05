# -*- coding: utf-8 -*-
"""v3.5 回归：ZIP/MDB 数据源接入、点号回填、倒流、底标高驼峰、空数据守卫。

用法：
    python _test_v35.py [项目目录]
不传项目目录时用源码目录的上级（即交付项目根）。
无 ZIP/MDB 的环境会跳过对应集成项，只跑纯逻辑用例，仍返回 0。
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from engine import datasource, rules, scan, shpio  # noqa: E402

PASS, FAIL = [], []


def chk(name, cond, info=""):
    (PASS if cond else FAIL).append(name)
    print(("  [OK] " if cond else "  [!!] ") + name + (" — " + str(info) if info else ""))


def quiet(*_a):
    pass


def main():
    prj = sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(HERE)
    print("项目：", prj)

    # ── 1. 纯逻辑：seg_text / 孤立驼峰构造 ──
    seg = {"start": "A", "end": "B", "dia": 600, "z_start": 1.0, "z_end": 2.0,
           "rise": 1.0, "length": 10.0, "pct": 10.0, "flow": "1", "gid": "x"}
    chk("seg_text 含井号与管底", "A→B" in datasource.seg_text(seg) and "1.000" in datasource.seg_text(seg))

    # ── 1b. 成果表坐标回填（无 MDB 项目，纯逻辑）──
    shp_fake = {"points": [
        {"GID": "g1", "X": 100.0, "Y": 50.0},
        {"GID": "g2", "X": 200.0, "Y": 60.0},
        {"GID": "g3", "X": 100.05, "Y": 50.02},   # 与 g1 同近 12 号点，一对一防重
    ], "lines": [{"GID": "L1", "StGlobalID": "g1", "EdGlobalID": "g2"}]}
    rows_fake = [
        {"name": "12", "east": 50.01, "north": 100.02, "pipe_h": -1.5,
         "app_h": 4.0, "depth": 5.5},
        {"name": "13", "east": 60.0, "north": 200.0, "pipe_h": None,
         "app_h": 3.0, "depth": None},
    ]
    n2 = datasource.enrich_from_result_table(shp_fake, rows_fake, quiet)
    names = [p.get("Name") for p in shp_fake["points"]]
    chk("成果表回填一对一（近邻点不共用一号）",
        n2 == 2 and sorted(x for x in names if x) == ["12", "13"], names)
    chk("回填携带管线标高", shp_fake["points"][0].get("REP_PipeH") == -1.5)
    chk("线端点名已连带回填",
        shp_fake["lines"][0]["NameStart"] == "12"
        and shp_fake["lines"][0]["NameEnd"] == "13")

    # ── 2. 空数据守卫：0 条数据时数据库类不得报 OK ──
    empty = {"shp": {"points": [], "lines": [], "areas": [], "files": [], "errors": []},
             "files": {"zip_files": [], "shp_dir": None, "mdb": None},
             "rep": None, "mdb": {}, "flow": {}, "checks": [], "check_reports": [],
             "cert_text": {}, "cert_fields": [], "cert_meta": {}, "cert_dates": [],
             "licence": None, "ocr": {}, "rtk": {"recs": [], "summary": {}, "keys": set()},
             "rtk_dates": None, "rtk_dates_all": [], "pro_times": [],
             "all_rtk": [], "all_checks": [], "base": os.path.basename}
    fs = rules.check_all(empty, quiet)
    bogus = [x["title"] for x in fs if x["level"] == "OK" and x["group"] in rules.DB_GROUPS]
    chk("空数据不产生数据库类 OK", not bogus, bogus[:3])
    chk("空数据给出 MANUAL 降级项", any(x["level"] == "MANUAL" for x in fs))
    chk("空数据给出 A 级『入库数据未加载』",
        any(x["level"] == "A" and "未加载" in x["title"] for x in fs))

    # ── 3. 集成：ZIP 解压 + MDB 读取 + 点号回填 ──
    files = scan.classify(prj)

    # 3a. 资料分类抗污染：源码目录的 requirements.txt、PyInstaller warn-*.txt、
    #     纵断面自测 csv 不得算作外业观测记录
    junk = [p for p in files["raw_obs"]
            if "build" in p.replace("\\", "/").split("/")
            or os.path.basename(p).startswith(("requirements", "_t_", "warn-"))]
    chk("原始观测记录不含构建产物/源码临时文件", not junk, junk[:3])
    chk("原始观测记录只保留真实 RTK 导出", len(files["raw_obs"]) == 1,
        [os.path.basename(x) for x in files["raw_obs"]])
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        fake = os.path.join(td, "warn-xx.txt")
        open(fake, "w", encoding="utf-8").write(
            "This file lists modules PyInstaller was not able to find.\n" * 10)
        fake_csv = os.path.join(td, "profile.csv")
        open(fake_csv, "w", encoding="utf-8").write(
            "里程(m),地面标高(m),管底标高(m)\n0.000,5.629,2.280\n7.897,5.677,2.334\n")
        chk("_is_raw_obs 拒绝非 RTK 文本", not scan._is_raw_obs(fake))
        chk("_is_raw_obs 拒绝剖面 csv", not scan._is_raw_obs(fake_csv))
    projects = scan.find_projects(prj)
    bad_prj = [d for d, _ in projects
               if any(seg in ("build", "dist", "__pycache__")
                      for seg in d.replace("\\", "/").split("/"))]
    chk("find_projects 不把构建目录当项目", not bad_prj, bad_prj[:2])

    has_zip = any(files.get("zip_files") or [])
    has_mdb = bool(files.get("mdb"))
    if not (has_zip or files.get("shp_dir")):
        print("  (无入库数据，跳过集成项)")
        return summary()
    shp_dir, mdb = datasource.prepare(prj, files, quiet)
    chk("取到可用 SHP 目录", bool(shp_dir) and os.path.isdir(shp_dir or ""), shp_dir)
    shp = shpio.load(shp_dir, quiet)
    chk("读到点要素", len(shp["points"]) > 0, len(shp["points"]))
    chk("读到线要素", len(shp["lines"]) > 0, len(shp["lines"]))
    if has_mdb:
        chk("MDB 表读取成功", len(mdb) > 0, len(mdb))
    datasource.enrich(shp, mdb, quiet)
    fl = datasource.flow_analysis(shp)
    chk("点号已回填", fl["n_named"] > 0, f"{fl['n_named']}/{len(shp['points'])}")
    chk("管段全部纳入分析", len(fl["segments"]) == len(shp["lines"]),
        f"{len(fl['segments'])}/{len(shp['lines'])}")

    # ── 4. 倒流 / 底标高判定的已知样本 ──
    if fl["n_named"]:
        names = {s["start"].upper() for s in fl["confirmed"] + fl["suspect"]}
        hit = {"WS23", "YS22", "YS26"} & names
        chk("点名井位 WS23/YS22/YS26 命中倒流清单", len(hit) == 3, sorted(hit))
        chk("已赋流向逆坡与疑似倒流均可检出",
            len(fl["confirmed"]) > 0 and len(fl["suspect"]) > 0,
            f"{len(fl['confirmed'])} / {len(fl['suspect'])}")
        cam = {c["well"].upper() for c in fl["camels"]}
        chk("孤立驼峰检出 WS56", "WS56" in cam, sorted(cam))
        ws56 = next((c for c in fl["camels"] if c["well"].upper() == "WS56"), None)
        if ws56:
            chk("WS56 管底 -4.088 且高出两端 >1 m",
                abs(ws56["z"] + 4.088) < 0.002 and ws56["span"] > 1.0,
                f"z={ws56['z']:.3f} span={ws56['span']:.3f}")
        cf = fl.get("near_conflicts") or []
        pair = {frozenset((c["a"].upper(), c["b"].upper())) for c in cf}
        chk("近邻高程冲突检出 WS55↔WS75", frozenset(("WS55", "WS75")) in pair,
            [(c["a"], c["b"], round(c["dh"], 3)) for c in cf[:6]])
        chk("近邻高程冲突数量收敛（不含字母后缀井室点）", 0 < len(cf) <= 15, len(cf))
        fs = rules.check_all({"shp": shp, "files": files, "mdb": mdb, "flow": fl,
                              "rep": None, "checks": [], "check_reports": [],
                              "cert_text": {}, "cert_fields": [], "cert_meta": {},
                              "cert_dates": [], "licence": None, "ocr": {},
                              "rtk": {"recs": [], "summary": {}, "keys": set()},
                              "rtk_dates": None, "rtk_dates_all": [], "pro_times": [],
                              "all_rtk": [], "all_checks": [], "base": os.path.basename}, quiet)
        chk("规则层输出近邻高程冲突 B 级项",
            any(x["level"] == "B" and "重复编号" in x["title"] for x in fs))

        # ── 5. v3.6 问题图层 DXF 导出 ──
        from engine import dxfexp
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            dp = os.path.join(td, "问题图层_测试.dxf")
            st = dxfexp.export_problem_layers(shp, fl, dp, text_h=2.0, log=quiet)
            chk("DXF 文件生成", os.path.isfile(dp) and os.path.getsize(dp) > 1000,
                os.path.getsize(dp) if os.path.isfile(dp) else 0)
            raw = open(dp, "rb").read().decode("gbk", errors="replace")
            ln = raw.splitlines()
            lay = {ln[i + 2] for i, l in enumerate(ln) if l == "LAYER"}
            need = {x[0] for x in dxfexp.LAYERS}
            chk("DXF 六个问题图层全部定义", need <= lay, sorted(need - lay))
            n_line = sum(1 for l in ln if l == "LINE")
            n_text = sum(1 for l in ln if l == "TEXT")
            n_circle = sum(1 for l in ln if l == "CIRCLE")
            chk("DXF 图元齐全（段线+标记+注记）",
                n_line > 0 and n_circle > 0 and n_text > len(need) * 2,
                f"LINE {n_line} / CIRCLE {n_circle} / TEXT {n_text}")
            texts = []
            for i, l in enumerate(ln):
                if l == "TEXT":
                    j = i
                    while j < len(ln) - 1 and ln[j] != "0":
                        if ln[j] == "1":
                            texts.append(ln[j + 1])
                            break
                        j += 1
            chk("WS56 驼峰已注记", any("WS56" in t for t in texts))
            # 轴系互换：CAD_x=测量Y（东）、CAD_y=测量X（北）
            _p56 = next(p for p in shp["points"]
                        if (p.get("Name") or "").strip().upper() == "WS56")
            _c56 = dxfexp._name2xy(shp["points"])["WS56"]
            chk("DXF 坐标轴系互换（x=测量Y东，y=测量X北）",
                abs(_c56[0] - float(_p56["Y"])) < 0.01
                and abs(_c56[1] - float(_p56["X"])) < 0.01,
                f"CAD{_c56} vs 测量X{_p56.get('X')} Y{_p56.get('Y')}")
            chk("WS23 倒流段已注记", any("WS23" in t for t in texts))
            chk("注记无 GBK 乱码问号", not any("?" in t for t in texts))
            chk("DXF 版本与码页", "AC1009" in raw and "ANSI_936" in raw)
            chk("DXF 含 STYLE 表与 GB 文字样式（CAD 打开必要结构）",
                "STYLE" in ln and "GB" in ln and "gbenor.shx" in raw)
            # 字高可设置
            dp2 = os.path.join(td, "字高5.dxf")
            dxfexp.export_problem_layers(shp, fl, dp2, text_h=5.0, log=quiet)
            ln2 = open(dp2, "rb").read().decode("gbk", errors="replace").splitlines()
            hs = set()
            for i, l in enumerate(ln2):
                if l == "TEXT":
                    j = i
                    while j < len(ln2) - 1 and ln2[j] != "0":
                        if ln2[j] == "40":
                            hs.add(float(ln2[j + 1]))
                            break
                        j += 1
            chk("字高参数生效（全部为 5.0）", hs == {5.0}, sorted(hs)[:4])
    return summary()


def summary():
    print("\n通过 %d 项，失败 %d 项" % (len(PASS), len(FAIL)))
    if FAIL:
        print("失败：" + "、".join(FAIL))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
