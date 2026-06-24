import asyncio
import sys
import os
import logging
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("MCPClientManager")

class MCPClientManager:
    def __init__(self):
        self.sessions = {}
        self.transports = {}

    async def start(self):
        """Starts and connects to the Fetch and Sandbox MCP servers."""
        # 1. Custom Sandbox MCP Server params
        # Note: We execute with python -m mcp_sandbox.server
        sandbox_params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "mcp_sandbox.server"],
            env=None
        )
        
        # 2. Remote Fetch MCP Server params
        fetch_params = StdioServerParameters(
            command="node",
            args=["mcp_fetch/server.js"],
            env=None
        )
        
        # Connect to standard servers
        await self._connect_server("sandbox", sandbox_params)
        await self._connect_server("fetch", fetch_params)

        # 3. Dynamic Composio MCP Server integration
        composio_key = os.environ.get("COMPOSIO_API_KEY")
        if composio_key:
            logger.info("COMPOSIO_API_KEY found. Connecting to local Composio MCP server...")
            composio_params = StdioServerParameters(
                command=sys.executable,
                args=["-m", "agent.composio_mcp_server"],
                env={"COMPOSIO_API_KEY": composio_key, "PYTHONPATH": os.getcwd()}
            )
            await self._connect_server("composio", composio_params)

    async def _connect_server(self, name: str, params: StdioServerParameters):
        try:
            logger.info(f"Connecting to MCP server '{name}' via stdio...")
            transport_context = stdio_client(params)
            read_stream, write_stream = await transport_context.__aenter__()
            
            session = ClientSession(read_stream, write_stream)
            await session.__aenter__()
            
            # Initialize connection
            await session.initialize()
            
            self.sessions[name] = session
            self.transports[name] = transport_context
            logger.info(f"Successfully connected to MCP server '{name}'.")
        except Exception as e:
            logger.error(f"Failed to connect to MCP server '{name}': {str(e)}")

    async def close(self):
        """Closes all connected MCP server sessions and transports."""
        for name in list(self.sessions.keys()):
            try:
                session = self.sessions[name]
                transport = self.transports[name]
                await session.__aexit__(None, None, None)
                await transport.__aexit__(None, None, None)
                logger.info(f"Disconnected from MCP server '{name}'.")
            except Exception as e:
                logger.error(f"Error disconnecting from MCP server '{name}': {str(e)}")
        self.sessions.clear()
        self.transports.clear()

    async def get_all_tools(self) -> list:
        """Discovers tools from all active MCP servers and prefixes their name."""
        all_tools = []
        for name, session in self.sessions.items():
            try:
                tools_result = await session.list_tools()
                for tool in tools_result.tools:
                    # Clone tool definition and prefix name with "<server_name>__"
                    tool_copy = tool.model_copy()
                    tool_copy.name = f"{name}__{tool.name}"
                    all_tools.append(tool_copy)
            except Exception as e:
                logger.error(f"Error listing tools from '{name}': {str(e)}")
        return all_tools

    async def call_tool(self, full_tool_name: str, arguments: dict) -> str:
        """Routes the prefixed tool execution request to the correct MCP server."""
        if "__" not in full_tool_name:
            return f"Error: Invalid tool name format '{full_tool_name}'."
            
        server_name, tool_name = full_tool_name.split("__", 1)
        if server_name not in self.sessions:
            return f"Error: MCP server '{server_name}' is not connected."
            
        session = self.sessions[server_name]
        try:
            logger.info(f"Calling tool '{tool_name}' on MCP server '{server_name}' with args: {arguments}")
            result = await session.call_tool(tool_name, arguments)
            
            # Format and return the result content
            output_parts = []
            for item in result.content:
                # Content can be text, image, resource, etc.
                if hasattr(item, "text"):
                    output_parts.append(item.text)
                else:
                    output_parts.append(str(item))
            return "\n".join(output_parts)
        except Exception as e:
            logger.error(f"Error executing tool '{tool_name}' on '{server_name}': {str(e)}")
            return f"Error executing tool: {str(e)}"
