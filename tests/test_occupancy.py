import json
from pathlib import Path

from src.data_loader import load_instance
from src.data_loader_b import load_instance_b
from src.occupancy import occupancy_grid
from src.validator import validate

ROOT = Path(__file__).resolve().parents[1]


def _reference(name):
    return json.loads((ROOT / "tests" / "reference" / f"{name}.json").read_text(encoding="utf-8"))


def test_exam_grid_excludes_busy_resources_and_counts_both_periods():
    instance = load_instance(str(ROOT / "data" / "toy")).instance
    grid = occupancy_grid(instance, _reference("toy_schedule"))
    first_day = grid["slots"]["2026-12-14", 1]
    assert first_day["rooms"] == {"used": 0, "available": 2}
    assert first_day["proctors"] == {"used": 0, "available": 5}
    first, second = (grid["slots"]["2026-12-15", p] for p in (3, 4))
    assert first["students"] == second["students"] == 11  # INT3306 in G2-LAB1
    assert first["proctors"] == {"used": 2, "available": 5}
    assert second["proctors"] == {"used": 2, "available": 6}
    assert not grid["slots"]["2026-12-15", 2]["scheduled"]
    assert list(grid["multi_exam_day"].values()) == [0, 0, 0, 2]


def test_weekly_grid_agrees_with_reserve_and_rooms_in_reference():
    instance = load_instance_b(str(ROOT / "data" / "toy_b")).instance
    schedule = _reference("toy_timetable")
    cells = occupancy_grid(instance, schedule)["slots"]
    assert cells[2, 1]["normal"] == {"used": 0, "available": 1}  # G2-101 busy
    last_friday = cells[6, 4]
    assert last_friday["normal"] == {"used": 2, "available": 2}
    assert last_friday["lab"] == {"used": 1, "available": 1}  # G2-LAB2 busy
    assert last_friday["lecturers"] == 3
    assert last_friday["lab_limit"] == 0
    assert sum(c["lab"]["used"] > c["lab_limit"] for c in cells.values()) == schedule["kpi"]["slots_without_lab_reserve"]


def test_marks_only_the_conflicting_period_of_a_two_period_exam():
    import datetime as dt

    loaded = load_instance(str(ROOT / "data" / "toy"))
    schedule = _reference("toy_schedule")
    loaded.instance.rooms["G2-LAB1"].busy.add((dt.date(2026, 12, 15), 4))
    schedule["violations"] = validate(loaded.instance, schedule, loaded.config)
    cells = occupancy_grid(loaded.instance, schedule)["slots"]
    assert "A-H6" not in cells["2026-12-15", 3]["violations"]
    assert "A-H6" in cells["2026-12-15", 4]["violations"]
