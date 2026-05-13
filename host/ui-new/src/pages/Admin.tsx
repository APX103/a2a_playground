import { useState, useEffect, useCallback } from "react";
import { Shield, KeyRound, Trash2, Edit3, Save, X, Bot, RefreshCw, AlertCircle } from "lucide-react";
import { client, type Agent } from "../api/client";

export default function Admin() {
  const [token, setToken] = useState(localStorage.getItem("admin_token") || "");
  const [isAuth, setIsAuth] = useState(false);
  const [agents, setAgents] = useState<Agent[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [editing, setEditing] = useState<string | null>(null);
  const [cardJson, setCardJson] = useState("");

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const data = await client.getAgents();
      setAgents(data);
      setIsAuth(true);
    } catch (e: unknown) {
      const msg = e instanceof Error ? e.message : String(e);
      if (msg.includes("401") || msg.includes("403")) {
        setError("Invalid or missing admin token");
        setIsAuth(false);
      } else {
        setError(msg);
      }
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (token) {
      localStorage.setItem("admin_token", token);
      load();
    }
  }, [token, load]);

  const saveToken = () => {
    localStorage.setItem("admin_token", token);
    load();
  };

  const deleteAgent = async (name: string) => {
    if (!confirm(`Delete agent "${name}"?`)) return;
    try {
      await client.deleteAgent(name);
      load();
    } catch (e: unknown) {
      alert("Failed: " + (e instanceof Error ? e.message : String(e)));
    }
  };

  const startEdit = (agent: Agent) => {
    setEditing(agent.name);
    // Fetch full agent details to get agent_card_json if available
    client.getAgent(agent.name).then((a) => {
      try {
        const card = JSON.parse((a as unknown as Record<string, string>).agent_card_json || "{}");
        setCardJson(JSON.stringify(card, null, 2));
      } catch {
        setCardJson("{}");
      }
    }).catch(() => setCardJson("{}"));
  };

  const saveCard = async (name: string) => {
    try {
      JSON.parse(cardJson); // validate
      await client.updateAgentCard(name, cardJson);
      setEditing(null);
      load();
    } catch (e: unknown) {
      alert("Invalid JSON or save failed: " + (e instanceof Error ? e.message : String(e)));
    }
  };

  if (!isAuth) {
    return (
      <div className="flex items-center justify-center h-full">
        <div className="w-full max-w-sm bg-surface border border-border rounded-xl p-6 shadow-sm">
          <div className="flex items-center gap-2 mb-4">
            <Shield className="w-5 h-5 text-primary" />
            <h2 className="text-lg font-bold">Admin Login</h2>
          </div>
          <p className="text-sm text-text-muted mb-4">Enter your admin token to manage agents.</p>
          <div className="flex gap-2">
            <div className="relative flex-1">
              <KeyRound className="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-text-muted" />
              <input
                type="password"
                value={token}
                onChange={(e) => setToken(e.target.value)}
                onKeyDown={(e) => e.key === "Enter" && saveToken()}
                placeholder="Admin token"
                className="w-full pl-9 pr-4 py-2 bg-bg border border-border rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-primary/30 focus:border-primary"
              />
            </div>
            <button
              onClick={saveToken}
              className="px-4 py-2 bg-primary text-white rounded-lg text-sm font-medium hover:bg-primary-hover transition-colors"
            >
              Login
            </button>
          </div>
          {error && (
            <div className="mt-3 flex items-center gap-2 text-sm text-danger">
              <AlertCircle className="w-4 h-4" />
              {error}
            </div>
          )}
        </div>
      </div>
    );
  }

  return (
    <div className="p-6 max-w-6xl mx-auto">
      <div className="flex items-center justify-between mb-6">
        <div className="flex items-center gap-3">
          <Shield className="w-6 h-6 text-primary" />
          <h1 className="text-2xl font-bold">Admin</h1>
        </div>
        <div className="flex items-center gap-3">
          <button
            onClick={load}
            className="flex items-center gap-2 px-3 py-2 border border-border rounded-lg text-sm hover:bg-border transition-colors"
          >
            <RefreshCw className="w-4 h-4" />
            Refresh
          </button>
          <button
            onClick={() => { setToken(""); localStorage.removeItem("admin_token"); setIsAuth(false); }}
            className="text-sm text-text-muted hover:text-text"
          >
            Logout
          </button>
        </div>
      </div>

      {error && (
        <div className="mb-4 flex items-center gap-2 text-sm text-danger bg-danger/5 border border-danger/20 px-4 py-2 rounded-lg">
          <AlertCircle className="w-4 h-4" />
          {error}
        </div>
      )}

      <div className="bg-surface border border-border rounded-xl overflow-hidden">
        <table className="w-full text-sm">
          <thead className="bg-border-light border-b border-border">
            <tr>
              <th className="text-left px-4 py-3 font-semibold text-text-muted">Agent</th>
              <th className="text-left px-4 py-3 font-semibold text-text-muted">Status</th>
              <th className="text-left px-4 py-3 font-semibold text-text-muted">Type</th>
              <th className="text-left px-4 py-3 font-semibold text-text-muted">Version</th>
              <th className="text-left px-4 py-3 font-semibold text-text-muted">Description</th>
              <th className="text-right px-4 py-3 font-semibold text-text-muted">Actions</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-border">
            {loading && (
              <tr>
                <td colSpan={6} className="px-4 py-8 text-center text-text-muted">Loading...</td>
              </tr>
            )}
            {!loading && agents.length === 0 && (
              <tr>
                <td colSpan={6} className="px-4 py-8 text-center text-text-muted">No agents</td>
              </tr>
            )}
            {agents.map((a) => (
              <tr key={a.name} className="hover:bg-bg transition-colors">
                <td className="px-4 py-3">
                  <div className="flex items-center gap-2">
                    <Bot className="w-4 h-4 text-text-muted" />
                    <span className="font-medium">{a.name}</span>
                  </div>
                </td>
                <td className="px-4 py-3">
                  <span className={`text-xs px-2 py-0.5 rounded-full border ${
                    a.status === "connected"
                      ? "bg-success/10 text-success border-success/20"
                      : a.status === "error"
                      ? "bg-danger/10 text-danger border-danger/20"
                      : "bg-text-muted/10 text-text-muted border-text-muted/20"
                  }`}>
                    {a.status}
                  </span>
                </td>
                <td className="px-4 py-3 text-text-muted">{a.type || "—"}</td>
                <td className="px-4 py-3 text-text-muted">{a.version || "—"}</td>
                <td className="px-4 py-3 text-text-muted max-w-xs truncate">{a.description || "—"}</td>
                <td className="px-4 py-3 text-right">
                  <div className="flex items-center justify-end gap-2">
                    <button
                      onClick={() => startEdit(a)}
                      className="p-1.5 rounded-lg border border-border hover:bg-border text-text-muted hover:text-text transition-colors"
                      title="Edit Agent Card"
                    >
                      <Edit3 className="w-3.5 h-3.5" />
                    </button>
                    {a.status !== "connected" && (
                      <button
                        onClick={() => deleteAgent(a.name)}
                        className="p-1.5 rounded-lg border border-danger/30 hover:bg-danger/10 text-danger transition-colors"
                        title="Delete Agent"
                      >
                        <Trash2 className="w-3.5 h-3.5" />
                      </button>
                    )}
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {/* Edit Modal */}
      {editing && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4">
          <div className="bg-surface border border-border rounded-xl w-full max-w-2xl shadow-lg flex flex-col max-h-[80vh]">
            <div className="flex items-center justify-between px-5 py-4 border-b border-border">
              <h3 className="font-semibold">Edit Agent Card: {editing}</h3>
              <button onClick={() => setEditing(null)} className="text-text-muted hover:text-text">
                <X className="w-5 h-5" />
              </button>
            </div>
            <div className="p-5 flex-1 overflow-y-auto">
              <p className="text-xs text-text-muted mb-2">
                This platform proxies the A2A agent card. Editing here updates the stored card without affecting the real agent.
              </p>
              <textarea
                value={cardJson}
                onChange={(e) => setCardJson(e.target.value)}
                className="w-full h-96 bg-bg border border-border rounded-lg p-3 text-xs font-mono focus:outline-none focus:ring-2 focus:ring-primary/30 focus:border-primary"
              />
            </div>
            <div className="flex justify-end gap-2 px-5 py-4 border-t border-border">
              <button
                onClick={() => setEditing(null)}
                className="px-4 py-2 border border-border rounded-lg text-sm hover:bg-border transition-colors"
              >
                Cancel
              </button>
              <button
                onClick={() => saveCard(editing)}
                className="flex items-center gap-2 px-4 py-2 bg-primary text-white rounded-lg text-sm font-medium hover:bg-primary-hover transition-colors"
              >
                <Save className="w-4 h-4" />
                Save
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
