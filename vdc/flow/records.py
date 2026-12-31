"""Scan all supported text cells, then apply user decisions to immutable source offsets."""

from __future__ import annotations

import re
import secrets
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

from ..files import file_digest
from ..service import patterns, protection
from ..service.catalog import LABELS
from ..service.classify import classify, header_category, is_vin_format, resolve_keys
from ..service.redact import folded_view, redact, residuals
from ..service.schema import KEYS, PRIVATE
from .errors import FlowError
from .tables import Table, header_hint, load

_SENSITIVE = KEYS | PRIVATE | {"order_id", "fault_id"}
_ORDINARY = {"plain", "model", "version", "fault_code", "elapsed_seconds"}
_AXES = {"latitude": 90, "longitude": 180}
_NAMES = {
    **LABELS,
    "latitude": "纬度",
    "longitude": "经度",
    "note": "自由文本",
    "plain": "一般字段",
    "unknown": "待确定",
    "owner_name": "姓名",
    "phone": "电话",
}
_MASK = {**_NAMES, "vin": "VIN", "plate": "号牌", "id_card": "证件号", "unknown": "已遮盖"}
_POSITION = re.compile(r"[+-]?[0-9]{1,3}(?:\.[0-9]{1,18})?")
_PREFIX = {"vin": "V", "order_id": "W", "vehicle_id": "I", "fault_id": "F"}


@dataclass(frozen=True)
class Target:
    label: str
    restricted: bool
    # Cell id and half-open source offsets. End=None denotes the whole original value.
    spans: list[tuple[int, int, int | None]]


@dataclass(repr=False)
class Plan:
    source: Table
    targets: list[Target] = field(default_factory=list)
    vins: set[str] = field(default_factory=set)
    subjects: set[str] = field(default_factory=set)
    # Private proof for this render only. Neither original strings nor the
    # residual-check index enter the public labels or the result summary.
    proof: tuple | None = None

    @property
    def rows(self):
        return self.source.rows

    @property
    def vin_count(self):
        return len(self.vins)

    @property
    def subject_count(self):
        return len(self.subjects)


def metrics(plans):
    """Observable unique VINs and domestic ID numbers only. No extrapolation to people."""
    vins, subjects = set(), set()
    rows = 0
    for plan in plans:
        rows += plan.rows
        vins.update(plan.vins)
        subjects.update(plan.subjects)
    return {"rows": rows, "vin_count": len(vins), "subject_count": len(subjects)}


def _coordinate(raw, label):
    return _POSITION.fullmatch(raw) and abs(Decimal(raw)) <= _AXES[label]


def _classify(header, values):
    result = classify(header, "", values, kind="vehicles")
    if result["label"]:
        return result["label"], result["reason"], "high"
    if header_category(header):
        return "unknown", result["reason"], "low"
    extra = header_hint(header)
    if extra in _AXES:
        if all(_coordinate(value, extra) for value in values):
            return extra, "坐标字段名和全部非空值范围一致", "high"
        return "unknown", "坐标值格式或范围异常，请核对整列", "low"
    if extra:
        return extra, "字段名命中扩展词典", "medium"
    first = patterns.whole_value(folded_view(values[0]))
    if (
        len(first) == 1
        and "vin" not in first
        and all(patterns.whole_value(folded_view(value)) == first for value in values[1:])
    ):
        return next(iter(first)), "整列非空值均命中同一敏感格式", "medium"
    return "unknown", result["reason"], "low"


def _normal_key(label, raw):
    value = raw.strip()
    if label in {"phone", "plate", "vin", "id_card"}:
        value = unicodedata.normalize("NFKC", value)
    if label == "phone":
        value = re.sub(r"[ .·()-]", "", value)
        value = re.sub(r"^(?:\+?86|0086)(?=1[3-9][0-9]{9}$)", "", value)
    if label in ("plate", "vin", "id_card"):
        value = re.sub(r"[ ·-]", "", value).upper()
    return value


def _collect(plan, target):
    if target.label not in ("vin", "id_card"):
        return
    for index, start, end in target.spans:
        raw = str(plan.source.values[index])[start:end]
        value = _normal_key(target.label, raw)
        if target.label == "vin" and is_vin_format(value):
            plan.vins.add(value)
        if target.label == "id_card" and "id_card" in patterns.whole_value(value):
            plan.subjects.add(value)


def _fields(source):
    """Attach direct evidence per record. Never pool a name across unrelated rows."""
    columns = []
    known = defaultdict(dict)
    # A neutral vehicle_id can be disambiguated by a complete, unique match
    # to a defined key domain in this same upload, never by its length alone.
    vins, internal = set(), set()
    for column in source.fields.values():
        hint = header_category(column.header)
        if hint in KEYS and column.cells:
            values = [str(source.values[i]).strip() for i in column.cells]
            if hint == "vin" and all(map(is_vin_format, values)):
                vins.update(v.upper() for v in values)
            elif hint == "vehicle_id":
                internal.update(values)
    for column in source.fields.values():
        if not column.cells:
            continue
        values = [str(source.values[i]).strip() for i in column.cells]
        label, reason, confidence = _classify(column.header, values)
        if label == "unknown" and header_category(column.header) == "vehicle_key":
            match = resolve_keys(values, vins, internal)
            if match:
                label, reason, confidence = match, "全部非空值唯一匹配文件内已定义的车辆键", "high"
        if label in _SENSITIVE:
            for i, value in zip(column.cells, values, strict=True):
                if 2 <= len(value) <= 128:
                    row = known[source.locations[i]]
                    if len(row) < 256:
                        row[value] = label
        columns.append((column, label, reason, confidence))
    return columns, known


def _scan_text(source, cells, known):
    groups = defaultdict(list)
    remainder = []
    for index in cells:
        text = str(source.values[index])
        evidence = []
        try:
            redact(
                text,
                known.get(source.locations[index], {}),
                profile=patterns.CURRENT_DIALOGUE,
                evidence=evidence,
            )
        except ValueError:
            groups["unknown"].append((index, 0, None))
            continue
        if not evidence:
            groups["note"].append((index, 0, None))
        cursor = 0
        for hit in sorted(evidence, key=lambda hit: hit["start"]):
            groups[hit["label"]].append((index, hit["start"], hit["end"]))
            if any(ch.isalnum() for ch in text[cursor : hit["start"]]):
                remainder.append((index, cursor, hit["start"]))
            cursor = hit["end"]
        if evidence and any(ch.isalnum() for ch in text[cursor:]):
            remainder.append((index, cursor, len(text)))
    if remainder:
        groups["note"].extend(remainder)
    return groups


def scan(path: Path):
    source = load(path)
    plan = Plan(source)
    items = []
    columns, known = _fields(source)

    def add(name, label, reason, confidence, restricted, spans):
        target = Target(label, restricted, spans)
        _collect(plan, target)
        plan.targets.append(target)
        items.append(
            {
                "name": name,
                "label": label,
                "count": len(spans),
                "reason": reason,
                "confidence": confidence,
                "restricted": restricted,
            }
        )

    for column, label, reason, confidence in columns:
        name = column.position
        hint = header_hint(column.header)
        if hint and source.suffix != ".txt":
            name += " · " + _NAMES.get(hint, "车辆标识")
        if label in _SENSITIVE or label in _AXES:
            add(name, label, reason, confidence, True, [(i, 0, None) for i in column.cells])
            continue
        groups = _scan_text(source, column.cells, known)
        if label != "note":
            flagged = set(groups) - {"note"}
            restricted = bool(flagged) or hint in {"vin", "vehicle_key", *_AXES}
            if flagged and hint != "vehicle_key":
                label, reason, confidence = (
                    "unknown",
                    "字段定义和内容证据不一致，需按整列保护",
                    "low",
                )
            add(name, label, reason, confidence, restricted, [(i, 0, None) for i in column.cells])
            continue
        for category, spans in groups.items():
            if category == "unknown":
                add(
                    name + " · 待核实",
                    category,
                    "存在未能安全定位的片段，请确认类别或整格处理",
                    "low",
                    True,
                    spans,
                )
            elif category == "note":
                add(
                    name + " · 其余文本",
                    category,
                    "未命中的整行或剩余片段默认保留。发现原值残留时，可在此替换或置空",
                    "medium",
                    False,
                    spans,
                )
            else:
                index, start, end = spans[0]
                where = f"首处第 {start + 1} 至 {end} 字"
                if source.suffix == ".txt":
                    where = f"第 {source.locations[index]} 行 · " + where
                elif source.suffix == ".csv":
                    where = f"第 {source.locations[index] + 1} 行 · " + where
                add(
                    name + " · " + where,
                    category,
                    "根据格式、上下文及同一记录的已知值定位，仅处理命中片段",
                    "medium",
                    True,
                    spans,
                )
    return plan, items


def _validate(target, choice):
    label = choice.get("label")
    action = choice.get("action")
    if label not in _NAMES or label.endswith("_alias"):
        raise FlowError("不支持该数据类别。")
    if action in ("mask", "clear", "alias"):
        return
    if not target.restricted:
        if action == "keep" and label in _ORDINARY:
            return
        if action == "redact" and label == "note":
            return
    if action == "generalize" and target.label == label and (label in _AXES or label == "version"):
        return
    raise FlowError("原始扫描证据与处理方式不相符，请重新确认标签。")


def _convert(value, choice, aliases):
    label, action = choice["label"], choice["action"]
    if action == "keep":
        return value
    if action == "clear":
        return None
    text = str(value)
    if action == "mask":
        return "[" + _MASK[label] + "]"
    if action == "alias":
        key = (label, _normal_key(label, text))
        if key not in aliases:
            aliases[key] = _PREFIX.get(label, "P") + "-" + secrets.token_hex(12)
        return aliases[key]
    if action == "generalize":
        raw = text.strip()
        if label == "version":
            try:
                return protection.version(raw, {"version": "minor"})
            except ValueError:
                raise FlowError("版本泛化需完整三段版本号，请改用其他策略。") from None
        if not _coordinate(raw, label):
            raise FlowError("坐标格式不支持泛化，请改用替换或置空。")
        rounded = Decimal(raw).quantize(Decimal("0.01"))
        return str(rounded) if isinstance(value, str) else float(rounded)
    try:
        output = redact(text, {}, profile=patterns.CURRENT_DIALOGUE)[0]
        return value if output == text else output
    except ValueError:
        raise FlowError("仍存在未安全处理的文本，请选择替换或置空。") from None


def apply(opaque: Plan, choices: list[dict], aliases: dict, target: Path):
    """Apply whole-cell and fragment policies independently. Never mutate source offsets."""
    if target.is_symlink():
        raise FlowError("请使用独立的常规文件保存副本。")
    if len(opaque.targets) != len(choices):
        raise FlowError("处理项不完整，请重新扫描。")
    source = opaque.source
    opaque.proof = None
    values = source.values.copy()
    edits = defaultdict(list)
    retained = []
    for ordinal, (hit, choice) in enumerate(zip(opaque.targets, choices, strict=True)):
        _validate(hit, choice)
        for index, start, end in hit.spans:
            value = source.values[index]
            if end is None:
                values[index] = _convert(value, choice, aliases)
                if choice["action"] in ("keep", "redact"):
                    retained.append((index, ordinal, str(values[index])))
            else:
                fragment = str(value)[start:end]
                # An already-scanned remainder can contain isolated context such
                # as "电话：" once the corresponding number has been separated.
                plain = choice["action"] in ("keep", "redact")
                replacement = fragment if plain else (_convert(fragment, choice, aliases) or "")
                edits[index].append((start, end, replacement, ordinal if plain else None))
    for index, patches in edits.items():
        parts = []
        exposed = []
        kept = None
        original = str(source.values[index])
        cursor = 0
        for start, end, replacement, visible in sorted(patches):
            parts.extend([original[cursor:start], replacement])
            exposed.append(original[cursor:start])
            if visible is not None:
                exposed.append(replacement)
                kept = visible
            elif replacement:
                # Generated masks and aliases are never evidence of a leaked value.
                exposed.append("\0")
            cursor = end
        parts.append(original[cursor:])
        values[index] = "".join(parts)
        if kept is not None:
            exposed.append(original[cursor:])
            retained.append((index, kept, "".join(exposed)))
    if source.suffix == ".txt" and len(values) > 1:
        joined = "\n".join(value or "" for value in values)
        if "phone" in residuals(joined, {}, profile=patterns.CURRENT_DIALOGUE):
            raise FlowError("跨行文本仍有疑似电话，请对相关行整体替换或置空后重试。")
    source.write(values, target)
    opaque.proof = (file_digest(target), _policies(choices), retained)


def _policies(choices):
    return tuple((choice["label"], choice["action"]) for choice in choices)


_REFERENCE = re.compile(
    r"(?:工单号?|车辆编号|内部车号|车辆id|故障编号|事件编号|车号)\s*[:=]?\s*([a-z0-9_-]+)"
)
_COMPACT = re.compile(r"[ \t.·()-]")
_DEGREES = re.compile(r"(?<![.0-9])[+-]?[0-9]{1,3}\.[0-9]{3,18}(?![.0-9])")


def _literal(text):
    return unicodedata.normalize("NFKC", text).strip().casefold()


class _Known:
    """Batch-local terms. No regex compilation or persistent cache of private values."""

    def __init__(self):
        self.terms = set()
        self.widths = defaultdict(set)
        self.short = set()
        self.single = set()
        self.degrees = set()
        self.compact = False

    def add(self, label, text):
        value = _literal(text)
        if not value:
            return
        if label in _AXES:
            if _DEGREES.fullmatch(value):
                self.degrees.add(Decimal(value))
            return
        if label in {"vehicle_id", "order_id", "fault_id"} and (
            len(value) < 5 or value.isdecimal()
        ):
            # Unqualified short keys also occur as elapsed seconds, versions and DTCs.
            self.short.add(value)
            # Distinctive mixed IDs (e.g. A003) can also stand alone in prose.
            mixed = (
                len(value) >= 3
                and any(ch.isdecimal() for ch in value)
                and any(ch.isalpha() for ch in value)
            )
            if not mixed and len(value) < 7:
                return
        if len(value) == 1:
            if label == "owner_name" and value.isalpha():
                self.single.add(value)
            return
        if value.isdecimal() and len(value) < 5:
            return
        if label == "owner_name" and any("\u3400" <= ch <= "\u9fff" for ch in value):
            self.compact = True
            value = "".join(value.split())
        if label in {"vin", "plate", "id_card", "phone"}:
            self.compact = True
            value = _normal_key(label, value).casefold()
            if len(value) < 2:
                return
        self.terms.add(value)
        self.widths[value[:2]].add(len(value))

    def _contains(self, text):
        if text in self.terms:
            return True
        for start in range(len(text) - 1):
            for size in self.widths.get(text[start : start + 2], ()):
                end = start + size
                if end > len(text):
                    continue
                candidate = text[start:end]
                if candidate not in self.terms:
                    continue
                # Do not match an English name or short number inside an unrelated token.
                if (
                    candidate.isascii()
                    and len(candidate) < 7
                    and (
                        (start and text[start - 1].isascii() and text[start - 1].isalnum())
                        or (end < len(text) and text[end].isascii() and text[end].isalnum())
                    )
                ):
                    continue
                return True
        return False

    def matches(self, text):
        text = _literal(text)
        if text in self.single:
            return True
        if self.short and any(m[1] in self.short for m in _REFERENCE.finditer(text)):
            return True
        if self.degrees and any(Decimal(m[0]) in self.degrees for m in _DEGREES.finditer(text)):
            return True
        if not self.terms:
            return False
        if self._contains(text):
            return True
        if self.compact and _COMPACT.search(text):
            return self._contains(_COMPACT.sub("", text))
        return False


def _position(source, index):
    if source.suffix == ".txt":
        return f"正文第 {source.locations[index]} 行"
    for key, column in source.fields.items():
        if index in column.cells:
            if source.suffix == ".json":
                return column.position
            row = source.locations[index] + 1
            if source.suffix == ".xlsx":
                row -= sum(len(rows) for _, rows in source.layout[: key[0] - 1])
            return f"{column.position} · 第 {row} 行"
    raise FlowError("输出位置不一致，请重新扫描。")


def verify_outputs(batches):
    """Check the actual retained strings from each render against every file's final scope."""
    known = _Known()
    for plan, choices, target in batches:
        if not plan.proof or plan.proof[:2] != (file_digest(target), _policies(choices)):
            raise FlowError("副本或处理标签已发生变化，请重新脱敏。")
        for hit, choice in zip(plan.targets, choices, strict=True):
            # A changed label cannot remove a previously observed sensitive value.
            for label in {hit.label, choice["label"]}.intersection(_SENSITIVE | _AXES.keys()):
                for index, start, end in hit.spans:
                    known.add(label, str(plan.source.values[index])[start:end])

    for ordinal, (plan, choices, _) in enumerate(batches, 1):
        number = choices[0].get("file", ordinal)
        # Schema is preserved, so a private identifier used as a column name
        # or object key needs a source correction rather than a value-only edit.
        for title, key in plan.source.headings():
            if not header_hint(key) and known.matches(key):
                raise FlowError(
                    f"文件 {number} · {title} 的字段名疑似包含本批已知敏感值。请改用固定字段名并重新提交。"
                )
        for index, decision, text in plan.proof[2]:
            if known.matches(text):
                name = _position(plan.source, index)
                note = "的“其余文本”" if plan.targets[decision].label == "note" else ""
                raise FlowError(
                    f"文件 {number} · {name} 疑似残留本批已知敏感值。"
                    f"请将该位置{note}改为替换或置空，再次脱敏。"
                )
