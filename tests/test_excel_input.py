from dataclasses import replace
from io import BytesIO
from pathlib import Path

import pytest
from openpyxl import load_workbook
from streamlit.testing.v1 import AppTest

from src.data_loader import load_instance
from src.data_loader_b import load_instance_b
from src.excel_input import read_excel, source_comparison, workbook_bytes

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize(
    ("problem", "name", "loader", "expected_count", "expected_total"),
    [("A", "exam12", load_instance, 78, 3685), ("B", "test2", load_instance_b, 52, 223)],
)
def test_benchmark_workbooks_round_trip(problem, name, loader, expected_count, expected_total, tmp_path):
    raw = (ROOT / "data" / name / f"{name}.xlsx").read_bytes()
    parsed = read_excel(raw, problem, tmp_path)
    assert parsed.ok, parsed.issues
    loaded = loader(str(tmp_path))
    assert loaded.ok, loaded.messages
    original = loader(str(ROOT / "data" / name))
    assert original.ok, original.messages
    assert replace(loaded.instance, name=original.instance.name) == original.instance
    rows = source_comparison(loaded.instance, problem, parsed.reference)
    assert len(rows) == expected_count
    assert sum(row["Đọc được"] for row in rows) == expected_total
    assert {row["Kết quả"] for row in rows} == {"Khớp"}


def _edited_sample():
    raw = workbook_bytes("A", ROOT / "data" / "toy", filled=True)
    return load_workbook(BytesIO(raw))


def _bytes(book):
    stream = BytesIO()
    book.save(stream)
    book.close()
    return stream.getvalue()


def test_semantic_errors_report_excel_cells_after_blank_rows(tmp_path):
    book = _edited_sample()
    courses = book["courses"]
    courses.insert_rows(2, 3)
    courses["C5"] = None
    book["enrollments"]["B2"] = "UNKNOWN-EXAM"
    parsed = read_excel(_bytes(book), "A", tmp_path)
    assert parsed.ok
    result = load_instance(str(tmp_path))
    assert not result.ok
    issues = [parsed.loader_message(message) for message in result.messages]
    assert any((i.sheet, i.row, i.column) == ("courses", 5, "C (duration_min)") for i in issues)
    assert any((i.sheet, i.row, i.column) == ("enrollments", 2, "B (course_id)") for i in issues)


def test_missing_sheet_formula_and_bad_workbook_are_errors(tmp_path):
    book = _edited_sample()
    del book["rooms"]
    book["courses"]["C2"] = "=90"
    parsed = read_excel(_bytes(book), "A", tmp_path)
    assert not parsed.ok
    assert any(issue.sheet == "rooms" for issue in parsed.issues)
    assert any((i.sheet, i.row, i.column) == ("courses", 2, "C") for i in parsed.issues)
    assert not read_excel(b"invalid xlsx", "A", tmp_path).ok


def test_source_count_mismatch_does_not_invalidate_schedulable_input(tmp_path):
    book = _edited_sample()
    course = book["courses"]["A2"].value
    book["Doi_chieu"].append([course, 0])
    parsed = read_excel(_bytes(book), "A", tmp_path)
    assert parsed.ok
    result = load_instance(str(tmp_path))
    assert result.ok
    rows = {row["Mã"]: row for row in source_comparison(result.instance, "A", parsed.reference)}
    assert rows[course]["Kết quả"] == "Có chênh lệch"
    assert any(row["Kết quả"] == "Chưa có số liệu nguồn" for row in rows.values())


@pytest.mark.parametrize(("problem", "dataset", "count"), [("A", "exam12", 78), ("B", "test2", 52)])
def test_excel_upload_in_scheduling_tab(problem, dataset, count, tmp_path, monkeypatch):
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    workbook = ROOT / "data" / dataset / f"{dataset}.xlsx"
    script = f"""
from io import BytesIO
from pathlib import Path
import streamlit as st
from app.app import page_input
from app.timetable_b import page_timetable_b

original = st.file_uploader
st.file_uploader = lambda *args, **kwargs: BytesIO(Path({str(workbook)!r}).read_bytes())
try:
    if {problem!r} == "A":
        page_input()
    else:
        page_timetable_b(Path({str(ROOT / "data")!r}), Path({str(tmp_path / "out")!r}))
finally:
    st.file_uploader = original
"""
    app = AppTest.from_string(script, default_timeout=40).run()
    app.radio[0].set_value("Tải tệp Excel").run()
    assert not app.exception and not app.error
    assert any(message.value == "Dữ liệu hợp lệ để chạy." for message in app.success)
    preview = next(frame.value for frame in app.dataframe if "Nguồn" in frame.value.columns)
    assert len(preview) == count
    assert set(preview["Kết quả"]) == {"Khớp"}
    assert any("Xếp lịch" in button.label or button.key == "b_run_solver" for button in app.button)
    folder = app.session_state[f"excel_{problem}"][2]
    path = folder / "constraints.json"
    path.write_text("{", encoding="utf8")
    app.run()
    assert not app.exception
    assert any("C01" in error.value for error in app.error)
    assert next(b for b in app.button if b.label == "Xếp lịch" or b.key == "b_run_solver").disabled
    next(a for a in app.text_area if a.label == "Sửa nội dung constraints.json").input("[]").run()
    next(b for b in app.button if b.label == "Kiểm tra và lưu").click().run()
    assert not app.exception and not app.error
    assert not next(b for b in app.button if b.label == "Xếp lịch" or b.key == "b_run_solver").disabled


@pytest.mark.parametrize("missing", ["column", "value"])
def test_proctors_require_explicit_approval(tmp_path, missing):
    book = _edited_sample()
    if missing == "column":
        book["lecturers"].delete_cols(2)
    else:
        book["lecturers"]["B2"] = None
    parsed = read_excel(_bytes(book), "A", tmp_path)
    assert not parsed.ok
    assert any(i.sheet == "lecturers" and "is_proctor" in i.column for i in parsed.issues)


def test_b_errors_locate_original_cells(tmp_path):
    book = load_workbook(ROOT / "data/test2/test2.xlsx")
    classes = book["classes"]
    classes["C2"] = None
    classes["E3"] = "NO_SUCH_TEACHER"
    classes.append([cell.value for cell in classes[4]])
    duplicate = classes.max_row
    parsed = read_excel(_bytes(book), "B", tmp_path)
    assert parsed.ok
    result = load_instance_b(str(tmp_path))
    assert not result.ok
    issues = [parsed.loader_message(m) for m in result.messages]
    cells = {(i.row, i.column) for i in issues if i.sheet == "classes"}
    assert {(2, "C (size)"), (3, "E (lecturer_id)"), (duplicate, "A (class_id)")} <= cells


@pytest.mark.parametrize("problem,name,loader", [("A", "exam12", load_instance), ("B", "test2", load_instance_b)])
def test_benchmark_warning_and_source_difference(problem, name, loader, tmp_path):
    book = load_workbook(ROOT / "data" / name / f"{name}.xlsx")
    book.create_sheet("Notes").append(["Not part of the schedule"])
    book["Doi_chieu"]["B2"].value += 2
    parsed = read_excel(_bytes(book), problem, tmp_path)
    assert parsed.ok and any(i.level == "warning" and i.sheet == "Notes" for i in parsed.issues)
    result = loader(str(tmp_path))
    assert result.ok
    rows = source_comparison(result.instance, problem, parsed.reference)
    assert [r["Chênh lệch"] for r in rows if r["Kết quả"] != "Khớp"] == [-2]


def test_simulated_proctors_are_marked_in_schedule_and_download():
    from app.app import export_excel
    from src.schedule import build_schedule

    result = load_instance(str(ROOT / "data/exam12"))
    schedule = build_schedule(result.instance, result.config, result.messages, None, "exam12")
    simulated = schedule["meta"]["simulated_proctors"]
    assert simulated == [f"SIM{i:02d}" for i in range(1, 41)]
    book = load_workbook(BytesIO(export_excel([], simulated)))
    assert book["Dữ liệu mô phỏng"]["A2"].value == "SIM01"
    book.close()


@pytest.mark.parametrize("problem", ["A", "B"])
def test_empty_templates_are_blocked(problem, tmp_path):
    raw = (ROOT / "docs" / f"mau_{problem}.xlsx").read_bytes()
    parsed = read_excel(raw, problem, tmp_path)
    assert not parsed.ok
    assert any(i.sheet == "rooms" and i.row == 2 for i in parsed.issues)
