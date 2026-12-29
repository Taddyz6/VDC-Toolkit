"""Bounded evaluation inputs. No file paths, executable rules or remote URLs."""

import json
import re
from dataclasses import dataclass

from ..files import SAFE_ID, TABLES, as_json, parse_json, sha
from ..service.classify import is_vin_format
from ..service.schema import ACTIONS, KEYS, PRIVATE
from .probes import rule_cases, service_cases

MAX_JSON = 6 * 1024**2
MAX_MEDIA = 32 * 1024**2
MAX_FRAMES = 600
FORMAT = "vdc.eval.v1"
PROTECTED = PRIVATE | KEYS | {"order_id", "fault_id"}
EXTENSIONS = {
    ".mp4": "video",
    ".mkv": "video",
    ".mov": "video",
    ".avi": "video",
    ".jpg": "image",
    ".jpeg": "image",
    ".png": "image",
}
SOURCES = {
    "synthetic": "自建合成",
    "open": "公开资料",
    "open_synthetic": "公开合成",
    "authorized": "本地授权",
}
BUILTINS = {
    "service": ("工单字段与敏感文本", "text", "合成字段、歧义键、文本替换与拦截"),
    "structured": ("三表关联与最小化", "structured", "重复维修、混合车辆键、罕见车型与补丁版本"),
    "grading": ("分级条件边界", "grading", "产品测试、主体规模、车辆关联与融合前提"),
    "photos": ("路测图片 · 合成", "image", "公开素材合成的静态目标与空场景"),
    "clip": ("路测视频 · 合成", "video", "公开素材合成的小目标、遮挡与空帧"),
}
MEDIA_INDICES = {
    "photos": (0, 16, 32, 42, 55, 64, 97, 132, 157, 185, 240, 252),
    "clip": (*range(12), *range(96, 108), *range(240, 244)),
}
NAME = re.compile(r"[A-Za-z0-9一-龥][A-Za-z0-9一-龥 ·_.-]{0,39}")
REVISION = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,23}")


def compact(value):
    return json.dumps(
        value, ensure_ascii=False, separators=(",", ":"), sort_keys=True, allow_nan=False
    ).encode()


def check(condition):
    if not condition:
        raise ValueError("请核对测试集格式、字段类型、标注边界或数量限制。")


def label(name, revision, source):
    if not (
        isinstance(name, str)
        and NAME.fullmatch(name)
        and name.strip() == name
        and isinstance(revision, str)
        and REVISION.fullmatch(revision)
        and isinstance(source, str)
        and source in SOURCES
    ):
        raise ValueError("请用简短的非敏感名称和字母数字版本号标记来源。")


@dataclass(frozen=True)
class Sample:
    kind: str
    records: dict
    data: bytes = b""

    @property
    def total(self):
        return sum(
            len(self.records.get(k, [])) for k in ("fields", "notes", "cases", "frames", "models")
        )

    @property
    def digest(self):
        return sha(compact([self.kind, self.records, sha(self.data)]))


def _string(value, limit, *, empty=False):
    return (
        isinstance(value, str)
        and len(value) <= limit
        and (empty or bool(value.strip()))
        and not re.search(r"[\x00\ud800-\udfff]", value)
    )


def _field(row):
    check(
        isinstance(row, dict)
        and {"table", "header", "values", "gold"} <= row.keys()
        and not row.keys() - {"table", "header", "values", "gold", "comment", "vin_keys", "id_keys"}
    )
    check(
        row["table"] in TABLES
        and _string(row["header"], 128)
        and _string(row.get("comment", ""), 512, empty=True)
        and (row["gold"] is None or isinstance(row["gold"], str) and row["gold"] in ACTIONS)
    )
    for key in ("values", "vin_keys", "id_keys"):
        values = row.get(key, [])
        check(
            isinstance(values, list)
            and len(values) <= 128
            and all(
                _string(v, 512 if key == "values" else 128, empty=key == "values") for v in values
            )
        )
        if key == "vin_keys":
            check(all(is_vin_format(v) for v in values))
    return {"comment": "", **row}


def _note(row):
    check(isinstance(row, dict) and row.keys() == {"text", "expect", "spans"})
    text, expect, spans = row["text"], row["expect"], row["spans"]
    check(
        _string(text, 2048)
        and expect in ("redact", "keep", "review", "observe")
        and isinstance(spans, list)
        and len(spans) <= 32
        and (expect in ("redact", "observe")) == bool(spans)
    )
    end = 0
    for s in spans:
        check(
            isinstance(s, list)
            and len(s) == 3
            and type(s[0]) is type(s[1]) is int
            and end <= s[0] < s[1] <= len(text)
            and text[s[0] : s[1]].strip()
            and isinstance(s[2], str)
            and s[2] in PROTECTED
        )
        end = s[1]
    return row


def _scenario(index, row):
    from ..grading.cases import prepare
    from ..grading.dictionary import fields_for, lookup

    check(
        isinstance(row, dict)
        and row.keys() == {"case", "code", "expected", "missing"}
        and (row["expected"] is None or type(row["expected"]) is bool)
    )
    facts, _ = prepare(row["case"])
    family = lookup(facts)
    check(family and isinstance(row["code"], str) and row["code"] in family["rules"])
    missing = row["missing"]
    check(
        isinstance(missing, list)
        and all(k in fields_for(family) for k in missing)
        and sorted(set(missing)) == missing
        and bool(missing) == (row["expected"] is None)
    )
    return dict(row, title=f"{family['name']} · 条件样例 {index}")


def text_set(raw):
    check(0 < len(raw) <= MAX_JSON)
    obj = parse_json(raw)
    if obj.get("format") == FORMAT and obj.keys() == {"format", "cases"}:
        cases = obj["cases"]
        check(isinstance(cases, list) and 1 <= len(cases) <= 100)
        return Sample("grading", {"cases": [_scenario(i, row) for i, row in enumerate(cases, 1)]})
    if obj.get("format") == FORMAT and obj.keys() == {"format", "models"}:
        models = obj["models"]
        check(
            isinstance(models, list)
            and 2 <= len(models) <= 200
            and all(
                _string(m, 40)
                and re.fullmatch(r"[A-Za-z0-9一-龥][A-Za-z0-9一-龥._ /-]{0,39}", m)
                and m.strip() == m
                for m in models
            )
        )
        return Sample("structured", {"models": models, "schema": 1})
    check(obj.get("format") == FORMAT and not obj.keys() - {"format", "fields", "notes"})
    fields, notes = obj.get("fields", []), obj.get("notes", [])
    check(
        isinstance(fields, list)
        and isinstance(notes, list)
        and 0 < len(fields) + len(notes) <= 5000
    )
    return Sample(
        "text", {"fields": [_field(r) for r in fields], "notes": [_note(r) for r in notes]}
    )


def media_set(raw, media, ext):
    from ..media.metrics import _boxes

    check(0 < len(raw) <= MAX_JSON and 0 < len(media) <= MAX_MEDIA and ext in EXTENSIONS)
    source, rows, asset = sha(media), [], None
    for i, line in enumerate(raw.splitlines()):
        check(i < MAX_FRAMES and len(line) < 65536)
        row = parse_json(line)
        check(
            row.keys() == {"asset_id", "source_sha256", "frame", "objects"}
            and isinstance(row["asset_id"], str)
            and SAFE_ID.fullmatch(row["asset_id"])
            and type(row["frame"]) is int
            and row["frame"] == i
            and isinstance(row["objects"], list)
            and len(row["objects"]) <= 64
        )
        if i == 0:
            asset = row["asset_id"]
        if row["source_sha256"] != source or row["asset_id"] != asset:
            raise ValueError("标注必须对应同一份影像文件，且源文件摘要须与实际内容一致。")
        for obj in _boxes(row, "objects", 32768, 32768):
            check(obj.keys() == {"kind", "track_id", "box"} and SAFE_ID.fullmatch(obj["track_id"]))
        # Do not persist identifying asset names. Geometries are checked against
        # actual decoded dimensions and complete frame order during the run.
        rows.append({**row, "asset_id": "A01"})
    check(rows and (EXTENSIONS[ext] == "video" or len(rows) == 1))
    return Sample(EXTENSIONS[ext], {"frames": rows, "ext": ext}, media)


def builtin(key):
    kind = BUILTINS[key][1]
    if key == "service":
        return Sample(kind, service_cases())
    if key == "grading":
        return Sample(kind, {"cases": rule_cases()})
    if key == "structured":
        return Sample(
            kind,
            {"models": ["Test-A", "Test-A", "Test-B", "Test-C", "Test-C", "Test-C"], "schema": 1},
        )
    return Sample(kind, {"frames": list(MEDIA_INDICES[key]), "composite": 1})


def template():
    return as_json(
        {
            "format": FORMAT,
            "fields": [
                {
                    "table": "orders",
                    "header": "vehicle_id",
                    "comment": "车辆识别代号",
                    "values": ["ZZZ90000000000001"],
                    "gold": "vin",
                },
                {
                    "table": "orders",
                    "header": "vehicle_id",
                    "values": ["ZZZ90000000000001"],
                    "gold": None,
                },
            ],
            "notes": [
                {
                    "text": "回访电话：19900000001。",
                    "expect": "redact",
                    "spans": [[5, 16, "phone"]],
                },
                {"text": "车机重启。", "expect": "keep", "spans": []},
            ],
        }
    )
