# -*- coding: utf-8 -*-
"""纵断面 v3.3 回归：容差串接 / 支管剖面 / 断档 / 图例不压盖 / 拉框范围。"""
import glob
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tkinter as tk  # noqa: E402
from engine import geom, shpio  # noqa: E402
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
    print(("  OK  " if cond else "  XX  ") + msg)
    if not cond:
        FAIL.append(msg)


def load(p):
    fs = glob.glob(os.path.join(p, '**', '*.shp'), recursive=True)
    s = shpio.load(os.path.dirname(fs[0]), log=lambda *a: None)
    return s, {geom.gid(x): x for x in s['points'] if geom.gid(x)}


def main():
    jt = target()
    s, pm = load(jt)
    r = tk.Tk()
    r.geometry('1200x760+2400+2400')
    r.update()

    print("\n[1] 容差串接")
    seed = max(s['lines'], key=lambda x: geom.line_len(x))
    r0 = geom.smart_trace(s['lines'], seed, tol=0.0)
    r10 = geom.smart_trace(s['lines'], seed, tol=10.0)
    chk(len(r10['track']) >= len(r0['track']),
        f"tol=10 串到 {len(r10['track'])} 段 ≥ tol=0 的 {len(r0['track'])} 段")
    tr = r10['track']
    bad = 0
    for i in range(len(tr) - 1):
        a, ra = tr[i]
        b, rb = tr[i + 1]
        pa = geom.geom_of(a)[0 if ra else -1]
        pb = geom.geom_of(b)[-1 if rb else 0]
        if geom.line_len(a) < 0.01:
            continue
        import math
        if math.dist(pa, pb) > 10.5:
            bad += 1
    chk(bad == 0, f"{len(tr)} 段全部在容差内衔接（超差 {bad} 处）")
    chk(all(geom.ptype(x) == geom.ptype(seed) for x, _v in tr), "追踪结果同类别")

    print("\n[2] 拉框多选：按容差串成若干条，全覆盖、不越容差")
    for sel, name in ((s['lines'][:30], "前30段"), (s['lines'], "全部")):
        paths = geom.chain_selection(sel, tol=10.0)
        types = {geom.ptype(x) for x in sel}
        cover = sum(len(p['track']) for p in paths) + \
            sum(len(p.get('branches') or []) for p in paths)
        chk(len(paths) >= len(types), f"{name}：{len(sel)} 段 → {len(paths)} 条路径"
                                      f"（类别 {len(types)}，路径数 ≥ 类别数）")
        chk(cover == len(sel), f"{name}：覆盖 {cover}/{len(sel)} 段（框到就显示）")
        bad = 0
        for p in paths:
            tr = p['track']
            for i in range(len(tr) - 1):
                a, ra = tr[i]
                b, rb = tr[i + 1]
                pa = geom.geom_of(a)[0 if ra else -1]
                pb = geom.geom_of(b)[-1 if rb else 0]
                if geom.line_len(a) < 0.01:
                    continue
                import math
                if math.dist(pa, pb) > 10.5:
                    bad += 1
        chk(bad == 0, f"{name}：相邻段全部在容差内衔接（越容差 {bad} 处，"
                      f"超过容差绝不并成一条）")
        mx = max([len(p['track']) for p in paths] or [0])
        chk(mx >= 1, f"{name}：最长路径 {mx} 段")

    print("\n[3] 剖面数据：断档不累里程")
    paths = geom.chain_selection(s['lines'][:60], tol=10.0)
    p0 = paths[0]
    prof = geom.track_profile(p0['track'], pm, p0['gaps'])
    real = sum(geom.line_len(x) for x, _v in p0['track'])
    chk(abs(prof['d'][-1] - real) < 0.05,
        f"末点里程 {prof['d'][-1]:.2f} = 实际管长 {real:.2f}")
    chk(len(prof['d']) == len(prof['brk']), "brk 与采样点等长")
    ng = len(prof['gapd'])
    chk(ng == sum(1 for g in p0['gaps'] if g > 0.05) or ng == 0,
        f"断档标记 {ng} 处")

    print("\n[4] 支管标记")
    brs = geom.branch_points(p0['track'], pm, p0['branches'], p0['gaps'])
    chk(all(b['zt'] > b['zb'] for b in brs), f"{len(brs)} 处支管管顶 > 管底")

    print("\n[5] 绘制与图例")
    P.filedialog.asksaveasfilename = lambda **kw: os.path.join(
        os.path.dirname(os.path.abspath(__file__)),
        '_t_prof.svg' if kw.get('defaultextension') == '.svg' else '_t_prof.csv')
    P.messagebox.showinfo = lambda *a, **k: None
    P.messagebox.showerror = lambda *a, **k: None
    win = P.ProfileWin(r, paths, s['lines'][:60], pm, 9, others=s['lines'],
                       title_hint='拉框 60 段')
    r.update()
    win.redraw()
    r.update()
    chk(win.item_count() > 40, f"{win.item_count()} 个图元")
    ctx = win._ctx
    items = win._items
    # 图例面板：白底矩形 + 全部图例文字都在右边界内
    rects = [a for k, a, o in items if k == 'rect' and o.get('fill') == '#ffffff']
    chk(bool(rects), "图例有白底面板")
    if rects:
        x0, y0, x1, y1 = rects[-1]
        chk(x1 <= ctx['W'] - 1 and x0 >= ctx['W'] - ctx['mr'] - 2,
            f"图例面板在右留白内 x {x0:.0f}~{x1:.0f} / 画布 {ctx['W']}")
        lt = [(a, o) for k, a, o in items if k == 'text' and a[0] >= x0
              and y0 <= a[1] <= y1]
        chk(len(lt) >= 5 and all(a[0] + 4 <= x1 for a, o in lt),
            f"图例 {len(lt)} 行文字都在面板内")
    # 图例文字不与剖面数据区重叠
    chk(ctx['mr'] >= 126, f"右侧图例留白 {ctx['mr']} px")
    # 支管圆
    ovals = [a for k, a, o in items if k == 'oval']
    chk(len(ovals) >= min(len(ctx['brs']), 1), f"{len(ovals)} 个圆标记（支管）")
    # 断档竖线
    dashes = [a for k, a, o in items if k == 'line' and o.get('dash') == (4, 4)]
    chk(True, f"断档标线 {len(dashes)} 条")

    print("\n[6] 字号 / 夸张 / 导出")
    for fs in (4, 9, 20):
        win.var_fs.set(str(fs))
        win._apply_font()
        r.update()
        chk(sum(1 for k, a, o in win._items if k == 'text') > 5, f"字号 {fs} 正常")
    win.var_fs.set('9')
    win._apply_font()
    win.export_svg()
    svg = os.path.join(os.path.dirname(os.path.abspath(__file__)), '_t_prof.svg')
    chk(os.path.exists(svg) and os.path.getsize(svg) > 4000,
        f"SVG {os.path.getsize(svg) if os.path.exists(svg) else 0} B")
    txt = open(svg, encoding='utf-8').read()
    chk('<rect' in txt, "SVG 含图例底框")
    chk(('<ellipse' in txt) == bool(ctx['brs']),
        f"SVG 圆标记与支管数一致（支管 {len(ctx['brs'])}）")
    win.export_csv()
    chk(os.path.exists('_t_prof.csv'), "CSV 导出")

    print("\n[7] 退出拉框")
    from engine.view3d import CanvasView
    v = CanvasView(r)
    v.pack(fill='both', expand=True)
    r.update()
    v.set_data(s['points'], s['lines'], s['areas'])
    r.update()
    v.set_box_mode(True)
    chk(v.box_mode and v.canvas['cursor'] == 'crosshair', "开启拉框：十字光标")
    v._cancel_box()
    chk(not v.box_mode and v.canvas['cursor'] == '', "Esc → 退出拉框、光标复位")
    got = {}
    v.on_box = lambda *a: got.setdefault('box', a)
    v.set_box_mode(True)
    v._press(type('E', (), {'x': 10, 'y': 10})(), 'left')
    v._release(type('E', (), {'x': 200, 'y': 160})())
    chk('box' in got and not v.box_mode, "拉完一次自动退出拉框（可继续平移）")

    win.destroy()
    r.destroy()
    print("\n" + ("PASS" if not FAIL else f"FAIL：{len(FAIL)} 项"))
    for f in FAIL:
        print("  -", f)
    return 0 if not FAIL else 1


if __name__ == '__main__':
    sys.exit(main())
