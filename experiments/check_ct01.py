"""Chạy CT01 trên Excel công khai trong thư mục riêng và kiểm tra lại bằng validator."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from src.custom_constraints import write_document
from src.data_loader import load_instance
from src.data_loader_b import load_instance_b
from src.excel_input import read_excel, source_comparison
from src.run import run
from src.validator import validate
from src.validator_b import validate_b


def check(problem):
    exam = problem == "A"
    name, kind, unit, slot, config, loader = (
        ("exam12", "course", "E00", {"date": "2005-11-19"}, "default", load_instance) if exam else
        ("test2", "class", "Fis1C", {"weekday": 2}, "problem_b", load_instance_b))
    rules = [
        {"id": "ban", "template": "U01", "mode": "hard",
         "params": {"target": {"type": kind, "ids": [unit]}, "slots": [slot]}},
        {"id": "avoid", "template": "U01", "mode": "soft", "weight": 5,
         "params": {"target": {"type": kind, "ids": [unit]}, "slots": [{"period": [1, 2]}]}},
    ]
    with TemporaryDirectory() as tmp:
        folder = Path(tmp) / name
        folder.mkdir()
        parsed = read_excel(Path(f"data/{name}/{name}.xlsx").read_bytes(), problem, folder)
        if not parsed.ok:
            raise ValueError(parsed.issues)
        write_document(str(folder), {"version": 1, "constraints": rules})
        cfg = f"configs/{config}.json"
        loaded = loader(str(folder), cfg)
        if not loaded.ok:
            raise ValueError(loaded.messages)
        rows = source_comparison(loaded.instance, problem, parsed.reference)
        if not rows or any(r["Chênh lệch"] != 0 for r in rows):
            raise ValueError("Dữ liệu lệch nguồn")
        result = run(str(folder), cfg, f"output/ct01/{name}.json", problem=problem)
        if result["status"] not in ("OPTIMAL", "FEASIBLE"):
            raise RuntimeError(result["status"])
        errors = (validate(loaded.instance, result, loaded.config) if exam else validate_b(loaded.instance, result))
        report = {r["id"]: r for r in result["custom_constraints"]}
        if (errors or result["violations"] or report["ban"]["violations"] != 0
                or report["avoid"]["penalty"] != 5 * report["avoid"]["violations"]):
            raise ValueError((errors, report))
        return {"dataset": name, "matched": len(rows), "status": result["status"],
                "seconds": result["solve_time_sec"], "violations": len(errors),
                "soft_count": report["avoid"]["violations"], "penalty": report["avoid"]["penalty"]}


if __name__ == "__main__":
    for problem in ("B", "A"):
        print(json.dumps(check(problem)), flush=True)
