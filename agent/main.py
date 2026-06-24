import os
import logging
from contextlib import asynccontextmanager
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from dotenv import load_dotenv

from .mcp_client import MCPClientManager
from .agent_loop import AgentLoop

# Load environment variables
env_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), '.env')
load_dotenv(dotenv_path=env_path, override=True)

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("AgentService")
logger.info(f"Loaded CONCENTRATE_API_KEY: {os.environ.get('CONCENTRATE_API_KEY', '')[:12]}...")

# Initialize MCP Client Manager
mcp_manager = MCPClientManager()
agent_loop = None

@asynccontextmanager
async def lifespan(app: FastAPI):
    global agent_loop
    # 1. Startup: Launch MCP servers and client transport
    logger.info("Initializing MCP Client Manager...")
    await mcp_manager.start()
    
    # 2. Setup Agent Loop
    agent_loop = AgentLoop(mcp_manager)
    logger.info("Agent backend service is fully initialized.")
    yield
    
    # 3. Shutdown: Disconnect from MCP servers
    logger.info("Closing MCP sessions...")
    await mcp_manager.close()
    logger.info("MCP Client Manager shutdown complete.")

app = FastAPI(title="ArmorIQ Guarded Agent Backend", lifespan=lifespan)

# Enable CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.websocket("/ws/chat/{conv_id}")
async def websocket_chat(websocket: WebSocket, conv_id: str):
    await websocket.accept()
    logger.info(f"New chat WebSocket connection for conversation: {conv_id}")
    
    async def send_ui_update(payload: dict):
        """Callback function passed to AgentLoop to stream updates to the websocket client."""
        try:
            await websocket.send_json(payload)
        except Exception as e:
            logger.error(f"Error sending websocket update to client: {e}")

    try:
        while True:
            # Receive user message
            data = await websocket.receive_json()
            user_msg = data.get("message", "")
            if not user_msg:
                continue
                
            logger.info(f"Received message from client: {user_msg}")
            
            # Run the agent loop with streaming updates
            final_reply = await agent_loop.run_chat_loop(conv_id, user_msg, send_ui_update)
            
            # Send final agent response
            await websocket.send_json({
                "type": "text",
                "content": final_reply
            })
            
    except WebSocketDisconnect:
        logger.info(f"Chat WebSocket disconnected for conversation: {conv_id}")
    except Exception as e:
        logger.error(f"Error in chat WebSocket handler: {e}")
        try:
            await websocket.send_json({
                "type": "error",
                "content": f"WebSocket handler encountered an error: {str(e)}"
            })
        except Exception:
            pass

@app.get("/api/health")
def health_check():
    mcp_servers = list(mcp_manager.sessions.keys())
    return {
        "status": "healthy",
        "mock_mode": agent_loop.mock_mode if agent_loop else True,
        "mcp_servers_connected": mcp_servers
    }

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("agent.main:app", host="0.0.0.0", port=8000, reload=True)
