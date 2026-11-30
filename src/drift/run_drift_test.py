"""Bản test drift (CP3): tính số đo gốc, đo mức tự nhảy (bootstrap trên mốc cố định), rồi chạy các cách sửa dữ liệu.

Chạy từ thư mục gốc dự án:
    python -m src.drift.run_drift_test --step reference     # bước 1: số đo gốc của tập validation
    python -m src.drift.run_drift_test --step null          # bước 2: mức tự nhảy khi không drift (cần reference)
    python -m src.drift.run_drift_test --step experiment    # bước 3: các cách sửa x các mức (cần reference)
    python -m src.drift.run_drift_test --step temporal      # bước 4: kiểm tra ổn định ngày chẵn/lẻ (PctHomeChanged)
    python -m src.drift.run_drift_test --step all
Tuỳ chọn: --users 001,002 (mặc định: val trong data/split/users.csv, bỏ excluded), --points-dir, --out, --models, --n-rep.

Chỉ ĐỌC data/interim/points. Bản đã sửa nằm trong bộ nhớ, không ghi ra đĩa. Kết quả ghi vào reports/drift/.
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve()
SRC = HERE.parents[1]
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))
from drift import features, perturb, psi                  # noqa: E402
from geo import haversine_m                               # noqa: E402

ROOT = SRC.parent
MOVED_M = 200.0                      # home dịch quá 200 m coi là "đổi nhà" (bằng bán kính place của model)
BINS = 10                            # số bin phân vị cho cả 3 đặc trưng mức ngày (mỗi đặc trưng ~7.400 ngày)


def val_users(csv: Path) -> list[str]:
    u = pd.read_csv(csv, dtype=str)
    u = u[(u["group"] == "val") & (u["excluded"].astype(str).str.lower() != "true")]
    return sorted(u["user"])


def load_points(points_dir: Path, user: str) -> pd.DataFrame:
    return pd.read_parquet(points_dir / f"{user}.parquet", columns=["lat", "lon", "timestamp"])


def measure(points: pd.DataFrame, model: str, user: str) -> tuple[dict, dict[str, np.ndarray]]:
    """Làm sạch MỘT lần rồi tính cả đặc trưng đầu vào lẫn kết quả home/office."""
    clean, n_points = features._clean_with_count(points)
    f = features.user_features_from_clean(clean, n_points)
    daily = {
        "points": f.pop("daily_points"),
        "night_share": f.pop("daily_night_share"),
        "median_gap_s": f.pop("daily_median_gap_s"),
    }
    return f | features.home_result_from_clean(clean, model, user), daily


def _join_arr(arr: np.ndarray, fmt: str) -> str:
    if len(arr) == 0:
        return ""
    return ";".join(fmt.format(x) for x in arr.tolist())


def _parse_arr(s, dtype=float) -> np.ndarray:
    if s is None or (isinstance(s, float) and np.isnan(s)):
        return np.array([], dtype=dtype)
    text = str(s).strip()
    if not text or text == "nan":
        return np.array([], dtype=dtype)
    return np.array([dtype(x) for x in text.split(";") if x != "" and x != "nan"], dtype=dtype)


def run_reference(users, points_dir: Path, model: str, out: Path) -> pd.DataFrame:
    rows, daily_rows = [], []
    t0 = time.time()
    for i, u in enumerate(users, 1):
        row, d = measure(load_points(points_dir, u), model, u)
        rows.append({"user": u} | row)
        daily_rows.append({
            "user": u,
            "daily_points": _join_arr(d["points"], "{:d}"),
            "daily_night_share": _join_arr(d["night_share"], "{:.4f}"),
            "daily_median_gap_s": _join_arr(d["median_gap_s"], "{:.1f}"),
        })
        print(f"[reference {i}/{len(users)}] {u}: {row['n_clean']} điểm sạch, home={row['has_home']}  ({time.time() - t0:.0f}s)", flush=True)
    ref = pd.DataFrame(rows)
    out.mkdir(parents=True, exist_ok=True)
    ref.to_csv(out / f"reference_{model}.csv", index=False)
    pd.DataFrame(daily_rows).to_csv(out / f"reference_daily_{model}.csv", index=False)
    return ref


def read_reference(out: Path, model: str) -> tuple[pd.DataFrame, dict[str, dict[str, np.ndarray]]]:
    ref = pd.read_csv(out / f"reference_{model}.csv", dtype={"user": str})
    dd = pd.read_csv(out / f"reference_daily_{model}.csv", dtype={"user": str})
    daily = {"points": {}, "night_share": {}, "median_gap_s": {}}
    for r in dd.itertuples():
        daily["points"][r.user] = _parse_arr(r.daily_points, int)
        daily["night_share"][r.user] = _parse_arr(r.daily_night_share, float)
        daily["median_gap_s"][r.user] = _parse_arr(r.daily_median_gap_s, float)
    return ref, daily


def _concat_nonempty(arrays: list[np.ndarray]) -> np.ndarray:
    nonempty = [a for a in arrays if len(a) > 0]
    return np.concatenate(nonempty) if nonempty else np.array([], dtype=float)


def run_null(ref: pd.DataFrame, daily: dict[str, dict[str, np.ndarray]], out: Path, n_rep: int, model: str) -> pd.DataFrame:
    """Ước lượng mức tự nhảy khi KHÔNG có drift bằng cluster bootstrap theo user trên mốc cố định."""
    r = ref.set_index("user")
    pts_by_u = {u: daily["points"][u] for u in ref["user"] if len(daily["points"].get(u, [])) > 0}
    night_by_u = {u: daily["night_share"][u] for u in ref["user"] if len(daily["night_share"].get(u, [])) > 0}
    gap_by_u = {u: daily["median_gap_s"][u] for u in ref["user"] if len(daily["median_gap_s"].get(u, [])) > 0}
    filt_by_u = {u: float(r.loc[u, "filtered_rate"]) for u in ref["user"]}
    home_by_u = {u: bool(r.loc[u, "has_home"]) for u in ref["user"]}

    samples = pd.DataFrame({
        "psi_points_per_day": psi.bootstrap_null_psi(pts_by_u, n_rep, BINS, seed=1),
        "psi_night_share": psi.bootstrap_null_psi(night_by_u, n_rep, BINS, seed=2),
        "psi_median_gap_s": psi.bootstrap_null_psi(gap_by_u, n_rep, BINS, seed=3),
        "filtered_rate_diff_pts": psi.bootstrap_rate_diff(filt_by_u, n_rep, seed=4),
        "home_rate_diff_pts": psi.bootstrap_rate_diff(home_by_u, n_rep, seed=5),
    })
    samples.to_csv(out / f"null_samples_{model}.csv", index=False)
    summ = samples.describe(percentiles=[.5, .95, .99]).loc[["50%", "95%", "99%", "max"]].round(3)
    summ.to_csv(out / f"null_summary_{model}.csv")
    print("\nMức tự nhảy khi KHÔNG drift (cluster bootstrap %d lần, %d user):\n%s" % (n_rep, len(ref), summ.to_string()))
    return summ


def run_experiment(users, points_dir: Path, model: str, out: Path, ref: pd.DataFrame,
                   daily: dict[str, dict[str, np.ndarray]]) -> pd.DataFrame:
    r = ref.set_index("user")
    ref_pts = _concat_nonempty([daily["points"].get(u, np.array([])) for u in users])
    ref_night = _concat_nonempty([daily["night_share"].get(u, np.array([])) for u in users])
    ref_gap = _concat_nonempty([daily["median_gap_s"].get(u, np.array([])) for u in users])

    edges_pts = psi.make_edges(ref_pts, BINS)
    edges_night = psi.make_edges(ref_night, BINS)
    edges_gap = psi.make_edges(ref_gap, BINS)

    base_has = r["has_home"].astype(bool)
    n_with_home = int(base_has.loc[users].sum())
    base_filt_pct = 100.0 * float(r.loc[users, "filtered_rate"].mean())

    user_rows, agg = [], []
    cache = {u: load_points(points_dir, u) for u in users}
    for name, level, fn in perturb.variants():
        t0 = time.time()
        cur_pts, cur_night, cur_gap, per_user = [], [], [], []
        for u in users:
            row, d = measure(fn(cache[u]), model, u)
            cur_pts.append(d["points"])
            cur_night.append(d["night_share"])
            cur_gap.append(d["median_gap_s"])
            moved = (bool(base_has[u]) and row["has_home"] and
                     float(haversine_m(r.loc[u, "home_lat"], r.loc[u, "home_lon"], row["home_lat"], row["home_lon"])) > MOVED_M)
            lost = bool(base_has[u]) and not row["has_home"]
            per_user.append(row | {"user": u, "variant": name, "level": level, "moved": bool(moved), "lost": bool(lost)})
        user_rows += per_user
        pu = pd.DataFrame(per_user)
        arr_pts = _concat_nonempty(cur_pts)
        arr_night = _concat_nonempty(cur_night)
        arr_gap = _concat_nonempty(cur_gap)
        filt_pct = 100.0 * float(pu["filtered_rate"].mean())
        lost_pct = 100.0 * pu["lost"].sum() / max(n_with_home, 1)
        moved_pct = 100.0 * pu["moved"].sum() / max(n_with_home, 1)
        agg.append({
            "variant": name, "level": level, "n_users": len(users),
            "psi_points_per_day": psi.psi(ref_pts, arr_pts, edges=edges_pts) if len(arr_pts) else np.nan,
            "psi_night_share": psi.psi(ref_night, arr_night, edges=edges_night) if len(arr_night) else np.nan,
            "psi_median_gap_s": psi.psi(ref_gap, arr_gap, edges=edges_gap) if len(arr_gap) else np.nan,
            "filtered_rate_pct": round(filt_pct, 2),
            "filtered_diff_pts": round(abs(filt_pct - base_filt_pct), 2),
            "home_rate_pct": round(100.0 * pu["has_home"].mean(), 1),
            "pct_lost_home": round(lost_pct, 1),
            "pct_moved_home": round(moved_pct, 1),
            "pct_affected": round(lost_pct + moved_pct, 1),
            "mean_conf_home": round(float(pu["conf_home"].mean()), 1),
        })
        a = agg[-1]
        print(f"[experiment] {name:12s} {level:12s} pts={a['psi_points_per_day']:.3f} night={a['psi_night_share']:.3f} "
              f"gap={a['psi_median_gap_s']:.3f} filt={a['filtered_rate_pct']:.2f}% aff={a['pct_affected']:.1f}%  ({time.time() - t0:.0f}s)", flush=True)
    res = pd.DataFrame(agg).round(3)
    res.to_csv(out / f"experiment_{model}.csv", index=False)
    pd.DataFrame(user_rows).to_csv(out / f"experiment_users_{model}.csv", index=False)
    return res


def run_temporal_baseline(users, points_dir: Path, model: str, out: Path, ref: pd.DataFrame, min_days: int = 14) -> pd.DataFrame:
    """Chia mỗi user đủ dài (>= min_days) theo ngày chẵn / lẻ (không có drift thật) để đo mức tự dao động của home."""
    r = ref.set_index("user")
    eligible = [u for u in users if int(r.loc[u, "n_days"]) >= min_days]
    rows = []
    t0 = time.time()
    for u in eligible:
        p = load_points(points_dir, u)
        d_ord = p["timestamp"].to_numpy("datetime64[D]").astype("int64")
        odd_p = p[d_ord % 2 == 1]
        even_p = p[d_ord % 2 == 0]
        r1, _ = measure(odd_p, model, u)
        r2, _ = measure(even_p, model, u)
        changed = False
        dist_m = np.nan
        if r1["has_home"]:
            if not r2["has_home"]:
                changed = True
            else:
                dist_m = float(haversine_m(r1["home_lat"], r1["home_lon"], r2["home_lat"], r2["home_lon"]))
                changed = dist_m > MOVED_M
        rows.append({
            "user": u, "n_days": int(r.loc[u, "n_days"]),
            "odd_has_home": bool(r1["has_home"]), "even_has_home": bool(r2["has_home"]),
            "dist_m": round(dist_m, 1) if np.isfinite(dist_m) else np.nan,
            "changed": bool(changed),
        })
    df = pd.DataFrame(rows)
    df.to_csv(out / f"temporal_baseline_{model}.csv", index=False)
    with_home = df[df["odd_has_home"]]
    pct = 100.0 * with_home["changed"].mean() if len(with_home) else 0.0
    print(f"[temporal] {len(eligible)} user >= {min_days} ngày: {int(with_home['changed'].sum())}/{len(with_home)} ({pct:.1f}%) đổi/mất home giữa ngày chẵn và lẻ ({time.time() - t0:.0f}s)")
    return df


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--step", choices=["reference", "null", "experiment", "temporal", "all"], default="all")
    ap.add_argument("--users", help="danh sách user cách nhau dấu phẩy; mặc định: tập val")
    ap.add_argument("--points-dir", type=Path, default=ROOT / "data/interim/points")
    ap.add_argument("--users-csv", type=Path, default=ROOT / "data/split/users.csv")
    ap.add_argument("--out", type=Path, default=ROOT / "reports/drift")
    ap.add_argument("--models", default="dbscan-v2", help="cách nhau dấu phẩy")
    ap.add_argument("--n-rep", type=int, default=500)
    a = ap.parse_args()
    users = a.users.split(",") if a.users else val_users(a.users_csv)
    a.out.mkdir(parents=True, exist_ok=True)
    for model in a.models.split(","):
        if a.step in ("reference", "all"):
            run_reference(users, a.points_dir, model, a.out)
        ref, daily = read_reference(a.out, model)
        if a.step in ("null", "all"):
            run_null(ref, daily, a.out, a.n_rep, model)
        if a.step in ("experiment", "all"):
            run_experiment(users, a.points_dir, model, a.out, ref, daily)
        if a.step in ("temporal", "all"):
            run_temporal_baseline(users, a.points_dir, model, a.out, ref)


if __name__ == "__main__":
    main()
