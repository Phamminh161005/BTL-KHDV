"""Đọc và kiểm tra file cấu hình (data_schema mục 6)."""
from __future__ import annotations

import copy
import json
import math
from typing import Optional

from src.instance import Message

DEFAULT_CONFIG: dict = {
    "problem": "A",                 # "A" lịch thi, "B" lịch học theo tuần (data_schema mục 9.8)
    # "single", "two_phase", "auto" (chọn theo số môn) hoặc "lns" (tìm kiếm lân cận lớn), model_spec A.7.
    # Mặc định trùng configs/default.json, để
    # một file cấu hình tự viết mà thiếu khóa này vẫn chạy được dữ liệu lớn.
    "strategy": "auto",
    "time_limit_sec": 300,
    "num_workers": 8,
    "random_seed": 0,
    # Danh sách seed để chạy nhiều lần và giữ lời giải tốt nhất (bài A); null hoặc một seed: chạy một lần
    "seeds": None,
    # Bài A: "baseline" thì lấy lịch tham lam của src/baseline.py làm lời giải gợi ý cho ILP (khởi động ấm)
    "warm_start": "baseline",
    "proctors_per_room": 2,
    "forbid_own_course": False,
    "written_capacity_ratio": 0.5,
    "default_max_sittings_computer": 3,
    "weights": {"A-S1": 100, "A-S2": 30, "A-S3": 50, "A-S4": 1, "A-S5": 20, "A-S6": 200,
                "B-S1": 1, "B-S2": 50, "B-S3": 100, "B-S4": 30},
    # Bài toán B: ngưỡng sử dụng phòng máy rho của B-S4 (model_spec B.6)
    "lab_reserve_ratio": 0.85,
    # Bài toán B: cho phép lớp lý thuyết học ở phòng máy (model_spec B.3); mặc định không
    "allow_lecture_in_lab": False,
    # Xếp lại khi có sự cố (model_spec A.14, B.9)
    "reschedule": {
        "time_limit_sec": 45,
        "weights": {"A-R1": 1000, "A-R2": 100, "A-R3": 50, "A-R4": 20, "B-R1": 100, "B-R2": 20},
    },
}


def _is_int(x) -> bool:
    return isinstance(x, int) and not isinstance(x, bool)


def _is_number(x) -> bool:
    return (isinstance(x, (int, float)) and not isinstance(x, bool)
            and (not isinstance(x, float) or math.isfinite(x)))


_VALIDATORS = {
    "problem": lambda x: x in ("A", "B"),
    "lab_reserve_ratio": lambda x: _is_number(x) and 0 < x <= 1,
    "strategy": lambda x: x in ("single", "two_phase", "auto", "lns"),
    "seeds": lambda x: x is None or (isinstance(x, list) and len(x) >= 1
                                     and all(_is_int(v) and v >= 0 for v in x)),
    "allow_lecture_in_lab": lambda x: isinstance(x, bool),
    "warm_start": lambda x: x in (None, "baseline"),
    "time_limit_sec": lambda x: _is_number(x) and x > 0,
    "num_workers": lambda x: _is_int(x) and x >= 1,
    "random_seed": lambda x: _is_int(x) and x >= 0,
    "proctors_per_room": lambda x: _is_int(x) and x >= 1,
    "forbid_own_course": lambda x: isinstance(x, bool),
    "written_capacity_ratio": lambda x: _is_number(x) and 0 < x <= 1,
    "default_max_sittings_computer": lambda x: _is_int(x) and x >= 1,
}


def load_config(path: Optional[str], messages: list[Message]) -> dict:
    """Trả về cấu hình đầy đủ (đã điền mặc định). Lỗi được ghi vào messages với mã D12."""
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    if path is None:
        return cfg
    fname = "config.json"
    try:
        with open(path, encoding="utf-8-sig") as f:
            user = json.load(f)
    except (OSError, UnicodeError, json.JSONDecodeError) as e:
        messages.append(Message("D12", "error", f"Không đọc được cấu hình: {e}", fname))
        return cfg
    if not isinstance(user, dict):
        messages.append(Message("D12", "error", "Cấu hình phải là một đối tượng JSON", fname))
        return cfg

    for key, value in user.items():
        if key not in DEFAULT_CONFIG:
            messages.append(Message("D12", "warning", f"Khóa cấu hình lạ '{key}', bị bỏ qua", fname))
        elif key == "weights":
            if not isinstance(value, dict):
                messages.append(Message("D12", "error", "'weights' phải là một đối tượng", fname))
                continue
            for wkey, wval in value.items():
                if wkey not in DEFAULT_CONFIG["weights"]:
                    messages.append(Message("D12", "warning", f"Trọng số lạ '{wkey}', bị bỏ qua", fname))
                elif not (_is_int(wval) and wval >= 0):
                    messages.append(Message("D12", "error", f"Trọng số {wkey} phải là số nguyên ≥ 0", fname))
                else:
                    cfg["weights"][wkey] = wval
        elif key == "reschedule":
            _load_reschedule(value, cfg["reschedule"], messages, fname)
        elif _VALIDATORS[key](value):
            cfg[key] = value
        else:
            messages.append(Message("D12", "error", f"Giá trị cấu hình '{key}' không hợp lệ: {value!r}", fname))
    return cfg


def _load_reschedule(value, target: dict, messages: list[Message], fname: str) -> None:
    """Khóa 'reschedule': {"time_limit_sec": số dương, "weights": {"A-R1".."A-R4": số nguyên ≥ 0}}."""
    if not isinstance(value, dict):
        messages.append(Message("D12", "error", "'reschedule' phải là một đối tượng", fname))
        return
    for key, val in value.items():
        if key == "time_limit_sec":
            if _is_number(val) and val > 0:
                target[key] = val
            else:
                messages.append(Message("D12", "error", f"reschedule.time_limit_sec không hợp lệ: {val!r}", fname))
        elif key == "weights" and isinstance(val, dict):
            for wkey, wval in val.items():
                if wkey not in target["weights"]:
                    messages.append(Message("D12", "warning", f"Trọng số xếp lại lạ '{wkey}', bị bỏ qua", fname))
                elif not (_is_int(wval) and wval >= 0):
                    messages.append(Message("D12", "error", f"Trọng số {wkey} phải là số nguyên ≥ 0", fname))
                else:
                    target["weights"][wkey] = wval
        elif key == "weights":
            messages.append(Message("D12", "error", "'reschedule.weights' phải là một đối tượng", fname))
        else:
            messages.append(Message("D12", "warning", f"Khóa cấu hình lạ 'reschedule.{key}', bị bỏ qua", fname))
