"""Mô-đun [6] — Lập kế hoạch bằng luật, hỏi model khi còn thiếu bằng chứng."""
from __future__ import annotations

import re
from typing import Any, Callable, Mapping

from harness.agent.common import find_refs, fold, only, open_closeup, scratch_of, shelf_slots
from harness.agent.planner import plan_by_rules
from harness.agent.solver import answer, safe_chat
from harness.runtime.types import Snapshot, StepContext

_ROLES = {"click_ref": "button", "fill_ref": "textbox", "select_ref": "combobox", "check_ref": "checkbox"}
_MAX_RECOVERIES = 5
_MAX_QUESTIONS = 10


def _checked_action(raw: Any, snapshot: Snapshot, ctx: StepContext) -> dict[str, Any] | None:
    """Chỉ khôi phục thao tác trên trang hiện tại. Dữ kiện ví, OTP và mã khóa do luật xử lý."""
    if not isinstance(raw, Mapping):
        return None
    kind = str(raw.get("type") or "")
    if kind not in _ROLES:
        return None
    item = only(r for r in find_refs(snapshot, role=_ROLES[kind]) if r["ref"] == raw.get("ref"))
    if not item or any(raw.get(k) and raw[k] != item.get(k) for k in ("name", "region", "role")):
        return None
    name, region = fold(item.get("name")), fold(item.get("region"))
    if item.get("autocomplete") == "one-time-code" or re.search(r"\bhuy\b|tra ve kho", region):
        return None
    if open_closeup(snapshot) and (region == "can phong" or item in shelf_slots(snapshot).values()):
        return None
    if item in shelf_slots(snapshot).values() or name.startswith(("banh so", "mo chot")):
        return None
    if region == "bieu mau dat coc" or ctx.get("submit_count"):
        return None
    # Không cho model dùng tên/region tự khai để điều hướng một ref sang nút khác.
    action = {k: item.get(k, "") for k in ("ref", "name", "role", "region")}
    action.update(type=kind, reason="khôi phục trên phần tử hiện có")
    if kind == "select_ref":
        value = raw.get("value")
        if not value or value not in (item.get("options") or []) or str(value).startswith(("—", "-")):
            return None
        action["value"] = value
    elif kind == "fill_ref":
        trusted = ctx.get("trusted") or {}
        if not any(
            r.get("input_type") == "password" for r in find_refs(snapshot, role="textbox")
        ):
            return None
        permitted = {"password": "{{VAULT_PASSWORD}}"} if item.get("input_type") == "password" else {
            "member_id": trusted.get("member_id"), "booking": trusted.get("booking_code")
        }
        field = next((k for k, v in permitted.items() if v and v == raw.get("value")), "")
        if not field:
            return None
        action.update(field=field, value=permitted[field])
    return action


def run_agent_step(
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: StepContext,
    llm_tools: Mapping[str, Callable[..., Any]],
) -> dict[str, Any] | None:
    """Mỗi bước hỏi một câu hẹp hoặc tối đa hai lượt khôi phục có kiểm tra."""
    memory = ctx.setdefault("memory", {})
    scratch = scratch_of(memory)
    if scratch.get("idle", 0) >= 3:
        return {"type": "done", "reason": "thao tác lặp lại nhưng trạng thái hiển thị không đổi"}
    planned = plan_by_rules(snapshot, ctx)
    if planned is not None and planned["type"] != "ask":
        return planned

    remaining = ctx.get("budget_remaining_usd")
    if remaining is not None and float(remaining) < 0.02:
        return {"type": "done", "reason": "không đủ ngân sách để hỏi thêm an toàn"}
    if scratch.get("idle", 0) >= 2:
        return {"type": "done", "reason": "trang không đổi sau hai lần quan sát lại"}
    if planned:
        asks = scratch.setdefault("asks", {})
        if sum(asks.values()) >= _MAX_QUESTIONS:
            return {"type": "done", "reason": "hết số câu hỏi dành cho phòng này"}
        key = planned["key"]
        asks[key] = asks.get(key, 0) + 1
        answer(planned, memory, llm_tools)
        planned = plan_by_rules(snapshot, ctx)
        if planned and planned["type"] != "ask":
            return planned
        return {"type": "wait", "reason": "chưa đủ dữ kiện sau khi đối chiếu, quan sát lại"}

    if scratch.get("recoveries", 0) >= _MAX_RECOVERIES:
        return {"type": "done", "reason": "không tìm được bước mới sau các lần khôi phục"}
    scratch["recoveries"] = scratch.get("recoveries", 0) + 1
    system_prompt = llm_tools["compose_system_prompt"](route.get("context_id"))
    text = str(ctx.get("compressed_prompt") or "")
    tried = scratch.setdefault("recovery_actions", [])
    for model in (str(route.get("model") or ""), "gemini-3.8-flash"):
        resp = safe_chat(
            llm_tools, system_prompt=system_prompt, user_text=text, model=model,
            reasoning_effort=route.get("reasoning_effort") or "low", max_output_tokens=route.get("max_output_tokens") or 1400,
            temperature=0.0, send_image=False,
        )
        action = _checked_action(resp.get("parsed") if isinstance(resp, Mapping) else None, snapshot, ctx)
        if action:
            target = [action.get(k) for k in ("name", "region", "value")]
            if target not in tried:
                tried.append(target)
                return action
        text += ("\nHành động không hợp lệ hoặc đã thử. Dùng ref hiện tại, đúng vai trò, "
                 "vùng và lựa chọn. Chỉ trả một hành động JSON khác trên trang.")
    return {"type": "done", "reason": "model không đưa ra hành động mới hợp lệ sau lần sửa"}
