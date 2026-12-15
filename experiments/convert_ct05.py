"""Convert the two agreed public benchmarks to scheduler CSV and Excel."""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import json
import re
from collections import defaultdict
from pathlib import Path

from src.excel_input import excel_schema, workbook_bytes


def exam12(text):
    blocks = {}
    declared = {}
    for line in text.splitlines():
        if not line.strip():
            continue
        header = re.fullmatch(r"\[(\w+)(?::(\d+))?\]", line.strip())
        if header:
            section, count = header.groups()
            blocks[section] = []
            if count is not None:
                declared[section] = int(count)
        else:
            blocks[section].append([cell.strip() for cell in line.split(",")])
    if declared != {"Exams": 78, "Periods": 12, "Rooms": 50} or any(
        len(blocks[key]) != value for key, value in declared.items()
    ):
        raise ValueError("Unexpected Exam_12 section sizes")

    groups = [list(map(int, row)) for row in blocks["Exams"]]
    students = {student for _, *students in groups for student in students}
    if len(students) != 1653 or sum(len(row) - 1 for row in groups) != 3685:
        raise ValueError("Unexpected Exam_12 enrolment counts")
    if any(len(set(row[1:])) != len(row) - 1 for row in groups):
        raise ValueError("Duplicate student within an Exam_12 exam")

    # Each original period is one morning/afternoon block, using two app periods
    # because all Exam_12 exams are longer than 120 minutes.
    periods = []
    for i, (date, time, minutes, _) in enumerate(blocks["Periods"]):
        day = dt.datetime.strptime(date, "%d:%m:%Y").date()
        start = 1 if int(time[:2]) < 12 else 3
        periods.append({"index": i, "date": day.isoformat(), "start_period": start,
                        "original_time": time, "original_minutes": int(minutes)})
    if len({(p["date"], p["start_period"]) for p in periods}) != len(periods):
        raise ValueError("Exam_12 has overlapping mapped blocks")

    ids = [f"E{i:02d}" for i in range(len(groups))]
    tables = {
        "slots.csv": [{"date": p["date"], "period": k} for p in periods
                      for k in (p["start_period"], p["start_period"] + 1)],
        "rooms.csv": [{"room_id": f"R{i:02d}", "room_type": "normal", "seats": int(room[0]),
                       "exam_capacity": int(room[0])} for i, room in enumerate(blocks["Rooms"])],
        "courses.csv": [{"course_id": key, "course_name": key, "exam_type": "written",
                         "duration_min": row[0], "max_sittings": 1} for key, row in zip(ids, groups)],
        "enrollments.csv": [{"course_id": key, "student_id": f"S{student:04d}"}
                            for key, row in zip(ids, groups) for student in row[1:]],
        "lecturers.csv": [{"lecturer_id": f"SIM{i:02d}", "lecturer_name": f"Simulated proctor {i:02d}",
                           "is_proctor": 1} for i in range(1, 41)],
    }
    mapping = {"original_periods": periods, "period_rules": blocks["PeriodHardConstraints"],
               "room_exclusivity_rules": blocks["RoomHardConstraints"],
               "institutional_weights": blocks["InstitutionalWeightings"], "simulated_proctors": 40}
    return tables, {key: len(row) - 1 for key, row in zip(ids, groups)}, mapping


def test2(text):
    sections = defaultdict(list)
    section = "header"
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if line == "END.":
            break
        if line.endswith(":"):
            section = line[:-1]
        else:
            sections[section].append(line.split())
    courses, rooms, curricula, unavailable, restricted = (
        sections[section] for section in
        ("COURSES", "ROOMS", "CURRICULA", "UNAVAILABILITY_CONSTRAINTS", "ROOM_CONSTRAINTS")
    )
    header = {key.rstrip(":"): values for key, *values in sections["header"]}
    if header.get("Name") != ["Test2"] or header.get("Days") != ["5"] or header.get("Periods_per_day") != ["4"]:
        raise ValueError("Unexpected Test2 name or calendar")
    if list(map(len, (courses, rooms, curricula, unavailable, restricted))) != [52, 12, 30, 148, 128]:
        raise ValueError("Unexpected Test2 section sizes")
    if sum(int(row[2]) for row in courses) != 223:
        raise ValueError("Unexpected Test2 session count")

    teachers = {key: teacher for key, teacher, *_ in courses}
    teacher_ids = {name: f"T{i:02d}" for i, name in enumerate(sorted(set(teachers.values())), 1)}
    # A forbidden period belongs to a course in Test2. The application only
    # supports teacher unavailability, so the union is a conservative mapping.
    busy = sorted({(teacher_ids[teachers[key]], int(day) + 2, int(period) + 1)
                   for key, day, period in unavailable})
    tables = {
        "week_slots.csv": [{"weekday": day, "period": period} for day in range(2, 7) for period in range(1, 5)],
        "rooms.csv": [{"room_id": key, "room_type": "normal", "seats": int(capacity), "building": building}
                      for key, capacity, building in rooms],
        "lecturers.csv": [{"lecturer_id": key, "lecturer_name": name} for name, key in teacher_ids.items()],
        "classes.csv": [{"class_id": key, "class_name": key, "course_id": key, "needs_lab": 0,
                         "size": int(size), "sessions_per_week": int(sessions), "lecturer_id": teacher_ids[teacher]}
                        for key, teacher, sessions, _, size, _ in courses],
        "class_groups.csv": [{"class_id": key, "group_id": group} for group, _, *keys in curricula for key in keys],
        "week_unavailability.csv": [{"resource_type": "lecturer", "resource_id": key,
                                    "weekday": day, "period": period} for key, day, period in busy],
    }
    if any(int(count) != len(keys) or not set(keys) <= teachers.keys() for _, count, *keys in curricula):
        raise ValueError("Invalid Test2 curriculum")
    mapping = {"original_teacher_to_id": teacher_ids, "original_course_unavailability": unavailable,
               "original_room_restrictions": restricted,
               "daily_curriculum_min_max": header["Min_Max_Daily_Lectures"],
               "course_min_days_and_double_flags": [[row[0], row[3], row[5]] for row in courses]}
    return tables, {row[0]: int(row[2]) for row in courses}, mapping


def convert(problem, source, destination, source_url):
    raw = source.read_bytes()
    reader, name = (exam12, "exam12") if problem == "A" else (test2, "test2")
    tables, reference, mapping = reader(raw.decode("utf-8-sig"))
    schema, _ = excel_schema(problem)
    destination.mkdir(parents=True, exist_ok=False)
    for filename, rows in tables.items():
        required, optional = schema[filename]
        columns = required + [key for key in optional if any(key in row for row in rows)]
        with (destination / filename).open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=columns)
            writer.writeheader()
            writer.writerows(rows)
    (destination / f"{name}.xlsx").write_bytes(workbook_bytes(problem, destination, filled=True, reference=reference))
    (destination / "source_mapping.json").write_text(
        json.dumps({"source_url": source_url, "sha256": hashlib.sha256(raw).hexdigest(), **mapping},
                   ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("problem", choices=("A", "B"))
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--source-url", required=True)
    args = parser.parse_args()
    convert(args.problem, args.source, args.destination, args.source_url)


if __name__ == "__main__":
    main()
