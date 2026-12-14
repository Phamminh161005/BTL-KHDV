"""Shared Streamlit controls for CT02."""
import streamlit as st

from src.objectives import compare_objectives, preset_weights

SOLVED = {"OPTIMAL", "FEASIBLE"}
LABELS = {
    "balanced": "Cân bằng",
    "students": "Ưu tiên sinh viên",
    "resources": "Tiết kiệm tài nguyên",
    "lecturers": "Ưu tiên giảng viên",
    "custom": "Tùy chỉnh",
}


def objective_weights(problem, defaults, notes):
    preset_key = f"objective_{problem}"
    weight_keys = preset_weights(problem, defaults, "balanced")

    def use_preset():
        choice = st.session_state[preset_key]
        if choice != "custom":
            st.session_state.update({f"weight_{k}": v for k, v in preset_weights(problem, defaults, choice).items()})

    def mark_custom():
        st.session_state[preset_key] = "custom"

    selected = st.selectbox("Mục tiêu ưu tiên", list(LABELS), format_func=LABELS.get, key=preset_key,
                            on_change=use_preset)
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
    for title, field, notes in (("KPI", "kpi", kpi_notes), ("Điểm phạt gốc", "penalties", penalty_notes)):
        rows = []
        for key, note in notes.items():
            row = {"Chỉ số": key, "Ghi chú": note}
            for label, result, valid in zip(columns, pair, usable):
                value = (result.get(field) or {}).get(key) if valid else None
                row[label] = "—" if value is None else f"{value:.2%}" if key in ratios else str(value)
            rows.append(row)
        st.markdown(f"**{title}**")
        st.dataframe(rows, hide_index=True, width="stretch")
