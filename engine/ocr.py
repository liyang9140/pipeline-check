# -*- coding: utf-8 -*-
"""扫描件识别（OCR）。

引擎：Windows 内置 Windows.Media.Ocr（WinRT）。
  * 完全离线，不需要下载模型，不联网；
  * 中文识别依赖系统已安装“简体中文”OCR 语言组件（简体中文版 Windows 默认具备）；
  * 通过 pywinrt 绑定调用，本工具随包携带。

能力：
  1. 判断某页是否为扫描件（无文字层但有图像）；
  2. 对扫描页做 OCR，并按“视觉行”重建版面（表格标签与取值能回到同一行）；
  3. 结果带磁盘缓存，同文件同 DPI 只识别一次；
  4. 引擎不可用时全部降级为“登记为扫描件、提示人工录入”，不阻断检查。
"""
import asyncio
import hashlib
import os
import re
import threading

try:
    import pymupdf
except ImportError:  # pragma: no cover
    import fitz as pymupdf

# ── 引擎状态 ────────────────────────────────────────────────────────────
_ENGINE = None
_ENGINE_ERR = None
_INIT_DONE = False
_TLS = threading.local()
LANGS = ("zh-Hans-CN", "zh-Hans", "zh-CN", "en-US")

CACHE_DIR_NAME = "_ocr_cache"


def _loop():
    lp = getattr(_TLS, "loop", None)
    if lp is None or lp.is_closed():
        lp = asyncio.new_event_loop()
        _TLS.loop = lp
    return lp


def _run(coro):
    return _loop().run_until_complete(coro)


def engine():
    """返回 (OcrEngine 或 None, 语言标签 或 错误说明)。"""
    global _ENGINE, _ENGINE_ERR, _INIT_DONE
    if _INIT_DONE:
        return _ENGINE, (_ENGINE_ERR if _ENGINE is None else _ENGINE_LANG[0])
    _INIT_DONE = True
    try:
        from winrt.windows.media.ocr import OcrEngine
        from winrt.windows.globalization import Language
        avail = [l.language_tag for l in OcrEngine.available_recognizer_languages]
        for tag in LANGS:
            if tag in avail:
                e = OcrEngine.try_create_from_language(Language(tag))
                if e is not None:
                    _ENGINE, _ENGINE_ERR = e, None
                    _ENGINE_LANG[0] = tag
                    _ENGINE_LANG[1] = avail
                    return _ENGINE, tag
        _ENGINE_ERR = ("系统未安装中文 OCR 语言组件（可用：%s）" % ("、".join(avail) or "无"))
    except Exception as e:  # noqa: BLE001
        _ENGINE_ERR = "OCR 组件不可用：%s" % e
    return None, _ENGINE_ERR


_ENGINE_LANG = [None, []]


def status():
    e, info = engine()
    return {"available": e is not None, "lang": _ENGINE_LANG[0],
            "installed": _ENGINE_LANG[1], "message": info}


# ── 单页识别 ────────────────────────────────────────────────────────────
async def _recognize_png(png):
    from winrt.windows.graphics.imaging import BitmapDecoder
    from winrt.windows.storage.streams import InMemoryRandomAccessStream, DataWriter

    stream = InMemoryRandomAccessStream()
    writer = DataWriter(stream.get_output_stream_at(0))
    writer.write_bytes(png)
    await writer.store_async()
    await writer.flush_async()
    writer.detach_stream()
    stream.seek(0)
    dec = await BitmapDecoder.create_async(stream)
    bmp = await dec.get_software_bitmap_async()
    eng, _ = engine()
    if eng is None:
        raise RuntimeError(_ENGINE_ERR or "OCR 引擎不可用")
    return await eng.recognize_async(bmp)


def _is_cjk(ch):
    return "\u4e00" <= ch <= "\u9fff" or "\u3000" <= ch <= "\u303f" or "\uff00" <= ch <= "\uffef"


def _join_words(words):
    """按视觉顺序拼接一行文字：中文与中文之间不留空格，其余用一个空格。"""
    out = ""
    for w in words:
        if not w:
            continue
        if out and not (_is_cjk(out[-1]) and _is_cjk(w[0])):
            out += " "
        out += w
    return out


def _layout_lines(result):
    """按包围盒把 word 重排成视觉行，解决表格“先所有标签、后所有取值”的阅读顺序问题。"""
    items = []
    for line in result.lines:
        for w in line.words:
            r = w.bounding_rect
            txt = (w.text or "").strip()
            if not txt:
                continue
            items.append((r.y + r.height / 2.0, r.x, r.height, txt))
    if not items:
        return [line.text for line in result.lines if line.text.strip()]
    hs = sorted(h for _, _, h, _ in items)
    tol = max(6.0, hs[len(hs) // 2] * 0.6)
    items.sort(key=lambda t: (t[0], t[1]))
    rows, cur, cy = [], [], None
    for y, x, h, txt in items:
        if cy is None or abs(y - cy) <= tol:
            cur.append((x, txt))
            cy = y if cy is None else (cy * (len(cur) - 1) + y) / len(cur)
        else:
            rows.append(cur)
            cur, cy = [(x, txt)], y
    if cur:
        rows.append(cur)
    out = []
    for row in rows:
        row.sort(key=lambda t: t[0])
        out.append(_join_words([t[1] for t in row]))
    return out


def _clean(text):
    """轻度清洗：去中文间空格、修正常见误识、压掉纯符号行。"""
    lines = []
    for ln in text.splitlines():
        s = ln.strip()
        if not s:
            continue
        # 中文之间的空格
        s = re.sub(r"(?<=[\u4e00-\u9fff])[ \t]+(?=[\u4e00-\u9fff])", "", s)
        # 全角数字/标点转半角
        s = "".join(chr(ord(c) - 0xFEE0) if "\uff01" <= c <= "\uff5e" else c for c in s)
        # 纯符号行（表格线被识别成 0 / | / - 等）
        if re.fullmatch(r"[\s0O|_\-~·.,:;'\"`]+", s):
            continue
        lines.append(s)
    return "\n".join(lines)


def ocr_png(png, dpi_note=None):
    res = _run(_recognize_png(png))
    return _clean("\n".join(_layout_lines(res)))


def ocr_page(doc, idx, dpi=300):
    pix = doc[idx].get_pixmap(dpi=dpi)
    return ocr_png(pix.tobytes("png"))


# ── 扫描页判定 ──────────────────────────────────────────────────────────
def page_kind(doc, idx, min_chars=40):
    """返回 'text' / 'scan' / 'empty'。"""
    try:
        pg = doc[idx]
        t = pg.get_text().strip()
        imgs = len(pg.get_images(full=True))
    except Exception:  # noqa: BLE001
        return "empty"
    if len(t) >= min_chars:
        return "text"
    return "scan" if imgs else "empty"


def scan_pages(path):
    """列出文件中属于扫描件的页码（0 基）。"""
    try:
        doc = pymupdf.open(path)
    except Exception:  # noqa: BLE001
        return []
    out = [i for i in range(len(doc)) if page_kind(doc, i) == "scan"]
    doc.close()
    return out


# ── 缓存 ────────────────────────────────────────────────────────────────
def app_dir():
    """工具所在目录（打包后为 exe 目录，源码运行时为工程根）。"""
    import sys
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _cache_dir():
    d = os.path.join(app_dir(), CACHE_DIR_NAME)
    try:
        os.makedirs(d, exist_ok=True)
    except Exception:  # noqa: BLE001
        d = os.path.join(os.environ.get("TEMP", "."), CACHE_DIR_NAME)
        os.makedirs(d, exist_ok=True)
    return d


def _key(path, dpi, pages):
    h = hashlib.md5()
    with open(path, "rb") as f:
        while True:
            b = f.read(1 << 20)
            if not b:
                break
            h.update(b)
    h.update(("|%d|%s" % (dpi, pages)).encode())
    return h.hexdigest()


# ── 对外主入口 ──────────────────────────────────────────────────────────
def pdf_text(path, max_pages=None, dpi=300, allow_ocr=True, progress=None,
             only_scan_pages=True):
    """取 PDF 文本；文字层不足的页用 OCR 补齐。

    返回 dict:
      text      全文（文字层 + OCR，按页拼接）
      pages     [{idx, kind, chars, ocr}]
      ocr_pages OCR 过的页
      scan_pages 判定为扫描件的页
      engine    OCR 引擎状态
      cached    是否命中缓存
    """
    info = {"text": "", "pages": [], "ocr_pages": [], "scan_pages": [],
            "engine": status(), "cached": False}
    try:
        doc = pymupdf.open(path)
    except Exception as e:  # noqa: BLE001
        info["error"] = str(e)
        return info
    n = len(doc)
    limit = n if max_pages is None else min(n, max_pages)
    kinds = [page_kind(doc, i) for i in range(n)]
    need = [i for i in range(limit) if kinds[i] == "scan"] if only_scan_pages else list(range(limit))
    info["scan_pages"] = [i for i in range(n) if kinds[i] == "scan"]

    cache_path = None
    cached_map = {}
    if need and allow_ocr and engine()[0] is not None:
        cache_path = os.path.join(_cache_dir(), _key(path, dpi, need) + ".txt")
        if os.path.exists(cache_path):
            try:
                raw = open(cache_path, encoding="utf-8").read()
                for blk in raw.split("\x00\x00"):
                    if not blk.strip():
                        continue
                    head, _, body = blk.partition("\n")
                    cached_map[int(head)] = body
                info["cached"] = True
            except Exception:  # noqa: BLE001
                cached_map = {}

    texts = {}
    for i in range(limit):
        if kinds[i] == "text":
            texts[i] = doc[i].get_text()
        elif i in cached_map:
            texts[i] = cached_map[i]
            info["ocr_pages"].append(i)
        elif allow_ocr and engine()[0] is not None and (not only_scan_pages or kinds[i] == "scan"):
            if progress:
                progress(f"      OCR 第 {i + 1}/{n} 页 …")
            try:
                texts[i] = ocr_page(doc, i, dpi)
                info["ocr_pages"].append(i)
            except Exception as e:  # noqa: BLE001
                texts[i] = ""
                info.setdefault("errors", []).append(f"第{i + 1}页 {e}")
        else:
            texts[i] = doc[i].get_text()

    doc.close()
    info["text"] = "\n".join(texts.get(i, "") for i in range(limit))
    info["pages"] = [{"idx": i, "kind": kinds[i], "chars": len(texts.get(i, "")),
                      "ocr": i in info["ocr_pages"]} for i in range(limit)]

    if cache_path and info["ocr_pages"] and not info["cached"]:
        try:
            with open(cache_path, "w", encoding="utf-8") as f:
                for i in info["ocr_pages"]:
                    f.write("%d\n%s\x00\x00" % (i, texts.get(i, "")))
        except Exception:  # noqa: BLE001
            pass
    return info


def text_any(path, max_pages=4, dpi=300, allow_ocr=True, progress=None):
    """只要文本的便捷封装（供原有 docs 解析复用）。"""
    return pdf_text(path, max_pages=max_pages, dpi=dpi, allow_ocr=allow_ocr,
                    progress=progress)["text"]


# ── 关键字段抽取（扫描件） ──────────────────────────────────────────────
BRANDS = ("徕卡", "Leica", "华测", "中海达", "南方", "司南", "天宝", "Trimble",
          "合众思壮", "华星", "北斗", "Topcon", "拓普康", "索佳")

_CERT_PATTERNS = {
    "cert_no": [r"证书编号[：:]?\s*([0-9A-Za-z\-]{6,24})", r"NO[.．:：]\s*([0-9A-Za-z\-]{6,24})"],
    "inst_no": [r"器具.{0,2}号\s*[：:]?\s*(\d{6,12})", r"仪器.{0,2}号\s*[：:]?\s*(\d{6,12})"],
    "model": [r"型号\s*[/／|]?\s*规格\s*[：:]?\s*([A-Za-z]{1,4}\s?\d{1,4}[A-Za-z]?)"],
    "tool_name": [r"器具名[称你][：:]?\s*([\u4e00-\u9fffA-Za-z（）()][\u4e00-\u9fffA-Za-z0-9（）()\s\-]{1,20})"],
}

_DATE = r"(\d{4})\s*年\s*(\d{1,2})?\s*月\s*(\d{1,2})?\s*日"
_DATES = {
    "issue_date": [r"发布日[期期][：:]?\s*" + _DATE, r"签发日[期期][：:]?\s*" + _DATE],
    "cal_date": [r"校准日[期期][：:]?\s*" + _DATE],
    "issue_date_alt": [r"接收日[期期][：:]?\s*" + _DATE],
    "recheck": [r"(?:建议)?复校日[期期][：:]?\s*" + _DATE, r"有效[期限][至到][：:]?\s*" + _DATE],
}


def _tri(m):
    try:
        y = int(m.group(1))
        mo = int(m.group(2) or 0)
        d = int(m.group(3) or 0)
    except (TypeError, ValueError):
        return None
    if not (1 <= mo <= 12 and 1 <= d <= 31):
        return None
    return (y, mo, d)


def extract_cert_fields(text):
    """从证书文本（含 OCR 结果）抽取关键字段（多份证书时取并集）。"""
    flat = re.sub(r"[ \t]+", " ", text or "")
    out = {}
    for k, pats in _CERT_PATTERNS.items():
        vals = []
        for p in pats:
            for m in re.finditer(p, flat):
                v = m.group(1).strip()
                if k == "cert_no":
                    v = v.replace("O", "0").replace("l", "1")
                if k == "tool_name":
                    v = v.splitlines()[0].strip()
                if v and v not in vals:
                    vals.append(v)
            if vals:
                break
        if vals:
            out[k] = vals if len(vals) > 1 else vals[0]

    for k, pats in _DATES.items():
        for p in pats:
            m = re.search(p, flat)
            if not m:
                continue
            d = _tri(m)
            if d and d[1] and d[2]:
                out[k] = d
                break

    # 制造厂 / 品牌：证书里标签常被识错，直接按品牌表反查更可靠
    brands = [b for b in BRANDS if b in flat]
    if brands:
        out["maker"] = brands[0] if len(brands) == 1 else brands
    m = re.search(r"制造厂[：:]?\s*([\u4e00-\u9fff]{2,10})", flat)
    if m:
        out["maker_label"] = m.group(1)

    # 校准精度指标（GNSS 基线测量误差 / 重复性）
    acc = {}
    m = re.search(r"基线测量误差[^0-9]{0,20}([0-9]+(?:\.[0-9]+)?)", flat)
    if m:
        acc["baseline_mm"] = float(m.group(1))
    m = re.search(r"水平测量重复性[^0-9]{0,20}([0-9]+(?:[.,][0-9]+)?)", flat)
    if m:
        acc["h_repeat_mm"] = float(m.group(1).replace(",", "."))
    m = re.search(r"垂直测量重复性[^0-9]{0,20}([0-9]+(?:[.,][0-9]+)?)", flat)
    if m:
        acc["v_repeat_mm"] = float(m.group(1).replace(",", "."))
    if acc:
        out["accuracy"] = acc
    return out
