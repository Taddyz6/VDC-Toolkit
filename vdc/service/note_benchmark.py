"""Deterministic synthetic text regression. Never accepts user notes."""

from collections import Counter

from ..files import as_json, sha
from .patterns import PROFILES
from .redact import redact

# A literal followed by (label, original value, expected marker) describes gold
# offsets without reading any expressions or token definitions from the writer.
_REPLACE = (
    ("回访：", ("phone", "19900000001", "[电话]"), "，车机重启。"),
    ("请拨 ", ("phone", "199 0000 0001", "[电话]")),
    ("联系 ", ("phone", "＋８６ １９９．００００．０００１", "[电话]")),
    ("SUV ", ("phone", "199-0000-0001", "[电话]"), "，故障码为 P0420。"),
    ("电话：", ("phone", "0086-19900000001", "[电话]")),
    ("电话 ", ("phone", "010-00000001", "[电话]")),
    ("座机 ", ("phone", "021-0000-0001 转 0023", "[电话]")),
    ("座机 ", ("phone", "010-00000001#1234", "[电话]")),
    ("备用 ", ("phone", "19900000001 ext. 093", "[电话]")),
    ("车架号 ", ("vin", "LTEST770000000001", "[VIN]")),
    ("VIN：", ("vin", "ltest770000000001", "[VIN]"), "，版本 2.1"),
    ("VIN", ("vin", "LTEST770000000001", "[VIN]")),
    ("姓名：", ("owner_name", "甲乙", "[姓名]"), "，车机重启。"),
    ("车主为", ("owner_name", "示例甲", "[姓名]"), "；导航异常。"),
    ("交车点：", ("address", "示例区测试路9号", "[地址]"), "，重启。"),
    ("上门地点 ", ("address", "测试市样例小区1栋", "[地址]")),
    ("联系人：", ("owner_name", "甲乙", "[姓名]"), "，电话：", ("phone", "19900000001", "[电话]")),
    ("回访 ", ("phone", "19900000001", "[电话]"), "，备用 ", ("phone", "199-0000-0001", "[电话]")),
    ("车牌：", ("plate", "京A00000", "[号牌]")),
    ("号牌：", ("plate", "粤Ｂ１２３４５６", "[号牌]")),
    ("车牌 ", ("plate", "京 A·00000", "[号牌]")),
    ("车牌号 ", ("plate", "京A-1234警", "[号牌]")),
    ("邮箱 ", ("email", "test+case@example.invalid", "[邮箱]")),
    ("🔧 邮件：", ("email", "test-19900000001@example.invalid", "[邮箱]"), "。"),
    ("证件号码：", ("id_card", "00000020000101000X", "[证件号]")),
    ("登记 ", ("id_card", "000000 20000101 000X", "[证件号]")),
    ("车辆识别码：", ("vin", "LTES T770 000000001", "[VIN]")),
    ("备用 ", ("phone", "199·0000·0001", "[电话]")),
    ("联系 ", ("phone", "(010) 00000001", "[电话]")),
    ("车牌：", ("plate", "粤A12345", "[号牌]"), "，回访 ", ("phone", "19900000001", "[电话]")),
)
_KEEP = (
    "",
    "故障码 P0420，车机首次重启。",
    "车机版本 v1.2.0",
    "版本19900000003",
    "软件版本 v19900000001",
    "USB 断开，12 秒后恢复",
    "导航黑屏后重新启动。",
    "工单无需回访",
    "在 3600 秒和 3612 秒各发生一次重启",
    "复查[电话]，已替换[地址]。",
)
_REVIEW = (
    "联系 user @ example.invalid",
    "邮件 a..b@example.invalid",
    "境外 +44 19900000001",
    "回访电话：+81-0000000",
    "联系 199\n0000 0001",
    "车主电话：一九九零零零零零零零一",
    "装车前车架号：LTES-123",
    "联系人李同学待确认",
    "车牌号：京A12??",
    "上门地址：示例路1号车机重启",
    "电话 19900000001-1234",
    "姓名：甲乙\u202e",
)


def _answer(parts):
    text, expected, spans = "", "", []
    for part in parts:
        if isinstance(part, str):
            text += part
            expected += part
        else:
            label, value, token = part
            spans.append((len(text), len(text) + len(value), label))
            text += value
            expected += token
    return text, expected, spans


def _score(profile):
    counts = Counter(
        dict.fromkeys(("exact", "held", "incorrect_output", "unchanged", "unsafe_auto"), 0)
    )
    for parts in _REPLACE:
        text, expected, spans = _answer(parts)
        evidence = []
        try:
            result, _ = redact(text, {}, profile=profile, evidence=evidence)
        except ValueError:
            counts["held"] += 1
            continue
        actual = [(hit["start"], hit["end"], hit["label"]) for hit in evidence]
        counts["exact" if result == expected and actual == spans else "incorrect_output"] += 1
    for text in _KEEP:
        try:
            counts["unchanged"] += int(redact(text, {}, profile=profile) == (text, {}))
        except ValueError:
            pass
    for text in _REVIEW:
        try:
            redact(text, {}, profile=profile)
        except ValueError:
            continue
        counts["unsafe_auto"] += 1
    return dict(counts)


def benchmark_notes():
    return {
        "dataset": "synthetic-service-notes-v1",
        "fixture_sha256": sha(as_json([_REPLACE, _KEEP, _REVIEW])),
        "redact_rows": len(_REPLACE),
        "keep_rows": len(_KEEP),
        "review_rows": len(_REVIEW),
        "definition": "逐条核对完整替换文本、类别及原文区间。单独统计应保持原样及应转复核的样例。仅用于合成回归。",
        **{profile: _score(profile) for profile in PROFILES},
    }
