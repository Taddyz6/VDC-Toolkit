"""Three-table transformation for the service restart use case."""

import re
import secrets
import sqlite3
import unicodedata
from collections import Counter

from ..files import TABLES, csv_bytes, csv_rows
from . import protection
from .preflight import Inputs, note_corrections, private_values
from .redact import redact, residuals
from .schema import KEYS, PRIVATE

PREFIX = {"vin": "V", "order_id": "W", "fault_id": "F"}
CODES = re.compile(r"[A-Za-z0-9\u4e00-\u9fff][A-Za-z0-9\u4e00-\u9fff._ /-]{0,63}")


def alias(db: sqlite3.Connection, kind: str, source: str) -> str:
    """One database per task. Never derive public keys from the source identifier."""
    if not source:
        raise ValueError("空编号不能参与映射。")
    row = db.execute("SELECT token FROM aliases WHERE kind=? AND raw=?", (kind, source)).fetchone()
    if row:
        return row[0]
    for _ in range(4):
        token = PREFIX[kind] + "-" + secrets.token_hex(12)
        try:
            db.execute("INSERT INTO aliases VALUES (?,?,?)", (kind, source, token))
        except sqlite3.IntegrityError:
            continue
        return token
    raise ValueError("分配代号失败，已中止处理。")


def _plain(value: str) -> str:
    return unicodedata.normalize("NFKC", value).strip()


def _check_cell(value: str, field: str, where: str) -> None:
    normalized = _plain(value)
    if normalized.startswith(("=", "+", "-", "@")) or value.startswith(("\t", "\r", "\n")):
        raise ValueError(f"{where} 含可能被表格软件解释为公式的内容。")
    if field in {"version", "fault_code", "model"} and value and not CODES.fullmatch(value):
        raise ValueError(f"{where} 的 {field} 超出支持的格式。")
    if field in {"fault_code", "version"} and not re.fullmatch(
        r"[a-zA-Z0-9][a-zA-Z0-9./_-]{0,63}", value
    ):
        raise ValueError(f"{where} 的 {field} 需要版本或故障代码，不能填写描述。")


def check_originals(
    data: Inputs, outputs: dict[str, list[dict]], *, profile: str = "standard"
) -> None:
    """Backstop for copied values from other records, separate from row-local masking."""
    protected = {k: set() for k in KEYS | PRIVATE | {"order_id", "fault_id"}}
    for rows in data.tables.values():
        for row in rows:
            for key, originals in protected.items():
                if row.get(key):
                    originals.add(_plain(row[key]))
    for number in list(protected["phone"]):
        digits = re.sub(r"\D", "", number)
        if len(digits) >= 7:
            protected["phone"].add(digits[-11:])
    # Scan user-originated fields, never random alias columns. Exact originals plus
    # substrings of names, addresses, phone numbers and longer identifiers.
    terms = set().union(*(protected[k] for k in PRIVATE | {"vin"}))
    ids = {v.casefold() for k in ("order_id", "fault_id", "vehicle_id") for v in protected[k]}
    terms.update(v for v in ids if len(v) >= 5)
    terms = {v.casefold() for v in terms if v}
    # Group by length to avoid running one regular expression per source value.
    sizes = {len(v) for v in terms}
    for name, rows in outputs.items():
        for i, row in enumerate(rows, 1):
            for field, text in row.items():
                if field.endswith("_alias") or not text:
                    continue
                normalized = _plain(text).casefold()
                if field == "note":
                    tokens = set(re.findall(r"[a-z0-9_-]+", normalized))
                    tagged = set(
                        re.findall(
                            r"(?:工单号?|车辆编号|故障编号|事件编号|车辆id|车号)\s*[:=]?\s*([a-z0-9_-]+)",
                            normalized,
                        )
                    )
                    if ids & tagged or any(not t.isdecimal() for t in ids & tokens):
                        raise ValueError(f"{name} 数据行 {i} 的备注仍包含原始编号，需复核。")
                for size in sizes:
                    if any(
                        normalized[j : j + size] in terms for j in range(len(normalized) - size + 1)
                    ):
                        raise ValueError(f"{name} 数据行 {i} 的 {field} 仍有疑似原值，需复核。")
                if residuals(text, {}, profile=profile if field == "note" else "standard"):
                    raise ValueError(f"{name} 数据行 {i} 的 {field} 仍有疑似敏感片段。")


def check_output(
    files: dict[str, bytes],
    expected: dict[str, list[dict]],
    data: Inputs,
    *,
    profile: str = "standard",
) -> None:
    output = {}
    for name in TABLES:
        fields, rows = csv_rows(
            files[name + ".csv"], name, allow_empty=name == "faults" and not data.tables[name]
        )
        if fields != data.layout[name]:
            raise ValueError(f"{name} 输出列与允许清单不符。")
        records = [dict(zip(fields, r, strict=True)) for r in rows]
        if records != expected[name]:
            raise ValueError(f"{name} 输出与处理计划不符。")
        output[name] = records
    vehicles = {r["vehicle_alias"] for r in output["vehicles"]}
    orders = {r["order_alias"]: r["vehicle_alias"] for r in output["orders"]}
    if (
        len(vehicles) != len(output["vehicles"])
        or len(orders) != len(data.tables["orders"])
        or set(orders.values()) != vehicles
    ):
        raise ValueError("车辆或工单键关系校验失败。")
    if any(orders.get(f["order_alias"]) != f["vehicle_alias"] for f in output["faults"]):
        raise ValueError("故障记录与工单车辆不一致。")
    before = Counter(r["order_id"] for r in data.tables["faults"])
    after = Counter(r["order_alias"] for r in output["faults"])
    for orig, new in zip(data.tables["orders"], output["orders"], strict=True):
        if before[orig["order_id"]] != after[new["order_alias"]]:
            raise ValueError("每单故障条数发生变化。")
    check_originals(data, output, profile=profile)


def _cell_evidence(data: Inputs, used: set[str], notes: dict[int, tuple[dict, list, list]]):
    """Emit one decision per input cell, including rows omitted from the copy."""
    for table in TABLES:
        for number, row in enumerate(data.tables[table], 1):
            excluded = table == "vehicles" and row["vin"] not in used
            for field, value in row.items():
                action = data.action(table, field, row)
                counts, spans, rules = {}, [], []
                if excluded:
                    action = "exclude"
                elif action == "redact":
                    counts, spans, rules = notes[number]
                    if not spans:
                        action = "no_match"
                elif action in {"map", "resolve"} and not value:
                    action = "no_match"
                yield {
                    "table": table,
                    "row": number,
                    "field": field,
                    "action": action,
                    "counts": counts,
                    "spans": spans,
                    "rules": rules,
                }


def transform(
    db: sqlite3.Connection,
    data: Inputs,
    *,
    evidence: list[dict] | None = None,
    corrections: list[dict] | None = None,
    profile: str = "standard",
) -> tuple[dict[str, bytes], dict]:
    """Optionally collect value-free decisions for the fully verified copy only."""
    if evidence is not None and not isinstance(evidence, list):
        raise ValueError("处理证据的接收对象应为列表。")
    manual = note_corrections(data.tables["orders"], corrections)
    notes = {}
    output = {name: [] for name in TABLES}
    replacements = Counter()
    used = set(data.order_vehicles.values())
    vehicles = {}
    for index, (vin, row) in enumerate(data.master.items(), 1):
        if vin not in used:
            continue
        vehicles[vin] = alias(db, "vin", vin)
        vehicle = {"vehicle_alias": vehicles[vin]}
        if "model" in data.layout["vehicles"]:
            vehicle["model"] = "" if row.get("model") in data.suppressed else row.get("model", "")
            _check_cell(vehicle["model"], "model", f"vehicles 数据行 {index}")
        output["vehicles"].append(vehicle)

    orders = {}
    for i, row in enumerate(data.tables["orders"], 1):
        where = f"orders 数据行 {i}"
        key = row["order_id"]
        vin = data.order_vehicles[key]
        token = alias(db, "order_id", key)
        orders[key] = (token, vin)
        _check_cell(row["version"], "version", where)
        order = {
            "order_alias": token,
            "vehicle_alias": vehicles[vin],
            "version": protection.version(row["version"], data.strategy),
        }
        if "note" in data.layout["orders"]:
            known = private_values(data.master[vin], row)
            try:
                spans = [] if evidence is not None else None
                rules = []
                note, actions = redact(
                    row.get("note", ""),
                    known,
                    manual=manual.get(i),
                    evidence=spans,
                    profile=profile,
                    rules=rules,
                )
                if residuals(note, known, profile=profile):
                    raise ValueError
            except ValueError:
                raise ValueError(f"{where} 备注有疑似残留或歧义，需人工复核。") from None
            _check_cell(note, "note", where)
            replacements.update(actions)
            if spans is not None:
                notes[i] = actions, spans, rules
            order["note"] = note
        output["orders"].append(order)

    for i, row in enumerate(data.tables["faults"], 1):
        where = f"faults 数据行 {i}"
        order_token, vin = orders[row["order_id"]]
        fault_key = row.get("fault_id")
        _check_cell(row["fault_code"], "fault_code", where)
        event = {
            "order_alias": order_token,
            "vehicle_alias": vehicles[vin],
            "fault_code": row["fault_code"],
            "elapsed_seconds": row["elapsed_seconds"],
        }
        if "fault_alias" in data.layout["faults"]:
            event["fault_alias"] = alias(db, "fault_id", fault_key) if fault_key else ""
        output["faults"].append(event)
    result = {name + ".csv": csv_bytes(data.layout[name], output[name]) for name in TABLES}
    check_output(result, output, data, profile=profile)
    if evidence is not None:
        evidence.extend(_cell_evidence(data, used, notes))
    return result, {
        "counts": {name: len(rows) for name, rows in output.items()},
        "excluded_vehicles": len(data.master) - len(vehicles),
        "replacements": dict(replacements),
        "columns": data.columns,
    }
