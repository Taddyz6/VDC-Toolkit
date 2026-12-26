"""Local-only examples. No implicit downloads or embedded media weights."""

from fractions import Fraction
from itertools import islice
from pathlib import Path
from tempfile import TemporaryDirectory

from ..files import file_digest, sha

EXAMPLE = (
    "工单号,车架号,车型,软件版本,回访电话,地址,备注,故障编号,故障码,相对秒数\r\n"
    "WO-000001,ZZZ90000000000001,Test-A,1.0.1,19900000001,示例市测试路1号,"
    "回访电话：199.0000.0001，行驶中车机重启。,FT-00001,P0420,0\r\n"
    "WO-000002,ZZZ90000000000001,Test-A,1.0.2,19900000002,示例市测试路2号,"
    "交车点：示例市测试路2号，升级后再次重启。,FT-00002,P0421,12\r\n"
    "WO-000003,ZZZ90000000000002,Test-B,2.1.0,19900000003,示例市测试路3号,"
    "冷启动后仪表正常，车机重启。,,,\r\n"
).encode("utf-8-sig")


# A deliberately fictitious area prefix and vehicle prefix. Each CSV has
# two subjects and two vehicles; the second repeats exactly one pair.
_HEADER = "工单号,车架号,车型,软件版本,身份证号\r\n"
OVERLAP = {
    "orders-a": (
        _HEADER + "A01,ZZZ90000000000001,Test-A,1.0,990000199001010017\r\n"
        "A02,ZZZ90000000000002,Test-B,1.1,990000199001010025\r\n"
    ).encode("utf-8-sig"),
    "orders-b": (
        _HEADER + "B01,ZZZ90000000000002,Test-B,1.2,990000199001010025\r\n"
        "B02,ZZZ90000000000003,Test-C,1.2,990000199001010033\r\n"
    ).encode("utf-8-sig"),
}
PAIR_DIGESTS = frozenset(sha(blob) for blob in OVERLAP.values())


def example(kind: str, fixtures: Path) -> tuple[str, bytes]:
    if kind in OVERLAP:
        return "csv", OVERLAP[kind]
    if kind == "service":
        return "csv", EXAMPLE
    if kind not in ("image", "video"):
        raise ValueError("不支持的样例类型。")
    from PIL import Image

    from ..media.demo import FIXTURES
    from ..media.fixtures import SUITES
    from ..media.pipeline import _image
    from ..media.video import VideoInfo, write_video

    for name, signature in FIXTURES.items():
        path = fixtures / name
        if path.is_symlink() or not path.is_file() or file_digest(path) != signature:
            raise ValueError("本地缺少已校验的合成素材，请自行上传获授权的影像。")
    face = _image(fixtures / "astro.png", output=False)[25:225, 125:325]
    plate = _image(fixtures / "cplate.png", output=False)
    _, w, h, fps, generator = SUITES["baseline"]
    frames = islice(generator(face, plate, []), 180, 192)
    with TemporaryDirectory() as tmp:
        if kind == "image":
            path = Path(tmp) / "sample.png"
            Image.fromarray(next(frames)[:, :, ::-1]).save(path)
        else:
            path = Path(tmp) / "sample.mp4"
            write_video(path, VideoInfo(w, h, Fraction(fps), 1), frames)
        return path.suffix[1:], path.read_bytes()
