"""Offline conversion only. No HTTP requests, evaluation data or model training.

See docs/evaluation.md for provenance, use restrictions and selection method.
Run from the project root with python -m vdc.evaluation.public SOURCE NEW_DIR.
"""

import argparse
import csv
import io
import json
import re
from pathlib import Path

from ..files import parse_json, sha
from .datasets import FORMAT, check, compact, text_set

PII_SHA = "bcaa54909fd69c6737b8e442c4d740ce1bf5b95b7d4af70b2f2692010e1ff7a5"
TYPES = {
    "person": "owner_name",
    "phone": "phone",
    "id_number": "id_card",
    "address": "address",
    "email": "email",
    "license_plate": "plate",
}


CHAT_SHA = "4ddacd78dfac49b723032de5e1c29c432a44049245e03a8ea960c86bbf3b765c"
INDEPENDENT_SHA = "3de8c2bd124590ce470e957c1158953f392edab47cc4fd8a27102f87bedade62"


def pii(data, *, chat=False):
    if sha(data) != (CHAT_SHA if chat else PII_SHA):
        raise ValueError("中文公开合成集与指定快照不一致，请先复核标注与使用限制。")
    notes, lines = [], []
    for i, line in enumerate(data.splitlines(), 1):
        record = parse_json(line)
        entities = record["entities"]
        check(
            entities and all(record["text"][e["start"] : e["end"]] == e["text"] for e in entities)
        )
        check(all(e["type"] in TYPES.keys() | {"bank_card", "passport"} for e in entities))
        # Exclude the entire sentence. Never count an unsupported entity as safe.
        if any(e["type"] not in TYPES for e in entities):
            continue
        notes.append(
            {
                "text": record["text"],
                "expect": "redact",
                "spans": [[e["start"], e["end"], TYPES[e["type"]]] for e in entities],
            }
        )
        lines.append(i)
    check(len(lines) == (2236 if chat else 3675))
    return notes, lines


HELDOUT_SHA = "8920c97093ce21f9c2f6e244da67901453a7b27325ffb5f53a6b890437e2e6bb"


def independent(data, *, forms=False):
    """Predefined labels for a separate author. Do not score full sentences
    when unrelated or partial annotations were excluded."""
    if sha(data) != (HELDOUT_SHA if forms else INDEPENDENT_SHA):
        raise ValueError("独立测试集摘要不匹配。")
    labels = {"TELEPHONENUM": "phone", "IDCARDNUM": "id_card", "EMAIL": "email"}
    notes, lines = [], []
    for index, line in enumerate(data.splitlines(), 1):
        row = parse_json(line)
        if row["lang"] != "zh":
            continue
        entities = row["spans"]
        selected = []
        for i, (start, end, kind) in enumerate(entities):
            if kind in labels:
                selected.append([start, end, labels[kind]])
            if kind == "SURNAME" and i + 1 < len(entities):
                next_start, next_end, next_kind = entities[i + 1]
                if next_start == end and next_kind == "GIVENNAME":
                    selected.append([start, next_end, "owner_name"])
        if selected:
            notes.append({"text": row["text"], "expect": "observe", "spans": selected})
            lines.append(index)
    return notes, lines


def automotive(source):
    # Optional local extraction dependency deliberately outside the application.
    from pypdf import PdfReader

    handbook = source / "handbook.pdf"
    check(
        sha(handbook.read_bytes())
        == "14a671af2ded46b5696a386dcefa714cee0054204bc70e7e4bf5a565197854aa"
    )
    pages = PdfReader(handbook).pages
    one = re.search(r"completed VIN:\s*([A-Z0-9]{17})\.", pages[17].extract_text())
    two = re.search(r"CURRENT VIN ((?:[a-zA-Z0-9] ){16}[a-zA-Z0-9])", pages[34].extract_text())
    check(one and two)
    vins = [one[1], two[1].replace(" ", "").upper()]
    catalogue = {
        c["fieldName"]: c for c in parse_json((source / "wa-meta.json").read_bytes())["columns"]
    }
    wa = json.loads((source / "wa.json").read_bytes())
    recall = parse_json((source / "recalls.json").read_bytes())["results"]
    check(
        len(wa) == 40
        and len(recall) == 21
        and all(row.keys() == {"make", "model", "model_year", "ev_type"} for row in wa)
    )
    rows = []

    def add(table, header, gold, values, comment="", **keys):
        rows.append(
            dict(table=table, header=header, values=values, comment=comment, gold=gold, **keys)
        )

    for k in ("model", "make", "model_year", "ev_type", "vin_1_10", "dol_vehicle_id"):
        values = [r[k] for r in wa] if k in wa[0] else []
        add(
            "vehicles",
            k,
            {"model": "model", "dol_vehicle_id": "vehicle_id"}.get(k),
            values,
            catalogue[k]["description"],
        )
    for k in ("Model", "Make", "ModelYear", "NHTSACampaignNumber", "Notes"):
        add(
            "orders" if k == "Notes" else "vehicles",
            k,
            {"Model": "model", "Notes": "note"}.get(k),
            [str(r[k]) for r in recall],
        )
    # Controlled renaming of two handbook examples. Never treat these aliases as
    # distinct vehicles, observations from production, or a vendor's gold labels.
    for header in ("VIN", "车架号", "DMS.ChassisNo", "车辆识别代号（VIN）"):
        add("vehicles", header, "vin", vins)
    add("orders", "vehicle_id", "vin", vins, vin_keys=vins)
    add("orders", "vehicle_id", "vin", vins, "车辆识别代号")
    add("orders", "vehicle_id", None, vins)
    add("orders", "vehicle_id", None, vins, vin_keys=vins, id_keys=[vins[0]])
    add("vehicles", "VIN", None, [v[:10] for v in vins], catalogue["vin_1_10"]["description"])
    return rows, [r["model"] for r in wa]


def signals(raw, fields, models):
    """VSS 6.1 complete vehicle-identification children + lamp and DTC controls.
    No downloaded descriptions are included in the application or its examples.
    """
    check(sha(raw) == "5dc8833828822db936d0b2884177b8ab9700bd582b2beaeab7e75c82b79c5a52")
    branch = "Vehicle.VehicleIdentification."
    targets = {branch + "VIN": "vin", branch + "Model": "model", branch + "LicensePlate": "plate"}
    controls = {
        "Vehicle.Body.Lights.LicensePlate.IsOn",
        "Vehicle.Body.Lights.LicensePlate.IsDefect",
        "Vehicle.Diagnostics.DTCCount",
        "Vehicle.Diagnostics.DTCList",
    }
    values = {"vin": next(f["values"] for f in fields if f["header"] == "VIN"), "model": models}
    rows = []
    numbers = []
    for i, item in enumerate(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))), 1):
        name = item["Signal"]
        if not name.startswith(branch) and name not in controls:
            continue
        label = targets.get(name)
        # Use only the path first. Then probe the same definition with the
        # published description, one change at a time. No real plate numbers.
        for note in ("", item["Desc"]):
            rows.append(
                {
                    "table": "faults" if name.startswith("Vehicle.Diagnostics.") else "vehicles",
                    "header": name,
                    "values": values.get(label, []),
                    "comment": note,
                    "gold": label,
                }
            )
            numbers.append(i)
    check(len(rows) == 50 and sum(r["gold"] is not None for r in rows) == 6)
    return rows, numbers


def measures(raw):
    # Reported bounds are retained only as negative unit controls. There is no
    # conversion of city-wide "over N" figures to an enterprise fact.
    records = []
    for pattern, mult, key, unit, code in (
        (r"超(\d+)台车辆", 1, "domestic_vehicles", "qualified", "R7"),
        (r"超过(\d+)万公里", 10000, "source_real_hours", "distance", "R8"),
        (r"超(\d+)万人次", 10000, "domestic_people", "visits", "PI"),
    ):
        match = re.search(pattern, raw)
        check(match)
        scene, item = (
            ("domestic_pi", "personal_info") if code == "PI" else ("product_test", "test_video")
        )
        evidence = {
            "measure": unit,
            "batches": [{"value": int(match[1]) * mult}],
            "complete": False,
        }
        records.append(
            {
                "case": {"scene": scene, "item": item, "evidence": {key: evidence}},
                "code": code,
                "expected": None,
                "missing": [key],
            }
        )
    return records


def convert(source, dest):
    fields, models = automotive(source)
    vss, indices = signals((source / "vss.csv").read_bytes(), fields, models)
    notes, lines = pii((source / "pii.jsonl").read_bytes())
    cases = measures((source / "bj.html").read_text(encoding="utf-8"))
    chat, chat_lines = pii((source / "chat.jsonl").read_bytes(), chat=True)
    independent_set, independent_lines = independent((source / "other-test_llm.jsonl").read_bytes())
    forms, form_lines = independent((source / "other-test_rule_zh.jsonl").read_bytes(), forms=True)
    dest.mkdir(mode=0o700, parents=True, exist_ok=False)
    files = {}
    for name, rows in (
        ("fields", fields),
        ("signals", vss),
        ("models", models),
        ("notes", notes),
        ("cases", cases),
        ("chat", chat),
        ("independent", independent_set),
        ("forms", forms),
    ):
        key = {"chat": "notes", "independent": "notes", "forms": "notes", "signals": "fields"}.get(
            name, name
        )
        body = compact({"format": FORMAT, key: rows})
        sample = text_set(body)
        files[name] = {"count": sample.total, "digest": sample.digest}
        path = dest / (name + ".json")
        path.write_bytes(body)
        path.chmod(0o600)
    provenance = {
        "sets": files,
        "vss_csv_records": indices,
        "pii_original_lines": lines,
        "chat_original_lines": chat_lines,
        "independent_original_lines": independent_lines,
        "forms_original_lines": form_lines,
        "chat_excluded": 3000 - len(chat_lines),
        "excluded": 5000 - len(lines),
        "sources": {
            k: sha((source / k).read_bytes())
            for k in (
                "handbook.pdf",
                "vss.csv",
                "wa-meta.json",
                "wa.json",
                "recalls.json",
                "bj.html",
                "pii.jsonl",
                "chat.jsonl",
                "other-test_llm.jsonl",
                "other-test_rule_zh.jsonl",
            )
        },
    }
    (dest / "manifest.json").write_bytes(compact(provenance))
    (dest / "manifest.json").chmod(0o600)
    return files


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="仅转换本机已获授权的公开研究样本，不发起下载")
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    for name, summary in convert(args.source, args.destination).items():
        print(name, summary["count"], summary["digest"][:12])
