# -*- coding: utf-8 -*-
"""极简 Excel（.xlsx）写入器 —— 只用标准库，直接拼 OOXML。

为什么不用 openpyxl：本工具只需要「多工作表 + 表头 + 数值 + 数字格式 + 列宽」，
自带写出器可省掉打包依赖（PyInstaller 少带一个包，exe 小几 MB），
也避免不同 openpyxl 版本对中文列宽/字体处理的差异。

用法：
    book = Book([("雨水", [22, 10, 12]), ("污水", [22, 10, 12])])
    sh = book.sheet(0)
    sh.header(["现场点号", "管种名称"])
    sh.row(["YS1", "雨水"], fmts=["s", "s"])
    book.save("窨井调查记录表.xlsx")

fmts 取值：
    "s" 文本（居中） · "n" 常规数 · "i" 整数 · "f3" 三位小数 · "f2" 两位小数
"""
import datetime
import os
import zipfile
from xml.sax.saxutils import escape

NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
RNS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"

CT_HEAD = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>
<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>
"""
CT_SHEET = ('<Override PartName="/xl/worksheets/sheet%d.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>')
CT_TAIL = """<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>
<Override PartName="/docProps/app.xml" ContentType="application/vnd.openxmlformats-officedocument.extended-properties+xml"/>
</Types>"""

ROOT_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>
<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>
<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/extended-properties" Target="docProps/app.xml"/>
</Relationships>"""

# 样式：0 常规 · 1 三位小数 · 2 两位小数 · 3 整数 · 4 表头 · 5 文本居中
STYLES = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<styleSheet xmlns="%s">
<numFmts count="1"><numFmt numFmtId="164" formatCode="0.000"/></numFmts>
<fonts count="2">
<font><sz val="9"/><name val="宋体"/><charset val="134"/></font>
<font><b/><sz val="9"/><name val="宋体"/><charset val="134"/></font>
</fonts>
<fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills>
<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>
<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>
<cellStyles count="1"><cellStyle name="常规" xfId="0" builtinId="0"/></cellStyles>
<cellXfs count="6">
<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0" applyAlignment="1"><alignment vertical="center"/></xf>
<xf numFmtId="164" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1" applyAlignment="1"><alignment horizontal="center" vertical="center"/></xf>
<xf numFmtId="2" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1" applyAlignment="1"><alignment horizontal="center" vertical="center"/></xf>
<xf numFmtId="1" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1" applyAlignment="1"><alignment horizontal="center" vertical="center"/></xf>
<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1" applyAlignment="1"><alignment horizontal="center" vertical="center"/></xf>
<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0" applyAlignment="1"><alignment horizontal="center" vertical="center"/></xf>
</cellXfs>
</styleSheet>""" % NS

CORE = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties"
 xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/"
 xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
<dc:title>%s</dc:title><dc:creator>管线质检工具</dc:creator>
</cp:coreProperties>"""

APP = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties">
<Application>管线质检工具</Application></Properties>"""

_FMT = {"s": 5, "n": 0, "i": 3, "f3": 1, "f2": 2, "": 0}


def _col(n):
    """1 → A，27 → AA。"""
    s = ""
    n = max(1, int(n))
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def _esc(s):
    s = str(s)
    # XML 不允许的控制字符直接剔除，否则 Excel 打不开
    s = "".join(ch for ch in s if ch in "\t\n\r" or ord(ch) >= 32)
    return escape(s)


def _num(v):
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, int):
        return str(v)
    return repr(float(v))


class Sheet:
    def __init__(self, name, widths=None):
        self.name = name
        self.widths = list(widths or [])
        self.rows = []

    def header(self, values):
        self.rows.append([(v, "h") for v in values])

    def row(self, values, fmts=None):
        fmts = fmts or ["s"] * len(values)
        self.rows.append([(v, fmts[i] if i < len(fmts) else "s")
                          for i, v in enumerate(values)])

    def xml(self):
        out = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
               '<worksheet xmlns="%s">' % NS,
               '<sheetViews><sheetView workbookViewId="0">'
               '<pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/>'
               '</sheetView></sheetViews>',
               '<sheetFormatPr defaultRowHeight="15"/>']
        if self.widths:
            out.append("<cols>")
            for i, w in enumerate(self.widths, 1):
                out.append('<col min="%d" max="%d" width="%.1f" customWidth="1"/>'
                           % (i, i, float(w)))
            out.append("</cols>")
        out.append("<sheetData>")
        for r, row in enumerate(self.rows, 1):
            ht = "15" if r == 1 else "19"
            out.append('<row r="%d" ht="%s" customHeight="1">' % (r, ht))
            for c, (v, fmt) in enumerate(row, 1):
                ref = "%s%d" % (_col(c), r)
                style = 4 if fmt == "h" else _FMT.get(fmt, 0)
                if v is None or v == "":
                    out.append('<c r="%s" s="%d"/>' % (ref, style))
                elif isinstance(v, (int, float)) and not isinstance(v, bool):
                    out.append('<c r="%s" s="%d"><v>%s</v></c>' % (ref, style, _num(v)))
                elif isinstance(v, (datetime.date, datetime.datetime)):
                    out.append('<c r="%s" s="%d" t="inlineStr"><is><t>%s</t></is></c>'
                               % (ref, style, v.isoformat()))
                else:
                    out.append('<c r="%s" s="%d" t="inlineStr"><is><t>%s</t></is></c>'
                               % (ref, style, _esc(v)))
            out.append("</row>")
        out.append("</sheetData></worksheet>")
        return "".join(out)


class Book:
    def __init__(self, names=None):
        self.sheets = []
        for n in (names or []):
            self.sheets.append(Sheet(n) if isinstance(n, str) else Sheet(*n))
        self.title = ""

    def sheet(self, i):
        return self.sheets[i]

    def save(self, path):
        d = os.path.dirname(os.path.abspath(path))
        if d:
            os.makedirs(d, exist_ok=True)
        n = len(self.sheets)
        rels = "".join(
            '<Relationship Id="rId%d" Type="http://schemas.openxmlformats.org/'
            'officeDocument/2006/relationships/worksheet" Target="worksheets/sheet%d.xml"/>'
            % (i + 1, i + 1) for i in range(n))
        rels += ('<Relationship Id="rId%d" Type="http://schemas.openxmlformats.org/'
                 'officeDocument/2006/relationships/styles" Target="styles.xml"/>' % (n + 1))
        wb_rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/'
                   'relationships">%s</Relationships>' % rels)
        sheets = "".join('<sheet name="%s" sheetId="%d" r:id="rId%d"/>'
                         % (_esc(s.name), i + 1, i + 1)
                         for i, s in enumerate(self.sheets))
        workbook = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                    '<workbook xmlns="%s" xmlns:r="%s"><sheets>%s</sheets></workbook>'
                    % (NS, RNS, sheets))
        ct = CT_HEAD + "".join(CT_SHEET % (i + 1) for i in range(n)) + CT_TAIL

        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("[Content_Types].xml", ct)
            z.writestr("_rels/.rels", ROOT_RELS)
            z.writestr("docProps/core.xml", CORE % _esc(self.title))
            z.writestr("docProps/app.xml", APP)
            z.writestr("xl/workbook.xml", workbook)
            z.writestr("xl/_rels/workbook.xml.rels", wb_rels)
            z.writestr("xl/styles.xml", STYLES)
            for i, s in enumerate(self.sheets):
                z.writestr("xl/worksheets/sheet%d.xml" % (i + 1), s.xml())
        return path
