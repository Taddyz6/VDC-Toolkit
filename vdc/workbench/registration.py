"""Scope declarations and optional collecting-fleet input. No raw VIN roster on disk."""

import hmac
import os
import secrets
from threading import Lock

from ..files import csv_rows, read_file, sha
from ..grading.aggregate import _date
from ..grading.cumulative import today
from ..service.classify import is_vin_format

_KEY_LOCK = Lock()


def _key(root):
    # Independent of browser sessions and task mapping secrets. Generated only
    # if an authorized fleet file is actually supplied.
    path = root / ".collectors.key"
    with _KEY_LOCK:
        if not path.exists():
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            with os.fdopen(fd, "wb") as stream:
                stream.write(secrets.token_bytes(32))
        key = read_file(path)
        if len(key) != 32 or path.stat().st_mode & 0o077:
            raise ValueError("采集车清单的本地密钥或文件权限异常，请核对工作目录。")
        return key


def _collectors(file, root, namespace):
    raw = file.stream.read(1024**2 + 1)
    if file.extension != ".csv" or len(raw) > 1024**2:
        raise ValueError("境内采集车清单须为 1 MiB 以内的 UTF-8 CSV。")
    fields, records = csv_rows(raw, "采集车清单")
    if fields != ["vin", "domestic"] or len(records) > 10000:
        raise ValueError("采集车清单须含 vin,domestic 两列，最多 10000 行。")
    vehicles = set()
    unknown = 0
    for i, (vin, domestic) in enumerate(records, 1):
        vin, flag = vin.strip(), domestic.strip().lower()
        if not is_vin_format(vin) or flag not in {"yes", "no", "unknown"}:
            raise ValueError(
                f"采集车清单第 {i} 行需提供有效 VIN 和境内运行标记 yes、no 或 unknown。"
            )
        if flag == "yes":
            vehicles.add(vin.upper())
        unknown += int(flag == "unknown")
    key = hmac.digest(_key(root), namespace.encode(), "sha256")
    return {
        "namespace": sha(key),
        "members": sorted(hmac.digest(key, vin.encode(), "sha256").hex() for vin in vehicles),
        "rows": len(records),
        "unknown": unknown,
    }


def register(config, uploads, root, authority=None):
    """Accept declarations only. Counts and equality tokens are server-generated."""
    info = config.get("population", {})
    service = config["kind"] == "service"
    allowed = set() if authority else {"group"}
    if service:
        allowed.add("outbound")
    if not isinstance(info, dict) or info.keys() - allowed:
        raise ValueError("跨批统计仅接受范围编号和适用的出境登记。")
    group = info.get("group", 1)
    if type(group) is not int or not 0 <= group <= 999:
        raise ValueError("统计范围编号须为 1 至 999，0 仅用于隔离演练样例。")
    result = {"authority": authority} if authority else {"group": group}
    if "outbound" in info:
        value = info["outbound"]
        if value != "internal" and (not (day := _date(value)) or day > today()):
            raise ValueError("出境登记须为已核实的实际日期，不可填写未来日期。")
        result["outbound"] = value
    if uploads:
        if service or len(uploads) != 1 or root is None:
            raise ValueError("仅影像任务可附一份境内采集车辆清单。")
        # Only authorized tasks of the same enterprise, scope and scene share keys.
        namespace = (
            f"fleet:v2:{authority['org']}:{authority['scope']}:{config['scene']}"
            if authority
            else f"fleet:v1:{config['actor']}:{group}"
        )
        result["fleet"] = _collectors(uploads[0], root, namespace)
    return result


def public_scope(job):
    info = job.get("population", {})
    result = (
        {"authority": info["authority"]} if "authority" in info else {"group": info.get("group", 1)}
    )
    if info.get("exercise"):
        result["exercise"] = True
    if "outbound" in info:
        result["outbound"] = info["outbound"]
    if "fleet" in info:
        fleet = info["fleet"]
        result["fleet"] = {
            "rows": fleet["rows"],
            "unknown": fleet["unknown"],
            "vehicles": len(fleet["members"]),
        }
    return result
