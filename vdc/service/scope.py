"""Compare a service request with an independently supplied local approval.

The record describes an operator's verification of a source reference. It is
not an authentication mechanism. Never infer permissions from a candidate.
"""

import re
from datetime import UTC, datetime

from ..files import SAFE_ID, TABLES, parse_json, sha
from . import protection
from .catalog import ACTION_NAMES
from .schema import (
    ACTIONS,
    ALLOW,
    NECESSITY,
    OPTIONAL_INPUT,
    OPTIONAL_OUTPUT,
    OUTPUT,
    action_for,
)

RECORD = "scope.json"
_ATTRIBUTES = {
    "job_id",
    "scope_id",
    "activity_version",
    "source_ref",
    "purpose",
    "recipient",
    "authorization_ref",
}
_FIELDS = _ATTRIBUTES | {
    "format",
    "revision",
    "valid_from",
    "valid_until",
    "status",
    "verified",
    "tables",
}
_STATE = {
    "pending": "尚未批准",
    "rejected": "已退回",
    "revoked": "已撤销",
    "unverified": "批准来源尚未核实",
    "not_yet_valid": "尚未生效",
    "expired": "已过期",
    "missing": "缺少独立批准记录",
    "undeclared": "未声明对应的申请",
}


def now_utc() -> datetime:
    return datetime.now(UTC)


def _instant(value) -> datetime:
    if isinstance(value, str) and re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", value
    ):
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            pass
    raise ValueError("批准范围的时间应为有效的 UTC 整秒时间，格式 YYYY-MM-DDTHH:MM:SSZ。")


def _code(value):
    return isinstance(value, str) and SAFE_ID.fullmatch(value)


def _positive(n):
    return type(n) is int and 0 < n <= 2**63 - 1


def layout_for(job: dict) -> dict:
    """The request only narrows a fixed safe schema and retains required links."""
    if "internal" in job:
        options = job["internal"]
        if (
            "request" in job
            or not isinstance(options, dict)
            or options.keys() - {"strategy"} != {"orders_only", "omit"}
            or type(options["orders_only"]) is not bool
            or not isinstance(options["omit"], list)
            or not all(k in OPTIONAL_OUTPUT.values() for k in options["omit"])
            or len(set(options["omit"])) != len(options["omit"])
        ):
            raise ValueError("内部复核只允许收窄可选输出，不可同时提交外发申请。")
        protection.validate(options.get("strategy", {}), options["omit"])
        return {
            name: [k for k in fields if k not in options["omit"]] for name, fields in OUTPUT.items()
        }
    if "request" not in job:
        return OUTPUT
    request = job["request"]
    if (
        not isinstance(request, dict)
        or request.keys() != {"scope_id", "activity_version", "outputs"}
        or not _code(request["scope_id"])
        or not _code(request["activity_version"])
        or not isinstance(request["outputs"], dict)
        or request["outputs"].keys() != OUTPUT.keys()
    ):
        raise ValueError("申请范围须声明范围编号、业务版本和三张表的输出列。")
    for name, full in OUTPUT.items():
        minimal = [key for key in full if key != OPTIONAL_OUTPUT[name]]
        if request["outputs"][name] not in (full, minimal):
            raise ValueError(f"{name} 申请范围含未支持的列、列顺序错误或缺少复现所需的字段。")
    if job.get("corrections") and "note" not in request["outputs"]["orders"]:
        raise ValueError("本次范围不输出备注，请核对备注补标是否属于本次申请。")
    return request["outputs"]


def parse_record(raw: bytes) -> dict:
    record = parse_json(raw)
    if (
        record.keys() != _FIELDS
        or type(record["format"]) is not int
        or record["format"] != 1
        or not _positive(record["revision"])
        or not all(
            _code(record[k]) for k in ("job_id", "scope_id", "activity_version", "source_ref")
        )
        or not all(
            isinstance(record[k], str) and record[k].strip() and record[k].isprintable()
            for k in ("recipient", "purpose", "authorization_ref")
        )
        or record["status"] not in ("pending", "approved", "revoked", "rejected")
        or type(record["verified"]) is not bool
        or not isinstance(record["tables"], dict)
        or record["tables"].keys() != OUTPUT.keys()
    ):
        raise ValueError("批准范围的版本、来源、状态或表清单无效。")
    if _instant(record["valid_from"]) >= _instant(record["valid_until"]):
        raise ValueError("批准范围的起始时间必须早于失效时间。")
    for name, rule in record["tables"].items():
        if (
            not isinstance(rule, dict)
            or rule.keys() != {"fields", "max_rows", "source_actions"}
            or not _positive(rule["max_rows"])
            or not isinstance(rule["fields"], dict)
            or rule["fields"].keys() - set(OUTPUT[name])
            or any(code != NECESSITY[field][0] for field, code in rule["fields"].items())
            or not isinstance(rule["source_actions"], dict)
            or rule["source_actions"].keys() - ALLOW[name]
            or any(a not in ACTIONS.values() for a in rule["source_actions"].values())
        ):
            raise ValueError(f"{name} 批准范围的行数、字段、必要性或源列动作无效。")
    return record


def validity(record: dict) -> str:
    if record["status"] != "approved":
        return record["status"]
    if not record["verified"]:
        return "unverified"
    now = now_utc()
    if now < _instant(record["valid_from"]):
        return "not_yet_valid"
    if now >= _instant(record["valid_until"]):
        return "expired"
    return "active"


def _summary(job, record, raw):
    status = validity(record)
    problems = [] if status == "active" else [_STATE[status]]
    for where, keys in [
        (job["request"], ("scope_id", "activity_version")),
        (job, ("job_id", "purpose", "recipient", "authorization_ref")),
    ]:
        for key in keys:
            if record[key] != where[key]:
                problems.append(f"{key} 与批准记录不一致")
    return {
        "status": status,
        "revision": record["revision"],
        "activity_version": record["activity_version"],
        "scope_id": record["scope_id"],
        "valid_from": record["valid_from"],
        "valid_until": record["valid_until"],
        "record_sha256": sha(raw),
        "issues": problems,
        "tables": {},
    }


def assess(job: dict, raw: bytes | None, data) -> dict:
    """Compare planned columns, source actions and *post-filter* counts before writing."""
    if raw is None or "request" not in job:
        if raw is None and "request" not in job:
            return {"status": "internal_only", "issues": [], "tables": {}}
        status = "missing" if raw is None else "undeclared"
        return {"status": status, "issues": [_STATE[status]], "tables": {}}
    record = parse_record(raw)
    result = _summary(job, record, raw)
    issues = result["issues"]
    layout = layout_for(job)
    for name in TABLES:
        rule = record["tables"][name]
        allowed = [col for col in OUTPUT[name] if col in rule["fields"]]
        requested = layout[name]
        for col in OUTPUT[name]:
            if col in requested and col not in allowed:
                issues.append(f"{name}.{col} 申请超出批准范围")
            if col not in requested and col in allowed:
                issues.append(f"{name}.{col} 未列入本次申请")
        source = rule["source_actions"]
        table = {
            "requested": requested,
            "approved": allowed,
            "max_rows": rule["max_rows"],
            "source_actions": source,
        }
        result["tables"][name] = table
        if data is None:
            continue
        labels = [c["label"] for c in data.columns[name]]
        optional = OPTIONAL_OUTPUT[name]
        if optional in requested and OPTIONAL_INPUT[name] not in labels:
            issues.append(f"{name}.{optional} 申请输出但缺少源字段")
        for field in sorted(set(labels) | source.keys()):
            action = action_for(name, field, layout)
            if field not in source:
                issues.append(f"{name}.{field} 缺少批准的处理动作")
            elif source[field] != action:
                issues.append(
                    f"{name}.{field} 计划{ACTION_NAMES[action]}，批准要求{ACTION_NAMES[source[field]]}"
                )
        count = (
            len(set(data.order_vehicles.values())) if name == "vehicles" else len(data.tables[name])
        )
        table["planned_rows"] = count
        if count > rule["max_rows"]:
            issues.append(f"{name} 拟输出 {count} 行，超过批准上限 {rule['max_rows']} 行")
    return result


def require_match(result: dict) -> None:
    if result["issues"]:
        raise ValueError("申请与批准范围核对未通过。" + "。".join(result["issues"]) + "。")
