"""Bounded file readers. Keep source values out of flow labels, decisions and logs."""

from __future__ import annotations

import codecs
import csv
import io
import json
import math
import re
import unicodedata
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path

from ..service import patterns
from ..service.classify import header_category
from ..service.redact import folded_view, redact
from . import sheet
from .errors import FlowError

MAX_BYTES = 8 * 1024 * 1024
MAX_FIELDS = 256
MAX_CELLS = 50_000
MAX_VALUE = 8192

# A leading sign on a simple signed number is not a spreadsheet expression.
_SIGNED_NUMBER = re.compile(r"[+-][0-9]+(?:\.[0-9]+)?")
_BREAKS = re.compile(r"(\r\n|\n|\r)")


_TERMS = {
    "latitude": "纬度 latitude lat gps_lat gps_latitude",
    "longitude": "经度 longitude lon lng gps_lon gps_lng gps_longitude",
    "owner_name": "姓名 姓名信息 联系人 driver_name passenger_name user_name 司机姓名 驾驶员姓名",
    "phone": "手机号 mobile 手机 联系方式 联系人电话",
    "address": "现住址 住址 送货地址 收货地址",
    "note": "文本 内容 消息 对话 text message content dialog dialogue query",
}


def _normalized(value):
    return re.sub(r"[\s_-]+", "", unicodedata.normalize("NFKC", value).casefold())


_EXTRA = {_normalized(s): label for label, terms in _TERMS.items() for s in terms.split()}


def header_hint(key):
    return header_category(key) or _EXTRA.get(_normalized(key))


def _check(value):
    if isinstance(value, float) and not math.isfinite(value):
        raise FlowError("数据中包含不可表示的数值。")
    if isinstance(value, str) and (
        len(value) > MAX_VALUE
        or any(
            ch not in "\r\n\t" and unicodedata.category(ch) in ("Cc", "Cs", "Cf")
            for ch in value
            if not ch.isprintable()
        )
    ):
        raise FlowError("单个值或文本行不得超过 8,192 字符，请移除不可见控制符。")


def _spreadsheet(value):
    if not isinstance(value, str):
        return
    text = unicodedata.normalize("NFKC", value).strip()
    if text.startswith(("=", "+", "-", "@")) and not _SIGNED_NUMBER.fullmatch(text):
        raise FlowError("表格中存在可能被执行的公式文本，请将其移除后重试。")


def _header(key):
    if not isinstance(key, str) or not key.strip() or len(key) > 96 or not key.isprintable():
        raise FlowError("字段名必须是 1 至 96 个可打印字符。")
    _spreadsheet(key)
    if header_hint(key):
        return
    try:
        _, counts = redact(key, {}, profile=patterns.CURRENT_DIALOGUE)
    except ValueError:
        counts = True
    if counts or patterns.whole_value(folded_view(key.strip())):
        raise FlowError("字段名或 JSON 键疑似包含敏感值，请先以固定字段名代替。")


@dataclass
class Field:
    header: str
    position: str
    cells: list[int] = field(default_factory=list)


@dataclass
class Table:
    """Address every cell by index. Layout never enters API responses."""

    suffix: str
    bom: bool
    fields: dict[tuple, Field] = field(default_factory=dict)
    values: list = field(default_factory=list)
    locations: list[int] = field(default_factory=list)
    layout: list = field(default_factory=list)
    rows: int = 0
    characters: int = 0

    def add(self, key, value, row):
        if len(self.values) >= MAX_CELLS:
            raise FlowError("每个文件最多处理 50,000 个数据单元。")
        _check(value)
        if isinstance(value, str):
            # Repeated shared strings can greatly exceed the total XML size.
            self.characters += len(value)
            if self.characters > MAX_BYTES:
                raise FlowError("文本展开后超过单文件 8,388,608 字符上限。")
        idx = len(self.values)
        self.values.append(value)
        self.locations.append(row)
        if value is not None and str(value).strip():
            self.fields[key].cells.append(idx)
        return idx

    def column(self, key, header, name):
        if len(self.fields) >= MAX_FIELDS:
            raise FlowError("每个文件最多处理 256 个字段。")
        self.fields[key] = Field(header, name)

    def grid(self, index, rows):
        headers = next(rows, None)
        if not headers or len(headers) > MAX_FIELDS:
            raise FlowError("请提供带首行字段名的数据表，每张表最多 256 列。")
        for name in headers:
            _header(name)
        if len({name.strip().casefold() for name in headers}) != len(headers):
            raise FlowError("同一张表的字段名不能重复。")
        prefix = f"表 {index} · " if self.suffix == ".xlsx" else ""
        for col, header in enumerate(headers, 1):
            self.column((index, col), header, f"{prefix}第 {col} 列")
        output = []
        for line, row in enumerate(rows, 2):
            if len(row) < len(headers) and self.suffix == ".xlsx":
                row.extend([None] * (len(headers) - len(row)))
            if len(row) != len(headers):
                raise FlowError(f"{prefix}第 {line} 行与字段列数不一致。")
            self.rows += 1
            ids = []
            for col, value in enumerate(row, 1):
                _spreadsheet(value)
                ids.append(self.add((index, col), value, self.rows))
            output.append(ids)
        self.layout.append((headers, output))

    def text(self, body):
        self.column((), "note", "正文")
        if max(body.count("\r"), body.count("\n")) > MAX_CELLS:
            raise FlowError("文本超过 50,000 行，请拆分后重试。")
        parts = _BREAKS.split(body)
        for i in range(0, len(parts), 2):
            line = parts[i]
            if not line and i == len(parts) - 1:
                break
            self.rows += int(bool(line.strip()))
            cell = self.add((), line, i // 2 + 1)
            self.layout.append((cell, parts[i + 1] if i + 1 < len(parts) else ""))

    def json(self, body):
        seen = set()
        containers = 0

        def pairs(items):
            obj = {}
            for key, value in items:
                if key in obj:
                    raise FlowError("JSON 不能包含重复的键。")
                if key not in seen:
                    if len(seen) >= MAX_FIELDS:
                        raise FlowError("JSON 字段过多，请拆分后再提交。")
                    _header(key)
                    seen.add(key)
                obj[key] = value
            return obj

        def walk(node, path, record, depth):
            nonlocal containers
            if depth > 24:
                raise FlowError("JSON 最多处理 24 层嵌套。")
            if isinstance(node, (dict, list)):
                containers += 1
                if containers > MAX_CELLS:
                    raise FlowError("JSON 容器数量过多，请拆分后再提交。")
                if isinstance(node, list):
                    return [walk(v, path, record, depth + 1) for v in node]
                record = containers
                return {key: walk(v, (*path, key), record, depth + 1) for key, v in node.items()}
            if path not in self.fields:
                self.column(path, path[-1] if path else "note", f"JSON 字段 {len(self.fields) + 1}")
            self.rows += 1
            return self.add(path, node, record)

        if body.count("[") + body.count("{") > 2 * MAX_CELLS:
            raise FlowError("JSON 容器数量过多，请拆分后再提交。")

        def parse_decimal(token):
            value = float(token)
            if not math.isfinite(value) or Decimal(str(value)) != Decimal(token):
                raise FlowError("JSON 小数超出安全精度，请将需要保留原始精度的字段改为字符串。")
            return value

        data = json.loads(body, object_pairs_hook=pairs, parse_float=parse_decimal)
        self.layout = [walk(data, (), 0, 0)]

    def headings(self):
        if self.suffix in (".csv", ".xlsx"):
            for column in self.fields.values():
                yield column.position, column.header
        elif self.suffix == ".json":
            # Include empty containers, which have no scalar field to scan.
            def keys(node):
                if isinstance(node, dict):
                    for key, value in node.items():
                        yield key
                        yield from keys(value)
                elif isinstance(node, list):
                    for value in node:
                        yield from keys(value)

            for seq, key in enumerate(dict.fromkeys(keys(self.layout[0])), 1):
                yield f"JSON 第 {seq} 个不同键", key

    def write(self, values, target):
        if self.suffix in (".csv", ".xlsx"):
            for value in values:
                _spreadsheet(value)
                if self.suffix == ".xlsx" and isinstance(value, str) and len(value) > 32_767:
                    raise FlowError("替换后超出 Excel 单元格长度，请改用较短的替换或置空。")
            grids = [
                [headers] + [[values[i] for i in row] for row in rows]
                for headers, rows in self.layout
            ]
            if self.suffix == ".xlsx":
                sheet.write(grids, target)
                return
            buffer = io.StringIO(newline="")
            csv.writer(buffer).writerows(grids[0])
            output = buffer.getvalue()
        elif self.suffix == ".txt":
            output = (
                "".join((values[index] or "") + ending for index, ending in self.layout) or "\n"
            )
        else:

            def fill(node):
                if isinstance(node, dict):
                    return {key: fill(value) for key, value in node.items()}
                if isinstance(node, list):
                    return [fill(value) for value in node]
                return values[node]

            output = (
                json.dumps(fill(self.layout[0]), ensure_ascii=False, allow_nan=False, indent=2)
                + "\n"
            )
        target.write_bytes(output.encode("utf-8-sig" if self.bom else "utf-8"))


def load(path: Path) -> Table:
    suffix = path.suffix.lower()
    if suffix not in {".csv", ".xlsx", ".txt", ".json"} or path.is_symlink() or not path.is_file():
        raise FlowError("请选择 CSV、XLSX、TXT 或 JSON 文件。")
    with path.open("rb") as stream:
        raw = stream.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise FlowError("表格、JSON 或文本文件每个不得超过 8 MiB。")
    result = Table(suffix, raw.startswith(codecs.BOM_UTF8))
    if suffix == ".xlsx":
        sheet.read(raw, result.grid)
    else:
        try:
            body = raw.decode("utf-8-sig")
            if suffix == ".csv":
                rows = csv.reader(io.StringIO(body, newline=""), strict=True)
                result.grid(1, rows)
            elif suffix == ".txt":
                result.text(body)
            else:
                result.json(body)
        except FlowError:
            raise
        except UnicodeError:
            raise FlowError("请使用 UTF-8 编码。") from None
        except (ValueError, csv.Error, RecursionError, InvalidOperation):
            raise FlowError("无法完整读取数据，请检查 CSV 引号或 JSON 语法。") from None
    if not any(f.cells for f in result.fields.values()):
        raise FlowError("未找到可扫描的非空数据。")
    return result
