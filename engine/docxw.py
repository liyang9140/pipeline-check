# -*- coding: utf-8 -*-
"""极简 Word（.docx）写入器 —— 只用标准库，生成 OOXML。

为什么不用 python-docx：一是打包体积，二是本工具只需要“标题 / 段落 / 表格”三件事，
自己拼 XML 反而更可控（表格边框、表头底色、中文字体都不会被默认样式篡改）。

用法：
    d = Doc()
    d.title("标题")
    d.h("一、检查概况")
    d.p("正文段落。")
    d.table([["表头1", "表头2"], ["值1", "值2"]], widths=[3, 7])
    d.save("out.docx")
"""
import os
import zipfile
from xml.sax.saxutils import escape

W_NS = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"')

CT = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>
<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>
<Override PartName="/docProps/app.xml" ContentType="application/vnd.openxmlformats-officedocument.extended-properties+xml"/>
</Types>"""

RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>
<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/extended-properties" Target="docProps/app.xml"/>
</Relationships>"""

DOC_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>
</Relationships>"""

STYLES = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:styles %s>
<w:docDefaults><w:rPrDefault><w:rPr>
<w:rFonts w:ascii="Times New Roman" w:hAnsi="Times New Roman" w:eastAsia="宋体"/>
<w:sz w:val="21"/><w:szCs w:val="21"/>
</w:rPr></w:rPrDefault>
<w:pPrDefault><w:pPr><w:spacing w:line="360" w:lineRule="auto"/></w:pPr></w:pPrDefault>
</w:docDefaults>
<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/>
<w:pPr><w:spacing w:line="360" w:lineRule="auto"/></w:pPr></w:style>
</w:styles>""" % W_NS

CORE = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties"
 xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/"
 xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
<dc:title>%s</dc:title><dc:creator>%s</dc:creator><cp:lastModifiedBy>%s</cp:lastModifiedBy>
</cp:coreProperties>"""

APP = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties">
<Application>PipelineQC</Application></Properties>"""


def _run(text, bold=False, size=None, color=None, font=None, italic=False):
    rpr = []
    if font:
        rpr.append(f'<w:rFonts w:ascii="{font}" w:hAnsi="{font}" w:eastAsia="{font}"/>')
    if bold:
        rpr.append("<w:b/><w:bCs/>")
    if italic:
        rpr.append("<w:i/>")
    if color:
        rpr.append(f'<w:color w:val="{color}"/>')
    if size:
        rpr.append(f'<w:sz w:val="{int(size * 2)}"/><w:szCs w:val="{int(size * 2)}"/>')
    pr = f"<w:rPr>{''.join(rpr)}</w:rPr>" if rpr else ""
    parts = str(text).split("\n")
    body = "<w:br/>".join(f'<w:t xml:space="preserve">{escape(p)}</w:t>' for p in parts)
    return f"<w:r>{pr}{body}</w:r>"


class Doc:
    def __init__(self, footer=None):
        self.body = []
        self.footer = footer

    # ── 块级 ──
    def title(self, text, size=18):
        self.body.append(
            '<w:p><w:pPr><w:jc w:val="center"/>'
            '<w:spacing w:before="240" w:after="240" w:line="360" w:lineRule="auto"/></w:pPr>'
            + _run(text, bold=True, size=size, font="黑体") + "</w:p>")

    def subtitle(self, text):
        self.body.append('<w:p><w:pPr><w:jc w:val="center"/></w:pPr>'
                         + _run(text, size=9, color="666666") + "</w:p>")

    def h(self, text, level=1, page_break=False):
        size = {1: 14, 2: 12, 3: 10.5}.get(level, 10.5)
        pb = '<w:pageBreakBefore/>' if page_break else ""
        self.body.append(
            f'<w:p><w:pPr>{pb}<w:keepNext/><w:spacing w:before="240" w:after="120" '
            f'w:line="360" w:lineRule="auto"/></w:pPr>'
            + _run(text, bold=True, size=size, font="黑体") + "</w:p>")

    def p(self, text, bold=False, indent=True, size=10.5, color=None, align=None):
        ind = '<w:ind w:firstLineChars="200"/>' if indent else ""
        jc = f'<w:jc w:val="{align}"/>' if align else ""
        self.body.append(
            f'<w:p><w:pPr>{ind}{jc}<w:spacing w:line="360" w:lineRule="auto"/></w:pPr>'
            + _run(text, bold=bold, size=size, color=color) + "</w:p>")

    def kv_table(self, pairs, key_w=2.6, val_w=7.4):
        """两列信息表（标签 / 取值），无表头，首列灰底。"""
        self.body.append(self._table([list(p) for p in pairs], [key_w, val_w],
                                     header=False, shade_first=True))

    def table(self, rows, widths=None, header=True, header_fill="DCE6F1",
              size=9, align_center=None, zebra=True):
        self.body.append(self._table(rows, widths, header, header_fill, size,
                                     align_center, zebra))

    def page_break(self):
        self.body.append('<w:p><w:r><w:br w:type="page"/></w:r></w:p>')

    # ── 表格实现 ──
    def _table(self, rows, widths=None, header=True, header_fill="DCE6F1",
               size=9, align_center=None, zebra=True, shade_first=False):
        if not rows:
            return ""
        cols = max(len(r) for r in rows)
        widths = widths or [1] * cols
        if len(widths) < cols:
            widths = list(widths) + [1] * (cols - len(widths))
        total = float(sum(widths[:cols]))
        cm = [round(w / total * 16.0, 2) for w in widths[:cols]]
        grid = "".join(f'<w:gridCol w:w="{int(c * 567)}"/>' for c in cm)
        borders = ('<w:tblBorders>'
                   + "".join(f'<w:{s} w:val="single" w:sz="4" w:space="0" w:color="A6A6A6"/>'
                             for s in ("top", "left", "bottom", "right", "insideH", "insideV"))
                   + "</w:tblBorders>")
        out = [f'<w:tbl><w:tblPr><w:tblW w:w="{int(sum(cm) * 567)}" w:type="dxa"/>'
               f'{borders}<w:tblLayout w:type="fixed"/></w:tblPr><w:tblGrid>{grid}</w:tblGrid>']
        for ri, row in enumerate(rows):
            is_head = header and ri == 0
            out.append("<w:tr>")
            if is_head:
                out.append('<w:trPr><w:tblHeader/></w:trPr>')
            for ci in range(cols):
                cell = row[ci] if ci < len(row) else ""
                shade = ""
                if is_head and header_fill:
                    shade = f'<w:shd w:val="clear" w:color="auto" w:fill="{header_fill}"/>'
                elif shade_first and ci == 0:
                    shade = '<w:shd w:val="clear" w:color="auto" w:fill="F2F5F9"/>'
                elif zebra and ri % 2 == 0 and not is_head:
                    shade = '<w:shd w:val="clear" w:color="auto" w:fill="F7F9FB"/>'
                jc = ""
                if is_head or (align_center and ci in align_center):
                    jc = '<w:jc w:val="center"/>'
                valign = '<w:vAlign w:val="center"/>'
                out.append(f'<w:tc><w:tcPr><w:tcW w:w="{int(cm[ci] * 567)}" w:type="dxa"/>'
                           f'{shade}{valign}</w:tcPr>'
                           f'<w:p><w:pPr><w:spacing w:before="40" w:after="40" w:line="260" '
                           f'w:lineRule="auto"/>{jc}</w:pPr>'
                           + _run(cell, bold=is_head, size=size) + "</w:p></w:tc>")
            out.append("</w:tr>")
        out.append("</w:tbl>")
        # 表后留一点空隙
        out.append('<w:p><w:pPr><w:spacing w:before="0" w:after="0" w:line="200" '
                   'w:lineRule="auto"/></w:pPr></w:p>')
        return "".join(out)

    # ── 保存 ──
    def save(self, path, title="", author="管线质检工具"):
        sect = ('<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
                '<w:pgMar w:top="1418" w:right="1418" w:bottom="1418" w:left="1418" '
                'w:header="851" w:footer="992" w:gutter="0"/></w:sectPr>')
        doc = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
               f'<w:document {W_NS}><w:body>{"".join(self.body)}{sect}</w:body></w:document>')
        os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("[Content_Types].xml", CT)
            z.writestr("_rels/.rels", RELS)
            z.writestr("word/document.xml", doc)
            z.writestr("word/_rels/document.xml.rels", DOC_RELS)
            z.writestr("word/styles.xml", STYLES)
            z.writestr("docProps/core.xml", CORE % (escape(title), escape(author), escape(author)))
            z.writestr("docProps/app.xml", APP)
        return path
