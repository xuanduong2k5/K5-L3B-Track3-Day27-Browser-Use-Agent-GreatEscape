"""Mô-đun [2] — Quan sát DOM & Cây WAI-ARIA thuần túy (`harness/agent/perception.py`, 0 phụ thuộc `memory`)."""
from __future__ import annotations

from typing import Any

from harness.agent.common import INVISIBLE_OPACITY
from harness.runtime.agent_dom import aria_tree, collect_raw, wait_dom_settled
from harness.runtime.types import MAX_SNAPSHOT_CHARS, RefItem, Snapshot

_MAX_CAPTURES = 4
_COPIED_KEYS = (
    "ref", "role", "region", "in_dialog", "tag", "input_type", "native_id", "autocomplete", "aria_invalid",
    "described_by", "options", "checked", "href", "src", "opacity", "bbox", "fingerprint",
)


def observe_page(page: Any, seq: int) -> Snapshot:
    """Chờ trang yên, chụp DOM/WAI-ARIA và loại 100% phần tử tàng hình (`opacity < 0.05`)."""
    snap_id = f"s{seq}"
    raw: dict[str, Any] = {}
    for _ in range(_MAX_CAPTURES):
        wait_dom_settled(page)
        raw = collect_raw(page, snap_id)
        if not raw.get("busy") and not raw.get("pending_fetch"):
            break

    refs: list[RefItem] = []
    for it in raw["items"]:
        if float(it.get("opacity", 1.0)) < INVISIBLE_OPACITY:
            continue
        item = {k: it[k] for k in _COPIED_KEYS}
        item["name"] = it["accessible_name"]
        if it.get("inputmode"):
            item["inputmode"] = it["inputmode"]
        refs.append(item)  # type: ignore[arg-type]

    return {
        "snapshot_id": snap_id,
        "refs": refs,
        "text": str(raw.get("text") or "")[:MAX_SNAPSHOT_CHARS],
        "ax_tree": aria_tree(page),
        "alerts": list(raw.get("alerts") or []),
        "statuses": list(raw.get("statuses") or []),
        "url": str(raw.get("url") or ""),
    }
