"""Read-only comparison of an immutable recorded decision and today's bundled rules."""

import re
from pathlib import Path

from .assessment import follow_up
from .files import parse_json, read_file, sha
from .grading.automatic import combine
from .policy import encode_facts, evaluate, rule_hash, valid_result
from .storage import transaction


def _history(db, task, digest):
    if digest is None:
        current = db.execute("SELECT manifest FROM current WHERE singleton=1").fetchone()
        if not current:
            raise ValueError("尚无完整候选版本。")
        digest = sha(current[0])
    if (
        not isinstance(digest, str)
        or not re.fullmatch("[a-f0-9]{64}", digest)
        or not db.execute(
            "SELECT 1 FROM attempts WHERE digest=? AND state='complete'", (digest,)
        ).fetchone()
    ):
        raise ValueError("请指定本任务曾成功处理的完整版本摘要。")
    folder = task / digest
    if folder.is_symlink() or not folder.is_dir():
        raise ValueError("历史记录目录无效。")
    raw = read_file(folder / "manifest.json")
    manifest = parse_json(raw)
    if sha(raw) != digest or manifest["context"]["job_id"] != task.name:
        raise ValueError("历史清单与登记版本不一致。")
    return digest, manifest


def _record(folder, manifest, stage, key):
    def extract(name):
        filename = f"{name}.{stage}.json"
        raw = read_file(folder / filename)
        if sha(raw) != manifest["artifacts"].get(filename):
            raise ValueError("历史事实或规则结论已变化，不能回放。")
        return parse_json(raw)

    snapshot = extract("facts")
    facts = snapshot["facts"]
    decision = extract("decision")["decision"]
    if decision != manifest[key] or (facts is None) != (decision is None):
        raise ValueError("历史事实与结论不配套。")
    if facts is not None:
        facts = [facts, *snapshot.get("additional", [])]
        for item in facts:
            encode_facts(item)
        if not valid_result(decision):
            raise ValueError("当前程序不支持此历史规则结论。")
    return facts, decision


def _diff(facts, recorded, opa):
    current = combine([evaluate(item, opa=opa) for item in facts])
    change = {
        "recorded": recorded,
        "current": current,
        "changed": current != recorded,
        "follow_up": follow_up(current),
    }
    for name in ("hits", "missing"):
        old, new = set(recorded[name]), set(current[name])
        change["added_" + name] = sorted(new - old)
        change["removed_" + name] = sorted(old - new)
    return change


def replay(task: Path, *, digest=None, opa="opa"):
    """Replay only checked aggregate snapshots, never job-supplied policy code."""
    with transaction(task) as db:
        digest, manifest = _history(db, task, digest)
        stages = {
            stage: _record(task / digest, manifest, stage, key)
            for stage, key in (("source", "rule_check"), ("candidate", "candidate_check"))
        }
    old_hash = manifest["rule_hash"]
    if all(facts is None for facts, _ in stages.values()) and old_hash is None:
        return {
            "state": "NEEDS_REVIEW",
            "digest": digest,
            "reason": "not_evaluated",
            "notice": "历史版本未执行规则核对，没有可回放的事实。",
        }
    if not old_hash or any(facts is None for facts, _ in stages.values()):
        raise ValueError("历史版本缺少规则摘要、事实或结论。")
    current_hash = rule_hash()
    results = {stage: _diff(facts, decision, opa) for stage, (facts, decision) in stages.items()}
    if current_hash != rule_hash():
        raise ValueError("回放期间规则已变化，请重新核对。")
    changed = old_hash != current_hash or any(r["changed"] for r in results.values())
    return {
        "state": "NEEDS_REVIEW" if changed else "MATCH",
        "digest": digest,
        "recorded_rule": old_hash,
        "current_rule": current_hash,
        "rule_changed": old_hash != current_hash,
        **results,
        "notice": "仅对比同一组历史事实的两次判断，不更新原记录或授权状态。",
    }
