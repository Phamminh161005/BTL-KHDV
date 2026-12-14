"""Nhà cung cấp Gemini (Google) cho CT4, gọi REST API generateContent bằng thư viện chuẩn (không cần cài SDK).

Bật bằng biến môi trường:

    NL_CONSTRAINTS_PROVIDER=gemini
    GEMINI_API_KEY=<khóa lấy ở Google AI Studio>          # bắt buộc, không ghi vào mã hay tệp cấu hình
    GEMINI_MODEL=gemini-3.5-flash-lite                   # tùy chọn, xem danh sách mô hình đang hỗ trợ trên AI Studio
    GEMINI_TIMEOUT=30                                    # tùy chọn, giây cho mỗi lần gọi
    GEMINI_RESPONSE_SCHEMA=1                             # tùy chọn: gửi kèm lược đồ JSON (responseJsonSchema)

Mặc định chỉ yêu cầu trả JSON (responseMimeType = application/json); câu trả lời luôn được src/nl_constraints.py
đọc lại và kiểm tra bằng bộ kiểm tra của CT1, nên không phụ thuộc vào việc Gemini có áp lược đồ hay không.
Khóa đi trong header x-goog-api-key, không nằm trong URL, và không bao giờ xuất hiện trong thông báo lỗi.
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request

from src.nl_constraints import ProviderUnavailable

API_BASE = "https://generativelanguage.googleapis.com/v1beta"
DEFAULT_MODEL = "gemini-3.5-flash-lite"
RETRY_STATUS = (429, 500, 502, 503, 504)
RETRY_DELAYS = (1.0, 3.0)
MAX_RETRY_WAIT = 65.0          # 429 của gói miễn phí kèm retryDelay (thường dưới một phút): chờ đúng mức đó


class GeminiError(RuntimeError):
    pass


class GeminiProvider:
    def __init__(self, api_key: str, model: str = DEFAULT_MODEL, timeout: float = 30.0,
                 base: str = API_BASE, use_schema: bool = False):
        if not api_key:
            raise ProviderUnavailable("Chưa đặt biến môi trường GEMINI_API_KEY")
        self._key = api_key
        self.model = model
        self.timeout = timeout
        self.base = base.rstrip("/")
        self.use_schema = use_schema
        self.label = f"Gemini ({model})"

    def __repr__(self) -> str:          # không in khóa
        return f"GeminiProvider(model={self.model!r})"

    def request_body(self, system: str, user: str, schema: dict) -> dict:
        config: dict = {"responseMimeType": "application/json", "temperature": 0}
        if self.use_schema:
            config["responseJsonSchema"] = schema
        return {"systemInstruction": {"parts": [{"text": system}]},
                "contents": [{"role": "user", "parts": [{"text": user}]}],
                "generationConfig": config}

    def complete(self, system: str, user: str, schema: dict) -> str:
        url = f"{self.base}/models/{self.model}:generateContent"
        data = json.dumps(self.request_body(system, user, schema), ensure_ascii=False).encode("utf-8")
        for attempt in range(len(RETRY_DELAYS) + 1):
            request = urllib.request.Request(url, data=data, method="POST", headers={
                "Content-Type": "application/json; charset=utf-8", "x-goog-api-key": self._key})
            try:
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    return extract_text(json.loads(response.read().decode("utf-8")))
            except urllib.error.HTTPError as e:
                error = _error_body(e)
                if e.code in RETRY_STATUS and attempt < len(RETRY_DELAYS):
                    wait = _retry_delay(error)
                    time.sleep(wait if wait is not None and wait <= MAX_RETRY_WAIT else RETRY_DELAYS[attempt])
                    continue
                raise GeminiError(_http_error_text(e, error)) from None
            except urllib.error.URLError as e:
                raise GeminiError(f"Không kết nối được Gemini: {e.reason}") from None
            except TimeoutError:
                raise GeminiError(f"Gemini không trả lời trong {self.timeout:g} giây") from None
        raise GeminiError("Gemini không trả lời")       # không tới được: vòng lặp luôn return hoặc raise


def _error_body(e: urllib.error.HTTPError) -> dict:
    try:
        error = json.loads(e.read().decode("utf-8")).get("error", {})
        return error if isinstance(error, dict) else {}
    except (ValueError, AttributeError, UnicodeError, OSError):
        return {}


def _retry_delay(error: dict):
    """Số giây Google yêu cầu chờ (RetryInfo.retryDelay, dạng "37s"), nếu có."""
    for detail in error.get("details") or []:
        if isinstance(detail, dict) and str(detail.get("@type", "")).endswith("RetryInfo"):
            try:
                return float(str(detail.get("retryDelay", "")).rstrip("s"))
            except ValueError:
                return None
    return None


def _http_error_text(e: urllib.error.HTTPError, error: dict) -> str:
    detail = f"{error.get('status', '')}: {error.get('message', '')}".strip(": ") or (e.reason or "")
    hint = {400: " (kiểm tra tên mô hình GEMINI_MODEL)", 403: " (khóa không hợp lệ hoặc chưa bật Gemini API)",
            404: " (mô hình không tồn tại, kiểm tra GEMINI_MODEL)", 429: " (vượt hạn mức, thử lại sau)"}
    return f"Gemini trả lỗi {e.code} {detail}{hint.get(e.code, '')}"


def extract_text(data: dict) -> str:
    """Lấy phần văn bản của ứng viên đầu tiên; báo lỗi rõ khi bị chặn hoặc bị cắt."""
    candidates = data.get("candidates") or []
    if not candidates:
        reason = (data.get("promptFeedback") or {}).get("blockReason")
        raise GeminiError(f"Gemini từ chối câu hỏi ({reason})" if reason else "Gemini không trả về kết quả")
    first = candidates[0]
    finish = first.get("finishReason")
    parts = (first.get("content") or {}).get("parts") or []
    text = "".join(p.get("text", "") for p in parts if isinstance(p, dict) and not p.get("thought"))
    if finish not in (None, "STOP"):
        raise GeminiError(f"Gemini dừng giữa chừng (finishReason = {finish})")
    if not text.strip():
        raise GeminiError("Gemini trả về nội dung rỗng")
    return text


def make_provider() -> GeminiProvider:
    try:
        timeout = float(os.environ.get("GEMINI_TIMEOUT", "30"))
    except ValueError:
        raise ProviderUnavailable("GEMINI_TIMEOUT phải là số giây") from None
    return GeminiProvider(os.environ.get("GEMINI_API_KEY", "").strip(),
                          model=os.environ.get("GEMINI_MODEL", "").strip() or DEFAULT_MODEL,
                          timeout=timeout,
                          base=os.environ.get("GEMINI_API_BASE", "").strip() or API_BASE,
                          use_schema=os.environ.get("GEMINI_RESPONSE_SCHEMA", "") == "1")
