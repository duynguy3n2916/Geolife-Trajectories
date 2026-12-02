"""Bản gọn của drift alert: tính các số đo drift cho MỘT lần chạy, so với mốc, rồi đẩy lên CloudWatch.

Không có Lambda mới. Sau mỗi lần batch (hoặc khi demo), gọi compute() / print_cli() / push():
    m = compute(variant="none")          # hoặc "giữ 1/2", "+2 giờ", "nhiễu 50 m", "mất đêm 70%"...
    print_cli(m)                         # in lệnh aws để dán vào PowerShell
    push(m)                              # hoặc đẩy thẳng bằng boto3 (cần đăng nhập profile home-office)

Sau batch, batch/run_batch.ps1 tự gọi (đo trên GPS thật trong S3, đúng dữ liệu Lambda batch đọc, rồi đẩy):
    python -m src.drift.push_metrics --from-s3 --push        (bỏ --push: chỉ đo và in)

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

import argparse
import hashlib
import io
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

SRC = Path(__file__).resolve().parents[1]
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))
from drift import perturb, psi                                     # noqa: E402
from drift.run_drift_test import (BINS, MOVED_M, ROOT, _concat_nonempty, load_points, measure,  # noqa: E402
                                  read_reference)
from preprocess.clean_trajectory import read_plt                    # noqa: E402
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


class S3Points:
    """GPS thật trong S3 (geolife/Data/<user>/Trajectory/*.plt), đúng nguồn Lambda batch đọc.

    Không tải lại file mà máy đã có bản giống hệt: so MD5 của file trong data/raw với ETag của S3 (mỗi file < 8 MB nên
    ETag là MD5); file khác hoặc thiếu thì tải từ S3. Bảng điểm được nhớ ở data/interim/drift_s3, khoá là danh sách
    (tên file, ETag), nên dữ liệu trên S3 đổi thì tự đọc lại.
    """
    RAW = ROOT / "data/raw/geolife/Data"
    CACHE = ROOT / "data/interim/drift_s3"

    def __init__(self, profile: str = PROFILE, region: str = REGION, prefix: str = "geolife/Data"):
        import boto3
        ses = boto3.Session(profile_name=profile, region_name=region)
        self.s3 = ses.client("s3")
        self.bucket = "home-office-lambda-sg-" + ses.client("sts").get_caller_identity()["Account"]
        self.prefix = prefix
        self.n_files = self.n_local = self.n_download = self.n_cached_users = 0

    def _read(self, user: str, key: str, etag: str):
        local = self.RAW / user / "Trajectory" / Path(key).name
        if local.exists():
            data = local.read_bytes()
            if hashlib.md5(data).hexdigest() == etag:
                return read_plt(io.BytesIO(data)), True
        data = self.s3.get_object(Bucket=self.bucket, Key=key)["Body"].read()
        return read_plt(io.BytesIO(data)), False

    def __call__(self, user: str) -> pd.DataFrame:
        objs = []
        for page in self.s3.get_paginator("list_objects_v2").paginate(
                Bucket=self.bucket, Prefix=f"{self.prefix}/{user}/Trajectory/"):
            objs += [(o["Key"], o["ETag"].strip('"')) for o in page.get("Contents", []) if o["Key"].endswith(".plt")]
        if not objs:
            raise FileNotFoundError(f"không có .plt của user {user} trong s3://{self.bucket}/{self.prefix}")
        objs.sort()
        self.n_files += len(objs)
        stamp = hashlib.md5(repr(objs).encode()).hexdigest()[:16]
        cached = self.CACHE / f"{user}_{stamp}.parquet"
        if cached.exists():
            self.n_cached_users += 1
            return pd.read_parquet(cached)
        with ThreadPoolExecutor(8) as ex:
            parts = list(ex.map(lambda o: self._read(user, *o), objs))
        self.n_local += sum(is_local for _, is_local in parts)
        self.n_download += sum(not is_local for _, is_local in parts)
        pts = (pd.concat([df for df, _ in parts], ignore_index=True)
               .sort_values("timestamp", kind="stable").reset_index(drop=True))
        self.CACHE.mkdir(parents=True, exist_ok=True)
        for old in self.CACHE.glob(f"{user}_*.parquet"):
            old.unlink()
        tmp = cached.with_suffix(".tmp")
        pts.to_parquet(tmp, index=False)
        tmp.replace(cached)
        return pts


def compute(variant: str = "none", model: str = "dbscan-v2", users=None,
            points_dir: Path = ROOT / "data/interim/points", out: Path = ROOT / "reports/drift",
            loader=None) -> dict:
    """Các số đo drift của một lần chạy, so với mốc reports/drift/reference_<model>.csv.

    loader(user) trả về bảng điểm; mặc định đọc points_dir trên máy, S3Points() đọc GPS thật trong S3.
    """
    loader = loader or (lambda u: load_points(points_dir, u))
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
        row, d = measure(fn(loader(u)), model, u)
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


def main() -> None:
    ap = argparse.ArgumentParser(description="Đo drift trên dữ liệu thật rồi (tuỳ chọn) đẩy CloudWatch.")
    ap.add_argument("--from-s3", action="store_true", help="đọc GPS trong S3 (nguồn của Lambda batch) thay vì data/interim/points")
    ap.add_argument("--push", action="store_true", help="đẩy metric lên CloudWatch")
    a = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")     # in tiếng Việt được cả khi chuyển hướng ra file
    loader = S3Points() if a.from_s3 else None
    m = compute(loader=loader)
    src = "data/interim/points trên máy"
    if loader:
        src = (f"s3://{loader.bucket}/{loader.prefix}: {loader.n_files} file .plt"
               f" ({loader.n_cached_users} user dùng cache đã khớp ETag; còn lại: {loader.n_local} file trên máy"
               f" trùng MD5 với S3, {loader.n_download} file tải mới)")
    print(f"Đã đo drift {m['model']} trên {m['n_users']} user. Dữ liệu: {src}")
    print("\n".join(verdict(m)))
    if a.push:
        push(m)


if __name__ == "__main__":
    main()
