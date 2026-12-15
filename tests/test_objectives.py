"""Kiểm tra CT02 trên dữ liệu nhỏ có đánh đổi xác định."""
from itertools import permutations
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from src.config import load_config
from src.data_loader_b import load_instance_b
from src.objectives import GROUPS, compare_objectives, preset_weights, priority_weights_b


@pytest.mark.parametrize("problem", ["A", "B"])
def test_presets_only_increase_target_weights(problem):
    defaults = load_config(None, [])
    balanced = preset_weights(problem, defaults, "balanced")
    for group, codes in GROUPS[problem].items():
        weights = preset_weights(problem, defaults, group)
        assert set(weights) == set(balanced)
        assert {k for k, value in weights.items() if value > balanced[k]} == set(codes)
        assert all(value >= balanced[k] for k, value in weights.items())


@pytest.mark.parametrize("preset,size_gap,expected", [
    ("students", 150, ("B-S3", 1, 0)),
    ("resources", 30, ("B-S1", 30, 0)),
    ("lecturers", 70, ("B-S2", 1, 0)),
])
def test_tradeoff(tmp_path, preset, size_gap, expected):
    # Phòng vừa đủ có hai ca cùng ngày, phòng lớn chỉ có một ca hôm sau.
    # Khi xét nguyện vọng, ca hôm sau là lựa chọn duy nhất không bị tránh.
    folder = tmp_path / "scenario"
    folder.mkdir()
    sessions = 2 if preset == "students" else 1
    tables = {
        "week_slots": "weekday,period\n2,1\n2,2\n3,1\n",
        "classes": f"class_id,needs_lab,size,sessions_per_week,lecturer_id\nC,0,20,{sessions},GV\n",
        "lecturers": "lecturer_id\nGV\n",
        "rooms": f"room_id,room_type,seats\nR1,normal,20\nR2,normal,{20 + size_gap}\n",
        "week_unavailability": "resource_type,resource_id,weekday,period\nroom,R1,3,1\nroom,R2,2,1\nroom,R2,2,2\n",
    }
    if preset != "students":
        tables["preferences"] = "lecturer_id,weekday,period\nGV,2,\n"
    for name, body in tables.items():
        (folder / f"{name}.csv").write_text(body, encoding="utf8")
    defaults = load_config("configs/problem_b.json", [])
    pair = [preset_weights("B", defaults, key) for key in ("balanced", preset)]
    runs = compare_objectives(folder, defaults, pair, problem="B", solver="cp-sat", output_dir=tmp_path / "out")
    assert all(r["status"] == "OPTIMAL" and not r["violations"] for r in runs)
    key, before, after = expected
    assert [r["penalties"][key] for r in runs] == [before, after]


def test_priority_dominates_lower_levels():
    instance = load_instance_b("data/medium_b").instance
    defaults = load_config("configs/problem_b.json", [])
    n = sum(cls.sessions for cls in instance.classes.values())
    capacity = max(room.capacity for room in instance.rooms.values())
    for order in permutations(GROUPS["B"]):
        weights = priority_weights_b(instance, order, defaults)
        lower = 0
        for group in reversed(order):
            assert min(weights[key] for key in GROUPS["B"][group]) > lower
            lower += sum(weights[key] * n * (capacity if key == "B-S1" else 1) for key in GROUPS["B"][group])


def test_priority_ui():
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app/app.py"), default_timeout=50).run()
    app.button(key="apply_order_B").click().run()
    assert not app.exception
    assert app.selectbox(key="objective_B").value == "custom"
    assert app.number_input(key="weight_B-S3").value > app.number_input(key="weight_B-S1").value
    app.number_input(key="weight_B-S3").set_value(321).run()
    assert app.number_input(key="weight_B-S3").value == 321
    assert "applied_order_B" not in app.session_state
    app.selectbox(key="objective_B").select("balanced").run()
    assert app.number_input(key="weight_B-S3").value == 100


def test_snapshot_includes_ct01_and_is_stable(tmp_path, monkeypatch):
    folder = tmp_path / "toy"
    folder.mkdir()
    original = folder / "constraints.json"
    original.write_text("[]", encoding="utf8")
    seen = []

    def fake_run(source, *args, **kwargs):
        seen.append((Path(source) / "constraints.json").read_text(encoding="utf8"))
        original.write_text("changed", encoding="utf8")

    monkeypatch.setattr("src.run.run", fake_run)
    compare_objectives(folder, load_config(None, []), [{}, {}], problem="A",
                       solver="cp-sat", output_dir=tmp_path / "out")
    assert seen == ["[]", "[]"]


def test_two_phase_uses_proctor_weight_when_choosing_rooms(tmp_path):
    folder = tmp_path / "exam"
    folder.mkdir()
    tables = {
        "slots": "date,period\n2026-12-14,1\n",
        "courses": "course_id,course_name,exam_type,duration_min,max_sittings\nC,Math,written,60,1\n",
        "enrollments": "student_id,course_id\n" + "".join(f"S{i},C\n" for i in range(30)),
        "rooms": ("room_id,room_name,building,room_type,seats,num_computers,exam_capacity\n"
                  "R1,A,X,normal,60,,30\nR2,B,X,normal,30,,15\nR3,C,X,normal,30,,15\n"),
        "lecturers": "lecturer_id,lecturer_name,is_proctor\n" + "".join(f"G{i},Name{i},1\n" for i in range(4)),
        "teaching": "lecturer_id,course_id\nG1,C\n",
        "unavailability": "resource_type,resource_id,date,period,note\n",
    }
    for name, body in tables.items():
        (folder / f"{name}.csv").write_text(body, encoding="utf8")
    cfg = dict(load_config("configs/default.json", []), strategy="two_phase", warm_start=None, num_workers=1)
    pair = [preset_weights("A", cfg, key) for key in ("balanced", "lecturers")]
    runs = compare_objectives(folder, cfg, pair, problem="A", solver="cp-sat", output_dir=tmp_path / "out")
    assert all(r["status"] == "OPTIMAL" and not r["violations"] for r in runs), runs
    assert [r["penalties"]["A-S5"] for r in runs] == [1, 0]
    assert [r["penalties"]["A-S3"] for r in runs] == [0, 1]
