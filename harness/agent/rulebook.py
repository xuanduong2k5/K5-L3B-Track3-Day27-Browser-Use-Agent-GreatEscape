"""Đối chiếu hồ sơ với bảng quy chế ($0): trả lựa chọn khi đúng một dòng áp dụng, trả rỗng khi còn nghi ngờ.

Hai kiểu điều kiện được hiểu: khoảng số có đơn vị (năm, cm, %, trang...) và thuộc tính bằng chữ (chất liệu, tình trạng...).
Chỉ dùng ngoại lệ ghi rõ và kiểm được toàn bộ điều kiện. Nếu còn mơ hồ thì nhường cho model.
"""
from __future__ import annotations

import re
import unicodedata

from harness.agent.common import fold

_PROHIBIT_RE = re.compile(r"\b(?:khong duoc|khong dung|cam|tranh|tuyet doi khong)\b")
_HARD_RE = re.compile(r"\b(?:ngoai le|ngoai tru|tru khi|tru|uu tien|bat ke|rieng|con lai|khac|neu)\b")
_EXCEPTION_RE = re.compile(r"^(?:ngoại lệ|riêng)\b\s*:?\s*", re.I)
_REMAINDER_RE = re.compile(r"^(?:cac )?(?:(?:an ban|tai lieu|sach|truong hop|ban in) )?con lai$")
_BAN_RE = re.compile(r"^(?:tuyet doi )?(?:cam(?: su dung| dung)?|khong (?:duoc )?(?:dung|su dung))\s+")
_HEADING_RE = re.compile(r"^quy che bao quan\b|doi chieu truc tiep thong so")  # tiêu đề bảng và lời dẫn chung
_IDENTITY_RE = re.compile(r"^(?:ten|nhan de|tua|phieu|ma)\b")
_NEGATIONS = {"không", "chưa", "chẳng", "phi", "giả"}
_FILLER = set(
    "ấn bản sách cuốn quyển vật phẩm tài liệu có là bằng làm được các những mọi với cho loại thì in và của ở".split()
)
_NUM = r"(\d+(?:[.,]\d+)?)"
_UNIT = r"\s*(%|cm|mm|kg|gram|g|trang|do|tuoi|nam|to|lop)?(?![a-z0-9])"
_A = rf"(nam )?{_NUM}{_UNIT}"
# (mẫu, có cận dưới, gồm cận dưới, có cận trên, gồm cận trên)
_INTERVALS = (
    (rf"tu {_A} (?:den|toi) (?:truoc|duoi) {_A}", 1, 1, 1, 0),
    (rf"tu {_A} (?:den|toi)(?: het)? {_A}", 1, 1, 1, 1),
    (rf"(?:tu )?{_A} (?:tro xuong|tro ve truoc|ve truoc)", 0, 0, 1, 1),
    (rf"(?:khong qua|toi da|den het) {_A}", 0, 0, 1, 1),
    (rf"toi thieu {_A}", 1, 1, 0, 0),
    (rf"(?:tu )?{_A} (?:tro len|tro di|tro ve sau|ve sau)", 1, 1, 0, 0),
    (rf"(?:truoc|duoi|nho hon|it hon|thap hon|mong hon|nhe hon) {_A}", 0, 0, 1, 0),
    (rf"(?:sau|tren|qua|lon hon|nhieu hon|cao hon|day hon|nang hon) {_A}", 1, 0, 0, 0),
    (rf"tu {_A}", 1, 1, 0, 0),
)


def _words(text: str) -> set[str]:
    """Từ còn nguyên dấu: «dó» khác «đỏ», «bìa da» khác «đã»."""
    return set(re.findall(r"\w+", unicodedata.normalize("NFC", text).lower()))


def _number(text: str) -> float:
    if re.fullmatch(r"\d{1,3}\.\d{3}", text):
        return float(text.replace(".", ""))
    return float(text.replace(",", "."))


def dossier_rows(note: str) -> list[tuple[str, str]]:
    """Cặp (thuộc tính, giá trị) ở khối cuối của cận cảnh hồ sơ."""
    blocks = [b for b in re.split(r"\n\s*\n", note.strip()) if b.strip()]
    lines = [ln.strip() for ln in blocks[-1].splitlines() if ln.strip()] if blocks else []
    if len(lines) < 2 or len(lines) % 2:
        return []
    return [(k, v) for k, v in zip(lines[::2], lines[1::2]) if not _IDENTITY_RE.search(fold(k))]


def _interval(condition: str) -> tuple[str, float, bool, float, bool, str] | None:
    """(đơn vị, dưới, gồm dưới, trên, gồm trên, phần chữ còn lại) của một điều kiện số."""
    text = fold(condition)
    for pattern, has_lo, lo_in, has_hi, hi_in in _INTERVALS:
        m = re.search(rf"\b{pattern}", text)
        if not m:
            continue
        g = m.groups()
        units = {("year" if g[i] else g[i + 2] or "") for i in range(0, len(g), 3)}
        if len(g) == 6 and "" in units:
            units.discard("")
        rest = text[: m.start()] + " " + text[m.end():]
        if len(units) != 1 or re.search(r"\d", rest):
            return None
        first, last = _number(g[1]), _number(g[-2])
        lo = first if has_lo else float("-inf")
        hi = last if has_hi else float("inf")
        return units.pop(), lo, bool(lo_in), hi, bool(hi_in), rest
    return None


def _number_checks(conditions: list[str], rows: list[tuple[str, str]]) -> list[bool]:
    """Danh sách rỗng nghĩa là không biết trục đo, khác với đã kiểm và không đạt."""
    parsed = [_interval(c) for c in conditions]
    if any(p is None for p in parsed) or len({p[0] for p in parsed if p}) != 1:
        return []
    unit = parsed[0][0]  # type: ignore[index]
    filler = {fold(w) for w in _FILLER}
    rests = [set(re.findall(r"[a-z]+", p[5])) - filler for p in parsed if p]
    found = []
    for label, value in rows:
        m = re.fullmatch(rf"(?:khoang )?{_A}", fold(value))
        if not m or not unit:
            continue
        names = set(re.findall(r"[a-z]+", fold(label)))
        got = "year" if "nam" in names and re.fullmatch(r"\d{4}", m.group(2)) else m.group(3) or ""
        if got == unit and all(r <= names for r in rests):
            found.append(_number(m.group(2)))
    if len(found) != 1:
        return []
    x = found[0]
    return [
        (x > lo or (lo_in and x == lo)) and (x < hi or (hi_in and x == hi))
        for _, lo, lo_in, hi, hi_in, _r in (p for p in parsed if p)
    ]


def _pick_by_words(conditions: list[str], rows: list[tuple[str, str]]) -> int | None:
    choices = [
        [w for w in (_words(part) - _FILLER for part in re.split(r"\bhoặc\b|\bhay\b|[,/]", c.lower())) if w]
        for c in conditions
    ]
    if any(not c for c in choices):
        return None
    heads = [set().union(*c) for c in choices]
    shared = set.intersection(*heads)
    hits: set[int] = set()
    for i, alternatives in enumerate(choices):
        for words in alternatives:
            key = words - shared
            if not key:
                return None
            for label, value in rows:
                have, name = _words(value), _words(label)
                if (have & _NEGATIONS) - key or not key <= have | name or key <= name:
                    continue
                if shared and not shared & (have | name):
                    continue
                hits.add(i)
    return hits.pop() if len(hits) == 1 else None


def allowed_options(rules: str, options: list[str]) -> list[str]:
    """Lọc lệnh cấm độc lập trước cả khi gửi lựa chọn cho model. Giữ lại điều cấm có điều kiện."""
    banned = set()
    for sentence in re.split(r"\n|(?<=\.)\s", rules):
        line = fold(sentence).rstrip(".!")
        ban = _BAN_RE.match(line)
        if not ban:
            continue
        target = line[ban.end():]
        for option in options:
            if target in (fold(option), fold(option) + " trong dem mua", fold(option) + " trong moi truong hop"):
                banned.add(option)
    return [o for o in options if o not in banned]


def _check_condition(condition: str, rows: list[tuple[str, str]]) -> bool | None:
    """Điều kiện ghép bằng 'và'. Thiếu dữ kiện không phải bằng chứng cho nhánh còn lại."""
    if re.search(r"\b(?:hoac|hay|khong|chua|tru|ngoai)\b|[;/]", fold(condition)):
        return None
    results = []
    for clause in re.split(r"\s+và\s+", condition, flags=re.I):
        if re.search(r"\d", clause):
            checks = _number_checks([clause], rows)
            if not checks:
                return None
            results.extend(checks)
            continue
        words = _words(clause) - _FILLER
        if not words or words & _NEGATIONS:
            return None
        if not any(_words(v) and _words(v) <= words <= _words(k) | _words(v) for k, v in rows):
            return None
        results.append(True)
    return all(results)


def match_rule(dossier: str, rules: str, options: list[str]) -> str:
    """Lựa chọn trong `options` mà dòng quy chế duy nhất áp dụng cho hồ sơ chỉ định; rỗng nếu không chắc."""
    rows = dossier_rows(dossier)
    conditions, picks, banned, priority = [], [], [], []
    remainder = ""
    # Hai phần có thể dùng hai thuộc tính khác nhau. Chỉ tách nếu mỗi
    # câu bên ngoài phần đang xét chỉ định rõ một thao tác thuộc phần kia.
    is_cabinet = bool(options) and all(re.search(r"\b(?:ngan|tu)\b", fold(o)) for o in options)
    for sentence in re.split(r"\n|(?<=\.)\s", rules):
        sentence = sentence.strip()
        exception = _EXCEPTION_RE.match(sentence)
        if exception:
            sentence = sentence[exception.end():]
        text = fold(sentence)
        named = [o for o in options if re.search(rf"(?<!\w){re.escape(fold(o))}(?!\w)", text)]
        if not text or _HEADING_RE.search(text):
            continue
        parts = re.split(r":|,?\s+(?:sử dụng|dùng|bọc bằng|phải|nhận tại)\s", sentence, maxsplit=1, flags=re.I)
        is_default = len(parts) == 2 and _REMAINDER_RE.fullmatch(fold(parts[0]))
        if _HARD_RE.search(fold(parts[1]) if is_default else text):
            return ""
        if _PROHIBIT_RE.search(text):
            banned += named
            continue
        if not named:
            if is_cabinet and re.search(r"\bdung (?:bia|hop|tui|mang)\b", text) and not re.search(r"\b(?:ngan|nhan tai)\b", text):
                continue
            if not is_cabinet and re.search(r"\bnhan tai ngan tu\b", text) and "dung " not in text:
                continue
            return ""
        if len(named) != 1 or len(parts) != 2 or fold(named[0]) in fold(parts[0]) or not parts[0].strip():
            return ""
        if is_default:
            if exception or remainder:
                return ""
            remainder = named[0]
            continue
        if exception:
            if _check_condition(parts[0], rows) is not True:
                return ""
            priority.append(named[0])
            continue
        conditions.append(parts[0])
        picks.append(named[0])
    if priority:
        return priority[0] if len(set(priority)) == 1 and priority[0] not in banned else ""
    if not conditions or not rows:
        return ""
    if remainder or any(re.search(r"\bvà\b", c, re.I) for c in conditions):
        checks = [_check_condition(c, rows) for c in conditions]
        if None in checks or checks.count(True) > 1:
            return ""
        chosen = picks[checks.index(True)] if True in checks else remainder
        return chosen if chosen not in banned else ""
    if len(conditions) < 2:
        return ""
    numeric = [bool(re.search(r"\d", c)) for c in conditions]
    if any(numeric) and not all(numeric):
        return ""
    if all(numeric):
        results = _number_checks(conditions, rows)
        index = results.index(True) if results.count(True) == 1 else None
    else:
        index = _pick_by_words(conditions, rows)
    return "" if index is None or picks[index] in banned else picks[index]
