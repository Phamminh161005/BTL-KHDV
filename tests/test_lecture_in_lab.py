"""Cờ allow_lecture_in_lab của bài B (model_spec B.3): lớp lý thuyết được học ở phòng máy."""
import json
import os

from src.data_loader_b import load_instance_b
from src.room_solver import solve
from src.timetable import build_timetable
from src.validator_b import compute_penalties_b, validate_b

ROOT = os.path.join(os.path.dirname(__file__), "..")
TOY_B = os.path.join(ROOT, "data", "toy_b")


def _load(tmp_path, allow):
    cfg = tmp_path / f"cfg_{allow}.json"
    cfg.write_text(json.dumps({"problem": "B", "allow_lecture_in_lab": allow, "num_workers": 2}), encoding="utf-8")
    loaded = load_instance_b(TOY_B, str(cfg))
    assert loaded.ok, [m.to_dict() for m in loaded.messages]
    return loaded


def test_rooms_for_depends_on_flag(tmp_path):
    off, on = _load(tmp_path, False), _load(tmp_path, True)
    lecture = next(k for k, c in off.instance.classes.items() if not c.needs_lab)
    labs = set(off.instance.lab_rooms)
    assert not labs & set(off.instance.rooms_for(lecture))
    size = on.instance.classes[lecture].size
    assert {r for r in labs if on.instance.rooms[r].capacity >= size} <= set(on.instance.rooms_for(lecture))
    practical = next(k for k, c in on.instance.classes.items() if c.needs_lab)
    assert set(on.instance.rooms_for(practical)) <= labs       # lớp thực hành vẫn chỉ ở phòng máy


def test_validator_b_h4_follows_flag(tmp_path):
    off, on = _load(tmp_path, False), _load(tmp_path, True)
    with open(os.path.join(ROOT, "tests", "reference", "toy_timetable.json"), encoding="utf-8") as f:
        table = json.load(f)
    lecture = next(s for s in table["sessions"] if not off.instance.classes[s["class_id"]].needs_lab)
    lab = off.instance.lab_rooms[0]
    lecture["room_id"] = lab
    assert any(v["code"] == "B-H4" for v in validate_b(off.instance, table))
    if on.instance.rooms[lab].capacity >= on.instance.classes[lecture["class_id"]].size:
        assert not any(v["code"] == "B-H4" for v in validate_b(on.instance, table))


def test_solve_with_flag_is_valid_and_not_worse(tmp_path):
    off, on = _load(tmp_path, False), _load(tmp_path, True)
    res_on = solve(on.instance, on.config)
    assert res_on.status == "OPTIMAL"
    table = build_timetable(on.instance, on.config, [], res_on, "toy_b")
    assert table["violations"] == []
    # Nới miền phòng nên tối ưu không thể tệ hơn 355 của cấu hình mặc định
    assert res_on.objective <= 355
    assert compute_penalties_b(on.instance, table, on.config["lab_reserve_ratio"]) == res_on.penalties
