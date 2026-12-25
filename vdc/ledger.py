"""Count distinct collecting vehicles in a declared set of source batches."""

from pathlib import Path

from .files import SAFE_ID, as_json, csv_rows, hashes, parse_json, read_file, sha
from .grading.dictionary import FIELDS, fields_for, lookup
from .policy import encode_facts, evaluate
from .service.classify import is_vin_format, resolve_keys

_CONFIG = {
    "processing_authorized",
    "authorization_ref",
    "coverage_confirmed",
    "expected_batches",
    "rule_facts",
}


def _validate(job: dict):
    if set(job) != _CONFIG:
        raise ValueError("采集清单字段缺失或未支持。")
    ref = job["authorization_ref"]
    if job["processing_authorized"] is not True or not isinstance(ref, str) or not ref.strip():
        raise ValueError("需先确认台账读取权限并填写授权编号。")
    if job["coverage_confirmed"] is not True and job["coverage_confirmed"] is not False:
        raise ValueError("台账覆盖状态须为布尔值。")
    batches = job["expected_batches"]
    if (
        not isinstance(batches, list)
        or not batches
        or not all(isinstance(b, str) and SAFE_ID.fullmatch(b) for b in batches)
        or len(set(batches)) != len(batches)
    ):
        raise ValueError("需列出唯一且有效的预期采集批次。")
    facts = job["rule_facts"]
    encode_facts(facts)
    group = lookup(facts)
    fields = set(fields_for(group)) if group else set()
    if (
        "domestic_vehicles" not in fields
        or "domestic_vehicles" in facts
        or facts.keys() - fields - {"scene", "item"}
    ):
        raise ValueError("请选择适用境内采集车辆数的数据项和相关条件，采集车辆数仅由台账计算。")


def _master(rows, issues):
    vins = set()
    ids = {}
    for vin, key in rows:
        vin, key = vin.strip(), key.strip()
        if not key or not is_vin_format(vin):
            issues.append("主表缺少有效的 VIN 或内部编号。")
            return {}, set()
        vin = vin.upper()
        if vin in vins or key in ids:
            issues.append("主表存在重复 VIN 或内部编号，请核对映射关系。")
            return {}, set()
        vins.add(vin)
        ids[key] = vin
    return ids, vins


def _tally(job, master_rows, collection_rows, *, with_policy, opa):
    issues = []
    ids, vins = _master(master_rows, issues)
    if not job["coverage_confirmed"]:
        issues.append("采集台账的统计范围与完整性尚未确认。")
    by_batch = {k: [] for k in job["expected_batches"]}
    extra = False
    for batch, key, flag in collection_rows:
        if flag not in {"yes", "no", "unknown"}:
            raise ValueError("境内运行状态须使用 yes、no 或 unknown。")
        if batch not in by_batch:
            extra = True
            continue
        by_batch[batch].append((key.strip(), flag))
    if extra:
        issues.append("存在未声明的批次，请重新核对统计范围。")

    seen = set()
    summaries = []
    for index, rows in enumerate(by_batch.values(), 1):
        summary = {"batch_position": index, "records": len(rows), "distinct": None}
        summaries.append(summary)
        if not rows:
            issues.append(f"清单第 {index} 批未找到采集记录。")
            continue
        if any(not key or flag == "unknown" for key, flag in rows):
            issues.append(f"清单第 {index} 批有空车辆键或未确认的境内运行状态。")
            continue
        # Even excluded rows must use a consistent key domain within each batch.
        label = resolve_keys([k for k, _ in rows], vins, ids.keys())
        if label not in {"vin", "vehicle_id"}:
            issues.append(f"清单第 {index} 批的车辆键未匹配、混合使用或存在歧义。")
            continue
        domestic = {
            key.upper() if label == "vin" else ids[key] for key, flag in rows if flag == "yes"
        }
        summary.update({"distinct": len(domestic), "key_type": label})
        seen.update(domestic)
    count = None if issues else len(seen)
    facts = {**job["rule_facts"], "domestic_vehicles": count}
    result = evaluate(facts, opa=opa, explain=True) if with_policy else None
    basis = result.pop("basis") if result else None
    if basis:
        basis["sources"] = [
            {
                "label": FIELDS["domestic_vehicles"]["label"],
                "method": "主表映射与批次并集去重" if not issues else "主表或采集台账待核查",
            }
        ]
    return {
        "state": "NEEDS_REVIEW" if issues else "COUNTED",
        "domestic_vehicles": count,
        "batches": summaries,
        "issues": issues,
        "rule_check": result,
        **({"grading": basis} if basis else {}),
    }


def tally(path: Path, *, with_policy: bool = False, opa: str = "opa") -> dict:
    raw = read_file(path)
    job = parse_json(raw)
    _validate(job)
    sources = {"ledger.json": raw}
    data = []
    for name, fields in (
        ("master", ["vin", "vehicle_id"]),
        ("collection", ["batch_id", "vehicle_id", "operated_in_cn"]),
    ):
        raw = read_file(path.parent / (name + ".csv"))
        sources[name + ".csv"] = raw
        headers, rows = csv_rows(raw, name)
        if headers != fields:
            raise ValueError(f"{name} 采集台账列名或顺序不符合约定。")
        data.append(rows)
    result = _tally(job, *data, with_policy=with_policy, opa=opa)
    result["source_digest"] = sha(as_json(hashes(sources)))
    return result


def example(*, with_policy: bool = False, opa: str = "opa") -> dict:
    """A reproducible boundary case with 20,000 overlapping vehicles."""
    job = {
        "processing_authorized": True,
        "authorization_ref": "synthetic",
        "coverage_confirmed": True,
        "expected_batches": ["A", "B"],
        "rule_facts": {"scene": "product_test", "item": "test_video"},
    }
    _validate(job)
    master = [(f"ZZZ90000{i:09d}", f"{i:07d}") for i in range(1, 100001)]
    a = [("A", vin, "yes") for vin, _ in master[:60000]]
    b = [("B", key, "yes") for _, key in master[40000:]]
    return {"synthetic": True, **_tally(job, master, a + b, with_policy=with_policy, opa=opa)}
