import { useState, useEffect, useCallback } from "react";
import { Search, ChevronLeft, ChevronRight, ExternalLink, X } from "lucide-react";
import { client, type TaskItem } from "../api/client";

export default function Tasks() {
  const [search, setSearch] = useState("");
  const [page, setPage] = useState(1);
  const [size] = useState(15);
  const [data, setData] = useState<{ items: TaskItem[]; total: number; page: number; size: number } | null>(null);
  const [loading, setLoading] = useState(false);
  const [detail, setDetail] = useState<TaskItem | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const res = await client.getTasks({ search: search || undefined, page, size });
      setData(res);
    } catch (e) {
      console.error(e);
    } finally {
      setLoading(false);
    }
  }, [search, page, size]);

  useEffect(() => {
    load();
  }, [load]);

  const totalPages = data ? Math.ceil(data.total / data.size) : 0;

  const stateColor = (state: string) => {
    switch (state) {
      case "COMPLETED":
      case "RESPONDED":
        return "bg-success/10 text-success border-success/20";
      case "ERROR":
        return "bg-danger/10 text-danger border-danger/20";
      case "PENDING":
        return "bg-warning/10 text-warning border-warning/20";
      default:
        return "bg-text-muted/10 text-text-muted border-text-muted/20";
    }
  };

  return (
    <div className="p-6 max-w-6xl mx-auto">
      <div className="flex items-center justify-between mb-6">
        <h1 className="text-2xl font-bold">Tasks</h1>
        <div className="relative w-72">
          <Search className="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-text-muted" />
          <input
            type="text"
            value={search}
            onChange={(e) => { setSearch(e.target.value); setPage(1); }}
            placeholder="Search task ID or context..."
            className="w-full pl-9 pr-4 py-2 bg-surface border border-border rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-primary/30 focus:border-primary"
          />
        </div>
      </div>

      <div className="bg-surface border border-border rounded-xl overflow-hidden">
        <table className="w-full text-sm">
          <thead className="bg-border-light border-b border-border">
            <tr>
              <th className="text-left px-4 py-3 font-semibold text-text-muted">ID</th>
              <th className="text-left px-4 py-3 font-semibold text-text-muted">Agent</th>
              <th className="text-left px-4 py-3 font-semibold text-text-muted">State</th>
              <th className="text-left px-4 py-3 font-semibold text-text-muted">Context</th>
              <th className="text-left px-4 py-3 font-semibold text-text-muted">Created</th>
              <th className="text-right px-4 py-3 font-semibold text-text-muted">Actions</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-border">
            {loading && (
              <tr>
                <td colSpan={6} className="px-4 py-8 text-center text-text-muted">Loading...</td>
              </tr>
            )}
            {!loading && data?.items.length === 0 && (
              <tr>
                <td colSpan={6} className="px-4 py-8 text-center text-text-muted">No tasks found</td>
              </tr>
            )}
            {data?.items.map((t) => (
              <tr key={t.local_task_id} className="hover:bg-bg transition-colors">
                <td className="px-4 py-3 font-mono text-xs">{t.display_id}</td>
                <td className="px-4 py-3">{t.agent_name}</td>
                <td className="px-4 py-3">
                  <span className={`text-xs px-2 py-0.5 rounded-full border ${stateColor(t.state)}`}>{t.state}</span>
                </td>
                <td className="px-4 py-3 font-mono text-xs text-text-muted">
                  {t.context_id ? t.context_id.slice(0, 12) + "…" : "—"}
                </td>
                <td className="px-4 py-3 text-text-muted text-xs">{new Date(t.created_at).toLocaleString()}</td>
                <td className="px-4 py-3 text-right">
                  <button
                    onClick={() => setDetail(t)}
                    className="text-primary hover:text-primary-hover text-xs font-medium"
                  >
                    View
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {/* Pagination */}
      {totalPages > 0 && (
        <div className="flex items-center justify-between mt-4">
          <div className="text-xs text-text-muted">
            Showing {((data!.page - 1) * data!.size) + 1}–{Math.min(data!.page * data!.size, data!.total)} of {data!.total}
          </div>
          <div className="flex items-center gap-2">
            <button
              onClick={() => setPage((p) => Math.max(1, p - 1))}
              disabled={page <= 1}
              className="p-1.5 rounded-lg border border-border hover:bg-border disabled:opacity-40 disabled:cursor-not-allowed"
            >
              <ChevronLeft className="w-4 h-4" />
            </button>
            <span className="text-sm text-text-muted">
              Page {page} of {totalPages}
            </span>
            <button
              onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
              disabled={page >= totalPages}
              className="p-1.5 rounded-lg border border-border hover:bg-border disabled:opacity-40 disabled:cursor-not-allowed"
            >
              <ChevronRight className="w-4 h-4" />
            </button>
          </div>
        </div>
      )}

      {/* Detail Modal */}
      {detail && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4">
          <div className="bg-surface border border-border rounded-xl w-full max-w-lg shadow-lg">
            <div className="flex items-center justify-between px-5 py-4 border-b border-border">
              <h3 className="font-semibold">Task Detail</h3>
              <button onClick={() => setDetail(null)} className="text-text-muted hover:text-text">
                <X className="w-5 h-5" />
              </button>
            </div>
            <div className="p-5 space-y-3 text-sm">
              <div className="flex justify-between">
                <span className="text-text-muted">Local Task ID</span>
                <span className="font-mono">{detail.local_task_id}</span>
              </div>
              <div className="flex justify-between">
                <span className="text-text-muted">Display ID</span>
                <span className="font-mono">{detail.display_id}</span>
              </div>
              <div className="flex justify-between">
                <span className="text-text-muted">Agent</span>
                <span>{detail.agent_name}</span>
              </div>
              <div className="flex justify-between">
                <span className="text-text-muted">State</span>
                <span className={`text-xs px-2 py-0.5 rounded-full border ${stateColor(detail.state)}`}>{detail.state}</span>
              </div>
              <div className="flex justify-between">
                <span className="text-text-muted">Context ID</span>
                <span className="font-mono">{detail.context_id || "—"}</span>
              </div>
              <div className="flex justify-between">
                <span className="text-text-muted">Created</span>
                <span>{new Date(detail.created_at).toLocaleString()}</span>
              </div>
              <div className="flex justify-between">
                <span className="text-text-muted">Updated</span>
                <span>{new Date(detail.updated_at).toLocaleString()}</span>
              </div>
              {detail.context_id && (
                <div className="pt-2">
                  <a
                    href={`/traces?context=${encodeURIComponent(detail.context_id)}`}
                    className="inline-flex items-center gap-1.5 text-primary hover:text-primary-hover text-sm font-medium"
                  >
                    <ExternalLink className="w-3.5 h-3.5" />
                    View Trace
                  </a>
                </div>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
