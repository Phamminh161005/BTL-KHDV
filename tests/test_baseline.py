"""Kiểm thử phương án đối chứng tham lam DSatur (src/baseline.py)."""
import json
import os

import pytest

from src import baseline
from src.data_loader import load_instance
from src.kpi import compute_penalties
from src.run import run
from src.schedule import build_schedule

ROOT = os.path.join(os.path.dirname(__file__), "..")
CONFIG = os.path.join(ROOT, "configs", "default.json")


def _load(name):
    loaded = load_instance(os.path.join(ROOT, "data", name), CONFIG)
    assert loaded.ok
    return loaded


@pytest.mark.parametrize("name", ["toy", "toy_gen", "medium", "large"])
def test_baseline_valid_and_scored_like_validator(name):
    loaded = _load(name)
    result = baseline.solve(loaded.instance, loaded.config)
    assert result.status == "FEASIBLE" and result.best_bound is None
    schedule = build_schedule(loaded.instance, loaded.config, [], result, name)
    assert schedule["violations"] == []                    # thỏa mọi ràng buộc cứng
    assert result.penalties == compute_penalties(loaded.instance, schedule)
    assert result.objective == sum(loaded.config["weights"][k] * v for k, v in result.penalties.items())
    assert result.solve_time_sec < 10
    assert any(m.code == "S08" for m in result.messages)


def test_baseline_not_better_than_proven_optimum():
    """Lịch tối ưu đã chứng minh của toy là 2391; phương án tham lam không thể tốt hơn."""
    loaded = _load("toy")
    assert baseline.solve(loaded.instance, loaded.config).objective >= 2391


def test_baseline_deterministic():
    loaded = _load("medium")
    a = baseline.solve(loaded.instance, loaded.config)
    b = baseline.solve(loaded.instance, loaded.config)
    assert a.objective == b.objective
    assert [(s.course_id, s.start, s.rooms) for s in a.solution.sittings] == \
           [(s.course_id, s.start, s.rooms) for s in b.solution.sittings]


@pytest.mark.parametrize("change", [{"proctors_per_room": 3}, {"forbid_own_course": True}])
def test_baseline_respects_parameters(change):
    loaded = _load("medium")
    cfg = dict(loaded.config, **change)
    result = baseline.solve(loaded.instance, cfg)
    assert result.status == "FEASIBLE"
    assert build_schedule(loaded.instance, cfg, [], result, "medium")["violations"] == []


def test_baseline_failure_is_unknown_not_infeasible():
    loaded = _load("toy")
    result = baseline.solve(loaded.instance, dict(loaded.config, proctors_per_room=50))
    assert result.status == "UNKNOWN" and result.solution is None
    assert any(m.code == "S09" for m in result.messages)


def test_dsatur_order_puts_most_conflicting_first():
    loaded = _load("medium")
    order = baseline.dsatur_order(loaded.instance)
    assert sorted(order) == sorted(loaded.instance.courses)
    degree = {c: len(n) for c, n in baseline._conflicts(loaded.instance).items()}
    assert degree[order[0]] == max(degree.values())


def test_run_cli_with_baseline(tmp_path):
    out = tmp_path / "baseline.json"
    schedule = run(os.path.join(ROOT, "data", "toy"), CONFIG, str(out), solver="baseline")
    assert schedule["status"] == "FEASIBLE" and schedule["violations"] == []
    saved = json.loads(out.read_text(encoding="utf-8"))
    assert saved["meta"]["solver"].startswith("Baseline")


# ---------------------------------------------------------------- khởi động ấm (warm_start = "baseline")

from src import exam_solver  # noqa: E402


def test_warm_start_reaches_optimum_on_toy():
    loaded = _load("toy")
    cfg = dict(loaded.config, warm_start="baseline", time_limit_sec=120)
    result = exam_solver.solve(loaded.instance, cfg)
    assert result.status == "OPTIMAL" and result.objective == 2391
    assert any(m.code == "S10" and "2631" in m.message for m in result.messages)


def test_warm_start_never_worse_than_baseline():
    """Hết giờ trước khi ILP có lịch: trả lịch tham lam, hợp lệ, cùng Z với phương án đối chứng."""
    loaded = _load("medium")
    base = baseline.solve(loaded.instance, loaded.config)
    cfg = dict(loaded.config, warm_start="baseline", time_limit_sec=0.01)
    result = exam_solver.solve(loaded.instance, cfg)
    assert result.objective is not None and result.objective <= base.objective
    assert build_schedule(loaded.instance, cfg, [], result, "medium")["violations"] == []
    assert any(m.code == "S10" for m in result.messages)


def test_warm_start_config_validation(tmp_path):
    from src.config import load_config
    path = tmp_path / "c.json"
    path.write_text(json.dumps({"warm_start": "greedy"}), encoding="utf-8")
    messages = []
    load_config(str(path), messages)
    assert any(m.code == "D12" and m.level == "error" for m in messages)


def test_default_config_uses_warm_start():
    assert _load("toy").config["warm_start"] == "baseline"
