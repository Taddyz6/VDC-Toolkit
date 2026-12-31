"""CPU media stages. Detection runs once, rendering always starts from the same original."""

import io
import json
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from fractions import Fraction
from functools import wraps
from pathlib import Path
from tempfile import TemporaryDirectory

from ..audit import line
from ..files import file_digest
from ..media.contract import corrections
from .errors import FlowError

MAX_FRAMES = 18_000
MAX_EDITS = 100
_IMAGE = {".jpg", ".jpeg", ".png"}
_NAMES = {"face": "人脸", "plate": "车牌"}


@dataclass(frozen=True, repr=False)
class Scan:
    path: Path
    stamp: tuple
    models: Path
    asset: dict
    # Keep only timestamps and the detector's value-free geometry, not decoded frames.
    timing: tuple
    findings: tuple[bytes, ...]


def _guard(function):
    @wraps(function)
    def guarded(*args, **kwargs):
        try:
            return function(*args, **kwargs)
        except FlowError:
            raise
        except ImportError:
            raise FlowError("影像处理组件不可用，请联系管理员。") from None
        except (ValueError, OSError, EOFError, ArithmeticError, SyntaxError):
            raise FlowError("影像读取或校验失败，请核对文件格式、时间戳与完整性。") from None

    return guarded


def _stamp(path):
    if path.is_symlink() or not path.is_file():
        raise FlowError("影像原件不存在或已变化，请重新扫描。")
    s = path.stat()
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns


def _verify(scan, *, digest=False):
    if _stamp(scan.path) != scan.stamp or (
        digest and file_digest(scan.path) != scan.asset["source_sha256"]
    ):
        raise FlowError("影像原件已变化，请重新扫描。")


def _detector(models):
    from ..media.pipeline import detector

    if models is None:
        raise FlowError("影像模型未配置，请联系管理员。")
    try:
        return detector(Path(models), detail=True)
    except (ValueError, OSError):
        raise FlowError("人脸或车牌模型缺失或校验失败，请联系管理员。") from None


def _check_video(path):
    from ..media.video import local_stream

    with local_stream(path) as (_, stream, info):
        if max(info.width, info.height) > 4096 or info.width * info.height > 4096 * 2160:
            raise FlowError("视频长边须在 4096 像素内，单帧不超过 4096 × 2160 像素。")
        if min(info.width, info.height) < 32 or stream.frames > MAX_FRAMES:
            raise FlowError("视频短边至少 32 像素，单个视频不超过 18,000 帧。")


def _items(asset):
    kind, n, counts = asset["type"], asset["frames"], asset["counts"]
    duration = Fraction(n) / Fraction(asset["fps"]) if kind == "video" else Fraction(0)
    facts = {
        "width": asset["width"],
        "height": asset["height"],
        "frames": n,
        "seconds": float(duration),
        "duration": str(duration),
        "audio": bool(asset["inventory"]["channels"].get("audio")),
        **{k + "_short_px": asset["observed"].get(k + "_short_px", 0) for k in _NAMES},
    }
    if kind == "video":
        title = "视频附属通道与元数据"
        details = f"已扫描 {n} 帧，导出仅含画面的无声 MP4。"
    else:
        title = "图片元数据"
        details = "按显示方向重新编码为 PNG，清除原始元数据。"
    if not any(counts.get(k) for k in _NAMES):
        details += "未检出人脸或车牌，请核对并补框。"
    if any(
        counts.get(k) for k in ("plate_pattern_frames", "plate_edge_reviews", "oversized_frames")
    ):
        details += "有疑似纹理或边缘目标，请核对画面。"
    yield {
        "name": title,
        "kind": kind,
        "label": "media",
        "facts": facts,
        "count": 1,
        "confidence": "high",
        "reason": details,
    }
    for code, name in _NAMES.items():
        if total := counts.get(code):
            yield {
                "name": name + "区域",
                "kind": kind,
                "label": code,
                "short_px": facts[code + "_short_px"],
                "count": total,
                "confidence": "medium",
                "reason": (
                    f"逐帧检出 {total} 个框，跨帧重复计数。遮盖时对短缺口补框。"
                    if kind == "video"
                    else f"全图和局部复检共检出 {total} 个目标框。"
                ),
            }


@_guard
def scan(path: Path, models: Path, progress=None):
    from ..media import pipeline

    ext = path.suffix.lower()
    if ext not in _IMAGE and ext != ".mp4":
        raise FlowError("影像仅支持 JPG、PNG 和 MP4。")
    kind = "image" if ext in _IMAGE else "video"
    stamp = _stamp(path)
    if stamp[2] > (32 if kind == "image" else 512) * 1024**2:
        raise FlowError("单张图片不超过 32 MiB，单个视频不超过 512 MiB。")
    if kind == "video":
        _check_video(path)
    detector = _detector(models)
    job = {"inputs": [{"asset_id": "source", "type": kind}]}

    def tick(_, count):
        if count > MAX_FRAMES:
            raise FlowError("单个视频不超过 18,000 帧。")
        if progress:
            progress(count)

    with TemporaryDirectory() as temp:
        folder = Path(temp)
        (asset,) = pipeline.scan(
            folder, job, {"source": path}, {"source": file_digest(path)}, detector, progress=tick
        )
        timing = ()
        if kind == "video":
            with (folder / "coverage.jsonl").open("rb") as f:
                timing = tuple((r["pts"], r["time_base"]) for r in map(json.loads, f))
        with (folder / "findings.jsonl").open("rb") as f:
            state = Scan(path, stamp, models, asset, timing, tuple(f))
    _verify(state)
    return state, list(_items(asset))


def _thumbnail(pixels):
    from PIL import Image

    image = Image.fromarray(pixels[:, :, ::-1])
    image.thumbnail((1280, 1280))
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    return buf.getvalue()


def _frame(path, asset, frame, timing=None):
    from ..media.pipeline import _image
    from ..workbench.video import exact_window

    if type(frame) is not int or not 0 <= frame < asset["frames"]:
        raise FlowError("预览帧号超出影像范围。")
    if asset["type"] == "image":
        return _thumbnail(_image(path, output=timing is None))
    points = None if timing is None else {frame: timing[frame]}
    (pixels,) = exact_window(path, asset, frame, frame + 1, points)
    return _thumbnail(pixels)


@_guard
def preview(opaque: Scan, frame=0):
    """Return an oriented thumbnail and boxes in original display pixels."""
    _verify(opaque)
    image = _frame(opaque.path, opaque.asset, frame, opaque.timing)
    hits = json.loads(opaque.findings[frame])["detections"]
    return image, [{"kind": hit["kind"], "box": hit["box"]} for hit in hits]


@_guard
def result_preview(target: Path, frame=0):
    from ..media.video import local_stream

    asset = {"type": "image", "frames": 1}
    if target.suffix.lower() == ".mp4":
        with local_stream(target, output=True) as (_, stream, info):
            asset = {
                "type": "video",
                "frames": stream.frames,
                "width": info.width,
                "height": info.height,
                "fps": str(info.fps),
            }
    return _frame(target, asset, frame)


def _options(asset, choices):
    rows = list(_items(asset))
    if (
        not isinstance(choices, list)
        or len(choices) != len(rows)
        or not all(isinstance(c, dict) for c in choices)
        or choices[0].get("label") != "media"
        or choices[0].get("action") != "clear"
    ):
        raise FlowError("影像必须清理附属通道和元数据，请核对策略。")
    expand = set()
    for original, changed in zip(rows[1:], choices[1:], strict=True):
        if "boxes" in changed or changed.get("original", original["label"]) != original["label"]:
            raise FlowError("影像检测项顺序或补框位置有误，请重新核对。")
        if changed.get("label") not in ("face", "plate") or changed.get("action") not in (
            "mask",
            "expand",
        ):
            raise FlowError("人脸、车牌目标必须遮盖。")
        # A reclassification cannot change which detector box gets covered.
        if changed["action"] == "expand":
            expand.add(original["label"])
    return validate_boxes(choices[0].get("boxes", []), asset), expand


def validate_boxes(boxes, facts):
    """Check shape at edit time and bind to the original again before rendering."""
    if not isinstance(boxes, list) or len(boxes) > MAX_EDITS:
        raise FlowError("每份影像最多添加 100 个补框。")
    asset = {
        "asset_id": facts.get("asset_id", "source"),
        "source_sha256": facts.get("source_sha256"),
        "width": facts["width"],
        "height": facts["height"],
        "frames": facts["frames"],
    }
    edits = []
    for box in boxes:
        if (
            not isinstance(box, dict)
            or box.keys() != {"first_frame", "last_frame", "kind", "box"}
            or box["kind"] not in ("face", "plate", "text", "other")
        ):
            raise FlowError("补框类别或位置格式不正确。")
        edits.append(
            {**box, "asset_id": asset["asset_id"], "source_sha256": asset["source_sha256"]}
        )
    try:
        return list(corrections({"corrections": edits}, asset))
    except ValueError:
        raise FlowError("补框超出原图或视频帧范围，请核对坐标。") from None


def _paint(scan, frames, edits, expand, actions, progress):
    from ..media import pipeline

    # Preserve the normal detector geometry, side margins and temporal interpolation.
    # An optional second margin is applied AFTER these checks and included in readback.
    buf = io.StringIO() if expand else None
    masks = pipeline._mask(
        frames,
        scan.asset,
        edits,
        iter(scan.findings),
        buf if expand else actions,
        Counter(),
        4 if scan.asset["type"] == "video" else 0,
    )
    for i, pixels in enumerate(masks, 1):
        if buf is not None:
            record = json.loads(buf.getvalue())
            buf.seek(0)
            buf.truncate()
            for mask in record["masks"]:
                if mask["kind"] in expand:
                    mask["box"] = pipeline._expand({"box": mask["box"]}, scan.asset)
                    x, y, r, b = mask["box"]
                    pixels[y:b, x:r] = 0
            line(actions, record)
        yield pixels
        if progress:
            progress(i)


def _render(scan, edits, expand, path, progress):
    from PIL import Image

    from ..media import pipeline
    from ..media.video import write_video

    asset = scan.asset
    actions = path.parent / "actions.jsonl"
    with (
        pipeline._frames(scan.path, asset["type"]) as (_, info, _, frames),
        actions.open("w") as log,
    ):
        masked = _paint(scan, frames, edits, expand, log, progress)
        if info:
            if write_video(path, info, masked) != asset["frames"]:
                raise FlowError("影像输出帧数变化，请重新扫描。")
        else:
            (pixels,) = masked
            Image.fromarray(pixels[:, :, ::-1]).save(path, format="PNG")

    rechecks = path.parent / "rechecks.jsonl"
    with actions.open("rb") as log, rechecks.open("w") as checked, ThreadPoolExecutor(1) as worker:
        result = pipeline._readback(
            asset,
            path,
            log,
            _detector(scan.models),
            checked,
            worker=worker,
            progress=(lambda _, n: progress(n)) if progress else None,
            offset=asset["frames"],
        )
        if log.read(1):
            raise FlowError("影像与遮盖记录无法对齐。")
    if result["possible_residuals"]:
        with rechecks.open("rb") as f:
            hit = next(r for r in map(json.loads, f) if r["detections"])
        place = f"第 {hit['frame'] + 1} 帧" if info else "图片"
        raise FlowError(f"{place}回读仍检出疑似目标，请补框或扩大遮盖范围。")


@_guard
def apply(opaque: Scan, choices: list[dict], target: Path, progress=None):
    """Publish only fresh, fully decoded and verified outputs. Never overwrite the original."""
    _verify(opaque, digest=True)
    suffix = ".mp4" if opaque.asset["type"] == "video" else ".png"
    if target.suffix.lower() != suffix or target.exists() or target.is_symlink():
        raise FlowError("输出文件类型不匹配或文件已存在。")
    edits, expand = _options(opaque.asset, choices)
    with TemporaryDirectory(dir=target.parent) as temp:
        result = Path(temp) / ("result" + suffix)
        _render(opaque, edits, expand, result, progress)
        _verify(opaque)
        target.hardlink_to(result)
