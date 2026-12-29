"""Optional browser regression against an ephemeral loopback service and synthetic inputs."""

import os
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

from werkzeug.serving import make_server

from vdc.media.models import DEFAULT_DIR
from vdc.service.demo import generate
from vdc.workbench.access import Roster
from vdc.workbench.board import Board
from vdc.workbench.samples import example
from vdc.workbench.server import ALLOWED, QuietHandler, Web


def main():
    options = {"--evaluation", "--navigation", "--impact", "--enterprise"}
    if sys.argv[1:] and (len(sys.argv) != 2 or sys.argv[1] not in options):
        raise SystemExit(
            "Expected --evaluation, --navigation, --impact, --enterprise, or no option"
        )
    scenario = sys.argv[1][2:] if sys.argv[1:] else "personal"
    fixtures = Path(os.environ.get("VDC_FIXTURES", ".tools/fixtures"))
    models = Path(os.environ.get("VDC_MODEL_DIR", DEFAULT_DIR))
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        generate(root / "tables")
        roster = (
            Roster.load(
                Path(__file__).resolve().parents[2] / "docs" / "enterprise-roster.example.json"
            )
            if scenario == "enterprise"
            else Roster(
                {
                    "applicant": ["apply01", "apply02"],
                    "business": ["biz01", "biz02"],
                    "compliance": ["audit01", "audit02"],
                }
            )
        )
        if scenario in {"impact", "navigation"}:
            from vdc.files import parse_json

            from .impact_demo import prepare

            cfg = parse_json(
                (
                    Path(__file__).resolve().parents[2] / "docs" / "enterprise-roster.example.json"
                ).read_bytes()
            )
            cfg["enterprise"]["scopes"]["joint"]["limits"]["domestic_people"] = 2
            board = prepare(root / "tasks", cfg)
        else:
            board = Board(root / "tasks", models=models, roster=roster)
        app = Web(board, fixtures)
        media = app.status["examples"]
        try:
            for kind in ("service", "image", "video") if media else ("service",):
                ext, data = example(kind, fixtures)
                (root / ("sample." + ext)).write_bytes(data)
            with (
                make_server(ALLOWED, 0, app, threaded=True, request_handler=QuietHandler) as server,
                app.logins.launcher(board.root, server.server_port),
            ):
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                try:
                    subprocess.run(
                        [
                            "node",
                            str(Path(__file__).with_suffix(".cjs")),
                            str(server.server_port),
                            str(root),
                            "yes" if media else "no",
                            "yes" if app.status["rules"] else "no",
                            scenario,
                        ],
                        timeout=240,
                        check=True,
                    )
                finally:
                    server.shutdown()
                    thread.join()
        finally:
            board.close()


if __name__ == "__main__":
    main()
