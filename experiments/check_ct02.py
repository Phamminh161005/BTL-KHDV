"""Chạy bốn cấu hình CT02, kiểm tra lại lịch và lưu các điểm phạt gốc."""
import argparse
import json
from pathlib import Path

from src.data_loader import load_instance
from src.data_loader_b import load_instance_b
from src.kpi import compute_penalties
from src.objectives import preset_weights
from src.run import run
from src.validator import validate
from src.validator_b import compute_penalties_b, validate_b


def benchmark(dataset, seed, limit, root):
    exam = dataset == "medium"
    problem = "A" if exam else "B"
    folder = f"data/{dataset}"
    path = "configs/default.json" if exam else "configs/problem_b.json"
    defaults = json.loads(Path(path).read_text(encoding="utf8"))
    out = root / f"{dataset}_{seed}_{limit}s"
    out.mkdir(exist_ok=True, parents=True)
    rows = []
    presets = ["balanced", "students", "resources", "lecturers"]
    if not exam:
        presets.append("resource_floor")
    for name in presets:
        if name == "resource_floor":
            weights = {**defaults["weights"], "B-S2": 0, "B-S3": 0}
        else:
            weights = preset_weights(problem, defaults, name)
        cfg = dict(defaults, weights=weights, random_seed=seed, time_limit_sec=limit)
        config_path = out / f"{name}_config.json"
        config_path.write_text(json.dumps(cfg, indent=2), encoding="utf8")
        loaded = (load_instance if exam else load_instance_b)(folder, str(config_path))
        if not loaded.ok or loaded.instance.custom:
            raise ValueError("Cần bộ dữ liệu chuẩn hợp lệ, không kèm quy tắc bổ sung.")
        result = run(folder, str(config_path), str(out / f"{name}.json"), problem=problem, diagnose=False)
        valid = result["status"] in ("OPTIMAL", "FEASIBLE")
        if valid:
            instance = loaded.instance
            errors = validate(instance, result, loaded.config) if exam else validate_b(instance, result)
            penalties = (compute_penalties(instance, result) if exam else
                         compute_penalties_b(instance, result, cfg["lab_reserve_ratio"]))
            if (errors or result["violations"] or penalties != result["penalties"]
                    or sum(weights[k] * v for k, v in penalties.items()) != result["objective"]):
                raise ValueError(f"Lịch hoặc điểm phạt không khớp ở {dataset}, {name}")
        row = {"dataset": dataset, "seed": seed, "limit": limit, "workers": cfg["num_workers"],
               "strategy": cfg["strategy"], "solver": result["meta"]["solver"], "preset": name,
               "weights": weights, "status": result["status"], "seconds": round(result["solve_time_sec"], 3),
               "penalties": result["penalties"], "kpi": result["kpi"], "violations": 0 if valid else None}
        rows.append(row)
        print(dataset, name, row["status"], row["seconds"], row["penalties"], flush=True)
    (out / "summary.json").write_text(json.dumps(rows, indent=2) + "\n", encoding="utf8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--datasets", nargs="+", choices=["medium", "medium_b", "tight_b"],
                        default=["medium_b", "medium"])
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--seconds", type=int)
    args = parser.parse_args()
    for dataset in args.datasets:
        benchmark(dataset, args.seed, args.seconds or (90 if dataset == "medium" else 20), Path("output/ct02"))
