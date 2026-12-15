"""Kiểm tra lịch đã lưu theo bộ quy tắc tại thời điểm xếp."""
from dataclasses import replace

from src.custom_constraints import parse_constraints
from src.schedule import add_custom_report
from src.validator import validate
from src.validator_b import validate_b


def recheck(instance, table, problem):
    meta = table["meta"]
    if "constraints" not in meta and table.get("custom_constraints"):
        raise ValueError("Thiếu meta.constraints để kiểm tra lại ràng buộc bổ sung.")
    messages = []
    config = meta.get("config", {})
    if not isinstance(config, dict) or meta.get("problem") != problem:
        raise ValueError("Cấu hình đã lưu không khớp bài toán.")
    if problem == "B":
        allow = config.get("allow_lecture_in_lab", instance.allow_lecture_in_lab)
        if type(allow) is not bool:
            raise ValueError("Cấu hình allow_lecture_in_lab không hợp lệ.")
        instance = replace(instance, allow_lecture_in_lab=allow)
    rules = parse_constraints(meta.get("constraints", []), instance, problem, messages)
    if rules is None:
        raise ValueError("Cấu hình đã lưu không hợp lệ. " + " ".join(m.message for m in messages))
    checked = replace(instance, custom=rules)
    violations = validate_b(checked, table) if problem == "B" else validate(checked, table, config)
    table.pop("custom_constraints", None)
    if rules:
        add_custom_report(checked, table, problem)
    return violations
