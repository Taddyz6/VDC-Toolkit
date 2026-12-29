"""Loopback-only WSGI application. No debug endpoints, directory serving or cloud clients."""

import hmac
import json
import os
import re
import secrets
import shutil
from importlib.util import find_spec
from pathlib import Path
from threading import BoundedSemaphore

from werkzeug.exceptions import HTTPException
from werkzeug.serving import WSGIRequestHandler, make_server
from werkzeug.wrappers import Request, Response

from .. import __version__
from ..appearance import decorate, stylesheet
from ..files import parse_json
from ..grading import cases
from ..grading.task import SERVICE_ITEMS
from ..media.models import prepare
from .access import Denied, Hidden, Roster
from .board import Board
from .intake import ITEMS, MAX_UPLOAD, MIB, FieldClarification, Upload, inspect_fields, route_upload
from .login import Logins, Unauthorized
from .records import KEY, SCALE_KEY, Conflict, inbox_key
from .samples import example
from .scale_review import ACTIONS as SCALE_ACTIONS
from .task_remediation import CATEGORIES
from .worker import safe_issue

STATIC = Path(__file__).with_name("static")
ASSETS = {
    "/": ("index.html", "text/html"),
    "/static/style.css": ("style.css", "text/css"),
    "/static/shell.css": ("shell.css", "text/css"),
    "/static/app.js": ("app.js", "text/javascript"),
    "/static/evaluation.js": ("evaluation.js", "text/javascript"),
    "/static/evaluation-results.js": ("evaluation-results.js", "text/javascript"),
    "/static/evaluation.css": ("evaluation.css", "text/css"),
    "/static/navigation.js": ("navigation.js", "text/javascript"),
    "/static/ui.js": ("ui.js", "text/javascript"),
    "/static/intake.js": ("intake.js", "text/javascript"),
    "/static/fields.js": ("fields.js", "text/javascript"),
    "/static/grading.js": ("grading.js", "text/javascript"),
    "/static/facts.js": ("facts.js", "text/javascript"),
    "/static/alerts.js": ("alerts.js", "text/javascript"),
    "/static/scale.js": ("scale.js", "text/javascript"),
    "/static/scale-sources.js": ("scale-sources.js", "text/javascript"),
    "/static/scale-comparison.js": ("scale-comparison.js", "text/javascript"),
    "/static/task-scale.js": ("task-scale.js", "text/javascript"),
    "/static/task-impact.js": ("task-impact.js", "text/javascript"),
    "/static/task-remediation.js": ("task-remediation.js", "text/javascript"),
    "/static/remediation-report.js": ("remediation-report.js", "text/javascript"),
    "/static/audit.js": ("audit.js", "text/javascript"),
    "/static/organization.js": ("organization.js", "text/javascript"),
    "/static/history.js": ("history.js", "text/javascript"),
    "/static/evidence.js": ("evidence.js", "text/javascript"),
    "/static/workflow.js": ("workflow.js", "text/javascript"),
    "/static/review.js": ("review.js", "text/javascript"),
    "/static/inspection.js": ("inspection.js", "text/javascript"),
}
ACTIONS = {
    "impact",
    "scope",
    "review",
    "cancel",
    "retry",
    "archive",
    "report",
    "preview",
    "correct",
    "narrow",
    "supplement",
    "purge",
}
SAMPLE_TYPES = {"csv": "text/csv", "png": "image/png", "mp4": "video/mp4"}
ALLOWED = "127.0.0.1"


def reply(data, status=200):
    body = json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return Response(body, status=status, mimetype="application/json")


def error(status, detail):
    return reply({"error": detail}, status)


class LocalRequest(Request):
    max_content_length = MAX_UPLOAD + 2 * MIB
    max_form_memory_size = 256 * 1024
    max_form_parts = 54


class Web:
    def __init__(self, board, fixtures):
        self.board, self.fixtures = board, fixtures
        self.logins = Logins(board.roster)
        self.secret = secrets.token_hex(32)
        self.slots = BoundedSemaphore(2)
        self.status = self.capabilities()

    def capabilities(self):
        media = all(find_spec(name) is not None for name in ("numpy", "PIL", "cv2", "av"))
        if media:
            try:
                prepare(self.board.worker.models, fetch=False)
            except (OSError, ValueError):
                media = False
        return {
            "local": True,
            "version": __version__,
            "remediation_categories": CATEGORIES,
            "media": media,
            "examples": media
            and all((self.fixtures / key).is_file() for key in ("astro.png", "cplate.png")),
            "rules": bool(shutil.which(self.board.worker.opa)),
        }

    def _local(self, req):
        host = req.environ.get("HTTP_HOST", "")
        port = req.environ["SERVER_PORT"]
        origin = req.headers.get("Origin")
        return (
            req.remote_addr == ALLOWED
            and host in (f"{ALLOWED}:{port}", f"localhost:{port}")
            and (origin is None or origin == f"http://{host}")
        )

    def _upload(self, req, user):
        self._require_applicant(user)
        fields_only = req.path == "/api/fields"
        if fields_only:
            req.max_content_length = 26 * MIB
            req.max_form_parts = 4
        if req.mimetype != "multipart/form-data":
            return error(415, "请使用文件上传表单。")
        options = req.form.getlist("config")
        if (
            len(options) != 1
            or set(req.form) != {"config"}
            or len(options[0]) > (48 * 1024 if fields_only else 128 * 1024)
        ):
            return error(400, "任务申请信息不完整或重复。")
        config = parse_json(options[0].encode("utf-8"))
        uploads = [Upload(k, f.filename or "", f.stream) for k, f in req.files.items(multi=True)]
        if fields_only:
            return reply(inspect_fields(config, uploads))
        route_upload(config, uploads)
        config.setdefault("rules", self.status["rules"])
        parent = config.pop("parent", None)
        if config.get("rules") and not self.status["rules"]:
            return error(400, "未检测到本机 OPA，不能执行规则核对。")
        if config.get("kind") in ("image", "video") and not self.status["media"]:
            return error(400, "请核对本机影像组件和两份离线权重。")
        try:
            task = self.board.submit(config, uploads, parent=parent, user=user)
        except FieldClarification as inquiry:
            return reply({"field_review": inquiry.profile})
        return reply(task, 202)

    def _require_applicant(self, user):
        if self.board.roster.identity(user)["role"] != "applicant":
            raise Denied

    def _scale_audit(self, req, user):
        if req.path == "/api/scale-audit":
            if req.method != "GET":
                return error(405, "历史预警仅支持查询。")
            if len(req.query_string) > 2048 or any(len(v) != 1 for _, v in req.args.lists()):
                return error(400, "查询条件重复或过长。")
            return reply(self.board.scale_audit(user, req.args.to_dict()))
        if req.method != "POST":
            return error(405, "请确认后再生成预警复核报告。")
        if req.query_string:
            return error(400, "请仅提交已核对的查询条件。")
        if req.mimetype != "application/json":
            return error(415, "请使用 JSON 提交本次操作。")
        req.max_content_length = 4096
        return reply(self.board.audit_report(user, parse_json(req.get_data(cache=False))))

    def _api(self, req):
        path, method = req.path, req.method
        if path == "/api/login" and method == "POST":
            if req.mimetype != "application/json":
                return error(415, "请提交本机登录码。")
            req.max_content_length = 4096
            data = parse_json(req.get_data(cache=False))
            return reply({"session": self.logins.enter(data)})
        session = req.headers.get("X-VDC-Session", "")
        user = self.logins.resolve(session)
        if path == "/api/evaluation" or path.startswith("/api/evaluation/"):
            from .evaluation_api import dispatch

            return dispatch(self, req, user)
        if path in ("/api/scale-audit", "/api/scale-audit/report"):
            return self._scale_audit(req, user)
        if path == "/api/alerts":
            if method != "GET":
                return error(405, "累计规模预警仅支持查看。")
            if req.query_string:
                return error(400, "预警范围由当前账号的授权决定，不接受查询参数。")
            return reply(self.board.alerts(user))
        if path == "/api/grading":
            if method == "GET":
                return reply(
                    {
                        **cases.catalog(),
                        "example": cases.example()["cases"],
                        "service_items": SERVICE_ITEMS,
                        "media_items": ITEMS,
                    }
                )
            if method != "POST":
                return error(405, "请选择查看条件或提交汇总核对。")
            if req.mimetype != "application/json":
                return error(415, "请使用 JSON 提交汇总事实。")
            if not self.status["rules"]:
                return error(503, "未检测到本机 OPA，不能执行自动分级。")
            req.max_content_length = 128 * 1024
            data = parse_json(req.get_data(cache=False))
            result = cases.grade(data, opa=self.board.worker.opa)
            return reply({**result, "markdown": cases.export(result)})
        if path == "/api/logout" and method == "POST":
            self.logins.leave(session)
            return reply({"signed_out": True})
        if method == "GET":
            if path == "/api/status":
                return reply(self.status | self.board.roster.profile(user))
            if path == "/api/tasks":
                if req.query_string:
                    keys = req.args.getlist("current")
                    after = req.args.getlist("after") or ["0"]
                    if (
                        set(req.args) - {"current", "after"}
                        or len(keys) != 1
                        or not inbox_key(keys[0])
                        or len(after) != 1
                        or not re.fullmatch("[0-9]{1,15}", after[0])
                    ):
                        return error(400, "请核对待办刷新参数。")
                    return reply(self.board.updates(user, keys[0], int(after[0])))
                return reply({"tasks": self.board.tasks(user)})
            if match := re.fullmatch(r"/api/sample/(service|image|video|orders-a|orders-b)", path):
                self._require_applicant(user)
                ext, blob = example(match[1], self.fixtures)
                response = Response(blob, mimetype=SAMPLE_TYPES[ext])
                response.headers["Content-Disposition"] = f'attachment; filename="example.{ext}"'
                return response
        if path in ("/api/tasks", "/api/fields") and method == "POST":
            return self._upload(req, user)
        match = re.fullmatch(
            r"/api/tasks/(" + KEY.pattern + "|" + SCALE_KEY.pattern + r")(?:/([a-z]+))?", path
        )
        if match:
            key, action = match.groups()
            scale = SCALE_KEY.fullmatch(key)
            if (scale or action in ("report", "impact")) and req.query_string:
                return error(400, "预警办理范围由当前账号决定。")
            if not action and method == "GET":
                return reply(self.board.detail(key, user))
            if action in (
                SCALE_ACTIONS | {"report", "sources", "comparison"} if scale else ACTIONS
            ):
                if method != "POST":
                    return error(405, "需要明确提交操作。")
                if req.mimetype != "application/json":
                    return error(415, "请使用 JSON 提交本次操作。")
                req.max_content_length = (
                    4
                    if action in ("report", "sources", "comparison")
                    else 192
                    if scale or action == "impact"
                    else 64
                ) * 1024
                data = parse_json(req.get_data(cache=False))
                return reply(self.board.action(key, action, data, user=user))
        return error(404, "没有这个本地接口。")

    def dispatch(self, req):
        if not self._local(req):
            return error(403, "此工作台只接受同源本机请求。")
        if req.path in ASSETS and req.method == "GET":
            name, mime = ASSETS[req.path]
            text = (STATIC / name).read_text("utf-8")
            if name == "index.html":
                text = decorate(text).replace("__VDC_TOKEN__", self.secret)
            elif name == "style.css":
                text = stylesheet() + text
            return Response(text, mimetype=mime)
        token = req.headers.get("X-VDC-Token", "")
        if not token.isascii() or not hmac.compare_digest(token, self.secret):
            return error(403, "本地会话已变化，请刷新页面。")
        if (
            req.path in ("/api/tasks", "/api/status")
            and req.method == "GET"
            and not req.query_string
        ):
            return self._api(req)
        if not self.slots.acquire(timeout=10):
            return error(503, "本机正在处理其他文件，请稍后重试。")
        try:
            return self._api(req)
        finally:
            self.slots.release()

    @LocalRequest.application
    def __call__(self, req):
        try:
            response = self.dispatch(req)
        except Conflict as exc:
            response = error(409, str(exc))
        except Unauthorized:
            response = error(401, "登录码或会话已失效，请从本机角色入口重新登录。")
        except Hidden as exc:
            response = error(404, str(exc))
        except Denied as exc:
            response = error(403, str(exc))
        except HTTPException as exc:
            response = error(exc.code or 400, "上传内容过大或请求格式不正确。")
        except ValueError as exc:
            response = error(400, safe_issue(exc))
        except Exception:  # noqa: BLE001 - don't serve SQL, file paths or raw input on error
            response = error(500, "本机操作未完成，请检查可用空间、依赖和任务状态。")
        response.headers.update(
            {
                "Cache-Control": "private, no-store, max-age=0",
                "Referrer-Policy": "no-referrer",
                "X-Content-Type-Options": "nosniff",
                "X-Frame-Options": "DENY",
                "Cross-Origin-Resource-Policy": "same-origin",
                "Content-Security-Policy": (
                    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
                    "connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'"
                ),
            }
        )
        return response


class QuietHandler(WSGIRequestHandler):
    timeout = 90

    def log(self, *args, **kwargs):
        # Never log user-controlled names, actor codes or request paths.
        pass


def serve(args):
    if not 1024 <= args.port <= 65535:
        raise ValueError("本地端口需在 1024 至 65535 之间。")
    os.umask(0o077)
    board = Board(args.root, models=args.models, opa=args.opa, roster=Roster.load(args.roster))
    try:
        app = Web(board, args.fixtures)
        with (
            make_server(
                ALLOWED,
                args.port,
                app,
                threaded=True,
                request_handler=QuietHandler,
            ) as server,
            app.logins.launcher(board.root, args.port) as page,
        ):
            print(f"本地复核工作台  http://{ALLOWED}:{args.port}/", flush=True)
            print(f"本机角色入口（含登录码，请勿分享）  {page}", flush=True)
            missing = board.missing_assignments()
            if missing:
                print(
                    f"有 {missing} 项历史任务缺少人员指派或与名册不符。请核对原名册，未自动改派。",
                    flush=True,
                )
            print("仅本机内审，按 Ctrl+C 停止。正在处理的任务将请求取消。", flush=True)
            if args.open:
                import webbrowser

                webbrowser.open(page.resolve().as_uri())
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
    finally:
        board.close()
    return 0
