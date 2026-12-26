"""Local task transactions and atomic publication of small, allowlisted releases."""

import contextlib
import shutil
import sqlite3
import tempfile
from pathlib import Path

from .files import read_file

SCHEMA = """
CREATE TABLE IF NOT EXISTS aliases(
    kind TEXT NOT NULL, raw TEXT NOT NULL, token TEXT NOT NULL,
    PRIMARY KEY(kind,raw), UNIQUE(kind,token));
CREATE TABLE IF NOT EXISTS current(
    singleton INTEGER PRIMARY KEY CHECK(singleton=1),
    manifest BLOB NOT NULL, job_path TEXT NOT NULL, scope TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS attempts(
    attempt INTEGER PRIMARY KEY, started TEXT NOT NULL,
    state TEXT NOT NULL, digest TEXT, scan_reused INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS review_history(
    digest TEXT NOT NULL, role TEXT NOT NULL, reviewer TEXT NOT NULL,
    decision TEXT NOT NULL, recorded_at TEXT NOT NULL, retired_on_attempt INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS reviews(
    digest TEXT NOT NULL, role TEXT NOT NULL, reviewer TEXT NOT NULL,
    decision TEXT NOT NULL, recorded_at TEXT NOT NULL,
    PRIMARY KEY(digest,role), UNIQUE(digest,reviewer));
CREATE TABLE IF NOT EXISTS invalidations(
    digest TEXT PRIMARY KEY, reason TEXT NOT NULL, blocked_through INTEGER NOT NULL,
    recorded_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS deliveries(
    receipt TEXT PRIMARY KEY, digest TEXT NOT NULL, manifest_sha256 TEXT NOT NULL,
    recorded_at TEXT NOT NULL, retired_on_attempt INTEGER);
"""


@contextlib.contextmanager
def read_snapshot(task: Path):
    """Check another task without retiring reviews or touching its workflow state."""
    store = task / "state.sqlite3"
    if task.is_symlink() or store.is_symlink() or not store.is_file():
        raise ValueError("无法读取历史任务状态库。")
    try:
        with contextlib.closing(
            sqlite3.connect(store.absolute().as_uri() + "?mode=ro", uri=True)
        ) as db:
            db.execute("BEGIN")
            yield db
    except sqlite3.Error:
        raise ValueError("历史任务状态库无法核验。") from None


@contextlib.contextmanager
def transaction(task: Path, *, new=False):
    store = task / "state.sqlite3"
    if task.is_symlink() or store.is_symlink():
        raise ValueError("任务目录和状态库不能使用符号链接。")
    if new:
        task.mkdir(mode=0o700, parents=True, exist_ok=True)
        if not store.exists():
            store.touch(mode=0o600, exist_ok=False)
    elif not store.is_file():
        raise ValueError("此目录不含任务状态库。")
    with contextlib.closing(sqlite3.connect(store)) as db:
        if new:
            db.executescript(SCHEMA)
        with db:
            db.execute("BEGIN IMMEDIATE")
            yield db


def publish(directory: Path, files: dict[str, bytes], *, before_publish=None) -> None:
    """Stage a complete directory next to the destination; never merge files into it."""
    if directory.exists() or directory.is_symlink():
        raise ValueError("目标目录已存在，请另选新目录。")
    directory.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(dir=directory.parent, prefix=".vdc-"))
    try:
        for name, raw in files.items():
            target = staging / name
            target.parent.mkdir(mode=0o700, exist_ok=True)
            target.write_bytes(raw)
            if read_file(target) != raw:
                raise ValueError("文件写入后回读不一致。")
        if before_publish is not None:
            before_publish(staging)
        if directory.exists() or directory.is_symlink():
            raise ValueError("目标目录已存在，请另选新目录。")
        staging.rename(directory)
    finally:
        if staging.exists():
            shutil.rmtree(staging)


def retire_reviews(db, digest, attempt):
    """An old approval cannot become active when returning to a prior revision."""
    db.execute(
        "INSERT INTO review_history SELECT *, ? FROM reviews WHERE digest=?", (attempt, digest)
    )
    db.execute("DELETE FROM reviews WHERE digest=?", (digest,))
    db.execute(
        "UPDATE deliveries SET retired_on_attempt=? WHERE digest=? AND retired_on_attempt IS NULL",
        (attempt, digest),
    )
