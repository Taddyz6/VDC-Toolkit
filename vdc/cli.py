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

    local = commands.add_parser("local", help="在本机提交数据、扫描、打标签和脱敏")
    local.add_argument("--review", action="store_true", help="单独启动旧版复核与评测工作台")
    local.add_argument("--port", type=int, default=8765)
    local.add_argument("--open", action="store_true", help="启动成功后打开本机浏览器")
    local.add_argument("--root", type=Path, default=Path("work/workbench"))
    local.add_argument("--roster", type=Path, help="本机账号名册 JSON 文件，按三个角色分组")
    local.add_argument("--models", type=Path, default=DEFAULT_DIR)
    local.add_argument("--fixtures", type=Path, default=Path(".tools/fixtures"))
    local.add_argument("--opa", default="opa")

    demo = commands.add_parser("demo", help="生成三张合成表并运行，目录必须不存在")
    demo.add_argument("directory", type=Path)
    demo.add_argument("--vehicles", type=int, default=3)
    demo.add_argument(
        "--minimal", action="store_true", help="只保留复现必需的列，不输出车型、备注和故障代号"
    )

    inspect = commands.add_parser("inspect", help="只读检查三张表的字段、类别和拟处理动作")
    inspect.add_argument("job", type=Path)
    inspect.add_argument(
        "--notes", action="store_true", help="检查备注，列出命中规则、位置和待复核行，不打印原文"
    )
    bench = commands.add_parser("benchmark", help="运行合成字段或备注识别的固定回归")
    bench.add_argument(
        "--notes", action="store_true", help="比较两套备注规则的结果、位置和转复核情况"
    )

    commands.add_parser("catalog", help="查看工单字段词典、歧义项、默认动作与输出用途")
    commands.add_parser("labs", help="检查内置合成点云、行程和多传感器容器")
    models = commands.add_parser("models", help="核对本地影像模型，显式指定 --fetch 才会联网下载")
    models.add_argument("--fetch", action="store_true")
    trial = commands.add_parser("media-demo", help="用指定公开素材生成含真值的合成短片并评测")
    trial.add_argument("directory", type=Path)
    trial.add_argument("--fixtures", type=Path, required=True)
    trial.add_argument(
        "--suite",
        choices=("baseline", "stress", "variation", "plates"),
        default="baseline",
        help="基准、压力、变体或车牌专项合成短片",
    )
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
        sub.add_argument(
            "--detail", action="store_true", help="增加小目标、低对比度和方向性模糊检测"
        )
        sub.add_argument(
            "--bridge",
            type=int,
            choices=range(7),
            default=0,
            help="跨帧辅助遮盖的最长断检帧数，默认 0，补框仍须复核",
        )

    grade = commands.add_parser("grade", help="离线核对一个或多个场景的分级依据，需本地 OPA")
    grades = grade.add_mutually_exclusive_group(required=True)
    grades.add_argument("facts", type=Path, nargs="?", help="已核实的单项事实或多组场景台账")
    grades.add_argument(
        "--catalog", action="store_true", help="查看场景、数据项、条件和补证词典，无需 OPA"
    )
    grades.add_argument("--example", action="store_true", help="核对两组内置合成事实")
    grade.add_argument(
        "--explain", action="store_true", help="逐条展示适用条件、命中依据和人工补证要求"
    )
    replay = commands.add_parser(
        "replay", help="用当前随包规则回放历史事实，对比命中和缺项，不更新原结论"
    )
    replay.add_argument("task", type=Path)
    replay.add_argument("--digest", help="曾成功处理的完整版本摘要，默认取当前版本")
    count = commands.add_parser("tally", help="只读核算境内采集车辆，按主表跨批次去重")
    source = count.add_mutually_exclusive_group(required=True)
    source.add_argument("ledger", type=Path, nargs="?", help="采集台账清单")
    source.add_argument("--example", action="store_true", help="运行两批各六万条的模拟台账")
    count.add_argument("--evaluate", action="store_true", help="将去重数交给 OPA 核对")
    for sub in (grade, run, count, replay):
        sub.add_argument("--opa", default="opa", help="受信任的本地 OPA 可执行文件路径")

    verify = commands.add_parser("verify", help="校验源文件、候选版本和复核状态")
    compare = commands.add_parser(
        "reconcile", help="核对工单申请、批准、处理证据和实际输出，不作签批"
    )
    compare.add_argument("task", type=Path, help="工作区下的任务目录")
    compare.add_argument(
        "--page", action="store_true", help="在任务的 previews 目录生成不含原值的离线核对页"
    )
    target = compare.add_mutually_exclusive_group()
    target.add_argument("--scope", type=Path, help="只试算另一份范围，不替换当前批准记录")
    target.add_argument("--release", type=Path, help="检查已导出的本地目录，需同时提供接收方代号")
    preview = commands.add_parser("preview", help="生成受限的逐帧离线复核页，可手工补框")
    preview.add_argument("--asset-id", help="影像编号，多份影像时必填")
    preview.add_argument("--start", type=int, default=0, help="起始帧号，从 0 计")
    preview.add_argument("--frames", type=int, default=48, help="本页帧数，默认 48，最多 300")
    preview.add_argument("--truth", type=Path, help="可选的完整评测标注，定位实际未遮全的目标")
    preview.add_argument(
        "--include-original", action="store_true", help="同时嵌入原始画面，文件须按原件保护"
    )
    revise = commands.add_parser("revise", help="合并复核页的补框清单，生成新任务清单草稿")
    review = commands.add_parser("review", help="记录一次人工复核意见")
    export = commands.add_parser("export", help="将已复核版本写到独立的新目录")
    for sub in (verify, review, export, preview, revise):
        sub.add_argument("task", type=Path, help="工作区下的任务目录")
    revise.add_argument("changes", nargs="+", type=Path, help="一个或多个补框 JSON")
    revise.add_argument("--to", type=Path, required=True, help="与原任务清单同目录的新文件")
    for sub in (review, export):
        sub.add_argument("--digest", required=True, help="所核对版本的完整摘要")
    review.add_argument("--role", choices=workflow.ROLES, required=True)
    review.add_argument("--by", required=True, help="复核人员代号，本地记录不验证身份")
    review.add_argument("--decision", choices=("approve", "reject"), required=True)
    export.add_argument("--to", type=Path, required=True)
    for sub in (export, compare):
        sub.add_argument("--recipient", help="核对声明的接收方代号，不验证身份")
    return cmd


def execute(args: argparse.Namespace) -> dict:
    if args.command == "catalog":
        from .service.catalog import dictionary

        return dictionary()
    if args.command == "media-demo":
        try:
            from .media.demo import demo
        except ImportError:
            raise ValueError("请先安装影像可选依赖。") from None
        return demo(
            args.directory,
            args.fixtures,
            args.models,
            suite=args.suite,
            bridge=args.bridge,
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
        return inspect_job(args.job, notes=args.notes)
    if args.command == "benchmark":
        if args.notes:
            from .service.note_benchmark import benchmark_notes

            return benchmark_notes()
        return benchmark()
    if args.command == "demo":
        if args.directory.exists() or args.directory.is_symlink():
            raise ValueError("演示目录已存在，请提供新目录。")
        generate(args.directory / "input", args.vehicles, minimal=args.minimal)
        return workflow.run(args.directory / "input/job.json", args.directory / "work")
    if args.command == "run":
        return workflow.run(
            args.job,
            args.work_dir,
            opa=args.opa,
            models=args.models,
            bridge=args.bridge,
            face_score=args.face_score,
            plate_score=args.plate_score,
            detail=args.detail,
        )
    if args.command == "grade":
        from .grading import cases

        if args.catalog:
            return cases.catalog()
        data = cases.example() if args.example else parse_json(read_file(args.facts))
        if "cases" in data:
            return cases.grade(data, opa=args.opa)
        return evaluate(data, opa=args.opa, explain=args.explain)
    if args.command == "replay":
        from .rule_history import replay

        return replay(args.task, digest=args.digest, opa=args.opa)
    if args.command == "review":
        return workflow.review(args.task, args.digest, args.role, args.by, args.decision)
    if args.command == "reconcile":
        return workflow.reconcile(
            args.task,
            scope=args.scope,
            release=args.release,
            recipient=args.recipient,
            page=args.page,
        )
    if args.command == "preview":
        from .review import preview

        return preview(
            args.task,
            asset_id=args.asset_id,
            start=args.start,
            frames=args.frames,
            include_original=args.include_original,
            truth=args.truth,
        )
    if args.command == "revise":
        from .review import revise

        return revise(args.task, args.changes, args.to)
    if args.command == "export":
        return workflow.export(args.task, args.digest, args.to, recipient=args.recipient)
    return workflow.verify(args.task)


def main(argv=None) -> int:
    args = parser().parse_args(argv)
    try:
        if args.command == "local":
            try:
                if args.review:
                    from .workbench.server import serve
                else:
                    if args.roster:
                        raise ValueError("账号名册属于原工作台，请使用 local --review --roster。")
                    from .flow.server import serve
            except ImportError:
                print("本地工作台需要 vdc-toolkit[web] 可选组件。", file=sys.stderr)
                return 2
            return serve(args)
        result = execute(args)
    except (OSError, sqlite3.Error, UnicodeError, KeyError, TypeError):
        print("操作已暂停，请核对文件、权限、编码和本地状态库。", file=sys.stderr)
        return 2
    except ValueError as exc:
        print(f"操作已暂停。{exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 3 if result.get("state") == "NEEDS_REVIEW" else 0
