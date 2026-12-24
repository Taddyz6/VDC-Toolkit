"""Inventory tracks exposed by local parsers without retaining metadata or payloads."""

from collections import Counter


def video_inventory(container):
    known = {"video", "audio", "subtitle", "attachment", "data"}
    return {
        "channels": dict(
            Counter(s.type if s.type in known else "other" for s in container.streams)
        ),
        "metadata_entries": len(container.metadata)
        + sum(len(s.metadata) for s in container.streams),
        "chapters": len(container.chapters() or ()),
    }


def coverage(job, assets, checks):
    items = {}
    for asset in assets:
        key = asset["asset_id"]
        source = asset["inventory"]
        result = checks[key]["inventory"]
        if result["channels"] != {asset["type"]: 1} or result.get("chapters"):
            raise ValueError("影像副本含有计划外通道或章节。")
        items[key] = {
            "input": source,
            "output": result,
            "excluded_channels": {
                name: n for name, n in source["channels"].items() if name != asset["type"]
            },
            "readback_frames": checks[key]["readback_frames"],
        }
    reviews = {
        "face_plate_misses": ("影像复核人", "在原件和副本间逐帧抽查未检出的目标和遮盖效果。"),
        "visible_text": ("影像复核人", "检查路牌、叠字、时间戳、坐标和其他可读文字。"),
        "scene_location": ("地理信息负责人", "检查场景可定位性及专项处理依据，核实适用范围。"),
        "source_coverage": ("采集负责人", "核对未分析的通道内容、元数据值及清单外附件。"),
        "maneuver": ("业务复核人", "核对变道过程、信号灯、车道线和时间顺序能否辨认。"),
    }
    return {
        "review_only": True,
        "retain": job.get("retain", []),
        "assets": items,
        "manual_review": {
            field: {
                "status": "not_automatically_checked"
                if field != "face_plate_misses"
                else "manual_confirmation_needed",
                "owner": owner,
                "question": question,
            }
            for field, (owner, question) in reviews.items()
        },
    }
