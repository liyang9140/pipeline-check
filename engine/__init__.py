# -*- coding: utf-8 -*-
"""地下管线成果质检引擎。"""
__version__ = "3.4.1"

from . import rules, rpt, scan, shpio, docs, rtki, rep, ocr  # noqa: F401
from . import docxio, docxw, wordrep, clash  # noqa: F401
from . import geom, view3d, profile, viewexport  # noqa: F401

__all__ = ["rules", "rpt", "scan", "shpio", "docs", "rtki", "rep", "ocr",
           "docxio", "docxw", "wordrep", "clash",
           "geom", "view3d", "profile", "viewexport", "__version__"]
