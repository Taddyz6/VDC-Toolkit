"""Local CLI. Diagnostics are intentionally free of original field values."""

import argparse
import json
import sqlite3
import sys
from pathlib import Path

from . import __version__, workflow
from .files import parse_json, read_file
from .ledger import example, tally
from .media.models import DEFAULT_DIR, prepare
from .policy import evaluate
from .service.benchmark import benchmark
from .service.demo import generate
from .service.preflight import inspect_job


def parser() -> argparse.ArgumentParser:
    cmd = argparse.ArgumentParser(prog="vdc", description="汽车数据离线检查、工单假名化与影像遮盖")
    cmd.add_argument("--version", action="version", version=__version__)
    commands = cmd.add_subparsers(dest="command", required=True)

    demo = commands.add_parser("demo", help="生成三张合成表并运行，目录必须不存在")
    demo.add_argument("directory", type=Path)
    demo.add_argument("--vehicles", type=int, default=3)

    inspect = commands.add_parser("inspect", help="只读检查三张表的字段、类别和拟处理动作")
    inspect.add_argument("job", type=Path)
    commands.add_parser("benchmark", help="用固定合成字段比较精确列名匹配和联合识别")

    commands.add_parser("labs", help="检查内置合成点云、行程和多传感器容器")
    models = commands.add_parser("models", help="核对本地影像模型，显式指定 --fetch 才会联网下载")
    models.add_argument("--fetch", action="store_true")
    trial = commands.add_parser("media-demo", help="用指定公开素材生成含真值的合成短片并评测")
    trial.add_argument("directory", type=Path)
    trial.add_argument("--fixtures", type=Path, required=True)
    metrics = commands.add_parser("media-metrics", help="对照逐帧真值核对检出和遮盖")
    metrics.add_argument("folder", type=Path)
    metrics.add_argument("truth", type=Path)
    run = commands.add_parser("run", help="按任务清单处理工单或前视影像，生成待复核版本")
    run.add_argument("job", type=Path)
    run.add_argument("--work-dir", type=Path, required=True)
    for sub in (models, run, trial):
        sub.add_argument("--models", type=Path, default=DEFAULT_DIR, help="本地 ONNX 模型目录")
    for sub in (run, trial):
        sub.add_argument("--face-score", type=float, default=0.65, help="人脸检测阈值，默认 0.65")
        sub.add_argument("--plate-score", type=float, default=0.5, help="车牌检测阈值，默认 0.50")
        sub.add_argument("--detail", action="store_true", help="对大画面额外执行重叠分块检测")

    grade = commands.add_parser("grade", help="离线核对一组规则事实，需已安装 OPA")
    grade.add_argument("facts", type=Path)
    count = commands.add_parser("tally", help="只读核算境内采集车辆，按主表跨批次去重")
    source = count.add_mutually_exclusive_group(required=True)
    source.add_argument("ledger", type=Path, nargs="?", help="采集台账清单")
    source.add_argument("--example", action="store_true", help="运行两批各六万条的模拟台账")
    count.add_argument("--evaluate", action="store_true", help="将去重数交给 OPA 核对")
    for sub in (grade, run, count):
        sub.add_argument("--opa", default="opa", help="受信任的本地 OPA 可执行文件路径")

    verify = commands.add_parser("verify", help="校验源文件、候选版本和复核状态")
    review = commands.add_parser("review", help="记录一次人工复核意见")
    export = commands.add_parser("export", help="将已复核版本写到独立的新目录")
    for sub in (verify, review, export):
        sub.add_argument("task", type=Path, help="工作区下的任务目录")
    for sub in (review, export):
        sub.add_argument("--digest", required=True, help="所核对版本的完整摘要")
    review.add_argument("--role", choices=workflow.ROLES, required=True)
    review.add_argument("--by", required=True, help="复核人员代号，本地记录不验证身份")
    review.add_argument("--decision", choices=("approve", "reject"), required=True)
    export.add_argument("--to", type=Path, required=True)
    return cmd


def execute(args: argparse.Namespace) -> dict:
    if args.command == "media-demo":
        try:
            from .media.demo import demo
        except ImportError:
            raise ValueError("请先安装影像可选依赖。") from None
        return demo(
            args.directory,
            args.fixtures,
            args.models,
            face_score=args.face_score,
            plate_score=args.plate_score,
            detail=args.detail,
        )
    if args.command == "models":
        return prepare(args.models, fetch=args.fetch)
    if args.command == "labs":
        from .labs.checks import run_checks

        return run_checks()
    if args.command == "media-metrics":
        from .media.metrics import evaluate as metrics

        return metrics(args.folder, args.truth)
    if args.command == "tally":
        if args.example:
            return example(with_policy=args.evaluate, opa=args.opa)
        return tally(args.ledger, with_policy=args.evaluate, opa=args.opa)
    if args.command == "inspect":
        return inspect_job(args.job)
    if args.command == "benchmark":
        return benchmark()
    if args.command == "demo":
        if args.directory.exists() or args.directory.is_symlink():
            raise ValueError("演示目录已存在，请提供新目录。")
        generate(args.directory / "input", args.vehicles)
        return workflow.run(args.directory / "input/job.json", args.directory / "work")
    if args.command == "run":
        return workflow.run(
            args.job,
            args.work_dir,
            opa=args.opa,
            models=args.models,
            face_score=args.face_score,
            plate_score=args.plate_score,
            detail=args.detail,
        )
    if args.command == "grade":
        return evaluate(parse_json(read_file(args.facts)), opa=args.opa)
    if args.command == "review":
        return workflow.review(args.task, args.digest, args.role, args.by, args.decision)
    if args.command == "export":
        return workflow.export(args.task, args.digest, args.to)
    return workflow.verify(args.task)


def main(argv=None) -> int:
    args = parser().parse_args(argv)
    try:
        result = execute(args)
    except (OSError, sqlite3.Error, UnicodeError, KeyError, TypeError):
        print("操作已暂停，请核对文件、权限、编码和本地状态库。", file=sys.stderr)
        return 2
    except ValueError as exc:
        print(f"操作已暂停。{exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 3 if result.get("state") == "NEEDS_REVIEW" else 0
