"""Scoped redaction of Chinese service notes. Offsets refer to the original text."""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Iterator

_TOKENS = {
    "phone": "[电话]",
    "address": "[地址]",
    "owner_name": "[姓名]",
    "vin": "[VIN]",
    "vehicle_id": "[车辆编号]",
    "order_id": "[工单号]",
    "fault_id": "[故障编号]",
}
_IDS = {
    "vehicle_id": r"(?:车辆编号|车辆ID|车辆主键|内部车号|vehicle_id)",
    "order_id": r"(?:工单号|工单编号|工单|订单号|order_id|ticket_id)",
    "fault_id": r"(?:故障编号|事件编号|故障记录号|fault_id)",
}
_TAG = re.compile("|".join(map(re.escape, _TOKENS.values())))
# Translate a single character at a time so that indexing remains valid.
_FOLD = {x: x - 0xFEE0 for x in range(0xFF01, 0xFF5F)}
_FOLD.update(str.maketrans({"　": " ", "–": "-", "‑": "-", "—": "-"}))
_VERSION = re.compile(r"(?:版本(?:号)?|固件|软件|version|build|v)\s*[:=]?\s*$", re.IGNORECASE)
_PHONE = re.compile(r"(?<!\d)(?:(?:\+?86|0086)[ .-]*)?1[3-9](?:[ .-]*[0-9]){9}(?!\d)")
_VIN = re.compile(
    r"(?:(?<![A-Z0-9])|(?<=VIN))[A-HJ-NPR-Z0-9]{17}(?![A-Z0-9])", re.IGNORECASE | re.ASCII
)
_ADDRESS = r"(?:上门地址|地址|交车点|取车点|送车点|交车地点|上门地点)"
_NAME = r"(?:车主姓名|联系人姓名|送修人姓名|姓名|联系人|车主|送修人)"
_CONTACT = r"(?:回访电话|联系电话|联系方式|手机号码?|电话号码?|电话|手机|座机)"
_SEP = r"(?:[ \t]*[:=][ \t]*|[ \t]+|[为是][ \t]*)"
_FIELDS = re.compile(rf"(?P<address>{_ADDRESS}){_SEP}|(?P<owner_name>{_NAME}){_SEP}")
_BREAK = re.compile(rf"[,。;!?、\r\n]|(?:{_NAME}|{_CONTACT}|{_ADDRESS}){_SEP}")
_NARRATIVE = re.compile(r"车机|重启|故障|升级|回访|复查|断电|导航|反馈|黑屏|报错|版本")
_ADDRESS_HINT = re.compile(
    r"(?:街道|小区|大道|[路街巷弄])\s*[0-9一二三四五六七八九十]+\s*[号栋幢楼室]"
)
_TEL_HINT = re.compile(rf"{_CONTACT}{_SEP}[+(\d]")
_VIN_HINT = re.compile(
    r"(?:VIN|车架号|车辆识别代号)\s*[:=]?\s*[A-Z0-9]{4}", re.IGNORECASE | re.ASCII
)
_LANDLINE = re.compile(r"(?<!\d)0\d{2,3}[ -]?\d{3,4}[ -]?\d{4}(?!\d)")
# Unsupported categories are review signals only. This is not format validation.
_REVIEW_HINTS = {
    "email": re.compile(r"[\w.+-]@[\w-]+\.[\w.-]+"),
    "id_card": re.compile(r"(?<!\d)\d{6}(?:19|20)\d{9}[0-9Xx](?!\d)"),
    "plate": re.compile(
        r"[京津冀晋蒙辽吉黑沪苏浙皖闽赣鲁豫鄂湘粤桂琼渝川贵云藏陕甘青宁新]"
        r"[A-Z][ ·-]?[A-Z0-9]{5,6}(?![A-Z0-9])",
        re.IGNORECASE,
    ),
}
_REVIEW = "备注中有无法安全处理的片段，请人工复核"
Span = tuple[int, int, str]


def _view(text: str) -> str:
    # Keep a barrier between adjacent fragments, also on a second redaction pass.
    return _TAG.sub(lambda m: "■" * len(m[0]), text.translate(_FOLD))


def _known_spans(view: str, known: dict[str, str]) -> Iterator[Span]:
    for raw, label in known.items():
        if label not in _TOKENS:
            raise ValueError("备注包含未支持的敏感类别")
        value = raw.strip().translate(_FOLD)
        if not value:
            continue
        flags = re.IGNORECASE | re.ASCII if label == "vin" else 0
        for m in re.finditer(re.escape(value), view, flags):
            left = view[max(0, m.start() - 40) : m.start()]
            right = view[m.end() : m.end() + 1]
            if label in _IDS:
                explicit = re.search(rf"{_IDS[label]}\s*[:=]?\s*$", left, re.IGNORECASE)
                if not explicit:
                    # Short IDs also occur as software versions, times and DTCs.
                    if re.search(r"[a-zA-Z0-9_.-]$", left) or re.match(r"[a-zA-Z0-9_.-]", right):
                        continue
                    if (
                        len(value) < 4
                        and view.strip() != value
                        and (value.isdecimal() or len(value) < 2 or _VERSION.search(left))
                    ):
                        continue
            yield m.start(), m.end(), label


def _spans(view: str, known: dict[str, str]) -> Iterator[Span]:
    yield from _known_spans(view, known)
    for pattern, label in ((_PHONE, "phone"), (_LANDLINE, "phone"), (_VIN, "vin")):
        for m in pattern.finditer(view):
            if _VERSION.search(view[max(0, m.start() - 40) : m.start()]):
                continue
            yield m.start(), m.end(), label
    for field in _FIELDS.finditer(view):
        start = field.end()
        if view.startswith("■", start):
            continue
        end = _BREAK.search(view, start)
        value = view[start : end.start() if end else None].rstrip()
        if not value:
            continue
        label = field.lastgroup
        if _NARRATIVE.search(value) or ":" in value or "■" in value:
            raise ValueError(_REVIEW)
        if label == "owner_name" and not re.fullmatch(r"[\u3400-\u9fff·]{2,6}", value):
            raise ValueError(_REVIEW)
        yield start, start + len(value), label


def _unsafe(text: str) -> bool:
    return any(c not in "\t\r\n" and unicodedata.category(c) in ("Cc", "Cf", "Cs") for c in text)


def residuals(text: str, known: dict[str, str]) -> set[str]:
    """Report suspect classes without returning the evidence itself."""
    view = _view(text)
    hits = {"control"} if _unsafe(text) else set()
    hits.update(label for _, _, label in _known_spans(view, known))
    # Wider separators than the writer, including numbers broken across lines.
    compact = re.sub(r"[\s.()·-]+", "", view)
    if _TEL_HINT.search(view) or any(
        not _VERSION.search(compact[max(0, m.start() - 40) : m.start()])
        for pattern in (_PHONE, _LANDLINE)
        for m in pattern.finditer(compact)
    ):
        hits.add("phone")
    if _VIN_HINT.search(view) or any(
        not _VERSION.search(view[max(0, m.start() - 40) : m.start()]) for m in _VIN.finditer(view)
    ):
        hits.add("vin")
    if _ADDRESS_HINT.search(view):
        hits.add("address")
    if any(
        re.match(r"[\u3400-\u9fff]", view[m.end() :]) and not re.match(_SEP, view[m.end() :])
        for m in re.finditer(_NAME, view)
    ):
        hits.add("owner_name")
    for m in _FIELDS.finditer(view):
        rest = view[m.end() :].lstrip()
        if rest and rest[0] != "■" and not _BREAK.match(rest):
            hits.add(m.lastgroup)
    hits.update(label for label, pattern in _REVIEW_HINTS.items() if pattern.search(view))
    return hits


def redact(text: str, known: dict[str, str]) -> tuple[str, dict[str, int]]:
    """Replace non-overlapping spans. Pause on ambiguous overlap or residue."""
    if _unsafe(text):
        raise ValueError(_REVIEW)
    view = _view(text)
    spans: list[Span] = []
    for start, end, label in sorted(_spans(view, known), key=lambda s: (s[0], -s[1])):
        if spans and start < spans[-1][1]:
            if end > spans[-1][1]:
                raise ValueError(_REVIEW)
            continue
        spans.append((start, end, label))
    counts = Counter(label for _, _, label in spans)
    for start, end, label in reversed(spans):
        text = text[:start] + _TOKENS[label] + text[end:]
    if residuals(text, known):
        raise ValueError(_REVIEW)
    return text, dict(counts)
