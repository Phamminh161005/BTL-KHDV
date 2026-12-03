"""Phương án đối chứng cho bài toán A: xếp lịch thi tham lam theo thứ tự DSatur, không tối ưu.

Mục đích: có một lịch "xếp kiểu thông thường" để so với lịch ILP bằng cùng thước đo (validator, Z, KPI), trả lời
câu hỏi "tối ưu hóa giúp được bao nhiêu so với cách làm thông thường". Lịch này thỏa mọi ràng buộc cứng; ràng buộc
mềm chỉ được xét cục bộ từng bước (xem mục 3).

Thuật toán (mô phỏng người xếp tay cẩn thận: "môn khó xếp trước, đặt vào chỗ ít làm khổ sinh viên nhất"):

1. Đồ thị xung đột: mỗi môn là một đỉnh, hai môn có chung sinh viên thì nối cạnh.
2. Thứ tự DSatur (Brélaz, 1979): lần lượt chọn môn chưa xếp có độ bão hòa lớn nhất, tức nhiều ca nhất đã bị các
   môn kề chiếm; hòa thì chọn môn có bậc lớn hơn (xung đột với nhiều môn hơn), rồi môn đông sinh viên hơn.
3. Đặt môn vào ca bắt đầu hợp lệ làm Z tăng ÍT NHẤT so với các môn đã xếp (thi thêm môn trong ngày, thi ngày
   liền kề, phòng thêm, chỗ trống; cùng trọng số với ILP); hòa thì lấy ca sớm hơn. Ca hợp lệ là ca:
   - không sinh viên nào của môn đã có lịch thi ở các ca môn này chiếm (A-H2);
   - chọn phòng đúng loại, không bận và chưa dùng ở các ca đó, lấy phòng lớn trước cho tới khi đủ chỗ
     (A-H3..A-H6);
   - mỗi phòng có đủ giám thị rảnh ở mọi ca của lượt, chưa coi nơi khác, không coi môn mình dạy nếu bật A-H10;
     ưu tiên người đang coi ít buổi nhất (A-H7, A-H8, A-H10).
4. Môn không chứa hết trong một lượt mà được chia lượt (thi máy): mỗi lần mở một lượt ở ca xếp được nhiều sinh
   viên còn lại nhất (hòa thì ca làm Z tăng ít hơn), cho tới khi hết sinh viên hoặc đủ L_c lượt.

Khác ILP ở chỗ thuật toán chỉ nhìn từng bước: quyết định cho một môn dựa trên các môn đã xếp, không bao giờ quay lại
đổi môn đã xếp, và không xét môn chưa xếp. ILP xét mọi môn cùng lúc.

Không tìm được chỗ cho một môn thì dừng và trả trạng thái UNKNOWN: thuật toán tham lam thất bại không chứng minh
được bài toán vô nghiệm.

Chạy: python -m src.run --data data/medium --solver baseline --out output/medium/baseline.json
"""
from __future__ import annotations

import time
from typing import Optional

from src.instance import Instance, Message, Sitting, Slot, Solution, SolveResult

SOLVER_NAME = "Baseline: tham lam DSatur (không tối ưu toàn cục)"


class _State:
    """Trạng thái đang xếp: ca bận của sinh viên, phòng, giám thị."""

    def __init__(self, instance: Instance, config: dict):
        self.instance = instance
        self.per_room = int(config["proctors_per_room"])
        self.forbid_own = bool(config["forbid_own_course"])
        self.student_busy: dict[str, set[Slot]] = {}
        self.room_used: dict[str, set[Slot]] = {r: set() for r in instance.rooms}
        self.proctor_used: dict[str, set[Slot]] = {g: set() for g in instance.proctors}
        self.load: dict[str, int] = {g: 0 for g in instance.proctors}
        self.sittings: list[Sitting] = []
        self.proctoring: dict[tuple[str, Slot], list[str]] = {}
        self.weights = config["weights"]
        self.starts: dict[tuple[str, object], int] = {}       # (sinh viên, ngày) -> số lượt bắt đầu trong ngày
        self.pairs_of_day: dict[object, list[tuple]] = {}      # ngày -> các cặp ngày liền kề Q chứa ngày đó
        for a, b in instance.day_pairs:
            self.pairs_of_day.setdefault(a, []).append((a, b))
            self.pairs_of_day.setdefault(b, []).append((a, b))

    def added_penalty(self, course_id: str, start: Slot, rooms: list[str], students: list[str]) -> int:
        """Điểm phạt Z tăng thêm nếu mở lượt này, tính trên các lượt đã xếp (A-S1..A-S4; A-S5, A-S6 bỏ qua
        vì hầu như không đổi theo ca). Cùng công thức với src/kpi.compute_penalties."""
        w = self.weights
        day = start[0]
        p1 = p2 = 0
        for i in students:
            if self.starts.get((i, day), 0) >= 1:
                p1 += 1
            for a, b in self.pairs_of_day.get(day, []):
                if self.starts.get((i, a), 0) + self.starts.get((i, b), 0) >= 1:
                    p2 += 1
        course = self.instance.courses[course_id]
        seats = sum(self.instance.rooms[r].exam_capacity for r in rooms)
        p3, p4 = len(rooms) - 1, course.num_periods * (seats - len(students))
        return w["A-S1"] * p1 + w["A-S2"] * p2 + w["A-S3"] * p3 + w["A-S4"] * p4

    def free_rooms(self, course_id: str, cover: list[Slot]) -> list[str]:
        """Phòng đúng loại, không bận, chưa dùng ở mọi ca trong cover; phòng lớn trước."""
        rooms = [r for r in self.instance.rooms_for(course_id)
                 if not (set(cover) & self.instance.rooms[r].busy) and not (set(cover) & self.room_used[r])]
        return sorted(rooms, key=lambda r: (-self.instance.rooms[r].exam_capacity, r))

    def pick_proctors(self, course_id: str, cover: list[Slot], n_rooms: int) -> Optional[list[list[str]]]:
        """Chọn per_room giám thị cho mỗi phòng, rảnh ở mọi ca trong cover; người coi ít buổi được chọn trước."""
        free = [g for g, lec in self.instance.proctors.items()
                if not (set(cover) & lec.busy) and not (set(cover) & self.proctor_used[g])
                and not (self.forbid_own and course_id in lec.teaches)]
        need = self.per_room * n_rooms
        if len(free) < need:
            return None
        free.sort(key=lambda g: (self.load[g], g))
        return [free[k * self.per_room:(k + 1) * self.per_room] for k in range(n_rooms)]

    def commit(self, course_id: str, start: Slot, rooms: list[str], students: list[str],
               proctors: list[list[str]]) -> None:
        cover = self.instance.covered(course_id, start)
        for i in students:
            self.student_busy.setdefault(i, set()).update(cover)
            self.starts[(i, start[0])] = self.starts.get((i, start[0]), 0) + 1
        for room, group in zip(rooms, proctors):
            self.room_used[room].update(cover)
            for t in cover:
                self.proctoring[(room, t)] = list(group)
            for g in group:
                self.proctor_used[g].update(cover)
                self.load[g] += len(cover)
        self.sittings.append(Sitting(course_id, start, list(rooms), sorted(students)))


def _rooms_covering(state: _State, course_id: str, cover: list[Slot], n_students: int) -> Optional[list[str]]:
    """Phòng lớn trước cho tới khi đủ n_students chỗ; None nếu các phòng trống không đủ."""
    chosen, seats = [], 0
    for r in state.free_rooms(course_id, cover):
        if seats >= n_students:
            break
        chosen.append(r)
        seats += state.instance.rooms[r].exam_capacity
    return chosen if seats >= n_students else None


def _place_single(state: _State, course_id: str) -> bool:
    """Đặt cả môn vào một lượt, ở ca hợp lệ làm Z tăng ít nhất; hòa thì ca sớm hơn."""
    inst = state.instance
    students = sorted(inst.courses[course_id].students)
    best = None
    for start in inst.start_slots(course_id):
        cover = inst.covered(course_id, start)
        if any(set(cover) & state.student_busy.get(i, set()) for i in students):
            continue
        rooms = _rooms_covering(state, course_id, cover, len(students))
        if rooms is None:
            continue
        proctors = state.pick_proctors(course_id, cover, len(rooms))
        if proctors is None:
            continue
        cost = state.added_penalty(course_id, start, rooms, students)
        if best is None or cost < best[0]:
            best = (cost, start, rooms, proctors)
            if cost == 0:
                break                       # không thể tốt hơn; lấy ca sớm nhất đạt 0
    if best is None:
        return False
    _, start, rooms, proctors = best
    state.commit(course_id, start, rooms, students, proctors)
    return True


def _sitting_at(state: _State, course_id: str, start: Slot, remaining: list[str]):
    """Lượt lớn nhất mở được ở ca start cho các sinh viên còn lại: (phòng, sinh viên, giám thị) hoặc None."""
    inst = state.instance
    cover = inst.covered(course_id, start)
    free_students = [i for i in remaining if not (set(cover) & state.student_busy.get(i, set()))]
    if not free_students:
        return None
    rooms = state.free_rooms(course_id, cover)
    while rooms and state.pick_proctors(course_id, cover, len(rooms)) is None:   # bớt phòng nhỏ nếu thiếu giám thị
        rooms = rooms[:-1]
    if not rooms:
        return None
    group = free_students[:sum(inst.rooms[r].exam_capacity for r in rooms)]
    rooms = _rooms_covering(state, course_id, cover, len(group))       # chỉ giữ số phòng vừa đủ
    return rooms, group, state.pick_proctors(course_id, cover, len(rooms))


def _place_split(state: _State, course_id: str) -> bool:
    """Chia môn thành nhiều lượt (tối đa L_c): mỗi lần mở lượt ở ca xếp được nhiều sinh viên còn lại nhất,
    hòa thì lấy ca sớm hơn. Không xếp hết thì hoàn tác mọi lượt của môn này."""
    inst = state.instance
    course = inst.courses[course_id]
    remaining = sorted(course.students)
    saved = ({i: set(v) for i, v in state.student_busy.items()},
             {r: set(v) for r, v in state.room_used.items()},
             {g: set(v) for g, v in state.proctor_used.items()}, dict(state.load),
             list(state.sittings), dict(state.proctoring))
    for _ in range(course.max_sittings):
        if not remaining:
            break
        best = None
        for start in inst.start_slots(course_id):
            option = _sitting_at(state, course_id, start, remaining)
            if option is None:
                continue
            key = (-len(option[1]), state.added_penalty(course_id, start, option[0], option[1]))
            if best is None or key < best[0]:
                best = (key, start, option)
        if best is None:
            break
        _, start, (rooms, group, proctors) = best
        state.commit(course_id, start, rooms, group, proctors)
        taken = set(group)
        remaining = [i for i in remaining if i not in taken]
    if remaining:
        (state.student_busy, state.room_used, state.proctor_used, state.load,
         state.sittings, state.proctoring) = saved
        return False
    return True


def dsatur_order(instance: Instance) -> list[str]:
    """Thứ tự xếp môn theo DSatur trên đồ thị xung đột, dùng cho test và báo cáo.

    Ở đây độ bão hòa được tính tĩnh theo số môn kề đã xếp (không biết ca thật), nên chỉ dùng để minh họa; hàm
    solve dùng độ bão hòa động theo số ca bị chiếm."""
    neighbours = _conflicts(instance)
    order, placed = [], set()
    while len(order) < len(instance.courses):
        c = max((c for c in instance.courses if c not in placed),
                key=lambda c: (len(neighbours[c] & placed), len(neighbours[c]),
                               len(instance.courses[c].students), _neg(c)))
        order.append(c)
        placed.add(c)
    return order


def _neg(course_id: str) -> tuple:
    """Khóa phá hòa cuối cùng: mã môn nhỏ hơn được chọn trước (max() cần khóa đảo chiều)."""
    return tuple(-ord(ch) for ch in course_id)


def _conflicts(instance: Instance) -> dict[str, set[str]]:
    by_student: dict[str, list[str]] = {}
    for c, course in instance.courses.items():
        for i in course.students:
            by_student.setdefault(i, []).append(c)
    neighbours = {c: set() for c in instance.courses}
    for courses in by_student.values():
        for a in courses:
            neighbours[a].update(b for b in courses if b != a)
    return neighbours


def solve(instance: Instance, config: dict) -> SolveResult:
    """Xếp lịch tham lam. Trả SolveResult cùng dạng với các solver ILP để dùng chung hậu xử lý và validator."""
    started = time.monotonic()
    state = _State(instance, config)
    neighbours = _conflicts(instance)
    course_slots: dict[str, set[Slot]] = {}
    pending = set(instance.courses)
    messages = [Message("S08", "info", "Phương án đối chứng: xếp tham lam theo thứ tự DSatur, mỗi môn vào ca hợp lệ "
                                       "làm Z tăng ít nhất; không quay lại sửa môn đã xếp")]
    while pending:
        def priority(c):
            saturation = len(set().union(*(course_slots.get(n, set()) for n in neighbours[c])))
            return (saturation, len(neighbours[c]), len(instance.courses[c].students), _neg(c))
        c = max(pending, key=priority)
        ok = _place_single(state, c)
        if not ok and instance.courses[c].splittable:
            ok = _place_split(state, c)
        if not ok:
            messages.append(Message("S09", "warning", f"Phương án đối chứng không tìm được chỗ cho môn {c}; "
                                                      "điều này không chứng minh bài toán vô nghiệm"))
            return SolveResult("UNKNOWN", time.monotonic() - started, messages=messages, solver_name=SOLVER_NAME)
        course_slots[c] = {t for st in state.sittings if st.course_id == c for t in instance.covered(c, st.start)}
        pending.remove(c)

    solution = Solution(state.sittings, state.proctoring)
    penalties = _penalties(instance, solution)
    objective = sum(config["weights"][k] * v for k, v in penalties.items())
    return SolveResult("FEASIBLE", time.monotonic() - started, objective=objective, best_bound=None,
                       penalties=penalties, solution=solution, messages=messages, solver_name=SOLVER_NAME)


def _penalties(instance: Instance, solution: Solution) -> dict[str, int]:
    """P_1..P_6 tính lại từ lịch bằng đúng hàm của validator/KPI (src/kpi.py)."""
    from src.kpi import compute_penalties
    from src.schedule import build_sittings
    tmp = SolveResult("FEASIBLE", 0.0, solution=solution)
    return compute_penalties(instance, {"sittings": build_sittings(instance, tmp, [])})
