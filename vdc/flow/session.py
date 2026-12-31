"""A transient, single-owner batch. Scanning and masking share one CPU lane."""

import shutil
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from secrets import token_urlsafe
from tempfile import TemporaryDirectory
from threading import Event, RLock, Thread
from time import monotonic

from ..files import file_digest
from . import outputs, selection
from .errors import FlowError

MIB = 1024 * 1024
LIMITS = {"csv": 8, "xlsx": 8, "json": 8, "txt": 8, "jpeg": 32, "jpg": 32, "png": 32, "mp4": 512}
TOTAL = 512 * MIB
VISUAL = {"png": "image", "jpg": "image", "jpeg": "image", "mp4": "video"}
BUSY = ("scanning", "tagging", "masking")
TIMEOUT = 45 * 60


class Gone(FlowError):
    pass


class Conflict(FlowError):
    pass


def upload(root, files, media):
    if not 1 <= len(files) <= 12:
        raise FlowError("请一次提交 1 至 12 个文件。")
    pending = []
    total = 0
    for i, (name, stream) in enumerate(files, 1):
        suffix = Path(name).suffix[1:].lower()
        if suffix not in LIMITS:
            raise FlowError(f"文件 {i} 的格式暂不支持。")
        if suffix in VISUAL and not media:
            raise FlowError("影像识别暂不可用，请移除图片和视频后重试。")
        dest = root / f"{i}.{suffix}"
        size = 0
        with dest.open("xb") as out:
            while chunk := stream.read(MIB):
                size += len(chunk)
                total += len(chunk)
                if size > LIMITS[suffix] * MIB or total > TOTAL:
                    raise FlowError(f"文件 {i} 超出单件限制或总量超过 512 MiB。")
                out.write(chunk)
        if size == 0:
            raise FlowError(f"文件 {i} 是空文件。")
        pending.append(
            {"file": i, "type": suffix, "kind": VISUAL.get(suffix, suffix), "bytes": size}
        )
    return pending


class Batch:
    def __init__(self, manager, files):
        self.manager = manager
        self.temp = TemporaryDirectory(prefix="batch-", dir=manager.root)
        self.root = Path(self.temp.name)
        try:
            self.files = upload(self.root, files, manager.media)
        except BaseException:
            self.temp.cleanup()
            raise
        self.key = token_urlsafe(32)
        self.lock = RLock()
        self.revision = 1
        self.stage = "scanning"
        self.error = ""
        self.position = {}
        self.raw = []
        self.plans = []
        self.inputs = []
        self.items = []
        self.report = {}
        self.changes = {}
        self.result = {}
        self.last = monotonic()
        self.stopped = Event()
        self.users = 0

    def status(self):
        with self.lock:
            data = {
                "stage": self.stage,
                "revision": self.revision,
                "error": self.error,
                "files": [dict(f) for f in self.files],
                "progress": self.position,
            }
            if self.stage in ("tags", "done"):
                data.update(items=self.items, report=self.report, result=self.result)
            return data

    def work(self, fn):
        try:
            fn()
        except Exception as exc:  # noqa: BLE001 - isolate file decoder failures
            # Decoder/parser errors may include original input, paths, or native traces.
            with self.lock:
                self.error = (
                    str(exc)
                    if isinstance(exc, FlowError)
                    else "处理未完成，请核对文件内容和格式后重试。"
                )
                self.stage = "tags" if self.stage == "masking" else "failed"
                self.last = monotonic()
        finally:
            with self.manager.lock:
                if self.stopped.is_set() and not self.users:
                    self.temp.cleanup()

    def path(self, f):
        return self.root / f"{f['file']}.{f['type']}"

    def progress(self, i, n=0):
        if self.stopped.is_set():
            raise Gone("已清空本批任务。")
        with self.lock:
            self.position = {"file": i, "frames": n}

    def scan(self):
        from . import records

        tables = []
        for entry in self.files:
            index = entry["file"]
            self.progress(index)
            source = self.path(entry)
            self.inputs.append(file_digest(source))
            visual = entry["kind"] in selection.VISUAL
            if visual:
                from . import media

                plan, items = media.scan(
                    source, self.manager.models, lambda n, pos=index: self.progress(pos, n)
                )
            else:
                plan, items = records.scan(source)
                tables.append(plan)
            if not items:
                raise FlowError(f"文件 {index} 中没有可处理的内容。")
            if len(self.raw) + len(items) > 1024:
                raise FlowError("本批字段与分组过多，请分批提交。")
            self.plans.append(plan)
            self.raw.extend({**item, "file": index, "kind": entry["kind"]} for item in items)
            with self.lock:
                entry.update(
                    items=len(items), rows=items[0]["facts"]["frames"] if visual else plan.rows
                )
        with self.lock:
            self.stage = "tagging"
        metrics = records.metrics(tables)
        for item in self.raw:
            item["metrics"] = metrics
        self.changes = {str(i): {} for i in range(len(self.raw))}
        report, items = selection.decide(self.raw, self.changes, {}, self.manager.opa)
        with self.lock:
            self.report, self.items = report, items
            self.stage = "tags"
            self.last = monotonic()

    def require(self, data, keys, stage="tags"):
        if (
            not isinstance(data, dict)
            or set(data) != keys | {"revision"}
            or type(data["revision"]) is not int
        ):
            raise FlowError("请求缺少有效版本或包含不支持的参数。")
        if self.stage != stage or data["revision"] != self.revision:
            raise Conflict("状态或标签版本已变化，请刷新后核对。")

    def edit(self, data, *, preview_only=False):
        with self.lock:
            self.require(data, {"edits", "facts"})
            if not isinstance(data["edits"], dict) or not isinstance(data["facts"], dict):
                raise FlowError("请检查修改字段。")
            changes = selection.patches(self.changes, data["edits"])
            selection.grading.validate(data["facts"])
            facts = self.report["facts"].copy()
            for key, value in data["facts"].items():
                if value is None:
                    facts.pop(key, None)
                else:
                    facts[key] = value
            report, items = selection.decide(
                self.raw, changes, facts, self.manager.opa, edits=data["edits"]
            )
            if preview_only:
                return {"report": report, "items": items}
            self.report, self.items, self.changes = report, items, changes
            self.error = ""
            self.revision += 1
            return self.status()

    def reopen(self, data):
        """Invalidate the complete result set before accepting further edits."""
        with self.lock:
            self.require(data, set(), "done")
            shutil.rmtree(self.output)
            self.result = {}
            self.files = [
                {k: v for k, v in f.items() if k not in ("output", "size")} for f in self.files
            ]
            self.stage = "tags"
            self.revision += 1
            return self.status()

    def start(self, data):
        with self.lock:
            self.require(data, set())
            if any(row["unresolved"] for row in self.items):
                raise FlowError("请为待确定项选择类别，或明确选择置空或替换。")
            if any(q["required"] and q["value"] is None for q in self.report["questions"]):
                raise FlowError("请先补充处理所需的条件。")
            self.revision += 1
            self.stage = "masking"
            self.error = ""
            self.position = {}
            self.manager.lane.submit(self.work, self.mask)
            return self.status()

    def mask(self):
        from . import records

        aliases = {}
        batches = []
        # A failed batch never exposes partial files; retries use a fresh directory.
        output = self.root / f"result-{self.revision}"
        output.mkdir(mode=0o700)
        ready = []
        try:
            for entry, plan, digest in zip(self.files, self.plans, self.inputs, strict=True):
                i = entry["file"]
                self.progress(i)
                if file_digest(self.path(entry)) != digest:
                    raise FlowError("原件发生变化，请清空后重新扫描。")
                visual = entry["kind"] in selection.VISUAL
                ext = "png" if entry["kind"] == "image" else entry["type"]
                target = output / f"{i:02d}-redacted.{ext}"
                choices = [item for item in self.items if item["file"] == i]
                if visual:
                    from . import media

                    media.apply(plan, choices, target, lambda n, pos=i: self.progress(pos, n))
                else:
                    records.apply(plan, choices, aliases, target)
                    batches.append((plan, choices, target))
                if not target.is_file() or target.is_symlink() or target.stat().st_size == 0:
                    raise FlowError(f"文件 {i} 未生成有效副本。")
                ready.append({**entry, "output": target.name, "size": target.stat().st_size})
            if batches:
                records.verify_outputs(batches)
            result = outputs.results(self.items, self.report, ready)
            (output / "tags.csv").write_bytes(outputs.tags_csv(self.items, self.report))
            (output / "summary.md").write_text(result["text"], encoding="utf-8")
            hashes = {p.name: file_digest(p) for p in output.iterdir() if p.is_file()}
        except BaseException:
            shutil.rmtree(output, ignore_errors=True)
            raise
        finally:
            aliases.clear()
        with self.lock:
            self.stamps = {name: (output / name).stat() for name in hashes}
            self.result, self.files, self.output, self.hashes = result, ready, output, hashes
            self.stage = "done"
            self.last = monotonic()

    def artifact(self, name, *, frame=False):
        with self.lock:
            if self.stage != "done" or name not in {
                "tags.csv",
                "summary.md",
                *(f["output"] for f in self.files),
            }:
                raise Conflict("尚无该项脱敏结果。")
            path = self.output / name
            stamp = path.stat()
            if (
                path.is_symlink()
                or stamp.st_ino != self.stamps[name].st_ino
                or stamp.st_dev != self.stamps[name].st_dev
                or stamp.st_size != self.stamps[name].st_size
                or stamp.st_ctime_ns != self.stamps[name].st_ctime_ns
                or stamp.st_mtime_ns != self.stamps[name].st_mtime_ns
                or (not frame and file_digest(path) != self.hashes[name])
            ):
                raise Conflict("副本已变化，请重新提交。")
            return path

    def preview(self, index, frame):
        with self.lock:
            if self.stage not in ("tags", "done") or not 1 <= index <= len(self.files):
                raise Conflict("当前步骤无法预览该文件。")
            entry = self.files[index - 1]
            if entry["kind"] not in selection.VISUAL:
                if self.stage != "done" or frame:
                    raise FlowError("仅可查看脱敏后的文本片段。")
                return {"text": outputs.excerpt(self.artifact(entry["output"]))}
            import base64

            from . import media

            facts = next(
                x["facts"] for x in self.items if x["file"] == index and x["original"] == "media"
            )
            if not 0 <= frame < facts["frames"]:
                raise FlowError("帧号超出范围。")
            if self.stage == "done":
                png = media.result_preview(self.artifact(entry["output"], frame=True), frame)
                boxes = []
            else:
                png, boxes = media.preview(self.plans[index - 1], frame)
            return {"png": base64.b64encode(png).decode("ascii"), "boxes": boxes}


class Sessions:
    """Each tab retains only its own random capability. No enumerable batch or path API."""

    def __init__(self, root, models, opa, media):
        self.root, self.models, self.opa, self.media = root, models, opa, media
        self.lock = RLock()
        self.jobs = {}
        self.lane = ThreadPoolExecutor(max_workers=1, thread_name_prefix="vdc-flow")
        self.stop = Event()
        self.janitor = Thread(target=self._reap, daemon=True)
        self.janitor.start()

    def _reap(self):
        while not self.stop.wait(60):
            self.expire()

    def expire(self):
        with self.lock:
            for job in list(self.jobs.values()):
                if not job.users and job.stage not in BUSY and monotonic() - job.last > TIMEOUT:
                    self.drop(job)

    def new(self, files):
        self.expire()
        with self.lock:
            if len(self.jobs) >= 4:
                raise Conflict("进行中的批次已达上限，请清空已完成的批次或稍后重试。")
            job = Batch(self, files)
            self.jobs[job.key] = job
            self.lane.submit(job.work, job.scan)
            return job

    @contextmanager
    def access(self, key):
        with self.lock:
            job = self.jobs.get(key)
            if job is None:
                raise Gone("本批已过期或会话不匹配，请重新提交。")
            job.users += 1
        try:
            yield job
        finally:
            with self.lock:
                job.users -= 1
                job.last = monotonic()
                if job.stopped.is_set() and not job.users and job.stage not in BUSY:
                    job.temp.cleanup()

    def drop(self, job):
        with self.lock:
            self.jobs.pop(job.key, None)
            job.stopped.set()
            if not job.users and job.stage not in BUSY:
                job.temp.cleanup()

    def close(self):
        self.stop.set()
        self.janitor.join()
        with self.lock:
            for job in list(self.jobs.values()):
                self.drop(job)
        self.lane.shutdown(wait=True)
