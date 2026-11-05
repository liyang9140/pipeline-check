# -*- coding: utf-8 -*-
"""Word（.docx / .doc）读取。

- .docx：纯标准库（zipfile + XML），保留段落与表格的行列结构，不依赖 python-docx。
- .doc ：调用本机 Word（COM，经 PowerShell）转成 .docx 后读取，结果按源文件指纹缓存。
         本机无 Word 时退回 OLE 二进制粗提取（只做兜底，不保证表格结构）。

对外接口：
    text(path)                  -> str          段落与表格混排的纯文本（行分隔）
    paragraphs(path)            -> list[str]
    tables(path)                -> list[list[list[str]]]   每个表 → 行 → 单元格
    to_text_with_tables(path)   -> str          表格用 | 连接，便于正则
    available()                 -> dict         环境自检
"""
import os
import re
import sys
import json
import html
import shutil
import hashlib
import zipfile
import subprocess

CACHE_NAME = "_docx_cache"
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


# ─────────────────────────── 缓存目录 ───────────────────────────
def _base_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _cache_dir():
    d = os.path.join(_base_dir(), CACHE_NAME)
    try:
        os.makedirs(d, exist_ok=True)
    except Exception:  # noqa: BLE001
        d = os.path.join(os.environ.get("TEMP", "."), CACHE_NAME)
        os.makedirs(d, exist_ok=True)
    return d


def _fingerprint(path):
    st = os.stat(path)
    return hashlib.md5(("%s|%d|%d" % (os.path.abspath(path), st.st_size,
                                      int(st.st_mtime))).encode("utf-8")).hexdigest()


# ─────────────────────────── .doc → .docx ───────────────────────────
_PS_CONVERT = r"""
$ErrorActionPreference = "Stop"
$src = "{src}"
$dst = "{dst}"
$word = New-Object -ComObject Word.Application
$word.Visible = $false
$word.DisplayAlerts = 0
try {{
  $doc = $word.Documents.Open($src, $false, $true)
  $doc.SaveAs2($dst, 12)
  $doc.Close(0)
}} finally {{
  $word.Quit()
  [System.Runtime.InteropServices.Marshal]::ReleaseComObject($word) | Out-Null
}}
Write-Output "OK"
"""


def _fail_marker(path):
    return os.path.join(_cache_dir(), _fingerprint(path) + ".fail")


def _soffice():
    """LibreOffice 可执行文件（本机未装 Word 时的兜底转换器）。"""
    p = shutil.which("soffice") or shutil.which("soffice.exe")
    if p:
        return p
    for c in (r"C:\Program Files\LibreOffice\program\soffice.exe",
              r"C:\Program Files (x86)\LibreOffice\program\soffice.exe"):
        if os.path.exists(c):
            return c
    return None


def doc_to_docx(path):
    """把 .doc 转成 .docx，返回 docx 路径；失败返回 None。

    转换器优先级：Word COM（PowerShell）→ LibreOffice。
    失败会写一个 .fail 标记，同文件后续不再重复尝试（避免每轮都等超时）。
    """
    key = _fingerprint(path)
    dst = os.path.join(_cache_dir(), key + ".docx")
    if os.path.exists(dst) and os.path.getsize(dst) > 1024:
        return dst
    if os.path.exists(_fail_marker(path)):
        return None
    ok = _convert_by_word(path, dst)
    if not ok:
        ok = _convert_by_soffice(path, dst)
    if ok and os.path.exists(dst) and os.path.getsize(dst) > 1024:
        return dst
    try:
        open(_fail_marker(path), "w", encoding="utf-8").write("failed")
    except OSError:
        pass
    return None


def _convert_by_word(path, dst):
    ps = shutil.which("powershell") or shutil.which("pwsh")
    if not ps:
        return False
    # Word COM 打不开正斜杠路径，统一换成反斜杠
    src_bs = os.path.abspath(path).replace("/", "\\")
    dst_bs = os.path.abspath(dst).replace("/", "\\")
    script = _PS_CONVERT.format(src=src_bs.replace('"', '`"'), dst=dst_bs.replace('"', '`"'))
    try:
        r = subprocess.run([ps, "-NoProfile", "-NonInteractive", "-Command", script],
                           capture_output=True, timeout=90,
                           creationflags=0x08000000)   # CREATE_NO_WINDOW
        # PowerShell 输出按系统 ANSI 码页（中文系统 = GBK）解码，不指定编码
        # 会按 UTF-8 读 GBK 字节导致读取线程 UnicodeDecodeError
        if os.path.exists(dst) and os.path.getsize(dst) > 1024:
            return True
        err = (r.stderr or r.stdout or b"").decode("mbcs", "replace")[-300:]
        sys.stderr.write("[docx] Word 转换失败：%s\n" % err)
    except Exception as e:  # noqa: BLE001
        sys.stderr.write("[docx] Word 转换异常：%s\n" % e)
    return False


def _convert_by_soffice(path, dst):
    exe = _soffice()
    if not exe:
        return False
    outdir = os.path.dirname(dst)
    try:
        subprocess.run([exe, "--headless", "--norestore", "--convert-to", "docx",
                        "--outdir", outdir, path],
                       capture_output=True, text=True, timeout=120,
                       creationflags=0x08000000)
    except Exception as e:  # noqa: BLE001
        sys.stderr.write("[docx] LibreOffice 转换异常：%s\n" % e)
        return False
    # soffice 以原文件名输出，改名为缓存名
    cand = os.path.join(outdir, os.path.splitext(os.path.basename(path))[0] + ".docx")
    try:
        if os.path.exists(cand) and os.path.getsize(cand) > 1024:
            if os.path.abspath(cand) != os.path.abspath(dst):
                shutil.move(cand, dst)
            return True
    except OSError:
        pass
    return False


# ─────────────────────────── OLE 兜底 ───────────────────────────
def _doc_fallback_text(path):
    """无 Word 时的兜底：从 OLE 流里捞可见文本（顺序不可靠，仅作应急）。"""
    try:
        raw = open(path, "rb").read()
    except OSError:
        return ""
    # Word 97-2003 正文字符多为 UTF-16LE，直接按 UTF-16 解码后取常见字符
    chunks = []
    for m in re.finditer(rb"(?:[\x20-\x7e\x00-\xff]{2}[^\x00]\x00){4,}", raw):
        try:
            t = m.group(0).decode("utf-16-le", "ignore")
        except Exception:  # noqa: BLE001
            continue
        t = re.sub(r"[\x00-\x08\x0b-\x1f]", "", t).strip()
        if t and re.search(r"[\u4e00-\u9fa5]{2,}", t):
            chunks.append(t)
    return "\n".join(chunks)


# ─────────────────────────── .docx 解析 ───────────────────────────
def _resolve(path):
    if path.lower().endswith(".doc"):
        d = doc_to_docx(path)
        return d, True
    return path, False


def _xml_of(path):
    with zipfile.ZipFile(path) as z:
        return z.read("word/document.xml").decode("utf-8", "ignore")


def _cell_text(xml):
    """单元格内的段落 → 文本，段间用空格连接。"""
    parts = []
    for p in re.findall(r"<w:p[ >].*?</w:p>", xml, re.S):
        t = "".join(re.findall(r"<w:t[^>]*>([^<]*)</w:t>", p))
        if t:
            parts.append(html.unescape(t))
    return " ".join(x.strip() for x in parts if x.strip()).strip()


def _parse(path):
    """返回 (blocks)；block = ("p", text) 或 ("t", rows)。"""
    xml = _xml_of(path)
    body = re.search(r"<w:body>(.*)</w:body>", xml, re.S)
    xml = body.group(1) if body else xml
    blocks = []
    # 按顶层顺序扫描段落与表格
    pos = 0
    for m in re.finditer(r"<w:tbl>.*?</w:tbl>|<w:p[ >].*?</w:p>|<w:p/>", xml, re.S):
        if m.start() < pos:
            continue
        pos = m.end()
        seg = m.group(0)
        if seg.startswith("<w:tbl>"):
            rows = []
            for tr in re.findall(r"<w:tr[ >].*?</w:tr>", seg, re.S):
                cells = [_cell_text(tc) for tc in re.findall(r"<w:tc>.*?</w:tc>", tr, re.S)]
                rows.append(cells)
            if rows:
                blocks.append(("t", rows))
        else:
            t = "".join(re.findall(r"<w:t[^>]*>([^<]*)</w:t>", seg))
            t = html.unescape(t).strip()
            if t:
                blocks.append(("p", t))
    return blocks


def _read_blocks(path):
    docx_path, converted = _resolve(path)
    if docx_path is None:
        return [("p", line) for line in _doc_fallback_text(path).splitlines()], False
    try:
        return _parse(docx_path), converted
    except Exception:  # noqa: BLE001
        return [("p", line) for line in _doc_fallback_text(path).splitlines()], False


# ─────────────────────────── 对外接口 ───────────────────────────
def paragraphs(path):
    return [t for k, t in _read_blocks(path)[0] if k == "p"]


def tables(path):
    return [v for k, v in _read_blocks(path)[0] if k == "t"]


def text(path):
    out = []
    for k, v in _read_blocks(path)[0]:
        if k == "p":
            out.append(v)
        else:
            for row in v:
                out.append(" ".join(c for c in row if c))
    return "\n".join(out)


def to_text_with_tables(path):
    """表格每行用 | 连接，便于按正则取字段。"""
    out = []
    for k, v in _read_blocks(path)[0]:
        if k == "p":
            out.append(v)
        else:
            for row in v:
                out.append("|" + "|".join(v2.strip() for v2 in row) + "|")
    return "\n".join(out)


def available():
    """环境自检。"""
    ps = shutil.which("powershell") or shutil.which("pwsh")
    return {"docx": True, "doc": bool(ps),
            "python": sys.version.split()[0],
            "cache": _cache_dir()}


def cleanup_cache():
    d = _cache_dir()
    n = 0
    if os.path.isdir(d):
        for f in os.listdir(d):
            try:
                os.remove(os.path.join(d, f))
                n += 1
            except OSError:
                pass
    return n
