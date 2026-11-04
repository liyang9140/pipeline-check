# 地下管线成果质检与三维核查工具

对管线跟测成果（SHP 点线要素 + 扫描件检查表）做自动质检、撞管分析、
2D/3D 可视化、整条管线纵断面、导出 DXF/SHP/报表/意见书。

- **使用方法**：见 [使用说明.md](使用说明.md)
- **运行**：双击 `运行.bat`（或 `python gui_app.py 待检查项目目录`）
- **打包 exe**：双击 `_build.py` 对应命令，见下方

## 环境要求

- Windows 10+，Python **3.12**（自带 tkinter；3.13 无 tkinter 跑不了界面）

```bat
pip install -r requirements.txt
python gui_app.py                # 图形界面
python gui_app.py 待检查项目 --selftest 日志.txt   # 无界面自检
```

## 打包单文件 exe

```bat
C:\...\Python312\python.exe _build.py     # 产物在 dist\管线质检工具.exe
```

## 目录结构

```
engine/          算法层（质检规则、几何、OCR、纵断面、3D 视图、导出）
gui_app.py       界面层（tkinter，唯一入口）
_test_*.py       回归测试
_snap.py         截图辅助
_build.py        PyInstaller 打包脚本
使用说明.md       完整操作手册
效果预览*.png     各视图效果
```

## 版本

- v3.3 整条管线按「距离 + 走向」串接（接头容差可调）、拉框一键成线、
  纵断面图例/断档/跌水标注重排、Esc 退出拉框。
- 历史：v3.2 按类别显示/字号自定义/3D 投影修正；v3.1 性能与渲染重做。
