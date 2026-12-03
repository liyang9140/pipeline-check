# -*- coding: utf-8 -*-
"""地下管线成果质检引擎。"""
__version__ = "3.13.0"

from . import rules, rpt, scan, shpio, docs, rtki, rep, ocr  # noqa: F401
from . import docxio, docxw, wordrep, clash, datasource  # noqa: F401
from . import geom, view3d, profile, viewexport  # noqa: F401
from . import gnsscheck  # noqa: F401  （v3.7 显式导入，确保打包收录）
from . import profile_dxf  # noqa: F401  （v3.8 显式导入，确保打包收录）
from . import profile_measured  # noqa: F401  （v3.9 起显式导入，确保打包收录）
from . import mdbexp, xlsxw, wellrec  # noqa: F401  （v3.11 MDB/窨井表导出）

# datasource 必须显式列出：PyInstaller 不会自动收集动态/间接导入的模块
__all__ = ["rules", "rpt", "scan", "shpio", "docs", "rtki", "rep", "ocr",
           "docxio", "docxw", "wordrep", "clash", "datasource",
           "geom", "view3d", "profile", "viewexport", "gnsscheck", "profile_dxf",
           "profile_measured", "mdbexp", "xlsxw", "wellrec", "__version__"]
