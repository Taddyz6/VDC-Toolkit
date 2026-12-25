"""Compare two automatic candidate bundles against the same local labels, read-only."""

import argparse
import json
from pathlib import Path

import numpy as np

from vdc.files import SAFE_ID, file_digest, parse_json, read_file, sha
from vdc.media.geometry import union_area
from vdc.media.metrics import evaluate
from vdc.media.pipeline import _frames
from vdc.revisions import check_bundle


def _manifest(folder):
    raw = read_file(folder / "manifest.json")
    meta = parse_json(raw)
    if folder.name != sha(raw) or meta["kind"] != "media":
        raise ValueError("请输入以清单摘要命名的影像候选版本目录。")
    if meta["stats"]["counts"]["manual"]:
        raise ValueError("自动遮盖对比不接受人工补框。")
    check_bundle(folder, raw, meta)
    return meta


def _settings(meta):
    stats = meta["stats"]
    model = stats["model"]
    keys = ("sha256", "face_score", "plate_score", "detail", "target")
    return stats["bridge"], [model[key] for key in keys]


def _pixels(folder, manifest):
    """Use only the files listed in the checked bundle. Decode every output frame."""
    with (folder / "inventory.jsonl").open("rb") as inventory:
        for row in map(parse_json, inventory):
            key = row["asset_id"]
            video = row["type"] == "video"
            name = key + (".mp4" if video else ".png")
            if (
                not SAFE_ID.fullmatch(key)
                or name not in manifest["outputs"]
                or name != row["output"]
            ):
                raise ValueError("候选文件与素材编号不符。")
            path = folder / "candidate" / name
            with _frames(path, row["type"], output=True) as (shape, _, _, frames):
                if any(shape.get(k) != row.get(k) for k in ("width", "height", "fps")):
                    raise ValueError("候选画面尺寸或帧率不符。")
                count = 0
                for frame in frames:
                    yield row, count, frame, 32 if video else 0
                    count += 1
                if count != row["frames"]:
                    raise ValueError("候选实际帧数与记录不一致。")


def _region(raster, box):
    x, y, r, b = box
    return raster[y:b, x:r]


def _score(folder, meta, truth, kind):
    metrics = evaluate(folder, truth)
    group = metrics["classes"][kind]
    missing = set()
    same_missing = set()
    false_frames = set()
    without_target = 0
    left = outside = total = 0
    with (folder / "actions.jsonl").open("rb") as actions, truth.open("rb") as labels:
        for serial, (item, action, label) in enumerate(
            zip(
                _pixels(folder, meta),
                map(parse_json, actions),
                map(parse_json, labels),
                strict=True,
            )
        ):
            asset, index, frame, limit = item
            if (
                (asset["asset_id"], index) != (label["asset_id"], label["frame"])
                or action["output"] != asset["output"]
                or label["source_sha256"] != asset["source_sha256"]
            ):
                raise ValueError("候选画面与标注不同步。")
            actual = np.zeros(frame.shape[:2], dtype=bool)
            local = np.zeros_like(actual)
            expected = np.zeros_like(actual)
            for mask in action["masks"]:
                box = mask["box"]
                if mask["origin"] == "manual" or _region(frame, box).max() > limit:
                    raise ValueError("有人工补框或遮盖区域像素异常。")
                _region(actual, box)[:] = True
                if mask["kind"] == kind:
                    _region(local, box)[:] = True
            if not any(obj["kind"] == kind for obj in label["objects"]):
                without_target += 1
                if local.any():
                    false_frames.add(serial)
            for pos, obj in enumerate(label["objects"]):
                if obj["kind"] != kind:
                    continue
                box = obj["box"]
                total += 1
                _region(expected, box)[:] = True
                if not _region(local, box).all():
                    same_missing.add((serial, pos))
                if not _region(actual, box).all():
                    # Both passes use the same label file, including its object order.
                    missing.add((serial, pos))
                elif _region(frame, box).max() > limit:
                    raise ValueError("遮盖记录与实际目标像素不符。")
            left += np.count_nonzero(expected & ~local)
            outside += np.count_nonzero(local & ~expected)
    counts = {
        "targets": total,
        "fully_masked": total - len(missing),
        "same_kind_masked": total - len(same_missing),
        "uncovered_target_pixels": left,
        "outside_target_pixels": outside,
    }
    if any(group[key] != value for key, value in counts.items()):
        raise ValueError("像素回读与矩形统计不一致。")
    return (
        {
            "version": meta["version"],
            "frames": metrics["frames"],
            "masked_empty_frames": metrics["masked_empty_frames"],
            "empty_frames": metrics["empty_frames"],
            "frames_without_target": without_target,
            "masked_frames_without_target": len(false_frames),
            **group,
        },
        missing,
        same_missing,
        false_frames,
    )


def _joint_area(before, after, truth, kind):
    """Keep changes in one frame from cancelling losses in another."""
    total = inside = 0
    with (
        (before / "actions.jsonl").open("rb") as left,
        (after / "actions.jsonl").open("rb") as right,
        truth.open("rb") as labels,
    ):
        for a, b, label in zip(
            map(parse_json, left), map(parse_json, right), map(parse_json, labels), strict=True
        ):
            if len({(row["asset_id"], row["frame"]) for row in (a, b, label)}) != 1:
                raise ValueError("两版遮盖记录未对齐。")
            boxes = [m["box"] for row in (a, b) for m in row["masks"] if m["kind"] == kind]
            targets = [obj["box"] for obj in label["objects"] if obj["kind"] == kind]
            area = union_area(boxes)
            total += area
            # Set intersection by inclusion/exclusion keeps overlapping labels
            # and overlapping masks from charging the same pixel twice.
            inside += area + union_area(targets) - union_area(boxes + targets)
    return total, inside


def compare(before, after, truth, *, kind="plate"):
    if kind not in ("plate", "face"):
        raise ValueError("仅支持人脸或车牌对比。")
    first, second = _manifest(before), _manifest(after)
    if _settings(first) != _settings(second) or first["sources"] != second["sources"]:
        raise ValueError("两版需要相同原件、任务清单、权重和检测参数。")
    digest = file_digest(truth)
    old, old_missing, old_same, old_false = _score(before, first, truth, kind)
    new, new_missing, new_same, new_false = _score(after, second, truth, kind)
    joint, inside = _joint_area(before, after, truth, kind)
    if digest != file_digest(truth):
        raise ValueError("对比过程中标注发生变化。")
    return {
        "kind": kind,
        "before": old,
        "after": new,
        "recovered": len(old_missing - new_missing),
        "regressed": len(new_missing - old_missing),
        "still_missing": len(old_missing & new_missing),
        "same_kind_recovered": len(old_same - new_same),
        "same_kind_regressed": len(new_same - old_same),
        "same_kind_still_missing": len(old_same & new_same),
        "cleared_false_mask_frames": len(old_false - new_false),
        "new_false_mask_frames": len(new_false - old_false),
        "added_target_pixels": inside - (old["mask_pixels"] - old["outside_target_pixels"]),
        "removed_target_pixels": inside - (new["mask_pixels"] - new["outside_target_pixels"]),
        "added_mask_pixels": joint - old["mask_pixels"],
        "removed_mask_pixels": joint - new["mask_pixels"],
    }


def main():
    parser = argparse.ArgumentParser(
        description="回读同一批合成影像的两版结果，统计人脸或车牌遮盖变化"
    )
    for key in ("before", "after", "truth"):
        parser.add_argument(key, type=Path)
    parser.add_argument("--kind", choices=("plate", "face"), default="plate")
    args = parser.parse_args()
    try:
        print(json.dumps(compare(args.before, args.after, args.truth, kind=args.kind), indent=2))
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
