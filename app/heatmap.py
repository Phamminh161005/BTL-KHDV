"""Interactive schedule heatmaps for CT03."""
import streamlit as st

from src.occupancy import occupancy_grid

METRICS_A = {"rooms": "Mức sử dụng phòng", "students": "Sinh viên đang thi", "proctors": "Tải giám thị",
             "multi_exam_day": "Sinh viên thi từ hai môn trong ngày"}
METRICS_B = {"normal": "Mức sử dụng phòng thường", "lab": "Mức sử dụng phòng máy", "lecturers": "Giảng viên đang dạy"}
BANDS = ["Thấp", "Trung bình", "Cao / vượt ngưỡng", "Không áp dụng"]


def _day_label(day):
    return f"Thứ {day}" if isinstance(day, int) else day


def _heatmap_rows(grid, metric):
    daily = metric == "multi_exam_day"
    if daily:
        cells = [(day, 0, {metric: n, "details": [], "violations": [], "scheduled": True})
                 for day, n in grid[metric].items()]
    else:
        cells = [(day, period, cell) for (day, period), cell in grid["slots"].items()]
    peak = max((cell[metric] for _, _, cell in cells if isinstance(cell[metric], int)), default=0)
    rows = []
    for day, period, cell in cells:
        value = cell[metric]
        if isinstance(value, dict):
            used, available = value["used"], value["available"]
            level = used / available if available else 1.0 if used else None
            percent = f" ({used / available:.1%})" if available else " (không có nguồn lực rảnh)"
            detail = f"{used}/{available}{percent}"
        else:
            level = value / peak if peak else 0.0
            detail = str(value)
        over_reserve = metric == "lab" and value["used"] > cell["lab_limit"]
        if metric == "lab":
            detail += f" · Dự phòng {cell['lab_reserve_ratio']:.0%}: tối đa {cell['lab_limit']} phòng"
        if not cell["scheduled"]:
            detail += " · Ngoài khung ca"
        band = (BANDS[3] if level is None or not cell["scheduled"] else BANDS[2] if over_reserve or level >= 0.85
                else BANDS[1] if level >= 0.5 else BANDS[0])
        rows.append({"day": _day_label(day), "period": period, "label": "Cả ngày" if daily else f"Ca {period}",
                     "detail": detail, "band": band, "assignments": "; ".join(cell["details"]) or "—",
                     "violations": ", ".join(cell["violations"]) or "—", "invalid": bool(cell["violations"])})
    return rows


def show_heatmap(instance, schedule, *, problem):
    grid = occupancy_grid(instance, schedule)
    if not grid["slots"]:
        return None
    st.subheader("Tổng quan")
    metrics = METRICS_A if problem == "A" else METRICS_B
    metric = st.radio("Chỉ số bản đồ nhiệt", list(metrics), format_func=metrics.get,
                      horizontal=True, key=f"heatmap_metric_{problem}")
    daily = metric == "multi_exam_day"
    rows = _heatmap_rows(grid, metric)
    st.caption("Chọn một ngày để lọc lịch." if daily else "Chọn một ô để xem lịch của ngày và ca đó.")
    selection = st.vega_lite_chart({
        "data": {"values": rows},
        "height": {"step": 32},
        "mark": {"type": "rect", "cornerRadius": 3},
        "params": [{"name": "slot", "select": {"type": "point", "fields": ["day", "period"],
                                                "toggle": False, "clear": "dblclick"}}],
        "encoding": {
            "x": {"field": "label", "type": "ordinal", "title": None, "sort": ["Ca 1", "Ca 2", "Ca 3", "Ca 4", "Cả ngày"],
                  "axis": {"orient": "top", "labelAngle": 0}},
            "y": {"field": "day", "type": "ordinal", "title": None, "sort": list(dict.fromkeys(r["day"] for r in rows))},
            "color": {"field": "band", "type": "nominal", "title": None, "legend": {"orient": "bottom", "columns": 2},
                      "scale": {"domain": BANDS, "range": ["#62ac8b", "#e6bd58", "#ee866f", "#b9c0bc"]}},
            "stroke": {"condition": {"test": "datum.invalid", "value": "#a20e25"}, "value": "transparent"},
            "strokeWidth": {"value": 3},
            "opacity": {"condition": {"param": "slot", "value": 1}, "value": 0.45},
            "tooltip": [{"field": field, "type": "nominal", "title": title} for field, title in (
                ("day", "Ngày"), ("label", "Ca"), ("detail", metrics[metric]),
                ("assignments", "Môn/lớp và phòng"), ("violations", "Vi phạm cứng"))],
        },
    }, key=f"occupancy_{problem}_{metric}", on_select="rerun", selection_mode="slot", theme=None, width="stretch",
       alt=f"Bản đồ nhiệt: {metrics[metric]}")
    if metric == "lab":
        rho = next(iter(grid["slots"].values()))["lab_reserve_ratio"]
        st.caption(f"Ngưỡng phòng máy: {rho:.0%}, làm tròn xuống theo số phòng rảnh; vượt ngưỡng tô đỏ.")
    elif metric in ("students", "lecturers", "multi_exam_day"):
        st.caption("Màu thể hiện tải tương đối so với ô đông nhất của chỉ số này; số người xem khi rê chuột.")
    st.caption("Rê chuột để xem chi tiết. Nhấp đúp để bỏ lọc. Viền đỏ đánh dấu vi phạm cứng.")
    if not selection.selection.get("slot"):
        return None
    picked = selection.selection["slot"][0]
    day = next((d for d, _ in grid["slots"] if _day_label(d) == picked.get("day")), None)
    if day is None:
        return None
    period = None if daily else picked["period"]
    scope = "cả ngày" if daily else f"ca {period}"
    st.info(f"Đang lọc lưới lịch: {_day_label(day)} · {scope}.")
    return day, period
