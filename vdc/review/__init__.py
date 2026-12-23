"""Local, offline media inspection. Never authorizes review or export."""

from .pages import preview
from .revision import revise

__all__ = ["preview", "revise"]
