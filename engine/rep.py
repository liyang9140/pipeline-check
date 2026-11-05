# -*- coding: utf-8 -*-
"""成果报告 PDF 解析（文字层）。

v1 的解析器有两处硬伤（本版修正）：
1. 成果表点号只认 `[A-Za-z]{1,5}\\d{1,4}`，本批报告点号为纯数字（1/8/14/3224…），
   结果整张成果表解析为 0 行，坐标/标高/取位四类检查被静默跳过。
2. 成果表为“可变列”（井盖点只有附属物标高，无管线标高/埋深），
   固定 8 列解析会错位吞行。
本版按“点号 + 符号 + 数值… + 中文备注”的边界切分，兼容 1/3 个数值。
"""
import re

try:
    import pymupdf
except ImportError:  # pragma: no cover
    import fitz as pymupdf

TYPE_WORDS = ("雨污水管", "雨水管", "污水管", "给水管", "燃气管", "电力管", "通信管", "水管")
MATERIAL_WORDS = ("塑料", "砼", "混凝土", "PE", "HDPE", "钢管", "铸铁", "球墨", "玻璃钢", "钢")
NOTE_WORDS = ("干管", "沟通管", "支管", "主管", "进户管")
NUM = re.compile(r"[+-]?\d+(?:\.\d+)?")
NAME = re.compile(r"\d{1,6}[A-Za-z]?|[A-Za-z]{1,5}\d{1,4}[A-Za-z]?")


def _norm(s):
    return re.sub(r"\s+", " ", s)


def _dec(tok):
    t = tok.lstrip("+-")
    return len(t.split(".")[1]) if "." in t else 0


def _date_pairs(text):
    """返回 [(yyyy, mm, dd|None)]"""
    out = []
    for m in re.finditer(r"(20\d{2})\s*[.年\-/]\s*(\d{1,2})(?:\s*[.月\-/]\s*(\d{1,2}))?", text):
        y, mo = int(m.group(1)), int(m.group(2))
        d = int(m.group(3)) if m.group(3) else None
        if 1 <= mo <= 12:
            out.append((y, mo, d))
    return out


def parse(path):
    """报告解析入口：按扩展名分派 PDF / Word。

    v3.5：同一份报告常并存两套编号 —— 封面「成果编号 SNCL…」与
    技术说明书/汇总表/成果表「项目编号 GXGC…」（后者才是入库工程号）。
    旧版只取第一处，导致把本项目自己的检查记录误判成「套用其他项目表格」。
    这里保留 project_no（封面，用于意见书命名），另收集全部候选供身份核验。
    """
    r = parse_docx(path) if path.lower().endswith((".doc", ".docx")) else parse_pdf(path)
    full = r.get("full") or ""
    cands = {x.replace(" ", "") for x in re.findall(
        r"(?:项目编号|工程编号|成果编号)\s*[:：]?\s*\|?\s*([A-Z]{2,8}\s*\d{6,})", full)}
    if r.get("project_no"):
        cands.add(str(r["project_no"]).replace(" ", ""))
    r["project_no_all"] = sorted(cands)
    return r


def parse_pdf(pdf_path):
    doc = pymupdf.open(pdf_path)
    pages = [pg.get_text() for pg in doc]
    doc.close()
    full = _norm(" ".join(pages))
    r = {
        "path": pdf_path, "pages": len(pages), "full": full,
        "project_no": None, "project_name": None, "client": None, "licence_no": None,
        "licence_no_tokens": [], "coord_sys": None, "grade": None, "target_grade": None,
        "report_date": None, "make_date": None, "check_date": None,
        "total_len": None, "instrument_text": None, "instrument_model": None,
        "summary_rows": [], "factor_rows": [], "result_rows": [], "toc": {},
        "clauses": [], "quality_score": None, "check_org": None, "raw_dates": [],
    }

    # ── 首页/扉页基本信息 ──
    m = re.search(r"项目编号[:：]\s*([A-Z]{2,6}\s*[\d\-]+)", full)
    if m:
        r["project_no"] = m.group(1).replace(" ", "")
    m = re.search(r"项目名称[:：]\s*(.+?)(?:委托单位|项目编号|$)", full)
    if m:
        r["project_name"] = m.group(1).strip()[:80]
    m = re.search(r"委托单位[:：]\s*([\u4e00-\u9fa5（）()]{4,40}?)\s*(?:法定代表人|总工程师|项目负责人|$)", full)
    if m:
        r["client"] = m.group(1).strip()

    # ── 技术说明书字段 ──
    m = re.search(r"工程规划许可证编号\s*([^\s]{8,40})", full)
    if m:
        r["licence_no"] = m.group(1).strip()
    # 要素表/汇总表里出现的所有许可证号写法（用于比对“抄录一致性”）
    r["licence_no_tokens"] = sorted(set(re.findall(r"沪[\u4e00-\u9fa5]{0,4}建?\s*[（(]\s*20\d{2}\s*[)）]\s*[A-Z]{0,3}\d{8,}", full)))

    r["coord_sys"] = _coord_sys(full)

    m = re.search(r"主要作业机具有?[:：]?\s*([^。]{0,120})", full) or \
        re.search(r"仪器设备[^\n]{0,20}[:：]\s*([^。]{0,120})", full)
    if m:
        r["instrument_text"] = m.group(1).strip()
    for brand in ("徕卡", "华测", "中海达", "南方", "司南", "天宝", "Trimble", "拓普康", "索佳"):
        if brand in full:
            mm = re.search(brand + r"\s*([A-Za-z]{1,3}\d{1,3})", full)
            if mm:
                r["instrument_model"] = f"{brand}{mm.group(1)}"
                break

    m = re.search(r"质量评定为\s*([优良合格]+)", full)
    if m:
        r["grade"] = m.group(1)
    m = re.search(r"(?:þ|√|■|☑|√)\s*([优良])", full)
    if m:
        r["target_grade"] = m.group(1)

    m = re.search(r"管线长度\s*(\d+(?:\.\d+)?)\s*米", full)
    if m:
        r["total_len"] = float(m.group(1))

    # 日期：分别抓“日期：yy.mm.dd / yyyy.mm.dd”出现的位置语义
    r["raw_dates"] = ["%04d.%02d%s" % (y, mo, "" if d is None else ".%02d" % d)
                      for y, mo, d in _date_pairs(full)]
    m = re.search(r"日\s*期[:：]\s*_?\s*(20\d{2})[.\-/](\d{1,2})[.\-/](\d{1,2})", full)
    if m:
        r["make_date"] = (int(m.group(1)), int(m.group(2)), int(m.group(3)))
    m = re.search(r"最终检查者[:：]?\s*\S{0,6}?\s*日期[:：]\s*(20\d{2})[.\-/](\d{1,2})[.\-/](\d{1,2})", full)
    if m:
        r["check_date"] = (int(m.group(1)), int(m.group(2)), int(m.group(3)))
    # 封面年月：页码 1-2 内 “20xx年xx月”
    cover = _norm(" ".join(pages[:2]))
    m = re.search(r"(20\d{2})\s*年\s*(\d{1,2})\s*月", cover)
    if m:
        r["report_date"] = (int(m.group(1)), int(m.group(2)))

    # 引用标准
    r["clauses"] = sorted(set(re.findall(r"(?:GB|CJJ|DG|JSB|CH|ZDS|GB/T|CJJ/T)\s?[/T]*\s?\d[\d\.\-—]*\s*《[^》]{2,40}》", full)))

    # 成果资料目录
    for m in re.finditer(r"共\s*(\d+)\s*页", full[:4000]):
        pass
    toc = re.search(r"工程测量测绘成果表[·\s\.]*共\s*(\d+)\s*页", full)
    if toc:
        r["toc"]["result_pages"] = int(toc.group(1))
    toc = re.search(r"管线规划竣工测量成果图[·\s\.]*共\s*(\d+)\s*页", full)
    if toc:
        r["toc"]["map_pages"] = int(toc.group(1))

    # ── 三张表 ──
    for text in pages:
        toks = [x.strip() for x in text.splitlines() if x.strip()]
        if len(toks) < 3:
            continue
        head = _norm(" ".join(toks[:3]))
        if "成果汇总表" in head:
            r["summary_rows"] = _parse_summary(toks)
        elif "要素成果表" in head:
            r["factor_rows"] = _parse_factor(toks)
        elif "测绘成果表" in head:
            r["result_rows"] += _parse_result(toks)
    return r


# ───────── 汇总表 ─────────
def _parse_summary(toks):
    rows, i, n = [], 0, len(toks)
    while i < n:
        t = toks[i]
        if t in TYPE_WORDS:
            j, seg = i + 1, []
            while j < n and toks[j] not in TYPE_WORDS and not toks[j].startswith(("备注", "抄录")):
                seg.append(toks[j]); j += 1
            dia = length = material = note = None
            for s in seg:
                if s in MATERIAL_WORDS and material is None:
                    material = s
                elif s in NOTE_WORDS and note is None:
                    note = s
                elif re.fullmatch(r"\d+(?:\.\d+)?(?:\s*-\s*\d+(?:\.\d+)?)?", s):
                    if dia is None:
                        dia = s
                    elif length is None:
                        length = float(s)
            if dia and length is not None:
                lo = float(dia.split("-")[0]); hi = float(dia.split("-")[-1])
                rows.append({"type": t, "dia_text": dia, "dia_lo": lo, "dia_hi": hi,
                             "diameter": lo, "length": length, "material": material,
                             "note": note or "", "raw": " ".join([t] + seg)})
            i = j
        else:
            i += 1
    return rows


# ───────── 要素表 ─────────
def _parse_factor(toks):
    rows, i, n = [], 0, len(toks)
    while i < n:
        if "管长" in toks[i] and i + 3 < n:
            try:
                a, b, c = float(toks[i + 1]), float(toks[i + 2]), float(toks[i + 3])
            except ValueError:
                i += 1; continue
            row = {"approved": a, "measured": b, "diff": c, "dia_appr": None, "dia_meas": None,
                   "dia_diff": None}
            # 其后 4 个 token 通常是 “口径（毫米） 审批 实测 差值”
            k = i + 4
            if k + 3 < n and "口径" in toks[k]:
                row["dia_appr"] = toks[k + 1]
                row["dia_meas"] = toks[k + 2]
                row["dia_diff"] = toks[k + 3]
            rows.append(row)
            i += 8
        else:
            i += 1
    return rows


# ───────── 成果表（可变列） ─────────
def _parse_result(toks):
    rows, i, n = [], 0, len(toks)
    while i < n:
        t = toks[i]
        if NAME.fullmatch(t) and i + 3 < n and toks[i + 1] in "+-":
            try:
                east = float(toks[i + 2])
            except ValueError:
                i += 1; continue
            sign2 = toks[i + 3]
            try:
                north = float(toks[i + 4])
            except (ValueError, IndexError):
                i += 1; continue
            if sign2 not in "+-":
                i += 1; continue
            if sign2 == "-":
                north = -abs(north)
            j, nums, remark = i + 5, [], ""
            while j < n:
                s = toks[j]
                if NUM.fullmatch(s):
                    nums.append(s); j += 1
                elif re.fullmatch(r"[\u4e00-\u9fa5]{2,8}", s) and s != "工程测量测绘成果表":
                    remark = s; j += 1; break
                else:
                    break
            row = {"name": t, "east": east, "north": north, "remark": remark,
                   "east_d": _dec(toks[i + 2]), "north_tok": toks[i + 4], "north_d": _dec(toks[i + 4]),
                   "pipe_h": None, "depth": None, "app_h": None,
                   "pipe_h_d": None, "depth_d": None, "app_h_d": None,
                   "ncol": len(nums)}
            if len(nums) >= 3:
                row.update(pipe_h=float(nums[-3]), depth=float(nums[-2]), app_h=float(nums[-1]),
                           pipe_h_d=_dec(nums[-3]), depth_d=_dec(nums[-2]), app_h_d=_dec(nums[-1]))
            elif len(nums) == 2:
                row.update(depth=float(nums[-2]), app_h=float(nums[-1]),
                           depth_d=_dec(nums[-2]), app_h_d=_dec(nums[-1]))
            elif len(nums) == 1:
                row.update(app_h=float(nums[-1]), app_h_d=_dec(nums[-1]))
            row["_sign_dup"] = (sign2 == "-" and toks[i + 4].startswith("-"))
            rows.append(row)
            i = j
        else:
            i += 1
    return rows


# ══════════════════════════════════════════════════════════════
# Word 版报告（.doc / .docx）
#   版式与 PDF 不同：内容在表格里，靠单元格定位比正则更稳。
# ══════════════════════════════════════════════════════════════
def _clean(s):
    return re.sub(r"[\s\u3000]+", " ", (s or "")).strip()


def _coord_sys(full):
    """提取坐标/高程系统。

    注意：报告里有一行表头写的是“采用坐标系统、仪器设备、软件：”，
    直接匹配“采用...坐标系统”会把表头当成取值，必须用负向断言排除。
    """
    cs = None
    m = re.search(r"采用(?!坐标系统)((?:上海|北京|西安|CGCS2000)?[^\s，。、|]{0,10}坐标系统)", full)
    if m:
        cs = m.group(1).strip()
    if not cs:
        m = re.search(r"(上海平面坐标系统|[\u4e00-\u9fa5]{2,6}平面坐标系统|2000国家大地坐标系)", full)
        if m:
            cs = m.group(1)
    mh = re.search(r"(吴淞|黄海|1985国家|珠江|大沽)高程(?:系统|基准)", full)
    if cs:
        return cs + ("（%s高程）" % mh.group(1) if mh else "")
    return None


def _num(s):
    m = re.search(r"[+-]?\d+(?:\.\d+)?", (s or "").replace(" ", ""))
    return float(m.group(0)) if m else None


def parse_docx(path):
    from . import docxio
    tabs = docxio.tables(path)
    paras = docxio.paragraphs(path)

    # 表格行 → 文本，便于整段正则；同时收集 标签:值 对
    kv, lines = {}, list(paras)
    for t in tabs:
        for row in t:
            cells = [_clean(c) for c in row]
            ne = [c for c in cells if c]
            if len(ne) == 2 and len(ne[0]) <= 24 and not re.fullmatch(r"[\d.\-+]+", ne[1]):
                kv.setdefault(ne[0].rstrip("：:"), ne[1])
            lines.append("|" + "|".join(cells) + "|")
    full = _norm(" ".join(lines))

    r = {
        "path": path, "pages": 0, "full": full, "source": "word",
        "project_no": None, "project_name": None, "client": None, "licence_no": None,
        "licence_no_tokens": [], "coord_sys": None, "grade": None, "target_grade": None,
        "report_date": None, "make_date": None, "check_date": None,
        "total_len": None, "instrument_text": None, "instrument_model": None,
        "summary_rows": [], "factor_rows": [], "result_rows": [], "toc": {},
        "clauses": [], "quality_score": None, "check_org": None, "raw_dates": [],
    }

    # ── 基本信息（优先取表格键值） ──
    r["project_no"] = kv.get("项目编号") or None
    if not r["project_no"]:
        m = re.search(r"项目编号[:：]\s*([A-Z]{2,6}\s*[\d\-]+)", full)
        if m:
            r["project_no"] = m.group(1).replace(" ", "")
    r["project_name"] = kv.get("工程项目名称") or kv.get("项目名称")
    r["client"] = kv.get("委托单位") or kv.get("建设单位")
    r["licence_no"] = kv.get("工程规划许可证编号")
    r["licence_no_tokens"] = sorted(set(
        re.findall(r"沪[\u4e00-\u9fa5]{0,4}建?\s*[（(]\s*20\d{2}\s*[)）]\s*[A-Z]{0,3}\d{8,}", full)))

    if not r["project_name"]:
        m = re.search(r"项目名称[:：]?\s*\|?\s*([^|]{4,60}?)\s*(?:\||项目编号|委托单位)", full)
        if m:
            r["project_name"] = m.group(1).strip()

    r["coord_sys"] = _coord_sys(full)

    m = re.search(r"(?:主要)?作业(?:工具|机具)[^：:]{0,6}[:：]\s*([^。|]{0,140})", full)
    if m:
        r["instrument_text"] = m.group(1).strip()
    for brand in ("徕卡", "华测", "中海达", "南方", "司南", "天宝", "Trimble", "拓普康", "索佳"):
        if brand in full:
            mm = re.search(brand + r"\s*([A-Za-z]{1,3}\d{1,3})", full)
            if mm:
                r["instrument_model"] = f"{brand}{mm.group(1)}"
                break

    m = re.search(r"质量评定为\s*([优良合格]+)", full) or \
        re.search(r"成果质量评定为\s*([优良合格]+)", full)
    if m:
        r["grade"] = m.group(1)
    m = re.search(r"创优目标[^；。|]{0,40}?(?:■|þ|√|☑)\s*([优良])", full)
    if m:
        r["target_grade"] = m.group(1)

    m = re.search(r"管线长度\s*(\d+(?:\.\d+)?)\s*米", full)
    if m:
        r["total_len"] = float(m.group(1))

    r["raw_dates"] = ["%04d.%02d%s" % (y, mo, "" if d is None else ".%02d" % d)
                      for y, mo, d in _date_pairs(full)]
    m = re.search(r"最终检查者[:：]?\s*\S{0,8}?\s*日期[:：]\s*(20\d{2})[.\-/](\d{1,2})[.\-/](\d{1,2})", full)
    if m:
        r["check_date"] = (int(m.group(1)), int(m.group(2)), int(m.group(3)))
    m = re.search(r"日\s*期[:：]\s*_?\s*(20\d{2})[.\-/](\d{1,2})[.\-/](\d{1,2})", full)
    if m:
        r["make_date"] = (int(m.group(1)), int(m.group(2)), int(m.group(3)))
    m = re.search(r"(20\d{2})\s*年\s*(\d{1,2})\s*月", full[:3000])
    if m:
        r["report_date"] = (int(m.group(1)), int(m.group(2)))

    r["clauses"] = sorted(set(re.findall(
        r"(?:GB|CJJ|DG|JSB|CH|ZDS|GB/T|CJJ/T)\s?[/T]*\s?\d[\d\.\-—]*\s*《[^》]{2,40}》", full)))

    toc = re.search(r"工程测量测绘成果表[·\s\.]*共\s*(\d+)\s*页", full)
    if toc:
        r["toc"]["result_pages"] = int(toc.group(1))
    toc = re.search(r"成果图[·\s\.]*共\s*(\d+)\s*页", full)
    if toc:
        r["toc"]["map_pages"] = int(toc.group(1))

    # ── 三张表（按表头识别，不依赖页码） ──
    for t in tabs:
        head = " ".join(_clean(c) for row in t[:8] for c in row)
        if "管线种类" in head:
            r["summary_rows"] = _parse_summary_table(t)
        elif "审批数据" in head or "规划要素" in head:
            r["factor_rows"] = _parse_factor_table(t)
        elif "点号" in head and ("坐" in head or "坐标" in head):
            r["result_rows"] += _parse_result_table(t)
    return r


def _parse_summary_table(t):
    rows = []
    for row in t:
        c = [_clean(x) for x in row]
        if len(c) < 6:
            continue
        typ = c[0]
        if not any(w in typ for w in TYPE_WORDS):
            continue
        dia_text = c[2]
        length = _num(c[5])
        if not dia_text or length is None:
            continue
        lo = _num(dia_text)
        hi = _num(dia_text.split("-")[-1]) if "-" in dia_text else lo
        rows.append({"type": typ, "dia_text": dia_text, "dia_lo": lo, "dia_hi": hi,
                     "diameter": lo, "length": length, "material": c[1] or None,
                     "note": c[6] if len(c) > 6 and c[6] else "",
                     "raw": " ".join(x for x in c if x)})
    return rows


def _parse_factor_table(t):
    rows, cur = [], None
    for row in t:
        c = [_clean(x) for x in row]
        if len(c) < 5:
            continue
        if any(w in c[0] for w in TYPE_WORDS):
            cur = {"name": c[0], "approved": None, "measured": None, "diff": None,
                   "dia_appr": None, "dia_meas": None, "dia_diff": None}
            rows.append(cur)
        target = cur if cur is not None else (rows[-1] if rows else None)
        if target is None:
            continue
        label = " ".join(c[:2])
        a, b, d = _num(c[2]), _num(c[3]), _num(c[4])
        if "管长" in label:
            target.update(approved=a, measured=b, diff=d)
        elif "口径" in label:
            target.update(dia_appr=c[2], dia_meas=c[3], dia_diff=c[4])
    return rows


def _parse_result_table(t):
    rows = []
    for row in t:
        c = [_clean(x) for x in row]
        if len(c) < 6:
            continue
        name = c[0]
        if not NAME.fullmatch(name or ""):
            continue
        # 结构：[点号, 符号, 横坐标, 符号, 纵坐标, 管线标高, 埋深, 附属物标高, 备注]
        if len(c) >= 9 and c[1] in "+-" and c[3] in "+-":
            s1, e_tok, s2, n_tok = c[1], c[2], c[3], c[4]
            tail = c[5:9]
            remark_i = 8
        else:
            nums = [x for x in c[1:] if NUM.fullmatch(x.replace(" ", ""))]
            if len(nums) < 3:
                continue
            e_tok, n_tok = nums[0], nums[1]
            s1 = "-" if e_tok.startswith("-") else "+"
            s2 = "-" if n_tok.startswith("-") else "+"
            tail = nums[2:]
            remark_i = None
        east, north = _num(e_tok), _num(n_tok)
        if east is None or north is None:
            continue
        if s1 == "-":
            east = -abs(east)
        if s2 == "-":
            north = -abs(north)
        remark = ""
        if remark_i is not None and len(c) > remark_i:
            remark = c[remark_i]
        elif not remark_i:
            for x in c[len(tail) + 1:]:
                if x and not NUM.fullmatch(x.replace(" ", "")):
                    remark = x
                    break
        row = {"name": name, "east": east, "north": north, "remark": remark,
               "east_d": _dec(e_tok.lstrip("+-")), "north_tok": n_tok,
               "north_d": _dec(n_tok.lstrip("+-")),
               "pipe_h": None, "depth": None, "app_h": None,
               "pipe_h_d": None, "depth_d": None, "app_h_d": None,
               "ncol": len(tail), "_sign_dup": False}
        if len(tail) >= 3:
            row.update(pipe_h=_num(tail[0]), depth=_num(tail[1]), app_h=_num(tail[2]),
                       pipe_h_d=_dec(tail[0]), depth_d=_dec(tail[1]), app_h_d=_dec(tail[2]))
        elif len(tail) == 2:
            row.update(depth=_num(tail[0]), app_h=_num(tail[1]),
                       depth_d=_dec(tail[0]), app_h_d=_dec(tail[1]))
        elif len(tail) == 1:
            row.update(app_h=_num(tail[0]), app_h_d=_dec(tail[0]))
        rows.append(row)
    return rows
