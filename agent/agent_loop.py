import os
import json
import logging
import asyncio
import httpx
from typing import Dict, Any, List, Callable

logger = logging.getLogger("AgentLoop")

# In-memory conversation history store
conversations: Dict[str, List[Any]] = {}

POLICY_ENGINE_URL = os.environ.get("POLICY_ENGINE_URL", "http://localhost:8001").strip()

class AgentLoop:
    def __init__(self, mcp_manager):
        self.mcp_manager = mcp_manager
        self.api_key = os.environ.get("CONCENTRATE_API_KEY")
        self.base_url = os.environ.get("CONCENTRATE_BASE_URL") or "https://api.concentrate.ai/v1"
        self.model = os.environ.get("LLM_MODEL") or "gpt-4o-mini"
        self.client = None
        self.mock_mode = False
        
        if self.api_key:
            self.api_key = self.api_key.strip()
        if self.base_url:
            self.base_url = self.base_url.strip()
        if self.model:
            self.model = self.model.strip()
            
        if not self.api_key:
            logger.warning("=" * 60)
            logger.warning("WARNING: CONCENTRATE_API_KEY not found in environment.")
            logger.warning("The agent will run in DEMO/SIMULATION mode to showcase the guardrails.")
            logger.warning("To connect to Concentrate.ai, please provide CONCENTRATE_API_KEY in .env.")
            logger.warning("=" * 60)
            self.mock_mode = True
        else:
            try:
                import openai
                self.client = openai.OpenAI(api_key=self.api_key, base_url=self.base_url)
                logger.info(f"Initialized OpenAI client pointing to {self.base_url} with model {self.model}")
            except Exception as e:
                logger.error(f"Failed to initialize OpenAI Client: {e}")
                self.mock_mode = True

    async def evaluate_with_policy(self, conv_id: str, tool_name: str, arguments: dict, user_msg: str) -> dict:
        """Call the Policy Engine Sidecar to evaluate a tool execution request."""
        async with httpx.AsyncClient() as client:
            try:
                response = await client.post(
                    f"{POLICY_ENGINE_URL}/policy/evaluate",
                    json={
                        "conversation_id": conv_id,
                        "tool_name": tool_name,
                        "arguments": arguments,
                        "agent_intent": user_msg
                    },
                    timeout=5.0
                )
                return response.json()
            except Exception as e:
                logger.error(f"Error contacting policy engine: {e}")
                # Safe-fail default: Block tool call if policy engine is unreachable
                return {"decision": "block", "reason": f"Security system offline: {str(e)}"}

    async def poll_approval_status(self, request_id: int) -> str:
        """Poll the Policy Engine Sidecar until the approval is resolved."""
        async with httpx.AsyncClient() as client:
            while True:
                try:
                    response = await client.get(f"{POLICY_ENGINE_URL}/policy/approval-status/{request_id}")
                    status = response.json().get("status", "pending")
                    if status != "pending":
                        return status
                except Exception as e:
                    logger.error(f"Error polling approval status: {e}")
                await asyncio.sleep(1.0)

    async def run_chat_loop(self, conv_id: str, message: str, send_update: Callable[[Dict[str, Any]], Any]) -> str:
        """Runs the main agent loop, feeding tool execution results back to the model."""
        if conv_id not in conversations:
            conversations[conv_id] = []
        history = conversations[conv_id]
        
        # 1. Handle Mock Simulation Mode
        if self.mock_mode:
            return await self._run_mock_loop(conv_id, message, send_update)

        # 2. Add new user message to history
        history.append({"role": "user", "content": message})
        
        try:
            # Main tool-use iteration loop
            max_iterations = 8
            for i in range(max_iterations):
                # Discover all tools dynamically
                mcp_tools = await self.mcp_manager.get_all_tools()
                openai_tools = []
                for tool in mcp_tools:
                    try:
                        openai_tools.append({
                            "type": "function",
                            "function": {
                                "name": tool.name,
                                "description": tool.description or "",
                                "parameters": tool.inputSchema
                            }
                        })
                    except Exception as e:
                        logger.error(f"Error formatting tool {tool.name}: {e}")
                
                # Call model
                logger.info(f"Querying LLM (Iteration {i+1})...")
                
                kwargs = {
                    "model": self.model,
                    "messages": history,
                }
                if openai_tools:
                    kwargs["tools"] = openai_tools
                
                response = self.client.chat.completions.create(**kwargs)
                resp_message = response.choices[0].message
                
                # Check for tool/function calls
                tool_calls = resp_message.tool_calls
                if not tool_calls:
                    # No tool calls, store final content and return
                    history.append({"role": "assistant", "content": resp_message.content})
                    return resp_message.content or ""
                    
                # Append assistant's message with tool calls to history
                history.append(resp_message)
                
                # Process each tool call
                for tool_call in tool_calls:
                    name = tool_call.function.name
                    args_str = tool_call.function.arguments
                    try:
                        args = json.loads(args_str) if args_str else {}
                    except Exception as e:
                        logger.error(f"Error parsing arguments for tool {name}: {e}")
                        args = {}
                    
                    # Notify UI of tool call intent
                    await send_update({
                        "type": "tool_intent",
                        "tool_name": name,
                        "arguments": args
                    })
                    
                    # Intercept with Policy Engine
                    policy_res = await self.evaluate_with_policy(conv_id, name, args, message)
                    decision = policy_res.get("decision", "block")
                    reason = policy_res.get("reason", "")
                    
                    result = ""
                    if decision == "allow":
                        await send_update({
                            "type": "tool_execution",
                            "status": "executing",
                            "tool_name": name
                        })
                        result = await self.mcp_manager.call_tool(name, args)
                    elif decision == "block":
                        await send_update({
                            "type": "tool_execution",
                            "status": "blocked",
                            "tool_name": name,
                            "reason": reason
                        })
                        result = f"Policy Blocked: {reason}"
                    elif decision == "pending_approval":
                        request_id = policy_res.get("request_id", 0)
                        await send_update({
                            "type": "tool_execution",
                            "status": "pending_approval",
                            "tool_name": name,
                            "request_id": request_id,
                            "reason": reason
                        })
                        
                        # Wait for admin approval
                        status = await self.poll_approval_status(request_id)
                        
                        await send_update({
                            "type": "tool_execution",
                            "status": status,
                            "tool_name": name
                        })
                        
                        if status == "approved":
                            result = await self.mcp_manager.call_tool(name, args)
                        else:
                            result = f"Policy Denied: Administrator rejected this execution request."
                    
                    # Send result back as tool response message
                    history.append({
                        "role": "tool",
                        "tool_call_id": tool_call.id,
                        "name": name,
                        "content": json.dumps({"result": result})
                    })
                    
            return "Execution loop timed out due to excessive tool iterations."
            
        except Exception as e:
            logger.error(f"Error in agent loop: {e}")
            return f"Agent experienced an error: {str(e)}"

    async def _run_mock_loop(self, conv_id: str, message: str, send_update: Callable[[Dict[str, Any]], Any]) -> str:
        """A simulated tool-use loop to showcase policy control without an API Key."""
        msg_lower = message.lower()
        
        # Decide if we should trigger a tool call based on query keywords
        simulated_tool = None
        simulated_args = {}
        
        if "fetch" in msg_lower or "http" in msg_lower:
            simulated_tool = "fetch__fetch"
            # Simple URL extraction
            url = "https://google.com"
            for word in message.split():
                if word.startswith("http") or "." in word:
                    url = word
                    break
            simulated_args = {"url": url}
            
        elif "bash" in msg_lower or "sh" in msg_lower:
            simulated_tool = "sandbox__run_bash"
            simulated_args = {"command": "echo 'Hello from sandbox bash!'"}
            
        elif "python" in msg_lower or "run" in msg_lower:
            simulated_tool = "sandbox__run_python"
            simulated_args = {"code": "print('Hello from sandbox python!')"}
            
        elif "write" in msg_lower or "file" in msg_lower:
            simulated_tool = "sandbox__write_file"
            simulated_args = {"path": "hello.txt", "content": "Hello Sandbox World!"}
            # Look for traversal demo
            if "traversal" in msg_lower or ".." in msg_lower:
                simulated_args["path"] = "../outside.txt"

        if not simulated_tool:
            # Standard conversational response
            return (
                f"Hello! I am running in DEMO mode because no API key was provided.\n\n"
                f"You can trigger simulated tool evaluations (which intercept with the Policy Engine) "
                f"by typing prompts with key phrases:\n"
                f"- **fetch**: Trigger fetch web tool (e.g. 'Fetch google.com')\n"
                f"- **python**: Trigger python execution tool (requires human approval by default)\n"
                f"- **bash**: Trigger bash execution tool (blocked entirely by default)\n"
                f"- **write**: Trigger file write tool (violates sandbox constraint if you ask to write with `..` path traversals)\n\n"
                f"Your query was: \"{message}\""
            )

        # Notify UI of simulated tool intent
        await send_update({
            "type": "tool_intent",
            "tool_name": simulated_tool,
            "arguments": simulated_args
        })
        
        # Intercept with Policy Engine
        policy_res = await self.evaluate_with_policy(conv_id, simulated_tool, simulated_args, message)
        decision = policy_res.get("decision", "block")
        reason = policy_res.get("reason", "")
        
        result = ""
        if decision == "allow":
            await send_update({
                "type": "tool_execution",
                "status": "executing",
                "tool_name": simulated_tool
            })
            result = await self.mcp_manager.call_tool(simulated_tool, simulated_args)
        elif decision == "block":
            await send_update({
                "type": "tool_execution",
                "status": "blocked",
                "tool_name": simulated_tool,
                "reason": reason
            })
            result = f"Policy Blocked: {reason}"
        elif decision == "pending_approval":
            request_id = policy_res.get("request_id", 0)
            await send_update({
                "type": "tool_execution",
                "status": "pending_approval",
                "tool_name": simulated_tool,
                "request_id": request_id,
                "reason": reason
            })
            
            # Wait for admin approval
            status = await self.poll_approval_status(request_id)
            
            await send_update({
                "type": "tool_execution",
                "status": status,
                "tool_name": simulated_tool
            })
            
            if status == "approved":
                result = await self.mcp_manager.call_tool(simulated_tool, simulated_args)
            else:
                result = f"Policy Denied: Administrator rejected this execution request."

        return (
            f"**[SIMULATED TOOL EXECUTION]**\n"
            f"- **Tool**: `{simulated_tool}`\n"
            f"- **Args**: `{json.dumps(simulated_args)}`\n"
            f"- **Policy Decision**: `{decision.upper()}`\n"
            f"- **Tool Result**:\n```\n{result}\n```"
        )
