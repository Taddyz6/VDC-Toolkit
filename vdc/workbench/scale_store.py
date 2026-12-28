"""Local per-grant incident ledger. SQL projects inbox summaries without reading materials."""

import sqlite3
from contextlib import contextmanager
from threading import RLock

from ..files import as_json, parse_json, sha
from . import scale_audit as audit
from . import scale_review as review
from . import scale_sources, task_impact, task_scale
from .access import Denied, Hidden
from .organization import authorized
from .records import Conflict

_SCHEMA = """
CREATE TABLE IF NOT EXISTS scale_cases (
 id TEXT PRIMARY KEY,
 binding TEXT NOT NULL,
 scene TEXT NOT NULL,
 exercise INTEGER NOT NULL,
 metric TEXT NOT NULL,
 period TEXT NOT NULL,
 live INTEGER NOT NULL,
 seq INTEGER NOT NULL,
 state TEXT NOT NULL,
 summary BLOB NOT NULL,
 body BLOB NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS one_episode ON scale_cases
 (binding,scene,exercise,metric,period) WHERE live=1;
CREATE INDEX IF NOT EXISTS by_grant ON scale_cases(binding,state);
"""


def _binding(org, scope):
    grant = org.grants[scope]
    # Changing a reviewer or a material recipient must not transfer private history.
    return sha(
        as_json(
            [
                org.id,
                scope,
                sorted(grant.departments),
                grant.alert_reviewer,
                grant.evidence_contact,
                org.employees.get(grant.evidence_contact),
            ]
        )
    )


def _measurements(group, day):
    for key, row in group["rows"].items():
        period = day[:4] if key == "outbound_ytd_people" else ""
        identity = (group["scope"], group["scene"], group["exercise"], key, period)
        sample = {
            k: group[k]
            for k in ("batches", "departments", "pending", "unverified", "near_percent", "notes")
        }
        lines = [k for k in ("rule", "internal") if row[k] and row[k]["level"] == "reached"]
        yield identity, {**sample, "as_of": day, "lines": lines, "row": row}


def _record(row, summary=False):
    data = parse_json(row["summary"] if summary else row["body"])
    if any(row[k] != data[k] for k in ("id", "metric", "state", "seq", "scene", "exercise")):
        raise Conflict("预警记录不一致，请核对本机台账。")
    if not summary:
        if (
            data["period"] != row["period"]
            or data["live"] != row["live"]
            or review.brief(data) != parse_json(row["summary"])
        ):
            raise Conflict("预警状态与索引不一致，请核对本机台账。")
        for event in data["events"]:
            if "file" in event and sha(event["file"]["text"].encode()) != event["file"]["sha256"]:
                raise Conflict("材料校验不一致，已暂停查看和办理。")
    return data


class CaseStore:
    def __init__(self, root, org):
        self.lock = RLock()
        self.org = org
        self.bindings = {_binding(org, k): k for k in org.grants}
        path = root / ".scale-reviews.sqlite3"
        if path.is_symlink() or (path.exists() and not path.is_file()):
            raise ValueError("预警台账须为本机普通文件。")
        self.db = sqlite3.connect(path, check_same_thread=False)
        try:
            path.chmod(0o600)
            self.db.row_factory = sqlite3.Row
            self.db.executescript(
                _SCHEMA
                + audit.SCHEMA
                + task_scale.SCHEMA
                + scale_sources.SCHEMA
                + task_impact.SCHEMA
            )
            task_impact.upgrade(self.db)
        except Exception:
            self.db.close()
            raise

    def close(self):
        with self.lock:
            self.db.close()

    def _save(self, case, *, previous=None):
        body = as_json(case)
        summary = as_json(review.brief(case))
        values = (case["live"], case["seq"], case["state"], summary, body, case["id"])
        if previous is not None:
            cursor = self.db.execute(
                "UPDATE scale_cases SET live=?,seq=?,state=?,summary=?,body=? WHERE id=? AND seq=?",
                (*values, previous),
            )
            if cursor.rowcount != 1:
                raise Conflict("预警已由其他会话更新，请重新核对。")
        else:
            self.db.execute(
                "INSERT INTO scale_cases(live,seq,state,summary,body,id,binding,scene,exercise,metric,period)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    *values,
                    _binding(self.org, case["scope"]),
                    case["scene"],
                    case["exercise"],
                    case["metric"],
                    case["period"],
                ),
            )
        audit.index(self.db, case, body)

    def reconcile(self, overview, sources, participants, groups, *, recovering=False):
        day = overview["as_of"]
        current = {}
        for group in overview["groups"]:
            current.update(_measurements(group, day))
        with self.lock, self.db:
            for grant in overview["scopes"]:
                scope = grant["id"]
                binding = _binding(self.org, scope)
                rows = self.db.execute(
                    "SELECT c.*, i.fingerprint AS indexed FROM scale_cases c "
                    "LEFT JOIN scale_audit_index i ON c.id=i.id WHERE c.binding=? AND c.live=1",
                    (binding,),
                ).fetchall()
                for row in rows:
                    case = _record(row)
                    if case["scope"] != scope:
                        raise Conflict("预警范围与索引不一致。")
                    key = (scope, row["scene"], bool(row["exercise"]), row["metric"], row["period"])
                    sample = current.pop(key, None)
                    if row["indexed"] is None:
                        audit.index(self.db, case, row["body"])
                    before = len(case["events"])
                    if review.observe(case, sample, sources.get(key[:3]), day):
                        if row["indexed"] is not None and row["indexed"] != sha(row["body"]):
                            raise Conflict(task_scale.MISMATCH)
                        if (
                            sample is not None
                            and len(case["events"]) > before
                            and case["events"][-1]["event"] in ("escalated", "reopened", "ended")
                        ):
                            scale_sources.remember(
                                self.db, case, participants[key[:3]].get(key[3], ())
                            )
                        self._save(case, previous=row["seq"])
                    if case["live"] and sample["lines"]:
                        members = participants[key[:3]].get(key[3], ())
                        task_scale.register(self.db, case, members)
                        changed = len(case["events"]) > before and "recheck" in case["events"][-1]
                        recover_open = (
                            recovering
                            and case["state"] in review.OPEN
                            and any("recheck" in e for e in review.display_events(case))
                        )
                        if changed or recover_open:
                            self._check_index(
                                case, as_json(case) if case["seq"] != row["seq"] else row["body"]
                            )
                            task_impact.assess(
                                self.db,
                                binding,
                                case,
                                groups[key[:3]],
                                members,
                                recovering=not changed,
                            )
            for key, sample in current.items():
                if sample["lines"]:
                    case = review.new_review(key, sample, sources[key[:3]])
                    scale_sources.remember(self.db, case, participants[key[:3]][key[3]])
                    self._save(case)
                    task_scale.register(self.db, case, participants[key[:3]].get(key[3]))

    def _grant(self, row, user):
        if not row or row["binding"] not in self.bindings:
            raise Hidden
        scope = self.bindings[row["binding"]]
        g = self.org.grants[scope]
        if _binding(self.org, scope) != row["binding"] or (
            user != g.alert_reviewer and (user != g.evidence_contact or row["state"] != review.WAIT)
        ):
            raise Hidden
        return scope, g

    def inbox(self, user):
        result = []
        with self.lock:
            for binding, scope in self.bindings.items():
                grant = self.org.grants[scope]
                if user not in (grant.alert_reviewer, grant.evidence_contact):
                    continue
                query = "SELECT id,metric,state,seq,scene,exercise,binding,summary FROM scale_cases WHERE binding=?"
                params = (binding,)
                if user == grant.evidence_contact:
                    query += " AND state=?"
                    params += (review.WAIT,)
                for row in self.db.execute(query, params):
                    self._grant(row, user)
                    item = _record(row, summary=True)
                    if item["scope"] != scope:
                        raise Hidden
                    result.append(review.project(item, grant, user))
        return result

    def scope_for(self, key, user):
        with self.lock:
            row = self.db.execute(
                "SELECT binding,state FROM scale_cases WHERE id=?", (key,)
            ).fetchone()
            return self._grant(row, user)[0]

    def view(self, key, user, action=None, args=None, *, participants=None, reader=None):
        with self.lock, self.db:
            row = self.db.execute("SELECT * FROM scale_cases WHERE id=?", (key,)).fetchone()
            scope, grant = self._grant(row, user)
            if action in ("report", "comparison") and user != grant.alert_reviewer:
                raise Denied
            case = _record(row)
            if case["scope"] != scope:
                raise Hidden
            if action in ("report", "comparison"):
                if not isinstance(args, dict) or args.keys() != {"seq", "revision"}:
                    raise ValueError("仅支持核对预警单的当前版本。")
                if (
                    type(args["seq"]) is not int
                    or args["seq"] != case["seq"]
                    or args["revision"] is not None
                ):
                    raise Conflict("预警已更新，请重新查看后核对。")
                self._ensure_index({row["binding"]: scope})
                self._check_index(case, row["body"])
                if action == "comparison":
                    return audit.comparison(self.db, case, reader)
                return audit.generate(self.db, user, [case], reader=reader)
            if action is not None:
                self._check_index(case, row["body"])
                review.apply_action(case, grant, user, action, args)
                if action == "resolve":
                    group = scope, case["scene"], case["exercise"]
                    scale_sources.remember(
                        self.db, case, participants[group].get(case["metric"], ())
                    )
                self._save(case, previous=row["seq"])
                if user == grant.evidence_contact:
                    return {"submitted": True}
            result = review.project(review.brief(case), grant, user, case)
            if user == grant.alert_reviewer:
                result["reports"] = audit.receipts(self.db, key, user)
            return result

    def _ensure_index(self, bindings):
        # Populate old ledgers in place without writing to any case, note or decision.
        for binding, scope in bindings.items():
            missing = self.db.execute(
                "SELECT c.* FROM scale_cases c LEFT JOIN scale_audit_index i ON c.id=i.id "
                "WHERE c.binding=? AND (i.id IS NULL OR c.seq!=i.seq)",
                (binding,),
            )
            for row in missing:
                case = _record(row)
                if case["scope"] != scope:
                    raise Hidden
                audit.index(self.db, case, row["body"])

    def _check_index(self, case, body):
        current = self.db.execute(
            "SELECT * FROM scale_audit_index WHERE id=?", (case["id"],)
        ).fetchone()
        if not current or tuple(current) != audit.facts(case, body):
            raise Conflict("预警依据与查询索引不一致，已暂停导出。")

    def _verified_matches(self, rows, user):
        for entry in rows:
            row = self.db.execute("SELECT * FROM scale_cases WHERE id=?", (entry["id"],)).fetchone()
            scope, grant = self._grant(row, user)
            if user != grant.alert_reviewer or entry["binding"] != row["binding"]:
                raise Hidden
            case = _record(row)
            if case["scope"] != scope:
                raise Hidden
            self._check_index(case, row["body"])
            yield case

    def search(self, user, filters, page, snapshot, *, reader):
        with self.lock, self.db:
            grants = self.org.reviewable(user)
            bindings = {
                token: scope
                for token, scope in self.bindings.items()
                if scope in grants
                and (not filters["scope"] or scope == filters["scope"])
                and _binding(self.org, scope) == token
            }
            if not bindings:
                raise Hidden
            self._ensure_index(bindings)
            result = audit.page(self.db, bindings, grants, filters, page)
            if snapshot is None:
                return result
            if result["snapshot"] != snapshot:
                raise Conflict("匹配的预警记录已变化，请重新查询并核对后导出。")
            rows = audit.matches(self.db, bindings, filters)
            return audit.generate(
                self.db, user, self._verified_matches(rows, user), filters, reader=reader
            )

    def _linked_case(self, row):
        case = _record(row)
        self._check_index(case, row["body"])
        return case

    def sources(self, key, who, args, reader):
        with self.lock:
            row = self.db.execute("SELECT * FROM scale_cases WHERE id=?", (key,)).fetchone()
            scope, grant = self._grant(row, who["id"])
            if who["role"] != "compliance" or who["id"] != grant.alert_reviewer:
                raise Hidden
            case = self._linked_case(row)
            if case["scope"] != scope:
                raise Hidden
            return scale_sources.page(self.db, case, who, args, reader, self.task_view)

    def task_view(self, meta, user):
        if user not in meta["handlers"].values() or not authorized(meta, self.org):
            raise Hidden
        scope = meta["authority"]["scope"]
        grant = self.org.grants[scope]
        detailed = user == meta["handlers"]["compliance"] == grant.alert_reviewer
        with self.lock:
            return task_scale.project(
                self.db,
                meta,
                _binding(self.org, scope),
                grant,
                self._linked_case,
                detailed=detailed,
            )

    def route_impacts(self, who, tasks):
        groups = {}
        for meta, row in tasks:
            if task_impact.eligible(meta, who):
                source, version = task_scale.identity(meta)
                groups.setdefault(meta["authority"]["scope"], {})[version] = (
                    source,
                    row,
                    meta["handlers"],
                )
        with self.lock:
            for scope, selected in groups.items():
                task_impact.inbox(self.db, _binding(self.org, scope), selected, who)

    def impact(self, meta, who, args=None):
        if not task_impact.eligible(meta, who):
            if args is not None:
                raise Denied
            return None
        scope = meta["authority"]["scope"]
        fields = (
            self.db,
            _binding(self.org, scope),
            meta,
            who,
            self.org.grants[scope],
            self._linked_case,
        )
        with self.lock, self.db:
            if args is not None:
                # Revalidate the original decisions and archive checkpoints before writing.
                self.task_view(meta, who["id"])
                return task_impact.act(*fields, args)
            return task_impact.project(*fields)

    @contextmanager
    def checkpoint(self, meta, phase):
        scope = meta["authority"]["scope"]
        binding = _binding(self.org, scope)
        grant = self.org.grants[scope]
        with self.lock, self.db:
            if phase == "archive":
                self.task_view(meta, meta["actor"])
            cases = task_scale.related(self.db, meta, binding, self._linked_case)
            marks = task_scale.freeze(self.db, meta, phase, binding, grant, cases)
            yield {"scale_proofs": marks}

    def holds_task(self, meta):
        with self.lock:
            return task_impact.holds_task(self.db, meta)

    def forget_task(self, meta):
        with self.lock, self.db:
            task_scale.forget(self.db, meta)
            self.db.execute(
                "DELETE FROM scale_impacts WHERE source_tag=?", (task_scale.source_tag(meta),)
            )

    def gate(self, scope, scene, exercise):
        with self.lock:
            row = self.db.execute(
                "SELECT COUNT(*) FROM scale_cases WHERE binding=? AND scene=? AND exercise=? "
                "AND live=1 AND state!=?",
                (_binding(self.org, scope), scene, exercise, review.CLOSED),
            ).fetchone()
            return {"required": self.org.grants[scope].review_before_approval, "pending": row[0]}
