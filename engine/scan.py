# -*- coding: utf-8 -*-
"""项目文件夹扫描与资料分类（修正 v1 的分类优先级缺陷）。

v1 的问题：先判“成果报告”，再判“检查”，只要文件名含“检查”就归入 check_pdfs，
导致《成果检查报告.pdf》（软件自检报告）与《质量检查记录》混为一类，
既掩盖了“检查报告内容为空”的问题，也让“两级检查”看起来齐备。
本版分别识别：成果报告 / 质量检查记录(过程+最终) / 质量检查报告 / 检定证书 /
            外业草图 / 地形图 / 调查表 / 原始观测记录 / 入库数据 / 设计书 / 规划许可证。
"""
import os
import re
import hashlib

try:
    import pymupdf
except ImportError:  # pragma: no cover
    import fitz as pymupdf


def pdf_text(path, max_pages=3):
    try:
        doc = pymupdf.open(path)
        t = "".join(doc[i].get_text() for i in range(min(max_pages, len(doc))))
        doc.close()
        return t
    except Exception:
        return ""


def has_text(path):
    try:
        doc = pymupdf.open(path)
        n = min(3, len(doc))
        total = sum(len(doc[i].get_text().strip()) for i in range(n))
        doc.close()
        return total > 30
    except Exception:
        return False


def md5(path, limit=None):
    h = hashlib.md5()
    with open(path, "rb") as f:
        while True:
            b = f.read(1 << 20)
            if not b:
                break
            h.update(b)
            if limit and f.tell() > limit:
                break
    return h.hexdigest()


# 非成果目录：构建产物 / 缓存 / 依赖目录不参与资料分类，也不作为项目候选。
# 典型污染：把 PyInstaller 的 build/.../warn-*.txt 当成外业观测记录（v3.5 修复）。
_SKIP_DIRS = {"build", "dist", "__pycache__", ".git", ".venv", "venv",
              "node_modules", "site-packages", "_work", "test", "tests"}


def _is_raw_obs(path):
    """内容校验：只有确实能解析成批 RTK 点的 txt/csv 才算原始观测记录。

    光看扩展名会把 requirements.txt、PyInstaller warn-*.txt、纵断面测试 csv、
    OCR 缓存文本等一并收进 raw_obs，进而污染观测日期链与「资料齐备」判定。
    """
    try:
        from . import rtki
        recs = rtki.load(path)
    except Exception:  # noqa: BLE001
        return False
    if len(recs) < 5:
        return False
    has_dt = sum(1 for r in recs if r.get("dt"))
    plausible = sum(1 for r in recs
                    if max(abs(r.get("north") or 0), abs(r.get("east") or 0)) > 1000)
    if has_dt:
        return has_dt >= max(1, len(recs) // 10)
    # 没有时间列的导出格式：至少要求坐标量级像测量坐标，而不是里程/剖面数值
    return plausible >= len(recs) * 0.8


def is_report(path):
    low = path.lower()
    base = os.path.basename(path)
    if not low.endswith((".pdf", ".doc", ".docx")):
        return False
    if "成果报告" in base and "检查" not in base:
        return True
    if low.endswith(".pdf"):
        t = pdf_text(path, 1)
        return "成果报告书" in t or ("规划竣工测量" in t and "项目编号" in t)
    # Word：读前若干段落判断
    try:
        from . import docxio
        head = "\n".join(docxio.paragraphs(path)[:40])
        return "成果报告书" in head or ("规划竣工测量" in head and "项目编号" in head)
    except Exception:  # noqa: BLE001
        return False


def is_cert(path):
    """仪器检定/校准证书：文件名关键词 + 内容关键词 + “日期区间”命名特征。"""
    base = os.path.basename(path)
    if re.search(r"检定|校准|鉴定|证书|CALIBRATION", base, re.I):
        return True
    # 常见命名：型号-编号-2026.3.16-2027.3.16.pdf
    if re.search(r"\d{4}[.\-/]\d{1,2}[.\-/]\d{1,2}\s*[-—~至]\s*\d{4}[.\-/]\d{1,2}[.\-/]\d{1,2}", base):
        return True
    if path.lower().endswith(".pdf"):
        t = pdf_text(path, 2)
        if re.search(r"校准证书|检定证书|校准结果|Calibration Certificate", t, re.I):
            return True
    return False


def _nested_project_dirs(project_dir):
    """项目目录内的「子项目」目录（其下有自己的成果报告）——classify 整体跳过。

    场景：沪南二期文件夹被放进嘉唐项目里，若不跳过，沪南的散装 SHP
    会被算进嘉唐的入库数据（点数对不上、点号回填为 0）。
    """
    out = set()
    for dirpath, _dirs, files in os.walk(project_dir):
        if dirpath == project_dir:
            continue
        for f in files:
            if f.startswith("~$") or not f.lower().endswith((".pdf", ".doc", ".docx")):
                continue
            if is_report(os.path.join(dirpath, f)):
                out.add(dirpath)
                break
    return out


def classify(project_dir):
    info = {
        "dir": project_dir, "report": None, "check_records": [], "check_report": [],
        "certs": [], "sketch": [], "maps": [], "survey": [], "raw_obs": [],
        "gnss_control": [],
        "mdb": None, "shp_dir": None, "shp_files": [], "zip_files": [],
        "design": [], "licence": [],
        "photos": 0, "all_pdf": [], "word_reports": [], "extra_xls": [],
    }
    skip = _nested_project_dirs(project_dir)
    for dirpath, dirnames, files in os.walk(project_dir):
        dirnames[:] = [d for d in dirnames
                       if not d.startswith("_") and d.lower() not in _SKIP_DIRS
                       and os.path.join(dirpath, d) not in skip]
        if os.path.basename(dirpath).startswith("_"):
            continue
        for f in files:
            if f.startswith(("~$", "_")):   # 临时文件 / 工具自测产物
                continue
            p = os.path.join(dirpath, f)
            low = f.lower()
            if low.endswith(".pdf"):
                info["all_pdf"].append(p)
                if is_report(p):
                    info["report"] = p
                elif "质量检查记录" in f or "检查记录" in f:
                    info["check_records"].append(p)
                elif "检查报告" in f or "成果检查" in f:
                    info["check_report"].append(p)
                elif is_cert(p):
                    info["certs"].append(p)
                elif "草图" in f:
                    info["sketch"].append(p)
                elif "许可证" in f:
                    info["licence"].append(p)
            elif low.endswith((".xls", ".xlsx")) and not f.startswith("~$"):
                if re.search(r"调查|井|记录表", f):
                    info["survey"].append(p)
            elif low.endswith((".doc", ".docx")) and not f.startswith("~$"):
                if is_report(p):
                    info["report"] = p
                elif "质量检查记录" in f or "检查记录" in f or "最终检查表" in f:
                    info["check_records"].append(p)
                elif "检查报告" in f or "成果检查" in f:
                    info["check_report"].append(p)
                elif "设计书" in f or "技术设计" in f:
                    info["design"].append(p)
                elif "许可证" in f:
                    info["licence"].append(p)
            elif low.endswith(".mdb"):
                info["mdb"] = p
            elif low.endswith(".zip"):
                # 上海 GXGC 交付常把 5 个 SHP 打包在 zip 里；交给 datasource 解压
                info["zip_files"].append(p)
            elif low.endswith(".shp"):
                info["shp_files"].append(p)
                info["shp_dir"] = dirpath
            elif low.endswith(".dwg"):
                info["maps"].append(p)
            elif low.endswith((".txt", ".csv")):
                if "长度对比" in f or "统计" in f:
                    info.setdefault("extra_xls", []).append(p)
                else:
                    # v3.7：GNSS 控制测量数据（H1-1/H1-M/H1-J）单独归类，
                    # 否则会被误当成碎部点原始记录，污染点数与日期链。
                    try:
                        from . import gnsscheck
                        is_ctrl = gnsscheck.looks_like_control(p)
                    except Exception:  # noqa: BLE001
                        is_ctrl = "控制" in f or "GNSS" in f.upper()
                    if is_ctrl:
                        info["gnss_control"].append(p)
                    elif _is_raw_obs(p):
                        info["raw_obs"].append(p)
            elif low.endswith((".jpg", ".jpeg", ".png")):
                info["photos"] += 1
    for p in info["all_pdf"]:
        if "设计书" in os.path.basename(p):
            info["design"].append(p)
    # 原始记录：同名的 .txt 与 .csv 是同一份（不同导出格式），只留一份
    if info["raw_obs"]:
        seen, keep = {}, []
        for x in sorted(info["raw_obs"], key=lambda z: (0 if z.lower().endswith(".txt") else 1)):
            stem = os.path.splitext(os.path.basename(x))[0].strip().lower()
            if stem in seen:
                continue
            seen[stem] = x
            keep.append(x)
        info["raw_obs"] = keep

    # 同名 PDF 与 Word 并存 → 只留 PDF（同一份材料的两种格式，不能算两份）
    for key in ("check_records", "check_report", "certs", "sketch", "licence", "design"):
        lst = info[key]
        if not lst:
            continue
        pdf_stems = {os.path.splitext(os.path.basename(x))[0].lower()
                     for x in lst if x.lower().endswith(".pdf")}
        kept = [x for x in lst
                if x.lower().endswith(".pdf")
                or os.path.splitext(os.path.basename(x))[0].lower() not in pdf_stems]
        info[key] = kept

    # 许可证常放在项目根目录的上层（成果报告/ 之外），向上补扫 2 层
    if not info["licence"]:
        import glob as _glob
        pname = os.path.basename(os.path.abspath(project_dir))
        phase = re.search(r"[一二三四五六七八九十]期", pname)
        up = os.path.dirname(os.path.abspath(project_dir))
        for _ in range(2):
            if not os.path.isdir(up):
                break
            found = []
            try:
                for f in os.listdir(up):
                    if "许可证" in f and f.lower().endswith((".pdf", ".doc", ".docx")):
                        found.append(os.path.join(up, f))
            except OSError:
                pass
            if found:
                if phase:
                    hit = [f for f in found if phase.group(0) in os.path.basename(f)]
                    if hit:
                        found = hit
                info["licence"] = sorted(found)[:1] if len(found) > 1 and not phase else found
                break
            up = os.path.dirname(up)
    return info


def find_projects(root):
    """返回 [(项目目录, 成果报告PDF)]"""
    out = []
    for dirpath, dirnames, files in os.walk(root):
        dirnames[:] = [d for d in dirnames
                       if d != "规范" and not d.startswith("_")
                       and d.lower() not in _SKIP_DIRS]
        rep = None
        cands = [f for f in files
                 if f.lower().endswith((".pdf", ".doc", ".docx")) and not f.startswith("~$")]
        cands.sort(key=lambda f: 0 if f.lower().endswith(".pdf") else 1)
        for f in cands:
            p = os.path.join(dirpath, f)
            if is_report(p):
                rep = p
                break
        if rep:
            out.append((dirpath, rep))
    # 去掉嵌套（父目录项目优先）
    out.sort(key=lambda x: len(x[0]))
    keep = []
    for d, r in out:
        if not any(d.startswith(k[0] + os.sep) for k in keep):
            keep.append((d, r))
    return keep
