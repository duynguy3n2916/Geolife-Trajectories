"""Bản gọn của drift alert: tính các số đo drift cho MỘT lần chạy, so với mốc, rồi đẩy lên CloudWatch.

Không có Lambda mới. Sau mỗi lần batch (hoặc khi demo), gọi compute() / print_cli() / push():
    m = compute(variant="none")          # hoặc "giữ 1/2", "+2 giờ", "nhiễu 50 m", "mất đêm 70%"...
    print_cli(m)                         # in lệnh aws để dán vào PowerShell
    push(m)                              # hoặc đẩy thẳng bằng boto3 (cần đăng nhập profile home-office)

Đẩy cả 5 metric vào namespace HomeOffice/Drift, dimension ModelVersion.
Có alarm CloudWatch (deploy/terraform/drift.tf):
    PsiPointsPerDay    điểm lệch số điểm GPS mỗi ngày so với mốc
    PsiNightShare      điểm lệch tỉ lệ điểm ban đêm (20h-7h) theo ngày so với mốc
    FilteredDiffPts    chênh lệch % điểm bị bộ lọc loại bỏ so với mốc (điểm %); bắt nhiễu GPS >= 50 m
Chỉ tham khảo, chưa có alarm:
    PsiMedianGap       điểm lệch trung vị khoảng cách giữa 2 điểm trong ngày (gần trùng PsiPointsPerDay)
    PctHomeChanged     % người mất nhà hoặc nhà dịch > 200 m so với mốc (ngưỡng 5.0 là tạm)
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

SRC = Path(__file__).resolve().parents[1]
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))
from drift import perturb, psi                                     # noqa: E402
from drift.run_drift_test import (BINS, MOVED_M, ROOT, _concat_nonempty, load_points, measure,  # noqa: E402
                                  read_reference)
from geo import haversine_m                                        # noqa: E402

NAMESPACE = "HomeOffice/Drift"
PROFILE, REGION = "home-office", "ap-southeast-1"
# Ngưỡng mặc định cập nhật theo p95 bootstrap từ notebooks/drift/16_drift_test.ipynb (dbscan-v2).
THRESHOLDS = {
    "PsiPointsPerDay": 0.05,
    "PsiNightShare": 0.02,
    "PsiMedianGap": 0.12,
    "FilteredDiffPts": 1.0,
    "PctHomeChanged": 5.0,
}
# Các số có alarm trong deploy/terraform/drift.tf; số còn lại chỉ in để tham khảo.
ALARMED = {"PsiPointsPerDay", "PsiNightShare", "FilteredDiffPts"}


def _variant_fn(level: str):
    for name, lv, fn in perturb.variants():
        if level in (name, lv):
            return fn
    raise ValueError(f"không có mức '{level}'. Có: {[lv for _, lv, _ in perturb.variants()]}")


def compute(variant: str = "none", model: str = "dbscan-v2", users=None,
            points_dir: Path = ROOT / "data/interim/points", out: Path = ROOT / "reports/drift") -> dict:
    """Các số đo drift của một lần chạy, so với mốc reports/drift/reference_<model>.csv."""
    ref, daily = read_reference(out, model)
    r = ref.set_index("user")
    users = list(users) if users is not None else list(r.index)
    fn = _variant_fn(variant)

    ref_pts = _concat_nonempty([daily["points"].get(u, np.array([])) for u in users])
    ref_night = _concat_nonempty([daily["night_share"].get(u, np.array([])) for u in users])
    ref_gap = _concat_nonempty([daily["median_gap_s"].get(u, np.array([])) for u in users])
    base_filt_pct = 100.0 * float(r.loc[users, "filtered_rate"].mean())

    cur_pts, cur_night, cur_gap, cur_filt = [], [], [], []
    changed, n_base = 0, 0
    for u in users:
        row, d = measure(fn(load_points(points_dir, u)), model, u)
        cur_pts.append(d["points"])
        cur_night.append(d["night_share"])
        cur_gap.append(d["median_gap_s"])
        cur_filt.append(row["filtered_rate"])
        if bool(r.loc[u, "has_home"]):
            n_base += 1
            lost = not row["has_home"]
            moved = (row["has_home"] and
                     float(haversine_m(r.loc[u, "home_lat"], r.loc[u, "home_lon"], row["home_lat"], row["home_lon"])) > MOVED_M)
            changed += bool(lost or moved)

    pts = _concat_nonempty(cur_pts)
    night = _concat_nonempty(cur_night)
    gap = _concat_nonempty(cur_gap)
    filt_diff = abs(100.0 * float(np.mean(cur_filt)) - base_filt_pct)
    return {
        "model": model, "variant": variant, "n_users": len(users),
        "PsiPointsPerDay": round(psi.psi(ref_pts, pts, edges=psi.make_edges(ref_pts, BINS)), 3) if len(pts) else float("nan"),
        "PsiNightShare": round(psi.psi(ref_night, night, edges=psi.make_edges(ref_night, BINS)), 3) if len(night) else float("nan"),
        "PsiMedianGap": round(psi.psi(ref_gap, gap, edges=psi.make_edges(ref_gap, BINS)), 3) if len(gap) else float("nan"),
        "FilteredDiffPts": round(filt_diff, 2),
        "PctHomeChanged": round(100.0 * changed / max(n_base, 1), 1),
    }


def verdict(m: dict, thresholds: dict | None = None) -> list[str]:
    """So từng số đo với ngưỡng. Chỉ số trong ALARMED mới làm alarm kêu; số còn lại chỉ tham khảo."""
    thrs = thresholds or THRESHOLDS
    out = []
    for k, thr in thrs.items():
        v = m[k]
        if v <= thr:
            note = "ổn"
        elif k in ALARMED:
            note = "VƯỢT, alarm sẽ kêu"
        else:
            note = "vượt (chỉ tham khảo, chưa có alarm)"
        out.append(f"{k:16s} = {v:7.3f}   ngưỡng {thr:5.2f}   -> {note}")
    return out


def cli_commands(m: dict) -> list[str]:
    """Lệnh aws (dán vào PowerShell, mỗi lệnh một dòng). Không có dấu ngoặc nhọn nên PowerShell không hiểu sai."""
    return [f"aws cloudwatch put-metric-data --namespace {NAMESPACE} --metric-name {k} "
            f"--dimensions ModelVersion={m['model']} --value {m[k]} --profile {PROFILE} --region {REGION}"
            for k in THRESHOLDS]


def print_cli(m: dict) -> None:
    print("\n".join(cli_commands(m)))


def push(m: dict, profile: str = PROFILE, region: str = REGION) -> None:
    """Đẩy thẳng bằng boto3. Cần đã đăng nhập profile (aws login). Lỗi đăng nhập thì dùng print_cli rồi dán lệnh."""
    import boto3
    cw = boto3.Session(profile_name=profile, region_name=region).client("cloudwatch")
    cw.put_metric_data(Namespace=NAMESPACE, MetricData=[
        {"MetricName": k, "Dimensions": [{"Name": "ModelVersion", "Value": m["model"]}], "Value": float(m[k])}
        for k in THRESHOLDS])
    print(f"Đã đẩy {len(THRESHOLDS)} metric lên {NAMESPACE} (ModelVersion={m['model']}).")
