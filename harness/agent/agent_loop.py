"""Mô-đun [6] — Một bước suy luận: luật $0 trước, model có đo lường sau (`harness/agent/agent_loop.py`)."""
from __future__ import annotations

from typing import Any, Callable, Mapping

from harness.agent.planner import plan_by_rules
from harness.agent.solver import answer, safe_chat
from harness.runtime.types import Snapshot, StepContext

_VALID_TYPES = {
    "click_ref", "fill_ref", "select_ref", "check_ref", "navigate",
    "visual_triage_shelf", "set_lock_wheels", "request_handoff", "wait", "done",
}
_STRONGER_MODEL = "gemini-3.8-flash"


def run_agent_step(
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: StepContext,
    llm_tools: Mapping[str, Callable[..., Any]],
) -> dict[str, Any] | None:
    """Trả hành động từ luật khi trang rõ ràng; chỉ gọi model khi luật không chắc.

    Luật có thể xin hỏi một câu hẹp (`ask`): câu trả lời được ghi vào sổ nháp rồi luật lập kế hoạch lại.
    Model trả JSON hỏng hoặc `type` lạ thì thử lại đúng 1 lần bằng model mạnh hơn.
    """
    planned = plan_by_rules(snapshot, ctx)
    if planned is not None and planned["type"] == "ask":
        answer(planned, ctx["memory"], llm_tools)  # type: ignore[arg-type]
        planned = plan_by_rules(snapshot, ctx)
        if planned is None or planned["type"] == "ask":
            return {"type": "wait", "reason": "chưa đủ chắc, quan sát lại rồi hỏi tiếp"}
    if planned is not None:
        return planned

    system_prompt = llm_tools["compose_system_prompt"](route.get("context_id"))
    user_text = str(ctx.get("compressed_prompt") or "")
    for model in (str(route.get("model") or ""), _STRONGER_MODEL):
        resp = safe_chat(
            llm_tools,
            system_prompt=system_prompt,
            user_text=user_text,
            model=model,
            reasoning_effort=str(route.get("reasoning_effort") or "default"),
            max_output_tokens=route.get("max_output_tokens"),
            temperature=route.get("temperature"),
            send_image=bool(route.get("send_image")),
        )
        parsed = resp.get("parsed") if isinstance(resp, Mapping) else None
        if isinstance(parsed, Mapping) and parsed.get("type") in _VALID_TYPES:
            return dict(parsed)
    return {"type": "wait", "reason": "model không trả hành động hợp lệ, quan sát lại"}
