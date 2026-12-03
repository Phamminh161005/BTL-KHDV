"""Cận dưới tĩnh của các điểm phạt bài toán A (model_spec A.6, mục "Cận dưới tĩnh").

Các cận này chỉ phụ thuộc dữ liệu, không phụ thuộc lời giải, và đúng với MỌI lời giải thỏa ràng buộc cứng.
src/exam_solver.py lấy cận dưới báo ra là max(cận CP-SAT, sum omega_k LB_k), để:

- cận dưới của Z không bao giờ âm (trước đây với bộ medium/large cận CP-SAT báo bị âm, gap luôn bằng 1);
- gap = (Z - cận dưới) / Z có ý nghĩa với bộ dữ liệu lớn.

Cận KHÔNG được đưa vào mô hình (P_k >= LB_k dưới dạng biến): thử nghiệm cho thấy cách đó làm CP-SAT tìm lời giải
kém hơn hẳn trên medium (model_spec A.6).

Lập luận cho từng cận (ký hiệu theo model_spec A.2-A.4):

- P3 (phòng thêm): môn chỉ có một lượt (c thuộc C^U) cần ít nhất k_c phòng, với k_c là số phòng ít nhất của
  R_c có tổng sức chứa >= n_c (lấy phòng lớn trước). Vậy P3 >= sum_{c in C^U} (k_c - 1). Môn chia lượt góp >= 0.
- P4 (chỗ trống x ca): môn một lượt dùng một tập con phòng của R_c có tổng sức chứa >= n_c, nên chỗ trống
  >= l_c * (S*_c - n_c), với S*_c là tổng nhỏ nhất >= n_c đạt được bằng tổng sức chứa của một tập con R_c
  (bài toán tổng tập con, quy hoạch động). Môn chia lượt: tổng sức chứa các phòng của mọi lượt >= n_c, một
  phòng có thể dùng ở nhiều lượt, nên dùng tổng nhỏ nhất >= n_c của một đa tập (cho phép lặp).
- P5 (chênh lệch tải giám thị) >= 0.
- P6 (lượt thêm): môn chia lượt cần ít nhất ceil(n_c / sum_{r in R_c} kappa_r) lượt, vì mỗi lượt chứa tối đa
  tổng sức chứa của mọi phòng phù hợp. Môn một lượt có đúng một lượt.

Bỏ qua lịch bận phòng là nới lỏng, nên các cận vẫn hợp lệ khi phòng bận.
"""
from __future__ import annotations

import math

from src.instance import Instance


def _min_subset_sum_at_least(values: list[int], target: int, repeat: bool) -> int | None:
    """Tổng nhỏ nhất >= target tạo được từ values (mỗi phần tử dùng tối đa một lần, hoặc lặp nếu repeat).

    Trả None nếu không đạt được target."""
    values = [v for v in values if v > 0]
    if target <= 0:
        return 0
    if not values:
        return None
    cap = target + max(values)       # tổng nhỏ nhất >= target luôn < target + max(values)
    reachable = bytearray(cap + 1)
    reachable[0] = 1
    if repeat:
        for total in range(1, cap + 1):
            for v in values:
                if v <= total and reachable[total - v]:
                    reachable[total] = 1
                    break
    else:
        for v in values:
            for total in range(cap, v - 1, -1):
                if reachable[total - v]:
                    reachable[total] = 1
    for total in range(target, cap + 1):
        if reachable[total]:
            return total
    return None


def penalty_lower_bounds(instance: Instance) -> dict[str, int]:
    """Cận dưới tĩnh LB_k của P_1..P_6, chưa nhân trọng số. Luôn không âm."""
    p3 = p4 = p6 = 0
    for c, course in instance.courses.items():
        n = len(course.students)
        caps = sorted((instance.rooms[r].exam_capacity for r in instance.rooms_for(c)), reverse=True)
        if n == 0 or not caps:
            continue
        if course.splittable:
            p6 += max(0, math.ceil(n / sum(caps)) - 1)
            best = _min_subset_sum_at_least(caps, n, repeat=True)
        else:
            covered, rooms_needed = 0, 0
            for cap in caps:
                if covered >= n:
                    break
                covered += cap
                rooms_needed += 1
            if covered >= n:
                p3 += rooms_needed - 1
            best = _min_subset_sum_at_least(caps, n, repeat=False)
        if best is not None:
            p4 += course.num_periods * (best - n)
    return {"A-S1": 0, "A-S2": 0, "A-S3": p3, "A-S4": p4, "A-S5": 0, "A-S6": p6}


def objective_lower_bound(instance: Instance, weights: dict) -> int:
    """Cận dưới tĩnh của Z = sum omega_k P_k."""
    lb = penalty_lower_bounds(instance)
    return sum(weights[k] * v for k, v in lb.items())
