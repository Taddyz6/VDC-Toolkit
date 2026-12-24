"""Synthetic local fixtures. No network, real vehicles or customer records."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

from ..files import as_json, csv_bytes
from ..storage import publish
from .schema import ALLOW, NECESSITY, OPTIONAL_OUTPUT, OUTPUT, action_for
from .scope import RECORD


def _example(size, minimal):
    """Synthetic paperwork fixed before generation, never inferred from output."""
    columns = {
        name: [col for col in fields if not minimal or col != OPTIONAL_OUTPUT[name]]
        for name, fields in OUTPUT.items()
    }
    request = {"scope_id": "demo-scope", "activity_version": "demo-v1", "outputs": columns}
    now = datetime.now(UTC)
    limits = {"vehicles": size, "orders": size * 2, "faults": size * 3}
    record = {
        "format": 1,
        "job_id": "demo-01",
        "scope_id": "demo-scope",
        "revision": 1,
        "activity_version": "demo-v1",
        "purpose": "restart_reproduction",
        "recipient": "synthetic-test",
        "authorization_ref": "DEMO-ONLY",
        "source_ref": "SYNTHETIC-ONLY",
        "status": "approved",
        "verified": True,
        "valid_from": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "valid_until": (now + timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "tables": {
            name: {
                "max_rows": limits[name],
                "fields": {field: NECESSITY[field][0] for field in allowed},
                "source_actions": {
                    source: action_for(name, source, columns) for source in ALLOW[name]
                },
            }
            for name, allowed in columns.items()
        },
    }
    return request, record


def generate(directory: Path, size: int = 3, *, minimal=False) -> None:
    if not 1 <= size <= 10000:
        raise ValueError("示例车辆数应在 1 到 10000 之间。")
    request, record = _example(size, minimal)
    job = {
        "request": request,
        "job_id": "demo-01",
        "purpose": "restart_reproduction",
        "recipient": "synthetic-test",
        "authorization_ref": "DEMO-ONLY",
        "processing_authorized": True,
        "comments": {"orders": {"contact_col": "回访电话"}},
    }
    vehicles, orders, faults = [], [], []
    for car in range(1, size + 1):
        vin = f"ZZZ90000{car:09d}"
        internal = f"CAR-{car:05d}"
        vehicles.append({"VIN": vin, "vehicle_id": internal, "车型": "测试车A"})
        for visit in (1, 2):
            number = (car - 1) * 2 + visit
            ticket = f"WO-{number:06d}"
            phone = f"199{number:08d}"
            address = f"示例市测试路{number}号"
            if visit == 1:
                note = f"回访电话：{phone[:3]}.{phone[3:7]}.{phone[7:]}，首次重启。"
            else:
                note = f"交车点：{address}，升级后再次重启。"
            orders.append(
                {
                    "工单号": ticket,
                    "车架号": vin.lower(),
                    "contact_col": phone,
                    "地址": address,
                    "软件版本": f"1.0.{visit}",
                    "备注": note,
                }
            )
            for event in range(visit):
                faults.append(
                    {
                        "fault_id": f"FT-{len(faults) + 1:07d}",
                        "order_id": ticket,
                        "vehicle_id": internal,
                        "dtc": "P0420",
                        "elapsed_seconds": str((visit - 1) * 3600 + event * 12),
                    }
                )
    files = {"job.json": as_json(job), RECORD: as_json(record)}
    for name, rows in zip(
        ("vehicles", "orders", "faults"), (vehicles, orders, faults), strict=True
    ):
        files[name + ".csv"] = csv_bytes(list(rows[0]), rows)
    publish(directory, files)
