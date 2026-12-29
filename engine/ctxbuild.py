# -*- coding: utf-8 -*-
"""入库图层的公共装载（v3.19）

质检入口（cli.build_ctx）与免质检开库（dbfind.build_ctx）都要先把「入库数据」
变成内存里的点/线/面三层，步骤完全一样：

    datasource.prepare  散落 SHP / ZIP 解压 / 读 MDB
        → shpio.load    读点线面（点表 X=北、Y=东）
        → datasource.enrich  MDB 按 GlobalID 回填点号/标高
        → datasource.enrich_from_result_table  无 MDB 时用成果表坐标兜底回填
        → datasource.flow_analysis   倒流 / 底标高连续性分析

以前这两处各写一份，改容差或索引时容易只改一边、两边口径漂移。现在统一
收在这里，两边只负责各自的日志与后续（报告解析 / 规则）。

约定：
  · with_mdb=False 时**不把 MDB 回填进来**（保留旧行为：仍会读 MDB 缓存，只是不 enrich）
  · result_rows 为 None 表示没有报告成果表（免质检通道）；传 list（可为空）表示有报告，
    空表时按原样输出「成果表无可用点位」日志
"""
from . import datasource, shpio

_EMPTY_SHP = {"points": [], "lines": [], "areas": [], "files": [], "errors": []}


def load_layers(project_dir, files, log=print, with_mdb=True, result_rows=None):
    """装载入库图层，返回 (shp_dir, mdb, shp, flow)。

    shp 结构：{"points": [...], "lines": [...], "areas": [...], "files": [...], "errors": [...]}
    flow 为 datasource.flow_analysis 的结果（n_named 等统计供日志/规则用）。
    """
    shp_dir, mdb = datasource.prepare(project_dir, files, log)
    if not with_mdb:
        mdb = {}
    shp = shpio.load(shp_dir, log) if shp_dir else dict(_EMPTY_SHP)
    if mdb:
        datasource.enrich(shp, mdb, log)
    if result_rows is not None and not any(
            (p.get("Name") or "").strip() for p in shp["points"]):
        # 无 MDB（散装 SHP 无点号字段）时用成果表按坐标匹配回填
        datasource.enrich_from_result_table(shp, result_rows, log)
    flow = datasource.flow_analysis(shp, log)
    return shp_dir, mdb, shp, flow
