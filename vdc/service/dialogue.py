"""Extra cues for the dialogue profile. Only original, local character offsets.

A script change, a plausible surname or a village name alone is insufficient.
Match a short grammatical link to a separate contact, role or destination.
"""

import re
from bisect import bisect_left

from . import speakers
from .context import NAME_PATTERN

_ASCII = re.ASCII | re.IGNORECASE
_HAN = r"[\u3400-\u9fff]"
_BOUNDARY = r"(?<![A-Za-z0-9_\u3400-\u9fff])"
_SPACE = r"[ \t]{0,4}"
_SEPARATOR = r"[ \t,:=，、\-]{0,5}"
_REQUEST = re.compile(
    rf"(?:(?<![a-z0-9_])(?:contact|reach|call|notify|text|ping|e-?mail|cc|bcc)(?![a-z0-9_])"
    rf"|抄送|转发给|发给|请通知|请联系|请致电|寄给|收件人|收货人|联系人|回访人)"
    rf"{_SPACE}(?:一下|给|至|to\b)?{_SEPARATOR}(?P<name>{NAME_PATTERN}?)"
    rf"(?=$|[^\u3400-\u9fff]|的|手机|电话|邮箱|邮件|联系|电子邮箱)",
    _ASCII,
)
_CONTACT = (
    r"(?:contact(?:[ \t_-]{0,3}(?:info(?:rmation)?|details?))?|phone|mobile|tel(?:ephone)?|"
    r"e-?mail|cell|联系方式|电话|手机|邮箱|邮件地址|电子邮箱|联系号码|联系电话)"
    r"(?:[ \t]{0,2}(?:no\.?|number|号码?|是|为))?"
)
_BRIDGE = re.compile(rf"{_SEPARATOR}(?:的?{_SPACE}(?:at|via|{_CONTACT})){_SEPARATOR}", _ASCII)
_POSSESSIVE = re.compile(
    rf"(?:{_BOUNDARY}|这是|请确认|请核对|报修人|咨询人)(?P<name>{NAME_PATTERN}){_SPACE}的{_SPACE}{_CONTACT}{_SEPARATOR}",
    _ASCII,
)
_OWNED_BY = re.compile(
    rf"{_SEPARATOR}(?:(?:是|就是){_SPACE}(?P<owner>{NAME_PATTERN})的"
    rf"|(?:属于|归属人是|机主是){_SPACE}(?P<holder>{NAME_PATTERN}))"
    r"(?=$|[ \t,\r\n。!?;、~…]|手机|电话|邮箱|号码|联系方式)"
)
# Explicit delivery/location wording + a numbered destination. Don't consume
# a stop number, lane, version or a later field. Keep all unit suffixes.
_NUMBER = r"[0-9一二三四五六七八九十百千零〇两]{1,6}"
_UNIT = r"(?:[A-Za-z0-9一二三四五六七八九十零〇两\-]{1,8}(?:号楼|单元|楼|栋|幢|室|层|座))"
_PLACE = (
    rf"(?P<place>{_HAN}{{1,24}}(?:村|屯|庄|小区|社区|花园|新村|苑)"
    rf"(?:{_NUMBER}(?:组|队))?(?:{_NUMBER}号(?:附{_NUMBER}号)?(?:楼)?(?:{_UNIT}){{0,4}}|(?:{_UNIT}){{1,4}}))"
    r"(?=$|[ \t,;。!?\r\n、~…]|收件|电话|联系|手机)"
)
_DESTINATION = re.compile(
    rf"(?:地址|交车点|取车点|送车点|住址|住在|家住|住处|家在|寄到|寄至|送到|送至|发往|发到|投递至|上门地点)"
    rf"[ \t:=是为在]{{0,4}}{_PLACE}"
)
_LOCATED = re.compile(
    rf"{_BOUNDARY}(?P<name>{NAME_PATTERN}){_SPACE}(?:在|住在|家在){_SPACE}{_PLACE}"
)
_DIRECT = re.compile(_SEPARATOR)
_AFTER_PLACE = re.compile(r"[ \t]{1,4}(?:手机|电话|联系电话|邮箱)")


# A field may consume a trailing question or a simple pickup instruction.
# Never return an arbitrary, previously redacted narrative to the output.
_CONFIRM = re.compile(
    rf"(?:{_NUMBER}(?:号|室)|[0-9]{{1,3}}-[0-9]{{1,3}}-[0-9]{{2,5}})"
    r"(?P<suffix>[ \t]{0,3}(?:对吧|对吗|是吧|是吗|没错吧|没错吗)"
    r"|[ \t]{1,3}(?:今[天晚]|明[天早晚]|周[一二三四五六日末])(?:再)?"
    r"(?:去|来|过去|过来|到店|上门)(?:取车|提车|交车|看车|送车|送货|取件|接车))$"
)
_NAMED_TITLE = re.compile(rf"(?P<name>{NAME_PATTERN})(?:先生|女士|师傅|老师)")


def _refine_fields(view, tagged, extra, signals):
    """Split '地址：…村17号 电话…' only with proof of both complete values.

    The field scanner otherwise absorbs the contact label. No known value,
    unresolved tail or manual addition can be trimmed by this refinement.
    """
    addresses = {i: j for i, j, kind, _ in extra if kind == "address"}
    contacts = {(i, j) for i, j, kind, _ in signals if kind in {"phone", "email"}}
    for i, j, label, rule in tagged:
        if label == "address" and i in addresses and addresses[i] < j:
            match = _AFTER_PLACE.match(view, addresses[i], j)
            if match and (match.end(), j) in contacts:
                continue
        if label == "address":
            suffix = _CONFIRM.search(view, i, j)
            if suffix and suffix.start() > i:
                j = suffix.start("suffix")
                rule = "dialogue.address"
        elif label == "owner_name":
            match = _NAMED_TITLE.fullmatch(view, i, j)
            if match and speakers.possible(match["name"]):
                j = match.end("name")
                rule = "dialogue.owner_name"
        yield i, j, label, rule


def additions(view, signals, tagged, hints):
    """Refine only contextual suggestions after the previous policy has passed."""
    extra = list(matches(view, signals))
    fields = list(_refine_fields(view, tagged, extra, signals)) if tagged else tagged
    filtered = speakers.filter_context(view, hints) if hints else hints
    if extra or fields != tagged or filtered != hints:
        return filtered + fields + extra
    return None


def _person(m, key="name"):
    name = m[key]
    if speakers.possible(name):
        yield *m.span(key), "owner_name", "dialogue.owner_name"


def matches(view, signals):
    """Yield extra candidates only. The caller separately verifies prior holds."""
    contacts = sorted({(i, j) for i, j, kind, _ in signals if kind in {"phone", "email"}})

    def followed_by_contact(end, *, direct=False):
        pos = bisect_left(contacts, (end,))
        if pos == len(contacts):
            return False
        start = contacts[pos][0]
        if start - end > 40:
            return False
        gap = view[end:start]
        return _BRIDGE.fullmatch(gap) or (direct and _DIRECT.fullmatch(gap))

    if "号" in view or "室" in view or "栋" in view or "楼" in view:
        for m in _DESTINATION.finditer(view):
            yield *m.span("place"), "address", "dialogue.address"
        if contacts:
            for m in _LOCATED.finditer(view):
                if followed_by_contact(m.end(), direct=True):
                    yield *m.span("place"), "address", "dialogue.address"
                    yield from _person(m)

    yield from speakers.matches(view)
    if not contacts:
        return
    for m in _REQUEST.finditer(view):
        if followed_by_contact(m.end(), direct=True):
            yield from _person(m)
    for m in _POSSESSIVE.finditer(view):
        if followed_by_contact(m.end(), direct=True):
            yield from _person(m)
    for _, end in contacts:
        match = _OWNED_BY.match(view, end)
        if match:
            yield from _person(match, "owner" if match["owner"] else "holder")
