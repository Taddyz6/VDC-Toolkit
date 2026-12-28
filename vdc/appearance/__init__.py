"""Local presentation shared by the workbench and self-contained review pages."""

from functools import cache
from importlib.resources import files


@cache
def _asset(name: str) -> str:
    return files(__package__).joinpath(name).read_text(encoding="utf-8")


def stylesheet() -> str:
    return _asset("theme.css")


def decorate(template: str) -> str:
    """Expand only trusted templates, before interpolating any account or task values."""
    return (
        template.replace("__VDC_SKY__", _asset("sky.html"))
        .replace("__VDC_BRAND__", _asset("brand.html"))
        .replace("__VDC_THEME__", stylesheet())
    )
