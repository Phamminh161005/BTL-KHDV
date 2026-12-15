"""Read and write CT05 workbooks using the scheduler's existing CSV schemas."""
from __future__ import annotations

import csv
import datetime as dt
import re
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile

from openpyxl import Workbook, load_workbook
from openpyxl.utils import get_column_letter
from openpyxl.utils.exceptions import InvalidFileException

from src.data_loader import REQUIRED_FILES, SCHEMA
from src.data_loader_b import REQUIRED_FILES_B, SCHEMA_B


def excel_schema(problem):
    if problem == "B":
        return SCHEMA_B, REQUIRED_FILES_B
    # CSV historically defaults a missing flag to true. Excel requires an explicit decision.
    return {**SCHEMA, "lecturers.csv": (["lecturer_id", "is_proctor"], ["lecturer_name"])}, REQUIRED_FILES


def reference_columns(problem):
    return ("class_id", "expected_sessions_per_week") if problem == "B" else (
        "course_id", "expected_enrollments",
    )


def workbook_bytes(problem, sample_dir, *, filled=False, reference=None):
    """Use the toy input for examples, or populate tables when exporting a dataset."""
    schema, required = excel_schema(problem)
    book = Workbook()
    guide = book.active
    guide.title = "Huong_dan"
    guide.append(["Bộ mẫu", f"Bài {problem}"])
    guide.append(["Cột và trang tính", "Giữ tên cột và tên trang tính theo mẫu. Nhập mã có số 0 đầu dưới dạng văn bản."])
    guide.append(["Đối chiếu", "Điền Doi_chieu từ nguồn độc lập. Trang này có thể để trống."])
    guide.append(["Ngày và ca", "Ngày theo YYYY-MM-DD. Ca từ 1 đến 4. Bài B dùng thứ từ 2 đến 7."])
    guide.append(["Sức chứa phòng", "Khai báo seats cho phòng thường và num_computers cho phòng máy. "
                  "Trong bài A có thể khai báo exam_capacity cho sức chứa thi."])
    guide.append(["Ví dụ", "Các dòng ví dụ dưới đây chỉ để tham khảo. Nhập dữ liệu ở các trang riêng."])
    guide.append(["Cán bộ cung cấp", "Các bảng bên dưới. Với bài A, ghi is_proctor = 1 nếu đã duyệt coi thi, 0 nếu không."])
    guide.append(["Hệ thống xếp", "Ca thi, phòng, sinh viên và giám thị từng phòng." if problem == "A" else
                  "Thứ, ca và phòng cho từng buổi của lớp. Giảng viên do cán bộ cung cấp."])
    guide.append(["Trang tính", "Bắt buộc", "Cột bắt buộc", "Cột tùy chọn", "Ví dụ theo thứ tự cột"])
    guide.column_dimensions["A"].width = 25
    guide.column_dimensions["B"].width = 110
    for col in "CDE":
        guide.column_dimensions[col].width = 75
    for name, (columns, optional) in schema.items():
        with_sample = Path(sample_dir) / name
        rows = []
        if with_sample.is_file():
            with with_sample.open(encoding="utf-8-sig", newline="") as stream:
                rows = list(csv.DictReader(stream))
        if filled and not with_sample.is_file():
            continue
        sheet = book.create_sheet(Path(name).stem)
        sheet.append(columns + optional)
        guide.append([sheet.title, "Có" if name in required else "Tùy chọn", ", ".join(columns),
                      ", ".join(optional), " | ".join(rows[0].get(c, "") or "" for c in columns + optional)
                      if rows else ""])
        if filled:
            for number, row in enumerate(rows, 2):
                for pos, key in enumerate(columns + optional, 1):
                    cell = sheet.cell(number, pos, row.get(key, ""))
                    cell.data_type = "s"
        sheet.freeze_panes = "A2"
        for index, column in enumerate(columns + optional, 1):
            sheet.column_dimensions[get_column_letter(index)].width = max(17, len(column) + 3)
    check = book.create_sheet("Doi_chieu")
    check.append(reference_columns(problem))
    for key, count in (reference or {}).items():
        check.append([key, count])
    for key in ("A", "B"):
        check.column_dimensions[key].width = 29
    stream = BytesIO()
    book.save(stream)
    book.close()
    return stream.getvalue()


@dataclass
class ExcelIssue:
    message: str
    sheet: str = ""
    row: int | None = None
    column: str = ""
    level: str = "error"

    def display(self):
        location = self.sheet
        if self.row is not None:
            location += f", dòng {self.row}"
        if self.column:
            location += f", cột {self.column}"
        return f"{location} — {self.message}" if location else self.message


@dataclass
class ExcelInput:
    issues: list[ExcelIssue] = field(default_factory=list)
    reference: dict[str, int] = field(default_factory=dict)
    locations: dict[str, tuple[int, list[str], list[int]]] = field(default_factory=dict)

    @property
    def ok(self):
        return all(issue.level != "error" for issue in self.issues)

    def loader_message(self, message):
        location = self.locations.get(message.file)
        if location is None:
            return ExcelIssue(message.message, message.file or "", message.line, level=message.level)
        header_row, columns, rows = location
        row = message.line or (1 if message.code in ("D02", "D09") else None)
        row = header_row if row == 1 else rows[row - 2] if row and 2 <= row <= len(rows) + 1 else row
        candidates = re.findall(r"'([a-z_]+)'", message.message)
        if not any(c in columns for c in candidates):
            candidates = re.findall(r"\b[a-z]+(?:_[a-z]+)+\b", message.message)
        if message.code == "D05":
            label = message.message.split(" '", 1)[0]
            candidates.extend({"course": ["course_id"], "lecturer": ["lecturer_id", "resource_id"],
                               "room": ["room_id", "resource_id"], "class": ["class_id"]}.get(label, []))
        elif message.code in ("D03", "D07") and "ngày " in message.message.lower():
            candidates.append("date")
        elif message.code == "D04" and message.message.startswith("Trùng ca"):
            candidates.extend(["date", "weekday", "period"])
        elif message.code == "P1":
            candidates.append("duration_min")
        elif message.code == "P8":
            candidates.extend(["student_id", "course_id"])
        found = [f"{get_column_letter(columns.index(c) + 1)} ({c})"
                 for c in dict.fromkeys(candidates) if c in columns]
        return ExcelIssue(message.message, Path(message.file).stem, row, ", ".join(found), message.level)


def _cell_value(value, column):
    if value is None:
        return ""
    if isinstance(value, dt.datetime) and column == "date" and value.time() == dt.time():
        return value.date().isoformat()
    if isinstance(value, dt.date):
        return value.isoformat()
    if isinstance(value, bool):
        return ("1" if value else "0") if column in ("is_proctor", "needs_lab") else str(value)
    return str(value).strip()


def read_excel(content, problem, folder):
    result = ExcelInput()
    try:
        book = load_workbook(BytesIO(content), read_only=True, data_only=False, keep_links=False)
    except (OSError, BadZipFile, InvalidFileException, KeyError, ValueError, ParseError, IndexError, TypeError):
        result.issues.append(ExcelIssue("Không đọc được tệp .xlsx. Hãy tải lại từ mẫu của bài đang chọn."))
        return result

    schema, required = excel_schema(problem)
    sources = {Path(name).stem: name for name in schema}
    try:
        for name in required:
            if Path(name).stem not in book.sheetnames:
                result.issues.append(ExcelIssue("Thiếu trang tính bắt buộc.", Path(name).stem))
        for sheet in book.worksheets:
            if sheet.title == "Huong_dan":
                continue
            filename = sources.get(sheet.title)
            is_reference = sheet.title == "Doi_chieu"
            if not filename and not is_reference:
                result.issues.append(ExcelIssue("Trang tính ngoài mẫu. Dữ liệu ở đây sẽ bị bỏ qua khi xếp lịch.",
                                                sheet.title, level="warning"))
                continue
            # Ignore producer-specific dimensions so data beyond an incorrect declared range is read.
            sheet.reset_dimensions()
            records = enumerate(sheet.iter_rows(), 1)
            header_row, header = next(((i, cells) for i, cells in records if any(c.value is not None for c in cells)),
                                      (1, ()))
            columns = [_cell_value(c.value, "").lower() for c in header]
            while columns and not columns[-1]:
                columns.pop()
            if not columns and filename not in required:
                continue
            input_rows, excel_rows = [], []
            for index, cells in records:
                if not any(c.value is not None and _cell_value(c.value, "") for c in cells):
                    continue
                for col, cell in enumerate(cells):
                    if cell.value is None:
                        continue
                    if col >= len(columns) or not columns[col]:
                        result.issues.append(ExcelIssue("Ô có dữ liệu nhưng cột thiếu tiêu đề.", sheet.title, index,
                                                        get_column_letter(col + 1)))
                    elif cell.data_type in ("f", "e"):
                        result.issues.append(ExcelIssue("Dùng giá trị cố định thay cho công thức hoặc lỗi Excel.",
                                                        sheet.title, index, get_column_letter(col + 1)))
                input_rows.append([_cell_value(cells[c].value, key) if c < len(cells) else ""
                                   for c, key in enumerate(columns)])
                excel_rows.append(index)
            if is_reference:
                _read_reference(result, problem, columns, header_row, input_rows, excel_rows)
            elif filename in required or input_rows:
                if not input_rows:
                    result.issues.append(ExcelIssue("Trang bắt buộc chưa có dòng dữ liệu.", sheet.title,
                                                    header_row + 1))
                if problem == "A" and filename == "lecturers.csv":
                    if "is_proctor" not in columns:
                        result.issues.append(ExcelIssue("Thiếu cột xác nhận giám thị.", sheet.title,
                                                        header_row, "is_proctor"))
                    else:
                        pos = columns.index("is_proctor")
                        for row, line in zip(input_rows, excel_rows):
                            if row[pos] not in ("0", "1"):
                                result.issues.append(ExcelIssue("Xác nhận quyền coi thi bằng 0 hoặc 1.",
                                                    sheet.title, line, f"{get_column_letter(pos+1)} (is_proctor)"))
                result.locations[filename] = header_row, columns, excel_rows
                with (folder / filename).open("w", newline="", encoding="utf-8") as stream:
                    writer = csv.writer(stream)
                    writer.writerow(columns)
                    writer.writerows(input_rows)
    except (OSError, ValueError, TypeError, BadZipFile, ParseError, IndexError, KeyError):
        result.issues.append(ExcelIssue("Không thể đọc hết dữ liệu từ tệp .xlsx. Hãy kiểm tra và lưu lại tệp."))
    finally:
        book.close()
    return result


def _read_reference(result, problem, columns, header_row, rows, excel_rows):
    keys = reference_columns(problem)
    if not rows:
        return
    if any(columns.count(key) != 1 for key in keys):
        result.issues.append(ExcelIssue(f"Cần đúng một cột {keys[0]} và một cột {keys[1]}.",
                                        "Doi_chieu", header_row))
        return
    index_id, index_count = [columns.index(key) for key in keys]
    for row, line in zip(rows, excel_rows):
        key, count = row[index_id], row[index_count]
        if not key or key in result.reference:
            result.issues.append(ExcelIssue("Mã đối chiếu để trống hoặc bị trùng.", "Doi_chieu", line,
                                            get_column_letter(index_id + 1)))
        elif not re.fullmatch(r"[0-9]{1,12}", count):
            result.issues.append(ExcelIssue("Số liệu nguồn phải là số nguyên không âm.", "Doi_chieu", line,
                                            get_column_letter(index_count + 1)))
        else:
            result.reference[key] = int(count)


def source_comparison(instance, problem, reference):
    actual = ({k: v.sessions for k, v in instance.classes.items()} if problem == "B" else
              {k: len(v.students) for k, v in instance.courses.items()})
    return [{"Mã": key, "Đọc được": actual.get(key), "Nguồn": reference.get(key),
             "Chênh lệch": actual[key] - reference[key] if key in actual and key in reference else None,
             "Kết quả": ("Mã không có trong dữ liệu xếp lịch" if key not in actual else
                         "Chưa có số liệu nguồn" if key not in reference else
                         "Khớp" if actual[key] == reference[key] else "Có chênh lệch")}
            for key in sorted(actual.keys() | reference.keys())]
