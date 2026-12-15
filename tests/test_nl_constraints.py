"""Kiểm thử CT4 (nhập ràng buộc bằng câu tiếng Việt) với nhà cung cấp giả: không gọi mạng, không cần khóa API."""
import csv
import json
from pathlib import Path

import pytest

from src import nl_constraints as nl
from src.data_loader import load_instance
from src.data_loader_b import load_instance_b

ROOT = Path(__file__).resolve().parents[1]


class FakeProvider:
    """Trả lời định sẵn và ghi lại những gì được gửi đi."""

    def __init__(self, reply):
        self.reply = reply
        self.calls = []

    def complete(self, system, user, schema):
        self.calls.append((system, user, schema))
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


@pytest.fixture(scope="module")
def toy():
    return load_instance(str(ROOT / "data" / "toy"), str(ROOT / "configs" / "default.json")).instance


@pytest.fixture(scope="module")
def toy_b():
    return load_instance_b(str(ROOT / "data" / "toy_b"), str(ROOT / "configs" / "problem_b.json")).instance


def ok(template, params, mode="hard", weight=None):
    return {"status": "ok", "constraint": {"template": template, "mode": mode, "weight": weight, "params": params}}


def test_no_provider_by_default(monkeypatch):
    monkeypatch.delenv(nl.PROVIDER_ENV, raising=False)
    assert not nl.provider_configured() and nl.get_provider() is None


def test_provider_from_registry_and_module_path(monkeypatch):
    fake = FakeProvider("{}")
    nl.register_provider("fake-test", lambda: fake)
    monkeypatch.setenv(nl.PROVIDER_ENV, "fake-test")
    assert nl.provider_configured() and nl.get_provider() is fake
    monkeypatch.setenv(nl.PROVIDER_ENV, "tests.test_nl_constraints:FakeProvider")
    with pytest.raises(TypeError):          # nạp được hàm tạo; FakeProvider cần tham số nên gọi không đối số lỗi
        nl.get_provider()
    monkeypatch.setenv(nl.PROVIDER_ENV, "khong_co_module:make")
    with pytest.raises(nl.ProviderUnavailable):
        nl.get_provider()
    monkeypatch.setenv(nl.PROVIDER_ENV, "khongdangky")
    with pytest.raises(nl.ProviderUnavailable):
        nl.get_provider()


def test_order_sentence_becomes_u04(toy):
    fake = FakeProvider(json.dumps(ok("U04", {"before": "INT2204", "after": "MAT1099", "min_days": 2})))
    proposal = nl.interpret("Lập trình hướng đối tượng phải thi trước Toán rời rạc ít nhất 2 ngày", toy, "A", fake,
                            existing_ids=["c1"])
    assert proposal.status == "ok"
    assert proposal.constraint["id"] == "c2" and proposal.constraint["template"] == "U04"
    assert proposal.constraint["note"].startswith("Lập trình")
    assert "INT2204" in proposal.description and "2 ngày" in proposal.description


def test_soft_without_weight_gets_default_and_fenced_json_is_accepted(toy):
    reply = "```json\n" + json.dumps(ok("U07", {"target": {"type": "lecturer", "ids": "*"}, "max_per_day": 2},
                                        mode="soft")) + "\n```"
    proposal = nl.interpret("Hạn chế giám thị coi quá 2 ca một ngày", toy, "A", FakeProvider(reply))
    assert proposal.status == "ok" and proposal.constraint["weight"] == 50 and proposal.constraint["mode"] == "soft"


def test_dict_reply_for_problem_b(toy_b):
    fake = FakeProvider(ok("U01", {"target": {"type": "group", "ids": ["K67-CN1"]}, "slots": [{"weekday": 7}]}))
    proposal = nl.interpret("Nhóm K67-CN1 không học thứ 7", toy_b, "B", fake)
    assert proposal.status == "ok" and "Thứ 7" in proposal.description


@pytest.mark.parametrize("reply, status", [
    ({"status": "unsupported", "reason": "cần dữ liệu khoa", "closest_template": "U09"}, "unsupported"),
    ({"status": "ambiguous", "reason": "có hai môn Giải tích"}, "ambiguous"),
    ("không phải json", "invalid"),
    ({"status": "gi_do"}, "invalid"),
    ({"status": "ok"}, "invalid"),
    (ok("U01", {"target": {"type": "course", "ids": ["KHONGCO"]}, "slots": [{"date": "2026-12-14"}]}), "invalid"),
    (ok("U10", {"target": {"type": "lecturer", "ids": "*"}}, mode="soft"), "invalid"),   # U10 không có ở bài A
    (RuntimeError("429 quá hạn mức"), "error"),
])
def test_non_ok_replies(toy, reply, status):
    proposal = nl.interpret("một câu bất kỳ", toy, "A", FakeProvider(reply))
    assert proposal.status == status and proposal.reason
    if status == "unsupported":
        assert proposal.closest_template == "U09"
    if status == "invalid" and proposal.constraint is not None:
        assert proposal.messages                                  # lỗi của bộ kiểm tra CT1 đi kèm


def test_empty_sentence_does_not_call_provider(toy):
    fake = FakeProvider("{}")
    assert nl.interpret("   ", toy, "A", fake).status == "error" and fake.calls == []


def test_no_student_data_is_sent(toy):
    fake = FakeProvider({"status": "ambiguous", "reason": "x"})
    nl.interpret("MAT1099 không thi thứ 2", toy, "A", fake, include_lecturer_names=False)
    system, user, schema = fake.calls[0]
    with open(ROOT / "data" / "toy" / "enrollments.csv", encoding="utf-8") as f:
        students = {row["student_id"] for row in csv.DictReader(f)}
    sent = system + user + json.dumps(schema, ensure_ascii=False)
    assert not [s for s in students if s in sent]
    assert "Nguyễn Văn An" not in user and "GV01" in user          # chỉ gửi mã giảng viên khi tắt tên
    assert "U10" not in system and "U04" in system                 # danh mục đúng bài


def test_context_lists_codes_and_names(toy, toy_b):
    context = nl.build_context(toy, "A")
    assert {"id": "MAT1099", "name": "Toán rời rạc", "exam_type": "written"} in context["courses"]
    assert context["exam_days"][0] == {"date": "2026-12-14", "weekday": 2, "label": "Thứ 2"}
    context_b = nl.build_context(toy_b, "B")
    assert "K67-CN1" in context_b["groups"] and context_b["weekdays"] == [2, 3, 4, 5, 6, 7]


# ------------------------------------------------------------------------------------------------ bộ câu đánh giá

def _cases():
    return json.loads((ROOT / "experiments" / "nl_cases.json").read_text(encoding="utf-8"))["cases"]


def test_gold_answers_pass_ct1_checks(toy, toy_b):
    """Đáp án của mọi câu "ok" trong bộ đánh giá phải qua bộ kiểm tra CT1 trên đúng bộ dữ liệu."""
    from src.custom_constraints import check_one
    instances = {"toy": toy, "toy_b": toy_b}
    for case in _cases():
        expect = case["expect"]
        if expect["status"] != "ok":
            continue
        raw = {"id": "x", "template": expect["template"], "mode": expect["mode"], "params": expect["params"]}
        if expect["mode"] == "soft":
            raw["weight"] = 10
        parsed, messages = check_one(raw, instances[case["dataset"]], case["problem"])
        assert parsed is not None, (case["id"], [m.message for m in messages])


def test_eval_script_scores_a_perfect_provider(toy, toy_b):
    """Nhà cung cấp trả đúng đáp án thì mọi tỉ lệ bằng 1."""
    from experiments.nl_eval import evaluate, summary
    cases = _cases()
    answers = {c["text"]: c["expect"] for c in cases}

    class Oracle:
        def complete(self, system, user, schema):
            expect = answers[user.rsplit("Yêu cầu của cán bộ:\n", 1)[1]]
            if expect["status"] != "ok":
                return {"status": expect["status"][0], "reason": "ngoài danh mục"}
            return {"status": "ok", "constraint": {"template": expect["template"], "mode": expect["mode"],
                                                   "weight": None, "params": expect["params"]}}

    result = summary(evaluate(cases, Oracle(), {"toy": toy, "toy_b": toy_b}))
    assert result["cases"] == len(cases)
    assert all(v == 1 for k, v in result.items() if k != "cases"), result


# ------------------------------------------------------------------------------------------------ Gemini

class _Response:
    def __init__(self, payload):
        self.payload = payload

    def read(self):
        return json.dumps(self.payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _gemini_reply(text, finish="STOP"):
    return {"candidates": [{"content": {"role": "model", "parts": [{"text": text}]}, "finishReason": finish}]}


@pytest.fixture
def gemini_env(monkeypatch):
    monkeypatch.setenv(nl.PROVIDER_ENV, "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "khoa-thu-nghiem")
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    monkeypatch.delenv("GEMINI_RESPONSE_SCHEMA", raising=False)
    monkeypatch.setattr("src.nl_gemini.RETRY_DELAYS", (0.0, 0.0))
    sent = []

    def install(*replies):
        queue = list(replies)

        def fake_urlopen(request, timeout=None):
            sent.append(request)
            reply = queue.pop(0)
            if isinstance(reply, Exception):
                raise reply
            return _Response(reply)
        monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
        return sent
    return install


def test_gemini_request_shape_and_end_to_end(toy, gemini_env):
    answer = ok("U04", {"before": "INT2204", "after": "MAT1099", "min_days": 2})
    sent = gemini_env(_gemini_reply(json.dumps(answer)))
    provider = nl.get_provider()
    assert type(provider).__name__ == "GeminiProvider" and "khoa-thu-nghiem" not in repr(provider)
    proposal = nl.interpret("OOP thi trước Toán rời rạc ít nhất 2 ngày", toy, "A", provider)
    assert proposal.status == "ok" and proposal.constraint["template"] == "U04"
    request = sent[0]
    assert request.full_url.endswith("/v1beta/models/gemini-3.5-flash-lite:generateContent")
    assert "khoa-thu-nghiem" not in request.full_url
    assert request.get_header("X-goog-api-key") == "khoa-thu-nghiem"
    body = json.loads(request.data.decode("utf-8"))
    assert body["generationConfig"]["responseMimeType"] == "application/json"
    assert "responseJsonSchema" not in body["generationConfig"]
    assert "U04" in body["systemInstruction"]["parts"][0]["text"]
    assert "OOP thi trước" in body["contents"][0]["parts"][0]["text"]


def test_gemini_optional_schema_and_model(toy, gemini_env, monkeypatch):
    monkeypatch.setenv("GEMINI_MODEL", "gemini-4-hydrogen")
    monkeypatch.setenv("GEMINI_RESPONSE_SCHEMA", "1")
    sent = gemini_env(_gemini_reply('{"status": "ambiguous", "reason": "x"}'))
    assert nl.interpret("câu", toy, "A", nl.get_provider()).status == "ambiguous"
    assert "gemini-4-hydrogen:generateContent" in sent[0].full_url
    assert json.loads(sent[0].data)["generationConfig"]["responseJsonSchema"] == nl.RESPONSE_SCHEMA


def test_gemini_retries_then_reports_errors(toy, gemini_env):
    import io
    import urllib.error

    def http_error(code, message):
        body = json.dumps({"error": {"code": code, "message": message, "status": "X"}}).encode("utf-8")
        return urllib.error.HTTPError("https://x", code, message, {}, io.BytesIO(body))

    sent = gemini_env(http_error(503, "bận"), _gemini_reply('{"status": "unsupported", "reason": "y"}'))
    assert nl.interpret("câu", toy, "A", nl.get_provider()).status == "unsupported" and len(sent) == 2
    gemini_env(http_error(429, "hết hạn mức"), http_error(429, "hết hạn mức"), http_error(429, "hết hạn mức"))
    proposal = nl.interpret("câu", toy, "A", nl.get_provider())
    assert proposal.status == "error" and "429" in proposal.reason and "khoa-thu-nghiem" not in proposal.reason
    gemini_env({"promptFeedback": {"blockReason": "SAFETY"}})
    assert "SAFETY" in nl.interpret("câu", toy, "A", nl.get_provider()).reason
    gemini_env(_gemini_reply('{"status": "ok", "constr', finish="MAX_TOKENS"))
    assert "MAX_TOKENS" in nl.interpret("câu", toy, "A", nl.get_provider()).reason


def test_gemini_without_key_is_unavailable(gemini_env, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY")
    with pytest.raises(nl.ProviderUnavailable):
        nl.get_provider()


def test_lecturer_names_can_be_withheld(toy, monkeypatch):
    monkeypatch.setenv("NL_CONSTRAINTS_LECTURER_NAMES", "0")
    fake = FakeProvider({"status": "ambiguous", "reason": "x"})
    nl.interpret("GV01 bận", toy, "A", fake)
    assert "Nguyễn Văn An" not in fake.calls[0][1]


def test_empty_optional_params_are_dropped(toy_b):
    answer = ok("U09", {"target": {"type": "class_type", "ids": ["lab"]}, "rooms": ["G2-LAB1", "G2-LAB2"],
                        "buildings": []})
    proposal = nl.interpret("Lớp thực hành chỉ học ở G2-LAB1 hoặc G2-LAB2", toy_b, "B", FakeProvider(answer))
    assert proposal.status == "ok" and "buildings" not in proposal.constraint["params"]


def test_eval_compares_meaning(toy_b):
    from experiments.nl_eval import same_meaning
    target = {"type": "lecturer", "ids": ["GV07"]}
    every_day = [{"weekday": d, "period": [1, 2]} for d in range(2, 8)]
    assert same_meaning("U02", {"target": target, "slots": [{"period": [1, 2]}]},
                        {"target": target, "slots": every_day}, toy_b, "B")
    assert not same_meaning("U02", {"target": target, "slots": [{"period": [1, 2]}]},
                            {"target": target, "slots": every_day[:3]}, toy_b, "B")


def test_gemini_waits_for_retry_delay(toy, gemini_env, monkeypatch):
    import io
    import urllib.error
    waits = []
    monkeypatch.setattr("src.nl_gemini.time.sleep", waits.append)
    body = json.dumps({"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "message": "quota", "details": [
        {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "21s"}]}}).encode("utf-8")
    gemini_env(urllib.error.HTTPError("https://x", 429, "quota", {}, io.BytesIO(body)),
               _gemini_reply('{"status": "unsupported", "reason": "y"}'))
    assert nl.interpret("câu", toy, "A", nl.get_provider()).status == "unsupported" and waits == [21.0]


@pytest.mark.parametrize("reply", [
    {"status": "unsupported", "closest_template": []},
    {"status": "ok", "constraint": {"template": [], "params": {}}},
    {"status": "ok", "constraint": {"template": {}, "mode": {}, "params": {}}},
    {"status": "ok", "constraint": {"template": "U01", "mode": [], "params": []}},
    [], 5,
])
def test_wrong_types_in_reply_never_crash(toy, reply):
    assert nl.interpret("câu", toy, "A", FakeProvider(reply)).status in ("invalid", "unsupported")
