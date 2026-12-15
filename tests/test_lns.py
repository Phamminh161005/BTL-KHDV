"""Kiểm thử chiến lược lns: tìm kiếm lân cận lớn trên mô hình ILP, giải bằng CP-SAT (src/lns.py)."""
import json
import os
import random

import pytest

from src import baseline, lns
from src.data_loader import load_instance
from src.exam_solver import solve
from src.kpi import compute_penalties
from src.schedule import build_schedule

ROOT = os.path.join(os.path.dirname(__file__), "..")
CONFIG = os.path.join(ROOT, "configs", "default.json")


def _load(name):
    loaded = load_instance(os.path.join(ROOT, "data", name), CONFIG)
    assert loaded.ok
    return loaded


@pytest.mark.parametrize("name", ["toy", "medium"])
def test_phase1_penalties_match_kpi(name):
    """Điểm phạt LNS dùng để so sánh lịch phải trùng với hàm của validator/KPI (trừ A-S5 phụ thuộc giám thị)."""
    loaded = _load(name)
    result = baseline.solve(loaded.instance, loaded.config)
    schedule = build_schedule(loaded.instance, loaded.config, [], result, name)
    exact = compute_penalties(loaded.instance, schedule)
    assert lns.phase1_penalties(loaded.instance, result.solution.sittings) == {k: exact[k] for k in lns.PHASE1_KEYS}


def test_subproblem_keeps_fixed_courses_and_never_worse():
    """Mô hình con giữ nguyên lượt thi của các môn ngoài vùng, và (nhờ gợi ý) không trả lịch kém hơn lịch hiện tại."""
    loaded = _load("medium")
    instance, config = loaded.instance, dict(loaded.config, num_workers=4)
    current = baseline.solve(instance, config).solution.sittings
    rng = random.Random(0)
    label, free = lns._neighborhood(instance, current, 2, rng, lns._conflicts(instance))
    assert free and free < set(instance.courses), label
    status, new = lns._solve_sub(instance, config, current, free, 10, 0)
    assert status in ("OPTIMAL", "FEASIBLE") and new is not None
    key = lambda st: (st.course_id, st.start, tuple(st.rooms), tuple(sorted(st.students)))
    assert sorted(key(st) for st in new if st.course_id not in free) == \
        sorted(key(st) for st in current if st.course_id not in free)
    z = lambda sittings: lns._weighted(lns.phase1_penalties(instance, sittings), config["weights"])
    assert z(new) <= z(current)


def test_neighborhood_by_day_and_by_conflict():
    loaded = _load("medium")
    instance = loaded.instance
    current = baseline.solve(instance, loaded.config).solution.sittings
    shared = lns._conflicts(instance)
    labels = set()
    rng = random.Random(1)
    for _ in range(20):
        label, free = lns._neighborhood(instance, current, 3, rng, shared)
        assert free <= set(instance.courses)
        labels.add(label.split()[0])
    assert {"3", "cụm"} <= labels       # cả hai kiểu vùng lân cận đều được chọn


@pytest.mark.parametrize("name", ["toy_gen", "medium"])
def test_lns_valid_and_not_worse_than_greedy(name):
    loaded = _load(name)
    config = dict(loaded.config, strategy="lns", time_limit_sec=25)
    result = solve(loaded.instance, config)
    greedy = baseline.solve(loaded.instance, loaded.config)
    assert result.status in ("OPTIMAL", "FEASIBLE")
    schedule = build_schedule(loaded.instance, config, [], result, name)
    assert schedule["violations"] == []
    assert result.penalties == compute_penalties(loaded.instance, schedule)
    assert result.objective <= greedy.objective
    assert result.best_bound is not None and result.best_bound <= result.objective
    assert any(m.code == "S11" for m in result.messages)
    assert result.solve_time_sec <= 25 + 5


def test_lns_retries_unknown_with_original_deadline(monkeypatch):
    import time
    from src import exam_solver, lns
    from src.instance import SolveResult

    loaded = load_instance(os.path.join(ROOT, "data", "toy"))
    monkeypatch.setattr("src.baseline.solve", lambda *a, **kw: SolveResult("UNKNOWN", 0))
    monkeypatch.setattr(exam_solver, "_solve_two_phase", lambda *a, **kw: SolveResult("UNKNOWN", 0))
    start = time.monotonic()
    deadline = start + 8
    calls = []

    def retry(instance, config, **kwargs):
        calls.append((config["strategy"], kwargs["_deadline"]))
        return SolveResult("UNKNOWN", 0)

    monkeypatch.setattr(exam_solver, "solve", retry)
    result = lns.solve_lns(loaded.instance, loaded.config, started_at=start, deadline=deadline)
    assert calls == [("single", deadline)] and result.status == "UNKNOWN"


def test_lns_strategy_in_config(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"strategy": "lns"}), encoding="utf-8")
    loaded = load_instance(os.path.join(ROOT, "data", "toy"), str(path))
    assert loaded.ok and loaded.config["strategy"] == "lns"
