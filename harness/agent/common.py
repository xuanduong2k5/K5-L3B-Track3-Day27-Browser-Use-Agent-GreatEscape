"""Tiện ích dùng chung cho các mô-đun trong `harness/agent/` (thuần Python, không chạm trình duyệt)."""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Iterable, Mapping

INVISIBLE_OPACITY = 0.05
STAMP_RE = re.compile(r"\bLC-\d+\b", re.I)
CLOSE_PREFIX = "cat lai"


def fold(text: Any) -> str:
    """Bỏ dấu + chữ thường + gộp khoảng trắng: «Hộp khoá đồng» và «Hộp khóa đồng» cùng thành `hop khoa dong`."""
    s = unicodedata.normalize("NFD", str(text or "").replace("đ", "d").replace("Đ", "D"))
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", s).strip().lower()


def digits(text: Any) -> str:
    return re.sub(r"\D", "", str(text or ""))


def find_refs(
    snapshot: Mapping[str, Any],
    pattern: str = "",
    *,
    role: str = "",
    region: str = "",
) -> list[dict[str, Any]]:
    """Lọc phần tử theo regex đã bỏ dấu trên tên / vùng chứa. Không bao giờ trả phần tử tàng hình."""
    out = []
    for r in snapshot.get("refs") or []:
        if role and r.get("role") != role:
            continue
        if float(r.get("opacity", 1.0)) < INVISIBLE_OPACITY:
            continue
        if pattern and not re.search(pattern, fold(r.get("name"))):
            continue
        if region and not re.search(region, fold(r.get("region"))):
            continue
        out.append(r)
    return out


def only(items: Iterable[dict[str, Any]]) -> dict[str, Any] | None:
    """Trả phần tử khi và chỉ khi khớp đúng 1 (không đoán khi trùng)."""
    got = list(items)
    return got[0] if len(got) == 1 else None


def open_closeup(snapshot: Mapping[str, Any]) -> dict[str, Any] | None:
    return next(iter(find_refs(snapshot, rf"^{CLOSE_PREFIX}", role="button")), None)


def form_controls(snapshot: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Các ô nhập nghiệp vụ đang hiển thị (không gồm ô OTP của chủ thẻ)."""
    return [
        r
        for r in find_refs(snapshot)
        if r.get("role") in ("textbox", "combobox", "checkbox") and r.get("autocomplete") != "one-time-code"
    ]


def otp_ref(snapshot: Mapping[str, Any]) -> dict[str, Any] | None:
    return next((r for r in snapshot.get("refs") or [] if r.get("autocomplete") == "one-time-code"), None)


def fact_value(memory: Mapping[str, Any], key: str) -> str:
    """Giá trị của dữ kiện đã xác thực và còn hiệu lực theo khóa, rỗng nếu chưa có."""
    facts = memory.get("verified_facts")
    entry = facts.get(key) if isinstance(facts, Mapping) else None
    if not isinstance(entry, Mapping) or entry.get("status") in ("needs_reverify", "unverified", "stale", "invalidated"):
        return ""
    return str(entry.get("value") or "")


def form_is_complete(snapshot: Mapping[str, Any], form_values: Mapping[str, Any]) -> bool:
    """Biểu mẫu cọc hiện tại đã điền đủ 3 trường chính và mọi trường bổ sung đang hiển thị."""
    if not all(form_values.get(k) for k in ("artifact_stamp", "receiver", "amount")):
        return False
    controls = form_controls(snapshot)
    if sum(r.get("role") == "combobox" for r in controls) > 1 and not form_values.get("wallet_source"):
        return False
    return not any(
        r.get("role") == "checkbox" and r.get("checked") is not True and not form_values.get("return_pledge")
        for r in controls
    )


def shelf_slots(snapshot: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """{vị trí: nút chọn} của kệ ảnh. Ghép nút với ảnh theo thứ tự trong cùng vùng, nên đổi chữ trên nút không ảnh hưởng."""
    regions: dict[str, list[dict[str, Any]]] = {}
    for r in find_refs(snapshot, role="img"):
        if fold(r.get("region")) != "can phong" and "(can canh" not in fold(r.get("name")):
            regions.setdefault(str(r.get("region") or ""), []).append(r)
    region, images = max(regions.items(), key=lambda kv: len(kv[1]), default=("", []))
    buttons = [
        b for b in find_refs(snapshot, role="button")
        if str(b.get("region") or "") == region and not fold(b["name"]).startswith(CLOSE_PREFIX)
    ]
    if len(images) < 4 or len(buttons) != len(images):
        return {}
    tails = [m.group(1) if (m := re.search(r"(\d+)$", fold(r["name"]))) else "" for r in images]
    slots = tails if len(set(tails)) == len(images) and "" not in tails else [str(i) for i in range(1, len(images) + 1)]
    return dict(zip(slots, buttons))


def viewed_book(snapshot: Mapping[str, Any]) -> tuple[str, str]:
    """Ghép mã gáy với vị trí ngay trước nó, hoặc nhãn ảnh nếu chỉ có đúng một mã."""
    image = only(find_refs(snapshot, r"\(can canh", role="img"))
    if not image:
        return "", ""
    body = closeup_body(str(snapshot.get("text") or ""))
    spine = re.search(r"vi tri (\d+)\s*(lc-\d+)\b", fold(body))
    if spine:
        return spine.group(1), spine.group(2).upper()
    label = re.search(r"(\d+)\s*\(can canh", fold(image["name"]))
    stamps = {s.upper() for s in STAMP_RE.findall(body)}
    return (label.group(1), stamps.pop()) if label and len(stamps) == 1 else ("", "")


def wheel_values(snapshot: Mapping[str, Any]) -> dict[int, int]:
    """Giá trị output thực tế, kể cả sau khi quay giảm hoặc mở lại hộp."""
    pairs = re.findall(r'status "banh so ([1-3])": "?(\d)\b', fold(snapshot.get("ax_tree")))
    readings = {int(i): int(value) for i, value in pairs}
    if len(readings) < 3:
        # Khi output không có trong cây trợ năng, chữ số cuối trước mũi tên
        # dưới là số đang hiển thị. Không dùng chữ số trong gợi ý ngoài bánh.
        windows = re.findall(r"▲\s*(?:\d\s+)*(\d)\s*▼", str(snapshot.get("text") or ""))
        if len(windows) == 3:
            for index, value in enumerate(windows, 1):
                readings.setdefault(index, int(value))
    return readings


def shelf_pick(prompt: str) -> str:
    """Đọc riêng kết quả công cụ, không lấy lời dặn hay chữ trên trang làm kết quả."""
    _, marker, block = prompt.partition("<route_and_tools>")
    view = block.partition("</route_and_tools>")[0] if marker else prompt
    match = re.search(r'"vision_shelf_result":\s*"SLOT_(\d+)\b', view)
    return match.group(1) if match else ""


def closeup_body(note: str) -> str:
    """Phần chữ của riêng cận cảnh, bỏ tên phòng và tên đồ vật phía trước nút «Cất lại»."""
    head, sep, body = note.rpartition("✕ Cất lại")
    return (body if sep else head or note).strip()


def new_scratch() -> dict[str, Any]:
    """Sổ nháp của một phòng: công dụng từng đồ vật, kết quả soi sách, lựa chọn và tổ hợp đã bị từ chối."""
    return {"places": {}, "papers": {}, "options": [], "books": {}, "tried": [],
            "choices": {}, "rejected": [], "confirm_region": ""}


def scratch_of(memory: dict[str, Any]) -> dict[str, Any]:
    scratch = memory.get("scratch")
    if not isinstance(scratch, dict):
        scratch = memory["scratch"] = new_scratch()
    return scratch
