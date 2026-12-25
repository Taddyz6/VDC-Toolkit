"""Bind human annotations to verified local inputs and publish a new job file."""

import tempfile
from pathlib import Path

from ..files import as_json, parse_json, read_file, read_job
from ..media.contract import corrections, inputs
from ..revisions import session, verify_current

_FIELDS = {"first_frame", "last_frame", "kind", "box"}
_FORMAT = "vdc-corrections-v1"


def snapshot(task, db):
    state, manifest = verify_current(task, db)
    if manifest["kind"] != "media":
        raise ValueError("此操作仅适用于已处理的影像任务。")
    row = db.execute("SELECT job_path FROM current WHERE singleton=1").fetchone()
    folder = task / state["digest"]
    with (folder / "inventory.jsonl").open("rb") as handle:
        assets = {asset["asset_id"]: asset for asset in map(parse_json, handle)}
    return state, manifest["stats"], Path(row[0]), assets


def identity(task, state, asset):
    return {
        "format": _FORMAT,
        "job_id": task.name,
        "digest": state["digest"],
        "asset_id": asset["asset_id"],
        "source_sha256": asset["source_sha256"],
    }


def publish_file(destination, content):
    """Stage in the same filesystem and never follow or overwrite the destination."""
    if destination.exists() or destination.is_symlink():
        raise ValueError("目标文件已存在或是链接，请使用新文件名。")
    with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
        path = Path(tmp) / "pending"
        path.touch(mode=0o600, exist_ok=False)
        path.write_bytes(content)
        destination.hardlink_to(path)


def _edits(task, state, assets, path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 4 * 1024 * 1024:
        raise ValueError("请指定不超过 4 MiB 的本地补框清单。")
    data = parse_json(read_file(path))
    edits = data.pop("corrections", None)
    key = data.get("asset_id")
    if not isinstance(key, str) or key not in assets or data != identity(task, state, assets[key]):
        raise ValueError("补框清单与当前任务、版本或原件不符。")
    if not isinstance(edits, list) or not edits:
        raise ValueError("补框清单须含至少一个补框。")
    for edit in edits:
        if not isinstance(edit, dict) or edit.keys() != _FIELDS:
            raise ValueError("补框仅接受起止帧号、类别和坐标。")
        yield {**edit, "asset_id": key, "source_sha256": data["source_sha256"]}


def revise(task: Path, changes: list[Path], destination: Path) -> dict:
    """Merge one or more local downloads into a new sibling job, leaving reviews alone."""
    with session(task) as db:
        state, stats, path, assets = snapshot(task, db)
        if (
            destination.parent.resolve() != path.parent.resolve()
            or destination.suffix.lower() != ".json"
            or destination.resolve().is_relative_to(task.resolve())
        ):
            raise ValueError("请将新任务清单另存为原清单同目录下的 JSON 文件。")
        job, _ = read_job(path)
        if "copy_review" in job:
            job["copy_review"] = {}
        edits = job.setdefault("corrections", [])
        seen = {as_json(e) for e in edits}
        before = len(edits)
        for change in changes:
            for edit in _edits(task, state, assets, change):
                token = as_json(edit)
                if token not in seen:
                    edits.append(edit)
                    seen.add(token)
        if len(edits) == before:
            raise ValueError("没有新增补框。")
        inputs(job, destination)
        for asset in assets.values():
            list(corrections(job, asset))
        verify_current(task, db)
        publish_file(destination, as_json(job))
        return {
            "job": str(destination.absolute()),
            "added": len(edits) - before,
            "state": "DRAFT",
            "based_on": state["digest"],
            "run_options": {
                **{k: stats["model"][k] for k in ("detail", "face_score", "plate_score")},
                "bridge": stats.get("bridge", 0),
            },
            "next": "请用新清单和原参数重新运行，核对副本后再复核。原候选尚未改变。",
        }
