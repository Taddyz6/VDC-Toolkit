"""Read-only joins over retained tasks in verified private or enterprise scopes."""

import hmac
import re
import secrets
from collections import OrderedDict
from fractions import Fraction
from threading import Lock

from ..files import as_json, hashes, parse_json, read_file, read_job, sha
from ..grading.cumulative import Batch, summarize, today
from ..grading.observations import _identity, batch_facts
from ..service.classify import is_vin_format
from ..service.patterns import whole_value
from ..service.preflight import classify_orders, load_job_tables
from ..service.redact import folded_view
from ..service.schema import PRIVATE
from .organization import authorized
from .records import Conflict
from .registration import public_scope
from .review import plan_seal, receipt_matches, verified
from .worker import next_state

ELIGIBLE = {"HOLD", "BUSINESS", "COMPLIANCE", "REVIEWED", "ARCHIVED"}
MAX_KEYS = 250_000


def _scope(m):
    plan = m["plan"]
    grant = m.get("authority")
    if grant:
        first = m["events"][0]
        return ("enterprise", grant["org"]), grant["scope"], first["scene"], first["exercise"]
    return (
        ("private", m["actor"]),
        plan.get("population", {}).get("group", 1),
        "service" if m["kind"] == "service" else plan.get("scene"),
        plan.get("population", {}).get("exercise", False),
    )


def _version(m):
    return [m.get(k) for k in ("id", "generation", "revision", "seal", "stamp")]


def contributed(m):
    return m["events"][0].get("rechecking", False) or any(
        e["event"] == "processed" for e in m["events"]
    )


def retained(cards, organization, *, include_returned=False):
    for card in cards:
        m = card.meta
        # A previously counted source awaiting a new confirmation is a gap.
        # A draft which has never contributed supplies no cross-user evidence.
        gap = (
            m.get("authority")
            and m["state"] not in ELIGIBLE
            and (m["state"] != "RETURNED" or (include_returned and m["revision"]))
            and contributed(m)
        )
        if (
            (m["state"] not in ELIGIBLE and not gap)
            or card.removed
            or m.get("superseded_by")
            or not authorized(m, organization)
        ):
            continue
        if (
            m["handlers"].get("applicant") == m["actor"]
            and m["events"][0].get("assigned", {}).get("applicant") == m["actor"]
        ):
            yield card, m


def groups(cards, organization, grants, *, include_returned=False):
    found = {}
    for card, m in retained(cards, organization, include_returned=include_returned):
        if m.get("authority") and m["authority"]["scope"] in grants:
            _, scope, scene, exercise = _scope(m)
            found.setdefault((scope, scene, exercise), []).append((card, m))
    return found


def _contacts(row):
    """Only explicit typed contact cells, never fuzzy matches on names or addresses."""
    mobile = folded_view(row.get("phone", "").strip())
    number = re.fullmatch(r"(?:\+?86|0086)?(1[3-9][0-9]{9})", re.sub(r"[ .()-]", "", mobile))
    if number:
        yield "mobile:" + number[1]
    email = folded_view(row.get("email", "").strip())
    if email and email.isascii() and "email" in whole_value(email):
        local, _, domain = email.partition("@")
        yield "email:" + local + "@" + domain.lower()


def _service(job, sources, profile, secret):
    data = load_job_tables(sources, job)
    if not profile:
        profile = classify_orders(data, job)

    def tag(domain, value):
        return hmac.digest(secret, domain + value.upper().encode("ascii"), "sha256")

    shared = "authority" in job.get("population", {})
    vehicles = {vin: tag(b"vehicle:", vin) for vin in data.master if is_vin_format(vin)}
    people, links, contacts, linked = set(), set(), set(), set()

    def add(vin, row):
        if not shared and vin in vehicles and any(row.get(k) for k in PRIVATE):
            linked.add(vehicles[vin])
        if not shared:
            for contact in _contacts(row):
                contacts.add(hmac.digest(secret, contact.encode("ascii"), "sha256"))
        if person := _identity(row.get("id_card", "")):
            token = tag(b"person:", person)
            people.add(token)
            if not shared and vin in vehicles:
                links.add((vehicles[vin], token))

    for vin, master in data.master.items():
        add(vin, master)
    for row in data.tables["orders"]:
        add(data.order_vehicles[row["order_id"]], row)
    metrics = profile["metrics"]
    return Batch(
        "service",
        vehicles=frozenset(vehicles.values()),
        people=frozenset(people),
        links=frozenset(links),
        contacts=frozenset(contacts),
        linked=frozenset(linked),
        covered=bool(people) and metrics.get("distinct_ids") == len(people),
        outbound=job.get("population", {}).get("outbound"),
    )


def _media(job, m, profile):
    kind = m["kind"]
    info = job.get("population", {}).get("fleet")
    fleet = frozenset(info["members"]) if info else None
    pending = bool(info and info["unknown"])
    by_id = {r["key"]: r["sha256"] for r in m["receipt"]}
    digests = tuple(by_id[a["asset_id"]] for a in job["inputs"])
    if kind == "image":
        return Batch(kind, images=digests, fleet=fleet, fleet_pending=pending)
    if profile:
        seconds = Fraction(profile["metrics"]["seconds"])
    else:
        asset = m["plan"]["assets"][0]
        seconds = Fraction(asset["frames"]) / Fraction(asset["fps"])
    return Batch(kind, video=(digests[0], seconds), fleet=fleet, fleet_pending=pending)


def _version_files(card, m):
    # Cached previews deliberately avoid re-decoding or rehashing unchanged
    # video on every refresh. Adoption always rechecks bytes, not stat times.
    paths = [card.folder / "source"]
    if m["revision"]:
        if not re.fullmatch("[0-9a-f]{64}", m["revision"]) or card.engine.is_symlink():
            raise ValueError("历史任务版本无效。")
        version = card.engine / m["revision"]
        paths.extend([version, version / "candidate"])
    result = []
    if m["revision"]:
        store = (card.engine / "state.sqlite3").lstat()
        result.append(
            ("database", store.st_ino, store.st_size, store.st_mtime_ns, store.st_ctime_ns)
        )
    for directory in paths:
        if directory.is_symlink():
            raise ValueError("统计来源须为任务原目录。")
        for f in sorted(directory.iterdir()):
            s = f.lstat()
            result.append((f.name, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns))
    return result


def files_stamp(records):
    """Bound a reusable alert summary to the task revisions and their local files."""
    snapshots = []
    for card, m in records:
        if m["state"] not in ELIGIBLE or card.removed:
            return None
        try:
            s = card.path.lstat()
            files = _version_files(card, m)
        except (OSError, ValueError):
            return None
        snapshots.append(
            (_version(m), m["state"], s.st_ino, s.st_size, s.st_ctime_ns, s.st_mtime_ns, files)
        )
    return sha(as_json(snapshots))


def _read(card, m, secret, current):
    if not current:
        result = verified(card.engine, m, historical=True)
        if next_state(result["summary"]) != (
            "REVIEWED" if m["state"] == "ARCHIVED" else m["state"]
        ):
            raise ValueError("历史任务需要重新核实。")
    n = m["generation"]
    path = card.folder / "source" / ("job.json" if n == 1 else f"job-{n}.json")
    job, sources = read_job(path)
    population = public_scope(job)
    if (
        job["job_id"] != m["id"]
        or population.get("authority") != m.get("authority")
        or population != m["plan"].get("population", {"group": 1})
        or job.get("scene") != m["plan"].get("scene")
    ):
        raise ValueError("任务统计口径已变化。")
    profile = m["plan"].get("classification")
    if m["kind"] == "service":
        if sha(as_json(hashes(sources))) != m["stamp"]:
            raise ValueError("工单来源已变化。")
        if m.get("authority"):
            secret = hmac.digest(secret, as_json(_scope(m)), "sha256")
        return _service(job, sources, profile, secret), None
    # Verified history and current results have already checked the source
    # bytes against this stamp. The SCOPE preview has no engine result yet.
    receipts = {r["key"]: r["sha256"] for r in m["receipt"]}
    receipts["job.json"] = sha(sources["job.json"])
    if sha(as_json(receipts)) != m["stamp"] or (not m["revision"] and hashes(sources) != receipts):
        raise ValueError("影像来源与接收凭据不一致。")
    return _media(job, m, profile), job.get("population", {}).get("fleet", {}).get("namespace")


def _changed(card, view):
    """Compare the live page with the frozen basis without editing an old version."""
    m = card.meta
    if not any("history_fields" in event or "measured" in event for event in m["events"]):
        return []
    mode = parse_json(read_file(card.job)).get("auto_grade", {})
    changed = set()
    if "batch_digest" in mode and (view["batches"] != 1 or view["unverified"]):
        changed.update(batch_facts(m["plan"]["classification"]))
    for key, old in mode.get("history", {}).items():
        row = view["rows"].get(key)
        if (
            not row
            or view["unverified"]
            or view["cohort"] != old["cohort"]
            or view["batches"] != old["batches"]
            or old["value"] != row["options"].get(old["choice"])
            or any(old[f] != row[f] for f in ("before", "current", "overlap"))
            or (
                "annual" in old
                and (
                    old["annual"] != view["annual_batches"] or old["as_of"][:4] != view["as_of"][:4]
                )
            )
        ):
            changed.add(key)
    return sorted(changed)


class History:
    """No durable index of subjects. Bound the lifetime and size of comparison sets."""

    def __init__(self):
        self.secret = secrets.token_bytes(32)
        self.lock = Lock()
        self.cache = OrderedDict()
        self.size = 0

    def forget(self, key):
        with self.lock:
            self._drop(key)

    def _drop(self, key):
        if value := self.cache.pop(key, None):
            self.size -= value[2]

    def _batch(self, card, m, *, current=False, strict=False, pinned=False):
        # A verified historical membership can outlive a compliance rejection.
        # It must never change eligibility for live totals or applicant history.
        returned = pinned and m["state"] == "RETURNED" and m["revision"]
        if (
            (not current and m["state"] not in ELIGIBLE and not returned)
            or not receipt_matches(m)
            or m["seal"] != plan_seal(m["stamp"], m["plan"])
            or m["handlers"] != m["events"][0]["assigned"]
        ):
            raise ValueError("范围记录不完整。")
        key = m["id"]
        version = (_version(m), m["state"], _version_files(card, m))
        with self.lock:
            entry = self.cache.get(key)
            if not strict and entry and entry[0] == version:
                self.cache.move_to_end(key)
                return entry[1]
        result = _read(card, m, self.secret, current)
        if version[2] != _version_files(card, m) or card.removed:
            raise Conflict("统计来源已更新，请重新核对。")
        batch, _ = result
        size = 1 + sum(
            len(x)
            for x in (
                batch.people,
                batch.vehicles,
                batch.links,
                batch.contacts,
                batch.linked,
                batch.fleet or (),
                batch.images,
            )
        )
        with self.lock:
            self._drop(key)
            self.cache[key] = (version, result, size)
            self.size += size
            while self.size > MAX_KEYS:
                self._drop(next(iter(self.cache)))
        return result

    def collect(self, records, *, strict=False, accepted=None, pinned=False):
        previous = []
        namespaces = set()
        unverified = 0
        for other, meta in records:
            try:
                batch, namespace = self._batch(other, meta, strict=strict, pinned=pinned)
            except (OSError, ValueError, KeyError, TypeError, IndexError, ArithmeticError):
                unverified += 1
                continue
            previous.append(batch)
            if accepted is not None:
                accepted.append((meta, batch))
            if namespace:
                namespaces.add(namespace)
        return previous, namespaces, unverified

    def build(self, card, records, detail, *, strict=False):
        m = card.meta
        day = today()
        previous, namespaces, unverified = self.collect(records, strict=strict)
        current, namespace = self._batch(card, m, current=True, strict=strict)
        if namespace:
            namespaces.add(namespace)
        result = summarize(previous, current, day)
        _, group, scene, exercise = _scope(m)
        result.update(group=group, scope=scene, unverified=unverified, exercise=exercise)
        if m.get("authority"):
            result["enterprise"] = True
        rows = result["rows"]
        if unverified:
            result["notes"].append(f"{unverified} 批历史任务待重新核验，已暂停采用跨批数字。")
        if len(namespaces) > 1:
            # Union across independent token keys would silently count repeats twice.
            rows.pop("domestic_vehicles", None)
            result["notes"].append("采集车清单来自不同密钥范围，无法合并去重。")
        # The same counts may describe a different population. Track original
        # receipts and immutable task identifiers, not workflow revisions:
        # re-approving a task must not invalidate every other confirmed batch.
        result["cohort"] = sha(
            as_json(sorted((meta["id"], sha(as_json(meta["receipt"]))) for _, meta in records))
        )
        result["changed"] = _changed(card, result)
        allowed = {q["key"] for q in detail.get("questions", [])}
        scope = m["plan"].get("grading_scope", {})
        if not scope.get("automatic") or unverified or result["changed"]:
            allowed.clear()
        for stage in detail.get("grading", {}).values():
            allowed.difference_update(c["field"] for c in stage.get("calculations", []))
        for field, row in rows.items():
            if field not in allowed:
                row["options"] = {}
        result["token"] = sha(as_json([_version(m), stamp(records), result]))
        if not strict:
            del result["cohort"]
            if m.get("authority"):
                # Do not create an oracle for a person's presence in some other
                # applicant's batch. The receipt and comparison stay server-side.
                result.pop("links", None)
                result.pop("annual_batches", None)
                fields = {"total", "partial", "options", "reference", "unique"}
                result["rows"] = {
                    key: {k: v for k, v in row.items() if k in fields} for key, row in rows.items()
                }
        return result


def members(cards, active, organization=None):
    scope = _scope(active)
    return [
        (c, m)
        for c, m in retained(cards, organization)
        if m["id"] != active["id"] and _scope(m) == scope
    ]


def stamp(records):
    return sorted(_version(m) for _, m in records)
