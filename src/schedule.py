"""Hậu xử lý: dựng file kết quả schedule.json từ lời giải (data_schema mục 7, model_spec A.10)."""
from __future__ import annotations

import datetime as dt
import json
from typing import Optional

from src.instance import PERIOD_TIMES, Instance, Message, SolveResult

STATUSES = ("OPTIMAL", "FEASIBLE", "INFEASIBLE", "UNKNOWN", "INPUT_ERROR")


def _hhmm(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def _distribute(students: list[str], rooms: list[str], instance: Instance, course_id: str,
                previous: Optional[dict]) -> dict[str, list[str]]:
    """Chia sinh viên (đã sắp) vào các phòng (đã sắp phòng lớn trước).

    Mặc định lấp đầy lần lượt từng phòng (data_schema mục 7.3). Khi xếp lại (previous: (môn, sinh viên) -> phòng
    trong lịch cũ), sinh viên được giữ ở phòng cũ nếu phòng đó vẫn thuộc lượt và còn chỗ, rồi mới lấp phần còn lại
    theo quy tắc mặc định. Nhờ vậy điểm phạt đổi phòng A-R2 của mô hình khớp với việc sinh viên thực sự giữ phòng."""
    caps = {r: instance.rooms[r].exam_capacity for r in rooms}
    placed: dict[str, list[str]] = {r: [] for r in rooms}
    rest = []
    for i in students:
        old = previous.get((course_id, i)) if previous else None
        if old in placed and len(placed[old]) < caps[old]:
            placed[old].append(i)
        else:
            rest.append(i)
    position = 0
    for r in rooms:
        free = caps[r] - len(placed[r])
        placed[r].extend(rest[position:position + free])
        position += max(0, free)
    placed[None] = rest[position:]
    return {r: sorted(v) for r, v in placed.items()}


def build_sittings(instance: Instance, result: SolveResult, messages: list[Message],
                   previous: Optional[dict] = None) -> list[dict]:
    """Chia sinh viên vào phòng theo quy tắc mục 7.3 và dựng danh sách lượt thi.

    previous: chỉ dùng khi xếp lại, xem _distribute."""
    if result.solution is None:
        return []
    sittings = []
    for sitting in result.solution.sittings:
        course = instance.courses[sitting.course_id]
        day, period = sitting.start
        periods = [period] if course.num_periods == 1 else [period, period + 1]
        sitting_id = f"{course.course_id}@{day.isoformat()}_{period}"
        rooms = sorted(sitting.rooms, key=lambda r: (-instance.rooms[r].exam_capacity, r))
        students = sorted(sitting.students)
        placed = _distribute(students, rooms, instance, course.course_id, previous)
        room_entries = []
        for room_id in rooms:
            capacity = instance.rooms[room_id].exam_capacity
            part = placed[room_id]
            if not part:
                messages.append(Message("R01", "info", f"Phòng {room_id} của lượt {sitting_id} không có sinh viên"))
            room_entries.append({
                "room_id": room_id,
                "exam_capacity": capacity,
                "num_students": len(part),
                "students": part,
                "proctors": sorted(result.solution.proctoring.get((room_id, sitting.start), [])),
            })
        if placed[None]:
            # Không thể xảy ra với lời giải đúng (A-H3); validator sẽ báo A-H3.
            room_entries.append({"room_id": None, "exam_capacity": 0, "num_students": len(placed[None]),
                                 "students": placed[None], "proctors": []})
        sittings.append({
            "sitting_id": sitting_id,
            "course_id": course.course_id,
            "course_name": course.name,
            "exam_type": course.exam_type,
            "date": day.isoformat(),
            "start_period": period,
            "periods": periods,
            "start_time": _hhmm(PERIOD_TIMES[periods[0]][0]),
            "end_time": _hhmm(PERIOD_TIMES[periods[-1]][1]),
            "duration_min": course.duration_min,
            "num_students": len(students),
            "rooms": room_entries,
        })
    sittings.sort(key=lambda s: (s["date"], s["start_period"], s["course_id"]))
    return sittings


def build_schedule(instance: Optional[Instance], config: dict, messages: list[Message],
                   result: Optional[SolveResult], dataset: str, problem: str = "A",
                   previous: Optional[dict] = None) -> dict:
    """Dựng toàn bộ nội dung schedule.json. Khi dữ liệu lỗi (instance None) trả trạng thái INPUT_ERROR."""
    from src.kpi import compute_kpi          # tránh import vòng
    from src.validator import validate, validate_raw_proctoring

    meta = {
        "problem": problem,
        "dataset": dataset,
        "created_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "solver": result.solver_name if result else None,
        "strategy": config["strategy"],
        "config": config,
    }
    if instance is not None:
        simulated = sorted(key for key, person in instance.lecturers.items()
                           if person.is_proctor and person.name.startswith("Simulated proctor "))
        if simulated:
            meta["simulated_proctors"] = simulated
            messages = [*messages, Message("CT05", "warning",
                        f"Dữ liệu thử nghiệm có {len(simulated)} giám thị mô phỏng. "
                        "Cần thay bằng danh sách đã xác nhận trước khi sử dụng.")]
    if instance is None or result is None:
        return {"meta": meta, "status": "INPUT_ERROR", "objective": None, "best_bound": None,
                "solve_time_sec": 0, "penalties": None, "kpi": None, "sittings": [],
                "messages": [m.to_dict() for m in messages], "violations": []}

    messages = messages + result.messages
    sittings = build_sittings(instance, result, messages, previous)
    schedule = {
        "meta": meta,
        "status": result.status,
        "objective": result.objective,
        "best_bound": result.best_bound,
        "solve_time_sec": round(result.solve_time_sec, 3),
        "penalties": result.penalties,
        "kpi": None,
        "sittings": sittings,
        "messages": [m.to_dict() for m in messages],
        "violations": [],
    }
    if sittings:
        schedule["violations"] = (validate(instance, schedule, config)
                                  + validate_raw_proctoring(instance, result.solution))
        schedule["kpi"] = compute_kpi(instance, schedule, len(schedule["violations"]))
    add_custom_report(instance, schedule, "A")
    return schedule


def add_custom_report(instance, table: dict, problem: str) -> None:
    """Ghi ràng buộc bổ sung vào kết quả: meta.constraints (bản dùng cho lần chạy) và custom_constraints (kết quả
    từng ràng buộc trên lịch). Không có ràng buộc thì không thêm khóa nào, giữ nguyên định dạng cũ."""
    from src.custom_constraints import document, report
    custom = getattr(instance, "custom", None) or []
    if not custom:
        return
    table["meta"]["constraints"] = document(custom)
    has_plan = bool(table.get("sittings") if problem == "A" else table.get("sessions"))
    if problem == "A":
        from src.validator import custom_checks_a
        checks = custom_checks_a(instance, table) if has_plan else {}
    else:
        from src.validator_b import custom_checks_b
        checks = custom_checks_b(instance, table) if has_plan else {}
    table["custom_constraints"] = report(custom, checks, problem)


def write_schedule(schedule: dict, path: str) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(schedule, f, ensure_ascii=False, indent=2)
        f.write("\n")
