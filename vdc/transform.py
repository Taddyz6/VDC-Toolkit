"""Three-table transformation for the service restart use case."""

import re
import secrets
import sqlite3
import unicodedata
from collections import Counter
from dataclasses import dataclass

from .classify import classify
from .files import TABLES, csv_bytes, csv_rows
from .redact import redact, residuals

KEYS = {"vehicle_id", "vin"}
PRIVATE = {"phone", "address", "owner_name"}
ALLOW = {
    "vehicles": KEYS | PRIVATE | {"model"},
    "orders": KEYS | PRIVATE | {"order_id", "version", "note"},
    "faults": KEYS | {"order_id", "fault_id", "fault_code", "elapsed_seconds"},
}
REQUIRED = {
    "vehicles": {"vin"},
    "orders": {"order_id", "version"},
    "faults": {"order_id", "fault_code", "elapsed_seconds"},
}
OUTPUT = {
    "vehicles": ["vehicle_alias", "model"],
    "orders": ["order_alias", "vehicle_alias", "version", "note"],
    "faults": ["fault_alias", "order_alias", "vehicle_alias", "fault_code", "elapsed_seconds"],
}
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


@dataclass
class Inputs:
    tables: dict[str, list[dict[str, str]]]
    columns: dict[str, list[dict]]
    master: dict[str, dict]
    internal: dict[str, str]

    def vehicle(self, row: dict, where: str) -> str:
        vin, key = row.get("vin", ""), row.get("vehicle_id", "")
        if (vin and vin not in self.master) or (key and key not in self.internal):
            raise ValueError(f"{where} 未匹配到车辆主表。")
        if vin and key and self.internal[key] != vin:
            raise ValueError(f"{where} 的两种车辆标识指向不同车辆。")
        if not (vin or key):
            raise ValueError(f"{where} 缺少车辆标识。")
        return vin or self.internal[key]


def load_tables(files: dict[str, bytes], comments: dict) -> Inputs:
    data = Inputs({}, {}, {}, {})
    for name in TABLES:
        headers, rows = csv_rows(files[name + ".csv"], name)
        notes = comments.get(name, {})
        if set(notes) - set(headers):
            raise ValueError(f"{name} 的注释与当前表头不匹配。")
        columns = []
        labels = []
        for i, header in enumerate(headers):
            result = classify(
                header,
                notes.get(header, ""),
                [r[i] for r in rows],
                kind=name,
                vin_keys=set(data.master),
                id_keys=set(data.internal),
            )
            label = result["label"]
            if not label or label not in ALLOW[name] or label in labels:
                reason = result["reason"] if not label else "重复或不适用于本表的类别"
                raise ValueError(f"{name} 第 {i + 1} 列待复核，{reason}。")
            labels.append(label)
            columns.append({"column": i + 1, **result})
        missing = REQUIRED[name] - set(labels)
        if missing:
            raise ValueError(f"{name} 缺少必需列 " + ", ".join(sorted(missing)))
        data.columns[name] = columns
        data.tables[name] = []
        for i, row in enumerate(rows, 1):
            record = {
                label: val if label == "note" else val.strip()
                for label, val in zip(labels, row, strict=True)
            }
            if "vin" in record:
                record["vin"] = record["vin"].upper()
            if any(not record[k] for k in REQUIRED[name]):
                raise ValueError(f"{name} 数据行 {i} 有必填项为空。")
            data.tables[name].append(record)
            if name == "vehicles":
                vin, key = record["vin"], record.get("vehicle_id")
                if vin in data.master or (key and key in data.internal):
                    raise ValueError(f"vehicles 数据行 {i} 的车辆键重复。")
                data.master[vin] = record
                if key:
                    data.internal[key] = vin
    return data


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


def _private_values(*rows: dict) -> dict[str, str]:
    return {
        v: k
        for row in rows
        for k, v in row.items()
        if k in KEYS | PRIVATE | {"order_id", "fault_id"} and v
    }


def _check_originals(data: Inputs, outputs: dict[str, list[dict]]) -> None:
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
                if residuals(text, {}):
                    raise ValueError(f"{name} 数据行 {i} 的 {field} 仍有疑似敏感片段。")


def check_output(files: dict[str, bytes], expected: dict[str, list[dict]], data: Inputs) -> None:
    output = {}
    for name in TABLES:
        fields, rows = csv_rows(files[name + ".csv"], name)
        if fields != OUTPUT[name]:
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
    _check_originals(data, output)


def transform(db: sqlite3.Connection, data: Inputs) -> tuple[dict[str, bytes], dict]:
    output = {name: [] for name in TABLES}
    replacements = Counter()
    used = {
        data.vehicle(row, f"orders 数据行 {i}") for i, row in enumerate(data.tables["orders"], 1)
    }
    vehicles = {}
    for index, (vin, row) in enumerate(data.master.items(), 1):
        if vin not in used:
            continue
        vehicles[vin] = alias(db, "vin", vin)
        model = row.get("model", "")
        _check_cell(model, "model", f"vehicles 数据行 {index}")
        output["vehicles"].append({"vehicle_alias": vehicles[vin], "model": model})

    orders = {}
    for i, row in enumerate(data.tables["orders"], 1):
        where = f"orders 数据行 {i}"
        key = row["order_id"]
        if key in orders:
            raise ValueError(f"{where} 工单主键重复。")
        vin = data.vehicle(row, where)
        token = alias(db, "order_id", key)
        orders[key] = (token, vin)
        known = _private_values(data.master[vin], row)
        try:
            note, actions = redact(row.get("note", ""), known)
            if residuals(note, known):
                raise ValueError
        except ValueError:
            raise ValueError(f"{where} 备注有疑似残留或歧义，需人工复核。") from None
        _check_cell(note, "note", where)
        _check_cell(row["version"], "version", where)
        replacements.update(actions)
        output["orders"].append(
            {
                "order_alias": token,
                "vehicle_alias": vehicles[vin],
                "version": row["version"],
                "note": note,
            }
        )

    fault_keys = set()
    for i, row in enumerate(data.tables["faults"], 1):
        where = f"faults 数据行 {i}"
        if row["order_id"] not in orders:
            raise ValueError(f"{where} 的工单不存在。")
        order_token, vin = orders[row["order_id"]]
        if any(row.get(k) for k in KEYS) and data.vehicle(row, where) != vin:
            raise ValueError(f"{where} 与工单指向不同车辆。")
        fault_key = row.get("fault_id")
        if fault_key and fault_key in fault_keys:
            raise ValueError(f"{where} 的事件编号重复。")
        fault_keys.add(fault_key)
        _check_cell(row["fault_code"], "fault_code", where)
        output["faults"].append(
            {
                "fault_alias": alias(db, "fault_id", fault_key) if fault_key else "",
                "order_alias": order_token,
                "vehicle_alias": vehicles[vin],
                "fault_code": row["fault_code"],
                "elapsed_seconds": row["elapsed_seconds"],
            }
        )
    result = {name + ".csv": csv_bytes(OUTPUT[name], output[name]) for name in TABLES}
    check_output(result, output, data)
    return result, {
        "counts": {name: len(rows) for name, rows in output.items()},
        "excluded_vehicles": len(data.master) - len(vehicles),
        "replacements": dict(replacements),
        "columns": data.columns,
    }
