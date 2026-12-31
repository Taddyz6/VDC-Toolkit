"""Safe diagnostic messages for the local four-stage tool."""


class FlowError(ValueError):
    """A validation message safe to show, without file paths or original values."""
