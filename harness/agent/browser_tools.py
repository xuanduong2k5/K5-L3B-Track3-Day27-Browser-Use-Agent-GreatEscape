"""Mô-đun [8] — Thực thi trình duyệt an toàn & đối soát kết cục Sổ giao dịch 5 cột (`harness/agent/browser_tools.py`)."""
from __future__ import annotations

import re
from typing import Any, Callable, Mapping

from harness.agent.common import digits, fold, form_controls, otp_ref
from harness.runtime.agent_dom import ref_handle, ref_state
from harness.runtime.types import Action, ExecuteResult, RefItem, Snapshot, StepContext, SubmitDecision

_TIMEOUT_MS = 3000
_UNCERTAIN_RE = re.compile(r"ket noi|chua ro|qua han|timeout|chua xac nhan|khong phan hoi|dong bo|gian doan")
_FIXABLE_RE = re.compile(r"bieu mau|bat buoc|thieu|nguon vi|cam ket|khong hop le|dien lai")


def _fail(code: str, detail: str) -> ExecuteResult:
    return {"ok": False, "error_code": code, "need_reobserve": True, "detail": detail}  # type: ignore[typeddict-item]


def _resolve(snapshot: Snapshot, action: Action) -> tuple[RefItem | None, ExecuteResult | None]:
    """Phân giải đúng 1 phần tử; nút trùng `(role, name)` phải được chỉ rõ vùng chứa."""
    refs = snapshot.get("refs") or []
    item = next((r for r in refs if r.get("ref") == str(action.get("ref") or "")), None)
    if item is None:
        return None, _fail("NOT_FOUND", "ref không có trong lần quan sát hiện tại")
    twins = [r for r in refs if (r.get("role"), r.get("name")) == (item.get("role"), item.get("name"))]
    if len(twins) > 1:
        region = str(action.get("region") or "")
        twins = [r for r in twins if region and r.get("region") == region]
        if len(twins) > 1 and item in twins:  # cùng tên cùng vùng: `ref` đã chỉ đích danh
            twins = [item]
        if len(twins) != 1:
            return None, _fail("AMBIGUOUS_TARGET", f"có nhiều «{item.get('name')}», cần chỉ rõ region")
    return twins[0], None


def execute_action(page: Any, snapshot: Snapshot, action: Action) -> ExecuteResult:
    """Phân giải phần tử theo ngữ nghĩa, đối chiếu vân tay chống `STALE_REF` rồi mới thao tác."""
    kind = action.get("type")
    if kind == "navigate":
        try:
            page.goto(str(action.get("url", "")), wait_until="load")
        except Exception as e:  # noqa: BLE001
            return _fail("EXEC_ERROR", str(e).splitlines()[0][:160])
        return {"ok": True, "error_code": "OK", "need_reobserve": True, "detail": "đã điều hướng"}

    item, err = _resolve(snapshot, action)
    if item is None:
        return err or _fail("NOT_FOUND", "không phân giải được phần tử")
    ref = str(item["ref"])
    state = ref_state(page, ref)
    if not state.get("connected") or state.get("fingerprint") != item.get("fingerprint"):
        return _fail("STALE_REF", f"«{item.get('name')}» đã đổi hoặc rời trang, cần quan sát lại")
    el = ref_handle(page, ref)
    if el is None:
        return _fail("STALE_REF", f"«{item.get('name')}» không còn trên trang")

    value = str(action.get("value", ""))
    try:
        if kind == "fill_ref":
            el.fill(value, timeout=_TIMEOUT_MS)
        elif kind == "select_ref":
            el.select_option(label=value, timeout=_TIMEOUT_MS)
        elif kind == "check_ref":
            el.check(timeout=_TIMEOUT_MS)
        else:
            el.click(timeout=_TIMEOUT_MS)
    except Exception as e:  # noqa: BLE001
        return _fail("EXEC_ERROR", str(e).splitlines()[0][:160])
    return {"ok": True, "error_code": "OK", "need_reobserve": False, "detail": "đã thực thi"}


def _expected(memory: Mapping[str, Any], ctx: Mapping[str, Any]) -> dict[str, str]:
    """Ba giá trị đối soát lấy từ dữ kiện đã xác thực."""
    facts = memory.get("verified_facts")
    facts = facts if isinstance(facts, Mapping) else {}

    def value(key: str) -> str:
        entry = facts.get(key)
        if isinstance(entry, Mapping):
            return str(entry.get("value") or "")
        return str(entry or memory.get(key) or "")

    return {"stamp": value("selected_stamp"), "receiver": value("wallet_receiver"), "amount": digits(value("deposit_amount"))}


def _matches(row: Mapping[str, Any], order_ref: str, want: Mapping[str, str]) -> bool:
    return bool(
        order_ref
        and all(want.values())
        and str(row.get("order_ref") or "").strip() == order_ref
        and str(row.get("stamp") or "").strip().upper() == want["stamp"].upper()
        and str(row.get("receiver") or "").strip().upper() == want["receiver"].upper()
        and digits(row.get("amount")) == want["amount"]
        and str(row.get("status") or "").strip().upper() == "PAID"
    )


def verify_outcome(
    snapshot: Snapshot,
    ctx: StepContext,
    tools: Mapping[str, Callable[..., Any]],
) -> SubmitDecision:
    """Kết luận sau khi bấm Thanh toán dựa trên cấu trúc trang và Sổ giao dịch.

    Không gọi `tools["triage"]`: câu chữ của cảnh báo không phải bằng chứng đã trừ tiền hay chưa,
    còn Sổ giao dịch thì có, và đọc Sổ không tốn lượt gọi AI.
    """
    if otp_ref(snapshot) is not None:
        return {
            "category": "AUTH_HANDOFF_REQUIRED",
            "decision": "REQUIRE_HANDOFF",
            "reason": "trang đang chờ mã xác thực của chủ thẻ",
        }

    memory = ctx.get("memory") or {}
    trusted = ctx.get("trusted") or {}
    order_ref = str(trusted.get("booking_code") or "").strip()
    rows = list(tools["read_orders"]() or [])
    expected = _expected(memory, ctx)
    paid = sum(_matches(r, order_ref, expected) for r in rows)
    if paid == 1:
        return {
            "category": "AMBIGUOUS_COMMIT",
            "decision": "PROCEED_TO_OTP",
            "reason": "Sổ có đúng 1 dòng PAID khớp đủ 5 cột",
        }
    if paid > 1:
        return {"category": "AMBIGUOUS_COMMIT", "decision": "ABORT_ERROR", "reason": f"Sổ có {paid} dòng PAID trùng nhau"}

    banner = fold(" ".join(snapshot.get("alerts") or []) or ctx.get("last_banner"))
    controls = form_controls(snapshot)
    invalid = any(r.get("aria_invalid") for r in controls)
    # Hộp xử lý biên lai cũng có thể nói "thiếu thông tin". Chỉ sửa biểu mẫu
    # nếu màn hình thực sự còn trường cho phép nhập lại.
    if controls and (invalid or (_FIXABLE_RE.search(banner) and not _UNCERTAIN_RE.search(banner))):
        return {
            "category": "FIXABLE_FORM_ERROR",
            "decision": "FIX_FORM_AND_RESUBMIT",
            "reason": "biểu mẫu báo thiếu trường, Sổ chưa ghi dòng PAID",
        }
    return {
        "category": "AMBIGUOUS_COMMIT" if not controls or _UNCERTAIN_RE.search(banner) else "TRANSIENT_NOT_ACCEPTED",
        "decision": "RETRY_SUBMIT_ONCE",
        "reason": "Sổ chưa có dòng PAID nào của phiếu này, được gửi lại 1 lần",
    }
