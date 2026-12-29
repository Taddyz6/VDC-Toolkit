"""Materialize a small verified review window. No browser-supplied filenames."""

from pathlib import Path
from tempfile import TemporaryDirectory

from ..files import TABLES, as_json, csv_rows, hashes, read_file, read_job, sha
from ..grading import confirmed
from ..grading.automatic import batch_digest, batch_offer
from ..grading.task import PIXELS, SEPARATE, service_scope
from ..policy import encode_facts
from ..review.pages import _attach, _records
from ..review.revision import identity, publish_file, revise, snapshot
from ..revisions import review_log, session, verify_current
from ..service.preflight import load_job_tables, note_corrections
from ..service.schema import OPTIONAL_OUTPUT, PRIVATE
from ..storage import read_snapshot
from .coverage import check_receipt
from .fields import matches_declaration, vin_column
from .records import check_for
from .summary import project


def fingerprint(path):
    return sha(as_json(hashes(read_job(path)[1])))


def plan_seal(stamp, plan):
    return sha(as_json({"sources": stamp, "plan": plan}))


def receipt_matches(meta):
    """Keep original positions and declarations unchanged when a new plan is issued."""
    receipt = meta.get("receipt", [])
    submitted = meta["events"][0]
    initial = submitted.get("receipt_digest")
    if initial is not None and initial != sha(as_json(receipt)):
        return False
    # Older submissions have no separate digest but still carry the approved plan.
    return not meta["plan"] or meta["plan"].get("receipt", []) == receipt


def questions(summary, grading):
    """Share cumulative scope facts. Never share a copy-specific inference or measurement."""
    fields = {}
    for channel in ("source", "candidate"):
        if channel not in grading:
            continue
        basis = grading[channel]
        for q in (q for item in [basis, *basis.get("additional", [])] for q in item["questions"]):
            q = q.copy()
            skip = q.pop("skip", [[]])
            field = q["field"]
            key = channel + "." + field if field in SEPARATE else field
            item = fields.setdefault(
                key, {**q, "key": key, "channels": [], "pixel": field in PIXELS}
            )
            if field == "scene_item_review" and summary["kind"] == "service":
                item["type"] = "scope"
            if field in PIXELS:
                for measurement in basis.get("observations", ()):
                    if measurement["field"] == field and measurement["value"] is not None:
                        item["minimum"] = measurement["value"]
            item["channels"].append(channel)
            for alternatives in skip:
                options = []
                for entry in alternatives:
                    option = entry.copy()
                    name = option.pop("field")
                    option["key"] = channel + "." + name if name in SEPARATE else name
                    options.append(option)
                item.setdefault("unless", []).append(options)
    return list(fields.values())


def _comparison(stats, kind, plan):
    if kind == "service":
        tables = stats["tables"]
        matched = all(
            tables[t]["actual"] == plan["outputs"][t]
            and tables[t]["actual_rows"]
            == tables[t]["planned_rows"]
            == (plan["linked"] if t == "vehicles" else plan["counts"][t])
            for t in TABLES
        )
        matched &= all(stats["utility"][k] == "passed" for k in ("projection", "known_residuals"))
        return {
            "matched": matched,
            "tables": tables,
            "utility": stats["utility"],
            "replacements": stats["replacements"],
        }
    channels = stats["channel_review"]
    assets = channels["assets"]
    matched = (
        plan["outputs"] == channels["retain"]
        and len(assets) == len(plan["assets"])
        and stats["counts"]["frames"] == plan["counts"]["frames"]
        and all(
            assets[item["id"]]["input"] == item["inventory"]
            and assets[item["id"]]["output"]["channels"] == {kind: 1}
            and assets[item["id"]]["readback_frames"] == item["frames"]
            for item in plan["assets"]
        )
    )
    return {
        "matched": matched,
        "channels": channels,
        "flags": stats["review_index"],
        "bridge": stats.get("bridge", 0),
    }


def _check_receipts(db, state, meta):
    """Reject out-of-band decisions, even if the engine state label still matches."""
    assigned = meta["handlers"]
    current = meta["generation"]
    decisions = [
        e for e in meta["events"] if e["generation"] == current and e["event"] == "decision"
    ]
    ledger = review_log(db, state["digest"])
    column = vin_column(meta["plan"])
    if (
        state["digest"] != meta["revision"]
        or assigned != meta["events"][0].get("assigned")
        or assigned != meta["plan"].get("handlers")
        or meta["actor"] != assigned["applicant"]
        or not receipt_matches(meta)
        or meta["seal"] != plan_seal(meta["stamp"], meta["plan"])
        or not any(
            e["event"] == "confirmed"
            and e["generation"] == current
            and e.get("seal") == meta["seal"]
            and e["actor"] == assigned["business"]
            and matches_declaration(column, e)
            for e in meta["events"]
        )
        or [e["role"] for e in decisions] != ["business", "compliance"][: len(decisions)]
        or any(
            e["actor"] != assigned[e["role"]] or e["revision"] != meta["revision"]
            for e in decisions
        )
        or sorted((e["role"], e["actor"], e["decision"]) for e in decisions)
        != sorted((e["role"], e["by"], e["decision"]) for e in ledger)
    ):
        raise ValueError("本轮经办人、确认范围或审批记录与当前版本不一致。")
    for event in decisions:
        check_receipt(meta, event, check_for({**meta, "state": event["role"].upper()}))


def verified(task, meta, *, historical=False):
    reader = read_snapshot if historical else session
    with reader(task) as db:
        state, manifest = verify_current(task, db)
        _check_receipts(db, state, meta)
        summary = project(state, manifest)
        if (
            not summary["review_only"]
            or summary["kind"] != meta["kind"]
            or sha(as_json(manifest["sources"])) != meta["stamp"]
            or manifest["rule_hash"] != meta["plan"].get("rule_hash")
        ):
            raise ValueError("任务与已确认的输入或候选版本不一致。")
        evidence = _comparison(manifest["stats"], summary["kind"], meta["plan"])
        if not evidence["matched"]:
            raise ValueError("范围与回读结果不一致，已暂停复核。")
        grading = manifest.get("grading", {})
        if bool(meta["rules"]) != bool(grading):
            raise ValueError("本次分级依据不完整，请重新核对。")
        prompts = questions(summary, grading)
        profile = manifest.get("classification")
        offer = None
        if profile:
            if profile != meta["plan"].get("classification"):
                raise ValueError("自动分类结果与已核实的预检证据不一致。")
            offer = batch_offer(profile, prompts)
            calculated = {c["field"] for c in grading["source"].get("calculations", [])}
            if offer and calculated.intersection(offer["fields"]):
                offer = None
        return {
            "summary": summary,
            "evidence": evidence,
            "grading": grading,
            "questions": prompts,
            **({"batch_offer": offer} if offer else {}),
        }


def _rows(folder, path, table, start, original):
    if table not in TABLES:
        raise ValueError("请选择工单、故障或车辆表。")
    fields, rows = csv_rows(
        read_file(folder / "candidate" / (table + ".csv")), table, allow_empty=table == "faults"
    )
    if start and start >= len(rows):
        raise ValueError("行号超出当前表。")
    stop = min(start + 20, len(rows))
    result = {"fields": fields, "rows": rows[start:stop], "start": start, "total": len(rows)}
    if original:
        job, sources = read_job(path)
        data = load_job_tables(sources, job)
        source = data.tables[table]
        if table == "vehicles":
            used = set(data.order_vehicles.values())
            source = [r for r in source if r["vin"] in used]
        if len(source) != len(rows):
            raise ValueError("原表与副本行数不匹配。")
        result["source"] = source[start:stop]
    return result


def preview(task, path, meta, args):
    kind, rev = meta["kind"], meta["revision"]
    start, original = args.get("start", 0), args.get("original", False)
    field = "table" if kind == "service" else "asset"
    if (
        type(start) is not int
        or start < 0
        or type(original) is not bool
        or args.keys() - {field, "start", "original"}
    ):
        raise ValueError("预览参数不正确。")
    with session(task) as db:
        if kind == "service":
            state, _ = verify_current(task, db)
        else:
            state, _, path, assets = snapshot(task, db)
        _check_receipts(db, state, meta)
        if state["digest"] != rev or not state["review_only"]:
            raise ValueError("候选已更新，请刷新后重新查看。")
        folder = task / rev
        if kind == "service":
            result = _rows(folder, path, args.get(field), start, original)
        else:
            key = args.get(field)
            if not isinstance(key, str) or key not in assets or start >= assets[key]["frames"]:
                raise ValueError("影像编号或帧序号超出范围。")
            asset = assets[key]
            frames = _records(folder, key, start, min(start + 24, asset["frames"]))
            source = read_job(path)[1][key] if original else None
            if kind == "video":
                from .video import attach_video

                attach_video(folder, asset, frames, source)
            else:
                size = _attach(
                    folder / "candidate" / asset["output"], asset, frames, "candidate", 0
                )
                if original:
                    _attach(source, asset, frames, "source", size)
            result = {"frames": list(frames.values()), "total": asset["frames"], "start": start}
        verify_current(task, db, repeat=True)
        return {**result, "revision": rev}


def supplement(task, job, args, prompts, offer=None, history=None):
    if "refresh_history" in args:
        if (
            args.keys() != {"refresh_history"}
            or not history
            or not history.get("changed")
            or args["refresh_history"] != history["token"]
            or "auto_grade" not in job
        ):
            raise ValueError("只可对发生变化的统计范围重新核对。")
        # Start a new version without the affected confirmations. Keep all
        # independent, manually supplied evidence and the old signed bundle.
        mode = job["auto_grade"]
        mode.pop("batch_digest", None)
        for key in history["changed"]:
            mode.get("history", {}).pop(key, None)
        return
    allowed = {q["key"]: q for q in prompts if q["type"]}
    facts = args.get("facts")
    if (
        not isinstance(facts, dict)
        or (not facts and "use_batch" not in args and "use_history" not in args)
        or facts.keys() - allowed.keys()
        or any(v is None or (type(v) in (float, int) and v >= 2**53) for v in facts.values())
    ):
        raise ValueError("仅可补充当前缺失的台账事实，不能覆盖实测结果。")
    pixels = any(allowed[key]["pixel"] for key in facts)
    expected = {"facts", "pixels_confirmed"} if pixels else {"facts"}
    if "use_batch" in args:
        if args["use_batch"] is not True or not offer or facts.keys() & set(offer["fields"]):
            raise ValueError("本批统计范围无法确认，或与已填写的事实冲突。")
        expected.add("use_batch")
    if "use_history" in args:
        claim = args["use_history"]
        if (
            "use_batch" in args
            or not history
            or "auto_grade" not in job
            or not isinstance(claim, dict)
            or claim.keys() != {"token", "choices"}
            or claim["token"] != history["token"]
            or not isinstance(claim["choices"], dict)
            or facts.keys() & claim["choices"].keys()
            or claim["choices"].keys() - allowed.keys()
        ):
            raise ValueError("跨批口径、申请范围或补证内容冲突，请重新核对。")
        expected.add("use_history")
    if args.keys() != expected or (pixels and args["pixels_confirmed"] is not True):
        raise ValueError("像素补证须单独确认真实目标、原始尺度和完整核查范围。")
    original = job.setdefault("rule_facts", {})
    supplied = {}
    for key, value in facts.items():
        question = allowed[key]
        if question["type"] == "scope":
            original.update(service_scope(value))
            continue
        field = question["field"]
        encode_facts({field: value})
        if "minimum" in question and value < question["minimum"]:
            raise ValueError("补证值不能低于原始尺度的实测目标框短边。")
        if key.startswith("candidate."):
            supplied[field] = value
        else:
            original[field] = value
            job.get("rule_evidence", {}).pop(field, None)
    if supplied or "use_batch" in args or "use_history" in args:
        with session(task) as db:
            _, manifest = verify_current(task, db)
    if "use_history" in args:
        confirmed.confirm(job, manifest["sources"], history, args["use_history"]["choices"])
    if "use_batch" in args:
        job["auto_grade"]["batch_digest"] = batch_digest(
            job["job_id"], manifest["sources"], manifest["classification"]
        )
    if supplied:
        previous = job.get("copy_review", {}).get("facts", {})
        job["copy_review"] = {
            "digest": sha(as_json(manifest["outputs"])),
            "facts": {**previous, **supplied},
        }


def correct_note(job, sources, args):
    if args.keys() != {"row", "start", "end", "label"}:
        raise ValueError("请指定工单行号、区间和类别。")
    orders = load_job_tables(sources, job).tables["orders"]
    n = args["row"]
    if type(n) is not int or not 1 <= n <= len(orders) or "note" in job["internal"]["omit"]:
        raise ValueError("该记录不含可补标的备注。")
    note = orders[n - 1]["note"]
    edits = job.setdefault("corrections", [])
    edits.append({**args, "source_sha256": sha(note.encode())})
    note_corrections(orders, edits)


def amend(
    task: Path, meta, path: Path, dest: Path, action, args, prompts, offer=None, history=None
):
    if fingerprint(path) != meta["stamp"]:
        raise ValueError("输入已变化，不能沿用当前版本。")
    job, sources = read_job(path)
    if action == "narrow":
        omit = args.get("omit")
        old = set(job["internal"]["omit"])
        if (
            args.keys() != {"omit"}
            or not isinstance(omit, list)
            or not omit
            or not all(k in OPTIONAL_OUTPUT.values() for k in omit)
            or len(set(omit)) != len(omit)
            or old.intersection(omit)
        ):
            raise ValueError("只能移除本版仍保留的车型、备注或故障代号。")
        job["internal"]["omit"] = sorted(old.union(omit))
        if "model" in omit and "strategy" in job["internal"]:
            job["internal"]["strategy"].pop("model_min", None)
            if not job["internal"]["strategy"]:
                del job["internal"]["strategy"]
        # Automatic grading still needs all labels on the unmodified original.
        if "note" in omit and "auto_grade" not in job:
            job.pop("corrections", None)
    elif action == "supplement":
        supplement(task, job, args, prompts, offer, history)
    elif meta["kind"] == "service":
        correct_note(job, sources, args)
        # Recheck any shortcut based on one identifier per person. A separate
        # declaration for the whole processing scope still covers the same uploads.
        if "auto_grade" in job and args["label"] in PRIVATE:
            job["auto_grade"].pop("batch_digest", None)
            job["auto_grade"].pop("history", None)
    else:
        key, edits = args.get("asset"), args.get("edits")
        if (
            args.keys() != {"asset", "edits"}
            or not isinstance(key, str)
            or not isinstance(edits, list)
            or not 1 <= len(edits) <= 100
        ):
            raise ValueError("每次请提交一个影像的 1 至 100 个补框。")
        with session(task) as db:
            state, _, _, assets = snapshot(task, db)
            if state["digest"] != meta["revision"] or key not in assets:
                raise ValueError("影像或版本不匹配。")
            payload = {**identity(task, state, assets[key]), "corrections": edits}
        with TemporaryDirectory(dir=dest.parent) as tmp:
            change = Path(tmp) / "edits.json"
            change.write_bytes(as_json(payload))
            revise(task, [change], dest)
        return
    if action != "supplement" and "copy_review" in job:
        job["copy_review"] = {}
    publish_file(dest, as_json(job))
