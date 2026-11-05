# -*- coding: utf-8 -*-
"""审核意见书 HTML 生成（A4 打印友好、无外部依赖）。"""
import datetime
import html as H
import os

from . import __version__

CSS = """
:root{--ink:#1c2430;--sub:#5b6675;--line:#d8dee7;--bg:#fff;--soft:#f6f8fa;
--a:#c62828;--a-bg:#fdecec;--b:#b26a00;--b-bg:#fff5e6;--c:#1565c0;--c-bg:#eef3fb;
--ok:#2e7d32;--ok-bg:#edf7ee;--man:#5f6368;--man-bg:#f2f3f5;}
*{box-sizing:border-box}
body{margin:0;background:#eef1f5;font:14px/1.75 "Microsoft YaHei","PingFang SC",system-ui,sans-serif;color:var(--ink)}
.page{max-width:920px;margin:24px auto;background:var(--bg);padding:44px 52px 56px;
box-shadow:0 2px 18px rgba(20,30,50,.10)}
h1{font-size:22px;margin:0 0 6px;letter-spacing:1px}
h2{font-size:16px;margin:34px 0 12px;padding-left:10px;border-left:4px solid #1c2430}
h3{font-size:14px;margin:22px 0 8px;color:#37474f}
.sub{color:var(--sub);font-size:13px}
.hd{border-bottom:2px solid #1c2430;padding-bottom:14px;margin-bottom:6px}
.meta{width:100%;border-collapse:collapse;margin-top:16px;font-size:13px}
.meta td{padding:6px 10px;border:1px solid var(--line);vertical-align:top}
.meta td.k{width:112px;background:var(--soft);color:var(--sub);white-space:nowrap}
.verdict{margin:22px 0 4px;padding:14px 16px;border-radius:6px;font-size:14px}
.verdict.bad{background:var(--a-bg);border:1px solid #f3c9c9}
.verdict.good{background:var(--ok-bg);border:1px solid #c8e6c9}
.cards{display:flex;gap:10px;margin:14px 0 0;flex-wrap:wrap}
.card{flex:1;min-width:104px;border:1px solid var(--line);border-radius:6px;padding:10px 12px;text-align:center}
.card b{display:block;font-size:22px;line-height:1.2}
.card span{font-size:12px;color:var(--sub)}
.card.a b{color:var(--a)} .card.b b{color:var(--b)} .card.c b{color:var(--c)}
.card.ok b{color:var(--ok)} .card.man b{color:var(--man)}
table.t{width:100%;border-collapse:collapse;font-size:13px;margin-top:6px}
table.t th{background:#eceff3;border:1px solid var(--line);padding:7px 8px;text-align:left;font-weight:600}
table.t td{border:1px solid var(--line);padding:7px 8px;vertical-align:top}
table.t tr:nth-child(even) td{background:#fbfcfd}
.lv{display:inline-block;min-width:26px;text-align:center;border-radius:3px;font-size:12px;
padding:1px 6px;font-weight:600;white-space:nowrap}
.lv.A{background:var(--a);color:#fff} .lv.B{background:#f0a020;color:#fff}
.lv.C{background:#4a90d9;color:#fff} .lv.OK{background:#e3f0e4;color:var(--ok)}
.lv.MANUAL{background:#e6e8eb;color:#4a4f57}
.ev{color:#37474f;font-size:12.5px}
.cl{color:var(--sub);font-size:12px;white-space:nowrap}
.ad{color:#37474f;font-size:12.5px}
.pass td{color:#2e5b31}
.note{font-size:12px;color:var(--sub);margin-top:8px}
.foot{margin-top:36px;padding-top:14px;border-top:1px solid var(--line);font-size:12px;color:var(--sub)}
.grp{margin:18px 0 6px;font-weight:600;font-size:13.5px;color:#1c2430}
@media print{body{background:#fff}.page{box-shadow:none;margin:0;padding:14mm 16mm;max-width:none}
h2{page-break-after:avoid}table.t{page-break-inside:auto}tr{page-break-inside:avoid}}
"""

LEVEL_ORDER = {"A": 0, "B": 1, "C": 2, "MANUAL": 3, "OK": 4}
LEVEL_NAME = {"A": "A 必改", "B": "B 完善", "C": "C 提示", "MANUAL": "人工复核", "OK": "通过"}


def e(s):
    return H.escape(str(s if s is not None else ""))


def _counts(findings):
    c = {k: 0 for k in ("A", "B", "C", "OK", "MANUAL")}
    for f in findings:
        c[f["level"]] = c.get(f["level"], 0) + 1
    return c


def _issues(findings, levels):
    out = [f for f in findings if f["level"] in levels]
    out.sort(key=lambda f: (LEVEL_ORDER[f["level"]], f["group"]))
    return out


def write_project(ctx, findings, out_dir):
    rep, shp = ctx["rep"], ctx["shp"]
    c = _counts(findings)
    no = (rep or {}).get("project_no") or "未编号"
    pname = (rep or {}).get("project_name") or ctx["name"]
    today = datetime.date.today()
    ok_all = c["A"] == 0

    rows_meta = [
        ("项目名称", pname),
        ("成果编号 / 入库工程号", f"{e(no)}　/　{e(ctx['name'])}"),
        ("建设单位", (rep or {}).get("client") or "—"),
        ("工程规划许可证", ((ctx.get("licence") or {}).get("no") or (rep or {}).get("licence_no") or "—")),
        ("管线规模",
         f"管线总长 {(rep or {}).get('total_len') or round(sum(l['_len'] for l in shp['lines']), 1)} m；"
         f"入库管段 {len(shp['lines'])} 条；管线点 {len(shp['points'])} 个；"
         f"井室面 {len(shp['areas'])} 个"),
        ("受审资料",
         f"成果报告 {(rep or {}).get('pages', 0)} 页（成果表 {len((rep or {}).get('result_rows', []))} 行）；"
         f"质量检查记录 {len(ctx['checks'])} 份；质量检查报告 {len(ctx['check_reports'])} 份；"
         f"检定证书 {len(ctx['files']['certs'])} 份；原始观测记录 {len(ctx['files']['raw_obs'])} 个；"
         f"入库数据 {len(shp['files'])} 层"),
        ("外业观测期", f"{ctx['rtk_dates_all'][0]} ~ {ctx['rtk_dates_all'][-1]}（{len(ctx['rtk_dates_all'])} 个观测日）"
         if ctx["rtk_dates_all"] else "未取得"),
        ("审核依据", "DG/TJ 08-85-2020《地下管线测绘标准》；GB/T 24356-2023《测绘成果质量检查与验收》；"
                     "JSB307《建设工程竣工规划验收测量技术标准（市政管线工程）》"),
        ("审核方式", "规则库自动核查 + 报告/数据库/原始记录三方比对；扫描件图面内容列人工复核"),
    ]

    h = ['<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">',
         f'<title>审核意见书 — {e(no)}</title><style>{CSS}</style></head><body><div class="page">',
         '<div class="hd"><h1>地下管线跟踪测量成果 审核意见书</h1>',
         f'<div class="sub">项目编号 {e(no)}　·　{e(pname)}</div></div>']
    h.append('<table class="meta">')
    for k, v in rows_meta:
        h.append(f'<tr><td class="k">{e(k)}</td><td>{e(v)}</td></tr>')
    h.append(f'<tr><td class="k">审核日期</td><td>{today:%Y 年 %m 月 %d 日}</td></tr>')
    h.append('</table>')

    # 结论
    verdict = ("成果资料存在 %d 项 A 类必改问题，尚不具备提交验收条件，需完成整改后复核。" % c["A"]
               if not ok_all else "未发现 A 类必改问题，成果资料基本具备提交验收条件；B 类问题建议随本次整改一并完成。")
    h.append(f'<div class="verdict {"good" if ok_all else "bad"}"><b>审核结论：</b>{e(verdict)}</div>')
    h.append('<div class="cards">')
    for k, lab in (("A", "A 必改"), ("B", "B 完善"), ("C", "C 提示"), ("MANUAL", "人工复核"), ("OK", "通过")):
        h.append(f'<div class="card {k.lower()}"><b>{c[k]}</b><span>{lab}</span></div>')
    h.append('</div>')

    # 数据画像
    h.append('<h2>一、关键数据画像</h2>')
    h.append('<table class="t"><tr><th style="width:26%">项目</th><th>数值</th><th style="width:34%">说明</th></tr>')
    db_len = sum(l["_len"] for l in shp["lines"])
    rep_len = sum(r["length"] for r in (rep or {}).get("summary_rows", []) or [])
    portrait = [
        ("说明书管线总长", f"{(rep or {}).get('total_len') or '—'} m", "技术说明书“作业范围和工作量”"),
        ("汇总表分径合计", f"{rep_len:.1f} m" if rep_len else "—", "管线规划竣工测量成果汇总表"),
        ("入库数据总长", f"{db_len:.1f} m", f"{len(shp['lines'])} 条管段几何长度合计"),
        ("成果表点数", f"{len((rep or {}).get('result_rows', []))} 点", "工程测量测绘成果表逐行解析"),
        ("入库管线点数", f"{len(shp['points'])} 点",
         "、".join(f"{__import__('engine.shpio', fromlist=['x']).info_label(k)}×{v}" for k, v in
                   __import__("collections").Counter(p.get("InfoCode") for p in shp["points"]).most_common()) or "—"),
        ("原始观测点数", f"{ctx['rtk']['summary']['unique']} 点号 / {ctx['rtk']['summary']['n']} 条"
         if ctx["rtk"]["summary"]["n"] else "—", "RTK 导出记录去重统计"),
        ("质量检查评分", "；".join(f"{s:g} 分" for ck in ctx["checks"] for s in ck["scores"]) or "—",
         "过程检查 / 最终检查"),
        ("报告评定等级", f"{(rep or {}).get('grade') or '—'}（封面创优目标勾选“{(rep or {}).get('target_grade') or '—'}”）",
         "技术说明书“质量检查结论”"),
    ]
    for a, b, d in portrait:
        h.append(f'<tr><td>{e(a)}</td><td><b>{e(b)}</b></td><td class="ev">{e(d)}</td></tr>')
    h.append('</table>')

    # 问题清单
    h.append('<h2>二、问题清单</h2>')
    issues = _issues(findings, ("A", "B", "C"))
    if not issues:
        h.append('<p class="sub">未发现需要整改的问题。</p>')
    else:
        h.append('<table class="t"><tr><th style="width:56px">级别</th><th style="width:38px">序号</th>'
                 '<th style="width:20%">问题</th><th>证据与核查过程</th>'
                 '<th style="width:96px">依据</th><th style="width:22%">整改建议</th></tr>')
        seq = {"A": 0, "B": 0, "C": 0}
        cur = None
        for f in issues:
            if f["group"] != cur:
                cur = f["group"]
                h.append(f'<tr><td colspan="6" style="background:#f0f2f5;font-weight:600">{e(cur)}</td></tr>')
            seq[f["level"]] += 1
            h.append(
                f'<tr><td><span class="lv {f["level"]}">{f["level"]}</span></td>'
                f'<td>{f["level"]}-{seq[f["level"]]}</td>'
                f'<td><b>{e(f["title"])}</b></td>'
                f'<td class="ev">{e(f["evidence"])}</td>'
                f'<td class="cl">{e(f["clause"])}</td>'
                f'<td class="ad">{e(f["advice"])}</td></tr>')
        h.append('</table>')

    # 通过项
    passed = _issues(findings, ("OK",))
    if passed:
        h.append('<h2>三、自动核查通过项</h2>')
        h.append('<table class="t pass"><tr><th style="width:24%">核查项</th><th>核查结果</th><th style="width:96px">依据</th></tr>')
        for f in passed:
            h.append(f'<tr><td><span class="lv OK">✓</span> {e(f["title"])}</td>'
                     f'<td class="ev">{e(f["evidence"])}</td><td class="cl">{e(f["clause"])}</td></tr>')
        h.append('</table>')

    # 人工复核
    mans = _issues(findings, ("MANUAL",))
    if mans:
        h.append('<h2>四、人工复核清单</h2>')
        h.append('<table class="t"><tr><th style="width:38px">序号</th><th style="width:26%">复核事项</th>'
                 '<th>需核查内容</th><th style="width:96px">依据</th></tr>')
        for i, f in enumerate(mans, 1):
            h.append(f'<tr><td>M-{i}</td><td>{e(f["title"])}</td>'
                     f'<td class="ev">{e(f["evidence"])}</td><td class="cl">{e(f["clause"])}</td></tr>')
        h.append('</table>')

    # 整改要求
    h.append('<h2>五、整改要求</h2><ol class="note" style="font-size:13px;line-height:2">')
    if c["A"]:
        h.append(f'<li>A 类 {c["A"]} 项为提交验收的前置条件，须逐项改正并经审核人复核确认；'
                 f'涉及报告数据的更正应重新出文，不得涂改。</li>')
    if c["B"]:
        h.append(f'<li>B 类 {c["B"]} 项建议随本次整改一并完成，涉及补测、补记录的，数据须真实可追溯。</li>')
    h.append('<li>整改完成后附《整改回复单》，按本意见书序号逐条说明处理情况，并附证据（截图/照片/更正页）。</li>')
    h.append('<li>电子成果（SHP/MDB）与报告、成果表应同步更正，三者保持一致后再入库。</li></ol>')

    h.append(f'<div class="foot">本意见书由「地下管线成果质检工具 v{__version__}」自动生成：'
             f'报告文本、入库数据（ZIP 内 SHP + MDB 点号回填，点/线/面三层）、原始观测记录、'
             f'检查记录、检定证书、规划许可证交叉核查，含雨污水倒流与底标高连续性专项判定；'
             f'扫描件正文、图面整饰、流向编码约定、规划要素差值的验收裁定仍需人工判断。<br>'
             f'生成时间 {datetime.datetime.now():%Y-%m-%d %H:%M}　·　'
             f'规则依据 DG/TJ 08-85-2020 现行条文（3.4 精度、3.5 设计与总结、8.1 检查、8.2 检查验收、8.4 入库）</div>')
    h.append('</div></body></html>')

    fn = f"审核意见_{no.replace('/', '_')}_{today:%Y%m%d}.html"
    path = os.path.join(out_dir, fn)
    with open(path, "w", encoding="utf-8") as fp:
        fp.write("\n".join(h))
    return path


def write_summary(results, out_dir):
    today = datetime.date.today()
    h = ['<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">',
         f'<title>批量审核汇总</title><style>{CSS}</style></head><body><div class="page">',
         '<div class="hd"><h1>管线成果审核汇总</h1>',
         f'<div class="sub">{len(results)} 个项目　·　{today:%Y 年 %m 月 %d 日}</div></div>']
    h.append('<table class="t"><tr><th>项目</th><th style="width:96px">成果编号</th>'
             '<th style="width:52px">A</th><th style="width:52px">B</th><th style="width:52px">C</th>'
             '<th style="width:66px">人工复核</th><th>主要问题</th></tr>')
    for ctx, fs in results:
        c = _counts(fs)
        rep = ctx["rep"] or {}
        top = [f["title"] for f in fs if f["level"] == "A"][:3]
        h.append(f'<tr><td>{e(rep.get("project_name") or ctx["name"])}</td>'
                 f'<td>{e(rep.get("project_no") or "—")}</td>'
                 f'<td><span class="lv A">{c["A"]}</span></td>'
                 f'<td><span class="lv B">{c["B"]}</span></td>'
                 f'<td><span class="lv C">{c["C"]}</span></td>'
                 f'<td>{c["MANUAL"]}</td><td class="ev">{e("；".join(top) or "—")}</td></tr>')
    h.append('</table>')

    # 共性问题
    from collections import Counter
    common = Counter(f["title"] for _, fs in results for f in fs if f["level"] in ("A", "B"))
    multi = [(t, n) for t, n in common.most_common() if n > 1]
    if multi:
        h.append('<h2>共性问题（两个及以上项目同时存在）</h2><table class="t">'
                 '<tr><th>问题</th><th style="width:80px">涉及项目</th><th>处置建议</th></tr>')
        for t, n in multi:
            adv = next((f["advice"] for _, fs in results for f in fs if f["title"] == t), "")
            h.append(f'<tr><td><b>{e(t)}</b></td><td>{n}</td><td class="ad">{e(adv)}</td></tr>')
        h.append('</table><p class="note">共性问题应从作业流程与软件模板层面解决（如统一技术说明书模板、'
                 '检查记录模板由系统按项目自动生成），仅逐项目整改会导致问题反复出现。</p>')

    h.append(f'<div class="foot">生成时间 {datetime.datetime.now():%Y-%m-%d %H:%M}　·　'
             f'各项目详细意见见同目录下《审核意见_*.html》</div></div></body></html>')
    path = os.path.join(out_dir, f"审核汇总_{today:%Y%m%d}.html")
    with open(path, "w", encoding="utf-8") as fp:
        fp.write("\n".join(h))
    return path
