"""Check one set of aggregate facts against the bundled local OPA rules."""

import json
import math
import subprocess
from pathlib import Path

from .files import file_digest

_POLICY = Path(__file__).with_name("policy.rego")
_FLAGS = {
    "area",
    "area_inferred",
    "geo_inferred",
    "traffic",
    "prefecture_economy",
    "law",
    "law_inferred",
    "recoverable",
    "linked_person",
}
_COUNTS = {
    "days",
    "face_short_px",
    "plate_short_px",
    "domestic_vehicles",
    "source_images",
    "outbound_ytd_people",
    "domestic_people",
}
_FACTS = _FLAGS | _COUNTS | {"source_real_hours"}
_HITS = {f"R{i}" for i in range(1, 10)} | {"VIN", "PI"}


def encode_facts(facts: dict) -> bytes:
    if not isinstance(facts, dict) or facts.keys() - (_FACTS | {"scene", "item"}):
        raise ValueError("规则输入须为仅含已定义字段的 JSON 对象")
    for key, value in facts.items():
        if value is None:
            continue
        if key in {"scene", "item"}:
            if not isinstance(value, str):
                raise ValueError("场景与数据项须为字符串")
        elif key in _FLAGS:
            if not isinstance(value, bool):
                raise ValueError("规则中的判断条件须为布尔值")
        elif key == "source_real_hours":
            finite_float = type(value) is float and math.isfinite(value)
            if (type(value) is not int and not finite_float) or value < 0:
                raise ValueError("原始影像时长须为非负有限数")
        elif type(value) is not int or value < 0:
            raise ValueError("计数和像素尺寸须为非负整数")
    try:
        return json.dumps(facts, allow_nan=False).encode()
    except (ValueError, TypeError):
        raise ValueError("规则输入无法编码") from None


def rule_hash():
    return file_digest(_POLICY)


def valid_result(data: object) -> bool:
    if not isinstance(data, dict) or data.keys() != {"state", "hits", "missing"}:
        return False
    hits, missing = data["hits"], data["missing"]
    for fields, allowed in ((hits, _HITS), (missing, _FACTS | {"scene_item_review"})):
        if not isinstance(fields, list) or not all(
            isinstance(f, str) and f in allowed for f in fields
        ):
            return False
        if fields != sorted(set(fields)):
            return False
    state = "hit" if hits else "unknown" if missing else "clear_for_tested_rules"
    return data["state"] == state


def evaluate(facts: dict, *, opa: str = "opa") -> dict:
    """Return hits and missing facts. Even a clear result never authorizes release."""
    payload = encode_facts(facts)
    try:
        result = subprocess.run(
            [
                opa,
                "eval",
                "--format=raw",
                "--fail",
                "--strict",
                "--strict-builtin-errors",
                "--stdin-input",
                "--data",
                str(_POLICY),
                "data.vdc.decision",
            ],
            input=payload,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=10,
            check=True,
        )
    except FileNotFoundError:
        raise ValueError("未找到本地 OPA，请安装 OPA 1.x 或指定 --opa") from None
    except subprocess.TimeoutExpired:
        raise ValueError("本地 OPA 求值超时") from None
    except (OSError, ValueError, subprocess.CalledProcessError):
        raise ValueError("本地 OPA 执行失败，请核对程序和规则文件") from None
    try:
        decision = json.loads(result.stdout)
    except (ValueError, RecursionError):
        raise ValueError("本地 OPA 返回内容无法解析") from None
    if not valid_result(decision):
        raise ValueError("本地 OPA 返回的判断结构无效")
    return decision
