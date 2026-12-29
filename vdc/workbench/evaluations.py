"""Private evaluation snapshots. Separate storage from tasks, approvals and alerts."""

import json
import os
import secrets
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from dataclasses import asdict
from pathlib import Path
from threading import Event, RLock, Timer

from ..evaluation.compare import compare, failures
from ..evaluation.datasets import BUILTINS, Sample, builtin, compact, label
from ..evaluation.engine import PROFILES
from ..files import sha
from .access import Denied, Hidden
from .records import Conflict, now

_ACTIVE = ("queued", "running")
_MESSAGES = {
    "validation": "未通过评测检查。请核对输入格式、标注范围、目标框与实际帧数。",
    "dependency": "缺少本机处理依赖，请检查离线环境。",
    "media": "本机模型或评测素材缺失、摘要不一致，请核对后重试。",
    "opa": "分级程序未完成，请检查本机 OPA 及规则包。",
    "timeout": "评测超时，请减少样本数量或视频长度。",
    "failed": "本机评测未完成，请检查可用空间、离线依赖和样本格式。",
}


def principal(roster, user):
    if roster.identity(user)["role"] != "compliance":
        raise Denied
    org = roster.enterprise
    scope = None
    if org:
        scope = [
            org.id,
            {
                k: asdict(g)
                for k, g in org.grants.items()
                if user in (*g.compliance, *g.readers) or g.alert_reviewer == user
            },
        ]
    return sha(compact([user, "compliance", scope]))


def _info(sample, name, revision, source):
    return {
        "name": name,
        "revision": revision,
        "source": source,
        "kind": sample.kind,
        "digest": sample.digest,
        "total": sample.total,
        "counts": {k: len(v) for k, v in sample.records.items() if isinstance(v, list)},
    }


def _body(row):
    info = json.loads(row["meta"])
    return {
        **info,
        "id": row["id"],
        "status": row["state"],
        "progress": row["progress"],
        "created": row["created"],
        "ended": row["ended"],
        "message": row["message"],
    }


def _mark(entry):
    return {k: entry[k] for k in ("name", "revision", "source", "kind", "digest", "id", "total")}


class EvaluationCenter:
    def __init__(self, root, worker, fixtures):
        self.root = root / ".evaluations"
        if self.root.is_symlink():
            raise ValueError("评测目录不能为链接。")
        self.root.mkdir(mode=0o700, exist_ok=True)
        self.root.chmod(0o700)
        self.worker, self.fixtures = worker, fixtures
        dbfile = self.root / "records.sqlite3"
        if dbfile.is_symlink():
            raise ValueError("评测记录不能为链接。")
        dbfile.touch(mode=0o600, exist_ok=True)
        dbfile.chmod(0o600)
        self.db = sqlite3.connect(dbfile, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.lock = RLock()
        self.events = {}
        self.children = {}
        self.closed = False
        self.db.executescript("""
        PRAGMA secure_delete=ON;
        CREATE TABLE IF NOT EXISTS datasets(
          id TEXT PRIMARY KEY, owner TEXT NOT NULL, name TEXT, revision TEXT,
          digest TEXT NOT NULL, meta BLOB NOT NULL, archived INTEGER DEFAULT 0,
          records BLOB NOT NULL, media BLOB NOT NULL, created TEXT,
          UNIQUE(owner,name,revision), UNIQUE(owner,digest));
        CREATE TABLE IF NOT EXISTS runs(
          id TEXT PRIMARY KEY,owner TEXT NOT NULL,dataset TEXT NOT NULL,profile TEXT NOT NULL,
          created TEXT, ended TEXT, state TEXT NOT NULL, progress INTEGER DEFAULT 0,
          message TEXT DEFAULT '', meta BLOB NOT NULL,result BLOB);
        CREATE INDEX IF NOT EXISTS history ON runs(owner, dataset);
        """)
        with self.db:
            self.db.execute(
                "UPDATE runs SET state='interrupted', ended=?, message=? WHERE state IN ('running','queued')",
                (now(), "上次服务退出，未生成完整结果。可重新评测。"),
            )
        for stage in self.root.glob(".eval-work-*"):
            if stage.is_dir() and not stage.is_symlink():
                shutil.rmtree(stage)
        self.builtins = {
            k: {
                **_info(builtin(k), name, "v1", "synthetic"),
                "id": k,
                "builtin": True,
                "archived": False,
                "description": description,
            }
            for k, (name, _, description) in BUILTINS.items()
        }

    def stop(self):
        with self.lock:
            self.closed = True
            for flag in self.events.values():
                flag.set()
            for child in self.children.values():
                if child.poll() is None:
                    child.kill()

    def close(self):
        self.db.close()

    def _custom(self, owner):
        for row in self.db.execute(
            "SELECT id,meta,archived,created FROM datasets WHERE owner=? ORDER BY rowid DESC",
            (owner,),
        ):
            yield {
                **json.loads(row["meta"]),
                "id": row["id"],
                "builtin": False,
                "archived": bool(row["archived"]),
                "created": row["created"],
            }

    def _dataset(self, owner, key):
        if not isinstance(key, str):
            raise Hidden
        if key in self.builtins:
            return self.builtins[key]
        for item in self._custom(owner):
            if item["id"] == key:
                return item
        raise Hidden

    def catalog(self, owner):
        with self.lock:
            sets = list(self.builtins.values()) + list(self._custom(owner))
            records = [
                _body(r)
                for r in self.db.execute(
                    "SELECT id,meta,state,progress,created,ended,message FROM runs WHERE owner=? ORDER BY rowid DESC",
                    (owner,),
                )
            ]
            return {"sets": sets, "runs": records, "profiles": PROFILES}

    def register(self, owner, name, revision, source, sample):
        label(name, revision, source)
        info = _info(sample, name, revision, source)
        key = "d" + secrets.token_hex(12)
        records = compact(sample.records)
        with self.lock, self.db:
            for old in self._custom(owner):
                if old["digest"] == info["digest"]:
                    raise Conflict("相同内容已存在，请查看原测试集或恢复已归档版本。")
                if old["name"] == name and old["revision"] == revision:
                    raise Conflict("该名称和版本已存在，请为新内容指定新版本。")
            count, used = self.db.execute(
                "SELECT count(*),sum(length(records)+length(media)) FROM datasets WHERE owner=?",
                (owner,),
            ).fetchone()
            if count >= 48 or (used or 0) + len(records) + len(sample.data) > 256 * 1024**2:
                raise Conflict("本账号最多保留 48 份测试集、共 256 MiB。请先清理不再使用的归档集。")
            self.db.execute(
                "INSERT INTO datasets(id,owner,name,revision,digest,meta,records,media,created) VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    key,
                    owner,
                    name,
                    revision,
                    info["digest"],
                    compact(info),
                    records,
                    sample.data,
                    now(),
                ),
            )
            return {"id": key}

    def manage(self, owner, key, action):
        with self.lock, self.db:
            info = self._dataset(owner, key)
            if info["builtin"] or action not in ("archive", "restore", "delete"):
                raise Conflict("内置测试集不允许修改，导入集仅支持归档、恢复和清理。")
            if self.db.execute(
                "SELECT 1 FROM runs WHERE owner=? AND dataset=? AND state IN ('running','queued')",
                (owner, key),
            ).fetchone():
                raise Conflict("评测进行中，暂不能修改测试集。")
            if action == "delete":
                if not info["archived"]:
                    raise Conflict("仅可清理已归档的测试集。")
                self.db.execute("DELETE FROM runs WHERE owner=? AND dataset=?", (owner, key))
                self.db.execute("DELETE FROM datasets WHERE owner=? AND id=?", (owner, key))
            else:
                self.db.execute(
                    "UPDATE datasets SET archived=? WHERE owner=? AND id=?",
                    (int(action == "archive"), owner, key),
                )
            return {"id": key}

    def _load(self, owner, key):
        if key in self.builtins:
            return builtin(key)
        row = self.db.execute(
            "SELECT records,media,meta FROM datasets WHERE id=? AND owner=?", (key, owner)
        ).fetchone()
        if not row:
            raise Hidden
        return Sample(json.loads(row["meta"])["kind"], json.loads(row["records"]), row["media"])

    def start(self, owner, key, profile, *, status):
        with self.lock:
            info = self._dataset(owner, key)
            kind = info["kind"]
            if self.closed or info["archived"]:
                raise Conflict("请先恢复已归档的测试集。")
            if not isinstance(profile, str) or profile not in PROFILES[kind]:
                raise ValueError("该测试集不支持所选策略。")
            if kind == "grading" and not status["rules"]:
                raise Conflict("未检测到本机 OPA，不能执行分级评测。")
            if (
                kind in ("image", "video")
                and not status["examples" if info["builtin"] else "media"]
            ):
                raise Conflict("本机影像依赖、模型或示例素材不完整。")
            old = self.db.execute(
                "SELECT id,dataset,profile FROM runs WHERE owner=? AND state IN ('queued','running')",
                (owner,),
            ).fetchall()
            for row in old:
                if (row["dataset"], row["profile"]) == (key, profile):
                    return {"id": row["id"], "existing": True}
            if old:
                raise Conflict("当前账号已有进行中的评测，请等待完成或取消。")
            if (
                self.db.execute("SELECT count(*) FROM runs WHERE owner=?", (owner,)).fetchone()[0]
                >= 128
            ):
                raise Conflict("已达本机历史记录上限，请先清理旧评测。")
            run = "e" + secrets.token_hex(12)
            meta = {"set": _mark(info), "profile": profile, "strategy": PROFILES[kind][profile]}
            with self.db:
                self.db.execute(
                    "INSERT INTO runs(id,owner,dataset,profile,created,state,meta) VALUES(?,?,?,?,?,'queued',?)",
                    (run, owner, key, profile, now(), compact(meta)),
                )
            self.events[run] = Event()
            try:
                self.worker.pool.submit(self._work, owner, run, meta, self.events[run])
            except RuntimeError:
                self.events.pop(run, None)
                self._end(run, "interrupted", message="评测未启动，请重新评测。")
                raise Conflict("本机服务正在停止。") from None
            return {"id": run, "existing": False}

    def _find(self, owner, run):
        if not isinstance(run, str):
            raise Hidden
        row = self.db.execute("SELECT * FROM runs WHERE id=? AND owner=?", (run, owner)).fetchone()
        if not row:
            raise Hidden
        return row

    def cancel(self, owner, run):
        with self.lock:
            row = self._find(owner, run)
            if row["state"] not in _ACTIVE:
                raise Conflict("该评测已经结束。")
            self.events[run].set()
            child = self.children.get(run)
            if child and child.poll() is None:
                child.kill()
            self._end(run, "cancelled")
            return {"id": run}

    def discard(self, owner, run):
        with self.lock, self.db:
            row = self._find(owner, run)
            if row["state"] in _ACTIVE:
                raise Conflict("请先停止正在执行的评测。")
            self.db.execute("DELETE FROM runs WHERE id=? AND owner=?", (run, owner))
            return {"id": run}

    def _read(self, owner, run):
        row = self._find(owner, run)
        if row["state"] != "done":
            raise Conflict("尚无完整可供回查的结果。")
        return {**_body(row), **json.loads(row["result"])}

    def view(self, owner, run, *, base=None, filters=None):
        with self.lock:
            result = self._read(owner, run)
            if base == run:
                raise ValueError("请选择两次不同的评测记录。")
            before = self._read(owner, base) if base is not None else None
        if filters is not None:
            if not isinstance(filters, dict) or filters.keys() - {
                "group",
                "query",
                "label",
                "page",
                "reason",
            }:
                raise ValueError("失败样本筛选条件无效。")
            return failures(result, base=before, **filters)
        view = {"result": {k: v for k, v in result.items() if k != "failures"}}
        if before:
            view["comparison"] = compare(before, result)
            view["base"] = {k: v for k, v in before.items() if k != "failures"}
        return view

    def _end(self, run, state, *, result=None, message=""):
        with self.lock, self.db:
            if result is not None:
                row = self.db.execute("SELECT meta FROM runs WHERE id=?", (run,)).fetchone()
                if not row:
                    return
                meta = json.loads(row["meta"])
                meta.update({k: result[k] for k in ("version", "failed", "input_digest")})
                self.db.execute(
                    "UPDATE runs SET meta=?,result=?,progress=100 WHERE id=?",
                    (compact(meta), compact(result), run),
                )
            self.db.execute(
                "UPDATE runs SET state=?,message=?,ended=? WHERE id=?", (state, message, now(), run)
            )

    def _work(self, owner, run, meta, flag):
        try:
            with self.lock, self.db:
                if flag.is_set():
                    return
                self.db.execute("UPDATE runs SET state='running' WHERE id=?", (run,))
                sample = self._load(owner, meta["set"]["id"])
            if sample.digest != meta["set"]["digest"]:
                raise ValueError("评测版本不一致。")
            with tempfile.TemporaryDirectory(dir=self.root, prefix=".eval-work-") as folder:
                data, issue = self._execute(run, meta, sample, Path(folder), flag)
            with self.lock:
                if flag.is_set():
                    return
                if data is None:
                    self._end(run, "failed", message=_MESSAGES[issue])
                else:
                    self._end(run, "done", result=data)
        except Exception:  # noqa: BLE001 - never persist input, raw paths or native errors
            with self.lock:
                if not flag.is_set():
                    self._end(run, "failed", message=_MESSAGES["failed"])
        finally:
            with self.lock:
                self.events.pop(run, None)
                if self.closed:
                    with self.db:
                        self.db.execute(
                            "UPDATE runs SET state='interrupted',ended=?,message=? WHERE id=? AND state IN ('queued','running')",
                            (now(), "服务已停止，请重新评测。", run),
                        )

    def _execute(self, run, meta, sample, root, flag):
        # No uploaded paths or user-selected programs enter the command. Running
        # in a child isolates CPU accounting from HTTP and background polling.
        opa = shutil.which(self.worker.opa)
        settings = {
            "profile": meta["profile"],
            "kind": sample.kind,
            "models": str(Path(self.worker.models).absolute()),
            "opa": str(Path(opa).absolute()) if opa else "opa",
            "fixtures": str(Path(self.fixtures).absolute()),
            "digest": meta["set"]["digest"],
        }
        (root / "set.json").write_bytes(compact(sample.records))
        (root / "media.bin").write_bytes(sample.data)
        (root / "settings.json").write_bytes(compact(settings))
        command = [sys.executable, "-m", "vdc.evaluation.engine", str(root)]
        with subprocess.Popen(
            command,
            cwd=Path(__file__).resolve().parents[2],
            stdout=subprocess.PIPE,
            stdin=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        ) as child:
            with self.lock:
                self.children[run] = child
                if flag.is_set():
                    child.kill()
            timeout = Event()

            def check():
                if child.poll() is None:
                    timeout.set()
                    child.kill()

            timer = Timer(1800, check)
            timer.daemon = True
            timer.start()
            issue = "failed"
            try:
                for line in child.stdout:
                    if flag.is_set():
                        break
                    token = line.decode("ascii").strip()
                    if token in _MESSAGES:
                        issue = token
                    elif token.isdecimal() and 0 <= int(token) <= 100:
                        with self.lock, self.db:
                            self.db.execute(
                                "UPDATE runs SET progress=? WHERE id=? AND state='running'",
                                (min(int(token), 99), run),
                            )
                if flag.is_set():
                    return None, "failed"
                if child.wait() != 0:
                    return None, "timeout" if timeout.is_set() else issue
            finally:
                timer.cancel()
                with self.lock:
                    self.children.pop(run, None)
                if child.poll() is None:
                    child.kill()
                child.wait()
        data = json.loads((root / "result.json").read_bytes())
        if (
            data["digest"] != meta["set"]["digest"]
            or data["version"]["profile"] != meta["profile"]
            or data["failed"] != len(data["failures"])
        ):
            raise ValueError("结果与所选版本不一致。")
        return data, None
