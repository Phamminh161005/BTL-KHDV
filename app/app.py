"""Giao diện nhập dữ liệu, kiểm tra, cấu hình, xếp lịch thi, so sánh và xếp lại khi sự cố (MANH-2, MANH-3).

Chạy: streamlit run app/app.py

Biến môi trường (dùng cho kiểm thử, để không ghi vào data/ và output/ của repo):
    EXAM_APP_DATA_DIR    thư mục chứa các bộ dữ liệu, mặc định data/
    EXAM_APP_OUTPUT_DIR  thư mục ghi kết quả, mặc định output/
    EXAM_APP_RESULTS_DIR thư mục CSV thực nghiệm, mặc định experiments/results/
"""
import csv
import hashlib
import json
import os
import shutil
import statistics
import sys
import tempfile
from io import BytesIO, StringIO
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# Streamlit prepends app/; resolve the app package before the app.py entrypoint.
if str(ROOT) in sys.path:
    sys.path.remove(str(ROOT))
sys.path.insert(0, str(ROOT))

import streamlit as st
from openpyxl import Workbook
from app.excel_import import excel_input

from experiments.update_report import QUALITY_RATIO, SLA_SECONDS, resch_quality_ok, resch_time_ok
from app.heatmap import show_heatmap
from app.objectives import comparison_controls, objective_weights, show_objective_comparison
from src.config import load_config

DEFAULT_RESULT_PATH = ROOT / "tests" / "reference" / "toy_schedule.json"
DATA_DIR = Path(os.environ.get("EXAM_APP_DATA_DIR", ROOT / "data"))
CONFIGS_DIR = ROOT / "configs"
OUTPUT_DIR = Path(os.environ.get("EXAM_APP_OUTPUT_DIR", ROOT / "output"))

# Giữ DEFAULT_PATH cho khả năng tương thích với test cũ
DEFAULT_PATH = DEFAULT_RESULT_PATH

PERIODS = {
    1: "07:00 - 09:30",
    2: "09:40 - 12:10",
    3: "13:00 - 15:30",
    4: "15:40 - 18:10",
}
STATUS_NOTES = {
    "OPTIMAL": "Đã tìm được lịch tối ưu theo hàm mục tiêu.",
    "FEASIBLE": "Đã có lịch hợp lệ, nhưng chưa chứng minh được tối ưu trong thời gian cho phép.",
    "INPUT_ERROR": "Dữ liệu đầu vào có lỗi; solver chưa chạy. Hãy sửa các lỗi được liệt kê rồi chạy lại.",
    "INFEASIBLE": "Không có lịch thỏa tất cả ràng buộc cứng. Hãy kiểm tra số phòng, ca trống và giám thị.",
    "UNKNOWN": "Hết thời gian nhưng chưa tìm được lịch hợp lệ. Có thể tăng thời gian giải rồi chạy lại.",
}
BASELINE_NOTE = ("Lịch của phương án đối chứng xếp tham lam (src/baseline.py): hợp lệ nhưng không tối ưu hóa; "
                 "dùng để so sánh với lịch CP-SAT ở tab So sánh hai lịch.")


def status_note(schedule):
    """Giải thích trạng thái; lịch của phương án đối chứng có ghi chú riêng (nó không tối ưu hóa, không phải hết giờ)."""
    if str(schedule.get("meta", {}).get("solver", "")).startswith("Baseline") and schedule["status"] == "FEASIBLE":
        return BASELINE_NOTE
    return STATUS_NOTES[schedule["status"]]


PENALTY_NOTES = {
    "A-S1": "Hạn chế sinh viên thi từ hai môn trong một ngày.",
    "A-S2": "Giãn cách các môn thi của cùng sinh viên.",
    "A-S3": "Hạn chế chia một môn ra nhiều phòng.",
    "A-S4": "Hạn chế chỗ trống trong phòng thi.",
    "A-S5": "Chia đều tải coi thi giữa các giám thị.",
    "A-S6": "Hạn chế số lượt thi, tức số đề phải chuẩn bị.",
}
KPI_NOTES = {
    "hard_violations": "Số vi phạm ràng buộc cứng; lịch đúng phải bằng 0.",
    "students_multi_exam_day": "Số sinh viên có ít nhất một ngày bắt đầu từ hai lượt thi.",
    "avg_gap_days": "Khoảng cách ngày giữa các lượt liên tiếp: tính trung bình từng sinh viên rồi trung bình đều trên các sinh viên thi từ hai lượt.",
    "min_gap_days": "Khoảng cách ngày nhỏ nhất giữa hai lượt liên tiếp; cùng ngày tính là 0.",
    "proctor_load_min": "Số ca coi thi ít nhất trên toàn bộ giảng viên; lượt hai ca tính hai ca.",
    "proctor_load_max": "Số ca coi thi nhiều nhất trên toàn bộ giảng viên; lượt hai ca tính hai ca.",
    "proctor_load_range": "Chênh lệch giữa số ca coi thi nhiều nhất và ít nhất.",
    "num_sittings": "Tổng số lượt thi, cũng là số đề cần chuẩn bị.",
    "room_utilization_normal": "Tỷ lệ cặp (phòng thường, ca) được dùng trên các cặp không bận.",
    "room_utilization_lab": "Tỷ lệ cặp (phòng máy, ca) được dùng trên các cặp không bận.",
    "seat_fill_rate": "Tổng (số sinh viên × số ca) chia tổng (sức chứa phòng dùng × số ca).",
    "solve_time_sec": "Thời gian giải tính bằng giây, không gồm thời gian đọc dữ liệu.",
}
REQUIRED_CSV = ["slots.csv", "rooms.csv", "courses.csv", "enrollments.csv", "lecturers.csv"]
OPTIONAL_CSV = ["teaching.csv", "unavailability.csv"]
ALL_CSV = REQUIRED_CSV + OPTIONAL_CSV


# ---------------------------------------------------------------------------
# Hàm tiện ích hiển thị
# ---------------------------------------------------------------------------

def format_value(value, ratio=False):
    if value is None:
        return "Không áp dụng / chưa có"
    return f"{value:.2%}" if ratio else str(value)


def calendar_rows(sittings, slot_filter=None):
    rows = []
    dates = [slot_filter[0]] if slot_filter else sorted({s["date"] for s in sittings})
    for date in dates:
        row = {"Ngày": date}
        for period, hours in PERIODS.items():
            if slot_filter and slot_filter[1] not in (None, period):
                continue
            entries = [
                f"{s['course_id']} - {s['course_name']} | Phòng: "
                + ", ".join(r["room_id"] for r in s["rooms"])
                for s in sittings if s["date"] == date and period in s["periods"]
            ]
            row[f"Ca {period} ({hours})"] = "\n".join(entries) or "—"
        rows.append(row)
    return rows


def room_rows(sittings):
    return [
        {
            "Lượt thi": s["sitting_id"],
            "Mã môn": s["course_id"],
            "Môn": s["course_name"],
            "Ngày": s["date"],
            "Ca": ", ".join(map(str, s["periods"])),
            "Giờ": f"{s['start_time']} - {s['end_time']}",
            "Phòng": r["room_id"],
            "Số SV": r["num_students"],
            "Giám thị": ", ".join(r["proctors"]),
        }
        for s in sittings for r in s["rooms"]
    ]


def export_excel(sittings, simulated_proctors=None):
    workbook = Workbook()
    workbook.remove(workbook.active)
    if simulated_proctors:
        notice = workbook.create_sheet("Dữ liệu mô phỏng")
        notice.column_dimensions["A"].width = 95
        notice.append(["Chỉ dùng thử nghiệm. Các mã sau là giám thị mô phỏng, cần thay trước khi sử dụng."])
        for code in simulated_proctors:
            notice.append([code])
            notice.cell(notice.max_row, 1).data_type = "s"
    summary = room_rows(sittings)
    students = [
        {**row, "Mã sinh viên": student}
        for row, room in zip(summary, (r for s in sittings for r in s["rooms"]))
        for student in room["students"]
    ]
    headers = ["Lượt thi", "Mã môn", "Môn", "Ngày", "Ca", "Giờ", "Phòng", "Số SV", "Giám thị"]
    for name, rows, columns in (
        ("Lịch tổng", summary, headers),
        ("Sinh viên theo phòng", students, headers + ["Mã sinh viên"]),
    ):
        sheet = workbook.create_sheet(name)
        sheet.append(columns)
        for row in rows:
            sheet.append([row[column] for column in columns])
        # Giữ mã có số 0 đầu và không diễn giải dữ liệu JSON thành công thức Excel.
        for cells in sheet.iter_rows():
            for cell in cells:
                if isinstance(cell.value, str):
                    cell.data_type = "s"
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions
        for column in sheet.columns:
            sheet.column_dimensions[column[0].column_letter].width = min(
                55, max(len(str(cell.value or "")) for cell in column) + 2
            )
    output = BytesIO()
    workbook.save(output)
    return output.getvalue()


# ---------------------------------------------------------------------------
# Phần 1: Nhập dữ liệu, kiểm tra, cấu hình, chạy xếp lịch
# ---------------------------------------------------------------------------

def _available_datasets():
    """Liệt kê dữ liệu A, không nhận bộ lịch tuần B chỉ vì dùng chung rooms.csv."""
    datasets = []
    if DATA_DIR.is_dir():
        for d in sorted(DATA_DIR.iterdir()):
            if d.is_dir() and (d / "slots.csv").is_file() and not (d / "week_slots.csv").is_file():
                datasets.append(d.name)
    return datasets


def _save_uploaded_files(uploaded_files):
    """Lưu file tải lên vào thư mục tạm, trả về đường dẫn thư mục.

    Streamlit chạy lại toàn bộ trang sau mỗi thao tác, nên thư mục tạm được dùng lại khi các file tải lên không
    đổi, và thư mục cũ bị xóa khi người dùng tải bộ file khác.
    """
    digest = hashlib.sha256()
    for uploaded in sorted(uploaded_files, key=lambda f: f.name):
        digest.update(uploaded.name.encode("utf-8"))
        digest.update(uploaded.getvalue())
    key = digest.hexdigest()
    previous = st.session_state.get("upload_dir")
    if st.session_state.get("upload_key") == key and previous and os.path.isdir(previous):
        return previous
    if previous:
        shutil.rmtree(previous, ignore_errors=True)
    tmp = tempfile.mkdtemp(prefix="exam_upload_")
    for uploaded in uploaded_files:
        target = os.path.join(tmp, uploaded.name)
        with open(target, "wb") as f:
            f.write(uploaded.getvalue())
    st.session_state["upload_key"] = key
    st.session_state["upload_dir"] = tmp
    return tmp


def _show_messages_from_load(messages):
    """Hiện thông báo theo mức error/warning/info kèm tên file và số dòng."""
    for level, label, display in (
        ("error", "Lỗi", st.error),
        ("warning", "Cảnh báo", st.warning),
        ("info", "Thông tin", st.info),
    ):
        level_msgs = [m for m in messages if m.level == level]
        if level_msgs:
            st.markdown(f"**{label} ({len(level_msgs)})**")
        for m in level_msgs:
            location = m.file or ""
            if m.line is not None:
                location += f", dòng {m.line}"
            display(f"[{m.code}] {m.message}" + (f" ({location})" if location else ""))


def _show_data_preview(load_result):
    """Hiện xem trước dữ liệu: thống kê và bảng môn thi, bảng phòng."""
    instance = load_result.instance
    if instance is None:
        return

    # Thống kê tổng quan
    num_courses = len(instance.courses)
    num_rooms = len(instance.rooms)
    all_students = set()
    for c in instance.courses.values():
        all_students |= c.students
    num_students = len(all_students)
    num_slots = len(instance.slots)
    num_proctors = len(instance.proctors)

    st.subheader("Xem trước dữ liệu")
    cols = st.columns(5)
    cols[0].metric("Số môn", num_courses)
    cols[1].metric("Số phòng", num_rooms)
    cols[2].metric("Số sinh viên", num_students)
    cols[3].metric("Số ca", num_slots)
    cols[4].metric("Số giám thị", num_proctors)

    with st.expander("Chi tiết môn thi và phòng"):
        # Bảng môn thi
        st.markdown("Bảng môn thi")
        course_data = []
        for c in instance.courses.values():
            course_data.append({
                "Mã môn": c.course_id,
                "Tên môn": c.name,
                "Hình thức": "Thi viết" if c.exam_type == "written" else "Thi máy",
                "Thời lượng (phút)": c.duration_min,
                "Số SV": len(c.students),
                "Số lượt tối đa": c.max_sittings,
            })
        st.dataframe(course_data, hide_index=True, width="stretch")

        # Bảng phòng
        st.markdown("Bảng phòng")
        room_data = []
        for r in instance.rooms.values():
            room_data.append({
                "Mã phòng": r.room_id,
                "Tên phòng": r.name,
                "Loại": "Phòng thường" if r.room_type == "normal" else "Phòng máy",
                "Sức chứa khi thi": r.exam_capacity,
            })
        st.dataframe(room_data, hide_index=True, width="stretch")


def _config_form():
    """Trả về cấu hình, cờ hợp lệ và cấu hình mặc định dùng cho các preset."""
    st.subheader("Mục tiêu và thời gian xếp lịch")
    # Giá trị mặc định lấy từ configs/default.json (khóa thiếu được điền theo src.config.DEFAULT_CONFIG)
    config_file = CONFIGS_DIR / "default.json"
    defaults = load_config(str(config_file) if config_file.exists() else None, [])

    valid = True
    cfg = {}

    col1, col2 = st.columns(2)
    with col1:
        time_limit = st.number_input(
            "time_limit_sec (giới hạn thời gian giải, giây)",
            min_value=1, value=defaults["time_limit_sec"], step=10,
            help="Số dương. Với chiến lược two_phase là tổng thời gian cả hai pha.",
        )
        cfg["time_limit_sec"] = time_limit

    with st.expander("Thiết lập giám thị và thuật toán"):
        forbid = st.checkbox(
            "forbid_own_course (cấm coi thi môn mình dạy)",
            value=defaults["forbid_own_course"],
            help="Bật ràng buộc A-H10: giám thị không được coi thi môn mình dạy.",
        )
        cfg["forbid_own_course"] = forbid

        strategies = ["auto", "single", "two_phase", "lns"]
        default_strategy = defaults["strategy"] if defaults["strategy"] in strategies else "auto"
        cfg["strategy"] = st.selectbox(
            "strategy (chiến lược giải CP-SAT)", strategies, index=strategies.index(default_strategy),
            key="cfg_strategy",
            help="auto: từ 15 môn trở lên giải hai pha, ít hơn giải một lần. lns: tìm kiếm lân cận lớn, lặp lại việc "
                 "mở lại một nhóm môn và giải bằng CP-SAT (model_spec A.7). PuLP luôn giải một lần.",
        )
        seeds_text = st.text_input(
            "seeds (chạy nhiều seed, giữ lời giải tốt nhất)", value="", key="cfg_seeds",
            placeholder="ví dụ: 0 1 2 — để trống: chạy một lần",
            help="Thời gian giải được chia đều cho các seed; dừng sớm nếu một seed đã chứng minh tối ưu.",
        )
        warm = st.checkbox(
            "Khởi động ấm từ lịch tham lam", value=defaults.get("warm_start") == "baseline", key="cfg_warm",
            help="Dùng lịch của phương án tham lam (src/baseline.py) làm điểm xuất phát cho CP-SAT; kết quả không "
                 "bao giờ kém lịch tham lam (model_spec A.7).",
        )
        cfg["warm_start"] = "baseline" if warm else None
        cfg["seeds"] = None
        if seeds_text.strip():
            try:
                seeds = [int(v) for v in seeds_text.replace(",", " ").split()]
                if any(v < 0 for v in seeds):
                    raise ValueError
                cfg["seeds"] = seeds
            except ValueError:
                st.error("seeds phải là các số nguyên ≥ 0, cách nhau bởi dấu cách hoặc dấu phẩy.")
                valid = False

    with col2:
        cfg["weights"] = objective_weights("A", defaults, PENALTY_NOTES)

    # Các giá trị cố định lấy mặc định
    for key in ["num_workers", "random_seed", "proctors_per_room",
                 "written_capacity_ratio", "default_max_sittings_computer"]:
        cfg[key] = defaults[key]

    return cfg, valid, defaults


def _write_temp_config(cfg):
    """Ghi cấu hình ra file tạm và trả về đường dẫn."""
    tmp = tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False, encoding="utf-8")
    json.dump(cfg, tmp, ensure_ascii=False)
    tmp.close()
    return tmp.name


def page_input():
    """Trang nhập dữ liệu và chạy xếp lịch."""
    st.header("Chọn dữ liệu lịch thi")
    source = st.radio(
        "Nguồn dữ liệu",
        ["Bộ dữ liệu có sẵn", "Tải lên file CSV", "Tải tệp Excel"],
        horizontal=True,
    )

    data_dir = None
    dataset_name = None
    excel_result = None

    if source == "Bộ dữ liệu có sẵn":
        datasets = _available_datasets()
        if not datasets:
            st.warning("Không tìm thấy bộ dữ liệu nào trong thư mục data/.")
            return
        dataset_name = st.selectbox("Chọn bộ dữ liệu", datasets,
                                    index=datasets.index("toy") if "toy" in datasets else 0)
        if dataset_name:
            data_dir = str(DATA_DIR / dataset_name)
    elif source == "Tải lên file CSV":
        uploaded_files = st.file_uploader(
            "Chọn các file CSV",
            type=["csv"],
            accept_multiple_files=True,
            help=f"Bắt buộc: {', '.join(REQUIRED_CSV)}. Tùy chọn: {', '.join(OPTIONAL_CSV)}.",
        )
        if uploaded_files:
            data_dir = _save_uploaded_files(uploaded_files)
            dataset_name = "upload"
        else:
            st.info(f"Vui lòng tải lên ít nhất các file: {', '.join(REQUIRED_CSV)}")
            return
    else:
        selected = excel_input("A", DATA_DIR, str(CONFIGS_DIR / "default.json"))
        if selected is None:
            return
        folder, excel_result = selected
        data_dir, dataset_name = str(folder), folder.name

    if data_dir is None:
        return

    # Bước 2: Kiểm tra dữ liệu
    st.subheader("Kiểm tra dữ liệu")
    from src.data_loader import load_instance
    config_path = str(CONFIGS_DIR / "default.json")
    if not os.path.exists(config_path):
        config_path = None
    load_result = excel_result or load_instance(data_dir, config_path, with_constraints=False)

    if excel_result is None:
        _show_messages_from_load(load_result.messages)

    has_error = any(m.level == "error" for m in load_result.messages)
    if has_error:
        st.error("Dữ liệu có lỗi. Hãy sửa các lỗi trên rồi thử lại.")

    # Bước 3: Xem trước dữ liệu
    _show_data_preview(load_result)

    # Bước 4: Cấu hình
    cfg, config_valid, defaults = _config_form()

    # Bước 4b: Chọn solver
    with st.expander("Chọn bộ giải"):
        solver_choice = st.radio(
            "Solver",
            ["CP-SAT (mặc định)", "PuLP", "Xếp tham lam (đối chứng)"],
            horizontal=True,
            help="CP-SAT (Google OR-Tools) là solver chính. PuLP (CBC) là solver đối chứng: chậm hơn nhiều, "
                 "chỉ hỗ trợ chiến lược single và thường không giải được bộ medium trong giới hạn thời gian. "
                 "Xếp tham lam (src/baseline.py) không tối ưu, dùng để so sánh: lưu ra baseline.json, rồi so với "
                 "schedule.json của CP-SAT ở tab So sánh hai lịch.",
        )
    solver = ("cp-sat" if solver_choice.startswith("CP-SAT")
              else "pulp" if solver_choice == "PuLP" else "baseline")
    if solver == "pulp" and (cfg.get("strategy") in ("two_phase", "lns") or cfg.get("seeds")):
        st.caption("PuLP chỉ giải một lần với một seed: bỏ qua lựa chọn two_phase/lns và seeds.")
    if solver == "pulp":
        cfg = dict(cfg, strategy="single", seeds=None, warm_start=None)

    # Bước 4c: Ràng buộc bổ sung (CT1, CT4), lưu vào constraints.json của bộ dữ liệu
    from app.constraints_ui import constraints_section
    last = st.session_state.get("schedule_result") if st.session_state.get("run_data_dir") == data_dir else None
    rules_valid = constraints_section(data_dir, "A", "cc_a", config_path=config_path, last_result=last, solver=solver)

    # Bước 5: Nút xếp lịch
    # Bật forbid_own_course mà thiếu teaching.csv thì bộ đọc dữ liệu sẽ báo lỗi D11 khi chạy: chặn ngay từ đây.
    missing_teaching = cfg["forbid_own_course"] and not os.path.exists(os.path.join(data_dir, "teaching.csv"))
    if missing_teaching:
        st.error("Đã bật forbid_own_course nhưng bộ dữ liệu không có teaching.csv (lỗi D11). "
                 "Hãy bổ sung teaching.csv hoặc tắt tùy chọn này.")
    can_run = rules_valid and load_result.ok and config_valid and not missing_teaching
    run_clicked = st.button("Xếp lịch", disabled=not can_run, type="primary")
    comparison = comparison_controls(data_dir, cfg, defaults, problem="A", solver=solver,
                                     output_dir=(Path(data_dir).parent if excel_result else OUTPUT_DIR / dataset_name) / "objectives_a",
                                     enabled=can_run)
    if comparison:
        st.session_state["objective_pair_A"] = comparison
        st.session_state["open_objectives_A"] = True
        st.rerun()

    if not config_valid:
        st.info("Cấu hình không hợp lệ. Hãy kiểm tra lại các giá trị.")

    if run_clicked:
        config_path_tmp = _write_temp_config(cfg)
        out_name = "baseline.json" if solver == "baseline" else "schedule.json"   # không ghi đè lịch ILP
        out_path = os.path.join(str(OUTPUT_DIR / dataset_name), out_name)
        if excel_result is not None:
            out_path = str(Path(data_dir).parent / out_name)

        try:
            with st.spinner("Đang xếp lịch, vui lòng chờ..."):
                from src.run import run
                schedule = run(data_dir=data_dir, config_path=config_path_tmp, out_path=out_path, solver=solver)
        except NotImplementedError as e:
            # Ví dụ: PuLP chỉ hỗ trợ chiến lược single
            st.error(f"Lựa chọn này chưa được hỗ trợ: {e}. Hãy đổi solver hoặc chiến lược rồi chạy lại.")
            return
        finally:
            os.unlink(config_path_tmp)

        st.session_state["schedule_result"] = schedule
        st.session_state["schedule_path"] = out_path
        st.session_state["run_summary"] = _run_summary(schedule, out_path)
        st.session_state["run_data_dir"] = data_dir
        # Vẽ lại cả trang để thông báo kết quả và tab "2. Xem kết quả" dùng đúng lịch vừa xếp.
        st.rerun()

    # Chỉ nhắc lại kết quả khi bộ dữ liệu đang chọn đúng là bộ vừa chạy
    if "run_summary" in st.session_state and st.session_state.get("run_data_dir") == data_dir:
        kind, text = st.session_state["run_summary"]
        {"success": st.success, "warning": st.warning, "error": st.error}[kind](text)
        if st.session_state.get("schedule_result"):
            def open_result():
                st.session_state["a_workflow"] = "2. Xem kết quả"

            st.button("Xem kết quả vừa chạy", on_click=open_result, key="a_open_latest")


def _run_summary(schedule, out_path):
    """Thông báo sau khi chạy, theo đúng trạng thái kết quả: trả về (loại thông báo, nội dung)."""
    status = schedule["status"]
    violations = schedule.get("violations") or []
    where = f"Kết quả lưu tại {out_path}; xem chi tiết ở tab \"2. Xem kết quả\"."
    if status in ("OPTIMAL", "FEASIBLE") and not violations:
        kind = "success" if status == "OPTIMAL" else "warning"
        return kind, f"Đã xếp xong ({status}). {status_note(schedule)} {where}"
    if violations:
        return "error", f"Lịch tìm được có {len(violations)} vi phạm ràng buộc cứng, không được dùng. {where}"
    errors = [m["message"] for m in schedule.get("messages", []) if m.get("level") == "error"]
    reason = (" Nguyên nhân: " + "; ".join(errors[:3])) if errors else ""
    return "error", f"Không xếp được lịch ({status}). {STATUS_NOTES[status]}{reason} {where}"


# ---------------------------------------------------------------------------
# Phần 2: Xem kết quả (giống MANH-1)
# ---------------------------------------------------------------------------

def show_messages(schedule):
    st.subheader("Thông báo và vi phạm")
    for level, label, display in (
        ("error", "Lỗi", st.error),
        ("warning", "Cảnh báo", st.warning),
        ("info", "Thông tin", st.info),
    ):
        messages = [m for m in schedule.get("messages", []) if m.get("level") == level]
        if messages:
            st.markdown(f"**{label} ({len(messages)})**")
        for message in messages:
            location = message.get("file") or ""
            if message.get("line") is not None:
                location += f", dòng {message['line']}"
            display(f"[{message.get('code', level)}] {message.get('message', '')}"
                    + (f" ({location})" if location else ""))
    violations = schedule.get("violations", [])
    if violations:
        st.error(f"PHÁT HIỆN {len(violations)} VI PHẠM RÀNG BUỘC CỨNG — không sử dụng lịch trước khi sửa lỗi.")
        for violation in violations:
            st.error(f"[{violation.get('code', '')}] {violation.get('message', '')}")
            if violation.get("refs"):
                st.json(violation["refs"])
    elif not schedule.get("messages"):
        st.info("Không có thông báo hoặc vi phạm được ghi trong file.")


def _show_schedule_heatmap(schedule, data_dir):
    from src.data_loader import load_instance
    from src.reschedule import apply_incidents
    from src.validator import validate

    meta = schedule.get("meta") or {}
    dataset = meta.get("dataset")
    source = Path(data_dir) if data_dir else DATA_DIR / dataset if dataset in _available_datasets() else None
    if source is None:
        st.caption("Bản đồ nhiệt cần dữ liệu CSV gốc tương ứng với lịch.")
        return None
    config_path = _write_temp_config(meta.get("config") or {})
    try:
        loaded = load_instance(str(source), config_path, with_constraints=False)
    finally:
        os.unlink(config_path)
    if not loaded.ok or loaded.config["problem"] != "A":
        st.caption("Không đọc được dữ liệu CSV gốc để tính bản đồ nhiệt.")
        return None
    incidents = (schedule.get("reschedule") or {}).get("incidents", [])
    if incidents:
        apply_incidents(loaded.instance, incidents, loaded.messages)
        if any(message.level == "error" for message in loaded.messages):
            st.caption("Không áp dụng được dữ liệu sự cố để tính bản đồ nhiệt.")
            return None
    violations = schedule.get("violations", []) + validate(loaded.instance, schedule, loaded.config)
    return show_heatmap(loaded.instance, {**schedule, "violations": violations}, problem="A")


def show_schedule(schedule, data_dir=None):
    """Hiển thị kết quả lịch thi (các màn hình MANH-1)."""
    status = schedule["status"]
    cols = st.columns(4)
    cols[0].metric("Trạng thái", status, help=status_note(schedule))
    cols[1].metric("Lượt thi", len(schedule["sittings"]) if schedule.get("sittings") else "—")
    cols[2].metric("Sinh viên thi dồn", format_value((schedule.get("kpi") or {}).get("students_multi_exam_day")), help="Số sinh viên có ít nhất hai môn thi trong cùng một ngày.")
    cols[3].metric("Thời gian giải (giây)", format_value(schedule.get("solve_time_sec")), help=KPI_NOTES["solve_time_sec"])
    (st.success if status == "OPTIMAL" else st.info if status == "FEASIBLE" else st.error)(status_note(schedule))
    messages = schedule.get("messages") or []
    needs_attention = bool(schedule.get("violations")) or any(m.get("level") in ("error", "warning") for m in messages)
    with st.expander("Chi tiết kiểm tra lịch", expanded=needs_attention):
        show_messages(schedule)
    if status not in ("OPTIMAL", "FEASIBLE"):
        return

    selected_slot = None
    if schedule.get("sittings"):
        try:
            selected_slot = _show_schedule_heatmap(schedule, data_dir)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            st.warning(f"Không tính được bản đồ nhiệt: {exc}")
    sittings = schedule.get("sittings") or []
    if not sittings:
        st.info("File không có lượt thi để hiển thị.")
        return
    sittings = sorted(sittings, key=lambda s: (s["date"], s["start_period"], s["course_id"]))
    rows = room_rows(sittings)
    calendar, rooms, students, proctors = st.tabs(["Lịch ngày × ca", "Theo phòng", "Sinh viên", "Giám thị"])
    with calendar:
        st.subheader("Lịch ngày × ca")
        st.caption("Lượt thi hai ca xuất hiện ở cả hai ô. Giờ hiển thị là khung giữ phòng, không phải giờ nộp bài.")
        st.dataframe(calendar_rows(sittings, selected_slot), hide_index=True, width="stretch", row_height=140)
    with rooms:
        room_id = st.selectbox("Chọn phòng", sorted({row["Phòng"] for row in rows}))
        if room_id is not None:
            st.dataframe([row for row in rows if row["Phòng"] == room_id], hide_index=True, width="stretch")
    with students:
        student_id = st.text_input("Mã sinh viên").strip()
        if student_id:
            matches = [row for row, room in zip(rows, (r for s in sittings for r in s["rooms"])) if student_id in room["students"]]
            if matches:
                st.dataframe(matches, hide_index=True, width="stretch")
            else:
                st.info("Không tìm thấy lịch thi của sinh viên này trong file.")
    with proctors:
        lecturer = st.selectbox("Chọn giảng viên", sorted({g for s in sittings for r in s["rooms"] for g in r["proctors"]}))
        if lecturer is not None:
            matches = [row for row, room in zip(rows, (r for s in sittings for r in s["rooms"])) if lecturer in room["proctors"]]
            st.dataframe(matches, hide_index=True, width="stretch")
        st.caption("File kết quả chỉ có mã giảng viên được phân công, không có tên hoặc danh sách giảng viên không được phân công.")
    simulated = (schedule.get("meta") or {}).get("simulated_proctors")
    st.download_button("Xuất Excel", data=export_excel(sittings, simulated), file_name="lich_thi.xlsx",
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    with st.expander("Chỉ số chất lượng và điểm phạt"):
        st.write(f"Điểm mục tiêu **{format_value(schedule.get('objective'))}** · Cận dưới **{format_value(schedule.get('best_bound'))}**")
        st.subheader("Điểm phạt A-S1 đến A-S6")
        penalties = schedule.get("penalties") or {}
        st.caption("Điểm phạt chưa nhân trọng số; không phải phần đóng góp trực tiếp vào giá trị mục tiêu.")
        st.dataframe([{"Chỉ số": key, "Giá trị": format_value(penalties.get(key)), "Ghi chú": note}
                      for key, note in PENALTY_NOTES.items()], hide_index=True, width="stretch")
        st.subheader("Toàn bộ KPI")
        kpi = schedule.get("kpi") or {}
        st.dataframe([{"Chỉ số": key, "Giá trị": format_value(kpi.get(key), key in ("room_utilization_normal", "room_utilization_lab", "seat_fill_rate")), "Ghi chú": note}
                      for key, note in KPI_NOTES.items()], hide_index=True, width="stretch")
        st.caption("Không áp dụng / chưa có: giá trị null hoặc thiếu trong file; không được coi là 0.")

    from app.constraints_ui import results_section
    results_section(schedule)


def page_view():
    """Trang xem file kết quả (giữ chức năng gốc MANH-1)."""
    st.header("Xem kết quả")

    # Xem từ session state nếu vừa chạy xong; nút "Mở file khác" quay lại chế độ chọn file
    if "schedule_result" in st.session_state:
        st.info(f"Đang hiển thị kết quả vừa chạy ({st.session_state.get('schedule_path', '')}).")
        if st.button("Mở file khác", key="close_latest_result"):
            for key in ("schedule_result", "schedule_path", "run_summary", "run_data_dir"):
                st.session_state.pop(key, None)
            st.rerun()
        show_schedule(st.session_state["schedule_result"], st.session_state.get("run_data_dir"))
        return

    uploaded = st.file_uploader("Tải file kết quả schedule.json", type=["json"])
    path = st.text_input("Đường dẫn file kết quả", str(DEFAULT_RESULT_PATH))
    st.caption("File tải lên được ưu tiên; nếu chưa tải, mở đường dẫn trên (mặc định là bộ toy).")
    try:
        content = uploaded.getvalue() if uploaded is not None else Path(path).read_bytes()
        schedule = json.loads(content.decode("utf-8-sig"))
        if not isinstance(schedule, dict) or schedule.get("status") not in STATUS_NOTES:
            raise ValueError("Thiếu trạng thái hợp lệ theo schema mục 7.")
        if not isinstance(schedule.get("messages", []), list) or not isinstance(schedule.get("violations", []), list):
            raise ValueError("messages và violations phải là mảng.")
        if any(not isinstance(item, dict) for key in ("messages", "violations") for item in schedule.get(key, [])):
            raise ValueError("Mỗi thông báo và vi phạm phải là một đối tượng.")
        meta = schedule.get("meta") or {}
        if ("constraints" in meta or schedule.get("custom_constraints")) and schedule["status"] in ("OPTIMAL", "FEASIBLE"):
            from src.saved_constraints import recheck
            name = meta.get("dataset")
            if name in _available_datasets():
                folder = DATA_DIR / name
            elif name == "upload_excel" and "excel_A" in st.session_state:
                folder = st.session_state["excel_A"][2]
            elif st.session_state.get("upload_dir") and name == Path(st.session_state["upload_dir"]).name:
                folder = Path(st.session_state["upload_dir"])
            else:
                raise ValueError("Cần mở đúng bộ dữ liệu gốc để kiểm tra lịch có ràng buộc bổ sung.")
            if meta.get("problem") != "A" or not isinstance(meta.get("config"), dict):
                raise ValueError("Thiếu cấu hình gốc của bài A.")
            config_file = _write_temp_config(meta["config"])
            try:
                loaded = load_instance(str(folder), config_file, with_constraints=False)
            finally:
                os.unlink(config_file)
            if not loaded.ok:
                raise ValueError("Không đọc được dữ liệu gốc của lịch.")
            errors = recheck(loaded.instance, schedule, "A")
            if errors:
                st.error("Lịch vi phạm ràng buộc cứng của lần chạy đã lưu.")
                st.dataframe(errors, hide_index=True)
                return
    except (OSError, UnicodeError, ValueError, TypeError, KeyError, AttributeError) as exc:
        st.error(f"Không đọc được file kết quả: {exc}")
        return

    show_schedule(schedule)


# ---------------------------------------------------------------------------
# Phần 3: So sánh hai lịch (MANH-3)
# ---------------------------------------------------------------------------

def _parse_schedule(raw, label):
    """Đọc nội dung một file lịch thi; trả về dict, hoặc None kèm thông báo lỗi."""
    try:
        schedule = json.loads(raw.decode("utf-8-sig"))
        if not isinstance(schedule, dict) or schedule.get("status") not in STATUS_NOTES:
            raise ValueError("Thiếu trạng thái hợp lệ.")
        return schedule
    except (UnicodeError, ValueError, json.JSONDecodeError) as exc:
        st.error(f"Không đọc được {label}: {exc}")
        return None


def _load_schedule_file(label, key):
    """Đọc file schedule.json từ file tải lên hoặc đường dẫn, trả về dict hoặc None."""
    uploaded = st.file_uploader(f"Tải {label}", type=["json"], key=f"cmp_upload_{key}")
    default_path = str(DEFAULT_RESULT_PATH) if key == "a" else ""
    path = st.text_input(f"Đường dẫn {label}", value=default_path, key=f"cmp_path_{key}")
    if uploaded is not None:
        return _parse_schedule(uploaded.getvalue(), label)
    if not path:
        return None
    try:
        raw = Path(path).read_bytes()
    except OSError as exc:
        st.error(f"Không đọc được {label}: {exc}")
        return None
    return _parse_schedule(raw, label)


# Các file lịch mà app ghi vào output/<bộ dữ liệu>/
SAVED_SCHEDULES = {
    "schedule.json": "Lịch tối ưu ILP (schedule.json)",
    "baseline.json": "Lịch xếp tham lam (baseline.json)",
    "reschedule.json": "Lịch sau khi xếp lại (reschedule.json)",
}


def _saved_schedules():
    """{bộ dữ liệu: [các file lịch đã chạy]} trong thư mục output/."""
    found = {}
    if OUTPUT_DIR.is_dir():
        for folder in sorted(p for p in OUTPUT_DIR.iterdir() if p.is_dir()):
            files = [name for name in SAVED_SCHEDULES if (folder / name).is_file()]
            if files:
                found[folder.name] = files
    return found


CHANGE_LABELS = {"time": "Dời ca", "rooms": "Đổi phòng", "proctors": "Đổi giám thị",
                 "students": "Đổi sinh viên", "removed": "Đã xóa", "added": "Thêm mới"}


def _describe(view):
    """Mô tả ngắn một lượt thi trong bảng thay đổi: ngày, ca, phòng và giám thị."""
    if view is None:
        return "—"
    proctors = "; ".join(f"{room}: {', '.join(gs)}" for room, gs in view["proctors"].items())
    return f"{view['date']} ca {view['start_period']}, phòng {', '.join(view['rooms'])} (giám thị {proctors})"


def compare_schedules(old, new):
    """So sánh hai lịch thi bằng src.reschedule.diff_schedules (data_schema mục 7.6).

    Các lượt được ghép theo môn chứ không theo sitting_id, nên lượt bị dời sang ca khác hiện là "Dời ca".
    Sinh viên và giám thị bị ảnh hưởng được đếm theo từng người: chỉ đổi giám thị thì không sinh viên nào bị ảnh hưởng.
    Trả về (các dòng của bảng thay đổi, tóm tắt).
    """
    from src.reschedule import diff_schedules
    changes, summary = diff_schedules(old, new)
    rows = [{
        "Mã môn": ch["course_id"],
        "Thay đổi": ", ".join(CHANGE_LABELS[k] for k in ch["kinds"]),
        "Cũ": _describe(ch["old"]),
        "Mới": _describe(ch["new"]),
        "Sinh viên bị ảnh hưởng": ch["students_affected"],
    } for ch in changes]
    return rows, summary


def _show_comparison(old, new):
    """Hiển thị so sánh KPI, điểm phạt và các lượt thay đổi giữa hai lịch."""
    # Bảng KPI cạnh nhau
    st.subheader("So sánh KPI")
    old_kpi = old.get("kpi") or {}
    new_kpi = new.get("kpi") or {}
    ratio_keys = ("room_utilization_normal", "room_utilization_lab", "seat_fill_rate")
    kpi_rows = []
    for key, note in KPI_NOTES.items():
        ov = old_kpi.get(key)
        nv = new_kpi.get(key)
        is_ratio = key in ratio_keys
        diff = ""
        if ov is not None and nv is not None:
            d = nv - ov
            diff = f"{d:+.2%}" if is_ratio else f"{d:+g}"
        kpi_rows.append({
            "Chỉ số": key,
            "Lịch A": format_value(ov, is_ratio),
            "Lịch B": format_value(nv, is_ratio),
            "Chênh lệch": diff,
        })
    st.dataframe(kpi_rows, hide_index=True, width="stretch")

    # Bảng điểm phạt cạnh nhau
    st.subheader("So sánh điểm phạt")
    old_pen = old.get("penalties") or {}
    new_pen = new.get("penalties") or {}
    pen_rows = []
    for key, note in PENALTY_NOTES.items():
        ov = old_pen.get(key)
        nv = new_pen.get(key)
        diff = ""
        if ov is not None and nv is not None:
            d = nv - ov
            diff = f"{d:+g}"
        pen_rows.append({
            "Chỉ số": key,
            "Lịch A": format_value(ov),
            "Lịch B": format_value(nv),
            "Chênh lệch": diff,
            "Ghi chú": note,
        })
    st.dataframe(pen_rows, hide_index=True, width="stretch")

    _show_sitting_changes(old, new)


def _show_sitting_changes(old, new):
    st.subheader("Các lượt thi thay đổi")
    changed, summary = compare_schedules(old, new)
    if not changed:
        st.info("Không có lượt thi nào thay đổi giữa hai lịch.")
    else:
        cols = st.columns(4)
        cols[0].metric("Số lượt thay đổi", summary["sittings_changed"])
        cols[1].metric("Số lượt dời ca", summary["sittings_moved"])
        cols[2].metric("Số sinh viên bị ảnh hưởng", summary["students_affected"],
                       help="Sinh viên có ngày, ca hoặc phòng thi bị đổi")
        cols[3].metric("Số giám thị bị ảnh hưởng", summary["proctors_affected"],
                       help="Giám thị có danh sách ca coi thi bị đổi")
        st.dataframe(changed, hide_index=True, width="stretch")
        st.caption("Lượt của cùng một môn được ghép theo ca bắt đầu, rồi theo số sinh viên chung. "
                   "Cột \"Sinh viên bị ảnh hưởng\" của từng lượt có thể đếm trùng một sinh viên chuyển giữa hai lượt; "
                   "số tổng ở trên không trùng lặp.")


def page_compare():
    """Trang so sánh hai lịch thi."""
    st.header("So sánh hai lịch")

    st.caption("Đặt hai lịch cạnh nhau, ví dụ lịch ILP (Lịch A) với lịch xếp tham lam (Lịch B). "
               "Cột chênh lệch âm nghĩa là Lịch B nhỏ hơn Lịch A.")
    saved = _saved_schedules()
    comparison = st.session_state.get("objective_pair_A")
    comparison_label = "Hai mục tiêu vừa chạy"
    modes = ([comparison_label] if comparison else []) + (["Chọn từ kết quả đã chạy"] if saved else []) + ["Tải file hoặc nhập đường dẫn"]
    if st.session_state.pop("open_objectives_A_mode", False):
        st.session_state["cmp_mode"] = comparison_label
    mode = st.radio("Cách chọn lịch", modes, horizontal=True, key="cmp_mode")
    if mode == comparison_label:
        show_objective_comparison(comparison, problem="A", kpi_notes=KPI_NOTES, penalty_notes=PENALTY_NOTES,
                                  ratios={"room_utilization_normal", "room_utilization_lab", "seat_fill_rate"})
        _, (sched_a, sched_b) = comparison
        if all(s["status"] in ("OPTIMAL", "FEASIBLE") and not s["violations"] for s in (sched_a, sched_b)):
            _show_sitting_changes(sched_a, sched_b)
        return
    if mode == "Chọn từ kết quả đã chạy":
        dataset = st.selectbox("Bộ dữ liệu đã chạy", list(saved), key="cmp_saved_dataset")
        files = saved[dataset]
        col1, col2 = st.columns(2)
        file_a = col1.selectbox("Lịch A", files, index=0, format_func=SAVED_SCHEDULES.get,
                                key=f"cmp_saved_a_{dataset}")
        default_b = files.index("baseline.json") if "baseline.json" in files else len(files) - 1
        file_b = col2.selectbox("Lịch B", files, index=default_b, format_func=SAVED_SCHEDULES.get,
                                key=f"cmp_saved_b_{dataset}")
        if len(files) < 2:
            st.info("Bộ này mới có một lịch. Ở tab \"1. Nhập dữ liệu và xếp lịch\", chọn solver "
                    "\"Xếp tham lam (đối chứng)\" rồi bấm Xếp lịch để có lịch đối chứng.")
        sched_a = _parse_schedule((OUTPUT_DIR / dataset / file_a).read_bytes(), "lịch A")
        sched_b = _parse_schedule((OUTPUT_DIR / dataset / file_b).read_bytes(), "lịch B")
    else:
        col1, col2 = st.columns(2)
        with col1:
            st.subheader("Lịch A")
            sched_a = _load_schedule_file("lịch A", "a")
        with col2:
            st.subheader("Lịch B")
            sched_b = _load_schedule_file("lịch B", "b")

    if sched_a is None or sched_b is None:
        st.info("Vui lòng chọn cả hai file lịch để so sánh.")
        return

    _show_comparison(sched_a, sched_b)


# ---------------------------------------------------------------------------
# Phần 4: Sự cố và xếp lại (MANH-3)
# ---------------------------------------------------------------------------

def page_incident():
    """Trang khai báo sự cố và xếp lại lịch."""
    st.header("Sự cố và xếp lại")

    # Bước 1: Chọn bộ dữ liệu và lịch gốc
    st.subheader("Chọn dữ liệu và lịch gốc")
    datasets = _available_datasets()
    if not datasets:
        st.warning("Không tìm thấy bộ dữ liệu nào trong thư mục data/.")
        return
    dataset_name = st.selectbox("Bộ dữ liệu", datasets, key="incident_dataset",
                                index=datasets.index("toy") if "toy" in datasets else 0)
    data_dir = str(DATA_DIR / dataset_name)

    base_upload = st.file_uploader("Tải lịch gốc (schedule.json)", type=["json"], key="incident_base_upload")
    default_base = OUTPUT_DIR / dataset_name / "schedule.json"
    if not default_base.exists() and dataset_name == "toy":
        default_base = DEFAULT_RESULT_PATH     # bộ toy chưa chạy lần nào: dùng kết quả tham chiếu
    base_path = st.text_input("Đường dẫn lịch gốc", str(default_base), key="incident_base_path")
    try:
        if base_upload is not None:
            base_raw = base_upload.getvalue()
        elif base_path:
            base_raw = Path(base_path).read_bytes()
        else:
            st.info("Vui lòng chọn file lịch gốc.")
            return
        base_schedule = json.loads(base_raw.decode("utf-8-sig"))
        if base_schedule.get("status") not in ("OPTIMAL", "FEASIBLE"):
            st.error("Lịch gốc phải có trạng thái OPTIMAL hoặc FEASIBLE.")
            return
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        st.error(f"Không đọc được lịch gốc: {exc}")
        return

    sittings = base_schedule.get("sittings", [])
    if not sittings:
        st.error("Lịch gốc không có lượt thi nào.")
        return

    # Thu thập danh sách phòng, giảng viên, ngày từ bộ dữ liệu và lịch gốc
    from src.data_loader import load_instance
    config_path = str(CONFIGS_DIR / "default.json") if (CONFIGS_DIR / "default.json").exists() else None
    load_res = load_instance(data_dir, config_path, with_constraints=False)
    if load_res.instance:
        all_rooms = sorted(load_res.instance.rooms.keys())
        all_proctors = sorted(load_res.instance.proctors.keys())
        all_dates = sorted({d.isoformat() for d in load_res.instance.days})
    else:
        all_rooms = sorted({r["room_id"] for s in sittings for r in s["rooms"]})
        all_proctors = sorted({p for s in sittings for r in s["rooms"] for p in r.get("proctors", [])})
        all_dates = sorted({s["date"] for s in sittings})

    # Bước 2: Khai báo sự cố
    st.subheader("Khai báo sự cố")
    num_incidents = st.number_input("Số sự cố", min_value=1, max_value=20, value=1, step=1, key="num_incidents")

    incidents = []
    valid_incidents = True
    for i in range(int(num_incidents)):
        st.markdown(f"Sự cố {i + 1}")
        c1, c2, c3, c4 = st.columns(4)
        with c1:
            rtype_label = st.selectbox("Loại", ["Phòng", "Giảng viên"], key=f"inc_rtype_{i}")
        with c2:
            target_ids = all_rooms if rtype_label == "Phòng" else all_proctors
            rid = st.selectbox("Đối tượng", target_ids, key=f"inc_rid_{i}")
        with c3:
            date = st.selectbox("Ngày", all_dates, key=f"inc_date_{i}")
        with c4:
            period_choice = st.selectbox("Ca", ["Cả ngày", "Ca 1", "Ca 2", "Ca 3", "Ca 4"], key=f"inc_period_{i}")

        if rid and date:
            period = None if period_choice == "Cả ngày" else int(period_choice[-1])
            incidents.append({
                "resource_type": "room" if rtype_label == "Phòng" else "lecturer",
                "resource_id": rid,
                "date": date,
                "period": period,
            })

    if not incidents:
        valid_incidents = False

    # Bước 3: Xếp lại
    can_reschedule = valid_incidents and len(incidents) > 0
    resched_clicked = st.button("Xếp lại", disabled=not can_reschedule, type="primary", key="btn_reschedule")

    if resched_clicked:
        from src.reschedule import reschedule

        # Lịch gốc có thể là file tải lên nên luôn ghi ra file tạm để truyền đường dẫn
        base_tmp = tempfile.NamedTemporaryFile(mode="wb", suffix=".json", delete=False)
        base_tmp.write(base_raw)
        base_tmp.close()
        out_path = str(OUTPUT_DIR / dataset_name / "reschedule.json")
        try:
            with st.spinner("Đang xếp lại lịch, vui lòng chờ..."):
                new_schedule = reschedule(data_dir=data_dir, base_schedule_path=base_tmp.name, incidents=incidents,
                                          config_path=config_path, out_path=out_path)
        finally:
            os.unlink(base_tmp.name)
        # Giữ kết quả trong session để không mất khi người dùng thao tác tiếp trên trang
        st.session_state["incident_result"] = {"data_dir": data_dir, "base": base_schedule, "new": new_schedule,
                                               "incidents": incidents, "out_path": out_path}

    # Chỉ hiện kết quả khi bộ dữ liệu, lịch gốc và sự cố đang chọn đúng là của lần xếp lại đó
    result = st.session_state.get("incident_result")
    if result is None or (result["data_dir"], result["base"], result["incidents"]) != (data_dir, base_schedule, incidents):
        return
    new_schedule = result["new"]
    kind, text = _reschedule_summary(new_schedule, result["out_path"])
    {"success": st.success, "warning": st.warning, "error": st.error}[kind](text)
    if new_schedule["status"] not in ("OPTIMAL", "FEASIBLE"):
        show_messages(new_schedule)     # lỗi sự cố (I01, I03) hoặc chẩn đoán vô nghiệm (N01–N05)
        return
    _show_comparison(result["base"], new_schedule)


def _reschedule_summary(schedule, out_path):
    """Thông báo sau khi xếp lại, theo đúng trạng thái kết quả: trả về (loại thông báo, nội dung)."""
    status = schedule["status"]
    violations = schedule.get("violations") or []
    where = f"Kết quả lưu tại {out_path}."
    if status in ("OPTIMAL", "FEASIBLE") and not violations:
        s = (schedule.get("reschedule") or {}).get("summary") or {}
        text = (f"Đã xếp lại xong ({status}) trong {schedule.get('solve_time_sec')} giây: "
                f"{s.get('sittings_changed', 0)} lượt thay đổi, trong đó {s.get('sittings_moved', 0)} lượt dời ca; "
                f"{s.get('students_affected', 0)} sinh viên và {s.get('proctors_affected', 0)} giám thị bị ảnh hưởng. "
                f"{where}")
        return ("success" if status == "OPTIMAL" else "warning"), text
    if violations:
        return "error", f"Lịch xếp lại có {len(violations)} vi phạm ràng buộc cứng, không được dùng. {where}"
    errors = [m["message"] for m in schedule.get("messages", []) if m.get("level") == "error"]
    reason = (" Nguyên nhân: " + "; ".join(errors[:3]) + ".") if errors else ""
    if any(m.get("code", "").startswith("N") for m in schedule.get("messages", [])):
        reason += " Xem kết quả chẩn đoán (mã N) bên dưới."
    return "error", f"Không xếp lại được ({status}). {STATUS_NOTES[status]}{reason} {where}"


# ---------------------------------------------------------------------------
# Kết quả thực nghiệm
# ---------------------------------------------------------------------------

RESULT_COLUMNS = {
    "perf.csv": "dataset,solver,strategy,seed,time_limit_sec,status,objective,best_bound,gap,solve_time_sec,violations,num_sittings,students_multi_exam_day,proctor_load_range".split(","),
    "reschedule.csv": "dataset,scenario,incidents,status,objective_before,objective_after,solve_time_sec,total_time_sec,sittings_changed,sittings_moved,students_affected,proctors_affected,violations".split(","),
    "sensitivity.csv": "experiment,parameter,value,dataset,strategy,seed,status,objective,A-S1,A-S2,A-S3,A-S4,A-S5,A-S6,students_multi_exam_day,avg_gap_days,proctor_load_range,num_sittings,seat_fill_rate,solve_time_sec,sittings_moved,students_affected,change_cost,A-R1,A-R2,A-R3,A-R4".split(","),
}
PENALTY_COLUMNS = ["A-S1", "A-S2", "A-S3", "A-S4", "A-S5", "A-S6"]
WEIGHT_KPI_LABELS = {
    "students_multi_exam_day": "SV thi từ 2 môn trong một ngày",
    "avg_gap_days": "Khoảng cách trung bình giữa hai môn (ngày)",
    "proctor_load_range": "Chênh lệch số buổi coi thi",
    "num_sittings": "Số ca thi",
    "seat_fill_rate": "Tỷ lệ lấp chỗ",
    "solve_time_sec": "Thời gian giải (giây)",
}
# Các thí nghiệm độ nhạy không có biểu đồ riêng: hiện bảng với những cột có ý nghĩa cho từng thí nghiệm.
OTHER_EXPERIMENTS = {
    "noise": ("Nhiễu theo seed (cùng trọng số mặc định)", ["seed", "status", "objective", *PENALTY_COLUMNS, "solve_time_sec"]),
    "param": ("Đổi tham số cấu hình", ["parameter", "value", "seed", "status", "objective", *PENALTY_COLUMNS, "solve_time_sec"]),
    "time_limit": ("Tăng giới hạn thời gian", ["value", "seed", "status", "objective", *PENALTY_COLUMNS, "solve_time_sec"]),
    "reschedule_weight": ("Trọng số chi phí thay đổi khi xếp lại", ["parameter", "value", "status", "objective", "change_cost", "A-R1", "A-R2", "A-R3", "A-R4", "sittings_moved", "students_affected"]),
}


def _read_experiment(filename):
    path = Path(os.environ.get("EXAM_APP_RESULTS_DIR", ROOT / "experiments" / "results")) / filename
    try:
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            missing = set(RESULT_COLUMNS[filename]) - set(reader.fieldnames or [])
            if missing:
                raise ValueError(f"thiếu cột: {', '.join(sorted(missing))}")
            return list(reader)
    except FileNotFoundError:
        st.info(f"Chưa có {filename} trong {path.parent}. Chạy thực nghiệm để tạo file này.")
    except (OSError, UnicodeError, csv.Error, ValueError) as exc:
        st.warning(f"Không đọc được {filename}: {exc}")
    return None


def _number(row, column):
    # Dòng CSV thiếu ô thì DictReader trả về None: coi như ô trống.
    value = (row.get(column) or "").strip()
    return float(value) if value else None


def _csv_download(rows, columns, filename, key):
    buffer = StringIO()
    writer = csv.DictWriter(buffer, fieldnames=columns, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    st.download_button("Tải bảng CSV", buffer.getvalue().encode("utf-8-sig"),
                       file_name=filename, mime="text/csv", key=key)


def _experiment_table(rows, columns, filename, key):
    st.dataframe([{column: row.get(column, "") for column in columns} for row in rows],
                 hide_index=True, width="stretch")
    _csv_download(rows, columns, filename, key)


def _hit_time_limit(row):
    """Lời giải FEASIBLE mà thời gian giải đạt ít nhất 75% giới hạn: solver dừng vì hết giờ. Ngưỡng 75% để tính cả
    two_phase, vốn dừng ở khoảng 80% giới hạn (pha 1 dùng tối đa 80% thời gian)."""
    time, limit = _number(row, "solve_time_sec"), _number(row, "time_limit_sec")
    return row["status"].upper() == "FEASIBLE" and None not in (time, limit) and time >= 0.75 * limit


def _perf_results():
    st.subheader("Hiệu năng giải lịch")
    rows = _read_experiment("perf.csv")
    if rows is None:
        return
    datasets = sorted({row["dataset"] for row in rows})
    if not datasets:
        st.info("perf.csv chưa có dòng dữ liệu.")
        return
    selected = st.selectbox("Bộ dữ liệu hiệu năng", ["Tất cả"] + datasets, key="perf_dataset")
    rows = [row for row in rows if selected == "Tất cả" or row["dataset"] == selected]
    try:
        groups, timed_out = {}, set()
        for row in rows:
            if row["status"].upper() not in ("OPTIMAL", "FEASIBLE"):
                continue
            time = _number(row, "solve_time_sec")
            if time is not None:
                key = (row["dataset"], row["solver"], row["strategy"])
                groups.setdefault(key, []).append(time)
                if _hit_time_limit(row):
                    timed_out.add(key)
        chart = [{"Bộ dữ liệu": ds, "Cách giải": f"{solver} / {strategy}",
                  "Giây (trung bình seed)": statistics.mean(times)}
                 for (ds, solver, strategy), times in sorted(groups.items())]
        if chart:
            st.bar_chart(chart, x="Bộ dữ liệu", y="Giây (trung bình seed)", color="Cách giải")
            if timed_out:
                names = ", ".join(f"{ds} {solver}/{strategy}" for ds, solver, strategy in sorted(timed_out))
                st.caption(f"Chạm giới hạn thời gian (dừng vì hết giờ, không phải giải xong): {names}. "
                           "two_phase dừng ở khoảng 80% giới hạn vì pha 1 dùng tối đa 80% thời gian.")
        else:
            st.info("Không có thời gian giải hợp lệ để vẽ biểu đồ.")
        columns = ["dataset", "solver", "strategy", "seed", "time_limit_sec", "status", "objective",
                   "best_bound", "gap", "solve_time_sec"]
        st.caption("Mục tiêu, cận dưới và gap theo từng seed; chỉ thời gian giải của lịch hợp lệ được tính trung bình.")
        _experiment_table(rows, columns, "perf-hien-thi.csv", "download_perf")
    except (ValueError, TypeError) as exc:
        st.warning(f"Dữ liệu perf.csv không hợp lệ: {exc}")


def _reschedule_results():
    st.subheader("Thời gian xếp lại")
    rows = _read_experiment("reschedule.csv")
    if rows is None:
        return
    try:
        chart = [{"Kịch bản": f"{row['dataset']} / {row['scenario']}",
                  "Tổng thời gian (giây)": _number(row, "total_time_sec")}
                 for row in rows if _number(row, "total_time_sec") is not None]
        if chart:
            st.vega_lite_chart({"data": {"values": chart}, "layer": [
                {"mark": "bar", "encoding": {"x": {"field": "Kịch bản", "type": "nominal", "sort": None},
                                               "y": {"field": "Tổng thời gian (giây)", "type": "quantitative"}}},
                {"mark": {"type": "rule", "color": "#c0392b", "strokeDash": [6, 4]},
                 "encoding": {"y": {"datum": 60}}}
            ]}, width="stretch")
            st.caption(f"Đường đỏ: KPI xếp lại dưới {SLA_SECONDS} giây.")
        else:
            st.info("Không có thời gian xếp lại để vẽ biểu đồ.")
        # Cùng tiêu chí với experiments/update_report.py: đạt thời gian và đạt chất lượng được xét riêng.
        shown = []
        for row in rows:
            before, after = _number(row, "objective_before"), _number(row, "objective_after")
            increase = f"{(after - before) / before:+.1%}" if before and after is not None else ""
            shown.append({**row, "Z tăng": increase,
                          "Đạt thời gian": "Đạt" if resch_time_ok(row) else "Không",
                          "Đạt chất lượng": "Đạt" if resch_quality_ok(row) else "Không"})
        st.caption(f"Đạt chất lượng: lịch mới hợp lệ và Z không tăng quá {QUALITY_RATIO - 1:.0%} so với lịch cũ.")
        _experiment_table(shown, ["dataset", "scenario", "status", "objective_before", "objective_after", "Z tăng",
                                  "total_time_sec", "sittings_changed", "sittings_moved", "students_affected",
                                  "proctors_affected", "Đạt thời gian", "Đạt chất lượng"],
                          "reschedule-hien-thi.csv", "download_reschedule")
    except (ValueError, TypeError) as exc:
        st.warning(f"Dữ liệu reschedule.csv không hợp lệ: {exc}")


def _sensitivity_results():
    st.subheader("Độ nhạy trọng số")
    rows = _read_experiment("sensitivity.csv")
    if rows is None:
        return
    datasets = sorted({row["dataset"] for row in rows})
    if not datasets:
        st.info("sensitivity.csv chưa có dòng dữ liệu.")
        return
    selected = st.selectbox("Bộ dữ liệu độ nhạy", datasets, key="sensitivity_dataset")
    rows = [row for row in rows if row["dataset"] == selected]
    try:
        _tradeoff_chart([row for row in rows if row["experiment"] == "tradeoff"])
        _weight_charts(rows)
        _other_experiments(rows)
    except (ValueError, TypeError) as exc:
        st.warning(f"Dữ liệu sensitivity.csv không hợp lệ: {exc}")


def _tradeoff_chart(tradeoff):
    # Mỗi seed là một đường riêng, nối các điểm theo thứ tự trọng số A-S6 tăng dần (không trộn các seed).
    points = [{"P1": _number(row, "A-S1"), "P6": _number(row, "A-S6"), "Seed": row.get("seed") or "0",
               "Trọng số A-S6": _number(row, "value")} for row in tradeoff]
    points = sorted((p for p in points if None not in (p["P1"], p["P6"], p["Trọng số A-S6"])),
                    key=lambda p: (p["Seed"], p["Trọng số A-S6"]))
    st.markdown("#### Đánh đổi P1 - P6")
    if points:
        encoding = {"x": {"field": "P1", "type": "quantitative"},
                    "y": {"field": "P6", "type": "quantitative"},
                    "color": {"field": "Seed", "type": "nominal"}}
        st.vega_lite_chart({"data": {"values": points}, "layer": [
            {"mark": {"type": "line", "point": True}, "encoding": {
                **encoding, "order": {"field": "Trọng số A-S6", "type": "quantitative"},
                "tooltip": [{"field": "Seed"}, {"field": "Trọng số A-S6"}, {"field": "P1"}, {"field": "P6"}]}},
            {"mark": {"type": "text", "dy": -12}, "encoding": {**encoding, "text": {"field": "Trọng số A-S6"}}}
        ]}, width="stretch")
        st.caption("Nhãn trên điểm là trọng số A-S6; mỗi màu là một seed.")
    else:
        st.info("Không có điểm tradeoff P1/P6 để vẽ biểu đồ.")
    _experiment_table(tradeoff, RESULT_COLUMNS["sensitivity.csv"], "tradeoff-hien-thi.csv", "download_tradeoff")


def _weight_charts(rows):
    st.markdown("#### Thay đổi hệ số nhân")
    weights = sorted({row["parameter"] for row in rows if row["experiment"] == "weight"})
    if not weights:
        st.info("Không có thực nghiệm weight để vẽ biểu đồ.")
        return
    weight = st.selectbox("Trọng số cần xem", weights, key="sensitivity_weight")
    chosen = [row for row in rows if row["experiment"] == "weight" and row["parameter"] == weight]
    # Hệ số 1 (trọng số mặc định) không chạy lại: lấy dòng noise cùng seed 0 làm điểm gốc.
    baseline = [dict(row, value="1") for row in rows
                if row["experiment"] == "noise" and (row.get("seed") or "0") == "0"][:1]
    kpis = ["students_multi_exam_day", "avg_gap_days", "proctor_load_range", "num_sittings", "seat_fill_rate"]
    plotted = [{"Hệ số nhân": _number(row, "value"),
                **{column: _number(row, column) for column in PENALTY_COLUMNS + kpis + ["solve_time_sec"]}}
               for row in chosen + baseline]
    plotted.sort(key=lambda row: row["Hệ số nhân"] if row["Hệ số nhân"] is not None else float("inf"))
    if plotted and all(row["Hệ số nhân"] is not None for row in plotted):
        st.caption("Điểm phạt (chưa nhân trọng số)" + ("; hệ số 1 lấy từ thí nghiệm noise seed 0" if baseline else ""))
        st.line_chart(plotted, x="Hệ số nhân", y=PENALTY_COLUMNS)
        # Mỗi KPI một biểu đồ nhỏ: các KPI có thang đo rất khác nhau (số ca ~30, tỷ lệ lấp chỗ ~0,8).
        st.caption("Các KPI theo hệ số nhân (mỗi KPI một thang đo riêng)")
        grid = st.columns(3)
        for index, column in enumerate(kpis + ["solve_time_sec"]):
            with grid[index % 3]:
                st.caption(WEIGHT_KPI_LABELS[column])
                st.line_chart(plotted, x="Hệ số nhân", y=column, height=180)
    table = sorted(chosen + baseline, key=lambda row: _number(row, "value") or 0.0)
    st.caption("Bảng không có cột objective: với hệ số nhỏ hơn 1 các trọng số khác được nhân lên để giữ số nguyên "
               "(experiments/sensitivity.py), nên Z giữa các dòng không so sánh trực tiếp được. "
               "Hãy so điểm phạt A-S1 đến A-S6.")
    _experiment_table(table, [c for c in RESULT_COLUMNS["sensitivity.csv"] if c != "objective"],
                      "weight-hien-thi.csv", "download_weight")


def _other_experiments(rows):
    present = [name for name in OTHER_EXPERIMENTS if any(row["experiment"] == name for row in rows)]
    if not present:
        return
    st.markdown("#### Các thí nghiệm khác")
    name = st.selectbox("Thí nghiệm", present, format_func=lambda n: f"{n}: {OTHER_EXPERIMENTS[n][0]}",
                        key="sensitivity_other")
    _experiment_table([row for row in rows if row["experiment"] == name], OTHER_EXPERIMENTS[name][1],
                      f"{name}-hien-thi.csv", f"download_{name}")
    st.caption("Kết luận của từng thí nghiệm: experiments/README.md, mục 7.")


def page_experiments():
    _perf_results()
    st.divider()
    _reschedule_results()
    st.divider()
    _sensitivity_results()


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    st.set_page_config(page_title="Xếp lịch phòng thi và phòng máy", layout="wide")
    st.title("Hệ thống xếp lịch phòng thi và phòng máy")
    st.caption("Chọn Lịch thi để xếp môn thi theo ngày, hoặc Lịch học tuần để phân lớp vào phòng theo từng ca.")

    from app.timetable_b import page_analysis_b, page_incident_b, page_objective_comparison_b, page_timetable_b
    from app.experiments_b import page_experiments_b

    part_a, part_b, part_exp = st.tabs([
        "A. Lịch thi",
        "B. Lịch học tuần (phòng máy)",
        "Thực nghiệm",
    ])
    with part_a:
        if st.session_state.pop("open_objectives_A", False):
            st.session_state["a_workflow"] = "3. So sánh hai lịch"
            st.session_state["open_objectives_A_mode"] = True
        tab_input, tab_view, tab_compare, tab_incident = st.tabs([
            "1. Nhập dữ liệu và xếp lịch",
            "2. Xem kết quả",
            "3. So sánh hai lịch",
            "4. Sự cố và xếp lại",
        ], key="a_workflow", on_change="rerun")
        with tab_input:
            page_input()
        with tab_view:
            page_view()
        with tab_compare:
            page_compare()
        with tab_incident:
            page_incident()
    with part_b:
        if st.session_state.pop("open_objectives_B", False):
            st.session_state["b_workflow"] = "4. So sánh hai lịch B"
        tab_week_b, tab_analysis_b, tab_incident_b, tab_compare_b = st.tabs([
            "1. Xếp và xem lịch học tuần",
            "2. Phân tích phòng máy",
            "3. Sự cố và xếp lại B",
            "4. So sánh hai lịch B",
        ], key="b_workflow", on_change="rerun")
        with tab_week_b:
            page_timetable_b(DATA_DIR, OUTPUT_DIR)
        with tab_analysis_b:
            page_analysis_b(DATA_DIR)
        with tab_incident_b:
            page_incident_b(DATA_DIR, OUTPUT_DIR)
        with tab_compare_b:
            page_objective_comparison_b()
    with part_exp:
        tab_exp_a, tab_exp_b = st.tabs([
            "Thực nghiệm bài A",
            "Thực nghiệm bài B",
        ])
        with tab_exp_a:
            page_experiments()
        with tab_exp_b:
            page_experiments_b(Path(os.environ.get("EXAM_APP_RESULTS_DIR", ROOT / "experiments" / "results")))

if __name__ == "__main__":
    main()
