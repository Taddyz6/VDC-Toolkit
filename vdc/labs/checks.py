"""Small CPU-only fixtures for spatial filtering, trip statistics and sensor inventory."""

from collections import Counter
from dataclasses import dataclass
from itertools import pairwise
from struct import Struct, pack, unpack_from
from zlib import crc32


@dataclass(frozen=True)
class _Point:
    xyz: tuple[int, int, int]
    cluster: int
    intensity: int
    ring: int


def _crop(points: list[_Point], low: tuple, high: tuple) -> list[_Point]:
    """Drop points in a closed 3D box without reconstructing attributes."""
    if len(low) != 3 or len(high) != 3 or any(a > b for a, b in zip(low, high, strict=True)):
        raise ValueError("裁剪范围无效。")
    return [
        p for p in points if not all(a <= x <= b for a, x, b in zip(low, p.xyz, high, strict=True))
    ]


def _cloud() -> dict:
    points = [
        _Point((0, 0, 0), 1, 60, 0),
        _Point((2, 2, 2), 1, 90, 1),
        _Point((1, 1, 1), 2, 45, 0),
        _Point((1, 1, 3), 2, 70, 2),
        _Point((-1, 0, 2), 3, 20, 0),
        _Point((3, 2, 0), 3, 10, 1),
    ]
    kept = _crop(points, (0, 0, 0), (2, 2, 2))
    before = Counter(p.cluster for p in points)
    after = Counter(p.cluster for p in kept)
    return {
        "coordinate_frame": "synthetic_sensor_local",
        "points_before": len(points),
        "points_after": len(kept),
        "clusters_before": len(before),
        "clusters_after": len(after),
        "partly_removed_clusters": sum(0 < after[c] < before[c] for c in before),
        "retained_attributes_match": kept == points[3:],
    }


def _trips(journeys: list[list[tuple[int, str]]], minimum: int) -> dict:
    """Minute-of-day and abstract zone, all on one synthetic local day."""
    if minimum < 2:
        raise ValueError("本示例的最小分组数量至少为 2。")
    od = Counter()
    arrivals = Counter()
    for route in journeys:
        if len(route) < 2 or any(not zone or not 0 <= t < 1440 for t, zone in route):
            raise ValueError("缺少起讫信息或时间不在同一天内。")
        if any(a[0] >= b[0] for a, b in pairwise(route)):
            raise ValueError("行程时间必须递增。")
        minute, destination = route[-1]
        od[(route[0][1], destination)] += 1
        arrivals[(minute // 60, destination)] += 1
    return {
        "minimum_group_size": minimum,
        "origin_destination": [
            {"origin": a, "destination": b, "trips": n}
            for (a, b), n in sorted(od.items())
            if n >= minimum
        ],
        "hourly_arrivals": [
            {"hour": h, "destination": b, "trips": n}
            for (h, b), n in sorted(arrivals.items())
            if n >= minimum
        ],
        "suppressed_od_groups": sum(n < minimum for n in od.values()),
        "suppressed_arrival_groups": sum(n < minimum for n in arrivals.values()),
    }


# MCAP v0, little-endian. Only the records used by this fixture are supported.
_HEADER, _FOOTER, _CHANNEL, _MESSAGE, _ATTACHMENT, _DATA_END = 1, 2, 4, 5, 9, 15
_RECORD_HEADER = Struct("<BQ")
_MESSAGE_HEADER = Struct("<HIQQ")
_MAGIC = b"\x89MCAP0\r\n"
_TOPICS = ("/camera/front", "/lidar", "/radar")


def _record(kind: int, data: bytes) -> bytes:
    return _RECORD_HEADER.pack(kind, len(data)) + data


def _string(value: str) -> bytes:
    data = value.encode()
    return pack("<I", len(data)) + data


def _channel(number: int, topic: str) -> bytes:
    return pack("<HH", number, 0) + _string(topic) + _string("json") + pack("<I", 0)


_PREFIX = _MAGIC + _record(_HEADER, _string("") + _string("vdc-labs"))
_TRAILER = _record(_FOOTER, pack("<QQI", 0, 0, 0)) + _MAGIC


def _data_end(section: bytes) -> bytes:
    return _record(_DATA_END, pack("<I", crc32(section)))


def _fixture() -> bytes:
    """Minimal MCAP v0, no compression or indexes. Message bodies contain no imagery."""
    raw = _PREFIX
    for channel, topic in enumerate(_TOPICS, 1):
        raw += _record(_CHANNEL, _channel(channel, topic))
    samples = ((0, 40, 80), (2, 42, 42), (1, 41, 95))
    messages = sorted(
        (t, number, seq)
        for number, series in enumerate(samples, 1)
        for seq, t in enumerate(series, 1)
    )
    for ms, number, seq in messages:
        ns = ms * 1_000_000
        raw += _record(_MESSAGE, _MESSAGE_HEADER.pack(number, seq, ns, ns) + b"{}")
    payload = b"synthetic"
    attachment = (
        pack("<QQ", 0, 0)
        + _string("note.txt")
        + _string("text/plain")
        + pack("<Q", len(payload))
        + payload
    )
    raw += _record(_ATTACHMENT, attachment + pack("<I", crc32(attachment)))
    return raw + _data_end(raw) + _TRAILER


def _inventory(raw: bytes, tolerance_ns: int) -> dict:
    """Read only the private fixture format. Refuse compressed or unfamiliar records."""
    if not raw.startswith(_PREFIX) or not raw.endswith(_TRAILER) or tolerance_ns < 0:
        raise ValueError("非预期的合成记录包或时间容差。")
    footer_start = len(raw) - len(_TRAILER)
    end = footer_start - len(_data_end(b""))
    if end < len(_PREFIX) or raw[end:footer_start] != _data_end(raw[:end]):
        raise ValueError("合成记录包校验失败。")
    pos = len(_PREFIX)
    channels = {}
    attachments = 0
    while pos < end:
        if end - pos < _RECORD_HEADER.size:
            raise ValueError("记录头不完整。")
        kind, size = _RECORD_HEADER.unpack_from(raw, pos)
        pos += _RECORD_HEADER.size
        if size > end - pos:
            raise ValueError("记录长度超出数据区。")
        data = raw[pos : pos + size]
        pos += size
        if kind == _CHANNEL and size >= 2:
            (number,) = unpack_from("<H", data)
            if (
                not 1 <= number <= len(_TOPICS)
                or number in channels
                or data != _channel(number, _TOPICS[number - 1])
            ):
                raise ValueError("话题声明异常。")
            channels[number] = {}
        elif kind == _MESSAGE and size >= _MESSAGE_HEADER.size:
            number, seq, time_ns, _ = _MESSAGE_HEADER.unpack_from(data)
            if number not in channels or seq in channels[number]:
                raise ValueError("消息未声明或序号重复。")
            channels[number][seq] = time_ns
        elif kind == _ATTACHMENT and size >= 4 and data[-4:] == pack("<I", crc32(data[:-4])):
            attachments += 1
        else:
            raise ValueError("合成样例不支持此记录或校验失败。")
    counts = {_TOPICS[i - 1]: len(series) for i, series in channels.items()}
    camera, radar = channels.get(1, {}), channels.get(3, {})
    drift = [abs(camera[i] - radar[i]) for i in camera.keys() & radar.keys()]
    return {
        "messages": counts,
        "missing_cameras": [t for t in ("/camera/front", "/camera/rear") if not counts.get(t)],
        "attachments": attachments,
        "duplicate_timestamps": {
            _TOPICS[i - 1]: len(times) - len(set(times.values())) for i, times in channels.items()
        },
        "camera_radar_unpaired": len(camera.keys() ^ radar.keys()),
        "camera_radar_max_drift_ns": max(drift, default=None),
        "tolerance_ns": tolerance_ns,
        "over_tolerance": sum(gap > tolerance_ns for gap in drift),
    }


def run_checks() -> dict:
    """Return aggregate diagnostics only. This is never a release decision."""
    journeys = [[(450, "A"), (470, "B"), (t, "C")] for t in (510, 539, 540, 555)]
    journeys.append([(600, "C"), (615, "A")])
    return {
        "synthetic": True,
        "point_cloud": _cloud(),
        "trips": _trips(journeys, minimum=2),
        "mcap": _inventory(_fixture(), tolerance_ns=5_000_000),
    }
