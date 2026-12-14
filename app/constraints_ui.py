"""Phần giao diện "Ràng buộc bổ sung" (CT1) và nhập ràng buộc bằng câu tiếng Việt (CT4), dùng cho cả bài A và B.

Mọi thao tác ghi thẳng vào <thư mục dữ liệu>/constraints.json, nên lần bấm "Xếp lịch" tiếp theo dùng đúng các ràng
buộc đang thấy. Bộ đọc dữ liệu kiểm tra lại tệp này (C01–C09) trước khi giải.
"""
from __future__ import annotations

import hashlib
import json

import streamlit as st

from src.custom_constraints import (CLASS_TYPES, EXAM_TYPES, TARGET_LABELS, TARGET_TYPES, TEMPLATES, WEEKDAY_NAMES,
                                    check_one, departments, describe, parse_constraints, read_document,
                                    write_document)

MODE_LABELS = {"soft": "Mềm (phạt theo trọng số)", "hard": "Cứng (bắt buộc)"}
STAR_TYPES = ("course", "lecturer", "class", "room", "group")


def _load_base(folder: str, problem: str, config_path=None):
    """Dữ liệu không kèm ràng buộc bổ sung (để sửa được cả khi constraints.json đang lỗi)."""
    if problem == "A":
        from src.data_loader import load_instance
        return load_instance(folder, config_path, with_constraints=False)
    from src.data_loader_b import load_instance_b
    return load_instance_b(folder, config_path, with_constraints=False)


def _key(prefix: str, folder: str) -> str:
    return f"{prefix}_{hashlib.md5(str(folder).encode('utf-8')).hexdigest()[:8]}"


def _save(folder: str, document: dict) -> None:
    write_document(folder, document)
    st.rerun()


def _options(kind: str, instance, problem: str) -> dict:
    """Mã -> nhãn hiển thị của từng loại đối tượng."""
    if kind == "course" and problem == "A":
        return {c: f"{c} – {course.name}" if course.name else c for c, course in sorted(instance.courses.items())}
    if kind == "course":
        names = {}
        for cls in instance.classes.values():
            if cls.course_id:
                names.setdefault(cls.course_id, cls.name.split(" (")[0] if cls.name else "")
        return {c: f"{c} – {n}" if n else c for c, n in sorted(names.items())}
    if kind == "exam_type":
        return dict(EXAM_TYPES)
    if kind == "class_type":
        return dict(CLASS_TYPES)
    if kind == "lecturer":
        source = instance.proctors if problem == "A" else instance.lecturers
        return {g: f"{g} – {lec.name}" if lec.name else g for g, lec in sorted(source.items())}
    if kind == "room":
        return {r: f"{r} – {room.name}" if room.name else r for r, room in sorted(instance.rooms.items())}
    if kind == "building":
        return {b: b for b in sorted({r.building for r in instance.rooms.values() if r.building})}
    if kind == "class":
        return {k: f"{k} – {cls.name}" if cls.name else k for k, cls in sorted(instance.classes.items())}
    if kind == "group":
        return {g: g for g in sorted(instance.groups)}
    if kind == "department":
        return {d: d for d in sorted(departments(instance, problem))}
    return {}


def _day_options(instance, problem: str) -> dict:
    if problem == "A":
        days = sorted({d for d, _ in instance.slots})
        return {d.isoformat(): f"{WEEKDAY_NAMES[d.isoweekday() + 1]} {d.strftime('%d/%m/%Y')}" for d in days}
    return {d: WEEKDAY_NAMES[d] for d in sorted({d for d, _ in instance.slots})}


def _pick(label, options: dict, key: str, multi=True, help=None, placeholder="Chọn…", container=None):
    ids = list(options)
    box = container or st
    if multi:
        return box.multiselect(label, ids, format_func=lambda i: options.get(i, str(i)), key=key, help=help,
                               placeholder=placeholder)
    return box.selectbox(label, ids, format_func=lambda i: options.get(i, str(i)), key=key, help=help,
                         placeholder=placeholder)


def _target_widget(template: str, instance, problem: str, k: str, allow_star=True):
    # Khoa/ngành chỉ hiện khi dữ liệu có cột department (data_schema: courses.csv, classes.csv)
    types = [t for t in TARGET_TYPES[(template, problem)] if t != "department" or departments(instance, problem)]
    kind = st.selectbox("Loại đối tượng", types, format_func=lambda t: TARGET_LABELS.get(t, t), key=f"{k}_ttype")
    every = False
    if allow_star and kind in STAR_TYPES:
        every = st.toggle(f"Tất cả {TARGET_LABELS[kind]}", key=f"{k}_tall")
    ids = [] if every else _pick(f"Chọn {TARGET_LABELS[kind]}", _options(kind, instance, problem), f"{k}_tids_{kind}")
    return {"type": kind, "ids": "*" if every else ids}, kind


def _slots_widget(instance, problem: str, k: str, single=False):
    days = _day_options(instance, problem)
    day_key = "date" if problem == "A" else "weekday"
    cols = st.columns(2)
    if single:
        day = _pick("Ngày" if problem == "A" else "Thứ", days, f"{k}_day1", multi=False, container=cols[0])
        period = cols[1].selectbox("Ca", [1, 2, 3, 4], key=f"{k}_period1")
        return [{day_key: day, "period": period}] if day is not None else []
    chosen = _pick("Ngày" if problem == "A" else "Thứ", days, f"{k}_days", container=cols[0],
                   help="Để trống nghĩa là mọi ngày.", placeholder="Để trống = mọi ngày")
    periods = cols[1].multiselect("Ca", [1, 2, 3, 4], key=f"{k}_periods", placeholder="Để trống = cả ngày",
                                  help="Để trống nghĩa là cả ngày. Buổi sáng = ca 1, 2; buổi chiều = ca 3, 4.")
    period = None if not periods else (periods[0] if len(periods) == 1 else sorted(periods))
    if not chosen:
        return [{"period": period}] if period is not None else []
    return [{day_key: d, "period": period} for d in chosen]


def _form(instance, problem: str, existing_ids, k: str):
    """Biểu mẫu thêm ràng buộc; trả về bản thô (chưa kiểm tra) hoặc None nếu chưa đủ thông tin."""
    codes = [c for c, t in TEMPLATES.items() if problem in t.problems]
    template = st.selectbox("Mẫu", codes, format_func=lambda c: f"{c} – {TEMPLATES[c].name}", key=f"{k}_template")
    st.caption(TEMPLATES[template].help)
    params: dict = {}
    ready = True
    if template in ("U01", "U02"):
        params["target"], kind = _target_widget(template, instance, problem, k)
        if kind == "lecturer" and problem == "A":
            st.caption("Với giảng viên: chọn Cứng cho **ca bận** (loại khỏi lựa chọn), Mềm cho **ca muốn tránh** "
                       "(vẫn dùng được nếu cần).")
        params["slots"] = _slots_widget(instance, problem, k)
        ready = bool(params["slots"])
    elif template == "U03":
        unit_kind = "course" if problem == "A" else "class"
        unit = _pick("Môn" if problem == "A" else "Lớp", _options(unit_kind, instance, problem), f"{k}_unit",
                     multi=False)
        params["target"] = {"type": unit_kind, "ids": [unit] if unit else []}
        params["slots"] = _slots_widget(instance, problem, k, single=True)
        rooms = _pick("Phòng (tùy chọn)", _options("room", instance, problem), f"{k}_rooms")
        if rooms:
            params["rooms"] = rooms
        ready = bool(unit and params["slots"])
    elif template == "U04":
        options = _options("course", instance, problem)
        cols = st.columns([2, 2, 1])
        params["before"] = _pick("Môn thi trước", options, f"{k}_before", multi=False, container=cols[0])
        params["after"] = _pick("Môn thi sau", options, f"{k}_after", multi=False, container=cols[1])
        params["min_days"] = int(cols[2].number_input("Cách nhau ít nhất (ngày)", 0, 60, 1, key=f"{k}_mindays"))
    elif template in ("U05", "U06"):
        params["target"], _ = _target_widget(template, instance, problem, k, allow_star=False)
        ready = len(params["target"]["ids"]) >= 2
    elif template in ("U07", "U08"):
        params["target"], _ = _target_widget(template, instance, problem, k)
        name = "max_per_day" if template == "U07" else "max_days"
        label = "Số ca tối đa mỗi ngày" if template == "U07" else "Số ngày tối đa"
        params[name] = int(st.number_input(label, 1, 20, 2, key=f"{k}_{name}"))
    elif template == "U09":
        params["target"], _ = _target_widget(template, instance, problem, k)
        cols = st.columns(2)
        rooms = _pick("Phòng được phép", _options("room", instance, problem), f"{k}_allowrooms", container=cols[0])
        buildings = _pick("Tòa nhà được phép", _options("building", instance, problem), f"{k}_allowbuild",
                          container=cols[1])
        if rooms:
            params["rooms"] = rooms
        if buildings:
            params["buildings"] = buildings
        ready = bool(rooms or buildings)
    elif template == "U10":
        params["target"], _ = _target_widget(template, instance, problem, k)
    cols = st.columns(2)
    if TEMPLATES[template].soft_only:
        mode = "soft"
        cols[0].caption("Mẫu này chỉ dùng dạng mềm.")
    else:
        mode = cols[0].radio("Loại", list(MODE_LABELS), format_func=MODE_LABELS.get, key=f"{k}_mode",
                             horizontal=True)
    weight = None
    if mode == "soft":
        weight = int(cols[1].number_input("Trọng số", 0, 100000, TEMPLATES[template].default_weight,
                                          key=f"{k}_weight_{template}"))
    cols = st.columns([1, 3])
    raw = {"id": cols[0].text_input("Mã ràng buộc (id)", _next_id(existing_ids), key=f"{k}_id_{len(existing_ids)}"),
           "template": template, "enabled": True, "mode": mode, "params": params}
    if weight is not None:
        raw["weight"] = weight
    note = cols[1].text_input("Ghi chú (tùy chọn)", key=f"{k}_note")
    if note:
        raw["note"] = note
    if params.get("target", {}).get("ids") == [] and params["target"]["ids"] != "*":
        ready = False
    return raw if ready else None


def _next_id(existing) -> str:
    from src.nl_constraints import next_id
    return next_id(existing)


def _show_messages(messages) -> None:
    for m in messages:
        text = f"[{m.code}] {m.message}"
        {"error": st.error, "warning": st.warning}.get(m.level, st.caption)(text)


def _table(document: dict, problem: str) -> list[dict]:
    rows = []
    for raw in document["constraints"]:
        if not isinstance(raw, dict):
            continue
        rows.append({"Bật": "có" if raw.get("enabled", True) else "tắt", "Mã": raw.get("id"),
                     "Mẫu": f"{raw.get('template')} – {TEMPLATES[raw['template']].name}"
                     if raw.get("template") in TEMPLATES else raw.get("template"),
                     "Mô tả": describe(raw, problem), "Loại": "cứng" if raw.get("mode") == "hard" else "mềm",
                     "Trọng số": str(raw.get("weight", "mặc định")) if raw.get("mode") == "soft" else "—",
                     "Ghi chú": raw.get("note", "")})
    return rows


def _conflict_actions(folder: str, document: dict, last_result, k: str) -> None:
    """Sau lần chạy vô nghiệm có X01: tắt hoặc chuyển sang mềm các ràng buộc xung đột."""
    if not isinstance(last_result, dict):
        return
    ids = []
    for m in last_result.get("messages") or []:
        if m.get("code") == "X01" and isinstance(m.get("refs"), dict):
            ids = list(m["refs"].get("constraint_ids") or [])
    still = {raw.get("id") for raw in document["constraints"]
             if isinstance(raw, dict) and raw.get("enabled", True) and raw.get("mode") == "hard"}
    ids = [i for i in ids if i in still]
    if not ids:
        return
    st.warning(f"Lần chạy trước không xếp được lịch vì xung đột giữa: {', '.join(ids)}.")
    cols = st.columns(2)
    if cols[0].button("Tắt các ràng buộc này", key=f"{k}_x_off"):
        for raw in document["constraints"]:
            if raw.get("id") in ids:
                raw["enabled"] = False
        _save(folder, document)
    if cols[1].button("Chuyển các ràng buộc này sang mềm", key=f"{k}_x_soft"):
        for raw in document["constraints"]:
            if raw.get("id") in ids and not TEMPLATES.get(raw.get("template"), TEMPLATES["U01"]).soft_only:
                raw["mode"] = "soft"
                raw.setdefault("weight", TEMPLATES[raw["template"]].default_weight)
        _save(folder, document)


def _summary(document: dict) -> str:
    on = [r for r in document["constraints"] if isinstance(r, dict) and r.get("enabled", True)]
    hard = sum(1 for r in on if r.get("mode") == "hard")
    return f"{len(on)} đang bật ({hard} cứng, {len(on) - hard} mềm)"


def constraints_section(folder, problem: str, prefix: str, config_path=None, last_result=None,
                        solver: str = "cp-sat") -> None:
    """Phần "Ràng buộc bổ sung" của một bộ dữ liệu (đặt trước nút xếp lịch).

    Bên trong chia tab: Danh sách, Nhập bằng câu, Biểu mẫu, Ca bận giảng viên, Nhập/xuất. Bên dưới khối (ngay trên
    nút xếp lịch) luôn có một dòng cho biết lần xếp tới áp dụng bao nhiêu ràng buộc."""
    folder = str(folder)
    k = _key(prefix, folder)
    document = read_document(folder)
    count = sum(1 for raw in document["constraints"] if isinstance(raw, dict))
    with st.expander(f"Ràng buộc bổ sung ({count})", expanded=count > 0):
        st.caption("Quy định riêng của đơn vị, chọn từ danh mục mẫu U01–U10. Lưu ngay vào constraints.json "
                   "trong thư mục dữ liệu; lần xếp lịch tiếp theo sẽ áp dụng. Chỉ bộ giải CP-SAT hỗ trợ.")
        base = _load_base(folder, problem, config_path)
        if not base.ok:
            st.caption("Hãy sửa lỗi dữ liệu trước khi khai báo ràng buộc bổ sung.")
            return
        instance = base.instance
        if count and solver != "cp-sat":
            st.warning("Bộ giải đang chọn chưa hỗ trợ ràng buộc bổ sung: các ràng buộc chỉ được kiểm tra sau khi xếp.")
        _conflict_actions(folder, document, last_result, k)
        if count:
            messages: list = []
            parse_constraints(document, instance, problem, messages)
            if any(m.level == "error" for m in messages):
                st.error("Tệp ràng buộc có lỗi, chưa xếp lịch được cho tới khi sửa hoặc xóa ràng buộc lỗi.")
            _show_messages([m for m in messages if m.level in ("error", "warning")])
        ids = [raw.get("id") for raw in document["constraints"] if isinstance(raw, dict)]
        tabs = st.tabs([f"Danh sách ({count})", "Nhập bằng câu", "Biểu mẫu", "Ca bận giảng viên", "Nhập/xuất"])
        with tabs[0]:
            _list_tab(folder, document, problem, ids, k)
        with tabs[1]:
            _nl_section(folder, document, instance, problem, ids, k)
        with tabs[2]:
            raw = _form(instance, problem, ids, f"{k}_new")
            if st.button("Thêm ràng buộc", key=f"{k}_add", disabled=raw is None, type="primary"):
                parsed, messages = check_one(raw, instance, problem, ids)
                if parsed is None:
                    _show_messages(messages)
                else:
                    document["constraints"].append(raw)
                    _save(folder, document)
        with tabs[3]:
            _busy_avoid(folder, document, instance, problem, ids, k)
        with tabs[4]:
            _import_export(folder, document, instance, problem, k)
    if count:
        note = "" if solver == "cp-sat" else " (chỉ kiểm tra sau khi xếp, bộ giải này không áp dụng)"
        st.caption(f"Lần xếp lịch tới dùng ràng buộc bổ sung: {_summary(document)}{note}.")


def _list_tab(folder: str, document: dict, problem: str, ids, k: str) -> None:
    if not ids:
        st.caption("Chưa có ràng buộc nào. Thêm bằng câu tiếng Việt, biểu mẫu, hoặc nhập ca bận của giảng viên.")
        return
    st.dataframe(_table(document, problem), hide_index=True, width="stretch")
    cols = st.columns([3, 1, 2, 1, 2], vertical_alignment="bottom")
    chosen = cols[0].selectbox("Chọn ràng buộc để sửa", ids, key=f"{k}_edit")
    raw = next((r for r in document["constraints"] if isinstance(r, dict) and r.get("id") == chosen), None)
    if raw is None:
        return
    if cols[1].button("Tắt" if raw.get("enabled", True) else "Bật", key=f"{k}_toggle", width="stretch"):
        raw["enabled"] = not raw.get("enabled", True)
        _save(folder, document)
    soft_only = TEMPLATES.get(raw.get("template"), TEMPLATES["U01"]).soft_only
    if not soft_only and cols[2].button("Chuyển sang " + ("mềm" if raw.get("mode") == "hard" else "cứng"),
                                        key=f"{k}_mode_switch", width="stretch"):
        raw["mode"] = "soft" if raw.get("mode") == "hard" else "hard"
        if raw["mode"] == "soft":
            raw.setdefault("weight", TEMPLATES[raw["template"]].default_weight)
        _save(folder, document)
    if cols[3].button("Xóa", key=f"{k}_delete", width="stretch"):
        document["constraints"] = [r for r in document["constraints"] if r is not raw]
        _save(folder, document)
    if raw.get("mode") == "soft" and raw.get("template") in TEMPLATES:
        current = raw.get("weight", TEMPLATES[raw["template"]].default_weight)
        current = current if isinstance(current, int) and current >= 0 else 0
        weight = cols[4].number_input("Trọng số", 0, 100000, current, key=f"{k}_w_{chosen}")
        if weight != current:
            raw["weight"] = int(weight)
            _save(folder, document)


def _import_export(folder: str, document: dict, instance, problem: str, k: str) -> None:
    st.download_button("Tải constraints.json", json.dumps(document, ensure_ascii=False, indent=2),
                       file_name="constraints.json", mime="application/json", key=f"{k}_export")
    uploaded = st.file_uploader("Nhập constraints.json (thay toàn bộ danh sách hiện có)", type=["json"],
                                key=f"{k}_import")
    if uploaded is not None and st.button("Thay bằng tệp đã chọn", key=f"{k}_import_go"):
        try:
            data = json.loads(uploaded.getvalue().decode("utf-8-sig"))
        except (UnicodeError, json.JSONDecodeError) as e:
            st.error(f"Tệp không đúng JSON: {e}")
        else:
            messages = []
            if parse_constraints(data, instance, problem, messages) is None:
                st.error("Tệp có lỗi, chưa nhập.")
                _show_messages([m for m in messages if m.level == "error"])
            else:
                _save(folder, data if isinstance(data, dict) else {"version": 1, "constraints": data})


def _busy_avoid(folder: str, document: dict, instance, problem: str, ids, k: str) -> None:
    """Ca bận (U01 cứng: loại khỏi lựa chọn) và ca muốn tránh (U01 mềm: vẫn dùng được khi cần) của một giảng viên,
    nhập ở hai trường riêng (kế hoạch CT1 mục 1.2)."""
    st.caption("Ca bận: không bao giờ xếp (ràng buộc cứng). Ca muốn tránh: hạn chế xếp, vẫn dùng được khi cần "
               "(ràng buộc mềm). Mỗi lần lưu tạo tối đa hai ràng buộc U01.")
    lecturers = _options("lecturer", instance, problem)
    if not lecturers:
        st.caption("Dữ liệu không có giảng viên.")
        return
    cols = st.columns([3, 1])
    g = _pick("Giảng viên", lecturers, f"{k}_ba_lec", multi=False, container=cols[0])
    weight = cols[1].number_input("Trọng số ca muốn tránh", 0, 100000, TEMPLATES["U01"].default_weight,
                                  key=f"{k}_ba_weight")
    slots = {}
    for t in sorted(instance.slots):
        day = t[0].isoformat() if problem == "A" else t[0]
        slots[(day, t[1])] = (f"{WEEKDAY_NAMES[t[0].isoweekday() + 1]} {t[0].strftime('%d/%m')} ca {t[1]}"
                              if problem == "A" else f"{WEEKDAY_NAMES[t[0]]} ca {t[1]}")
    cols = st.columns(2)
    busy = cols[0].multiselect("Ca bận (không xếp)", list(slots), format_func=slots.get, key=f"{k}_ba_busy",
                               placeholder="Chọn ca…")
    avoid = cols[1].multiselect("Ca muốn tránh (vẫn xếp được nếu cần)", list(slots), format_func=slots.get,
                                key=f"{k}_ba_avoid", placeholder="Chọn ca…")
    if not st.button("Lưu ca bận/ca muốn tránh", key=f"{k}_ba_save", disabled=g is None or not (busy or avoid),
                     type="primary"):
        return
    day_key = "date" if problem == "A" else "weekday"
    new, taken = [], list(ids)
    for chosen, mode in ((busy, "hard"), (avoid, "soft")):
        if not chosen:
            continue
        raw = {"id": _next_id(taken), "template": "U01", "enabled": True, "mode": mode,
               "params": {"target": {"type": "lecturer", "ids": [g]},
                          "slots": [{day_key: d, "period": p} for d, p in chosen]},
               "note": f"{'Ca bận' if mode == 'hard' else 'Ca muốn tránh'} của {g}"}
        if mode == "soft":
            raw["weight"] = int(weight)
        parsed, messages = check_one(raw, instance, problem, taken)
        if parsed is None:
            _show_messages(messages)
            return
        new.append(raw)
        taken.append(raw["id"])
    document["constraints"].extend(new)
    _save(folder, document)


def _example(instance, problem: str) -> str:
    """Câu ví dụ dùng tên có thật trong dữ liệu đang chọn."""
    if problem == "A":
        names = [c.name or c.course_id for c in instance.courses.values()][:2]
        if len(names) == 2:
            return f"{names[0]} phải thi trước {names[1]} ít nhất 2 ngày"
        return "Mỗi giám thị coi tối đa 2 ca một ngày"
    lecturer = next(iter(instance.lecturers.values()), None)
    who = f"Giảng viên {lecturer.name or lecturer.lecturer_id}" if lecturer else "Mỗi giảng viên"
    return f"{who} chỉ dạy buổi sáng" if lecturer else "Mỗi giảng viên dạy không quá 3 ca một ngày"


def _nl_section(folder: str, document: dict, instance, problem: str, ids, k: str) -> None:
    """CT4: gõ yêu cầu bằng tiếng Việt, xem đề xuất, sửa, rồi mới thêm."""
    from src.nl_constraints import (ProviderUnavailable, get_provider, interpret, provider_configured, provider_name,
                                    send_lecturer_names)
    if not provider_configured():
        st.caption("Chưa cấu hình dịch vụ ngôn ngữ (biến môi trường NL_CONSTRAINTS_PROVIDER, ví dụ gemini). Vẫn thêm "
                   "được bằng tab Biểu mẫu.")
        return
    lecturers = ("mã và tên giảng viên (đặt NL_CONSTRAINTS_LECTURER_NAMES=0 để chỉ gửi mã)" if send_lecturer_names()
                 else "mã giảng viên (không gửi tên, câu cần ghi mã, ví dụ GV05)")
    st.caption(f"Dịch vụ: {provider_name()}. Câu bạn gõ được gửi ra ngoài kèm danh mục mẫu, mã/tên môn, lớp, phòng, "
               f"tòa nhà và {lecturers}. Không gửi dữ liệu sinh viên. Đề xuất chỉ được thêm sau khi bạn xác nhận.")
    text = st.text_input("Yêu cầu", key=f"{k}_nl_text", placeholder=f"Ví dụ: {_example(instance, problem)}")
    state_key = f"{k}_nl_proposal"
    if st.button("Phân tích câu", key=f"{k}_nl_go", disabled=not text.strip(), type="primary"):
        try:
            provider = get_provider()
        except ProviderUnavailable as e:
            st.error(str(e))
            return
        with st.spinner("Đang phân tích..."):
            proposal = interpret(text, instance, problem, provider, ids)
        st.session_state[state_key] = proposal
    proposal = st.session_state.get(state_key)
    if proposal is None:
        return
    if proposal.status in ("unsupported", "ambiguous", "error", "invalid"):
        label = {"unsupported": "Chưa hỗ trợ loại ràng buộc này", "ambiguous": "Câu chưa đủ rõ",
                 "error": "Lỗi dịch vụ", "invalid": "Đề xuất không hợp lệ"}[proposal.status]
        hint = f" Mẫu gần nhất: {proposal.closest_template}." if proposal.closest_template else ""
        st.warning(f"{label}: {proposal.reason}{hint}")
        if proposal.constraint is None:
            return
    else:
        st.info(f"Đề xuất: {proposal.description}")
    edited = st.text_area("Kiểm tra và sửa nếu cần (JSON)", json.dumps(proposal.constraint, ensure_ascii=False,
                                                                       indent=2), key=f"{k}_nl_json_{id(proposal)}",
                          height=220)
    cols = st.columns(2)
    if cols[0].button("Xác nhận và thêm", key=f"{k}_nl_add"):
        try:
            raw = json.loads(edited)
        except json.JSONDecodeError as e:
            st.error(f"JSON không hợp lệ: {e}")
            return
        parsed, messages = check_one(raw, instance, problem, ids)
        if parsed is None:
            _show_messages(messages)
            return
        document["constraints"].append(raw)
        st.session_state.pop(state_key, None)
        _save(folder, document)
    if cols[1].button("Bỏ đề xuất", key=f"{k}_nl_drop"):
        st.session_state.pop(state_key, None)
        st.rerun()


def results_section(table: dict) -> None:
    """Kết quả từng ràng buộc bổ sung trên lịch (khóa custom_constraints của schedule.json/timetable.json)."""
    rows = table.get("custom_constraints") or []
    if not rows:
        return
    st.subheader("Ràng buộc bổ sung")
    st.dataframe([{"Mã": r["id"], "Mẫu": r["template"], "Mô tả": r["description"],
                   "Loại": "cứng" if r["mode"] == "hard" else "mềm",
                   "Kết quả": "tắt" if not r["enabled"] else "chưa có lịch" if r["violations"] is None
                   else "thỏa" if r["satisfied"] else f"vi phạm {r['violations']} lần",
                   "Điểm phạt": r["penalty"], "Chi tiết": "; ".join(r.get("details") or [])}
                  for r in rows], hide_index=True, width="stretch")
