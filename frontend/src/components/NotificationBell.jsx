import { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { apiRequest, getAccessToken, websocketUrl } from "../services/api";

const POLL_MS = 60000; // fallback when the live connection is down; a push arrives at once when it is up
const MAX_RETRY_MS = 60000;

function timeAgo(value) {
  const minutes = Math.round((Date.now() - new Date(value).getTime()) / 60000);
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `${hours} h ago`;
  return new Date(value).toLocaleDateString();
}

/** Bell with an unread badge. Used in both the HR and the employee layouts; each user only sees their own. */
export default function NotificationBell() {
  const navigate = useNavigate();
  const [unread, setUnread] = useState(0);
  const [open, setOpen] = useState(false);
  const [items, setItems] = useState(null);
  const [error, setError] = useState("");
  const wrapper = useRef(null);

  const refreshCount = useCallback(() => {
    apiRequest("/notifications/unread-count").then(result => setUnread(result.unread)).catch(() => {});
  }, []);

  const loadItems = useCallback(() => {
    setError("");
    apiRequest("/notifications?page_size=10")
      .then(result => { setItems(result.items); setUnread(result.unread); })
      .catch(err => setError(err.message));
  }, []);

  // Unread count: once now, then polling as a fallback.
  useEffect(() => {
    refreshCount();
    const timer = setInterval(refreshCount, POLL_MS);
    return () => clearInterval(timer);
  }, [refreshCount]);

  // Live updates. The token goes in the first message, never in the URL.
  useEffect(() => {
    if (typeof window.WebSocket !== "function") return undefined;
    let socket = null;
    let retryTimer = null;
    let delay = 2000;
    let stopped = false;
    function connect() {
      const token = getAccessToken();
      if (!token || stopped) return;
      socket = new window.WebSocket(websocketUrl("/notifications/stream"));
      socket.onopen = () => socket.send(JSON.stringify({ type: "auth", token }));
      socket.onmessage = event => {
        let message;
        try { message = JSON.parse(event.data); } catch { return; }
        if (message.type === "ready") delay = 2000;
        if (message.type === "notification") {
          setUnread(count => count + 1);
          setItems(current => (current ? [message.notification, ...current].slice(0, 10) : current));
        }
      };
      socket.onclose = event => {
        // 1008: the server refused the session (disabled account, bad token). Polling still covers the bell.
        if (stopped || event?.code === 1008 || !getAccessToken()) return;
        retryTimer = setTimeout(connect, delay); // also reconnects with a fresh token after expiry
        delay = Math.min(delay * 2, MAX_RETRY_MS);
      };
    }
    connect();
    return () => {
      stopped = true;
      clearTimeout(retryTimer);
      if (socket) socket.close();
    };
  }, []);

  // Close the panel on an outside click or Escape.
  useEffect(() => {
    if (!open) return undefined;
    function onClick(event) { if (wrapper.current && !wrapper.current.contains(event.target)) setOpen(false); }
    function onKey(event) { if (event.key === "Escape") setOpen(false); }
    document.addEventListener("mousedown", onClick);
    document.addEventListener("keydown", onKey);
    return () => { document.removeEventListener("mousedown", onClick); document.removeEventListener("keydown", onKey); };
  }, [open]);

  function toggle() {
    const next = !open;
    setOpen(next);
    if (next) loadItems();
  }

  async function openItem(item) {
    if (!item.read_at) {
      try {
        await apiRequest(`/notifications/${item.id}/read`, { method: "POST" });
        setItems(current => current.map(entry => (entry.id === item.id ? { ...entry, read_at: new Date().toISOString() } : entry)));
        setUnread(count => Math.max(0, count - 1));
      } catch {
        // Reading is a convenience; still go where the notification points.
      }
    }
    setOpen(false);
    if (item.link) navigate(item.link);
  }

  async function markAll() {
    try {
      await apiRequest("/notifications/read-all", { method: "POST" });
      setItems(current => (current || []).map(entry => ({ ...entry, read_at: entry.read_at || new Date().toISOString() })));
      setUnread(0);
    } catch (err) {
      setError(err.message);
    }
  }

  return (
    <div className="notification-bell" ref={wrapper}>
      <button type="button" className="icon-button bell-button" aria-label={unread ? `Notifications, ${unread} unread` : "Notifications"} aria-expanded={open} onClick={toggle}>
        <span aria-hidden="true">🔔</span>
        {unread > 0 && <span className="bell-badge" aria-hidden="true">{unread > 99 ? "99+" : unread}</span>}
      </button>
      {open && (
        <div className="notification-panel" role="dialog" aria-label="Notifications">
          <div className="notification-panel-head">
            <b>Notifications</b>
            {unread > 0 && <button type="button" className="text-link" onClick={markAll}>Mark all read</button>}
          </div>
          {error && <p className="muted">{error}</p>}
          {!items ? <div className="loading-row"><span className="spinner" />Loading…</div> : items.length === 0 ? (
            <p className="muted notification-empty">You're all caught up.</p>
          ) : (
            <ul className="notification-list">
              {items.map(item => (
                <li key={item.id}>
                  <button type="button" className={item.read_at ? "" : "unread"} onClick={() => openItem(item)}>
                    <b>{item.title}</b>
                    {item.body && <span>{item.body}</span>}
                    <small>{timeAgo(item.created_at)}</small>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}
