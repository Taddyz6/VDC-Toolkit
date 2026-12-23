"""Deterministic, value-free evidence sidecars for local review."""

import json
from pathlib import Path

from .files import TABLES, as_json


def document(folder: Path, name: str, content):
    (folder / f"{name}.json").write_bytes(as_json(content))


def line(handle, record):
    handle.write(
        json.dumps(
            record, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":")
        )
        + "\n"
    )


def rows(folder: Path, name: str, records):
    with (folder / f"{name}.jsonl").open("w", encoding="utf-8") as handle:
        for record in records:
            line(handle, record)


def service_records(folder, source_hashes, data, evidence, stats):
    rows(
        folder,
        "inventory",
        (
            {
                "asset_id": t,
                "format": "csv",
                "source_sha256": source_hashes[t + ".csv"],
                "rows": len(data.tables[t]),
                "columns": len(data.columns[t]),
            }
            for t in TABLES
        ),
    )
    cells = sum(len(data.tables[t]) * len(data.columns[t]) for t in TABLES)
    if len(evidence) != cells:
        raise ValueError("字段检查范围与输入不一致。")
    rows(
        folder,
        "coverage",
        (
            {"table": t, "row": i, "fields": len(row), "status": "read"}
            for t in TABLES
            for i, row in enumerate(data.tables[t], 1)
        ),
    )
    rows(
        folder,
        "findings",
        (
            {k: entry[k] for k in ("table", "row", "field", "spans", "rules")}
            for entry in evidence
            if entry["spans"] or entry["action"] in ("map", "remove", "resolve")
        ),
    )
    rows(folder, "actions", evidence)
    document(
        folder,
        "checks",
        {
            "cells": cells,
            "output_rows": stats["counts"],
            "relations": "passed",
            "known_residuals": "passed",
            "readback": "passed",
        },
    )
