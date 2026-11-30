"""Các cách SỬA dữ liệu GPS để tạo drift có kiểm soát. Mỗi hàm nhận bảng điểm (lat, lon, timestamp, ...) và trả về BẢN SAO đã sửa.

Không ghi ra đĩa, không đụng dữ liệu gốc. Cột timestamp phải là datetime có múi giờ UTC (như data/interim/points).
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

SRC = Path(__file__).resolve().parents[1]
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))
from preprocess.local_time import add_local_time  # noqa: E402

METERS_PER_DEG_LAT = 111_320.0


def downsample(points: pd.DataFrame, k: int) -> pd.DataFrame:
    """Giữ 1 trong k điểm (theo thứ tự thời gian). Giống điện thoại ghi thưa hơn / tiết kiệm pin."""
    if k < 1:
        raise ValueError("k phải >= 1")
    d = points.sort_values("timestamp", kind="stable")
    return d.iloc[::k].reset_index(drop=True)


def shift_hours(points: pd.DataFrame, hours: float) -> pd.DataFrame:
    """Cộng `hours` giờ vào mọi timestamp. Giống lỗi xử lý múi giờ (quên đổi UTC sang giờ địa phương)."""
    d = points.copy()
    d["timestamp"] = d["timestamp"] + pd.Timedelta(hours=hours)
    return d


def gps_noise(points: pd.DataFrame, sigma_m: float, seed: int = 42) -> pd.DataFrame:
    """Cộng nhiễu Gaussian độ lệch chuẩn `sigma_m` mét vào lat/lon. Giống tín hiệu GPS kém ở khu nhà cao tầng."""
    if sigma_m < 0:
        raise ValueError("sigma_m phải >= 0")
    d = points.copy()
    if sigma_m == 0 or d.empty:
        return d
    rng = np.random.default_rng(seed)
    dy = rng.normal(0.0, sigma_m, size=len(d))
    dx = rng.normal(0.0, sigma_m, size=len(d))
    lat = d["lat"].to_numpy(dtype=float)
    cos_lat = np.cos(np.deg2rad(np.clip(lat, -89.9, 89.9)))
    d["lat"] = lat + dy / METERS_PER_DEG_LAT
    d["lon"] = d["lon"].to_numpy(dtype=float) + dx / (METERS_PER_DEG_LAT * cos_lat)
    return d


def drop_night(points: pd.DataFrame, frac: float, seed: int = 42) -> pd.DataFrame:
    """Xoá điểm khung đêm (20h–7h giờ địa phương) ở `frac` số đêm có dữ liệu. Giống app bị tắt chạy nền ban đêm."""
    if not 0.0 <= frac <= 1.0:
        raise ValueError("frac phải nằm trong [0, 1]")
    if frac == 0.0 or points.empty:
        return points.copy()
    cols = list(points.columns)
    # Dữ liệu GeoLife có điểm rác (vd vĩ độ 400): không tính giờ địa phương cho chúng, giữ nguyên để bước làm sạch
    # xử lý như bình thường. Chỉ các điểm hợp lệ mới có thể bị coi là "ban đêm" và bị xoá.
    lat = pd.to_numeric(points["lat"], errors="coerce").to_numpy(dtype=float)
    lon = pd.to_numeric(points["lon"], errors="coerce").to_numpy(dtype=float)
    valid = np.isfinite(lat) & np.isfinite(lon) & (np.abs(lat) <= 90) & (np.abs(lon) <= 180)
    if not valid.any():
        return points.copy()
    loc = add_local_time(points.loc[valid].reset_index(drop=True))
    hour = loc["local_time"].dt.hour.to_numpy()
    night_v = (hour >= 20) | (hour < 7)
    if not night_v.any():
        return points.copy()
    # Gom đêm 20h–7h theo ngày bắt đầu đêm (trừ 7 giờ để 0h–6h59 thuộc đêm hôm trước)
    nights_v = (loc["local_time"] - pd.Timedelta(hours=7)).dt.normalize()
    night_dates = np.sort(nights_v[night_v].unique())
    night_mask = np.zeros(len(points), dtype=bool)
    night_mask[np.flatnonzero(valid)[night_v]] = True
    nights = pd.Series(pd.NaT, index=np.arange(len(points)), dtype=nights_v.dtype)
    nights.iloc[np.flatnonzero(valid)] = nights_v.to_numpy()
    n_drop = int(round(frac * len(night_dates)))
    if n_drop == 0:
        return points.copy()
    rng = np.random.default_rng(seed)
    chosen = set(rng.choice(night_dates, size=n_drop, replace=False))
    drop_mask = night_mask & nights.isin(chosen).to_numpy()
    return points.loc[~drop_mask, cols].reset_index(drop=True)


# (tên nhóm, nhãn mức, hàm sửa). Mức 0 là đối chứng "không sửa".
def variants() -> list[tuple[str, str, callable]]:
    out = [("none", "gốc", lambda p: p)]
    for k in (2, 5, 10):
        out.append(("downsample", f"giữ 1/{k}", lambda p, k=k: downsample(p, k)))
    for sig in (20, 50, 100):
        out.append(("gps_noise", f"nhiễu {sig} m", lambda p, s=sig: gps_noise(p, s)))
    for h in (2, 6):
        out.append(("shift_hours", f"+{h} giờ", lambda p, h=h: shift_hours(p, h)))
    for frac in (0.3, 0.7):
        out.append(("drop_night", f"mất đêm {int(round(frac * 100))}%", lambda p, f=frac: drop_night(p, f)))
    return out
