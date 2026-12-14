"""Mô-đun [5] — Nén ngữ cảnh gửi cho model (`harness/agent/compress_context.py`)."""
from __future__ import annotations

import json
import re
from typing import Any, Mapping

from harness.runtime.types import Snapshot, StepContext

_MAX_CHARS = 60_000
_KEEP_ACTIONS = 6
_PROGRESS_RE = re.compile(r"(<progress_log>\n)(.*?)(\n</progress_log>)", re.S)


def _shorten_progress(match: re.Match[str]) -> str:
    """Nhật ký chỉ giữ các thao tác gần nhất; lịch sử chữ trong `<room_context>` vẫn còn nguyên."""
    try:
        data = json.loads(match.group(2))
    except ValueError:
        return match.group(0)
    data["tried_actions_log"] = [
        {k: e.get(k) for k in ("name", "region", "ok", "error_code")}
        for e in (data.get("tried_actions_log") or [])[-_KEEP_ACTIONS:]
    ]
    return match.group(1) + json.dumps(data, ensure_ascii=False) + match.group(3)


def compress_context(
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: StepContext,
    default_prompt: str,
) -> str:
    """Bỏ thụt lề JSON và thao tác cũ; giữ trọn ủy thác, dữ kiện, `refs` và kết quả thị giác."""
    _ = (snapshot, route, ctx)
    out = _PROGRESS_RE.sub(_shorten_progress, default_prompt)
    out = re.sub(r"\n[ \t]+", "\n", out)
    out = re.sub(r"\n{3,}", "\n\n", out)
    return out if out.strip() and len(out) <= _MAX_CHARS else default_prompt
