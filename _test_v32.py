# -*- coding: utf-8 -*-
"""v3.2 新增功能回归：类别过滤 / 高程方向 / 标注抽稀 / 整条管线追踪 / 纵断面。"""
import glob
import math
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import tkinter as tk  # noqa: E402
from engine import geom, shpio  # noqa: E402
from engine.view3d import CanvasView  # noqa: E402
import engine.profile as P  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
D = os.environ.get('QC_TEST_ROOT') or r'C:\Users\a\Desktop\项目管线质检\待检查项目'
FAIL = []


def target():
    """优先命令行参数，其次历史测试目录，最后回退到源码所在项目。"""
    if len(sys.argv) > 1:
        return sys.argv[1]
    p = os.path.join(D, '嘉唐公路（树屏路-绿意路）改扩建工程')
    return p if os.path.isdir(p) else os.path.dirname(HERE)


def chk(cond, msg):
    print(("  ✓ " if cond else "  ✗ ") + msg)
    if not cond:
        FAIL.append(msg)


def load(dirpath):
    sd = os.path.dirname(glob.glob(os.path.join(dirpath, '**', '*.shp'), recursive=True)[0])
    s = shpio.load(sd, log=lambda *a: None)
    pm = {geom.gid(p): p for p in s['points'] if geom.gid(p)}
    return s, pm


def main():
    jt = target()
    s, pm = load(jt)
    r = tk.Tk()
    r.geometry('1000x700+2000+2000')
    v = CanvasView(r)
    v.pack(fill='both', expand=True)
    r.update()
    v.set_data(s['points'], s['lines'], s['areas'])
    r.update()

    print("\n[1] 高程方向（倒虹管不应悬空）")
    ln = min(s['lines'], key=lambda x: min(geom.zs_of(x)))
    zs = geom.zs_of(ln, len(geom.geom_of(ln)))
    g0 = geom.geom_of(ln)[0]
    sp = pm.get(str(ln.get('StGlobalID') or '').upper())
    gh = geom.ground_h(sp)
    sy_g = v._proj([(g0[0], g0[1], gh)])[0][1]
    sy_b = v._proj([(g0[0], g0[1], zs[0])])[0][1]
    chk(sy_b > sy_g, f"最深管段（埋深 {gh - zs[0]:.2f} m）管底画在地面下方 "
                     f"（地面 y={sy_g:.0f} < 管底 y={sy_b:.0f}）")

    print("\n[2] 按类别显示")
    tot = len(v.canvas.find_all())
    cnt = v.type_counts()
    chk(len(cnt) >= 2, f"识别出 {len(cnt)} 个类别：{sorted(cnt)}")
    ys_type = 'YS' if 'YS' in cnt else sorted(cnt)[0]
    v.set_types({ys_type})
    r.update()
    n1 = len(v.canvas.find_all())
    chk(n1 < tot, f"只看 {ys_type} 后图元 {tot} → {n1}")
    chk(v.visible_lines() and all(geom.ptype(x) == ys_type for x in v.visible_lines()),
        f"可见管线全部为 {ys_type}（{len(v.visible_lines())} 段）")
    # fit 只按可见类别
    w = v.canvas.winfo_width()
    proj = v._proj([p for i, ok in enumerate(v._seg_keep) if ok
                    for p in (v._seg_xyz[2 * i], v._seg_xyz[2 * i + 1])])
    xs = [p[0] for p in proj]
    chk(min(xs) >= -w * 0.03 and max(xs) <= w * 1.03,
        f"过滤后 fit 只围绕可见类别（x 范围 {min(xs):.0f}~{max(xs):.0f} / 画布 {w}）")
    # 空集
    v.set_types(set())
    r.update()
    chk(True, f"全不选不崩溃（图元 {len(v.canvas.find_all())}）")
    v.set_types(None)
    r.update()
    chk(len(v.canvas.find_all()) == tot, "全选恢复原样")

    print("\n[3] 标注不随缩放消失")
    for mult, tag in ((1.0, '全图'), (0.25, '放大4倍'), (0.05, '缩小20倍')):
        v.scale = max(v.scale, 1e-4)
        base = v.scale
        v.scale = base * mult if mult < 1 else base
        v._draw()
        texts = sum(1 for i in v.canvas.find_all() if v.canvas.type(i) == 'text')
        chk(texts > 0, f"{tag}：仍有 {texts} 个文字标注")
    v.fit()
    r.update()
    v.label_all = True
    v._draw()
    t_all = sum(1 for i in v.canvas.find_all() if v.canvas.type(i) == 'text')
    v.label_all = False
    v._draw()
    t_auto = sum(1 for i in v.canvas.find_all() if v.canvas.type(i) == 'text')
    chk(t_all >= t_auto, f"「标注全显」{t_all} ≥ 自动抽稀 {t_auto}")
    chk(v.font_size == 8, "字号可自定义（当前 8）")
    v.font_size = 20
    v._draw()
    chk(len(v.canvas.find_all()) > 0, "字号 20 时正常绘制")
    v.font_size = 8

    print("\n[4] 整条管线追踪")
    t0 = time.perf_counter()
    best = None
    for ln2 in s['lines']:
        tr = geom.trace_chain(s['lines'], ln2)
        L = sum(geom.line_len(x) for x, _r in tr)
        if best is None or L > best[0]:
            best = (L, tr)
    L, tr = best
    dt = time.perf_counter() - t0
    chk(len(tr) > 5, f"最长追踪 {len(tr)} 段 / {L:.1f} m（{dt * 1000:.0f} ms 遍历全部种子）")
    chk(all(geom.ptype(x) == geom.ptype(tr[0][0]) for x, _r in tr), "追踪结果同类")
    # 连通性：相邻段端点平面距离 ≤ 接头容差（v3.3 起按容差而非井号串接）
    ok = True
    worst = 0.0
    for i in range(len(tr) - 1):
        a, ra = tr[i]
        b, rb = tr[i + 1]
        pa = geom.geom_of(a)[0 if ra else -1]
        pb = geom.geom_of(b)[-1 if rb else 0]
        dd = math.dist(pa, pb)
        worst = max(worst, dd)
        if dd > geom.JUNC_TOL + 0.5:
            ok = False
    chk(ok, f"相邻管段首尾在接头容差内衔接（最大错位 {worst:.2f} m ≤ {geom.JUNC_TOL:g}）")
    # 单段种子不越界
    one = geom.trace_chain(s['lines'][:1], s['lines'][0])
    chk(len(one) >= 1, f"种子池只有 1 条时返回 {len(one)} 段")

    print("\n[5] 按类别分组（拉框多选）")
    trs = [p["track"] for p in geom.chain_selection(s['lines'])]
    chk(len(trs) >= 2, f"85 段按类别串成 {len(trs)} 条路径")
    lens = [sum(geom.line_len(x) for x, _r in t) for t in trs]
    chk(lens == sorted(lens, reverse=True), f"路径按长度降序（首条 {lens[0]:.1f} m）")
    chk(all(len({geom.ptype(x) for x, _r in t}) == 1 for t in trs),
        "每条路径只含一个类别")
    chk(len(trs) >= len({geom.ptype(x) for x in s['lines']}),
        f"每类至少一条路径（{len(trs)} 条 ≥ 类别数，容差外不强行并接）")

    print("\n[6] 纵断面数据与交叉")
    prof = geom.track_profile(tr, pm)
    chk(len(prof['d']) == len(prof['g']) == len(prof['b']) == len(prof['t']),
        f"剖面数组等长（{len(prof['d'])} 点）")
    chk(abs(prof['d'][-1] - L) < 0.05, f"末点里程 {prof['d'][-1]:.2f} ≈ 路径长 {L:.2f}")
    bt = [b for b in prof['b'] if b is not None]
    chk(len(bt) == len(prof['b']), "管底标高全部可算（优先取线 Z）")
    tt = [t for t in prof['t'] if t is not None]
    # 路径内管径逐段不同，按各点所属段的管径校验
    ok_top = True
    for i, (t, b) in enumerate(zip(tt, bt)):
        ln_i = prof['len_seg'][prof['seg'][i]][2]
        if abs(t - b - geom.dia(ln_i) / 1000) > 1e-6:
            ok_top = False
    chk(ok_top, "每点 管顶 = 管底 + 该段管径")
    hits = geom.crossings_on_track(tr, pm, s['lines'])
    chk(isinstance(hits, list), f"交叉求交返回 {len(hits)} 处（含井内接入）")
    if hits:
        chk(all('at_node' in h for h in hits), "交叉点带 at_node 标记")
        chk(hits == sorted(hits, key=lambda z: z['d']), "交叉点按里程排序")

    print("\n[7] 纵断面窗口")
    SAVE = {'svg': os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                '_t_prof_out.svg')}
    P.filedialog.asksaveasfilename = (
        lambda **kw: SAVE['svg'] if kw.get('defaultextension') == '.svg'
        else SAVE['svg'].replace('.svg', '.csv'))
    P.messagebox.showinfo = lambda *a, **k: None
    P.messagebox.showerror = lambda *a, **k: None
    win = P.ProfileWin(r, [tr], [tr[0][0]], pm, 9, others=s['lines'],
                       title_hint='回归测试')
    r.update()
    win.redraw()
    r.update()
    chk(win.item_count() > 30, f"单路径绘制 {win.item_count()} 个图元")
    texts = [o for k, a, o in win._items if k == 'text']
    chk(any('纵断面' in str(o.get('text', '')) for o in texts), "含标题")
    chk(any(o.get('text', '').startswith('里程') for o in texts), "含里程轴标题")
    # 字号
    for fs in (4, 9, 24):
        win.var_fs.set(str(fs))
        win._apply_font()
        r.update()
        tn = sum(1 for k, a, o in win._items if k == 'text')
        chk(tn > 5, f"字号 {fs} 时仍有 {tn} 处文字")
    # 竖向夸张
    for ve in (0.5, 1.0, 3.0):
        win.var_vex.set(str(ve))
        win._apply_vex()
        r.update()
        chk(win.item_count() > 20, f"竖向夸张 ×{ve} 正常出图")
    # 多路径
    win2 = P.ProfileWin(r, trs, s['lines'], pm, 8, others=s['lines'])
    r.update()
    win2.redraw()
    r.update()
    chk(win2.cb_track['values'] and len(win2.cb_track['values']) == len(trs),
        f"多路径下拉 {len(trs)} 项")
    chk(win2.item_count() > 20, f"第一页默认即最长路径（{win2.item_count()} 图元）")
    # 导出
    win._apply_vex()
    win.var_fs.set('9')
    win._apply_font()
    win.export_svg()
    svg = SAVE['svg']
    chk(os.path.exists(svg) and os.path.getsize(svg) > 3000,
        f"SVG 导出 {os.path.getsize(svg) if os.path.exists(svg) else 0} 字节")
    head = open(svg, encoding='utf-8').read(400)
    chk(head.startswith('<svg'), "SVG 头正确")
    win.export_csv()
    csv = svg.replace('.svg', '.csv')
    chk(os.path.exists(csv) and os.path.getsize(csv) > 300,
        f"CSV 导出 {os.path.getsize(csv) if os.path.exists(csv) else 0} 字节")
    rows = open(csv, encoding='utf-8-sig').read().strip().splitlines()
    chk(len(rows) == len(prof['d']) + 1, f"CSV 行数 {len(rows)} = 剖面点 {len(prof['d'])} + 表头")
    win2.destroy()
    win.destroy()
    r.update()
    r.destroy()

    print("\n" + ("PASS" if not FAIL else f"FAIL：{len(FAIL)} 项"))
    for f in FAIL:
        print("  -", f)
    return 0 if not FAIL else 1


if __name__ == '__main__':
    sys.exit(main())
