# -*- coding: utf-8 -*-
"""Word 版审核意见书（.docx）生成。"""
import datetime
import os

from . import docxw

LEVEL_NAME = {"A": "必改", "B": "完善", "C": "提示", "MANUAL": "人工复核", "OK": "通过"}
LEVEL_ORDER = {"A": 0, "B": 1, "C": 2, "MANUAL": 3, "OK": 4}


def _counts(findings):
    c = {k: 0 for k in ("A", "B", "C", "OK", "MANUAL")}
    for f in findings:
        c[f["level"]] = c.get(f["level"], 0) + 1
    return c


def _issues(findings, levels):
    out = [f for f in findings if f["level"] in levels]
    out.sort(key=lambda f: (LEVEL_ORDER[f["level"]], f.get("group", "")))
    return out


def _fmt_date(v):
    if not v:
        return "—"
    if isinstance(v, (tuple, list)) and len(v) == 3:
        return "%04d-%02d-%02d" % tuple(v)
    if isinstance(v, (tuple, list)) and len(v) == 2:
        return "%04d-%02d" % tuple(v)
    return str(v)


def _clause_text(clauses, n=4):
    if not clauses:
        return "—"
    txt = "；".join(clauses[:n])
    if len(clauses) > n:
        txt += f"　等 {len(clauses)} 项"
    return txt


def write_project(ctx, findings, out_dir, author_note=""):
    rep, shp = ctx["rep"] or {}, ctx["shp"]
    c = _counts(findings)
    no = rep.get("project_no") or "未编号"
    pname = rep.get("project_name") or ctx["name"]
    today = datetime.date.today()

    d = docxw.Doc()
    d.title("地下管线跟踪测量成果质量检查意见书")
    d.subtitle(f"{pname}　　（项目编号：{no}）")

    # ── 一、项目概况 ──
    d.h("一、项目概况", 1)
    rtk = ctx.get("rtk") or {}
    s = rtk.get("summary") or {}
    lic = ctx.get("licence") or {}
    rows = [
        ["项目名称", pname],
        ["项目编号", no],
        ["建设单位", rep.get("client") or "—"],
        ["工程规划许可证", rep.get("licence_no") or "—"],
        ["作业依据", _clause_text(rep.get("clauses") or [])],
        ["坐标高程系统", rep.get("coord_sys") or "—"],
        ["作业仪器", rep.get("instrument_text") or rep.get("instrument_model") or "—"],
        ["外业观测期",
         f"{s.get('dates', (None, None))[0]} ~ {s.get('dates', (None, None))[1]}"
         f"（{s.get('n_days', 0)} 个观测日，{s.get('n', 0)} 条记录）" if s.get("n") else "—"],
        ["入库成果",
         f"管线点 {len(shp['points'])} 个、管段 {len(shp['lines'])} 段、"
         f"井室面 {len(shp['areas'])} 个"],
        ["成果表", f"{len(rep.get('result_rows') or [])} 点"],
        ["报审日期", _fmt_date(rep.get("report_date"))],
    ]
    d.kv_table(rows)

    # ── 二、检查结论 ──
    d.h("二、检查结论", 1)
    verdict = ("本次检查未发现必须整改的实质性问题。" if c["A"] == 0
               else f"本次检查发现必须整改问题 {c['A']} 项，成果暂不具备提交条件。")
    d.p(f"依据 DG/TJ 08-85-2020《地下管线测绘标准》第 8 章，对本项目成果资料、"
        f"报告文本、成果表、入库数据进行了交叉核验。共形成判定 {len(findings)} 条："
        f"必改 {c['A']} 项、完善 {c['B']} 项、提示 {c['C']} 项、"
        f"人工复核 {c['MANUAL']} 项、通过 {c['OK']} 项。{verdict}")

    def block(title, levels, intro=None):
        items = _issues(findings, levels)
        if not items:
            return
        d.h(title, 1)
        if intro:
            d.p(intro)
        rows = [["序号", "问题", "核查依据（证据）", "条款", "整改建议"]]
        for i, f in enumerate(items, 1):
            rows.append([str(i), f["title"], f.get("evidence", ""),
                         f.get("clause", ""), f.get("advice", "")])
        d.table(rows, widths=[0.9, 3.1, 5.2, 2.1, 3.3], size=8.5,
                align_center={0})

    block("三、必须整改的问题（A 类）", ("A",),
          "下列问题影响成果的合规性或数据一致性，须整改后重新报审。")
    block("四、需进一步完善的问题（B 类）", ("B",),
          "下列问题不构成否决项，但应在报审前补充或统一口径。")
    block("五、提示事项（C 类）", ("C",),
          "下列情况建议复核，若确属实际情况可在说明中注明。")
    block("六、需人工复核的事项", ("MANUAL",),
          "下列事项无法由程序自动判定，需检查人员现场核实或调阅原件。")

    # ── 通过项 ──
    ok_items = _issues(findings, ("OK",))
    if ok_items:
        d.h("七、已核验通过的事项", 1)
        rows = [["序号", "核验项", "核验情况", "条款"]]
        for i, f in enumerate(ok_items, 1):
            rows.append([str(i), f["title"], f.get("evidence", ""), f.get("clause", "")])
        d.table(rows, widths=[0.9, 4.0, 7.6, 2.1], size=8.5, align_center={0})

    # ── 落款 ──
    d.p("")
    d.p(f"检查人：____________　　　检查日期：{today.year} 年 {today.month} 月 {today.day} 日",
        indent=False, align="right")
    if author_note:
        d.p(author_note, indent=False, size=8, color="808080")

    os.makedirs(out_dir, exist_ok=True)
    fn = f"审核意见_{no}_{today.strftime('%Y%m%d')}.docx"
    path = os.path.join(out_dir, fn)
    d.save(path, title=f"审核意见_{no}")
    return path


def write_summary(results, out_dir):
    """多项目汇总（Word）。"""
    today = datetime.date.today()
    d = docxw.Doc()
    d.title("地下管线跟踪测量成果质量检查汇总表")
    d.subtitle(f"共 {len(results)} 个项目　　{today.year} 年 {today.month} 月 {today.day} 日")

    rows = [["序号", "项目名称", "项目编号", "A 必改", "B 完善", "C 提示",
             "人工复核", "结论"]]
    for i, (ctx, findings) in enumerate(results, 1):
        c = _counts(findings)
        rep = ctx["rep"] or {}
        rows.append([str(i), rep.get("project_name") or ctx["name"],
                     rep.get("project_no") or "—",
                     str(c["A"]), str(c["B"]), str(c["C"]), str(c["MANUAL"]),
                     "不具备提交条件" if c["A"] else "可提交"])
    d.table(rows, widths=[0.8, 5.4, 3.0, 1.2, 1.2, 1.2, 1.5, 2.3], size=8.5,
            align_center={0, 3, 4, 5, 6, 7})

    d.h("主要问题分布", 1)
    for ctx, findings in results:
        rep = ctx["rep"] or {}
        items = _issues(findings, ("A", "B"))
        if not items:
            continue
        d.p(f"【{rep.get('project_name') or ctx['name']}】", indent=False, bold=True, size=10)
        for f in items:
            d.p(f"（{f['level']}）{f['title']}", indent=False, size=9)

    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, f"审核汇总_{today.strftime('%Y%m%d')}.docx")
    d.save(path, title="审核汇总")
    return path
