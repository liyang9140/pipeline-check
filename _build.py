# -*- coding: utf-8 -*-
"""打包成单文件 exe（需用本机 Python 3.12，带 tkinter）。"""
import os
import subprocess
import sys
import shutil

HERE = os.path.dirname(os.path.abspath(__file__))
NAME = "管线质检工具"
PY = r"C:\Users\a\AppData\Local\Programs\Python\Python312\python.exe"

HIDDEN = [
    "winrt.windows.media.ocr",
    "winrt.windows.globalization",
    "winrt.windows.graphics.imaging",
    "winrt.windows.storage.streams",
    "winrt.windows.storage",
    "winrt.windows.foundation.collections",
    "winrt.windows.media",
    "shapefile",
    "pymupdf",
    "engine.gnsscheck",   # v3.7 显式声明，避免动态导入漏收
    "engine.profile_dxf",  # v3.8 主管纵断面导出
    "engine.profile_measured",  # v3.9 实测纵断面导出
    "engine.planview",          # v3.16 平面带（沿里程展开）
    "engine.mdbexp",            # v3.11 MDB 导出（ctypes 调 ODBC）
    "engine.xlsxw",             # v3.11 xlsx 写入
    "engine.wellrec",           # v3.11 窨井调查记录表
    "engine.coord",             # v3.15 坐标换算（高德底图）
    "engine.tilemap",           # v3.15 瓦片下载/合成
    "engine.dbfind",            # v3.18 数据库目录自动发现
    "engine.dbedit",            # v3.18 要素编辑 + SHP 无损回写
    "engine.ctxbuild",          # v3.19 入库图层公共装载
]

EXCLUDE = ["onnxruntime", "numpy", "matplotlib", "scipy", "pandas", "PIL",
           "pymupdf4llm", "pymupdf_layout", "cv2", "IPython", "pytest"]


def main():
    os.chdir(HERE)
    for d in ("build", "dist", f"{NAME}.spec"):
        p = os.path.join(HERE, d)
        if os.path.isdir(p):
            shutil.rmtree(p, ignore_errors=True)
        elif os.path.isfile(p):
            os.remove(p)
    cmd = [PY, "-m", "PyInstaller", "--noconfirm", "--clean",
           "--onefile", "--windowed", "--name", NAME,
           "--collect-all", "winrt"]
    for h in HIDDEN:
        cmd += ["--hidden-import", h]
    for e in EXCLUDE:
        cmd += ["--exclude-module", e]
    cmd.append("gui_app.py")
    print(" ".join(cmd))
    r = subprocess.run(cmd, cwd=HERE)
    if r.returncode != 0:
        print("打包失败")
        return 1
    exe = os.path.join(HERE, "dist", NAME + ".exe")
    print("产物：", exe, "%.1f MB" % (os.path.getsize(exe) / 1048576))
    return 0


if __name__ == "__main__":
    sys.exit(main())
