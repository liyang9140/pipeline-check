# -*- coding: utf-8 -*-
"""GXGC 数据库编辑（v3.18）

设计原则：**只改要素，不改库结构。**
  · 回写时按原 .shp 的 shapeType（POINTZ/POLYLINEZ/POLYGONZ）、原字段名/类型/宽度/
    小数位、原编码（GBK）、原 .prj/.cpg 逐项还原；只重写 .shp/.shx/.dbf 三件套，
    其余文件（.mdb/.prj/.cpg/.xml/.zip）一个字节都不动。
  · 写前自动整目录备份到 `_编辑备份_<时间戳>/`；先写临时目录、全部成功后再覆盖，
    中途失败原文件仍完好。
  · .mdb 不改写（Access 属性表另有用途，写它风险高）；界面与日志会明确提示。

要素唯一键 `_oid = 文件名|记录序号`，界面选择、删除、撤销都以它为准；
保存后重新编号并把选中项映射到新 oid，用户看着「选中的还是那几个」。
"""
import copy
import csv
import datetime
import os
import shutil
import uuid

import shapefile

from . import geom, shpio

# 写回时按 shapeType 数值判断怎么写（与原库严格一致）
_ZPOINT, _ZLINE, _ZPOLY = 11, 13, 15
_ZMPOINT, _ZMLINE, _ZMPOLY = 21, 23, 25
_KIND_NAME = {"point": "点", "line": "线", "area": "面"}
_BACKUP_PREFIX = "_编辑备份_"


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _field_size(f):
    return f.size or (50 if str(f.field_type) == "C" else 18)


class Store:
    """一个 GXGC 数据库目录的可编辑视图。"""

    def __init__(self, folder, log=print):
        self.folder = os.path.abspath(folder or "")
        self.log = log
        self.files = {}          # 文件名 → {shapeType, fields, kind}
        self.items = []          # 全部要素（含已删除，用于撤销）
        self._undo = []
        self._load()

    # ────────────────── 加载 ──────────────────
    def _load(self):
        self.items = []
        self.files = {}
        data = shpio.load(self.folder, log=lambda *a: None)
        cnt = {}
        for coll in (data["points"], data["lines"], data["areas"]):
            for it in coll:
                fn = it.get("_shp") or ""
                i = cnt.get(fn, 0)
                cnt[fn] = i + 1
                it["_oid"] = f"{fn}|{i}"
                it["_idx"] = i
                it["_new"] = False
                it["_deleted"] = False
                self.items.append(it)
        # 文件级元信息（回写用）
        for fn in sorted(os.listdir(self.folder)) if os.path.isdir(self.folder) else []:
            if not fn.lower().endswith(".shp"):
                continue
            p = os.path.join(self.folder, fn)
            try:
                r = shapefile.Reader(p, encoding="gbk", encodingErrors="replace")
            except Exception:  # noqa: BLE001
                continue
            try:
                self.files[fn] = {
                    "shapeType": int(r.shapeType),
                    "fields": list(r.fields[1:]),
                    "kind": shpio.geom_kind(r, fn),
                }
            finally:
                r.close()
        if data.get("errors"):
            self.log(f"数据库读取告警：{len(data['errors'])} 个文件（{data['errors'][0]}）")
        self.log(f"数据库载入：{self.n_alive()} 个要素 / {len(self.files)} 个 SHP")

    def reload(self):
        self._load()

    # ────────────────── 查询 ──────────────────
    def alive(self):
        return [it for it in self.items if not it["_deleted"]]

    def n_alive(self, kind=None):
        return len([it for it in self.alive()
                    if kind is None or it.get("_kind") == kind])

    def get(self, oid):
        return next((it for it in self.items if it["_oid"] == oid), None)

    def of_kind(self, kind):
        return [it for it in self.alive() if it.get("_kind") == kind]

    def stats(self):
        return {k: self.n_alive(k) for k in ("point", "line", "area")}

    def dirty(self):
        return bool(self._undo)

    # ────────────────── 编辑 ──────────────────
    def _snap(self, label):
        self._undo.append((label, copy.deepcopy(self.items)))
        if len(self._undo) > 12:
            self._undo.pop(0)

    def undo(self):
        if not self._undo:
            return None
        label, items = self._undo.pop()
        self.items = items
        return label

    def update(self, oid, fields=None, geo=None):
        """改属性 / 改几何。fields 只覆盖给出的键；几何按要素类型处理。"""
        it = self.get(oid)
        if not it:
            return False
        self._snap("改属性" if fields else "改几何")
        if fields:
            for k, v in fields.items():
                if k.startswith("_"):
                    continue
                it[k] = v
        if geo:
            kind = it.get("_kind")
            if kind == "point":
                if "east" in geo:
                    it["_east"] = float(geo["east"])
                if "north" in geo:
                    it["_north"] = float(geo["north"])
                if "z" in geo:
                    it["_z"] = _num(geo["z"])
                # GXGC 点表：X 字段=北坐标，Y 字段=东坐标（与几何 (东,北) 相反）
                if "X" in it:
                    it["X"] = round(it["_north"], 3)
                if "Y" in it:
                    it["Y"] = round(it["_east"], 3)
            elif kind == "line":
                if "geom" in geo and geo["geom"] and len(geo["geom"]) >= 2:
                    it["_geom"] = [tuple(map(float, p)) for p in geo["geom"]]
                if "z" in geo and geo["z"]:
                    it["_z"] = [_num(z) for z in geo["z"]]
                it["_len"] = sum(
                    ((it["_geom"][i + 1][0] - it["_geom"][i][0]) ** 2
                     + (it["_geom"][i + 1][1] - it["_geom"][i][1]) ** 2) ** 0.5
                    for i in range(len(it.get("_geom") or []) - 1))
            elif kind == "area":
                if "ring" in geo and geo["ring"] and len(geo["ring"]) >= 3:
                    it["_ring"] = [tuple(map(float, p)) for p in geo["ring"]]
                if "z" in geo and geo["z"]:
                    it["_z"] = [_num(z) for z in geo["z"]]
        return True

    def delete(self, oids):
        n = 0
        for oid in oids:
            it = self.get(oid)
            if it and not it["_deleted"]:
                if n == 0:
                    self._snap("删除")
                it["_deleted"] = True
                n += 1
        return n

    def undelete_all(self):
        n = sum(1 for it in self.items if it["_deleted"])
        if n:
            self._snap("恢复")
            for it in self.items:
                it["_deleted"] = False
        return n

    def duplicate(self, oids, dx=0.30, dy=0.30):
        """复制选中要素（整体平移，便于用户马上拖到正确位置）。"""
        src = [self.get(o) for o in oids]
        src = [it for it in src if it]
        if not src:
            return []
        self._snap("复制")
        made = []
        for it in src:
            q = copy.deepcopy(it)
            q["_new"] = True
            q["_deleted"] = False
            kind = q.get("_kind")
            # 复制件必须有新的 GID：GXGC 用 GID 关联线端点，两条同 GID 会让
            # 质检与 CAD 都认错；顺带清掉内存井号，免得两行看着一模一样
            for k in ("GID", "GlobalID"):
                if k in q and str(q.get(k) or "").strip():
                    q[k] = "{%s}" % uuid.uuid4()
            for k in ("Name", "_name"):
                q.pop(k, None)
            if kind == "point":
                q["_east"] += dx
                q["_north"] += dy
                if "X" in q:
                    q["X"] = round(q["_north"], 3)
                if "Y" in q:
                    q["Y"] = round(q["_east"], 3)
            elif kind == "line":
                q["_geom"] = [(p[0] + dx, p[1] + dy) for p in (q.get("_geom") or [])]
            elif kind == "area":
                q["_ring"] = [(p[0] + dx, p[1] + dy) for p in (q.get("_ring") or [])]
            q["_oid"] = self._new_oid()
            q["_idx"] = 10 ** 6
            self.items.append(q)
            made.append(q)
        self._renumber(new_only=True)
        return [q["_oid"] for q in made]

    _seq = 0

    @classmethod
    def _new_oid(cls):
        cls._seq += 1
        return f"new|{os.getpid()}-{cls._seq}"

    def _target_shp(self, kind, prefer=None):
        """新增要素写到哪个文件：沿用同类型已有要素的文件，否则第一个同类文件。"""
        if prefer and prefer in self.files:
            return prefer
        for fn, meta in self.files.items():
            if meta["kind"] == kind:
                return fn
        return None

    def _default_fields(self, fn):
        out = {}
        for f in self.files.get(fn, {}).get("fields", []):
            out[f.name] = "" if str(f.field_type) in ("C", "D") else 0.0
        return out

    def add_point(self, east, north, z=None, prefer=None, fields=None):
        fn = self._target_shp("point", prefer)
        if not fn:
            return None
        self._snap("新增点")
        it = self._default_fields(fn)
        it.update({"_shp": fn, "_kind": "point", "_east": float(east),
                   "_north": float(north), "_z": _num(z), "_new": True,
                   "_deleted": False, "_oid": self._new_oid(), "_idx": 10 ** 6})
        for k, v in (fields or {}).items():
            if not k.startswith("_"):
                it[k] = v
        if "X" in it:
            it["X"] = round(it["_north"], 3)
            it["Y"] = round(it["_east"], 3)
        if "GID" in it and not str(it.get("GID") or "").strip():
            it["GID"] = "{" + datetime.datetime.now().strftime("%Y%m%d%H%M%S%f") + "}"
        self.items.append(it)
        self._renumber(new_only=True)
        return it["_oid"]

    def add_line(self, p0, p1, z0=None, z1=None, prefer=None, fields=None):
        fn = self._target_shp("line", prefer)
        if not fn:
            return None
        self._snap("新增线")
        it = self._default_fields(fn)
        it.update({"_shp": fn, "_kind": "line",
                   "_geom": [(float(p0[0]), float(p0[1])),
                             (float(p1[0]), float(p1[1]))],
                   "_z": [_num(z0), _num(z1)], "_new": True, "_deleted": False,
                   "_oid": self._new_oid(), "_idx": 10 ** 6, "_len": 0.0})
        for k, v in (fields or {}).items():
            if not k.startswith("_"):
                it[k] = v
        self.items.append(it)
        self._renumber(new_only=True)
        return it["_oid"]

    def _renumber(self, new_only=False):
        """重排 oid：原要素按 _idx 保持顺序，新增排在后面。"""
        by_fn = {}
        for it in self.items:
            by_fn.setdefault(it.get("_shp") or "", []).append(it)
        for fn, lst in by_fn.items():
            lst.sort(key=lambda x: (1 if x.get("_new") else 0, x.get("_idx", 0)))
            for i, it in enumerate(lst):
                if new_only and not it.get("_new"):
                    continue
                it["_idx"] = i
                it["_oid"] = f"{fn}|{i}"

    # ────────────────── 写回 ──────────────────
    def _write_dir(self, target, items):
        """把 items 按原文件结构写到 target 目录。"""
        os.makedirs(target, exist_ok=True)
        written = []
        for fn, meta in self.files.items():
            sel = [it for it in items
                   if (it.get("_shp") or "") == fn and not it.get("_deleted")]
            sel.sort(key=lambda x: (1 if x.get("_new") else 0, x.get("_idx", 0)))
            path = os.path.join(target, fn)
            st = meta["shapeType"]
            base = st % 10
            w = shapefile.Writer(target=path, shapeType=st, encoding="gbk")
            for f in meta["fields"]:
                try:
                    w.field(f.name, str(f.field_type), _field_size(f), f.decimal)
                except Exception:  # noqa: BLE001
                    w.field(f.name, "C", 50, 0)
            for it in sel:
                try:
                    self._write_shape(w, base, st, it)
                except Exception as e:  # noqa: BLE001
                    self.log(f"[跳过一条 {_KIND_NAME.get(it.get('_kind'), '')}] "
                             f"{fn} {it.get('_oid')}: {e}")
                    continue
                w.record(*self._rec_vals(it, meta["fields"]))
            w.close()
            written.append((fn, len(sel)))
        return written

    @staticmethod
    def _write_shape(w, base, st, it):
        kind = it.get("_kind")
        if kind == "point":
            x, y = float(it["_east"]), float(it["_north"])
            z = _num(it.get("_z"))
            if base in (1, 11, 21) or st in (_ZPOINT, _ZMPOINT):
                w.pointz(x, y, z or 0.0)
            elif base == 8 or st == 18:
                w.multipointz([[x, y]], [z or 0.0])
            else:
                w.point(x, y)
        elif kind == "line":
            g = it.get("_geom") or []
            zs = it.get("_z") or []
            if not g:
                raise ValueError("空几何")
            pts = [(p[0], p[1], (zs[i] if i < len(zs) and zs[i] is not None else 0.0))
                   for i, p in enumerate(g)]
            if base in (3, 13, 23) or st in (_ZLINE, _ZMLINE):
                w.linez([pts])
            else:
                w.line([[(p[0], p[1]) for p in g]])
        else:
            ring = it.get("_ring") or []
            zs = it.get("_z") or []
            if len(ring) < 3:
                raise ValueError("面不足 3 点")
            pts = [(p[0], p[1], (zs[i] if i < len(zs) and zs[i] is not None else 0.0))
                   for i, p in enumerate(ring)]
            if base in (5, 15, 25) or st in (_ZPOLY, _ZMPOLY):
                w.polyz([pts])
            else:
                w.poly([[(p[0], p[1]) for p in ring]])

    @staticmethod
    def _rec_vals(it, fields):
        vals = []
        for f in fields:
            v = it.get(f.name)
            t = str(f.field_type)
            if t in ("N", "F"):
                x = _num(v)
                vals.append(None if x is None else x)   # 空值保持空，不要写成 0
            elif t == "D":
                s = str(v or "").strip().replace("-", "").replace("/", "")[:8]
                vals.append(s or None)
            elif t == "L":
                vals.append(bool(v))
            else:
                vals.append("" if v is None else str(v))
        return vals

    def save(self, out_dir=None, backup=True):
        """写回 SHP。out_dir 为空＝原地覆盖（先备份）。返回统计字典。"""
        if not self.files:
            return {"ok": False, "msg": "没有可写回的 SHP 文件"}
        target = os.path.abspath(out_dir or self.folder)
        place = target == self.folder
        backup_dir = None
        kept = []
        if place and backup:
            stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            backup_dir = os.path.join(self.folder, _BACKUP_PREFIX + stamp)
            os.makedirs(backup_dir, exist_ok=True)
            for fn in self.files:
                for ext in (".shp", ".shx", ".dbf", ".prj", ".cpg"):
                    src = os.path.join(self.folder, os.path.splitext(fn)[0] + ext)
                    if os.path.isfile(src):
                        shutil.copy2(src, os.path.join(backup_dir, os.path.basename(src)))
        tmp = os.path.join(target, "_write_tmp")
        if os.path.isdir(tmp):
            shutil.rmtree(tmp, ignore_errors=True)
        try:
            written = self._write_dir(tmp, self.items)
            for fn, _n in written:
                for ext in (".shp", ".shx", ".dbf"):
                    src = os.path.join(tmp, os.path.splitext(fn)[0] + ext)
                    if os.path.isfile(src):
                        shutil.copy2(src, os.path.join(target, os.path.basename(src)))
            # 另存为：把库里的其他文件（.mdb / .zip / .xml / .prj / .cpg）一并带过去，
            # 目标目录仍是一个完整的 GXGC 交付形态，而不是光秃秃三个 SHP
            if not place:
                for fn in os.listdir(self.folder):
                    low = fn.lower()
                    if low.endswith((".shp", ".shx", ".dbf")):
                        continue          # 这三类由上面重写
                    src = os.path.join(self.folder, fn)
                    dst = os.path.join(target, fn)
                    if os.path.isfile(src) and not os.path.exists(dst):
                        shutil.copy2(src, dst)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        if place:
            self._undo = []
            self._load()
            self.log(f"已写回 {len(written)} 个 SHP，共 {self.n_alive()} 个要素"
                     + (f"；备份在 {os.path.basename(backup_dir)}" if backup_dir else ""))
        return {"ok": True, "dir": target, "files": written,
                "backup": backup_dir,
                "n": self.n_alive() if place else sum(n for _f, n in written),
                "kept": [it["_oid"] for it in self.alive()] if place else kept}

    # ────────────────── 导出（选中或全部） ──────────────────
    def _pick_items(self, oids=None):
        if oids is None:
            return self.alive()
        want = set(oids)
        return [it for it in self.alive() if it["_oid"] in want]

    def export_dxf(self, path, oids=None):
        from . import viewexport
        its = self._pick_items(oids)
        lines = [it for it in its if it.get("_kind") == "line"]
        points = [it for it in its if it.get("_kind") == "point"]
        areas = [it for it in its if it.get("_kind") == "area"]
        viewexport.export_dxf(lines, points, [], path, areas=areas)
        return len(lines) + len(points) + len(areas)

    def export_shp(self, folder, oids=None):
        its = self._pick_items(oids)
        if not its:
            return 0
        sub = Store.__new__(Store)          # 复用写入逻辑，挂一套最小元信息
        sub.folder = folder
        sub.log = self.log
        sub.files = {fn: m for fn, m in self.files.items()
                     if any(it.get("_shp") == fn for it in its)}
        sub._undo = []
        sub._write_dir(folder, its)
        for ext in (".prj", ".cpg"):
            for fn in sub.files:
                src = os.path.join(self.folder, os.path.splitext(fn)[0] + ext)
                if os.path.isfile(src):
                    shutil.copy2(src, os.path.join(folder, os.path.basename(src)))
        return len(its)

    def export_csv(self, path, oids=None):
        its = self._pick_items(oids)
        if not its:
            return 0
        # 列：公共信息 + 各文件字段并集（保持出现顺序）
        cols = ["序号", "类型", "来源文件", "东坐标", "北坐标", "井底/起点Z",
                "终点Z", "长度(m)"]
        extra = []
        for it in its:
            for k in it:
                if k.startswith("_") or k in cols or k in extra:
                    continue
                extra.append(k)
        with open(path, "w", encoding="utf-8-sig", newline="") as f:
            wr = csv.writer(f)
            wr.writerow(cols + extra)
            for i, it in enumerate(its, 1):
                kind = it.get("_kind")
                e = it.get("_east")
                n = it.get("_north")
                if kind == "line":
                    g = it.get("_geom") or []
                    e, n = (g[0] if g else ("", ""))
                elif kind == "area":
                    r = it.get("_ring") or []
                    if r:
                        e = sum(p[0] for p in r) / len(r)
                        n = sum(p[1] for p in r) / len(r)
                zs = it.get("_z") or []
                z1 = zs[0] if isinstance(zs, list) and zs else (zs if kind == "point" else "")
                z2 = zs[-1] if isinstance(zs, list) and len(zs) > 1 else ""
                wr.writerow([i, _KIND_NAME.get(kind, kind), it.get("_shp", ""),
                             e, n, z1, z2,
                             f"{it.get('_len', 0):.3f}" if kind == "line" else ""]
                            + [it.get(k, "") for k in extra])
        return len(its)
