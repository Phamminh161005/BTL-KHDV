"""Đánh giá CT4: chạy các câu trong experiments/nl_cases.json qua nhà cung cấp ngôn ngữ đang cấu hình.

    $env:NL_CONSTRAINTS_PROVIDER = "gemini"; $env:GEMINI_API_KEY = "<khóa>"   # docs/custom_constraints.md mục 8.2
    python experiments/nl_eval.py [--cases experiments/nl_cases.json] [--out experiments/results/nl_constraints.csv]

Mỗi câu so với đáp án: đúng trạng thái (ok/unsupported/ambiguous), đúng mẫu, đúng cứng/mềm, đúng tham số (so sau khi
chuẩn hóa thứ tự mã và ca), và đề xuất có qua bộ kiểm tra CT1 hay không. Không gửi dữ liệu sinh viên (xem
src/nl_constraints.py).
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src import nl_constraints as nl  # noqa: E402
from src.data_loader import load_instance  # noqa: E402
from src.data_loader_b import load_instance_b  # noqa: E402

FIELDS = ["id", "problem", "text", "expected", "status", "template", "mode", "status_ok", "template_ok", "mode_ok",
          "params_ok", "valid", "seconds", "reason", "proposal"]


def _norm(value):
    """Chuẩn hóa để so tham số: danh sách mã/ca không phụ thuộc thứ tự, period dạng danh sách."""
    if isinstance(value, dict):
        out = {k: _norm(v) for k, v in value.items() if v is not None or k == "period"}
        if "period" in out and isinstance(out["period"], list):
            out["period"] = sorted(out["period"]) if len(out["period"]) > 1 else out["period"][0]
        return out
    if isinstance(value, list):
        items = [_norm(v) for v in value]
        return sorted(items, key=lambda v: json.dumps(v, sort_keys=True, ensure_ascii=False))
    return value


def params_match(expected: dict, got: dict) -> bool:
    got = got or {}
    for key, value in expected.items():
        other = got.get(key)
        if key == "min_days" and other is None:
            other = 0
        if _norm(value) != _norm(other):
            return False
    return True


_SEMANTIC_SKIP = {"id", "mode", "weight", "enabled", "raw"}


def same_meaning(template: str, expected: dict, got: dict, instance, problem: str) -> bool:
    """So nghĩa: giải cả hai bộ tham số thành tập ca, đơn vị, phòng cụ thể trên dữ liệu rồi so. Ví dụ "mọi thứ,
    ca 1–2" và "thứ 2..7 ca 1–2" là một; "period": null và không ghi period là một."""
    from dataclasses import fields
    from src.custom_constraints import check_one
    parsed = []
    for params in (expected, got):
        raw = {"id": "e", "template": template, "mode": "hard", "params": params}
        c, _ = check_one(raw, instance, problem, [])
        if c is None:
            return False
        parsed.append(c)
    return all(getattr(parsed[0], f.name) == getattr(parsed[1], f.name)
               for f in fields(parsed[0]) if f.name not in _SEMANTIC_SKIP)


def load_instances():
    a = load_instance(str(ROOT / "data" / "toy"), str(ROOT / "configs" / "default.json"), with_constraints=False)
    b = load_instance_b(str(ROOT / "data" / "toy_b"), str(ROOT / "configs" / "problem_b.json"),
                        with_constraints=False)
    return {"toy": a.instance, "toy_b": b.instance}


def evaluate(cases: list[dict], provider, instances=None) -> list[dict]:
    instances = instances or load_instances()
    rows = []
    for case in cases:
        expect = case["expect"]
        started = time.perf_counter()
        proposal = nl.interpret(case["text"], instances[case["dataset"]], case["problem"], provider)
        seconds = time.perf_counter() - started
        raw = proposal.constraint or {}
        got_status = "ok" if proposal.status in ("ok", "invalid") and raw else proposal.status
        if expect["status"] == "ok":
            status_ok = got_status == "ok"
            template_ok = raw.get("template") == expect["template"]
            mode_ok = raw.get("mode") == expect["mode"]
            p_ok = template_ok and (params_match(expect["params"], raw.get("params")) or same_meaning(
                expect["template"], expect["params"], raw.get("params") or {}, instances[case["dataset"]],
                case["problem"]))
        else:
            status_ok = proposal.status in expect["status"]
            template_ok = mode_ok = p_ok = status_ok
        rows.append({
            "id": case["id"], "problem": case["problem"], "text": case["text"],
            "expected": expect.get("template") or "/".join(expect["status"]),
            "status": proposal.status, "template": raw.get("template", ""), "mode": raw.get("mode", ""),
            "status_ok": status_ok, "template_ok": template_ok, "mode_ok": mode_ok, "params_ok": p_ok,
            "valid": proposal.status == "ok", "seconds": round(seconds, 2), "reason": proposal.reason,
            "proposal": json.dumps(raw.get("params"), ensure_ascii=False) if raw else "",
        })
    return rows


def summary(rows: list[dict]) -> dict:
    supported = [r for r in rows if r["expected"].startswith("U")]
    other = [r for r in rows if not r["expected"].startswith("U")]
    share = lambda rs, key: round(sum(bool(r[key]) for r in rs) / len(rs), 3) if rs else None
    return {"cases": len(rows), "template_accuracy": share(supported, "template_ok"),
            "mode_accuracy": share(supported, "mode_ok"), "params_accuracy": share(supported, "params_ok"),
            "valid_rate": share(supported, "valid"), "out_of_catalog_detected": share(other, "status_ok")}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--cases", default=str(ROOT / "experiments" / "nl_cases.json"))
    parser.add_argument("--out", default=str(ROOT / "experiments" / "results" / "nl_constraints.csv"))
    args = parser.parse_args(argv)
    provider = nl.get_provider()
    if provider is None:
        print(f"Chưa cấu hình nhà cung cấp: đặt {nl.PROVIDER_ENV}=gemini và GEMINI_API_KEY "
              "(docs/custom_constraints.md mục 8.2).")
        return 2
    cases = json.loads(Path(args.cases).read_text(encoding="utf-8"))["cases"]
    rows = evaluate(cases, provider)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    print(json.dumps(summary(rows), ensure_ascii=False, indent=2))
    print(f"Đã ghi {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
