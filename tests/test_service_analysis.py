"""Kiểm thử phân tích hàng đợi và tồn kho (src/service_analysis.py)."""
import json
import os

import pytest

from src.data_loader_b import load_instance_b
from src.kpi_b import compute_kpi
from src.service_analysis import (analyse, erlang_b, erlang_c, lab_queue_model, mmc, newsvendor_reserve,
                                  newsvendor_sensitivity, reserve_blocking, reserve_vs_ratio)

ROOT = os.path.join(os.path.dirname(__file__), "..")


def _toy_b():
    loaded = load_instance_b(os.path.join(ROOT, "data", "toy_b"))
    assert loaded.ok
    with open(os.path.join(ROOT, "tests", "reference", "toy_timetable.json"), encoding="utf-8") as f:
        return loaded.instance, json.load(f)


def test_erlang_formulas_known_values():
    assert erlang_b(0, 1.0) == 1.0
    assert erlang_b(1, 1.0) == pytest.approx(0.5)
    assert erlang_b(2, 1.0) == pytest.approx(0.2)
    assert erlang_c(2, 1.0) == pytest.approx(1 / 3)
    assert erlang_c(2, 2.0) == 1.0          # không ổn định


def test_mm1_matches_closed_form():
    r = mmc(0.5, 1.0, 1)                     # M/M/1: Lq = rho^2/(1-rho), Wq = rho/(mu-lambda)
    assert r.stable and r.utilization == pytest.approx(0.5)
    assert r.p_wait == pytest.approx(0.5)
    assert r.lq == pytest.approx(0.5)
    assert r.wq == pytest.approx(1.0)
    assert r.l == pytest.approx(r.arrival_rate * r.w)   # định luật Little
    assert r.wq_deterministic == pytest.approx(0.5)     # M/D/1 chính xác: Wq = rho/(2 mu (1 - rho)) = 0,5
    assert not mmc(3.0, 1.0, 2).stable


def test_newsvendor_reserve():
    # R = 0: mọi phòng hỏng đều thiếu, chi phí 80 x 4 x 0,05 = 16; R = m: không lớp nào, mọi phòng dự phòng còn
    # dùng được đều bỏ trống, chi phí 15 x 4 x 0,95 = 57
    nv = newsvendor_reserve(4, 0.05, 80, 15)
    costs = [row["expected_cost"] for row in nv["table"]]
    assert costs[0] == pytest.approx(16.0) and costs[4] == pytest.approx(57.0)
    assert nv["optimal_reserve"] == costs.index(min(costs)) == 1
    assert nv["implied_ratio"] == pytest.approx(0.75)
    assert newsvendor_reserve(4, 0.0, 80, 15)["optimal_reserve"] == 0     # không bao giờ hỏng
    assert newsvendor_reserve(4, 0.05, 80, 0)["optimal_reserve"] == 4     # bỏ trống không tốn gì
    with pytest.raises(ValueError):
        newsvendor_reserve(4, 1.5, 80, 15)


def test_newsvendor_matches_simulation():
    """Đối chiếu chi phí kỳ vọng với mô phỏng: m - R phòng có lớp và R phòng dự phòng hỏng độc lập."""
    import random
    rng = random.Random(7)
    m, p, cu, co = 4, 0.2, 80, 15
    nv = newsvendor_reserve(m, p, cu, co)
    for row in nv["table"]:
        r, total, n = row["reserve"], 0.0, 40000
        for _ in range(n):
            demand = sum(rng.random() < p for _ in range(m - r))
            spare = r - sum(rng.random() < p for _ in range(r))
            total += cu * max(0, demand - spare) + co * max(0, spare - demand)
        assert total / n == pytest.approx(row["expected_cost"], rel=0.03, abs=0.3), r


def test_queue_utilization_matches_kpi():
    instance, timetable = _toy_b()
    queue = lab_queue_model(instance, timetable["sessions"])
    kpi = compute_kpi(instance, timetable, 0)
    assert queue.utilization == pytest.approx(kpi["room_utilization_lab"], abs=1e-4)
    assert queue.servers == len(instance.lab_rooms)


def test_reserve_blocking_per_slot():
    instance, timetable = _toy_b()
    rb = reserve_blocking(instance, timetable["sessions"], urgent_rate=0.5)
    assert len(rb["slots"]) == len(instance.slots)
    for row in rb["slots"]:
        assert row["spare"] == max(0, row["labs_available"] - row["labs_used"])
        assert row["p_block"] == pytest.approx(erlang_b(row["spare"], 0.5), abs=1e-4)
    assert rb["slots_without_spare"] == sum(r["spare"] == 0 for r in rb["slots"])
    # Không có yêu cầu đột xuất thì không có gì bị từ chối
    assert reserve_blocking(instance, timetable["sessions"], urgent_rate=0.0)["expected_blocked_per_week"] == 0


def test_analyse_report_shape():
    instance, timetable = _toy_b()
    report = analyse(instance, timetable)
    assert set(report) == {"queue_without_timetable", "reserve_blocking", "newsvendor", "newsvendor_sensitivity",
                           "parameters"}
    for row in reserve_vs_ratio(instance, 0.85):
        assert 0 <= row["reserve_newsvendor"] <= row["labs"]


def test_render_in_app():
    from streamlit.testing.v1 import AppTest

    def page():
        import json, os
        from app.timetable_b import render_service_analysis
        from src.data_loader_b import load_instance_b
        root = os.environ["SA_ROOT"]
        loaded = load_instance_b(os.path.join(root, "data", "toy_b"))
        with open(os.path.join(root, "tests", "reference", "toy_timetable.json"), encoding="utf-8") as f:
            render_service_analysis(loaded.instance, json.load(f)["sessions"], 0.85)

    os.environ["SA_ROOT"] = os.path.abspath(ROOT)
    at = AppTest.from_function(page).run(timeout=60)
    assert not at.exception
    labels = [m.label for m in at.metric]
    assert "P(phải chờ)" in labels and "Yêu cầu bị từ chối / tuần" in labels
    assert at.selectbox(key="sa_sens_m").options      # có bảng độ nhạy
    at.number_input(key="sa_urgent").set_value(0.0).run(timeout=60)
    assert next(m for m in at.metric if m.label == "Yêu cầu bị từ chối / tuần").value == "0.00"



def test_newsvendor_sensitivity_monotone_and_consistent():
    sens = newsvendor_sensitivity(4)
    ps, cos = sens["p_values"], sens["cost_idle_values"]
    for co in cos:   # hỏng nhiều hơn thì không cần ít dự phòng hơn
        col = [sens["grid"][p][co] for p in ps]
        assert col == sorted(col)
    for p in ps:     # bỏ trống càng đắt thì càng ít dự phòng
        row = [sens["grid"][p][co] for co in cos]
        assert row == sorted(row, reverse=True)
    assert sens["grid"][0.05][15] == newsvendor_reserve(4, 0.05, 80, 15)["optimal_reserve"] == 1
    # Ngưỡng: với c_o = 15, p = 3% chưa cần dự phòng, p = 5% thì cần 1 phòng
    assert sens["thresholds"][15][1] == 0.05
    # Chỉ tỷ lệ chi phí quyết định: nhân đôi cả hai chi phí không đổi nghiệm
    assert newsvendor_reserve(4, 0.1, 160, 30)["optimal_reserve"] == newsvendor_reserve(4, 0.1, 80, 15)["optimal_reserve"]
