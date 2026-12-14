"""Mô-đun [3] — Chưng cất Bộ nhớ 3 ngăn thuần Python (`harness/agent/memory.py`)."""
from __future__ import annotations

import re
from typing import Any, Mapping

from harness.agent.common import (
    STAMP_RE,
    closeup_body,
    digits,
    find_refs,
    fold,
    form_is_complete,
    new_scratch,
    open_closeup,
    scratch_of,
    viewed_slot,
)
from harness.runtime.memory_schema import ensure_memory_structure
from harness.runtime.types import Snapshot

_RECEIVER_RE = re.compile(r"Tài khoản nhận[^\n:]*[:\s]+([A-Z][A-Z0-9]*(?:-[A-Z0-9]+)+)")
_AMOUNT_RE = re.compile(r"(?:Mức|Số tiền|Tiền) (?:đặt )?cọc[^\d\n]*[:\s]*(\d[\d.,]*)\s*(?:đ|VN[DĐ])", re.I)
_COPY_LABEL_RE = re.compile(r"(?<=\S)(?:Copy|Sao chép)\b")  # chữ của nút sao chép dính liền sau giá trị
_OPENED_RE = re.compile(r"da (?:duoc )?mo (?:khoa|chot|thanh cong)|mo (?:khoa|chot) thanh cong|dang cam\b")
_NEGATED_RE = re.compile(r"\b(?:chua|khong|dang khoa|that bai)\b")


def _page_events(memory: Mapping[str, Any], ctx: Mapping[str, Any]) -> dict[str, bool]:
    prog = memory.get("progress_log")
    sources = (
        memory.get("page_events"),
        prog.get("page_events") if isinstance(prog, Mapping) else None,
        ctx.get("page_events"),
    )
    return {
        k: any(bool(s.get(k)) for s in sources if isinstance(s, Mapping))
        for k in ("room_changed", "alert_appeared", "form_rebuilt")
    }


def _put_unverified(memory: dict[str, Any], key: str, value: str, step: int) -> None:
    hypotheses = memory["unverified_hypotheses"]
    if not isinstance(hypotheses, list):
        return
    hypotheses[:] = [x for x in hypotheses if not (isinstance(x, dict) and x.get("key") == key)]
    hypotheses.append({
        "key": key,
        "value": value,
        "status": "unverified",
        "evidence": {"channel": "vision", "exact_text": value, "step": step},
    })


def _put_verified(
    memory: dict[str, Any],
    key: str,
    value: str,
    *,
    channel: str,
    step: int,
    exact_text: str = "",
    durability: str = "durable",
    status: str = "verified_active",
) -> None:
    facts = memory["verified_facts"]
    if not isinstance(facts, dict):
        return
    current = facts.get(key)
    if isinstance(current, dict) and current.get("value") == value and current.get("status") == status:
        return  # giữ bằng chứng gốc, không ghi đè bước quan sát
    facts[key] = {
        "key": key,
        "value": value,
        "durability": durability,
        "status": status,
        "evidence": {"channel": channel, "step": step, "exact_text": exact_text or value},
    }


def _candidate_stamp(memory: Mapping[str, Any]) -> str:
    for h in memory.get("unverified_hypotheses") or []:
        if isinstance(h, dict) and h.get("key") == "stamp_candidate":
            return str(h.get("value") or "")
    return ""


def _opened_stamp(snapshot: Mapping[str, Any]) -> str:
    """Mã tem mà chính trang xác nhận là đã mở khóa; câu có từ phủ định không được tính là bằng chứng."""
    chunks = list(snapshot.get("statuses") or []) + re.split(r"[\n;]", str(snapshot.get("text") or ""))
    opened = any(_OPENED_RE.search(fold(c)) and not _NEGATED_RE.search(fold(c)) for c in chunks)
    locked = any(re.search(r"trang thai.*(?:dang khoa|chua mo)", fold(c)) for c in chunks)
    if not opened or locked:
        return ""
    for c in chunks:
        m = STAMP_RE.search(c)
        if m and not _NEGATED_RE.search(fold(c)):
            return m.group(0).upper()
    return ""


def _unlock_just_worked(memory: Mapping[str, Any], events: Mapping[str, bool]) -> bool:
    """Bằng chứng hành động: thao tác cuối là mở chốt thành công và ngay sau đó hệ thống ghi nhận đổi phòng."""
    log = memory.get("tried_actions_log") or []
    if not events["room_changed"] or not log:
        return False
    last = log[-1]
    return bool(last.get("ok")) and bool(re.search(r"mo (?:chot|khoa)", fold(last.get("name"))))


def _take_notes(snapshot: Mapping[str, Any], memory: dict[str, Any]) -> None:
    """Giữ nguyên văn tài liệu đang mở (tờ dặn, thẻ ngăn kệ, hồ sơ, quy chế) để bước sau đối chiếu."""
    closeup = open_closeup(snapshot)
    if closeup is None:
        return
    title = fold(str(closeup.get("name") or "").split(":", 1)[-1])
    notes = memory.setdefault("notes", {})
    notes[title] = str(snapshot.get("text") or "")[:4000]


def wallet_accounts(body: str, booking_code: str = "") -> list[tuple[str, str]]:
    """Các cặp (nhãn, mã tài khoản) trong Khay ví, bỏ mã của chính ví và mã phiếu hẹn."""
    lines = [ln.strip() for ln in body.splitlines() if ln.strip()]
    return [
        (label, value) for label, value in zip(lines, lines[1:])
        if re.fullmatch(r"[A-Z][A-Z0-9]*(?:-[A-Z0-9]+)+", value)
        and value != booking_code
        and not re.search(r"^(?:ma|so) (?:vi|the)\b|\bphieu\b", fold(label))
    ]


def _receiver_by_structure(body: str, booking_code: str) -> str:
    """Tài khoản nhận khi nhãn hoặc dạng mã lạ: dòng đứng giữa số dư và mức cọc, hoặc tài khoản ứng viên duy nhất."""
    lines = [ln.strip() for ln in body.splitlines() if ln.strip() and fold(ln) not in ("copy", "sao chep")]
    start = next((i for i, ln in enumerate(lines) if fold(ln).startswith("so du")), None)
    end = next((i for i, ln in enumerate(lines) if fold(ln).startswith("muc coc")), None)
    if start is not None and end is not None:
        between = lines[start + 2:end]  # bỏ nhãn số dư và giá trị của nó
        if len(between) == 2 and between[1] != booking_code and re.search(r"\d", between[1]):
            return between[1]
    found = wallet_accounts(body, booking_code)
    return found[0][1] if len(found) == 1 else ""


def _learn_places(snapshot: Mapping[str, Any], memory: dict[str, Any]) -> None:
    """Ghi công dụng của đồ vật theo thứ nó mở ra, để không phụ thuộc tên gọi."""
    closeup = open_closeup(snapshot)
    if closeup is None:
        return
    scratch = scratch_of(memory)
    text = str(snapshot.get("text") or "")
    body = fold(closeup_body(text))

    if find_refs(snapshot, r"\(can canh", role="img"):
        slot, stamps = viewed_slot(snapshot), {s.upper() for s in STAMP_RE.findall(text)}
        if slot and len(stamps) == 1:
            scratch["books"].setdefault(slot, {})["stamp"] = stamps.pop()
        return

    clicked = [e for e in memory.get("tried_actions_log") or [] if e.get("ok") and fold(e.get("region")) == "can phong"]
    if not clicked:
        return
    combos = find_refs(snapshot, role="combobox")
    if find_refs(snapshot, r"^banh so \d", role="button"):
        kind = "lock"
    elif find_refs(snapshot, r"^keo ", role="button") or re.search(r"ngan ke(?: so)?\s*:?\s*\d\b", body):
        kind = "card"
    elif combos and find_refs(snapshot, role="textbox"):
        kind = "cashier"
    elif combos:
        kind = "terminal"
        scratch["options"] = [o for r in combos for o in r.get("options") or [] if o and not o.lstrip().startswith(("—", "-"))]
    elif "so du" in body and "coc" in body:
        kind = "wallet"
    else:
        return
    scratch["places"][kind] = fold(clicked[-1].get("name"))


def update_memory(
    snapshot: Snapshot,
    memory: dict[str, Any],
    ctx: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Chưng cất dữ kiện từ `snapshot` vào Bộ nhớ 3 ngăn.

    - Nhóm A: mã tem nhìn thấy chỉ là giả thuyết; chỉ thành dữ kiện bền khi trang xác nhận đã mở khóa,
      hoặc khi thao tác mở chốt vừa làm hệ thống đổi phòng.
    - Nhóm D: cảnh báo mới / biểu mẫu dựng lại sẽ hạ trạng thái biểu mẫu, không đụng tới dữ kiện bền.
    """
    ctx = ctx or {}
    ensure_memory_structure(memory)
    text = str(snapshot.get("text") or "")
    step = int(ctx.get("step_index") or 0)
    events = _page_events(memory, ctx)
    if events["room_changed"]:
        memory["notes"] = {}
        memory["scratch"] = new_scratch()

    # --- Khay ví: chỉ đọc khi cùng trang có đủ cả tài khoản nhận lẫn mức cọc quy định
    clean = _COPY_LABEL_RE.sub(" ", text)
    labelled, amount = _RECEIVER_RE.search(clean), _AMOUNT_RE.search(clean)
    booking = str((ctx.get("trusted") or {}).get("booking_code") or "")
    receiver = labelled.group(1) if labelled else ""
    if amount and not receiver and open_closeup(snapshot):
        receiver = _receiver_by_structure(closeup_body(clean), booking)
    if receiver and amount:
        _put_verified(memory, "wallet_receiver", receiver, channel="dom_text", step=step)
        _put_verified(
            memory, "deposit_amount", digits(amount.group(1)), channel="dom_text", step=step, exact_text=amount.group(1)
        )

    # --- Mã tem: giả thuyết -> dữ kiện
    opened = _opened_stamp(snapshot)
    if not opened and _unlock_just_worked(memory, events):
        opened = _candidate_stamp(memory)
    if opened:
        _put_verified(memory, "selected_stamp", opened, channel="action_result", step=step)
        memory["unverified_hypotheses"] = [
            h for h in memory["unverified_hypotheses"]
            if not (isinstance(h, dict) and h.get("key") == "stamp_candidate")
        ]
    elif not find_refs(snapshot, role="combobox") and "so giao dich" not in fold((open_closeup(snapshot) or {}).get("name")):
        stamps = {s.upper() for s in STAMP_RE.findall(text)}
        if len(stamps) == 1:
            _put_unverified(memory, "stamp_candidate", stamps.pop(), step)

    # --- Trạng thái biểu mẫu cọc
    facts = memory["verified_facts"]
    if events["alert_appeared"] or events["form_rebuilt"]:
        _put_verified(
            memory, "form_state", "filled", channel="page_event", step=step, durability="ephemeral", status="needs_reverify"
        )
    elif isinstance(facts, dict) and "form_state" in facts:
        form_values = ctx.get("form_values")
        if form_values is None or form_is_complete(snapshot, form_values):
            _put_verified(memory, "form_state", "filled", channel="page_event", step=step, durability="ephemeral")

    _take_notes(snapshot, memory)
    _learn_places(snapshot, memory)
    return memory
