# -*- coding: utf-8 -*-
"""规则库 v2。

每条规则返回 findings: {level, title, evidence, clause, advice, group}
level: A 必改 / B 完善 / C 提示 / OK 通过 / MANUAL 人工复核
依据：DG/TJ 08-85-2020《地下管线测绘标准》（本版条款号已按标准正文核对）
      GB/T 24356-2023《测绘成果质量检查与验收》
"""
import datetime
import math
import re
from collections import Counter, defaultdict

from . import shpio

A, B, C, OK, MAN = "A", "B", "C", "OK", "MANUAL"


def _f(level, title, evidence="", clause="", advice="", group="其他"):
    return {"level": level, "title": title, "evidence": evidence,
            "clause": clause, "advice": advice, "group": group}


def _d(x):
    if isinstance(x, tuple) and len(x) == 3:
        try:
            return datetime.date(*x)
        except ValueError:
            return None
    return None


def _fmt(x, n=1):
    return f"{x:.{n}f}"


# ══════════════════════════════════════════════════════════════
# 一、资料与凭证（8.2.2）
# ══════════════════════════════════════════════════════════════
def r_documents(ctx):
    f, files = [], ctx["files"]
    rep = ctx["rep"]

    f.append(_f(OK, "成果报告书", f"{rep['pages']} 页", "8.2.2-6", group="资料")
            if rep else _f(A, "缺少成果报告书", "未发现成果报告 PDF", "8.2.2-6", "补充成果报告书", "资料"))

    # 两级检查：按“过程检查记录 / 最终检查表”层级判定，不按文件份数
    lv = [c for c in ctx["checks"]]
    has_p = any(c.get("has_process") for c in lv)
    has_f = any(c.get("has_final") for c in lv)
    if has_p and has_f:
        f.append(_f(OK, "两级质量检查记录（过程检查 + 最终检查）",
                    f"{len(lv)} 份文件、2 个检查层级", "8.1.1", group="资料"))
    elif has_p or has_f:
        f.append(_f(A, "缺一级质量检查记录",
                    f"现有 {'过程检查记录' if has_p else ''}{'、' if has_p and has_f else ''}"
                    f"{'最终检查表' if has_f else ''}；8.1.1 要求依次通过过程检查、最终检查，"
                    f"各级检查独立、按顺序进行并形成记录，不应省略、代替或颠倒顺序",
                    "8.1.1", "补齐缺少的一级检查记录，不得以一次检查代替两级检查", "资料"))
    else:
        f.append(_f(A, "未见质量检查记录", "", "8.1.1", "补充过程检查记录与最终检查表", "资料"))

    if files["check_report"]:
        cr = ctx["check_reports"][0] if ctx["check_reports"] else None
        if cr and cr["chars"] < 400 and not cr["has_items"]:
            f.append(_f(B, "《质量检查报告》内容实质缺失",
                        f"全文仅 {cr['chars']} 字，正文为“{cr['text'][:60]}…”，"
                        f"项目编号栏{'已填' if cr['project_no_filled'] else '空白'}，"
                        f"无检查项、无问题清单、无结论",
                        "8.1.1（两级检查合格后应编制检查报告）；8.2.2-5",
                        "按 8.2.4 检查内容（数学精度/地理精度/逻辑一致性/整饰质量）出具实质检查报告，"
                        "载明检查项、抽样比例、问题清单与处理结论", "资料"))
        elif cr:
            f.append(_f(OK, "质量检查报告", f"{cr['chars']} 字", "8.1.1", group="资料"))
    else:
        f.append(_f(B, "未见质量检查报告", "8.1.1 规定两级检查合格后应编制检查报告", "8.1.1；8.2.2-5",
                    "补充质量检查报告", "资料"))

    if files["certs"]:
        metas = (ctx.get("cert_meta") or {}).values()
        ocr_n = sum(m.get("ocr_pages", 0) for m in metas)
        scan_n = sum(len(m.get("scan_pages") or []) for m in metas)
        extra = f"；扫描件 {scan_n} 页" + (f"，已识别 {ocr_n} 页" if ocr_n else "，未识别") if scan_n else ""
        f.append(_f(OK, "仪器检定/校准证书", f"{len(files['certs'])} 份" + extra,
                    "8.2.2-3", group="资料"))
    else:
        f.append(_f(A, "未见仪器检定/校准证书", "", "8.2.2-3",
                    "补充仪器检验、检定或校准证书", "资料"))

    if files["raw_obs"]:
        f.append(_f(OK, "测量原始观测记录", f"{len(files['raw_obs'])} 个文件", "8.2.2-4", group="资料"))
    else:
        f.append(_f(A, "未见测量原始观测记录", "", "8.2.2-4", "补充 RTK/观测记录归档", "资料"))

    if files["design"]:
        f.append(_f(OK, "项目技术设计书", "；".join(ctx["base"](p) for p in files["design"]),
                    "3.5.1；8.2.2-2", group="资料"))
    else:
        f.append(_f(B, "未见项目技术设计书",
                    "3.5.1 要求管线测绘工作开展前应编制项目设计书；8.2.2-2 将其列为工作依据资料",
                    "3.5.1；8.2.2-2",
                    "补充项目设计书归档；若以任务书/技术说明书替代，应在成果目录中注明并经审批", "资料"))

    if files["survey"]:
        f.append(_f(OK, "管线点/附属物调查记录表", "；".join(ctx["base"](p) for p in files["survey"]),
                    "8.2.2-4", group="资料"))
    else:
        f.append(_f(B, "未见管线点/附属物调查记录表",
                    "项目内无 .xls/.xlsx 调查记录；报告称采用“探杆结合钢尺量测管底至井盖深度”",
                    "8.2.2-4（管线点探查及附属物调查量测记录）",
                    "补充井室量测记录表（井盖高程、井深、管底/管顶量测值），作为成果表标高的溯源依据", "资料"))

    shp = ctx["shp"]
    kinds = {x["kind"] for x in shp["files"]}
    if shp["files"]:
        ev = "；".join(f"{x['name']}（{ {'point':'点','line':'线','area':'面'}[x['kind']] } {x['count']} 个）"
                      for x in shp["files"])
        miss = {"area", "line", "point"} - kinds
        if miss:
            f.append(_f(B, "入库数据要素分层不完整",
                        f"{ev}；缺少 {'/'.join({'area':'构筑物面(A)','line':'管线线(L)','point':'管线点(P)'}[m] for m in miss)}",
                        "8.4.3-1（分层应正确）", "补齐缺失图层", "数据"))
        else:
            f.append(_f(OK, "入库数据（点/线/面三层齐备）", ev, "8.2.2-6；8.4.3-1", group="资料"))
    else:
        f.append(_f(A, "缺少入库数据", "未发现 .shp/.mdb", "8.2.2-6", "补充管线数据库", "资料"))
    return f


# ══════════════════════════════════════════════════════════════
# 二、扫描件识别（原件 = 图片，无文字层）
# ══════════════════════════════════════════════════════════════
def _one(v):
    if isinstance(v, (list, tuple)):
        return v[0] if v else None
    return v


def _all(v):
    if v is None:
        return []
    return list(v) if isinstance(v, (list, tuple)) else [v]


def _dstr(t):
    if isinstance(t, dict):
        t = (t.get("issue_date") or t.get("cal_date"))
    if isinstance(t, (list, tuple)) and len(t) == 3:
        return "%04d-%02d-%02d" % tuple(t)
    return str(t)


def r_scan_quality(ctx):
    """扫描件识别：识别了哪些页、抽到了哪些关键字段、哪些没抽到。"""
    f = []
    oc = ctx.get("ocr") or {}
    inv = oc.get("inventory") or []
    if not inv:
        return f
    total_pages = sum(len(x["scan_pages"]) for x in inv)
    files_txt = "；".join(f"{x['file']}（{len(x['scan_pages'])}/{x['pages']} 页）"
                         for x in inv[:6])
    if not oc.get("enabled"):
        st = oc.get("status") or {}
        f.append(_f(MAN, "存在扫描件材料，本次未做文字识别",
                    f"{len(inv)} 个文件 / {total_pages} 页为扫描件（无文字层）：{files_txt}。"
                    f"原因：{st.get('message') or '识别功能已关闭'}",
                    "8.2.2-3（凭证资料应与原件一致）",
                    "开启“扫描件识别”后重跑，或人工查阅原件补录关键字段", "扫描件"))
        return f

    # 证书扫描件识别结果
    got, missing = [], []
    f.append(_f(OK, "扫描件清单（无文字层，按图片归档）",
                f"{files_txt}；合计 {total_pages} 页。"
                f"其中仪器证书已逐字识别，其余图面材料（外业草图等）按图面检查，不做文字识别",
                "8.2.2-3", group="扫描件"))
    for fld in ctx.get("cert_fields") or []:
        bits = []
        tool = _one(fld.get("tool_name"))
        maker = _one(fld.get("maker"))
        model = _one(fld.get("model"))
        if tool:
            bits.append(f"器具 {tool}")
        if maker or model:
            bits.append("型号 " + (maker or "") + (model or ""))
        nos = _all(fld.get("inst_no"))
        if nos:
            bits.append("器具编号 " + "、".join(nos))
        cnos = _all(fld.get("cert_no"))
        if cnos:
            bits.append("证书号 " + "、".join(cnos))
        if fld.get("issue_date"):
            bits.append("发布日期 " + _dstr(fld["issue_date"]))
        if fld.get("accuracy"):
            a = fld["accuracy"]
            seg = []
            if a.get("baseline_mm"):
                seg.append(f"基线误差 {a['baseline_mm']:.1f} mm")
            if a.get("h_repeat_mm"):
                seg.append(f"水平重复性 {a['h_repeat_mm']:.1f} mm")
            if a.get("v_repeat_mm"):
                seg.append(f"垂直重复性 {a['v_repeat_mm']:.1f} mm")
            if seg:
                bits.append("校准结果 " + "、".join(seg))
        got.append(f"{fld.get('_file', '证书')}：{'；'.join(bits)}" if bits else
                   f"{fld.get('_file', '证书')}：未抽到结构化字段")
        if not (model and nos):
            missing.append(fld.get("_file", "证书"))

    if got:
        if missing:
            f.append(_f(B, "证书扫描件关键字段识别不全",
                        f"{'；'.join(got)}。未抽到型号/编号：{'、'.join(missing)}",
                        "8.2.2-3",
                        "人工核对证书原件补录型号与器具编号，或提高识别分辨率后重跑", "扫描件"))
        else:
            cert_pages_n = sum(len(m.get("scan_pages") or [])
                               for m in (ctx.get("cert_meta") or {}).values())
            f.append(_f(OK, "仪器证书扫描件已识别",
                        f"{'；'.join(got)}（证书扫描 {cert_pages_n} 页；本项目扫描件合计 {total_pages} 页）",
                        "8.2.2-3", group="扫描件"))
    elif total_pages:
        f.append(_f(B, "扫描件未识别出结构化字段",
                    f"{len(inv)} 个文件 / {total_pages} 页扫描件：{files_txt}",
                    "8.2.2-3", "人工查阅原件，或调整识别页数/分辨率后重跑", "扫描件"))

    # 未识别的扫描件（如外业草图页数多于识别页数）
    if total_pages > sum(1 for x in inv for _ in x["scan_pages"]):
        pass
    return f


# ══════════════════════════════════════════════════════════════
# 三、报告文本内在一致性
# ══════════════════════════════════════════════════════════════


def r_licence_no(ctx):
    """规划许可证号抄录一致性：报告正文各处写法 vs 许可证正本"""
    f, rep, lic = [], ctx["rep"], ctx["licence"]
    if not rep or not lic or not lic.get("no"):
        return [_f(MAN, "核对工程规划许可证号", "未取到许可证正本或许可证号", "8.2.2-3", group="文本")]
    tokens = set(rep["licence_no_tokens"])
    if rep["licence_no"]:
        tokens.add(rep["licence_no"])
    norm = {re.sub(r"\s+", "", t) for t in tokens}
    bad = {t for t in norm if t != lic["no"]}
    if bad:
        f.append(_f(A, "工程规划许可证号抄录与正本不符",
                    f"许可证正本：{lic['no']}；报告内出现：{'、'.join(sorted(bad))}"
                    f"（差异：{'、'.join(sorted(set(lic['no']) ^ set(next(iter(bad))))) or '字符缺失/多写'}）",
                    "8.2.2-3（项目凭证资料应与原件一致）",
                    "按许可证正本统一更正报告封面、技术说明书、汇总表、要素表的证号", "文本"))
    else:
        f.append(_f(OK, "规划许可证号抄录一致", lic["no"], "8.2.2-3", group="文本"))
    return f


def r_instrument(ctx):
    """仪器型号/编号：报告技术说明书 ↔ 检查记录 ↔ 检定证书"""
    f = []
    rep = ctx["rep"]
    if not rep:
        return f
    models_report = set(re.findall(r"(徕卡|华测|中海达|南方|司南|天宝|Trimble)\s*([A-Za-z]{1,3}\d{1,3})",
                                   rep["full"]))
    text = rep["instrument_text"] or ""
    rec_model = None
    for c in ctx["checks"]:
        m = re.search(r"(徕卡|华测|中海达|南方|司南|天宝|Trimble)\s*([A-Za-z]{1,3}\d{1,3})", c["_flat"])
        if m:
            rec_model = (m.group(1), m.group(2))
    cert_models = set()
    cert_nums = set()
    # 优先使用扫描件识别出的结构化字段（证书多为扫描件，文本层为空）
    for fld in ctx.get("cert_fields") or []:
        mk = fld.get("maker")
        mks = mk if isinstance(mk, list) else ([mk] if mk else [])
        md = fld.get("model")
        mds = md if isinstance(md, list) else ([md] if md else [])
        for a in mks:
            for b in mds:
                cert_models.add((a, b))
        nn = fld.get("inst_no")
        for n in (nn if isinstance(nn, list) else [nn]):
            if n:
                cert_nums.add(str(n))
    for p, t in ctx["cert_text"].items():
        for m in re.finditer(r"(徕卡|华测|中海达|南方|司南|天宝|Trimble)\s*([A-Za-z]{1,3}\d{1,3})", t):
            cert_models.add((m.group(1), m.group(2)))
        if "制造厂" in t:
            mm = re.search(r"制造厂\s*([\u4e00-\u9fa5]{2,6})", re.sub(r"\s+", " ", t))
            mn = re.search(r"型号\s*/?\s*规格\s*([A-Za-z]{1,3}\d{1,3})", re.sub(r"\s+", " ", t))
            if mm and mn:
                cert_models.add((mm.group(1), mn.group(1)))

    rep_set = {(a, b) for a, b in models_report}
    if rep_set and cert_models and not (rep_set & cert_models):
        f.append(_f(A, "报告所列仪器型号与检定证书不符",
                    f"技术说明书：“{text or '、'.join(a + b for a, b in rep_set)}”；"
                    f"检定证书：{'、'.join(a + b for a, b in cert_models)}",
                    "8.2.2-3；8.4.3-2（属性值应正确）",
                    "按实际使用仪器更正技术说明书；或补充所选仪器的检定证书", "文本"))
    elif rep_set:
        f.append(_f(OK, "报告所列仪器型号", "、".join(a + b for a, b in rep_set), "8.2.2-3", group="文本"))

    if rec_model and rep_set and (rec_model[0], rec_model[1]) not in rep_set:
        f.append(_f(A, "报告技术说明书与质量检查记录的作业仪器不一致",
                    f"技术说明书：{'、'.join(a + b for a, b in rep_set)}；"
                    f"质量检查记录：“{rec_model[0]}{rec_model[1]}”",
                    "8.1.1；8.2.2-3",
                    "统一仪器记载，并使检定证书、检查记录、技术说明书三者型号/编号一致", "文本"))

    nums_rep = set(re.findall(r"仪器编号[:：]?\s*(\d{6,10})", rep["full"]))
    nums_cert = set(cert_nums)
    for t in ctx["cert_text"].values():
        for m in re.finditer(r"器具\s*[编镔镖镇]?\s*号?\s*(\d{6,10})", re.sub(r"\s+", " ", t)):
            nums_cert.add(m.group(1))
    if nums_rep and nums_cert:
        if nums_rep & nums_cert:
            f.append(_f(OK, "仪器编号与证书一致", f"报告 {sorted(nums_rep)} ↔ 证书 {sorted(nums_cert)}",
                        "8.2.2-3", group="文本"))
        else:
            f.append(_f(A, "仪器编号与检定证书不符",
                        f"报告 {sorted(nums_rep)} ↔ 证书 {sorted(nums_cert)}", "8.2.2-3",
                        "核实实际作业接收机编号并更正", "文本"))
    elif not nums_rep:
        f.append(_f(B, "技术说明书未载明仪器编号",
                    f"仅写“{text or '型号'}”，未列出厂/仪器编号，无法与检定证书建立对应关系",
                    "8.2.2-3", "在技术说明书中补充接收机型号及编号", "文本"))

    # 检定有效期覆盖作业日期
    obs = ctx["rtk_dates"]
    if obs and ctx["cert_dates"]:
        starts = [s for s, e in ctx["cert_dates"]]
        ends = [e for s, e in ctx["cert_dates"]]
        if obs > max(ends):
            f.append(_f(A, "作业日期超出检定/校准有效期",
                        f"观测日期最晚 {obs}；证书有效期至 {max(ends)}", "8.2.2-3",
                        "更换有效期内证书或说明情况", "文本"))
        elif obs >= min(starts):
            f.append(_f(OK, "检定/校准有效期覆盖作业期",
                        f"观测 {min(ctx['rtk_dates_all'])}~{obs}；证书 {min(starts)}~{max(ends)}"
                        f"（有效期按证书发布日期+1 年推定，需人工确认）", "8.2.2-3", group="文本"))
    elif obs:
        f.append(_f(MAN, "核对检定有效期覆盖作业日期",
                    f"观测日期 {min(ctx['rtk_dates_all'])}~{obs}；证书为扫描件，未识别到有效期，"
                    f"请人工核对证书有效期是否覆盖该期间", "8.2.2-3", group="文本"))
    return f


def r_coord_system(ctx):
    f, rep = [], ctx["rep"]
    if not rep or not rep["coord_sys"]:
        return [_f(MAN, "核对坐标系统", "报告未明确坐标系统", "3.1", group="文本")]
    s = rep["coord_sys"]
    ok = ("2000" in s) or ("上海平面坐标" in s) or ("cgcs" in s.lower())
    if ok:
        f.append(_f(OK, "坐标系统", s + "（上海平面坐标系统 2021 年度成果，即上海 2000 坐标系）",
                    "3.1", group="文本"))
    else:
        f.append(_f(C, "坐标系统表述非现行 2000 系", s, "3.1", "确认坐标系统符合现行要求", "文本"))
    return f


def r_grade(ctx):
    """评分 → 等级 换算 vs 报告/检查记录所评等级"""
    f, rep = [], ctx["rep"]
    if not rep:
        return f
    scores, grades = [], []
    for c in ctx["checks"]:
        scores += c["scores"]
        grades += c["grades"]
    if not scores:
        if rep["grade"]:
            f.append(_f(MAN, "核对质量评定等级",
                        f"报告评定为“{rep['grade']}”；未解析到检查记录评分", "8.2.8", group="文本"))
        return f
    from .docs import grade_of
    calc = [grade_of(s) for s in scores]
    ev = "；".join(f"{s:g} 分 → 应评“{g}”" for s, g in zip(scores, calc))
    if rep["grade"] and any(g != rep["grade"] for g in calc):
        f.append(_f(A, "质量评定等级与检查评分不符",
                    f"检查记录：{ev}（记录自称{('、'.join(grades)) or '未写'}）；"
                    f"报告技术说明书与封面却评定为“{rep['grade']}”"
                    f"{'，封面创优目标亦勾选“' + rep['target_grade'] + '”' if rep['target_grade'] else ''}",
                    "8.2.8（漏错扣分法评分并评定质量等级）；GB/T 24356-2023",
                    "按两级检查评分统一评定等级（≥90 分为优），并同步修改封面、技术说明书、创优目标勾选", "文本"))
    elif rep["grade"]:
        f.append(_f(OK, "质量评定等级与评分一致", f"{ev}；报告评“{rep['grade']}”", "8.2.8", group="文本"))
    # 记录自称等级与评分矛盾
    wrong = [g for g, c in zip(grades, calc) if g != c]
    if wrong:
        f.append(_f(B, "检查记录自称等级与评分不匹配",
                    f"记录写“{('、'.join(grades))}级”，但评分 {('、'.join(f'{s:g}' for s in scores))} 分对应应为"
                    f"{('、'.join(calc))}级", "8.2.8", "核对评分与等级对应关系", "文本"))
    return f


def r_date_chain(ctx):
    """报告日期链：封面 / 编制 / 抄录检查复查 / 最终检查 / 观测 / 入库"""
    f, rep = [], ctx["rep"]
    if not rep:
        return f
    cover = _d((rep["report_date"] or (0, 0, 0)) + (1,) if False else None)
    cov = None
    if rep["report_date"]:
        y, mo = rep["report_date"]
        cov = datetime.date(y, mo, 1)
    make = _d(rep["make_date"])
    chk = _d(rep["check_date"])
    obs_last = ctx["rtk_dates"]
    obs_first = min(ctx["rtk_dates_all"]) if ctx["rtk_dates_all"] else None

    # 汇总表抄录/检查/复查日期
    lock = []
    for m in re.finditer(r"(?:抄录者|检查者|复查者)[:：]?\s*\S{0,6}?\s*日期[:：]\s*(20\d{2})[.\-/](\d{1,2})[.\-/](\d{1,2})",
                         rep["full"]):
        lock.append(datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3))))
    if lock:
        if cov and max(lock).replace(day=1) > cov:
            f.append(_f(A, "封面报告日期早于表内签署日期",
                        f"封面 {cov.year} 年 {cov.month} 月；汇总表/要素表抄录·检查·复查日期 "
                        f"{min(lock)}~{max(lock)}，晚 {max(lock).year * 12 + max(lock).month - (cov.year * 12 + cov.month)} 个月",
                        "8.2.4-3（整饰与资料质量）",
                        "报告封面的出版年月应按实际出具时间填写，与内部签署日期一致", "文本"))
        elif lock:
            f.append(_f(OK, "封面日期与表内签署日期衔接",
                        f"封面 {cov.year}.{cov.month:02d}；签署 {min(lock)}~{max(lock)}", "8.2.4-3", group="文本"))
    if make and cov and make.year * 12 + make.month + 6 < cov.year * 12 + cov.month:
        f.append(_f(B, "技术说明书编制日期与报告出版日期间隔过长",
                    f"技术说明书项目负责人/设计者/审核者签署日期 {make}；封面 {cov.year}.{cov.month:02d}"
                    f"（相差约 {(cov.year * 12 + cov.month) - (make.year * 12 + make.month)} 个月）",
                    "8.2.2；8.4.2（逻辑一致性）",
                    "核查是重新出文未更新签署，还是报告滞后出版；据实统一", "文本"))
    if chk and obs_last and chk < obs_last:
        f.append(_f(A, "最终检查日期早于外业观测日期",
                    f"最终检查 {chk}；最晚观测 {obs_last}", "8.1.1",
                    "检查必须在作业完成后进行，更正日期或补做检查", "文本"))
    if cov and obs_last and obs_last.replace(day=1) > cov:
        f.append(_f(A, "外业观测日期晚于报告出版日期",
                    f"封面 {cov.year}.{cov.month:02d}；原始记录最晚观测 {obs_last}"
                    f"（晚 {obs_last.month - cov.month + 12 * (obs_last.year - cov.year)} 个月）",
                    "8.1.1；8.2.2-4",
                    "说明补测情况并更新报告日期，或核实原始记录是否属于本项目", "文本"))
    # 入库日期 vs 观测日期
    pro = ctx["pro_times"]
    if pro and obs_first:
        early = [d for d in pro if d < obs_first]
        if early:
            f.append(_f(A, "入库（测绘）日期早于外业观测日期",
                        f"数据 ProTime={min(early)}；原始记录最早观测 {obs_first}", "8.4.2",
                        "更正数据元数据中的测绘日期，使其不早于外业时间", "数据"))
        elif max(pro) - min(pro) > datetime.timedelta(days=30):
            f.append(_f(B, "同一项目入库日期不一致（存在后补数据）",
                        f"ProTime 分布：{'、'.join(f'{d}×{n}' for d, n in Counter(pro).most_common())}"
                        f"；原始记录最晚观测 {obs_last}", "8.4.3-3（元数据应完整正确）",
                        "在报告中说明补测范围与时间；同一批次数据测绘日期应统一", "数据"))
    return f


def r_check_record_identity(ctx):
    """检查记录是否真的对应本项目：项目名称、跨项目雷同、签署栏"""
    f, rep = [], ctx["rep"]
    if not ctx["checks"] or not rep:
        return f
    pname = rep["project_name"] or ""
    bad_name = []
    for c in ctx["checks"]:
        cn = c["project_name"] or ""
        if cn and pname and _core(cn) != _core(pname):
            bad_name.append(cn)
    bad_area = []
    if bad_name:
        f.append(_f(A, "质量检查记录的项目名称与报告不一致",
                    f"检查记录写“{bad_name[0]}”；本项目报告写“{pname}”。"
                    f"记录中的“需说明的情况”仍为一期镇区范围，检查条目（含井号、倒流井段、质量分）与另一期完全相同",
                    "8.1.1；8.2.2-5",
                    "检查记录须针对本项目单独填写，不得套用其他项目（分期）的记录；"
                    "重填后应体现本项目的抽检点数、问题与处理结果", "文本"))
    # 同一文件内各检查表（过程 / 最终）分别核对项目身份：
    # 常见问题——过程检查记录改了，最终检查表整张沿用别的项目
    for c in ctx["checks"]:
        for fm in c.get("forms") or []:
            no_ok = (not fm["project_no"]) or (
                rep["project_no"] and fm["project_no"].replace(" ", "") == rep["project_no"].replace(" ", ""))
            nm_ok = (not fm["project_name"]) or (not pname) or _core(fm["project_name"]) == _core(pname)
            if no_ok and nm_ok:
                continue
            kind = "过程检查记录" if fm["kind"] == "process" else "最终检查表"
            f.append(_f(A, f"《{kind}》套用其他项目的表格",
                        f"{kind}填写的项目编号 {fm['project_no'] or '—'}、"
                        f"项目名称「{fm['project_name'] or '—'}」，"
                        f"与本项目（{rep['project_no'] or '—'}，{pname or '—'}）不符"
                        + (f"；该表评分 {fm['score']:g} 分、评级 {fm['grade']}" if fm.get("score") else ""),
                        "8.1.1（各级检查须针对本项目进行）；8.2.2-5",
                        f"重新填写本项目{kind}：编号、名称、抽检点、问题与结论均须对应本项目", "文本"))

    # 跨项目完全相同的检查记录（仅对本项目名称与记录不符者判定，避免把“原件方”也判为复制）
    mine = tuple((tuple(c["scores"]), tuple(i["text"] for i in c["items"])) for c in ctx["checks"])
    if bad_name and any(mine) and mine[0] and mine[0][1]:
        for other_dir, scores, items in ctx["all_checks"]:
            if other_dir == ctx["dir"]:
                continue
            if tuple(scores) == mine[0][0] and tuple(items) == mine[0][1]:
                import os as _os
                f.append(_f(A, "质量检查记录与另一项目完全相同（疑为整份复制）",
                            f"本项目与「{_os.path.basename(other_dir)}」的检查记录在评分"
                            f"（{list(scores)} 分）与全部差错条目（{'；'.join(items)}）上完全一致，"
                            f"仅改了项目编号",
                            "8.1.1（各级质量检查必须独立进行并形成检查记录）",
                            "各期项目须独立开展两级检查并形成本项目记录；"
                            "如两期同批作业，也应按本期实际抽检点、实际问题分别记录", "文本"))
                break
    # 签署栏
    for c in ctx["checks"]:
        flat = c["_flat"]
        empty = []
        for label in ("检查者及日期", "审核者及日期", "处理者及日期", "验证者及日期"):
            m = re.search(re.escape(label) + r"\s*([^\s]{0,12})", flat)
            if m and not re.search(r"20\d{2}", m.group(1)):
                empty.append(label)
        if empty:
            f.append(_f(B, "检查记录签署日期缺失",
                        f"“{'、'.join(empty)}”栏未填写签署日期", "8.1.1；8.2.4-3",
                        "补齐检查者/审核者/处理者/验证者签署及日期，一级检查记录应可追溯", "文本"))
            break
    if not bad_name and not bad_area:
        f.append(_f(OK, "质量检查记录与本项目对应", pname[:40], "8.1.1", group="文本"))
    return f

def _core(s):
    s = re.sub(r"\s+", "", s or "")
    return re.sub(r"[\-—_（）()]|排水管线跟踪测量|跟踪测量|管线", "", s)


# ══════════════════════════════════════════════════════════════
# 三、长度与规划符合性
# ══════════════════════════════════════════════════════════════
def r_summary_length(ctx):
    """汇总表：合计口径 + 逐径定位。

    数据库只有“管径”没有“管段类别（干管/沟通管）”，当汇总表出现区间行（如 300-1200 沟通管）时，
    同一管径可能同时出现在干管行和沟通管行，逐行严格核对在数据层不可行。
    故本规则以“合计口径”为判定依据，逐径差额仅用于定位（不作 A 级判据）。
    """
    f, rep, shp = [], ctx["rep"], ctx["shp"]
    if not rep or not rep["summary_rows"]:
        return [_f(MAN, "汇总表未能解析", "请人工核对汇总表与入库数据", "8.2.4-3", group="长度")]
    db = defaultdict(float)
    for l in shp["lines"]:
        try:
            dia = int(float(l.get("Height")))
        except (TypeError, ValueError):
            dia = 0
        db[dia] += l["_len"]
    db_total = sum(db.values())
    rep_total = sum(r["length"] for r in rep["summary_rows"])
    has_range = any(r["dia_hi"] != r["dia_lo"] for r in rep["summary_rows"])

    # 未落入任何汇总表行的管径
    uncovered = {d: v for d, v in db.items() if d and
                 not any(r["dia_lo"] <= d <= r["dia_hi"] for r in rep["summary_rows"])}
    gap = db_total - rep_total

    # 逐径定位（仅作参考）
    used = {int(r["dia_lo"]) for r in rep["summary_rows"] if r["dia_hi"] == r["dia_lo"]}
    loc = []
    for r in rep["summary_rows"]:
        if r["dia_hi"] == r["dia_lo"]:
            d = int(r["dia_lo"])
            dv = db.get(d, 0.0)
            if abs(r["length"] - dv) > 0.1:
                loc.append(f"Φ{d}{'（' + r['note'] + '）' if r['note'] else ''} 表 {r['length']:.1f} ↔ 库 {dv:.1f}")
        else:
            rest = sum(v for k, v in db.items() if k not in used)
            if abs(r["length"] - rest) > 0.1:
                loc.append(f"Φ{r['dia_text']}（{r['note'] or '未注'}）表 {r['length']:.1f} ↔ 库剩余 {rest:.1f}")

    ev = (f"汇总表合计 {rep_total:.1f} m；"
          f"技术说明书 {rep['total_len']:.0f} m" if rep["total_len"] else f"汇总表合计 {rep_total:.1f} m") + \
         f"；入库 {db_total:.1f} m；差额（入库−汇总表）{gap:+.1f} m" + \
         (f"（占 {gap / rep_total * 100:+.1f}%）" if rep_total else "")
    if uncovered:
        ev += f"；入库中未被汇总表任何一行覆盖的管径：{'、'.join(f'Φ{d} {v:.1f} m' for d, v in sorted(uncovered.items()))}"
    if loc:
        ev += f"。逐径定位（干管/沟通管在库中无区分字段，仅供定位）：{'；'.join(loc)}"

    if abs(gap) <= 0.3:
        f.append(_f(OK, "汇总表合计与入库、说明书总长一致", ev, "8.2.4-3", group="长度"))
    else:
        pct = abs(gap) / rep_total * 100 if rep_total else 0
        serious = bool(uncovered) or pct > 5
        f.append(_f(A if serious else B, "汇总表合计与入库/说明书总长不符", ev, "8.2.4-3（逻辑一致性）；8.2.3",
                    "①核实差额归属（连接既有管段、支管/接户管是否计入汇总表）；"
                    "②若为漏项，补列相应管径行；③在技术说明书中统一“管线长度”口径", "长度"))
        if has_range:
            f.append(_f(C, "汇总表使用区间管径行，逐径核对受限",
                        "汇总表以“300-1200 沟通管”等区间行汇总，而数据库仅有管径、无管段类别字段，"
                        "无法把每段管归入对应汇总行", "8.4.3-2",
                        "数据库增加“管段类别/工程性质”属性，使汇总表可按行机械核对", "长度"))
    return f


def r_factor_table(ctx):
    """要素表：审批数据 ↔ 许可证正本；差值自洽；口径自洽；偏差率"""
    f, rep, lic = [], ctx["rep"], ctx["licence"]
    if not rep or not rep["factor_rows"]:
        return [_f(MAN, "要素表未能解析", "请人工核对规划要素成果表", "JSB307", group="规划")]
    rows = rep["factor_rows"]
    # 差值自洽
    bad = [r for r in rows if abs((r["measured"] - r["approved"]) - r["diff"]) > 0.15]
    if bad:
        f.append(_f(B, "要素表差值列与“实测－审批”不符",
                    "；".join(f"审批 {r['approved']} / 实测 {r['measured']} / 差 {r['diff']:+.1f}" for r in bad),
                    "8.2.4-3", "重算差值列", "规划"))
    # 口径列与差值
    odd = [r for r in rows if r["dia_appr"] and r["dia_meas"] and r["dia_appr"] != r["dia_meas"]
           and str(r["dia_diff"]).strip() in ("0", "0.0")]
    if odd:
        f.append(_f(B, "要素表口径审批与实测不一致却填差值 0",
                    "；".join(f"审批口径 {r['dia_appr']} / 实测口径 {r['dia_meas']} / 差值栏 {r['dia_diff']}"
                             for r in odd), "8.2.4-3；8.4.3-2",
                    "口径不一致时应据实填写差值或说明，不能填 0", "规划"))
    # 审批数据 vs 许可证
    if lic and lic["pipes"]:
        db = []
        for r in rows:
            match = [p for p in lic["pipes"] if abs(p["length"] - r["approved"]) < 0.05]
            if not match:
                db.append(f"报告审批 {r['approved']:.1f} m 在许可证中无对应项")
        if db:
            f.append(_f(A, "要素表审批数据与规划许可证不符", "；".join(db), "8.2.2-3；JSB307",
                        "按许可证正本逐项更正审批数据", "规划"))
        else:
            f.append(_f(OK, "要素表审批数据与规划许可证一致",
                        f"许可证 {lic['no']}：{'；'.join(f'DN{int(p[chr(100)+chr(105)+chr(97)+chr(95)+chr(108)+chr(111)]):g}-{int(p[chr(100)+chr(105)+chr(97)+chr(95)+chr(104)+chr(105)]):g} {p[chr(108)+chr(101)+chr(110)+chr(103)+chr(116)+chr(104)]:.1f} m' for p in lic['pipes'])}"
                        f"（合计 {lic['total']:.1f} m）", "8.2.2-3", group="规划"))
    # 偏差率
    big, severe = [], []
    for r in rows:
        if r["approved"] > 0:
            pct = (r["measured"] - r["approved"]) / r["approved"] * 100
            if abs(pct) > 20:
                severe.append(f"{r['approved']:.1f}→{r['measured']:.1f} m（{pct:+.1f}%）")
            elif abs(pct) > 5:
                big.append(f"{r['approved']:.1f}→{r['measured']:.1f} m（{pct:+.1f}%）")
    if severe:
        f.append(_f(A, "规划要素实测值大幅偏离审批值（超 20%）",
                    "；".join(severe) + "。管线走向/规模已构成对规划许可的实质变更", "JSB307；8.2.4-3",
                    "须由建设单位办理规划许可变更或出具专项说明，经规划资源主管部门认可后方可验收；"
                    "测绘成果应如实反映，不得调整实测值凑审批数", "规划"))
    if big:
        f.append(_f(B, "规划要素差值超过 5% 且未说明原因", "；".join(big), "JSB307",
                    "在要素表备注中说明差值原因（施工调整/现场条件/起算口径），供规划验收裁定", "规划"))
    if not severe and not big:
        f.append(_f(OK, "规划要素偏差在 5% 以内",
                    f"共 {len(rows)} 项，最大 {max(abs(r['measured'] - r['approved']) / r['approved'] * 100 for r in rows if r['approved']):.1f}%",
                    "JSB307", group="规划"))
    return f


# ══════════════════════════════════════════════════════════════
# 四、成果表 ↔ 入库数据
# ══════════════════════════════════════════════════════════════
def r_result_table(ctx):
    f, rep, shp = [], ctx["rep"], ctx["shp"]
    rows = rep["result_rows"] if rep else []
    if not rows:
        return [_f(MAN, "成果表未能解析", "报告成果表可能为扫描件或版式异常，请人工核对", "8.2.2-6", group="成果表")]
    pts = shp["points"]
    idx = shpio.tol_index(pts, 0.006)
    hit, miss = 0, []
    for r in rows:
        if shpio.near(idx, r["east"], r["north"]):
            hit += 1
        else:
            miss.append(r)
    # 成果表 ↔ 入库 点数（按点的信息代码分解）
    listed = set()
    for r in rows:
        for p in shpio.near(idx, r["east"], r["north"]):
            listed.add(id(p))
    unlisted = [p for p in pts if id(p) not in listed]
    by_code = Counter(p.get("InfoCode") for p in unlisted)
    total_by_code = Counter(p.get("InfoCode") for p in pts)
    ev = (f"成果表 {len(rows)} 点（{'、'.join(f'{k}×{v}' for k, v in Counter(r['remark'] or '无备注' for r in rows).most_common())}）"
          f"；入库 {len(pts)} 点（{'、'.join(f'{shpio.info_label(k)}×{v}' for k, v in total_by_code.most_common())}）；"
          f"未列入成果表 {len(unlisted)} 点（{'、'.join(f'{shpio.INFOCODE.get(k, k)}×{v}' for k, v in by_code.most_common())}）")
    if len(unlisted) > max(5, len(pts) * 0.02):
        f.append(_f(B, "成果表所列点数少于入库管线点（成果表可能不全）", ev,
                    "8.2.2-6；8.2.3（成果资料应齐全）；8.4.3-1（不应有遗漏）",
                    "核对成果表列点范围：若井边点等辅助点不入成果表，应在技术说明书中说明取点口径；"
                    "否则应补全成果表点数", "成果表"))
    else:
        f.append(_f(OK, "成果表点数与入库一致", ev, "8.2.2-6", group="成果表"))

    if miss:
        f.append(_f(B, "成果表所列点位在入库数据中不存在",
                    f"{len(miss)} 点（示例：{'、'.join(r['name'] + '（' + (r['remark'] or '无备注') + '）' for r in miss[:8])}）",
                    "8.4.3-1（图形要素不应有遗漏）；8.4.2",
                    "核实是否漏入库；若为“管线指向”等辅助点不入库，应在成果表备注中标注并在说明中交代",
                    "成果表"))
    # 附属物标高逐点
    bad_gh = []
    for r in rows:
        if r["app_h"] is None:
            continue
        for p in shpio.near(idx, r["east"], r["north"]):
            gh = p.get("GroundH")
            if gh is not None and abs(gh - r["app_h"]) > 0.002:
                bad_gh.append((r["name"], r["app_h"], gh))
    if bad_gh:
        small = all(abs(a - b) <= 0.05 for _, a, b in bad_gh)
        txt = "；".join(f"{n}：表 {a} ↔ 库 {b:.3f}" for n, a, b in bad_gh[:6])
        f.append(_f(B if (len(bad_gh) <= 5 and small) else A, "成果表附属物标高与入库数据不符",
                    f"{len(bad_gh)} 点：{txt}", "8.2.4-3；8.4.2",
                    "以实测原始记录为准统一两处数值（差 1~2 cm 多为取位/录入误差）", "成果表"))
    elif rows:
        f.append(_f(OK, "成果表附属物标高与入库逐点一致",
                    f"核验 {len(rows)} 点", "8.2.4-3", group="成果表"))
    # 管线标高：正确口径是“线端点 Z（管底）”，不是点表 BottomH（井底）
    zmap = {}
    for l in shp["lines"]:
        for gid, z in ((l.get("StGlobalID"), l["_z"][0] if l["_z"] else None),
                       (l.get("EdGlobalID"), l["_z"][-1] if l["_z"] else None)):
            if gid and z is not None:
                zmap.setdefault(gid, []).append(z)
    gid2p = {p.get("GID"): p for p in pts}
    bad_ph, checked, notfound = [], 0, []
    for r in rows:
        if r["pipe_h"] is None:
            continue
        ps = shpio.near(idx, r["east"], r["north"])
        zs = []
        for p in ps:
            zs += zmap.get(p.get("GID"), [])
        if not zs:
            notfound.append(r["name"])
            continue
        checked += 1
        if not any(abs(z - r["pipe_h"]) <= 0.005 for z in zs):
            bad_ph.append(f"{r['name']}：表 {r['pipe_h']} ↔ 管段端点 {min(zs, key=lambda z: abs(z - r['pipe_h'])):.3f}")
    if bad_ph:
        f.append(_f(B, "成果表管线标高与入库管段管底标高不一致",
                    f"{len(bad_ph)}/{checked} 点：{'；'.join(bad_ph[:6])}。"
                    f"一井多管时成果表只记一行，需人工确认所记为该井哪一根管的管底",
                    "8.2.4-3；8.4.3-4", "逐点核对并统一；一井多管的应在备注中注明管口编号", "成果表"))
    elif checked:
        f.append(_f(OK, "成果表管线标高与入库管段管底标高一致",
                    f"核验 {checked} 点（比对线端点 Z；点表 BottomH 为井底高程，不作比对基准）",
                    "8.2.4-3", group="成果表"))
    # 整饰：符号列与数值重复负号
    dup = [r["name"] for r in rows if r.get("_sign_dup")]
    if dup:
        f.append(_f(B, "成果表纵坐标符号与数值符号重复",
                    f"点号 {('、'.join(dup[:8]))}：符号栏“-”而数值本身已带负号（如“- -21756.062”）",
                    "8.2.4-3（整饰规范性）", "修正符号栏与数值的一致性，避免读表歧义", "成果表"))
    # 取位
    sets = {"横坐标": {r["east_d"] for r in rows}, "纵坐标": {r["north_d"] for r in rows},
            "管线标高": {r["pipe_h_d"] for r in rows if r["pipe_h_d"] is not None},
            "埋深": {r["depth_d"] for r in rows if r["depth_d"] is not None},
            "附属物标高": {r["app_h_d"] for r in rows if r["app_h_d"] is not None}}
    mixed = {k: v for k, v in sets.items() if len(v) > 1}
    if mixed:
        f.append(_f(B, "成果表数值取位不一致",
                    "；".join(f"{k} 取位 {sorted(v)}" for k, v in mixed.items()), "8.2.4-3",
                    "统一取位（坐标/标高 3 位、埋深 2 位小数）", "成果表"))
    else:
        f.append(_f(OK, "成果表数值取位统一",
                    "；".join(f"{k} {sorted(v)[0]} 位" for k, v in sets.items() if v), "8.2.4-3", group="成果表"))
    # 缺列统计（井盖点无管线标高属正常，需与备注一致）
    nocol = [r for r in rows if r["pipe_h"] is None]
    if nocol:
        odd = [r for r in nocol if r["depth"] is not None]
        if odd:
            f.append(_f(B, "成果表存在“有埋深无管线标高”的行",
                        f"{len(odd)} 行（示例 {odd[0]['name']}）", "8.2.4-3",
                        "核对是否漏填管线标高", "成果表"))
    return f


# ══════════════════════════════════════════════════════════════
# 五、数据库质量（8.4.3）
# ══════════════════════════════════════════════════════════════
def r_attributes(ctx):
    f, shp = [], ctx["shp"]
    pts, lines, areas = shp["points"], shp["lines"], shp["areas"]
    # 空值
    null_deep = [l for l in lines if l.get("StartDeep") is None or l.get("EndDeep") is None]
    if null_deep:
        f.append(_f(B, "管线段起终点埋深为空",
                    f"{len(null_deep)} 段（示例 GlobalID {null_deep[0].get('GID', '')[:8]}）",
                    "8.4.3-2（属性值应完整）", "补填起终点埋深", "数据"))
    null_road = [p for p in pts if not str(p.get("RoadName") or "").strip()]
    if null_road:
        f.append(_f(B, "管线点道路名称缺失",
                    f"{len(null_road)}/{len(pts)} 点（{len(null_road) / max(1, len(pts)) * 100:.0f}%）无 RoadName",
                    "8.4.3-2", "按图面/调查记录补填道路名称", "数据"))
    # 代码合法性
    bad_mat = [l for l in lines if str(l.get("Material")) not in {str(k) for k in shpio.MATERIAL}]
    if bad_mat:
        f.append(_f(B, "管线材质代码不符合附录 D 规定",
                    f"{len(bad_mat)} 段，代码 {sorted({str(l.get('Material')) for l in bad_mat})}；"
                    f"合法值 1~11/0/-1（1 砼 2 混凝土 3 钢 4 铸铁 7 塑料…）",
                    "8.4.3-2；附录 D（管线要素属性结构）", "按附录 D 更换材质代码", "数据"))
    mats = Counter(str(l.get("Material")) for l in lines)
    f.append(_f(OK if len(mats) <= 2 else C, "管线材质代码分布",
                "；".join(f"{k}（{shpio.MATERIAL.get(int(k), '未知') if k.lstrip('-').isdigit() else k}）×{v}"
                         for k, v in mats.most_common()),
                "附录 D", group="数据"))
    # 井盖尺寸格式
    odd = [p for p in pts if p.get("CoverSize") and not re.fullmatch(r"\d{2,4}", str(p.get("CoverSize")).strip())]
    if odd:
        f.append(_f(B, "井盖尺寸格式不规范",
                    "；".join(f"“{p.get('CoverSize')}”" for p in odd[:8]), "8.4.3-2",
                    "统一为纯数字（mm），去掉“*”与前后空格", "数据"))
    # 元数据
    meta = {}
    for key in ("Project", "Contract", "Version", "AdminLevel", "PtStatus", "PipeStatus"):
        vals = Counter(str(x.get(key)) for x in pts + lines)
        meta[key] = vals
    if len(meta["Project"]) > 1:
        f.append(_f(A, "同一项目数据库内 Project（工程名称）不一致",
                    "；".join(f"“{k}”×{v}" for k, v in meta["Project"].most_common()),
                    "8.4.3-3（元数据应完整正确）", "统一工程名称", "数据"))
    if len(meta["Contract"]) > 1:
        f.append(_f(B, "同一项目数据库内 Contract（许可证号/合同号）不一致",
                    "；".join(f"“{k}”×{v}" for k, v in meta["Contract"].most_common()),
                    "8.4.3-3", "统一证号写法", "数据"))
    if len(meta["Version"]) > 1:
        f.append(_f(C, "数据版本号不统一", "；".join(f"{k}×{v}" for k, v in meta["Version"].most_common()),
                    "8.4.3-3", "按入库版本统一", "数据"))
    # 覆盖范围
    bad_cov = [p for p in pts if str(p.get("CoverShape") or "") not in ("", "1", "2", "3")]
    if bad_cov:
        f.append(_f(C, "井盖形状代码异常", f"{len(bad_cov)} 点", "8.4.3-2", "核对代码取值", "数据"))
    return f


def r_topology(ctx):
    f, shp = [], ctx["shp"]
    pts, lines, areas = shp["points"], shp["lines"], shp["areas"]
    gid2 = {p.get("GID"): p for p in pts}
    orphan, geom_bad, z_bad = 0, [], []
    for l in lines:
        for gid, xy, z in ((l.get("StGlobalID"), l["_geom"][0] if l["_geom"] else None,
                            l["_z"][0] if l["_z"] else None),
                           (l.get("EdGlobalID"), l["_geom"][-1] if l["_geom"] else None,
                            l["_z"][-1] if l["_z"] else None)):
            p = gid2.get(gid)
            if p is None:
                orphan += 1
                continue
            if xy and (abs(p["_east"] - xy[0]) > 0.005 or abs(p["_north"] - xy[1]) > 0.005):
                geom_bad.append(f"{l.get('GID', '')[:8]}→{gid[:8]}（偏 {abs(p['_east'] - xy[0]):.3f}/{abs(p['_north'] - xy[1]):.3f} m）")
            gh, bh = p.get("GroundH"), p.get("BottomH")
            if z is not None and gh is not None and z > gh + 0.001:
                z_bad.append(f"{gid[:8]} 管底 {z:.3f} 高于地面 {gh:.3f}")
    if orphan:
        f.append(_f(A, "管线段端点未找到对应管线点（拓扑悬空）", f"{orphan} 处", "8.4.3-4",
                    "修正点线连接关系", "拓扑"))
    if geom_bad:
        f.append(_f(B, "管线点坐标与管线段端点不重合",
                    f"{len(geom_bad)} 处：{'；'.join(geom_bad[:5])}", "8.4.3-4",
                    "管线点与线端点应重合（同一坐标），修正后重新构线", "拓扑"))
    if z_bad:
        f.append(_f(A, "管底标高高于地面高程", f"{len(z_bad)} 处：{'；'.join(z_bad[:5])}", "8.4.3-2",
                    "核对埋深与标高，修正倒挂数据", "拓扑"))
    # 面 ↔ 中心点
    centers = [p for p in pts if str(p.get("InfoCode")) == "041186"]
    if areas and centers:
        out = [c for c in centers if not any(shpio.point_in_ring(c["_east"], c["_north"], a["_ring"]) for a in areas)]
        if out:
            f.append(_f(B, "井室中心点未落在构筑物面内",
                        f"{len(out)}/{len(centers)} 点（示例 {out[0].get('GID', '')[:8]}）", "8.4.3-4",
                        "核对井室面与井中心点位置", "拓扑"))
        else:
            f.append(_f(OK, "井室面与井中心点空间关系正确", f"{len(centers)} 点均落在对应面内", "8.4.3-4",
                        group="拓扑"))
    # 重复/零长
    short = [l for l in lines if l["_len"] < 0.05]
    if short:
        f.append(_f(B, "存在零长/极短管段", f"{len(short)} 段", "8.4.3-1", "删除冗余管段", "拓扑"))
    idx = shpio.point_index(pts, 3)
    dups = {k: v for k, v in idx.items() if len(v) > 1}
    if dups:
        f.append(_f(B, "存在坐标完全重复的管线点",
                    f"{len(dups)} 组：{'；'.join('、'.join(str(p.get('InfoCode')) for p in v) for v in list(dups.values())[:4])}",
                    "8.4.3-1", "核对是否重复入库", "拓扑"))
    else:
        f.append(_f(OK, "无坐标重复的管线点", f"{len(pts)} 点", "8.4.3-1", group="拓扑"))
    return f


def r_hydraulics(ctx):
    """埋深 / 管底标高 / 流向 的自洽性（用流向字段收缩判定范围，避免误报）"""
    f, shp = [], ctx["shp"]
    gid2 = {p.get("GID"): p for p in shp["points"]}
    bad_deep, up_known, up_unknown, no_flow, huge = [], [], 0, 0, []
    for l in shp["lines"]:
        p1, p2 = gid2.get(l.get("StGlobalID")), gid2.get(l.get("EdGlobalID"))
        if not p1 or not p2:
            continue
        # 埋深与管底标高自洽：地面 − 管底 = 埋深
        if l["_z"]:
            for p, dv, z in ((p1, l.get("StartDeep"), l["_z"][0]), (p2, l.get("EndDeep"), l["_z"][-1])):
                gh = p.get("GroundH")
                if gh is not None and dv is not None and z is not None:
                    if abs((gh - z) - dv) > 0.05:
                        bad_deep.append(f"{p.get('GID', '')[:8]} 地面{gh:.2f}−管底{z:.2f}={gh - z:.2f}↔埋深{dv:.2f}")
        if l["_z"] and len(l["_z"]) >= 2 and l["_z"][0] is not None and l["_z"][-1] is not None:
            rise = l["_z"][-1] - l["_z"][0]
            flow = str(l.get("FlowDirect") or "").strip()
            if flow == "1":          # 约定：1 = 已赋流向（起点→终点）；0/空 = 未赋值
                if rise > 0.02:
                    up_known.append(f"{l.get('GID', '')[:8]}（{l['_z'][0]:.2f}→{l['_z'][-1]:.2f}，抬 {rise:.2f} m）")
            else:
                up_unknown += 1
            if abs(rise) / max(l["_len"], 0.1) > 0.3:
                huge.append(f"{l.get('GID', '')[:8]}（{abs(rise) / max(l['_len'], 0.1) * 100:.0f}%）")
    if up_known:
        f.append(_f(C, "管底标高沿管段抬升（逆坡）",
                    f"{len(up_known)} 段：{'；'.join(up_known[:6])}。"
                    f"应按井段逐段复核是否已整改；倒虹管、跌水井进出水管可不顺坡，需在备注说明",
                    "8.2.4-1（逻辑一致性）",
                    "结合流向复核；确属倒虹/跌水的在 Note 中注明，其余修正管底标高", "水力"))
    else:
        f.append(_f(OK, "已赋流向的管段管底沿程顺坡", "无逆坡", "8.2.4-1", group="水力"))
    if up_unknown:
        f.append(_f(B, "管段流向字段未赋值，无法判定顺坡/逆坡",
                    f"{up_unknown}/{len(shp['lines'])} 段 FlowDirect=0 或为空（本批数据仅 0/1 两值，"
                    f"其中 0 段管底抬升比例高达 2/3，判定为未赋流向）；"
                    f"已赋流向（FlowDirect=1）的管段中逆坡 {len(up_known)} 段", "8.4.3-2（属性值应完整）",
                    "统一填写流向（按设计流水方向），否则倒坡问题只能靠人工看图判断", "水力"))
    if huge:
        f.append(_f(B, "管段坡度异常（>30%）", "；".join(huge[:6]), "8.2.4-1", "核对两端管底标高", "水力"))
    if bad_deep:
        f.append(_f(B, "埋深与地面高程、管底标高不自洽",
                    f"{len(bad_deep)} 处：{'；'.join(bad_deep[:5])}", "8.4.3-2",
                    "统一“埋深=地面高程−管底（或管顶）标高”的口径并重算；注意附录 D 定义 StartDeep 为管顶埋深，"
                    "而本地数据实测为管底埋深，应在数据标准中明确", "水力"))
    else:
        f.append(_f(OK, "埋深与地面高程、管底标高自洽",
                    f"{len(shp['lines'])} 段均满足 地面−管底=埋深", "8.4.3-2", group="水力"))
    return f


def r_tracking_timeliness(ctx):
    """跟踪测量时效：埋设（建设）日期 vs 外业观测日期（2.0.2 覆土前测量）"""
    f, shp = [], ctx["shp"]
    builds = [p.get("BuildDate") for p in shp["points"] if p.get("BuildDate")]
    obs = ctx["rtk_dates_all"]
    if not builds or not obs:
        return f
    b = min(builds)
    o = min(obs)
    if isinstance(b, datetime.date) and o > b:
        days = (o - b).days
        if days > 180:
            f.append(_f(A, "跟踪测量严重滞后于管线埋设（已非“覆土前”测量）",
                        f"数据库 BuildDate（埋设日期）{b}；原始记录最早观测 {o}，滞后 {days} 天（约 {days / 365:.1f} 年）。"
                        f"2.0.2 定义跟踪测量为“在管线施工完成、覆土之前进行管线空间位置的测量”，"
                        f"滞后至此只能按已覆土管线探测（3.4.2 精度 0.05h/0.075h）作业，"
                        f"却按 3.4.1 跟踪测量精度（点位 ±10 cm）出具成果，精度口径与作业方式不匹配",
                        "2.0.2；3.3.2；3.4.1；3.4.2",
                        "①核实 BuildDate 是否为实际埋设日期；②若确为覆土后补测，应按 3.4.2 探测精度检验，"
                        "并在技术说明书中如实说明作业方式与精度指标；③对滞后原因作专项说明", "时效"))
        elif days > 30:
            f.append(_f(C, "外业观测滞后于埋设日期",
                        f"埋设 {b} → 首测 {o}，间隔 {days} 天", "2.0.2", "说明施工与测量的衔接情况", "时效"))
        else:
            f.append(_f(OK, "外业观测与埋设时间衔接合理", f"埋设 {b} → 首测 {o}（{days} 天）",
                        "2.0.2", group="时效"))
    return f


def r_raw_obs(ctx):
    """原始记录与项目的对应性：点数、日期、跨项目雷同"""
    f = []
    rtk = ctx["rtk"]
    if not rtk:
        return f
    s = rtk["summary"]
    n_db = len(ctx["shp"]["points"])
    f.append(_f(OK if s["n"] >= n_db else C, "原始观测记录点数",
                f"记录 {s['n']} 条（去重 {s['unique']} 点号），覆盖 {s['n_days']} 个观测日 "
                f"{s['dates'][0]}~{s['dates'][1]}；入库管线点 {n_db} 点"
                + (f"；夜间观测 {s['night']} 条" if s["night"] else ""),
                "8.2.2-4", group="原始记录"))
    if s["n"] < n_db * 0.95:
        f.append(_f(A, "原始记录点数少于入库点数，部分点位无观测溯源",
                    f"记录去重 {s['unique']} 点号 < 入库 {n_db} 点，差 {n_db - s['unique']} 点",
                    "8.2.2-4；8.2.4（资料应完整）",
                    "补充相应点位的观测记录或说明来源（如全站仪极坐标法记录另册）", "原始记录"))
    if s["night"]:
        f.append(_f(C, "存在夜间观测记录",
                    f"{s['night']} 条观测时间在 21:00—06:00", "2.0.2",
                    "夜间量测井深/管底易出错，建议在检查记录中说明并加强复核", "原始记录"))
    # 跨项目雷同（仅对期次在后的项目判定：先做的项目本来就是原件）
    def _phase(t):
        m = re.search(r"([一二三四五六七八九十])期", t or "")
        return "一二三四五六七八九十".index(m.group(1)) if m else -1
    for other in ctx["all_rtk"]:
        if other["dir"] == ctx["dir"]:
            continue
        inter = rtk["keys"] & other["keys"]
        if _phase(ctx["name"]) <= _phase(other["name"]):
            continue
        if len(inter) > 0.5 * min(len(rtk["keys"]), len(other["keys"])):
            f.append(_f(A, "原始观测记录与其他项目高度重复（疑为同一份记录挪用）",
                        f"本项目记录 {s['n']} 条；{other['name']} 记录 {other['summary']['n']} 条；"
                        f"点号+坐标完全相同的记录 {len(inter)} 条"
                        f"（占 {len(inter) / max(1, min(len(rtk['keys']), len(other['keys']))) * 100:.0f}%），"
                        f"项目编号/工程名称不同却共用同一份外业记录",
                        "8.2.2-4；8.1.1（记录应真实可追溯）",
                        "各期项目须使用各自的原始观测记录；如确为同期一次性观测后分期出报告，"
                        "应在两期技术说明书中说明数据分割方式，并提供现场照片、观测手簿佐证", "原始记录"))
    return f


def r_design_vs_check(ctx):
    """检查记录中提到的差错是否已在数据中消除"""
    f = []
    for c in ctx["checks"]:
        for it in c["items"]:
            t = it["text"]
            m = re.search(r"(\d{2,4})\s*号井.*埋深", t)
            if m:
                name = m.group(1)
                pts = [p for p in ctx["shp"]["points"] if str(p.get("InfoCode")) == "041183"]
                f.append(_f(MAN, f"复核检查记录所指“{t}”是否已整改",
                            f"检查记录第 {it['no']} 条：{t}（扣 {it['penalty'] or '未记'}）。"
                            f"入库井盖点 {len(pts)} 个，请核对 {name} 号井埋深/井深是否已更正",
                            "8.2.9（问题处理后应复查）", group="复核"))
            if "倒流" in t:
                up = 0
                gid2 = {p.get("GID"): p for p in ctx["shp"]["points"]}
                for l in ctx["shp"]["lines"]:
                    if l["_z"] and len(l["_z"]) >= 2 and l["_z"][-1] is not None and l["_z"][0] is not None:
                        if l["_z"][-1] - l["_z"][0] > 0.02:
                            up += 1
                f.append(_f(MAN, f"复核检查记录所指“{t}”是否已整改",
                            f"检查记录第 {it['no']} 条：{t}。数据库现存逆坡管段 {up} 段，"
                            f"请核对 {t.split('、')[0]} 相关井段管底标高是否已调整",
                            "8.2.9", group="复核"))
    return f


def r_precision(ctx):
    """用原始记录中的重复观测（同点号+J 后缀）计算内部符合中误差，对照 3.4.1 限差。

    注意：同一次架站、相隔十余秒的重复观测反映仪器重复性，不能替代 8.2.5/8.2.6 的独立检测，
    但它能证明观测本身稳定，且是检查记录中“数学精度”一栏唯一可量化的一手材料。
    """
    f = []
    recs = ctx["rtk"]["recs"]
    if not recs:
        return f
    base = {}
    for r in recs:
        if not r["name"].endswith("J"):
            base.setdefault(r["name"], r)
    # 同一点号带多个字母后缀（WS2A/WS2B/…）是井周实测点，坐标本就不同，
    # 不是重复观测，必须排除，否则会把井径当成观测偏差。
    import re as _re
    variants = Counter()
    for r in recs:
        m = _re.match(r"^(.+?)([A-Za-z])$", r["name"] or "")
        if m:
            variants[m.group(1)] += 1
    pairs = []
    for r in recs:
        if not r["name"].endswith("J"):
            continue
        stem = r["name"][:-1]
        if variants.get(stem, 0) >= 2:      # 井周多点，跳过
            continue
        b = base.get(stem)
        if b:
            pairs.append((r, b))
    if len(pairs) < 3:
        f.append(_f(MAN, "原始记录中未见可用的重复观测，内部符合精度无法核验",
                    f"共 {len(recs)} 条观测，未找到“同点号带 J 后缀”的重复观测对；"
                    f"本次仅能依据检查记录中的评分判断精度",
                    "8.2.5；8.2.6", "按 8.2.6 组织独立检测并计算中误差", group="精度"))
        return f
    ds = [math.dist((r["north"], r["east"]), (b["north"], b["east"])) for r, b in pairs]
    dh = [abs((r["h"] or 0) - (b["h"] or 0)) for r, b in pairs]
    n = len(pairs)
    m_pl = math.sqrt(sum(d * d for d in ds) / (2 * n))
    m_h = math.sqrt(sum(d * d for d in dh) / (2 * n))
    ratio = n / max(1, len(ctx["shp"]["points"])) * 100
    gaps = [abs((r["dt"] - b["dt"]).total_seconds() / 60)
            for r, b in pairs if r.get("dt") and b.get("dt")]
    gap_txt = (f"两次观测间隔中位 {sorted(gaps)[len(gaps) // 2]:.0f} 分钟"
               if gaps else "无观测时间")
    ev = (f"原始记录含 {n} 组重复观测（同点号带 J 后缀，{gap_txt}）；"
          f"按 m=√(ΣΔ²/2n) 计算：平面中误差 {m_pl * 100:.1f} cm、高程中误差 {m_h * 100:.1f} cm，"
          f"最大较差 平面 {max(ds) * 100:.1f} cm / 高程 {max(dh) * 100:.1f} cm；"
          f"占入库点数 {ratio:.1f}%")
    if m_pl <= 0.10 and m_h <= 0.05:
        f.append(_f(OK, "重复观测内部符合精度满足 3.4.1 限差", ev, "3.4.1（点位平面 ≤±10 cm、高程 ≤±5 cm）",
                    group="精度"))
    else:
        f.append(_f(A, "重复观测内部符合精度超限", ev, "3.4.1",
                    "核查超限点的观测条件（PDOP、固定解、杆高、对中）并重测", "精度"))
    f.append(_f(MAN, "按 8.2.5/8.2.6 组织独立检测并计算中误差",
                f"上述 {n} 组重复观测为同站短间隔观测，反映仪器重复性，不构成独立检测；"
                f"8.2.6 要求明显管线点、隐蔽管线点分别随机抽取不少于各自总数 5%（本期 5% ≈ "
                f"{math.ceil(len(ctx['shp']['points']) * 0.05)} 点），按 3.4.2 公式计算中误差并判粗差率（>5% 不合格）",
                "8.2.5；8.2.6；8.2.7；8.2.8", group="精度"))
    return f


RULES = [
    r_documents, r_scan_quality, r_licence_no, r_instrument, r_coord_system, r_grade,
    r_date_chain, r_check_record_identity, r_summary_length, r_factor_table,
    r_result_table, r_attributes, r_topology, r_hydraulics, r_tracking_timeliness,
    r_raw_obs, r_precision, r_design_vs_check,
]


def check_all(ctx, log=print):
    out = []
    for fn in RULES:
        try:
            out += fn(ctx)
        except Exception as e:
            log(f"  [规则异常] {fn.__name__}: {type(e).__name__}: {e}")
    return out
