"""Local, explicit department membership and named cross-department grants."""

import re
from dataclasses import dataclass

from ..grading.alerts import validate_limits
from .intake import actor_id

_CODE = re.compile(r"[a-z][a-z0-9_-]{0,31}")


def _schema(raw, required, optional=()):
    if (
        not isinstance(raw, dict)
        or not required <= raw.keys()
        or raw.keys() - required - set(optional)
    ):
        raise ValueError("企业名册字段缺失或不支持，请核对部门和授权范围。")


def _code(value):
    if not isinstance(value, str) or not _CODE.fullmatch(value):
        raise ValueError(
            "企业、部门和授权范围代号须以小写字母开头，限 32 位小写字母、数字、短横线或下划线。"
        )
    return value


def _name(value):
    if (
        not isinstance(value, str)
        or not value.isprintable()
        or not 1 <= len(value.strip()) <= 48
        or any(c in value for c in "<>")
    ):
        raise ValueError("请提供有效的企业授权范围或部门名称。")
    return value.strip()


def _list(values, allowed, *, empty=False, code=actor_id):
    if not isinstance(values, list) or (not empty and not values):
        raise ValueError("企业授权必须列出有效的成员或部门。")
    ids = tuple(code(v) for v in values)
    if len(set(ids)) != len(ids) or set(ids) - set(allowed):
        raise ValueError("授权成员重复、角色不符或不属于指定部门。")
    return ids


@dataclass(frozen=True, slots=True)
class Department:
    name: str
    business: tuple


@dataclass(frozen=True, slots=True)
class Grant:
    name: str
    departments: tuple
    compliance: tuple
    readers: tuple
    near_percent: int
    limits: dict
    alert_reviewer: str
    evidence_contact: str | None
    review_before_approval: bool


class Organization:
    def __init__(self, cfg, groups):
        _schema(cfg, {"id", "departments", "scopes"})
        self.id = _code(cfg["id"])
        self.departments = {}
        self.employees = {}
        self.grants = {}
        for key in ("departments", "scopes"):
            if not isinstance(cfg[key], dict) or not cfg[key]:
                raise ValueError("企业名册需要有效的部门和授权范围。")
        for dept, data in cfg["departments"].items():
            _code(dept)
            _schema(data, {"name", "business", "applicants"})
            self.departments[dept] = Department(
                _name(data["name"]), _list(data["business"], groups["business"])
            )
            for user in _list(data["applicants"], groups["applicant"]):
                if user in self.employees:
                    raise ValueError("每位申请人只允许归属一个部门。")
                self.employees[user] = dept
        if set(self.employees) != set(groups["applicant"]):
            raise ValueError("启用企业名册后，每位申请人均需登记部门。")
        used = set()
        for key, data in cfg["scopes"].items():
            _code(key)
            _schema(
                data,
                {"name", "departments", "compliance"},
                {
                    "readers",
                    "limits",
                    "near_percent",
                    "alert_reviewer",
                    "evidence_contact",
                    "review_before_approval",
                },
            )
            depts = _list(data["departments"], self.departments, code=_code)
            used.update(depts)
            applicants = [u for u, d in self.employees.items() if d in depts]
            readers = _list(data.get("readers", []), applicants, empty=True)
            monitors = _list(data["compliance"], groups["compliance"])
            reviewer = data.get("alert_reviewer", monitors[0])
            contact = data.get("evidence_contact")
            required = data.get("review_before_approval", False)
            if (
                reviewer not in monitors
                or ("evidence_contact" in data and contact not in applicants)
                or type(required) is not bool
            ):
                raise ValueError("请核对预警经办人、补件联系人和审批联动设置。")
            limits = data.get("limits", {})
            percent = data.get("near_percent", 80)
            validate_limits(limits, percent)
            self.grants[key] = Grant(
                _name(data["name"]),
                depts,
                monitors,
                readers,
                percent,
                limits.copy(),
                reviewer,
                contact,
                required,
            )
        if used != set(self.departments):
            raise ValueError("每个部门须至少加入一个授权范围。")

    def profile(self, user):
        dept = self.employees[user]
        business = list(self.departments[dept].business)
        scopes = [
            {
                "id": key,
                "name": grant.name,
                "read_totals": user in grant.readers,
                "compliance": list(grant.compliance),
            }
            for key, grant in self.grants.items()
            if dept in grant.departments
        ]
        compliance = list(
            dict.fromkeys(account for scope in scopes for account in scope["compliance"])
        )
        return {
            "enterprise": {"department": self.departments[dept].name, "scopes": scopes},
            "assignees": {"business": business, "compliance": compliance},
        }

    def monitored(self, user):
        return {key: g for key, g in self.grants.items() if user in g.compliance}

    def reviewable(self, user):
        """Only the assigned reviewer may access the history of a grant."""
        return {k: g for k, g in self.monitored(user).items() if g.alert_reviewer == user}

    def resolve(self, scope, handlers):
        if not isinstance(scope, str) or scope not in self.grants:
            return None
        grant = self.grants[scope]
        dept = self.employees.get(handlers.get("applicant"))
        if (
            dept not in grant.departments
            or handlers.get("business") not in self.departments[dept].business
            or handlers.get("compliance") not in grant.compliance
        ):
            return None
        return {"org": self.id, "scope": scope, "department": dept}


def authorized(meta, org):
    """Recheck current membership and all recorded bindings, including on restart."""
    original = meta["events"][0]
    plan = meta.get("plan", {})
    authority = meta.get("authority")
    if original.get("authority") != authority or (
        plan and plan.get("population", {}).get("authority") != authority
    ):
        return False
    if authority is None:
        return True
    if not org or not isinstance(authority, dict):
        return False
    if plan:
        scene = "service" if meta["kind"] == "service" else plan.get("scene")
        if original.get("scene") != scene or original.get("exercise") != plan["population"].get(
            "exercise", False
        ):
            return False
    handlers = meta["handlers"]
    return (
        meta["actor"] == handlers.get("applicant") == original.get("actor")
        and handlers == original.get("assigned")
        and (not plan or handlers == plan.get("handlers"))
        and org.resolve(authority.get("scope"), handlers) == authority
    )
