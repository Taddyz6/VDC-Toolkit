"""One cancellable CPU lane for preflight, native execution and verified reconciliation."""

import re
from concurrent.futures import ThreadPoolExecutor

from .. import workflow
from ..media.models import prepare
from ..policy import rule_hash
from .coverage import POLICY
from .review import fingerprint, plan_seal, receipt_matches, verified


class Stopped(Exception):
    pass


class Changed(ValueError):
    pass


def safe_issue(exc):
    # Native validation messages use positions and fixed labels. Don't echo arbitrary
    # decoder, OS, database or subprocess exceptions into the browser or event log.
    text = str(exc)
    if (
        type(exc) is ValueError
        and len(text) <= 175
        and re.search("[一-龥]", text)
        and not re.search(r"[/\\\r\n<>]|[0-9]{8}", text)
    ):
        return text
    if isinstance(exc, ImportError):
        return "缺少本机影像依赖，请安装 media 可选组件后重试。"
    if isinstance(exc, OSError):
        return "本地资源不可用，请检查目录权限、可用空间和离线组件。"
    return "任务已暂停，请检查文件内容、模型和规则组件。未发布未核验的副本。"


def next_state(summary):
    return {
        "REVIEWED": "REVIEWED",
        "REJECTED": "RETURNED",
        "HOLD": "HOLD",
        "REVIEW": "COMPLIANCE" if summary["reviews"]["business"] == "approve" else "BUSINESS",
    }[summary["state"]]


def check_scope(card):
    meta = card.meta
    if not receipt_matches(meta):
        raise Changed("上传凭据与申请时不一致。")
    if meta["handlers"] != meta["plan"].get("handlers"):
        raise Changed("预检后经办人员发生变化。")
    if meta["rules"] and meta["plan"].get("rule_hash") != rule_hash():
        raise Changed("预检后规则文件已变化。")
    if meta["stamp"] != fingerprint(card.job) or meta["seal"] != plan_seal(
        meta["stamp"], meta["plan"]
    ):
        raise Changed("申请内容或预检范围已变化，请重新提交。")


class Worker:
    def __init__(self, models, opa, changes):
        self.models, self.opa = models, opa
        self.changes = changes
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="vdc-local")

    def schedule(self, card, inspector=None):
        card.stop.clear()
        card.future = self.pool.submit(self._perform, card, inspector)

    def _perform(self, card, inspector):
        def progress(stage, done):
            with card.lock:
                if card.stop.is_set():
                    raise Stopped
                if stage == "verify" and card.meta["state"] == "RUNNING":
                    # Final commit is deliberately non-interruptible.
                    card.meta = {**card.meta, "committing": True}
                count = card.meta.get("plan", {}).get("counts", {}).get("frames")
                card.meta = {
                    **card.meta,
                    "progress": {"phase": stage, "done": done, "total": count},
                }

        try:
            with card.lock:
                if card.stop.is_set():
                    raise Stopped
                if inspector:
                    progress("inspect", 0)
                else:
                    card.change("started", state="RUNNING")
                    progress("prepare", 0)
                m = card.meta
                path, task = card.job, card.engine
            if inspector:
                if not receipt_matches(m):
                    raise Changed
                if m["kind"] != "service":
                    prepare(self.models, fetch=False)
                plan = inspector(path, progress)
                plan["receipt"] = m.get("receipt", [])
                plan["preview_policy"] = POLICY
                plan["handlers"] = m["handlers"].copy()
                plan["rule_hash"] = rule_hash() if m["rules"] else None
                if fingerprint(path) != m["stamp"]:
                    raise Changed
                with card.lock:
                    if card.stop.is_set():
                        raise Stopped
                    state = "BLOCKED" if plan["issues"] else "SCOPE"
                    card.change(
                        "blocked" if plan["issues"] else "inspected",
                        state=state,
                        progress=None,
                        plan=plan,
                        seal=plan_seal(m["stamp"], plan),
                    )
                return
            check_scope(card)
            state = workflow.run(
                path,
                task.parent,
                opa=self.opa,
                models=self.models,
                detail=True,
                bridge=4 if m["kind"] == "video" else 0,
                progress=progress,
            )
            revision = state["digest"]
            result = verified(task, {**m, "revision": revision})
            with card.lock, self.changes(card):
                card.change(
                    "processed",
                    state=next_state(result["summary"]),
                    progress=None,
                    revision=revision,
                    committing=False,
                    opened=[],
                    info={
                        "counts": result["summary"]["counts"],
                        "holds": result["summary"]["holds"],
                    },
                )
        except Stopped:
            with card.lock:
                card.change("cancelled", state="CANCELLED", progress=None, committing=False)
        except Changed:
            with card.lock:
                card.change("invalidated", state="INVALID", progress=None, committing=False)
        except Exception as error:  # noqa: BLE001 - worker boundary, no traceback in UI
            with card.lock:
                card.change(
                    "failed",
                    state="FAILED",
                    error=safe_issue(error),
                    progress=None,
                    committing=False,
                )
