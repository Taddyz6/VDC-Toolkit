"""Ground-truth scoring with safe, positional diagnostics instead of raw examples."""

from collections import Counter
from dataclasses import dataclass, field

from ..grading.cases import prepare
from ..grading.explain import NAMES
from ..policy import evaluate
from ..service.benchmark import EXACT
from ..service.catalog import LABELS
from ..service.classify import classify
from ..service.patterns import CONTEXTUAL, CURRENT_DIALOGUE
from ..service.preflight import column_issue, value_signals
from ..service.redact import folded_view, redact
from .datasets import PROTECTED

# Frozen answer vocabulary, independent of the running detector's output.
TOKENS = {
    "email": "[邮箱]",
    "plate": "[号牌]",
    "id_card": "[证件号]",
    "phone": "[电话]",
    "address": "[地址]",
    "owner_name": "[姓名]",
    "vin": "[VIN]",
    "vehicle_id": "[车辆编号]",
    "order_id": "[工单号]",
    "fault_id": "[故障编号]",
}
EXPECTED = {
    "observe": "仅核对标注实体",
    "redact": "按区间脱敏",
    "keep": "保持原样",
    "review": "转人工复核",
}
METRICS = {
    "classification": ("分类准确率", True),
    "field_miss": ("敏感字段漏识别率", False),
    "ambiguous": ("歧义列正确转复核率", True),
    "entity_miss": ("敏感信息漏识别率", False),
    "auto_miss": ("自动输出实体错漏率", False),
    "uncovered": ("自动输出未全遮实体率", False),
    "redaction": ("文本脱敏成功率", True),
    "keep": ("非敏感文本保留率", True),
    "review": ("应拦截文本转复核率", True),
    "held": ("敏感文本转复核率", None),
    "link": ("三表关联保持率", True),
    "masked": ("结构化脱敏成功率", True),
    "version": ("版本策略符合率", True),
    "model": ("车型策略符合率", True),
    "removed": ("直接标识移除率", True),
    "rule": ("分级条件判定准确率", True),
    "missing": ("缺项提示一致率", True),
    "face_miss": ("人脸漏遮率", False),
    "plate_miss": ("车牌漏遮率", False),
    "false_mask": ("误遮率", False),
    "empty": ("空帧误遮率", False),
    "face_false": ("人脸误遮率", False),
    "plate_false": ("车牌误遮率", False),
    "face_small": ("小人脸漏遮率", False),
    "plate_small": ("小车牌漏遮率", False),
    "face_detect": ("人脸检出率", True),
    "plate_detect": ("车牌检出率", True),
}


@dataclass
class Score:
    counts: dict = field(default_factory=dict)
    failures: list = field(default_factory=list)
    groups: dict = field(default_factory=dict)
    details: dict = field(default_factory=dict)

    def count(self, key, yes=0, total=1):
        pair = self.counts.setdefault(key, [0, 0])
        pair[0] += int(yes)
        pair[1] += total

    def fail(self, key, reason, expected, actual, **extra):
        self.failures.append(
            dict(key=key, reason=reason, expected=expected, actual=actual, **extra)
        )

    def result(self):
        return {
            "metrics": {
                k: {
                    "name": name,
                    "higher": higher,
                    "count": self.counts[k][0],
                    "total": self.counts[k][1],
                }
                for k, (name, higher) in METRICS.items()
                if k in self.counts
            },
            "details": self.details,
            "groups": self.groups,
            "failures": self.failures,
            "failed": len(self.failures),
        }


def _field(row, current):
    if not current:
        return EXACT.get(row["header"]), "按固定列名逐字匹配"
    vins = {v.upper() for v in row.get("vin_keys", [])}
    keys = set(row.get("id_keys", []))
    prediction = classify(
        row["header"],
        row["comment"],
        row["values"],
        kind=row["table"],
        vin_keys=vins if "vin_keys" in row else None,
        id_keys=keys if "id_keys" in row else None,
    )
    value = prediction["label"]
    signals, _ = value_signals(row["values"], vins, keys)
    # One independent column probe, not a whole table with required columns.
    if reason := column_issue(value, Counter([value]), signals, table=row["table"]):
        return None, reason
    return value, prediction["reason"]


def _expected(row):
    if "answer" in row:
        return row["answer"]
    parts, pos = [], 0
    for start, end, category in row["spans"]:
        parts.extend((row["text"][pos:start], TOKENS[category]))
        pos = end
    return "".join(parts) + row["text"][pos:]


def _spans(values):
    return "、".join(f"{LABELS[k]} [{i},{j})" for i, j, k in values) or "无区间"


def _held_reason(profile, text):
    if profile in CONTEXTUAL:
        from ..service import context

        if context.outside_scope(folded_view(text), profile=profile):
            return "证件或支付信息待核"
    return "人工拦截"


def _difference(spans, coverage):
    """Each non-covered span and its disjoint gaps. Both lists are ordered."""
    index = 0
    for span in spans:
        start, end, label = span
        cursor = start
        parts = []
        while index < len(coverage):
            left, right, _ = coverage[index]
            if left >= end:
                break
            if left > cursor:
                parts.append((cursor, left, label))
            cursor = max(cursor, right)
            if cursor >= end:
                break
            index += 1
        if cursor < end:
            parts.append((cursor, end, label))
        if parts:
            yield span, parts


def _overmask(stats, length, gold, actual):
    """Only evaluate the background of fully annotated, returned examples."""
    stats["rows"] += 1
    stats["background"] += length - sum(b - a for a, b, _ in gold)
    extra = []
    if actual != gold:
        for span, parts in _difference(actual, gold):
            stats["whole" if parts == [span] else "edge"] += 1
            extra.extend(parts)
    stats["affected"] += int(bool(extra))
    stats["characters"] += sum(b - a for a, b, _ in extra)
    return extra


def _note(score, key, row, profile):
    text, expected = row["text"], row["expect"]
    gold = [tuple(s) for s in row["spans"]]
    evidence = []
    try:
        output, _ = redact(text, {}, profile=profile, evidence=evidence)
        actual = [(s["start"], s["end"], s["label"]) for s in evidence]
        state = "redact" if actual else "keep"
    except ValueError:
        # No output, so partial recognition is not credited.
        state, output, actual = "review", None, []
    gaps = []
    extra = []
    if state != "review" and expected in ("redact", "keep"):
        extra = _overmask(score.details["overmask"], len(text), gold, actual)
    missed = Counter(gold) - Counter(actual)
    success = state == expected
    if expected in ("redact", "observe"):
        score.count("entity_miss", sum(missed.values()), len(gold))
        if expected == "observe":
            score.details["observe"] = score.details.get("observe", 0) + 1
            success = not missed
        else:
            success = success and output == _expected(row) and actual == gold
            score.count("redaction", success)
        score.count("held", state == "review")
        if state != "review":
            score.count("auto_miss", sum(missed.values()), len(gold))
            # A wider mask is a precision error, not an exposed original span.
            if missed:
                gaps = [span for span, _ in _difference(gold, actual)]
            score.count("uncovered", len(gaps), len(gold))
        for span in gold:
            group = score.groups.setdefault(
                span[2], {"missed": 0, "total": 0, "held": 0, "uncovered": 0}
            )
            group["uncovered"] += int(span in gaps)
            group["total"] += 1
            group["missed"] += int(span in missed)
            group["held"] += int(state == "review")
    else:
        if expected == "keep":
            success = success and output == text
        score.count(expected, success)
    if not success:
        if state == "review":
            reason = _held_reason(profile, text)
        elif expected == "review":
            reason = "应拦未拦"
        elif expected == "keep":
            reason = "过度替换"
        elif gaps:
            reason = "存在未全遮实体"
        elif missed:
            reason = "区间或类别不符"
        else:
            reason = "替换不一致"
        score.fail(
            key,
            reason,
            EXPECTED[expected] + (" · " + _spans(gold) if gold else ""),
            EXPECTED[state] + (" · " + _spans(actual) if actual else ""),
            labels=sorted({k for _, _, k in (gaps or list(missed) or actual) + extra}),
            **({"overmasked": _spans(extra)} if extra else {}),
            **({"uncovered": _spans(gaps)} if gaps else {}),
        )


def text_score(records, profile, progress):
    note_profile = {
        "reference": "standard",
        "extended": "cn_extended",
        "context": "cn_context",
        "dialogue": "cn_dialogue",
        "current": CURRENT_DIALOGUE,
    }[profile]
    score = Score()
    fields = records["fields"]
    if fields:
        for k in ("classification", "field_miss", "ambiguous"):
            score.count(k, 0, 0)
    for index, row in enumerate(fields, 1):
        gold = row["gold"]
        answer, why = _field(row, profile != "reference")
        if gold is None:
            score.count("ambiguous", answer is None)
        else:
            score.count("classification", gold == answer)
            if gold in PROTECTED or gold == "note":
                score.count("field_miss", answer not in PROTECTED and answer != "note")
        if answer != gold:
            score.fail(
                f"F{index:04}",
                "字段转复核" if not answer else "字段错分",
                LABELS.get(gold, "应转复核"),
                LABELS.get(answer, "转复核") + " · " + why,
                labels=[gold] if gold else [],
            )
        progress(index)
    if records["notes"]:
        score.details["overmask"] = dict.fromkeys(
            ("rows", "affected", "characters", "background", "whole", "edge"), 0
        )
        for k in ("entity_miss", "auto_miss", "uncovered", "redaction", "held", "keep", "review"):
            score.count(k, 0, 0)
    for index, row in enumerate(records["notes"], 1):
        _note(score, f"T{index:04}", row, note_profile)
        progress(len(fields) + index)
    return score


def rule_score(records, opa, progress):
    score = Score()
    score.details["checks"] = []
    for index, row in enumerate(records["cases"], 1):
        facts, calculations = prepare(row["case"])
        result = evaluate(facts, opa=opa, explain=True)
        trace = next(c for c in result["basis"]["rows"] if c["id"] == row["code"])
        expected = {None: "unknown", True: "hit", False: "clear_for_tested_rules"}[row["expected"]]
        state = trace["state"]
        good = state == expected
        clear = trace["missing"] == row["missing"]
        score.count("rule", good)
        score.count("missing", clear)
        key = f"R{index:04}"
        score.details["checks"].append(
            {
                "key": key,
                "title": row["title"],
                "code": row["code"],
                "expected": NAMES[expected],
                "actual": NAMES[state],
                "pass": good and clear,
                "basis": trace["criterion"],
                "note": " ".join([trace["explanation"], *(c["explanation"] for c in calculations)]),
                "observed": trace["observed"],
                "source": result["basis"]["reference"],
            }
        )
        if not good or not clear:
            score.fail(
                key,
                "分级判定" if not good else "补证缺项",
                NAMES[expected] + " · " + ",".join(row["missing"]),
                NAMES[state] + " · " + ",".join(trace["missing"]),
            )
        progress(index)
    return score
