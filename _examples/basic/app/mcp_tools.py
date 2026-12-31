"""The MCP server of the example: read-only tools over the items of the list page."""

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations
from pydantic import BaseModel

from .pages.items import Item, ItemStore


class ItemsList(BaseModel):
    """The structured answer of `example_items_list`."""

    items: list[Item]


def build_server(store: ItemStore) -> MCPServer:
    """A fresh MCP server with the example tools, over `store`."""
    server = MCPServer("webkit-example")

    @server.tool(
        name="example_items_list",
        description="Lists the items of the example page",
        annotations=ToolAnnotations(read_only_hint=True),
    )
    async def example_items_list() -> ItemsList:
        return ItemsList(items=store.all())

    return server
