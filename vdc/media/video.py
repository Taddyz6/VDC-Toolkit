"""Streaming CPU-only I/O for a single constant-rate video track."""

from collections.abc import Iterable, Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

import av
import numpy as np

_FORMATS = {".mp4": "mov", ".mov": "mov", ".avi": "avi", ".mkv": "matroska"}
_READ_ERROR = "视频无法完整读取，请核对容器、编码和文件完整性。"
_WRITE_ERROR = "无声视频写入失败，请检查输出目录和编码环境。"


@dataclass(frozen=True)
class VideoInfo:
    width: int
    height: int
    fps: Fraction
    streams: int

    def __post_init__(self):
        if min(self.width, self.height) <= 0 or self.width % 2 or self.height % 2:
            raise ValueError("视频宽高均须为正偶数。")
        # FFmpeg's MPEG-4 Part 2 encoder uses a 16-bit time-base denominator.
        if self.fps <= 0 or self.fps.numerator > 65535:
            raise ValueError("帧率超出当前 MP4 编码器的支持范围。")


def _deny_external(*_args):
    raise OSError("不允许读取外部媒体引用。")


def _decode(container, stream, info: VideoInfo, timing=None) -> Iterator[np.ndarray]:
    """Validate presentation times in stream ticks, allowing integer rounding in MKV."""
    tick = stream.time_base
    step = 1 / (tick * info.fps)
    first = previous = None
    count = 0
    try:
        stream.codec_context.options = {"err_detect": "explode"}
        stream.codec_context.thread_count = 1
        with av.logging.Capture() as messages:
            for packet in container.demux(stream):
                messages.clear()
                if packet.is_corrupt:
                    raise ValueError(_READ_ERROR)
                for frame in packet.decode():
                    if frame.is_corrupt:
                        raise ValueError(_READ_ERROR)
                    if (frame.width, frame.height) != (info.width, info.height):
                        raise ValueError("视频分辨率发生变化，已暂停处理。")
                    if frame.rotation or any(
                        x.type.name == "DISPLAYMATRIX" for x in frame.side_data
                    ):
                        raise ValueError("视频含旋转或显示变换，请先确认画面方向。")
                    if frame.pts is None or frame.time_base != tick:
                        raise ValueError("缺少可靠的帧时间戳。")
                    if first is None:
                        first = frame.pts
                    if (
                        (previous is not None and frame.pts <= previous)
                        or abs(frame.pts - first - count * step) >= 1
                        or (frame.duration and abs(frame.duration - step) >= 1)
                    ):
                        raise ValueError("时间戳不连续或帧率可变，已暂停处理。")
                    previous = frame.pts
                    if timing is not None:
                        timing.update(pts=frame.pts, time_base=str(tick), stream_index=stream.index)
                    count += 1
                    yield np.ascontiguousarray(frame.to_ndarray(format="bgr24"))
    except (av.FFmpegError, OSError, EOFError, OverflowError):
        raise ValueError(_READ_ERROR) from None

    if not count or (stream.frames and stream.frames != count):
        raise ValueError("实际视频帧数为空或与声明不符。")
    if stream.duration is not None and abs(stream.duration - count * step) >= 1:
        raise ValueError("视频时长与实际帧数不符。")
    # MKV often has no stream-level frame count or duration. Only use container
    # duration for single-track files, as an audio track may outlast the picture.
    if (
        not stream.frames
        and stream.duration is None
        and info.streams == 1
        and container.duration is not None
        and stream.start_time in (None, 0)
        and abs(Fraction(container.duration, av.time_base) - count / info.fps) > tick
    ):
        raise ValueError("视频容器时长与解码帧数不符。")


@contextmanager
def local_stream(path: Path, *, output=False, inventory=None):
    """Validate the local container and track before decoding, including preview seeks."""
    fmt = _FORMATS.get(path.suffix.lower())
    if not fmt or path.is_symlink() or not path.is_file():
        raise ValueError("需要本地 MP4、MOV、AVI 或 MKV 普通文件。")
    with ExitStack() as stack:
        try:
            handle = stack.enter_context(path.open("rb"))
            # Pin the demuxer and deny secondary opens, including local references.
            with av.logging.Capture():
                container = stack.enter_context(
                    av.open(
                        handle,
                        "r",
                        format=fmt,
                        io_open=_deny_external,
                        container_options={"protocol_whitelist": "none"},
                    )
                )
        except (av.FFmpegError, OSError, EOFError, ValueError, OverflowError):
            raise ValueError(_READ_ERROR) from None
        if len(container.streams.video) != 1:
            raise ValueError("仅支持单路视频，请核对视频流和封面图。")
        stream = container.streams.video[0]
        if inventory is not None:
            from .channels import video_inventory

            inventory.update(video_inventory(container))
        if output and (
            len(container.streams) != 1
            or container.chapters()
            or container.metadata.keys()
            - {"major_brand", "minor_version", "compatible_brands", "encoder"}
            or stream.metadata.keys() - {"language", "handler_name", "encoder", "vendor_id"}
        ):
            raise ValueError("输出存在未授权的通道、章节或标签。")
        if stream.disposition & av.stream.Disposition.attached_pic:
            raise ValueError("封面图不能作为视频流处理。")
        if stream.metadata.get("rotate", "0") not in ("0", "0.0"):
            raise ValueError("视频含旋转标记，请先确认画面方向。")
        if not stream.average_rate or not stream.time_base:
            raise ValueError("无法确认视频帧率或时间基准。")
        info = VideoInfo(stream.width, stream.height, stream.average_rate, len(container.streams))
        yield container, stream, info


@contextmanager
def open_video(
    path: Path, *, timing=None, output=False, inventory=None
) -> Iterator[tuple[VideoInfo, Iterator[np.ndarray]]]:
    """Read one local track. Exhaust the iterator to check the final frame count."""
    with local_stream(path, output=output, inventory=inventory) as (container, stream, info):
        yield info, _decode(container, stream, info, timing)


def write_video(path: Path, info: VideoInfo, frames: Iterable[np.ndarray]) -> int:
    """Create a new MP4 using only the processed pixel arrays. Never copy tracks."""
    if path.suffix.lower() != ".mp4":
        raise ValueError("视频输出需要 MP4 格式。")
    created = False
    completed = False
    count = 0
    try:
        with path.open("xb") as handle:
            created = True
            with av.open(handle, "w", format="mp4") as dest:
                stream = dest.add_stream("mpeg4", rate=info.fps)
                stream.width, stream.height = info.width, info.height
                stream.pix_fmt = "yuv420p"
                stream.codec_context.thread_count = 1
                stream.codec_context.qmin = 2
                stream.codec_context.qmax = 3
                stream.bit_rate = max(300000, int(info.width * info.height * info.fps / 4))
                for pixels in frames:
                    if (
                        not isinstance(pixels, np.ndarray)
                        or pixels.dtype != np.uint8
                        or pixels.shape != (info.height, info.width, 3)
                    ):
                        raise ValueError("待编码的帧尺寸或像素格式不一致。")
                    frame = av.VideoFrame.from_ndarray(pixels, format="bgr24")
                    frame.pts = count
                    frame.time_base = 1 / info.fps
                    dest.mux(stream.encode(frame))
                    count += 1
                if not count:
                    raise ValueError("无法写入空视频。")
                dest.mux(stream.encode())
        completed = True
        return count
    except (av.FFmpegError, OSError, EOFError, OverflowError):
        raise ValueError(_WRITE_ERROR) from None
    finally:
        if created and not completed:
            path.unlink(missing_ok=True)
