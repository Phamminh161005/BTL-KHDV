"""Excel input controls shared by the two scheduling tabs."""
import hashlib
import tempfile
from pathlib import Path

import streamlit as st

from src.data_loader import load_instance
from src.data_loader_b import load_instance_b
from src.excel_input import read_excel, source_comparison, workbook_bytes

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def excel_input(problem, data_dir, config_path=None):
    key = f"excel_{problem}"
    demo_dir = data_dir / ("toy_b" if problem == "B" else "toy")
    dataset = "test2" if problem == "B" else "exam12"
    sample = data_dir / dataset / f"{dataset}.xlsx"
    sample_name = "Test2" if problem == "B" else "Exam_12"
    use_sample = sample.is_file() and st.radio(
        "Tệp Excel đầu vào", ["Tải tệp của bạn", f"Dùng bộ mẫu {sample_name}"],
        horizontal=True, key=f"{key}_source",
    ) == f"Dùng bộ mẫu {sample_name}"
    if use_sample:
        content = sample.read_bytes()
    else:
        uploaded = st.file_uploader(f"Tải tệp Excel bài {problem}", type=["xlsx"], key=f"{key}_upload")
    with st.expander("Tải biểu mẫu và dữ liệu mẫu"):
        st.download_button("Tải mẫu Excel", workbook_bytes(problem, demo_dir),
                           file_name=f"mau_xep_lich_{problem}.xlsx", mime=XLSX_MIME, key=f"{key}_template")
        if sample.is_file():
            st.download_button(f"Tải bộ Excel {dataset} để thử", sample.read_bytes(),
                               file_name=sample.name, mime=XLSX_MIME, key=f"{key}_sample")
    if not use_sample:
        if uploaded is None:
            return None
        content = uploaded.getvalue()
    if use_sample or (sample.is_file() and content == sample.read_bytes()):
        st.caption("Exam_12 dùng giám thị mô phỏng và ánh xạ khung thi gốc sang ca nội bộ." if problem == "A" else
                   "Test2 dùng mô hình phòng và ca của dự án. Danh sách phòng cấm theo môn chưa được áp dụng.")
    digest = hashlib.sha256(content).hexdigest()
    previous = st.session_state.get(key)
    if previous is None or previous[0] != digest:
        workspace = tempfile.TemporaryDirectory(prefix=f"ct05_{problem}_")
        folder = Path(workspace.name) / ("upload_excel_b" if problem == "B" else "upload_excel")
        folder.mkdir()
        parsed = read_excel(content, problem, folder)
        st.session_state[key] = (digest, workspace, folder, parsed)
    _, _, folder, parsed = st.session_state[key]
    for issue in parsed.issues:
        (st.error if issue.level == "error" else st.warning)(issue.display())
    if not parsed.ok:
        return None
    load = load_instance_b if problem == "B" else load_instance
    # Cho phép sửa constraints.json kể cả khi cấu hình lỗi. Bộ giải nạp lại cả hai.
    result = load(str(folder), config_path, with_constraints=False)
    for message in result.messages:
        issue = parsed.loader_message(message)
        render = {"error": st.error, "warning": st.warning, "info": st.info}
        render.get(issue.level, st.info)(f"{message.code} — {issue.display()}")
    if not result.ok:
        st.error("Dữ liệu chưa hợp lệ để chạy.")
        return None

    st.success("Dữ liệu hợp lệ để chạy.")
    instance = result.instance
    rows = source_comparison(instance, problem, parsed.reference)
    if problem == "A":
        if any(person.name.startswith("Simulated proctor ") for person in instance.proctors.values()):
            st.warning("Dữ liệu có giám thị mô phỏng. Chỉ dùng lịch để thử nghiệm.")
        registrations = sum(len(course.students) for course in instance.courses.values())
        students = len({student for course in instance.courses.values() for student in course.students})
        st.caption(f"{len(instance.courses)} môn, {students} sinh viên, {registrations} lượt đăng ký, "
                   f"{len(instance.rooms)} phòng, {len(instance.slots)} ca.")
        st.caption("Đối chiếu số lượt đăng ký theo từng môn.")
    else:
        sessions = sum(cls.sessions for cls in instance.classes.values())
        st.caption(f"{len(instance.classes)} lớp, {sessions} buổi/tuần, "
                   f"{len(instance.rooms)} phòng, {len(instance.slots)} ca.")
        st.caption("Đối chiếu số buổi mỗi tuần theo từng lớp.")
        if not instance.groups:
            st.warning("Chưa có nhóm lớp học chung. Lịch sẽ không kiểm tra trùng ca theo nhóm sinh viên.")
    matches = bool(parsed.reference) and all(row["Kết quả"] == "Khớp" for row in rows)
    with st.expander("Đối chiếu dữ liệu nguồn", expanded=bool(parsed.reference and not matches)):
        st.dataframe(rows, hide_index=True)
        st.caption("Chênh lệch = số đọc được trừ số nguồn. Ô trống nghĩa là thiếu một trong hai số.")
        if not parsed.reference:
            st.info("Chưa có số liệu nguồn trong trang Doi_chieu. Bạn có thể đối chiếu thủ công với nguồn.")
        elif not matches:
            st.warning("Số liệu nguồn đang thiếu mã hoặc có chênh lệch. Bạn vẫn có thể chạy để thử dữ liệu.")
        confirmed = False
        if not parsed.reference or matches:
            confirmed = st.checkbox("Tôi đã đối chiếu với dữ liệu nguồn", key=f"{key}_confirmed_{digest}")
        if confirmed:
            st.success("Đã đối chiếu dữ liệu nguồn.")
        else:
            st.caption("Chưa xác nhận đối chiếu dữ liệu nguồn.")
    return folder, result
