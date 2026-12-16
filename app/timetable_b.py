"""Giao diện bài toán B: tab 1 Xếp và xem lịch học tuần (chạy solver, xem lịch, KPI, xuất Excel), tab 2 Phân tích phòng máy và tab 3 Sự cố và xếp lại B (khai báo
sự cố, xếp lại theo model_spec B.9, so sánh hai lịch)."""
import copy
import hashlib
import json
import os
import shutil
import tempfile
from io import BytesIO
from pathlib import Path

import streamlit as st
from openpyxl import Workbook
from app.excel_import import excel_input

from app.heatmap import show_heatmap
from app.objectives import comparison_controls, objective_weights, show_objective_comparison
from src.config import load_config
from src.data_loader_b import load_instance_b, read_problem_b
from src.kpi_b import compute_kpi
from src import service_analysis as sa
from src.validator_b import validate_b

ROOT = Path(__file__).resolve().parents[1]
REFERENCE = ROOT / "tests" / "reference" / "toy_timetable.json"
PERIODS = {1: "07:00 - 09:30", 2: "09:40 - 12:10", 3: "13:00 - 15:30", 4: "15:40 - 18:10"}
KPI_NOTES_B = {
    "hard_violations": "Số vi phạm cứng; chỉ sử dụng lịch khi bằng 0.",
    "room_utilization_normal": "Mức khai thác phòng thường trên các ca không bận.",
    "room_utilization_lab": "Mức khai thác phòng máy cả tuần; đối chiếu mục tiêu 60-85%.",
    "lab_peak_utilization": "Mức tải phòng máy cao nhất theo ca, giúp nhận biết nút thắt.",
    "slots_without_lab_reserve": "Số ca vượt ngưỡng dự phòng, khó ứng phó sự cố phòng máy.",
    "seat_fill_rate": "Tổng sĩ số / tổng sức chứa các buổi; phản ánh mức lãng phí chỗ.",
    "preference_violations": "Số buổi vào ca giảng viên không muốn dạy.",
    "classes_same_day": "Số lớp có ngày học từ hai buổi; phản ánh mức dồn lịch.",
    "group_max_sessions_per_day": "Tải học bắt buộc lớn nhất của một nhóm trong ngày.",
    "solve_time_sec": "Thời gian solver; không phải thời gian đọc và hiển thị.",
}
RATIOS = {"room_utilization_normal", "room_utilization_lab", "lab_peak_utilization", "seat_fill_rate"}
PENALTY_NOTES_B = {
    "B-S1": "Tổng chỗ trống của các buổi học.",
    "B-S2": "Số buổi vào ca giảng viên muốn tránh.",
    "B-S3": "Số buổi vượt một buổi mỗi lớp trong ngày.",
    "B-S4": "Tổng số phòng máy dùng vượt mức dự phòng theo ca.",
}


def datasets_b(data_dir):
    return sorted(d.name for d in data_dir.iterdir()
                  if d.is_dir() and (d / "week_slots.csv").is_file() and (d / "classes.csv").is_file()) if data_dir.is_dir() else []


def read_timetable(path):
    with Path(path).open(encoding="utf-8-sig") as stream:
        result = json.load(stream)
    if not isinstance(result, dict) or not isinstance(result.get("meta"), dict) or result["meta"].get("problem") != "B":
        raise ValueError("Cần kết quả bài toán B (meta.problem = B).")
    if result.get("status") not in ("OPTIMAL", "FEASIBLE"):
        return result
    sessions = result.get("sessions")
    if not isinstance(sessions, list):
        raise ValueError("Thiếu mảng sessions.")
    ids = set()
    for s in sessions:
        if not isinstance(s, dict) or any(k not in s for k in ("session_id", "class_id", "room_id", "weekday", "period")):
            raise ValueError("Buổi học thiếu mã lớp, phòng, ca hoặc session_id.")
        if any(not isinstance(s[k], str) for k in ("class_id", "room_id")):
            raise ValueError("Mã lớp và mã phòng phải là chuỗi.")
        if type(s["weekday"]) is not int or type(s["period"]) is not int:
            raise ValueError("weekday và period phải là số nguyên.")
        if not isinstance(s["session_id"], str) or s["session_id"] in ids:
            raise ValueError("session_id phải là chuỗi duy nhất.")
        ids.add(s["session_id"])
    return result


def canonical_sessions(instance, timetable):
    rows = []
    for raw in timetable["sessions"]:
        cls = instance.classes[raw["class_id"]]
        room = instance.rooms[raw["room_id"]]
        rows.append({**raw, "class_name": cls.name, "course_id": cls.course_id,
                     "needs_lab": cls.needs_lab, "size": cls.size, "room_capacity": room.capacity,
                     "lecturer_id": cls.lecturer_id, "groups": sorted(cls.groups)})
    return sorted(rows, key=lambda s: (s["weekday"], s["period"], s["room_id"], s["class_id"]))


def weekly_rows(sessions, slots, slot_filter=None):
    days = [slot_filter[0]] if slot_filter else sorted({d for d, _ in slots})
    return [{"Thứ": f"Thứ {day}", **{
        f"Ca {period} ({hours})": "\n".join(
            f"{s['class_id']} | {s['room_id']} | {s['lecturer_id']}"
            for s in sessions if s["weekday"] == day and s["period"] == period
        ) or ("—" if (day, period) in slots else "Không có ca")
        for period, hours in PERIODS.items() if not slot_filter or period == slot_filter[1]}}
        for day in days]


def export_excel_b(sessions, slots, kpi):
    workbook = Workbook()
    workbook.remove(workbook.active)
    detail = [{**s, "groups": ", ".join(s["groups"])} for s in sessions]
    for name, rows, headers in (
        ("Lich tuan", weekly_rows(sessions, slots), ["Thứ", *[f"Ca {p} ({h})" for p, h in PERIODS.items()]]),
        ("Buoi hoc", detail, ["session_id", "class_id", "class_name", "weekday", "period", "room_id", "lecturer_id", "groups", "size", "room_capacity"]),
        ("KPI toan lich", [{"KPI": k, "Giá trị": v, "Ý nghĩa": KPI_NOTES_B[k]} for k, v in kpi.items()], ["KPI", "Giá trị", "Ý nghĩa"]),
    ):
        sheet = workbook.create_sheet(name)
        sheet.append(headers)
        for row in rows:
            sheet.append([row.get(h) for h in headers])
        for cells in sheet:
            for cell in cells:
                if isinstance(cell.value, str):
                    cell.data_type = "s"
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions
    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def compare_timetables(old, new):
    """Bảng các buổi bị đổi giữa hai lịch, dùng đúng quy tắc ghép của src.reschedule_b.diff_timetables
    (data_schema mục 9.11): buổi cùng ca ghép trước, phần còn lại ghép theo thứ tự thời gian."""
    from src.reschedule_b import diff_timetables

    describe = lambda view: f"Thứ {view['weekday']} ca {view['period']} / {view['room_id']}" if view else "—"
    changes, _ = diff_timetables(old, new)
    return [{"Lớp": ch["class_id"], "Thay đổi": ", ".join(ch["kinds"]), "Lịch cũ": describe(ch["old"]),
             "Lịch mới": describe(ch["new"])} for ch in changes]


SOURCES = ["Kết quả đã lưu", "Tải CSV lên", "Mẫu toy_b tham chiếu", "Tải tệp Excel"]
UPLOAD_NAME = "upload_b"
FILES_B = "week_slots.csv, rooms.csv, lecturers.csv, classes.csv (bắt buộc); class_groups.csv, " \
          "week_unavailability.csv, preferences.csv (tùy chọn)"


def run_solver_b(folder, out_path, config):
    """Chạy quy trình bài B và ghi timetable.json."""
    from src.run import run

    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "config.json"
        path.write_text(json.dumps(config), encoding="utf-8")
        return run(str(folder), str(path), str(out_path), problem="B")


def _save_uploads_b(files):
    """Lưu các CSV tải lên vào <thư mục tạm>/upload_b, trả về (thư mục, khóa của bộ file).

    Streamlit chạy lại cả trang sau mỗi thao tác, nên dùng lại thư mục khi bộ file không đổi và xóa thư mục cũ khi
    người dùng tải bộ khác (như _save_uploaded_files của bài A). Tên thư mục con là upload_b để meta.dataset của
    kết quả khớp với tên đang hiển thị."""
    digest = hashlib.sha256()
    for f in sorted(files, key=lambda f: f.name):
        digest.update(f.name.encode("utf-8"))
        digest.update(f.getvalue())
    key = digest.hexdigest()
    previous = st.session_state.get("b_upload_dir")
    if st.session_state.get("b_upload_key") == key and previous and os.path.isdir(previous):
        return Path(previous), key
    if previous:
        shutil.rmtree(Path(previous).parent, ignore_errors=True)
    folder = Path(tempfile.mkdtemp(prefix="timetable_upload_")) / UPLOAD_NAME
    folder.mkdir()
    for f in files:
        (folder / f.name).write_bytes(f.getvalue())
    st.session_state["b_upload_key"] = key
    st.session_state["b_upload_dir"] = str(folder)
    return folder, key


def _show_load_messages(messages):
    for level, show in (("error", st.error), ("warning", st.warning)):
        for m in messages:
            if m.level == level:
                where = f" ({m.file}" + (f", dòng {m.line}" if m.line else "") + ")" if m.file else ""
                show(f"{m.code}{where}: {m.message}")


def _run_button(folder, dataset, saved, config, disabled=False):
    """Nút chạy solver; trả về True nếu vừa chạy xong."""
    if not st.button(f"Chạy xếp lịch B cho {dataset} (CP-SAT)", key="b_run_solver", disabled=disabled):
        return False
    with st.spinner("Đang giải..."):
        try:
            result = run_solver_b(folder, saved, config)
        except (OSError, ValueError) as exc:
            st.error(f"Không chạy được: {exc}")
            return False
    st.session_state["b_last_result"] = (str(folder), result)
    summary = (f"Trạng thái: {result['status']}, mục tiêu {result['objective']}, {len(result['sessions'])} buổi, "
               f"{result['solve_time_sec']:.2f} giây. Kết quả lưu ở {saved}.")
    if result["status"] in ("FEASIBLE", "OPTIMAL") and not result.get("violations"):
        st.success(summary)
    else:
        st.warning(summary)
    for m in result["messages"]:
        if m["level"] in ("error", "warning") or m["code"].startswith(("N", "X")):
            st.warning(f"{m['code']}: {m['message']}")
    return True


def page_timetable_b(data_dir, output_dir):
    config_path = ROOT / "configs" / "problem_b.json"
    defaults = load_config(str(config_path) if config_path.is_file() else None, [])
    st.header("Xếp lịch học theo tuần")
    source = st.radio("Nguồn lịch B", SOURCES, key="b_source", horizontal=True)
    st.session_state.pop("b_active", None)
    if source == "Tải tệp Excel":
        selected = excel_input("B", data_dir, str(ROOT / "configs" / "problem_b.json"))
        if selected is None:
            return
        folder, _ = selected
        dataset = folder.name
    elif source == "Tải CSV lên":
        files = st.file_uploader("Tải các file CSV của bài B", type=["csv"], accept_multiple_files=True,
                                 key="b_upload", help=f"Định dạng theo data_schema mục 9: {FILES_B}.")
        if not files:
            st.info(f"Chọn các file CSV của một bộ dữ liệu B: {FILES_B}.")
            return
        folder, upload_key = _save_uploads_b(files)
        dataset = UPLOAD_NAME
        checked = load_instance_b(str(folder))
        _show_load_messages(checked.messages)
        if not checked.ok:
            st.error("Dữ liệu tải lên có lỗi, sửa file rồi tải lại.")
            return
        st.caption(f"Đọc được {len(checked.instance.classes)} lớp, {len(checked.instance.rooms)} phòng, "
                   f"{len(checked.instance.slots)} ca.")
    else:
        names = datasets_b(data_dir)
        if not names:
            st.info("Chưa có bộ dữ liệu B.")
            return
        dataset = st.selectbox("Bộ dữ liệu B", names, index=names.index("toy_b") if "toy_b" in names else 0,
                               key="b_dataset")
        folder = data_dir / dataset
    saved = output_dir / dataset / "timetable.json"
    if source == "Tải tệp Excel":
        saved = folder.parent / "timetable.json"
    if source == "Mẫu toy_b tham chiếu":
        if dataset != "toy_b":
            st.info("Lịch mẫu tham chiếu chỉ có cho bộ toy_b. Chọn toy_b, hoặc chọn \"Kết quả đã lưu\" rồi bấm chạy.")
            return
        st.caption("Lịch tối ưu tham chiếu của toy_b (Z = 355, model_spec B.12), không phải kết quả vừa chạy.")
    else:
        config = {**defaults, "problem": "B", "strategy": "single"}
        left, right = st.columns(2)
        config["time_limit_sec"] = left.number_input("Giới hạn giải B (giây)", min_value=1.0,
                                                     step=10.0, value=float(defaults["time_limit_sec"]),
                                                     key="b_time_limit")
        with right:
            config["weights"] = objective_weights("B", defaults, PENALTY_NOTES_B, folder=folder)
        # Ràng buộc bổ sung (CT1, CT4) của bộ dữ liệu, đặt trước nút chạy
        from app.constraints_ui import constraints_section
        last_folder, last_result = st.session_state.get("b_last_result", (None, None))
        valid = constraints_section(folder, "B", "cc_b", last_result=last_result if last_folder == str(folder) else None)
        if _run_button(folder, dataset, saved, config, disabled=not valid):
            if source == "Tải CSV lên":
                st.session_state["b_upload_ran"] = upload_key
            if any(m["code"] == "X01" for m in st.session_state["b_last_result"][1]["messages"]):
                st.rerun()
        comparison = comparison_controls(folder, config, defaults, problem="B", solver="cp-sat",
                                         output_dir=saved.parent / "objectives_b", enabled=valid)
        if comparison:
            st.session_state["objective_pair_B"] = comparison
            st.session_state["open_objectives_B"] = True
            st.rerun()
        # Với dữ liệu tải lên, chỉ hiện kết quả đã chạy cho đúng bộ file đang tải, không lấy kết quả của bộ trước
        fresh = source != "Tải CSV lên" or st.session_state.get("b_upload_ran") == upload_key
        if not saved.is_file() or not fresh:
            st.info(f"Chưa có kết quả cho {dataset}. Bấm nút trên để chạy solver.")
            return
    default = REFERENCE if source == "Mẫu toy_b tham chiếu" else saved
    path_key = f"b_path_{source}_{dataset}"
    if source == "Tải tệp Excel":
        path_key += f"_{folder.parent.name}"
    path = st.text_input("Đường dẫn timetable.json", str(default), key=path_key)
    try:
        timetable = read_timetable(path)
        if timetable.get("meta", {}).get("dataset") != dataset:
            raise ValueError("Bộ dữ liệu trong lịch khác bộ đang chọn.")
        status = timetable.get("status")
        if status == "OPTIMAL":
            st.info("OPTIMAL · Bộ giải đã chứng minh lịch tối ưu theo mục tiêu và các ràng buộc đã chọn.")
        elif status == "FEASIBLE":
            st.info("FEASIBLE · Bộ giải đã tìm được lịch. Mức tối ưu còn chưa xác định.")
        else:
            st.write(f"Trạng thái B: {status}")
        if timetable.get("status") not in ("OPTIMAL", "FEASIBLE"):
            if timetable.get("status") == "UNKNOWN":
                st.warning("Chưa tìm được lịch trong thời gian cho phép. Chưa thể kết luận vô nghiệm.")
            elif timetable.get("status") == "INFEASIBLE":
                st.warning("Bộ giải đã chứng minh vô nghiệm.")
            st.warning("Chưa có lời giải B hợp lệ để hiển thị.")
            for message in timetable.get("messages", []):
                if message["code"].startswith("X"):
                    st.info(f"{message['code']} — {message['message']}")
            return
        # Khôi phục cấu hình của lần chạy, độc lập với constraints.json hiện tại.
        saved_config = timetable["meta"].get("config", {})
        if not isinstance(saved_config, dict):
            raise ValueError("Cấu hình lịch B không hợp lệ.")
        cfg = load_config(None, [])
        cfg.update(problem="B", strategy="single",
                   allow_lecture_in_lab=saved_config.get("allow_lecture_in_lab", False),
                   lab_reserve_ratio=saved_config.get("lab_reserve_ratio", 0.85))
        if type(cfg["lab_reserve_ratio"]) not in (int, float) or not 0 < cfg["lab_reserve_ratio"] <= 1:
            raise ValueError("Tỷ lệ sử dụng phòng máy không hợp lệ.")
        loaded = read_problem_b(str(folder), cfg, [], with_constraints=False)
        if not loaded.ok:
            raise ValueError("Dữ liệu B không hợp lệ: " + "; ".join(m.message for m in loaded.messages if m.level == "error"))
        incidents = (timetable.get("reschedule") or {}).get("incidents", [])
        if incidents:
            from src.reschedule_b import apply_incidents_b

            apply_incidents_b(loaded.instance, incidents, loaded.messages)
            if any(message.level == "error" for message in loaded.messages):
                raise ValueError("Không áp dụng được dữ liệu sự cố trong lịch B.")
        from src.saved_constraints import recheck
        violations = recheck(loaded.instance, timetable, "B")
        selected_slot = show_heatmap(loaded.instance, {**timetable, "violations": violations}, problem="B")
        if violations:
            st.error("Lịch vi phạm ràng buộc cứng; không dùng lịch này.")
            st.dataframe(violations, hide_index=True)
            return
        sessions = canonical_sessions(loaded.instance, timetable)
        kpi = compute_kpi(loaded.instance, {**timetable, "sessions": sessions}, 0)
    except (OSError, UnicodeError, ValueError, KeyError, TypeError) as exc:
        st.warning(f"Không đọc được lịch B: {exc}")
        return
    rho = timetable.get("meta", {}).get("config", {}).get("lab_reserve_ratio", 0.85)
    st.session_state["b_active"] = {"timetable": {**timetable, "sessions": sessions}, "dataset": dataset,
                                    "data_dir": str(folder), "rho": rho}
    columns = st.columns(3)
    options = [sorted({s["room_id"] for s in sessions}), sorted({s["lecturer_id"] for s in sessions}), sorted(loaded.instance.groups)]
    filters = [columns[i].selectbox(label, ["Tất cả"] + values, key=key)
               for i, (label, key, values) in enumerate(zip(["Phòng B", "Giảng viên B", "Nhóm B"], ["b_room", "b_lecturer", "b_group"], options))]
    visible = [s for s in sessions if (filters[0] == "Tất cả" or s["room_id"] == filters[0])
               and (filters[1] == "Tất cả" or s["lecturer_id"] == filters[1])
               and (filters[2] == "Tất cả" or filters[2] in s["groups"])
               and (selected_slot is None or (s["weekday"], s["period"]) == selected_slot)]
    counts = st.columns(3)
    counts[0].metric("Buổi học đang hiển thị", len(visible), border=True)
    counts[1].metric("Tổng buổi trong tuần", len(sessions), border=True)
    counts[2].metric("Phòng trong lịch đang xem", len({s["room_id"] for s in visible}), border=True)
    week = weekly_rows(visible, loaded.instance.slots, selected_slot)
    lines = max((cell.count("\n") + 1 for row in week for cell in row.values()), default=1)
    st.dataframe(week, hide_index=True, width="stretch", row_height=16 + 20 * min(lines, 4))
    with st.expander("Danh sách buổi học theo bộ lọc", expanded=selected_slot is not None):
        st.dataframe([{**s, "groups": ", ".join(s["groups"])} for s in visible], hide_index=True, width="stretch")
    st.caption("KPI tính trên toàn lịch; bộ lọc chỉ áp dụng lưới, danh sách và các buổi xuất Excel.")
    with st.expander("Chỉ số chất lượng của toàn lịch"):
        st.dataframe([{"KPI": k, "Giá trị": "Không áp dụng" if v is None else f"{v:.2%}" if k in RATIOS else str(v),
                       "Ý nghĩa dịch vụ": KPI_NOTES_B[k]} for k, v in kpi.items()], hide_index=True)
    st.download_button("Xuất Excel lịch B", export_excel_b(visible, loaded.instance.slots, kpi),
                       file_name="timetable.xlsx", mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", key="b_excel")
    st.caption("Phân tích hàng đợi và dự phòng phòng máy của lịch này: xem tab \"2. Phân tích phòng máy\".")
    from app.constraints_ui import results_section
    results_section(timetable)


def page_objective_comparison_b():
    comparison = st.session_state.get("objective_pair_B")
    if comparison is None:
        st.info("Chọn hai mục tiêu và chạy so sánh trong tab Xếp và xem lịch học tuần.")
        return
    show_objective_comparison(comparison, problem="B", kpi_notes=KPI_NOTES_B,
                              ratios=RATIOS, penalty_notes=PENALTY_NOTES_B)
    _, (old, new) = comparison
    if all(r["status"] in ("OPTIMAL", "FEASIBLE") and not r["violations"] for r in (old, new)):
        st.subheader("Các buổi học thay đổi")
        changes = compare_timetables(old, new)
        if changes:
            st.dataframe(changes, hide_index=True, width="stretch")
        else:
            st.info("Không có buổi học nào thay đổi giữa hai lịch.")


def page_analysis_b(data_dir):
    """Tab phân tích phòng máy: dùng lịch B đang mở ở tab 1 (Erlang C, Erlang B, newsvendor)."""
    active = st.session_state.get("b_active")
    if not active:
        st.info("Mở một lịch B hợp lệ ở tab \"1. Xếp và xem lịch học tuần\" trước.")
        return
    loaded = load_instance_b(str(Path(active.get("data_dir") or Path(data_dir) / active["dataset"])),
                             with_constraints=False)
    if not loaded.ok:
        st.warning("Dữ liệu B không hợp lệ, không phân tích được.")
        return
    st.caption(f"Bộ dữ liệu: {active['dataset']}, ngưỡng dự phòng B-S4 rho = {active['rho']:g}.")
    if not loaded.instance.lab_rooms:
        st.info("Bộ dữ liệu này không có phòng máy.")
        return
    render_service_analysis(loaded.instance, active["timetable"]["sessions"], active["rho"], expanded=True)


def render_service_analysis(instance, sessions, rho, expanded=False):
    """Phân tích hàng đợi (Erlang C, Erlang B) và tồn kho (newsvendor) cho phòng máy, src/service_analysis.py."""
    if not instance.lab_rooms:
        return
    with st.expander("Phân tích hàng đợi và dự phòng phòng máy (chương 6)", expanded=expanded):
        st.caption("Đơn vị thời gian là một ca. Các tham số là giả định minh họa, chỉnh được bên dưới.")
        cols = st.columns(4)
        urgent = cols[0].number_input("Yêu cầu đột xuất / ca", 0.0, 10.0, sa.DEFAULT_URGENT_RATE, 0.1,
                                      key="sa_urgent", help="Tải lambda/mu của yêu cầu phòng máy đột xuất mỗi ca (Erlang B).")
        p_fail = cols[1].number_input("Xác suất 1 phòng máy hỏng / ca", 0.0, 1.0, sa.DEFAULT_FAIL_PROB, 0.01,
                                      key="sa_pfail")
        c_short = cols[2].number_input("Chi phí thiếu dự phòng", 0.0, 10000.0, float(sa.DEFAULT_COST_SHORT), 5.0,
                                       key="sa_cshort", help="Mặc định B-R1 - B-R2 = 100 - 20: dời ca thay vì đổi phòng.")
        c_idle = cols[3].number_input("Chi phí 1 ca phòng máy bỏ trống", 0.0, 10000.0, float(sa.DEFAULT_COST_IDLE), 5.0,
                                      key="sa_cidle")
        try:
            report = sa.analyse(instance, {"sessions": sessions}, rho=rho, urgent_rate=urgent, p_fail=p_fail,
                                cost_short=c_short, cost_idle=c_idle)
        except ValueError as exc:
            st.warning(f"Không phân tích được: {exc}")
            return
        q = report["queue_without_timetable"]
        st.markdown("**1. Nếu cấp phòng máy theo yêu cầu, không xếp lịch (M/M/c, Erlang C)**")
        m = st.columns(4)
        m[0].metric("Số phòng máy c", q["servers"])
        m[1].metric("Hệ số sử dụng rho", f"{q['utilization']:.1%}")
        m[2].metric("P(phải chờ)", f"{q['p_wait']:.1%}")
        m[3].metric("Thời gian chờ TB", "không ổn định" if q["wq"] is None else f"{q['wq']:.2f} ca",
                    help="M/M/c. Buổi học dài cố định một ca (M/D/c) thì chờ khoảng một nửa, xem chú thích dưới.")
        if q["wq"] is not None:
            st.caption(f"Buổi học dài cố định một ca (M/D/c, xấp xỉ Allen-Cunneen): chờ khoảng "
                       f"{q['wq_deterministic']:.2f} ca. Với cùng nhu cầu và cùng rho, lịch xếp trước bằng ILP đưa "
                       f"thời gian chờ về 0.")
        rb = report["reserve_blocking"]
        st.markdown("**2. Dự phòng theo ca cho yêu cầu đột xuất (Erlang B)**")
        m = st.columns(3)
        m[0].metric("Ca không còn phòng máy trống", rb["slots_without_spare"])
        m[1].metric("Yêu cầu bị từ chối / tuần", f"{rb['expected_blocked_per_week']:.2f}")
        m[2].metric("P(từ chối) lớn nhất", f"{rb['max_p_block']:.1%}")
        st.dataframe(rb["slots"], hide_index=True, width="stretch")
        st.markdown("**3. Số phòng máy dự phòng tối ưu mỗi ca (newsvendor)**")
        st.dataframe([{"Số phòng máy rảnh m_t": r["labs"], "B-S4 giữ trống": r["reserve_b_s4"],
                       "Newsvendor đề xuất": r["reserve_newsvendor"], "rho* tương ứng": r["implied_ratio"]}
                      for r in report["newsvendor"]], hide_index=True, width="stretch")
        sens_list = report.get("newsvendor_sensitivity", [])
        if sens_list:
            st.markdown("**Độ nhạy:** số phòng dự phòng tối ưu khi xác suất hỏng và chi phí bỏ trống thay đổi "
                        f"(chi phí thiếu cố định {c_short:g}; kết quả chỉ phụ thuộc tỷ lệ hai chi phí).")
            labels = [str(x["labs"]) for x in sens_list]
            chosen = st.selectbox("Số phòng máy rảnh trong ca", labels, index=len(labels) - 1, key="sa_sens_m")
            sens = sens_list[labels.index(chosen)]
            st.dataframe([{"Xác suất hỏng / ca": f"{p:.1%}",
                           **{f"Bỏ trống {co:g}": sens["grid"][p][co] for co in sens["cost_idle_values"]}}
                          for p in sens["p_values"]], hide_index=True, width="stretch")


def page_incident_b(data_dir, output_dir=None):
    output_dir = Path(output_dir) if output_dir is not None else ROOT / "output"
    active = st.session_state.get("b_active")
    st.caption("Khai báo sự cố rồi bấm \"Xếp lại B\" để xếp lại sao cho ít thay đổi nhất (model_spec B.9). "
               "Cũng có thể nhập đường dẫn một retimetable.json có sẵn để so sánh.")
    if not active:
        st.caption("Mở một lịch B hợp lệ ở tab \"1. Xếp và xem lịch học tuần\" trước.")
        return
    data_path = Path(active.get("data_dir") or data_dir / active["dataset"])
    instance = load_instance_b(str(data_path), with_constraints=False).instance
    sessions = active["timetable"]["sessions"]
    # Ca cụ thể, hoặc (thứ, None) là cả ngày
    slot_options = list(instance.slots) + [(d, None) for d in instance.days]
    when = lambda t: f"Thứ {t[0]} ca {t[1]}" if t[1] is not None else f"Thứ {t[0]} cả ngày"
    # Sự cố đầu tiên giữ khóa không hậu tố để các lần mở lại trang không mất lựa chọn cũ
    key = lambda name, i: name if i == 0 else f"{name}_{i}"

    count = st.number_input("Số sự cố B", min_value=1, max_value=10, value=1, step=1, key="b_incident_count")
    events, problems, new_ids = [], [], set()
    for i in range(int(count)):
        st.markdown(f"Sự cố {i + 1}")
        kind = st.selectbox("Loại sự cố B", ["Phòng bận", "Giảng viên bận", "Thêm lớp"], key=key("b_incident_kind", i))
        if kind != "Thêm lớp":
            resource_type = "room" if kind == "Phòng bận" else "lecturer"
            ids = sorted(instance.rooms if resource_type == "room" else instance.lecturers)
            resource = st.selectbox("Tài nguyên B", ids, key=key(f"b_resource_{resource_type}", i))
            slot = st.selectbox("Ca sự cố B", slot_options, format_func=when, key=key("b_incident_slot", i))
            events.append({"type": "unavailability", "resource_type": resource_type, "resource_id": resource,
                           "weekday": slot[0], "period": slot[1]})
            affected = [s for s in sessions if s[f"{resource_type}_id"] == resource and s["weekday"] == slot[0]
                        and (slot[1] is None or s["period"] == slot[1])]
            st.write(f"Buổi bị tác động trực tiếp: {len(affected)}")
            if affected:
                st.dataframe(affected, hide_index=True)
        else:
            cid = st.text_input("Mã lớp mới B", key=key("b_new_class", i)).strip()
            name = st.text_input("Tên lớp mới B", key=key("b_new_name", i))
            lecturer = st.selectbox("Giảng viên lớp mới B", sorted(instance.lecturers), key=key("b_new_lecturer", i))
            size = st.number_input("Sĩ số B", min_value=1, value=15, step=1, key=key("b_new_size", i))
            per_week = st.number_input("Buổi/tuần B", min_value=1, max_value=len(instance.slots), value=1, step=1,
                                       key=key("b_new_count", i))
            lab = st.checkbox("Cần phòng máy B", key=key("b_new_lab", i))
            groups = st.multiselect("Nhóm bắt buộc B", sorted(instance.groups), key=key("b_new_groups", i))
            if not cid or cid in instance.classes:
                problems.append(f"Sự cố {i + 1}: Mã lớp mới phải khác rỗng và chưa tồn tại.")
            elif cid in new_ids:
                problems.append(f"Sự cố {i + 1}: Mã lớp mới {cid} trùng với một lớp mới khác.")
            new_ids.add(cid)
            events.append({"type": "add_class", "class": {"class_id": cid, "class_name": name, "lecturer_id": lecturer,
                                                          "size": int(size), "sessions_per_week": int(per_week),
                                                          "needs_lab": lab, "groups": groups}})
    for text in problems:
        st.warning(text)
    valid = not problems
    st.download_button("Xuất khai báo sự cố B",
                       json.dumps({"dataset": active["dataset"], "incidents": events}, ensure_ascii=False, indent=2),
                       file_name="incidents_b.json", key="b_export_incident", disabled=not valid)
    out_path = output_dir / active["dataset"] / "retimetable.json"
    if st.button("Xếp lại B", disabled=not valid, key="b_run_incident"):
        from src.reschedule_b import reschedule_b

        config = ROOT / "configs" / "problem_b.json"
        with st.spinner("Đang xếp lại..."):
            try:
                result = reschedule_b(str(data_path), active["timetable"], events,
                                      str(config) if config.is_file() else None, str(out_path))
            except (OSError, ValueError) as exc:
                st.error(f"Không xếp lại được: {exc}")
                return
        st.session_state["b_retimetable"] = str(out_path)
        info = result["reschedule"]
        if result["status"] in ("OPTIMAL", "FEASIBLE"):
            st.success(f"Đã xếp lại: {result['status']}, mục tiêu {result['objective']}, chi phí thay đổi "
                       f"{info['change_cost']}, {result['solve_time_sec']:.2f} giây. Kết quả lưu ở {out_path}.")
        else:
            st.error(f"Không xếp lại được: trạng thái {result['status']}.")
        for m in result["messages"]:
            if m["level"] in ("error", "warning") or m["code"].startswith(("N", "I04")):
                st.write(f"{m['code']}: {m['message']}")
        if result["status"] not in ("OPTIMAL", "FEASIBLE"):
            return
    path = st.text_input("Đường dẫn retimetable.json", key="b_retimetable")
    if not path:
        return
    try:
        new = read_timetable(path)
        if new.get("meta", {}).get("dataset") != active["dataset"]:
            raise ValueError("Không thể so sánh hai bộ dữ liệu khác nhau.")
        if new.get("status") not in ("OPTIMAL", "FEASIBLE"):
            st.warning("Xếp lại chưa có lời giải hợp lệ.")
            return
        if all(e["type"] == "unavailability" for e in events):
            # Soát lại lịch mới với dữ liệu cộng mọi ca bận đang khai báo
            updated = copy.deepcopy(instance)
            for e in events:
                resources = updated.rooms if e["resource_type"] == "room" else updated.lecturers
                resources[e["resource_id"]].busy |= {t for t in updated.slots if t[0] == e["weekday"]
                                                     and (e["period"] is None or t[1] == e["period"])}
            violations = validate_b(updated, new)
            if violations:
                st.warning("Lịch mới chưa hợp lệ với sự cố đang khai báo; bảng dưới chỉ là đối chiếu file.")
                st.dataframe(violations, hide_index=True)
            else:
                st.success("Lịch mới hợp lệ với ca bận đang khai báo.")
        elif "reschedule" in new and not new.get("violations"):
            st.success("Lịch mới hợp lệ: validator đã kiểm tra khi xếp lại, gồm cả lớp bổ sung.")
        else:
            st.caption("Đối chiếu file được cung cấp; chưa xác thực lịch mới với lớp bổ sung.")
        changes = compare_timetables(active["timetable"], new)
        st.metric("Buổi thay đổi B", len(changes))
        if changes:
            st.dataframe(changes, hide_index=True)
        else:
            st.success("Hai lịch B giống nhau.")
    except (OSError, UnicodeError, ValueError, KeyError, TypeError) as exc:
        st.warning(f"Không đọc được lịch xếp lại B: {exc}")
