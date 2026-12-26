"""Local roles, person-specific routing and the workflow's single permission policy."""

from pathlib import Path

from ..files import parse_json, read_file
from .intake import actor_id
from .organization import Organization, authorized
from .records import ACTIVE

ROLE_NAMES = {"applicant": "申请人", "business": "业务复核人", "compliance": "合规复核人"}
DEFAULT_ROSTER = {"applicant": ["apply01"], "business": ["biz01"], "compliance": ["audit01"]}
NEXT = {
    "SCOPE": ("business", "确认范围"),
    "BUSINESS": ("business", "业务复核"),
    "COMPLIANCE": ("compliance", "合规复核"),
    "HOLD": ("applicant", "核查补证"),
    "RETURNED": ("applicant", "退回整改"),
    "BLOCKED": ("applicant", "修正输入"),
    "FAILED": ("applicant", "处理异常"),
    "INVALID": ("applicant", "重新申请"),
    "INTERRUPTED": ("applicant", "重新预检"),
    "REVIEWED": ("applicant", "内部归档"),
}
REPLACEABLE = {"RETURNED", "BLOCKED", "FAILED", "INVALID", "HOLD", "CANCELLED", "INTERRUPTED"}
HANDLED = {
    "confirmed",
    "scope_return",
    "decision",
    "archived",
    "correct",
    "supplement",
    "narrow",
    "replaced",
}


class Denied(ValueError):
    def __init__(self):
        super().__init__("当前账号没有此项操作权限。")


class Hidden(ValueError):
    def __init__(self):
        super().__init__("找不到该任务，或任务未分配给当前账号。")


class Roster:
    """A local account has one role. Assignments are explicit and immutable per task."""

    def __init__(self, groups=None):
        if groups is None:
            groups = DEFAULT_ROSTER
        if not isinstance(groups, dict) or groups.keys() - {"enterprise"} != ROLE_NAMES.keys():
            raise ValueError("本机名册需要申请、业务复核和合规复核三个角色。")
        self.members = {}
        self.groups = {}
        for role in ROLE_NAMES:
            users = groups[role]
            if not isinstance(users, list) or not users:
                raise ValueError("每个角色至少需要一个账号。")
            self.groups[role] = []
            for raw in users:
                user = actor_id(raw)
                if user in self.members:
                    raise ValueError("本机账号不得重复或兼任其他角色。")
                self.members[user] = role
                self.groups[role].append(user)
        self.enterprise = (
            Organization(groups["enterprise"], self.groups) if "enterprise" in groups else None
        )

    @classmethod
    def load(cls, path: Path | None):
        return cls(parse_json(read_file(path))) if path else cls()

    def identity(self, user):
        if not isinstance(user, str) or user not in self.members:
            raise Denied
        role = self.members[user]
        return {"id": user, "role": role, "label": ROLE_NAMES[role]}

    def principal(self, user):
        return {**self.identity(user), "directory": self.enterprise}

    def profile(self, user):
        who = self.identity(user)
        if self.enterprise:
            if who["role"] == "applicant":
                return {"me": who, **self.enterprise.profile(user)}
            if who["role"] == "compliance" and self.enterprise.monitored(user):
                profile = {"me": who, "assignees": {}, "alerts": True}
                if self.enterprise.reviewable(user):
                    profile["scale_audit"] = True
                return profile
        assignment = {}
        if who["role"] == "applicant":
            assignment = {role: self.groups[role].copy() for role in ("business", "compliance")}
        return {"me": who, "assignees": assignment}

    def route(self, user, config):
        if self.identity(user)["role"] != "applicant" or not isinstance(config, dict):
            raise Denied
        if {"actor", "role", "handlers", "applicant", "user"} & config.keys():
            raise Denied
        route = {"applicant": user}
        for role in ("business", "compliance"):
            code = config.pop(role, None)
            if not isinstance(code, str) or self.members.get(code) != role:
                if self.enterprise:
                    raise Denied
                raise ValueError("需从本机名册分别指定业务和合规复核人。")
            route[role] = code
        if self.enterprise:
            authority = self.enterprise.resolve(config.pop("scope", None), route)
            if not authority:
                raise Denied
            return route, authority
        if "scope" in config:
            raise Denied
        return route, None


def visible(meta, who):
    if not authorized(meta, who.get("directory")):
        return False
    role = who["role"]
    if meta.get("handlers", {}).get(role) != who["id"]:
        return False
    if role == "applicant":
        return meta["actor"] == who["id"]
    if (
        meta["plan"].get("handlers") != meta["handlers"]
        or meta["events"][0].get("assigned") != meta["handlers"]
    ):
        return False
    # Each revision must reach this account on its own merits. A previous
    # decision cannot reveal a new revision before the upstream check.
    current = (e for e in reversed(meta["events"]) if e["generation"] == meta["generation"])
    if role == "business":
        return any(e["event"] == "inspected" for e in current)
    return any(
        e["event"] == "decision" and e["role"] == "business" and e["decision"] == "approve"
        for e in current
    )


def routing(m, who):
    if not visible(m, who):
        raise Hidden
    superseded = bool(m.get("superseded_by"))
    role, step = (None, "已关联重提") if superseded else NEXT.get(m["state"], (None, None))
    handler = m["handlers"].get(role)
    return {
        "handler": handler,
        "handler_role": role,
        "step": step,
        "mine": handler == who["id"],
        "handled": handler != who["id"]
        and any(e["actor"] == who["id"] and e["event"] in HANDLED for e in m["events"]),
    }


def permissions(m, who):
    """No write or preview by default, including for new or unknown states."""
    route = routing(m, who)
    s = m["state"]
    if m.get("superseded_by"):
        return {"purge"} if who["role"] == "applicant" else set()
    if s == "ARCHIVED" and m.get("revision"):
        return {"report", "purge"} if who["role"] == "applicant" else {"report"}
    if who["role"] != "applicant":
        if not route["mine"]:
            return set()
        if s == "SCOPE":
            return {"scope"}
        if s == "BUSINESS":
            return {"review", "preview"}
        if s == "COMPLIANCE":
            return {"review", "preview", "original"}
        return set()
    allowed = set()
    if s in ACTIVE - {"CANCELLING"} and not m.get("committing"):
        allowed.add("cancel")
    if s in REPLACEABLE:
        allowed.add("replace")
    if s in {"INTERRUPTED", "CANCELLED", "FAILED"}:
        allowed.add("retry")
    if s in {"REVIEWED"}:
        allowed.add("archive")
    if s in {
        "ARCHIVED",
        "CANCELLED",
        "FAILED",
        "INTERRUPTED",
        "INVALID",
        "BLOCKED",
        "RETURNED",
        "HOLD",
    }:
        allowed.add("purge")
    if s in {"RETURNED", "HOLD", "BLOCKED"} and m["kind"] == "service":
        allowed.add("narrow")
    if m["revision"] and s in {"BUSINESS", "COMPLIANCE", "REVIEWED", "RETURNED", "HOLD"}:
        allowed.add("preview")
        if s in {"RETURNED", "HOLD"}:
            allowed.update({"original", "correct"})
        if s == "HOLD" and m["rules"]:
            allowed.add("supplement")
    return allowed


def authorize(meta, who, action, args):
    allowed = permissions(meta, who)
    if (
        action not in allowed
        or {"actor", "role", "user", "handlers"} & args.keys()
        or (action == "preview" and args.get("original") and "original" not in allowed)
    ):
        raise Denied
