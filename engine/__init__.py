# -*- coding: utf-8 -*-
"""地下管线成果质检引擎。

注意：下面的显式导入同时充当 PyInstaller 的「必须收录模块」清单，
新增模块时要同步加到 _build.py 的 HIDDEN（两处保持一致，打包才不会漏模块）。
"""
__version__ = "3.19.0"

from . import rules, rpt, scan, shpio, docs, rtki, rep, ocr  # noqa: F401
from . import docxio, docxw, wordrep, datasource  # noqa: F401
from . import geom, view3d, profile, viewexport  # noqa: F401
from . import gnsscheck  # noqa: F401  （v3.7 显式导入，确保打包收录）
from . import profile_dxf  # noqa: F401  （v3.8 显式导入，确保打包收录）
from . import profile_measured  # noqa: F401  （v3.9 起显式导入，确保打包收录）
from . import planview  # noqa: F401  （v3.16 平纵断面的平面带）
from . import mdbexp, xlsxw, wellrec  # noqa: F401  （v3.11 MDB/窨井表导出）
from . import coord, tilemap  # noqa: F401  （v3.15 2D 高德底图）
from . import dbfind, dbedit  # noqa: F401  （v3.18 免质检开库 + 图形要素编辑回写）
from . import ctxbuild  # noqa: F401  （v3.19 入库图层公共装载）

# datasource 必须显式列出：PyInstaller 不会自动收集动态/间接导入的模块
__all__ = ["rules", "rpt", "scan", "shpio", "docs", "rtki", "rep", "ocr",
           "docxio", "docxw", "wordrep", "datasource",
           "geom", "view3d", "profile", "viewexport", "gnsscheck", "profile_dxf",
           "profile_measured", "planview", "mdbexp", "xlsxw", "wellrec",
           "coord", "tilemap", "dbfind", "dbedit", "ctxbuild", "__version__"]
