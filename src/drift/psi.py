"""Điểm lệch (PSI) giữa hai tập số, và mức "tự nhảy" khi không có drift.

PSI = Σ (cur_i − ref_i) × ln(cur_i / ref_i), với ref_i, cur_i là TỈ LỆ rơi vào bin i. Bin chia theo phân vị của mốc.
Mỗi ô đếm được cộng 0,5 (làm trơn) để bin rỗng không làm ln(0). Cách làm trơn ảnh hưởng số PSI khi mẫu nhỏ nên cố định ở đây.

Thuần numpy, không phụ thuộc scipy.
"""
from __future__ import annotations

import numpy as np

SMOOTH = 0.5


def make_edges(ref, bins: int = 10) -> np.ndarray:
    """Mép bin theo phân vị của mốc (bỏ mép trùng nhau). Hai đầu là ±vô cực để mọi giá trị đều rơi vào một bin."""
    ref = np.asarray(ref, dtype=float)
    ref = ref[np.isfinite(ref)]
    edges = np.unique(np.quantile(ref, np.linspace(0, 1, bins + 1)))
    if len(edges) < 3:                       # mốc gần như hằng số: chỉ còn 1-2 bin
        edges = np.array([-np.inf, np.inf]) if len(edges) < 2 else np.array([-np.inf, edges[0], np.inf])
        return edges
    edges[0], edges[-1] = -np.inf, np.inf
    return edges


def shares(x, edges: np.ndarray) -> np.ndarray:
    """Tỉ lệ (đã làm trơn) của x trong từng bin."""
    x = np.asarray(x, dtype=float)
    x = x[np.isfinite(x)]
    counts = np.histogram(x, edges)[0] + SMOOTH
    return counts / counts.sum()


def psi(ref, cur, bins: int = 10, edges: np.ndarray | None = None) -> float:
    """PSI của cur so với ref. Truyền `edges` để dùng mép bin đã đóng băng của mốc."""
    edges = make_edges(ref, bins) if edges is None else edges
    pr, pc = shares(ref, edges), shares(cur, edges)
    return float(np.sum((pc - pr) * np.log(pc / pr)))


def psi_terms(ref, cur, bins: int = 10) -> np.ndarray:
    """Phần đóng góp của từng bin vào PSI (để biết bin nào lệch nhất)."""
    edges = make_edges(ref, bins)
    pr, pc = shares(ref, edges), shares(cur, edges)
    return (pc - pr) * np.log(pc / pr)


def null_psi(values_by_user: dict, n_rep: int = 500, bins: int = 10, seed: int = 0) -> np.ndarray:
    """PSI giữa hai nửa NGẪU NHIÊN của tập user (cùng nguồn nên không có drift thật).

    values_by_user: {user: mảng số của user đó}. Chia theo USER vì các giá trị của cùng một user không độc lập.
    Lưu ý: so N/2 với N/2 làm phương sai mẫu lớn hơn so với khi chạy batch đủ N user trên mốc cố định.
    """
    rng = np.random.default_rng(seed)
    users = np.array(sorted(values_by_user))
    half = len(users) // 2
    out = np.empty(n_rep)
    for i in range(n_rep):
        perm = rng.permutation(users)
        a = np.concatenate([np.atleast_1d(values_by_user[u]) for u in perm[:half]])
        b = np.concatenate([np.atleast_1d(values_by_user[u]) for u in perm[half:]])
        out[i] = psi(a, b, bins)
    return out


def bootstrap_null_psi(values_by_user: dict, n_rep: int = 500, bins: int = 10, seed: int = 0) -> np.ndarray:
    """Mức tự nhảy PSI khi lấy mẫu lại đủ N user (cluster bootstrap theo user) và so với MỘT mốc cố định.

    Đóng băng mép bin `edges` trên toàn bộ mốc trước khi lặp, phản ánh đúng cách so một đợt batch đủ cỡ
    với mốc cố định trên production.
    """
    rng = np.random.default_rng(seed)
    users = np.array(sorted(values_by_user))
    ref_all = np.concatenate([np.atleast_1d(values_by_user[u]) for u in users])
    edges = make_edges(ref_all, bins)
    out = np.empty(n_rep)
    for i in range(n_rep):
        pick = rng.choice(users, size=len(users), replace=True)
        cur = np.concatenate([np.atleast_1d(values_by_user[u]) for u in pick])
        out[i] = psi(ref_all, cur, edges=edges)
    return out


def null_rate_diff(flags_by_user: dict, n_rep: int = 500, seed: int = 0) -> np.ndarray:
    """Chênh lệch tỉ lệ (điểm %) giữa hai nửa ngẫu nhiên, ví dụ % user có home. Trả về |hiệu| theo điểm %."""
    rng = np.random.default_rng(seed)
    users = np.array(sorted(flags_by_user))
    half = len(users) // 2
    v = np.array([float(flags_by_user[u]) for u in users])
    out = np.empty(n_rep)
    for i in range(n_rep):
        perm = rng.permutation(len(users))
        out[i] = 100 * abs(v[perm[:half]].mean() - v[perm[half:]].mean())
    return out


def bootstrap_rate_diff(values_by_user: dict, n_rep: int = 500, seed: int = 0) -> np.ndarray:
    """Chênh lệch trung bình (điểm %) khi lấy mẫu lại đủ N user so với giá trị gốc cố định."""
    rng = np.random.default_rng(seed)
    users = sorted(values_by_user)
    v = np.array([float(values_by_user[u]) for u in users])
    ref_mean = float(v.mean())
    out = np.empty(n_rep)
    for i in range(n_rep):
        pick = rng.integers(0, len(v), size=len(v))
        out[i] = 100.0 * abs(float(v[pick].mean()) - ref_mean)
    return out
