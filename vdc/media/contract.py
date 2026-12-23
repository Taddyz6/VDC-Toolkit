"""Validate scope before opening any road media. No optional dependencies."""

from pathlib import Path

from ..files import SAFE_ID

FORMATS = {"image": {".jpg", ".jpeg", ".png"}, "video": {".mp4", ".mov", ".mkv", ".avi"}}
_ITEMS = {
    "product_test": {"image": "test_picture", "video": "test_video"},
    "perception": {"image": "camera_picture", "video": "camera_video"},
}


def _identifier(value):
    return isinstance(value, str) and bool(SAFE_ID.fullmatch(value))


def inputs(job: dict, manifest: Path) -> dict[str, Path]:
    if (
        not _identifier(job["source_batch"])
        or not isinstance(job["jurisdictions"], list)
        or not job["jurisdictions"]
        or not all(map(_identifier, job["jurisdictions"]))
        or job["assessment_mode"] not in ("internal_review", "outbound_simulation")
        or not _identifier(job["scene"])
        or not _identifier(job["item"])
    ):
        raise ValueError("请核实来源批次、地区、核对模式和业务场景。")
    assets = job["inputs"]
    if not isinstance(assets, list) or not assets:
        raise ValueError("影像任务至少需要一个已授权的输入。")
    paths, seen = {}, set()
    for item in assets:
        if not isinstance(item, dict) or item.keys() != {"asset_id", "path", "type"}:
            raise ValueError("请提供影像编号、相对路径和类型。")
        key, kind, rel = item["asset_id"], item["type"], item["path"]
        if not _identifier(key) or key.lower() in seen:
            raise ValueError("影像编号无效或重复。")
        if (
            kind not in ("image", "video")
            or _ITEMS.get(job["scene"], {}).get(kind) != job["item"]
            or job["retain"]
            != (["front_video", "relative_time"] if kind == "video" else ["front_image"])
        ):
            raise ValueError("请分开处理图片与视频，核对场景、数据项和允许保留的通道。")
        if (
            not isinstance(rel, str)
            or "\\" in rel
            or ":" in rel
            or not rel.isprintable()
            or any(p in ("", ".", "..") for p in rel.split("/"))
            or Path(rel).suffix.lower() not in FORMATS[kind]
        ):
            raise ValueError("原件须使用清单目录下受支持的相对路径。")
        path = manifest.parent
        for part in Path(rel).parts:
            path = path / part
            if path.is_symlink():
                raise ValueError("影像路径不允许符号链接。")
        if path == manifest or path in paths.values() or not path.is_file():
            raise ValueError("影像原件重复或不存在。")
        paths[key] = path
        seen.add(key.lower())
    for edit in job.get("corrections", []):
        if (
            not isinstance(edit, dict)
            or edit.keys()
            != {"asset_id", "source_sha256", "first_frame", "last_frame", "kind", "box"}
            or not _identifier(edit["asset_id"])
            or edit["asset_id"] not in paths
            or edit["kind"] not in ("face", "plate", "text", "other")
        ):
            raise ValueError("请核对补框所引用的影像编号和类别。")
    return paths


def corrections(job, asset):
    key = asset["asset_id"]
    for edit in job.get("corrections", []):
        if edit["asset_id"] != key:
            continue
        box = edit["box"]
        first, last = edit["first_frame"], edit["last_frame"]
        if (
            edit["source_sha256"] != asset["source_sha256"]
            or not isinstance(box, list)
            or len(box) != 4
            or not all(type(x) is int for x in [first, last, *box])
            or not 0 <= first <= last < asset["frames"]
            or not 0 <= box[0] < box[2] <= asset["width"]
            or not 0 <= box[1] < box[3] <= asset["height"]
        ):
            raise ValueError("人工补框的摘要、帧范围或像素位置无效。")
        yield edit
