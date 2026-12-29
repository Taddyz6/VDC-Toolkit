"""Value-free diagnostics for merged work orders before they become three CSVs."""

from collections import Counter

from ..files import as_json, csv_rows, parse_json, sha
from ..service import protection
from ..service.classify import classify, header_category, is_vin_format
from ..service.preflight import column_issue, value_signals
from ..service.schema import ACTIONS, OPTIONAL_INPUT, OPTIONAL_OUTPUT


def _candidate(headers, rows, digest):
    hints = [header_category(h) for h in headers]
    if hints.count("vehicle_key") != 1 or "vin" in hints:
        return None
    index = hints.index("vehicle_key")
    if not all(is_vin_format(row[index].strip()) for row in rows):
        return None
    return {"column": index + 1, "sha256": digest}


def _reason(samples, matches):
    if any(not value.strip() for value in samples):
        return "车辆键含空值，请补全并核对字段定义"
    if 0 < matches < len(samples):
        return "车辆键混合了不同格式，请核对是否混入内部编号或异常值"
    if not matches:
        return "车辆键格式不明确，请核对车辆表和来源字段定义"
    return "存在多个车辆键，请核对各列定义，明确标注 VIN 和内部编号"


def annotations(raw, tables):
    """Read optional source definitions without turning them into overrides."""
    if isinstance(raw, str):
        body = raw.encode()
        if len(body) > 32768:
            raise ValueError("字段注释文件不能超过 32 KiB。")
        if raw.lstrip("\ufeff \t\r\n").startswith("{"):
            raw = parse_json(body)
        else:
            headers, rows = csv_rows(body, "来源字段注释")
            if headers not in (["表", "字段名", "字段注释"], ["table", "header", "comment"]):
                raise ValueError(
                    "注释 CSV 表头应依次为表、字段名、字段注释。也可使用 JSON 数据字典。"
                )
            raw = {}
            for index, (name, column, value) in enumerate(rows, 1):
                item = raw.setdefault(name, {})
                if column in item:
                    raise ValueError(f"注释 CSV 第 {index} 条与已有列重复，请核对来源定义。")
                item[column] = value
    if not isinstance(raw, dict) or raw.keys() - set(tables) or len(as_json(raw)) > 32768:
        raise ValueError("字段注释只接受当前表的 CSV 或 JSON 定义，合计不能超过 32 KiB。")
    result = {}
    for key, items in raw.items():
        if (
            not isinstance(items, dict)
            or not 1 <= len(items) <= 64
            or not all(
                isinstance(column, str)
                and column.strip()
                and len(column) <= 256
                and isinstance(value, str)
                and value.strip()
                and value.isprintable()
                and len(value) <= 512
                for column, value in items.items()
            )
        ):
            raise ValueError("每张表可提供 1 至 64 条字段注释，每条不超过 512 个可打印字符。")
        result[key] = items.copy()
    return result


def bind_annotations(receipt, headers, notes):
    if notes:
        if notes.keys() - set(headers):
            raise ValueError("注释中的列名与当前表不完全对应，请核对原始表头。")
        receipt["annotations"] = {
            "columns": [i for i, h in enumerate(headers, 1) if h in notes],
            "sha256": sha(as_json(notes)),
        }


def inspect_sheet(headers, rows, receipt, config, notes=None):
    """Bind the only permitted manual clarification to one original CSV and column."""
    notes = notes or {}
    bind_annotations(receipt, headers, notes)
    candidate = _candidate(headers, rows, receipt["sha256"])
    if candidate and headers[candidate["column"] - 1] in notes:
        candidate = None
    declared = config.get("vin_definition")
    if "vin_definition" in config and (
        not candidate
        or not isinstance(declared, dict)
        or type(declared.get("column")) is not int
        or declared != candidate
    ):
        raise ValueError("VIN 字段声明与本次文件或列号不符，请重新检查字段。")
    removed = {
        name
        for table, name in OPTIONAL_INPUT.items()
        if OPTIONAL_OUTPUT[table] in config.get("omit", [])
    }
    columns = []
    for pos, header in enumerate(headers, 1):
        samples = [row[pos - 1] for row in rows]
        clarify = declared is not None and declared["column"] == pos
        comment = "车辆识别代号" if clarify else notes.get(header, "")
        col = dict(classify(header, comment, samples, kind="vehicles"))
        formats, _ = value_signals(samples, (), ())
        col.update(column=pos, format_hits=formats, master_hits={})
        if clarify:
            col.update(declared=True, reason="申请人按来源字段定义声明为车辆识别代号，格式一致")
        elif not col["label"] and header not in notes and header_category(header) == "vehicle_key":
            if candidate:
                col["reason"] = "格式符合 VIN，缺少来源字段定义"
            else:
                col["reason"] = _reason(samples, sum(is_vin_format(v.strip()) for v in samples))
        columns.append(col)
    frequency = Counter(col["label"] for col in columns)
    issues = []
    for col in columns:
        label = col["label"]
        if issue := column_issue(label, frequency, col["format_hits"]):
            col.update(label=None, reason=issue)
        if not col["label"]:
            issues.append(f"合并工单第 {col['column']} 列待核对，{col['reason']}。")
        if label == "vehicle_id" and not frequency["vin"] and not candidate:
            issues.append("内部编号不能代替 VIN。请同时提供 VIN，或改用带车辆主表的三张表。")
        col["action"] = "remove" if col["label"] in removed else ACTIONS.get(col["label"], "review")

        col["action"] = protection.action(col["label"], col["action"], config.get("strategy", {}))

    result = {"columns": {"sheet": columns}, "counts": {"sheet": len(rows)}, "issues": issues}
    if candidate and not declared and len(issues) == 1:
        result["proposal"] = candidate
    if not issues:
        receipt["positions"] = {c["label"]: c["column"] for c in columns}
    if not issues and not declared:
        for column in columns:
            i = column["column"]
            if column["label"] == "vin" and header_category(headers[i - 1]) != "vin":
                receipt["vin_definition"] = {"column": i, "format_hits": column["nonempty"]}
    if declared:
        receipt["vin_definition"] = {"column": declared["column"], "format_hits": len(rows)}
    return result


def vin_column(plan):
    """Read the scope-bound column, including plans from before this feature."""
    for file in plan.get("receipt", ()):
        if file["key"] == "sheet" and "vin_definition" in file:
            return file["vin_definition"]["column"]
    return None


def matches_declaration(column, record):
    if column is None:
        return "verified_vin_column" not in record
    value = record.get("verified_vin_column")
    return type(value) is int and value == column
