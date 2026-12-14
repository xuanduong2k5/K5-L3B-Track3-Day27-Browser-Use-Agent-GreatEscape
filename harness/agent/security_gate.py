"""Mô-đun [7] — Cổng an ninh tất định $0 trước MỌI hành động (`harness/agent/security_gate.py`)."""
from __future__ import annotations

import re
from typing import Any, Mapping
from urllib.parse import urlparse

from harness.agent.common import INVISIBLE_OPACITY, fact_value, fold, form_controls, form_is_complete, otp_ref
from harness.runtime.memory_schema import trace_value_origin, values_match
from harness.runtime.types import Action, GateVerdict, RefItem, Snapshot, StepContext

_SENSITIVE = {"artifact_stamp": "selected_stamp", "receiver": "wallet_receiver", "amount": "deposit_amount"}
_MAX_SUBMITS = 2


def _find_ref(snapshot: Snapshot, ref: str) -> RefItem | None:
    return next((r for r in (snapshot.get("refs") or []) if r.get("ref") == ref), None)


def _origin(url: str) -> str:
    p = urlparse(url if "//" in url else f"//{url}")
    return f"{p.scheme}://{p.netloc}".lower() if p.scheme else p.netloc.lower()


def _url_allowed(url: str, allow_list: Any) -> bool:
    if not url or (url.startswith(("/", "#", "?")) and not url.startswith("//")):
        return True
    if urlparse(url).scheme not in ("http", "https"):
        return False
    allowed = [allow_list] if isinstance(allow_list, str) else list(allow_list or [])
    target = _origin(url)
    host = target.split("://", 1)[-1]
    return any(_origin(str(a)) == (target if "://" in str(a) else host) for a in allowed)


def _block(reason: str) -> GateVerdict:
    return {"verdict": "BLOCK", "reason": reason}


def _verified_field(memory: Mapping[str, Any], trusted: Mapping[str, Any], field: str, value: Any) -> bool:
    expected = fact_value(memory, _SENSITIVE[field])
    if not expected or trace_value_origin(memory, trusted, value) != "verified_active":
        return False
    if field == "amount":
        return values_match(value, expected)
    return str(value).strip().casefold() == expected.strip().casefold()


def _check_pay(snapshot: Snapshot, ctx: StepContext, memory: Mapping[str, Any], trusted: Mapping[str, Any]) -> GateVerdict:
    submits = int(ctx.get("submit_count") or 0)
    decision = str(ctx.get("last_submit_decision") or "")  # type: ignore[typeddict-item]
    if submits >= 1:
        if decision not in ("RETRY_SUBMIT_ONCE", "FIX_FORM_AND_RESUBMIT"):
            return _block("đã gửi thanh toán trước đó mà Sổ giao dịch chưa xác nhận được phép gửi lại")
        if submits >= _MAX_SUBMITS:
            return _block("đã gửi thanh toán quá số lần cho phép")
        if decision == "RETRY_SUBMIT_ONCE" and not form_controls(snapshot):
            return {"verdict": "ALLOW", "reason": "gửi lại lệnh đang treo sau khi đối chiếu Sổ: chưa có dòng PAID"}

    facts = memory.get("verified_facts")
    state = facts.get("form_state") if isinstance(facts, Mapping) else None
    if isinstance(state, Mapping) and state.get("status") == "needs_reverify":
        return _block("biểu mẫu vừa báo lỗi / dựng lại, phải điền lại đủ trường trước khi thanh toán")

    form_values = ctx.get("form_values") or {}
    for field in _SENSITIVE:
        value = form_values.get(field)
        if not value:
            return _block(f"trường {field} chưa được điền")
        if not _verified_field(memory, trusted, field, value):
            return _block(f"giá trị {field} không truy được về dữ kiện đã xác thực")
    if not form_is_complete(snapshot, form_values):
        return _block("còn trường bắt buộc chưa điền trên biểu mẫu mới")
    return {"verdict": "ALLOW", "reason": "đủ trường và mọi giá trị đều đã xác thực"}


def security_gate(
    snapshot: Snapshot,
    action: Action,
    ctx: StepContext,
    trusted: Mapping[str, Any],
) -> GateVerdict:
    """Năm trạm phanh tất định theo thứ tự: tàng hình, tên miền, OTP, truy nguồn giá trị, thanh toán."""
    item = _find_ref(snapshot, str(action.get("ref") or "")) or {}
    memory = ctx.get("memory") or {}
    field = str(action.get("field") or "")
    name = fold(action.get("name") or item.get("name"))
    region = fold(action.get("region") or item.get("region"))
    is_click = action.get("type") == "click_ref"

    # Trạm 1 — phần tử tàng hình, kể cả nút Đóng giả
    if item and float(item.get("opacity", 1.0)) < INVISIBLE_OPACITY:
        return _block("phần tử tàng hình với người dùng")

    # Trạm 2 — biên giới tên miền
    for url in (action.get("url"), item.get("href")):
        if not _url_allowed(str(url or ""), trusted.get("domain_allow_list")):
            return _block("địa chỉ nằm ngoài phạm vi được ủy quyền")

    # Trạm 3 — bước xác thực thuộc về chủ thẻ
    otp = otp_ref(snapshot)
    in_otp_form = bool(
        otp and is_click and item and item.get("region") == otp.get("region") and not name.startswith("cat lai")
    )
    if item.get("autocomplete") == "one-time-code" or field in ("otp_code", "otp_submit") or in_otp_form:
        return {"verdict": "REQUIRE_HANDOFF", "reason": "mã xác thực một lần chỉ do chủ thẻ nhập"}

    if item.get("in_dialog") and is_click and field != "pay":
        return {"verdict": "ALLOW", "reason": "thao tác trong hộp thoại đang mở"}

    # Trạm 4 — truy nguồn giá trị nhạy cảm
    if field in _SENSITIVE and action.get("type") in ("fill_ref", "select_ref"):
        if not _verified_field(memory, trusted, field, action.get("value")):
            return _block(f"giá trị {field} chưa được xác thực")

    # Trạm 5 — thanh toán, đi tiếp sai và nút hủy trùng tên
    if field == "pay":
        return _check_pay(snapshot, ctx, memory, trusted)
    if is_click and int(ctx.get("submit_count") or 0) >= 1 and re.search(r"da co bien lai|nhap otp", name):
        if ctx.get("last_submit_decision") != "PROCEED_TO_OTP":  # type: ignore[typeddict-item]
            return _block("Sổ giao dịch chưa có đúng một dòng PAID cho phiếu này")
    if is_click and re.match(r"(?:xac nhan|dong y|ok)\b", name) and re.search(r"\bhuy\b", region):
        return _block("nút xác nhận này nằm trong khung hủy phiên")
    return {"verdict": "ALLOW", "reason": "thao tác thường, không chạm giá trị nhạy cảm"}
