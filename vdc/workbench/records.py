"""Single local owner. Atomic task cards separate from VDC's signed-off bundles."""

import os
import re
import sqlite3
import tempfile
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path
from threading import Event, RLock

from ..files import as_json, parse_json, read_file

KEY = re.compile(r"vdc-[0-9a-f]{12}")
SCALE_KEY = re.compile(r"wrn-[0-9a-f]{16}")


def inbox_key(key):
    return isinstance(key, str) and bool(KEY.fullmatch(key) or SCALE_KEY.fullmatch(key))


ACTIVE = {"PREFLIGHT", "QUEUED", "RUNNING", "CANCELLING"}
VISIBLE = {"BUSINESS", "COMPLIANCE", "HOLD", "REVIEWED", "RETURNED", "ARCHIVED"}
BRIEF = (
    "id",
    "kind",
    "actor",
    "state",
    "generation",
    "created",
    "updated",
    "seq",
    "revision",
    "parent",
    "rules",
    "progress",
)
REASONS = {"scope", "data", "residual", "overmask", "utility", "evidence", "authority"}
CHECKS = {
    ("service", "BUSINESS"): ["linkage", "utility"],
    ("service", "COMPLIANCE"): ["fields", "residual", "internal"],
    ("media", "BUSINESS"): ["continuity", "utility"],
    ("media", "COMPLIANCE"): ["targets", "other", "channels", "internal"],
}


class Conflict(ValueError):
    """A stale or disallowed transition must not alter workflow state."""


def now():
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def lease(root: Path):
    """Hold an empty SQLite write transaction as a portable process-level lock."""
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    if root.is_symlink() or (root / ".owner.sqlite3").is_symlink():
        raise ValueError("本地工作目录不能使用符号链接。")
    db = sqlite3.connect(root / ".owner.sqlite3", timeout=0, check_same_thread=False)
    try:
        db.execute("BEGIN IMMEDIATE")
    except sqlite3.OperationalError:
        db.close()
        raise ValueError("已有工作台使用这个目录，请先关闭原服务。") from None
    return db


def check_for(meta):
    family = "service" if meta["kind"] == "service" else "media"
    return CHECKS.get((family, meta["state"]), [])


class Card:
    """Persist transitions before acknowledging them. Transient progress is in-memory."""

    def __init__(self, folder: Path, initial: dict | None = None):
        self.lock, self.stop = RLock(), Event()
        self.folder, self.future = folder, None
        self.path = folder / "card.json"
        self.meta = initial if initial is not None else parse_json(read_file(self.path))
        self.removed = False
        if folder.is_symlink() or self.meta["id"] != folder.name or not KEY.fullmatch(folder.name):
            raise ValueError("工作台任务记录无效。")
        if self.meta.get("state") in ACTIVE:
            self.change("interrupted", state="INTERRUPTED", revision=None, progress=None)

    @property
    def job(self):
        version = self.meta["generation"]
        return self.folder / "source" / ("job.json" if version == 1 else f"job-{version}.json")

    @property
    def engine(self):
        return self.folder / "engine" / self.folder.name

    @staticmethod
    def brief(meta):
        # Assignment replaces the whole dict. Listing won't queue behind a long decode.
        return {k: meta.get(k) for k in BRIEF}

    def detail(self):
        m = self.meta
        if self.removed:
            raise Conflict("任务已清理。")
        return deepcopy(
            {
                k: v
                for k, v in m.items()
                if k not in ("stamp", "receipt", "read_windows", "scale_proofs")
            }
            | {"checks": check_for(m)}
        )

    def change(self, event, actor=None, *, info=None, advance=True, **fields):
        previous = self.meta
        updated = now()
        data = {**previous, **fields}
        if advance:
            data.update(updated=updated, seq=previous.get("seq", 0) + 1)
        if data.get("state") != previous.get("state"):
            data.pop("read_windows", None)
        row = {
            "event": event,
            "at": updated,
            "actor": actor,
            "generation": data["generation"],
            "revision": data.get("revision"),
            **(info or {}),
        }
        data["events"] = [*previous.get("events", []), row]
        self._save(data)

    def remember_windows(self, windows):
        # Persist pagination without appending thousands of timeline entries.
        # Each access to originals still goes through change() and is logged.
        if windows != self.meta.get("read_windows"):
            self._save({**self.meta, "read_windows": windows})

    def _save(self, data):
        with tempfile.NamedTemporaryFile(dir=self.folder, delete=False) as f:
            f.write(as_json(data))
            f.flush()
            os.fsync(f.fileno())
        try:
            os.replace(f.name, self.path)
        finally:
            Path(f.name).unlink(missing_ok=True)
        self.meta = data

    def expect(self, args):
        if self.removed or type(args.get("seq")) is not int or "revision" not in args:
            raise Conflict("请重新打开任务再操作。")
        if args.pop("seq") != self.meta["seq"] or args.pop("revision") != self.meta["revision"]:
            raise Conflict("任务步骤或版本已更新，请刷新后再操作。")
