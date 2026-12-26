"""Loopback identities for local acceptance. No shared default passwords or remote identity provider."""

import os
import secrets
import tempfile
from contextlib import contextmanager
from html import escape
from pathlib import Path
from threading import RLock
from time import monotonic

from .access import ROLE_NAMES

LIFETIME = 8 * 3600
PORTAL = "本机角色入口.html"

DUTIES = {
    "applicant": "提交文件、指定复核人，处理退回与补证，完成内部归档。",
    "business": "确认申报范围，核对处理后的业务关联和画面可用性。",
    "compliance": "在业务通过后核对敏感残留与保留边界，签署意见或退回。",
}


class Unauthorized(ValueError):
    pass


class Logins:
    """Issue an independent session for each tab. Invitations expire on server restart."""

    def __init__(self, roster):
        self.roster = roster
        self.codes = {name: secrets.token_urlsafe(24) for name in roster.members}
        self._by_code = {v: k for k, v in self.codes.items()}
        self._active = {}
        self._lock = RLock()

    def enter(self, payload):
        code = payload.get("code")
        if payload.keys() != {"code"} or not isinstance(code, str) or code not in self._by_code:
            raise Unauthorized
        with self._lock:
            current = monotonic()
            for token, (_, end) in list(self._active.items()):
                if end <= current:
                    self._active.pop(token)
            key = secrets.token_urlsafe(32)
            self._active[key] = (self._by_code[code], current + LIFETIME)
            return key

    def resolve(self, token):
        with self._lock:
            entry = self._active.get(token)
            if not entry or entry[1] <= monotonic():
                self._active.pop(token, None)
                raise Unauthorized
            return entry[0]

    def leave(self, token):
        with self._lock:
            self._active.pop(token, None)

    def _card(self, role, name, port):
        code = self.codes[name]
        url = f"http://127.0.0.1:{port}/#entry={code}"
        duty = DUTIES[role]
        org = self.roster.enterprise
        if org and role == "applicant":
            duty = f"所属部门 · {org.departments[org.employees[name]].name}。{duty}"
            if any(g.evidence_contact == name for g in org.grants.values()):
                duty += "按要求补充预警材料。"
        elif org and role == "business":
            names = [d.name for d in org.departments.values() if name in d.business]
            if names:
                duty = f"负责部门 · {'、'.join(names)}。{duty}"
        elif org and role == "compliance" and org.monitored(name):
            duty = "可查看授权范围的规模预警。" + duty
            if any(g.alert_reviewer == name for g in org.grants.values()):
                duty += "办理规模预警复核，按经办范围查阅历史并导出报告。"
        return (
            f'<article class="{role}"><span class="tag">{ROLE_NAMES[role]}</span>'
            f"<h2>{escape(name)}</h2><p>{escape(duty)}</p>"
            f'<a href="{url}" rel="noopener noreferrer" target="_blank">进入工作台 <span>→</span></a>'
            f"<details><summary>查看本机登录码</summary><code>{code}</code></details></article>"
        )

    @contextmanager
    def launcher(self, root: Path, port: int):
        """Write only to the private work directory, never the HTTP static root."""
        template = Path(__file__).with_name("static").joinpath("portal.html").read_text("utf-8")
        cards = "".join(
            self._card(role, name, port)
            for role, names in self.roster.groups.items()
            for name in names
        )
        page = root / PORTAL
        with tempfile.NamedTemporaryFile(dir=root, mode="w", encoding="utf-8", delete=False) as f:
            f.write(template.replace("__ACCOUNTS__", cards))
        staging = Path(f.name)
        try:
            os.replace(staging, page)
            yield page
        finally:
            staging.unlink(missing_ok=True)
            with self._lock:
                self._active.clear()
                self._by_code.clear()
            page.unlink(missing_ok=True)
