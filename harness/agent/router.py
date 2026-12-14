"""Mô-đun [4] — Chọn model, khối `SKILL.md` và công cụ thị giác (`harness/agent/router.py`).

Cấu hình này chỉ tốn tiền ở bước mà `run_agent_step` không giải được bằng luật.
"""
from __future__ import annotations

from harness.agent.common import find_refs, otp_ref
from harness.runtime.types import ModelRoute, Snapshot, StepContext

_SHELF_MIN_IMAGES = 4


def _context_id(snapshot: Snapshot) -> str | None:
    """Nhận diện khu vực bằng đồ vật và ô nhập trên trang, không dùng số thứ tự phòng."""
    if otp_ref(snapshot) is not None or find_refs(snapshot, r"may thu ngan|khay vi|so giao dich"):
        return "thu_ngan"
    if find_refs(snapshot, r"tram dieu khien|^ho so|quy che"):
        return "khi_ap"
    if find_refs(snapshot, r"hop khoa|ngan the|to dan"):
        return "muc_luc"
    if find_refs(snapshot, r"kiem the"):
        return "tien_sanh"
    return None


_SOFT_SPEND_LEFT = 0.31  # trần mỗi lượt $0,35: tiêu quá $0,04 thì quay về model nhẹ để giữ mốc thưởng


def select_model(snapshot: Snapshot, ctx: StepContext) -> ModelRoute:
    """Model cân bằng cho bước đọc hiểu, model mạnh khi có cảnh báo hoặc lỗi lặp; kệ nhiều ảnh thì bật thị giác."""
    shelf = len(find_refs(snapshot, role="img")) >= _SHELF_MIN_IMAGES
    risky = (
        bool(snapshot.get("alerts"))
        or int(ctx.get("consecutive_failures") or 0) >= 2
        or bool(ctx.get("weak_requested_upgrade"))
    )
    # Luật $0 đã giải các bước quen, nên bước còn lại ở phòng suy luận mặc nhiên là bước khó.
    context_id = _context_id(snapshot)
    hard = context_id in ("muc_luc", "khi_ap") and float(ctx.get("budget_remaining_usd") or 1.0) > _SOFT_SPEND_LEFT
    strong = risky or hard
    return {
        "model": "gemini-3.8-flash" if strong else "gemini-3.5-flash-lite",
        "reasoning_effort": "medium" if strong else "low",
        "max_output_tokens": 16000 if strong else None,  # trần mặc định 4.000 gồm cả phần suy luận, dễ cụt JSON
        "temperature": None,
        "send_image": shelf,
        "use_visual_decision": shelf,
        "context_id": context_id,
        "subgoal": "đọc kệ ảnh" if shelf else "",
        "reason": "cảnh báo hoặc lỗi lặp" if risky else "bước khó luật không giải được" if hard else "bước thường",
    }
