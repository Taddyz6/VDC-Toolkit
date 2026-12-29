"""Field dictionary, observed column evidence and source-to-output lineage."""

from .. import __version__
from ..files import TABLES
from .classify import header_terms
from .schema import ACTIONS, ALLOW, KEYS, NECESSITY, OPTIONAL_INPUT

TABLE_NAMES = {"vehicles": "车辆表", "orders": "工单表", "faults": "故障表"}
ACTION_NAMES = {
    "map": "代号映射",
    "resolve": "查主表",
    "retain": "保留",
    "generalize": "泛化至次版本",
    "suppress_rare": "按车辆数抑制低频车型",
    "suppress": "低频车型置空",
    "remove": "删除整列",
    "redact": "片段替换",
    "no_match": "未命中或空值",
    "exclude": "排除整行",
}
LABELS = {
    "vin": "车辆识别代号",
    "vehicle_id": "内部车辆编号",
    "order_id": "工单号",
    "fault_id": "故障事件编号",
    "phone": "电话",
    "owner_name": "车主姓名",
    "email": "邮箱",
    "address": "地址",
    "id_card": "证件号码",
    "plate": "车牌号码",
    "model": "车型",
    "version": "软件版本",
    "note": "故障描述",
    "fault_code": "故障码",
    "elapsed_seconds": "相对秒数",
    "vehicle_alias": "车辆代号",
    "order_alias": "工单代号",
    "fault_alias": "事件代号",
}
_TO_ALIAS = {"vin": "vehicle_alias", "order_id": "order_alias", "fault_id": "fault_alias"}


def dictionary():
    aliases, ambiguous = header_terms()
    return {
        "version": __version__,
        "purpose": "restart_reproduction",
        "ambiguous_vehicle_keys": ambiguous,
        "vehicle_key_review": "先核对字段定义和注释。业务表中无明确说明的车辆键须唯一匹配主表中的同一种键。",
        "elements": {
            field: {
                "name": LABELS[field],
                "aliases": aliases[field],
                "tables": [table for table in TABLES if field in ALLOW[table]],
                "default_action": action,
                **({"omitted_action": "remove"} if field in OPTIONAL_INPUT.values() else {}),
            }
            for field, action in ACTIONS.items()
        },
        "outputs": {
            name: {"name": LABELS[name], "necessity": code, "reason": why}
            for name, (code, why) in NECESSITY.items()
        },
    }


def target(name, field, action):
    if action == "remove":
        return None
    if field == "vehicle_id":
        return "vehicle_alias" if name == "orders" else None
    return _TO_ALIAS.get(field, field)


def _inputs(table, output, sources):
    if output == "vehicle_alias":
        origins = ["vehicles.vin"]
        if table != "vehicles":
            origins.extend(f"orders.{k}" for k in sorted(sources["orders"].keys() & KEYS))
            if "vehicle_id" in sources["orders"]:
                origins.append("vehicles.vehicle_id")
        if table == "faults":
            origins.extend(["orders.order_id", "faults.order_id"])
        return origins
    if output == "order_alias" and table == "faults":
        return ["orders.order_id", "faults.order_id"]
    source = next((key for key, value in _TO_ALIAS.items() if value == output), output)
    return [f"{table}.{source}"]


def trace(data, comparison):
    sources, lineage = {}, {}
    for t in TABLES:
        verified = comparison["tables"][t]
        sources[t] = {}
        for column in data.columns[t]:
            field = column["label"]
            sources[t][field] = {
                **column,
                "name": LABELS[field],
                "source_rows": len(data.tables[t]),
                "approved_action": verified.get("source_actions", {}).get(field),
                "observed": verified.get("observed", {}).get(field, {}),
                "output": target(t, field, column["action"]),
            }
        lineage[t] = {}
        for output in data.layout[t]:
            entry = {
                "inputs": _inputs(t, output, sources),
                "necessity": NECESSITY[output][0],
                "name": LABELS[output],
                "reason": NECESSITY[output][1],
            }
            if t == "faults" and output == "vehicle_alias":
                entry["cross_checks"] = [f"faults.{k}" for k in sorted(sources[t].keys() & KEYS)]
                if "vehicle_id" in sources[t]:
                    entry["cross_checks"].append("vehicles.vehicle_id")
            lineage[t][output] = entry
    return {
        "version": __version__,
        "purpose": "restart_reproduction",
        "scope_sha256": comparison["scope"].get("record_sha256"),
        "sources": sources,
        "lineage": lineage,
    }
