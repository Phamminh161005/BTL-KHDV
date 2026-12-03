"""Đo lại cận dưới và gap của bài toán A sau khi thêm cận dưới tĩnh (src/bounds.py).

Trước thay đổi, cận dưới CP-SAT báo trên medium/large luôn âm nên gap = 1 (experiments/results/perf.csv).
Script này giải lại medium/large với cùng cấu hình và ghi experiments/results/perf_bound.csv, gồm cả
cận dưới tĩnh tính từ dữ liệu (static_bound) để so sánh với cận solver báo (best_bound).

Chạy từ thư mục gốc:
    python -m experiments.bound_check --datasets medium large --strategies single two_phase --seeds 0
    python -m experiments.bound_check --time-limit 120 --workers 2     # máy yếu, đo nhanh

Lưu ý: số đo phụ thuộc máy. Số liệu trong perf.csv của nhóm đo trên máy 8 luồng; muốn so Z giữa hai file thì
phải chạy cả hai trên cùng một máy.
"""
from __future__ import annotations

import argparse
import csv
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.bounds import objective_lower_bound
from src.data_loader import load_instance
from src import exam_solver

COLUMNS = ("dataset", "strategy", "seed", "time_limit_sec", "num_workers", "status", "objective",
           "best_bound", "static_bound", "gap", "solve_time_sec", "cpu_count")
RESULTS = ROOT / "experiments" / "results" / "perf_bound.csv"


def gap(objective, bound):
    if objective in (None, 0) or bound is None:
        return ""
    return round((objective - max(bound, 0)) / objective, 4)


def measure(dataset: str, strategy: str, seed: int, time_limit: float, workers: int) -> dict:
    loaded = load_instance(str(ROOT / "data" / dataset), str(ROOT / "configs" / "default.json"))
    if not loaded.ok:
        raise RuntimeError(f"Không đọc được {dataset}: {[m.message for m in loaded.messages]}")
    cfg = dict(loaded.config, strategy=strategy, random_seed=seed, time_limit_sec=time_limit,
               num_workers=workers)
    result = exam_solver.solve(loaded.instance, cfg)
    static = objective_lower_bound(loaded.instance, cfg["weights"])
    return {
        "dataset": dataset, "strategy": strategy, "seed": seed, "time_limit_sec": time_limit,
        "num_workers": workers, "status": result.status, "objective": result.objective,
        "best_bound": result.best_bound, "static_bound": static,
        "gap": gap(result.objective, result.best_bound),
        "solve_time_sec": round(result.solve_time_sec, 3), "cpu_count": os.cpu_count(),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--datasets", nargs="+", default=["medium", "large"])
    ap.add_argument("--strategies", nargs="+", choices=["single", "two_phase"], default=["single", "two_phase"])
    ap.add_argument("--seeds", nargs="+", type=int, default=[0])
    ap.add_argument("--time-limit", type=float, default=300)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--out", default=str(RESULTS))
    args = ap.parse_args()
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    new_file = not out.exists()
    with out.open("a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS)
        if new_file:
            writer.writeheader()
        for dataset in args.datasets:
            for strategy in args.strategies:
                for seed in args.seeds:
                    row = measure(dataset, strategy, seed, args.time_limit, args.workers)
                    writer.writerow(row)
                    f.flush()
                    print(row, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
