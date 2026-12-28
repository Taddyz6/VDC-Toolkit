"""Role-specific remediation on a verified task version, distinct from its review.

A follow-up decision starts a remediation. The journal is append-only:
subsequent assessment events never overwrite its submissions or dispositions.
"""

import re
from collections import Counter

from ..files import sha
from . import scale_report
from . import scale_review as review
from .access import Denied
from .records import Conflict

STEPS = {
    "draft": "明确整改要求",
    "requested": "提交整改材料",
    "submitted": "整改验收",
    "returned": "重新提交整改材料",
}
LABELS = {
    "draft": "待明确整改要求",
    "requested": "待整改",
    "submitted": "待验收",
    "returned": "已退回待整改",
    "accepted": "已验收",
}
# Only these fixed labels may accompany task-level exports. A historic note
# without a category must never be guessed from its wording.
CATEGORIES = {
    "issue": {
        "authority": "授权与有效期",
        "scope": "用途与使用范围",
        "retention": "副本留存与清理",
        "masking": "脱敏与回查",
        "basis": "统计与关联依据",
        "other": "其他整改",
    },
    "return": {
        "incomplete": "材料不完整",
        "scope": "范围说明不清",
        "verification": "缺少复查依据",
        "unfinished": "整改措施未完成",
        "other": "其他补正",
    },
}
ACTIONS = {
    "draft": ("issue",),
    "requested": ("submit",),
    "submitted": ("accept", "return"),
    "returned": ("submit",),
    "accepted": (),
}
APPLICANT = {"requested", "returned"}
OPS = {"issue", "submit", "accept", "return"}
MARK = "remedy_"
INVALID = "历史整改记录无法核验，请核对本机台账。"
IDENTIFIERS = re.compile(r"(?:vdc-[a-f0-9]{12}|(?:wrn|sra)-[a-f0-9]{16}|#entry=)", re.IGNORECASE)


def _safe(value):
    if IDENTIFIERS.search(value):
        raise ValueError("请移除任务、预警、报告编号和登录信息。")
    return value


def instruction(value):
    return _safe(review.checked_text(value))


def category(fields, op):
    if "category" not in fields:
        return {}
    value = fields.pop("category")
    if not isinstance(value, str) or value not in CATEGORIES[op]:
        raise ValueError("请从本次操作可用的整改类别中选择。")
    return {"category": value}


def action(op, fields, work, who):
    if not work or op not in work["allowed"]:
        raise Denied
    event = {"kind": MARK + op, "actor": who["id"]}
    if op in CATEGORIES:
        event.update(category(fields, op))
    if op == "issue":
        if fields.keys() != {"requirement"}:
            raise ValueError("请单独填写发给申请人的整改要求。")
        event["requirement"] = instruction(fields["requirement"])
    elif op == "submit":
        if not fields or fields.keys() - {"comment", "file"}:
            raise ValueError("请提交整改说明或一份脱敏文本材料。")
        if "comment" in fields:
            event["comment"] = instruction(fields["comment"])
        if "file" in fields:
            attachment = review.checked_material(fields["file"])
            _safe(attachment["text"])
            if sum("file" in e for c in work["cycles"] for e in c["events"]) >= 16:
                raise ValueError("本任务已留存 16 份整改附件，可继续提交文字说明。")
            event["file"] = attachment
    elif op == "return":
        if fields.keys() != {"reason"}:
            raise ValueError("请填写申请人可见的退回原因和补正要求。")
        event["reason"] = instruction(fields["reason"])
    elif op == "accept":
        if fields.keys() != {"checked", "comment"} or fields["checked"] is not True:
            raise ValueError("请确认已核对本次整改材料并填写验收意见。")
        event.update(checked=True, comment=review.checked_text(fields["comment"]))
    return event


class Timeline:
    """One open remediation per task version, linked to each originating resolution."""

    def __init__(self, events, handlers=None, *, scan_attachments=True):
        self._scan_attachments = scan_attachments
        self.cycles = []
        self.origins = {}
        self._requirements = set()
        for index, event in enumerate(events):
            kind = event["kind"]
            if kind.startswith(MARK) or kind == "resolve" and "requirement" in event:
                role = "applicant" if kind == MARK + "submit" else "compliance"
                if handlers is not None and event["actor"] != handlers[role]:
                    raise Conflict(INVALID)
            if kind == "resolve" and event["decision"] == "followup":
                if not self.cycles or self.state == "accepted":
                    self.cycles.append({"state": "draft", "events": []})
                    self._requirements.clear()
                self.origins[index] = len(self.cycles) - 1
                # Pre-upgrade internal review comments cannot be repurposed
                # as instructions to an applicant.
                if "requirement" in event:
                    if event["requirement"] not in self._requirements:
                        self._append("issue", event)
                elif "category" in event:
                    raise Conflict(INVALID)
            elif kind.startswith(MARK):
                op = kind[len(MARK) :]
                if (
                    not self.cycles
                    or op not in ACTIONS[self.state]
                    or event["state"] != events[index - 1]["state"]
                ):
                    raise Conflict(INVALID)
                self._append(op, event)
            elif kind not in ("request", "assess", "material", "resolve"):
                raise Conflict(INVALID)

    @property
    def state(self):
        return self.cycles[-1]["state"] if self.cycles else ""

    def _append(self, op, event):
        cycle = self.cycles[-1]
        entry = {"kind": op, "at": event["at"]}
        # Keep UTC in the journal, but reject dates that cannot be displayed
        # in the same time zone as the exported report.
        try:
            scale_report.local(entry["at"])
        except OverflowError as error:
            raise Conflict(INVALID) from error
        if "category" in event:
            if event["category"] not in CATEGORIES.get(op, {}):
                raise Conflict(INVALID)
            entry["category"] = event["category"]
        if op == "issue":
            entry["requirement"] = instruction(event["requirement"])
            self._requirements.add(entry["requirement"])
            cycle["state"] = "requested"
        elif op == "submit":
            if "comment" in event:
                entry["comment"] = instruction(event["comment"])
            if not event.get("comment") and not event.get("file"):
                raise Conflict(INVALID)
            if "file" in event:
                file = event["file"]
                raw = file["text"].encode("utf-8")
                if (
                    file.keys() != {"type", "text", "bytes", "sha256"}
                    or file["type"] not in ("txt", "md", "csv")
                    or not 0 < len(raw) <= review.FILE_BYTES
                    or len(raw) != file["bytes"]
                    or sha(raw) != file["sha256"]
                ):
                    raise Conflict(INVALID)
                if self._scan_attachments:
                    _safe(review.checked_text(file["text"], multiline=True))
                entry["file"] = file
            cycle["state"] = "submitted"
        elif op == "return":
            entry["reason"] = instruction(event["reason"])
            cycle["state"] = "returned"
        else:
            if event["checked"] is not True:
                raise Conflict(INVALID)
            entry["comment"] = review.checked_text(event["comment"])
            cycle["state"] = "accepted"
        cycle["events"].append(entry)

    def view(self, applicant):
        if not self.cycles or (applicant and self.state == "draft"):
            return None
        allowed = list(ACTIONS[self.state]) if (self.state in APPLICANT) == applicant else []
        cycles = self.cycles
        if applicant:
            cycles = [
                {
                    "state": c["state"],
                    "events": [
                        {"kind": "accept", "at": e["at"]} if e["kind"] == "accept" else e
                        for e in c["events"]
                    ],
                }
                for c in self.cycles
            ]
        return {"state": self.state, "allowed": allowed, "cycles": cycles}

    def summary(self, position):
        """A typed, text-free projection for authorized comparisons and reports."""
        if position not in self.origins:
            return {}
        index = self.origins[position]
        cycle = self.cycles[index]
        entries = cycle["events"]
        counts = Counter(e["kind"] for e in entries)
        return {
            "remediation": {
                "cycle": index + 1,
                "state": cycle["state"],
                "status": LABELS[cycle["state"]],
                "submissions": counts["submit"],
                "returns": counts["return"],
                "timeline": [{"kind": e["kind"], "at": e["at"]} for e in entries],
            }
        }


def counts(rows):
    # A later 'maintain' decision cannot discharge an earlier unaccepted remedy.
    latest = {r["ref"]: r for r in rows}
    remedies = {r["ref"]: r["remediation"] for r in rows if "remediation" in r}
    stages = Counter(r["state"] for r in remedies.values())
    pending = {ref for ref, row in latest.items() if row["state"] != "done"}
    pending.update(ref for ref, record in remedies.items() if record["state"] != "accepted")
    return {
        "total": len(remedies),
        "pending_versions": len(pending),
        **{key: stages[key] for key in LABELS},
    }
