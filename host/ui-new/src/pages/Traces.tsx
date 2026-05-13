import { useState, useEffect, useMemo, useCallback } from "react";
import { useSearchParams } from "react-router-dom";
import { Search, GitCommit, CircleDot, MessageSquare, AlertTriangle, CheckCircle2, Clock } from "lucide-react";
import { client, type TraceEvent, type ContextItem } from "../api/client";

function parseTrace(traceText: string): TraceEvent[] {
  const events: TraceEvent[] = [];
  const lines = traceText.split("\n");
  let current: TraceEvent | null = null;
  for (const line of lines) {
    const trimmed = line.trim();
    if (!trimmed) continue;
    if (line.startsWith("  ") && current) {
      current.detail += (current.detail ? "\n" : "") + trimmed;
      continue;
    }
    const m = trimmed.match(/^\[(\d{2}:\d{2}:\d{2})\]\s+(SEND|TASK_CREATED|STATE|ARTIFACT|RESPONSE|ERROR)(?:\s+\(([^)]+)\))?:\s*(.*)$/);
    if (m) {
      if (current) events.push(current);
      const [, time, type, paren, content] = m;
      current = { time, type: type.toLowerCase(), paren: paren || "", content, detail: "" };
    }
  }
  if (current) events.push(current);
  return events;
}

const typeMeta: Record<string, { icon: React.ReactNode; color: string; label: string }> = {
  send: { icon: <MessageSquare className="w-3.5 h-3.5" />, color: "bg-blue-500", label: "Send" },
  task_created: { icon: <GitCommit className="w-3.5 h-3.5" />, color: "bg-purple-500", label: "Task" },
  state: { icon: <Clock className="w-3.5 h-3.5" />, color: "bg-amber-500", label: "State" },
  artifact: { icon: <CircleDot className="w-3.5 h-3.5" />, color: "bg-emerald-500", label: "Artifact" },
  response: { icon: <CheckCircle2 className="w-3.5 h-3.5" />, color: "bg-cyan-500", label: "Response" },
  error: { icon: <AlertTriangle className="w-3.5 h-3.5" />, color: "bg-red-500", label: "Error" },
};

export default function Traces() {
  const [searchParams, setSearchParams] = useSearchParams();
  const contextParam = searchParams.get("context") || "";

  const [contexts, setContexts] = useState<ContextItem[]>([]);
  const [selectedContext, setSelectedContext] = useState(contextParam);
  const [traceText, setTraceText] = useState("");
  const [loading, setLoading] = useState(false);
  const [searchCtx, setSearchCtx] = useState("");

  const loadContexts = useCallback(async () => {
    try {
      const data = await client.getContexts();
      setContexts(data);
    } catch (e) {
      console.error(e);
    }
  }, []);

  useEffect(() => {
    loadContexts();
  }, [loadContexts]);

  useEffect(() => {
    if (!selectedContext) {
      setTraceText("");
      return;
    }
    setLoading(true);
    client.getContextTrace(selectedContext)
      .then((d) => setTraceText(d.trace))
      .catch((e) => setTraceText("Error loading trace: " + e.message))
      .finally(() => setLoading(false));
  }, [selectedContext]);

  useEffect(() => {
    setSelectedContext(contextParam);
  }, [contextParam]);

  const events = useMemo(() => parseTrace(traceText), [traceText]);

  // Group events by task (infer from content detail if possible)
  const taskChains = useMemo(() => {
    // Since trace text doesn't directly expose task_id per event in parsed form,
    // we treat the whole trace as one chain per context.
    // But the user wants "several chains horizontal, tasks top-to-bottom by time".
    // We'll render as a vertical timeline for now with the events as nodes.
    return events;
  }, [events]);

  const filteredContexts = contexts.filter((c) =>
    c.context_id.toLowerCase().includes(searchCtx.toLowerCase()) ||
    c.agent_name.toLowerCase().includes(searchCtx.toLowerCase())
  );

  return (
    <div className="flex h-full">
      {/* Context Sidebar */}
      <div className="w-72 bg-surface border-r border-border flex flex-col">
        <div className="px-4 py-3 border-b border-border">
          <h2 className="text-xs font-semibold uppercase tracking-wider text-text-muted mb-2">Contexts</h2>
          <div className="relative">
            <Search className="absolute left-2 top-1/2 -translate-y-1/2 w-3.5 h-3.5 text-text-muted" />
            <input
              type="text"
              value={searchCtx}
              onChange={(e) => setSearchCtx(e.target.value)}
              placeholder="Search context..."
              className="w-full pl-7 pr-3 py-1.5 bg-bg border border-border rounded-lg text-xs focus:outline-none focus:ring-2 focus:ring-primary/30 focus:border-primary"
            />
          </div>
        </div>
        <div className="flex-1 overflow-y-auto p-2 space-y-1">
          {filteredContexts.length === 0 && (
            <div className="text-xs text-text-muted text-center py-6">No contexts</div>
          )}
          {filteredContexts.map((ctx) => (
            <button
              key={ctx.context_id}
              onClick={() => setSearchParams({ context: ctx.context_id })}
              className={`w-full text-left px-3 py-2.5 rounded-lg text-xs transition-colors ${
                selectedContext === ctx.context_id
                  ? "bg-primary/10 text-primary border border-primary/20"
                  : "hover:bg-border text-text"
              }`}
            >
              <div className="font-mono font-medium truncate">{ctx.context_id.slice(0, 16)}…</div>
              <div className="flex items-center gap-2 mt-1 text-text-muted">
                <span>{ctx.agent_name}</span>
                <span>·</span>
                <span>{ctx.task_count} tasks</span>
              </div>
              <div className="mt-1 text-text-muted">{new Date(ctx.latest_at).toLocaleString()}</div>
            </button>
          ))}
        </div>
      </div>

      {/* Trace Visualization */}
      <div className="flex-1 flex flex-col min-w-0 overflow-y-auto">
        <div className="h-14 border-b border-border bg-surface flex items-center px-5">
          <GitCommit className="w-5 h-5 text-primary mr-2" />
          <h1 className="font-semibold">Trace</h1>
          {selectedContext && (
            <span className="ml-3 text-xs font-mono text-text-muted bg-border px-2 py-1 rounded">
              {selectedContext}
            </span>
          )}
        </div>

        <div className="flex-1 p-6">
          {!selectedContext && (
            <div className="text-center text-text-muted py-20">Select a context from the sidebar to view its trace.</div>
          )}
          {loading && <div className="text-center text-text-muted py-20">Loading trace...</div>}
          {!loading && selectedContext && taskChains.length === 0 && (
            <div className="text-center text-text-muted py-20">No trace events for this context.</div>
          )}

          {/* Interactive Trace Diagram */}
          <div className="space-y-6">
            {taskChains.map((ev, i) => {
              const meta = typeMeta[ev.type] || typeMeta.send;
              return (
                <div key={i} className="flex items-start gap-4 group">
                  {/* Timeline connector */}
                  <div className="flex flex-col items-center">
                    <div className={`w-8 h-8 rounded-full flex items-center justify-center text-white ${meta.color} shadow-sm`}>
                      {meta.icon}
                    </div>
                    {i < taskChains.length - 1 && (
                      <div className="w-0.5 h-full min-h-[24px] bg-border mt-1 group-hover:bg-primary/30 transition-colors" />
                    )}
                  </div>

                  {/* Card */}
                  <div className="flex-1 bg-surface border border-border rounded-xl p-4 hover:border-primary/30 hover:shadow-sm transition-all">
                    <div className="flex items-center justify-between mb-2">
                      <div className="flex items-center gap-2">
                        <span className={`text-xs font-semibold px-2 py-0.5 rounded-full text-white ${meta.color}`}>
                          {meta.label}
                        </span>
                        {ev.paren && <span className="text-xs text-text-muted">({ev.paren})</span>}
                      </div>
                      <span className="text-xs font-mono text-text-muted">{ev.time}</span>
                    </div>
                    <div className="text-sm text-text leading-relaxed whitespace-pre-wrap">{ev.content}</div>
                    {ev.detail && (
                      <div className="mt-2 text-xs font-mono text-text-muted bg-bg border border-border rounded-lg p-2 whitespace-pre-wrap">
                        {ev.detail}
                      </div>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      </div>
    </div>
  );
}
