import { useState, useEffect, useRef, useCallback } from "react";
import { useSearchParams } from "react-router-dom";
import { Send, Plus, Loader2, Bot, User, AlertCircle, Clock, History } from "lucide-react";
import { client, type Agent, type ContextItem, type ContextMessage } from "../api/client";

function generateUUID(): string {
  if (typeof crypto !== "undefined" && crypto.randomUUID) {
    return crypto.randomUUID();
  }
  return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, (c) => {
    const r = (Math.random() * 16) | 0;
    const v = c === "x" ? r : (r & 0x3) | 0x8;
    return v.toString(16);
  });
}

interface Message {
  role: "user" | "assistant" | "system" | "error";
  text: string;
  time: number;
}

export default function Chat() {
  const [searchParams, setSearchParams] = useSearchParams();

  const agentParam = searchParams.get("agent") || "";
  const contextParam = searchParams.get("context") || "";

  const [agents, setAgents] = useState<Agent[]>([]);
  const [contexts, setContexts] = useState<ContextItem[]>([]);
  const [allContexts, setAllContexts] = useState<ContextItem[]>([]);
  const [selectedAgent, setSelectedAgent] = useState(agentParam);
  const [selectedContext, setSelectedContext] = useState(contextParam);
  const [messages, setMessages] = useState<Message[]>([]);
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);
  const [status, setStatus] = useState("Ready");
  const [showContextSelect, setShowContextSelect] = useState(false);
  const scrollRef = useRef<HTMLDivElement>(null);
  const abortRef = useRef<boolean>(false);

  const loadAgents = useCallback(async () => {
    try {
      const data = await client.getAgents();
      setAgents(data);
    } catch (e) {
      console.error(e);
    }
  }, []);

  const loadContexts = useCallback(async (agentName: string) => {
    if (!agentName) {
      setContexts([]);
      return;
    }
    try {
      const data = await client.getContexts(agentName);
      setContexts(data);
    } catch (e) {
      console.error(e);
    }
  }, []);

  const loadAllContexts = useCallback(async () => {
    try {
      const data = await client.getContexts();
      setAllContexts(data);
    } catch (e) {
      console.error(e);
    }
  }, []);

  useEffect(() => {
    loadAgents();
    loadAllContexts();
    const id = setInterval(() => {
      loadAgents();
      loadAllContexts();
    }, 30000);
    return () => clearInterval(id);
  }, [loadAgents, loadAllContexts]);

  useEffect(() => {
    if (selectedAgent) {
      loadContexts(selectedAgent);
    }
  }, [selectedAgent, loadContexts]);

  useEffect(() => {
    setSelectedAgent(agentParam);
    setSelectedContext(contextParam);
    if (agentParam && !contextParam) {
      loadContexts(agentParam);
    }
    if (contextParam) {
      client.getContextMessages(contextParam).then((history) => {
        const mapped: Message[] = history.map((m: ContextMessage) => ({
          role: m.role === "user" ? "user" : m.role === "agent" ? "assistant" : "system",
          text: m.content,
          time: new Date(m.timestamp).getTime(),
        }));
        setMessages(mapped);
      }).catch((e) => {
        console.error("Failed to load context messages", e);
        setMessages([]);
      });
    }
  }, [agentParam, contextParam, loadContexts]);

  useEffect(() => {
    if (scrollRef.current) {
      scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
    }
  }, [messages]);

  const selectAgent = (name: string) => {
    setSelectedAgent(name);
    setSelectedContext("");
    setMessages([]);
    setSearchParams({ agent: name });
    setShowContextSelect(true);
  };

  const selectContext = async (ctxId: string, agentName?: string) => {
    const agent = agentName || selectedAgent;
    setSelectedAgent(agent);
    setSelectedContext(ctxId);
    setSearchParams({ agent, context: ctxId });
    setShowContextSelect(false);

    try {
      const history = await client.getContextMessages(ctxId);
      const mapped: Message[] = history.map((m: ContextMessage) => ({
        role: m.role === "user" ? "user" : m.role === "agent" ? "assistant" : "system",
        text: m.content,
        time: new Date(m.timestamp).getTime(),
      }));
      setMessages(mapped);
    } catch (e) {
      console.error("Failed to load context messages", e);
      setMessages([]);
    }
  };

  const startNewContext = () => {
    setSelectedContext("");
    setMessages([]);
    setSearchParams({ agent: selectedAgent });
    setShowContextSelect(false);
  };

  const sendMessage = async () => {
    if (!input.trim() || !selectedAgent || sending) return;

    const text = input.trim();
    setInput("");
    setMessages((prev) => [...prev, { role: "user", text, time: Date.now() }]);
    setSending(true);
    setStatus("Thinking...");
    abortRef.current = false;

    try {
      let ctxId = selectedContext;
      if (!ctxId) {
        ctxId = generateUUID();
        setSelectedContext(ctxId);
        setSearchParams({ agent: selectedAgent, context: ctxId });
      }

      const resp = await client.chat(selectedAgent, text, ctxId);
      if (!resp.ok) {
        const err = await resp.text();
        setMessages((prev) => [...prev, { role: "error", text: "Error " + resp.status + ": " + err, time: Date.now() }]);
        setStatus("Error");
        setSending(false);
        return;
      }

      const reader = resp.body!.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      while (true) {
        const result = await reader.read();
        if (result.done) break;
        buffer += decoder.decode(result.value, { stream: true });
        const parts = buffer.split("\n\n");
        buffer = parts.pop() || "";
        for (const part of parts) {
          for (const line of part.split("\n")) {
            if (!line.startsWith("data: ")) continue;
            const payload = line.slice(6).trim();
            if (payload === "[DONE]") {
              setSending(false);
              setStatus("Ready");
              return;
            }
            try {
              const data = JSON.parse(payload);
              handleEvent(data, () => {}, () => {});
            } catch {
              // ignore parse errors
            }
          }
        }
      }
    } catch (e: unknown) {
      const msg = e instanceof Error ? e.message : String(e);
      setMessages((prev) => [...prev, { role: "error", text: "Error: " + msg, time: Date.now() }]);
      setStatus("Error");
    }
    setSending(false);
    setStatus("Ready");
  };

  const handleEvent = (data: Record<string, unknown>, setAssistantText: (t: string) => void, setHasPartial: () => void) => {
    switch (data.type) {
      case "task_created":
        setStatus("Processing...");
        break;
      case "task_update":
        setStatus(String(data.state || "..."));
        break;
      case "artifact":
        setAssistantText(String(data.text || ""));
        setHasPartial();
        updateLastAssistant(String(data.text || ""));
        break;
      case "response": {
        const text = String(data.text || "");
        if (text && text !== "(empty)") {
          appendAssistant(text);
        } else if (!hasPartialAssistant()) {
          appendAssistant(text || "(empty)");
        }
        setStatus("Ready");
        break;
      }
      case "error":
        setMessages((prev) => [...prev, { role: "error", text: "Error: " + String(data.text || "unknown"), time: Date.now() }]);
        setStatus("Error");
        break;
    }
  };

  const hasPartialAssistant = () => {
    return messages.length > 0 && messages[messages.length - 1].role === "assistant";
  };

  const updateLastAssistant = (text: string) => {
    setMessages((prev) => {
      if (prev.length > 0 && prev[prev.length - 1].role === "assistant") {
        const copy = [...prev];
        copy[copy.length - 1] = { ...copy[copy.length - 1], text };
        return copy;
      }
      return [...prev, { role: "assistant", text, time: Date.now() }];
    });
  };

  const appendAssistant = (text: string) => {
    setMessages((prev) => {
      if (prev.length > 0 && prev[prev.length - 1].role === "assistant") {
        const copy = [...prev];
        copy[copy.length - 1] = { ...copy[copy.length - 1], text };
        return copy;
      }
      return [...prev, { role: "assistant", text, time: Date.now() }];
    });
  };

  const agent = agents.find((a) => a.name === selectedAgent);

  function formatTime(iso: string): string {
    const d = new Date(iso);
    const now = new Date();
    const diff = now.getTime() - d.getTime();
    if (diff < 60000) return "just now";
    if (diff < 3600000) return `${Math.floor(diff / 60000)}m ago`;
    if (diff < 86400000) return `${Math.floor(diff / 3600000)}h ago`;
    return d.toLocaleDateString();
  }

  return (
    <div className="flex h-full">
      {/* Sidebar */}
      <div className="w-64 bg-surface border-r border-border flex flex-col">
        {/* Agents */}
        <div className="px-4 py-3 border-b border-border">
          <h2 className="text-xs font-semibold uppercase tracking-wider text-text-muted">Agents</h2>
        </div>
        <div className="p-2 space-y-1 overflow-y-auto" style={{ maxHeight: "35%" }}>
          {agents.length === 0 && (
            <div className="text-sm text-text-muted text-center py-4">No agents</div>
          )}
          {agents.map((a) => (
            <button
              key={a.name}
              onClick={() => selectAgent(a.name)}
              className={`w-full flex items-center gap-3 px-3 py-2 rounded-lg text-left text-sm transition-colors ${
                selectedAgent === a.name
                  ? "bg-primary/10 text-primary border border-primary/20"
                  : "hover:bg-border text-text"
              }`}
            >
              <div className={`w-2 h-2 rounded-full flex-shrink-0 ${
                a.status === "connected" ? "bg-success" : a.status === "error" ? "bg-danger" : "bg-text-muted"
              }`} />
              <div className="min-w-0">
                <div className="font-medium truncate">{a.name}</div>
                <div className="text-xs text-text-muted truncate">{a.status}</div>
              </div>
            </button>
          ))}
        </div>

        {/* Recent Conversations */}
        <div className="px-4 py-3 border-y border-border bg-border-light">
          <h2 className="text-xs font-semibold uppercase tracking-wider text-text-muted flex items-center gap-1.5">
            <History className="w-3 h-3" /> History
          </h2>
        </div>
        <div className="flex-1 overflow-y-auto p-2 space-y-1">
          {allContexts.length === 0 && (
            <div className="text-sm text-text-muted text-center py-4">No history yet</div>
          )}
          {allContexts.map((ctx) => (
            <button
              key={ctx.context_id}
              onClick={() => selectContext(ctx.context_id, ctx.agent_name)}
              className={`w-full flex flex-col gap-0.5 px-3 py-2 rounded-lg text-left text-sm transition-colors ${
                selectedContext === ctx.context_id
                  ? "bg-primary/10 text-primary border border-primary/20"
                  : "hover:bg-border text-text"
              }`}
            >
              <div className="flex items-center gap-2">
                <div className={`w-2 h-2 rounded-full flex-shrink-0 ${
                  ctx.latest_state === "COMPLETED" || ctx.latest_state === "RESPONDED"
                    ? "bg-success"
                    : ctx.latest_state === "ERROR" || ctx.latest_state === "FAILED"
                    ? "bg-danger"
                    : "bg-warning"
                }`} />
                <span className="font-medium truncate flex-1">{ctx.agent_name}</span>
                <span className="text-xs text-text-muted flex-shrink-0">{formatTime(ctx.latest_at)}</span>
              </div>
              <div className="text-xs text-text-muted truncate pl-4">
                {ctx.context_id.slice(0, 8)}… · {ctx.task_count} task{ctx.task_count !== 1 ? "s" : ""}
              </div>
            </button>
          ))}
        </div>
      </div>

      {/* Chat Area */}
      <div className="flex-1 flex flex-col min-w-0">
        {/* Toolbar */}
        <div className="h-14 border-b border-border bg-surface flex items-center justify-between px-5">
          <div className="flex items-center gap-3">
            {agent ? (
              <>
                <Bot className="w-5 h-5 text-primary" />
                <span className="font-semibold">{agent.name}</span>
                <span className={`text-xs px-2 py-0.5 rounded-full border ${
                  agent.status === "connected"
                    ? "bg-success/10 text-success border-success/20"
                    : agent.status === "error"
                    ? "bg-danger/10 text-danger border-danger/20"
                    : "bg-text-muted/10 text-text-muted border-text-muted/20"
                }`}>
                  {agent.status}
                </span>
              </>
            ) : (
              <span className="text-text-muted text-sm">Select an agent to chat</span>
            )}
          </div>

          {selectedAgent && (
            <div className="flex items-center gap-2">
              {selectedContext ? (
                <span className="text-xs text-text-muted font-mono bg-border px-2 py-1 rounded">
                  ctx: {selectedContext.slice(0, 8)}
                </span>
              ) : (
                <span className="text-xs text-text-muted bg-border px-2 py-1 rounded">New context</span>
              )}
              <button
                onClick={() => setShowContextSelect(!showContextSelect)}
                className="text-xs flex items-center gap-1 px-3 py-1.5 rounded-lg border border-border hover:bg-border transition-colors"
              >
                <Clock className="w-3 h-3" />
                Context
              </button>
              <button
                onClick={startNewContext}
                className="text-xs flex items-center gap-1 px-3 py-1.5 rounded-lg border border-border hover:bg-border transition-colors"
              >
                <Plus className="w-3 h-3" />
                New
              </button>
            </div>
          )}
        </div>

        {/* Context Dropdown */}
        {showContextSelect && selectedAgent && (
          <div className="border-b border-border bg-surface px-5 py-3">
            <div className="text-xs font-semibold text-text-muted mb-2">Select Context History</div>
            <div className="flex flex-wrap gap-2">
              <button
                onClick={startNewContext}
                className={`text-xs px-3 py-1.5 rounded-lg border transition-colors ${
                  !selectedContext
                    ? "bg-primary text-white border-primary"
                    : "border-border hover:bg-border"
                }`}
              >
                <Plus className="w-3 h-3 inline mr-1" />
                New Context
              </button>
              {contexts.map((ctx) => (
                <button
                  key={ctx.context_id}
                  onClick={() => selectContext(ctx.context_id)}
                  className={`text-xs px-3 py-1.5 rounded-lg border transition-colors ${
                    selectedContext === ctx.context_id
                      ? "bg-primary text-white border-primary"
                      : "border-border hover:bg-border"
                  }`}
                >
                  {ctx.context_id.slice(0, 8)}…
                  <span className="ml-1 opacity-70">({ctx.task_count} tasks)</span>
                </button>
              ))}
            </div>
          </div>
        )}

        {/* Messages */}
        <div ref={scrollRef} className="flex-1 overflow-y-auto px-5 py-4 space-y-4">
          {!selectedAgent && (
            <div className="text-center text-text-muted py-12">Select an agent from the left sidebar to start chatting.</div>
          )}
          {selectedAgent && messages.length === 0 && (
            <div className="text-center text-text-muted py-12">
              {selectedContext
                ? `Continuing context ${selectedContext.slice(0, 8)}... Type a message to start.`
                : "Type a message to start a new conversation."}
            </div>
          )}
          {messages.map((m, i) => (
            <div key={i} className={`flex ${m.role === "user" ? "justify-end" : m.role === "error" ? "justify-center" : "justify-start"}`}>
              {m.role === "system" ? (
                <div className="text-xs text-text-muted bg-border-light px-3 py-1.5 rounded-full">{m.text}</div>
              ) : m.role === "error" ? (
                <div className="flex items-center gap-2 text-sm text-danger bg-danger/5 border border-danger/20 px-4 py-2 rounded-lg">
                  <AlertCircle className="w-4 h-4" />
                  {m.text}
                </div>
              ) : (
                <div className={`max-w-3xl flex gap-3 ${m.role === "user" ? "flex-row-reverse" : ""}`}>
                  <div className={`w-8 h-8 rounded-full flex items-center justify-center flex-shrink-0 ${
                    m.role === "user" ? "bg-primary text-white" : "bg-border text-text-muted"
                  }`}>
                    {m.role === "user" ? <User className="w-4 h-4" /> : <Bot className="w-4 h-4" />}
                  </div>
                  <div className={`px-4 py-3 rounded-2xl text-sm leading-relaxed whitespace-pre-wrap ${
                    m.role === "user"
                      ? "bg-primary text-white rounded-br-md"
                      : "bg-surface border border-border rounded-bl-md"
                  }`}>
                    {m.text}
                  </div>
                </div>
              )}
            </div>
          ))}
        </div>

        {/* Input */}
        <div className="border-t border-border bg-surface p-4">
          <div className="flex items-center gap-3 max-w-4xl mx-auto">
            <input
              type="text"
              value={input}
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && !e.shiftKey && sendMessage()}
              placeholder={selectedAgent ? "Type a message..." : "Select an agent first"}
              disabled={!selectedAgent || sending}
              className="flex-1 bg-bg border border-border rounded-xl px-4 py-3 text-sm focus:outline-none focus:ring-2 focus:ring-primary/30 focus:border-primary disabled:opacity-50"
            />
            <button
              onClick={sendMessage}
              disabled={!selectedAgent || sending || !input.trim()}
              className="flex items-center gap-2 bg-primary text-white px-5 py-3 rounded-xl text-sm font-medium hover:bg-primary-hover disabled:opacity-50 disabled:cursor-not-allowed transition-colors"
            >
              {sending ? <Loader2 className="w-4 h-4 animate-spin" /> : <Send className="w-4 h-4" />}
              Send
            </button>
          </div>
          <div className="max-w-4xl mx-auto mt-2 text-xs text-text-muted flex items-center gap-2">
            {sending && <Loader2 className="w-3 h-3 animate-spin" />}
            {status}
          </div>
        </div>
      </div>
    </div>
  );
}
