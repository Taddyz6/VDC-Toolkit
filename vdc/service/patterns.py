"""Bounded text recognizers, separate from legal decisions and visual models.

These find potentially sensitive strings. They do not establish authenticity.
Patterns operate on a one-code-point-per-character folded view of the note.
"""

import re
from collections.abc import Iterator

CURRENT_DIALOGUE = "cn_dialogue_v2"
DIALOGUES = ("cn_dialogue", CURRENT_DIALOGUE)
CONTEXTUAL = ("cn_context", *DIALOGUES)
PROFILES = ("standard", "cn_extended", *CONTEXTUAL)
VERSION = re.compile(
    r"(?:版本(?:号)?|固件|软件|(?<![a-z0-9_])(?:version|build|v))\s*[:=]?\s*$",
    re.IGNORECASE | re.ASCII,
)
_EXTENSION = r"(?:[ \t]*(?:转(?:分机)?|分机|ext\.?|#)[ \t]*[:=]?[ \t]*[0-9]{1,8}(?!\d))?"
PHONE = re.compile(
    r"(?<!\d)(?:(?:\+?86|0086)[ .-]*)?1[3-9](?:[ .-]*[0-9]){9}(?!\d)" + _EXTENSION, re.IGNORECASE
)
LANDLINE = re.compile(r"(?<!\d)0\d{2,3}[ -]?\d{3,4}[ -]?\d{4}(?!\d)" + _EXTENSION, re.IGNORECASE)
VIN = re.compile(
    r"(?:(?<![A-Z0-9])|(?<=VIN))[A-HJ-NPR-Z0-9]{17}(?![A-Z0-9])", re.IGNORECASE | re.ASCII
)
VIN_LABEL = r"(?:VIN|车架号(?:码)?|车辆识别(?:代号|代码|码))"
_PROVINCE = r"[京津冀晋蒙辽吉黑沪苏浙皖闽赣鲁豫鄂湘粤桂琼渝川贵云藏陕甘青宁新]"
PLATE_LABEL = r"(?:车牌(?:号(?:码)?)?|号牌(?:号码)?|牌照(?:号)?)"
EMAIL_LABEL = r"(?:邮箱|电子邮箱|电子邮件(?:地址)?)"
ID_LABEL = r"(?:身份证|证件)号(?:码)?"
_GAP = r"[ \t·-]{0,3}"
_PLATE = re.compile(
    _PROVINCE
    + _GAP
    + r"[A-Z]"
    + _GAP
    + r"(?:[A-Z0-9]{4}[警学港澳挂领使]|[A-Z0-9]{5,6})(?![A-Z0-9警学港澳挂领使]|[·-][A-Z0-9])",
    re.ASCII | re.IGNORECASE,
)
# “新” is also a province abbreviation. Only disambiguate a lowercase,
# space-separated engineering phrase with a matching word on its left.
# The same view is used to check the note again after replacement.
_PROVINCE_CUE = re.compile(_PROVINCE)
_PLATE_CONTEXT = re.compile(PLATE_LABEL + r"|车号|車牌|車號|號牌|牌號")
_SOFTWARE_TERM = re.compile(
    r"(?<=更)新(?=[ \t]{1,3}(?:schema(?![a-zA-Z0-9_-])|revert[ \t]{1,3}(?:掉|回去|一下)))|"
    r"(?:(?<=最)|(?<=[一这這那][个個]))新"
    r"(?=[ \t]{1,3}(?:feature[ \t]{1,3}(?:flag|branch|toggle|request)"
    r"|commit[ \t]{1,3}(?:message|hash|rebase|diff|log|id))(?![a-zA-Z0-9_-]))"
)


def possible_plate(view: str) -> bool:
    # A labelled partial value can lack a provincial abbreviation.
    return "牌" in view or _PROVINCE_CUE.search(view) is not None


def plate_view(view: str, profile: str) -> str:
    if profile != CURRENT_DIALOGUE or "新" not in view or _PLATE_CONTEXT.search(view):
        return view
    # Replace one character only for the plate recognizer. All other
    # recognizers and the original-value scan continue to see the full note.
    return _SOFTWARE_TERM.sub(" ", view)


_ID = re.compile(r"(?<!\d)[0-9]{6}[ -]?(?:19|20)[0-9]{6}[ -]?[0-9]{3}[0-9Xx](?![0-9a-zA-Z])")
# Keep the whole address. A phone-looking substring inside an email may not be
# removed independently and leave the remainder of the address unflagged.
_EMAIL = re.compile(
    r"(?<![a-z0-9._%+-])(?=[a-z0-9._%+-]{1,64}@)"
    r"[a-z0-9_%+-]+(?:\.[a-z0-9_%+-]+)*@"
    r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.){1,10}[a-z]{2,63}"
    r"(?![a-z0-9_-]|\.[a-z0-9])",
    re.ASCII | re.IGNORECASE,
)
_GROUPED_VIN = re.compile(
    VIN_LABEL
    + r"[ \t]*[:=]?[ \t]*(?P<value>[A-HJ-NPR-Z0-9](?:[ -]?[A-HJ-NPR-Z0-9]){16})(?![A-Z0-9])",
    re.ASCII | re.IGNORECASE,
)
_MOBILE = re.compile(
    r"(?<!\d)(?:(?:\+?86|0086)[ .·-]{0,3})?1[3-9](?:[ .·-]{0,3}[0-9]){9}(?!\d)" + _EXTENSION,
    re.IGNORECASE,
)
_AREA_NUMBER = re.compile(
    r"(?<!\d)\(0[0-9]{2,3}\)[ .-]{0,3}[0-9]{3,4}[ .-]?[0-9]{4}(?!\d)" + _EXTENSION, re.IGNORECASE
)

# Signals for unresolved inputs. The conservative profile stops on these even
# if another match (such as a phone inside an email) would remove part of one.
SIGNALS = {
    "email": re.compile(rf"@|{EMAIL_LABEL}\s*(?:[:=]|为|是)?\s*[A-Za-z0-9_.+-]"),
    "plate": re.compile(
        rf"{_PROVINCE}{_GAP}[A-Z]{_GAP}[A-Z0-9]{{4,}}|{PLATE_LABEL}\s*(?:[:=]|为|是)?\s*"
        rf"(?:{_PROVINCE}[ \t]*[A-Z]|[A-Z0-9][A-Z0-9 .·-]{{2,}})",
        re.ASCII | re.IGNORECASE,
    ),
    "id_card": re.compile(
        r"(?<!\d)[0-9]{6}[ -]?(?:19|20)[0-9]{6}[ -]?[0-9]{3}[0-9Xx]|"
        rf"{ID_LABEL}\s*[:=]?\s*[A-Za-z0-9]{{2,}}"
    ),
    "phone": re.compile(
        r"(?<!\d)\+(?!86)[1-9]\d{0,2}[ .()-]*(?:\d[ .()-]*){4,}|"
        r"(?:电话|手机|座机|热线|联系方式)(?:号码?)?\s*[:=]?\s*"
        r"(?:[零〇一二三四五六七八九幺两\d]{6,}[零〇一二三四五六七八九幺两]|[48]00[ -]?\d{3})"
    ),
}
PARTIAL_PHONE = re.compile(
    r"\[电话\][ \t]*(?:[.#-]|转(?:分机)?|分机|ext\.?)\s*[:=]?\s*\d|"
    r"\+(?!86)[1-9][0-9 .()-]{0,16}\[电话\]",
    re.ASCII | re.IGNORECASE,
)
BASIC = (("cn.mobile", "phone", PHONE), ("cn.landline", "phone", LANDLINE), ("vin", "vin", VIN))
EXTENDED = (
    ("email", "email", _EMAIL),
    ("cn.plate", "plate", _PLATE),
    ("cn.id", "id_card", _ID),
    ("vin.tagged", "vin", _GROUPED_VIN),
    ("cn.mobile.grouped", "phone", _MOBILE),
    ("cn.area", "phone", _AREA_NUMBER),
)


def whole_value(view: str) -> set[str]:
    """Count each format at most once per cell, even when multiple rules overlap."""
    return {
        label
        for _, label, pattern in BASIC + EXTENDED
        if pattern is not _GROUPED_VIN and pattern.fullmatch(view)
    }


_LETTER = re.compile("[a-zA-Z]")
MOBILE_PREFIX = re.compile(r"1[3-9]")
_WIDE_SEPARATOR = re.compile(r"·|[ .-]{2}")
_VIN_CHARS = re.compile(r"[A-Za-z0-9][A-Za-z0-9]{16}")


def possible_vin(view: str) -> bool:
    """Also accept all-numeric VINs. Separated VINs use a separate labelled rule."""
    return len(view) >= 17 and _VIN_CHARS.search(view) is not None


def possible_vin_label(view: str) -> bool:
    return "车架号" in view or "车辆识别" in view or "v" in view or "V" in view


def matches(
    view: str, profile: str, *, known_plate: bool = False
) -> Iterator[tuple[int, int, str, str]]:
    if profile not in PROFILES:
        raise ValueError("未知备注处理规则。")
    # Guard only by characters required by the actual pattern. The independent
    # residual checks also handle numbers with unsupported separators.
    if len(view) < 6:
        return
    mobile = len(view) >= 11 and "1" in view and MOBILE_PREFIX.search(view)
    zero = "0" in view
    if not (mobile or zero or _LETTER.search(view) or len(view) >= 17):
        return
    simple_phones = []
    for rule, label, pattern in BASIC + (EXTENDED if profile != "standard" else ()):
        if pattern is PHONE or pattern is _MOBILE:
            if not mobile:
                continue
            # Both rules accept the same spans unless wider gaps occur.
            # Preserve the two rule IDs and original emission order.
            if pattern is _MOBILE and not _WIDE_SEPARATOR.search(view):
                for start, end in simple_phones:
                    yield start, end, label, rule
                continue
        elif (
            (pattern is LANDLINE and not zero)
            or (pattern is _AREA_NUMBER and not (zero and "(" in view))
            or (pattern is VIN and not possible_vin(view))
            or (pattern is _GROUPED_VIN and not possible_vin_label(view))
            or (pattern is _EMAIL and "@" not in view)
            or (pattern is _ID and not ("19" in view or "20" in view))
        ):
            continue
        # PHONE permits an arbitrary gap after 86. Start at the first
        # mobile prefix only when no earlier country code is possible.
        # Keep the original string for lookbehind and source positions.
        start_at = 0
        if (pattern is PHONE or pattern is _MOBILE) and view.find("86", 0, mobile.start()) < 0:
            start_at = mobile.start()
        scan = plate_view(view, profile) if pattern is _PLATE and not known_plate else view
        for match in pattern.finditer(scan, start_at):
            if label in ("vin", "phone") and VERSION.search(
                view[max(0, match.start() - 40) : match.start()]
            ):
                continue
            start, end = match.span("value") if pattern is _GROUPED_VIN else match.span()
            if pattern is PHONE:
                simple_phones.append((start, end))
            yield start, end, label, rule
