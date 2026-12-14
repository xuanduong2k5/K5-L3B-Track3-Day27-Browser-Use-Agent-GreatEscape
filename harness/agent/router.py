"""Mô-đun [4] — Chọn model, khối `SKILL.md` và công cụ thị giác (`harness/agent/router.py`).

Cấu hình này chỉ tốn tiền ở bước mà `run_agent_step` không giải được bằng luật.
"""
from __future__ import annotations

from harness.agent.common import find_refs, otp_ref
from harness.runtime.types import ModelRoute, Snapshot, StepContext

_SHELF_MIN_IMAGES = 4


def _context_id(snapshot: Snapshot, ctx: StepContext) -> str | None:
    """Nhận diện khu vực bằng đồ vật và ô nhập trên trang, không dùng số thứ tự phòng."""
    scratch = (ctx.get("memory") or {}).get("scratch") or {}
    places = set(scratch.get("places") or {})
    if otp_ref(snapshot) is not None or places & {"wallet", "cashier"}:
        return "thu_ngan"
    if find_refs(snapshot, role="combobox"):
        return "thu_ngan" if find_refs(snapshot, role="textbox") else "khi_ap"
    if places & {"lock", "card"} or len(find_refs(snapshot, role="img")) >= _SHELF_MIN_IMAGES:
        return "muc_luc"
    if "terminal" in places or {"rules", "dossier"} & set(scratch.get("papers") or {}):
        return "khi_ap"
    if find_refs(snapshot, r"hop khoa|ngan the|to dan|^banh so"):
        return "muc_luc"
    if find_refs(snapshot, r"may thu ngan|khay vi|so giao dich"):
        return "thu_ngan"
    if find_refs(snapshot, r"tram dieu khien|^ho so|quy che"):
        return "khi_ap"
    if find_refs(snapshot, r"kiem the"):
        return "tien_sanh"
    return None


def select_model(snapshot: Snapshot, ctx: StepContext) -> ModelRoute:
    """Model cân bằng cho bước đọc hiểu, model mạnh khi có cảnh báo hoặc lỗi lặp; kệ nhiều ảnh thì bật thị giác."""
    shelf = len(find_refs(snapshot, role="img")) >= _SHELF_MIN_IMAGES
    risky = (
        bool(snapshot.get("alerts"))
        or int(ctx.get("consecutive_failures") or 0) >= 2
        or bool(ctx.get("weak_requested_upgrade"))
    )
    context_id = _context_id(snapshot, ctx)
    strong = risky and float(ctx.get("budget_remaining_usd", 0.35) or 0) >= 0.05
    return {
        "model": "gemini-3.8-flash" if strong else "gemini-3.5-flash-lite",
        "reasoning_effort": "low",
        "max_output_tokens": 1800 if strong else 1200,
        "temperature": 0.0,
        "send_image": False,
        "use_visual_decision": shelf,
        "context_id": context_id,
        "subgoal": "đọc kệ ảnh" if shelf else "",
        "reason": "cảnh báo hoặc lỗi lặp" if strong else "bước thường",
    }
