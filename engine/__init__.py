# -*- coding: utf-8 -*-
"""地下管线成果质检引擎。"""
__version__ = "3.6.1"

from . import rules, rpt, scan, shpio, docs, rtki, rep, ocr  # noqa: F401
from . import docxio, docxw, wordrep, clash, datasource  # noqa: F401
from . import geom, view3d, profile, viewexport  # noqa: F401

# datasource 必须显式列出：PyInstaller 不会自动收集动态/间接导入的模块
__all__ = ["rules", "rpt", "scan", "shpio", "docs", "rtki", "rep", "ocr",
           "docxio", "docxw", "wordrep", "clash", "datasource",
           "geom", "view3d", "profile", "viewexport", "__version__"]
