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
engine/          算法层（质检规则、数据源、几何、OCR、纵断面、3D 视图、导出）
  datasource.py  v3.5 ZIP 解压 / MDB 读取 / 点号回填 / 倒流与底标高分析
gui_app.py       界面层（tkinter，唯一入口）
_test_*.py       回归测试（_test_v35.py 为数据源与倒流专项）
_snap.py         截图辅助
_build.py        PyInstaller 打包脚本
使用说明.md       完整操作手册
效果预览*.png     各视图效果
```

## 版本

- **v3.5.2 近邻井位高程冲突核查**：新增 `r_near_point_conflict` 规则与
  `flow_analysis().near_conflicts`。只比较纯数字主编号井位，报出「相距 ≤2.5 m
  却地面高程差 ≥0.5 m」的点对（本项目 6 组，含 WS55↔WS75 相距 1.22 m、
  地面 5.751/4.683、管底同为 -5.149），提示疑似同井重复编号 / 高程起算基准错乱。
  排除带字母后缀的井室轮廓点，避免 575 组近邻全部误报。
  报告页脚版本改为读取 `engine.__version__`，不再手工同步。
  `--selftest` 改用与正式检查相同的 OCR 参数（原 2 页上限会漏识别证书有效期与
  第二级检查记录，自检结论比正式报告多出「缺一级检查记录」等误判）。
- **v3.5.1 资料分类抗污染**：`scan.classify()` 不再把源码目录的
  `requirements.txt`、PyInstaller `build/.../warn-*.txt`、纵断面自测 `_t_*.csv`
  当成外业观测记录；txt/csv 一律先经 `rtki` 内容校验（≥5 条可解析测点 +
  时间/坐标量级合理）才收进 `raw_obs`，并跳过 `build/dist/__pycache__/.git`
  等构建与依赖目录；`find_projects()` 同步加同一套目录过滤。
  修复了「原始记录 5 个（其中 4 个是工具自身临时文件）」这类污染观测日期链的隐患。
- **v3.5 数据源与倒流核查**：新增 `engine/datasource.py`。
  ① 自动解压 ZIP 内的 SHP、读取 MDB（Windows 自带 ACE/Jet OLEDB，纯标准库无新依赖），
  解决「入库 0 点 0 线还全项通过」的假通过；
  ② 按 GlobalID 把 MDB 点号回填进 SHP，倒流/底标高结论可定位到井号；
  ③ 新增倒流（已赋流向逆坡 / 流向未明疑似 / 反向口径）、底标高孤立驼峰、
  同井多值、MDB↔SHP 元数据一致性四组规则；
  ④ 区分「封面成果编号」与「正文入库工程号」，消除检查记录被误判为套用他项目；
  ⑤ 数据为 0 时数据库类 OK 一律降级为人工复核。
- v3.3 整条管线按「距离 + 走向」串接（接头容差可调）、拉框一键成线、
  纵断面图例/断档/跌水标注重排、Esc 退出拉框。
- 历史：v3.2 按类别显示/字号自定义/3D 投影修正；v3.1 性能与渲染重做。
