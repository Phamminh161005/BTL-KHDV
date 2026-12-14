"""Weight presets and paired runs with identical solver settings."""
from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory

PRESETS_PATH = Path(__file__).resolve().parents[1] / "configs" / "objective_presets.json"


def preset_weights(problem: str, defaults: dict, preset: str) -> dict[str, int]:
    factors = json.loads(PRESETS_PATH.read_text(encoding="utf-8"))[preset]
    return {key: value * factors.get(key, 1) for key, value in defaults["weights"].items()
            if key.startswith(f"{problem}-S")}


def compare_objectives(folder, config, weights_pair, *, problem, solver, output_dir):
    """Run sequentially; change only weights, never overwrite an ordinary schedule."""
    from src.run import run

    if solver == "baseline":
        raise ValueError("Use an optimizing solver for objective comparisons.")
    output_dir = Path(output_dir)
    result = []
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "config.json"
        for index, weights in enumerate(weights_pair, start=1):
            cfg = {**config, "problem": problem, "weights": {**config["weights"], **weights}}
            path.write_text(json.dumps(cfg), encoding="utf-8")
            result.append(run(str(folder), str(path), str(output_dir / f"objective_{index}.json"),
                              solver=solver, diagnose=False, problem=problem))
    return result
