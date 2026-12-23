"""Shared read-only preflight for the inspect and run commands."""

from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from .classify import classify
from .files import TABLES, csv_rows, read_job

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
ACTIONS = {
    "vin": "map",
    "vehicle_id": "resolve",
    "order_id": "map",
    "fault_id": "map",
    "phone": "remove",
    "address": "remove",
    "owner_name": "remove",
    "note": "redact",
    "version": "retain",
    "model": "retain",
    "fault_code": "retain",
    "elapsed_seconds": "retain",
}


@dataclass
class Inputs:
    tables: dict[str, list[dict[str, str]]]
    columns: dict[str, list[dict]]
    master: dict[str, dict]
    internal: dict[str, str]
    order_vehicles: dict[str, str]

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
        if label and (label not in ALLOW[name] or frequency[label] > 1):
            result["reason"] = "同一类别重复出现" if frequency[label] > 1 else "类别不适用于本表"
            result["label"] = None
        yield {"column": i, "action": ACTIONS.get(result["label"], "review"), **result}


def _analyze(files: dict[str, bytes], comments: dict) -> tuple[Inputs, list[str], dict[str, int]]:
    """Inspect every header. Don't use an invalid master to resolve foreign keys."""
    data = Inputs({}, {}, {}, {}, {})
    issues = []
    counts = {}
    for name in TABLES:
        before = len(issues)
        try:
            headers, rows = csv_rows(files[name + ".csv"], name)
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
        except ValueError as error:
            issues.append(str(error))
    return data, issues, counts


def inspect_job(job_path: Path) -> dict:
    job, sources = read_job(job_path)
    data, issues, counts = _analyze(sources, job.get("comments", {}))
    return {
        "state": "NEEDS_REVIEW" if issues else "READY",
        "counts": counts,
        "linked_vehicles": len(set(data.order_vehicles.values())) if not issues else None,
        "columns": data.columns,
        "issues": issues,
    }


def load_tables(files: dict[str, bytes], comments: dict) -> Inputs:
    data, issues, _ = _analyze(files, comments)
    if issues:
        raise ValueError(issues[0])
    return data
