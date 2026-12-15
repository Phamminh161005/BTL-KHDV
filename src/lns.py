"""Chiến lược `lns` cho bài toán A: tìm kiếm lân cận lớn (Large Neighborhood Search) trên mô hình ILP, giải bằng
CP-SAT (model_spec A.7, mục "Tìm kiếm lân cận lớn").

Mô hình ILP (A.4–A.6) giữ nguyên; LNS chỉ thay đổi cách gọi CP-SAT:

1. Lời giải xuất phát: lịch tham lam DSatur của src/baseline.py (dưới 1 giây, thỏa mọi ràng buộc cứng). Nếu tham
   lam không xếp được thì chạy two_phase trong một phần ngân sách.
2. Lặp tới gần hết giờ: chọn một vùng lân cận (tập môn được mở lại), giữ cố định mọi lượt thi của các môn còn lại,
   dựng mô hình con và giải bằng CP-SAT với lịch hiện tại làm lời giải gợi ý. Nhận lịch mới khi Z không tăng.
3. Phân giám thị cho lịch cuối bằng pha 2 của two_phase (`exam_solver.assign_proctors`).

Mô hình con chính là mô hình pha 1 của two_phase (biến x, u, q; A-H1..A-H6, A-H9, ràng buộc bổ trợ về số giám thị;
A-S1..A-S4, A-S6) sau khi cố định các biến của môn ngoài vùng: phòng đã bị các lượt cố định chiếm bị loại khỏi miền
của u, ca sinh viên đã có lượt cố định bị loại khỏi miền của x, q, và số lượt cố định trong ngày của mỗi sinh viên
đi vào A-S1, A-S2 như hằng số. Vì vậy mỗi lịch nhận được thỏa mọi ràng buộc cứng của bài toán đầy đủ.

Hai kiểu vùng lân cận, chọn ngẫu nhiên:
- Theo ngày: mọi môn có lượt thi trong k ngày liên tiếp.
- Theo xung đột: bắt đầu từ một môn ngẫu nhiên, lần lượt thêm môn có nhiều sinh viên chung nhất với các môn đã chọn.
Kích thước vùng tự điều chỉnh: mô hình con giải tới tối ưu mà không cải thiện thì mở rộng, hết giờ thì thu hẹp.

LNS chỉ cải thiện lời giải, không chứng minh tối ưu: cận dưới trả về là cận tĩnh của src/bounds.py.
"""
from __future__ import annotations

import random
import time
from collections import Counter, defaultdict

from ortools import __version__ as ortools_version
from ortools.sat.python import cp_model

from src.custom_constraints import ModelView, active as active_custom, apply_constraints
from src.instance import Instance, Message, Sitting, Solution, SolveResult

INIT_SHARE = 0.3            # phần ngân sách cho two_phase khi lịch tham lam không xếp được
SUB_TIME_LIMIT = 6.0        # giới hạn thời gian mỗi mô hình con (giây)
PROCTOR_RESERVE = 0.05      # phần ngân sách giữ lại cho bước phân giám thị cuối
MIN_PROCTOR_RESERVE = 3.0   # giây
START_DAYS = 3              # số ngày của vùng lân cận lúc đầu
PHASE1_KEYS = ("A-S1", "A-S2", "A-S3", "A-S4", "A-S6")


def phase1_penalties(instance: Instance, sittings: list[Sitting]) -> dict[str, int]:
    """P1, P2, P3, P4, P6 tính trực tiếp từ các lượt thi (A.6); P5 phụ thuộc giám thị nên không tính ở đây."""
    courses, rooms = instance.courses, instance.rooms
    starts: Counter = Counter()
    p3 = p4 = 0
    for st in sittings:
        day = st.start[0]
        for i in st.students:
            starts[i, day] += 1
        p3 += len(st.rooms) - 1
        capacity = sum(rooms[r].exam_capacity for r in st.rooms)
        p4 += courses[st.course_id].num_periods * (capacity - len(st.students))
    students = {i for i, _ in starts}
    p1 = sum(max(0, n - 1) for n in starts.values())
    p2 = sum(max(0, starts[i, d] + starts[i, d2] - 1) for i in students for d, d2 in instance.day_pairs)
    return {"A-S1": p1, "A-S2": p2, "A-S3": p3, "A-S4": p4, "A-S6": len(sittings) - len(courses)}


def _weighted(penalties: dict[str, int], weights: dict) -> int:
    return sum(weights[k] * penalties[k] for k in PHASE1_KEYS)


def _phase1_z(instance: Instance, sittings: list[Sitting], weights: dict) -> int:
    """Phần Z không gồm A-S5, cộng điểm phạt ràng buộc bổ sung mềm phần ca/phòng (chưa có giám thị)."""
    from src.exam_solver import custom_penalties
    return _weighted(phase1_penalties(instance, sittings), weights) + custom_penalties(instance, Solution(sittings, {}))[1]


def _conflicts(instance: Instance) -> dict[str, Counter]:
    """Số sinh viên chung giữa từng cặp môn."""
    by_student = defaultdict(list)
    for c, course in instance.courses.items():
        for i in course.students:
            by_student[i].append(c)
    shared: dict[str, Counter] = defaultdict(Counter)
    for cs in by_student.values():
        for a in cs:
            for b in cs:
                if a != b:
                    shared[a][b] += 1
    return shared


def _neighborhood(instance: Instance, sittings: list[Sitting], k: int, rng: random.Random,
                  shared: dict[str, Counter]) -> tuple[str, set[str]]:
    """Chọn tập môn được mở lại: theo k ngày liên tiếp, hoặc một cụm môn xung đột có cỡ tương đương."""
    days = instance.days
    k = max(1, min(k, len(days)))
    if rng.random() < 0.5:
        first = rng.randrange(len(days) - k + 1)
        window = set(days[first:first + k])
        free = {st.course_id for st in sittings if st.start[0] in window}
        return f"{k} ngày từ {days[first].isoformat()}", free
    target = max(2, round(len(instance.courses) * k / len(days)))
    seed = rng.choice(sorted(instance.courses))
    free = {seed}
    score: Counter = Counter(shared[seed])
    while len(free) < target:
        candidates = [(n, c) for c, n in score.items() if c not in free]
        if not candidates:
            rest = sorted(set(instance.courses) - free)
            if not rest:
                break
            pick = rng.choice(rest)
        else:
            best = max(candidates)[0]
            pick = rng.choice(sorted(c for n, c in candidates if n == best))
        free.add(pick)
        score.update(shared[pick])
    return f"cụm {len(free)} môn xung đột quanh {seed}", free


def _solve_sub(instance: Instance, config: dict, sittings: list[Sitting], free: set[str],
               seconds: float, seed: int):
    """Mô hình pha 1 với các môn ngoài `free` cố định như trong `sittings`. Trả (trạng thái, lịch mới hoặc None)."""
    courses, rooms, slots = instance.courses, instance.rooms, instance.slots
    weights = config["weights"]
    nu = int(config["proctors_per_room"])
    fixed = [st for st in sittings if st.course_id not in free]

    room_taken: set = set()
    fixed_rooms_at: Counter = Counter()
    occupied: dict[str, set] = defaultdict(set)     # sinh viên -> ca đã có lượt cố định
    fixed_day: Counter = Counter()                  # (sinh viên, ngày) -> số lượt cố định bắt đầu trong ngày
    for st in fixed:
        cover = instance.covered(st.course_id, st.start)
        for r in st.rooms:
            for t in cover:
                room_taken.add((r, t))
                fixed_rooms_at[t] += 1
        for i in st.students:
            occupied[i].update(cover)
            fixed_day[i, st.start[0]] += 1

    free_courses = sorted(free)
    students_by_course = {c: sorted(courses[c].students) for c in free_courses}
    student_courses: dict[str, list[str]] = defaultdict(list)
    for c in free_courses:
        for i in students_by_course[c]:
            student_courses[i].append(c)

    model = cp_model.CpModel()
    x, u, q = {}, {}, {}
    cov = {}
    for c in free_courses:
        course = courses[c]
        for s in instance.start_slots(c):
            cover = tuple(instance.covered(c, s))
            if not course.splittable and any(t in occupied[i] for i in students_by_course[c] for t in cover):
                continue        # A-H2: có sinh viên của môn đã thi một lượt cố định ở ca này
            usable = [r for r in instance.rooms_for(c)
                      if all(t not in rooms[r].busy and (r, t) not in room_taken for t in cover)]
            if not usable:
                continue
            if not course.splittable and sum(rooms[r].exam_capacity for r in usable) < len(students_by_course[c]):
                continue        # A-H3 không thể thỏa ở ca này
            cov[c, s] = cover
            x[c, s] = model.NewBoolVar(f"x_{c}_{s[0]}_{s[1]}")
            for r in usable:
                u[c, r, s] = model.NewBoolVar(f"u_{c}_{r}_{s[0]}_{s[1]}")
            if course.splittable:
                for i in students_by_course[c]:
                    if all(t not in occupied[i] for t in cover):
                        q[i, c, s] = model.NewBoolVar(f"q_{i}_{c}_{s[0]}_{s[1]}")
    starts = {c: [s for (cc, s) in x if cc == c] for c in free_courses}

    # A-H1: từ 1 đến L_c lượt.
    for c in free_courses:
        if not starts[c]:
            return "INFEASIBLE", None
        model.Add(sum(x[c, s] for s in starts[c]) >= 1)
        model.Add(sum(x[c, s] for s in starts[c]) <= courses[c].max_sittings)

    # A-H9: mỗi sinh viên của môn chia lượt thi đúng một lượt; không mở lượt rỗng.
    for c in free_courses:
        if not courses[c].splittable:
            continue
        for i in students_by_course[c]:
            mine = [q[i, c, s] for s in starts[c] if (i, c, s) in q]
            if not mine:
                return "INFEASIBLE", None
            model.Add(sum(mine) == 1)
            for s in starts[c]:
                if (i, c, s) in q:
                    model.Add(q[i, c, s] <= x[c, s])
        for s in starts[c]:
            model.Add(x[c, s] <= sum(q[i, c, s] for i in students_by_course[c] if (i, c, s) in q))

    def participation(i, c, s):
        if courses[c].splittable:
            return q.get((i, c, s), 0)
        return x[c, s]

    def sitting_size(c, s):
        if courses[c].splittable:
            return sum(q[i, c, s] for i in students_by_course[c] if (i, c, s) in q)
        return len(students_by_course[c]) * x[c, s]

    covering = defaultdict(list)      # (môn, ca) -> các ca bắt đầu chiếm ca đó
    for (c, s), cover in cov.items():
        for t in cover:
            covering[c, t].append(s)

    # A-H2 giữa các môn được mở lại (ca đã có lượt cố định đã bị loại khỏi miền).
    seen = set()
    for i, cs in student_courses.items():
        if len(cs) < 2:
            continue
        if all(not courses[c].splittable for c in cs):
            key = tuple(cs)
            if key in seen:
                continue
            seen.add(key)
        for t in slots:
            terms = [participation(i, c, s) for c in cs for s in covering.get((c, t), ())]
            terms = [v for v in terms if not isinstance(v, int)]
            if len(terms) > 1:
                model.Add(sum(terms) <= 1)

    # A-H3, A-H4.
    room_use = defaultdict(list)
    rooms_of = defaultdict(list)      # (môn, ca bắt đầu) -> [(phòng, biến u)]
    for (c, r, s), var in u.items():
        model.Add(var <= x[c, s])
        rooms_of[c, s].append((r, var))
        for t in cov[c, s]:
            room_use[r, t].append(var)
    for (c, s) in x:
        model.Add(sitting_size(c, s) <= sum(rooms[r].exam_capacity * var for r, var in rooms_of[c, s]))
    for variables in room_use.values():
        model.Add(sum(variables) <= 1)

    # Ràng buộc bổ trợ: tổng số phòng dùng ở mỗi ca không vượt số giám thị rảnh chia nu.
    for t in slots:
        terms = [var for r in rooms for var in room_use.get((r, t), ())]
        if terms:
            available = sum(t not in instance.proctors[g].busy for g in instance.proctors)
            model.Add(sum(terms) <= available // nu - fixed_rooms_at[t])

    # A-S1, A-S2: số lượt mỗi sinh viên bắt đầu trong ngày = phần cố định (hằng số) + phần mở lại.
    by_day = defaultdict(list)
    for (c, s) in x:
        by_day[c, s[0]].append(s)
    # Số lượt bắt đầu trong ngày của từng sinh viên ở lịch hiện tại, để gợi ý luôn cả biến phụ a, b: gợi ý đầy đủ
    # thì CP-SAT nhận ngay lịch hiện tại làm lời giải đầu tiên, thay vì phải tự tìm lại.
    current_starts: Counter = Counter()
    for st in sittings:
        for i in st.students:
            current_starts[i, st.start[0]] += 1
    p1_terms, p2_terms, aux_hints = [], [], []
    for i, cs in student_courses.items():
        free_day = {d: [participation(i, c, s) for c in cs for s in by_day.get((c, d), ())] for d in instance.days}
        top = len(cs) + sum(fixed_day[i, d] for d in instance.days)
        for d in instance.days:
            if any(not isinstance(v, int) for v in free_day[d]):
                a = model.NewIntVar(0, top, "")
                model.Add(a >= sum(free_day[d]) + fixed_day[i, d] - 1)
                p1_terms.append(a)
                aux_hints.append((a, max(0, current_starts[i, d] - 1)))
        for d, d2 in instance.day_pairs:
            terms = free_day[d] + free_day[d2]
            if any(not isinstance(v, int) for v in terms):
                b = model.NewIntVar(0, top, "")
                model.Add(b >= sum(terms) + fixed_day[i, d] + fixed_day[i, d2] - 1)
                p2_terms.append(b)
                aux_hints.append((b, max(0, current_starts[i, d] + current_starts[i, d2] - 1)))

    p3 = sum(u.values()) - sum(x.values())
    p4 = (sum(courses[c].num_periods * rooms[r].exam_capacity * var for (c, r, s), var in u.items())
          - sum(courses[c].num_periods * sitting_size(c, s) for (c, s) in x))
    p6 = sum(x.values())

    # Ràng buộc bổ sung phần ca/phòng: lượt của môn cố định đi vào như hằng số 1, nên ràng buộc giữa một môn mở
    # lại và một môn cố định (U04, U05, U06) vẫn được giữ đúng. Phần giám thị xử lý ở bước phân giám thị cuối.
    custom = active_custom(instance)
    applied = None
    if custom:
        starts, covers, used = dict(x), dict(cov), dict(u)
        for st in fixed:
            starts[st.course_id, st.start] = 1
            covers[st.course_id, st.start] = tuple(instance.covered(st.course_id, st.start))
            for r in st.rooms:
                used[st.course_id, r, st.start] = 1
        applied = apply_constraints(model, custom, ModelView("A", list(slots), starts=starts, cover=covers,
                                                             rooms=used))
    model.Minimize(weights["A-S1"] * sum(p1_terms) + weights["A-S2"] * sum(p2_terms)
                   + weights["A-S3"] * p3 + weights["A-S4"] * p4 + weights["A-S6"] * p6
                   + (applied.objective(custom) if applied is not None else 0))

    # Lời giải gợi ý: lịch hiện tại của các môn được mở lại (luôn khả thi trong mô hình con).
    current = [st for st in sittings if st.course_id in free]
    hx = {(st.course_id, st.start) for st in current}
    hu = {(st.course_id, r, st.start) for st in current for r in st.rooms}
    hq = {(i, st.course_id, st.start) for st in current if courses[st.course_id].splittable for i in st.students}
    for keys, variables in ((hx, x), (hu, u), (hq, q)):
        for k, var in variables.items():
            model.AddHint(var, 1 if k in keys else 0)
    for var, value in aux_hints:
        model.AddHint(var, value)

    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = max(0.1, float(seconds))
    solver.parameters.num_search_workers = int(config["num_workers"])
    solver.parameters.random_seed = int(seed)
    status = solver.Solve(model)
    name = {cp_model.OPTIMAL: "OPTIMAL", cp_model.FEASIBLE: "FEASIBLE",
            cp_model.INFEASIBLE: "INFEASIBLE"}.get(status, "UNKNOWN")
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return name, None
    new = list(fixed)
    for (c, s), var in x.items():
        if not solver.Value(var):
            continue
        used = sorted(r for r, v in rooms_of[c, s] if solver.Value(v))
        if courses[c].splittable:
            who = [i for i in students_by_course[c] if (i, c, s) in q and solver.Value(q[i, c, s])]
        else:
            who = students_by_course[c]
        new.append(Sitting(c, s, used, who))
    new.sort(key=lambda st: (st.start, st.course_id))
    return name, new


def solve_lns(instance: Instance, config: dict, *, started_at: float, deadline: float,
              hint: Solution | None = None) -> SolveResult:
    """Giải bài A bằng LNS trong ngân sách [started_at, deadline] (xem docstring của module).

    hint: lời giải xuất phát (khởi động ấm truyền vào lịch tham lam). Không có thì tự chạy src/baseline.py; tham
    lam cũng thất bại thì lấy lời giải two_phase chạy trong một phần ngân sách."""
    from src import baseline, exam_solver
    from src.bounds import objective_lower_bound

    budget = max(0.0, deadline - started_at)
    weights = config["weights"]
    rng = random.Random(int(config["random_seed"]))
    messages: list[Message] = []
    solver_name = f"OR-Tools CP-SAT {ortools_version} (lns)"

    # 1. Lời giải xuất phát: lịch tham lam (nhanh, luôn đủ giám thị); thất bại thì dùng two_phase.
    start = hint
    if start is None:
        start = baseline.solve(instance, config).solution
    if start is not None and not exam_solver.custom_hard_ok(instance, start):
        # Lịch tham lam không biết ràng buộc bổ sung: vi phạm ràng buộc cứng thì xuất phát từ two_phase.
        messages.append(Message("S11", "info", "LNS: lịch tham lam vi phạm ràng buộc bổ sung cứng, xuất phát từ "
                                               "lời giải two_phase"))
        start = None
    if start is None:
        seconds = INIT_SHARE * budget
        now = time.monotonic()
        init = exam_solver._solve_two_phase(instance, dict(config, strategy="two_phase", time_limit_sec=seconds),
                                            started_at=now, deadline=min(deadline, now + seconds))
        remaining = deadline - time.monotonic()
        if init.status == "UNKNOWN" and init.solution is None and remaining > 0:
            # Chưa có lịch để tìm lân cận. Dùng phần còn lại cho mô hình đầy đủ.
            init = exam_solver.solve(instance, dict(config, strategy="single", time_limit_sec=remaining),
                                     _deadline=deadline)
            init.messages.insert(0, Message("S11", "info",
                "LNS chưa có lịch khởi tạo sau hai pha, đã thử mô hình đầy đủ trong thời gian còn lại."))
            init.solve_time_sec = time.monotonic() - started_at
            return init
        if init.solution is None:
            init.messages.insert(0, Message("S11", "warning", "LNS: không có lời giải xuất phát "
                                                              f"(tham lam thất bại, two_phase {init.status})"))
            init.solve_time_sec = time.monotonic() - started_at
            return init
        start = init.solution
    start_penalties = baseline._penalties(instance, start)
    start_custom = exam_solver.custom_penalties(instance, start)
    start_objective = sum(weights[k] * v for k, v in start_penalties.items()) + start_custom[1]
    bound = float(objective_lower_bound(instance, weights))

    def finish(solution: Solution, penalties: dict, objective: int, custom=(None, 0)) -> SolveResult:
        proven = abs(objective - bound) <= 1e-6
        return SolveResult("OPTIMAL" if proven else "FEASIBLE", time.monotonic() - started_at, objective=objective,
                           best_bound=bound, penalties=penalties, solution=solution, messages=messages,
                           solver_name=solver_name, custom_penalties=custom[0])

    current = list(start.sittings)
    current_z = _phase1_z(instance, current, weights)
    first_z = current_z
    shared = _conflicts(instance)
    reserve = max(MIN_PROCTOR_RESERVE, PROCTOR_RESERVE * budget)
    max_days = max(2, len(instance.days) // 2)
    k = min(START_DAYS, max_days)
    rounds = improved = 0

    # 2. Vòng lặp LNS.
    while True:
        left = deadline - reserve - time.monotonic()
        if left < 1.0:
            break
        rounds += 1
        _, free = _neighborhood(instance, current, k, rng, shared)
        status, new = _solve_sub(instance, config, current, free, min(SUB_TIME_LIMIT, left), rng.randrange(1 << 30))
        better = False
        if new is not None:
            z = _phase1_z(instance, new, weights)
            if z <= current_z:
                better = z < current_z
                current, current_z = new, z
        improved += better
        if status == "OPTIMAL" and not better:
            k = min(max_days, k + 1)       # vùng đã tối ưu cục bộ mà không cải thiện: mở rộng
        elif status != "OPTIMAL" and not better:
            k = max(1, k - 1)              # chưa giải xong trong thời gian và không cải thiện: thu hẹp

    summary = (f"LNS: {rounds} vòng, {improved} lần cải thiện; phần Z không gồm A-S5 giảm từ {first_z} "
               f"xuống {current_z}")
    if not improved:
        messages.append(Message("S11", "info", summary + "; giữ lời giải xuất phát"))
        return finish(start, start_penalties, start_objective, start_custom)

    # 3. Phân giám thị cho lịch cuối (pha 2 của two_phase). Không xếp được thì giữ lời giải xuất phát.
    proctor_status, proctoring, _ = exam_solver.assign_proctors(
        instance, config, current, max(1.0, deadline - time.monotonic()))
    if proctor_status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        messages.append(Message("S11", "warning", summary + "; không phân được giám thị cho lịch cải thiện, giữ "
                                                            "lời giải xuất phát"))
        return finish(start, start_penalties, start_objective, start_custom)
    solution = Solution(current, proctoring)
    penalties = baseline._penalties(instance, solution)
    custom = exam_solver.custom_penalties(instance, solution)
    objective = sum(weights[k] * v for k, v in penalties.items()) + custom[1]
    if objective > start_objective:      # chỉ có thể do A-S5 của bước phân giám thị; không trả lịch kém hơn
        messages.append(Message("S11", "info", summary + f"; Z đầy đủ {objective} không tốt hơn lời giải xuất phát "
                                                         f"{start_objective}, giữ lời giải xuất phát"))
        return finish(start, start_penalties, start_objective, start_custom)
    messages.append(Message("S11", "info", summary + f"; Z đầy đủ {start_objective} -> {objective}"))
    return finish(solution, penalties, objective, custom)
