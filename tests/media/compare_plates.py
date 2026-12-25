"""Preserve the 0.6.1 plate comparison command and import path."""

from .compare_media import compare, main

__all__ = ["compare", "main"]

if __name__ == "__main__":
    main()
