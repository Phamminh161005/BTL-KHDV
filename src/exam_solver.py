"""Giải bài toán A (lịch thi) bằng OR-Tools CP-SAT, single hoặc two_phase.

Triển khai các biến, ràng buộc và hàm mục tiêu tại docs/model_spec.md A.4–A.6.
Chỉ trích xuất lịch thô , chia sinh viên vào từng phòng và đánh giá KPI thuộc
src.schedule, src.validator, src.kpi.
"""

from __future__ import annotations

from collections import defaultdict
import time
from importlib.metadata import PackageNotFoundError, version

from ortools.sat.python import cp_model

from src.bounds import objective_lower_bound
from src.custom_constraints import (ModelView, active as active_custom, apply_constraints, evaluate_solution_a,
                                    hard_violated, soft_cost, soft_counts)
from src.instance import Instance, Message, Sitting, Solution, SolveResult


# Các nhóm ràng buộc có thể tạm bỏ khi chẩn đoán vô nghiệm (model_spec A.8, src/diagnose.py)
RELAX_GROUPS = ("proctors", "A-H2", "A-H6")
CHANGE_KEYS = ("A-R1", "A-R2", "A-R3", "A-R4")
STRATEGIES = ("single", "two_phase", "auto", "lns")
# strategy "auto": từ số môn này trở lên dùng two_phase. Thực nghiệm (experiments/README.md): toy, toy_gen
# (5 môn) single chứng minh được tối ưu, còn two_phase chỉ cho cận dưới của pha 1; medium (30 môn), large
# (60 môn) two_phase cho Z thấp hơn single 11-13% với cùng seed.
AUTO_TWO_PHASE_MIN_COURSES = 15


def resolve_strategy(instance: Instance, config: dict) -> str:
    """Chiến lược thực sự dùng: giữ nguyên single/two_phase; auto chọn theo kích thước dữ liệu."""
    if config["strategy"] != "auto":
        return config["strategy"]
    return "two_phase" if len(instance.courses) >= AUTO_TWO_PHASE_MIN_COURSES else "single"


def solve(instance: Instance, config: dict, *, base: Solution | None = None,
          change_weights: dict | None = None, relax=frozenset(), optimize: bool = True,
          frozen=frozenset(), hint: Solution | None = None,
          custom_ids: frozenset | None = None, assume: bool = False,
          _deadline: float | None = None) -> SolveResult:
    """Giải bài toán A.

    Ba tham số tùy chọn chỉ dùng cho xếp lại và chẩn đoán; không truyền thì solver chạy như cũ:
    - base, change_weights: lịch cũ và trọng số phạt thay đổi khi xếp lại (model_spec A.14). Lịch cũ được
      dùng làm lời giải gợi ý (AddHint) và mục tiêu cộng thêm điểm phạt thay đổi A-R1..A-R4.
    - relax: tập con của RELAX_GROUPS, các nhóm ràng buộc cứng tạm bỏ (model_spec A.8).
    - optimize=False: chỉ tìm một lời giải hợp lệ bất kỳ, không tối ưu (dùng khi chẩn đoán).
    - frozen: tập mã môn giữ nguyên như lịch cũ khi xếp lại (cần base): ca, phòng, sinh viên và giám thị của
      các lượt thuộc những môn này bị cố định (model_spec A.14, xếp lại cục bộ).
    - hint: lời giải gợi ý thay cho lịch cũ khi xếp lại (mặc định gợi ý bằng chính lịch cũ base).
    - custom_ids, assume: chỉ dùng khi chẩn đoán xung đột ràng buộc bổ sung (src/custom_diagnose.py).
      custom_ids giới hạn các ràng buộc bổ sung cứng được giữ (frozenset() là bỏ hết); assume=True gắn mỗi
      ràng buộc bổ sung cứng với một biến giả định và trả result.core khi vô nghiệm.
    Khi có một trong các tham số này, solver luôn giải một lần (single), kể cả với strategy two_phase.
    Ràng buộc bổ sung đang bật của instance (instance.custom) luôn được thêm vào mô hình.
    _deadline là deadline nội bộ dùng chung khi two_phase fallback sang single; không phải API người dùng.
    """
    started_at = time.monotonic()
    budget = max(0.0, float(config["time_limit_sec"]))
    deadline = started_at + budget if _deadline is None else _deadline
    relax = frozenset(relax)
    frozen = frozenset(frozen)
    if frozen and base is None:
        raise ValueError("frozen chỉ dùng khi xếp lại (cần lịch cũ base)")
    unknown = relax - set(RELAX_GROUPS)
    if unknown:
        raise ValueError(f"Nhóm ràng buộc không hỗ trợ: {sorted(unknown)}")
    if config["strategy"] not in STRATEGIES:
        raise ValueError(f"Chiến lược không hỗ trợ: {config['strategy']}")
    plain = base is None and not relax and optimize and _deadline is None and custom_ids is None and not assume
    # Chạy nhiều seed (A.7, "Chạy nhiều seed"): chia đều ngân sách thời gian, giữ lời giải tốt nhất.
    seeds = config.get("seeds")
    if plain and seeds and len(seeds) > 1:
        return _solve_multi_seed(instance, config, started_at=started_at, deadline=deadline)
    # Khởi động ấm (A.7): lấy lịch tham lam của src/baseline.py làm lời giải gợi ý, và không bao giờ trả lịch
    # kém hơn nó.
    if plain and config.get("warm_start") == "baseline" and hint is None and budget > 0:
        return _solve_warm_started(instance, config, deadline=deadline, started_at=started_at)
    if config["strategy"] == "auto":
        chosen = resolve_strategy(instance, config)
        result = solve(instance, dict(config, strategy=chosen), base=base, change_weights=change_weights,
                       relax=relax, optimize=optimize, frozen=frozen, hint=hint, custom_ids=custom_ids,
                       assume=assume, _deadline=deadline)
        result.messages.insert(0, Message(
            "S06", "info", f"Chiến lược auto: chọn {chosen} ({len(instance.courses)} môn, "
                           f"ngưỡng hai pha từ {AUTO_TWO_PHASE_MIN_COURSES} môn)"))
        return result
    # Chẩn đoán ràng buộc bổ sung (custom_ids, assume) cần một mô hình duy nhất: luôn giải single.
    staged = base is None and not relax and optimize and custom_ids is None and not assume
    if config["strategy"] == "two_phase" and staged:
        return _solve_two_phase(instance, config, started_at=started_at, deadline=deadline, hint=hint)
    if config["strategy"] == "lns" and staged:
        # Tìm kiếm lân cận lớn trên cùng mô hình ILP (src/lns.py, model_spec A.7)
        from src.lns import solve_lns
        return solve_lns(instance, config, started_at=started_at, deadline=deadline, hint=hint)
    relax_proctors = "proctors" in relax
    if base is not None and change_weights is None:
        change_weights = config["reschedule"]["weights"]

    model = cp_model.CpModel()
    courses = instance.courses
    rooms = instance.rooms
    proctors = instance.proctors
    slots = instance.slots
    days = instance.days
    nu = config["proctors_per_room"]
    students_by_course = {c: sorted(course.students) for c, course in courses.items()}
    student_courses: dict[str, list[str]] = defaultdict(list)
    for c, ids in students_by_course.items():
        for i in ids:
            student_courses[i].append(c)
    for cs in student_courses.values():
        cs.sort()

    start = {c: instance.start_slots(c) for c in courses}
    suitable = {c: instance.rooms_for(c) for c in courses}
    cov = {(c, s): tuple(instance.covered(c, s)) for c in courses for s in start[c]}

    # A.4: x_(c,s), u_(c,r,s), q_(i,c,s), w_(g,r,t).
    # A-H5: miền r thuộc R_c tự bảo đảm đúng loại phòng.
    x = {
        (c, s): model.NewBoolVar(f"x_{c}_{s[0]}_{s[1]}")
        for c in courses
        for s in start[c]
    }
    u = {}
    # A-H6: không tạo u cho lượt có ca giao với lịch bận của phòng (trừ khi đang chẩn đoán, bỏ A-H6).
    for c in courses:
        for r in suitable[c]:
            busy = set() if "A-H6" in relax else rooms[r].busy
            for s in start[c]:
                if all(t not in busy for t in cov[c, s]):
                    u[c, r, s] = model.NewBoolVar(f"u_{c}_{r}_{s[0]}_{s[1]}")
    q = {
        (i, c, s): model.NewBoolVar(f"q_{i}_{c}_{s[0]}_{s[1]}")
        for c, course in courses.items()
        if course.splittable
        for i in students_by_course[c]
        for s in start[c]
    }
    # A-H8: ca giảng viên bận không có biến w. Khi bỏ phần giám thị (chẩn đoán) thì không có biến w nào.
    w = {
        (g, r, t): model.NewBoolVar(f"w_{g}_{r}_{t[0]}_{t[1]}")
        for g in proctors
        for r in rooms
        for t in slots
        if t not in proctors[g].busy and not relax_proctors
    }

    starts_covering: dict[tuple[str, tuple], list] = defaultdict(list)
    for c in courses:
        for s in start[c]:
            for t in cov[c, s]:
                starts_covering[c, t].append(s)

    room_use: dict[tuple[str, tuple], list] = defaultdict(list)
    for (c, r, s), var in u.items():
        for t in cov[c, s]:
            room_use[r, t].append(var)

    # A-H1: mỗi môn mở từ một đến L_c lượt.
    for c, course in courses.items():
        model.Add(sum(x[c, s] for s in start[c]) >= 1)
        model.Add(sum(x[c, s] for s in start[c]) <= course.max_sittings)

    # A-H9: sinh viên thuộc môn chia lượt thi đúng một lần; không mở lượt rỗng.
    for c, course in courses.items():
        if not course.splittable:
            continue
        for i in students_by_course[c]:
            model.Add(sum(q[i, c, s] for s in start[c]) == 1)
            for s in start[c]:
                model.Add(q[i, c, s] <= x[c, s])
        for s in start[c]:
            model.Add(x[c, s] <= sum(q[i, c, s] for i in students_by_course[c]))

    def participation(i: str, c: str, s):
        return q[i, c, s] if courses[c].splittable else x[c, s]

    def sitting_size(c: str, s):
        if courses[c].splittable:
            return sum(q[i, c, s] for i in students_by_course[c])
        return len(students_by_course[c]) * x[c, s]

    # A-H2: một sinh viên không thi hai môn trùng ca; gộp nhóm ràng buộc giống nhau.
    # Gộp theo danh sách môn chỉ khi tất cả đều không chia lượt (A.11).
    seen_unsplit: set[tuple[str, ...]] = set()
    for i, cs in student_courses.items():
        if "A-H2" in relax:
            break
        if all(not courses[c].splittable for c in cs):
            key = tuple(cs)
            if key in seen_unsplit:
                continue
            seen_unsplit.add(key)
        for t in slots:
            terms = [
                participation(i, c, s)
                for c in cs
                for s in starts_covering.get((c, t), ())
            ]
            if len(terms) > 1:
                model.Add(sum(terms) <= 1)

    # A-H3: phòng giữ cho lượt phải đủ sức chứa; u <= x.
    for c in courses:
        for s in start[c]:
            assigned = [(r, u[c, r, s]) for r in suitable[c] if (c, r, s) in u]
            model.Add(
                sitting_size(c, s)
                <= sum(rooms[r].exam_capacity * v for r, v in assigned)
            )
            for _, v in assigned:
                model.Add(v <= x[c, s])

    # A-H4: mỗi phòng trong mỗi ca chỉ dùng tối đa một lượt.
    for r in rooms:
        for t in slots:
            model.Add(sum(room_use[r, t]) <= 1)

    # Phần giám thị (A-H7, A-H8, A-H10, ràng buộc bổ trợ) bị bỏ hết khi chẩn đoán với relax "proctors".
    proctor_rooms = () if relax_proctors else rooms
    proctor_ids = () if relax_proctors else proctors

    # A-H7: phòng có lượt thi phải có đúng nu giám thị ở mọi ca.
    for r in proctor_rooms:
        for t in slots:
            model.Add(
                sum(w[g, r, t] for g in proctors if (g, r, t) in w)
                == nu * sum(room_use[r, t])
            )

    # A-H7: lượt hai ca phải giữ nguyên giám thị ở cả hai ca.
    # Khi có lượt hai ca bắt đầu tại s: |w_(g,r,s) - w_(g,r,s+)| = 0.
    for r in proctor_rooms:
        for s in slots:
            if s[1] not in (1, 3):
                continue
            nxt = (s[0], s[1] + 1)
            if nxt not in slots:
                continue
            long_starts = [
                u[c, r, s]
                for c in courses
                if courses[c].num_periods == 2 and (c, r, s) in u
            ]
            if not long_starts:
                continue
            active_long = sum(long_starts)
            for g in proctors:
                before = w.get((g, r, s), 0)
                after = w.get((g, r, nxt), 0)
                model.Add(before - after <= 1 - active_long)
                model.Add(after - before <= 1 - active_long)

    # A-H8: giám thị không coi nhiều phòng trong cùng ca; ca bận đã bỏ biến.
    for g in proctor_ids:
        for t in slots:
            model.Add(sum(w[g, r, t] for r in rooms if (g, r, t) in w) <= 1)

    # A-H10 (tùy chọn): giảng viên không được coi môn mình đang dạy.
    if config["forbid_own_course"] and not relax_proctors:
        for g, lecturer in proctors.items():
            taught = lecturer.teaches & courses.keys()
            if not taught:
                continue
            for r in rooms:
                for t in slots:
                    own_room = [
                        v
                        for c in taught
                        for s in starts_covering.get((c, t), ())
                        if (v := u.get((c, r, s))) is not None
                    ]
                    if own_room:
                        model.Add(w.get((g, r, t), 0) + sum(own_room) <= 1)

    # A.5 bổ trợ: số phòng dùng <= số giám thị rảnh / nu tại từng ca.
    for t in slots if not relax_proctors else ():
        available = sum(t not in proctors[g].busy for g in proctors)
        model.Add(sum(v for r in rooms for v in room_use[r, t]) <= available // nu)

    # A-S1, A-S2: số lượt bắt đầu theo sinh viên/ngày E_(i,d).
    starts_by_day = {
        d: {c: [s for s in start[c] if s[0] == d] for c in courses} for d in days
    }
    exams_per_day = {
        (i, d): sum(participation(i, c, s) for c in cs for s in starts_by_day[d][c])
        for i, cs in student_courses.items()
        for d in days
    }
    # A-S1, A-S2, A-S5 viết bằng bất đẳng thức một chiều đúng như model_spec A.6, không dùng
    # AddMaxEquality/AddMinEquality: vì mục tiêu là cực tiểu, tại nghiệm tối ưu các biến phụ tự nhận đúng giá
    # trị max/min; dạng "bằng chính xác" làm mô hình khó chứng minh tối ưu hơn nhiều (toy: không chứng minh
    # được trong 300 giây, so với khoảng 20 giây ở dạng bất đẳng thức).
    p1_terms = []
    # A-S1: a_(i,d) >= E_(i,d) - 1, a >= 0.
    for i, cs in student_courses.items():
        for d in days:
            a = model.NewIntVar(0, max(len(cs) - 1, 0), f"a_{i}_{d}")
            model.Add(a >= exams_per_day[i, d] - 1)
            p1_terms.append(a)
    p1 = sum(p1_terms)

    # A-S2: b_(i,d) >= E_(i,d) + E_(i,d') - 1, b >= 0.
    p2_terms = []
    for i, cs in student_courses.items():
        for d, d2 in instance.day_pairs:
            b = model.NewIntVar(0, max(len(cs) - 1, 0), f"b_{i}_{d}_{d2}")
            model.Add(b >= exams_per_day[i, d] + exams_per_day[i, d2] - 1)
            p2_terms.append(b)
    p2 = sum(p2_terms)

    # A-S3: số phòng thêm so với phòng đầu tiên của mỗi lượt.
    p3 = sum(u.values()) - sum(x.values())

    # A-S4: tổng chỗ trống * số ca bị chiếm.
    p4 = sum(
        courses[c].num_periods * rooms[r].exam_capacity * var
        for (c, r, s), var in u.items()
    ) - sum(
        courses[c].num_periods * sitting_size(c, s) for c in courses for s in start[c]
    )

    # A-S5: chênh lệch giữa tải coi thi lớn nhất và nhỏ nhất.
    loads = []
    for g in proctors:
        load = model.NewIntVar(0, len(slots), f"load_{g}")
        model.Add(load == sum(var for (gg, r, t), var in w.items() if gg == g))
        loads.append(load)
    max_load = model.NewIntVar(0, len(slots), "max_proctor_load")
    min_load = model.NewIntVar(0, len(slots), "min_proctor_load")
    # A-S5: Lambda_max >= lambda_g, Lambda_min <= lambda_g với mọi giám thị g.
    for load in loads:
        model.Add(max_load >= load)
        model.Add(min_load <= load)
    p5 = max_load - min_load

    # A-S6: số lượt thi vượt mức một lượt cho mỗi môn.
    p6 = sum(x.values()) - len(courses)

    penalties_expr = {
        "A-S1": p1,
        "A-S2": p2,
        "A-S3": p3,
        "A-S4": p4,
        "A-S5": p5,
        "A-S6": p6,
    }
    # A.14: xếp lại khi có sự cố. Phạt mỗi thay đổi so với lịch cũ và dùng lịch cũ làm lời giải gợi ý.
    change_expr = _change_terms(base, instance, x, u, q, w) if base is not None else {}
    if base is not None or hint is not None:
        _add_hints(model, hint or base, instance, x, u, q, w)
    if frozen:
        _freeze(model, base, instance, frozen, cov, x, u, q, w)

    # Ràng buộc bổ sung (src/custom_constraints.py): cả phần ca/phòng (x, u) và phần giám thị (w).
    custom = active_custom(instance)
    applied = None
    if custom:
        duties: dict = defaultdict(list)
        for (g, r, t), var in w.items():
            duties[g, t].append(var)
        view = ModelView("A", list(slots), starts=x, cover=cov, rooms=u,
                         duties={k: sum(v) for k, v in duties.items()})
        applied = apply_constraints(model, custom, view, soft=optimize, assume=assume, include=custom_ids)
        if applied.literals:
            model.AddAssumptions(list(applied.literals.values()))

    # A.6: cực tiểu tổng điểm phạt có trọng số, cấu hình có thể tắt trọng số.
    # A.14: khi xếp lại, cộng thêm điểm phạt thay đổi. optimize=False (chẩn đoán): chỉ tìm lời giải hợp lệ.
    if optimize:
        model.Minimize(
            sum(config["weights"][name] * expr for name, expr in penalties_expr.items())
            + sum(change_weights[name] * expr for name, expr in change_expr.items())
            + (applied.objective(custom) if applied is not None else 0)
        )

    # Giới hạn thời gian tính từ lúc bắt đầu dựng mô hình, không chỉ thời gian CP-SAT chạy.
    # Đặc biệt khi two_phase fallback, deadline vẫn là deadline của lần giải ban đầu.
    time_left = deadline - time.monotonic()
    if time_left <= 0:
        return SolveResult(
            status="UNKNOWN",
            solve_time_sec=time.monotonic() - started_at,
            solver_name="OR-Tools CP-SAT",
        )

    solver = cp_model.CpSolver()
    solver.parameters.log_search_progress = False
    solver.parameters.max_time_in_seconds = time_left
    solver.parameters.num_search_workers = int(config["num_workers"])
    solver.parameters.random_seed = int(config["random_seed"])
    result_status = solver.Solve(model)
    try:
        solver_name = f"OR-Tools CP-SAT {version('ortools')}"
    except PackageNotFoundError:
        solver_name = "OR-Tools CP-SAT"
    statuses = {
        cp_model.OPTIMAL: "OPTIMAL",
        cp_model.FEASIBLE: "FEASIBLE",
        cp_model.INFEASIBLE: "INFEASIBLE",
        cp_model.UNKNOWN: "UNKNOWN",
    }
    status = statuses.get(result_status, "UNKNOWN")
    # optimize=False chỉ là phép kiểm tra khả thi; CP-SAT có thể trả OPTIMAL vì không có mục tiêu.
    # Không được diễn giải OPTIMAL đó là tối ưu sáu điểm phạt của lịch thi.
    if not optimize and status == "OPTIMAL":
        status = "FEASIBLE"
    kwargs = dict(status=status, solver_name=solver_name)
    if result_status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        core = None
        if result_status == cp_model.INFEASIBLE and applied is not None and applied.literals:
            index = {lit.Index(): cid for cid, lit in applied.literals.items()}
            core = [index[i] for i in solver.SufficientAssumptionsForInfeasibility() if i in index]
        return SolveResult(**kwargs, solve_time_sec=time.monotonic() - started_at, core=core)

    sittings = []
    for c in sorted(courses):
        for s in start[c]:
            if solver.Value(x[c, s]) == 0:
                continue
            used_rooms = [
                r for r in suitable[c] if (c, r, s) in u and solver.Value(u[c, r, s])
            ]
            assigned = (
                [i for i in students_by_course[c] if solver.Value(q[i, c, s])]
                if courses[c].splittable
                else students_by_course[c]
            )
            sittings.append(Sitting(c, s, used_rooms, assigned))
    sittings.sort(key=lambda item: (item.start, item.course_id))
    proctoring: dict = {}
    for (g, r, t), var in w.items():
        if solver.Value(var):
            proctoring.setdefault((r, t), []).append(g)
    for gs in proctoring.values():
        gs.sort()

    # Điểm phạt tính lại chính xác từ lời giải. Với lời giải FEASIBLE (hết giờ), các biến phụ a, b, max_load,
    # min_load chỉ bị chặn một phía nên có thể chưa về đúng max/min; đọc thẳng giá trị của chúng sẽ báo điểm
    # phạt cao hơn thực tế. P_3, P_4, P_6 không có biến phụ nên đọc thẳng là chính xác.
    exact_p1 = sum(
        max(0, solver.Value(exams_per_day[i, d]) - 1)
        for i in student_courses
        for d in days
    )
    exact_p2 = sum(
        max(
            0,
            solver.Value(exams_per_day[i, d]) + solver.Value(exams_per_day[i, d2]) - 1,
        )
        for i in student_courses
        for d, d2 in instance.day_pairs
    )
    load_values = [solver.Value(load) for load in loads]
    exact_p5 = max(load_values) - min(load_values) if load_values else 0
    penalties = {
        "A-S1": exact_p1,
        "A-S2": exact_p2,
        "A-S3": int(solver.Value(p3)),
        "A-S4": int(solver.Value(p4)),
        "A-S5": exact_p5,
        "A-S6": int(solver.Value(p6)),
    }
    # Khi xếp lại, cận dưới của solver gồm cả điểm phạt thay đổi nên không so được với objective (chỉ gồm Z).
    best_bound = solver.BestObjectiveBound() if optimize and base is None else None
    if best_bound is not None and not relax:
        # Cận dưới tĩnh (src/bounds.py) đúng với mọi lời giải hợp lệ; lấy cận lớn hơn. Không đưa cận này vào mô
        # hình: thử khai báo P_k thành biến có cận dưới làm CP-SAT tìm lời giải kém hơn hẳn trên medium.
        best_bound = max(float(best_bound), float(objective_lower_bound(instance, config["weights"])))
    solution = Solution(sittings, proctoring)
    # Điểm phạt ràng buộc bổ sung mềm cũng tính lại từ lời giải (bộ kiểm tra độc lập), không đọc biến phụ.
    custom_counts, custom_cost = custom_penalties(instance, solution)
    objective_value = sum(config["weights"][name] * value for name, value in penalties.items()) + custom_cost
    if best_bound is not None and status == "FEASIBLE" and abs(objective_value - best_bound) <= 1e-6:
        kwargs["status"] = "OPTIMAL"     # Z bằng cận dưới hợp lệ: đã chứng minh tối ưu
    return SolveResult(
        **kwargs,
        solve_time_sec=time.monotonic() - started_at,
        objective=objective_value,
        best_bound=best_bound,
        penalties=penalties,
        solution=solution,
        change_penalties=({name: _value(solver, expr) for name, expr in change_expr.items()}
                          if base is not None else None),
        custom_penalties=custom_counts,
    )


def custom_penalties(instance: Instance, solution: Solution) -> tuple[dict | None, int]:
    """(số lần vi phạm của từng ràng buộc bổ sung mềm, tổng weight × số lần). Không có ràng buộc: (None, 0)."""
    custom = active_custom(instance)
    if not custom:
        return None, 0
    checks = evaluate_solution_a(instance, solution)
    return soft_counts(custom, checks), soft_cost(custom, checks)


def custom_hard_ok(instance: Instance, solution: Solution | None) -> bool:
    """Lời giải thỏa mọi ràng buộc bổ sung cứng (dùng khi nhận lời giải ngoài mô hình: tham lam, khởi động ấm)."""
    custom = active_custom(instance)
    if solution is None or not any(c.hard for c in custom):
        return True
    return not hard_violated(custom, evaluate_solution_a(instance, solution))


def _solve_warm_started(instance: Instance, config: dict, *, deadline: float, started_at: float) -> SolveResult:
    """Giải ILP với lịch tham lam (src/baseline.py) làm lời giải gợi ý.

    Nếu sau khi hết giờ ILP không có lịch hoặc có lịch kém hơn lịch tham lam (có thể xảy ra vì CP-SAT không bắt
    buộc phải dùng gợi ý), trả về lịch tham lam, kèm cận dưới của lần chạy ILP. Nhờ vậy kết quả không bao giờ kém
    phương án đối chứng."""
    from src import baseline
    warm = baseline.solve(instance, config)
    inner = dict(config, warm_start=None)
    if warm.solution is None:
        result = solve(instance, inner, _deadline=deadline)
        result.messages.insert(0, Message("S10", "info", "Khởi động ấm: phương án tham lam không xếp được, giải "
                                                         "ILP không có gợi ý"))
        return result
    result = solve(instance, inner, hint=warm.solution, _deadline=deadline)
    # Lịch tham lam không biết ràng buộc bổ sung: chỉ giữ làm dự phòng khi nó thỏa các ràng buộc cứng, và Z của nó
    # phải cộng thêm điểm phạt ràng buộc bổ sung mềm để so được với Z của ILP.
    warm_counts, warm_cost = custom_penalties(instance, warm.solution)
    warm_objective = warm.objective + warm_cost
    if not custom_hard_ok(instance, warm.solution):
        result.solve_time_sec = time.monotonic() - started_at
        result.messages.insert(0, Message("S10", "info", "Khởi động ấm: lịch tham lam vi phạm ràng buộc bổ sung cứng, "
                                                         "chỉ dùng làm gợi ý"))
        return result
    if result.objective is None or result.objective > warm_objective:
        bound = result.best_bound
        status = "OPTIMAL" if bound is not None and abs(bound - warm_objective) <= 1e-6 else "FEASIBLE"
        kept = SolveResult(status, time.monotonic() - started_at, objective=warm_objective, best_bound=bound,
                           penalties=warm.penalties, solution=warm.solution,
                           messages=result.messages, solver_name=f"{result.solver_name} + khởi động ấm",
                           custom_penalties=warm_counts)
        kept.messages.insert(0, Message("S10", "info", f"Khởi động ấm: ILP không tìm được lịch tốt hơn lịch tham lam "
                                                       f"(Z = {warm_objective}) trong thời gian cho phép; giữ lịch tham lam"))
        return kept
    result.solve_time_sec = time.monotonic() - started_at
    result.messages.insert(0, Message("S10", "info", f"Khởi động ấm: lịch tham lam Z = {warm_objective} làm gợi ý; "
                                                     f"ILP cải thiện còn Z = {result.objective}"))
    return result


def _solve_multi_seed(instance: Instance, config: dict, *, started_at: float, deadline: float) -> SolveResult:
    """Giải lần lượt với từng random_seed trong config["seeds"], chia đều phần thời gian còn lại cho các seed
    chưa chạy, và trả lời giải có Z nhỏ nhất (cùng Z thì lấy seed chạy trước).

    Cận dưới trả về là cận lớn nhất trong các lần chạy: mỗi lần chạy giải cùng một mô hình, nên cận của lần nào
    cũng là cận dưới hợp lệ. Trạng thái là OPTIMAL nếu Z tốt nhất bằng cận đó."""
    seeds = list(dict.fromkeys(config["seeds"]))
    best: SolveResult | None = None
    bounds, summary = [], []
    for idx, seed in enumerate(seeds):
        left = deadline - time.monotonic()
        if left <= 0:
            break
        share = left / (len(seeds) - idx)
        cfg = dict(config, seeds=None, random_seed=seed, time_limit_sec=share)
        result = solve(instance, cfg)
        summary.append(f"seed {seed}: {result.status}, Z={result.objective}")
        if result.best_bound is not None:
            bounds.append(result.best_bound)
        if result.status == "INFEASIBLE":
            best = result
            break
        if result.objective is not None and (best is None or best.objective is None
                                             or result.objective < best.objective):
            best = result
        elif best is None:
            best = result
        if result.status == "OPTIMAL":
            break   # đã chứng minh tối ưu, seed khác không thể cho Z nhỏ hơn
    if best is None:
        return SolveResult("UNKNOWN", time.monotonic() - started_at, solver_name="OR-Tools CP-SAT",
                           messages=[Message("S03", "warning", "Hết thời gian trước khi chạy seed đầu tiên")])
    if bounds and best.status != "INFEASIBLE":
        best.best_bound = max(bounds)
        if best.objective is not None and abs(best.objective - best.best_bound) <= 1e-6:
            best.status = "OPTIMAL"
    best.solve_time_sec = time.monotonic() - started_at
    best.messages.append(Message("S07", "info", "Chạy nhiều seed, giữ lời giải tốt nhất: " + "; ".join(summary)))
    return best


def _value(solver: cp_model.CpSolver, expr) -> int:
    """Giá trị của một biểu thức tuyến tính, chấp nhận cả hằng số nguyên."""
    return int(expr) if isinstance(expr, int) else int(solver.Value(expr))


def _base_keys(base: Solution, instance: Instance):
    """Các bộ chỉ số x, u, q, w bằng 1 trong lịch cũ."""
    base_x, base_u, base_q = set(), set(), set()
    for st in base.sittings:
        base_x.add((st.course_id, st.start))
        for r in st.rooms:
            base_u.add((st.course_id, r, st.start))
        if instance.courses[st.course_id].splittable:
            for i in st.students:
                base_q.add((i, st.course_id, st.start))
    base_w = {(g, r, t) for (r, t), gs in base.proctoring.items() for g in gs}
    return base_x, base_u, base_q, base_w


def _change_terms(base: Solution, instance: Instance, x, u, q, w) -> dict:
    """Điểm phạt thay đổi so với lịch cũ (model_spec A.14). Biến không còn tồn tại (ví dụ phòng vừa báo hỏng)
    được coi như bằng 0, tức thay đổi chắc chắn xảy ra."""
    base_x, base_u, base_q, base_w = _base_keys(base, instance)
    # A-R1: lượt cũ không còn được mở ở đúng ca bắt đầu cũ.
    r1 = sum(1 - x[k] if k in x else 1 for k in sorted(base_x))
    # A-R2: lượt cũ vẫn giữ ca nhưng bỏ một phòng cũ: x_(c,s) - u_(c,r,s), bằng 1 đúng khi giữ ca mà bỏ phòng.
    r2 = sum(x[c, s] - u[c, r, s] if (c, r, s) in u else (x[c, s] if (c, s) in x else 0)
             for c, r, s in sorted(base_u))
    # A-R3: sinh viên của môn chia lượt bị chuyển khỏi lượt cũ.
    r3 = sum(1 - q[k] if k in q else 1 for k in sorted(base_q))
    # A-R4: giám thị bị bỏ khỏi một ca coi thi cũ (phòng, ca).
    r4 = sum(1 - w[k] if k in w else 1 for k in sorted(base_w))
    return {"A-R1": r1, "A-R2": r2, "A-R3": r3, "A-R4": r4}


def _add_hints(model: cp_model.CpModel, base: Solution, instance: Instance, x, u, q, w) -> None:
    """Lời giải gợi ý cho CP-SAT: mọi biến x, u, q, w nhận giá trị của lịch cũ."""
    base_x, base_u, base_q, base_w = _base_keys(base, instance)
    for keys, variables in ((base_x, x), (base_u, u), (base_q, q), (base_w, w)):
        for k, var in variables.items():
            model.AddHint(var, 1 if k in keys else 0)


def _freeze(model: cp_model.CpModel, base: Solution, instance: Instance, frozen: frozenset, cov,
            x, u, q, w) -> None:
    """Xếp lại cục bộ (A.14): mọi biến của các môn trong `frozen` nhận đúng giá trị của lịch cũ, kể cả giám thị
    của các phòng-ca mà lượt đó chiếm. Lượt cũ dùng phòng hoặc giám thị vừa báo bận thì biến tương ứng không còn,
    nên môn đó phải nằm ngoài `frozen` (nếu không mô hình vô nghiệm)."""
    base_x, base_u, base_q, base_w = _base_keys(base, instance)
    for (c, s), var in x.items():
        if c in frozen:
            model.Add(var == int((c, s) in base_x))
    for (c, r, s), var in u.items():
        if c in frozen:
            model.Add(var == int((c, r, s) in base_u))
    for (i, c, s), var in q.items():
        if c in frozen:
            model.Add(var == int((i, c, s) in base_q))
    cells = {(r, t) for st in base.sittings if st.course_id in frozen
             for r in st.rooms for t in cov.get((st.course_id, st.start), ())}
    for (g, r, t), var in w.items():
        if (r, t) in cells:
            model.Add(var == int((g, r, t) in base_w))


def _solve_two_phase(instance: Instance, config: dict, *, started_at: float,
                     deadline: float, hint: Solution | None = None) -> SolveResult:
    """Giải A.7: pha 1 xếp lịch/phòng/SV, pha 2 cố định lịch và phân giám thị.

    Giữ nguyên solver single ở trên. Cận dưới pha 1 hợp lệ cho toàn bài toán
    vì dùng cận dưới của A-S5 và nới lỏng A-H7/H8/H10.
    """
    budget = max(0.0, float(config["time_limit_sec"]))
    nu = int(config["proctors_per_room"])
    weights = config["weights"]
    courses, rooms, slots = instance.courses, instance.rooms, instance.slots
    proctors = instance.proctors
    days = instance.days

    try:
        solver_name = f"OR-Tools CP-SAT {version('ortools')} (two_phase)"
    except PackageNotFoundError:
        solver_name = "OR-Tools CP-SAT (two_phase)"
    messages: list[Message] = []

    def elapsed() -> float:
        return time.monotonic() - started_at

    def remaining() -> float:
        return max(0.0, deadline - time.monotonic())

    def configure(solver: cp_model.CpSolver, seconds: float) -> None:
        solver.parameters.log_search_progress = False
        # Chỉ gọi khi seconds > 0; không tự nới thời gian vượt phần ngân sách còn lại.
        solver.parameters.max_time_in_seconds = float(seconds)
        solver.parameters.num_search_workers = int(config["num_workers"])
        solver.parameters.random_seed = int(config["random_seed"])

    statuses = {
        cp_model.OPTIMAL: "OPTIMAL",
        cp_model.FEASIBLE: "FEASIBLE",
        cp_model.INFEASIBLE: "INFEASIBLE",
        cp_model.UNKNOWN: "UNKNOWN",
    }

    # ---------------- PHA 1: mô hình x, u, q (A.7) ----------------
    model = cp_model.CpModel()
    students_by_course = {c: sorted(course.students) for c, course in courses.items()}
    student_courses: dict[str, list[str]] = defaultdict(list)
    for c, students in students_by_course.items():
        for i in students:
            student_courses[i].append(c)
    for cs in student_courses.values():
        cs.sort()

    start = {c: instance.start_slots(c) for c in courses}
    suitable = {c: instance.rooms_for(c) for c in courses}
    cov = {(c, s): tuple(instance.covered(c, s)) for c in courses for s in start[c]}

    # A.4, A-H5: chỉ tạo x_(c,s), u_(c,r,s), q_(i,c,s) đúng miền;
    # KHÔNG tạo w ở pha 1. Miền của u đảm bảo đúng loại phòng.
    x = {
        (c, s): model.NewBoolVar(f"x_{c}_{s[0]}_{s[1]}")
        for c in courses
        for s in start[c]
    }
    u = {}
    # A-H6: lược bỏ u nếu phòng bận ở bất kỳ ca nào của lượt thi.
    for c in courses:
        for r in suitable[c]:
            for s in start[c]:
                if all(t not in rooms[r].busy for t in cov[c, s]):
                    u[c, r, s] = model.NewBoolVar(f"u_{c}_{r}_{s[0]}_{s[1]}")
    q = {
        (i, c, s): model.NewBoolVar(f"q_{i}_{c}_{s[0]}_{s[1]}")
        for c, course in courses.items()
        if course.splittable
        for i in students_by_course[c]
        for s in start[c]
    }

    starts_covering = defaultdict(list)
    for c in courses:
        for s in start[c]:
            for t in cov[c, s]:
                starts_covering[c, t].append(s)
    room_use = defaultdict(list)
    for (c, r, s), var in u.items():
        for t in cov[c, s]:
            room_use[r, t].append(var)

    # A-H1: mỗi môn được mở từ một đến L_c lượt.
    for c, course in courses.items():
        model.Add(sum(x[c, s] for s in start[c]) >= 1)
        model.Add(sum(x[c, s] for s in start[c]) <= course.max_sittings)

    # A-H9: mỗi SV thi đúng một lượt của môn chia lượt; không có lượt rỗng.
    for c, course in courses.items():
        if not course.splittable:
            continue
        for i in students_by_course[c]:
            model.Add(sum(q[i, c, s] for s in start[c]) == 1)
            for s in start[c]:
                model.Add(q[i, c, s] <= x[c, s])
        for s in start[c]:
            model.Add(x[c, s] <= sum(q[i, c, s] for i in students_by_course[c]))

    def participates(i: str, c: str, s):
        return q[i, c, s] if courses[c].splittable else x[c, s]

    def sitting_size(c: str, s):
        if courses[c].splittable:
            return sum(q[i, c, s] for i in students_by_course[c])
        return len(students_by_course[c]) * x[c, s]

    # A-H2, A.11: SV không thi hai lượt cùng ca; gộp ràng buộc trùng nhau
    # cho các SV có cùng bộ môn và toàn bộ các môn đó không chia lượt.
    seen_unsplit: set[tuple[str, ...]] = set()
    for i, cs in student_courses.items():
        if all(not courses[c].splittable for c in cs):
            key = tuple(cs)
            if key in seen_unsplit:
                continue
            seen_unsplit.add(key)
        for t in slots:
            terms = [
                participates(i, c, s)
                for c in cs
                for s in starts_covering.get((c, t), ())
            ]
            if len(terms) > 1:
                model.Add(sum(terms) <= 1)

    # A-H3: đủ sức chứa của lượt và u_(c,r,s) <= x_(c,s).
    for c in courses:
        for s in start[c]:
            selected = [(r, u[c, r, s]) for r in suitable[c] if (c, r, s) in u]
            model.Add(
                sitting_size(c, s)
                <= sum(rooms[r].exam_capacity * var for r, var in selected)
            )
            for _, var in selected:
                model.Add(var <= x[c, s])

    # A-H4: một phòng tối đa một lượt ở mỗi ca, kể cả lượt chiếm hai ca.
    for r in rooms:
        for t in slots:
            model.Add(sum(room_use[r, t]) <= 1)

    # A.5 bổ trợ: số phòng sử dụng <= số giám thị rảnh chia nu.
    # CẦN GIỮ ở pha 1 dù chưa có w (A-H7/H8/H10 được dời sang pha 2).
    for t in slots:
        available = sum(t not in proctors[g].busy for g in proctors)
        model.Add(sum(var for r in rooms for var in room_use[r, t]) <= available // nu)

    # A-S1, A-S2: số lượt mỗi SV bắt đầu trong ngày (lượt hai ca tính một lần).
    starts_by_day = {
        d: {c: [s for s in start[c] if s[0] == d] for c in courses} for d in days
    }
    exams_per_day = {
        (i, d): sum(participates(i, c, s) for c in cs for s in starts_by_day[d][c])
        for i, cs in student_courses.items()
        for d in days
    }

    # A-S1: a_(i,d) >= E_(i,d) - 1, a >= 0 (bất đẳng thức như single trên main).
    a_terms = []
    for i, cs in student_courses.items():
        for d in days:
            a = model.NewIntVar(0, max(len(cs) - 1, 0), f"a_{i}_{d}")
            model.Add(a >= exams_per_day[i, d] - 1)
            a_terms.append(a)
    p1 = sum(a_terms)

    # A-S2: b_(i,d) >= E_(i,d) + E_(i,d') - 1, b >= 0.
    b_terms = []
    for i, cs in student_courses.items():
        for d, d2 in instance.day_pairs:
            b = model.NewIntVar(0, max(len(cs) - 1, 0), f"b_{i}_{d}_{d2}")
            model.Add(b >= exams_per_day[i, d] + exams_per_day[i, d2] - 1)
            b_terms.append(b)
    p2 = sum(b_terms)

    # A-S3: số phòng phụ trội (mỗi lượt trừ một phòng).
    p3 = sum(u.values()) - sum(x.values())

    # A-S4: số ghế trống nhân số ca mỗi lượt chiếm.
    p4 = sum(
        courses[c].num_periods * rooms[r].exam_capacity * var
        for (c, r, s), var in u.items()
    ) - sum(
        courses[c].num_periods * sitting_size(c, s) for c in courses for s in start[c]
    )

    # A-S6: số lượt thi vượt số môn.
    p6 = sum(x.values()) - len(courses)

    # Ràng buộc bổ sung phần ca/phòng ở pha 1; phần giám thị (U07, U08, U01/U02 theo giảng viên) ở pha 2.
    custom = active_custom(instance)
    applied = apply_constraints(model, custom, ModelView("A", list(slots), starts=x, cover=cov, rooms=u)) \
        if custom else None

    # Tổng số ca coi thi D đã biết khi chọn phòng. Nếu D không chia hết
    # cho số giám thị G thì chênh lệch tải nguyên phải ít nhất là một ca.
    load_gap_lb = 0
    if proctors and weights["A-S5"]:
        duties = nu * sum(courses[c].num_periods * var for (c, _, _), var in u.items())
        average_floor = model.NewIntVar(0, len(slots), "floor_duty_load")
        load_gap_lb = model.NewBoolVar("uneven_duty_load")
        model.Add(duties >= len(proctors) * average_floor)
        model.Add(duties <= len(proctors) * average_floor + (len(proctors) - 1) * load_gap_lb)
    model.Minimize(
        weights["A-S1"] * p1
        + weights["A-S2"] * p2
        + weights["A-S3"] * p3
        + weights["A-S4"] * p4
        + weights["A-S5"] * load_gap_lb
        + weights["A-S6"] * p6
        + (applied.objective(custom) if applied is not None else 0)
    )

    phase1 = cp_model.CpSolver()
    # A.7: tối đa 80% tổng budget cho pha 1 (bao gồm thời gian dựng mô hình).
    phase1_seconds = min(max(0.0, 0.8 * budget - elapsed()), remaining())
    if phase1_seconds <= 0:
        return SolveResult(
            "UNKNOWN",
            elapsed(),
            solver_name=solver_name,
            messages=[
                Message("S03", "warning", "Hết thời gian khi tạo mô hình pha 1")
            ],
        )
    if hint is not None:
        # Gợi ý cả biến phạt để CP-SAT có thể dùng ngay lịch ban đầu.
        hint_x, hint_u, hint_q, _ = _base_keys(hint, instance)
        for keys, variables in ((hint_x, x), (hint_u, u), (hint_q, q)):
            for k, var in variables.items():
                model.AddHint(var, 1 if k in keys else 0)
        starts_hint = defaultdict(int)
        for sitting in hint.sittings:
            for student in sitting.students:
                starts_hint[student, sitting.start[0]] += 1
        for var, (i, day) in zip(a_terms, exams_per_day, strict=True):
            model.AddHint(var, max(0, starts_hint[i, day] - 1))
        pairs = ((i, d, d2) for i in student_courses for d, d2 in instance.day_pairs)
        for var, (i, d, d2) in zip(b_terms, pairs, strict=True):
            model.AddHint(var, max(0, starts_hint[i, d] + starts_hint[i, d2] - 1))
        if proctors and weights["A-S5"]:
            total = nu * sum(courses[c].num_periods for c, _, _ in hint_u)
            model.AddHint(average_floor, total // len(proctors))
            model.AddHint(load_gap_lb, int(total % len(proctors) != 0))
        phase1_seconds = min(phase1_seconds, max(0.0, 0.8 * budget - elapsed()))
        if phase1_seconds <= 0:
            return SolveResult("UNKNOWN", elapsed(), solver_name=solver_name)
    configure(phase1, phase1_seconds)
    status1 = phase1.Solve(model)
    if status1 not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return SolveResult(
            statuses.get(status1, "UNKNOWN"),
            elapsed(),
            solver_name=solver_name,
            messages=messages,
        )
    # Phần mục tiêu pha 1 là nới lỏng của mục tiêu đầy đủ => cận dưới hợp lệ.
    phase1_bound = float(phase1.BestObjectiveBound())
    # Cận tĩnh (src/bounds.py) không gồm A-S5 (LB_5 = 0) nên cũng là cận dưới hợp lệ của bài toán đầy đủ.
    phase1_bound = max(phase1_bound, float(objective_lower_bound(instance, weights)))

    # A.7: cố định x, u, q bằng nghiệm pha 1; mỗi lượt đã chọn giữ phòng/SV cố định.
    sittings = []
    for c in sorted(courses):
        for s in start[c]:
            if not phase1.Value(x[c, s]):
                continue
            selected_rooms = [
                r for r in suitable[c] if (c, r, s) in u and phase1.Value(u[c, r, s])
            ]
            selected_students = (
                [i for i in students_by_course[c] if phase1.Value(q[i, c, s])]
                if courses[c].splittable
                else students_by_course[c]
            )
            sittings.append(Sitting(c, s, selected_rooms, selected_students))
    sittings.sort(key=lambda sitting: (sitting.start, sitting.course_id))

    # ---------------- PHA 2: chỉ biến w, A-H7/H8/H10/A-S5 ----------------
    # A.7: pha 2 nhận toàn bộ thời gian còn lại (bao gồm phần pha 1 tiết kiệm).
    if remaining() <= 0:
        return SolveResult(
            "UNKNOWN",
            elapsed(),
            best_bound=phase1_bound,
            solver_name=solver_name,
            messages=[
                Message(
                    "S03", "warning", "Hết thời gian trước khi phân giám thị pha 2"
                )
            ],
        )
    status2, proctoring, load_values = assign_proctors(instance, config, sittings, remaining())
    if status2 not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        reason = statuses.get(status2, "UNKNOWN")
        # A.7: pha 2 không có nghiệm chưa chứng minh bài toán đầy đủ vô nghiệm.
        # Giải single bằng cùng deadline để cả thời gian dựng mô hình fallback cũng nằm trong budget.
        if remaining() > 0:
            messages.append(
                Message("S04", "warning", f"Pha 2 {reason}; chuyển sang single (fallback)")
            )
            fallback_cfg = dict(config, strategy="single")
            fallback = solve(instance, fallback_cfg, _deadline=deadline)
            fallback.solve_time_sec = elapsed()
            fallback.solver_name = f"{fallback.solver_name or 'OR-Tools CP-SAT'} (fallback từ two_phase)"
            fallback.messages = messages + fallback.messages
            return fallback
        messages.append(
            Message(
                "S03", "warning", "Không còn thời gian để chạy single sau pha 2"
            )
        )
        return SolveResult(
            "UNKNOWN",
            elapsed(),
            best_bound=phase1_bound,
            solver_name=solver_name,
            messages=messages,
        )

    # A.6: tính lại CHÍNH XÁC sáu điểm phạt từ nghiệm x, u, q và w.
    # Không lấy thẳng a/b/max_load/min_load vì các biến phụ chỉ bị chặn một phía;
    # khi solver dừng ở FEASIBLE, chúng có thể chưa bằng giá trị phạt thực tế.
    exact_p1 = sum(
        max(0, phase1.Value(exams_per_day[i, d]) - 1)
        for i in student_courses
        for d in days
    )
    exact_p2 = sum(
        max(
            0,
            phase1.Value(exams_per_day[i, d]) + phase1.Value(exams_per_day[i, d2]) - 1,
        )
        for i in student_courses
        for d, d2 in instance.day_pairs
    )
    penalties = {
        "A-S1": int(exact_p1),
        "A-S2": int(exact_p2),
        "A-S3": int(phase1.Value(p3)),
        "A-S4": int(phase1.Value(p4)),
        "A-S5": max(load_values) - min(load_values) if load_values else 0,
        "A-S6": int(phase1.Value(p6)),
    }
    custom_counts, custom_cost = custom_penalties(instance, Solution(sittings, proctoring))
    objective = sum(weights[name] * value for name, value in penalties.items()) + custom_cost
    messages.append(
        Message(
            "S05",
            "info",
            f"Hai pha: pha 1 {statuses[status1]}, pha 2 {statuses[status2]}; "
            f"thời gian tổng {elapsed():.2f}s",
        )
    )
    # Pha 2 dùng chênh lệch thực tế thay cho cận dưới của pha 1.
    # Chỉ chứng minh tối ưu toàn cục khi mục tiêu nguyên thực tế trùng cận dưới;
    # pha 1/pha 2 OPTIMAL riêng lẻ KHÔNG đủ để kết luận tối ưu toàn cục.
    proven_optimal = abs(float(objective) - phase1_bound) <= 1e-6
    return SolveResult(
        status="OPTIMAL" if proven_optimal else "FEASIBLE",
        solve_time_sec=elapsed(),
        objective=int(objective),
        best_bound=phase1_bound,
        penalties=penalties,
        solution=Solution(sittings, proctoring),
        solver_name=solver_name,
        messages=messages,
        custom_penalties=custom_counts,
    )


def assign_proctors(instance: Instance, config: dict, sittings: list[Sitting], seconds: float):
    """Pha 2 của two_phase (A.7): lịch, phòng, sinh viên đã cố định, chỉ phân giám thị (A-H7, A-H8, A-H10)
    và cân bằng tải coi thi (A-S5). Dùng chung cho two_phase và lns.

    Trả (trạng thái CP-SAT, proctoring {(phòng, ca): [giám thị]}, danh sách tải coi thi của từng giám thị).
    Khi không có nghiệm, proctoring rỗng và danh sách tải rỗng."""
    nu = int(config["proctors_per_room"])
    proctors, rooms, slots = instance.proctors, instance.rooms, instance.slots
    active: dict[tuple[str, tuple], str] = {}  # (phòng, ca) -> môn đang thi
    long_pairs: set[tuple[str, tuple, tuple]] = set()
    for st in sittings:
        cover = instance.covered(st.course_id, st.start)
        for r in st.rooms:
            for t in cover:
                active[r, t] = st.course_id
            if len(cover) == 2:
                long_pairs.add((r, cover[0], cover[1]))

    model = cp_model.CpModel()
    # A.4/A-H8: w chỉ tồn tại cho phòng-ca đang dùng và giám thị không bận.
    # A-H10: nếu bật forbid_own_course, loại luôn giám thị dạy môn đó.
    w = {}
    for (r, t), c in sorted(active.items()):
        for g, lecturer in proctors.items():
            if t in lecturer.busy:
                continue
            if config["forbid_own_course"] and c in lecturer.teaches:
                continue
            w[g, r, t] = model.NewBoolVar(f"w_{g}_{r}_{t[0]}_{t[1]}")

    # A-H7: mỗi phòng-ca đang dùng có đúng nu giám thị.
    for r, t in active:
        model.Add(sum(w[g, r, t] for g in proctors if (g, r, t) in w) == nu)

    # A-H7: lượt hai ca sử dụng đúng cùng danh sách giám thị tại cả hai ca.
    for r, s, nxt in sorted(long_pairs):
        for g in proctors:
            model.Add(w.get((g, r, s), 0) == w.get((g, r, nxt), 0))

    # A-H8: một giám thị không coi hai phòng cùng một ca; ca bận đã loại ở miền.
    for g in proctors:
        for t in slots:
            model.Add(sum(w[g, r, t] for r in rooms if (g, r, t) in w) <= 1)

    # A-S5: cân bằng số ca coi thi giữa giám thị, dạng bất đẳng thức như single.
    loads = []
    for g in proctors:
        load = model.NewIntVar(0, len(slots), f"load_{g}")
        model.Add(load == sum(var for (gg, r, t), var in w.items() if gg == g))
        loads.append(load)
    max_load = model.NewIntVar(0, len(slots), "max_proctor_load")
    min_load = model.NewIntVar(0, len(slots), "min_proctor_load")
    for load in loads:
        model.Add(max_load >= load)
        model.Add(min_load <= load)

    # Ràng buộc bổ sung phần giám thị (U07, U08, U01/U02 theo giảng viên); phần ca/phòng đã cố định ở pha 1.
    custom = active_custom(instance)
    applied = None
    if custom:
        duties: dict = defaultdict(list)
        for (g, r, t), var in w.items():
            duties[g, t].append(var)
        view = ModelView("A", list(slots), duties={k: sum(v) for k, v in duties.items()}, schedule_level=False)
        applied = apply_constraints(model, custom, view)
    model.Minimize(config["weights"]["A-S5"] * (max_load - min_load)
                   + (applied.objective(custom) if applied is not None else 0))

    solver = cp_model.CpSolver()
    solver.parameters.log_search_progress = False
    solver.parameters.max_time_in_seconds = float(seconds)
    solver.parameters.num_search_workers = int(config["num_workers"])
    solver.parameters.random_seed = int(config["random_seed"])
    status = solver.Solve(model)
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return status, {}, []
    proctoring: dict = {}
    for (g, r, t), var in w.items():
        if solver.Value(var):
            proctoring.setdefault((r, t), []).append(g)
    for gs in proctoring.values():
        gs.sort()
    return status, proctoring, [solver.Value(load) for load in loads]
