"""Recheck saved runs against the Excel inputs and selected original constraints."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from src.data_loader import load_instance
from src.data_loader_b import load_instance_b
from src.excel_input import read_excel, source_comparison
from src.run import run
from src.validator import validate
from src.validator_b import validate_b


def original_checks(problem, schedule, mapping):
    if problem == "B":
        busy = {(key, int(day) + 2, int(period) + 1)
                for key, day, period in mapping["original_course_unavailability"]}
        rooms = {tuple(pair) for pair in mapping["original_room_restrictions"]}
        sessions = schedule["sessions"]
        return {
            "sessions": len(sessions),
            "forbidden_times": sum((s["class_id"], s["weekday"], s["period"]) in busy for s in sessions),
            "unsuitable_rooms": sum((s["class_id"], s["room_id"]) in rooms for s in sessions),
        }
    periods = {(p["date"], p["start_period"]): p["original_minutes"] for p in mapping["original_periods"]}
    times = {s["course_id"]: (s["date"], s["start_period"]) for s in schedule["sittings"]}
    broken = []
    for left, rule, right in mapping["period_rules"]:
        same = times[f"E{int(left):02d}"] == times[f"E{int(right):02d}"]
        if same != (rule == "EXAM_COINCIDENCE"):
            broken.append([left, rule, right])
    return {
        "courses": len(times),
        "registrations": sum(len(r["students"]) for s in schedule["sittings"] for r in s["rooms"]),
        "too_long": [s["course_id"] for s in schedule["sittings"]
                     if s["duration_min"] > periods[times[s["course_id"]]]],
        "period_rules": len(mapping["period_rules"]),
        "broken_period_rules": broken,
    }


def check(problem, root, solve=False):
    name, config, filename, load = (
        ("exam12", "default", "schedule.json", load_instance) if problem == "A" else
        ("test2", "problem_b", "timetable.json", load_instance_b))
    data = Path("data") / name
    mapping = json.loads((data / "source_mapping.json").read_text(encoding="utf8"))
    path = root / name / filename
    with TemporaryDirectory() as tmp:
        folder = Path(tmp) / name
        folder.mkdir()
        parsed = read_excel((data / f"{name}.xlsx").read_bytes(), problem, folder)
        if not parsed.ok:
            raise ValueError(parsed.issues)
        cfg = f"configs/{config}.json"
        loaded = load(str(folder), cfg)
        if not loaded.ok:
            raise ValueError(loaded.messages)
        rows = source_comparison(loaded.instance, problem, parsed.reference)
        if any(row["Kết quả"] != "Khớp" for row in rows):
            raise ValueError("Dữ liệu Excel lệch nguồn")
        schedule = (run(str(folder), cfg, str(path), problem=problem) if solve else
                    json.loads(path.read_text(encoding="utf8")))
        if schedule["meta"]["dataset"] != name or schedule["meta"]["problem"] != problem:
            raise ValueError(f"Kết quả không thuộc bộ {name}")
        if problem == "A" and set(schedule["meta"].get("simulated_proctors", [])) != set(loaded.instance.proctors):
            raise ValueError("Thiếu nhãn giám thị mô phỏng của Exam_12")
        summary = {"dataset": name, "source_sha256": mapping["sha256"], "matched": len(rows),
                   "source_total": sum(parsed.reference.values()), "excel_total": sum(r["Đọc được"] for r in rows),
                   "status": schedule["status"], "solver": schedule["meta"]["solver"],
                   "time_limit_sec": schedule["meta"]["config"]["time_limit_sec"],
                   "solve_time_sec": round(schedule["solve_time_sec"], 3), "violations": None}
        if schedule["status"] in ("OPTIMAL", "FEASIBLE"):
            errors = (validate(loaded.instance, schedule, schedule["meta"]["config"]) if problem == "A"
                      else validate_b(loaded.instance, schedule))
            if errors or schedule["violations"]:
                raise ValueError(errors or schedule["violations"])
            summary.update(violations=0, original_checks=original_checks(problem, schedule, mapping))
        return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="Folder containing exam12/ and test2/")
    parser.add_argument("--solve", action="store_true", help="Generate new schedules from Excel before checking")
    args = parser.parse_args()
    report = [check(problem, args.root, args.solve) for problem in ("A", "B")]
    print(json.dumps(report, indent=2))
