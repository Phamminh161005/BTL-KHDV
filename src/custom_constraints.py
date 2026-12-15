"""Ràng buộc bổ sung do cán bộ khai báo (CT1, mẫu U01–U10), dùng chung cho bài A và bài B.

Tệp tùy chọn `constraints.json` nằm trong thư mục bộ dữ liệu. Không có tệp thì hệ thống chạy như trước. Mỗi ràng
buộc chọn một mẫu trong danh mục TEMPLATES, có `id` riêng, là cứng (`hard`, lịch phải thỏa) hoặc mềm (`soft`, phạt
theo `weight` trong hàm mục tiêu):

    {"version": 1,
     "constraints": [
       {"id": "c1", "template": "U01", "enabled": true, "mode": "hard",
        "params": {"target": {"type": "course", "ids": ["MAT1099"]},
                   "slots": [{"weekday": 7, "period": null}]},
        "note": "Không thi Thứ 7"}]}

Module gồm bốn phần:
1. Đọc và kiểm tra (`load_constraints`, `parse_constraints`): thông báo C01–C09, mã đối tượng được giải thành tập
   cụ thể (môn, lớp, giảng viên, phòng, ca) trên Instance hoặc InstanceB.
2. Mô tả tiếng Việt (`describe`) sinh từ tham số, dùng cho giao diện và thông báo.
3. Gắn vào mô hình CP-SAT (`apply_constraints`) qua một `ModelView` trung lập, để cùng một mã dùng được cho bài A
   (single, hai pha, LNS) và bài B. Ràng buộc cứng có thể gắn biến bật/tắt để chẩn đoán xung đột (giả định).
4. Kiểm tra trên lịch đã xếp (`evaluate`), độc lập với mô hình: đếm số lần vi phạm của từng ràng buộc. Điểm phạt
   của ràng buộc mềm = weight × số lần vi phạm; ràng buộc cứng có số lần vi phạm > 0 là lịch không hợp lệ.

Đơn vị "số lần vi phạm" của từng mẫu (mô hình và bộ kiểm tra dùng cùng định nghĩa):
- U01, U02: số lượt thi/buổi học rơi vào ca không được phép; với đối tượng phòng là số cặp (lượt, phòng); với
  giảng viên ở bài A là số ca coi thi.
- U03: số ca cố định còn thiếu lượt/buổi + số lượt ở ca khác (bài A) + số lần dùng phòng ngoài danh sách.
- U04: số cặp (lượt của môn trước, lượt của môn sau) sai thứ tự hoặc cách nhau chưa đủ số ngày.
- U05: số cặp môn liền nhau trong danh sách không bắt đầu ở cùng các ca.
- U06: tổng theo ngày của (số mục có lịch trong ngày − 1).
- U07: tổng theo giảng viên và ngày của số ca vượt giới hạn.
- U08: tổng theo giảng viên của số ngày vượt giới hạn.
- U09: số lần dùng phòng ngoài tập phòng được phép.
- U10: số ca trống nằm giữa hai buổi dạy trong cùng một ngày.
"""
from __future__ import annotations

import copy
import datetime as dt
import json
import os
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from src.instance import Message

FILE_NAME = "constraints.json"
VERSION = 1
ID_RE = re.compile(r"^[A-Za-z0-9_.\-]{1,50}$")
WEEKDAY_NAMES = {2: "Thứ 2", 3: "Thứ 3", 4: "Thứ 4", 5: "Thứ 5", 6: "Thứ 6", 7: "Thứ 7", 8: "Chủ nhật"}
MODES = ("hard", "soft")


@dataclass(frozen=True)
class Template:
    code: str
    name: str
    problems: tuple[str, ...]          # bài áp dụng
    params: tuple[str, ...]            # khóa tham số được phép
    required: tuple[str, ...]          # khóa bắt buộc
    soft_only: bool = False
    default_weight: int = 50
    help: str = ""


TEMPLATES: dict[str, Template] = {t.code: t for t in (
    Template("U01", "Cấm khung giờ", ("A", "B"), ("target", "slots"), ("target", "slots"),
             help="Đối tượng không được xếp vào các ca đã chọn."),
    Template("U02", "Chỉ trong khung giờ", ("A", "B"), ("target", "slots"), ("target", "slots"),
             help="Đối tượng chỉ được xếp vào các ca đã chọn."),
    Template("U03", "Cố định vị trí", ("A", "B"), ("target", "slots", "rooms"), ("target", "slots"),
             default_weight=100,
             help="Bài A: môn chỉ thi ở các ca đã chọn, mỗi ca một lượt. Bài B: lớp có buổi học ở các ca đã chọn. "
                  "Có thể giới hạn phòng."),
    Template("U04", "Thứ tự", ("A",), ("before", "after", "min_days"), ("before", "after"),
             help="Môn sau thi sau môn trước ít nhất min_days ngày (0: chỉ cần thi sau)."),
    Template("U05", "Cùng ca", ("A",), ("target",), ("target",),
             help="Các môn trong danh sách bắt đầu ở cùng các ca (ví dụ dùng chung đề)."),
    Template("U06", "Khác ngày", ("A", "B"), ("target",), ("target",),
             help="Không có hai mục nào trong danh sách được xếp cùng một ngày."),
    Template("U07", "Giới hạn ca mỗi ngày", ("A", "B"), ("target", "max_per_day"), ("target", "max_per_day"),
             help="Bài A: số ca coi thi mỗi ngày; bài B: số ca dạy mỗi ngày."),
    Template("U08", "Giới hạn số ngày", ("A", "B"), ("target", "max_days"), ("target", "max_days"),
             help="Bài A: số ngày coi thi trong đợt; bài B: số ngày dạy trong tuần."),
    Template("U09", "Giới hạn phòng", ("A", "B"), ("target", "rooms", "buildings"), ("target",),
             help="Đối tượng chỉ dùng các phòng hoặc tòa nhà đã chọn."),
    Template("U10", "Dồn lịch", ("B",), ("target",), ("target",), soft_only=True, default_weight=10,
             help="Hạn chế ca trống giữa hai buổi dạy trong cùng một ngày của giảng viên (chỉ mềm)."),
)}

# Loại đối tượng được phép theo (mẫu, bài)
TARGET_TYPES: dict[tuple[str, str], tuple[str, ...]] = {
    ("U01", "A"): ("course", "exam_type", "department", "lecturer", "room", "building"),
    ("U02", "A"): ("course", "exam_type", "department", "lecturer", "room", "building"),
    ("U03", "A"): ("course",),
    ("U05", "A"): ("course",),
    ("U06", "A"): ("course",),
    ("U07", "A"): ("lecturer",),
    ("U08", "A"): ("lecturer",),
    ("U09", "A"): ("course", "exam_type", "department"),
    ("U01", "B"): ("class", "course", "group", "class_type", "department", "lecturer", "room", "building"),
    ("U02", "B"): ("class", "course", "group", "class_type", "department", "lecturer", "room", "building"),
    ("U03", "B"): ("class",),
    ("U06", "B"): ("class", "course", "group"),
    ("U07", "B"): ("lecturer",),
    ("U08", "B"): ("lecturer",),
    ("U09", "B"): ("class", "course", "group", "class_type", "department", "lecturer"),
    ("U10", "B"): ("lecturer",),
}
TARGET_LABELS = {"course": "môn", "exam_type": "hình thức thi", "lecturer": "giảng viên", "room": "phòng",
                 "building": "tòa nhà", "class": "lớp", "group": "nhóm sinh viên", "class_type": "loại lớp",
                 "department": "khoa/ngành"}
EXAM_TYPES = {"written": "thi viết", "computer": "thi máy"}
CLASS_TYPES = {"lab": "thực hành (phòng máy)", "lecture": "lý thuyết"}


@dataclass
class CustomConstraint:
    """Một ràng buộc bổ sung đã kiểm tra. `raw` là bản gốc để lưu lại; các trường còn lại đã giải thành tập cụ thể."""
    id: str
    template: str
    mode: str
    weight: int
    enabled: bool
    raw: dict
    level: str = "schedule"                 # "schedule" (ca, phòng) hoặc "duty" (ca coi thi/dạy của giảng viên)
    scope: str = "units"                    # U01/U02: "units", "rooms" hoặc "lecturers"
    units: frozenset = frozenset()          # bài A: mã môn; bài B: mã lớp
    items: tuple = ()                       # U05/U06: các mục, mỗi mục là tập đơn vị
    lecturers: frozenset = frozenset()
    target_rooms: frozenset = frozenset()   # U01/U02 khi đối tượng là phòng/tòa nhà
    slots: frozenset = frozenset()          # U01/U02: ca bị cấm (U02 đã lấy phần bù)
    fixed: tuple = ()                       # U03: các ca cố định
    rooms: Optional[frozenset] = None       # U03/U09: phòng được phép
    before: str = ""
    after: str = ""
    min_days: int = 0
    limit: int = 0

    @property
    def hard(self) -> bool:
        return self.mode == "hard"

    @property
    def label(self) -> str:
        return f"{self.id} ({self.template})"


def active(instance) -> list[CustomConstraint]:
    """Các ràng buộc bổ sung đang bật của instance (rỗng nếu không có)."""
    return [c for c in getattr(instance, "custom", None) or [] if c.enabled]


def empty_document() -> dict:
    return {"version": VERSION, "constraints": []}


# ------------------------------------------------------------------------------------------------ ca và ngày

def slot_weekday(slot, problem: str) -> int:
    """Thứ của ca: bài A tính từ ngày (Thứ 2 = 2, …, Chủ nhật = 8); bài B là chính weekday."""
    day = slot[0]
    return day.isoweekday() + 1 if problem == "A" else int(day)


def slot_text(slot, problem: str) -> str:
    day, period = slot
    if problem == "A":
        return f"{WEEKDAY_NAMES[day.isoweekday() + 1]} {day.strftime('%d/%m/%Y')} ca {period}"
    return f"{WEEKDAY_NAMES.get(int(day), f'Thứ {day}')} ca {period}"


def _periods_text(periods) -> str:
    if periods is None:
        return "cả ngày"
    if isinstance(periods, int):
        periods = [periods]
    periods = sorted(periods)
    if periods == [1, 2]:
        return "buổi sáng (ca 1, 2)"
    if periods == [3, 4]:
        return "buổi chiều (ca 3, 4)"
    return "ca " + ", ".join(str(p) for p in periods)


def _slot_item_text(item: dict) -> str:
    if not isinstance(item, dict):
        return str(item)
    if item.get("date"):
        try:
            day = dt.date.fromisoformat(str(item["date"]))
            where = f"{WEEKDAY_NAMES[day.isoweekday() + 1]} {day.strftime('%d/%m/%Y')}"
        except ValueError:
            where = f"ngày {item['date']}"
    elif item.get("weekday") is not None:
        where = WEEKDAY_NAMES.get(item["weekday"], f"thứ {item['weekday']}")
    else:
        return f"{_periods_text(item.get('period'))} mọi ngày"
    return f"{where} {_periods_text(item.get('period'))}"


# ------------------------------------------------------------------------------------------------ mô tả

def _target_text(target, problem: str) -> str:
    if not isinstance(target, dict):
        return "?"
    kind, ids = target.get("type"), target.get("ids")
    if ids == "*":
        return {"course": "mọi môn", "lecturer": "mọi giảng viên", "class": "mọi lớp", "room": "mọi phòng",
                "group": "mọi nhóm"}.get(kind, f"mọi {TARGET_LABELS.get(kind, kind)}")
    ids = ids if isinstance(ids, list) else [ids]
    names = ", ".join(str(i) for i in ids)
    if kind == "exam_type":
        return "các môn " + ", ".join(EXAM_TYPES.get(i, str(i)) for i in ids)
    if kind == "class_type":
        return "các lớp " + ", ".join(CLASS_TYPES.get(i, str(i)) for i in ids)
    if kind == "building":
        return f"các phòng tòa {names}"
    if kind == "department":
        return f"các {'môn' if problem == 'A' else 'lớp'} của khoa/ngành {names}"
    if kind == "course" and problem == "B":
        return f"các lớp của môn {names}"
    if kind == "lecturer" and problem == "B":
        return f"giảng viên {names}"
    return f"{TARGET_LABELS.get(kind, kind)} {names}"


def describe(raw: dict, problem: str) -> str:
    """Mô tả tiếng Việt sinh từ tham số (không dùng câu chữ tự do của người dùng hay mô hình ngôn ngữ)."""
    template = raw.get("template")
    p = raw.get("params") if isinstance(raw.get("params"), dict) else {}
    target = _target_text(p.get("target"), problem)
    slots = p.get("slots") if isinstance(p.get("slots"), list) else []
    slots_text = "; ".join(_slot_item_text(s) for s in slots) or "(chưa chọn ca)"
    rooms = list(p.get("rooms") or []) if isinstance(p.get("rooms"), list) else []
    buildings = list(p.get("buildings") or []) if isinstance(p.get("buildings"), list) else []
    duty = "coi thi" if problem == "A" else "dạy"
    if template == "U01":
        text = f"Không xếp {target} vào {slots_text}"
        if isinstance(p.get("target"), dict) and p["target"].get("type") == "lecturer" and problem == "A":
            text = f"Không phân {target} coi thi vào {slots_text}"
    elif template == "U02":
        text = f"Chỉ xếp {target} vào {slots_text}"
        if isinstance(p.get("target"), dict) and p["target"].get("type") == "lecturer" and problem == "A":
            text = f"Chỉ phân {target} coi thi vào {slots_text}"
    elif template == "U03":
        where = f" tại phòng {', '.join(rooms)}" if rooms else ""
        verb = "thi" if problem == "A" else "có buổi học"
        text = f"Cố định {target} {verb} vào {slots_text}{where}"
    elif template == "U04":
        k = p.get("min_days", 0)
        gap = f" ít nhất {k} ngày" if isinstance(k, int) and k > 0 else ""
        text = f"Môn {p.get('after', '?')} thi sau môn {p.get('before', '?')}{gap}"
    elif template == "U05":
        text = f"Các môn {', '.join(map(str, (p.get('target') or {}).get('ids') or []))} thi cùng ca"
    elif template == "U06":
        text = f"Không xếp cùng ngày: {target}"
    elif template == "U07":
        text = f"{target[0].upper() + target[1:]} {duty} tối đa {p.get('max_per_day', '?')} ca mỗi ngày"
    elif template == "U08":
        span = "trong đợt thi" if problem == "A" else "mỗi tuần"
        text = f"{target[0].upper() + target[1:]} {duty} tối đa {p.get('max_days', '?')} ngày {span}"
    elif template == "U09":
        allowed = []
        if rooms:
            allowed.append("phòng " + ", ".join(rooms))
        if buildings:
            allowed.append("tòa " + ", ".join(buildings))
        text = f"{target[0].upper() + target[1:]} chỉ dùng {' hoặc '.join(allowed) or '(chưa chọn phòng)'}"
    elif template == "U10":
        text = f"Hạn chế ca trống giữa hai buổi dạy trong ngày của {target}"
    else:
        text = f"Mẫu {template}"
    mode = raw.get("mode")
    if mode == "hard":
        text += " (cứng)"
    elif mode == "soft":
        weight = raw.get("weight", TEMPLATES[template].default_weight if template in TEMPLATES else "?")
        text += f" (mềm, trọng số {weight})"
    return text


# ------------------------------------------------------------------------------------------------ đọc và kiểm tra

class _Errors:
    def __init__(self, messages: list[Message], fname: str):
        self.messages = messages
        self.fname = fname
        self.failed = False

    def add(self, code: str, level: str, cid: Optional[str], text: str) -> None:
        prefix = f"Ràng buộc {cid}: " if cid else ""
        self.messages.append(Message(code, level, prefix + text, self.fname))
        if level == "error":
            self.failed = True


def load_constraints(folder: str, instance, problem: str, messages: list[Message]) -> Optional[list[CustomConstraint]]:
    """Đọc <folder>/constraints.json. Không có tệp: trả []. Có lỗi (mức error): trả None."""
    path = os.path.join(folder, FILE_NAME)
    if not os.path.exists(path):
        return []
    try:
        with open(path, encoding="utf-8-sig") as f:
            data = json.load(f)
    except (OSError, ValueError, RecursionError) as e:
        messages.append(Message("C01", "error", f"Không đọc được tệp ràng buộc bổ sung: {e}", FILE_NAME))
        return None
    return parse_constraints(data, instance, problem, messages)


def read_document(folder: str) -> dict:
    """Nội dung thô của constraints.json (dùng cho giao diện); không có tệp hoặc tệp hỏng thì trả tài liệu rỗng."""
    path = os.path.join(folder, FILE_NAME)
    if not os.path.exists(path):
        return empty_document()
    try:
        with open(path, encoding="utf-8-sig") as f:
            data = json.load(f)
    except (OSError, ValueError, RecursionError):
        return empty_document()
    if isinstance(data, list):
        data = {"version": VERSION, "constraints": data}
    if not isinstance(data, dict) or not isinstance(data.get("constraints"), list):
        return empty_document()
    return data


def write_document(folder: str, document: dict) -> str:
    path = os.path.join(folder, FILE_NAME)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(document, f, ensure_ascii=False, indent=2)
        f.write("\n")
    return path


def parse_constraints(data: Any, instance, problem: str, messages: list[Message],
                      fname: str = FILE_NAME) -> Optional[list[CustomConstraint]]:
    """Kiểm tra toàn bộ tài liệu ràng buộc (C01–C09) và giải đối tượng trên instance. Lỗi thì trả None."""
    err = _Errors(messages, fname)
    if isinstance(data, list):
        data = {"version": VERSION, "constraints": data}
    if not isinstance(data, dict) or not isinstance(data.get("constraints"), list):
        err.add("C01", "error", None, "Tệp phải là đối tượng JSON có danh sách 'constraints'")
        return None
    version = data.get("version", VERSION)
    if type(version) is not int or version != VERSION:
        err.add("C01", "error", None, f"Phiên bản tệp không hỗ trợ: {version!r} (chỉ hỗ trợ {VERSION})")
        return None
    result: list[CustomConstraint] = []
    seen: set[str] = set()
    for n, raw in enumerate(data["constraints"], start=1):
        parsed = _parse_one(raw, n, instance, problem, err, seen)
        if parsed is not None:
            result.append(parsed)
    if not err.failed:
        _cross_check(result, instance, problem, err)
    if err.failed:
        return None
    on = [c for c in result if c.enabled]
    if result:
        messages.append(Message(
            "C09", "info", f"Ràng buộc bổ sung: {len(on)} đang bật ({sum(c.hard for c in on)} cứng, "
                           f"{sum(not c.hard for c in on)} mềm), {len(result) - len(on)} đang tắt", fname))
    return result


def check_one(raw: dict, instance, problem: str, existing_ids=()) -> tuple[Optional[CustomConstraint], list[Message]]:
    """Kiểm tra một ràng buộc lẻ (giao diện, CT4). Trả (ràng buộc hoặc None, các thông báo)."""
    messages: list[Message] = []
    err = _Errors(messages, FILE_NAME)
    parsed = _parse_one(raw, 1, instance, problem, err, set(existing_ids))
    return (None if err.failed else parsed), messages


def _parse_one(raw, n, instance, problem, err: _Errors, seen: set) -> Optional[CustomConstraint]:
    if not isinstance(raw, dict):
        err.add("C01", "error", None, f"Mục thứ {n} phải là một đối tượng")
        return None
    missing = [k for k in ("id", "template", "mode", "params") if k not in raw]
    cid = raw.get("id") if isinstance(raw.get("id"), str) else None
    if missing:
        err.add("C01", "error", cid, f"Mục thứ {n} thiếu trường bắt buộc {', '.join(missing)}")
        return None
    if cid is None or not ID_RE.match(cid):
        err.add("C04", "error", None, f"Mục thứ {n}: id {raw.get('id')!r} chỉ gồm chữ, số, '_', '-', '.' (tối đa 50 ký tự)")
        return None
    if cid in seen:
        err.add("C02", "error", cid, "id bị trùng")
        return None
    seen.add(cid)
    for key in raw:
        if key not in ("id", "template", "mode", "params", "enabled", "weight", "note"):
            err.add("C04", "error", cid, f"trường lạ '{key}'")
    template = TEMPLATES.get(raw["template"]) if isinstance(raw["template"], str) else None
    if template is None:
        err.add("C03", "error", cid, f"mẫu {raw['template']!r} không có trong danh mục U01–U10")
        return None
    if problem not in template.problems:
        err.add("C03", "error", cid, f"mẫu {template.code} ({template.name}) không áp dụng cho bài {problem}")
        return None
    mode = raw["mode"]
    if mode not in MODES:
        err.add("C04", "error", cid, f"mode phải là 'hard' hoặc 'soft', gặp {mode!r}")
        return None
    if template.soft_only and mode == "hard":
        err.add("C04", "error", cid, f"mẫu {template.code} ({template.name}) chỉ dùng dạng mềm")
        return None
    enabled = raw.get("enabled", True)
    if not isinstance(enabled, bool):
        err.add("C04", "error", cid, "enabled phải là true hoặc false")
        return None
    weight = template.default_weight
    if mode == "soft":
        if "weight" not in raw:
            err.add("C06", "warning", cid, f"ràng buộc mềm thiếu weight, dùng trọng số mặc định {weight}")
        elif type(raw["weight"]) is not int or not 0 <= raw["weight"] <= 2**53-1:
            err.add("C04", "error", cid, "weight phải là số nguyên không âm trong miền số nguyên an toàn của giao diện")
            return None
        else:
            weight = raw["weight"]
    if "note" in raw and not isinstance(raw["note"], str):
        err.add("C04", "error", cid, "note phải là chuỗi")
    params = raw["params"]
    if not isinstance(params, dict):
        err.add("C04", "error", cid, "params phải là một đối tượng")
        return None
    unknown = [k for k in params if k not in template.params]
    if unknown:
        err.add("C04", "error", cid, f"tham số lạ {', '.join(map(repr, unknown))} với mẫu {template.code}; "
                                     f"tham số hợp lệ: {', '.join(template.params)}")
        return None
    absent = [k for k in template.required if k not in params]
    if absent:
        err.add("C04", "error", cid, f"thiếu tham số {', '.join(absent)}")
        return None
    c = CustomConstraint(cid, template.code, mode, weight, enabled, copy.deepcopy(raw))
    before = err.failed
    err.failed = False
    _RESOLVERS[template.code](c, params, instance, problem, err)
    ok = not err.failed
    err.failed = err.failed or before
    return c if ok else None


# ---------------------------------------------------------------------- giải đối tượng

def _ids(target, cid, err: _Errors, allow_star=True):
    ids = target.get("ids")
    if ids == "*" and allow_star:
        return "*"
    if isinstance(ids, str):
        ids = [ids]
    if not isinstance(ids, list) or not ids or not all(isinstance(i, str) and i for i in ids):
        err.add("C04", "error", cid, "target.ids phải là danh sách mã khác rỗng" + (" hoặc \"*\"" if allow_star else ""))
        return None
    return list(dict.fromkeys(ids))


def _check_known(ids, known, kind, cid, err: _Errors) -> bool:
    missing = [i for i in ids if i not in known]
    if missing:
        err.add("C05", "error", cid, f"{TARGET_LABELS.get(kind, kind)} không có trong dữ liệu: {', '.join(missing)}")
        return False
    return True


def _target(c: CustomConstraint, params, instance, problem, err: _Errors, allow_star=True):
    """Trả (loại, danh sách mã hoặc "*") sau khi kiểm tra cú pháp và sự tồn tại."""
    target = params.get("target")
    if not isinstance(target, dict) or set(target) - {"type", "ids"} or "type" not in target or "ids" not in target:
        err.add("C04", "error", c.id, "target phải có dạng {\"type\": ..., \"ids\": [...]}")
        return None, None
    kind = target["type"]
    allowed = TARGET_TYPES.get((c.template, problem), ())
    if kind not in allowed:
        err.add("C04", "error", c.id, f"loại đối tượng {kind!r} không dùng được với {c.template} ở bài {problem}; "
                                      f"chọn một trong: {', '.join(allowed)}")
        return None, None
    ids = _ids(target, c.id, err, allow_star=allow_star and kind in ("course", "lecturer", "class", "room", "group"))
    if ids is None:
        return None, None
    if ids == "*":
        return kind, ids
    known = _known_ids(kind, instance, problem)
    if not _check_known(ids, known, kind, c.id, err):
        return None, None
    return kind, ids


def _known_ids(kind, instance, problem) -> set:
    if problem == "A":
        return {
            "course": set(instance.courses), "exam_type": set(EXAM_TYPES), "lecturer": set(instance.lecturers),
            "room": set(instance.rooms), "building": {r.building for r in instance.rooms.values() if r.building},
            "department": departments(instance, problem),
        }[kind]
    return {
        "class": set(instance.classes), "course": {k.course_id for k in instance.classes.values() if k.course_id},
        "group": set(instance.groups), "class_type": set(CLASS_TYPES), "lecturer": set(instance.lecturers),
        "room": set(instance.rooms), "building": {r.building for r in instance.rooms.values() if r.building},
        "department": departments(instance, problem),
    }[kind]


def departments(instance, problem) -> set:
    """Các giá trị cột tùy chọn department (courses.csv ở bài A, classes.csv ở bài B); rỗng nếu dữ liệu không có."""
    units = instance.courses.values() if problem == "A" else instance.classes.values()
    return {u.department for u in units if getattr(u, "department", "")}


def _units_of(kind, ids, instance, problem) -> frozenset:
    """Tập đơn vị xếp lịch (môn ở bài A, lớp ở bài B) của một đối tượng."""
    if problem == "A":
        if kind == "course":
            return frozenset(instance.courses) if ids == "*" else frozenset(ids)
        if kind == "exam_type":
            return frozenset(c for c, course in instance.courses.items() if course.exam_type in ids)
        if kind == "department":
            return frozenset(c for c, course in instance.courses.items() if course.department in ids)
        return frozenset()
    classes = instance.classes
    if ids == "*":
        return frozenset(classes)
    if kind == "class":
        return frozenset(ids)
    if kind == "course":
        return frozenset(k for k, cls in classes.items() if cls.course_id in ids)
    if kind == "group":
        return frozenset(k for g in ids for k in instance.groups.get(g, ()))
    if kind == "class_type":
        return frozenset(k for k, cls in classes.items() if ("lab" if cls.needs_lab else "lecture") in ids)
    if kind == "department":
        return frozenset(k for k, cls in classes.items() if cls.department in ids)
    if kind == "lecturer":
        return frozenset(k for k, cls in classes.items() if cls.lecturer_id in ids)
    return frozenset()


def _rooms_of(kind, ids, instance) -> frozenset:
    if ids == "*":
        return frozenset(instance.rooms)
    if kind == "room":
        return frozenset(ids)
    return frozenset(r for r, room in instance.rooms.items() if room.building in ids)


def _lecturers_of(ids, instance, problem) -> frozenset:
    if ids == "*":
        return frozenset(instance.proctors) if problem == "A" else frozenset(instance.teaching)
    return frozenset(ids)


def _resolve_slots(c: CustomConstraint, items, instance, problem, err: _Errors, exact=False):
    """Giải danh sách ca thành tập ca có trong dữ liệu. exact=True (U03): mỗi mục phải chỉ đúng một ca."""
    if not isinstance(items, list) or not items:
        err.add("C04", "error", c.id, "slots phải là danh sách khác rỗng các {date|weekday, period}")
        return None
    found: list = []
    for it in items:
        if not isinstance(it, dict) or set(it) - {"date", "weekday", "period"}:
            err.add("C04", "error", c.id, f"ca {it!r} chỉ được có các khóa date, weekday, period")
            return None
        day = None
        weekday = it.get("weekday")
        if it.get("date") is not None:
            if problem == "B":
                err.add("C04", "error", c.id, "bài B dùng weekday (2–7), không dùng date")
                return None
            if weekday is not None:
                err.add("C04", "error", c.id, "một ca không được có cả date và weekday")
                return None
            try:
                day = dt.date.fromisoformat(str(it["date"]))
            except ValueError:
                err.add("C04", "error", c.id, f"ngày không đúng dạng YYYY-MM-DD: {it['date']!r}")
                return None
        if weekday is not None:
            top = 8 if problem == "A" else 7
            if not (isinstance(weekday, int) and not isinstance(weekday, bool) and 2 <= weekday <= top):
                err.add("C04", "error", c.id, f"weekday phải từ 2 đến {top}, gặp {weekday!r}")
                return None
        period = it.get("period")
        if period is None:
            periods = None
        else:
            periods = [period] if isinstance(period, int) and not isinstance(period, bool) else period
            if not (isinstance(periods, list) and periods
                    and all(isinstance(p, int) and not isinstance(p, bool) and 1 <= p <= 4 for p in periods)):
                err.add("C04", "error", c.id, f"period phải là null, số 1–4 hoặc danh sách số 1–4, gặp {period!r}")
                return None
        if exact and (periods is None or len(periods) != 1 or (day is None if problem == "A" else weekday is None)):
            err.add("C04", "error", c.id, "mỗi ca cố định phải có ngày (bài A: date, bài B: weekday) và đúng một ca")
            return None
        hit = []
        for t in instance.slots:
            if day is not None and t[0] != day:
                continue
            if weekday is not None and slot_weekday(t, problem) != weekday:
                continue
            if periods is not None and t[1] not in periods:
                continue
            hit.append(t)
        if not hit:
            err.add("C07" if not exact else "C08", "warning" if not exact else "error", c.id,
                    f"{_slot_item_text(it)} không có trong danh sách ca của dữ liệu")
            if exact:
                return None
        found.extend(hit)
    return list(dict.fromkeys(found))


def _resolve_timewindow(c, params, instance, problem, err):
    kind, ids = _target(c, params, instance, problem, err)
    if kind is None:
        return
    slots = _resolve_slots(c, params.get("slots"), instance, problem, err)
    if slots is None:
        return
    chosen = set(slots)
    if c.template == "U02":
        if not chosen:
            err.add("C08", "error", c.id, "không còn ca nào được phép")
            return
        forbidden = frozenset(t for t in instance.slots if t not in chosen)
    else:
        forbidden = frozenset(chosen)
        if not forbidden:
            err.add("C07", "warning", c.id, "không cấm ca nào có trong dữ liệu, ràng buộc không có tác dụng")
    c.slots = forbidden
    if kind in ("room", "building"):
        c.scope, c.target_rooms = "rooms", _rooms_of(kind, ids, instance)
    elif kind == "lecturer" and problem == "A":
        c.scope, c.level, c.lecturers = "lecturers", "duty", _lecturers_of(ids, instance, problem)
        idle = [g for g in c.lecturers if not instance.lecturers[g].is_proctor]
        if idle:
            err.add("C07", "warning", c.id, f"giảng viên không coi thi (is_proctor = 0): {', '.join(sorted(idle))}")
    else:
        c.units = _units_of(kind, ids, instance, problem)
        if not c.units:
            err.add("C07", "warning", c.id, "đối tượng không có môn/lớp nào, ràng buộc không có tác dụng")


def _resolve_fixed(c, params, instance, problem, err):
    kind, ids = _target(c, params, instance, problem, err, allow_star=False)
    if kind is None:
        return
    if len(ids) != 1:
        err.add("C04", "error", c.id, "U03 cố định đúng một môn (bài A) hoặc một lớp (bài B)")
        return
    unit = ids[0]
    slots = _resolve_slots(c, params.get("slots"), instance, problem, err, exact=True)
    if slots is None:
        return
    rooms = None
    if "rooms" in params:
        rooms = _room_list(c, params["rooms"], instance, err)
        if rooms is None:
            return
    c.units, c.fixed, c.rooms = frozenset([unit]), tuple(sorted(slots)), rooms
    if problem == "A":
        course = instance.courses[unit]
        starts = set(instance.start_slots(unit))
        bad = [t for t in slots if t not in starts]
        if bad:
            err.add("C08", "error", c.id, f"môn {unit} ({course.num_periods} ca/lượt) không bắt đầu được ở "
                                          + ", ".join(slot_text(t, problem) for t in bad))
        if len(slots) > course.max_sittings:
            err.add("C08", "error", c.id, f"môn {unit} chỉ được mở tối đa {course.max_sittings} lượt nhưng cố định "
                                          f"{len(slots)} ca")
        if rooms is not None:
            suitable = set(instance.rooms_for(unit))
            wrong = sorted(rooms - suitable)
            if wrong:
                err.add("C08", "error", c.id, f"phòng không đúng loại cho môn {unit}: {', '.join(wrong)}")
            elif c.hard and not course.splittable and \
                    sum(instance.rooms[r].exam_capacity for r in rooms) < len(course.students):
                err.add("C08", "error", c.id, f"các phòng đã chọn không đủ chỗ cho {len(course.students)} sinh viên "
                                              f"của môn {unit}")
    else:
        cls = instance.classes[unit]
        if len(slots) > cls.sessions:
            err.add("C08", "error", c.id, f"lớp {unit} chỉ có {cls.sessions} buổi/tuần nhưng cố định {len(slots)} ca")
        if rooms is not None:
            wrong = sorted(rooms - set(instance.rooms_for(unit)))
            if wrong:
                err.add("C08", "error", c.id, f"phòng không phù hợp (loại hoặc sức chứa) với lớp {unit}: "
                                              f"{', '.join(wrong)}")
        if c.hard:
            busy = instance.lecturers[cls.lecturer_id].busy
            for t in slots:
                if t in busy:
                    err.add("C08", "error", c.id, f"giảng viên {cls.lecturer_id} của lớp {unit} bận "
                                                  f"{slot_text(t, problem)}")
    if c.hard and rooms is not None and not err.failed:
        cover = (lambda t: instance.covered(unit, t)) if problem == "A" else (lambda t: [t])
        for t in slots:
            if all(any(x in instance.rooms[r].busy for x in cover(t)) for r in rooms):
                err.add("C08", "error", c.id, f"mọi phòng đã chọn đều bận {slot_text(t, problem)}")


def _room_list(c, rooms, instance, err) -> Optional[frozenset]:
    if not isinstance(rooms, list) or not rooms or not all(isinstance(r, str) for r in rooms):
        err.add("C04", "error", c.id, "rooms phải là danh sách mã phòng khác rỗng")
        return None
    if not _check_known(rooms, set(instance.rooms), "room", c.id, err):
        return None
    return frozenset(rooms)


def _resolve_order(c, params, instance, problem, err):
    before, after = params.get("before"), params.get("after")
    for name, value in (("before", before), ("after", after)):
        if not isinstance(value, str):
            err.add("C04", "error", c.id, f"{name} phải là mã môn")
            return
    if not _check_known([before, after], set(instance.courses), "course", c.id, err):
        return
    if before == after:
        err.add("C04", "error", c.id, "before và after phải là hai môn khác nhau")
        return
    k = params.get("min_days", 0)
    if not (isinstance(k, int) and not isinstance(k, bool) and 0 <= k <= 366):
        err.add("C04", "error", c.id, "min_days phải là số nguyên từ 0 đến 366")
        return
    c.before, c.after, c.min_days, c.units = before, after, k, frozenset([before, after])
    ok = any(not order_violated(sx, tuple(instance.covered(before, sx)), sy, k)
             for sx in instance.start_slots(before) for sy in instance.start_slots(after))
    if not ok:
        err.add("C08", "error", c.id, f"không có cách xếp nào để {after} thi sau {before} ít nhất {k} ngày "
                                      f"trong danh sách ca hiện có")


def order_violated(sx, cover_x, sy, min_days: int) -> bool:
    """U04: lượt bắt đầu ở sy của môn sau vi phạm thứ tự với lượt bắt đầu ở sx (chiếm các ca cover_x) của môn trước."""
    if min_days <= 0:
        return not sy > cover_x[-1]
    return (sy[0] - sx[0]).days < min_days


def _resolve_list(c, params, instance, problem, err):
    kind, ids = _target(c, params, instance, problem, err, allow_star=False)
    if kind is None:
        return
    if len(ids) < 2:
        err.add("C04", "error", c.id, "cần ít nhất hai mục trong danh sách")
        return
    items = tuple(_units_of(kind, [i], instance, problem) for i in ids)
    empty = [i for i, units in zip(ids, items) if not units]
    if empty:
        err.add("C07", "warning", c.id, f"mục không có lớp nào: {', '.join(empty)}")
    c.items = items
    c.units = frozenset().union(*items)
    if sum(len(i) for i in items) != len(c.units):
        err.add("C08", "error", c.id, "các mục trong danh sách có lớp chung, không thể xếp khác ngày")
        return
    if c.template == "U05":
        common = set(instance.start_slots(ids[0]))
        for other in ids[1:]:
            common &= set(instance.start_slots(other))
        if not common:
            err.add("C08", "error", c.id, "các môn không có ca bắt đầu chung (khác số ca mỗi lượt)")
        # Cùng tập ca bắt đầu: một môn chỉ có một lượt thì môn kia cũng chỉ một lượt, cùng ca đó; khi đó sinh viên
        # học cả hai môn bị trùng ca thi (A-H2). Hai môn đều chia được lượt thì còn có thể xếp sinh viên lệch lượt.
        shared = [(a, b) for i, a in enumerate(ids) for b in ids[i + 1:]
                  if instance.courses[a].students & instance.courses[b].students
                  and not (instance.courses[a].splittable and instance.courses[b].splittable)]
        if shared:
            pairs = ", ".join(f"{a}–{b}" for a, b in shared)
            if c.hard:
                err.add("C08", "error", c.id, f"các môn có sinh viên chung nên không thể thi cùng ca: {pairs}")
            else:
                err.add("C07", "warning", c.id, f"các môn có sinh viên chung, ràng buộc luôn bị vi phạm: {pairs}")


def _resolve_limit(c, params, instance, problem, err):
    kind, ids = _target(c, params, instance, problem, err)
    if kind is None:
        return
    key = "max_per_day" if c.template == "U07" else "max_days"
    n = params.get(key)
    if type(n) is not int or not 1 <= n <= 2**53-1:
        err.add("C04", "error", c.id, f"{key} phải là số nguyên dương trong miền số nguyên an toàn của giao diện")
        return
    c.level, c.lecturers, c.limit = "duty", _lecturers_of(ids, instance, problem), n
    if problem == "A":
        idle = [g for g in c.lecturers if not instance.lecturers[g].is_proctor]
        if idle:
            err.add("C07", "warning", c.id, f"giảng viên không coi thi (is_proctor = 0): {', '.join(sorted(idle))}")
    else:
        idle = [g for g in c.lecturers if g not in instance.teaching]
        if idle:
            err.add("C07", "warning", c.id, f"giảng viên không có lớp nào: {', '.join(sorted(idle))}")


def _resolve_rooms(c, params, instance, problem, err):
    kind, ids = _target(c, params, instance, problem, err)
    if kind is None:
        return
    allowed: set = set()
    if "rooms" in params:
        rooms = _room_list(c, params["rooms"], instance, err)
        if rooms is None:
            return
        allowed |= rooms
    if "buildings" in params:
        b = params["buildings"]
        if not isinstance(b, list) or not b or not all(isinstance(x, str) for x in b):
            err.add("C04", "error", c.id, "buildings phải là danh sách tên tòa nhà khác rỗng")
            return
        if not _check_known(b, _known_ids("building", instance, problem), "building", c.id, err):
            return
        allowed |= {r for r, room in instance.rooms.items() if room.building in b}
    if "rooms" not in params and "buildings" not in params:
        err.add("C04", "error", c.id, "U09 cần rooms hoặc buildings")
        return
    c.units, c.rooms = _units_of(kind, ids, instance, problem), frozenset(allowed)
    if c.hard:
        stuck = sorted(u for u in c.units if not set(instance.rooms_for(u)) & allowed)
        if stuck:
            err.add("C08", "error", c.id, f"không phòng nào được phép phù hợp với: {', '.join(stuck[:10])}")


def _resolve_compact(c, params, instance, problem, err):
    kind, ids = _target(c, params, instance, problem, err)
    if kind is None:
        return
    c.level, c.lecturers = "duty", _lecturers_of(ids, instance, problem)


_RESOLVERS: dict[str, Callable] = {
    "U01": _resolve_timewindow, "U02": _resolve_timewindow, "U03": _resolve_fixed, "U04": _resolve_order,
    "U05": _resolve_list, "U06": _resolve_list, "U07": _resolve_limit, "U08": _resolve_limit,
    "U09": _resolve_rooms, "U10": _resolve_compact,
}


def _cross_check(constraints: list[CustomConstraint], instance, problem: str, err: _Errors) -> None:
    """Mâu thuẫn hiển nhiên giữa các ràng buộc (C08): hai U03 cứng cố định cùng một môn/lớp."""
    fixed: dict[str, str] = {}
    for c in constraints:
        if c.enabled and c.hard and c.template == "U03":
            unit = next(iter(c.units))
            if unit in fixed:
                err.add("C08", "error", c.id, f"{unit} đã được cố định bởi ràng buộc {fixed[unit]}")
            fixed[unit] = c.id
    # Cảnh báo trước khi giải, vẫn cho phép chạy để xác nhận bằng X01.
    hard = [c for c in constraints if c.enabled and c.hard]
    seen = []
    for rule in hard:
        if rule.template != "U03":
            continue
        unit = next(iter(rule.units))
        cover = {t for start in rule.fixed for t in
                 (instance.covered(unit, start) if problem == "A" else [start])}
        for ban in hard:
            if ban.template not in ("U01", "U02"):
                continue
            overlap = cover & ban.slots
            if overlap and (unit in ban.units or (rule.rooms and rule.rooms <= ban.target_rooms)):
                err.add("C08", "warning", rule.id, f"{unit} bị {ban.id} cấm tại "
                        f"{slot_text(min(overlap), problem)}. Đổi ca hoặc nới quy định trước khi chạy.")
        for other, previous, slots in seen:
            if not cover & slots or unit == other:
                continue
            if problem == "A":
                a, b = instance.courses[unit], instance.courses[other]
                conflict = len(rule.fixed) == len(previous.fixed) == 1 and bool(a.students & b.students)
            else:
                a, b = instance.classes[unit], instance.classes[other]
                conflict = a.lecturer_id == b.lecturer_id or bool(a.groups & b.groups)
            if conflict:
                err.add("C08", "warning", rule.id, f"{unit} và {other} ({previous.id}) trùng người tại "
                        f"{slot_text(min(cover & slots), problem)}. Hãy đổi một ca cố định.")
        seen.append((unit, rule, cover))


# ------------------------------------------------------------------------------------------------ mô hình

@dataclass
class ModelView:
    """Biến của một mô hình CP-SAT nhìn theo cách trung lập giữa bài A và bài B.

    starts[(đơn vị, ca bắt đầu)]: 0/1 (biến, biểu thức hoặc hằng) cho biết đơn vị có lượt/buổi bắt đầu ở ca đó.
    cover[(đơn vị, ca bắt đầu)]: các ca mà lượt/buổi đó chiếm.
    rooms[(đơn vị, phòng, ca bắt đầu)]: 0/1 lượt/buổi dùng phòng.
    duties[(giảng viên, ca)]: 0/1 giảng viên làm việc (coi thi/dạy) ở ca; None nếu mô hình không có phần này.
    schedule_level: mô hình có phần ca/phòng (False ở pha 2 phân giám thị).
    """
    problem: str
    slots: list
    starts: dict = field(default_factory=dict)
    cover: dict = field(default_factory=dict)
    rooms: dict = field(default_factory=dict)
    duties: Optional[dict] = None
    schedule_level: bool = True


@dataclass
class Applied:
    soft: dict = field(default_factory=dict)        # id -> danh sách số hạng (tổng là số lần vi phạm)
    literals: dict = field(default_factory=dict)    # id -> biến bật/tắt (chỉ khi assume=True)

    def objective(self, constraints: list[CustomConstraint]):
        weights = {c.id: c.weight for c in constraints}
        return sum(weights[cid] * sum(terms) for cid, terms in self.soft.items())


def applies(c: CustomConstraint, view: ModelView) -> bool:
    if c.level == "duty":
        return view.duties is not None
    return view.schedule_level


def _const(x) -> bool:
    return isinstance(x, int)


class _Builder:
    """Thêm ràng buộc dạng cứng (có thể gắn biến bật/tắt) hoặc dạng mềm (trả số hạng phạt)."""

    def __init__(self, model, c: CustomConstraint, lit, soft: bool):
        self.model, self.c, self.lit, self.soft = model, c, lit, soft
        self.terms: list = []

    def _add(self, ct) -> None:
        if isinstance(ct, bool):
            if ct:
                return
            # Ràng buộc hằng sai (ví dụ hai lượt cố định trong LNS): vô nghiệm khi ràng buộc có hiệu lực.
            if self.lit is not None:
                self.model.AddBoolOr([self.lit.Not()])
            else:
                self.model.AddBoolOr([])
            return
        added = self.model.Add(ct)
        if self.lit is not None:
            added.OnlyEnforceIf(self.lit)

    def forbid(self, expr) -> None:
        """expr (0/1 hoặc tổng các 0/1) phải bằng 0; mềm: phạt expr."""
        if self.soft:
            self.terms.append(expr)
        elif _const(expr):
            self._add(expr == 0)
        else:
            self._add(expr == 0)

    def require(self, expr) -> None:
        """expr (0/1) phải bằng 1; mềm: phạt 1 - expr."""
        if self.soft:
            self.terms.append(1 - expr)
        else:
            self._add(expr == 1)

    def at_most(self, exprs: list, n: int, top: int) -> None:
        """Tổng exprs không vượt n; mềm: phạt phần vượt."""
        if len(exprs) <= n and all(not _const(e) or e <= 1 for e in exprs):
            return
        total = sum(exprs)
        if self.soft:
            if _const(total):
                self.terms.append(max(0, total - n))
                return
            e = self.model.NewIntVar(0, max(0, top - n), "")
            self.model.Add(e >= total - n)
            self.terms.append(e)
        else:
            self._add(total <= n)

    def same(self, a, b) -> None:
        """Hai biểu thức 0/1 bằng nhau (dạng cứng)."""
        self._add(a == b)

    def indicator(self, exprs: list):
        """Biến 0/1 bằng 1 khi có ít nhất một expr bằng 1 (chỉ bị chặn dưới, đủ cho ràng buộc giới hạn trên)."""
        consts = [e for e in exprs if _const(e)]
        if any(consts):
            return 1
        variables = [e for e in exprs if not _const(e)]
        if not variables:
            return 0
        o = self.model.NewBoolVar("")
        for e in variables:
            self.model.Add(o >= e)
        return o


def apply_constraints(model, constraints: list[CustomConstraint], view: ModelView, *, soft: bool = True,
                      assume: bool = False, include: Optional[frozenset] = None) -> Applied:
    """Thêm các ràng buộc đang bật vào model.

    soft=False: bỏ qua ràng buộc mềm (khi chỉ tìm lời giải khả thi).
    assume=True: mỗi ràng buộc cứng gắn một biến bật/tắt, trả trong Applied.literals để dùng làm giả định.
    include: nếu có, chỉ giữ các ràng buộc cứng có id trong tập này (chẩn đoán thu nhỏ tập xung đột).
    """
    applied = Applied()
    for c in constraints:
        if not c.enabled or not applies(c, view):
            continue
        if c.hard and include is not None and c.id not in include:
            continue
        if not c.hard and not soft:
            continue
        lit = None
        if c.hard and assume:
            lit = model.NewBoolVar(f"assume_{c.id}")
            applied.literals[c.id] = lit
        b = _Builder(model, c, lit, soft=not c.hard)
        _APPLY[c.template](b, c, view)
        if not c.hard:
            applied.soft[c.id] = b.terms
    return applied


def _days(view: ModelView) -> dict:
    by_day: dict = {}
    for t in view.slots:
        by_day.setdefault(t[0], []).append(t)
    return by_day


def _apply_timewindow(b: _Builder, c: CustomConstraint, view: ModelView) -> None:
    bad = c.slots
    if c.scope == "lecturers":
        for (g, t), expr in view.duties.items():
            if g in c.lecturers and t in bad:
                b.forbid(expr)
    elif c.scope == "rooms":
        for (u, r, s), expr in view.rooms.items():
            if r in c.target_rooms and any(t in bad for t in view.cover[u, s]):
                b.forbid(expr)
    else:
        for (u, s), expr in view.starts.items():
            if u in c.units and any(t in bad for t in view.cover[u, s]):
                b.forbid(expr)


def _apply_fixed(b: _Builder, c: CustomConstraint, view: ModelView) -> None:
    unit = next(iter(c.units))
    fixed = set(c.fixed)
    for s in c.fixed:
        b.require(view.starts.get((unit, s), 0))
    if view.problem == "A":
        for (u, s), expr in view.starts.items():
            if u == unit and s not in fixed:
                b.forbid(expr)
    if c.rooms is not None:
        for (u, r, s), expr in view.rooms.items():
            if u == unit and s in fixed and r not in c.rooms:
                b.forbid(expr)


def _apply_order(b: _Builder, c: CustomConstraint, view: ModelView) -> None:
    xs = [(s, e) for (u, s), e in view.starts.items() if u == c.before]
    ys = [(s, e) for (u, s), e in view.starts.items() if u == c.after]
    for sx, ex in xs:
        cover = view.cover[c.before, sx]
        for sy, ey in ys:
            if not order_violated(sx, cover, sy, c.min_days):
                continue
            if b.soft:
                if _const(ex) and _const(ey):
                    b.terms.append(int(ex and ey))
                    continue
                v = b.model.NewBoolVar("")
                b.model.Add(v >= ex + ey - 1)
                b.terms.append(v)
            else:
                b._add(ex + ey <= 1)


def _apply_same(b: _Builder, c: CustomConstraint, view: ModelView) -> None:
    units = [next(iter(i)) for i in c.items]
    for a, other in zip(units, units[1:]):
        slots = sorted({s for (u, s) in view.starts if u in (a, other)})
        if b.soft:
            pairs = [(view.starts.get((a, s), 0), view.starts.get((other, s), 0)) for s in slots]
            if all(_const(x) and _const(y) for x, y in pairs):
                b.terms.append(int(any(x != y for x, y in pairs)))
                continue
            d = b.model.NewBoolVar("")
            for x, y in pairs:
                b.model.Add(d >= x - y)
                b.model.Add(d >= y - x)
            b.terms.append(d)
        else:
            for s in slots:
                b.same(view.starts.get((a, s), 0), view.starts.get((other, s), 0))


def _apply_apart(b: _Builder, c: CustomConstraint, view: ModelView) -> None:
    by_day: dict = {}
    for (u, s), expr in view.starts.items():
        for idx, item in enumerate(c.items):
            if u in item:
                by_day.setdefault((s[0], idx), []).append(expr)
    for day in {d for d, _ in by_day}:
        flags = [b.indicator(by_day[day, idx]) for idx in range(len(c.items)) if (day, idx) in by_day]
        b.at_most(flags, 1, len(flags))


def _duties_by(view: ModelView, lecturers) -> dict:
    out: dict = {}
    for (g, t), expr in view.duties.items():
        if g in lecturers:
            out.setdefault(g, {}).setdefault(t[0], []).append((t, expr))
    return out


def _apply_per_day(b: _Builder, c: CustomConstraint, view: ModelView) -> None:
    for g, days in _duties_by(view, c.lecturers).items():
        for day, items in days.items():
            b.at_most([e for _, e in items], c.limit, len(items))


def _apply_days(b: _Builder, c: CustomConstraint, view: ModelView) -> None:
    for g, days in _duties_by(view, c.lecturers).items():
        flags = [b.indicator([e for _, e in items]) for items in days.values()]
        b.at_most(flags, c.limit, len(flags))


def _apply_rooms(b: _Builder, c: CustomConstraint, view: ModelView) -> None:
    for (u, r, s), expr in view.rooms.items():
        if u in c.units and r not in c.rooms:
            b.forbid(expr)


def _apply_compact(b: _Builder, c: CustomConstraint, view: ModelView) -> None:
    day_slots = {d: sorted(ts, key=lambda t: t[1]) for d, ts in _days(view).items()}
    for g, days in _duties_by(view, c.lecturers).items():
        for day, items in days.items():
            busy = {t: e for t, e in items}
            seq = [busy.get(t, 0) for t in day_slots[day]]
            for i in range(1, len(seq) - 1):
                left, right = seq[:i], seq[i + 1:]
                if all(_const(e) and e == 0 for e in left) or all(_const(e) and e == 0 for e in right):
                    continue
                bef = b.indicator(left)
                aft = b.indicator(right)
                gap = b.model.NewBoolVar("")
                b.model.Add(gap >= bef + aft - seq[i] - 1)
                b.terms.append(gap)


_APPLY: dict[str, Callable] = {
    "U01": _apply_timewindow, "U02": _apply_timewindow, "U03": _apply_fixed, "U04": _apply_order,
    "U05": _apply_same, "U06": _apply_apart, "U07": _apply_per_day, "U08": _apply_days, "U09": _apply_rooms,
    "U10": _apply_compact,
}


# ------------------------------------------------------------------------------------------------ kiểm tra lịch

@dataclass
class Placement:
    """Một lượt thi (bài A) hoặc một buổi học (bài B) trong lịch đã xếp."""
    unit: str
    start: Any
    cover: tuple
    rooms: tuple


@dataclass
class Check:
    count: int = 0
    details: list = field(default_factory=list)

    def hit(self, n: int, text: str) -> None:
        if n > 0:
            self.count += n
            if len(self.details) < 20:
                self.details.append(text)


def placements_from_solution_a(instance, solution) -> tuple[list[Placement], dict]:
    placements = [Placement(st.course_id, st.start, tuple(instance.covered(st.course_id, st.start)),
                            tuple(st.rooms)) for st in solution.sittings]
    duties: dict = {}
    for (_, t), gs in solution.proctoring.items():
        for g in gs:
            duties.setdefault(g, []).append(t)
    return placements, duties


def placements_from_schedule_a(schedule: dict) -> tuple[list[Placement], dict]:
    placements, duties = [], {}
    for st in schedule.get("sittings") or []:
        try:
            day = dt.date.fromisoformat(st["date"])
            cover = tuple((day, int(p)) for p in st["periods"])
            rooms = tuple(e["room_id"] for e in st.get("rooms", []) if e.get("room_id"))
            placements.append(Placement(st["course_id"], (day, int(st["start_period"])), cover, rooms))
            for e in st.get("rooms", []):
                for g in e.get("proctors") or []:
                    duties.setdefault(g, []).extend(cover)
        except (KeyError, TypeError, ValueError):
            continue        # lượt sai định dạng đã được validator báo theo mã A-H
    return placements, duties


def placements_from_sessions_b(instance, sessions) -> tuple[list[Placement], dict]:
    """sessions: các Session (lời giải) hoặc dict của timetable.json."""
    placements, duties = [], {}
    for s in sessions:
        if isinstance(s, dict):
            try:
                class_id, room, slot = s["class_id"], s["room_id"], (int(s["weekday"]), int(s["period"]))
            except (KeyError, TypeError, ValueError):
                continue
        else:
            class_id, room, slot = s.class_id, s.room_id, s.slot
        placements.append(Placement(class_id, slot, (slot,), (room,)))
        cls = instance.classes.get(class_id)
        if cls is not None:
            duties.setdefault(cls.lecturer_id, []).append(slot)
    return placements, duties


def evaluate(constraints: list[CustomConstraint], placements: list[Placement], duties: dict, problem: str,
             slots: list) -> dict[str, Check]:
    """Số lần vi phạm của từng ràng buộc đang bật trên lịch (xem đơn vị ở đầu module)."""
    out: dict[str, Check] = {}
    by_unit: dict = {}
    for p in placements:
        by_unit.setdefault(p.unit, []).append(p)
    for c in constraints:
        if not c.enabled:
            continue
        check = Check()
        _CHECK[c.template](check, c, placements, by_unit, duties, problem, slots)
        out[c.id] = check
    return out


def _check_timewindow(ck, c, placements, by_unit, duties, problem, slots):
    bad = c.slots
    if c.scope == "lecturers":
        for g in sorted(c.lecturers):
            for t in duties.get(g, []):
                if t in bad:
                    ck.hit(1, f"{g} làm việc {slot_text(t, problem)}")
    elif c.scope == "rooms":
        for p in placements:
            for r in p.rooms:
                if r in c.target_rooms and any(t in bad for t in p.cover):
                    ck.hit(1, f"{p.unit} dùng phòng {r} {slot_text(p.start, problem)}")
    else:
        for p in placements:
            if p.unit in c.units and any(t in bad for t in p.cover):
                ck.hit(1, f"{p.unit} {slot_text(p.start, problem)}, phòng {', '.join(map(str, p.rooms))}")


def _check_fixed(ck, c, placements, by_unit, duties, problem, slots):
    unit = next(iter(c.units))
    mine = by_unit.get(unit, [])
    starts = {p.start for p in mine}
    for s in c.fixed:
        if s not in starts:
            ck.hit(1, f"{unit} không có lượt/buổi ở {slot_text(s, problem)}")
    for p in mine:
        if problem == "A" and p.start not in c.fixed:
            ck.hit(1, f"{unit} xếp ở {slot_text(p.start, problem)} ngoài các ca cố định")
        if c.rooms is not None and p.start in c.fixed:
            for r in p.rooms:
                if r not in c.rooms:
                    ck.hit(1, f"{unit} dùng phòng {r} ngoài danh sách {slot_text(p.start, problem)}")


def _check_order(ck, c, placements, by_unit, duties, problem, slots):
    for px in by_unit.get(c.before, []):
        for py in by_unit.get(c.after, []):
            if order_violated(px.start, px.cover, py.start, c.min_days):
                ck.hit(1, f"{c.after} {slot_text(py.start, problem)} không sau {c.before} "
                          f"{slot_text(px.start, problem)} đủ {c.min_days} ngày")


def _check_same(ck, c, placements, by_unit, duties, problem, slots):
    units = [next(iter(i)) for i in c.items]
    for a, other in zip(units, units[1:]):
        if {p.start for p in by_unit.get(a, [])} != {p.start for p in by_unit.get(other, [])}:
            ck.hit(1, f"{a} và {other} không thi cùng ca")


def _check_apart(ck, c, placements, by_unit, duties, problem, slots):
    present: dict = {}
    for idx, item in enumerate(c.items):
        for u in item:
            for p in by_unit.get(u, []):
                present.setdefault(p.start[0], set()).add(idx)
    for day, idxs in sorted(present.items()):
        if len(idxs) > 1:
            names = ", ".join(sorted(next(iter(c.items[i])) if len(c.items[i]) == 1 else f"mục {i + 1}" for i in idxs))
            ck.hit(len(idxs) - 1, f"cùng ngày {_day_text(day, problem)}: {names}")


def _day_text(day, problem) -> str:
    if problem == "A":
        return day.strftime("%d/%m/%Y")
    return WEEKDAY_NAMES.get(int(day), str(day))


def _duty_days(duties, lecturers) -> dict:
    out: dict = {}
    for g in sorted(lecturers):
        for t in duties.get(g, []):
            out.setdefault(g, {}).setdefault(t[0], set()).add(t)
    return out


def _check_per_day(ck, c, placements, by_unit, duties, problem, slots):
    for g, days in _duty_days(duties, c.lecturers).items():
        for day, ts in sorted(days.items()):
            ck.hit(max(0, len(ts) - c.limit), f"{g} có {len(ts)} ca ngày {_day_text(day, problem)}")


def _check_days(ck, c, placements, by_unit, duties, problem, slots):
    for g, days in _duty_days(duties, c.lecturers).items():
        ck.hit(max(0, len(days) - c.limit), f"{g} làm việc {len(days)} ngày")


def _check_rooms(ck, c, placements, by_unit, duties, problem, slots):
    for p in placements:
        if p.unit in c.units:
            for r in p.rooms:
                if r not in c.rooms:
                    ck.hit(1, f"{p.unit} dùng phòng {r} {slot_text(p.start, problem)}")


def _check_compact(ck, c, placements, by_unit, duties, problem, slots):
    periods_of_day: dict = {}
    for t in slots:
        periods_of_day.setdefault(t[0], []).append(t[1])
    for g, days in _duty_days(duties, c.lecturers).items():
        for day, ts in sorted(days.items()):
            taught = {t[1] for t in ts}
            lo, hi = min(taught), max(taught)
            gaps = [p for p in periods_of_day.get(day, []) if lo < p < hi and p not in taught]
            ck.hit(len(gaps), f"{g} trống ca {', '.join(map(str, gaps))} {_day_text(day, problem)}")


_CHECK: dict[str, Callable] = {
    "U01": _check_timewindow, "U02": _check_timewindow, "U03": _check_fixed, "U04": _check_order,
    "U05": _check_same, "U06": _check_apart, "U07": _check_per_day, "U08": _check_days, "U09": _check_rooms,
    "U10": _check_compact,
}


# ------------------------------------------------------------------------------------------------ kết quả

def soft_counts(constraints: list[CustomConstraint], checks: dict[str, Check]) -> dict[str, int]:
    return {c.id: checks[c.id].count for c in constraints if c.enabled and not c.hard and c.id in checks}


def soft_cost(constraints: list[CustomConstraint], checks: dict[str, Check]) -> int:
    return sum(c.weight * checks[c.id].count for c in constraints if c.enabled and not c.hard and c.id in checks)


def hard_violated(constraints: list[CustomConstraint], checks: dict[str, Check]) -> list[str]:
    return [c.id for c in constraints if c.enabled and c.hard and checks.get(c.id, Check()).count > 0]


def violations(constraints: list[CustomConstraint], checks: dict[str, Check], problem: str) -> list[dict]:
    """Vi phạm ràng buộc cứng bổ sung, cùng định dạng với validator (mã là "id (mẫu)")."""
    out = []
    for c in constraints:
        if c.enabled and c.hard and checks.get(c.id) and checks[c.id].count:
            for text in checks[c.id].details or [""]:
                out.append({"code": c.label, "message": f"{describe(c.raw, problem)}: {text}",
                            "refs": {"constraint_id": c.id, "template": c.template}})
    return out


def report(constraints: list[CustomConstraint], checks: dict[str, Check], problem: str) -> list[dict]:
    """Mục "custom_constraints" của schedule.json / timetable.json: kết quả từng ràng buộc."""
    rows = []
    for c in constraints:
        ck = checks.get(c.id)
        rows.append({
            "id": c.id, "template": c.template, "name": TEMPLATES[c.template].name, "mode": c.mode,
            "enabled": c.enabled, "weight": c.weight if not c.hard else None,
            "description": describe(c.raw, problem),
            "violations": ck.count if ck else None,
            "penalty": (c.weight * ck.count) if ck and not c.hard else None,
            "satisfied": (ck.count == 0) if ck else None,
            "details": list(ck.details) if ck else [],
        })
    return rows


def document(constraints: list[CustomConstraint]) -> dict:
    return {"version": VERSION, "constraints": [copy.deepcopy(c.raw) for c in constraints]}


def evaluate_solution_a(instance, solution) -> dict[str, Check]:
    placements, duties = placements_from_solution_a(instance, solution)
    return evaluate(active(instance), placements, duties, "A", instance.slots)


def evaluate_solution_b(instance, solution) -> dict[str, Check]:
    placements, duties = placements_from_sessions_b(instance, solution.sessions)
    return evaluate(active(instance), placements, duties, "B", instance.slots)
