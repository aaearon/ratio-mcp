"""Helpers shared by every tool module: annotations, results and the sanitising wrapper."""

import functools
import json
import logging
from collections.abc import Callable
from typing import Any

from mcp.server.fastmcp import Context, FastMCP
from mcp.types import CallToolResult, TextContent, ToolAnnotations
from pydantic import ValidationError

from ratio_mcp.errors import raise_sanitised
from ratio_mcp.service import RatioService

log = logging.getLogger(__name__)

GetService = Callable[[Context], RatioService]


def read_only(title: str) -> ToolAnnotations:
    return ToolAnnotations(title=title, readOnlyHint=True, openWorldHint=True)


def start_hint(title: str) -> ToolAnnotations:
    """Starting twice is not the same as once only in that it can be refused; not destructive."""
    return ToolAnnotations(title=title, readOnlyHint=False, destructiveHint=False,
                           idempotentHint=False, openWorldHint=True)


def stop_hint(title: str) -> ToolAnnotations:
    """Interrupts a session; repeating it leaves the same end state."""
    return ToolAnnotations(title=title, readOnlyHint=False, destructiveHint=True,
                           idempotentHint=True, openWorldHint=True)


def result(structured: dict[str, Any], text: str | None = None) -> CallToolResult:
    """Structured result; text defaults to the JSON of ``structured``."""
    body = json.dumps(structured, indent=2) if text is None else text
    return CallToolResult(content=[TextContent(type="text", text=body)],
                          structuredContent=structured)


def text_result(text: str) -> CallToolResult:
    return CallToolResult(content=[TextContent(type="text", text=text)])


def tool(
    server: FastMCP, name: str, title: str, hint: Callable[[str], ToolAnnotations], description: str
) -> Callable:
    """Register a tool. Every exception becomes a fixed, leak-free ToolError via sanitise."""

    def decorate(fn: Callable) -> Callable:
        @functools.wraps(fn)
        async def guarded(*args: Any, **kwargs: Any) -> Any:
            try:
                return await fn(*args, **kwargs)
            except ValidationError:
                log.debug("invalid input in %s", name)
                raise_sanitised(ValueError(f"Invalid input in {name}."))
            except Exception as exc:
                log.error("error in %s: %s", name, type(exc).__name__)
                raise_sanitised(exc)

        server.tool(name=name, title=title, description=description,
                    annotations=hint(title))(guarded)
        return fn

    return decorate
