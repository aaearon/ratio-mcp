"""Tool registration."""

from mcp.server.mcpserver import MCPServer

from ratio_mcp.tools import reads, writes
from ratio_mcp.tools.common import GetService


def register_tools(server: MCPServer, get_service: GetService) -> None:
    """Register every tool; ``get_service(ctx)`` supplies the RatioService per request."""
    reads.register(server, get_service)
    writes.register(server, get_service)
