"""Optional reductions of structured fields for internal diagnosis only."""

import re
from collections import Counter

_VERSION = re.compile(r"([vV]?[0-9]{1,8}\.[0-9]{1,8})\.[0-9]{1,8}(?:[._-][A-Za-z0-9]+)*")


def validate(strategy: dict, omit=()) -> None:
    if (
        not isinstance(strategy, dict)
        or strategy.keys() - {"version", "model_min"}
        or strategy.get("version", "minor") != "minor"
        or (
            "model_min" in strategy
            and (
                "model" in omit
                or type(strategy["model_min"]) is not int
                or strategy["model_min"] not in (2, 3, 5)
            )
        )
    ):
        raise ValueError("请核对版本泛化与低频车型抑制策略，已移除车型时不能设置车辆数门槛。")


def action(label, original, strategy):
    if original == "retain":
        if label == "model" and "model_min" in strategy:
            return "suppress_rare"
        if label == "version" and "version" in strategy:
            return "generalize"
    return original


def version(value, strategy):
    if not strategy.get("version"):
        return value
    match = _VERSION.fullmatch(value)
    if not match or len(value) > 64:
        raise ValueError(
            "版本泛化仅支持主.次.修订号格式（可含 v 前缀及构建后缀），请核实版本或调整策略。"
        )
    return match[1] + ".x"


def suppressed(master, used, strategy):
    """Count distinct vehicles present in the result, never repeated orders."""
    minimum = strategy.get("model_min")
    if not minimum:
        return frozenset()
    counts = Counter(master[vin].get("model") for vin in set(used))
    return frozenset(model for model, count in counts.items() if model and count < minimum)


def describe(strategy):
    choices = []
    if strategy.get("version"):
        choices.append("软件版本仅保留主、次版本")
    if minimum := strategy.get("model_min"):
        choices.append(f"本批关联车辆少于 {minimum} 辆的车型置空（按不同 VIN 统计）")
    return "，".join(choices)


def effects(data):
    """Preview lost distinctions on the approved join without disclosing identifiers."""
    impact = []
    if data.strategy.get("version"):
        original = set()
        reduced = set()
        visits = {}
        for row in data.tables["orders"]:
            vehicle = data.order_vehicles[row["order_id"]]
            value = row["version"]
            group = version(value, data.strategy)
            original.add(value)
            reduced.add(group)
            visits.setdefault((vehicle, group), set()).add(value)
        merged = len({vehicle for (vehicle, _), variants in visits.items() if len(variants) > 1})
        impact.append(
            f"预计 {len(data.order_vehicles):,} 张工单的版本由 {len(original):,} 种归为 {len(reduced):,} 组。"
            + (
                f"其中 {merged:,} 辆车的不同版本将无法区分，请核对是否影响升级前后分析。"
                if merged
                else "本批未发现同车多个版本合并。"
            )
        )
    if data.strategy.get("model_min"):
        used = set(data.order_vehicles.values())
        hidden = sum(data.master[v].get("model") in data.suppressed for v in used)
        impact.append(
            f"按 {len(used):,} 辆关联车辆去重，预计 {len(data.suppressed):,} 种低频车型涉及 {hidden:,} 辆车，相关车型值将置空。"
        )
    return impact
