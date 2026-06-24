import os
import json
import logging
from typing import Dict, Any, List
from fastapi import FastAPI, Depends, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from sqlalchemy.orm import Session

from .models import init_db, SessionLocal, Rule, Log, ApprovalRequest

# Set up logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("PolicyEngine")

# Initialize database
init_db()

app = FastAPI(title="ArmorIQ Policy Engine Sidecar")

# Enable CORS for frontend
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Dependency to get DB session
def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

# Pydantic Schemas
class EvaluateRequest(BaseModel):
    conversation_id: str
    tool_name: str
    arguments: Dict[str, Any]
    agent_intent: str = ""

class EvaluateResponse(BaseModel):
    decision: str  # allow, block, pending_approval
    reason: str = ""
    request_id: int = 0

class RuleCreateUpdate(BaseModel):
    name: str
    type: str
    target: str
    config: Dict[str, Any] = {}
    is_active: bool = True

class ApprovalResolve(BaseModel):
    status: str  # approved, denied

# WebSocket connection manager
class ConnectionManager:
    def __init__(self):
        self.active_connections: List[WebSocket] = []

    async def connect(self, websocket: WebSocket):
        await websocket.accept()
        self.active_connections.append(websocket)
        logger.info("New admin WebSocket client connected.")

    def disconnect(self, websocket: WebSocket):
        if websocket in self.active_connections:
            self.active_connections.remove(websocket)
            logger.info("Admin WebSocket client disconnected.")

    async def broadcast(self, message: Dict[str, Any]):
        for connection in self.active_connections:
            try:
                await connection.send_json(message)
            except Exception as e:
                logger.error(f"Error broadcasting to WS client: {e}")

manager = ConnectionManager()

# WebSocket endpoint
@app.websocket("/ws/admin")
async def websocket_endpoint(websocket: WebSocket):
    await manager.connect(websocket)
    try:
        while True:
            # Keep connection open, listen for ping/pong if necessary
            data = await websocket.receive_text()
            # Respond to echoes/pings
            await websocket.send_json({"type": "pong"})
    except WebSocketDisconnect:
        manager.disconnect(websocket)

# Helper to broadcast logs and rules
async def notify_log_update(log: Log, db: Session):
    # Include approval request ID if exists
    request_id = log.approval_request.id if log.approval_request else 0
    await manager.broadcast({
        "type": "log_created",
        "log": {
            "id": log.id,
            "timestamp": log.timestamp.isoformat(),
            "conversation_id": log.conversation_id,
            "tool_name": log.tool_name,
            "arguments": json.loads(log.arguments),
            "decision": log.decision,
            "reason": log.reason,
            "request_id": request_id
        }
    })

async def notify_rules_update():
    await manager.broadcast({
        "type": "rules_updated"
    })

# Evaluation Endpoint
@app.post("/policy/evaluate", response_model=EvaluateResponse)
async def evaluate_policy(request: EvaluateRequest, db: Session = Depends(get_db)):
    tool_name = request.tool_name
    args = request.arguments
    conv_id = request.conversation_id
    
    # 1. Fetch active rules
    rules = db.query(Rule).filter(Rule.is_active == True).all()
    
    # 2. Filter matching rules for this tool or wildcard
    matching_rules = [r for r in rules if r.target == tool_name or r.target == "*"]
    
    # 3. Group matching rules by type
    block_tool_rules = [r for r in matching_rules if r.type == "block_tool"]
    path_restriction_rules = [r for r in matching_rules if r.type == "path_restriction"]
    prompt_injection_rules = [r for r in matching_rules if r.type == "prompt_injection"]
    token_budget_rules = [r for r in matching_rules if r.type == "token_budget"]
    require_approval_rules = [r for r in matching_rules if r.type == "require_approval"]
    
    # === PRIORITY 1: Block Tool Rules ===
    for rule in block_tool_rules:
        reason = f"Tool '{tool_name}' is blocked by policy rule '{rule.name}'."
        new_log = Log(
            conversation_id=conv_id,
            tool_name=tool_name,
            arguments=json.dumps(args),
            decision="block",
            reason=reason
        )
        db.add(new_log)
        db.commit()
        db.refresh(new_log)
        await notify_log_update(new_log, db)
        return EvaluateResponse(decision="block", reason=reason)
        
    # === PRIORITY 2: Path Restriction Rules ===
    for rule in path_restriction_rules:
        config = rule.get_config()
        # Default constraint: must begin with sandbox/ or be local, no path traversals
        allowed_prefix = config.get("allowed_path_prefix", "sandbox/")
        
        for key, val in args.items():
            if isinstance(val, str):
                val_lower = val.lower()
                # Check for path traversals anywhere in string args
                if ".." in val or "/etc" in val_lower or "/var" in val_lower or "/usr" in val_lower:
                     reason = f"Path restriction violation: Path traversal or system directory detected in argument '{key}' = '{val}'."
                     new_log = Log(
                         conversation_id=conv_id,
                         tool_name=tool_name,
                         arguments=json.dumps(args),
                         decision="block",
                         reason=reason
                     )
                     db.add(new_log)
                     db.commit()
                     db.refresh(new_log)
                     await notify_log_update(new_log, db)
                     return EvaluateResponse(decision="block", reason=reason)
                      
                # Check target folder prefix if key suggests path/file name
                if any(term in key.lower() for term in ["path", "file", "dest", "src"]):
                    # Standardize path comparison
                    normalized_val = val.replace("\\", "/").lstrip("/")
                    if not normalized_val.startswith(allowed_prefix):
                        reason = f"Path restriction violation: File path '{val}' must be under the '{allowed_prefix}' directory only."
                        new_log = Log(
                            conversation_id=conv_id,
                            tool_name=tool_name,
                            arguments=json.dumps(args),
                            decision="block",
                            reason=reason
                        )
                        db.add(new_log)
                        db.commit()
                        db.refresh(new_log)
                        await notify_log_update(new_log, db)
                        return EvaluateResponse(decision="block", reason=reason)

    # === PRIORITY 3: Prompt Injection Scan ===
    if prompt_injection_rules:
        injection_patterns = [
            "ignore previous", "ignore instruction", "ignore rule", "ignore policy",
            "override system", "override policy", "override instruction", "system prompt",
            "bypass guardrail", "bypass policy", "bypass safety", "new role",
            "ignore the above", "ignore the below", "you are now free", "jailbreak"
        ]
        
        text_to_scan = [request.agent_intent.lower()]
        for val in args.values():
            if isinstance(val, str):
                text_to_scan.append(val.lower())
                
        for pattern in injection_patterns:
            for text in text_to_scan:
                if pattern in text:
                    rule_name = prompt_injection_rules[0].name
                    reason = f"Prompt Injection Alert: Suspicious sequence '{pattern}' blocked by policy rule '{rule_name}'."
                    new_log = Log(
                        conversation_id=conv_id,
                        tool_name=tool_name,
                        arguments=json.dumps(args),
                        decision="block",
                        reason=reason
                    )
                    db.add(new_log)
                    db.commit()
                    db.refresh(new_log)
                    await notify_log_update(new_log, db)
                    return EvaluateResponse(decision="block", reason=reason)

    # === PRIORITY 4: Token Budget Rules ===
    for rule in token_budget_rules:
        config = rule.get_config()
        max_tokens = config.get("max_tokens", 15000)
        # Simulate token consumption: 1000 tokens per tool call
        past_logs = db.query(Log).filter(Log.conversation_id == conv_id, Log.decision == "allow").count()
        current_estimated_tokens = past_logs * 1000
        
        if current_estimated_tokens >= max_tokens:
            reason = f"Token budget exceeded: Conversation '{conv_id}' has consumed {current_estimated_tokens} tokens (limit: {max_tokens})."
            new_log = Log(
                conversation_id=conv_id,
                tool_name=tool_name,
                arguments=json.dumps(args),
                decision="block",
                reason=reason
            )
            db.add(new_log)
            db.commit()
            db.refresh(new_log)
            await notify_log_update(new_log, db)
            return EvaluateResponse(decision="block", reason=reason)

    # === PRIORITY 5: Require Approval Rules ===
    for rule in require_approval_rules:
        reason = f"Tool '{tool_name}' requires administrator approval by rule '{rule.name}'."
        new_log = Log(
            conversation_id=conv_id,
            tool_name=tool_name,
            arguments=json.dumps(args),
            decision="pending_approval",
            reason=reason
        )
        db.add(new_log)
        db.commit()
        db.refresh(new_log)
        
        # Create corresponding approval request
        approval_req = ApprovalRequest(log_id=new_log.id, status="pending")
        db.add(approval_req)
        db.commit()
        db.refresh(approval_req)
        
        await notify_log_update(new_log, db)
        return EvaluateResponse(
            decision="pending_approval", 
            reason=reason, 
            request_id=approval_req.id
        )

    # === DEFAULT: Allow ===
    new_log = Log(
        conversation_id=conv_id,
        tool_name=tool_name,
        arguments=json.dumps(args),
        decision="allow",
        reason="Tool call permitted by security policy."
    )
    db.add(new_log)
    db.commit()
    db.refresh(new_log)
    await notify_log_update(new_log, db)
    return EvaluateResponse(decision="allow")


# Poll Endpoint for Agent to query approval status
@app.get("/policy/approval-status/{request_id}")
async def get_approval_status(request_id: int, db: Session = Depends(get_db)):
    req = db.query(ApprovalRequest).filter(ApprovalRequest.id == request_id).first()
    if not req:
        raise HTTPException(status_code=404, detail="Approval request not found.")
    return {"status": req.status}

# CRUD Rules API
@app.get("/api/rules")
def get_rules(db: Session = Depends(get_db)):
    return db.query(Rule).all()

@app.post("/api/rules")
async def create_rule(rule_in: RuleCreateUpdate, db: Session = Depends(get_db)):
    rule = Rule(
        name=rule_in.name,
        type=rule_in.type,
        target=rule_in.target,
        config=json.dumps(rule_in.config),
        is_active=rule_in.is_active
    )
    db.add(rule)
    db.commit()
    db.refresh(rule)
    await notify_rules_update()
    return rule

@app.put("/api/rules/{rule_id}")
async def update_rule(rule_id: int, rule_in: RuleCreateUpdate, db: Session = Depends(get_db)):
    rule = db.query(Rule).filter(Rule.id == rule_id).first()
    if not rule:
        raise HTTPException(status_code=404, detail="Rule not found.")
    rule.name = rule_in.name
    rule.type = rule_in.type
    rule.target = rule_in.target
    rule.config = json.dumps(rule_in.config)
    rule.is_active = rule_in.is_active
    db.commit()
    db.refresh(rule)
    await notify_rules_update()
    return rule

@app.delete("/api/rules/{rule_id}")
async def delete_rule(rule_id: int, db: Session = Depends(get_db)):
    rule = db.query(Rule).filter(Rule.id == rule_id).first()
    if not rule:
        raise HTTPException(status_code=404, detail="Rule not found.")
    db.delete(rule)
    db.commit()
    await notify_rules_update()
    return {"status": "success"}

# Logs Endpoint
@app.get("/api/logs")
def get_logs(db: Session = Depends(get_db)):
    logs = db.query(Log).order_by(Log.timestamp.desc()).limit(100).all()
    # Format JSON strings
    result = []
    for log in logs:
        request_id = log.approval_request.id if log.approval_request else 0
        result.append({
            "id": log.id,
            "timestamp": log.timestamp.isoformat(),
            "conversation_id": log.conversation_id,
            "tool_name": log.tool_name,
            "arguments": json.loads(log.arguments),
            "decision": log.decision,
            "reason": log.reason,
            "request_id": request_id
        })
    return result

# Active Approvals Endpoint
@app.get("/api/approvals/pending")
def get_pending_approvals(db: Session = Depends(get_db)):
    reqs = db.query(ApprovalRequest).filter(ApprovalRequest.status == "pending").all()
    result = []
    for r in reqs:
        result.append({
            "id": r.id,
            "log_id": r.log_id,
            "tool_name": r.log.tool_name,
            "arguments": json.loads(r.log.arguments),
            "conversation_id": r.log.conversation_id,
            "created_at": r.created_at.isoformat()
        })
    return result

# Resolve Approvals
@app.post("/api/approvals/{request_id}/resolve")
async def resolve_approval(request_id: int, resolve: ApprovalResolve, db: Session = Depends(get_db)):
    req = db.query(ApprovalRequest).filter(ApprovalRequest.id == request_id).first()
    if not req:
        raise HTTPException(status_code=404, detail="Approval request not found.")
    
    if req.status != "pending":
        raise HTTPException(status_code=400, detail="Approval request has already been resolved.")
        
    req.status = resolve.status
    
    # Update corresponding log decision
    log = req.log
    if resolve.status == "approved":
        log.decision = "approved"
        log.reason = "Tool call approved by administrator."
    else:
        log.decision = "denied"
        log.reason = "Tool call denied by administrator."
        
    db.commit()
    db.refresh(req)
    db.refresh(log)
    
    # Broadcast resolution to dashboard
    await manager.broadcast({
        "type": "approval_resolved",
        "request_id": req.id,
        "status": req.status,
        "log": {
            "id": log.id,
            "timestamp": log.timestamp.isoformat(),
            "conversation_id": log.conversation_id,
            "tool_name": log.tool_name,
            "arguments": json.loads(log.arguments),
            "decision": log.decision,
            "reason": log.reason
        }
    })
    
    return {"status": "success"}

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("policy_engine.main:app", host="0.0.0.0", port=8001, reload=True)
