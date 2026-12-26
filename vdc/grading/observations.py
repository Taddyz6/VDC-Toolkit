"""Aggregate verified inputs. Never publish source values or infer missing scope."""

from collections import Counter
from datetime import date
from fractions import Fraction

from ..service.catalog import LABELS
from ..service.classify import is_vin_format
from ..service.schema import PRIVATE


def _category(key, label, count, unit, source):
    return {"key": key, "label": label, "count": count, "unit": unit, "source": source}


def _identity(value):
    """GB 11643 format, calendar and check character only. No identity verification."""
    value = value.upper()
    if len(value) != 18 or not value.isascii() or not value[:17].isdigit():
        return None
    try:
        date(int(value[6:10]), int(value[10:12]), int(value[12:14]))
    except ValueError:
        return None
    weights = (7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2)
    result = sum(int(ch) * w for ch, w in zip(value[:17], weights, strict=True))
    return value if "10X98765432"[result % 11] == value[-1] else None


def _subjects(data, mentions):
    # A note may refer to a different person. Neither a phone number nor the
    # number of vehicles provides an alternative key for incomplete records.
    if mentions["id_card"]:
        return None
    ids = set()
    for row in data.tables["orders"]:
        master = data.master[data.order_vehicles[row["order_id"]]]
        identity = _identity(row.get("id_card") or master.get("id_card", ""))
        if not identity or (master.get("id_card") and identity != _identity(master["id_card"])):
            return None
        ids.add(identity)
    for row in data.master.values():
        if any(row.get(k) for k in PRIVATE):
            if not (identity := _identity(row.get("id_card", ""))):
                return None
            ids.add(identity)
    return len(ids) or None


def service_profile(data, matches):
    """Count nonempty cells after business-key validation and logical order splitting."""
    cells = Counter(
        key
        for rows in data.tables.values()
        for row in rows
        for key, value in row.items()
        if value.strip()
    )
    mentions = Counter()
    marked = set()
    for match in matches:
        label = match["label"]
        if label in LABELS:
            mentions[label] += 1
            if label in PRIVATE:
                marked.add(match["row"])
    for n, row in enumerate(data.tables["orders"], 1):
        master = data.master[data.order_vehicles[row["order_id"]]]
        if any(row.get(k) or master.get(k) for k in PRIVATE):
            marked.add(n)
    categories = [
        _category(key, LABELS[key], cells[key], "格", "非空字段") for key in LABELS if cells[key]
    ]
    categories += [
        _category("note." + key, LABELS[key], mentions[key], "处", "备注片段")
        for key in LABELS
        if mentions[key]
    ]
    valid = sum(is_vin_format(key) for key in data.master)
    metrics = {
        "vehicles": len(data.master),
        "valid_vins": valid,
        "linked_vehicles": len(set(data.order_vehicles.values())),
        "orders": len(data.tables["orders"]),
        "linked_orders": len(marked),
        "faults": len(data.tables["faults"]),
        "personal_signals": bool(PRIVATE.intersection(cells.keys() | mentions.keys())),
        "distinct_ids": _subjects(data, mentions),
    }
    notes = [
        (
            f"车辆主表 {len(data.master):,} 条，{valid:,} 条符合 VIN 格式。"
            f"{metrics['orders']:,} 张工单关联 {metrics['linked_vehicles']:,} 台车和 {metrics['faults']:,} 条故障记录。"
        ),
        (
            f"{len(marked):,} 张工单在本行、关联车辆或备注中有个人信息线索。"
            "本机关联不能证明可结合其他出境信息识别个人。工单数、车辆数和联系电话数均不作为人数。"
        ),
    ]
    if valid < len(data.master):
        notes.append("部分车辆键与 VIN 格式不符，请核对来源定义。")
    return {"kind": "service", "categories": categories, "metrics": metrics, "notes": notes}


def media_profile(kind, assets, sums=None):
    """Decode counts are exact for this batch. They say nothing about its ancestry."""
    if kind not in {"image", "video"} or not assets or (kind == "video" and len(assets) != 1):
        raise ValueError("需提供已完整解码的同类影像。")
    frames = metadata = exif = 0
    channels = Counter()
    seconds = Fraction(0)
    for asset in assets:
        n, inventory = asset["frames"], asset["inventory"]
        if (
            type(n) is not int
            or n < 1
            or inventory["channels"].get(kind) != 1
            or (kind == "image" and (n != 1 or "fps" in asset))
        ):
            raise ValueError("影像类型或解码帧数不一致。")
        if kind == "video":
            try:
                rate = Fraction(asset.get("fps", ""))
            except (ValueError, TypeError, ZeroDivisionError):
                raise ValueError("缺少已核实的恒定帧率。") from None
            if rate <= 0:
                raise ValueError("视频帧率必须大于零。")
            seconds += n / rate
        channels.update(inventory["channels"])
        frames += n
        metadata += inventory.get("metadata_entries", 0)
        exif += int(inventory.get("exif_present", False))
    images = len(assets) if kind == "image" else 0
    metrics = {"frames": frames, "images": images, "seconds": str(seconds)}
    if images:
        categories = [_category(kind, "前视图片", images, "张", "逐张解码")]
        notes = [f"完整解码 {images:,} 张图片，按上传文件计数。"]
        if images > 1 and sums:
            digests = [v for k, v in sums.items() if k != "job.json"]
            if len(digests) != images:
                raise ValueError("图片数量与原件清单不一致。")
            if repeated := images - len(set(digests)):
                metrics["repeated_files"] = repeated
                notes.append(
                    f"有 {repeated} 张图片与其他文件内容完全相同，请核对重复来源和实际原图数量。"
                )
    else:
        metrics["fps"] = str(rate)
        categories = [_category(kind, "前视视频", frames, "帧", "逐帧解码")]
        notes = [
            (
                f"完整解码 {frames:,} 帧，恒定帧率 {rate} 帧/秒，本批时长约 {float(seconds):,.6f} 秒。"
                "视频帧不计作原始图片。"
            )
        ]
    for key, label in (
        ("audio", "音频"),
        ("subtitle", "字幕"),
        ("data", "数据流"),
        ("attachment", "附件"),
        ("other", "其他通道"),
    ):
        if channels[key]:
            categories.append(_category(key, label, channels[key], "路", "原件通道"))
    if metadata:
        categories.append(_category("metadata", "附加元数据", metadata, "项", "文件清单"))
    if exif:
        categories.append(_category("exif", "含 EXIF 的图片", exif, "张", "文件清单"))
    notes.append("本批数量仅说明上传规模。采集车累计数、源素材范围和地理信息属性以核实的证据为准。")
    return {"kind": kind, "categories": categories, "metrics": metrics, "notes": notes}


def batch_facts(profile):
    """Candidate values only. A separate, source-bound attestation is required."""
    values = profile["metrics"]
    if profile["kind"] == "service":
        count = values["distinct_ids"]
        return {"domestic_people": count} if count else {}
    if values.get("repeated_files"):
        return {}
    hours = Fraction(values["seconds"]) / 3600
    return {
        "source_images": values["images"],
        "source_real_hours": int(hours) if hours.denominator == 1 else float(hours),
    }
