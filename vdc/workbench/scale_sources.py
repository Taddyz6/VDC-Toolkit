"""Opt-in, reviewer-only reconciliation of a metric with individually visible tasks."""

import re
from dataclasses import dataclass
from datetime import date
from fractions import Fraction

from ..files import as_json, parse_json, sha
from ..grading.cumulative import MEDIA, Batch, breakdown, measured_fields
from .access import Hidden, permissions, visible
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


def version_tag(case, version):
    # Deliberately different from the task checkpoint key and from every other
    # warning. Once the matching task disappears these tags cannot open a task.
    return sha(as_json([case["id"], version]))


def remember(db, case, members):
    """Pin a set only for an evidentiary event, never for polling or notes."""
    tags = sorted(version_tag(case, v) for _, v, _ in members)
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
        return case["current"], {version_tag(case, v) for _, v, _ in members}
    event = case["events"][point - 1]
    if event["event"] == "ended" and not case["live"] and case["current"] is not None:
        sample = case["current"]
    elif event["event"] in ("triggered", "escalated", "reopened", "resolve"):
        sample = case["trigger"] if point == 1 else event["basis"]
    else:
        raise ValueError("请选择留有统计依据的预警时点。")
    return sample, pinned_versions(db, case, point)


def pinned_versions(db, case, point):
    manifests = case.get("source_sets", {})
    if not isinstance(manifests, dict):
        raise Conflict("历史批次凭据核验失败，请核对本机预警台账。")
    if str(point) not in manifests:
        # A legacy trigger is not evidence of today's contributing versions.
        return None
    return _read_set(db, case, manifests[str(point)])


def _read_set(db, case, digest):
    error = "历史批次凭据核验失败，请核对本机预警台账。"
    if not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest):
        raise Conflict(error)
    row = db.execute(
        "SELECT body FROM scale_source_sets WHERE case_id=? AND digest=?", (case["id"], digest)
    ).fetchone()
    if not row or not isinstance(row["body"], bytes) or sha(row["body"]) != digest:
        raise Conflict(error)
    try:
        tags = parse_json(row["body"]).get("tags")
    except ValueError as exc:
        raise Conflict(error) from exc
    if (
        not isinstance(tags, list)
        or any(not isinstance(t, str) or not re.fullmatch("[0-9a-f]{64}", t) for t in tags)
        or len(set(tags)) != len(tags)
    ):
        raise Conflict(error)
    return set(tags)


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


def _visible(records, who, versions, history, case, day, *, pinned):
    # Never use a hidden predecessor when calculating an overlap or a running
    # total. The review lock protects membership; do not acquire card locks here.
    candidates = [
        (card, meta)
        for card, meta in records
        if visible(meta, who) and version_tag(case, identity(meta)[1]) in versions
    ]
    candidates.sort(key=lambda pair: (pair[1]["created"], pair[1]["id"]))
    accepted = []
    _, namespaces, _ = history.collect(candidates, accepted=accepted, pinned=pinned)
    return [
        (m, batch)
        for m, batch in accepted
        if case["metric"] in measured_fields(batch, day, fleet_comparable=len(namespaces) <= 1)
    ]


def reference(tag):
    """A non-routable display code scoped to this warning and version."""
    raw = sha(as_json(["review-batch", tag]))[:12]
    letters = raw.translate(str.maketrans("0123456789abcdef", "ABCDEFGHJKLMNPQR"))
    return "-".join(letters[i : i + 4] for i in (0, 4, 8))


@dataclass(frozen=True)
class Entry:
    ref: str
    page: int
    meta: dict
    batch: Batch
    counts: dict
    basis: str


@dataclass(frozen=True)
class Snapshot:
    sample: dict
    coverage: str
    entries: list[Entry]
    totals: dict | None


class Reader:
    """Request-local, server-only evidence. Never serialize entries or their keys."""

    def __init__(self, who, participants, groups, history):
        self.who = who
        self.participants = participants
        self.groups = groups
        self.history = history
        self._refs = {}
        self._last_key = self._last_rows = None

    def snapshot(self, db, case, point):
        if case["scope"] not in self.who["directory"].reviewable(self.who["id"]):
            raise Hidden
        group = case["scope"], case["scene"], case["exercise"]
        metric = case["metric"]
        members = self.participants.get(group, {}).get(metric, ())
        sample, versions = _sample(db, case, point, members)
        if versions is None:
            return Snapshot(sample, "legacy", [], None)
        day = date.fromisoformat(sample["as_of"])
        # Reuse only the immediately preceding ledger within this request. Read
        # and validate each event's manifest and recorded quantities separately.
        key = case["id"], day, versions
        if key != self._last_key:
            self._last_rows = self._entries(group, case, day, versions, pinned=bool(point))
            self._last_key = key
        entries, totals = self._last_rows
        indicator = sample["row"]
        complete = len(entries) == len(versions) and (bool(entries) or indicator["value"] == 0)
        if complete:
            main = "quantity" if metric in MEDIA else "unique"
            unique = (
                totals["unique"]
                if metric in MEDIA and totals["quantity"] != totals["unique"]
                else None
            )
            if totals[main] != indicator["value"] or unique != indicator["unique"]:
                raise Conflict("批次依据与预警统计不一致，请重新核验。")
        return Snapshot(
            sample,
            "complete" if complete else "limited",
            entries,
            totals if entries or complete else None,
        )

    def _entries(self, group, case, day, versions, *, pinned):
        metric = case["metric"]
        accepted = _visible(
            self.groups.get(group, ()), self.who, versions, self.history, case, day, pinned=pinned
        )
        counted = breakdown(metric, (batch for _, batch in accepted))
        entries = []
        for (meta, batch), counts in zip(accepted, counted["rows"], strict=True):
            tag = version_tag(case, identity(meta)[1])
            ref = reference(tag)
            if self._refs.setdefault((case["id"], ref), tag) != tag:
                raise Conflict("批次代号无法唯一核对，请检查本机记录。")
            entries.append(
                Entry(
                    ref,
                    len(entries) // PAGE_SIZE + 1,
                    meta,
                    batch,
                    counts,
                    _basis(metric, batch, day, meta["plan"]),
                )
            )
        return entries, counted["totals"]


def page(db, case, who, args, reader, task_view):
    point, number = _selection(case, args)
    snap = reader.snapshot(db, case, point)
    pages = max(1, (len(snap.entries) + PAGE_SIZE - 1) // PAGE_SIZE)
    if number > pages:
        raise Conflict("可查批次已变化，请从第一页重新核对。")
    start = (number - 1) * PAGE_SIZE
    items = []
    for entry in snap.entries[start : start + PAGE_SIZE]:
        meta = entry.meta
        items.append(
            {
                "id": meta["id"],
                "ref": entry.ref,
                "generation": meta["generation"],
                "kind": meta["kind"],
                "state": meta["state"],
                "report": _report(meta, who, case, task_view),
                "basis": entry.basis,
                **entry.counts,
            }
        )
    return {
        "metric": case["metric"],
        "point": point,
        "as_of": snap.sample["as_of"],
        "coverage": snap.coverage,
        "page": number,
        "pages": pages,
        "total": len(snap.entries),
        "totals": snap.totals,
        "items": items,
    }
