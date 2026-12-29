"""Same-origin, compliance-only evaluation endpoints. No raw sample read routes."""

from pathlib import Path

from ..evaluation.datasets import MAX_JSON, MAX_MEDIA, media_set, template, text_set
from ..files import parse_json
from .evaluations import principal


def _register(req, center, owner):
    if req.mimetype != "multipart/form-data":
        raise ValueError("请使用测试集导入表单。")
    req.max_content_length = MAX_JSON + MAX_MEDIA + 32768
    req.max_form_parts = 3
    if (
        set(req.form) != {"config"}
        or len(req.form.getlist("config")) != 1
        or len(req.form["config"]) > 2048
        or set(req.files) not in ({"labels"}, {"labels", "media"})
        or any(len(req.files.getlist(k)) != 1 for k in req.files)
    ):
        raise ValueError("请提交一份标注文件，影像评测须另附一份对应的源文件。")
    cfg = parse_json(req.form["config"].encode())
    if cfg.keys() != {"name", "revision", "source", "authorized"} or cfg["authorized"] is not True:
        raise ValueError("请先确认样本已获本机评测授权。")
    raw = req.files["labels"].stream.read(MAX_JSON + 1)
    if "media" in req.files:
        media = req.files["media"]
        sample = media_set(
            raw, media.stream.read(MAX_MEDIA + 1), Path(media.filename or "").suffix.lower()
        )
    else:
        sample = text_set(raw)
    return center.register(owner, cfg["name"], cfg["revision"], cfg["source"], sample)


def dispatch(web, req, user):
    from .server import error, reply

    owner = principal(web.board.roster, user)
    if req.query_string:
        return error(400, "请通过本机表单选择测试集与评测记录。")
    action = req.path.removeprefix("/api/evaluation").removeprefix("/")
    center = web.board.evaluation_center(web.fixtures)
    if req.method == "GET":
        if action == "template":
            return reply(parse_json(template()))
        if not action:
            return reply(center.catalog(owner))
        return error(405, "评测操作需要提交表单。")
    if req.method != "POST":
        return error(405, "评测操作仅支持查看和提交。")
    if action == "import":
        return reply(_register(req, center, owner), 201)
    if req.mimetype != "application/json":
        return error(415, "请通过评测中心提交请求。")
    req.max_content_length = 4096
    data = parse_json(req.get_data(cache=False))
    if action == "run" and data.keys() == {"set", "profile"}:
        return reply(center.start(owner, data["set"], data["profile"], status=web.status), 202)
    if action == "cancel" and data.keys() == {"run"}:
        return reply(center.cancel(owner, data["run"]))
    if action == "discard" and data.keys() == {"run", "confirm"} and data["confirm"] is True:
        return reply(center.discard(owner, data["run"]))
    if (
        action == "manage"
        and data.keys() == {"set", "action", "confirm"}
        and data["confirm"] is True
    ):
        return reply(center.manage(owner, data["set"], data["action"]))
    if (
        action in ("view", "failures")
        and "run" in data
        and not data.keys() - {"run", "base", "filters"}
    ):
        return reply(
            center.view(
                owner,
                data["run"],
                base=data.get("base"),
                filters=data.get("filters", {}) if action == "failures" else None,
            )
        )
    return error(400, "请检查评测记录编号和操作。")
