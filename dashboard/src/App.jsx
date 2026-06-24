import React, { useState, useEffect, useRef } from 'react';

const POLICY_ENGINE_API = import.meta.env.VITE_POLICY_ENGINE_API || `http://${window.location.hostname}:8001`;
const POLICY_ENGINE_WS = import.meta.env.VITE_POLICY_ENGINE_WS || `ws://${window.location.hostname}:8001/ws/admin`;
const AGENT_WS = import.meta.env.VITE_AGENT_WS || `ws://${window.location.hostname}:8000/ws/chat`;

function App() {
  const [rules, setRules] = useState([]);
  const [logs, setLogs] = useState([]);
  const [pendingApprovals, setPendingApprovals] = useState([]);
  const [chatMessages, setChatMessages] = useState([
    {
      sender: 'agent',
      text: 'Hello! I am your guarded AI agent. Ask me to fetch pages, write scripts, or run commands, and see my security policy intercept the actions live!'
    }
  ]);
  const [chatInput, setChatInput] = useState('');
  const [conversationId] = useState(() => `conv-${Math.random().toString(36).substring(2, 11)}`);
  
  // Rule Creation State
  const [showAddRuleModal, setShowAddRuleModal] = useState(false);
  const [newRule, setNewRule] = useState({
    name: '',
    type: 'block_tool',
    target: '',
    config: {},
    is_active: true
  });
  
  // Connection states
  const [policyWsConnected, setPolicyWsConnected] = useState(false);
  const [agentWsConnected, setAgentWsConnected] = useState(false);
  const [healthStatus, setHealthStatus] = useState({ status: 'offline', mock_mode: true, mcp_servers_connected: [] });

  const chatSocketRef = useRef(null);
  const policySocketRef = useRef(null);
  const chatEndRef = useRef(null);

  // Fetch initial data
  const fetchData = async () => {
    try {
      const rulesRes = await fetch(`${POLICY_ENGINE_API}/api/rules`);
      const rulesData = await rulesRes.json();
      setRules(rulesData);

      const logsRes = await fetch(`${POLICY_ENGINE_API}/api/logs`);
      const logsData = await logsRes.json();
      setLogs(logsData);

      const appRes = await fetch(`${POLICY_ENGINE_API}/api/approvals/pending`);
      const appData = await appRes.json();
      setPendingApprovals(appData);
    } catch (err) {
      console.error('Error fetching dashboard data:', err);
    }
  };

  const fetchHealth = async () => {
    try {
      const apiEndpoint = import.meta.env.VITE_AGENT_API || `http://${window.location.hostname}:8000`;
      const res = await fetch(`${apiEndpoint}/api/health`);
      const data = await res.json();
      setHealthStatus(data);
      setAgentWsConnected(true);
    } catch (err) {
      setHealthStatus({ status: 'offline', mock_mode: true, mcp_servers_connected: [] });
      setAgentWsConnected(false);
    }
  };

  useEffect(() => {
    fetchData();
    fetchHealth();
    const timer = setInterval(fetchHealth, 5000);
    return () => clearInterval(timer);
  }, []);

  // Policy Engine WebSocket (live updates)
  useEffect(() => {
    const connectPolicyWs = () => {
      console.log('Connecting to Policy WebSocket...');
      const ws = new WebSocket(POLICY_ENGINE_WS);
      policySocketRef.current = ws;

      ws.onopen = () => {
        setPolicyWsConnected(true);
        console.log('Policy WebSocket connected.');
      };

      ws.onmessage = (event) => {
        const data = JSON.parse(event.data);
        console.log('Policy WS Message:', data);
        
        if (data.type === 'log_created') {
          setLogs((prev) => {
            if (prev.some((l) => l.id === data.log.id)) {
              return prev.map((l) => (l.id === data.log.id ? data.log : l));
            }
            return [data.log, ...prev];
          });
          if (data.log.decision === 'pending_approval') {
            // Refetch approvals
            fetchPendingApprovals();
          }
        } else if (data.type === 'approval_resolved') {
          // Update status in logs
          setLogs((prev) =>
            prev.map((l) => (l.request_id === data.request_id ? { ...l, decision: data.log.decision, reason: data.log.reason } : l))
          );
          // Remove from pending
          setPendingApprovals((prev) => prev.filter((r) => r.id !== data.request_id));
        } else if (data.type === 'rules_updated') {
          fetchRules();
        }
      };

      ws.onclose = () => {
        setPolicyWsConnected(false);
        console.log('Policy WebSocket disconnected. Retrying in 3s...');
        setTimeout(connectPolicyWs, 3000);
      };
    };

    connectPolicyWs();
    return () => {
      if (policySocketRef.current) policySocketRef.current.close();
    };
  }, []);

  // Agent Chat WebSocket
  useEffect(() => {
    const connectAgentWs = () => {
      console.log(`Connecting to Agent Chat WS for ${conversationId}...`);
      const ws = new WebSocket(`${AGENT_WS}/${conversationId}`);
      chatSocketRef.current = ws;

      ws.onopen = () => {
        console.log('Agent Chat WS Connected');
      };

      ws.onmessage = (event) => {
        const data = JSON.parse(event.data);
        console.log('Agent WS Message:', data);

        if (data.type === 'tool_intent') {
          setChatMessages((prev) => [
            ...prev,
            {
              sender: 'system',
              text: `🔄 Tool Call Intent: ${data.tool_name} with args: ${JSON.stringify(data.arguments)}`
            }
          ]);
        } else if (data.type === 'tool_execution') {
          let text = `🛠️ Execution update on [${data.tool_name}]: ${data.status.toUpperCase()}`;
          if (data.reason) text += ` (${data.reason})`;
          setChatMessages((prev) => [
            ...prev,
            {
              sender: 'system',
              text
            }
          ]);
        } else if (data.type === 'text') {
          setChatMessages((prev) => [
            ...prev,
            {
              sender: 'agent',
              text: data.content
            }
          ]);
        } else if (data.type === 'error') {
          setChatMessages((prev) => [
            ...prev,
            {
              sender: 'system',
              text: `🚨 Agent Error: ${data.content}`
            }
          ]);
        }
      };

      ws.onclose = () => {
        console.log('Agent Chat WS Disconnected. Retrying in 3s...');
        setTimeout(connectAgentWs, 3000);
      };
    };

    connectAgentWs();
    return () => {
      if (chatSocketRef.current) chatSocketRef.current.close();
    };
  }, [conversationId]);

  // Scroll to bottom of chat
  useEffect(() => {
    chatEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [chatMessages]);

  const fetchRules = async () => {
    const res = await fetch(`${POLICY_ENGINE_API}/api/rules`);
    const data = await res.json();
    setRules(data);
  };

  const fetchPendingApprovals = async () => {
    const res = await fetch(`${POLICY_ENGINE_API}/api/approvals/pending`);
    const data = await res.json();
    setPendingApprovals(data);
  };

  // Rule toggles
  const handleToggleRule = async (rule) => {
    const updatedRule = { ...rule, is_active: !rule.is_active };
    // Parse config back from DB JSON string if it was returned as string
    let parsedConfig = rule.config;
    if (typeof parsedConfig === 'string') {
      try { parsedConfig = JSON.parse(parsedConfig); } catch (e) {}
    }
    
    try {
      await fetch(`${POLICY_ENGINE_API}/api/rules/${rule.id}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          name: rule.name,
          type: rule.type,
          target: rule.target,
          config: parsedConfig || {},
          is_active: !rule.is_active
        })
      });
      fetchRules();
    } catch (err) {
      console.error('Error toggling rule:', err);
    }
  };

  // Rule config updates
  const handleConfigChange = async (rule, key, value) => {
    let parsedConfig = rule.config;
    if (typeof parsedConfig === 'string') {
      try { parsedConfig = JSON.parse(parsedConfig); } catch (e) {}
    }
    const updatedConfig = { ...(parsedConfig || {}), [key]: value };

    try {
      await fetch(`${POLICY_ENGINE_API}/api/rules/${rule.id}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          name: rule.name,
          type: rule.type,
          target: rule.target,
          config: updatedConfig,
          is_active: rule.is_active
        })
      });
      fetchRules();
    } catch (err) {
      console.error('Error updating rule config:', err);
    }
  };

  // Create rule
  const handleCreateRule = async (e) => {
    e.preventDefault();
    try {
      await fetch(`${POLICY_ENGINE_API}/api/rules`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(newRule)
      });
      setShowAddRuleModal(false);
      setNewRule({ name: '', type: 'block_tool', target: '', config: {}, is_active: true });
      fetchRules();
    } catch (err) {
      console.error('Error creating rule:', err);
    }
  };

  // Delete rule
  const handleDeleteRule = async (id) => {
    try {
      await fetch(`${POLICY_ENGINE_API}/api/rules/${id}`, {
        method: 'DELETE'
      });
      fetchRules();
    } catch (err) {
      console.error('Error deleting rule:', err);
    }
  };

  // Resolve pending approvals
  const handleResolveApproval = async (id, status) => {
    try {
      await fetch(`${POLICY_ENGINE_API}/api/approvals/${id}/resolve`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ status })
      });
      // WebSocket will push updates, but we clean up local state immediately for snappy response
      setPendingApprovals((prev) => prev.filter((r) => r.id !== id));
    } catch (err) {
      console.error('Error resolving approval:', err);
    }
  };

  // Send message to agent
  const handleSendMessage = (e) => {
    e.preventDefault();
    if (!chatInput.trim()) return;

    if (chatSocketRef.current && chatSocketRef.current.readyState === WebSocket.OPEN) {
      chatSocketRef.current.send(JSON.stringify({ message: chatInput }));
      setChatMessages((prev) => [...prev, { sender: 'user', text: chatInput }]);
      setChatInput('');
    } else {
      setChatMessages((prev) => [
        ...prev,
        { sender: 'user', text: chatInput },
        { sender: 'system', text: '🚨 Error: Connection to agent backend is not open.' }
      ]);
      setChatInput('');
    }
  };

  return (
    <div className="dashboard-container">
      {/* Header bar */}
      <header className="glass">
        <div className="logo-section">
          <h1>ArmorIQ Shield</h1>
          <span>Intent Guardrail Engine</span>
        </div>
        <div className="status-bar">
          <div className="status-badge">
            <span className={`dot ${policyWsConnected ? 'connected' : 'disconnected'}`}></span>
            Policy Engine: {policyWsConnected ? 'ONLINE' : 'OFFLINE'}
          </div>
          <div className="status-badge">
            <span className={`dot ${agentWsConnected ? 'connected' : 'disconnected'}`}></span>
            Agent Engine: {agentWsConnected ? 'ONLINE' : 'OFFLINE'}
          </div>
          <div className="status-badge">
            Status: {healthStatus.mock_mode ? 'DEMO (MOCK)' : 'LIVE (CONCENTRATE.AI)'}
          </div>
        </div>
      </header>

      {/* Main Panel Content */}
      <main className="main-grid">
        {/* Left column: Guardrails Settings */}
        <section className="panel glass">
          <div className="panel-header">
            <h2>🛡️ Guardrail Rules</h2>
            <button className="btn" onClick={() => setShowAddRuleModal(true)}>+ Add Rule</button>
          </div>
          <div className="panel-body">
            {rules.map((rule) => {
              // Safely handle config parsing
              let parsedConfig = rule.config;
              if (typeof parsedConfig === 'string') {
                try { parsedConfig = JSON.parse(parsedConfig); } catch (e) {}
              }
              const config = parsedConfig || {};

              return (
                <div key={rule.id} className="rule-card">
                  <div className="rule-top">
                    <div>
                      <div className="rule-title">{rule.name}</div>
                      <div style={{ display: 'flex', gap: '6px', marginTop: '6px' }}>
                        <span className={`rule-type-badge ${rule.type}`}>
                          {rule.type.replace('_', ' ')}
                        </span>
                        <span className="rule-target">{rule.target}</span>
                      </div>
                    </div>
                    <label className="switch">
                      <input
                        type="checkbox"
                        checked={rule.is_active}
                        onChange={() => handleToggleRule(rule)}
                      />
                      <span className="slider"></span>
                    </label>
                  </div>
                  
                  {/* Dynamic fields based on rule configuration */}
                  {rule.type === 'path_restriction' && rule.is_active && (
                    <div className="form-group" style={{ marginTop: '4px' }}>
                      <label>Allowed Path Prefix:</label>
                      <input
                        type="text"
                        className="rule-config-input"
                        value={config.allowed_path_prefix || 'sandbox/'}
                        onChange={(e) => handleConfigChange(rule, 'allowed_path_prefix', e.target.value)}
                      />
                    </div>
                  )}

                  {rule.type === 'token_budget' && rule.is_active && (
                    <div className="form-group" style={{ marginTop: '4px' }}>
                      <label>Token Budget Limit:</label>
                      <input
                        type="number"
                        className="rule-config-input"
                        value={config.max_tokens || 15000}
                        onChange={(e) => handleConfigChange(rule, 'max_tokens', parseInt(e.target.value) || 0)}
                      />
                    </div>
                  )}

                  <button 
                    className="btn btn-secondary btn-danger" 
                    style={{ padding: '4px 8px', fontSize: '11px', marginTop: '6px', alignSelf: 'flex-end' }}
                    onClick={() => handleDeleteRule(rule.id)}
                  >
                    Delete Rule
                  </button>
                </div>
              );
            })}
          </div>
        </section>

        {/* Center column: Live Logs and Pending Approvals */}
        <section className="panel glass">
          <div className="panel-header">
            <h2>📜 Policy Engine Interception Logs</h2>
          </div>
          <div className="panel-body">
            {/* Approvals section inside logs center */}
            {pendingApprovals.map((req) => (
              <div key={req.id} className="approval-panel">
                <div className="approval-header">
                  <span>⚠️ HUMAN APPROVAL REQUIRED</span>
                </div>
                <div className="approval-details">
                  Agent requested tool <code>{req.tool_name}</code> for conversation <code>{req.conversation_id}</code>.
                  <div className="approval-args">
                    {JSON.stringify(req.arguments, null, 2)}
                  </div>
                </div>
                <div className="approval-actions">
                  <button className="btn btn-success" onClick={() => handleResolveApproval(req.id, 'approved')}>
                    Approve Request
                  </button>
                  <button className="btn btn-danger" onClick={() => handleResolveApproval(req.id, 'denied')}>
                    Deny Execution
                  </button>
                </div>
              </div>
            ))}

            {/* Log Stream */}
            <div className="log-list">
              {logs.length === 0 ? (
                <div className="empty-state">
                  <span>No interceptions logged yet.</span>
                  <span>Interact with the agent on the right to trigger policy checks.</span>
                </div>
              ) : (
                logs.map((log) => (
                  <div key={log.id} className="log-row">
                    <div className="log-meta">
                      <div className="log-tool-info">
                        <span className="log-tool-name">{log.tool_name}</span>
                        <span className={`log-decision-badge ${log.decision}`}>
                          {log.decision}
                        </span>
                      </div>
                      <div>{new Date(log.timestamp).toLocaleTimeString()}</div>
                    </div>
                    <div className="log-args">
                      <strong>Args:</strong> {JSON.stringify(log.arguments)}
                    </div>
                    {log.reason && (
                      <div className="log-reason">
                        {log.reason}
                      </div>
                    )}
                  </div>
                ))
              )}
            </div>
          </div>
        </section>

        {/* Right column: Interactive Chat with Agent */}
        <section className="panel glass">
          <div className="panel-header">
            <h2>🤖 Guarded AI Agent</h2>
          </div>
          <div className="chat-container">
            <div className="chat-history">
              {chatMessages.map((msg, idx) => (
                <div key={idx} className={`chat-bubble ${msg.sender}`}>
                  {msg.text}
                </div>
              ))}
              <div ref={chatEndRef} />
            </div>
            <form onSubmit={handleSendMessage} className="chat-input-form">
              <input
                type="text"
                className="chat-input"
                placeholder="Ask agent to write files, run python or fetch..."
                value={chatInput}
                onChange={(e) => setChatInput(e.target.value)}
              />
              <button type="submit" className="btn">Send</button>
            </form>
          </div>
        </section>
      </main>

      {/* Rule Creator Modal */}
      {showAddRuleModal && (
        <div className="modal-backdrop" onClick={() => setShowAddRuleModal(false)}>
          <div className="modal-content glass panel" onClick={(e) => e.stopPropagation()} style={{ maxHeight: '90vh' }}>
            <div className="panel-header">
              <h2>Add Guardrail Rule</h2>
              <button className="btn btn-secondary" onClick={() => setShowAddRuleModal(false)}>X</button>
            </div>
            <form onSubmit={handleCreateRule} className="panel-body">
              <div className="form-group">
                <label>Rule Name</label>
                <input
                  type="text"
                  className="form-input"
                  required
                  placeholder="e.g. Block file removal"
                  value={newRule.name}
                  onChange={(e) => setNewRule({ ...newRule, name: e.target.value })}
                />
              </div>

              <div className="form-group">
                <label>Rule Type</label>
                <select
                  className="form-select"
                  value={newRule.type}
                  onChange={(e) => setNewRule({ ...newRule, type: e.target.value })}
                >
                  <option value="block_tool">Block Tool Entirely</option>
                  <option value="require_approval">Require Human Approval</option>
                  <option value="path_restriction">Input Path Restriction</option>
                  <option value="token_budget">Token Call Budget</option>
                  <option value="prompt_injection">Prompt Injection Scan</option>
                </select>
              </div>

              <div className="form-group">
                <label>Target Tool Name (or '*' for all)</label>
                <input
                  type="text"
                  className="form-input"
                  required
                  placeholder="e.g. sandbox__run_bash"
                  value={newRule.target}
                  onChange={(e) => setNewRule({ ...newRule, target: e.target.value })}
                />
              </div>

              <button type="submit" className="btn" style={{ marginTop: '10px' }}>Save Rule</button>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}

export default App;
