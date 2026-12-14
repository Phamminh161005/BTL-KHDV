"""Kiểm thử giao diện phần "Ràng buộc bổ sung" (CT1) và nhập bằng câu tiếng Việt (CT4)."""
import json
import shutil
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from src import nl_constraints as nl

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app" / "app.py"


@pytest.fixture
def dirs(tmp_path, monkeypatch):
    data_dir, output_dir = tmp_path / "data", tmp_path / "output"
    shutil.copytree(ROOT / "data" / "toy", data_dir / "toy")
    shutil.copytree(ROOT / "data" / "toy_b", data_dir / "toy_b")
    output_dir.mkdir()
    monkeypatch.setenv("EXAM_APP_DATA_DIR", str(data_dir))
    monkeypatch.setenv("EXAM_APP_OUTPUT_DIR", str(output_dir))
    monkeypatch.delenv(nl.PROVIDER_ENV, raising=False)
    return data_dir, output_dir


def open_toy(timeout=60):
    app = AppTest.from_file(str(APP), default_timeout=timeout).run()
    app.radio[0].set_value("Bộ dữ liệu có sẵn").run()
    next(sb for sb in app.selectbox if sb.label == "Chọn bộ dữ liệu").select("toy").run()
    assert not app.exception
    return app


def section(app, prefix):
    """Khối expander "Ràng buộc bổ sung" của bài A (prefix cc_a) hoặc B (cc_b)."""
    found = [e for e in app.expander if e.label.startswith("Ràng buộc bổ sung")]
    keyed = [e for e in found if any(w.key and w.key.startswith(prefix) for w in e.selectbox)]
    return keyed[0]


def widget(group, label):
    return next(w for w in group if w.label == label)


def saved(data_dir, name="toy"):
    path = data_dir / name / "constraints.json"
    return json.loads(path.read_text(encoding="utf-8"))["constraints"] if path.is_file() else []


def test_add_toggle_and_delete_constraint_a(dirs):
    data_dir, _ = dirs
    app = open_toy()
    box = section(app, "cc_a")
    assert box.label == "Ràng buộc bổ sung (0)"
    assert any("NL_CONSTRAINTS_PROVIDER" in c.value for c in box.caption)      # CT4 ẩn khi chưa cấu hình
    widget(box.selectbox, "Mẫu").select("U01").run()
    box = section(app, "cc_a")
    widget(box.multiselect, "Chọn môn").select("MAT1099").run()
    box = section(app, "cc_a")
    widget(box.multiselect, "Ngày").select("2026-12-16").run()
    box = section(app, "cc_a")
    widget(box.button, "Thêm ràng buộc").click().run()
    assert not app.exception
    rows = saved(data_dir)
    assert len(rows) == 1 and rows[0]["template"] == "U01" and rows[0]["mode"] == "soft"
    assert rows[0]["params"]["target"] == {"type": "course", "ids": ["MAT1099"]}

    box = section(app, "cc_a")
    assert box.label == "Ràng buộc bổ sung (1)"
    assert "MAT1099" in box.dataframe[0].value.iloc[0]["Mô tả"]
    widget(box.button, "Chuyển sang cứng").click().run()
    assert saved(data_dir)[0]["mode"] == "hard"
    widget(section(app, "cc_a").button, "Tắt").click().run()
    assert saved(data_dir)[0]["enabled"] is False
    widget(section(app, "cc_a").button, "Xóa").click().run()
    assert saved(data_dir) == []


def test_run_shows_constraint_results_and_conflict_actions(dirs):
    data_dir, output_dir = dirs
    constraints = [
        {"id": "fix", "template": "U03", "mode": "hard",
         "params": {"target": {"type": "course", "ids": ["INT2204"]}, "slots": [{"date": "2026-12-16", "period": 2}],
                    "rooms": ["G2-101", "G2-102"]}},
        {"id": "ban", "template": "U01", "mode": "hard",
         "params": {"target": {"type": "course", "ids": ["INT2204"]}, "slots": [{"date": "2026-12-16"}]}},
    ]
    (data_dir / "toy" / "constraints.json").write_text(json.dumps({"version": 1, "constraints": constraints}),
                                                       encoding="utf-8")
    app = open_toy(timeout=180)
    next(n for n in app.number_input if n.label.startswith("time_limit_sec")).set_value(10).run()
    next(b for b in app.button if b.label == "Xếp lịch").click().run()
    assert not app.exception
    result = json.loads((output_dir / "toy" / "schedule.json").read_text(encoding="utf-8"))
    assert result["status"] == "INFEASIBLE"
    assert any("X01" in m["code"] for m in result["messages"])
    box = section(app, "cc_a")
    assert any("xung đột giữa: fix, ban" in w.value or "xung đột giữa: ban, fix" in w.value for w in box.warning)
    widget(box.button, "Chuyển các ràng buộc này sang mềm").click().run()
    rows = saved(data_dir)
    assert [r["mode"] for r in rows] == ["soft", "soft"] and all(r["weight"] > 0 for r in rows)

    next(b for b in app.button if b.label == "Xếp lịch").click().run()
    result = json.loads((output_dir / "toy" / "schedule.json").read_text(encoding="utf-8"))
    assert result["status"] in ("OPTIMAL", "FEASIBLE") and result["violations"] == []
    assert {r["id"] for r in result["custom_constraints"]} == {"fix", "ban"}
    assert any(s.value == "Ràng buộc bổ sung" for s in app.subheader)


def test_nl_proposal_needs_confirmation(dirs, monkeypatch):
    data_dir, _ = dirs

    class Fake:
        def complete(self, system, user, schema):
            return {"status": "ok", "constraint": {"template": "U04", "mode": "hard", "weight": None,
                                                   "params": {"before": "INT2204", "after": "MAT1099",
                                                              "min_days": 1}}}

    nl.register_provider("fake-ui", Fake)
    monkeypatch.setenv(nl.PROVIDER_ENV, "fake-ui")
    app = open_toy()
    box = section(app, "cc_a")
    widget(box.text_input, "Yêu cầu").input("OOP thi trước Toán rời rạc ít nhất 1 ngày").run()
    widget(section(app, "cc_a").button, "Phân tích câu").click().run()
    assert not app.exception
    box = section(app, "cc_a")
    assert any("Đề xuất:" in i.value and "INT2204" in i.value for i in box.info)
    assert saved(data_dir) == []                                    # chưa xác nhận thì chưa lưu
    widget(box.button, "Xác nhận và thêm").click().run()
    rows = saved(data_dir)
    assert len(rows) == 1 and rows[0]["template"] == "U04" and rows[0]["note"].startswith("OOP")


def test_broken_file_blocks_run_but_stays_editable(dirs):
    data_dir, _ = dirs
    (data_dir / "toy" / "constraints.json").write_text(json.dumps({"version": 1, "constraints": [
        {"id": "x", "template": "U01", "mode": "hard",
         "params": {"target": {"type": "course", "ids": ["KHONGCO"]}, "slots": [{"date": "2026-12-14"}]}}]}),
        encoding="utf-8")
    app = open_toy()
    assert next(b for b in app.button if b.label == "Xếp lịch").disabled
    box = section(app, "cc_a")
    assert any("C05" in e.value for e in box.error)
    widget(box.button, "Xóa").click().run()
    assert saved(data_dir) == []
    assert not next(b for b in app.button if b.label == "Xếp lịch").disabled


def test_problem_b_section_and_run(dirs):
    data_dir, output_dir = dirs
    (data_dir / "toy_b" / "constraints.json").write_text(json.dumps({"version": 1, "constraints": [
        {"id": "b1", "template": "U01", "mode": "hard",
         "params": {"target": {"type": "group", "ids": ["K67-CN1"]}, "slots": [{"weekday": 7}]}},
        {"id": "b2", "template": "U10", "mode": "soft", "weight": 5,
         "params": {"target": {"type": "lecturer", "ids": "*"}}}]}), encoding="utf-8")
    app = AppTest.from_file(str(APP), default_timeout=120).run()
    box = section(app, "cc_b")
    assert box.label == "Ràng buộc bổ sung (2)"
    assert "U10" in widget(box.selectbox, "Mẫu").options[-1]
    app.button(key="b_run_solver").click().run()
    assert not app.exception
    table = json.loads((output_dir / "toy_b" / "timetable.json").read_text(encoding="utf-8"))
    assert table["status"] == "OPTIMAL" and table["violations"] == []
    assert {r["id"]: r["violations"] for r in table["custom_constraints"]}["b1"] == 0
    assert any(s.value == "Ràng buộc bổ sung" for s in app.subheader)


def test_busy_and_avoid_fields_create_hard_and_soft_u01(dirs):
    data_dir, _ = dirs
    app = open_toy()
    box = section(app, "cc_a")
    widget(box.selectbox, "Giảng viên").select("GV03").run()
    box = section(app, "cc_a")
    widget(box.multiselect, "Ca bận (không xếp)").select(("2026-12-17", 3)).run()
    box = section(app, "cc_a")
    widget(box.multiselect, "Ca muốn tránh (vẫn xếp được nếu cần)").select(("2026-12-14", 1)).run()
    widget(section(app, "cc_a").button, "Lưu ca bận/ca muốn tránh").click().run()
    assert not app.exception
    rows = saved(data_dir)
    assert [(r["template"], r["mode"]) for r in rows] == [("U01", "hard"), ("U01", "soft")]
    assert rows[0]["params"] == {"target": {"type": "lecturer", "ids": ["GV03"]},
                                 "slots": [{"date": "2026-12-17", "period": 3}]}
    assert rows[1]["weight"] == 50
