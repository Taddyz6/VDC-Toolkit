"""Loopback-only four-step application, independent of the optional review service."""

import hmac
import json
import os
import re
import secrets
import shutil
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore

from werkzeug.exceptions import HTTPException
from werkzeug.serving import WSGIRequestHandler, make_server
from werkzeug.wrappers import Request, Response
from werkzeug.wsgi import wrap_file

from ..appearance import decorate, stylesheet
from ..files import parse_json
from ..media.models import prepare
from .errors import FlowError
from .grading import GRADES, SCENES
from .selection import ACTIONS, CONFIDENCE, LABELS
from .session import LIMITS, MIB, TOTAL, Conflict, Gone, Sessions

ALLOWED = "127.0.0.1"
STATIC = Path(__file__).parent / "static"
ASSETS = {
    "/": ("index.html", "text/html"),
    "/tool.css": ("tool.css", "text/css"),
    **{
        f"/{module}.js": (f"{module}.js", "text/javascript")
        for module in ("tool", "preview", "view")
    },
}


def reply(data, status=200):
    body = json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return Response(body, status=status, mimetype="application/json")


def error(status, detail):
    return reply({"error": detail}, status)


class QuietHandler(WSGIRequestHandler):
    timeout = 90

    def log(self, *args, **kwargs):
        # Request paths and filenames can contain sensitive data.
        pass


class LocalRequest(Request):
    max_content_length = TOTAL + MIB
    max_form_memory_size = 256 * 1024
    max_form_parts = 12


class Tool:
    def __init__(self, root, models, opa):
        self.secret = secrets.token_hex(32)
        self.slots = BoundedSemaphore(3)
        media = all(find_spec(dep) is not None for dep in ("av", "numpy", "cv2", "PIL"))
        if media:
            try:
                prepare(models, fetch=False)
            except (OSError, ValueError):
                media = False
        engine = shutil.which(opa) if opa else None
        self.options = {
            "labels": LABELS,
            "actions": ACTIONS,
            "grades": GRADES,
            "confidence": CONFIDENCE,
            "scenes": SCENES,
            "limits": LIMITS,
            "media": media,
            "rules": bool(engine),
            "xlsx": all(find_spec(dep) is not None for dep in ("openpyxl", "defusedxml")),
        }
        self.sessions = Sessions(root, models, engine, media)

    def close(self):
        self.sessions.close()

    def asset(self, path):
        filename, mime = ASSETS[path]
        content = (STATIC / filename).read_text("utf-8")
        if path == "/":
            content = decorate(content).replace("__VDC_TOKEN__", self.secret)
        if mime == "text/css":
            content = stylesheet() + content
        return Response(content, mimetype=mime)

    def submit(self, req):
        if req.mimetype != "multipart/form-data" or req.form or set(req.files) != {"files"}:
            raise FlowError("请上传待扫描的文件。")
        files = [(v.filename or "", v.stream) for v in req.files.getlist("files")]
        job = self.sessions.new(files)
        return reply({"key": job.key}, 202)

    def api(self, req):
        path, method = req.path, req.method
        if path == "/api/options" and method == "GET":
            return reply(self.options)
        if path == "/api/submit" and method == "POST":
            return self.submit(req)
        with self.sessions.access(req.headers.get("X-Batch", "")) as job:
            if path == "/api/batch":
                if method == "GET":
                    return reply(job.status())
                if method == "DELETE":
                    self.sessions.drop(job)
                    return reply({"cleared": True})
            if (
                path in ("/api/tag", "/api/suggest", "/api/mask", "/api/reopen")
                and method == "POST"
            ):
                if req.mimetype != "application/json":
                    raise FlowError("请以 JSON 提交标签版本。")
                req.max_content_length = 128 * 1024
                try:
                    payload = parse_json(req.get_data(cache=False))
                except ValueError:
                    raise FlowError("标签请求格式不正确。") from None
                if path == "/api/reopen":
                    return reply(job.reopen(payload))
                if path != "/api/mask":
                    return reply(job.edit(payload, preview_only=path == "/api/suggest"))
                return reply(job.start(payload), 202)
            if method == "GET":
                preview = re.fullmatch(r"/api/preview/([1-9][0-9]?)/([0-9]{1,5})", path)
                if preview:
                    return reply(job.preview(*map(int, preview.groups())))
                name = path.removeprefix("/api/result/")
                if path.startswith("/api/result/") and re.fullmatch(r"[0-9a-z.-]{1,30}", name):
                    target = job.artifact(name)
                    fh = target.open("rb")
                    response = Response(
                        wrap_file(req.environ, fh),
                        mimetype="application/octet-stream",
                        direct_passthrough=True,
                    )
                    response.headers["Content-Disposition"] = f'attachment; filename="{name}"'
                    response.content_length = os.fstat(fh.fileno()).st_size
                    return response
        return error(404, "没有该操作。")

    def dispatch(self, req):
        host = req.environ.get("HTTP_HOST", "")
        port = req.environ["SERVER_PORT"]
        if (
            req.remote_addr != ALLOWED
            or host not in (f"{ALLOWED}:{port}", f"localhost:{port}")
            or req.headers.get("Origin") not in (None, f"http://{host}")
            or req.query_string
        ):
            return error(403, "请求来源无效。")
        if req.path in ASSETS and req.method == "GET":
            return self.asset(req.path)
        token = req.headers.get("X-VDC-Token", "")
        if not token.isascii() or not hmac.compare_digest(self.secret, token):
            return error(403, "会话已失效，请刷新页面。")
        if not self.slots.acquire(timeout=5):
            return error(503, "服务繁忙，请稍后重试。")
        try:
            return self.api(req)
        finally:
            self.slots.release()

    @LocalRequest.application
    def __call__(self, req):
        try:
            response = self.dispatch(req)
        except FlowError as exc:
            code = 404 if isinstance(exc, Gone) else 409 if isinstance(exc, Conflict) else 400
            response = error(code, str(exc))
        except HTTPException as exc:
            response = error(exc.code or 400, "请求格式不正确或上传内容超出限制。")
        except Exception:  # noqa: BLE001 - never return native traces or input values
            response = error(500, "操作未完成，请稍后重试。")
        response.headers.update(
            {
                "Cache-Control": "private, no-store",
                "X-Content-Type-Options": "nosniff",
                "Cross-Origin-Resource-Policy": "same-origin",
                "Referrer-Policy": "no-referrer",
                "Content-Security-Policy": (
                    "default-src 'none'; script-src 'self'; style-src 'self'; "
                    "img-src 'self' data:; connect-src 'self'; base-uri 'none'; "
                    "frame-ancestors 'none'; form-action 'none'"
                ),
            }
        )
        return response


def serve(args):
    if not 1024 <= args.port <= 65535:
        raise ValueError("服务端口需在 1024 至 65535 之间。")
    os.umask(0o077)
    args.root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if args.root.is_symlink():
        raise ValueError("工作目录不能是符号链接。")
    with TemporaryDirectory(prefix=".flow-", dir=args.root) as folder:
        app = Tool(Path(folder), args.models, args.opa)
        try:
            with make_server(
                ALLOWED, args.port, app, threaded=True, request_handler=QuietHandler
            ) as server:
                url = f"http://{ALLOWED}:{args.port}/"
                print("汽车数据智能脱敏  " + url, flush=True)
                print("批次空闲 45 分钟后自动清除，请在退出前下载结果。", flush=True)
                if args.open:
                    import webbrowser

                    webbrowser.open(url)
                try:
                    server.serve_forever()
                except KeyboardInterrupt:
                    pass
        finally:
            app.close()
    return 0
