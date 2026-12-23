"""Versioned local workspace, independent review and allowlisted export."""

import contextlib
import shutil
import sqlite3
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from . import __version__
from .files import FILENAMES, SAFE_ID, as_json, hashes, parse_json, read_file, read_job, sha
from .policy import evaluate
from .preflight import load_tables
from .transform import transform

SCHEMA = """
CREATE TABLE IF NOT EXISTS aliases(
    kind TEXT NOT NULL, raw TEXT NOT NULL, token TEXT NOT NULL,
    PRIMARY KEY(kind,raw), UNIQUE(kind,token));
CREATE TABLE IF NOT EXISTS current(
    singleton INTEGER PRIMARY KEY CHECK(singleton=1),
    manifest BLOB NOT NULL, job_path TEXT NOT NULL, scope TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS reviews(
    digest TEXT NOT NULL, role TEXT NOT NULL, reviewer TEXT NOT NULL,
    decision TEXT NOT NULL, recorded_at TEXT NOT NULL,
    PRIMARY KEY(digest,role), UNIQUE(digest,reviewer));
"""
ROLES = ("business", "compliance")


@contextlib.contextmanager
def _transaction(task: Path, *, new=False):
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


def _report(stats: dict, digest: str, policy: dict | None) -> bytes:
    counts = stats["counts"]
    lines = [
        "# 工单复现 · 内部复核记录",
        "",
        f"候选版本 `{digest}`",
        "",
        f"共 {counts['vehicles']} 辆车、{counts['orders']} 张工单、{counts['faults']} 条故障。",
        f"未关联工单的 {stats['excluded_vehicles']} 辆车已排除。",
        "已核对每单故障数量、车辆归属、输出列与已知原值。代号仍可经受限映射回查。",
        "请人工核对剩余描述、事件间隔、稀有组合、授权、接收方和适用规则。",
        "",
        "## 字段识别",
        "",
        "| 表 | 原列序号 | 类别 | 非空值 | 动作 | 依据 |",
        "| --- | ---: | --- | ---: | --- | --- |",
    ]
    for table, fields in sorted(stats["columns"].items()):
        for c in fields:
            lines.append(
                f"| {table} | {c['column']} | {c['label']} | {c['nonempty']} | {c['action']} | {c['reason']} |"
            )
    lines += ["", "## 备注替换", ""]
    for key, count in sorted(stats["replacements"].items()):
        lines.append(f"- {key} 共 {count} 处")
    if not stats["replacements"]:
        lines.append("未发现可自动替换的内容。请检查未命中的备注。")
    lines += ["", "## 规则与人工复核", ""]
    if policy:
        lines += [
            f"- 规则结果 `{policy['state']}`",
            "- 命中项 " + (", ".join(policy["hits"]) or "无"),
            "- 需补证 " + (", ".join(policy["missing"]) or "无"),
        ]
    else:
        lines.append("未附规则事实，数据属性和适用范围需由合规复核人另行确认。")
    lines += ["", "本报告只说明候选文件的检查结果。请用 verify 查阅当前复核状态。"]
    return ("\n".join(lines) + "\n").encode()


def _publish(directory: Path, files: dict[str, bytes]) -> None:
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
        staging.rename(directory)
    finally:
        if staging.exists():
            shutil.rmtree(staging)


def _status(db, digest: str, manifest: dict) -> dict:
    reviews = dict(db.execute("SELECT role, decision FROM reviews WHERE digest=?", (digest,)))
    policy = manifest["rule_check"]
    if policy and policy["state"] != "clear_for_tested_rules":
        state = "HOLD"
    elif "reject" in reviews.values():
        state = "REJECTED"
    elif all(reviews.get(role) == "approve" for role in ROLES):
        state = "REVIEWED"
    else:
        state = "REVIEW"
    return {
        "state": state,
        "digest": digest,
        "counts": manifest["stats"]["counts"],
        "rule_check": policy,
        "reviews": reviews,
    }


def run(job_path: Path, work: Path, *, opa: str = "opa") -> dict:
    job, sources = read_job(job_path)
    data = load_tables(sources, job.get("comments", {}))
    policy = None
    rule_hash = None
    if "rule_facts" in job:
        rule_hash = sha(read_file(Path(__file__).with_name("policy.rego")))
        policy = evaluate(job["rule_facts"], opa=opa)
    scope = sha(
        as_json({k: job[k] for k in ("job_id", "purpose", "recipient", "authorization_ref")})
    )
    task = work / job["job_id"]
    with _transaction(task, new=True) as db:
        previous = db.execute("SELECT scope FROM current").fetchone()
        if previous and previous[0] != scope:
            raise ValueError("接收方、任务或授权范围已变化，请使用新任务编号。")
        outputs, stats = transform(db, data)
        manifest = {
            "version": __version__,
            "sources": hashes(sources),
            "outputs": hashes(outputs),
            "stats": stats,
            "rule_check": policy,
            "rule_hash": rule_hash,
        }
        raw = as_json(manifest)
        digest = sha(raw)
        folder = task / digest
        bundle = {"candidate/" + name: payload for name, payload in outputs.items()}
        bundle["report.md"] = _report(stats, digest, policy)
        bundle["manifest.json"] = raw
        if folder.exists():
            _check_bundle(folder, bundle)
        else:
            _publish(folder, bundle)
        db.execute(
            "INSERT OR REPLACE INTO current VALUES(1,?,?,?)", (raw, str(job_path.absolute()), scope)
        )
        return {"job_id": job["job_id"], **_status(db, digest, manifest)}


def _check_bundle(folder: Path, files: dict[str, bytes]):
    candidate = folder / "candidate"
    if folder.is_symlink() or candidate.is_symlink() or not candidate.is_dir():
        raise ValueError("候选目录无效。")
    if {p.name for p in candidate.iterdir()} != set(FILENAMES):
        raise ValueError("候选文件清单已变化，暂停导出。")
    for name, expected in files.items():
        if read_file(folder / name) != expected:
            raise ValueError("候选文件、报告或清单已变化，暂停导出。")


def _verify(task: Path, db: sqlite3.Connection) -> tuple[dict, dict[str, bytes]]:
    row = db.execute("SELECT manifest,job_path FROM current WHERE singleton=1").fetchone()
    if not row:
        raise ValueError("尚无完整候选版本。")
    raw, job_path = row
    digest = sha(raw)
    manifest = parse_json(raw)
    if manifest["version"] != __version__:
        raise ValueError("程序版本已变化，请重新处理。")
    if manifest["rule_check"] and manifest["rule_hash"] != sha(
        read_file(Path(__file__).with_name("policy.rego"))
    ):
        raise ValueError("规则文件已变化，请重新处理。")
    job, sources = read_job(Path(job_path))
    if hashes(sources) != manifest["sources"] or job["job_id"] != task.name:
        raise ValueError("任务清单或原始文件已变化，须重新处理和复核。")
    folder = task / digest
    report = _report(manifest["stats"], digest, manifest["rule_check"])
    _check_bundle(folder, {"manifest.json": raw, "report.md": report})
    output = {name: read_file(folder / "candidate" / name) for name in FILENAMES}
    if hashes(output) != manifest["outputs"]:
        raise ValueError("候选数据已变化，原复核意见失效。")
    return _status(db, digest, manifest), output


def verify(task: Path) -> dict:
    with _transaction(task) as db:
        state, _ = _verify(task, db)
        state["review_log"] = [
            {"role": role, "by": reviewer, "decision": decision, "recorded_at": when}
            for role, reviewer, decision, when in db.execute(
                "SELECT role,reviewer,decision,recorded_at FROM reviews "
                "WHERE digest=? ORDER BY recorded_at",
                (state["digest"],),
            )
        ]
        return state


def review(task: Path, digest: str, role: str, reviewer: str, decision: str) -> dict:
    if (
        role not in ROLES
        or decision not in {"approve", "reject"}
        or not SAFE_ID.fullmatch(reviewer)
    ):
        raise ValueError("请核对复核角色、人员编号及结论。")
    with _transaction(task) as db:
        state, _ = _verify(task, db)
        if digest != state["digest"] or state["state"] != "REVIEW":
            raise ValueError("版本不匹配或当前状态不允许继续复核。")
        try:
            db.execute(
                "INSERT INTO reviews VALUES (?,?,?,?,?)",
                (digest, role, reviewer.casefold(), decision, datetime.now(UTC).isoformat()),
            )
        except sqlite3.IntegrityError:
            raise ValueError("该角色已复核，或同一人员不能兼任两个复核角色。") from None
        return _verify(task, db)[0]


def export(task: Path, digest: str, destination: Path) -> dict:
    if destination.resolve().is_relative_to(task.resolve()):
        raise ValueError("导出目录须与内部任务目录分离。")
    with _transaction(task) as db:
        state, output = _verify(task, db)
        if digest != state["digest"] or state["state"] != "REVIEWED":
            raise ValueError("需指定当前版本并通过业务、合规两方复核。")
        # Never copy the workspace or the internal manifest into the release.
        release = {"format": 1, "purpose": "restart_reproduction", "files": hashes(output)}
        _publish(destination, {**output, "manifest.json": as_json(release)})
        return {"state": "EXPORTED", "counts": state["counts"]}
