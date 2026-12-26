"""Opt-in, reviewer-only reconciliation of a metric with individually visible tasks."""

from datetime import date
from fractions import Fraction

from ..files import as_json, parse_json, sha
from ..grading.cumulative import MEDIA, breakdown, measured_fields
from .access import permissions, visible
from .records import Conflict
from .task_scale import identity

PAGE_SIZE = 8
SCHEMA = """
CREATE TABLE IF NOT EXISTS scale_source_sets (
    case_id TEXT NOT NULL REFERENCES scale_cases(id),
    digest TEXT NOT NULL,
    body BLOB NOT NULL,
    PRIMARY KEY (case_id, digest)
);
"""


def _tag(case, version):
    # Deliberately different from the task checkpoint key and from every other
    # warning. Once the matching task disappears these tags cannot open a task.
    return sha(as_json([case["id"], version]))


def remember(db, case, members):
    """Pin a set only for an evidentiary event, never for polling or notes."""
    tags = sorted(_tag(case, v) for _, v, _ in members)
    body = as_json({"tags": tags})
    digest = sha(body)
    if digest in case.get("source_sets", {}).values():
        _read_set(db, case, digest)
    else:
        written = db.execute(
            "INSERT INTO scale_source_sets(case_id,digest,body) VALUES(?,?,?) "
            "ON CONFLICT(case_id,digest) DO NOTHING",
            (case["id"], digest, body),
        )
        if not written.rowcount:
            _read_set(db, case, digest)
    case.setdefault("source_sets", {})[str(len(case["events"]))] = digest


def _sample(db, case, point, members):
    if not point:
        if not case["live"]:
            raise ValueError("预警已结束，请选择办理时点。")
        return case["current"], {_tag(case, v) for _, v, _ in members}
    event = case["events"][point - 1]
    if event["event"] not in ("triggered", "escalated", "resolve"):
        raise ValueError("请选择触发或处置预警的时点。")
    sample = case["trigger"] if point == 1 else event["basis"]
    digest = case.get("source_sets", {}).get(str(point))
    if digest is None:
        # A legacy trigger is not evidence of today's contributing versions.
        return sample, None
    return sample, _read_set(db, case, digest)


def _read_set(db, case, digest):
    row = db.execute(
        "SELECT body FROM scale_source_sets WHERE case_id=? AND digest=?", (case["id"], digest)
    ).fetchone()
    if not row or sha(row["body"]) != digest:
        raise Conflict("历史批次凭据核验失败，请核对本机预警台账。")
    return set(parse_json(row["body"])["tags"])


def _selection(case, args):
    if (
        not isinstance(args, dict)
        or args.keys() != {"seq", "revision", "point", "page"}
        or args["revision"] is not None
        or any(type(args[k]) is not int for k in ("seq", "point", "page"))
        or not 1 <= args["page"] <= 1000000
        or not 0 <= args["point"] <= len(case["events"])
    ):
        raise ValueError("请核对参与统计的时点与页码。")
    if args["seq"] != case["seq"]:
        raise Conflict("预警已更新，请重新打开并核对统计依据。")
    return args["point"], args["page"]


def _basis(metric, batch, day, plan):
    counts = plan["counts"]
    if metric == "vehicles":
        return f"车辆主表 {counts['vehicles']:,d} 条，按格式有效的 VIN 去重"
    if metric in {"domestic_people", "outbound_ytd_people"}:
        start = f"{day.year} 年已登记出境，" if metric == "outbound_ytd_people" else ""
        end = "" if batch.covered else "。主体标识不完整，仅列已识别部分"
        return (
            start + f"核对车辆主表和 {counts['orders']:,d} 张工单，按通过格式校验的证件号去重" + end
        )
    if metric == "domestic_vehicles":
        fleet = plan["population"]["fleet"]
        return f"采集车清单 {fleet['rows']:,d} 条，仅统计已确认境内运行的车辆" + (
            f"。另有 {fleet['unknown']:,d} 条待核实" if batch.fleet_pending else ""
        )
    if metric == "source_images":
        return f"解码核验 {len(batch.images):,d} 张原图，按上传张数统计"
    rate = Fraction(plan["assets"][0]["fps"])
    return f"解码核验 {counts['frames']:,d} 帧，按 {rate} 帧/秒折算时长"


def _report(meta, who, case, task_view):
    if "report" not in permissions(meta, who):
        return "none"
    try:
        evidence = task_view(meta, who["id"])
    except Conflict:
        return "unavailable"
    if any(row["id"] == case["id"] for row in evidence.get("items", ())):
        return "linked"
    return "separate"


def _visible(records, who, versions, history, case, day):
    # Never use a hidden predecessor when calculating an overlap or a running
    # total. The review lock protects membership; do not acquire card locks here.
    candidates = [
        (card, meta)
        for card, meta in records
        if visible(meta, who) and _tag(case, identity(meta)[1]) in versions
    ]
    candidates.sort(key=lambda pair: (pair[1]["created"], pair[1]["id"]))
    accepted = []
    _, namespaces, _ = history.collect(candidates, accepted=accepted)
    return [
        (m, batch)
        for m, batch in accepted
        if case["metric"] in measured_fields(batch, day, fleet_comparable=len(namespaces) <= 1)
    ]


def page(db, case, who, args, members, records, history, task_view):
    point, number = _selection(case, args)
    metric = case["metric"]
    sample, versions = _sample(db, case, point, members)
    day = date.fromisoformat(sample["as_of"])
    if versions is None:
        return {
            "point": point,
            "metric": metric,
            "as_of": sample["as_of"],
            "coverage": "legacy",
            "items": [],
            "totals": None,
            "total": 0,
            "page": 1,
            "pages": 1,
        }
    accepted = _visible(records, who, versions, history, case, day)
    counted = breakdown(metric, (batch for _, batch in accepted))
    totals = counted["totals"]
    complete = bool(accepted) and len(accepted) == len(versions)
    if complete:
        key = "quantity" if metric in MEDIA else "unique"
        indicator = sample["row"]
        if totals[key] != (indicator["value"] or 0) or (
            indicator["unique"] is not None and totals["unique"] != indicator["unique"]
        ):
            raise Conflict("批次依据与预警统计不一致，请重新核验。")
    pages = max(1, (len(accepted) + PAGE_SIZE - 1) // PAGE_SIZE)
    if number > pages:
        raise Conflict("可查批次已变化，请从第一页重新核对。")
    start = (number - 1) * PAGE_SIZE
    items = []
    for i, (meta, batch) in enumerate(accepted[start : start + PAGE_SIZE], start):
        items.append(
            {
                "id": meta["id"],
                "generation": meta["generation"],
                "kind": meta["kind"],
                "state": meta["state"],
                "report": _report(meta, who, case, task_view),
                "basis": _basis(metric, batch, day, meta["plan"]),
                **counted["rows"][i],
            }
        )
    return {
        "metric": metric,
        "point": point,
        "as_of": sample["as_of"],
        "coverage": "complete" if complete else "limited",
        "page": number,
        "pages": pages,
        "total": len(accepted),
        "totals": totals if accepted else None,
        "items": items,
    }
