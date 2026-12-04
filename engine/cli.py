# -*- coding: utf-8 -*-
"""命令行入口：扫描 → 解析（含扫描件 OCR）→ 规则 → 意见书。"""
import argparse
import datetime
import os
import sys


def _f(v, d=None):
    try:
        return float(v)
    except (TypeError, ValueError):
        return d

if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from engine import (docs, ocr as ocrmod, rep as repmod, rules, rtki,
                        scan, shpio, rpt, datasource)
else:
    from . import (docs, ocr as ocrmod, rep as repmod, rules, rtki,
                   scan, shpio, rpt, datasource)

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

DEFAULT_OCR = {"enabled": True, "dpi": 300, "cert_pages": 6,
               "check_pages": 3, "report_pages": 2, "sketch_pages": 0}


def log(msg):
    print(msg, flush=True)


def _cert_dates(text):
    """从证书文字推有效期：发布日期 + 1 年（校准证书常规复校周期）。"""
    import re
    out = []
    flat = re.sub(r"\s+", " ", text or "")
    m = re.search(r"(?:发布日期|发证日期|Date of Issue)\s*[:：]?\s*(20\d{2})\s*年\s*(\d{1,2})\s*月"
                  r"\s*(\d{1,2})?\s*日?", flat)
    if not m:
        m = re.search(r"(20\d{2})年(\d{1,2})月(\d{1,2})日\s*$", flat)
    if m:
        s = datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        try:
            e = s.replace(year=s.year + 1)
        except ValueError:
            e = s.replace(year=s.year + 1, day=28)
        out.append((s, e))
    return out


def _scan_inventory(files, opt, logf):
    """全项目 PDF 的扫描件清点：页数 / 扫描页 / 是否已 OCR。"""
    inv = []
    for p in files.get("all_pdf", []):
        try:
            doc = __import__("pymupdf").open(p)
            n = len(doc)
            kinds = [ocrmod.page_kind(doc, i) for i in range(n)]
            doc.close()
        except Exception:  # noqa: BLE001
            continue
        sc = [i for i, k in enumerate(kinds) if k == "scan"]
        if sc:
            inv.append({"file": os.path.basename(p), "path": p, "pages": n,
                        "scan_pages": sc, "ocr": False})
    return inv


def build_ctx(project_dir, report_pdf, licences, all_rtk=None, all_checks=None,
              ocr_opt=None):
    opt = dict(DEFAULT_OCR)
    if ocr_opt:
        opt.update(ocr_opt)
    files = scan.classify(project_dir)
    name = os.path.basename(project_dir)
    log(f"  资料扫描：报告 {'✓' if files['report'] else '✗'}；"
        f"检查记录 {len(files['check_records'])}；检查报告 {len(files['check_report'])}；"
        f"证书 {len(files['certs'])}；原始记录 {len(files['raw_obs'])}；"
        f"GNSS控制 {len(files.get('gnss_control', []))}；SHP {len(files['shp_files'])}")

    ostatus = ocrmod.status()
    enable_ocr = bool(opt["enabled"] and ostatus["available"])
    log(f"  扫描件识别：{'启用（%s）' % ostatus['lang'] if enable_ocr else '未启用 — ' + str(ostatus['message'])}")

    rep = None
    if files["report"]:
        rep = repmod.parse(files["report"])
        pg = f"{rep['pages']} 页" if rep.get("pages") else "Word 版"
        log(f"  报告解析：{pg}；汇总表 {len(rep['summary_rows'])} 行；"
            f"要素表 {len(rep['factor_rows'])} 行；成果表 {len(rep['result_rows'])} 行")
        if rep.get("project_name") and len(rep["project_name"]) > len(name):
            name = rep["project_name"]

    # v3.5：入库数据可能是散落 SHP、ZIP 内 SHP，或仅 MDB；并回填 MDB 点号
    shp_dir, mdb = datasource.prepare(project_dir, files, log)
    shp = shpio.load(shp_dir, log) if shp_dir else \
        {"points": [], "lines": [], "areas": [], "files": [], "errors": []}
    datasource.enrich(shp, mdb, log)
    if not any((p.get("Name") or "").strip() for p in shp["points"]):
        # 无 MDB（散装 SHP 无点号字段）时用成果表按坐标匹配回填
        datasource.enrich_from_result_table(shp, (rep or {}).get("result_rows") or [], log)
    flow = datasource.flow_analysis(shp, log)
    src = "散落SHP" if files["shp_dir"] else ("ZIP解压" if shp_dir else "无SHP")
    log(f"  入库数据（{src}）：点 {len(shp['points'])}；线 {len(shp['lines'])}；"
        f"面 {len(shp['areas'])}；点号 {flow['n_named']} 个；"
        f"MDB {len(mdb)} 表")

    rtk_recs, rtk_by_file = [], []
    for p in files["raw_obs"]:
        rs = rtki.load(p)
        if not rs:
            continue
        rtk_recs += rs
        rtk_by_file.append({"path": p, "recs": rs, "summary": rtki.summary(rs),
                            "keys": {f"{r['name']}|{round(r['north'], 3)}|{round(r['east'], 3)}" for r in rs}})
    s = rtki.summary(rtk_recs)
    dates_all = sorted({r["dt"].date() for r in rtk_recs if r["dt"]})

    # v3.7：GNSS-RTK 专项检查（碎部点重初始化/重合差 + 控制点 4.1.7）
    from . import gnsscheck as gnssmod
    gcfg = gnssmod.cfg_of(ocr_opt)
    gnss = {"cfg": gcfg, "rtk": gnssmod.check_rtk(rtk_recs, gcfg), "ctrl": []}
    for p in files.get("gnss_control", []):
        try:
            gnss["ctrl"].append(gnssmod.check_control(p, gcfg))
        except Exception as e:  # noqa: BLE001
            log(f"  [GNSS 控制数据检查失败] {os.path.basename(p)}: {e}")
            gnss["ctrl"].append({"path": p, "items": [], "summary": {"n_bad": 1}, "error": str(e)})
    if gnss["rtk"]["summary"]["n_checks"]:
        log(f"  GNSS 重抽：{gnss['rtk']['summary']['n_checks']} 组，"
            f"最大较差 {gnss['rtk']['summary']['max_d_mm']:.1f} mm；"
            f"超 20 点未检区间 {gnss['rtk']['summary']['n_bad_span']} 处")
    for c in gnss["ctrl"]:
        log(f"  GNSS 控制数据：{os.path.basename(c.get('path', ''))} "
            f"{c.get('summary', {}).get('n_pts', 0)} 点 / 问题 {c.get('summary', {}).get('n_bad', 0)} 项")

    checks = [docs.parse_check_record(p, ocr_max=opt["check_pages"] if enable_ocr else 0)
              for p in files["check_records"]]
    check_reports = [docs.parse_check_report(p, ocr_max=opt["report_pages"] if enable_ocr else 0)
                     for p in files["check_report"]]

    # 证书：文字层 + OCR
    cert_text, cert_fields, cert_meta = {}, [], {}
    for p in files["certs"]:
        if enable_ocr:
            r = ocrmod.pdf_text(p, max_pages=opt["cert_pages"], dpi=opt["dpi"], allow_ocr=True,
                                progress=log if opt.get("verbose") else None)
            cert_text[p] = r["text"]
            fld = ocrmod.extract_cert_fields(r["text"])
            fld["_file"] = os.path.basename(p)
            fld["_ocr_pages"] = len(r["ocr_pages"])
            fld["_scan_pages"] = len(r["scan_pages"])
            cert_fields.append(fld)
            cert_meta[p] = {"ocr_pages": len(r["ocr_pages"]), "cached": r["cached"],
                            "scan_pages": r["scan_pages"], "chars": len(r["text"])}
            if r["ocr_pages"]:
                log(f"    证书识别：{os.path.basename(p)} OCR {len(r['ocr_pages'])} 页，"
                    f"{len(r['text'])} 字{'（缓存）' if r['cached'] else ''}")
        else:
            cert_text[p] = scan.pdf_text(p, 6)

    inv = _scan_inventory(files, opt, log)
    n_scan_doc = sum(len(x["scan_pages"]) for x in inv)
    if inv:
        log(f"  扫描件：{len(inv)} 个文件 / {n_scan_doc} 页"
            + ("（已识别）" if enable_ocr else "（未识别，仅登记）"))

    cdates = []
    for t in cert_text.values():
        cdates += _cert_dates(t)

    def _as_date(v):
        if isinstance(v, datetime.datetime):
            return v.date()
        if isinstance(v, datetime.date):
            return v
        return None

    pro_times = sorted({_as_date(p.get("ProTime")) for p in shp["points"]} - {None})

    # 许可证匹配
    lic = None
    for L in licences:
        if rep and rep["licence_no"] and L.get("no"):
            a = rep["licence_no"].replace("（", "(").replace("）", ")")
            b = L["no"].replace("（", "(").replace("）", ")")
            if a == b or a.replace("FC", "") == b.replace("FC", ""):
                lic = L
                break
        if lic is None and L.get("name") and rep and rep["project_name"]:
            tail = rep["project_name"].replace("排水管线跟踪测量", "")
            if L["name"] and L["name"] in tail:
                lic = L
    if lic is None and rep and "二期" in (rep["project_name"] or ""):
        lic = next((L for L in licences if L.get("name") and "二期" in L["name"]), None)
    if lic is None and rep and "一期" in (rep["project_name"] or ""):
        lic = next((L for L in licences if L.get("name") and "一期" in L["name"]), None)
    if lic is None and rep and rep["licence_no"]:
        best = [L for L in licences if L.get("no")]
        if best:
            lic = best[0]

    ctx = {
        "dir": project_dir, "name": name, "files": files, "rep": rep, "shp": shp,
        "mdb": mdb, "flow": flow,
        "checks": checks, "check_reports": check_reports, "cert_text": cert_text,
        "cert_fields": cert_fields, "cert_meta": cert_meta,
        "cert_dates": cdates, "licence": lic,
        "ocr": {"enabled": enable_ocr, "status": ostatus, "inventory": inv,
                "texts": cert_text},
        "rtk": {"recs": rtk_recs, "summary": s, "files": rtk_by_file,
                "keys": {f"{r['name']}|{round(r['north'], 3)}|{round(r['east'], 3)}" for r in rtk_recs}},
        "rtk_dates": max(dates_all) if dates_all else None,
        "rtk_dates_all": dates_all, "gnss": gnss,
        "pro_times": pro_times,
        "all_rtk": [{"dir": d, "name": n, "keys": k, "summary": sm}
                    for d, n, k, sm in (all_rtk or [])],
        "all_checks": all_checks or [],
        "base": os.path.basename,
    }
    log(f"  原始记录：{s['n']} 条 / {s['unique']} 点号 / {s['n_days']} 个观测日"
        f"（{s['dates'][0]}~{s['dates'][1]}）" if s["n"] else "  原始记录：未解析到")
    log(f"  检查记录：{len(checks)} 份；评分 {[c['scores'] for c in checks]}；"
        f"证书有效期 {cdates or '未识别'}")
    return ctx


LAST_RESULTS = []


def run(root, out_dir=None, ocr_opt=None):
    global LAST_RESULTS
    LAST_RESULTS = []
    projects = scan.find_projects(root)
    if not projects:
        log(f"在 {root} 下未发现含成果报告的项目文件夹")
        return []
    log(f"发现 {len(projects)} 个项目")

    # 根目录下的规划许可证等公共凭证
    licences = []
    for dirpath, dirnames, files in os.walk(root):
        if dirpath.count(os.sep) - root.count(os.sep) > 1:
            continue
        for f in files:
            if f.lower().endswith(".pdf") and ("许可证" in f):
                try:
                    licences.append(docs.parse_licence(os.path.join(dirpath, f)))
                except Exception as e:  # noqa: BLE001
                    log(f"  [许可证解析失败] {f}: {e}")
    log(f"许可证：{[L['no'] for L in licences]}")

    # 先建一遍 RTK 指纹与检查记录指纹（用于跨项目比对）
    rtk_fp, chk_fp = [], []
    for d, r in projects:
        files = scan.classify(d)
        recs = []
        for p in files["raw_obs"]:
            recs += rtki.load(p)
        if recs:
            rtk_fp.append((d, os.path.basename(d),
                           {f"{x['name']}|{round(x['north'], 3)}|{round(x['east'], 3)}" for x in recs},
                           rtki.summary(recs)))
        for p in files["check_records"]:
            c = docs.parse_check_record(p, ocr_max=0)
            chk_fp.append((d, tuple(c["scores"]), tuple(i["text"] for i in c["items"])))

    results = []
    for d, r in projects:
        log(f"══ 审核：{os.path.basename(d)} ══")
        ctx = build_ctx(d, r, licences, rtk_fp, chk_fp, ocr_opt)
        findings = rules.check_all(ctx, log)
        results.append((ctx, findings))
        log(f"  结果：{ {k: sum(1 for f in findings if f['level'] == k) for k in ('A', 'B', 'C', 'OK', 'MANUAL')} }")

    LAST_RESULTS = results

    out_dir = out_dir or os.path.join(root, "_审核意见")
    os.makedirs(out_dir, exist_ok=True)
    files_out = []
    for ctx, findings in results:
        p = rpt.write_project(ctx, findings, out_dir)
        files_out.append(p)
        log(f"  → {p}")
    p = rpt.write_summary([(c, f) for c, f in results], out_dir)
    files_out.append(p)
    log(f"  → {p}")

    # v3.6：问题图层 DXF —— 五类空间问题分层 + 拉线注记，CAD 里一眼定位
    if (ocr_opt or {}).get("dxf", True):
        try:
            from . import dxfexp as dxfmod
        except ImportError:  # 直接运行 cli.py：此时 sys.path 里是父目录
            from engine import dxfexp as dxfmod  # type: ignore
        texth = _f((ocr_opt or {}).get("dxf_texth")) or 1.2
        for ctx, findings in results:
            try:
                p = dxfmod.default_path(ctx["dir"], out_dir)
                dxfmod.export_problem_layers(ctx["shp"], ctx["flow"], p, text_h=texth, log=log)
                files_out.append(p)
            except Exception as e:  # noqa: BLE001
                log(f"  [DXF 导出失败] {os.path.basename(ctx['dir'])}: {e}")

    # MDB / 窨井调查记录表（v3.11）
    if (ocr_opt or {}).get("mdb") or (ocr_opt or {}).get("wells"):
        try:
            from . import mdbexp as mdbmod, wellrec as wellmod
        except ImportError:  # 直接运行 cli.py
            from engine import mdbexp as mdbmod  # type: ignore
            from engine import wellrec as wellmod  # type: ignore
        for ctx, _findings in results:
            shp = ctx.get("shp") or {}
            if not shp.get("points"):
                continue
            rep = ctx.get("rep") or {}
            pname = rep.get("project_name") or ctx["name"]
            safe = "".join(c for c in pname if c not in '\\/:*?"<>|').strip() or "管线成果"
            meta = {"name": pname, "code": rep.get("project_no") or "",
                    "path": ctx["dir"]}
            if (ocr_opt or {}).get("mdb"):
                try:
                    p = os.path.join(ctx["dir"], safe + ".mdb")
                    mdbmod.export_mdb(shp["lines"], shp["points"],
                                      shp.get("areas") or [], p, project=meta, log=log)
                    files_out.append(p)
                except Exception as e:  # noqa: BLE001
                    log(f"  [MDB 导出失败] {os.path.basename(ctx['dir'])}: {e}")
            if (ocr_opt or {}).get("wells"):
                try:
                    p = os.path.join(ctx["dir"], "窨井调查记录表.xlsx")
                    wellmod.export(shp["lines"], shp["points"], p, log=log)
                    files_out.append(p)
                except Exception as e:  # noqa: BLE001
                    log(f"  [窨井表导出失败] {os.path.basename(ctx['dir'])}: {e}")

    # Word 版（失败不影响 HTML 结果）
    if (ocr_opt or {}).get("word", True):
        try:
            from . import wordrep as wordmod
        except ImportError:  # 直接运行 cli.py：此时 sys.path 里是父目录
            from engine import wordrep as wordmod  # type: ignore
        try:
            for ctx, findings in results:
                files_out.append(wordmod.write_project(ctx, findings, out_dir))
            files_out.append(wordmod.write_summary(results, out_dir))
            log(f"  → Word：{sum(1 for f in files_out if f.lower().endswith('.docx'))} 个文件")
        except Exception as e:  # noqa: BLE001
            log(f"  [Word 导出失败] {e}")
    return files_out


def main():
    ap = argparse.ArgumentParser(description="地下管线跟踪测量成果质量检查（v3.7 GNSS 专项版）")
    ap.add_argument("path", nargs="?", default=".", help="项目文件夹或根目录")
    ap.add_argument("-o", "--out", default=None, help="意见书输出目录")
    ap.add_argument("--no-ocr", action="store_true", help="关闭扫描件识别")
    ap.add_argument("--dpi", type=int, default=300, help="扫描件识别渲染分辨率（默认 300）")
    ap.add_argument("--cert-pages", type=int, default=6, help="证书最多识别页数")
    ap.add_argument("--check-pages", type=int, default=3, help="检查记录最多识别页数")
    ap.add_argument("--no-dxf", action="store_true", help="不导出问题图层 DXF")
    ap.add_argument("--export-mdb", action="store_true",
                    help="每个项目导出 Access 数据库（上海入库标准表结构）")
    ap.add_argument("--export-wells", action="store_true",
                    help="每个项目导出窨井调查记录表（雨水/污水两表）")
    ap.add_argument("--dxf-texth", type=float, default=1.2,
                    help="DXF 注记字高（图面单位米，默认 1.2）")
    ap.add_argument("--check-sep", default="-", help="检查点后缀分隔符（默认 -，如 -J）")
    ap.add_argument("--check-mark", default="J", help="检查点标识字母（默认 J，大小写不敏感）")
    ap.add_argument("--rtk-limit-cm", type=float, default=8.0, help="RTK 检查点重合差限差 cm（默认 8）")
    ap.add_argument("--rtk-span", type=int, default=20, help="连续测定点数上限（默认 20）")
    ap.add_argument("--ctrl-delim", default="", help="控制数据分隔符（默认任意空白，可填 , 等）")
    ap.add_argument("--ctrl-plane-mm", type=float, default=20.0, help="4 组平面点位较差限差 mm")
    ap.add_argument("--ctrl-repeat-mm", type=float, default=30.0, help="重复抽样检查较差限差 mm")
    ap.add_argument("--ctrl-edge-den", type=float, default=500.0, help="边长较差分母（1/(2×den)×d）")
    ap.add_argument("--ctrl-angle-sec", type=float, default=60.0, help="角度较差限差秒")
    ap.add_argument("--profile-dxf", default=None, help="主管走向 DXF：仅导出实测纵断面后退出")
    ap.add_argument("--profile-data", default=None, help="成果数据库目录（SHP 所在，留空取项目根目录）")
    ap.add_argument("--profile-out", default=None, help="纵断面 DXF 输出路径（自动加雨/污后缀）")
    ap.add_argument("--profile-hden", type=float, default=1000.0, help="横向比例分母（默认 1000）")
    ap.add_argument("--profile-vden", type=float, default=100.0, help="纵向比例分母（默认 100）")
    ap.add_argument("--profile-node-w", type=float, default=1.2, help="纵断节点（井）宽")
    ap.add_argument("--profile-node-h", type=float, default=1.0, help="纵断节点（井）高")
    ap.add_argument("--profile-node-cap", type=float, default=0.5, help="纵断节点上下出头")
    ap.add_argument("--profile-texth", type=float, default=2.5, help="纵断面注记字高")
    ap.add_argument("--profile-grid-step", type=float, default=20.0, help="整桩竖向网格间距（米）")
    ap.add_argument("--profile-hgrid", type=float, default=1.0, help="横向高程网格间距（米，默认 1）")
    ap.add_argument("--profile-join-gap", type=float, default=10.0,
                    help="两段管首尾间距 ≤ 此值则连绘为一段，> 此值才分段（米，默认 10）")
    ap.add_argument("--no-plan", action="store_true",
                    help="实测纵断面不带平面图（默认带：纵断面下方加沿里程展开的平面带）")
    ap.add_argument("--plan-width", type=float, default=20.0,
                    help="平面带宽（米，管线居中，默认 20）")
    ap.add_argument("--plan-texth", type=float, default=0.0,
                    help="平面图字高（图形单位，0=按带宽自动）")
    ap.add_argument("--plan-design", default=None,
                    help="设计平面 DXF：原样叠在平面带下层（图元/文字/图层全保留，"
                         "按原图层分开，不要看的关层）")
    ap.add_argument("--plan-center-layer", default=None,
                    help="道路中心线图层关键字（算「管位=距路中」，留空自动找中线/中心线）")
    ap.add_argument("--plan-other", action="store_true",
                    help="平面带里也叠其他类别管线（淡灰 9 号，图层 平面-雨/污-其他-*），"
                         "用于看与污水/燃气/给水的水平间距")
    ap.add_argument("--db-list", action="store_true",
                    help="只列出目录下（含子目录）的 GXGC 数据库后退出，不跑质检")
    ap.add_argument("--db-info", action="store_true",
                    help="列出数据库并统计第一个可显示库的点/线/面数")
    ap.add_argument("-v", "--verbose", action="store_true", help="逐页显示识别进度")
    a = ap.parse_args()

    if a.db_list or a.db_info:
        from . import dbfind
        dbs = dbfind.find(os.path.abspath(a.path))
        for i, d in enumerate(dbs, 1):
            print(f"{i}. [{d['kind']}] {d['name']}  {d['dir']}")
        if a.db_info:
            vis = [d for d in dbs if d["kind"] in ("shp", "zip")]
            if not vis:
                print("没有可显示的数据库（需要 .shp 或含 .shp 的 .zip）")
                return 1
            ctx = dbfind.build_ctx(vis[0], log=print)
            s = ctx["shp"]
            print(f"免质检装载：点 {len(s['points'])} / 线 {len(s['lines'])}"
                  f" / 面 {len(s['areas'])}")
        return 0
    if a.profile_dxf:
        from . import profile_measured as pmod
        opt = {"h_den": a.profile_hden, "v_den": a.profile_vden,
               "node_w": a.profile_node_w, "node_h": a.profile_node_h,
               "node_cap": a.profile_node_cap, "text_h": a.profile_texth,
               "grid_step": a.profile_grid_step, "grid_h_step": a.profile_hgrid,
               "join_gap": a.profile_join_gap,
               "plan": not a.no_plan, "plan_width": a.plan_width,
               "plan_text_h": a.plan_texth, "plan_design": a.plan_design,
               "plan_center_layer": a.plan_center_layer,
               "plan_other": a.plan_other}
        base = os.path.splitext(a.profile_out or a.profile_dxf)[0]
        data_dir = a.profile_data or os.path.dirname(os.path.abspath(a.profile_dxf))
        res = pmod.run(a.profile_dxf, data_dir,
                       base + "_雨水实测纵断面.dxf",
                       base + "_污水实测纵断面.dxf", opt)
        for k, v in res.items():
            print(f"{k}：{v['chains']} 段 / {v['nodes']} 井"
                  f"（平面 {v.get('plan_wells', 0)} 井"
                  + (f"，叠其他管线 {v['plan_other']} 段" if v.get("plan_other") else "")
                  + f"）→ {v['path']}（横竖比例 {v['scale']}）")
        return 0
    opt = {"enabled": not a.no_ocr, "dpi": a.dpi, "cert_pages": a.cert_pages,
           "check_pages": a.check_pages, "verbose": a.verbose,
           "dxf": not a.no_dxf, "dxf_texth": a.dxf_texth,
           "mdb": a.export_mdb, "wells": a.export_wells,
           "gnss_check_sep": a.check_sep, "gnss_check_mark": a.check_mark,
           "gnss_rtk_limit_cm": a.rtk_limit_cm, "gnss_rtk_max_span": a.rtk_span,
           "gnss_ctrl_delim": a.ctrl_delim, "gnss_ctrl_plane_mm": a.ctrl_plane_mm,
           "gnss_ctrl_repeat_mm": a.ctrl_repeat_mm, "gnss_ctrl_edge_den": a.ctrl_edge_den,
           "gnss_ctrl_angle_sec": a.ctrl_angle_sec}
    run(os.path.abspath(a.path), a.out, opt)


if __name__ == "__main__":
    main()
