"""Exercise real three-table processing and independently read the resulting CSVs."""

from collections import Counter

from .. import workflow
from ..files import TABLES, as_json, csv_bytes, csv_rows, sha
from ..service.patterns import CURRENT_DIALOGUE
from .score import Score


def inputs(models):
    tables = {name: [] for name in TABLES}
    for i, model in enumerate(models, 1):
        vin = f"ZZZ90000{i:09}"
        car = f"CAR-{i:06}"
        tables["vehicles"].append({"VIN": vin, "vehicle_id": car, "model": model})
        for j in range(2):
            index = i * 2 - 1 + j
            key = f"WO-{index:06}"
            phone = f"199{index:08}"
            tables["orders"].append(
                {
                    "order_id": key,
                    "vin": vin.lower() if not j else "",
                    "vehicle_id": car if j else "",
                    "version": f"3.2.{j + 1}",
                    "phone": phone,
                    "address": f"示例市测试路{index}号",
                    "note": f"回访电话：{phone}，车机重启。",
                }
            )
            tables["faults"].append(
                {
                    "order_id": key,
                    "vehicle_id": car,
                    "fault_id": f"FT-{index:06}",
                    "fault_code": "P0420",
                    "elapsed_seconds": str(index),
                }
            )
    return {name + ".csv": csv_bytes(list(rows[0]), rows) for name, rows in tables.items()}


def score_tables(sample, current, root, progress):
    models = sample.records["models"]
    tables = inputs(models)
    for name, data in tables.items():
        (root / name).write_bytes(data)
    strategy = {"version": "minor", "model_min": 2} if current else {}
    job = {
        "job_id": "eval-work",
        "purpose": "restart_reproduction",
        "recipient": "internal-review",
        "processing_authorized": True,
        "authorization_ref": "local-evaluation",
        "note_profile": CURRENT_DIALOGUE if current else "standard",
        "internal": {"orders_only": False, "omit": [], "strategy": strategy},
    }
    path = root / "job.json"
    path.write_bytes(as_json(job))
    progress(0)
    result = workflow.run(path, root / "work")
    task = root / "work" / job["job_id"]
    workflow.verify(task)
    folder = task / result["digest"] / "candidate"
    actual = {}
    for name in TABLES:
        fields, rows = csv_rows((folder / (name + ".csv")).read_bytes(), name)
        actual[name] = [dict(zip(fields, row, strict=True)) for row in rows]
    audit = workflow.reconcile(task)
    # An internal-only copy must retain its mandatory external-release hold.
    verified = (
        audit["scope"]["status"] == "internal_only"
        and audit["issues"] == ["未提供独立批准范围，仅限内审"]
        and all(audit["utility"][k] == "passed" for k in ("projection", "known_residuals"))
    )
    score = check(models, actual, current, progress)
    score.details.update(
        reconciled=verified, inputs=sha(as_json({k: sha(v) for k, v in tables.items()}))
    )
    if not verified:
        score.fail("S0000", "独立对账失败", "处理记录应与副本一致", "未通过")
    return score


def check(models, actual, current, progress):
    score = Score()
    vehicles, orders, faults = [actual[k] for k in ("vehicles", "orders", "faults")]
    if (len(vehicles), len(orders), len(faults)) != (len(models), len(models) * 2, len(models) * 2):
        raise ValueError("三表回读行数不一致。")
    counts = Counter(models)
    vehicle_keys = Counter(v["vehicle_alias"] for v in vehicles)
    order_keys = Counter(o["order_alias"] for o in orders)
    fault_keys = Counter(o["fault_alias"] for o in faults)
    score.details.update(
        vehicles=len(vehicles),
        orders=len(orders),
        faults=len(faults),
        suppressed=sum(not v.get("model") for v in vehicles),
        generalized=sum(o["version"].endswith(".x") for o in orders),
    )
    for n, (model, vehicle) in enumerate(zip(models, vehicles, strict=True)):
        alias = vehicle["vehicle_alias"]
        expected = "" if current and counts[model] < 2 else model
        correct = vehicle.get("model") == expected
        score.count("model", correct)
        errors = set() if correct else {"车型保留或置空不符"}
        for visit in range(2):
            idx = n * 2 + visit
            order, fault = orders[idx], faults[idx]
            linked = bool(
                alias
                and order["order_alias"]
                and fault["fault_alias"]
                and vehicle_keys[alias]
                == order_keys[order["order_alias"]]
                == fault_keys[fault["fault_alias"]]
                == 1
                and order["vehicle_alias"] == fault["vehicle_alias"] == alias
                and order["order_alias"] == fault["order_alias"]
                and fault["elapsed_seconds"] == str(idx + 1)
                and fault["fault_code"] == "P0420"
            )
            version = order["version"] == ("3.2.x" if current else f"3.2.{visit + 1}")
            removed = (
                all(
                    not {"vin", "phone", "address", "vehicle_id", "order_id", "fault_id"} & r.keys()
                    for r in (vehicle, order, fault)
                )
                and order.get("note") == "回访电话：[电话]，车机重启。"
            )
            for k, value, message in (
                ("link", linked, "三表关联异常"),
                ("version", version, "版本粒度不符"),
                ("removed", removed, "标识移除或备注替换异常"),
            ):
                score.count(k, value)
                if not value:
                    errors.add(message)
            score.count("masked", correct and linked and version and removed)
        if errors:
            score.fail(
                f"S{n + 1:04}",
                "结构化回读",
                "代号一致、直接标识移除、字段符合策略",
                "、".join(sorted(errors)),
            )
        progress(n + 1)
    return score
