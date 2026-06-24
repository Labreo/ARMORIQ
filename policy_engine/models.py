import datetime
import json
from sqlalchemy import create_engine, Column, Integer, String, Boolean, DateTime, ForeignKey, Text
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker, relationship

DATABASE_URL = "sqlite:///./policy_rules.db"

engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

class Rule(Base):
    __tablename__ = "rules"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, nullable=False)
    type = Column(String, nullable=False)  # block_tool, require_approval, path_restriction, token_budget
    target = Column(String, nullable=False)  # e.g., "sandbox__run_bash", "fetch", or "*"
    config = Column(Text, default="{}")     # JSON config like {"allowed_prefix": "sandbox/"}
    is_active = Column(Boolean, default=True)

    def get_config(self):
        try:
            return json.loads(self.config) if self.config else {}
        except Exception:
            return {}

class Log(Base):
    __tablename__ = "logs"

    id = Column(Integer, primary_key=True, index=True)
    timestamp = Column(DateTime, default=datetime.datetime.utcnow)
    conversation_id = Column(String, index=True)
    tool_name = Column(String, nullable=False)
    arguments = Column(Text, nullable=False)  # JSON arguments
    decision = Column(String, nullable=False)  # allow, block, pending_approval, approved, denied
    reason = Column(String, nullable=True)

    approval_request = relationship("ApprovalRequest", back_populates="log", uselist=False)

class ApprovalRequest(Base):
    __tablename__ = "approval_requests"

    id = Column(Integer, primary_key=True, index=True)
    log_id = Column(Integer, ForeignKey("logs.id"))
    status = Column(String, default="pending")  # pending, approved, denied
    created_at = Column(DateTime, default=datetime.datetime.utcnow)

    log = relationship("Log", back_populates="approval_request")

def init_db():
    Base.metadata.create_all(bind=engine)
    
    # Pre-populate with default rules if empty
    db = SessionLocal()
    try:
        if db.query(Rule).count() == 0:
            default_rules = [
                Rule(
                    name="Block run_bash entirely",
                    type="block_tool",
                    target="sandbox__run_bash",
                    config="{}",
                    is_active=True
                ),
                Rule(
                    name="Require Approval for Python Execution",
                    type="require_approval",
                    target="sandbox__run_python",
                    config="{}",
                    is_active=True
                ),
                Rule(
                    name="Sandbox Folder Boundary Constraint",
                    type="path_restriction",
                    target="*",
                    config=json.dumps({"allowed_path_prefix": "sandbox/"}),
                    is_active=True
                ),
                Rule(
                    name="Token Budget Limit",
                    type="token_budget",
                    target="*",
                    config=json.dumps({"max_tokens": 15000}),
                    is_active=True
                )
            ]
            db.add_all(default_rules)
            db.commit()
    finally:
        db.close()
