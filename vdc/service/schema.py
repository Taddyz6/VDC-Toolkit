"""Permitted inputs and projections for one purpose: restart reproduction."""

KEYS = {"vehicle_id", "vin"}
PRIVATE = {"phone", "address", "owner_name", "email", "plate", "id_card"}
ALLOW = {
    "vehicles": KEYS | PRIVATE | {"model"},
    "orders": KEYS | PRIVATE | {"order_id", "version", "note"},
    "faults": KEYS | {"order_id", "fault_id", "fault_code", "elapsed_seconds"},
}
REQUIRED = {
    "vehicles": {"vin"},
    "orders": {"order_id", "version"},
    "faults": {"order_id", "fault_code", "elapsed_seconds"},
}
ACTIONS = {
    "vin": "map",
    "vehicle_id": "resolve",
    "order_id": "map",
    "fault_id": "map",
    **dict.fromkeys(PRIVATE, "remove"),
    "note": "redact",
    "version": "retain",
    "model": "retain",
    "fault_code": "retain",
    "elapsed_seconds": "retain",
}

OUTPUT = {
    "vehicles": ["vehicle_alias", "model"],
    "orders": ["order_alias", "vehicle_alias", "version", "note"],
    "faults": ["fault_alias", "order_alias", "vehicle_alias", "fault_code", "elapsed_seconds"],
}

# Removing any other field would break the supported analysis.
OPTIONAL_OUTPUT = {"vehicles": "model", "orders": "note", "faults": "fault_alias"}
OPTIONAL_INPUT = {"vehicles": "model", "orders": "note", "faults": "fault_id"}
NECESSITY = {
    "vehicle_alias": ("same_vehicle", "核对同一车辆"),
    "order_alias": ("order_link", "关联工单与故障"),
    "model": ("test_setup", "核实车型配置"),
    "version": ("software_change", "比较升级前后版本"),
    "note": ("symptoms", "核对故障描述"),
    "fault_alias": ("event_link", "区分故障事件"),
    "fault_code": ("diagnosis", "核对故障类型"),
    "elapsed_seconds": ("timing", "还原事件顺序和间隔"),
}


def action_for(table: str, field: str, layout: dict) -> str:
    if field == OPTIONAL_INPUT[table] and OPTIONAL_OUTPUT[table] not in layout[table]:
        return "remove"
    return ACTIONS[field]
