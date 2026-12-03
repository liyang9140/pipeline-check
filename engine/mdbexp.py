# -*- coding: utf-8 -*-
"""导出 Access 数据库（.mdb）——按上海 GXGC 入库标准表结构。

为什么自己调 ODBC 而不用 pyodbc / win32com：
  ① 打包零新增依赖：只 ctypes 调系统自带 odbc32.dll / odbccp32.dll；
  ② 不依赖 Office COM：ADOX.Catalog 需要装 Access 或 ACE 运行时，
     且 64 位下 Jet 4.0 常不可用；ODBC 的 Access 驱动覆盖面更广；
  ③ 建库、建表、插数据全在同一连接里完成，出错能拿到原生诊断信息。

表结构照抄入库成果（嘉唐 GXGC25063010938.mdb 实测）：
  XYSP/XWSP  管线点（X坐标=北、Y坐标=东，与 SHP 属性 X/Y 一致）
  XYSL/XWSL  管线（管道高=管径 mm，起点/终点埋深=地面−管底）
  XYST/XWST  管线注记（文本=井号+高程，可空）
  测量表      点号/坐标/地面高程
  SYS_项目信息表
  Sys_PipeType 排水-雨水/污水
"""
import ctypes
import datetime
import os

# ── ODBC 常量 ──────────────────────────────────────────────────────────────
SQL_HANDLE_ENV, SQL_HANDLE_DBC, SQL_HANDLE_STMT = 1, 2, 3
SQL_SUCCESS, SQL_SUCCESS_WITH_INFO, SQL_NO_DATA = 0, 1, 100
SQL_NTS = -3
SQL_ATTR_ODBC_VERSION = 200
SQL_OV_ODBC3 = 3
SQL_DRIVER_NOPROMPT = 0
ODBC_ADD_DSN = 1
# 事务：Access ODBC 不认「BEGIN TRANSACTION」语句，只能关自动提交后 SQLEndTran
SQL_ATTR_AUTOCOMMIT = 102
SQL_AUTOCOMMIT_OFF = 0
SQL_COMMIT, SQL_ROLLBACK = 0, 1
DRV = "Microsoft Access Driver (*.mdb, *.accdb)"


def _load():
    odbc = ctypes.WinDLL("odbc32")
    odbccp = ctypes.WinDLL("odbccp32")
    odbc.SQLAllocHandle.argtypes = [ctypes.c_short, ctypes.c_void_p,
                                    ctypes.POINTER(ctypes.c_void_p)]
    odbc.SQLAllocHandle.restype = ctypes.c_short
    odbc.SQLSetEnvAttr.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_int]
    odbc.SQLSetEnvAttr.restype = ctypes.c_short
    odbc.SQLDriverConnectW.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_wchar_p,
                                       ctypes.c_short, ctypes.c_wchar_p, ctypes.c_short,
                                       ctypes.POINTER(ctypes.c_short), ctypes.c_ushort]
    odbc.SQLDriverConnectW.restype = ctypes.c_short
    odbc.SQLExecDirectW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
    odbc.SQLExecDirectW.restype = ctypes.c_short
    odbc.SQLFreeHandle.argtypes = [ctypes.c_short, ctypes.c_void_p]
    odbc.SQLFreeHandle.restype = ctypes.c_short
    odbc.SQLDisconnect.argtypes = [ctypes.c_void_p]
    odbc.SQLCloseCursor.argtypes = [ctypes.c_void_p]
    odbc.SQLGetDiagRecW.argtypes = [ctypes.c_short, ctypes.c_void_p, ctypes.c_short,
                                    ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_int),
                                    ctypes.c_wchar_p, ctypes.c_short,
                                    ctypes.POINTER(ctypes.c_short)]
    odbc.SQLGetDiagRecW.restype = ctypes.c_short
    odbc.SQLSetConnectAttrW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p,
                                        ctypes.c_int]
    odbc.SQLSetConnectAttrW.restype = ctypes.c_short
    odbc.SQLEndTran.argtypes = [ctypes.c_short, ctypes.c_void_p, ctypes.c_short]
    odbc.SQLEndTran.restype = ctypes.c_short
    odbccp.SQLConfigDataSourceW.argtypes = [ctypes.c_void_p, ctypes.c_ushort,
                                            ctypes.c_wchar_p, ctypes.c_wchar_p]
    odbccp.SQLConfigDataSourceW.restype = ctypes.c_int
    return odbc, odbccp


def _diag(odbc, htype, handle):
    state = ctypes.create_unicode_buffer(8)
    msg = ctypes.create_unicode_buffer(1024)
    native = ctypes.c_int()
    ln = ctypes.c_short()
    if odbc.SQLGetDiagRecW(htype, handle, 1, state, ctypes.byref(native),
                           msg, 1024, ctypes.byref(ln)) in (SQL_SUCCESS, SQL_SUCCESS_WITH_INFO):
        return f"[{state.value}] {msg.value}"
    return "ODBC 未返回诊断信息"


class Mdb:
    """极简 Access 写入器：create / exec / 事务。"""

    def __init__(self, path):
        self.path = os.path.abspath(path)
        self.odbc, odbccp = _load()
        self.env = ctypes.c_void_p()
        self.dbc = ctypes.c_void_p()
        self._tx = False
        self._odbccp = odbccp

    def create(self):
        d = os.path.dirname(self.path)
        if d:
            os.makedirs(d, exist_ok=True)
        if os.path.exists(self.path):
            os.remove(self.path)          # 新建库：旧文件直接覆盖（导出物，非用户原始数据）
        r = self._odbccp.SQLConfigDataSourceW(None, ODBC_ADD_DSN, DRV,
                                              "CREATE_DB=%s\0" % self.path)
        if not os.path.exists(self.path):
            raise RuntimeError("创建 MDB 失败（未安装 Microsoft Access 数据库引擎/ODBC 驱动）"
                               f"：SQLConfigDataSource 返回 {r}")
        odbc = self.odbc
        if odbc.SQLAllocHandle(SQL_HANDLE_ENV, None, ctypes.byref(self.env)) != SQL_SUCCESS:
            raise RuntimeError("ODBC 环境句柄分配失败")
        odbc.SQLSetEnvAttr(self.env, SQL_ATTR_ODBC_VERSION,
                           ctypes.c_void_p(SQL_OV_ODBC3), 0)
        if odbc.SQLAllocHandle(SQL_HANDLE_DBC, self.env, ctypes.byref(self.dbc)) != SQL_SUCCESS:
            raise RuntimeError("ODBC 连接句柄分配失败")
        out = ctypes.create_unicode_buffer(1024)
        olen = ctypes.c_short()
        cs = "DRIVER={%s};DBQ=%s;" % (DRV, self.path)
        r = odbc.SQLDriverConnectW(self.dbc, None, cs, SQL_NTS, out, 1024,
                                   ctypes.byref(olen), SQL_DRIVER_NOPROMPT)
        if r not in (SQL_SUCCESS, SQL_SUCCESS_WITH_INFO):
            raise RuntimeError("打开 MDB 失败：" + _diag(odbc, SQL_HANDLE_DBC, self.dbc))
        self._tx = (odbc.SQLSetConnectAttrW(
            self.dbc, SQL_ATTR_AUTOCOMMIT, ctypes.c_void_p(SQL_AUTOCOMMIT_OFF), 0)
            in (SQL_SUCCESS, SQL_SUCCESS_WITH_INFO))
        return self

    def commit(self):
        if self._tx:
            self.odbc.SQLEndTran(SQL_HANDLE_DBC, self.dbc, SQL_COMMIT)
            self.odbc.SQLSetConnectAttrW(self.dbc, SQL_ATTR_AUTOCOMMIT,
                                         ctypes.c_void_p(1), 0)

    def rollback(self):
        if self._tx:
            try:
                self.odbc.SQLEndTran(SQL_HANDLE_DBC, self.dbc, SQL_ROLLBACK)
                self.odbc.SQLSetConnectAttrW(self.dbc, SQL_ATTR_AUTOCOMMIT,
                                             ctypes.c_void_p(1), 0)
            except Exception:                   # noqa: BLE001
                pass

    def exec(self, sql):
        odbc = self.odbc
        stmt = ctypes.c_void_p()
        odbc.SQLAllocHandle(SQL_HANDLE_STMT, self.dbc, ctypes.byref(stmt))
        r = odbc.SQLExecDirectW(stmt, sql, SQL_NTS)
        if r not in (SQL_SUCCESS, SQL_SUCCESS_WITH_INFO, SQL_NO_DATA):
            m = _diag(odbc, SQL_HANDLE_STMT, stmt)
            odbc.SQLCloseCursor(stmt)
            odbc.SQLFreeHandle(SQL_HANDLE_STMT, stmt)
            raise RuntimeError(f"{m} :: {sql[:160]}")
        odbc.SQLCloseCursor(stmt)
        odbc.SQLFreeHandle(SQL_HANDLE_STMT, stmt)

    def close(self):
        odbc = self.odbc
        try:
            odbc.SQLDisconnect(self.dbc)
        except Exception:                       # noqa: BLE001
            pass
        for h, t in ((self.dbc, SQL_HANDLE_DBC), (self.env, SQL_HANDLE_ENV)):
            try:
                odbc.SQLFreeHandle(t, h)
            except Exception:                   # noqa: BLE001
                pass


# ── 表结构（字段名, 类型）─────────────────────────────────────────────────
_COMMON_TAIL = [("管线空间位置来源", "TEXT(10)"), ("所属道路", "TEXT(80)"),
                ("管线权属", "TEXT(80)"), ("管线状态", "TEXT(10)"),
                ("废弃依据", "TEXT(60)"), ("工程执照号", "TEXT(60)"),
                ("项目名称", "TEXT(160)"), ("敷设日期", "DATETIME"),
                ("测绘单位", "TEXT(80)"), ("测绘日期", "DATETIME"),
                ("管线层级", "TEXT(10)")]

COLS_P = ([("GlobalID", "TEXT(36)"), ("管线种类", "TEXT(10)"),
           ("点符号代码", "TEXT(12)"), ("X坐标", "DOUBLE"), ("Y坐标", "DOUBLE"),
           ("地面高程", "DOUBLE"), ("井底高程", "DOUBLE"),
           ("井盖形状", "TEXT(10)"), ("井盖尺寸", "TEXT(20)"),
           ("井的形状", "TEXT(10)"), ("井的尺寸", "TEXT(20)")]
          + _COMMON_TAIL
          + [("符号角度", "DOUBLE"), ("比例因子", "DOUBLE"),
             ("点号", "TEXT(40)"), ("备注", "TEXT(120)")])

COLS_L = ([("GlobalID", "TEXT(36)"), ("StGlobalID", "TEXT(36)"),
           ("EndGlobalID", "TEXT(36)"), ("管线类别", "TEXT(10)"),
           ("管线材料", "TEXT(10)"), ("起点埋深", "DOUBLE"), ("终点埋深", "DOUBLE"),
           ("压力类型", "TEXT(10)"), ("埋设方式", "TEXT(10)"),
           ("施工类型", "TEXT(10)"), ("流向", "TEXT(10)"),
           ("管线形状", "TEXT(10)"), ("管道高", "DOUBLE"), ("管道宽", "DOUBLE")]
          + _COMMON_TAIL
          + [("是否雨水调蓄", "TEXT(10)"), ("备注", "TEXT(120)")])

COLS_T = [("GlobalID", "TEXT(36)"), ("PtGlobalID", "TEXT(36)"),
          ("LineGlobalID", "TEXT(36)"), ("Handle", "TEXT(20)"),
          ("SHAPE", "TEXT(255)"), ("文本", "TEXT(160)"), ("角度", "DOUBLE"),
          ("X坐标", "DOUBLE"), ("Y坐标", "DOUBLE"), ("地面高程", "DOUBLE"),
          ("Placed", "TEXT(10)")]

COLS_M = [("ID", "LONG"), ("管点编号", "TEXT(40)"), ("X坐标", "DOUBLE"),
          ("Y坐标", "DOUBLE"), ("地面高程", "DOUBLE"), ("备注", "TEXT(80)")]

COLS_INFO = [("ID", "LONG"), ("项目名称", "TEXT(160)"), ("项目编号", "TEXT(40)"),
             ("项目负责人", "TEXT(40)"), ("规划许可证号", "TEXT(60)"),
             ("测绘单位", "TEXT(80)"), ("委托单位", "TEXT(80)"),
             ("监理单位", "TEXT(80)"), ("比例尺", "TEXT(20)"),
             ("工程路径", "TEXT(255)"), ("工程连接", "TEXT(10)"),
             ("旋转角度", "TEXT(10)")]

COLS_PIPE = [("大类名称", "TEXT(20)"), ("小类名称", "TEXT(20)")]


def _q(v):
    """→ SQL 字面量。None/'' 记 NULL（Access 里空字符串与 NULL 语义不同，高程必须 NULL）。"""
    if v is None:
        return "NULL"
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, (int, float)):
        return repr(float(v)) if isinstance(v, float) else str(v)
    if isinstance(v, (datetime.datetime, datetime.date)):
        return "#%04d-%02d-%02d#" % (v.year, v.month, v.day)
    s = str(v).strip()
    if not s:
        return "NULL"
    return "'" + s.replace("'", "''") + "'"


def _f(v):
    try:
        if v is None or v == "":
            return None
        return float(v)
    except (TypeError, ValueError):
        return None


def _mk_table(m, name, cols):
    body = ", ".join("[%s] %s" % (c, t) for c, t in cols)
    m.exec("CREATE TABLE [%s] (%s)" % (name, body))


def _insert(m, name, cols, row):
    fields = ", ".join("[%s]" % c for c, _t in cols)
    vals = ", ".join(_q(row.get(c)) for c, _t in cols)
    m.exec("INSERT INTO [%s] (%s) VALUES (%s)" % (name, fields, vals))


def _first(lines, points, keys):
    for d in list(lines) + list(points):
        for k in keys:
            v = d.get(k)
            if v is not None and str(v).strip():
                return str(v).strip()
    return ""


def export_mdb(lines, points, areas, path, project=None, log=print):
    """把当前项目的点/线写成上海入库标准 .mdb，返回 {表: 行数}。"""
    project = project or {}
    pts = [p for p in points if p.get("_east") is not None]

    def _p_type(p):
        return str(p.get("Type") or "").strip().upper()

    # 线端点 → 点号/GID：SHP 里已有 St/EndGlobalID；缺失时按坐标就近匹配
    by_xy = {}
    for p in pts:
        by_xy[(round(p["_east"], 2), round(p["_north"], 2))] = p

    def _endpt(ln, which):
        g = str(ln.get("StGlobalID" if which == 0 else "EdGlobalID") or "").strip()
        if g:
            return g
        geo = ln.get("_geom") or []
        if not geo:
            return ""
        xy = geo[0] if which == 0 else geo[-1]
        p = by_xy.get((round(xy[0], 2), round(xy[1], 2)))
        return str((p.get("GID") or "") if p else "").strip()

    m = Mdb(path).create()
    counts = {}
    try:
        _mk_table(m, "Sys_PipeType", COLS_PIPE)
        for big, small in (("排水", "污水"), ("排水", "雨水")):
            _insert(m, "Sys_PipeType", COLS_PIPE, {"大类名称": big, "小类名称": small})

        for kind, tp in (("XY", "YS"), ("XW", "WS")):
            _mk_table(m, kind + "SP", COLS_P)
            _mk_table(m, kind + "SL", COLS_L)
            _mk_table(m, kind + "ST", COLS_T)
        _mk_table(m, "测量表", COLS_M)
        _mk_table(m, "SYS_项目信息表", COLS_INFO)

        n_p = {"YS": 0, "WS": 0}
        for p in pts:
            t = _p_type(p)
            if t not in ("YS", "WS"):
                continue
            kind = "XY" if t == "YS" else "XW"
            row = {
                "GlobalID": str(p.get("GID") or "").strip(),
                "管线种类": t,
                "点符号代码": p.get("InfoCode"),
                # 几何坐标保留完整小数位；SHP 属性 X/Y 常被截到 3 位，只作兜底
                "X坐标": p.get("_north", _f(p.get("X"))),
                "Y坐标": p.get("_east", _f(p.get("Y"))),
                "地面高程": _f(p.get("GroundH")),
                "井底高程": _f(p.get("BottomH")),
                "井盖形状": p.get("CoverShape"), "井盖尺寸": p.get("CoverSize"),
                "井的形状": p.get("WellShape"), "井的尺寸": p.get("WellSize"),
                "管线空间位置来源": p.get("PtSource"), "所属道路": p.get("RoadName"),
                "管线权属": p.get("Owner"), "管线状态": p.get("PtStatus"),
                "废弃依据": p.get("Discard"), "工程执照号": p.get("Contract"),
                "项目名称": p.get("Project") or project.get("name"),
                "敷设日期": p.get("BuildDate"), "测绘单位": p.get("ProCom"),
                "测绘日期": p.get("ProTime"), "管线层级": p.get("AdminLevel"),
                "符号角度": _f(p.get("Angle")), "比例因子": _f(p.get("Scale")),
                "点号": (p.get("_name") or p.get("Name") or p.get("Exp_No")
                         or p.get("PointNo") or "").strip(),
                "备注": p.get("Note"),
            }
            _insert(m, kind + "SP", COLS_P, row)
            n_p[t] += 1

            _insert(m, "测量表", COLS_M, {
                "ID": n_p["YS"] + n_p["WS"],
                "管点编号": row["点号"] or row["GlobalID"][:12],
                "X坐标": row["X坐标"], "Y坐标": row["Y坐标"],
                "地面高程": row["地面高程"],
                "备注": "窨井" if row["井底高程"] is not None else "管线点",
            })
            if row["点号"]:
                zt = row["地面高程"]
                zb = row["井底高程"]
                txt = row["点号"] + ("" if zt is None else "\n%.2f" % zt) + \
                      ("" if zb is None else "\n%.2f" % zb)
                _insert(m, kind + "ST", COLS_T, {
                    "GlobalID": row["GlobalID"][:8] + "-T",
                    "PtGlobalID": row["GlobalID"], "文本": txt,
                    "X坐标": row["X坐标"], "Y坐标": row["Y坐标"],
                    "地面高程": zt, "角度": 0.0, "Placed": "1",
                })

        n_l = {"YS": 0, "WS": 0}
        for ln in lines:
            t = str(ln.get("Type") or "").strip().upper()
            if t not in ("YS", "WS"):
                continue
            kind = "XY" if t == "YS" else "XW"
            _insert(m, kind + "SL", COLS_L, {
                "GlobalID": str(ln.get("GID") or "").strip(),
                "StGlobalID": _endpt(ln, 0), "EndGlobalID": _endpt(ln, 1),
                "管线类别": t, "管线材料": ln.get("Material"),
                "起点埋深": _f(ln.get("StartDeep")), "终点埋深": _f(ln.get("EndDeep")),
                "压力类型": ln.get("Press"), "埋设方式": ln.get("Enbed"),
                "施工类型": ln.get("ConType"), "流向": ln.get("FlowDirect"),
                "管线形状": ln.get("PipeShape"), "管道高": _f(ln.get("Height")),
                "管道宽": _f(ln.get("Width")),
                "管线空间位置来源": ln.get("PipeSource"), "所属道路": ln.get("RoadName"),
                "管线权属": ln.get("Owner"), "管线状态": ln.get("PipeStatus"),
                "废弃依据": ln.get("Discard"), "工程执照号": ln.get("Contract"),
                "项目名称": ln.get("Project") or project.get("name"),
                "敷设日期": ln.get("BuildDate"), "测绘单位": ln.get("ProCom"),
                "测绘日期": ln.get("ProTime"), "管线层级": ln.get("AdminLevel"),
                "是否雨水调蓄": ln.get("RainStore"), "备注": ln.get("Note"),
            })
            n_l[t] += 1

        _insert(m, "SYS_项目信息表", COLS_INFO, {
            "ID": 1,
            "项目名称": project.get("name") or _first(lines, points, ["Project"]),
            "项目编号": project.get("code") or "",
            "项目负责人": project.get("leader") or "",
            "规划许可证号": _first(lines, points, ["Contract"]),
            "测绘单位": _first(lines, points, ["ProCom"]),
            "委托单位": _first(lines, points, ["Owner"]),
            "监理单位": project.get("supervisor") or "",
            "比例尺": project.get("scale") or "",
            "工程路径": project.get("path") or "",
            "工程连接": "是", "旋转角度": "0",
        })
        m.commit()
    except Exception:
        m.rollback()
        raise
    finally:
        m.close()

    counts = {"点": n_p["YS"] + n_p["WS"], "线": n_l["YS"] + n_l["WS"],
              "雨水点": n_p["YS"], "污水点": n_p["WS"],
              "雨水线": n_l["YS"], "污水线": n_l["WS"]}
    if log:
        log("  MDB 导出：%s（点 %d / 线 %d）" % (path, counts["点"], counts["线"]))
    return counts
