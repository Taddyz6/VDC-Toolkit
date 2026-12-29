"""Scoped redaction of Chinese service notes. Offsets refer to the original text."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterator
from itertools import pairwise

from . import context as chinese_context
from . import dialogue, patterns

_TOKENS = {
    "email": "[邮箱]",
    "plate": "[号牌]",
    "id_card": "[证件号]",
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
_FOLDABLE = re.compile(r"[\uff01-\uff5e　–‑—]")
_VIN_CASE = str.maketrans("abcdefghijklmnopqrstuvwxyz", "ABCDEFGHIJKLMNOPQRSTUVWXYZ")
_VERSION, _VIN, _PHONE, _LANDLINE = (
    patterns.VERSION,
    patterns.VIN,
    patterns.PHONE,
    patterns.LANDLINE,
)
_ADDRESS = r"(?:上门地址|地址|交车点|取车点|送车点|交车地点|上门地点)"
_NAME = r"(?:车主姓名|联系人姓名|送修人姓名|姓名|联系人|车主|送修人)"
_CONTACT = r"(?:回访电话|联系电话|联系方式|手机号码?|电话号码?|电话|手机|座机)"
_ATTRIBUTES = f"{_CONTACT}|{_ADDRESS}|{patterns.EMAIL_LABEL}|{patterns.PLATE_LABEL}|{patterns.ID_LABEL}|{patterns.VIN_LABEL}"
_NAME = rf"{_NAME}(?!的?[ \t]*(?:{_ATTRIBUTES}))"
_SEP = r"(?:[ \t]*[:=][ \t]*|[ \t]+|[为是][ \t]*)"
_OWNER = re.compile(_NAME)
# Necessary substrings shared by all owner and destination labels above.
_FIELD_CUE = re.compile(r"姓名|联系人|车主|送修人|地址|车点|车地点|上门地点")
_FIELDS = re.compile(rf"(?P<address>{_ADDRESS}){_SEP}|(?P<owner_name>{_NAME}){_SEP}")
_BREAK = re.compile(rf"[,。;!?、\r\n]|(?:{_NAME}|{_CONTACT}|{_ADDRESS}){_SEP}")
_NARRATIVE = re.compile(r"车机|重启|故障|升级|回访|复查|断电|导航|反馈|黑屏|报错|版本")
_NAME_HINT = re.compile(
    rf"{_NAME}(?!{_SEP})(?P<value>[\u3400-\u9fff·]{{2,6}}?)(?=$|[^\u3400-\u9fff·]|{_NARRATIVE.pattern})"
)
_UNIT_END = re.compile(r"[号栋幢楼室]")
_ADDRESS_HINT = re.compile(
    r"(?:街道|小区|大道|[路街巷弄])\s*[0-9一二三四五六七八九十]+\s*[号栋幢楼室]"
)
_PHONE_DIGITS = re.compile(r"\d{10}")
_PHONE_GAPS = re.compile(r"[\s.()·-]+")
_TEL_HINT = re.compile(rf"{_CONTACT}{_SEP}(?P<value>[+(\d][\d\s.()·-]*)")
_VIN_HINT = re.compile(
    patterns.VIN_LABEL + r"\s*[:=]?\s*(?P<value>[A-Z0-9][A-Z0-9 -]{1,})", re.IGNORECASE | re.ASCII
)
# At least one of these characters is necessary for the phone, VIN,
# email, plate or ID patterns below. Never skip free-text/known-value
# checks, including Chinese addresses such as 示例路十号.
_FORMAT_CHAR = re.compile(r"[A-Za-z\d@_.+(\-零〇一二三四五六七八九幺两]")
_REVIEW_HINTS = patterns.SIGNALS
_REVIEW = "备注中有无法安全处理的片段，请人工复核"
Span = tuple[int, int, str]


def folded_view(text: str) -> str:
    # Keep a barrier between adjacent fragments, also on a second redaction pass.
    return _barriers(_fold(text))


def _fold(text):
    return text.translate(_FOLD) if _FOLDABLE.search(text) else text


def _barriers(view):
    return _TAG.sub(lambda m: "■" * len(m[0]), view) if "[" in view else view


def _known_spans(view: str, known: dict[str, str]) -> Iterator[Span]:
    for raw, label in known.items():
        if label not in _TOKENS:
            raise ValueError("备注包含未支持的敏感类别")
        value = raw.strip().translate(_FOLD)
        if not value:
            continue
        # Known values are literal. Do not compile a regex (or cache private
        # values in the regex engine) per input cell. Fold only ASCII for VINs
        # to preserve original offsets even next to non-ASCII case expansions.
        text = view
        if label == "vin":
            text, value = view.translate(_VIN_CASE), value.translate(_VIN_CASE)
        end = 0
        while (start := text.find(value, end)) >= 0:
            end = start + len(value)
            if label in _IDS:
                left = view[max(0, start - 40) : start]
                right = view[end : end + 1]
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
            yield start, end, label


def _masked_question(text, view, field):
    # Don't turn a question into a statement, or treat its remaining 不是 as
    # an unmasked address. Only accept our exact token at a field boundary.
    start = field.end() - 1
    phrase = "是不是[地址]"
    end = start + len(phrase)
    return (
        field.lastgroup == "address"
        and text.startswith(phrase, start)
        and (end == len(view) or _BREAK.match(view, end))
    )


# A complete interrogative supplies no place value. Never exempt a prefix
# of a place ("哪里路12号") or a literal supplied in an explicit address field.
# A closing quote sometimes joins two questions. Require a complete
# generic question on both sides before treating the second one as prose.
_NEARBY_QUERY = (
    r"[》」”][ \t]{0,2}(?:附近|周围|周边|旁边)(?:还)?(?:有没有|有什么|有哪些)"
    r"(?:其[他它]的?|别的)?(?:停车场|充电站|加油站|维修点|服务站|餐厅|酒店|景点|车站)[呢吗]?\?"
)
_PLACE_QUERY = re.compile(
    rf"(?:在?哪(?:里|裡|儿|兒)?|什么|什麼|啥|多少)[呀啊吗嗎呢]?[ \t]{{0,3}}(?=$|[?,。!;\n\r]|{_NEARBY_QUERY})"
    r"|(?:和|及)(?:联系|聯繫)?(?:电话|電話|手机|手機)是[ \t]{0,2}(?=\?)"
)


def _asks_for_place(view, field, profile):
    return (
        profile == patterns.CURRENT_DIALOGUE
        and field.lastgroup == "address"
        and view[field.start() : field.end()].rstrip(" \t").endswith("是")
        and _PLACE_QUERY.match(view, field.end()) is not None
    )


def _tagged(view: str, text: str, profile: str):
    if not _FIELD_CUE.search(view):
        return
    for field in _FIELDS.finditer(view):
        start = field.end()
        if (
            view.startswith("■", start)
            or (profile in patterns.DIALOGUES and _masked_question(text, view, field))
            or _asks_for_place(view, field, profile)
        ):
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
        yield start, start + len(value), label, "field." + label


def _unsafe(text: str) -> bool:
    return not text.isprintable() and any(
        c not in "\t\r\n" and unicodedata.category(c) in ("Cc", "Cf", "Cs") for c in text
    )


def _phone_matches(compact: str) -> Iterator[re.Match]:
    if len(compact) < 10 or not _PHONE_DIGITS.search(compact):
        return
    for pattern in (_PHONE, _LANDLINE):
        if pattern is _PHONE and not patterns.MOBILE_PREFIX.search(compact):
            continue
        if pattern is _LANDLINE and "0" not in compact:
            continue
        for match in pattern.finditer(compact):
            if not _VERSION.search(compact[max(0, match.start() - 40) : match.start()]):
                yield match


def _review_ranges(view: str) -> Iterator[tuple[int, int, int, str]]:
    """Yield context start, value start, value end and class in original offsets."""
    # Project the residual scanner's compact phone numbers back onto original
    # characters. Masking just a separator must not split an otherwise intact number.
    positions = [i for i, char in enumerate(view) if not _PHONE_GAPS.fullmatch(char)]
    for match in _phone_matches("".join(view[i] for i in positions)):
        start = positions[match.start()]
        yield start, start, positions[match.end() - 1] + 1, "phone"
    for pattern, label in ((_TEL_HINT, "phone"), (_VIN_HINT, "vin"), (_NAME_HINT, "owner_name")):
        for match in pattern.finditer(view):
            start = match.start("value")
            end = start + len(match["value"].rstrip(" .·-\r\n\t"))
            yield match.start(), start, end, label
    for match in _ADDRESS_HINT.finditer(view):
        yield match.start(), match.start(), match.end(), "address"


def residuals(text: str, known: dict[str, str], *, profile: str = "standard") -> set[str]:
    """Report suspect classes without returning the evidence itself."""
    plain = _fold(text)
    hits = _residuals(plain, _barriers(plain), known, profile)
    if _unsafe(text):
        hits.add("control")
    return hits


def _has_contact_label(view):
    # Necessary substrings for both _CONTACT and SIGNALS["phone"]. The
    # standalone international form has its own plus sign check below.
    return "机" in view or "电" in view or "热线" in view or "联系方式" in view


def _review_labels(view, profile):
    for label, pattern in _REVIEW_HINTS.items():
        if label == "email" and "@" not in view and "邮" not in view:
            continue
        if label == "id_card" and "19" not in view and "20" not in view and "证" not in view:
            continue
        if label == "phone" and "+" not in view and not _has_contact_label(view):
            continue
        if label == "plate" and not patterns.possible_plate(view):
            continue
        if pattern.search(patterns.plate_view(view, profile) if label == "plate" else view):
            yield label


def _format_residuals(text, view, hits, profile):
    # Wider separators than the writer, including numbers broken across lines.
    if (
        (_has_contact_label(view) and _TEL_HINT.search(view))
        or ("[电话]" in text and patterns.PARTIAL_PHONE.search(text))
        or (("0" in view or "1" in view) and any(_phone_matches(_PHONE_GAPS.sub("", view))))
    ):
        hits.add("phone")
    if (patterns.possible_vin_label(view) and _VIN_HINT.search(view)) or (
        patterns.possible_vin(view)
        and any(
            not _VERSION.search(view[max(0, m.start() - 40) : m.start()])
            for m in _VIN.finditer(view)
        )
    ):
        hits.add("vin")
    hits.update(_review_labels(view, profile))


def _residuals(text, view, known, profile):
    hits = {label for _, _, label in _known_spans(view, known)} if known else set()
    if _FORMAT_CHAR.search(view):
        _format_residuals(
            text, view, hits, "standard" if known and "plate" in known.values() else profile
        )
    if _UNIT_END.search(view) and _ADDRESS_HINT.search(view):
        hits.add("address")
    if not _FIELD_CUE.search(view):
        return hits
    if any(
        re.match(r"[\u3400-\u9fff]", view[m.end() :]) and not re.match(_SEP, view[m.end() :])
        for m in _OWNER.finditer(view)
    ):
        hits.add("owner_name")
    for m in _FIELDS.finditer(view):
        rest = view[m.end() :].lstrip()
        if (
            rest
            and rest[0] != "■"
            and not _BREAK.match(rest)
            and not _masked_question(text, view, m)
            and not _asks_for_place(view, m, profile)
        ):
            hits.add(m.lastgroup)
    return hits


def _winners(candidates):
    # Preserve the longest outer entity when it contains a shorter match.
    winners = {}
    last_end = 0
    for start, end, label, rule in sorted(candidates, key=lambda s: (s[0], -s[1])):
        if start < last_end:
            if end > last_end:
                raise ValueError(_REVIEW)
            continue
        winners[(start, end, label)] = rule
        last_end = end
    return winners


def _replace(text, spans):
    parts = []
    pos = 0
    for start, end, label in spans:
        parts.extend((text[pos:start], _TOKENS[label]))
        pos = end
    parts.append(text[pos:])
    return "".join(parts)


def _render(text, view, known, methods, manual, contextual, profile):
    if manual:
        # An exact reviewer annotation of a contextual match keeps its provenance.
        for span, rule in list(methods.items()):
            if rule.startswith(("context.", "dialogue.")) and span in manual:
                del methods[span]
    spans = list(methods)
    if manual:
        # Additions may not disguise a malformed or unrecognized entity.
        if any(_review_labels(view, profile)) and any(
            _review_labels(folded_view(_replace(text, spans)), profile)
        ):
            raise ValueError(_REVIEW)
        for start, end, label in manual:
            if label not in _TOKENS or not 0 <= start < end <= len(text) or "■" in view[start:end]:
                raise ValueError(_REVIEW)
            if not any(c.isalnum() for c in view[start:end]):
                raise ValueError(_REVIEW)
        for context, left, right, expected in _review_ranges(view):
            for start, end, label in manual:
                if (
                    start < right
                    and end > context
                    and (label != expected or start > left or end < right)
                ):
                    raise ValueError(_REVIEW)
        spans.extend(manual)
        spans.sort()
        if any(right[0] < left[1] for left, right in pairwise(spans)):
            raise ValueError(_REVIEW)
    output = _replace(text, spans) if spans else text
    # Without replacements the original view is already folded. Existing
    # tokens still need their literal form for the partial-phone check.
    plain = _fold(output) if spans or "■" in view else view
    result = _barriers(plain) if spans else view
    # The input was already checked for control characters. Our replacements
    # contain only printable characters, so a second control scan is redundant.
    if _residuals(plain, result, known, profile) or (
        contextual and chinese_context.needs_review(result)
    ):
        raise ValueError(_REVIEW)
    return output, spans


def redact(
    text: str,
    known: dict[str, str],
    *,
    manual: list[Span] | None = None,
    profile: str = "standard",
    rules: list[str] | None = None,
    evidence: list[dict] | None = None,
) -> tuple[str, dict[str, int]]:
    """Apply additions bound to this note by preflight, without changing automatic matches."""
    if _unsafe(text):
        raise ValueError(_REVIEW)
    view = folded_view(text)
    contextual = profile in patterns.CONTEXTUAL
    if contextual and chinese_context.outside_scope(view, profile=profile):
        raise ValueError("备注包含当前工单规则不支持的证件或支付账号，请移除该列或核对来源。")
    if profile == "standard" and any(pattern.search(view) for pattern in _REVIEW_HINTS.values()):
        raise ValueError(_REVIEW)
    # Recognize each format once. Reuse these offsets across successive
    # policies, but preserve all earlier refusal and manual-correction checks.
    known_plate = bool(known) and "plate" in known.values()
    signals = list(patterns.matches(view, profile, known_plate=known_plate))
    direct = (
        [(*span, "known") for span in _known_spans(view, known)] + signals if known else signals
    )
    tagged = list(_tagged(view, text, profile))
    hints = list(chinese_context.matches(view, signals)) if contextual else []
    candidates = direct + hints + tagged
    methods = _winners(candidates) if candidates else {}
    if hints and any(rule.startswith("context.") for rule in methods.values()):
        _render(text, view, known, _winners(direct + tagged), manual, False, profile)
    output, spans = _render(text, view, known, methods, manual, contextual, profile)
    if profile in patterns.DIALOGUES:
        refined = dialogue.additions(
            view, signals, tagged, hints, extended=profile == patterns.CURRENT_DIALOGUE, known=known
        )
        if refined is not None:
            updated = _winners(direct + refined)
            if updated != methods:
                methods = updated
                output, spans = _render(text, view, known, methods, manual, True, profile)
    # Most notes have zero or one hit. Never cache message text across calls.
    counts = {}
    if not spans:
        return output, counts
    for _, _, label in spans:
        counts[label] = counts.get(label, 0) + 1
    if rules is not None:
        rules.extend(methods.get(span, "manual") for span in spans)
    if evidence is not None:
        additions = set(manual or ())
        evidence.extend(
            {
                "start": start,
                "end": end,
                "label": label,
                "origin": "manual" if (start, end, label) in additions else "auto",
            }
            for start, end, label in spans
        )
    return output, counts
