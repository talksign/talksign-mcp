"""Talksign MCP server: sign language video tools for AI assistants."""

from ._version import __version__
from .server import build_server, main

__all__ = ["__version__", "build_server", "main"]
