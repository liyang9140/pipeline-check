# -*- coding: utf-8 -*-
"""过程/最终检查记录、质量检查报告、规划许可证 的解析。"""
import re

try:
    import pymupdf
except ImportError:  # pragma: no cover
    import fitz as pymupdf

from . import ocr as ocrmod


def _text(path, ocr_max=0, dpi=300):
    """取文本。ocr_max>0 时对前 ocr_max 页中的扫描页做 OCR 补齐。

    返回 (文本, 是否含 OCR, 扫描页列表)。
    """
    if ocr_max:
        r = ocrmod.pdf_text(path, max_pages=ocr_max, dpi=dpi, allow_ocr=True)
        return r["text"], bool(r["ocr_pages"]), r["scan_pages"]
    doc = pymupdf.open(path)
    t = "\n".join(pg.get_text() for pg in doc)
    doc.close()
    return t, False, []


def _norm(s):
    return re.sub(r"[ \t]+", " ", s)


GRADE_BY_SCORE = [(90, "优"), (80, "良"), (60, "合格")]


def grade_of(score):
    for s, g in GRADE_BY_SCORE:
        if score >= s:
            return g
    return "不合格"


def parse_check_record(path, ocr_max=3):
    raw, used_ocr, scanp = _text(path, ocr_max=ocr_max)
    t = _norm(raw)
    flat = re.sub(r"\s+", " ", t)
    out = {"path": path, "ocr": used_ocr, "scan_pages": scanp,
           "project_no": None, "project_name": None, "scores": [],
           "grades": [], "items": [], "signed_date": None, "situation": None, "pages": 0}

    m = re.search(r"项目编号\s*([A-Z]{2,6}[\d\-（）()管线]+)", flat)
    if m:
        out["project_no"] = m.group(1).strip()
    m = re.search(r"项目名称\s*(.{4,60}?)(?:项目组|项目负责人|$)", flat)
    if m:
        out["project_name"] = m.group(1).strip()
    m = re.search(r"需说\s*明\s*的\s*情况\s*(.{20,400}?)(?:以上内容由|过程检查情况摘录)", flat)
    if m:
        out["situation"] = m.group(1).strip()
    for m in re.finditer(r"质量分\s*[=＝]\s*(\d+(?:\.\d+)?)\s*分", flat):
        out["scores"].append(float(m.group(1)))
    for m in re.finditer(r"评定为[:：]?\s*([优良合格]+)\s*级", flat):
        out["grades"].append(m.group(1))
    # 差错条目：编号 + 中文描述 + 可选扣分
    for m in re.finditer(r"(?<![\d.])(\d{1,2})\s+([\u4e00-\u9fa5][^0-9]{4,40}?)\s*(\d+\s*[*×]\s*\d+|)(?=\s*\d{1,2}\s+[\u4e00-\u9fa5]|\s*质量分)", flat):
        out["items"].append({"no": m.group(1), "text": m.group(2).strip(), "penalty": m.group(3)})
    # 签署：检查者 / 日期 后是否为空
    m = re.search(r"检查者\s*及?日期\s*([^\s]{0,20})", flat)
    if m:
        out["signed_date"] = m.group(1)
    # 分段：一个文件里可能同时有“过程检查记录”和“最终检查表”，
    # 两段各自填写项目编号/名称，套用其他项目的记录常常只改了其中一段。
    forms = []
    marks = [(m.group(0), m.start()) for m in re.finditer(r"过程检查记录|最终检查表", flat)]
    for i, (kind, pos) in enumerate(marks):
        end = marks[i + 1][1] if i + 1 < len(marks) else len(flat)
        seg = flat[pos:end]
        d = {"kind": "process" if "过程" in kind else "final",
             "project_no": None, "project_name": None, "score": None, "grade": None}
        m = re.search(r"项目编号\s*([A-Z]{2,6}[\d\-]+)", seg)
        if m:
            d["project_no"] = m.group(1).strip()
        m = re.search(r"项目名称\s*(.{4,60}?)(?:项目组|项目负责人|检查者|$)", seg)
        if m:
            d["project_name"] = m.group(1).strip()
        m = re.search(r"质量分\s*[=＝]\s*(\d+(?:\.\d+)?)\s*分", seg)
        if m:
            d["score"] = float(m.group(1))
        m = re.search(r"评定为[:：]?\s*([优良合格]+)\s*级", seg)
        if m:
            d["grade"] = m.group(1)
        forms.append(d)
    out["forms"] = forms
    out["has_process"] = "过程检查记录" in flat
    out["has_final"] = "最终检查表" in flat
    out["pages"] = int(out["has_process"]) + int(out["has_final"])
    out["_flat"] = flat
    return out


def parse_check_report(path, ocr_max=2):
    """《成果检查报告》——通常由跟测数据处理软件导出。"""
    raw, used_ocr, scanp = _text(path, ocr_max=ocr_max)
    flat = re.sub(r"\s+", " ", raw)
    return {
        "path": path, "chars": len(flat.strip()), "ocr": used_ocr, "scan_pages": scanp,
        "project_no_filled": bool(re.search(r"项目编号\s*[A-Z]{2,6}\d", flat)),
        "has_items": bool(re.search(r"检查项|问题清单|不符合", flat)),
        "text": flat[:400],
    }


def parse_licence(path, ocr_max=2):
    raw, used_ocr, scanp = _text(path, ocr_max=ocr_max)
    flat = re.sub(r"\s+", " ", raw)
    out = {"path": path, "ocr": used_ocr, "scan_pages": scanp,
           "no": None, "date": None, "name": None, "pipes": [], "total": None}
    m = re.search(r"(沪[\u4e00-\u9fa5]{0,4}建\s*[（(]\s*20\d{2}\s*[)）]\s*[A-Z]{0,3}\d{8,})", flat)
    if m:
        out["no"] = re.sub(r"\s+", "", m.group(1))
    m = re.search(r"(20\d{2})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日", flat)
    if m:
        out["date"] = (int(m.group(1)), int(m.group(2)), int(m.group(3)))
    m = re.search(r"建设项目名称\s*(.{2,40}?)\s*建设位置", flat)
    if m:
        out["name"] = m.group(1).strip()
    if not out["name"]:
        # 部分证书为“标签列在前、取值列在后”的版面，标签后紧跟的是下一个标签
        m = re.search(r"([\u4e00-\u9fff（）()A-Za-z0-9]{4,40}?(?:工程|项目)[\u4e00-\u9fff]{0,6}(?:[-－][一二三四五六七八九十]期)?)", flat)
        if m:
            out["name"] = m.group(1).strip()
    # “DN1200污水管，长度1336米；DN800污水管，长度2130.9米…”
    for m in re.finditer(r"(?:DN|dn|D|d|Φ|φ|Ø)\s*(\d+)\s*(?:-\s*(?:DN|dn|D|d)\s*(\d+))?"
                         r"\s*[\u4e00-\u9fa5]{0,6}管?\s*[，,、;；]?\s*长\s*度\s*(\d+(?:\.\d+)?)\s*米", flat):
        lo = float(m.group(1)); hi = float(m.group(2) or lo)
        out["pipes"].append({"dia_lo": lo, "dia_hi": hi, "length": float(m.group(3))})
    if out["pipes"]:
        out["total"] = round(sum(p["length"] for p in out["pipes"]), 1)
    # 名称兜底：部分证书是“标签列在前、取值列在后”的版面，按标签取会截断，
    # 改为在全文里找最长的“…工程”片段。
    cands = [c for c in re.findall(r"[\u4e00-\u9fa5（）()A-Za-z0-9\-]{5,40}工程", flat)
             if not any(k in c for k in ("建设", "位置", "规模"))
             and not c.startswith(("关于", "核发", "本"))]
    if cands:
        # 优先带括号（路名/期次）且长度合适的写法
        cands.sort(key=lambda c: (0 if "（" in c or "(" in c else 1, -len(c)))
        best = cands[0]
        if not out["name"] or len(best) >= len(out["name"]) or "工程" not in out["name"]:
            out["name"] = best
    return out
