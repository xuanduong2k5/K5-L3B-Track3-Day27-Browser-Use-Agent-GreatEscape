"""Mô-đun [1] — Kịch bản Playwright $0 cho Tiền Sảnh (`harness/pipelines/script_pipeline.py`)."""
from __future__ import annotations

from typing import Any, Mapping

_FIELDS = (("#member-id", "member_id"), ("#member-password", "password"), ("#booking-ref", "booking_code"))
_SUBMIT = "#btn-checkin-submit"
_TIMEOUT_MS = 2000


def _fallback(code: str, detail: str) -> dict[str, Any]:
    return {"ok": False, "passed": False, "error_code": code, "fallback_to_agent": True, "detail": detail}


def run_script_pipeline(page: Any, credentials: Mapping[str, Any]) -> dict[str, Any]:
    """Điền biểu mẫu quen thuộc khi đủ 4 selector duy nhất; mọi trường hợp khác nhường Agent đọc nhãn."""
    try:
        kiosk = page.get_by_role("button", name="Trạm kiểm thẻ thành viên", exact=True)
        if kiosk.count() == 1:
            kiosk.click(timeout=_TIMEOUT_MS)
        for selector in [s for s, _ in _FIELDS] + [_SUBMIT]:
            target = page.locator(selector)
            if target.count() != 1 or not target.is_visible():
                return _fallback("NOT_FOUND", f"không thấy đúng 1 {selector}, chuyển cho Agent")
        for selector, key in _FIELDS:
            page.fill(selector, str(credentials[key]), timeout=_TIMEOUT_MS)
        page.click(_SUBMIT, timeout=_TIMEOUT_MS)
    except Exception as e:  # noqa: BLE001 — lỗi giao diện thì nhường Agent thay vì làm gãy lượt chạy
        return _fallback("EXEC_ERROR", str(e).splitlines()[0][:160])
    return {
        "ok": True,
        "passed": True,
        "error_code": "OK",
        "fallback_to_agent": True,
        "detail": "đã gửi biểu mẫu Tiền Sảnh bằng kịch bản $0",
    }
