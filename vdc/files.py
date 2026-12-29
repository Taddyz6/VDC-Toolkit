"""Strict, local-only input contract and deterministic serialization."""

import csv
import hashlib
import io
import json
import re
from pathlib import Path

TABLES = ("vehicles", "orders", "faults")
FILENAMES = tuple(f"{name}.csv" for name in TABLES)
SAFE_ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}")


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def as_json(data: object) -> bytes:
    return (json.dumps(data, sort_keys=True, ensure_ascii=False, indent=2) + "\n").encode()


def _unique_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("JSON 对象包含重复键。")
        obj[key] = value
    return obj


def parse_json(raw: bytes) -> dict:
    try:
        data = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique_object)
    except (ValueError, RecursionError):
        raise ValueError("请检查 JSON 编码、键名和语法。") from None
    if not isinstance(data, dict):
        raise ValueError("输入应为 JSON 对象。")  # noqa: TRY004 - invalid file contents
    return data


def read_file(path: Path) -> bytes:
    if path.is_symlink() or not path.is_file():
        raise ValueError("所需文件不存在、是链接或不是普通文件。")
    return path.read_bytes()


def file_digest(path: Path) -> str:
    if path.is_symlink() or not path.is_file():
        raise ValueError("需要本地普通文件。")
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def read_job(path: Path) -> tuple[dict, dict[str, bytes | Path]]:
    raw = read_file(path)
    job = parse_json(raw)
    required = {"job_id", "purpose", "recipient", "authorization_ref", "processing_authorized"}
    media = job.get("purpose") == "lane_change_review"
    if media:
        required |= {
            "source_batch",
            "jurisdictions",
            "assessment_mode",
            "scene",
            "item",
            "inputs",
            "retain",
        }
    optional = {
        "rule_facts",
        "rule_evidence",
        "copy_review",
        "corrections",
        "auto_grade",
        "population",
    } | (set() if media else {"comments", "note_profile", "request", "internal"})
    if not required <= job.keys() or job.keys() - required - optional:
        raise ValueError("任务字段缺失或未支持，请对照示例清单。")
    if ("rule_evidence" in job or "copy_review" in job) and "rule_facts" not in job:
        raise ValueError("提供台账或副本补证时须声明规则核对范围。")
    if "population" in job and (
        not isinstance(job["population"], dict)
        or (not media and "internal" not in job)
        or job["recipient"] != "internal-review"
    ):
        raise ValueError("统计范围仅用于本机内部复核。")
    if "auto_grade" in job:
        mode = job["auto_grade"]
        if (
            not isinstance(mode, dict)
            or mode.keys() - {"batch_digest", "history"}
            or "copy_review" not in job
            or (
                media
                and (
                    job["jurisdictions"] != ["CN"]
                    or job["assessment_mode"] != "outbound_simulation"
                )
            )
            or (not media and "internal" not in job)
        ):
            raise ValueError("自动分类分级仅接受本机内审任务和经确认的统计范围。")
    if not isinstance(job["job_id"], str) or not SAFE_ID.fullmatch(job["job_id"]):
        raise ValueError(
            "任务编号应为 1 到 64 个英文字母、数字、短横线或下划线，以字母或数字开头。"
        )
    if (not media and job["purpose"] != "restart_reproduction") or job[
        "processing_authorized"
    ] is not True:
        raise ValueError("仅接受已确认处理权限的工单或前视影像复核任务。")
    if not isinstance(job.get("corrections", []), list) or not isinstance(
        job.get("rule_facts", {}), dict
    ):
        raise ValueError("补标应为数组，规则事实应为对象。")  # noqa: TRY004 - invalid file contents
    for key in ("recipient", "authorization_ref"):
        value = job[key]
        if not isinstance(value, str) or not value.strip() or not value.isprintable():
            raise ValueError("接收方与授权记录编号必须是非空的可打印文本。")
    if media:
        from .media.contract import inputs

        return job, {"job.json": raw, **inputs(job, path)}
    from .service.patterns import PROFILES
    from .service.scope import RECORD, layout_for

    layout_for(job)

    if job.get("note_profile", "standard") not in PROFILES:
        raise ValueError("备注处理规则仅支持 standard、cn_extended 和 cn_context。")
    comments = job.get("comments", {})
    if not isinstance(comments, dict) or any(
        t not in TABLES
        or not isinstance(notes, dict)
        or any(not isinstance(v, str) for v in notes.values())
        for t, notes in comments.items()
    ):
        raise ValueError("字段注释应按表名、原始列名、注释文本组织。")
    # Read every file once. Hashing and processing use the same byte snapshots.
    if path.name in (*FILENAMES, RECORD):
        raise ValueError("清单与数据表或批准记录不能同名。")
    files = {name: read_file(path.parent / name) for name in FILENAMES}
    approval = path.parent / RECORD
    if approval.exists() or approval.is_symlink():
        if "internal" in job:
            raise ValueError("内部复核任务不可关联外发批准记录。")
        files[RECORD] = read_file(approval)
    return job, {"job.json": raw, **files}


def csv_rows(raw: bytes, table: str, *, allow_empty=False) -> tuple[list[str], list[list[str]]]:
    try:
        body = raw.decode("utf-8-sig")
        if "\x00" in body:
            raise ValueError(f"{table} 出现空字符。")
        reader = csv.reader(io.StringIO(body, newline=""), strict=True)
        headers = next(reader, [])
        if not headers or any(not h.strip() for h in headers) or len(set(headers)) != len(headers):
            raise ValueError(f"{table} 缺表头、列名为空或重复。")
        rows = []
        for i, row in enumerate(reader, 1):
            if len(row) != len(headers):
                raise ValueError(f"{table} 数据行 {i} 的列数与表头不符。")
            rows.append(row)
        if not rows and not allow_empty:
            raise ValueError(f"{table} 没有数据行。")
        return headers, rows
    except (UnicodeError, csv.Error):
        raise ValueError(f"{table} 需要有效的 UTF-8 逗号分隔文件。") from None


def csv_bytes(fields: list[str], rows: list[dict]) -> bytes:
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=fields)
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue().encode("utf-8-sig")


def hashes(files: dict[str, bytes | Path]) -> dict[str, str]:
    return {
        key: file_digest(raw) if isinstance(raw, Path) else sha(raw) for key, raw in files.items()
    }
