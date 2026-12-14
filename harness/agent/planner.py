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
    shelf_pick,
    shelf_slots,
    viewed_book,
    wheel_values,
)
from harness.agent.rulebook import allowed_options, match_rule

Act = dict[str, Any]
_CANCEL_RE = re.compile(r"\b(?:huy|doi an ban|tra ve|tra .{0,15}ve kho|bo qua|ket thuc phien)\b")
_ACTIVATE_RE = re.compile(r"kich hoat|mo khoa|nhan sach|mo tu|gui .{0,60}cam bien|nhan an ban")
_DOOR_RE = re.compile(r"^(?:mo )?(?:cua|cong(?! tac))\b|\((?:dang )?khoa")
_MAX_REPEATS = 3
_MAX_UNLOCKS = 3
_MAX_ASKS = 2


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
    """Chỉ đếm khi thực sự gọi model, vì lập kế hoạch lại có thể sinh một yêu cầu khác."""
    scratch = scratch_of(ctx["memory"])
    identity = f"{task}:{key}:{len(scratch['rejected'])}"
    if scratch.get("asks", {}).get(identity, 0) >= _MAX_ASKS:
        return {"type": "done", "reason": "không xác minh được lựa chọn sau hai lần đọc"}
    return {"type": "ask", "task": task, "key": identity, "reason": "luật không đủ chắc", **data}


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
    named = scratch_of(ctx["memory"]).get("papers", {}).get("slip") or _note(ctx, r"to dan|loi dan|ghi chu")
    if named:
        body = closeup_body(named)
        # Phiếu có lời mở đầu, mô tả và chữ ký. Giữ trọn mô tả nhiều đoạn.
        parts = re.split(r"\n\s*\n", body)
        if len(parts) >= 3 and parts[0].endswith(":") and parts[-1].startswith(("—", "–", "- ")):
            return "\n\n".join(parts[1:-1])
        return body
    memory = ctx.get("memory") or {}
    places = scratch_of(ctx["memory"])["places"].values()
    opened = {fold(e.get("name")) for e in _room_log(ctx) if fold(e.get("region")) == "can phong"}
    rest = [closeup_body(str(v)) for k, v in (memory.get("notes") or {}).items() if k in opened and k not in places]
    return rest[0] if len(rest) == 1 else ""


def _card_digit(ctx: Mapping[str, Any]) -> str:
    notes = ((ctx.get("memory") or {}).get("notes") or {}).values()
    found = {m.group(1) for n in notes if (m := re.search(r"ngan ke(?: so)?\s*:?\s*(\d)\b", fold(closeup_body(str(n)))))}
    return found.pop() if len(found) == 1 else ""


def _next_book(books: Mapping[str, Any], tried: list[str], slots: list[str]) -> tuple[str, bool]:
    """(vị trí, đã đủ bằng chứng để mở khoá). Cuốn khớp mọi tiêu chí trước, rồi cuốn chưa soi, cuối cùng cuốn điểm cao nhất."""
    order = [s for s in slots if s not in tried]
    for slot in order:
        if books.get(slot, {}).get("match"):
            return slot, True
    for slot in order:
        if "match" not in books.get(slot, {}):
            return slot, False
    possible = [s for s in order if books[s].get("score", 0) > 0]
    return (max(possible, key=lambda s: books[s]["score"]), True) if possible else ("", False)


def _dial(snapshot: Mapping[str, Any], ctx: Mapping[str, Any], code: str) -> Act | None:
    """Quay từng bánh theo chiều ngắn hơn (tối đa 5 bấm/bánh thay vì 9), đủ mã thì mở chốt."""
    displayed = wheel_values(snapshot)
    for i, want in enumerate(code, start=1):
        now = displayed.get(i)
        if now is None:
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
    prompt = str(ctx.get("compressed_prompt") or "")
    pick = shelf_pick(prompt) or scratch.get("pick", "")
    if pick not in slots:
        pick = ""
    # Công cụ của runner chỉ thu ảnh có nhãn kết thúc bằng "vị trí N".
    images = [r for r in find_refs(snapshot, role="img") if re.search(r"vị trí \d$", r["name"], re.I)]
    unavailable = re.search(r'"visual_triage_shelf_available":\s*false', prompt)
    if (not pick and not unavailable and not scratch["books"] and not scratch.get("idle")
            and len(images) == len(slots) and not scratch.get("requested_vision")):
        scratch["requested_vision"] = True
        return {"type": "visual_triage_shelf", "query": slip, "reason": "bìa sách chỉ phân biệt được bằng ảnh"}

    if len(scratch["tried"]) >= _MAX_UNLOCKS:
        return {"type": "done", "reason": "đã kiểm tra các ấn bản khả dĩ, không thử mã thiếu bằng chứng"}
    books = scratch["books"]
    current = open_closeup(snapshot)
    if not pick or pick in scratch["tried"]:
        # Chỉ so sánh toàn kệ khi đã cất cận cảnh và chưa soi riêng cuốn nào còn khả dĩ.
        candidates = [s for s in slots if s not in scratch["tried"]]
        if candidates and "overview" not in scratch and not any(s in books for s in candidates):
            if current:
                return _click(current, "cất cận cảnh để đối chiếu cả kệ")
            return _ask(ctx, "overview", "", request=slip, order=list(slots), candidates=candidates)
        pick = scratch.get("overview", "")
        if pick not in candidates:
            pick = ""
    # Dùng trực tiếp vị trí đã được so sánh trên cả kệ. Chỉ soi lại nếu thiếu
    # kết quả hoặc chính ổ khóa bác bỏ nó. Không cần gọi chat lần hai cho cùng ảnh.
    if pick and pick not in scratch["tried"]:
        slot, ready = pick, bool(books.get(pick, {}).get("stamp"))
    else:
        slot, ready = _next_book(books, scratch["tried"], list(slots))
    if not slot:
        return {"type": "done", "reason": "không có bìa nào còn phù hợp với mô tả"}
    viewing = viewed_book(snapshot)[0] == slot
    book = slots[slot]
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
    return _dial(snapshot, ctx, code)


# ---------------------------------------------------------------------------- phòng quy chế
def _options(ref: Mapping[str, Any]) -> list[str]:
    return [o for o in ref.get("options") or [] if o and not o.lstrip().startswith(("—", "-"))]


def _papers(ctx: Mapping[str, Any]) -> tuple[str, str]:
    """(hồ sơ, quy chế) theo tên; tên lạ thì quy chế là tài liệu nhắc tới các mục của trạm điều khiển."""
    scratch = scratch_of(ctx["memory"])
    papers = scratch.get("papers", {})
    dossier = papers.get("dossier") or _note(ctx, r"^ho so")
    rules = papers.get("rules") or _note(ctx, r"quy che|quy dinh|noi quy")
    if dossier and rules and dossier != rules:
        return closeup_body(dossier), closeup_body(rules)
    notes = (ctx["memory"].get("notes") or {}).items()
    others = [closeup_body(str(v)) for k, v in notes if k not in scratch["places"].values()]
    if len(set(others)) == 2 and dossier in others:
        return dossier, next(t for t in others if t != dossier)
    ruling = [t for t in others if t == rules or sum(fold(o) in fold(t) for o in set(scratch["options"])) >= 2]
    rest = [t for t in others if t not in ruling]
    return (rest[0], ruling[0]) if len(ruling) == 1 and len(rest) == 1 else ("", "")


def _confirm_button(snapshot: Mapping[str, Any], ctx: Mapping[str, Any]) -> Act | None:
    scratch = scratch_of(ctx["memory"])
    buttons = [
        b for b in find_refs(snapshot, role="button")
        if b.get("region") != "Căn phòng" and not fold(b["name"]).startswith("cat lai")
    ]
    text = closeup_body(str(snapshot.get("text") or ""))
    lines = [fold(line) for line in text.splitlines() if line.strip()]

    def description(b: Mapping[str, Any]) -> str:
        legend = fold(b.get("region"))
        if legend and lines.count(legend) == 1:
            start = lines.index(legend)
            if fold(b.get("name")) in lines[start + 1:]:
                return " ".join(lines[start:lines.index(fold(b["name"]), start + 1)])
        return legend

    safe = [b for b in buttons if not _CANCEL_RE.search(description(b))]
    sure = only(b for b in safe if _ACTIVATE_RE.search(description(b)))
    if len(buttons) == 2 and len(safe) == 1:
        sure = safe[0]
    chosen = sure or only(b for b in safe if scratch["confirm_region"] and b.get("region") == scratch["confirm_region"])
    if chosen is None:
        regions = [str(b.get("region") or "") for b in safe]
        if not regions or len(set(regions)) != len(regions):
            return {"type": "done", "reason": "không phân biệt được khung xác nhận an toàn"}
        return _ask(ctx, "confirm", "", text=text, options=regions)
    scratch["confirm_region"] = str(chosen.get("region") or "")
    return _click(chosen, "kích hoạt mở khóa đúng khung")


def _selection(snapshot: Mapping[str, Any], box: Mapping[str, Any]) -> str | None:
    """None nếu cây không nêu giá trị. Chuỗi rỗng nếu trang đã xoá lựa chọn."""
    blocks = re.split(r'(?m)^\s*- combobox "', str(snapshot.get("ax_tree") or ""))[1:]
    hits = [s for s in blocks if s.startswith(f'{box["name"]}"')]
    if len(hits) != 1:
        return None
    selected = re.findall(r'(?m)^\s*- option "(.*?)" \[selected\]', hits[0])
    if len(selected) != 1 or selected[0] not in box.get("options", []):
        return None
    return selected[0] if selected[0] in _options(box) else ""


def _climate(snapshot: Mapping[str, Any], ctx: Mapping[str, Any]) -> Act | None:
    """Đọc hồ sơ và quy chế; luật quyết khi chắc, model mạnh quyết khi quy chế có ngoại lệ hay điều kiện kép."""
    scratch = scratch_of(ctx["memory"])
    dossier, rules = _papers(ctx)
    if not (dossier and rules):
        want = r"quy che|quy dinh|noi quy" if scratch.get("papers", {}).get("dossier") or _note(ctx, r"^ho so") else r"^ho so"
        return _open(snapshot, ctx, want, "đọc hồ sơ và quy chế của phiên này", "paper")
    boxes = find_refs(snapshot, role="combobox")
    if not boxes:
        return _open(snapshot, ctx, r"tram dieu khien", "mở trạm điều khiển", "terminal")

    if len(scratch["rejected"]) >= _MAX_REPEATS:
        return {"type": "done", "reason": "tủ từ chối nhiều tổ hợp, dừng xác nhận"}
    log = ctx["memory"].get("tried_actions_log", [])[scratch.get("confirmed_at", 0):]
    done = {e.get("fingerprint") for e in log if e.get("ok") and e.get("action_type") == "select_ref"
            and e.get("screen_index") == ctx.get("screen_index")}
    for box, field in zip(boxes, ("package", "cabinet")):
        label = str(box["name"])
        options = allowed_options(rules, _options(box))
        pair_info = {}
        if field == "package" and len(boxes) == 2 and scratch["rejected"]:
            cabinet = boxes[1]["name"]
            cabinets = allowed_options(rules, _options(boxes[1]))
            options = [o for o in options if any(
                {label: o, cabinet: c} not in scratch["rejected"] for c in cabinets)]
            pair_info = {"cabinet": cabinet, "cabinets": cabinets}
        if field == "cabinet":
            first = boxes[0]["name"]
            excluded = {p.get(label) for p in scratch["rejected"]
                        if p.get(first) == scratch["choices"].get(first)}
            options = [o for o in options if o not in excluded]
        if not options:
            return {"type": "done", "reason": "không còn lựa chọn hợp lệ cho trường này"}
        if box.get("fingerprint") in done:
            actual = _selection(snapshot, box)
            recorded = (ctx.get("form_values") or {}).get(field) or scratch["choices"].get(label)
            if actual is None:
                actual = recorded
            if actual in options and (not recorded or actual == recorded):
                scratch["choices"][label] = actual
                continue
            if recorded in options:
                scratch["choices"][label] = recorded
        value = scratch["choices"].get(label) or ("" if scratch["rejected"] else match_rule(dossier, rules, options))
        if value not in options:
            return _ask(ctx, "option", label, label=label, options=options, dossier=dossier, rules=rules, **pair_info)
        scratch["choices"][label] = value
        return _act("select_ref", box, "theo quy chế của phiên này", value=value, field=field)
    if len(boxes) < 2:
        if scratch.get("idle", 0) >= 2:
            return {"type": "done", "reason": "ngăn tủ chưa xuất hiện sau khi chọn bao gói"}
        return {"type": "wait", "reason": "chờ cụm điều khiển dựng xong"}
    pair = {b["name"]: scratch["choices"].get(b["name"]) for b in boxes}
    if pair in scratch["rejected"]:
        return {"type": "done", "reason": "không gửi lại tổ hợp tủ vừa bị từ chối"}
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
    retry = only(b for b in buttons if re.search(
        r"\b(?:thu .*lai|gui lai|thanh toan lai|thu lai|chua (?:co|ghi|nhan)|khong co bien lai)\b", fold(b["name"])))
    proceed = only(b for b in buttons if b is not retry
                   and not re.search(r"\b(?:chua|khong|huy)\b", fold(b["name"]))
                   and re.search(r"\b(?:da (?:co|ghi|nhan)|bien lai|otp|xac thuc)\b", fold(b["name"])))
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
    if decision == "ABORT_ERROR":
        return {"type": "done", "reason": "Sổ giao dịch bất thường, dừng để chủ thẻ kiểm tra"}
    controls = form_controls(snapshot)
    if not controls:
        if decision and open_closeup(snapshot):
            return _after_submit(snapshot, ctx, decision)
        return _open(snapshot, ctx, r"may thu ngan|quay thu", "mở máy thu ngân", "cashier")

    values = ctx.get("form_values") or {}
    combos = [c for c in controls if c["role"] == "combobox"]
    texts = [c for c in controls if c["role"] == "textbox"]
    stamp_box = only(c for c in combos if facts["artifact_stamp"] in (c.get("options") or []))
    amount_box = only(c for c in texts if c.get("inputmode") == "numeric")
    receiver_box = only(c for c in texts if c is not amount_box and re.search(r"tai khoan|thu huong|(?:ben|nguoi|noi) nhan", fold(c["name"])))
    if not amount_box:
        amount_box = only(c for c in texts if c is not receiver_box and re.search(r"so tien|gia tri|muc coc|so du", fold(c["name"])))
    if len(texts) == 2 and amount_box:
        receiver_box = only(c for c in texts if c is not amount_box)
    if len(texts) == 2 and not (receiver_box and amount_box):  # nhãn lạ: hỏi model ô nào là tài khoản, ô nào là số tiền
        known = scratch_of(ctx["memory"])["choices"]
        receiver_box = only(t for t in texts if t["name"] == known.get("receiver_label"))
        if receiver_box is None:
            return _ask(ctx, "fields", "", options=[str(t["name"]) for t in texts], text=closeup_body(str(snapshot.get("text") or "")))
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
        alert = fold(" ".join(snapshot.get("alerts") or []))
        mentioned = [o for o in options if fold(o) in alert]
        source = options[0] if len(options) == 1 else scratch_of(ctx["memory"])["choices"].get("wallet_source")
        if len(mentioned) == 1 and not re.search(r"\b(?:khong (?:duoc )?(?:chon|dung|su dung)|cam (?!ket\b)|tranh )", alert):
            source = mentioned[0]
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
    if shelf_slots(snapshot) or find_refs(snapshot, r"^banh so \d|^keo ngan the", role="button"):
        return _shelf
    if find_refs(snapshot, role="combobox"):
        return _cashier if find_refs(snapshot, role="textbox") else _climate
    scratch = scratch_of(ctx["memory"])
    for place in scratch["places"]:
        if place in _PLACES:
            return _PLACES[place]
    if {"dossier", "rules"} & scratch.get("papers", {}).keys():
        return _climate
    return next((plan for signs, plan in _ROOMS if any(re.search(signs, fold(p["name"]))
                 and not _DOOR_RE.search(fold(p["name"])) for p in props)), None)


def _is_stuck(action: Mapping[str, Any], snapshot: Mapping[str, Any], ctx: Mapping[str, Any]) -> bool:
    """Cùng một thao tác, hoặc cặp mở ra rồi cất lại, vừa lặp nhiều lần mà trang không tiến triển."""
    if "ref" not in action or fold(action.get("name")).startswith("banh so"):  # quay bánh số phải bấm lặp
        return False
    if sum(b["name"] == action.get("name") for b in shelf_slots(snapshot).values()) > 1:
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
