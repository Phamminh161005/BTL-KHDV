"""Chẩn đoán xung đột khi có ràng buộc bổ sung cứng (CT1, mã X01–X03), dùng chung cho bài A và bài B.

Cách làm:
1. Kiểm tra khả thi với mọi ràng buộc bổ sung cứng, rồi với không ràng buộc bổ sung nào. Bỏ hết vẫn vô nghiệm thì
   nguyên nhân nằm ở dữ liệu và ràng buộc chung (X02); phần chẩn đoán theo nhóm N01–N03 xử lý tiếp.
2. Gợi ý nhanh: giải với mỗi ràng buộc gắn một biến giả định, CP-SAT trả một tập giả định đủ gây vô nghiệm
   (SufficientAssumptionsForInfeasibility). Tập này chưa chắc nhỏ nhất. Giải có giả định mà không có hàm mục tiêu
   đôi khi rất chậm chứng minh vô nghiệm, nên bước này giải kèm hàm mục tiêu (đã biết là vô nghiệm, không tốn thời
   gian tối ưu); không ra kết quả thì xuất phát từ toàn bộ ràng buộc cứng.
3. Thu nhỏ bằng cách lần lượt bỏ từng phần tử rồi giải lại (không giả định) chỉ với phần còn lại: bỏ đi mà vẫn vô
   nghiệm thì phần tử đó không cần cho xung đột. Mỗi lần giải có giới hạn thời gian; hết thời gian thì báo kết quả
   tạm (X03).
"""
from __future__ import annotations

import time
from typing import Callable

from src.custom_constraints import active, describe
from src.instance import Message


def diagnose_custom(instance, config: dict, solve: Callable, problem: str, seconds: float,
                    budget: float | None = None) -> tuple[list[Message], bool]:
    """Trả (thông báo, True nếu đã xác định được ràng buộc bổ sung gây xung đột).

    solve: hàm giải của bài (exam_solver.solve hoặc room_solver.solve), nhận custom_ids, assume, optimize.
    seconds giới hạn mỗi lần giải, budget giới hạn toàn bước (mặc định min(60, 6 × seconds)).
    """
    hard = [c for c in active(instance) if c.hard]
    if not hard:
        return [], False
    started = time.monotonic()
    budget = min(60, 6 * seconds) if budget is None else budget
    cfg = dict(config, strategy="single", time_limit_sec=seconds, seeds=None, warm_start=None)

    def run(ids, assume=False):
        remaining = budget - (time.monotonic() - started)
        if remaining <= 0:
            return None
        return solve(instance, dict(cfg, time_limit_sec=min(seconds, remaining)),
                     optimize=assume, custom_ids=frozenset(ids), assume=assume)

    every = [c.id for c in hard]
    first = run(every)
    if first is None:
        return [_x03_unknown(budget)], False
    if first.status in ("OPTIMAL", "FEASIBLE"):
        return [], False
    if first.status != "INFEASIBLE":
        return [_x03_unknown(seconds)], False
    base = run([])
    if base is None:
        return [_x03_unknown(budget)], False
    if base.status == "INFEASIBLE":
        return [_x02()], False
    if base.status not in ("OPTIMAL", "FEASIBLE"):
        return [_x03_unknown(seconds)], False
    hinted = run(every, assume=True)
    current = list(hinted.core) if hinted and hinted.status == "INFEASIBLE" and hinted.core else every
    if current != every and getattr(run(current), "status", None) != "INFEASIBLE":
        current = every
    partial = False
    for cid in list(current):
        if time.monotonic() - started > budget:
            partial = True
            break
        trial = [x for x in current if x != cid]
        verdict = getattr(run(trial), "status", None)
        if verdict == "INFEASIBLE":
            current = trial
        elif verdict not in ("OPTIMAL", "FEASIBLE"):
            partial = True
    if not current:
        return [_x02()], False
    by_id = {c.id: c for c in hard}
    parts = [f"{cid} ({by_id[cid].template}: {describe(by_id[cid].raw, problem)})" for cid in current]
    if len(current) == 1:
        text = (f"Không xếp được lịch vì ràng buộc bổ sung {parts[0]} mâu thuẫn với dữ liệu hoặc ràng buộc chung. "
                "Hãy tắt ràng buộc này hoặc chuyển sang mềm.")
    else:
        text = ("Không xếp được lịch vì các ràng buộc bổ sung mâu thuẫn nhau: " + "; ".join(parts)
                + ". Hãy tắt một ràng buộc hoặc chuyển sang mềm.")
    messages = [Message("X01", "warning", text, refs={"constraint_ids": current, "partial": partial})]
    if partial:
        messages.append(Message("X03", "info", "Chẩn đoán ràng buộc bổ sung chưa thu nhỏ xong trong thời gian cho "
                                               "phép: tập trên có thể chưa phải nhỏ nhất (kết quả tạm thời)"))
    return messages, True


def _x03_unknown(seconds: float) -> Message:
    return Message("X03", "info", f"Chưa xác định được nguyên nhân vô nghiệm trong giới hạn {seconds:g} giây. "
                                  "Hãy thử tăng thời gian giải hoặc kiểm tra từng nhóm quy tắc.")


def _x02() -> Message:
    return Message("X02", "warning", "Bỏ hết ràng buộc bổ sung vẫn không xếp được lịch. "
                                     "Cần kiểm tra dữ liệu và ràng buộc chung (xem các thông báo N).")
