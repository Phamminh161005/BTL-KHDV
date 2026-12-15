"""Kiểm thử ràng buộc bổ sung U01–U10 (CT1): đọc tệp, bộ kiểm tra trên lịch tham chiếu, gắn vào bộ giải, chẩn đoán."""
import json
import shutil
from pathlib import Path

import pytest

from src.custom_constraints import (active, check_one, describe, evaluate, placements_from_schedule_a,
                                    placements_from_sessions_b)
from src.data_loader import load_instance
from src.data_loader_b import load_instance_b

ROOT = Path(__file__).resolve().parents[1]
REF_A = json.loads((ROOT / "tests" / "reference" / "toy_schedule.json").read_text(encoding="utf-8"))
REF_B = json.loads((ROOT / "tests" / "reference" / "toy_timetable.json").read_text(encoding="utf-8"))


def make(tmp_path, constraints, problem="A", name=None):
    """Bản sao toy/toy_b kèm constraints.json; trả về LoadResult."""
    src = ROOT / "data" / ("toy" if problem == "A" else "toy_b")
    folder = tmp_path / (name or src.name)
    shutil.copytree(src, folder)
    if constraints is not None:
        text = constraints if isinstance(constraints, str) else json.dumps(
            {"version": 1, "constraints": constraints}, ensure_ascii=False)
        (folder / "constraints.json").write_text(text, encoding="utf-8")
    if problem == "A":
        return load_instance(str(folder), str(ROOT / "configs" / "default.json"))
    return load_instance_b(str(folder), str(ROOT / "configs" / "problem_b.json"))


def c(cid, template, params, mode="hard", weight=None, **extra):
    raw = {"id": cid, "template": template, "mode": mode, "params": params, **extra}
    if weight is not None:
        raw["weight"] = weight
    return raw


def course(*ids):
    return {"type": "course", "ids": list(ids)}


def codes(messages, level=None):
    return [m.code for m in messages if level is None or m.level == level]


# ------------------------------------------------------------------------------------------------ đọc tệp

def test_no_file_keeps_old_behaviour(tmp_path):
    loaded = make(tmp_path, None)
    assert loaded.ok and loaded.instance.custom == []
    assert not [m for m in loaded.messages if m.code.startswith("C")]


@pytest.mark.parametrize("problem", ["A", "B"])
def test_recheck_snapshot_ignores_changed_file_and_recomputes_penalties(tmp_path, problem):
    from copy import deepcopy
    from src.saved_constraints import recheck
    loaded = make(tmp_path, None, problem)
    exam = problem == "A"
    table = deepcopy(REF_A if exam else REF_B)
    first = table["sittings" if exam else "sessions"][0]
    key = "date" if exam else "weekday"
    kind = "course" if exam else "class"
    params = {"target": {"type": kind, "ids": [first[kind + "_id"]]},
              "slots": [{key: first[key]}]}
    table["meta"]["constraints"] = [c("old", "U01", params, "soft", 7)]
    table["custom_constraints"] = [{"id": "fake"}]
    assert not recheck(loaded.instance, table, problem)
    row = table["custom_constraints"][0]
    assert row["id"] == "old" and row["penalty"] == 7 * row["violations"] > 0
    table["meta"]["constraints"] = [c("old", "U01", params)]
    assert any("old" in v["code"] for v in recheck(loaded.instance, table, problem))
    assert loaded.instance.custom == []


def test_early_conflict_and_disabled_rule(tmp_path):
    fixed = c("fix", "U03", {"target": course("INT2204"), "slots": [{"date": "2026-12-16", "period": 2}]})
    ban = c("ban", "U01", {"target": course("INT2204"), "slots": [{"date": "2026-12-16"}]})
    loaded = make(tmp_path, [fixed, ban])
    assert loaded.ok and any(m.code == "C08" and "fix" in m.message and "ban" in m.message for m in loaded.messages)
    disabled = make(tmp_path, [fixed, dict(ban, enabled=False)], name="off")
    assert disabled.ok and "C08" not in codes(disabled.messages)


def test_precheck_shared_students_second_period(tmp_path):
    slot = {"date": "2026-12-16", "period": 1}
    rules = [c("first", "U03", {"target": course("MAT1099"), "slots": [slot]}),
             c("second", "U03", {"target": course("INT2204"), "slots": [dict(slot, period=2)]})]
    loaded = make(tmp_path, rules)
    assert loaded.ok and any(m.code == "C08" and "second" in m.message and "first" in m.message
                             for m in loaded.messages)


def test_precheck_b_class_and_lecturer(tmp_path):
    slot = {"weekday": 2, "period": 2}
    lecturer = REF_B["sessions"][0]["lecturer_id"]
    cls = REF_B["sessions"][0]["class_id"]
    slot.update({key: REF_B["sessions"][0][key] for key in slot})
    rules = [c("class", "U03", {"target": {"type": "class", "ids": [cls]}, "slots": [slot]}),
             c("teacher", "U01", {"target": {"type": "lecturer", "ids": [lecturer]}, "slots": [slot]})]
    loaded = make(tmp_path, rules, "B")
    assert loaded.ok and any(m.code == "C08" and "teacher" in m.message and "class" in m.message
                             for m in loaded.messages)


def test_bad_json_is_c01(tmp_path):
    loaded = make(tmp_path, "{ không phải json")
    assert not loaded.ok and "C01" in codes(loaded.messages, "error")


@pytest.mark.parametrize("raw, code", [
    (c("x", "U99", {}), "C03"),                                                    # mẫu lạ
    (c("x", "U10", {"target": {"type": "lecturer", "ids": "*"}}, "soft", 5), "C03"),  # U10 chỉ có ở bài B
    (c("x", "U01", {"target": course("MAT1099")}), "C04"),                         # thiếu slots
    (c("x", "U07", {"target": course("MAT1099"), "max_per_day": 1}), "C04"),       # U07 chỉ cho giảng viên
    (c("x", "U01", {"target": course("KHONGCO"), "slots": [{"date": "2026-12-14"}]}), "C05"),
    (c("x", "U03", {"target": course("MAT1099"), "slots": [{"date": "2027-01-04", "period": 1}]}), "C08"),
    (c("x", "U03", {"target": course("INT2204"), "slots": [{"date": "2026-12-16", "period": 2}],
                    "rooms": ["G2-101"]}), "C08"),                                 # 1 phòng không đủ chỗ
])
def test_parse_errors(tmp_path, raw, code):
    """C03 mẫu lạ/sai bài, C04 tham số sai, C05 mã không có trong dữ liệu, C08 không thể thỏa ngay từ dữ liệu."""
    loaded = make(tmp_path, [raw])
    assert not loaded.ok
    assert code in codes(loaded.messages, "error"), [m.to_dict() for m in loaded.messages]


def test_duplicate_id_is_c02_and_summary_is_c09(tmp_path):
    good = c("a", "U01", {"target": course("MAT1099"), "slots": [{"date": "2026-12-14"}]})
    loaded = make(tmp_path, [good, dict(good)])
    assert "C02" in codes(loaded.messages, "error")
    ok = make(tmp_path, [good, dict(good, id="b", enabled=False)], name="toy2")
    assert ok.ok and [x.id for x in active(ok.instance)] == ["a"]
    assert "C09" in codes(ok.messages, "info")


def test_soft_without_weight_uses_default_c06(tmp_path):
    loaded = make(tmp_path, [c("s", "U01", {"target": course("MAT1099"), "slots": [{"date": "2026-12-14"}]}, "soft")])
    assert loaded.ok and "C06" in codes(loaded.messages, "warning")
    assert loaded.instance.custom[0].weight == 50


def test_targets_are_resolved(tmp_path):
    loaded = make(tmp_path, [
        c("t1", "U02", {"target": {"type": "exam_type", "ids": ["computer"]}, "slots": [{"period": [1, 2]}]}),
        c("t2", "U07", {"target": {"type": "lecturer", "ids": "*"}, "max_per_day": 2}),
    ])
    assert loaded.ok
    t1, t2 = loaded.instance.custom
    assert t1.units == frozenset({"INT2211", "INT3306"})
    assert all(t[1] in (3, 4) for t in t1.slots)          # U02 lưu phần bù: cấm ca 3, 4
    assert t2.lecturers == frozenset(loaded.instance.proctors)
    b = make(tmp_path, [c("g", "U01", {"target": {"type": "group", "ids": ["K67-CN1"]}, "slots": [{"weekday": 7}]})],
             "B")
    assert b.ok and b.instance.custom[0].units == frozenset({"INT2204-LT", "INT2204-TH1", "INT2211-LT", "MAT1099"})


def test_describe_is_vietnamese():
    text = describe(c("x", "U04", {"before": "MAT1099", "after": "INT2204", "min_days": 2}), "A")
    assert "MAT1099" in text and "INT2204" in text and "2 ngày" in text and "cứng" in text
    text = describe(c("x", "U01", {"target": course("MAT1099"), "slots": [{"date": "2026-12-14"}]}), "A")
    assert "Thứ 2 14/12/2026" in text


def test_check_one_for_ui(tmp_path):
    instance = make(tmp_path, None).instance
    parsed, messages = check_one(c("u1", "U07", {"target": {"type": "lecturer", "ids": ["GV01"]}, "max_per_day": 1}),
                                 instance, "A")
    assert parsed is not None and parsed.lecturers == frozenset({"GV01"})
    parsed, messages = check_one(c("u1", "U07", {"target": {"type": "lecturer", "ids": ["GV01"]}, "max_per_day": 1}),
                                 instance, "A", existing_ids=["u1"])
    assert parsed is None and codes(messages, "error") == ["C02"]
    parsed, messages = check_one(c("u2", "U07", {"target": {"type": "lecturer", "ids": ["GV01"]}}), instance, "A")
    assert parsed is None and codes(messages, "error") == ["C04"]


# ------------------------------------------------------------------------------------------------ bộ kiểm tra

# Lịch tham chiếu toy (tests/reference/toy_schedule.json):
#   INT2204 14/12 ca 4 (G2-101 GV03 GV05, G2-102 GV02 GV04); INT2211 15/12 ca 1; INT3306 15/12 ca 3-4;
#   MAT1099 16/12 ca 1-2 (G2-102 GV04 GV05); INT2211 17/12 ca 1, ca 2 (GV02 GV03); INT3306 17/12 ca 3-4 (GV01 GV03);
#   INT3505 17/12 ca 4.
CASES_A = [
    (c("a", "U01", {"target": course("MAT1099"), "slots": [{"date": "2026-12-16"}]}), 1),
    (c("a", "U01", {"target": course("INT3306"), "slots": [{"period": 4}]}), 2),        # lượt hai ca chạm ca 4
    (c("a", "U01", {"target": {"type": "exam_type", "ids": ["computer"]}, "slots": [{"period": 1}]}), 2),
    (c("a", "U01", {"target": {"type": "room", "ids": ["G2-LAB1"]}, "slots": [{"date": "2026-12-17"}]}), 3),
    (c("a", "U01", {"target": {"type": "lecturer", "ids": ["GV03"]}, "slots": [{"date": "2026-12-17"}]}), 3),
    (c("a", "U02", {"target": course("INT2204"), "slots": [{"date": "2026-12-14"}]}), 0),
    (c("a", "U02", {"target": course("INT2204"), "slots": [{"date": "2026-12-15"}]}), 1),
    (c("a", "U03", {"target": course("MAT1099"), "slots": [{"date": "2026-12-16", "period": 1}]}), 0),
    (c("a", "U03", {"target": course("MAT1099"), "slots": [{"date": "2026-12-14", "period": 1}]}), 2),
    (c("a", "U03", {"target": course("MAT1099"), "slots": [{"date": "2026-12-16", "period": 1}],
                    "rooms": ["G2-101"]}), 1),
    (c("a", "U04", {"before": "INT2204", "after": "MAT1099", "min_days": 2}), 0),
    (c("a", "U04", {"before": "INT2204", "after": "MAT1099", "min_days": 3}), 1),
    (c("a", "U04", {"before": "MAT1099", "after": "INT2204", "min_days": 0}), 1),
    (c("a", "U05", {"target": course("INT2211", "INT3306")}), 1),
    (c("a", "U06", {"target": course("INT2204", "MAT1099")}), 0),
    (c("a", "U06", {"target": course("INT2211", "INT3505")}), 1),
    (c("a", "U07", {"target": {"type": "lecturer", "ids": "*"}, "max_per_day": 2}), 1),   # GV03 có 3 ca 17/12
    (c("a", "U07", {"target": {"type": "lecturer", "ids": "*"}, "max_per_day": 1}), 9),
    (c("a", "U08", {"target": {"type": "lecturer", "ids": ["GV05"]}, "max_days": 2}), 1),
    (c("a", "U09", {"target": course("INT2204"), "rooms": ["G2-101"]}), 1),
    (c("a", "U09", {"target": {"type": "exam_type", "ids": ["written"]}, "buildings": ["G2"]}), 0),
]


@pytest.mark.parametrize("raw, expected", CASES_A, ids=[f"{r['template']}-{i}" for i, (r, _) in enumerate(CASES_A)])
def test_checker_on_reference_schedule_a(tmp_path, raw, expected):
    loaded = make(tmp_path, [raw])
    assert loaded.ok, [m.to_dict() for m in loaded.messages if m.level == "error"]
    placements, duties = placements_from_schedule_a(REF_A)
    check = evaluate(loaded.instance.custom, placements, duties, "A", loaded.instance.slots)["a"]
    assert check.count == expected, check.details


# Lịch tham chiếu toy_b: GV05 Thứ 4 ca 2 và 4, GV06 Thứ 6 ca 2 và 4, GV07 Thứ 7 ca 1 và 2, GV02 dạy Thứ 3–6,
# INT2204-TH1 Thứ 7 ca 1 ở G2-LAB2, INT2204-LT Thứ 2 và 6, MAT1099 Thứ 4, 5, 6.
CASES_B = [
    (c("b", "U01", {"target": {"type": "group", "ids": ["K67-CN1"]}, "slots": [{"weekday": 7}]}), 1),
    (c("b", "U03", {"target": {"type": "class", "ids": ["MAT1099"]}, "slots": [{"weekday": 4, "period": 1}]}), 0),
    (c("b", "U03", {"target": {"type": "class", "ids": ["MAT1099"]}, "slots": [{"weekday": 2, "period": 2}]}), 1),
    (c("b", "U06", {"target": {"type": "class", "ids": ["INT2204-LT", "MAT1099"]}}), 1),
    (c("b", "U07", {"target": {"type": "lecturer", "ids": "*"}, "max_per_day": 1}), 3),
    (c("b", "U08", {"target": {"type": "lecturer", "ids": ["GV02"]}, "max_days": 1}), 3),
    (c("b", "U09", {"target": {"type": "class", "ids": ["INT3306-TH"]}, "rooms": ["G2-LAB2"]}), 4),
    (c("b", "U10", {"target": {"type": "lecturer", "ids": "*"}}, "soft", 5), 2),
]


@pytest.mark.parametrize("raw, expected", CASES_B, ids=[f"{r['template']}-{i}" for i, (r, _) in enumerate(CASES_B)])
def test_checker_on_reference_timetable_b(tmp_path, raw, expected):
    loaded = make(tmp_path, [raw], "B")
    assert loaded.ok, [m.to_dict() for m in loaded.messages if m.level == "error"]
    placements, duties = placements_from_sessions_b(loaded.instance, REF_B["sessions"])
    check = evaluate(loaded.instance.custom, placements, duties, "B", loaded.instance.slots)["b"]
    assert check.count == expected, check.details


def test_validators_report_custom_hard_violations(tmp_path):
    from src.validator import validate
    from src.validator_b import validate_b
    a = make(tmp_path, [CASES_A[0][0], c("s", "U06", {"target": course("INT2211", "INT3505")}, "soft", 10)])
    out = validate(a.instance, REF_A, a.config)
    assert [v["code"] for v in out] == ["a (U01)"] and out[0]["refs"]["constraint_id"] == "a"  # mềm không vào
    b = make(tmp_path, [CASES_B[0][0]], "B")
    assert [v["code"] for v in validate_b(b.instance, REF_B)] == ["b (U01)"]


# ------------------------------------------------------------------------------------------------ bộ giải

def _cfg(config, **kw):
    return dict(config, strategy="single", time_limit_sec=8, warm_start=None, seeds=None, **kw)


HARD_A = [
    c("h", "U01", {"target": course("MAT1099"), "slots": [{"date": "2026-12-16"}]}),
    c("h", "U02", {"target": course("INT2204"), "slots": [{"date": "2026-12-15"}, {"date": "2026-12-16"}]}),
    c("h", "U03", {"target": course("INT2204"), "slots": [{"date": "2026-12-16", "period": 3}],
                   "rooms": ["G2-101", "G2-102"]}),
    c("h", "U04", {"before": "MAT1099", "after": "INT2204", "min_days": 1}),
    c("h", "U06", {"target": course("INT2211", "INT3505")}),
    c("h", "U07", {"target": {"type": "lecturer", "ids": "*"}, "max_per_day": 2}),
    c("h", "U08", {"target": {"type": "lecturer", "ids": ["GV05"]}, "max_days": 1}),
    c("h", "U09", {"target": course("MAT1099"), "rooms": ["G2-101"]}),
    c("h", "U01", {"target": {"type": "lecturer", "ids": ["GV03"]}, "slots": [{"date": "2026-12-17"}]}),
]


@pytest.mark.parametrize("raw", HARD_A, ids=[f"{r['template']}-{i}" for i, r in enumerate(HARD_A)])
def test_hard_constraint_holds_in_solution_a(tmp_path, raw):
    from src.exam_solver import solve
    from src.schedule import build_schedule
    loaded = make(tmp_path, [raw])
    assert loaded.ok, [m.to_dict() for m in loaded.messages if m.level == "error"]
    result = solve(loaded.instance, _cfg(loaded.config))
    assert result.status in ("OPTIMAL", "FEASIBLE")
    schedule = build_schedule(loaded.instance, loaded.config, [], result, "toy")
    assert schedule["violations"] == []
    report = schedule["custom_constraints"][0]
    assert report["violations"] == 0 and report["satisfied"] is True
    assert schedule["meta"]["constraints"]["constraints"][0]["id"] == "h"


def test_soft_penalty_enters_objective_a(tmp_path):
    from src.exam_solver import solve
    # Cấm mềm cả đợt 14–17/12 cho INT3505: không tránh được, mỗi lượt của môn là một lần vi phạm
    loaded = make(tmp_path, [c("s", "U01", {"target": course("INT3505"),
                                            "slots": [{"date": d} for d in ("2026-12-14", "2026-12-15",
                                                                             "2026-12-16", "2026-12-17")]},
                               "soft", 7)])
    result = solve(loaded.instance, _cfg(loaded.config))
    assert result.status in ("OPTIMAL", "FEASIBLE")
    sittings = [s for s in result.solution.sittings if s.course_id == "INT3505"]
    assert result.custom_penalties == {"s": len(sittings)}
    weights = loaded.config["weights"]
    assert result.objective == sum(weights[k] * v for k, v in result.penalties.items()) + 7 * len(sittings)


@pytest.mark.parametrize("strategy", ["two_phase", "lns"])
def test_other_strategies_respect_hard_constraints(tmp_path, strategy):
    from src.exam_solver import solve
    from src.schedule import build_schedule
    loaded = make(tmp_path, [HARD_A[0], dict(HARD_A[5], id="h7"),
                             c("s", "U06", {"target": course("INT2211", "INT3505")}, "soft", 40)])
    assert loaded.ok
    cfg = dict(loaded.config, strategy=strategy, time_limit_sec=8, warm_start="baseline")
    result = solve(loaded.instance, cfg)
    assert result.status in ("OPTIMAL", "FEASIBLE")
    schedule = build_schedule(loaded.instance, loaded.config, [], result, "toy")
    assert schedule["violations"] == []
    by_id = {r["id"]: r for r in schedule["custom_constraints"]}
    assert by_id["h"]["violations"] == 0 and by_id["h7"]["violations"] == 0
    assert result.custom_penalties == {"s": by_id["s"]["violations"]}


HARD_B = [
    c("h", "U01", {"target": {"type": "group", "ids": ["K67-CN1"]}, "slots": [{"weekday": 7}]}),
    c("h", "U02", {"target": {"type": "lecturer", "ids": ["GV07"]}, "slots": [{"period": [1, 2]}]}),
    c("h", "U03", {"target": {"type": "class", "ids": ["MAT1099"]}, "slots": [{"weekday": 2, "period": 2}],
                   "rooms": ["G2-101"]}),
    c("h", "U06", {"target": {"type": "class", "ids": ["INT2204-LT", "MAT1099"]}}),
    c("h", "U07", {"target": {"type": "lecturer", "ids": "*"}, "max_per_day": 2}),
    c("h", "U09", {"target": {"type": "class", "ids": ["INT3306-TH"]}, "rooms": ["G2-LAB2"]}),
]


@pytest.mark.parametrize("raw", HARD_B, ids=[f"{r['template']}-{i}" for i, r in enumerate(HARD_B)])
def test_hard_constraint_holds_in_solution_b(tmp_path, raw):
    from src.room_solver import solve
    from src.timetable import build_timetable
    loaded = make(tmp_path, [raw], "B")
    assert loaded.ok, [m.to_dict() for m in loaded.messages if m.level == "error"]
    result = solve(loaded.instance, dict(loaded.config, time_limit_sec=20))
    assert result.status in ("OPTIMAL", "FEASIBLE")
    table = build_timetable(loaded.instance, loaded.config, [], result, "toy_b")
    assert table["violations"] == []
    assert table["custom_constraints"][0]["violations"] == 0


def test_soft_compact_b_matches_checker(tmp_path):
    from src.room_solver import solve
    from src.timetable import build_timetable
    loaded = make(tmp_path, [c("s", "U10", {"target": {"type": "lecturer", "ids": "*"}}, "soft", 1000),
                             c("d", "U08", {"target": {"type": "lecturer", "ids": ["GV02"]}, "max_days": 2},
                               "soft", 3)], "B")
    result = solve(loaded.instance, dict(loaded.config, time_limit_sec=20))
    assert result.status == "OPTIMAL"
    table = build_timetable(loaded.instance, loaded.config, [], result, "toy_b")
    by_id = {r["id"]: r for r in table["custom_constraints"]}
    assert result.custom_penalties == {"s": by_id["s"]["violations"], "d": by_id["d"]["violations"]}
    assert by_id["s"]["violations"] == 0           # trọng số lớn: giảng viên không còn ca trống giữa hai buổi


# ------------------------------------------------------------------------------------------------ chẩn đoán

def test_conflict_between_two_constraints_is_x01(tmp_path):
    from src.diagnose import diagnose
    loaded = make(tmp_path, [
        c("fix", "U03", {"target": course("INT2204"), "slots": [{"date": "2026-12-16", "period": 2}],
                         "rooms": ["G2-101", "G2-102"]}),
        c("ok", "U07", {"target": {"type": "lecturer", "ids": "*"}, "max_per_day": 3}),
        c("ban", "U01", {"target": course("INT2204"), "slots": [{"date": "2026-12-16"}]}),
    ])
    assert loaded.ok
    messages = diagnose(loaded.instance, loaded.config, time_limit=10)
    x01 = next(m for m in messages if m.code == "X01")
    assert sorted(x01.refs["constraint_ids"]) == ["ban", "fix"]
    assert x01.to_dict()["refs"]["constraint_ids"]
    assert not [m for m in messages if m.code == "N01"]       # không cần thử bỏ nhóm ràng buộc chung


def test_infeasible_run_reports_x01_through_run(tmp_path):
    from src.run import run
    loaded = make(tmp_path, [
        c("u4", "U04", {"before": "MAT1099", "after": "INT2204", "min_days": 1}),
        c("u4b", "U04", {"before": "INT2204", "after": "MAT1099", "min_days": 1}),
    ])
    assert loaded.ok
    out = tmp_path / "out.json"
    schedule = run(str(tmp_path / "toy"), str(ROOT / "configs" / "default.json"), str(out))
    assert schedule["status"] == "INFEASIBLE"
    x01 = next(m for m in schedule["messages"] if m["code"] == "X01")
    assert sorted(x01["refs"]["constraint_ids"]) == ["u4", "u4b"]
    assert {r["id"] for r in schedule["custom_constraints"]} == {"u4", "u4b"}


def test_conflict_b_single_and_pair(tmp_path):
    from src.diagnose_b import diagnose_b
    # GV07 dạy ELT2035 7 buổi/tuần trên 6 ngày: tối đa 1 ca/ngày tự nó đã vô nghiệm
    loaded = make(tmp_path, [
        c("one", "U07", {"target": {"type": "lecturer", "ids": ["GV07"]}, "max_per_day": 1}),
        c("free", "U10", {"target": {"type": "lecturer", "ids": "*"}}, "soft", 5),
    ], "B", name="single")
    x01 = next(m for m in diagnose_b(loaded.instance, loaded.config, time_limit=10) if m.code == "X01")
    assert x01.refs["constraint_ids"] == ["one"] and "mâu thuẫn với dữ liệu" in x01.message
    # Tối đa 2 ca/ngày và 3 ngày: riêng từng cái thì xếp được, cùng nhau chỉ còn 6 < 7 chỗ
    loaded = make(tmp_path, [
        c("two", "U07", {"target": {"type": "lecturer", "ids": ["GV07"]}, "max_per_day": 2}),
        c("cap", "U08", {"target": {"type": "lecturer", "ids": ["GV07"]}, "max_days": 3}),
        c("other", "U01", {"target": {"type": "class", "ids": ["MAT1099"]}, "slots": [{"weekday": 7}]}),
    ], "B", name="pair")
    x01 = next(m for m in diagnose_b(loaded.instance, loaded.config, time_limit=10) if m.code == "X01")
    assert sorted(x01.refs["constraint_ids"]) == ["cap", "two"]


def test_pulp_warns_c10(tmp_path):
    from src.run import run
    make(tmp_path, [HARD_A[0]])
    schedule = run(str(tmp_path / "toy"), str(ROOT / "configs" / "default.json"), str(tmp_path / "o.json"),
                   solver="baseline")
    assert "C10" in [m["code"] for m in schedule["messages"]]
    assert schedule["custom_constraints"][0]["id"] == "h"


# ------------------------------------------------------------------------------------------------ bổ sung sau rà soát

def _add_department(folder, fname, key, mapping):
    """Thêm cột tùy chọn department vào courses.csv/classes.csv của bản sao dữ liệu."""
    import csv
    path = folder / fname
    with open(path, encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    with open(path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]) + ["department"])
        writer.writeheader()
        for row in rows:
            writer.writerow(dict(row, department=mapping.get(row[key], "")))


def test_department_target_a(tmp_path):
    raw = c("k", "U01", {"target": {"type": "department", "ids": ["CNTT"]},
                         "slots": [{"date": "2026-12-17", "period": [3, 4]}]})
    loaded = make(tmp_path, [raw])
    assert not loaded.ok and "C05" in codes(loaded.messages, "error")   # dữ liệu chưa có cột department
    folder = tmp_path / "dep"
    shutil.copytree(ROOT / "data" / "toy", folder)
    _add_department(folder, "courses.csv", "course_id", {"INT2204": "CNTT", "INT3306": "CNTT", "MAT1099": "Toán"})
    (folder / "constraints.json").write_text(json.dumps({"version": 1, "constraints": [raw]}), encoding="utf-8")
    loaded = load_instance(str(folder), str(ROOT / "configs" / "default.json"))
    assert loaded.ok and not [m for m in loaded.messages if m.code == "D09"]
    assert loaded.instance.custom[0].units == frozenset({"INT2204", "INT3306"})
    assert "khoa/ngành CNTT" in describe(raw, "A")
    placements, duties = placements_from_schedule_a(REF_A)
    # Tham chiếu: INT3306 thi 17/12 ca 3–4
    assert evaluate(loaded.instance.custom, placements, duties, "A", loaded.instance.slots)["k"].count == 1


def test_department_target_b(tmp_path):
    folder = tmp_path / "depb"
    shutil.copytree(ROOT / "data" / "toy_b", folder)
    _add_department(folder, "classes.csv", "class_id", {"ELT2035": "ĐTVT"})
    (folder / "constraints.json").write_text(json.dumps({"version": 1, "constraints": [
        c("k", "U02", {"target": {"type": "department", "ids": ["ĐTVT"]}, "slots": [{"period": [1, 2]}]})]}),
        encoding="utf-8")
    loaded = load_instance_b(str(folder), str(ROOT / "configs" / "problem_b.json"))
    assert loaded.ok and loaded.instance.custom[0].units == frozenset({"ELT2035"})


def test_u03_in_a_needs_a_date(tmp_path):
    loaded = make(tmp_path, [c("f", "U03", {"target": course("MAT1099"), "slots": [{"weekday": 4, "period": 1}]})])
    assert not loaded.ok and "C04" in codes(loaded.messages, "error")


def test_u05_with_shared_students(tmp_path):
    # INT2204 và MAT1099 chỉ có một lượt và có 20 sinh viên chung: cùng ca là không thể
    hard = make(tmp_path, [c("s", "U05", {"target": course("INT2204", "MAT1099")})], name="h")
    assert not hard.ok and "C08" in codes(hard.messages, "error")
    soft = make(tmp_path, [c("s", "U05", {"target": course("INT2204", "MAT1099")}, "soft", 5)], name="s")
    assert soft.ok and "C07" in codes(soft.messages, "warning")
    # INT2211 và INT3306 đều chia được lượt: sinh viên chung có thể thi lệch lượt, không chặn
    split = make(tmp_path, [c("s", "U05", {"target": course("INT2211", "INT3306")})], name="p")
    assert split.ok


def test_custom_ids_force_single_strategy(tmp_path):
    from src.exam_solver import solve
    loaded = make(tmp_path, [HARD_A[0]])
    result = solve(loaded.instance, dict(loaded.config, strategy="two_phase", time_limit_sec=8, warm_start=None),
                   custom_ids=frozenset())
    assert result.status in ("OPTIMAL", "FEASIBLE")
    assert not any(m.code == "S05" for m in result.messages)       # S05 là thông báo của two_phase


@pytest.mark.parametrize("template, params, weight", [
    ("U01", {"target": {"type": "group", "ids": ["K67-CN1"]}, "slots": [{"weekday": 2}, {"weekday": 6}]}, 20),
    ("U06", {"target": {"type": "class", "ids": ["INT2204-LT", "MAT1099", "INT2211-LT"]}}, 12),
    ("U07", {"target": {"type": "lecturer", "ids": "*"}, "max_per_day": 1}, 25),
    ("U08", {"target": {"type": "lecturer", "ids": "*"}, "max_days": 2}, 30),
    ("U09", {"target": {"type": "class_type", "ids": ["lab"]}, "rooms": ["G2-LAB2"]}, 8),
    ("U10", {"target": {"type": "lecturer", "ids": "*"}}, 70),
])
def test_soft_model_matches_checker_b(tmp_path, template, params, weight):
    """Khi tối ưu, mục tiêu trong mô hình (cận) bằng Z tính lại bằng bộ kiểm tra: mô hình đếm vi phạm đúng."""
    from src.room_solver import solve
    loaded = make(tmp_path, [c("s", template, params, "soft", weight)], "B")
    result = solve(loaded.instance, dict(loaded.config, time_limit_sec=20))
    assert result.status == "OPTIMAL" and result.objective == result.best_bound


def test_diagnosis_timeout_and_partial_result(tmp_path):
    """Hết thời gian: X03 và không kết luận; thu nhỏ dở dang: X01 tạm thời kèm X03."""
    from types import SimpleNamespace
    from src.custom_diagnose import diagnose_custom
    loaded = make(tmp_path, [HARD_A[0], dict(HARD_A[5], id="h7")])

    def unknown(instance, cfg, **kw):
        return SimpleNamespace(status="UNKNOWN", core=None)
    messages, found = diagnose_custom(loaded.instance, loaded.config, unknown, "A", 1)
    assert [m.code for m in messages] == ["X03"] and not found

    verdicts = iter(["INFEASIBLE", "OPTIMAL"])          # đủ ràng buộc: vô nghiệm; bỏ hết: xếp được

    def solve(instance, cfg, optimize=False, custom_ids=None, assume=False):
        return SimpleNamespace(status="INFEASIBLE" if assume else next(verdicts), core=None)
    messages, found = diagnose_custom(loaded.instance, loaded.config, solve, "A", 1, budget=0)
    assert not found and [m.code for m in messages] == ["X03"]
    verdicts = iter(["INFEASIBLE", "OPTIMAL", "UNKNOWN", "UNKNOWN"])
    messages, found = diagnose_custom(loaded.instance, loaded.config, solve, "A", 1)
    assert found and [m.code for m in messages] == ["X01", "X03"]
    assert messages[0].refs == {"constraint_ids": ["h", "h7"], "partial": True}


@pytest.mark.parametrize("template", [[], {}, 1])
def test_template_of_wrong_type_is_c03(tmp_path, template):
    loaded = make(tmp_path, [{"id": "c1", "template": template, "mode": "hard", "params": {}}])
    assert not loaded.ok and "C03" in codes(loaded.messages, "error")
