"""Errors a tool handler may raise on purpose."""


class ToolNotFoundError(Exception):
    """The thing asked for does not exist. The message is written for the AI and the
    customer, so it must be safe to show (no secrets, no internal details)."""
