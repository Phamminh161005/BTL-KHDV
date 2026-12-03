"""Kiểm thử cận dưới tĩnh (src/bounds.py), chiến lược auto và chạy nhiều seed (src/exam_solver.py)."""
import json
import os

import pytest

from src.bounds import _min_subset_sum_at_least, objective_lower_bound, penalty_lower_bounds
from src.config import load_config
from src.data_loader import load_instance
from src import exam_solver

ROOT = os.path.join(os.path.dirname(__file__), "..")
CONFIG = os.path.join(ROOT, "configs", "default.json")


def _load(name):
    loaded = load_instance(os.path.join(ROOT, "data", name), CONFIG)
    assert loaded.ok
    return loaded


def test_min_subset_sum():
    assert _min_subset_sum_at_least([60, 40, 30], 65, repeat=False) == 70
    assert _min_subset_sum_at_least([60, 40, 30], 131, repeat=False) is None
    assert _min_subset_sum_at_least([30], 65, repeat=True) == 90
    assert _min_subset_sum_at_least([25, 40], 0, repeat=False) == 0
    assert _min_subset_sum_at_least([], 5, repeat=True) is None


@pytest.mark.parametrize("name", ["toy", "toy_gen", "medium", "large"])
def test_bounds_non_negative(name):
    lb = penalty_lower_bounds(_load(name).instance)
    assert set(lb) == {f"A-S{k}" for k in range(1, 7)}
    assert all(isinstance(v, int) and v >= 0 for v in lb.values())


def test_bounds_valid_for_reference_optimum():
    """Lịch tối ưu tham chiếu của toy phải thỏa mọi cận; ở toy ba cận P3, P4, P6 đều chặt."""
    loaded = _load("toy")
    lb = penalty_lower_bounds(loaded.instance)
    with open(os.path.join(ROOT, "tests", "reference", "toy_schedule.json"), encoding="utf-8") as f:
        ref = json.load(f)
    for key, value in lb.items():
        assert ref["penalties"][key] >= value, key
    assert (lb["A-S3"], lb["A-S4"], lb["A-S6"]) == (1, 41, 3)
    assert objective_lower_bound(loaded.instance, loaded.config["weights"]) <= ref["objective"]


@pytest.mark.parametrize("strategy", ["single", "two_phase"])
def test_solver_bound_at_least_static(strategy):
    """Cận dưới solver báo không nhỏ hơn cận tĩnh (trước đây có thể âm), lời giải vẫn tối ưu 2391."""
    loaded = _load("toy")
    cfg = dict(loaded.config, strategy=strategy, time_limit_sec=120)
    result = exam_solver.solve(loaded.instance, cfg)
    assert result.status == "OPTIMAL"
    assert result.objective == 2391
    assert result.best_bound >= objective_lower_bound(loaded.instance, cfg["weights"]) - 1e-6


def test_auto_strategy_choice():
    toy, medium = _load("toy"), _load("medium")
    assert exam_solver.resolve_strategy(toy.instance, {"strategy": "auto"}) == "single"
    assert exam_solver.resolve_strategy(medium.instance, {"strategy": "auto"}) == "two_phase"
    assert exam_solver.resolve_strategy(medium.instance, {"strategy": "single"}) == "single"


def test_auto_strategy_solve_message():
    loaded = _load("toy")
    result = exam_solver.solve(loaded.instance, dict(loaded.config, strategy="auto", time_limit_sec=120))
    assert result.status == "OPTIMAL" and result.objective == 2391
    assert any(m.code == "S06" and "single" in m.message for m in result.messages)


def test_multi_seed_keeps_best_and_stops_when_optimal():
    loaded = _load("toy")
    cfg = dict(loaded.config, strategy="single", seeds=[3, 4, 5], time_limit_sec=240)
    result = exam_solver.solve(loaded.instance, cfg)
    assert result.status == "OPTIMAL" and result.objective == 2391
    msg = next(m for m in result.messages if m.code == "S07")
    assert msg.message.count("seed ") == 1   # seed đầu đã chứng minh tối ưu nên dừng sớm


def test_config_seeds_and_strategy_validation(tmp_path):
    good = tmp_path / "good.json"
    good.write_text(json.dumps({"strategy": "auto", "seeds": [0, 1]}), encoding="utf-8")
    messages = []
    cfg = load_config(str(good), messages)
    assert not messages and cfg["strategy"] == "auto" and cfg["seeds"] == [0, 1]
    for bad_value in ([], [-1], "0 1", [1.5]):
        bad = tmp_path / "bad.json"
        bad.write_text(json.dumps({"seeds": bad_value}), encoding="utf-8")
        messages = []
        load_config(str(bad), messages)
        assert any(m.code == "D12" and m.level == "error" for m in messages), bad_value


def test_pulp_accepts_auto():
    from src import exam_solver_pulp
    loaded = _load("toy")
    result = exam_solver_pulp.solve(loaded.instance, dict(loaded.config, strategy="auto", time_limit_sec=5))
    assert result.status in ("OPTIMAL", "FEASIBLE", "UNKNOWN")
