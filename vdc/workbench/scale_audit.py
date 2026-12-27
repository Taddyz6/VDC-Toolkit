"""Owner-only history. Keep queryable facts and report receipts apart from case events."""

import re
import secrets
from collections import Counter
from datetime import date
from hashlib import sha256
from itertools import islice

from ..files import as_json, sha
from ..grading.alerts import LABELS
from . import scale_comparison
from . import scale_report as report
from .access import Hidden
from .records import now

PAGE_SIZE = 10
SCHEMA = """
CREATE TABLE IF NOT EXISTS scale_audit_index (
    id TEXT PRIMARY KEY REFERENCES scale_cases(id),
    seq INTEGER NOT NULL,
    created TEXT NOT NULL,
    resolved TEXT,
    decision TEXT,
    materials INTEGER NOT NULL,
    opinions INTEGER NOT NULL,
    amount NUMERIC,
    fingerprint TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS by_trigger ON scale_audit_index(created,id);
CREATE INDEX IF NOT EXISTS by_decision ON scale_audit_index(resolved,id);
CREATE INDEX IF NOT EXISTS audit_lookup ON scale_cases
    (binding,exercise,scene,state,id,seq,metric,live);
CREATE TABLE IF NOT EXISTS scale_exports (
    report_id TEXT NOT NULL,
    case_id TEXT NOT NULL REFERENCES scale_cases(id),
    seq INTEGER NOT NULL,
    at TEXT NOT NULL,
    actor TEXT NOT NULL,
    mode TEXT NOT NULL,
    digest TEXT NOT NULL,
    PRIMARY KEY(report_id,case_id)
);
CREATE INDEX IF NOT EXISTS export_history ON scale_exports(case_id,at DESC);
"""

_DEFAULTS = {
    "scope": "",
    "scene": "",
    "state": "",
    "batch": "formal",
    "by": "created",
    "start": "",
    "end": "",
}


def filters(params, *, listing):
    if not isinstance(params, dict) or not all(isinstance(v, str) for v in params.values()):
        raise ValueError("请核对历史预警筛选参数。")
    data = params.copy()
    page = data.pop("page", "1") if listing else "1"
    if data.keys() - _DEFAULTS.keys() or not re.fullmatch(r"[1-9][0-9]{0,7}", page):
        raise ValueError("查询条件或页码不正确。")
    f = _DEFAULTS | data
    if (
        f["batch"] not in ("formal", "exercise")
        or f["by"] not in ("created", "resolved")
        or (f["scene"] and f["scene"] not in report.SCENES)
        or (f["state"] and f["state"] not in report.STATES)
    ):
        raise ValueError("请核对批次、日期口径、场景和处理状态。")
    for value in (f["start"], f["end"]):
        if value:
            try:
                if date.fromisoformat(value).isoformat() != value:
                    raise ValueError
            except ValueError:
                raise ValueError("请使用有效的年、月、日查询。") from None
    if f["end"] and f["start"] > f["end"]:
        raise ValueError("起始日期不能晚于结束日期。")
    return f, int(page)


def facts(case, body):
    events = case["events"]
    last = next((e for e in reversed(events) if e["event"] == "resolve"), None)
    return (
        case["id"],
        case["seq"],
        report.local(case["created"]),
        report.local(last["at"]) if last else None,
        last["decision"] if last else None,
        sum(e["event"] == "material" for e in events),
        sum(e["event"] in ("opinion", "resolve") for e in events),
        case["trigger"]["row"]["value"],
        sha(body),
    )


def index(db, case, body):
    # The index has no comments, identities, source keys or uploaded content.
    db.execute(
        "INSERT OR REPLACE INTO scale_audit_index "
        "(id,seq,created,resolved,decision,materials,opinions,amount,fingerprint) "
        "VALUES (?,?,?,?,?,?,?,?,?)",
        facts(case, body),
    )


def matches(db, bindings, f):
    """All timestamps are normalized to Beijing time before indexing."""
    column = "i.created" if f["by"] == "created" else "i.resolved"
    slots = ",".join("?" for _ in bindings)
    conditions = [f"c.binding IN ({slots})", "c.exercise=?", column + " IS NOT NULL"]
    args = [*bindings, f["batch"] == "exercise"]
    for key in ("state", "scene"):
        if f[key]:
            conditions.append("c." + key + "=?")
            args.append(f[key])
    if f["start"]:
        conditions.append(column + ">=?")
        args.append(f["start"])
    if f["end"]:
        conditions.append(column + "<?")
        args.append(f["end"] + "T24")
    sql = (
        "SELECT c.binding,c.scene,c.exercise,c.state,c.live,c.metric,i.* "
        "FROM scale_cases c JOIN scale_audit_index i ON c.id=i.id AND c.seq=i.seq WHERE "
        + " AND ".join(conditions)
        + " ORDER BY "
        + column
        + " DESC,c.id DESC"
    )
    return db.execute(sql, args)


def page(db, bindings, grants, f, number):
    # Each fixed-size fingerprint covers the entire stored case, including ID
    # and revision. Hash the selection in stable order without keeping every row.
    cursor = matches(db, bindings, f)
    signature = sha256(as_json([f, sorted(bindings)]))
    counts = Counter()
    rows = []
    pages = 0
    while batch := list(islice(cursor, PAGE_SIZE)):
        pages += 1
        if pages <= number:
            rows = batch
        for entry in batch:
            counts[entry["state"]] += 1
            signature.update(entry["fingerprint"].encode("ascii"))
    pages = max(1, pages)
    number = min(number, pages)
    items = []
    for row in rows:
        scope = bindings.get(row["binding"])
        if scope not in grants:
            raise Hidden
        item = {
            k: row[k]
            for k in (
                "id",
                "seq",
                "created",
                "resolved",
                "decision",
                "scene",
                "state",
                "metric",
                "materials",
                "opinions",
            )
        }
        items.append(
            {
                **item,
                "scope": scope,
                "scope_name": grants[scope].name,
                "live": bool(row["live"]),
                "label": LABELS[row["metric"]],
                "unit": report.unit(row["metric"]),
                "value": row["amount"],
            }
        )
    return {
        "items": items,
        "filters": f,
        "total": counts.total(),
        "page": number,
        "pages": pages,
        "counts": {k: counts[k] for k in report.STATES},
        "scopes": [{"id": k, "name": g.name} for k, g in grants.items()],
        "snapshot": signature.hexdigest(),
    }


def receipts(db, key, actor):
    # A combined report must not reveal the other scopes, their size or contents here.
    params = (key, actor)
    source = " FROM scale_exports WHERE case_id=? AND actor=?"
    total = db.execute("SELECT count(*)" + source, params).fetchone()[0]
    history = db.execute(
        "SELECT report_id AS id,seq,at,actor,mode,digest AS sha256"
        + source
        + " ORDER BY at DESC,rowid DESC LIMIT 10",
        params,
    )
    return {"count": total, "recent": [dict(r) for r in history]}


def comparison(db, case, reader, *, details=False):
    return scale_comparison.compare(db, case, reader, details=details, limit=report.MAX_BYTES)


def generate(db, user, cases, query=None, *, reader):
    rid = "sra-" + secrets.token_hex(8)
    at = now()
    mode = "single" if query is None else "query"
    linked = []

    def verified():
        for case in cases:
            linked.append((rid, case["id"], case["seq"], at, user, mode))
            yield case, comparison(db, case, reader, details=True)

    md = report.render(verified(), user, rid, at, query)
    digest = sha(md.encode("utf-8"))
    db.executemany(
        "INSERT INTO scale_exports(report_id,case_id,seq,at,actor,mode,digest)"
        " VALUES (?,?,?,?,?,?,?)",
        ((*row, digest) for row in linked),
    )
    return {
        "filename": rid + ".md",
        "markdown": md,
        "receipt": {"id": rid, "at": at, "mode": mode, "count": len(linked), "sha256": digest},
    }
