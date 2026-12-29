"""Narrow web intake. Only server-generated job paths can reach the VDC engine."""

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from ..files import SAFE_ID, TABLES, as_json, csv_bytes, csv_rows, hashes, read_job, sha
from ..grading.automatic import plan_for
from ..grading.observations import media_profile
from ..grading.task import configure
from ..media.contract import FORMATS
from ..service import protection
from ..service.classify import classify
from ..service.patterns import CURRENT_DIALOGUE
from ..service.preflight import analyze_tables, inspect_job
from ..service.schema import ALLOW, NECESSITY, OPTIONAL_INPUT, OPTIONAL_OUTPUT, PRIVATE
from ..service.scope import layout_for
from .fields import annotations, bind_annotations, inspect_sheet
from .registration import public_scope, register
from .samples import EXAMPLE, PAIR_DIGESTS

MIB = 1024 * 1024
MAX_UPLOAD = 512 * MIB
MAX_ROWS = 10000
MAX_FRAMES = 18000
MAX_IMAGES = 50
FIELD_OPTIONS = {"contact", "omit", "vin_definition", "strategy", "annotations"}
ITEMS = {
    "product_test": {"image": "test_picture", "video": "test_video"},
    "perception": {"image": "camera_picture", "video": "camera_video"},
}


@dataclass
class Upload:
    field: str
    name: str
    stream: BinaryIO
    receipt: dict | None = None

    @property
    def extension(self):
        return Path(self.name).suffix.lower()


def route_upload(config, files):
    """Choose a parser, never a legal scene. Preflight still validates the entire file."""
    if config.get("kind", "auto") != "auto":
        return
    files = [f for f in files if f.field != "collectors"]
    formats = {"service": {".csv"}, **FORMATS}
    kinds = [
        kind
        for kind, extensions in formats.items()
        if files and all(file.extension in extensions for file in files)
    ]
    if len(kinds) != 1:
        raise ValueError("请分开上传工单、图片和视频，使用支持的文件格式。")
    kind = config["kind"] = kinds[0]
    for file in files:
        if file.field == "file":
            file.field = "sheet" if kind == "service" else "media"


def actor_id(value):
    if not isinstance(value, str) or not SAFE_ID.fullmatch(value) or len(value) > 32:
        raise ValueError("人员代号限 1 至 32 位字母、数字、短横线或下划线，以字母或数字开头。")
    return value.casefold()


def _table(file: Upload):
    body = file.stream.read(8 * MIB + 1)
    if file.extension != ".csv" or not body or len(body) > 8 * MIB:
        raise ValueError("每份工单文件需要是非空、8 MiB 以内的 UTF-8 CSV。")
    headers, rows = csv_rows(body, file.field)
    if len(headers) > 64 or len(rows) > MAX_ROWS:
        raise ValueError("每张表最多 64 列、10,000 条记录，请分批核对。")
    if any(len(value) > 8192 for row in rows for value in row):
        raise ValueError("单个字段超过 8,192 字符，请检查原表。")
    file.receipt = {
        "key": file.field,
        "bytes": len(body),
        "rows": len(rows),
        "sha256": hashlib.sha256(body).hexdigest(),
    }
    return body, headers, rows


def _split(labels, rows):
    if not {"vin", "order_id", "version"} <= set(labels):
        raise ValueError("单张工单至少需要工单号、车架号（VIN）和软件版本。")
    event = {"fault_code", "elapsed_seconds"}
    if (event | {"fault_id"}) & set(labels) and not event <= set(labels):
        raise ValueError("故障码和相对秒数两列应同时提供，或全部移除故障明细列。")
    fields = {
        "vehicles": [k for k in ("vin", "vehicle_id", "model") if k in labels],
        "orders": [k for k in labels if k in PRIVATE | {"vin", "order_id", "version", "note"}],
        "faults": ["order_id", "fault_code", "elapsed_seconds"],
    }
    if not set(labels) <= set.union(*ALLOW.values()):
        raise ValueError("工单含当前用途不支持的字段。")
    if "fault_id" in labels:
        fields["faults"].append("fault_id")
    vehicles, orders, faults = {}, {}, []
    for n, row in enumerate(rows, 1):
        values = dict(zip(labels, row, strict=True))
        vin, key = values["vin"].strip().upper(), values["order_id"].strip()
        if not vin or not key:
            raise ValueError(f"工单数据行 {n} 缺少车辆或工单标识。")
        values.update(vin=vin, order_id=key)
        vehicle = {k: values[k] for k in fields["vehicles"]}
        order = {k: values[k] for k in fields["orders"]}
        if vehicles.setdefault(vin, vehicle) != vehicle:
            raise ValueError(f"工单数据行 {n} 的车型或内部车辆编号与同一 VIN 不一致。")
        fault = {k: values.get(k, "") for k in fields["faults"]}
        has_event = any(v.strip() for k, v in fault.items() if k != "order_id")
        if key in orders and (orders[key] != order or not has_event):
            raise ValueError(f"工单数据行 {n} 重复或工单内容不一致，请核对故障明细。")
        orders[key] = order
        if has_event:
            if any(not fault[k].strip() for k in event):
                raise ValueError(f"工单数据行 {n} 缺少故障码或相对秒数。")
            faults.append(fault)
    if not faults:
        fields["faults"] = ["order_id", "fault_code", "elapsed_seconds"]
    records = {
        "vehicles": list(vehicles.values()),
        "orders": list(orders.values()),
        "faults": faults,
    }
    return {k: csv_bytes(fields[k], records[k]) for k in TABLES}, not faults


def _prepare_service(config, files):
    """Read once, without creating a task. Both entry points validate the same bytes."""
    omit = config.get("omit", [])
    if not isinstance(omit, list) or not all(k in OPTIONAL_OUTPUT.values() for k in omit):
        raise ValueError("仅可取消保留车型、备注和故障代号。")
    if len(set(omit)) != len(omit) or type(config.get("contact", False)) is not bool:
        raise ValueError("可选字段重复或字段说明无效。")
    strategy = config.get("strategy", {})
    protection.validate(strategy, omit)
    comments, empty, profile = {}, False, None
    if len(files) == 1 and files[0].field == "sheet" and not config.get("contact"):
        _, fields, rows = _table(files[0])
        notes = annotations(config.get("annotations", {}), ["sheet"])
        profile = inspect_sheet(fields, rows, files[0].receipt, config, notes.get("sheet"))
        if profile["issues"]:
            return None, {}, profile
        try:
            labels = [c["label"] for c in profile["columns"]["sheet"]]
            tables, empty = _split(labels, rows)
        except ValueError as exc:
            profile["issues"].append(str(exc))
            return None, {}, profile
    elif len(files) == 3 and {f.field for f in files} == set(TABLES):
        if "vin_definition" in config:
            raise ValueError("标准三表须依据车辆主表核对车辆键，不能使用合并工单的 VIN 声明。")
        comments = annotations(config.get("annotations", {}), TABLES)
        if config.get("contact"):
            if "contact_col" in comments.get("orders", {}):
                raise ValueError("回访电话列已提供注释，请勿重复指定。")
            comments.setdefault("orders", {})["contact_col"] = "回访电话"
        tables = {}
        for f in files:
            body, headers, _ = _table(f)
            tables[f.field] = body
            if config.get("annotations"):
                bind_annotations(f.receipt, headers, comments.get(f.field, {}))
    else:
        raise ValueError("请上传单张合并工单，或分别提供车辆、工单和故障三张表。")
    # Never request an optional field absent from the supplied sheet.
    excluded = set(omit)
    for table, body in tables.items():
        headers, rows = csv_rows(body, table, allow_empty=empty and table == "faults")
        labels = {
            classify(h, comments.get(table, {}).get(h, ""), [r[i] for r in rows], kind=table)[
                "label"
            ]
            for i, h in enumerate(headers)
        }
        if OPTIONAL_INPUT[table] not in labels:
            excluded.add(OPTIONAL_OUTPUT[table])
    job = {
        "purpose": "restart_reproduction",
        "internal": {"orders_only": empty, "omit": sorted(excluded)},
        "comments": comments,
        "note_profile": CURRENT_DIALOGUE,
    }
    if strategy:
        protection.validate(strategy, excluded)
        job["internal"]["strategy"] = strategy
    return job, tables, profile


def inspect_fields(config: dict, files: list[Upload]) -> dict:
    """Read-only. Never disclose source headers, cell contents or client paths."""
    if (
        not isinstance(config, dict)
        or config.get("kind") != "service"
        or config.get("authorized") is not True
        or config.keys() - FIELD_OPTIONS - {"kind", "authorized"}
    ):
        raise ValueError("仅支持已确认本机处理权限的工单字段检查。")
    job, tables, profile = _prepare_service(config, files)
    if job:
        data, issues, counts = analyze_tables(
            {k + ".csv": body for k, body in tables.items()},
            job["comments"],
            layout_for(job),
            orders_only=job["internal"]["orders_only"],
            strategy=job["internal"].get("strategy"),
        )
        if not profile:
            profile = {"columns": data.columns, "counts": counts}
        profile["issues"] = issues
        if not issues:
            profile["linked"] = len(set(data.order_vehicles.values()))
            if data.strategy:
                profile["strategy_effects"] = protection.effects(data)
    return _field_summary(profile)


def _field_summary(profile):
    issues = profile["issues"]
    return {
        **profile,
        "status": "NEEDS_REVIEW" if issues else "READY",
        "issue_count": len(issues),
        "issues": issues[:30],
    }


class FieldClarification(ValueError):
    """A single unresolved vehicle key. No task or source file has been saved."""

    def __init__(self, profile):
        self.profile = _field_summary(profile)
        pos = profile["proposal"]["column"]
        super().__init__(f"合并工单第 {pos} 列的车辆键有歧义，请核对来源定义。")


def _service(source, config, files):
    job, tables, profile = _prepare_service(config, files)
    if not job:
        if profile.get("proposal"):
            raise FieldClarification(profile)
        raise ValueError(profile["issues"][0])
    for table, body in tables.items():
        (source / (table + ".csv")).write_bytes(body)
    return job


def _media(source, key, config, files):
    kind, scene = config["kind"], config.get("scene")
    if scene not in ("product_test", "perception"):
        raise ValueError("请指定研发测试或联网感知场景。")
    if not 1 <= len(files) <= (MAX_IMAGES if kind == "image" else 1):
        raise ValueError("每次可提交不超过 50 张图片，或一份视频。")
    assets, total = [], 0
    for i, file in enumerate(files, 1):
        if file.field != "media" or file.extension not in FORMATS[kind]:
            raise ValueError("文件类型不符。支持 JPG、JPEG、PNG 图片与 MP4、MOV、AVI、MKV 视频。")
        asset = f"A{i:03d}"
        signature = hashlib.sha256()
        name = asset + file.extension
        with (source / name).open("xb") as out:
            while chunk := file.stream.read(MIB):
                total += len(chunk)
                if total > MAX_UPLOAD or (kind == "image" and out.tell() + len(chunk) > 32 * MIB):
                    raise ValueError("每张图片最多 32 MiB，单次上传合计最多 512 MiB。")
                out.write(chunk)
                signature.update(chunk)
            if not out.tell():
                raise ValueError("影像文件为空。")
        file.receipt = {
            "key": asset,
            "bytes": (source / name).stat().st_size,
            "sha256": signature.hexdigest(),
        }
        assets.append({"asset_id": asset, "path": name, "type": kind})
    return {
        "purpose": "lane_change_review",
        "source_batch": key,
        "jurisdictions": ["CN"],
        "assessment_mode": "outbound_simulation" if config.get("rules") else "internal_review",
        "scene": scene,
        "item": ITEMS[scene][kind],
        "inputs": assets,
        "retain": ["front_video", "relative_time"] if kind == "video" else ["front_image"],
    }


def create(
    source: Path, key: str, config: dict, files: list[Upload], *, root=None, authority=None
) -> Path:
    if not isinstance(config, dict) or config.get("authorized") is not True:
        raise ValueError("提交前请确认有权在本机处理这批数据。")
    actor_id(config.get("actor"))
    kind = config.get("kind")
    allowed = {"kind", "actor", "authorized", "rules", "population"}
    allowed |= FIELD_OPTIONS if kind == "service" else {"scene"}
    if config.get("rules") is True:
        allowed.add("rule_inputs")
        if kind == "service":
            allowed.add("rule_scope")
    if (
        kind not in ("service", "image", "video")
        or config.keys() - allowed
        or type(config.get("rules", False)) is not bool
    ):
        raise ValueError("任务类型或处理范围无效。")
    rosters = [f for f in files if f.field == "collectors"]
    files = [f for f in files if f.field != "collectors"]
    job = (
        _service(source, config, files) if kind == "service" else _media(source, key, config, files)
    )
    if authority or rosters or "population" in config:
        job["population"] = register(config, rosters, root, authority)
    if kind == "service" and len(files) == 1:
        digest = files[0].receipt["sha256"]
        if digest in PAIR_DIGESTS:
            sample_scope = {"authority": authority} if authority else {"group": 0}
            job["population"] = {**sample_scope, "exercise": True, "outbound": "internal"}
        elif authority and digest == sha(EXAMPLE):
            # An unedited download template is a drill even if renamed.
            job["population"]["exercise"] = True
    if config.get("rules"):
        configure(job, config)
    job.update(
        job_id=key,
        processing_authorized=True,
        recipient="internal-review",
        authorization_ref=f"local-declaration-{key}",
    )
    path = source / "job.json"
    path.write_bytes(as_json(job))
    read_job(path)
    return path


def preflight(path, progress=None):
    job, files = read_job(path)
    sums = hashes(files) if job.get("auto_grade") or len(job.get("inputs", [])) > 1 else {}
    if "inputs" not in job:
        report = inspect_job(path, notes=True, classify_batch=True)
        layout = layout_for(job)
        preview = report.get("notes", {})
        return {
            **plan_for(job, report.get("classification"), sums),
            "population": public_scope(job),
            "counts": report["counts"],
            "linked": report["linked_vehicles"],
            "columns": report["columns"],
            "outputs": layout,
            **(
                {
                    "strategy": job["internal"]["strategy"],
                    "strategy_effects": report.get("strategy_effects", []),
                }
                if job.get("internal", {}).get("strategy")
                else {}
            ),
            "necessity": {k: NECESSITY[k][1] for fields in layout.values() for k in fields},
            "issues": report["issues"][:30],
            "note_rows": preview.get("review_rows", [])[:100],
            "note_matches": len(preview.get("matches", [])),
            "unsupported_notes": sorted(
                {
                    kind
                    for entry in preview.get("review_signals", ())
                    for kind in entry["classes"]
                    if kind in ("other_document", "payment_account")
                }
            ),
            "rules": "rule_facts" in job,
        }
    from ..media.pipeline import _frames

    assets, count = [], 0
    for item in job["inputs"]:
        key, info = item["asset_id"], {}
        n = 0
        with _frames(files[key], item["type"], inventory=info) as (shape, _, _, frames):
            for _ in frames:
                n += 1
                count += 1
                if count > MAX_FRAMES:
                    raise ValueError("单批视频超过 18,000 帧，请拆分后重试。")
                if progress:
                    progress("inspect", count)
        assets.append({"id": key, "frames": n, **shape, "inventory": info})
    return {
        **plan_for(job, media_profile(job["inputs"][0]["type"], assets, sums), sums),
        "population": public_scope(job),
        "counts": {"frames": count, "assets": len(assets)},
        "assets": assets,
        "outputs": job["retain"],
        "scene": job["scene"],
        "rules": job["assessment_mode"] == "outbound_simulation",
        "issues": [],
    }
