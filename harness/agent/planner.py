"""Bộ luật $0 cho `run_agent_step`: chọn hành động kế tiếp khi trang đủ rõ, trả `None` khi cần model.

Mọi trạng thái đều suy từ trang hiện tại và nhật ký do hạ tầng ghi (`tried_actions_log`, `form_values`),
không đếm số thứ tự phòng và không chứa đáp án của đề nào.
"""
from __future__ import annotations

import re
from typing import Any, Mapping

from harness.agent.common import (
    closeup_body,
    digits,
    fact_value,
    find_refs,
    fold,
    form_controls,
    only,
    open_closeup,
    otp_ref,
    scratch_of,
    shelf_slots,
    viewed_slot,
)
from harness.agent.rulebook import match_rule

Act = dict[str, Any]
_CANCEL_RE = re.compile(r"\b(?:huy|doi|tra ve)\b")
_ACTIVATE_RE = re.compile(r"kich hoat|mo khoa|nhan sach|mo tu")
_DOOR_RE = re.compile(r"^(?:mo )?(?:cua|cong(?! tac))\b|\((?:dang )?khoa")
_MAX_REPEATS = 3
_MAX_UNLOCKS = 6  # qua phòng đáng giá hơn điểm phạt nhẹ của lần mở sai
_MAX_ASKS = 3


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


def _open(snapshot: Mapping[str, Any], ctx: Mapping[str, Any], pattern: str, reason: str, place: str = "") -> Act | None:
    """Mở một đồ vật theo tên, theo công dụng đã học được, hoặc xem lần lượt đồ vật chưa mở khi tên lạ."""
    props = find_refs(snapshot, role="button", region=r"^can phong$")
    known = scratch_of(ctx["memory"])["places"].get(place)
    seen = {e.get("name") for e in _room_log(ctx) if fold(e.get("region")) == "can phong"}
    prop = (
        only(p for p in props if known and fold(p["name"]) == known)
        or only(p for p in props if re.search(pattern, fold(p["name"])) and not (place and p["name"] in seen))
        or next((p for p in props if p["name"] not in seen and not _DOOR_RE.search(fold(p["name"]))), None)
    )
    if prop is None:
        return None
    current = open_closeup(snapshot)
    return _click(current or prop, "cất cận cảnh đang mở" if current else reason)


def _ask(ctx: Mapping[str, Any], task: str, key: str, **data: Any) -> Act | None:
    """Xin hỏi model một câu hẹp; quá số lần mà chưa có câu trả lời dùng được thì thôi."""
    asks = scratch_of(ctx["memory"]).setdefault("asks", {})
    asks[f"{task}:{key}"] = count = asks.get(f"{task}:{key}", 0) + 1
    return {"type": "ask", "task": task, "reason": "luật không đủ chắc", **data} if count <= _MAX_ASKS else None


# ---------------------------------------------------------------------------- phòng xác thực vào cửa
def _entrance(snapshot: Mapping[str, Any], ctx: Mapping[str, Any]) -> Act | None:
    boxes = find_refs(snapshot, role="textbox")
    if not boxes:
        return _open(snapshot, ctx, r"kiem the|dang nhap|xac thuc", "mở trạm kiểm thẻ")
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
def _slip(ctx: Mapping[str, Any]) -> str:
    """Nguyên văn tờ dặn: tìm theo tên, nếu tên lạ thì là tài liệu không phải thẻ, ổ khoá hay cận cảnh sách."""
    named = _note(ctx, r"to dan|loi dan|ghi chu")
    if named:
        return closeup_body(named)
    memory = ctx.get("memory") or {}
    places = scratch_of(ctx["memory"])["places"].values()
    opened = {fold(e.get("name")) for e in _room_log(ctx) if fold(e.get("region")) == "can phong"}
    rest = [closeup_body(str(v)) for k, v in (memory.get("notes") or {}).items() if k in opened and k not in places]
    return rest[0] if len(rest) == 1 else ""


def _card_digit(ctx: Mapping[str, Any]) -> str:
    notes = ((ctx.get("memory") or {}).get("notes") or {}).values()
    found = {m.group(1) for n in notes if (m := re.search(r"ngan ke(?: so)?\s*:?\s*(\d)\b", fold(closeup_body(str(n)))))}
    return found.pop() if len(found) == 1 else ""


def _next_book(books: Mapping[str, Any], tried: list[str], first: str, slots: list[str]) -> tuple[str, bool]:
    """(vị trí, đã đủ bằng chứng để mở khoá). Cuốn khớp mọi tiêu chí trước, rồi cuốn chưa soi, cuối cùng cuốn điểm cao nhất."""
    order = sorted((s for s in slots if s not in tried), key=lambda s: (s != first, s))
    for slot in order:
        if books.get(slot, {}).get("match"):
            return slot, True
    for slot in order:
        if "match" not in books.get(slot, {}):
            return slot, False
    return (max(order, key=lambda s: books[s].get("score", 0.0)), True) if order else ("", False)


def _dial(snapshot: Mapping[str, Any], ctx: Mapping[str, Any], code: str) -> Act | None:
    """Quay từng bánh theo chiều ngắn hơn (tối đa 5 bấm/bánh thay vì 9), đủ mã thì mở chốt."""
    for i, want in enumerate(code, start=1):
        now = _count(ctx, rf"^banh so {i}: tang$") - _count(ctx, rf"^banh so {i}: giam$")
        ahead = (int(want) - now) % 10
        if ahead:
            way = "tang" if ahead <= 5 or not find_refs(snapshot, rf"^banh so {i}: giam$", role="button") else "giam"
            return _click(only(find_refs(snapshot, rf"^banh so {i}: {way}$", role="button")), f"quay bánh số {i} tới {want}")
    return _click(only(find_refs(snapshot, r"^mo chot", role="button")), "đủ chữ số ngăn kệ và hai số trên tem, mở chốt")


def _shelf(snapshot: Mapping[str, Any], ctx: Mapping[str, Any]) -> Act | None:
    """Đọc tờ dặn và thẻ, khoanh vùng bằng thị giác, soi cận cảnh để kiểm chứng rồi mới quay khoá."""
    scratch = scratch_of(ctx["memory"])
    slip, digit = _slip(ctx), _card_digit(ctx)
    if not digit:
        pull = only(find_refs(snapshot, r"^keo ", role="button"))
        if pull:
            return _click(pull, "kéo ngăn thẻ")
    if not slip:
        return _open(snapshot, ctx, r"to dan|loi dan", "đọc mô tả ấn bản cần lấy")
    if not digit:
        return _open(snapshot, ctx, r"ngan the", "tìm chữ số ngăn kệ", "card")

    slots = shelf_slots(snapshot)
    if not slots:
        return _open(snapshot, ctx, r"^den\b", "bật đèn cho kệ hiện rõ")
    pick = re.search(r'"vision_shelf_result":\s*"SLOT_(\d)', str(ctx.get("compressed_prompt") or ""))
    if not pick and find_refs(snapshot, r"vi tri \d$", role="img"):  # công cụ thị giác chỉ nhận ảnh có tên dạng này
        return {"type": "visual_triage_shelf", "query": slip, "reason": "bìa sách chỉ phân biệt được bằng ảnh"}

    unlocks = _count(ctx, r"^mo chot")
    if unlocks > len(scratch["tried"]) and scratch["target"]:
        scratch["tried"].append(scratch["target"])
    if unlocks >= _MAX_UNLOCKS:
        return None
    books = scratch["books"]
    slot, ready = _next_book(books, scratch["tried"], pick.group(1) if pick else "", list(slots))
    if not slot:
        return None
    viewing = viewed_slot(snapshot) == slot
    book = slots[slot]
    current = open_closeup(snapshot)
    if not ready:
        if viewing:
            return _ask(ctx, "book", slot, slot=slot, request=slip)
        return _click(current or book, "cất cận cảnh" if current else "soi cận cảnh ấn bản")

    stamp = str(books.get(slot, {}).get("stamp") or "")
    latest = next(
        (str(h.get("value")) for h in ctx["memory"].get("unverified_hypotheses") or []
         if isinstance(h, dict) and h.get("key") == "stamp_candidate"), "",
    )
    if not stamp or latest != stamp:  # mã tem mang sang quầy phải là mã của đúng cuốn này
        if viewing:
            return None  # đang mở đúng cuốn mà không đọc được tem: để model đọc
        return _click(current or book, "cất cận cảnh" if current else "mở lại ấn bản đã chọn để đọc tem")
    code = digit + digits(stamp)
    if len(code) != 3:
        return None
    if not find_refs(snapshot, r"^banh so \d", role="button"):
        return _open(snapshot, ctx, r"hop khoa", "mở hộp khóa", "lock")
    scratch["target"] = slot
    return _dial(snapshot, ctx, code)


# ---------------------------------------------------------------------------- phòng quy chế
def _options(ref: Mapping[str, Any]) -> list[str]:
    return [o for o in ref.get("options") or [] if o and not o.lstrip().startswith(("—", "-"))]


def _papers(ctx: Mapping[str, Any]) -> tuple[str, str]:
    """(hồ sơ, quy chế) theo tên; tên lạ thì quy chế là tài liệu nhắc tới các mục của trạm điều khiển."""
    dossier, rules = _note(ctx, r"^ho so"), _note(ctx, r"quy che|quy dinh|noi quy")
    if dossier and rules:
        return closeup_body(dossier), closeup_body(rules)
    scratch = scratch_of(ctx["memory"])
    notes = (ctx["memory"].get("notes") or {}).items()
    others = [closeup_body(str(v)) for k, v in notes if k not in scratch["places"].values()]
    ruling = [t for t in others if sum(fold(o) in fold(t) for o in set(scratch["options"])) >= 2]
    rest = [t for t in others if t not in ruling]
    return (rest[0], ruling[0]) if len(ruling) == 1 and len(rest) == 1 else ("", "")


def _confirm_button(snapshot: Mapping[str, Any], ctx: Mapping[str, Any]) -> Act | None:
    scratch = scratch_of(ctx["memory"])
    buttons = [
        b for b in find_refs(snapshot, role="button")
        if b.get("region") != "Căn phòng" and not fold(b["name"]).startswith("cat lai")
    ]
    sure = only(b for b in buttons if _ACTIVATE_RE.search(fold(b.get("region"))) and not _CANCEL_RE.search(fold(b.get("region"))))
    chosen = sure or only(b for b in buttons if scratch["confirm_region"] and b.get("region") == scratch["confirm_region"])
    if chosen is None:
        regions = [str(b.get("region") or "") for b in buttons]
        return _ask(ctx, "confirm", "", text=closeup_body(str(snapshot.get("text") or "")), options=regions) if regions else None
    scratch["confirm_region"] = str(chosen.get("region") or "")
    return _click(chosen, "kích hoạt mở khóa đúng khung")


def _climate(snapshot: Mapping[str, Any], ctx: Mapping[str, Any]) -> Act | None:
    """Đọc hồ sơ và quy chế; luật quyết khi chắc, model mạnh quyết khi quy chế có ngoại lệ hay điều kiện kép."""
    scratch = scratch_of(ctx["memory"])
    dossier, rules = _papers(ctx)
    if not (dossier and rules):
        want = r"quy che|quy dinh|noi quy" if _note(ctx, r"^ho so") else r"^ho so"
        return _open(snapshot, ctx, want, "đọc hồ sơ và quy chế của phiên này", "paper")
    boxes = find_refs(snapshot, role="combobox")
    if not boxes:
        return _open(snapshot, ctx, r"tram dieu khien", "mở trạm điều khiển", "terminal")

    log = _room_log(ctx)
    sent = [i for i, e in enumerate(log) if scratch["confirm_region"] and e.get("region") == scratch["confirm_region"]]
    if len(sent) > len(scratch["rejected"]):  # đã xác nhận mà vẫn ở phòng này: tổ hợp vừa gửi là sai
        scratch["rejected"].append(dict(scratch["choices"]))
        scratch["choices"], scratch["asks"] = {}, {}
    if len(sent) >= _MAX_REPEATS:
        return None
    done = {e.get("fingerprint") for e in log[sent[-1] + 1 if sent else 0:] if e.get("action_type") == "select_ref"}
    for box in boxes:
        if box["fingerprint"] in done:
            continue
        options, label = _options(box), str(box["name"])
        value = scratch["choices"].get(label) or ("" if scratch["rejected"] else match_rule(dossier, rules, options))
        if value not in options:
            return _ask(ctx, "option", label, label=label, options=options, dossier=dossier, rules=rules)
        scratch["choices"][label] = value
        return _act("select_ref", box, "theo quy chế của phiên này", value=value)
    if len(boxes) < 2:
        return {"type": "wait", "reason": "chờ cụm điều khiển dựng xong"}
    return _confirm_button(snapshot, ctx)


# ---------------------------------------------------------------------------- phòng thu ngân
def _after_submit(snapshot: Mapping[str, Any], ctx: Mapping[str, Any], decision: str) -> Act | None:
    """Hộp sự cố có hai nút: đi tiếp khi Sổ đã PAID, gửi lại khi Sổ chưa có."""
    buttons = [
        b for b in find_refs(snapshot, role="button")
        if b.get("region") != "Căn phòng" and not fold(b["name"]).startswith("cat lai")
    ]
    if decision not in ("RETRY_SUBMIT_ONCE", "PROCEED_TO_OTP") or len(buttons) < 2:
        return None
    retry = only(b for b in buttons if re.search(r"thu .*lai|gui lai|thanh toan lai|^chua\b", fold(b["name"])))
    proceed = only(b for b in buttons if b is not retry and re.search(r"da co|bien lai|otp|buoc xac thuc", fold(b["name"])))
    if not (retry and proceed):  # chữ trên nút lạ: hỏi model vai của từng nút, không đoán vì bấm sai là trừ tiền hai lần
        known = scratch_of(ctx["memory"])["choices"]
        retry = only(b for b in buttons if b["name"] == known.get("incident_retry"))
        proceed = only(b for b in buttons if b["name"] == known.get("incident_proceed"))
        if not (retry and proceed):
            text = closeup_body(str(snapshot.get("text") or ""))
            return _ask(ctx, "incident", "", text=text, options=[b["name"] for b in buttons])
    if decision == "RETRY_SUBMIT_ONCE":
        return _click(retry, "Sổ chưa có dòng PAID, gửi lại lệnh treo", field="pay")
    return _click(proceed, "Sổ có đúng 1 dòng PAID, đi tiếp")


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
        wallet = scratch_of(ctx["memory"])["places"].get("wallet")
        if wallet and fold((open_closeup(snapshot) or {}).get("name")).endswith(wallet):
            return None  # đang mở Khay ví mà không đọc được dữ kiện
        return _open(snapshot, ctx, r"khay vi|\bvi thanh vien", "đọc tài khoản và mức cọc chính thức", "wallet")
    if not facts["artifact_stamp"]:
        return None

    decision = str(ctx.get("last_submit_decision") or "")
    controls = form_controls(snapshot)
    if not controls:
        if decision and open_closeup(snapshot):
            return _after_submit(snapshot, ctx, decision)
        return _open(snapshot, ctx, r"may thu ngan|quay thu", "mở máy thu ngân", "cashier")
    if decision == "ABORT_ERROR":
        return {"type": "done", "reason": "Sổ giao dịch bất thường, dừng để chủ thẻ kiểm tra"}

    values = ctx.get("form_values") or {}
    combos = [c for c in controls if c["role"] == "combobox"]
    texts = [c for c in controls if c["role"] == "textbox"]
    stamp_box = only(c for c in combos if facts["artifact_stamp"] in (c.get("options") or []))
    receiver_box = only(c for c in texts if re.search(r"tai khoan|thu huong|(?:ben|nguoi|noi) nhan", fold(c["name"])))
    amount_box = only(c for c in texts if c is not receiver_box and re.search(r"\btien\b|\bcoc\b", fold(c["name"])))
    if len(texts) == 2 and not (receiver_box and amount_box):  # nhãn lạ: hỏi model ô nào là tài khoản, ô nào là số tiền
        known = scratch_of(ctx["memory"])["choices"]
        receiver_box = only(t for t in texts if t["name"] == known.get("receiver_label"))
        if receiver_box is None:
            ask = _ask(ctx, "fields", "", options=[str(t["name"]) for t in texts], text=closeup_body(str(snapshot.get("text") or "")))
            if ask:
                return ask
            receiver_box = texts[0]
        amount_box = only(t for t in texts if t is not receiver_box)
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
        if len(extra) != 1 or not options:
            return None
        source = options[0] if len(options) == 1 else scratch_of(ctx["memory"])["choices"].get("wallet_source")
        if source not in options:
            return _ask(ctx, "source", "", options=options, text=closeup_body(str(snapshot.get("text") or "")))
        return _act("select_ref", extra[0], "trường bắt buộc mới", value=source, field="wallet_source")
    for box in controls:
        if box["role"] == "checkbox" and box.get("checked") is not True:
            return _act("check_ref", box, "cam kết bắt buộc", field="return_pledge")
    in_form = [b for b in find_refs(snapshot, role="button") if b.get("region") == receiver_box.get("region")]
    pay = only(b for b in in_form if "thanh toan" in fold(b["name"])) or only(in_form)
    return _click(pay, "đủ trường, mọi giá trị đã xác thực", field="pay")


# ---------------------------------------------------------------------------- cửa vào
_ROOMS = (  # tên đồ vật thường gặp, chỉ dùng khi trang chưa cho thấy công dụng của chúng
    (r"may thu ngan|khay vi|so giao dich", _cashier),
    (r"tram dieu khien|^ho so|quy che", _climate),
    (r"hop khoa|ngan the|to dan", _shelf),
    (r"kiem the", _entrance),
)
_PLACES = {"lock": _shelf, "card": _shelf, "terminal": _climate, "cashier": _cashier, "wallet": _cashier}


def _room_plan(snapshot: Mapping[str, Any], ctx: Mapping[str, Any], props: list[dict[str, Any]]) -> Any:
    """Nhận phòng bằng thứ thấy trên trang trước, rồi công dụng đồ vật đã mở, cuối cùng mới tới tên gọi."""
    if otp_ref(snapshot) is not None:
        return _cashier
    if any(r.get("input_type") == "password" for r in find_refs(snapshot, role="textbox")):
        return _entrance
    if shelf_slots(snapshot):
        return _shelf
    for place in scratch_of(ctx["memory"])["places"]:
        return _PLACES[place]
    return next((plan for signs, plan in _ROOMS if any(re.search(signs, fold(p["name"])) for p in props)), None)


def _is_stuck(action: Mapping[str, Any], snapshot: Mapping[str, Any], ctx: Mapping[str, Any]) -> bool:
    """Cùng một thao tác, hoặc cặp mở ra rồi cất lại, vừa lặp nhiều lần mà trang không tiến triển."""
    if "ref" not in action or fold(action.get("name")).startswith("banh so"):  # quay bánh số phải bấm lặp
        return False
    if any(b["ref"] == action["ref"] for b in shelf_slots(snapshot).values()):  # sáu nút trên kệ có thể trùng tên
        return False
    recent = [(e.get("name"), e.get("region")) for e in _room_log(ctx)]
    key = (action.get("name"), action.get("region"))
    if recent[-_MAX_REPEATS:] == [key] * _MAX_REPEATS:
        return True
    closing = fold(action.get("name")).startswith("cat lai")  # soi nhiều cuốn thì nút cất lặp lại là bình thường
    return not closing and recent[-2:-2 * _MAX_REPEATS - 1:-2] == [key] * _MAX_REPEATS


def plan_by_rules(snapshot: Mapping[str, Any], ctx: Mapping[str, Any]) -> Act | None:
    """Hành động tất định kế tiếp, hoặc `None` khi trang không khớp điều đã biết."""
    dialog = [r for r in find_refs(snapshot, role="button") if r.get("in_dialog")]
    if dialog:
        close = only(r for r in dialog if re.search(r"dong|da hieu|ok|bo qua", fold(r["name"])))
        return _click(close, "đóng thông báo đang che trang")
    props = find_refs(snapshot, role="button", region=r"^can phong$")
    plan = _room_plan(snapshot, ctx, props)
    action = plan(snapshot, ctx) if plan else _open(snapshot, ctx, r"$^", "xem đồ vật chưa rõ công dụng")
    return None if action is None or _is_stuck(action, snapshot, ctx) else action
