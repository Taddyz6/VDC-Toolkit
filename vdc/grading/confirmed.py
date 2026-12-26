"""Freeze only applicant-confirmed, server-computed aggregate facts in a task version."""

import re

from ..files import as_json, sha
from .aggregate import _date, _number
from .cumulative import MEDIA, SERVICE
from .dictionary import FIELDS

_DIGEST = re.compile(r"[0-9a-f]{64}")


def _seal(job, sources, key, row):
    originals = {k: v for k, v in sources.items() if k != "job.json"}
    return sha(
        as_json([job["job_id"], job.get("population"), job.get("scene"), originals, key, row])
    )


def confirm(job, sources, view, choices):
    """The request selects a method, never a count or an earlier task ID."""
    entries = job["auto_grade"].setdefault("history", {})
    if not isinstance(choices, dict) or not choices or entries.keys() & choices.keys():
        raise ValueError("请勾选尚未确认的跨批统计项。")
    for key, choice in choices.items():
        row = view["rows"].get(key)
        if not row or not isinstance(choice, str) or choice not in row["options"]:
            raise ValueError("跨批统计依据不完整或所选口径无效。")
        record = {
            "as_of": view["as_of"],
            "batches": view["batches"],
            "token": view["token"],
            "cohort": view["cohort"],
            "choice": choice,
            "value": row["options"][choice],
            "overlap": row["overlap"],
            "before": row["before"],
            "current": row["current"],
        }
        if key == "outbound_ytd_people":
            record["annual"] = view["annual_batches"]
        entries[key] = {**record, "binding": _seal(job, sources, key, record)}


def values(job, sources):
    entries = job["auto_grade"].get("history", {})
    fields = MEDIA | {"domestic_vehicles"} if "inputs" in job else SERVICE
    if not isinstance(entries, dict) or entries.keys() - fields:
        raise ValueError("跨批统计项与任务类型不符。")
    measured = {}
    for key, entry in entries.items():
        if not isinstance(entry, dict):
            raise ValueError("跨批依据无效。")  # noqa: TRY004 - JSON input contract
        row = entry.copy()
        binding = row.pop("binding", None)
        expected = {
            "as_of",
            "batches",
            "token",
            "cohort",
            "choice",
            "value",
            "overlap",
            "before",
            "current",
        }
        if key == "outbound_ytd_people":
            expected.add("annual")
        seconds = key == "source_real_hours"
        if (
            row.keys() != expected
            or binding != _seal(job, sources, key, row)
            or not _date(row["as_of"])
            or not _number(row["batches"])
            or any(
                not isinstance(row[field], str) or not _DIGEST.fullmatch(row[field])
                for field in ("token", "cohort")
            )
            or (
                row["choice"] != "total"
                and not (row["choice"] == "unique" and key in MEDIA and row["overlap"])
            )
            or any(
                _number(row[n], hours=seconds) is None
                for n in ("before", "current", "overlap", "value")
            )
            or (
                "annual" in row
                and (_number(row["annual"]) is None or row["annual"] > row["batches"])
            )
        ):
            raise ValueError("统计范围、来源或跨批依据已变化，请重新核实。")
        measured[key] = row["value"]
    return measured


def calculations(job):
    records = job.get("auto_grade", {}).get("history", {})
    rows = []
    for key, record in records.items():
        if key not in job.get("measured", {}):
            continue
        unit = FIELDS[key]["unit"]
        count = record["value"]
        start = record["as_of"][:4] + "-01-01"
        group = job.get("population", {}).get("group", 1)
        info = job.get("population", {})
        grant = info.get("authority")
        scope = f"范围 {group}" if group else "演练样例"
        if grant:
            scope = f"企业授权范围 {grant['scope']}" + (" · 演练" if info.get("exercise") else "")
        explanation = f"跨批统计 · {scope} · 截至 {record['as_of']}，核对 {record['batches']} 批。"
        if key in MEDIA:
            shown = "秒" if key == "source_real_hours" else "张"
            if not grant:
                explanation += (
                    f"历史 {record['before']:,} {shown}，本批 {record['current']:,} {shown}。"
                )
            if record["choice"] == "unique":
                explanation += f"已确认重复提交，扣除相同内容 {record['overlap']:,} {shown}。"
            elif record["overlap"]:
                explanation += "已核实相同内容来自独立采集，按原始规模累计。"
            else:
                explanation += "已核实真实环境原始素材及统计范围。"
        else:
            if key == "outbound_ytd_people":
                explanation += f"自 {start} 起，按实际出境日期纳入 {record['annual']} 批。"
            method = "境内采集车 VIN" if key == "domestic_vehicles" else "已核实的主体标识"
            if grant:
                explanation += f"按{method}在授权范围内跨部门去重。"
            else:
                explanation += (
                    f"按{method}取并集，历史 {record['before']:,}、本批 {record['current']:,}、"
                    f"跨批重复 {record['overlap']:,}。"
                )
        rows.append(
            {
                "field": key,
                "label": FIELDS[key]["label"],
                "value": count,
                "explanation": explanation + f"合计 {count:,} {unit}。",
            }
        )
    return rows
