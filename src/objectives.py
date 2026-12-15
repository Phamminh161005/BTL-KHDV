"""Weight presets and paired runs with identical solver settings."""
from __future__ import annotations

import json
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

PRESETS_PATH = Path(__file__).resolve().parents[1] / "configs" / "objective_presets.json"
GROUPS = {
    "A": {"students": ("A-S1", "A-S2"), "resources": ("A-S3", "A-S4", "A-S6"), "lecturers": ("A-S5",)},
    "B": {"students": ("B-S3",), "resources": ("B-S1", "B-S4"), "lecturers": ("B-S2",)},
}


def preset_weights(problem: str, defaults: dict, preset: str) -> dict[str, int]:
    factors = json.loads(PRESETS_PATH.read_text(encoding="utf-8"))[preset]
    return {key: value * factors.get(key, 1) for key, value in defaults["weights"].items()
            if key.startswith(f"{problem}-S")}


def priority_weights_b(instance, order, defaults):
    """Mỗi đơn vị của nhóm trước lớn hơn tổng điểm tối đa của các nhóm sau."""
    groups = GROUPS["B"]
    if len(order) != 3 or set(order) != set(groups):
        raise ValueError("Chọn đủ ba nhóm, mỗi nhóm đúng một lần.")
    if any(c.enabled and not c.hard for c in instance.custom):
        raise ValueError("Có quy tắc mềm CT01. Hãy dùng các bộ trọng số thông thường để tính cả quy tắc này.")
    sessions = sum(c.sessions for c in instance.classes.values())
    max_seats = max(room.capacity for room in instance.rooms.values())
    bounds = {"B-S1": max_seats * sessions, "B-S2": sessions, "B-S3": sessions, "B-S4": sessions}
    base = defaults["weights"]
    result = {}
    tail = 0
    for group in reversed(order):
        scale = tail + 1
        for key in groups[group]:
            # Các nhóm một tiêu chí dùng đơn vị một buổi. Giữ tỷ lệ B-S1 và B-S4.
            result[key] = scale * (base[key] if group == "resources" else 1)
            tail += bounds[key] * result[key]
    if tail * len(instance.rooms) * len(instance.slots) >= 2**53:
        raise ValueError("Dữ liệu quá lớn để mã hóa thứ tự an toàn. Hãy dùng bộ trọng số thông thường.")
    return result


def compare_objectives(folder, config, weights_pair, *, problem, solver, output_dir):
    """Run sequentially; change only weights, never overwrite an ordinary schedule."""
    from src.run import run

    if solver == "baseline":
        raise ValueError("Cần chọn bộ giải tối ưu để so sánh mục tiêu.")
    if len(weights_pair) != 2:
        raise ValueError("Cần đúng hai bộ trọng số.")
    output_dir = Path(output_dir)
    result = []
    with TemporaryDirectory() as tmp:
        # Cố định cả CSV lẫn quy tắc CT01 khi người khác đang sửa bộ dữ liệu chung.
        source = Path(folder).resolve()
        snapshot = Path(tmp) / "inputs" / source.name
        snapshot.mkdir(parents=True)
        for file in source.iterdir():
            if file.is_file() and (file.suffix.lower() == ".csv" or file.name == "constraints.json"):
                shutil.copyfile(file, snapshot / file.name)
        path = Path(tmp) / "config.json"
        for index, weights in enumerate(weights_pair, start=1):
            cfg = {**config, "problem": problem, "weights": {**config["weights"], **weights}}
            path.write_text(json.dumps(cfg), encoding="utf-8")
            result.append(run(str(snapshot), str(path), str(output_dir / f"objective_{index}.json"),
                              solver=solver, diagnose=False, problem=problem))
    return result
