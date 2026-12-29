"""Shared read-only preflight for the inspect and run commands."""

from collections import Counter
from dataclasses import dataclass, field
from functools import cached_property
from itertools import pairwise
from pathlib import Path

from ..files import TABLES, csv_rows, read_job, sha
from . import context, protection
from .classify import classify
from .patterns import CONTEXTUAL, whole_value
from .redact import Span, folded_view, redact, residuals
from .schema import ACTIONS, ALLOW, KEYS, OUTPUT, PRIVATE, REQUIRED, action_for
from .scope import RECORD, assess, layout_for

_CORRECTION_KEYS = {"row", "start", "end", "label", "source_sha256"}
_NOTE_LABELS = KEYS | PRIVATE | {"order_id", "fault_id"}


@dataclass
class Inputs:
    tables: dict[str, list[dict[str, str]]]
    columns: dict[str, list[dict]]
    master: dict[str, dict]
    internal: dict[str, str]
    order_vehicles: dict[str, str]
    layout: dict[str, list[str]]

    strategy: dict = field(default_factory=dict)

    @cached_property
    def suppressed(self):
        return protection.suppressed(self.master, self.order_vehicles.values(), self.strategy)

    def action(self, table, label, row=None):
        rule = protection.action(label, action_for(table, label, self.layout), self.strategy)
        if row is not None and rule == "suppress_rare":
            return "suppress" if row[label] in self.suppressed else "retain"
        return rule

    def vehicle(self, row: dict, where: str) -> str:
        vin, key = row.get("vin", ""), row.get("vehicle_id", "")
        if (vin and vin not in self.master) or (key and key not in self.internal):
            raise ValueError(f"{where} 未匹配到车辆主表。")
        if vin and key and self.internal[key] != vin:
            raise ValueError(f"{where} 的两种车辆标识指向不同车辆。")
        if not (vin or key):
            raise ValueError(f"{where} 缺少车辆标识。")
        return vin or self.internal[key]

    def resolve_orders(self) -> None:
        """Check foreign keys before any pseudonyms are allocated."""
        for i, row in enumerate(self.tables["orders"], 1):
            key = row["order_id"]
            if key in self.order_vehicles:
                raise ValueError(f"orders 数据行 {i} 工单主键重复。")
            self.order_vehicles[key] = self.vehicle(row, f"orders 数据行 {i}")
        events = set()
        for i, row in enumerate(self.tables["faults"], 1):
            where = f"faults 数据行 {i}"
            vin = self.order_vehicles.get(row["order_id"])
            if not vin:
                raise ValueError(f"{where} 的工单不存在。")
            if any(row.get(k) for k in KEYS) and self.vehicle(row, where) != vin:
                raise ValueError(f"{where} 与工单指向不同车辆。")
            if event := row.get("fault_id"):
                if event in events:
                    raise ValueError(f"{where} 的事件编号重复。")
                events.add(event)


def note_corrections(
    orders: list[dict[str, str]], corrections: list[dict] | None
) -> dict[int, list[Span]]:
    """Bind additions only to the exact, untrimmed orders.note read from the CSV."""
    if corrections is None:
        return {}
    if not isinstance(corrections, list):
        raise ValueError("备注补标应为列表。")  # noqa: TRY004 - invalid input document
    grouped: dict[int, list[Span]] = {}
    versions = {}
    for index, item in enumerate(corrections, 1):
        where = f"备注补标第 {index} 项"
        if not isinstance(item, dict) or item.keys() != _CORRECTION_KEYS:
            raise ValueError(f"{where} 字段不符，仅支持为工单备注增加遮盖。")
        row, start, end = item["row"], item["start"], item["end"]
        if any(type(v) is not int for v in (row, start, end)) or not 1 <= row <= len(orders):
            raise ValueError(f"{where} 行号或字符位置无效。")
        note = orders[row - 1].get("note")
        if note is None:
            raise ValueError(f"{where} 未找到工单备注。")
        if row not in versions:
            versions[row] = sha(note.encode("utf-8"))
        if item["source_sha256"] != versions[row]:
            raise ValueError(f"{where} 与备注原文版本不符，请重新标注。")
        label = item["label"]
        if not isinstance(label, str) or label not in _NOTE_LABELS:
            raise ValueError(f"{where} 类别不受支持。")
        if not 0 <= start < end <= len(note) or not note[start:end].strip():
            raise ValueError(f"{where} 原文区间无效。")
        grouped.setdefault(row, []).append((start, end, label))
    for row, spans in grouped.items():
        spans.sort()
        if any(right[0] < left[1] for left, right in pairwise(spans)):
            raise ValueError(f"orders 数据行 {row} 的备注补标区间重叠。")
    return grouped


def value_signals(values, vins, ids):
    formats, links = Counter(), Counter()
    for raw in values:
        value = raw.strip()
        if not value:
            continue
        formats.update(whole_value(folded_view(value)))
        if value.upper() in vins:
            links["vin"] += 1
        if value in ids:
            links["vehicle_id"] += 1
    return dict(sorted(formats.items())), dict(sorted(links.items()))


def column_issue(label, frequency, formats, *, table=None):
    """Apply the same safeguards to original and normalized source columns."""
    if label and frequency[label] > 1:
        return "同一类别重复出现"
    if label and table and label not in ALLOW[table]:
        return "类别不适用于本表"
    if ACTIONS.get(label) == "retain" and formats:
        return "拟保留列存在疑似敏感格式，请核对字段定义和异常值"
    return None


def _columns(name, headers, rows, notes, data):
    vins, ids = set(data.master), set(data.internal)
    results = [
        classify(
            h, notes.get(h, ""), [row[i] for row in rows], kind=name, vin_keys=vins, id_keys=ids
        )
        for i, h in enumerate(headers)
    ]
    frequency = Counter(r["label"] for r in results)
    for i, result in enumerate(results, 1):
        label = result["label"]
        formats, links = value_signals((row[i - 1] for row in rows), vins, ids)
        # Shape is only a clue. It must never give an unknown column permission
        # to pass, and a retained field which looks sensitive needs a review.
        if issue := column_issue(label, frequency, formats, table=name):
            result["reason"] = issue
            result["label"] = None
        yield {
            "column": i,
            "action": data.action(name, result["label"]) if result["label"] else "review",
            "format_hits": formats,
            "master_hits": links,
            **result,
        }


def analyze_tables(
    files: dict[str, bytes], comments: dict, layout: dict, *, orders_only=False, strategy=None
) -> tuple[Inputs, list[str], dict[str, int]]:
    """Inspect every header. Don't use an invalid master to resolve foreign keys."""
    data = Inputs({}, {}, {}, {}, {}, layout, {} if strategy is None else strategy)
    protection.validate(data.strategy)
    issues = []
    counts = {}
    for name in TABLES:
        before = len(issues)
        try:
            blank_events = name == "faults" and orders_only
            headers, rows = csv_rows(files[name + ".csv"], name, allow_empty=blank_events)
            if blank_events and (rows or headers != ["order_id", "fault_code", "elapsed_seconds"]):
                raise ValueError("仅工单模式的故障表只能包含约定表头。")
        except ValueError as error:
            issues.append(str(error))
            continue
        counts[name] = len(rows)
        notes = comments.get(name, {})
        if set(notes) - set(headers):
            issues.append(f"{name} 的注释与当前表头不匹配。")
        columns = list(_columns(name, headers, rows, notes, data))
        data.columns[name] = columns
        labels = [c["label"] for c in columns]
        for col in columns:
            if not col["label"]:
                issues.append(f"{name} 第 {col['column']} 列待复核，{col['reason']}。")
        missing = REQUIRED[name] - set(labels)
        if missing:
            issues.append(f"{name} 缺少必需列 " + ", ".join(sorted(missing)))
        if name == "orders" and not KEYS.intersection(labels):
            issues.append("orders 需要一个可核验的车辆键。")
        if len(issues) > before:
            continue
        records = []
        for row in rows:
            record = {
                label: val if label == "note" else val.strip()
                for label, val in zip(labels, row, strict=True)
            }
            if "vin" in record:
                record["vin"] = record["vin"].upper()
            records.append(record)
        data.tables[name] = records
        for key in sorted(REQUIRED[name]):
            blanks = sum(not r[key] for r in records)
            if blanks:
                issues.append(f"{name} 有 {blanks} 行的 {key} 为空。")
        if name == "vehicles" and before == len(issues):
            master = {r["vin"]: r for r in records}
            ids = [(r["vehicle_id"], r["vin"]) for r in records if r.get("vehicle_id")]
            if len(master) != len(records) or len(dict(ids)) != len(ids):
                issues.append("vehicles 的车辆键重复。")
            else:
                data.master = master
                data.internal = dict(ids)
    if not issues:
        try:
            data.resolve_orders()
            if data.strategy:
                for row in data.tables["orders"]:
                    protection.version(row["version"], data.strategy)
        except ValueError as error:
            issues.append(str(error))
    return data, issues, counts


def private_values(*rows: dict) -> dict[str, str]:
    return {
        v: k
        for row in rows
        for k, v in row.items()
        if k in KEYS | PRIVATE | {"order_id", "fault_id"} and v
    }


def _inspect_notes(data, job):
    profile = job.get("note_profile", "standard")
    orders = data.tables["orders"]
    manual = note_corrections(orders, job.get("corrections"))
    methods = Counter()
    locations = []
    review = []
    signals = []
    for i, row in enumerate(orders, 1):
        key = data.order_vehicles[row["order_id"]]
        matches, rules = [], []
        try:
            redact(
                row.get("note", ""),
                private_values(data.master[key], row),
                profile=profile,
                manual=manual.get(i),
                evidence=matches,
                rules=rules,
            )
        except ValueError:
            review.append(i)
            raw = row.get("note", "")
            classes = residuals(raw, {}, profile=profile)
            if profile in CONTEXTUAL:
                classes.update(context.outside_scope(folded_view(raw), profile=profile))
            signals.append({"row": i, "classes": sorted(classes)})
            continue
        methods.update(rules)
        locations.extend(
            {"row": i, **match, "rule": rule} for match, rule in zip(matches, rules, strict=True)
        )
    return {
        "profile": profile,
        "rows": len(orders),
        "review_rows": review,
        "review_signals": signals,
        "rules": dict(methods),
        "matches": locations,
    }


def inspect_job(job_path: Path, *, notes=False, classify_batch=False) -> dict:
    job, sources = read_job(job_path)
    if "inputs" in job:
        raise ValueError("inspect 只检查工单，影像请使用 run。")
    data, issues, counts = analyze_tables(
        sources,
        job.get("comments", {}),
        layout_for(job),
        orders_only=job.get("internal", {}).get("orders_only", False),
        strategy=job.get("internal", {}).get("strategy"),
    )
    details = {}
    linked = len(set(data.order_vehicles.values())) if not issues else None
    assessment = assess(job, sources.get(RECORD), data if not issues else None)
    details["scope"] = assessment
    issues.extend(assessment["issues"])
    if not issues and data.strategy:
        details["strategy_effects"] = protection.effects(data)
    if not issues and (notes or classify_batch):
        keep_notes = "note" in data.layout["orders"]
        preview = _inspect_notes(data, job) if classify_batch or keep_notes else None
        if notes and keep_notes:
            details["notes"] = preview
            if preview["review_rows"]:
                issues.append("部分工单备注需要复核，请按 review_rows 检查原文。")
        if classify_batch:
            details["classification"] = classify_orders(data, job, preview=preview)
    return {
        **details,
        "state": "NEEDS_REVIEW" if issues else "READY",
        "counts": counts,
        "linked_vehicles": linked,
        "columns": data.columns,
        "issues": issues,
    }


def classify_orders(data, job, *, preview=None, evidence=None):
    """Reuse verified note spans. Omitted text is still part of the source."""
    from ..grading.observations import service_profile

    if evidence is not None and "note" in data.layout["orders"]:
        matches = (
            {"row": cell["row"], "label": span["label"]}
            for cell in evidence
            if cell["field"] == "note"
            for span in cell["spans"]
        )
        return service_profile(data, matches)
    notes = preview if preview is not None else _inspect_notes(data, job)
    profile = service_profile(data, notes["matches"])
    if notes["review_rows"]:
        profile["metrics"].update(personal_signals=True, distinct_ids=None)
        profile["notes"].append("部分原件备注存在未解析片段，请核对个人信息范围。")
    return profile


def load_job_tables(sources: dict, job: dict) -> Inputs:
    return load_tables(
        sources,
        job.get("comments", {}),
        layout=layout_for(job),
        orders_only=job.get("internal", {}).get("orders_only", False),
        strategy=job.get("internal", {}).get("strategy"),
    )


def load_tables(
    files: dict[str, bytes], comments: dict, *, layout=None, orders_only=False, strategy=None
) -> Inputs:
    data, issues, _ = analyze_tables(
        files,
        comments,
        OUTPUT if layout is None else layout,
        orders_only=orders_only,
        strategy=strategy,
    )
    if issues:
        raise ValueError(issues[0])
    return data
