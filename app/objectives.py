"""Shared Streamlit controls for CT02."""
import json
from itertools import permutations

import streamlit as st

from src.objectives import GROUPS, compare_objectives, preset_weights, priority_weights_b

SOLVED = {"OPTIMAL", "FEASIBLE"}
LABELS = {
    "balanced": "Cân bằng",
    "students": "Ưu tiên sinh viên",
    "resources": "Tiết kiệm tài nguyên",
    "lecturers": "Ưu tiên giảng viên",
    "custom": "Tùy chỉnh",
}


def objective_weights(problem, defaults, notes, folder=None):
    preset_key = f"objective_{problem}"
    weight_keys = preset_weights(problem, defaults, "balanced")

    order_key = f"applied_order_{problem}"

    def use_preset():
        st.session_state.pop(order_key, None)
        choice = st.session_state[preset_key]
        if choice != "custom":
            st.session_state.update({f"weight_{k}": v for k, v in preset_weights(problem, defaults, choice).items()})

    def mark_custom():
        st.session_state.pop(order_key, None)
        st.session_state[preset_key] = "custom"

    if problem == "B" and folder and order_key in st.session_state:
        from src.data_loader_b import read_problem_b
        data = read_problem_b(str(folder), defaults, [])
        try:
            if not data.ok:
                raise ValueError("Cần sửa dữ liệu hoặc ràng buộc trước.")
            weights = priority_weights_b(data.instance, st.session_state[order_key], defaults)
        except ValueError as exc:
            st.warning(f"{exc} Đã chuyển về Cân bằng.")
            st.session_state[preset_key] = "balanced"
            use_preset()
        else:
            st.session_state[preset_key] = "custom"
            st.session_state.update({f"weight_{k}": v for k, v in weights.items()})

    selected = st.selectbox("Mục tiêu ưu tiên", list(LABELS), format_func=LABELS.get, key=preset_key,
                            on_change=use_preset)
    if selected in GROUPS[problem]:
        st.caption("Tăng trọng số cho " + ", ".join(GROUPS[problem][selected]) + ".")
    if problem == "B" and folder:
        with st.expander("Xếp theo thứ tự ưu tiên"):
            st.caption("Chọn từ cao xuống thấp. Áp dụng sẽ điền trọng số Tùy chỉnh. "
                       "Chỉ trạng thái OPTIMAL xác nhận tối ưu theo thứ tự này.")
            st.selectbox("Thứ tự ba mục tiêu", list(permutations(GROUPS["B"])),
                         format_func=lambda seq: " → ".join(LABELS[g] for g in seq),
                         key="priority_order_B")

            def apply_order():
                st.session_state[order_key] = st.session_state["priority_order_B"]

            st.button("Áp dụng thứ tự", key="apply_order_B", on_click=apply_order)
            if order_key in st.session_state:
                st.caption("Đang áp dụng " + " → ".join(LABELS[g] for g in st.session_state[order_key]))
    with st.expander("Nâng cao: trọng số ràng buộc mềm"):
        defaults_for_choice = preset_weights(problem, defaults, selected if selected != "custom" else "balanced")
        return {key: st.number_input(key, min_value=0, step=1, value=defaults_for_choice[key], key=f"weight_{key}",
                                     on_change=mark_custom, help=notes.get(key)) for key in weight_keys}


def comparison_controls(folder, config, defaults, *, problem, solver, output_dir, enabled=True):
    """Return a new pair when the user requests a comparison."""
    if solver == "baseline":
        st.caption("Chọn CP-SAT hoặc PuLP để so sánh mục tiêu; lịch tham lam chỉ dùng làm đối chứng.")
        return None
    with st.expander("So sánh hai mục tiêu"):
        current = st.session_state[f"objective_{problem}"]
        choices = [name for name in LABELS if name != "custom" or current == "custom"]
        cols = st.columns(2)
        first = cols[0].selectbox("Mục tiêu 1", choices, format_func=LABELS.get, key=f"compare_first_{problem}")
        second = cols[1].selectbox("Mục tiêu 2", choices, index=1, format_func=LABELS.get,
                                   key=f"compare_second_{problem}")
        weights = [preset_weights(problem, defaults, choice) if choice != "custom" else config["weights"]
                   for choice in (first, second)]
        active = [{k: v for k, v in w.items() if k.startswith(f"{problem}-S")} for w in weights]
        st.caption(f"Mỗi lượt có cùng dữ liệu, solver, seed, số luồng và giới hạn {config['time_limit_sec']} giây.")
        if not st.button("So sánh hai mục tiêu", key=f"objective_compare_{problem}",
                         disabled=not enabled or active[0] == active[1]):
            return None
        with st.spinner("Đang xếp lần lượt hai lịch…"):
            try:
                pair = compare_objectives(folder, config, active, problem=problem, solver=solver, output_dir=output_dir)
            except (OSError, ValueError, NotImplementedError) as exc:
                st.error(f"Không so sánh được: {exc}")
                return None
        return (LABELS[first], LABELS[second]), pair


def show_objective_comparison(comparison, *, problem, kpi_notes, ratios, penalty_notes):
    labels, pair = comparison
    st.subheader("Kết quả so sánh hai mục tiêu")
    st.caption(f"Dữ liệu: {pair[0]['meta']['dataset']}. Tổng điểm mục tiêu dùng trọng số riêng của mỗi lượt; "
               "đối chiếu KPI và điểm phạt gốc, không so trực tiếp hai tổng điểm.")
    columns = [f"{index}. {label}" for index, label in enumerate(labels, start=1)]
    fields = ["Trạng thái", "Bộ giải", "Chiến lược", "Giới hạn (giây)", "Seed", "Số luồng",
              "Thời gian giải (giây)", "Điểm mục tiêu"]
    summary = []
    for result in pair:
        meta = result["meta"]
        cfg = meta["config"]
        cbc = "CBC" in (meta["solver"] or "")
        seed = cfg.get("seeds") or cfg["random_seed"]
        summary.append([result["status"], meta["solver"], meta["strategy"], cfg["time_limit_sec"],
                        "Mặc định CBC" if cbc and seed == 0 else seed, 1 if cbc else cfg["num_workers"],
                        round(result["solve_time_sec"], 3), result["objective"]])
    st.dataframe([{"Thông tin": field, **{label: str(values[index]) if values[index] is not None else "—"
                                         for label, values in zip(columns, summary)}}
                  for index, field in enumerate(fields)], hide_index=True, width="stretch")
    weights = [{"Trọng số": key, **{label: result["meta"]["config"]["weights"][key]
                                    for label, result in zip(columns, pair)}}
               for key in penalty_notes if key.startswith(f"{problem}-S")]
    st.dataframe(weights, hide_index=True, width="stretch")

    usable = [r["status"] in SOLVED and not r.get("violations") for r in pair]
    if not all(usable):
        st.warning("Có lượt chưa có lịch hợp lệ. Chỉ hiển thị KPI và điểm phạt của lượt có lịch hợp lệ.")
    elif any(r["status"] != "OPTIMAL" for r in pair):
        st.info("Ít nhất một lượt chưa chứng minh tối ưu; bảng chỉ đối chiếu các lịch tìm được.")
    if all(usable):
        st.caption("Chênh lệch = lượt 2 trừ lượt 1. Tỷ lệ tính bằng điểm phần trăm. Điểm phạt gốc càng thấp càng tốt.")
        for group, keys in GROUPS[problem].items():
            if LABELS[group] not in labels:
                continue
            if all(result["penalties"][key] == 0 for result in pair for key in keys):
                st.info(f"{LABELS[group]} · Cả hai lịch đều đạt mức phạt thấp nhất là 0 cho {', '.join(keys)}.")
        if pair[0]["penalties"] == pair[1]["penalties"]:
            st.info("Các điểm phạt gốc bằng nhau. Hai lịch vẫn có thể khác ca, phòng hoặc người được phân công.")
    for title, field, notes in (("KPI", "kpi", kpi_notes), ("Điểm phạt gốc", "penalties", penalty_notes)):
        rows = []
        for key, note in notes.items():
            row = {"Chỉ số": key, "Ghi chú": note}
            for label, result, valid in zip(columns, pair, usable):
                value = (result.get(field) or {}).get(key) if valid else None
                row[label] = "—" if value is None else f"{value:.2%}" if key in ratios else str(value)
            values = [(r.get(field) or {}).get(key) for r in pair]
            row["Chênh lệch"] = "—"
            if all(usable) and all(isinstance(v, (int, float)) for v in values):
                delta = values[1] - values[0]
                row["Chênh lệch"] = f"{100*delta:+.2f} đpt" if key in ratios else f"{delta:+g}"
            rows.append(row)
        st.markdown(f"**{title}**")
        st.dataframe(rows, hide_index=True, width="stretch")
    st.download_button("Tải hai lịch và cấu hình so sánh", json.dumps(dict(zip(columns, pair)), ensure_ascii=False),
                       file_name=f"so_sanh_{problem}.json", mime="application/json", key=f"download_pair_{problem}")
