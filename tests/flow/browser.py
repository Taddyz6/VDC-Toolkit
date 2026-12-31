"""Upload test files from disk to an isolated, unmodified four-stage service."""

import os
import subprocess
import tempfile
import threading
from fractions import Fraction
from itertools import islice
from pathlib import Path

from werkzeug.serving import make_server

from vdc.flow.server import ALLOWED, QuietHandler, Tool


def prepare_inputs(folder, options):
    folder.mkdir()
    (folder / "售后工单.csv").write_text(
        "工单号,车架号,车型,软件版本,回访电话,地址,备注,故障编号,故障码,相对秒数\n"
        "WO-000001,ZZZ90000000000001,T-01,1.0.1,19900000001,海岚市向阳路1号,"
        "回访电话：199.0000.0001，行驶中车机重启。,FT-00001,P0420,0\n"
        "WO-000002,ZZZ90000000000001,T-01,1.0.2,19900000002,海岚市向阳路2号,"
        "交车点：海岚市向阳路2号，升级后再次重启。,FT-00002,P0421,12\n"
        "WO-000003,ZZZ90000000000002,T-02,2.1.0,19900000003,海岚市向阳路3号,"
        "冷启动后仪表正常，车机重启。,,,\n",
        encoding="utf-8-sig",
    )
    for subdir, name in (("a", "钱甲"), ("b", "赵乙")):
        (folder / subdir).mkdir()
        (folder / subdir / "orders.csv").write_text(
            f"c01,VIN\n{name},ZZZ90000000000001", encoding="utf-8"
        )
    (folder / "stream.json").write_text('[{"VIN":"ZZZ90000000000001"}]', encoding="utf-8")
    (folder / "note.txt").write_text("回访电话：19900000001", encoding="utf-8")
    if options["xlsx"]:
        from openpyxl import Workbook

        workbook = Workbook()
        workbook.active.append(["VIN", "电话"])
        workbook.active.append(["ZZZ90000000000001", "19900000001"])
        workbook.save(folder / "input.xlsx")
        workbook.close()
    fixtures = Path(os.environ.get("VDC_FIXTURES", ".tools/fixtures"))
    if options["media"] and all((fixtures / n).is_file() for n in ("astro.png", "cplate.png")):
        prepare_media(folder, fixtures)


def prepare_media(folder, fixtures):
    from PIL import Image

    from vdc.files import file_digest
    from vdc.media.demo import FIXTURES
    from vdc.media.fixtures import SUITES
    from vdc.media.pipeline import _image
    from vdc.media.video import VideoInfo, write_video

    for name, signature in FIXTURES.items():
        source = fixtures / name
        if source.is_symlink() or file_digest(source) != signature:
            raise ValueError(f"Invalid test fixture: {name}")
    face = _image(fixtures / "astro.png", output=False)[25:225, 125:325]
    plate = _image(fixtures / "cplate.png", output=False)
    _, width, height, fps, generate = SUITES["baseline"]
    frames = list(islice(generate(face, plate, []), 180, 192))
    Image.fromarray(frames[0][:, :, ::-1]).save(folder / "front.png")
    write_video(folder / "front.mp4", VideoInfo(width, height, Fraction(fps), 1), frames)


def main():
    with tempfile.TemporaryDirectory() as root:
        inputs = Path(root) / "inputs"
        storage = Path(root) / "batches"
        storage.mkdir()
        app = Tool(
            storage,
            Path(os.environ.get("VDC_MODEL_DIR", ".tools/models")),
            "opa",
        )
        try:
            prepare_inputs(inputs, app.options)
            with make_server(
                ALLOWED, 0, app, threaded=True, request_handler=QuietHandler
            ) as server:
                runner = threading.Thread(target=server.serve_forever, daemon=True)
                runner.start()
                try:
                    subprocess.run(
                        [
                            "node",
                            str(Path(__file__).with_suffix(".cjs")),
                            str(server.server_port),
                            str(inputs),
                            "yes" if app.options["rules"] else "no",
                        ],
                        timeout=160,
                        check=True,
                    )
                finally:
                    server.shutdown()
                    runner.join()
        finally:
            app.close()


if __name__ == "__main__":
    main()
