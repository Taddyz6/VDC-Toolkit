"""Application workflow. The VDC engine remains authoritative for all results and reviews."""

import secrets
import shutil
import tempfile
from contextlib import contextmanager, nullcontext
from pathlib import Path
from threading import RLock
from time import monotonic

from .. import workflow
from ..files import as_json, parse_json, read_file, sha
from ..media.models import DEFAULT_DIR
from ..service.redact import residuals
from . import (
    coverage,
    history,
    monitor,
    remediation_report,
    scale_audit,
    scale_sources,
    task_impact,
)
from .access import Denied, Hidden, Roster, authorize, permissions, routing, visible
from .archive import SCALE_FORMAT, internal_report
from .fields import matches_declaration, vin_column
from .intake import create, preflight, route_upload
from .organization import authorized
from .records import ACTIVE, KEY, REASONS, SCALE_KEY, VISIBLE, Card, Conflict, check_for, lease, now
from .review import amend, fingerprint, preview, verified
from .scale_store import CaseStore
from .worker import Changed, Worker, check_scope, next_state


def _decision(args, extras):
    comment = args.pop("comment", "")
    if not isinstance(comment, str) or len(comment) > 200 or not (comment or " ").isprintable():
        raise ValueError("审批意见限 200 字，请使用单行文本。")
    comment = comment.strip()
    if comment and residuals(comment, {}):
        raise ValueError("审批意见请填写问题和处置要求，不要粘贴原始敏感值。")
    decision = args.get("decision")
    if decision == "reject":
        if (
            args.keys() != {"decision", "reason"}
            or not isinstance(args["reason"], str)
            or args["reason"] not in REASONS
        ):
            raise ValueError("请指定退回原因。")
    elif decision != "approve" or args.keys() != {"decision", *extras}:
        raise ValueError("请核对决定和逐项确认内容。")
    return decision, comment


class Board:
    """Serialize mutations per card. A single worker bounds local CPU use."""

    def __init__(self, root: Path, *, models=DEFAULT_DIR, opa="opa", roster=None):
        self.roster = roster or Roster()
        self.root = root.absolute()
        self.owner = lease(self.root)
        self.closed = False
        self.lock = RLock()
        self.worker = Worker(models, opa, self._changes)
        self.evaluations = None
        self.cards = {}
        self.history = history.History()
        self.alert_totals = monitor.Totals()
        self.reviews = None
        self._due = {}
        try:
            for folder in self.root.iterdir():
                if KEY.fullmatch(folder.name):
                    self.cards[folder.name] = Card(folder)
            if org := self.roster.enterprise:
                self.reviews = CaseStore(self.root, org)
                self._sync(org.grants, recovering=True)
        except Exception:
            self.close()
            raise

    def evaluation_center(self, fixtures):
        from .evaluations import EvaluationCenter

        with self.lock:
            if self.closed:
                raise Conflict("本机服务已停止。")
            if self.evaluations is None:
                self.evaluations = EvaluationCenter(self.root, self.worker, fixtures)
            return self.evaluations

    def close(self):
        with self.lock:
            if self.closed:
                return
            self.closed = True
            for card in self.cards.values():
                card.stop.set()
        if self.evaluations:
            self.evaluations.stop()
        self.worker.pool.shutdown(wait=True)
        if self.evaluations:
            self.evaluations.close()
        if self.reviews:
            self.reviews.close()
        self.owner.close()

    def source(self, key):
        if not isinstance(key, str) or not KEY.fullmatch(key):
            raise ValueError("任务编号不符。")
        return self.root / key / "source"

    def engine(self, key):
        return self._lookup(key).engine

    def _lookup(self, key):
        with self.lock:
            if self.closed or not isinstance(key, str) or key not in self.cards:
                raise Hidden
            return self.cards[key]

    def wait(self, key, timeout):
        future = self._lookup(key).future
        if future is not None and not future.cancelled():
            future.result(timeout=timeout)

    def missing_assignments(self):
        """Do not silently hand old tasks to a new or incomplete local roster."""
        with self.lock:
            return sum(
                not authorized(c.meta, self.roster.enterprise)
                or any(
                    c.meta.get("handlers", {}).get(role) not in names
                    for role, names in self.roster.groups.items()
                )
                for c in self.cards.values()
            )

    def tasks(self, user):
        who = self.roster.principal(user)
        with self.lock:
            # Routing and state must refer to the same immutable card snapshot.
            snapshots = [c.meta for c in self.cards.values()]
        allowed = [m for m in snapshots if visible(m, who)]
        rows = [Card.brief(m) | routing(m, who) for m in allowed]
        if self.reviews:
            org = self.roster.enterprise
            scopes = [
                k for k, g in org.grants.items() if user in (g.alert_reviewer, g.evidence_contact)
            ]
            if scopes:
                self._sync(scopes, force=False)
            self.reviews.route_impacts(who, zip(allowed, rows, strict=True))
            if scopes:
                rows.extend(self.reviews.inbox(user))
        return sorted(rows, key=lambda x: (x["updated"], x["id"]), reverse=True)

    def alerts(self, user):
        org = self.roster.enterprise
        if (
            self.roster.identity(user)["role"] != "compliance"
            or not org
            or not (grants := org.monitored(user))
        ):
            raise Denied
        return self._overview(grants)[0]

    def scale_audit(self, user, query):
        return self._query_reviews(user, query)

    def audit_report(self, user, payload):
        if (
            not isinstance(payload, dict)
            or payload.keys() != {"filters", "snapshot"}
            or not isinstance(payload["snapshot"], str)
            or len(payload["snapshot"]) != 64
        ):
            raise ValueError("请按已核对的历史预警查询结果导出。")
        return self._query_reviews(user, payload["filters"], payload["snapshot"])

    def _query_reviews(self, user, query, snapshot=None):
        org = self.roster.enterprise
        if (
            self.roster.identity(user)["role"] != "compliance"
            or not org
            or not (owned := org.reviewable(user))
        ):
            raise Denied
        filters, page = scale_audit.filters(query, listing=snapshot is None)
        scope = filters["scope"]
        if scope and scope not in owned:
            raise Hidden
        with self.reviews.lock:
            scopes = [scope] if scope else owned
            participants = self._sync(scopes)
            reader = (
                self._source_reader(user, scopes, participants) if snapshot is not None else None
            )
            return self.reviews.search(user, filters, page, snapshot, reader=reader)

    def _overview(self, grants):
        org = self.roster.enterprise

        # Keep task locks independent. A change during verification gets one
        # fresh snapshot before the caller is asked to retry.
        for _ in range(2):
            day = history.today()
            with self.lock:
                groups = history.groups(self.cards.values(), org, grants)
            participants = {}
            result = monitor.overview(
                self.history, grants, groups, day, self.alert_totals, participants=participants
            )
            with self.lock:
                latest = history.groups(self.cards.values(), org, grants)
                if day == history.today() and monitor.version(groups) == monitor.version(latest):
                    return result, monitor.version(groups), participants, latest
        raise Conflict("授权范围的统计正在变化，请重新刷新预警。")

    def _sync(self, scopes, *, force=True, recovering=False):
        """Use one scope lock for case reconciliation, disposition and approval."""
        with self.reviews.lock:
            day, clock = history.today(), monotonic()
            grants = {}
            for scope in scopes:
                when, due = self._due.get(scope, (None, 0))
                if force or day != when or clock >= due:
                    grants[scope] = self.roster.enterprise.grants[scope]
                    self._due.pop(scope, None)
            if grants:
                snapshot, versions, participants, groups = self._overview(grants)
                self.reviews.reconcile(
                    snapshot,
                    {key: sha(as_json(v)) for key, v in versions.items()},
                    participants,
                    groups,
                    recovering=recovering,
                )
                self._due.update(dict.fromkeys(grants, (day, clock + 12)))
                return participants
            return {}

    @contextmanager
    def _changes(self, card, *, enabled=True):
        """Publish a verified source transition before the next compliance decision."""
        binding = card.meta.get("authority")
        if not enabled or not binding or not self.reviews:
            yield
            return
        with self.reviews.lock:
            old = card.meta
            try:
                yield
            finally:
                if card.removed or any(
                    old.get(k) != card.meta.get(k) for k in ("state", "generation", "superseded_by")
                ):
                    scope = binding["scope"]
                    try:
                        self._sync([scope])
                    except Exception:  # noqa: BLE001 - do not turn a committed engine result into a failed upload
                        # Retry on the next inbox read. Approval and case decisions
                        # always recheck synchronously and propagate any failure.
                        self._due.pop(scope, None)

    def _source_reader(self, user, scopes, participants):
        who = self.roster.principal(user)
        org = self.roster.enterprise
        if who["role"] != "compliance" or not set(scopes) <= org.reviewable(user).keys():
            raise Hidden
        with self.lock:
            groups = history.groups(self.cards.values(), org, scopes, include_returned=True)
        return scale_sources.Reader(who, participants, groups, self.history)

    def _scale_view(self, key, user, action=None, args=None):
        self.roster.identity(user)
        if not self.reviews:
            raise Hidden
        with self.reviews.lock:
            scope = self.reviews.scope_for(key, user)
            participants = self._sync([scope])
            reader = None
            if action in ("sources", "comparison", "report"):
                if action == "report" and scope not in self.roster.enterprise.reviewable(user):
                    raise Denied
                reader = self._source_reader(user, {scope}, participants)
                if action == "sources":
                    return self.reviews.sources(key, reader.who, args, reader)
            return self.reviews.view(
                key, user, action, args, participants=participants, reader=reader
            )

    def _gate(self, m, *, force=True):
        scope = m["authority"]["scope"]
        first = m["events"][0]
        with self.reviews.lock:
            self._sync([scope], force=force)
            return self.reviews.gate(scope, first["scene"], first["exercise"])

    def updates(self, user, key, after=0):
        """One scoped refresh, even if a revision changes between list and detail."""
        rows = self.tasks(user)
        selected = next((r for r in rows if r["id"] == key), None)
        current = None
        if selected and selected["seq"] > after:
            try:
                current = self.detail(key, user)
            except Hidden:
                # A purge or new generation changed visibility during the refresh.
                rows.remove(selected)
            else:
                # Detail verification can invalidate a previously listed version.
                # Project only the same brief fields that the inbox normally exposes.
                selected.update({k: current.get(k) for k in selected})
                rows.sort(key=lambda x: (x["updated"], x["id"]), reverse=True)
        response = {"tasks": rows, "current": current}
        if (
            self.reviews
            and selected
            and current is None
            and selected["state"] in ("COMPLIANCE", "REVIEWED", "ARCHIVED")
        ):
            # A linked case can change while the task's own revision stays fixed.
            # Refresh just this panel so review drafts and loaded pages survive.
            with self.reviews.lock:
                with self.lock:
                    card = self.cards.get(key)
                    m = card.meta if card else None
                if not m or not m.get("authority") or selected["seq"] != m["seq"]:
                    return response
                who = self.roster.principal(user)
                if task_impact.eligible(m, who):
                    try:
                        response["impact"] = self.reviews.impact(m, who)
                    except Conflict:
                        response["impact"] = {"unavailable": True}
                if m["handlers"]["compliance"] != user:
                    return response
                if m["state"] == "COMPLIANCE":
                    response["scale_gate"] = self._gate(m, force=False)
                if m["authority"]["scope"] in self.roster.enterprise.reviewable(user):
                    try:
                        response["scale_review"] = self.reviews.task_view(m, user)
                    except Conflict:
                        response["scale_review"] = {"unavailable": True}
        return response

    def submit(self, config, files, *, user, parent=None):
        if not isinstance(config, dict):
            raise Denied
        config = config.copy()
        handlers, authority = self.roster.route(user, config)
        route_upload(config, files)
        config.setdefault("rules", bool(shutil.which(self.worker.opa)))
        config["actor"] = user
        if parent is not None:
            previous = self._lookup(parent)
            with previous.lock, self._changes(previous):
                if previous.removed or previous.meta["actor"] != user:
                    raise Hidden
                if (
                    "replace" not in permissions(previous.meta, self.roster.principal(user))
                    or config.get("kind") != previous.meta["kind"]
                ):
                    raise Conflict("只可关联同类型的待整改任务。")
                if previous.meta["rules"] and config.get("rules") is not True:
                    raise Conflict("原任务启用了分级，关联重提时须重新核对分级范围和事实。")
                if authority != previous.meta.get("authority"):
                    raise Conflict("关联重提不能改变企业授权范围。")
                new = self._submit(config, files, handlers, parent, authority)
                previous.change(
                    "replaced", user, superseded_by=new["id"], info={"replacement": new["id"]}
                )
                return new
        return self._submit(config, files, handlers, None, authority)

    def _submit(self, config, files, handlers, parent, authority):
        key = "vdc-" + secrets.token_hex(6)
        dest = self.root / key
        with tempfile.TemporaryDirectory(dir=self.root, prefix=".intake-") as tmp:
            folder = Path(tmp) / key
            source = folder / "source"
            source.mkdir(mode=0o700, parents=True)
            job = create(source, key, config, files, root=self.root, authority=authority)
            actor = handlers["applicant"]
            binding = {"authority": authority.copy()} if authority else {}
            context = {}
            if authority:
                population = parse_json(read_file(job))["population"]
                exercise = population.get("exercise", False)
                context = {
                    "authority": authority.copy(),
                    "scene": config.get("scene", "service"),
                    "exercise": exercise,
                }
                if parent:
                    old = self._lookup(parent).meta
                    if old["events"][0]["exercise"] != exercise:
                        raise Conflict("演练与正式任务不可关联重提。")
                    context["rechecking"] = old["state"] != "RETURNED" and history.contributed(old)
                    if context["rechecking"] and old["events"][0]["scene"] != context["scene"]:
                        raise Conflict("原批次正在参与统计，关联重提须保留原采集场景。")
            initial = {
                **binding,
                "id": key,
                "kind": config["kind"],
                "actor": actor,
                "handlers": handlers,
                "created": now(),
                "rules": config.get("rules", False),
                "parent": parent,
                "generation": 1,
                "plan": {},
                "revision": None,
                "stamp": fingerprint(job),
                "receipt": [file.receipt for file in files if file.field != "collectors"],
                "opened": [],
                "progress": None,
                "committing": False,
            }
            card = Card(folder, initial)
            card.change(
                "submitted",
                actor,
                state="PREFLIGHT",
                info={
                    "parent": parent,
                    **context,
                    "assigned": handlers.copy(),
                    "receipt_digest": sha(as_json(initial["receipt"])),
                },
            )
            with self.lock:
                if self.closed:
                    raise Conflict("工作台正在关闭。")
                folder.rename(dest)
                card.folder, card.path = dest, dest / "card.json"
                self.cards[key] = card
                self.worker.schedule(card, preflight)
                return Card.brief(card.meta)

    def _result(self, card):
        m = card.meta
        if m["state"] not in VISIBLE or not m["revision"]:
            return {}
        try:
            result = verified(card.engine, m)
            observed = next_state(result["summary"])
            if observed != ("REVIEWED" if m["state"] == "ARCHIVED" else m["state"]):
                raise Changed
            return result
        except Exception:  # noqa: BLE001 - never show cached results if verification fails
            card.change(
                "invalidated",
                state="INVALID",
                revision=None,
                opened=[],
                info={"previous": m["revision"]},
            )
            return {}

    def _history(self, card, result, *, strict=False):
        with self.lock:
            members = history.members(self.cards.values(), card.meta, self.roster.enterprise)
        try:
            view = self.history.build(card, members, result, strict=strict)
            with self.lock:
                latest = history.members(self.cards.values(), card.meta, self.roster.enterprise)
                if history.stamp(members) != history.stamp(latest):
                    raise Conflict("统计批次已变化，请刷新后重新核对。")
        except (OSError, KeyError, TypeError, IndexError, ArithmeticError, ValueError):
            if strict:
                raise Conflict("统计依据已变化，请刷新后重新核对。") from None
            view = {"unavailable": True}
        if card.meta.get("authority") or members or view.get("unavailable") or view.get("changed"):
            result.pop("batch_offer", None)
        return view

    def _reads_totals(self, m):
        if not m.get("authority"):
            return True
        return (
            m["state"] in history.ELIGIBLE
            and not m.get("superseded_by")
            and m["actor"] in self.roster.enterprise.grants[m["authority"]["scope"]].readers
        )

    def detail(self, key, user):
        if isinstance(key, str) and SCALE_KEY.fullmatch(key):
            return self._scale_view(key, user)
        card = self._lookup(key)
        who = self.roster.principal(user)
        with card.lock:
            if not visible(card.meta, who):
                raise Hidden
            result = self._result(card)
            data = card.detail() | result | routing(card.meta, who)
            data["allowed"] = sorted(permissions(card.meta, who))
            # Never offer a link to an unrelated reviewer's task, or to a
            # linked record already removed by the applicant.
            if card.meta.get("authority"):
                data.pop("batch_offer", None)
                if "purge" in data["allowed"] and self.reviews.holds_task(card.meta):
                    data["allowed"].remove("purge")
                if who["role"] == "compliance" and data["state"] == "COMPLIANCE":
                    with self.reviews.lock:
                        data["scale_gate"] = self._gate(card.meta)
                        if review := self.reviews.task_view(card.meta, user):
                            data["scale_review"] = review
                elif data["state"] in ("REVIEWED", "ARCHIVED"):
                    try:
                        work = self.reviews.impact(card.meta, who)
                        if work:
                            data["impact"] = work
                            self.reviews.route_impacts(who, [(card.meta, data)])
                    except Conflict:
                        data["impact"] = {"unavailable": True}
                    try:
                        data["scale_review"] = self.reviews.task_view(card.meta, user)
                    except Conflict:
                        data["scale_review"] = {"unavailable": True}
                        data["allowed"] = [
                            a for a in data["allowed"] if a not in ("archive", "report")
                        ]
            if who["role"] == "applicant":
                if data["state"] in {
                    "SCOPE",
                    "BUSINESS",
                    "COMPLIANCE",
                    "HOLD",
                    "REVIEWED",
                } and self._reads_totals(card.meta):
                    data["history"] = self._history(card, data)
                with self.lock:
                    for field in ("parent", "superseded_by"):
                        linked = self.cards.get(data.get(field))
                        data[field + "_available"] = bool(linked and visible(linked.meta, who))
            remediation_report.private_receipts(data, who)
            if card.meta.get("opened_by") != user:
                data["opened"] = []
            if "review" in data["allowed"]:
                data["coverage"] = coverage.progress(card.meta, user)
            return data

    def action(self, key, action, payload, *, user):
        if isinstance(key, str) and SCALE_KEY.fullmatch(key):
            return self._scale_view(key, user, action, payload)
        card = self._lookup(key)
        who = self.roster.principal(user)
        with card.lock, self._changes(card, enabled=action != "preview"):
            if not visible(card.meta, who):
                raise Hidden
            if not isinstance(payload, dict):
                raise ValueError("操作需要 JSON 对象。")  # noqa: TRY004 - invalid request
            args = payload.copy()
            card.expect(args)
            m, state = card.meta, card.meta["state"]
            if action == "impact":
                if not self.reviews or not task_impact.eligible(m, who):
                    raise Denied
                if not self._result(card):
                    raise Conflict("任务版本已更新，已暂停历史复核。")
                self._sync([m["authority"]["scope"]])
                self.reviews.impact(m, who, args)
                return self.detail(key, user)
            authorize(m, who, action, args)
            actor = who["id"]
            if action == "preview":
                if state not in VISIBLE - {"ARCHIVED"} or not m["revision"]:
                    raise Conflict("当前没有可查看的副本。")
                return self._preview(card, actor, args)
            if action == "report" and state == "ARCHIVED":
                return self._report(card, who, args)
            if action == "cancel" and state in ACTIVE - {"CANCELLING"} and not args:
                if m["committing"]:
                    raise Conflict("已进入最终核验，请等待结果。")
                card.stop.set()
                card.change("cancel", actor, state="CANCELLING")
                if card.future.cancel():
                    card.change("cancelled", state="CANCELLED", progress=None, committing=False)
            elif action == "retry" and state in ("INTERRUPTED", "CANCELLED", "FAILED") and not args:
                if fingerprint(card.job) != m["stamp"]:
                    raise Conflict("输入已变化，请重新提交。")
                card.change(
                    "retry",
                    actor,
                    state="PREFLIGHT",
                    error=None,
                    plan={},
                    opened=[],
                    committing=False,
                )
                self.worker.schedule(card, preflight)
            elif action == "scope" and state == "SCOPE":
                self._scope(card, actor, args)
            elif action == "review" and state in ("BUSINESS", "COMPLIANCE"):
                self._review(card, actor, args)
            elif action == "archive" and state == "REVIEWED" and not args:
                if not self._result(card):
                    raise Conflict("复核版本已变化，无法归档。")
                checkpoint = nullcontext({})
                if m.get("authority"):
                    self._sync([m["authority"]["scope"]])
                    checkpoint = self.reviews.checkpoint(m, "archive")
                with checkpoint as proof:
                    card.change(
                        "archived",
                        actor,
                        state="ARCHIVED",
                        info={"scale_recorded": True, "scale_format": SCALE_FORMAT}
                        if proof
                        else None,
                        **proof,
                    )
            elif action in ("correct", "supplement", "narrow"):
                self._revise(card, actor, action, args)
            elif action == "purge" and state not in ACTIVE and args == {"confirm": key}:
                return self._purge(card)
            else:
                raise Conflict("当前步骤不允许这项操作。")
            return self.detail(key, user)

    def _report(self, card, who, args):
        m = card.meta
        detailed = args.get("include_scale") is True
        following = args.get("include_remediation") is True
        allowed = {"include_scale"} if detailed else set()
        if following:
            allowed.update(("include_remediation", "remediation_token"))
            if not task_impact.eligible(m, who) or not isinstance(
                args.get("remediation_token"), str
            ):
                raise Denied
        if args.keys() != allowed:
            raise Denied
        grant = m.get("authority")
        if detailed and (
            not grant
            or who["role"] != "compliance"
            or grant["scope"] not in self.roster.enterprise.reviewable(who["id"])
        ):
            raise Denied
        result = self._result(card)
        if not result:
            raise Conflict("归档版本核验失败，已停止生成报告。")
        data = self.reviews.task_view(m, who["id"]) if grant else None
        if detailed and not (data and data.get("items")):
            raise Denied
        report = internal_report(m, result, scale=data, detailed=detailed)
        info = {"restricted": True} if detailed else {}
        if following:
            # Task seq and archived revision stay unchanged while a remedy progresses.
            # Re-read the journal under the same locks and check the viewed token.
            impact = self.reviews.impact(m, who)
            report, info["remediation_export"] = remediation_report.supplement(
                report, impact, args["remediation_token"], restricted=detailed
            )
        card.change("report", who["id"], advance=False, info=info)
        return report

    def _scope(self, card, actor, args):
        if actor == card.meta["actor"]:
            raise Conflict("请由申请人之外的人员确认使用范围。")
        column = vin_column(card.meta["plan"])
        extra = {"verified_vin_column": column} if column is not None else {}
        decision, comment = _decision(args, {"confirmed", *extra})
        if decision == "reject":
            card.change(
                "scope_return",
                actor,
                state="RETURNED",
                info={"reason": args["reason"], "comment": comment},
            )
            return
        if args["confirmed"] is not True:
            raise ValueError("请逐项核对保留范围和处理方式。")
        if not matches_declaration(column, args):
            raise ValueError("请单独核对申请人声明的 VIN 来源列。")
        try:
            check_scope(card)
        except (ValueError, OSError):
            card.change("invalidated", state="INVALID")
            raise Conflict("预检后的输入有变动，请重新提交。") from None
        card.change(
            "confirmed",
            actor,
            state="QUEUED",
            info={
                "seal": card.meta["seal"],
                "comment": comment,
                "outputs": card.meta["plan"]["outputs"],
                "input_counts": card.meta["plan"]["counts"],
                **extra,
            },
        )
        self.worker.schedule(card)

    def _preview(self, card, actor, args):
        result = preview(card.engine, card.job, card.meta, args)
        info = {k: args[k] for k in ("asset", "table", "start") if k in args}
        key = args.get("table", args.get("asset"))
        assigned = "review" in permissions(card.meta, self.roster.principal(actor))
        changed = {}
        opened = [key] if result["total"] else []
        if assigned:
            windows, result["coverage"] = coverage.record(card.meta, actor, key, result)
            opened = sorted(windows["ranges"])
            changed.update(read_windows=windows, opened=opened, opened_by=actor)
        if (
            args.get("original")
            or not assigned
            or card.meta.get("opened_by") != actor
            or card.meta.get("opened") != opened
        ):
            info["step"] = card.meta["state"]
            card.change(
                "original" if args.get("original") else "viewed",
                actor,
                info=info,
                advance=False,
                **changed,
            )
        elif assigned:
            card.remember_windows(windows)
        return {**result, "opened": opened}

    def _review(self, card, actor, args):
        state = card.meta["state"]
        role = state.lower()
        if "location" in args and args.get("decision") == "reject":
            coverage.check_location(card.meta, actor, args["location"])
            location = {"location": args.pop("location").copy()}
        else:
            location = {}
        decision, comment = _decision(args, {"checks"})
        loaded = coverage.progress(card.meta, actor)
        if decision == "approve" and not loaded["complete"]:
            raise Conflict("本轮副本尚未全部载入，请先查看剩余内容。")
        if decision == "approve" and (
            not card.meta.get("opened")
            or card.meta.get("opened_by") != actor
            or args["checks"] != check_for(card.meta)
        ):
            raise Conflict("请打开本轮副本并逐项核对，再提交复核。")
        if not self._result(card):
            raise Conflict("版本核验未通过，已阻止复核。")
        receipt = {}
        checkpoint = nullcontext({})
        if role == "compliance" and decision == "approve" and card.meta.get("authority"):
            gate = self._gate(card.meta)
            if gate["required"] and gate["pending"]:
                raise Conflict("同一授权范围及场景仍有待处理的规模预警，请先完成预警复核。")
            if gate["required"]:
                receipt["scale_checked"] = True
            receipt["scale_recorded"] = True
            checkpoint = self.reviews.checkpoint(card.meta, "approval")
        with checkpoint as proof:
            result = workflow.review(card.engine, card.meta["revision"], role, actor, decision)
            card.change(
                "decision",
                actor,
                **proof,
                state=next_state(result),
                opened=[],
                info={
                    "role": role,
                    "comment": comment,
                    "opened": card.meta.get("opened", []),
                    "coverage": loaded,
                    **receipt,
                    **location,
                    **args,
                },
            )

    def _revise(self, card, actor, action, args):
        m = card.meta
        if action == "narrow":
            if (
                m["kind"] != "service"
                or actor != m["actor"]
                or m["state"]
                not in ("SCOPE", "RETURNED", "BLOCKED", "BUSINESS", "COMPLIANCE", "HOLD")
            ):
                raise Conflict("仅申请人可在完成复核前收窄工单保留范围。")
            check_scope(card)
        elif m["state"] not in ("BUSINESS", "COMPLIANCE", "RETURNED", "HOLD") or not m["revision"]:
            raise Conflict("当前步骤不允许修改副本。")
        if action == "supplement" and m["state"] != "HOLD":
            raise Conflict("只有需补证的结果可补充事实。")
        result = self._result(card)
        if not result and m["revision"]:
            raise Conflict("版本核验未通过。")
        generation = m["generation"] + 1
        dest = card.job.parent / f"job-{generation}.json"
        history_view = None
        if action == "supplement" and args.keys() & {"use_history", "use_batch", "refresh_history"}:
            if not self._reads_totals(m) or (m.get("authority") and "use_batch" in args):
                raise Denied
            history_view = self._history(card, result, strict=True)
            if "refresh_history" in args and args["refresh_history"] != history_view["token"]:
                raise Conflict("历史统计已更新，请刷新后重新核对。")
            claim = args.get("use_history")
            if "use_history" in args and (
                not isinstance(claim, dict) or claim.get("token") != history_view["token"]
            ):
                raise Conflict("历史批次或统计日期已变化，请刷新后重新核对。")
        offer = result.get("batch_offer")
        amend(
            card.engine,
            m,
            card.job,
            dest,
            action,
            args,
            result.get("questions", []),
            offer,
            history_view,
        )
        info = {"previous": m["revision"]}
        prior = {
            "generation": m["generation"],
            "outputs": m["plan"]["outputs"],
            "counts": result.get("summary", {}).get("counts"),
            "state": m["state"],
        }
        if action == "narrow":
            info["removed"] = sorted(args["omit"])
        elif action == "supplement":
            info["fields"] = sorted(args.get("facts", {}))
            if "refresh_history" in args:
                info["recount"] = history_view["changed"]
            if args.get("use_batch"):
                info["measured"] = offer["fields"]
            if args.get("use_history"):
                info["history_fields"] = sorted(args["use_history"]["choices"])
        elif m["kind"] == "service":
            info.update(row=args["row"], label=args["label"])
        else:
            info.update(asset=args["asset"], edits=len(args["edits"]))
        card.change(
            action,
            actor,
            info=info,
            state="PREFLIGHT",
            plan={},
            stamp=fingerprint(dest),
            generation=generation,
            revision=None,
            opened=[],
            prior=prior,
            seal=None,
        )
        self.worker.schedule(card, preflight)

    def _purge(self, card):
        if self.reviews and card.meta.get("authority") and self.reviews.holds_task(card.meta):
            raise Conflict("请核对本任务的整改记录，确认已完成验收后再清理。")
        key = card.meta["id"]
        if (
            card.folder != self.root / key
            or not KEY.fullmatch(key)
            or card.folder.is_symlink()
            or card.removed
        ):
            raise Conflict("无法确认任务目录。")
        with self.lock:
            # Never interpret the confirmation string as a path.
            shutil.rmtree(card.folder)
            card.removed = True
            del self.cards[key]
            self.history.forget(key)
            self.alert_totals.clear()
        if self.reviews and card.meta.get("authority"):
            self.reviews.forget_task(card.meta)
        return {"deleted": key}
