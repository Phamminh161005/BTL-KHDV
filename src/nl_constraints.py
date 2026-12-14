"""CT4: nhập ràng buộc bổ sung bằng câu tiếng Việt.

Câu của cán bộ (ví dụ "Giải tích 1 phải thi trước Giải tích 2 ít nhất 2 ngày") được gửi tới một mô hình ngôn ngữ
kèm danh mục mẫu U01–U10 và danh sách mã/tên của môn, lớp, giảng viên, phòng. Mô hình trả về JSON của đúng một mẫu,
hoặc báo câu chưa hỗ trợ / còn mơ hồ. Kết quả luôn đi qua bộ kiểm tra của CT1 (custom_constraints.check_one) và
giao diện chỉ thêm ràng buộc sau khi cán bộ xác nhận. CT4 không tạo loại ràng buộc mới.

Nhà cung cấp mô hình ngôn ngữ chọn bằng biến môi trường NL_CONSTRAINTS_PROVIDER:

- "gemini": Gemini của Google (src/nl_gemini.py, khóa trong GEMINI_API_KEY), nhà cung cấp dùng chính thức;
- "ten_module:ham_tao": nạp một nhà cung cấp khác, là lớp có phương thức `complete(system, user, schema)` trả về
  chuỗi JSON (hoặc dict);
- hoặc gọi register_provider("ten", ham_tao) rồi đặt NL_CONSTRAINTS_PROVIDER="ten".

Khóa API do module của nhà cung cấp tự đọc từ biến môi trường; không ghi vào mã nguồn hay tệp cấu hình.
Không có nhà cung cấp hoặc gọi lỗi thì tính năng tự ẩn/báo lỗi, nhập bằng biểu mẫu của CT1 vẫn dùng bình thường.

Dữ liệu gửi đi: danh mục mẫu, mã và tên môn/lớp/nhóm/giảng viên/phòng/tòa nhà/khoa, danh sách ngày/thứ của ca.
KHÔNG gửi sinh viên (enrollments.csv), sĩ số chi tiết theo sinh viên hay lịch bận. Đặt NL_CONSTRAINTS_LECTURER_NAMES=0
để không gửi tên giảng viên (chỉ gửi mã) khi dùng dữ liệu thật.
"""
from __future__ import annotations

import importlib
import json
import os
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Optional, Protocol

from src.custom_constraints import (CLASS_TYPES, EXAM_TYPES, TARGET_TYPES, TEMPLATES, WEEKDAY_NAMES, check_one,
                                    departments, describe)
from src.instance import Message

PROVIDER_ENV = "NL_CONSTRAINTS_PROVIDER"
STATUSES = ("ok", "unsupported", "ambiguous")


class Provider(Protocol):
    """Giao diện tối thiểu của một nhà cung cấp mô hình ngôn ngữ."""

    def complete(self, system: str, user: str, schema: dict) -> Any:
        """Trả lời user theo chỉ dẫn system; kết quả là chuỗi JSON hoặc dict đúng lược đồ schema."""
        ...


class ProviderUnavailable(RuntimeError):
    pass


_REGISTRY: dict[str, Callable[[], Provider]] = {}
# Nhà cung cấp có sẵn, nạp khi cần (không import SDK hay đọc khóa khi chưa dùng)
BUILTIN = {"gemini": "src.nl_gemini:make_provider"}


def register_provider(name: str, factory: Callable[[], Provider]) -> None:
    _REGISTRY[name] = factory


def provider_configured() -> bool:
    return bool(os.environ.get(PROVIDER_ENV, "").strip())


def provider_name() -> str:
    return os.environ.get(PROVIDER_ENV, "").strip()


def send_lecturer_names() -> bool:
    """Gửi tên giảng viên cho mô hình ngôn ngữ (mặc định có); NL_CONSTRAINTS_LECTURER_NAMES=0 để chỉ gửi mã."""
    return os.environ.get("NL_CONSTRAINTS_LECTURER_NAMES", "1").strip() != "0"


def get_provider() -> Optional[Provider]:
    """Nhà cung cấp theo NL_CONSTRAINTS_PROVIDER; None nếu chưa cấu hình. Cấu hình sai thì ProviderUnavailable."""
    spec = os.environ.get(PROVIDER_ENV, "").strip()
    if not spec:
        return None
    if spec in _REGISTRY:
        return _REGISTRY[spec]()
    spec = BUILTIN.get(spec.lower(), spec)
    if ":" not in spec:
        raise ProviderUnavailable(f"{PROVIDER_ENV}={spec!r}: cần dạng 'module:ham_tao' hoặc tên đã đăng ký")
    module_name, attr = spec.split(":", 1)
    try:
        factory = getattr(importlib.import_module(module_name), attr)
    except (ImportError, AttributeError) as e:
        raise ProviderUnavailable(f"Không nạp được nhà cung cấp {spec!r}: {e}") from e
    return factory()


# ------------------------------------------------------------------------------------------------ ngữ cảnh gửi đi

def build_context(instance, problem: str, include_lecturer_names: bool = True) -> dict:
    """Danh sách mã/tên dùng để ánh xạ tên trong câu về mã. Không có dữ liệu sinh viên."""
    def lecturer(g):
        return {"id": g.lecturer_id, "name": g.name} if include_lecturer_names else {"id": g.lecturer_id}

    rooms = [{"id": r.room_id, "name": r.name, "building": r.building, "type": r.room_type}
             for r in instance.rooms.values()]

    def with_department(entry, unit):
        if getattr(unit, "department", ""):
            entry["department"] = unit.department
        return entry

    if problem == "A":
        days = sorted({d for d, _ in instance.slots})
        return {
            "problem": "A (lịch thi; ca theo ngày cụ thể, dùng date YYYY-MM-DD hoặc weekday 2–8, 8 = Chủ nhật)",
            "courses": [with_department({"id": c.course_id, "name": c.name, "exam_type": c.exam_type}, c)
                        for c in instance.courses.values()],
            "departments": sorted(departments(instance, "A")),
            "lecturers": [lecturer(g) for g in instance.lecturers.values()],
            "rooms": rooms,
            "buildings": sorted({r.building for r in instance.rooms.values() if r.building}),
            "exam_days": [{"date": d.isoformat(), "weekday": d.isoweekday() + 1,
                           "label": WEEKDAY_NAMES[d.isoweekday() + 1]} for d in days],
            "periods": {"1": "07:00–09:30", "2": "09:40–12:10", "3": "13:00–15:30", "4": "15:40–18:10"},
        }
    return {
        "problem": "B (thời khóa biểu tuần; ca theo thứ, dùng weekday 2–7)",
        "classes": [with_department({"id": k.class_id, "name": k.name, "course_id": k.course_id,
                                     "type": "lab" if k.needs_lab else "lecture", "lecturer_id": k.lecturer_id}, k)
                    for k in instance.classes.values()],
        "departments": sorted(departments(instance, "B")),
        "groups": sorted(instance.groups),
        "lecturers": [lecturer(g) for g in instance.lecturers.values()],
        "rooms": rooms,
        "buildings": sorted({r.building for r in instance.rooms.values() if r.building}),
        "weekdays": sorted({d for d, _ in instance.slots}),
        "periods": {"1": "07:00–09:30", "2": "09:40–12:10", "3": "13:00–15:30", "4": "15:40–18:10"},
    }


RESPONSE_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "status": {"type": "string", "enum": list(STATUSES)},
        "constraint": {
            "type": ["object", "null"],
            "properties": {
                "template": {"type": "string", "enum": sorted(TEMPLATES)},
                "mode": {"type": "string", "enum": ["hard", "soft"]},
                "weight": {"type": ["integer", "null"]},
                "params": {"type": "object"},
            },
            "required": ["template", "mode", "params"],
        },
        "reason": {"type": ["string", "null"]},
        "closest_template": {"type": ["string", "null"]},
    },
    "required": ["status"],
}


def _catalog_text(problem: str) -> str:
    lines = []
    for code, t in TEMPLATES.items():
        if problem not in t.problems:
            continue
        types = TARGET_TYPES.get((code, problem))
        target = f"; target.type thuộc {list(types)}" if types else ""
        extra = " (chỉ mềm)" if t.soft_only else ""
        lines.append(f"- {code} {t.name}{extra}: {t.help} Tham số: {', '.join(t.params)} "
                     f"(bắt buộc: {', '.join(t.required)}){target}.")
    return "\n".join(lines)


def system_prompt(problem: str) -> str:
    return f"""Bạn chuyển một yêu cầu xếp lịch viết bằng tiếng Việt thành ĐÚNG MỘT ràng buộc thuộc danh mục dưới đây.
Không tự tạo mẫu mới, không đoán. Chỉ trả về một đối tượng JSON theo lược đồ đã cho, không thêm chữ nào khác.

Danh mục cho bài {problem}:
{_catalog_text(problem)}

Quy ước tham số:
- target: {{"type": <loại>, "ids": [<mã>, ...]}} hoặc "ids": "*" cho tất cả. Chỉ dùng mã có trong ngữ cảnh.
  exam_type: {list(EXAM_TYPES)}; class_type: {list(CLASS_TYPES)}.
  department (khoa/ngành) chỉ dùng khi danh sách "departments" trong ngữ cảnh khác rỗng và có đúng tên đó;
  nếu câu nói tới khoa/ngành mà dữ liệu không có thì trả "ambiguous".
- slots: danh sách {{"date": "YYYY-MM-DD"}} (chỉ bài A) hoặc {{"weekday": 2..7}} (Thứ 2..Thứ 7, Chủ nhật = 8 ở bài A),
  kèm "period": null (cả ngày), một số 1–4, hoặc danh sách số. Buổi sáng = [1, 2], buổi chiều = [3, 4].
  Bỏ date/weekday nghĩa là mọi ngày. U03 cần ngày và đúng một ca cho mỗi phần tử.
- U04: "before", "after" là mã môn, "min_days" là số ngày tối thiểu (0 nếu chỉ cần thi sau).
- U07: "max_per_day"; U08: "max_days"; U09: "rooms" và/hoặc "buildings".
- mode: "hard" khi câu là quy định bắt buộc, khẳng định chắc chắn ("phải", "bắt buộc", "không được", "cấm",
  "chỉ", "không xếp", "không học/thi/dạy", "bận", "cố định"); "soft" khi là mong muốn ("nên", "hạn chế", "ưu tiên",
  "tránh", "muốn", "cố gắng"). Không rõ thì "soft". weight để null (dùng mặc định).

Trả lời:
- {{"status": "ok", "constraint": {{"template": ..., "mode": ..., "weight": null, "params": {{...}}}}}}
- {{"status": "unsupported", "reason": "...", "closest_template": "U0x" hoặc null}} khi không mẫu nào biểu diễn được.
- {{"status": "ambiguous", "reason": "..."}} khi câu thiếu thông tin hoặc tên không khớp duy nhất một mã
  (ví dụ nói "khoa CNTT" nhưng dữ liệu không có cột khoa).
"""


def user_prompt(text: str, context: dict) -> str:
    return ("Ngữ cảnh dữ liệu (JSON):\n" + json.dumps(context, ensure_ascii=False) +
            "\n\nYêu cầu của cán bộ:\n" + text.strip())


# ------------------------------------------------------------------------------------------------ phân tích

@dataclass
class Proposal:
    """Đề xuất từ một câu. status: ok, unsupported, ambiguous, invalid (sai lược đồ/không qua kiểm tra), error."""
    status: str
    text: str
    constraint: Optional[dict] = None
    description: str = ""
    reason: str = ""
    closest_template: Optional[str] = None
    messages: list[Message] = field(default_factory=list)


def next_id(existing) -> str:
    taken = set(existing)
    n = 1
    while f"c{n}" in taken:
        n += 1
    return f"c{n}"


def _parse_reply(reply: Any) -> dict:
    if isinstance(reply, dict):
        return reply
    if not isinstance(reply, str):
        raise ValueError(f"kiểu trả lời không hỗ trợ: {type(reply).__name__}")
    text = reply.strip()
    fenced = re.match(r"^```(?:json)?\s*(.*?)\s*```$", text, re.S)
    if fenced:
        text = fenced.group(1)
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("trả lời phải là một đối tượng JSON")
    return data


def interpret(text: str, instance, problem: str, provider: Provider, existing_ids=(),
              include_lecturer_names: Optional[bool] = None) -> Proposal:
    """Phân tích một câu thành đề xuất ràng buộc. Không lưu gì: giao diện thêm sau khi cán bộ xác nhận."""
    if not text or not text.strip():
        return Proposal("error", text or "", reason="Câu trống")
    if include_lecturer_names is None:
        include_lecturer_names = send_lecturer_names()
    try:
        reply = provider.complete(system_prompt(problem),
                                  user_prompt(text, build_context(instance, problem, include_lecturer_names)),
                                  RESPONSE_SCHEMA)
    except Exception as e:      # lỗi mạng, hết hạn mức, khóa sai… của nhà cung cấp bất kỳ
        return Proposal("error", text, reason=f"Không gọi được dịch vụ ngôn ngữ: {e}")
    try:
        data = _parse_reply(reply)
    except (ValueError, json.JSONDecodeError) as e:
        return Proposal("invalid", text, reason=f"Trả lời không đúng JSON: {e}")
    status = data.get("status")
    if status not in STATUSES:
        return Proposal("invalid", text, reason=f"Trạng thái lạ: {status!r}")
    reason = str(data.get("reason") or "")
    if status == "unsupported":
        closest = data.get("closest_template")
        closest = closest if isinstance(closest, str) and closest in TEMPLATES else None
        return Proposal("unsupported", text, reason=reason or "Chưa hỗ trợ loại ràng buộc này",
                        closest_template=closest)
    if status == "ambiguous":
        return Proposal("ambiguous", text, reason=reason or "Câu chưa đủ rõ để chọn mẫu và đối tượng")
    body = data.get("constraint")
    if not isinstance(body, dict):
        return Proposal("invalid", text, reason="Thiếu 'constraint' trong trả lời")
    params = body.get("params")
    if isinstance(params, dict):
        # Mô hình đôi khi ghi tham số tùy chọn không dùng thành [] hoặc null: coi như không ghi
        params = {k: v for k, v in params.items() if v not in (None, [], {}, "")}
    raw = {"id": next_id(existing_ids), "template": body.get("template"), "enabled": True,
           "mode": body.get("mode", "soft"), "params": params}
    if isinstance(body.get("weight"), int) and not isinstance(body.get("weight"), bool):
        raw["weight"] = body["weight"]
    elif raw["mode"] == "soft" and isinstance(raw["template"], str) and raw["template"] in TEMPLATES:
        raw["weight"] = TEMPLATES[raw["template"]].default_weight
    raw["note"] = text.strip()
    parsed, messages = check_one(raw, instance, problem, existing_ids)
    if parsed is None:
        errors = "; ".join(m.message for m in messages if m.level == "error")
        return Proposal("invalid", text, constraint=raw, reason=f"Đề xuất không qua kiểm tra: {errors}",
                        messages=messages)
    return Proposal("ok", text, constraint=raw, description=describe(raw, problem), messages=messages)
