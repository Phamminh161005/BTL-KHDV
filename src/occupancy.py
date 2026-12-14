"""Per-slot schedule overview, computed from assignments and input availability."""
from collections import defaultdict

from src.instance import PERIOD_TIMES


def _violation_codes(violations, entries, day, period, *, id_key, group_key):
    codes = set()
    for issue in violations:
        refs = issue.get("refs", {})
        if refs.get("date", refs.get("weekday", day)) != day or refs.get("period", period) != period:
            continue
        ids = set(refs.get(f"{id_key}s", ()))
        if id_key in refs:
            ids.add(refs[id_key])
        if ids:
            present = {entry[id_key] for entry in entries}
            # An exam collision belongs to the overlapping periods, not every period of either exam.
            applies = (ids <= present) if issue["code"] == "A-H2" and len(ids) > 1 else bool(ids & present)
        elif "period" in refs and ("date" in refs or "weekday" in refs):
            applies = True
        else:
            applies = any(refs.get(group_key) == entry[group_key]
                          and ("room_id" not in refs or refs["room_id"] in entry["rooms"]) for entry in entries)
        if applies:
            codes.add(issue["code"])
    return sorted(codes)


def _resource(used, available):
    return {"used": len(used), "available": available}


def occupancy_grid(instance, schedule: dict) -> dict:
    """Return slot cells and (for A) distinct students with multiple exams per day."""
    weekly = schedule.get("meta", {}).get("problem") == "B"
    cells, by_slot = {}, defaultdict(list)
    exams = defaultdict(lambda: defaultdict(set))
    if weekly:
        rho = schedule.get("meta", {}).get("config", {}).get("lab_reserve_ratio", 0.85)
        for session in schedule["sessions"]:
            cls = instance.classes.get(session["class_id"])
            by_slot[session["weekday"], session["period"]].append({
                "session_id": session["session_id"], "class_id": session["class_id"],
                "rooms": {session["room_id"]}, "people": {cls.lecturer_id} if cls else set(),
            })
    else:
        for sitting in schedule["sittings"]:
            day = sitting["date"]
            students = {student for room in sitting["rooms"] for student in room["students"]}
            for student in students:
                exams[day][student].add(sitting["course_id"])
            entry = {"sitting_id": sitting["sitting_id"], "course_id": sitting["course_id"], "students": students,
                     "rooms": {r["room_id"] for r in sitting["rooms"] if r["room_id"] is not None},
                     "people": {p for r in sitting["rooms"] for p in r["proctors"]}}
            for period in sitting["periods"]:
                by_slot[day, period].append(entry)

    slots = {(day if weekly else day.isoformat(), period): (day, period) for day, period in instance.slots}
    id_key, group_key = ("session_id", "class_id") if weekly else ("sitting_id", "course_id")
    days = {day for day, _ in slots.keys() | by_slot.keys()}
    all_cells = {(day, period) for day in days for period in PERIOD_TIMES} | by_slot.keys()
    for day, period in sorted(all_cells):
        entries = by_slot[day, period]
        slot = slots.get((day, period))
        free = {rid for rid, room in instance.rooms.items() if slot is not None and slot not in room.busy}
        rooms = set().union(*(entry["rooms"] for entry in entries))
        people = set().union(*(entry["people"] for entry in entries))
        cell = {"day": day, "period": period, "scheduled": slot is not None,
                "details": sorted(f"{entry[group_key]} ({', '.join(sorted(entry['rooms'])) or '-'})" for entry in entries),
                "violations": _violation_codes(schedule.get("violations", []), entries, day, period,
                                               id_key=id_key, group_key=group_key)}
        if weekly:
            for room_type in ("normal", "lab"):
                typed = {rid for rid, room in instance.rooms.items() if room.room_type == room_type}
                cell[room_type] = _resource(rooms & typed, len(free & typed))
            cell["lecturers"] = len(people)
            cell["lab_limit"] = instance.lab_limit(slot, rho) if slot is not None else 0
            cell["lab_reserve_ratio"] = rho
        else:
            cell["rooms"] = _resource(rooms, len(free))
            cell["proctors"] = _resource(people, sum(slot is not None and slot not in g.busy
                                                     for g in instance.proctors.values()))
            cell["students"] = len(set().union(*(entry["students"] for entry in entries)))
        cells[day, period] = cell
    return {"slots": cells, "multi_exam_day": {} if weekly else {
        day: sum(len(courses) >= 2 for courses in exams[day].values()) for day, _ in cells}}
