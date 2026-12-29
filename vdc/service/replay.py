"""Reconstruct expected service values from the approved sources, without writing aliases."""

import re
from collections import Counter, defaultdict

from ..files import TABLES, csv_rows, read_file
from . import protection
from .preflight import note_corrections, private_values
from .redact import redact
from .schema import OUTPUT
from .transform import PREFIX, check_originals


def notes_for(job, data):
    """Repeat the configured rules on the original text, independent of the action log."""
    if "note" not in data.layout["orders"]:
        return {}
    orders = data.tables["orders"]
    manual = note_corrections(orders, job.get("corrections"))
    notes = {}
    for i, row in enumerate(orders, 1):
        vin = data.order_vehicles[row["order_id"]]
        spans, rules = [], []
        text, counts = redact(
            row.get("note", ""),
            private_values(data.master[vin], row),
            manual=manual.get(i),
            profile=job.get("note_profile", "standard"),
            evidence=spans,
            rules=rules,
        )
        notes[i] = (text, counts, spans, rules)
    return notes


def _expected(db, data, notes):
    # No INSERT or allocation during reconciliation. A missing/invalid lookup
    # results in None, which cannot equal even an empty string read from a CSV.
    lookup = {
        (kind, raw): token
        for kind, raw, token in db.execute("SELECT kind, raw, token FROM aliases")
        if kind in PREFIX
        and isinstance(token, str)
        and re.fullmatch(PREFIX[kind] + r"-[0-9a-f]{24}", token)
    }
    used = set(data.order_vehicles.values())
    for name in TABLES:
        for i, source in enumerate(data.tables[name], 1):
            if name == "vehicles":
                vin = source["vin"]
                if vin not in used:
                    continue
            else:
                vin = data.order_vehicles[source["order_id"]]
            row = {"vehicle_alias": lookup.get(("vin", vin))}
            if name != "vehicles":
                row["order_alias"] = lookup.get(("order_id", source["order_id"]))
            for key in data.layout[name]:
                if key == "note":
                    row[key] = notes[i][0]
                elif key == "fault_alias":
                    event = source.get("fault_id")
                    row[key] = lookup.get(("fault_id", event)) if event else ""
                elif key == "version":
                    row[key] = protection.version(source[key], data.strategy)
                elif key == "model" and source.get(key) in data.suppressed:
                    row[key] = ""
                elif key not in row:
                    row[key] = source.get(key, "")
            yield name, row


def _read_output(path, data, tables, issues):
    records = {}
    for name in TABLES:
        table = tables[name]
        try:
            fields, values = csv_rows(
                read_file(path / f"{name}.csv"),
                name,
                allow_empty=name == "faults" and not data.tables[name],
            )
        except (OSError, ValueError):
            issues.append(f"{name} 表缺失、表头或数据行无效")
            continue
        visible = [key for key in fields if key in OUTPUT[name]]
        table["actual"] = visible
        table["actual_columns"] = len(fields)
        count = table["actual_rows"] = len(values)
        if len(visible) != len(fields):
            issues.append(f"{name} 出现 {len(fields) - len(visible)} 个额外字段")
        if count != table["planned_rows"]:
            issues.append(f"{name} 实有 {count} 行，与计划行数不符")
        if table.get("max_rows") is not None and count > table["max_rows"]:
            issues.append(f"{name} 实有 {count} 行，超过批准上限 {table['max_rows']} 行")
        approved = table.get("approved")
        for key in OUTPUT[name]:
            if key in fields and (
                key not in data.layout[name] or (approved is not None and key not in approved)
            ):
                issues.append(f"{name}.{key} 实际输出超出范围")
            if key not in fields and (
                key in data.layout[name] or (approved is not None and key in approved)
            ):
                issues.append(f"{name}.{key} 实际输出缺列")
        if set(visible) == set(data.layout[name]) and visible != data.layout[name]:
            issues.append(f"{name} 实际列顺序与计划不符")
        # Use only known field names in all subsequent diagnostics.
        indexes = [(i, key) for i, key in enumerate(fields) if key in OUTPUT[name]]
        records[name] = [{key: row[i] for i, key in indexes} for row in values]
    return records


def inspect_values(db, path, data, notes, tables, issues, *, profile="standard"):
    """Compare each projected record, preserving the specified post-filter order."""
    records = _read_output(path, data, tables, issues)
    rows = Counter()
    mismatches = defaultdict(list)
    for name, expected in _expected(db, data, notes):
        index = rows[name]
        rows[name] += 1
        if index >= len(records.get(name, ())):
            continue
        actual = records[name][index]
        for field, value in expected.items():
            if field in actual and actual[field] != value:
                mismatches[name, field].append(index + 1)
    for (name, field), numbers in mismatches.items():
        issues.append(
            f"{name}.{field} 有 {len(numbers)} 行与原件和预期处理结果不符，首处为数据行 {numbers[0]}"
        )
    # A proposed approval can be too narrow for a technically faithful copy.
    # Keep the business utility verdict independent of authorization differences.
    covered = all(
        t in records
        and len(records[t]) == rows[t]
        and tables[t]["actual_columns"] == len(tables[t]["actual"])
        and tables[t]["actual"] == data.layout[t]
        for t in TABLES
    )
    ok = covered and not mismatches
    # The original-value scan skips generated aliases. Only trust that exclusion
    # after their exact contents have been reconciled with the task's mapping.
    aliases_ok = not any(field.endswith("_alias") for _, field in mismatches)
    try:
        check_originals(data, records, profile=profile)
        residuals = "passed" if covered and aliases_ok else "incomplete"
    except ValueError as exc:
        issues.append(str(exc))
        residuals = "needs_review"
    orders = Counter(data.order_vehicles.values())
    events = Counter(row["order_id"] for row in data.tables["faults"])
    return {
        "projection": "passed" if ok else "needs_review",
        "known_residuals": residuals,
        "vehicles_with_multiple_orders": sum(n > 1 for n in orders.values()),
        "orders_with_multiple_faults": sum(n > 1 for n in events.values()),
        "linked_orders": len(data.order_vehicles),
        "fault_events": events.total(),
        "within_order_intervals": events.total() - len(events),
    }
