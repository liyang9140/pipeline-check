# -*- coding: utf-8 -*-
"""坐标换算：本地平面坐标（上海2000 / 高斯投影）→ 经纬度 → 高德 GCJ-02 瓦片像素。

为什么需要这一层
----------------
SHP 里的 X/Y 是**施工平面坐标**（单位 m，例如东 -22597、北 18515），
而高德底图用的是 GCJ-02 经纬度的 Web Mercator 瓦片。两者之间要过三道关：

  ① 高斯-克吕格投影反算：平面 (E,N) → CGCS2000 经纬度（椭球 a、1/f、中央子午线、
     东/北伪偏移、投影面高程，全部来自「默认参数.json」）；
  ② 可选七参数（布尔莎）：国家2000 → WGS84 附近的三维平移/旋转/尺度；
  ③ WGS84 → GCJ-02：高德/腾讯等国内底图的加密偏移（非线性，但市域内平滑）。

约定
----
* 平面坐标按「东 E / 北 N」传入（与 shpio 的 `_east/_north` 一致）；
* 中央子午线用**度**，内部转弧度；
* 投影面高程（抵偿面）按 a' = a + H 处理，这是抵偿投影面的常规做法，
  16 m 的量级对底图配准只影响 ~1 cm 里的 0.5 m，肉眼不可见，但保留严谨性。
"""
import json
import math
import os

# 用户放在 C:\Users\a\Desktop\嘉唐公路\默认参数.json 的那一套，作为**内置默认**
BUILTIN_PARAMS = {
    "name": "上海2000-国家2000",
    "ellipsoid": "CGCS2000",
    "a": 6378137.0,
    "rf": 298.257222101,
    "central_meridian": 121.4644444444,
    "scale_factor": 1.0,
    "north_offset": -3457078.3567,
    "east_offset": -257.36,
    "prj_height": 16.32,
    "use_7param": False,
    "rotation_convention": "coord_frame",
    "dx": -7.3182, "dy": 11.9854, "dz": 8.4581,
    "rx": 0.005886, "ry": -0.010645, "rz": -0.007801,
    "scale": 0.0,
    "provider": "amap",
    "tdt_key": "",
    "swap_xy": False,
}

# GCJ-02 加密算法用的克拉索夫斯基椭球常数（不是坐标系的椭球，算法本身固定）
_GCJ_A = 6378245.0
_GCJ_EE = 0.00669342162296594323


def load_params(path=None):
    """读参数文件并补齐缺省项；path 为空或读取失败 → 内置默认。"""
    p = dict(BUILTIN_PARAMS)
    if not path:
        return p
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            d = json.load(f)
        for k, v in d.items():
            if k in p and v not in ("", None):
                p[k] = v
            elif k not in p:
                p[k] = v
    except Exception:  # noqa: BLE001  参数坏了不能让整个工具打不开
        pass
    return p


def param_dirs():
    """可能放着「默认参数.json」的目录：exe 同级 → 上一级 → 当前目录。"""
    import sys
    dirs = []
    try:
        dirs.append(os.path.dirname(os.path.abspath(sys.executable)))
    except Exception:  # noqa: BLE001
        pass
    try:
        dirs.append(os.path.dirname(os.path.abspath(__file__)))
    except Exception:  # noqa: BLE001
        pass
    dirs.append(os.getcwd())
    out = []
    for d in dirs:
        # 自己 → 上一级 → 上两级（exe 常放在 …\项目\提交质监站\，参数在 …\项目\）
        for k in range(3):
            cand = d
            for _ in range(k):
                cand = os.path.dirname(cand)
            if cand and cand not in out and os.path.isdir(cand):
                out.append(cand)
    return out


def find_params_file(name="默认参数.json"):
    for d in param_dirs():
        p = os.path.join(d, name)
        if os.path.isfile(p):
            return p
    return None


def save_params(params, path):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(params, f, ensure_ascii=False, indent=2)


# ────────────────────────── ① 高斯投影反算 ──────────────────────────
def _tm_inverse(E, N, P):
    """横轴墨卡托反算（Snyder 式，误差 < 1 mm 量级）。→ (lon_deg, lat_deg)"""
    f = 1.0 / float(P.get("rf") or 298.257222101)
    a = float(P.get("a") or 6378137.0) + float(P.get("prj_height") or 0.0)
    k0 = float(P.get("scale_factor") or 1.0)
    lon0 = math.radians(float(P.get("central_meridian") or 0.0))
    fe = float(P.get("east_offset") or 0.0)
    fn = float(P.get("north_offset") or 0.0)

    e2 = 2 * f - f * f
    ep2 = e2 / (1.0 - e2)
    M = (N - fn) / k0
    mu = M / (a * (1 - e2 / 4 - 3 * e2 ** 2 / 64 - 5 * e2 ** 3 / 256))
    e1 = (1 - math.sqrt(1 - e2)) / (1 + math.sqrt(1 - e2))
    phi1 = (mu
            + (3 * e1 / 2 - 27 * e1 ** 3 / 32) * math.sin(2 * mu)
            + (21 * e1 ** 2 / 16 - 55 * e1 ** 4 / 32) * math.sin(4 * mu)
            + (151 * e1 ** 3 / 96) * math.sin(6 * mu)
            + (1097 * e1 ** 4 / 512) * math.sin(8 * mu))
    sin1, cos1 = math.sin(phi1), math.cos(phi1)
    C1 = ep2 * cos1 ** 2
    T1 = math.tan(phi1) ** 2
    N1 = a / math.sqrt(1 - e2 * sin1 ** 2)
    R1 = a * (1 - e2) / (1 - e2 * sin1 ** 2) ** 1.5
    D = (E - fe) / (N1 * k0)
    phi = phi1 - (N1 * math.tan(phi1) / R1) * (
        D ** 2 / 2
        - (5 + 3 * T1 + 10 * C1 - 4 * C1 ** 2 - 9 * ep2) * D ** 4 / 24
        + (61 + 90 * T1 + 298 * C1 + 45 * T1 ** 2 - 252 * ep2 - 3 * C1 ** 2) * D ** 6 / 720)
    lam = lon0 + (D
                  - (1 + 2 * T1 + C1) * D ** 3 / 6
                  + (5 - 2 * C1 + 28 * T1 - 3 * C1 ** 2 + 8 * ep2 + 24 * T1 ** 2)
                  * D ** 5 / 120) / cos1
    return math.degrees(lam), math.degrees(phi)


# ────────────────────────── ② 七参数（可选） ──────────────────────────
def _helmert(lon, lat, h, P):
    """布尔莎七参数：源椭球 → 目标椭球（本工具只需水平位置）。"""
    a = float(P.get("a") or 6378137.0)
    f = 1.0 / float(P.get("rf") or 298.257222101)
    e2 = 2 * f - f * f
    phi, lam = math.radians(lat), math.radians(lon)
    Nn = a / math.sqrt(1 - e2 * math.sin(phi) ** 2)
    X = (Nn + h) * math.cos(phi) * math.cos(lam)
    Y = (Nn + h) * math.cos(phi) * math.sin(lam)
    Z = (Nn * (1 - e2) + h) * math.sin(phi)
    rx = math.radians(float(P.get("rx") or 0) / 3600.0)
    ry = math.radians(float(P.get("ry") or 0) / 3600.0)
    rz = math.radians(float(P.get("rz") or 0) / 3600.0)
    k = 1.0 + float(P.get("scale") or 0) * 1e-6
    dx, dy, dz = (float(P.get("dx") or 0), float(P.get("dy") or 0),
                  float(P.get("dz") or 0))
    if str(P.get("rotation_convention") or "").lower().startswith("pos"):  # 坐标轴约定
        rx, ry, rz = -rx, -ry, -rz
    X2 = dx + k * (X - rz * Y + ry * Z)
    Y2 = dy + k * (rz * X + Y - rx * Z)
    Z2 = dz + k * (-ry * X + rx * Y + Z)
    # 反算（用同一椭球近似目标，七参数是 cm 级修正，够用）
    p = math.atan2(Z2, math.sqrt(X2 * X2 + Y2 * Y2))
    for _ in range(6):
        Nn2 = a / math.sqrt(1 - e2 * math.sin(p) ** 2)
        p = math.atan2(Z2 + e2 * Nn2 * math.sin(p), math.sqrt(X2 ** 2 + Y2 ** 2))
    lam2 = math.atan2(Y2, X2)
    h2 = math.sqrt(X2 * X2 + Y2 * Y2) / math.cos(p) - a / math.sqrt(
        1 - e2 * math.sin(p) ** 2)
    return math.degrees(lam2), math.degrees(p), h2


# ────────────────────────── ③ WGS84 ↔ GCJ-02 ──────────────────────────
def _out_of_china(lon, lat):
    return not (73.66 < lon < 135.05 and 3.86 < lat < 53.55)


def _tlat(x, y):
    r = (-100.0 + 2.0 * x + 3.0 * y + 0.2 * y * y + 0.1 * x * y
         + 0.2 * math.sqrt(abs(x)))
    r += (20.0 * math.sin(6.0 * x * math.pi) + 20.0 * math.sin(2.0 * x * math.pi)) * 2.0 / 3.0
    r += (20.0 * math.sin(y * math.pi) + 40.0 * math.sin(y / 3.0 * math.pi)) * 2.0 / 3.0
    r += (160.0 * math.sin(y / 12.0 * math.pi) + 320 * math.sin(y * math.pi / 30.0)) * 2.0 / 3.0
    return r


def _tlon(x, y):
    r = (300.0 + x + 2.0 * y + 0.1 * x * x + 0.1 * x * y
         + 0.1 * math.sqrt(abs(x)))
    r += (20.0 * math.sin(6.0 * x * math.pi) + 20.0 * math.sin(2.0 * x * math.pi)) * 2.0 / 3.0
    r += (20.0 * math.sin(x * math.pi) + 40.0 * math.sin(x / 3.0 * math.pi)) * 2.0 / 3.0
    r += (150.0 * math.sin(x / 12.0 * math.pi) + 300.0 * math.sin(x / 30.0 * math.pi)) * 2.0 / 3.0
    return r


def wgs84_to_gcj(lon, lat):
    if _out_of_china(lon, lat):
        return lon, lat
    dlat = _tlat(lon - 105.0, lat - 35.0)
    dlon = _tlon(lon - 105.0, lat - 35.0)
    rad = math.radians(lat)
    magic = 1 - _GCJ_EE * math.sin(rad) ** 2
    sq = math.sqrt(magic)
    dlat = (dlat * 180.0) / ((_GCJ_A * (1 - _GCJ_EE)) / (magic * sq) * math.pi)
    dlon = (dlon * 180.0) / (_GCJ_A / sq * math.cos(rad) * math.pi)
    return lon + dlon, lat + dlat


def gcj_to_wgs84(lon, lat):
    """迭代反解（高德坐标 → WGS84），收敛到 1e-9°。"""
    if _out_of_china(lon, lat):
        return lon, lat
    wlon, wlat = lon, lat
    for _ in range(6):
        glon, glat = wgs84_to_gcj(wlon, wlat)
        wlon += lon - glon
        wlat += lat - glat
    return wlon, wlat


# ────────────────────────── ④ Web Mercator 瓦片像素 ──────────────────────────
def merc_norm(lon, lat):
    """→ 归一化世界坐标 (0..1)，原点左上。"""
    lat = max(-85.05112878, min(85.05112878, lat))
    x = (lon + 180.0) / 360.0
    s = math.sin(math.radians(lat))
    y = 0.5 - math.log((1 + s) / (1 - s)) / (4 * math.pi)
    return x, y


def merc_px(lon, lat, z):
    x, y = merc_norm(lon, lat)
    n = 256.0 * (2 ** z)
    return x * n, y * n


def zoom_for_scale(scale_px_per_m, lat, lo=3, hi=19):
    """按「屏幕像素/米」挑一个瓦片层级（保证瓦片分辨率与屏幕接近）。"""
    mpp_screen = 1.0 / max(1e-9, scale_px_per_m)          # 每屏幕像素多少米
    mpp_equator = 156543.03392804097 * math.cos(math.radians(lat))
    z = math.log2(max(1e-6, mpp_equator / max(1e-9, mpp_screen)))
    return int(max(lo, min(hi, round(z))))


class MapProj:
    """本地平面坐标 ⇄ 高德瓦片像素。把上面三步串起来，并缓存正/反变换。

    lonlat 输入（SHP 本身就是经纬度）时 `is_lonlat=True`，直接跳过投影反算；
    此时 (E,N) 约定为 (经度, 纬度)。
    """

    def __init__(self, params=None, is_lonlat=False):
        self.p = dict(BUILTIN_PARAMS)
        if params:
            self.p.update(params)
        self.is_lonlat = is_lonlat
        self._wgs_cache = {}

    # 平面 → WGS84 经纬度
    def to_wgs(self, e, n):
        if self.is_lonlat:
            return e, n
        key = (round(e, 3), round(n, 3))
        hit = self._wgs_cache.get(key)
        if hit is not None:
            return hit
        lon, lat = _tm_inverse(e, n, self.p)
        if self.p.get("use_7param"):
            lon, lat, _h = _helmert(lon, lat, float(self.p.get("prj_height") or 0), self.p)
        if len(self._wgs_cache) > 20000:
            self._wgs_cache.clear()
        self._wgs_cache[key] = (lon, lat)
        return lon, lat

    def to_gcj(self, e, n):
        lon, lat = self.to_wgs(e, n)
        return wgs84_to_gcj(lon, lat)

    def to_px(self, e, n, z):
        lon, lat = self.to_gcj(e, n)
        return merc_px(lon, lat, z)

    def lat0(self, n=0.0):
        return self.to_wgs(0.0, n)[1] if not self.is_lonlat else n


def tile_url(style, z, x, y, srv=1):
    """高德栅格瓦片地址（不需 key）。

    vector = style 7（标准图，路网/街区有底色，比 style 8 的浅色版更看得清）；
    sat = style 6（影像）+ style 8 注记层（webst），影像没注记等于盲图。
    """
    if style == "sat":
        return (f"https://webst0{srv}.is.autonavi.com/appmaptile?"
                f"style=6&x={x}&y={y}&z={z}")
    if style == "satlabel":
        return (f"https://webst0{srv}.is.autonavi.com/appmaptile?"
                f"style=8&x={x}&y={y}&z={z}")
    return (f"https://webrd0{srv}.is.autonavi.com/appmaptile?"
            f"lang=zh_cn&size=1&scale=1&style=7&x={x}&y={y}&z={z}")
