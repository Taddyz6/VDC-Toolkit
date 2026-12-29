"""Reconcile declared scope, plan, physical outputs and value-free evidence."""

import json
from collections import Counter, defaultdict
from pathlib import Path

from ..files import FILENAMES, TABLES, as_json, parse_json, read_file
from .replay import inspect_values, notes_for
from .schema import ACTIONS
from .scope import assess

_KNOWN_ACTIONS = {*ACTIONS.values(), "exclude", "no_match", "generalize", "suppress"}


def _planned(job, sums, data):
    return {
        "purpose": job["purpose"],
        "sources": sums,
        "corrections": job.get("corrections", []),
        "note_profile": job.get("note_profile", "standard"),
        "columns": data.columns,
        "outputs": FILENAMES,
        "layout": data.layout,
        **({"strategy": data.strategy} if data.strategy else {}),
    }


def _verify_files(folder, job, sums, data, tables, issues):
    cells = sum(len(data.tables[name]) * len(data.columns[name]) for name in TABLES)
    checks = {
        "cells": cells,
        "output_rows": {name: tables[name]["planned_rows"] for name in TABLES},
        "relations": "passed",
        "known_residuals": "passed",
        "readback": "passed",
    }
    for filename, expected in (("plan.json", _planned(job, sums, data)), ("checks.json", checks)):
        try:
            if read_file(folder / filename) == as_json(expected):
                continue
        except (ValueError, OSError):
            pass
        issues.append(f"{filename} 与独立核对的处理范围不一致")


def _entry(data, table, index, field, used, notes):
    row = data.tables[table][index - 1]
    action = data.action(table, field, row)
    counts, spans, rules = {}, [], []
    if table == "vehicles" and row["vin"] not in used:
        action = "exclude"
    elif action == "redact":
        _, counts, spans, rules = notes[index]
        if not spans:
            action = "no_match"
    elif action in ("map", "resolve") and not row[field]:
        action = "no_match"
    return {
        "table": table,
        "row": index,
        "field": field,
        "action": action,
        "counts": counts,
        "spans": spans,
        "rules": rules,
    }


def _actions(folder, data, notes, tables, issues):
    """One record per actual input cell, regardless of exclusions and empty cells."""
    used = set(data.order_vehicles.values())
    seen = defaultdict(set)
    observed = defaultdict(Counter)
    errors = Counter()
    checked = invalid = 0
    path = folder / "actions.jsonl"
    if path.is_symlink() or not path.is_file():
        issues.append("缺少有效的 actions.jsonl")
        return 0
    with path.open("rb") as handle:
        for raw in handle:
            try:
                item = parse_json(raw)
            except ValueError:
                invalid += 1
                continue
            t, i, f = item.get("table"), item.get("row"), item.get("field")
            if (
                t not in TABLES
                or type(i) is not int
                or not 1 <= i <= len(data.tables[t])
                or not isinstance(f, str)
                or f not in data.tables[t][i - 1]
            ):
                invalid += 1
                continue
            if i in seen[t, f]:
                errors[t, f, "重复"] += 1
                continue
            seen[t, f].add(i)
            action = item.get("action")
            if isinstance(action, str) and action in _KNOWN_ACTIONS:
                observed[t, f][action] += 1
            expected = _entry(data, t, i, f, used, notes)
            # Type-strict even for True vs 1 and 0.0 vs 0 inside nested spans.
            # Only note spans and their counts contain other numbers. The row
            # number above is already an exact int.
            if item != expected or (
                expected["spans"]
                and json.dumps(item, sort_keys=True) != json.dumps(expected, sort_keys=True)
            ):
                errors[t, f, "不符"] += 1
            else:
                checked += 1
    if invalid:
        issues.append(f"有 {invalid} 条额外或无效动作记录")
    for t in TABLES:
        tables[t]["observed"] = {}
        for col in data.columns[t]:
            f = col["label"]
            tables[t]["observed"][f] = dict(observed[t, f])
            if missing := len(data.tables[t]) - len(seen[t, f]):
                errors[t, f, "缺少"] = missing
    for (t, f, kind), number in sorted(errors.items()):
        issues.append(f"{t}.{f} 动作记录{kind} {number} 条")
    return checked


def compare(db, folder: Path, job, sums, data, raw, *, release: Path | None = None):
    """Read the actual candidate or local release. Never change the reviewed plan."""
    if folder.is_symlink() or not folder.is_dir():
        raise ValueError("候选版本目录无效。")
    result = assess(job, raw, data)
    issues = result.pop("issues")
    tables = result.pop("tables")
    if not tables:
        for name in TABLES:
            count = (
                len(set(data.order_vehicles.values()))
                if name == "vehicles"
                else len(data.tables[name])
            )
            tables[name] = {"requested": data.layout[name], "planned_rows": count, "approved": None}
    _verify_files(folder, job, sums, data, tables, issues)
    notes = notes_for(job, data)
    actions = _actions(folder, data, notes, tables, issues)
    path = release if release is not None else folder / "candidate"
    expected = set(FILENAMES)
    if release is not None:
        expected.add("manifest.json")
    if path.is_symlink() or not path.is_dir():
        raise ValueError("待核对目录无效。")
    names = {p.name for p in path.iterdir()}
    if names - expected:
        issues.append(f"发现 {len(names - expected)} 个额外文件或目录")
    if expected - names:
        issues.append(f"缺少 {len(expected - names)} 个应有文件")
    utility = inspect_values(
        db, path, data, notes, tables, issues, profile=job.get("note_profile", "standard")
    )
    return {
        "scope": result,
        "tables": tables,
        "utility": utility,
        "actions_checked": actions,
        "issues": issues,
    }
