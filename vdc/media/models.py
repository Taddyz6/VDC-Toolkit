"""Pinned model catalog. Only explicit preparation can access the network."""

import hashlib
import ssl
import sys
import tempfile
import urllib.request
from dataclasses import dataclass
from pathlib import Path

REVISION = "48b10fa505aeb51fbd127fc60a5c660040e823b7"
DEFAULT_DIR = Path(".tools/models")


@dataclass(frozen=True)
class Model:
    folder: str
    name: str
    size: int
    digest: str

    @property
    def url(self) -> str:
        return (
            "https://media.githubusercontent.com/media/opencv/opencv_zoo/"
            f"{REVISION}/models/{self.folder}/{self.name}"
        )

    def validate(self, path: Path) -> None:
        if (
            path.is_symlink()
            or not path.is_file()
            or path.stat().st_size != self.size
            or hashlib.sha256(path.read_bytes()).hexdigest() != self.digest
        ):
            raise ValueError(f"缺少可信权重或摘要不符，请核对 {self.name}。")

    def fetch(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=path.parent) as staging:
            temp = Path(staging) / self.name
            try:
                context = ssl.create_default_context()
                if sys.platform == "darwin" and not ssl.get_default_verify_paths().cafile:
                    context.load_verify_locations(cafile="/etc/ssl/cert.pem")
                with urllib.request.urlopen(self.url, timeout=60, context=context) as response:
                    temp.write_bytes(response.read(self.size + 1))
            except OSError:
                raise ValueError("权重下载失败，请按文档从可信来源准备离线文件。") from None
            self.validate(temp)
            path.hardlink_to(temp)


CATALOG = {
    "face": Model(
        "face_detection_yunet",
        "face_detection_yunet_2023mar.onnx",
        232589,
        "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4",
    ),
    "plate": Model(
        "license_plate_detection_yunet",
        "license_plate_detection_lpd_yunet_2023mar.onnx",
        4146213,
        "6d4978a7b6d25514d5e24811b82bfb511d166bdd8ca3b03aa63c1623d4d039c7",
    ),
}


def prepare(directory: Path, *, fetch=False) -> dict:
    for model in CATALOG.values():
        path = directory / model.name
        if fetch and not path.exists() and not path.is_symlink():
            model.fetch(path)
        model.validate(path)
    return {"revision": REVISION, "sha256": {k: v.digest for k, v in CATALOG.items()}}
