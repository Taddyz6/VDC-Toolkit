"""Bounded seeks ONLY for fully scanned, hash-verified, constant-rate revisions.

Source timestamps come from the verified coverage inventory. Output timestamps
come from our fixed-rate, zero-origin encoder. If an index cannot locate the
precise next frame, count sequentially from zero in a freshly opened container.
"""

from itertools import islice

import av
import numpy as np

from ..files import parse_json
from ..media.video import local_stream, open_video
from ..review.pages import thumbnail


def _shape(info, asset):
    if (info.width, info.height, str(info.fps)) != (asset["width"], asset["height"], asset["fps"]):
        raise ValueError("预览文件尺寸或帧率有变化。")


def _indexed(path, asset, start, stop, points):
    try:
        with local_stream(path, output=points is None) as (container, stream, info):
            _shape(info, asset)
            step = 1 / (stream.time_base * info.fps)
            if points is None and (step.denominator != 1 or stream.start_time not in (0, None)):
                return
            targets = [
                points[i][0] if points is not None else int(i * step) for i in range(start, stop)
            ]
            if points and any(p[1] != str(stream.time_base) for p in points.values()):
                return
            stream.codec_context.options = {"err_detect": "explode"}
            stream.codec_context.thread_count = 1
            if start:
                container.seek(targets[0], stream=stream, any_frame=False, backward=True)
            pos = 0
            with av.logging.Capture():
                for packet in container.demux(stream):
                    if packet.is_corrupt:
                        return
                    for frame in packet.decode():
                        if (
                            frame.is_corrupt
                            or frame.pts is None
                            or frame.time_base != stream.time_base
                            or (frame.width, frame.height) != (info.width, info.height)
                            or frame.rotation
                            or any(x.type.name == "DISPLAYMATRIX" for x in frame.side_data)
                        ):
                            return
                        if pos == 0 and frame.pts < targets[0]:
                            continue
                        if frame.pts != targets[pos]:
                            return
                        yield np.ascontiguousarray(frame.to_ndarray(format="bgr24"))
                        pos += 1
                        if pos == len(targets):
                            return
    except (av.FFmpegError, EOFError, OSError, OverflowError):
        return


def _sequential(path, asset, start, stop, points):
    timing = {}
    with open_video(path, timing=timing, output=points is None) as (info, frames):
        _shape(info, asset)
        for index, pixels in enumerate(islice(frames, start, stop), start):
            if points and points[index] != (timing["pts"], timing["time_base"]):
                raise ValueError("视频画面与原始时间戳不符。")
            yield pixels


def exact_window(path, asset, start, stop, points):
    if not (0 <= start < stop <= asset["frames"] and stop - start <= 24) or (
        points is not None and set(points) != set(range(start, stop))
    ):
        raise ValueError("视频预览区间与处理记录不符。")
    index = start
    for frame in _indexed(path, asset, start, stop, points):
        yield frame
        index += 1
    if index < stop:
        for frame in _sequential(path, asset, index, stop, points):
            yield frame
            index += 1
    if index != stop:
        raise ValueError("预览画面缺失，无法对齐当前帧。")


def attach_video(folder, asset, frames, original):
    start, stop = min(frames), max(frames) + 1
    channels = [("candidate", folder / "candidate" / asset["output"], None)]
    if original is not None:
        points = {}
        with (folder / "coverage.jsonl").open("rb") as f:
            for record in map(parse_json, f):
                if record["asset_id"] == asset["asset_id"] and record["frame"] in frames:
                    points[record["frame"]] = record["pts"], record["time_base"]
                    if len(points) == len(frames):
                        break
        channels.append(("source", original, points))
    size = 0
    for channel, path, points in channels:
        for i, image in enumerate(exact_window(path, asset, start, stop, points), start):
            frames[i][channel], size = thumbnail(image, size)
