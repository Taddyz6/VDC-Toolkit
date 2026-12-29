"""One fixed, isolated evaluator process per run. Never loads user code."""

import json
import os
import platform
import sys
import time
from pathlib import Path

from .. import __version__
from ..files import file_digest, sha
from ..policy import rule_hash
from .datasets import Sample, compact
from .score import rule_score, text_score

METRIC_VERSION = "vdc.score.1"
PROFILES = {
    "text": {
        "reference": "固定列名 · 基础文本",
        "extended": "多证据分类 · 扩展文本",
        "context": "多证据分类 · 上下文识别",
        "dialogue": "多证据分类 · 对话增强",
        "current": "多证据分类 · 对话增强 2",
    },
    "structured": {"reference": "代号映射 · 原粒度", "current": "代号映射 · 泛化及低频抑制"},
    "grading": {"current": "本机 OPA · 逐条件核对"},
    "image": {"reference": "基础检测", "current": "细节增强"},
    "video": {"reference": "逐帧检测", "current": "细节增强 · 缺帧补遮"},
}
UNITS = {"text": "样本", "structured": "工单", "grading": "条件", "image": "张", "video": "帧"}


def fingerprint(kind):
    base = Path(__file__).resolve().parents[1]
    dirs = {
        "text": ["service"],
        "structured": ["service", "grading"],
        "image": ["media"],
        "video": ["media"],
        "grading": ["grading"],
    }[kind]
    paths = [base / name for name in ("files.py", "workflow.py")]
    for directory in dirs:
        paths.extend((base / directory).glob("*.py"))
    if kind == "grading":
        paths.append(base / "policy.py")
    return sha(compact({str(p.relative_to(base)): file_digest(p) for p in paths}))


def _cpu():
    try:
        import resource

        usage = resource.getrusage(resource.RUSAGE_CHILDREN)
        children = usage.ru_utime + usage.ru_stime
    except ImportError:
        usage = os.times()
        children = usage.children_user + usage.children_system
    return time.process_time() + children


def execute(sample, profile, root, progress, *, models, fixtures, opa):
    kind = sample.kind
    if profile not in PROFILES[kind]:
        raise ValueError("该数据类型不支持所选评测策略。")
    current = profile == "current"
    opts = {
        "toolkit": __version__,
        "source": fingerprint(kind),
        "metric_version": METRIC_VERSION,
        "profile": profile,
        "profile_name": PROFILES[kind][profile],
        "system": platform.system(),
        "arch": platform.machine(),
        "python": platform.python_version(),
        "logical_cpus": os.cpu_count(),
    }
    if kind == "grading":
        opts["policy"] = rule_hash()
    if kind in ("image", "video"):
        from .media import media_score
    if kind == "structured":
        from .structured import score_tables
    start = time.perf_counter()
    cpu_start = _cpu()
    if kind == "text":
        score = text_score(sample.records, profile, progress)
    elif kind == "structured":
        score = score_tables(sample, current, root, progress)
    elif kind == "grading":
        score = rule_score(sample.records, opa, progress)
    else:
        score = media_score(sample, current, root, progress, models, fixtures)
    elapsed = time.perf_counter() - start
    cpu = max(0, _cpu() - cpu_start)
    work = sample.total * (2 if kind == "structured" else 1)
    speed = {
        "units": work,
        "unit": UNITS[kind],
        "wall_s": round(elapsed, 6),
        "cpu_s": round(cpu, 6),
        "cpu_ms": round(cpu * 1000 / work, 4),
        "throughput": round(work / elapsed, 4),
    }
    if fingerprint(kind) != opts["source"] or kind == "grading" and rule_hash() != opts["policy"]:
        raise ValueError("评测期间程序或规则发生变化，请重试。")
    return {
        **score.result(),
        "speed": speed,
        "version": opts,
        "input_digest": score.details.get("inputs", sample.digest),
        "digest": sample.digest,
    }


def main(root):
    cfg = json.loads((root / "settings.json").read_bytes())
    sample = Sample(
        cfg["kind"], json.loads((root / "set.json").read_bytes()), (root / "media.bin").read_bytes()
    )
    if sample.digest != cfg["digest"]:
        raise ValueError("测试集内容已变化。")
    last = -1

    def progress(done):
        nonlocal last
        position = min(100, 100 * done // sample.total)
        if position > last:
            print(position, flush=True)
            last = position

    result = execute(
        sample,
        cfg["profile"],
        root,
        progress,
        models=Path(cfg["models"]),
        fixtures=Path(cfg["fixtures"]),
        opa=cfg["opa"],
    )
    (root / "result.json").write_bytes(compact(result))


if __name__ == "__main__":
    os.umask(0o077)
    try:
        main(Path(sys.argv[1]))
    except (ValueError, ImportError, OSError) as exc:
        # Only fixed, non-identifying diagnostics cross the worker boundary.
        code = "dependency" if isinstance(exc, ImportError) else "validation"
        if "OPA" in str(exc):
            code = "opa"
        elif "素材" in str(exc) or "模型" in str(exc):
            code = "media"
        print(code, flush=True)
        raise SystemExit(2) from None
