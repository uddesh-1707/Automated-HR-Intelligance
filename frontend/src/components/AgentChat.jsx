import { useEffect, useRef, useState } from "react";
import { apiRequest } from "../services/api";
import { emitDataChanged } from "../services/events";

const EMPLOYEE_PROMPTS = ["How many leaves do I have?", "My attendance this month", "Latest payslip", "Apply CL tomorrow because of a family function"];
const HR_PROMPTS = ["Pending leave requests", "Who is on leave today?", "Headcount", "Unread notifications"];

/** One proposed change. Nothing happens until the person presses Confirm. */
function ActionCard({ action, onChange }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function decide(kind) {
    setBusy(true);
    setError("");
    try {
      const updated = await apiRequest(`/agent/actions/${action.id}/${kind}`, { method: "POST" });
      onChange(updated);
      if (updated.status === "executed") emitDataChanged("agent");
    } catch (err) {
      setError(err.message);
      if (err.status === 409 || err.status === 403) onChange({ ...action, status: "failed", error: err.message });
    } finally {
      setBusy(false);
    }
  }

  const open = action.status === "proposed";
  return (
    <div className={`agent-action agent-action-${action.status}`} aria-label="Suggested change">
      <div className="eyebrow">{open ? "NEEDS YOUR CONFIRMATION" : action.status.toUpperCase()}</div>
      <p>{action.summary}</p>
      {action.status === "executed" && <small className="muted">Done.</small>}
      {action.error && <small className="agent-action-error">{action.error}</small>}
      {error && !action.error && <small className="agent-action-error">{error}</small>}
      {open && (
        <div className="form-actions">
          <button type="button" className="button button-quiet" disabled={busy} onClick={() => decide("cancel")}>Cancel</button>
          <button type="button" className="button button-primary" disabled={busy} onClick={() => decide("confirm")}>{busy ? "Working…" : "Confirm"}</button>
        </div>
      )}
    </div>
  );
}

/** Chat with the HR assistant. Used as a floating panel (employees) and as a page (HR). */
export default function AgentChat({ isHr = false, floating = false, onClose }) {
  const [messages, setMessages] = useState([]);
  const [conversationId, setConversationId] = useState(null);
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState("");
  const endRef = useRef(null);

  useEffect(() => { endRef.current?.scrollIntoView?.({ block: "end" }); }, [messages]);

  async function send(text) {
    const message = text.trim();
    if (!message || sending) return;
    setInput("");
    setError("");
    setSending(true);
    setMessages(current => [...current, { role: "user", content: message }]);
    try {
      const result = await apiRequest("/agent/chat", { method: "POST", body: { message, conversation_id: conversationId } });
      setConversationId(result.conversation_id);
      setMessages(current => [...current, { role: "assistant", content: result.reply, actions: result.actions, mode: result.mode }]);
    } catch (err) {
      setError(err.message);
    } finally {
      setSending(false);
    }
  }

  function updateAction(updated) {
    setMessages(current => current.map(item => (
      item.actions ? { ...item, actions: item.actions.map(a => (a.id === updated.id ? { ...a, ...updated } : a)) } : item
    )));
  }

  function newChat() {
    setMessages([]);
    setConversationId(null);
    setError("");
  }

  const prompts = isHr ? HR_PROMPTS : EMPLOYEE_PROMPTS;
  return (
    <section className={`panel agent-chat${floating ? " assistant-floating-panel" : ""}`} aria-label="HR assistant">
      <div className="panel-heading">
        <div><div className="eyebrow">HR ASSISTANT</div><h2>Ask about {isHr ? "leave, people and notifications" : "your leave, attendance and pay"}</h2></div>
        <div className="agent-chat-tools">
          {messages.length > 0 && <button type="button" className="button button-quiet" onClick={newChat}>New chat</button>}
          {floating && onClose && <button type="button" className="icon-button" aria-label="Close HR assistant" onClick={onClose}>×</button>}
        </div>
      </div>
      <div className="agent-messages" aria-live="polite">
        {messages.length === 0 && (
          <div className="agent-empty">
            <p className="muted">Changes I suggest wait for you to press Confirm.</p>
            <div className="assistant-job-choices">
              {prompts.map(prompt => <button key={prompt} type="button" className="button button-quiet" onClick={() => send(prompt)}>{prompt}</button>)}
            </div>
          </div>
        )}
        {messages.map((item, index) => (
          <div key={index} className={`agent-message agent-message-${item.role}`}>
            <div className="agent-bubble">{item.content}</div>
            {item.actions?.map(action => <ActionCard key={action.id} action={action} onChange={updateAction} />)}
          </div>
        ))}
        {sending && <div className="loading-row"><span className="spinner" />Thinking…</div>}
        <div ref={endRef} />
      </div>
      {error && <p className="alert alert-error">{error}</p>}
      <form className="agent-input" onSubmit={event => { event.preventDefault(); send(input); }}>
        <input aria-label="Message the HR assistant" maxLength="1000" value={input} onChange={event => setInput(event.target.value)}
          placeholder={isHr ? "e.g. Pending leave requests" : "e.g. How many leaves do I have?"} />
        <button className="button button-primary" disabled={sending || !input.trim()}>Send</button>
      </form>
    </section>
  );
}
