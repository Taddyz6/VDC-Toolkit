"""Allowlisted, source-free v1 task projection, after engine verification."""

import re

from ..policy import valid_result

SCHEMA = "vdc.task-summary.v1"
VERSION = "0.6.3"
DIGEST = re.compile(r"[0-9a-f]{64}")
MEDIA = {
    "test_picture": "image",
    "camera_picture": "image",
    "test_video": "video",
    "camera_video": "video",
}
MEDIA_COUNTS = (
    "assets",
    "frames",
    "face",
    "plate",
    "masks",
    "possible_residuals",
    "gap_hints",
    "assisted",
    "manual",
)
CUES = (
    "plate_edge_review",
    "repeated_pattern",
    "possible_residual",
    "gap",
    "assisted_gap",
    "count_drop",
    "no_mask",
    "oversized_proposal",
)
HOLDS = {
    "适用地区需另行核实": "JURISDICTION_CHECK",
    "断检提示或跨帧补框待确认": "GAP_CHECK",
    "副本疑似残留": "RESIDUAL_CHECK",
    "原件规则命中或待补证": "SOURCE_RULE",
    "副本规则命中或待补证": "CANDIDATE_RULE",
}


def _count(n):
    if type(n) is not int or not 0 <= n < 2**53:
        raise ValueError("Invalid count")
    return n


def _decision(rule):
    if rule is None:
        return None
    if not valid_result(rule):
        raise ValueError("Invalid rule")
    return {key: rule[key] for key in ("state", "hits", "missing")}


def _cues(stats, total):
    # The number of raw detections differs from the number of flagged frames.
    # The range excerpts in review_index may be truncated. Use frames instead.
    frames = dict.fromkeys(CUES, 0)
    for per_asset in stats["review_index"].values():
        for code, entry in per_asset.items():
            frames[code] += _count(entry["frames"])
            if frames[code] > total:
                raise ValueError("Invalid cue total")
    return frames


def project(record, manifest):
    if manifest["kind"] == "media":
        kind = MEDIA[manifest["context"]["item"]]
        keys = MEDIA_COUNTS
        if record["review_only"] is not True:
            raise ValueError("Invalid media scope")
    elif manifest["kind"] == "service":
        kind = "service"
        keys = ("vehicles", "orders", "faults")
    else:
        raise ValueError("Unsupported task")
    counts = {key: _count(record["counts"][key]) for key in keys}
    cues = {} if kind == "service" else _cues(manifest["stats"], counts["frames"])
    roles = ("business", "compliance")
    reviews = record["reviews"]
    if not reviews.keys() <= set(roles) or any(
        value not in ("approve", "reject") for value in reviews.values()
    ):
        raise ValueError("Unexpected review")
    if (
        record["state"] not in ("HOLD", "REVIEW", "REJECTED", "REVIEWED")
        or type(record["review_only"]) is not bool
        or not DIGEST.fullmatch(record["digest"])
    ):
        raise ValueError("Invalid revision")
    return {
        "schema": SCHEMA,
        "ok": True,
        "kind": kind,
        "revision": record["digest"],
        "state": record["state"],
        "review_only": record["review_only"],
        "reviews": {role: reviews.get(role, "pending") for role in roles},
        "counts": counts,
        "cues": cues,
        "rules": {
            "source": _decision(record["rule_check"]),
            "candidate": _decision(record["candidate_check"]),
        },
        "holds": [HOLDS[reason] for reason in record["holds"]],
    }
