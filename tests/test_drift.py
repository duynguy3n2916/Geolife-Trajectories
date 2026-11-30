"""Test cho src/drift: psi, perturb, features. Dữ liệu tổng hợp, không cần data/."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from drift import features, perturb, psi  # noqa: E402
from geo import haversine_m               # noqa: E402


def _points(n=100, start="2008-10-23 00:00:00", freq="5s"):
    t = pd.date_range(start, periods=n, freq=freq, tz="UTC")
    return pd.DataFrame({"lat": 39.9 + np.arange(n) * 1e-5, "lon": 116.3, "timestamp": t})


def test_psi_identical_is_zero():
    x = np.random.default_rng(0).normal(size=5000)
    assert psi.psi(x, x) == pytest.approx(0, abs=1e-9)


def test_psi_grows_with_shift():
    rng = np.random.default_rng(0)
    ref = rng.normal(size=20000)
    p = [psi.psi(ref, rng.normal(d, 1, 20000)) for d in (0, 0.3, 0.6, 1.0)]
    assert p == sorted(p) and p[0] < 0.02 and p[-1] > 0.25


def test_psi_hand_example():
    # ví dụ trong notes: mốc 10/20/30/25/15 %, hôm nay 30/30/20/12/8 % -> 0,44
    ref_p = np.array([.10, .20, .30, .25, .15])
    cur_p = np.array([.30, .30, .20, .12, .08])
    assert float(np.sum((cur_p - ref_p) * np.log(cur_p / ref_p))) == pytest.approx(0.44, abs=0.005)


def test_psi_empty_bin_is_finite():
    assert np.isfinite(psi.psi(np.arange(100), np.full(100, 5.0), bins=10))


def test_null_psi_small_sample_is_noisy():
    rng = np.random.default_rng(1)
    vals = {f"{i:03d}": rng.lognormal(2, 0.7, 20) for i in range(57)}
    null = psi.null_psi(vals, n_rep=50, bins=10, seed=0)
    assert len(null) == 50 and (null >= 0).all()


def test_bootstrap_null_psi_smaller_than_split_half():
    rng = np.random.default_rng(7)
    vals = {f"{i:03d}": rng.lognormal(2, 0.7, 60) for i in range(100)}
    boot = psi.bootstrap_null_psi(vals, n_rep=100, bins=10, seed=0)
    split = psi.null_psi(vals, n_rep=100, bins=10, seed=0)
    assert len(boot) == 100 and (boot >= 0).all()
    assert np.median(boot) < np.median(split)


def test_bootstrap_rate_diff():
    flags = {f"{i:03d}": (i < 80) for i in range(100)}
    diff = psi.bootstrap_rate_diff(flags, n_rep=100, seed=0)
    assert len(diff) == 100 and (diff >= 0).all() and np.percentile(diff, 95) < 15.0


def test_downsample_keeps_one_in_k_and_originals_untouched():
    p = _points(100)
    before = p.copy()
    d = perturb.downsample(p, 5)
    assert len(d) == 20
    assert d["timestamp"].iloc[1] - d["timestamp"].iloc[0] == pd.Timedelta(seconds=25)
    pd.testing.assert_frame_equal(p, before)


def test_shift_hours():
    p = _points(10)
    s = perturb.shift_hours(p, 6)
    assert (s["timestamp"] - p["timestamp"] == pd.Timedelta(hours=6)).all()
    assert (s["lat"] == p["lat"]).all()


def test_gps_noise_magnitude_and_originals_untouched():
    p = _points(2000)
    before = p.copy()
    noisy = perturb.gps_noise(p, sigma_m=50.0, seed=42)
    pd.testing.assert_frame_equal(p, before)
    dist = haversine_m(p["lat"].to_numpy(), p["lon"].to_numpy(), noisy["lat"].to_numpy(), noisy["lon"].to_numpy())
    # 2D Gaussian sigma=50m có RMS khoảng sqrt(2)*50 ≈ 70.7m
    assert 60.0 < float(np.sqrt(np.mean(dist ** 2))) < 82.0


def test_drop_night_removes_night_hours_only():
    # 2008-10-23 18:00 UTC = 2008-10-24 02:00 giờ Bắc Kinh (Asia/Shanghai, UTC+8) -> nằm trong 20h-7h
    p_night = _points(20, start="2008-10-23 18:00:00", freq="60s")
    p_day = _points(20, start="2008-10-24 04:00:00", freq="60s")    # 12:00 trưa Bắc Kinh
    p = pd.concat([p_night, p_day], ignore_index=True)
    out = perturb.drop_night(p, frac=1.0, seed=0)
    assert len(out) == len(p_day)
    assert (out["timestamp"] == p_day["timestamp"]).all()


def test_variants_include_control_and_four_families():
    v = perturb.variants()
    names = [x[0] for x in v]
    assert v[0][0] == "none" and v[0][2](_points(5)).equals(_points(5))
    assert set(names) == {"none", "downsample", "gps_noise", "shift_hours", "drop_night"}


def test_features_daily_arrays():
    p = _points(30, start="2008-10-23 04:00:00", freq="10s")
    f = features.user_features(p)
    assert f["n_points"] == 30 and f["n_clean"] == 30 and f["n_days"] == 1
    assert f["filtered_rate"] == pytest.approx(0.0)
    assert len(f["daily_points"]) == 1 and f["daily_points"][0] == 30
    assert len(f["daily_night_share"]) == 1
    assert len(f["daily_median_gap_s"]) == 1 and f["daily_median_gap_s"][0] == pytest.approx(10.0)


def test_drop_night_ignores_invalid_coordinates():
    # GeoLife có điểm rác (vĩ độ 400): không được làm hỏng, và điểm rác được giữ nguyên cho bước làm sạch xử lý
    t = pd.date_range("2008-10-23 00:00:00", periods=96, freq="1h", tz="UTC")
    p = pd.DataFrame({"lat": 39.9, "lon": 116.3, "timestamp": t})
    p.loc[5, "lat"] = 400.25
    p.loc[6, "lon"] = 500.0
    out = perturb.drop_night(p, 1.0)
    assert (out["lat"] > 90).sum() == 1 and (out["lon"] > 180).sum() == 1
    assert len(out) < len(p)
