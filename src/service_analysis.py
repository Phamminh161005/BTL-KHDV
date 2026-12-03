"""Phân tích lịch phòng máy bằng mô hình hàng đợi và mô hình tồn kho (scope mục 1.4, báo cáo chương 6).

Ba phân tích, đều dựa trên lịch tuần của bài toán B (timetable.json) và dữ liệu đầu vào:

1. Hàng đợi M/M/c "nếu không có lịch" (lab_queue_model). Coi c phòng máy là c máy phục vụ, mỗi buổi thực hành
   là một yêu cầu cần đúng một ca. Nếu phòng máy được cấp theo kiểu ai đến trước dùng trước, không xếp lịch,
   thì với cùng nhu cầu và cùng hệ số sử dụng rho, công thức Erlang C cho biết xác suất một yêu cầu phải chờ và
   thời gian chờ trung bình. Đây là lý do cần xếp lịch trước: lịch ILP đưa thời gian chờ về 0 với cùng rho.
2. Dự phòng theo ca bằng Erlang B (reserve_blocking). Ở mỗi ca, số phòng máy còn trống là số "máy phục vụ" cho
   yêu cầu đột xuất (phòng máy khác hỏng, buổi bù). Yêu cầu không tìm được phòng trống bị từ chối (hệ M/M/s/s),
   tức buổi đó phải dời ca. Xác suất từ chối là Erlang B. So sánh lịch bật/tắt B-S4 cho thấy giá trị của dự phòng.
3. Tồn kho kiểu newsvendor cho số phòng máy dự phòng mỗi ca (newsvendor_reserve). Có m phòng máy rảnh, giữ R
   phòng trống làm dự phòng, m - R phòng có lớp. Mỗi phòng hỏng độc lập với xác suất p trong ca. Chỉ phòng đang có
   lớp bị hỏng mới cần phòng thay: nhu cầu D ~ Binomial(m - R, p); phòng dự phòng cũng có thể hỏng, nên số phòng
   thay dùng được là S = R - F, F ~ Binomial(R, p). Thiếu một phòng (lớp phải dời ca thay vì đổi phòng) tốn c_u,
   một phòng dự phòng còn dùng được mà bỏ trống tốn c_o. R tối ưu là R có chi phí kỳ vọng
   c_u E[(D - S)+] + c_o E[(S - D)+] nhỏ nhất, tìm bằng cách duyệt R = 0..m (khác newsvendor cổ điển ở chỗ nhu
   cầu giảm khi R tăng, nên không dùng trực tiếp tỷ số tới hạn; tỷ số c_u/(c_u+c_o) vẫn được báo để tham khảo).
   Từ R suy ra ngưỡng sử dụng rho* = (m - R)/m để đối chiếu với lab_reserve_ratio = 0,85 của B-S4.
   Vì p và c_o là giả định, newsvendor_sensitivity quét một lưới giá trị để chỉ ra kết luận đổi ở ngưỡng nào.

Giả định gần đúng: (1) M/M/c giả định thời gian phục vụ ngẫu nhiên theo phân phối mũ, trong khi một buổi học dài
đúng một ca. Với thời gian phục vụ cố định (M/D/c), xấp xỉ Allen-Cunneen cho Wq(M/D/c) ~ Wq(M/M/c)/2; cả hai số đều
được báo. (2) Xác suất từ chối Erlang B không phụ thuộc phân phối thời gian phục vụ (tính chất bất biến), nên dùng
được cho buổi dài cố định một ca. (3) Erlang B và newsvendor coi mọi phòng máy như nhau, bỏ qua việc phòng dự phòng
có thể ít máy hơn sĩ số lớp cần chuyển; experiments/perf_b.py (reserve_counts) có tính sức chứa khi đếm buổi chỉ cần
đổi phòng.

Đơn vị thời gian là một ca (150 phút). Các tham số mặc định chỉ để minh họa; báo cáo nên nêu rõ giá trị đã dùng.

Chạy từ thư mục gốc:
    python -m src.service_analysis --data data/medium_b                       # giải lịch rồi phân tích
    python -m src.service_analysis --data data/medium_b --timetable output/medium_b/timetable.json
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from dataclasses import asdict, dataclass

from src.instance_b import InstanceB, WeekSlot

# Mặc định: thiếu phòng dự phòng thì lớp phải dời ca thay vì chỉ đổi phòng; chi phí chênh lệch lấy theo trọng số
# xếp lại B-R1 - B-R2 = 100 - 20 (model_spec B.9). Một ca phòng máy bỏ trống: 15 (tham số, có thể đổi).
DEFAULT_COST_SHORT = 80
DEFAULT_COST_IDLE = 15
DEFAULT_FAIL_PROB = 0.05        # xác suất một phòng máy không dùng được trong một ca
DEFAULT_URGENT_RATE = 0.3       # số yêu cầu phòng máy đột xuất trung bình mỗi ca


# ---------------------------------------------------------------------------------------------- công thức chung
def erlang_b(c: int, a: float) -> float:
    """Xác suất từ chối của hệ M/M/c/c với tải a = lambda/mu (công thức truy hồi, ổn định số)."""
    if c < 0 or a < 0:
        raise ValueError("c và a phải không âm")
    b = 1.0
    for k in range(1, c + 1):
        b = a * b / (k + a * b)
    return b


def erlang_c(c: int, a: float) -> float:
    """Xác suất phải chờ của hệ M/M/c với tải a. Bằng 1 khi hệ không ổn định (a >= c)."""
    if c <= 0 or a >= c:
        return 1.0
    b = erlang_b(c, a)
    return c * b / (c - a * (1 - b))


@dataclass
class MMcResult:
    arrival_rate: float      # lambda, yêu cầu mỗi ca
    service_rate: float      # mu, yêu cầu mỗi ca mà một phòng phục vụ được
    servers: int             # c
    utilization: float       # rho = lambda / (c mu)
    stable: bool
    p_wait: float            # P(phải chờ), Erlang C
    lq: float | None         # số yêu cầu chờ trung bình
    wq: float | None         # thời gian chờ trung bình (ca)
    w: float | None          # thời gian trong hệ trung bình (ca)
    l: float | None          # số yêu cầu trong hệ trung bình
    wq_deterministic: float | None = None   # Wq xấp xỉ khi thời gian phục vụ cố định (M/D/c, Allen-Cunneen)


def mmc(arrival_rate: float, service_rate: float, servers: int) -> MMcResult:
    """Các chỉ số của hệ M/M/c (Little: L = lambda W)."""
    if arrival_rate < 0 or service_rate <= 0 or servers < 1:
        raise ValueError("Cần lambda >= 0, mu > 0, c >= 1")
    a = arrival_rate / service_rate
    rho = a / servers
    if rho >= 1:
        return MMcResult(arrival_rate, service_rate, servers, rho, False, 1.0, None, None, None, None)
    pw = erlang_c(servers, a)
    lq = pw * rho / (1 - rho)
    wq = lq / arrival_rate if arrival_rate > 0 else 0.0
    w = wq + 1 / service_rate
    # Allen-Cunneen: Wq(G/G/c) ~ Wq(M/M/c) (Ca^2 + Cs^2)/2; đến Poisson Ca^2 = 1, phục vụ cố định Cs^2 = 0
    return MMcResult(arrival_rate, service_rate, servers, rho, True, pw, lq, wq, w, arrival_rate * w, wq / 2)


# ---------------------------------------------------------------------------------------------- dùng lịch tuần B
def _slot(session: dict) -> WeekSlot:
    return session["weekday"], session["period"]


def lab_usage(instance: InstanceB, sessions: list[dict]) -> dict[WeekSlot, tuple[int, int]]:
    """Mỗi ca: (m_t số phòng máy không bận, số phòng máy đang có lớp)."""
    labs = set(instance.lab_rooms)
    used: dict[WeekSlot, int] = {}
    for s in sessions:
        if s["room_id"] in labs:
            used[_slot(s)] = used.get(_slot(s), 0) + 1
    return {t: (instance.labs_available(t), used.get(t, 0)) for t in instance.slots}


def lab_queue_model(instance: InstanceB, sessions: list[dict], extra_per_week: float = 0.0) -> MMcResult:
    """Hệ M/M/c tương đương nếu cấp phòng máy theo yêu cầu, không xếp lịch.

    c = số phòng máy; lambda = (số buổi thực hành trong tuần + yêu cầu thêm) / số ca. Một buổi chiếm một ca,
    nhưng phòng máy có ca bận (bảo trì) nên tốc độ phục vụ hiệu dụng của mỗi phòng là
    mu = (số cặp phòng máy-ca không bận) / (c x số ca). Khi đó rho = lambda / (c mu) đúng bằng KPI
    room_utilization_lab của lịch."""
    usage = lab_usage(instance, sessions)
    servers = len(instance.lab_rooms)
    if not usage or servers == 0:
        raise ValueError("Không có ca nào hoặc không có phòng máy")
    available = sum(m for m, _ in usage.values())
    if available == 0:
        raise ValueError("Mọi phòng máy đều bận ở mọi ca")
    demand = sum(u for _, u in usage.values()) + extra_per_week
    return mmc(demand / len(usage), available / (servers * len(usage)), servers)


def reserve_blocking(instance: InstanceB, sessions: list[dict], urgent_rate: float = DEFAULT_URGENT_RATE) -> dict:
    """Erlang B theo từng ca: yêu cầu đột xuất (tải urgent_rate mỗi ca) gặp s_t = m_t - dùng_t phòng trống.

    Trả về bảng theo ca và tổng số yêu cầu bị từ chối kỳ vọng mỗi tuần (phải dời ca)."""
    rows = []
    blocked = 0.0
    for t, (available, used) in sorted(lab_usage(instance, sessions).items()):
        spare = max(0, available - used)
        p_block = erlang_b(spare, urgent_rate)
        blocked += urgent_rate * p_block
        rows.append({"weekday": t[0], "period": t[1], "labs_available": available, "labs_used": used,
                     "spare": spare, "p_block": round(p_block, 4)})
    return {"urgent_rate": urgent_rate, "slots": rows,
            "expected_blocked_per_week": round(blocked, 4),
            "slots_without_spare": sum(r["spare"] == 0 for r in rows),
            "max_p_block": max((r["p_block"] for r in rows), default=0.0)}


# ---------------------------------------------------------------------------------------------- tồn kho
def _binom_pmf(m: int, p: float, k: int) -> float:
    return math.comb(m, k) * p ** k * (1 - p) ** (m - k)


def newsvendor_reserve(m: int, p_fail: float = DEFAULT_FAIL_PROB, cost_short: float = DEFAULT_COST_SHORT,
                       cost_idle: float = DEFAULT_COST_IDLE) -> dict:
    """Số phòng máy dự phòng R tối ưu mỗi ca khi có m phòng máy rảnh (xem mô tả mục 3 ở đầu module).

    Với mỗi R: D ~ Binomial(m - R, p) phòng có lớp bị hỏng, S = R - F với F ~ Binomial(R, p) phòng dự phòng còn
    dùng được. Chi phí kỳ vọng c_u E[(D - S)+] + c_o E[(S - D)+]. Cùng chi phí thì chọn R nhỏ hơn."""
    if m < 0 or not 0 <= p_fail <= 1 or cost_short < 0 or cost_idle < 0 or cost_short + cost_idle == 0:
        raise ValueError("Tham số newsvendor không hợp lệ")
    table, best, best_cost = [], 0, None
    for r in range(m + 1):
        pmf_d = [_binom_pmf(m - r, p_fail, k) for k in range(m - r + 1)]
        pmf_s = [_binom_pmf(r, p_fail, r - k) for k in range(r + 1)]      # P(S = k) = P(F = r - k)
        short = sum(pd * ps * max(0, d - k) for d, pd in enumerate(pmf_d) for k, ps in enumerate(pmf_s))
        idle = sum(pd * ps * max(0, k - d) for d, pd in enumerate(pmf_d) for k, ps in enumerate(pmf_s))
        cost = cost_short * short + cost_idle * idle
        table.append({"reserve": r, "expected_short": round(short, 4), "expected_idle": round(idle, 4),
                      "expected_cost": round(cost, 4)})
        if best_cost is None or cost < best_cost - 1e-12:
            best, best_cost = r, cost
    return {"labs": m, "p_fail": p_fail, "cost_short": cost_short, "cost_idle": cost_idle,
            "critical_ratio": round(cost_short / (cost_short + cost_idle), 4), "optimal_reserve": best,
            "implied_ratio": round((m - best) / m, 4) if m else None, "table": table}


def reserve_vs_ratio(instance: InstanceB, rho: float, **kwargs) -> list[dict]:
    """Với mỗi giá trị m_t có trong lịch: số phòng dự phòng B-S4 giữ (m_t - floor(rho m_t)) so với newsvendor."""
    rows = []
    for m in sorted({instance.labs_available(t) for t in instance.slots}):
        if m == 0:
            continue
        nv = newsvendor_reserve(m, **kwargs)
        rows.append({"labs": m, "reserve_b_s4": m - math.floor(rho * m + 1e-9),
                     "reserve_newsvendor": nv["optimal_reserve"], "implied_ratio": nv["implied_ratio"]})
    return rows


# Lưới tham số mặc định cho bảng độ nhạy newsvendor
SENSITIVITY_P = (0.01, 0.02, 0.03, 0.05, 0.075, 0.10, 0.15, 0.20)
SENSITIVITY_COST_IDLE = (5, 10, 15, 25, 40, 80)


def newsvendor_sensitivity(m: int, p_values=SENSITIVITY_P, cost_idle_values=SENSITIVITY_COST_IDLE,
                           cost_short: float = DEFAULT_COST_SHORT) -> dict:
    """Bảng độ nhạy: số phòng dự phòng tối ưu R* khi đổi xác suất hỏng p và chi phí bỏ trống c_o (c_u cố định).

    Vì R* chỉ phụ thuộc tỷ lệ c_o / c_u (nhân cả hai chi phí với cùng một số thì nghiệm không đổi), đổi c_o với c_u
    cố định là đủ để quét mọi tỷ lệ chi phí. Trả về lưới R*[p][c_o] và, với mỗi c_o, ngưỡng p nhỏ nhất trong lưới
    mà từ đó cần giữ ít nhất 1, 2, ... phòng."""
    grid = {p: {co: newsvendor_reserve(m, p, cost_short, co)["optimal_reserve"] for co in cost_idle_values}
            for p in p_values}
    thresholds = {}
    for co in cost_idle_values:
        first = {}
        for p in p_values:
            r = grid[p][co]
            for k in range(1, r + 1):
                first.setdefault(k, p)
        thresholds[co] = first
    return {"labs": m, "cost_short": cost_short, "p_values": list(p_values),
            "cost_idle_values": list(cost_idle_values), "grid": grid, "thresholds": thresholds}


def analyse(instance: InstanceB, timetable: dict, *, rho: float = 0.85, urgent_rate: float = DEFAULT_URGENT_RATE,
            p_fail: float = DEFAULT_FAIL_PROB, cost_short: float = DEFAULT_COST_SHORT,
            cost_idle: float = DEFAULT_COST_IDLE) -> dict:
    """Gộp ba phân tích cho một lịch tuần."""
    sessions = timetable["sessions"]
    queue = lab_queue_model(instance, sessions)
    return {
        "queue_without_timetable": asdict(queue),
        "reserve_blocking": reserve_blocking(instance, sessions, urgent_rate),
        "newsvendor": reserve_vs_ratio(instance, rho, p_fail=p_fail, cost_short=cost_short, cost_idle=cost_idle),
        "newsvendor_sensitivity": [newsvendor_sensitivity(m, cost_short=cost_short)
                                   for m in sorted({instance.labs_available(t) for t in instance.slots}) if m > 0],
        "parameters": {"lab_reserve_ratio": rho, "urgent_rate": urgent_rate, "p_fail": p_fail,
                       "cost_short": cost_short, "cost_idle": cost_idle},
    }


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    ap = argparse.ArgumentParser(description="Phân tích hàng đợi và tồn kho cho lịch phòng máy (bài B)")
    ap.add_argument("--data", required=True, help="Thư mục bộ dữ liệu B, ví dụ data/medium_b")
    ap.add_argument("--timetable", default=None, help="timetable.json; bỏ trống thì giải bằng configs/problem_b.json")
    ap.add_argument("--config", default="configs/problem_b.json")
    ap.add_argument("--urgent-rate", type=float, default=DEFAULT_URGENT_RATE)
    ap.add_argument("--p-fail", type=float, default=DEFAULT_FAIL_PROB)
    ap.add_argument("--cost-short", type=float, default=DEFAULT_COST_SHORT)
    ap.add_argument("--cost-idle", type=float, default=DEFAULT_COST_IDLE)
    ap.add_argument("--out", default=None, help="Ghi kết quả JSON ra file")
    args = ap.parse_args()

    from src.data_loader_b import load_instance_b
    loaded = load_instance_b(args.data, args.config)
    if not loaded.ok:
        print("Dữ liệu B lỗi: " + "; ".join(m.message for m in loaded.messages if m.level == "error"))
        return 2
    if args.timetable:
        with open(args.timetable, encoding="utf-8") as f:
            timetable = json.load(f)
    else:
        from src.room_solver import solve
        result = solve(loaded.instance, loaded.config)
        if result.solution is None:
            print(f"Không giải được lịch B: {result.status}")
            return 1
        timetable = {"sessions": [{"class_id": s.class_id, "room_id": s.room_id, "weekday": s.slot[0],
                                   "period": s.slot[1]} for s in result.solution.sessions]}
    report = analyse(loaded.instance, timetable, rho=loaded.config["lab_reserve_ratio"],
                     urgent_rate=args.urgent_rate, p_fail=args.p_fail, cost_short=args.cost_short,
                     cost_idle=args.cost_idle)
    if args.out:   # ghi file trước khi in, để kết quả vẫn được lưu nếu luồng in bị ngắt
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2, default=str)
    q = report["queue_without_timetable"]
    print(f"M/M/c không xếp lịch: c={q['servers']}, rho={q['utilization']:.2%}, P(chờ)={q['p_wait']:.2%}, "
          f"Wq={q['wq'] if q['wq'] is None else round(q['wq'], 3)} ca "
          f"(buổi dài cố định, M/D/c xấp xỉ: {q['wq_deterministic'] if q['wq'] is None else round(q['wq_deterministic'], 3)} ca)")
    rb = report["reserve_blocking"]
    print(f"Erlang B: {rb['slots_without_spare']} ca không còn phòng máy trống, "
          f"yêu cầu đột xuất bị từ chối kỳ vọng {rb['expected_blocked_per_week']}/tuần")
    for row in report["newsvendor"]:
        print(f"Newsvendor m={row['labs']}: dự phòng tối ưu {row['reserve_newsvendor']} "
              f"(B-S4 giữ {row['reserve_b_s4']}), rho* = {row['implied_ratio']}")
    for sens in report["newsvendor_sensitivity"]:
        print(f"\nĐộ nhạy newsvendor, m={sens['labs']} phòng máy rảnh/ca (chi phí thiếu {sens['cost_short']:g}); "
              "ô là số phòng dự phòng tối ưu:")
        print("  p \\ chi phí bỏ trống " + "".join(f"{co:>6g}" for co in sens["cost_idle_values"]))
        for p in sens["p_values"]:
            print(f"  {p:>6.1%}               " + "".join(f"{sens['grid'][p][co]:>6d}" for co in sens["cost_idle_values"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
