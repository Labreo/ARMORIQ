import os
import sys
import logging
import asyncio
from mcp.server import Server
from mcp.types import Tool, TextContent
import mcp.types as types
from composio import Composio

# Setup logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("ComposioMCPServer")

# Get API key from environment
api_key = os.environ.get("COMPOSIO_API_KEY")
if not api_key:
    logger.error("COMPOSIO_API_KEY environment variable is missing.")
    sys.exit(1)

# Initialize Composio client
client = Composio(api_key=api_key)

# Initialize low-level MCP Server
server = Server("composio")

@server.list_tools()
async def handle_list_tools() -> list[Tool]:
    """Dynamically list tools for all connected user integrations on Composio."""
    logger.info("Discovering tools for active connected accounts on Composio...")
    tools = []
    try:
        # Get active connected accounts to get toolkit slugs
        accounts_res = client.connected_accounts.list()
        toolkit_slugs = []
        for acc in accounts_res.items:
            # We check for active integrations
            if acc.toolkit and acc.toolkit.slug:
                toolkit_slugs.append(acc.toolkit.slug)
        
        # Deduplicate toolkit slugs
        toolkit_slugs = list(set(toolkit_slugs))
        logger.info(f"Active toolkits found: {toolkit_slugs}")
        
        if not toolkit_slugs:
            logger.info("No active connected accounts found. Returning empty toolset.")
            return []
            
        # Get raw tool schemas for these active toolkits
        raw_tools = client.tools.get_raw_composio_tools(toolkits=toolkit_slugs)
        for t in raw_tools:
            # Map action schema to Tool object
            tools.append(Tool(
                name=t.slug,
                description=t.description or "",
                inputSchema=t.input_parameters
            ))
            
        logger.info(f"Successfully registered {len(tools)} tools from toolkit integrations.")
    except Exception as e:
        logger.error(f"Error listing tools: {e}")
        
    return tools

@server.call_tool()
async def handle_call_tool(name: str, arguments: dict | None) -> list[TextContent]:
    """Execute Composio actions using the Composio SDK client."""
    logger.info(f"Calling tool '{name}' with arguments: {arguments}")
    try:
        # Execute the action via Composio SDK
        res = client.tools.execute(
            slug=name,
            arguments=arguments or {},
            user_id="default"
        )
        # Format response as text
        result_text = str(res)
        logger.info(f"Tool execution response: {result_text[:200]}...")
        return [TextContent(type="text", text=result_text)]
    except Exception as e:
        logger.error(f"Error executing tool '{name}': {e}")
        return [TextContent(type="text", text=f"Error executing Composio tool: {str(e)}")]

async def main():
    # Run the server via stdio transport
    from mcp.server.stdio import stdio_server
    async with stdio_server() as (read_stream, write_stream):
        await server.run(
            read_stream,
            write_stream,
            server.create_initialization_options()
        )

if __name__ == "__main__":
    asyncio.run(main())
