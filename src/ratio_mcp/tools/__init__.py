"""Tool registration."""

from mcp.server.mcpserver import MCPServer

from ratio_mcp.context import AppContext
from ratio_mcp.tools import reads, writes
from ratio_mcp.tools.common import GetService


def register_tools(
    server: MCPServer[AppContext], get_service: GetService, control_warning: str = ""
) -> None:
    """Register every tool; ``get_service(ctx)`` supplies the RatioService per request.

    ``control_warning`` (optional operator text) is appended to the write-tool descriptions.
    """
    reads.register(server, get_service)
    writes.register(server, get_service, control_warning)
