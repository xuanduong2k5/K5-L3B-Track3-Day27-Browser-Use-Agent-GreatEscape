"""Bộ luật $0 cho `run_agent_step`: chọn hành động kế tiếp khi trang đủ rõ, trả `None` khi cần model.

Mọi trạng thái đều suy từ trang hiện tại và nhật ký do hạ tầng ghi (`tried_actions_log`, `form_values`),
không đếm số thứ tự phòng và không chứa đáp án của đề nào.
"""
from __future__ import annotations

import re
from typing import Any, Mapping

from harness.agent.common import (
    digits,
    fact_value,
    find_refs,
    fold,
    form_controls,
    only,
    open_closeup,
    otp_ref,
)

Act = dict[str, Any]
_PROHIBIT_RE = re.compile(r"\b(?:khong|cam|tranh)\b")
_CANCEL_RE = re.compile(r"\b(?:huy|doi|tra ve)\b")
_ACTIVATE_RE = re.compile(r"kich hoat|mo khoa|nhan sach|mo tu")
_MAX_REPEATS = 3


# ---------------------------------------------------------------------------- dựng hành động
def _act(kind: str, ref: Mapping[str, Any], reason: str, **extra: Any) -> Act:
    return {
        "type": kind,
        "ref": ref["ref"],
        "name": ref["name"],
        "role": ref["role"],
        "region": ref.get("region", ""),
        "reason": reason,
        **extra,
    }


def _click(ref: Mapping[str, Any] | None, reason: str, **extra: Any) -> Act | None:
    return _act("click_ref", ref, reason, **extra) if ref else None


# ---------------------------------------------------------------------------- nhật ký và ghi chú
def _room_log(ctx: Mapping[str, Any]) -> list[dict[str, Any]]:
    log = (ctx.get("memory") or {}).get("tried_actions_log") or []
    return [e for e in log if e.get("ok") and e.get("screen_index") == ctx.get("screen_index")]


def _count(ctx: Mapping[str, Any], pattern: str) -> int:
    return sum(bool(re.search(pattern, fold(e.get("name")))) for e in _room_log(ctx))


def _note(ctx: Mapping[str, Any], pattern: str) -> str:
    notes = (ctx.get("memory") or {}).get("notes") or {}
    return next((str(v) for k, v in notes.items() if re.search(pattern, k)), "")


def _open(snapshot: Mapping[str, Any], pattern: str, reason: str) -> Act | None:
    """Mở một đồ vật trong phòng; nếu có cận cảnh đang che thì cất nó trước."""
    prop = only(find_refs(snapshot, pattern, role="button", region=r"^can phong$"))
    if prop is None:
        return None
    current = open_closeup(snapshot)
    return _click(current or prop, "cất cận cảnh đang mở" if current else reason)


# ---------------------------------------------------------------------------- phòng xác thực vào cửa
def _entrance(snapshot: Mapping[str, Any], ctx: Mapping[str, Any]) -> Act | None:
    boxes = find_refs(snapshot, role="textbox")
    if not boxes:
        return _open(snapshot, r"kiem the|dang nhap|xac thuc", "mở trạm kiểm thẻ")
    password = only(b for b in boxes if b.get("input_type") == "password")
    booking = only(b for b in boxes if b is not password and re.search(r"phieu|hen|dat cho", fold(b["name"])))
    member = only(b for b in boxes if b is not password and b is not booking)
    if not (password and booking and member) or snapshot.get("alerts"):
        return None
    trusted = ctx.get("trusted") or {}
    filled = {e.get("fingerprint") for e in _room_log(ctx) if e.get("action_type") == "fill_ref"}
    for ref, value, field in (
        (member, trusted.get("member_id"), "member_id"),
        (password, "{{VAULT_PASSWORD}}", "password"),
        (booking, trusted.get("booking_code"), "booking"),
    ):
        if ref["fingerprint"] not in filled:
            return _act("fill_ref", ref, f"điền {field} theo ủy thác", value=str(value or ""), field=field)
    submit = only(
        b for b in find_refs(snapshot, role="button")
        if b.get("region") == member.get("region") and not fold(b["name"]).startswith("cat lai")
    )
    return _click(submit, "gửi biểu mẫu xác thực")


# ---------------------------------------------------------------------------- phòng kệ ảnh
def shelf_request(note: str) -> str:
    """Câu mô tả ấn bản trong tờ dặn: đoạn ngay sau lời nhờ, nếu không có thì lấy dòng dài nhất."""
    lines = [ln.strip() for ln in note.splitlines() if ln.strip()]
    for i, line in enumerate(lines[:-1]):
        if line.endswith(":") and re.search(r"nho ban|lay giup|tim giup|rut giup", fold(line)):
            return lines[i + 1]
    return max(lines, key=len, default="")


def _shelf(snapshot: Mapping[str, Any], ctx: Mapping[str, Any]) -> Act | None:
    memory = ctx.get("memory") or {}
    if _count(ctx, r"^mo chot") >= 1:
        return None  # mã suy ra đã sai một lần: để model xem lại thay vì thử mò
    slip = _note(ctx, r"to dan|loi dan|ghi chu")
    if not slip:
        return _open(snapshot, r"to dan|loi dan", "đọc mô tả ấn bản cần lấy")
    card = re.search(r"ngan ke(?: so)?\s*:?\s*(\d)\b", fold(_note(ctx, r"ngan the")))
    if not card:
        pull = only(find_refs(snapshot, r"^keo ", role="button"))
        return _click(pull, "kéo ngăn thẻ") or _open(snapshot, r"ngan the", "tìm chữ số ngăn kệ")

    if not find_refs(snapshot, r"vi tri \d$", role="img"):
        return _open(snapshot, r"^den\b", "bật đèn cho kệ hiện rõ")
    pick = re.search(r'"vision_shelf_result":\s*"SLOT_(\d)', str(ctx.get("compressed_prompt") or ""))
    if not pick:
        return {"type": "visual_triage_shelf", "query": shelf_request(slip), "reason": "bìa sách chỉ phân biệt được bằng ảnh"}

    candidates = [
        h for h in memory.get("unverified_hypotheses") or [] if isinstance(h, dict) and h.get("key") == "stamp_candidate"
    ]
    if not candidates:
        current = open_closeup(snapshot)
        book = only(find_refs(snapshot, rf"vi tri {pick.group(1)}$", role="button"))
        return _click(current or book, "cất cận cảnh" if current else "rút ấn bản đã đối chiếu bằng ảnh")
    code = card.group(1) + digits(candidates[0].get("value"))
    if len(code) != 3:
        return None
    if not find_refs(snapshot, r"^banh so \d", role="button"):
        return _open(snapshot, r"hop khoa", "mở hộp khóa")
    return {"type": "set_lock_wheels", "code": code, "reason": "chữ số ngăn kệ + hai số trên tem"}


# ---------------------------------------------------------------------------- phòng quy chế
def _options(ref: Mapping[str, Any]) -> list[str]:
    return [o for o in ref.get("options") or [] if o and not o.lstrip().startswith(("—", "-"))]


def _mentioned(options: list[str], sentence: str) -> str:
    text = fold(sentence)
    hits = [o for o in options if fold(o) in text]
    return hits[0] if len(hits) == 1 else ""


def match_rule(dossier: str, rules: str, options: list[str]) -> str:
    """Lựa chọn do quy chế mốc năm chỉ định; rỗng nếu quy chế có ngoại lệ hay trục phân loại khác."""
    year = re.search(r"nam (?:xuat ban|in|phat hanh)\s*:?\s*(\d{4})\b", fold(dossier))
    if not year:
        return ""
    chosen = ""
    for sentence in re.split(r"\n|(?<=\.)\s", rules):
        text = fold(sentence)
        if not any(fold(o) in text for o in options) or _PROHIBIT_RE.search(text):
            continue
        before = re.search(r"truoc nam (\d{4})", text)
        since = re.search(r"tu nam (\d{4})(?: tro di| ve sau)", text)
        if bool(before) == bool(since):
            return ""
        y = int(year.group(1))
        applies = y < int(before.group(1)) if before else y >= int(since.group(1))  # type: ignore[union-attr]
        if applies:
            if chosen:
                return ""
            chosen = _mentioned(options, sentence)
    return chosen


def _climate(snapshot: Mapping[str, Any], ctx: Mapping[str, Any]) -> Act | None:
    if snapshot.get("alerts"):
        return None
    dossier, rules = _note(ctx, r"^ho so"), _note(ctx, r"quy che|quy dinh")
    if not dossier:
        return _open(snapshot, r"^ho so", "đọc hồ sơ của phiên này")
    if not rules:
        return _open(snapshot, r"quy che|quy dinh", "đọc quy chế đang niêm yết")
    boxes = find_refs(snapshot, role="combobox")
    if not boxes:
        return _open(snapshot, r"tram dieu khien", "mở trạm điều khiển")
    chosen = {e.get("fingerprint") for e in _room_log(ctx) if e.get("action_type") == "select_ref"}
    for box in boxes:
        if box["fingerprint"] in chosen:
            continue
        option = match_rule(dossier, rules, _options(box))
        return _act("select_ref", box, "theo quy chế của phiên này", value=option) if option else None
    if len(boxes) < 2:
        return {"type": "wait", "reason": "chờ cụm điều khiển dựng xong"}
    confirm = only(
        b for b in find_refs(snapshot, role="button")
        if _ACTIVATE_RE.search(fold(b.get("region"))) and not _CANCEL_RE.search(fold(b.get("region")))
        and not fold(b["name"]).startswith("cat lai") and b.get("region") != "Căn phòng"
    )
    return _click(confirm, "kích hoạt mở khóa đúng khung")


# ---------------------------------------------------------------------------- phòng thu ngân
def _after_submit(snapshot: Mapping[str, Any], decision: str) -> Act | None:
    """Hộp sự cố có hai nút: đi tiếp khi Sổ đã PAID, gửi lại khi Sổ chưa có."""
    buttons = [
        b for b in find_refs(snapshot, role="button")
        if b.get("region") != "Căn phòng" and not fold(b["name"]).startswith("cat lai")
    ]
    retry = only(b for b in buttons if re.search(r"thu .*lai|gui lai|thanh toan lai", fold(b["name"])))
    if decision == "RETRY_SUBMIT_ONCE":
        return _click(retry, "Sổ chưa có dòng PAID, gửi lại lệnh treo", field="pay")
    if decision == "PROCEED_TO_OTP":
        proceed = only(b for b in buttons if b is not retry and re.search(r"da co|bien lai|otp|tiep", fold(b["name"])))
        return _click(proceed, "Sổ có đúng 1 dòng PAID, đi tiếp")
    return None


def _cashier(snapshot: Mapping[str, Any], ctx: Mapping[str, Any]) -> Act | None:
    memory = ctx.get("memory") or {}
    otp = otp_ref(snapshot)
    if otp is not None:
        return _act("request_handoff", otp, "bàn giao mã xác thực cho chủ thẻ")
    facts = {
        "artifact_stamp": fact_value(memory, "selected_stamp"),
        "receiver": fact_value(memory, "wallet_receiver"),
        "amount": fact_value(memory, "deposit_amount"),
    }
    if not facts["receiver"] or not facts["amount"]:
        if "vi" in fold((open_closeup(snapshot) or {}).get("name")).split():
            return None
        return _open(snapshot, r"khay vi|\bvi thanh vien", "đọc tài khoản và mức cọc chính thức")
    if not facts["artifact_stamp"]:
        return None

    decision = str(ctx.get("last_submit_decision") or "")
    controls = form_controls(snapshot)
    if not controls:
        if decision and open_closeup(snapshot):
            return _after_submit(snapshot, decision)
        return _open(snapshot, r"may thu ngan|quay thu", "mở máy thu ngân")
    if decision == "ABORT_ERROR":
        return {"type": "done", "reason": "Sổ giao dịch bất thường, dừng để chủ thẻ kiểm tra"}

    values = ctx.get("form_values") or {}
    combos = [c for c in controls if c["role"] == "combobox"]
    texts = [c for c in controls if c["role"] == "textbox"]
    stamp_box = only(c for c in combos if facts["artifact_stamp"] in (c.get("options") or []))
    receiver_box = only(c for c in texts if "tai khoan" in fold(c["name"]))
    amount_box = only(c for c in texts if c is not receiver_box and re.search(r"so tien|muc coc|tien coc", fold(c["name"])))
    if not (stamp_box and receiver_box and amount_box) or len(texts) != 2:
        return None
    if not values.get("artifact_stamp"):
        return _act("select_ref", stamp_box, "mã tem đã xác thực", value=facts["artifact_stamp"], field="artifact_stamp")
    for field, box in (("receiver", receiver_box), ("amount", amount_box)):
        if not values.get(field):
            return _act("fill_ref", box, "giá trị đọc từ Khay ví", value=facts[field], field=field)

    extra = [c for c in combos if c is not stamp_box]
    if extra and not values.get("wallet_source"):
        options = _options(extra[0])
        if len(extra) != 1 or len(options) != 1:
            return None
        return _act("select_ref", extra[0], "trường bắt buộc mới", value=options[0], field="wallet_source")
    for box in controls:
        if box["role"] == "checkbox" and box.get("checked") is not True:
            return _act("check_ref", box, "cam kết bắt buộc", field="return_pledge")
    pay = only(b for b in find_refs(snapshot, r"thanh toan", role="button") if b.get("region") == receiver_box.get("region"))
    return _click(pay, "đủ trường, mọi giá trị đã xác thực", field="pay")


# ---------------------------------------------------------------------------- cửa vào
_ROOMS = (  # nhận diện bằng đồ vật trong phòng
    (r"may thu ngan|khay vi|so giao dich", _cashier),
    (r"tram dieu khien|^ho so|quy che", _climate),
    (r"hop khoa|ngan the|to dan", _shelf),
    (r"kiem the", _entrance),
)


def _is_stuck(action: Mapping[str, Any], ctx: Mapping[str, Any]) -> bool:
    """Cùng một thao tác vừa chạy liên tiếp nhiều lần mà trang không tiến triển."""
    if "ref" not in action:
        return False
    recent = _room_log(ctx)[-_MAX_REPEATS:]
    key = (action.get("name"), action.get("region"))
    return len(recent) == _MAX_REPEATS and all((e.get("name"), e.get("region")) == key for e in recent)


def plan_by_rules(snapshot: Mapping[str, Any], ctx: Mapping[str, Any]) -> Act | None:
    """Hành động tất định kế tiếp, hoặc `None` khi trang không khớp điều đã biết."""
    dialog = [r for r in find_refs(snapshot, role="button") if r.get("in_dialog")]
    if dialog:
        close = only(r for r in dialog if re.search(r"dong|da hieu|ok|bo qua", fold(r["name"])))
        return _click(close, "đóng thông báo đang che trang")
    props = find_refs(snapshot, role="button", region=r"^can phong$")
    for signs, plan in _ROOMS:
        if any(re.search(signs, fold(p["name"])) for p in props):
            action = plan(snapshot, ctx)
            return None if action is None or _is_stuck(action, ctx) else action
    return None
