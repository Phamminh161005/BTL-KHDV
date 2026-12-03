"""So sánh lịch ILP (CP-SAT) với phương án đối chứng tham lam DSatur (src/baseline.py).

Ba phương án: baseline (tham lam), ilp (CP-SAT, không gợi ý), ilp_warm (CP-SAT với lịch tham lam làm lời giải
gợi ý, warm_start = "baseline", mặc định trong configs/default.json).

Cả hai lịch được chấm bằng cùng một thước đo: validator kiểm tra ràng buộc cứng, Z và KPI tính lại từ lịch bằng
src/kpi.py, cùng trọng số trong configs/default.json. Kết quả ghi vào experiments/results/baseline.csv.

Chạy từ thư mục gốc:
    python -m experiments.baseline_compare                                  # toy, toy_gen, medium, large
    python -m experiments.baseline_compare --datasets medium --time-limit 120 --workers 2
    python -m experiments.baseline_compare --methods ilp_warm --append    # thêm một phương án vào file sẵn có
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

from src import baseline, exam_solver
from src.data_loader import load_instance
from src.kpi import compute_penalties
from src.schedule import build_schedule

RESULTS = ROOT / "experiments" / "results" / "baseline.csv"
KPI_KEYS = ("students_multi_exam_day", "avg_gap_days", "min_gap_days", "seat_fill_rate", "proctor_load_range",
            "num_sittings")
COLUMNS = ("dataset", "method", "status", "violations", "objective", "A-S1", "A-S2", "A-S3", "A-S4", "A-S5",
           "A-S6", *KPI_KEYS, "solve_time_sec", "time_limit_sec", "num_workers", "seed", "cpu_count")


def measure(dataset: str, method: str, time_limit: float, workers: int, seed: int) -> dict:
    loaded = load_instance(str(ROOT / "data" / dataset), str(ROOT / "configs" / "default.json"))
    if not loaded.ok:
        raise RuntimeError(f"Không đọc được {dataset}")
    cfg = dict(loaded.config, time_limit_sec=time_limit, num_workers=workers, random_seed=seed,
               warm_start="baseline" if method == "ilp_warm" else None)
    solve = baseline.solve if method == "baseline" else exam_solver.solve
    result = solve(loaded.instance, cfg)
    schedule = build_schedule(loaded.instance, cfg, [], result, dataset)
    row = {"dataset": dataset, "method": method, "status": result.status,
           "violations": len(schedule["violations"]), "solve_time_sec": round(result.solve_time_sec, 3),
           "time_limit_sec": time_limit if method != "baseline" else "",
           "num_workers": workers if method != "baseline" else "",
           "seed": seed if method != "baseline" else "", "cpu_count": os.cpu_count()}
    if schedule["sittings"]:
        # Chấm lại từ lịch, không dùng số solver tự báo
        penalties = compute_penalties(loaded.instance, schedule)
        row.update(penalties)
        row["objective"] = sum(cfg["weights"][k] * v for k, v in penalties.items())
        row.update({k: schedule["kpi"].get(k) for k in KPI_KEYS})
    return row


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--datasets", nargs="+", default=["toy", "toy_gen", "medium", "large"])
    ap.add_argument("--time-limit", type=float, default=300, help="Giới hạn thời gian của ILP (giây)")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--methods", nargs="+", choices=["baseline", "ilp", "ilp_warm"],
                    default=["baseline", "ilp", "ilp_warm"])
    ap.add_argument("--append", action="store_true", help="Ghi thêm vào file kết quả thay vì ghi đè")
    ap.add_argument("--out", default=str(RESULTS))
    args = ap.parse_args()
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    append = args.append and out.exists()
    with out.open("a" if append else "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS)
        if not append:
            writer.writeheader()
        for dataset in args.datasets:
            for method in args.methods:
                row = measure(dataset, method, args.time_limit, args.workers, args.seed)
                writer.writerow(row)
                f.flush()
                print(row, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
