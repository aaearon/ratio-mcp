"""Helpers shared by every tool module: annotations, results and the sanitising wrapper."""

import functools
import json
import logging
from collections.abc import Awaitable, Callable
from typing import Any, TypeVar

from mcp.server.mcpserver import Context, MCPServer
from mcp.types import CallToolResult, TextContent, ToolAnnotations
from pydantic import ValidationError

from ratio_mcp.context import AppContext
from ratio_mcp.errors import InvalidInput, raise_sanitised
from ratio_mcp.service import RatioService

log = logging.getLogger(__name__)

ToolContext = Context[AppContext, Any]
GetService = Callable[[ToolContext], RatioService]
ToolFn = TypeVar("ToolFn", bound=Callable[..., Awaitable[Any]])


def read_only(title: str) -> ToolAnnotations:
    return ToolAnnotations(title=title, read_only_hint=True, open_world_hint=True)


def start_hint(title: str) -> ToolAnnotations:
    """Starting twice is not the same as once only in that it can be refused; not destructive."""
    return ToolAnnotations(
        title=title,
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=False,
        open_world_hint=True,
    )


def stop_hint(title: str) -> ToolAnnotations:
    """Interrupts a session; repeating it leaves the same end state."""
    return ToolAnnotations(
        title=title,
        read_only_hint=False,
        destructive_hint=True,
        idempotent_hint=True,
        open_world_hint=True,
    )


def result(structured: dict[str, Any], text: str | None = None) -> CallToolResult:
    """Structured result; text defaults to the JSON of ``structured``."""
    body = json.dumps(structured, indent=2) if text is None else text
    return CallToolResult(
        content=[TextContent(type="text", text=body)], structured_content=structured
    )


def text_result(text: str) -> CallToolResult:
    return CallToolResult(content=[TextContent(type="text", text=text)])


def tool(
    server: MCPServer[AppContext],
    name: str,
    title: str,
    hint: Callable[[str], ToolAnnotations],
    description: str,
) -> Callable[[ToolFn], ToolFn]:
    """Register a tool. Every exception becomes a fixed, leak-free ToolError via sanitise."""

    def decorate(fn: ToolFn) -> ToolFn:
        @functools.wraps(fn)
        async def guarded(*args: Any, **kwargs: Any) -> Any:
            try:
                return await fn(*args, **kwargs)
            except ValidationError:
                log.debug("invalid input in %s", name)
                raise_sanitised(InvalidInput(f"Invalid input in {name}."))
            except Exception as exc:
                log.error("error in %s: %s", name, type(exc).__name__)
                raise_sanitised(exc)

        server.tool(name=name, title=title, description=description, annotations=hint(title))(
            guarded
        )
        return fn

    return decorate
