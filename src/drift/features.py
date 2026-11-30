"""Số đo cho drift: tính từ bảng điểm GPS của MỘT user, sau bước làm sạch (cái model thật sự nhìn thấy).

Các số đo đầu vào (mức ngày và mức user):
  - daily_points     : số điểm GPS sạch mỗi ngày địa phương có dữ liệu (mảng)
  - daily_night_share: tỉ lệ điểm GPS sạch rơi vào khung đêm (20h-7h giờ địa phương) của từng ngày (mảng)
  - daily_median_gap_s: trung vị khoảng cách thời gian (giây) giữa 2 điểm liên tiếp trong từng ngày (mảng)
  - filtered_rate    : tỉ lệ điểm bị bộ lọc loại bỏ = 1 - n_clean / n_points (mức user)
  - night_share      : tỉ lệ điểm GPS sạch rơi vào khung đêm (mức user, để tham khảo / tương thích)
  - has_home, has_office, home_lat, home_lon, flags, conf_home: kết quả từ pipeline model
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

SRC = Path(__file__).resolve().parents[1]
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))
import infer                                              # noqa: E402
import models                                             # noqa: E402
from places import home_office_conf as hoc                # noqa: E402
from preprocess.clean_trajectory import filter_track      # noqa: E402
from stays.detect import stays_for_user                   # noqa: E402

# infer.MAX_POINTS (1 triệu điểm) là giới hạn payload của API POST /v1/infer, không phải của model; batch Lambda không bị giới hạn này.
# Thí nghiệm drift có 3 user vượt mức (017, 128, 153), nên nới giới hạn ở đây (chỉ trong tiến trình này).
infer.MAX_POINTS = 50_000_000

NIGHT_START_H, NIGHT_END_H = 20, 7                       # cùng khung đêm với model (night 20-7)


def _clean_with_count(points: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    """Làm sạch đúng như infer.infer và trả về (bảng sạch có local_time, số điểm thô ban đầu)."""
    raw = infer._points(points)
    clean, _ = filter_track(raw, time_min=infer.TIME_MIN, time_max=infer.TIME_MAX)
    return clean, int(len(raw))


def clean_points(points: pd.DataFrame) -> pd.DataFrame:
    """Làm sạch đúng như infer.infer (cùng _points và filter_track). Trả về bảng có local_time."""
    clean, _ = _clean_with_count(points)
    return clean


def is_night(local_time: pd.Series) -> np.ndarray:
    h = local_time.dt.hour.to_numpy()
    return (h >= NIGHT_START_H) | (h < NIGHT_END_H)


def user_features_from_clean(clean: pd.DataFrame, n_points: int) -> dict:
    """Số đo đầu vào từ bảng điểm đã làm sạch. Các trường `daily_*` là mảng theo ngày địa phương."""
    n_clean = int(len(clean))
    filtered_rate = float(1.0 - n_clean / max(n_points, 1)) if n_points > 0 else 0.0
    if n_clean < 2:
        empty_i = np.array([], dtype=int)
        empty_f = np.array([], dtype=float)
        return {"n_points": int(n_points), "n_clean": n_clean, "n_days": 0, "filtered_rate": filtered_rate,
                "night_share": np.nan, "median_gap_s": np.nan,
                "daily_points": empty_i, "daily_night_share": empty_f, "daily_median_gap_s": empty_f}

    day = clean["local_time"].dt.normalize()
    day_np = day.to_numpy()
    daily_points = day.value_counts().sort_index().to_numpy(dtype=int)

    night_mask = is_night(clean["local_time"])
    daily_night_share = pd.Series(night_mask.astype(float)).groupby(day_np).mean().sort_index().to_numpy(dtype=float)

    dt = np.diff(clean["timestamp"].to_numpy("datetime64[s]").astype("int64"))
    same_day = day_np[:-1] == day_np[1:]
    if same_day.any():
        daily_median_gap_s = (pd.Series(dt[same_day].astype(float))
                              .groupby(day_np[:-1][same_day]).median().sort_index().to_numpy(dtype=float))
    else:
        daily_median_gap_s = np.array([], dtype=float)

    return {"n_points": int(n_points), "n_clean": n_clean, "n_days": int(day.nunique()),
            "filtered_rate": filtered_rate,
            "night_share": float(night_mask.mean()),
            "median_gap_s": float(np.median(dt)),
            "daily_points": daily_points,
            "daily_night_share": daily_night_share,
            "daily_median_gap_s": daily_median_gap_s}


def user_features(points: pd.DataFrame) -> dict:
    """Số đo đầu vào của một user từ bảng điểm thô."""
    clean, n_points = _clean_with_count(points)
    return user_features_from_clean(clean, n_points)


def home_result_from_clean(clean: pd.DataFrame, model: str, user: str) -> dict:
    """Kết quả home/office trực tiếp từ bảng đã làm sạch (khớp hoàn toàn logic infer.infer)."""
    if len(clean) < 2:
        return {"has_home": False, "has_office": False, "home_lat": np.nan, "home_lon": np.nan,
                "flags": "error:too_few_points", "conf_home": np.nan}
    mdl = models.get_model(model)
    stays = stays_for_user(clean, user)
    if stays.empty:
        return {"has_home": False, "has_office": False, "home_lat": np.nan, "home_lon": np.nan,
                "flags": "no_stays", "conf_home": np.nan}
    places, s = mdl.places_for_user(stays, user)
    res = hoc.infer_user(s)
    flags = [f for f in str(res.get("flags") or "").split(";") if f]
    if clean["tz_name"].astype(str).nunique() > 1:
        flags.append("multi_timezone")
    h, o = infer.location(places, res, "home"), infer.location(places, res, "office")
    return {"has_home": h is not None, "has_office": o is not None,
            "home_lat": h["lat"] if h else np.nan, "home_lon": h["lon"] if h else np.nan,
            "flags": ";".join(flags), "conf_home": (h or {}).get("confidence", np.nan)}


def home_result(points: pd.DataFrame, model: str, user: str) -> dict:
    """Kết quả home/office từ infer.infer; lỗi đầu vào (quá ít điểm...) coi như không có home."""
    try:
        r = infer.infer(points, model, user)
    except infer.InferError as e:
        return {"has_home": False, "has_office": False, "home_lat": np.nan, "home_lon": np.nan,
                "flags": f"error:{e.code}", "conf_home": np.nan}
    h, o = r.get("home"), r.get("office")
    return {"has_home": h is not None, "has_office": o is not None,
            "home_lat": h["lat"] if h else np.nan, "home_lon": h["lon"] if h else np.nan,
            "flags": ";".join(r.get("flags") or []), "conf_home": (h or {}).get("confidence", np.nan)}
