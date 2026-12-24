"""Local publication receipts. No receiving-party identity or transfer assertions."""

import secrets
from datetime import UTC, datetime

from .files import FILENAMES, as_json, file_digest, hashes, read_file, sha


def prepare(digest, output):
    """The public manifest carries an opaque receipt, never internal approval details."""
    receipt = secrets.token_hex(16)
    meta = {
        "format": 3,
        "purpose": "restart_reproduction",
        "revision": digest,
        "receipt": receipt,
        "files": hashes(output),
        "sizes": {name: len(raw) for name, raw in output.items()},
    }
    return receipt, {**output, "manifest.json": as_json(meta)}


def issue(db, digest, receipt, files, staging):
    if {p.name for p in staging.iterdir()} != set(files) or any(
        file_digest(staging / name) != sha(raw) for name, raw in files.items()
    ):
        raise ValueError("暂存文件与已复核副本不一致。")
    db.execute(
        "INSERT INTO deliveries(receipt,digest,manifest_sha256,recorded_at) VALUES(?,?,?,?)",
        (receipt, digest, sha(files["manifest.json"]), datetime.now(UTC).isoformat()),
    )


def active(db, digest):
    return [
        {"receipt": receipt, "recorded_at": when}
        for receipt, when in db.execute(
            "SELECT receipt,recorded_at FROM deliveries WHERE digest=? AND retired_on_attempt IS NULL ORDER BY recorded_at",
            (digest,),
        )
    ]


def check(db, release, digest, manifest, job, recipient, state, issues):
    if state != "REVIEWED":
        issues.append("当前候选尚未通过双人复核")
    if recipient != job["recipient"]:
        issues.append("接收方代号缺失或与任务声明不一致")
    try:
        fingerprint = sha(read_file(release / "manifest.json"))
        match = db.execute(
            "SELECT receipt FROM deliveries WHERE digest=? AND manifest_sha256=? AND retired_on_attempt IS NULL",
            (digest, fingerprint),
        ).fetchone()
        if not match:
            issues.append("未找到当前有效的本地导出记录")
        if any(file_digest(release / name) != manifest["outputs"][name] for name in FILENAMES):
            issues.append("导出文件与复核版本不一致")
    except (ValueError, OSError):
        issues.append("本地导出清单或文件缺失、不可读或不是普通文件")
