import { NavLink, Outlet } from "react-router-dom";
import { Bot, MessageSquare, ListTodo, GitBranch, Shield } from "lucide-react";

export default function Layout() {
  const linkClass = ({ isActive }: { isActive: boolean }) =>
    `flex items-center gap-3 px-4 py-2.5 rounded-lg text-sm font-medium transition-colors ${
      isActive
        ? "bg-primary text-white"
        : "text-text-muted hover:bg-border hover:text-text"
    }`;

  return (
    <div className="flex h-full">
      {/* Sidebar */}
      <aside className="w-60 bg-sidebar border-r border-border flex flex-col flex-shrink-0">
        <div className="h-14 flex items-center px-5 border-b border-border">
          <Bot className="w-6 h-6 text-primary mr-2" />
          <span className="font-bold text-lg tracking-tight">A2A Playground</span>
        </div>
        <nav className="flex-1 px-3 py-4 space-y-1">
          <NavLink to="/" end className={linkClass}>
            <MessageSquare className="w-4 h-4" />
            Chat
          </NavLink>
          <NavLink to="/tasks" className={linkClass}>
            <ListTodo className="w-4 h-4" />
            Tasks
          </NavLink>
          <NavLink to="/traces" className={linkClass}>
            <GitBranch className="w-4 h-4" />
            Traces
          </NavLink>
          <NavLink to="/admin" className={linkClass}>
            <Shield className="w-4 h-4" />
            Admin
          </NavLink>
        </nav>
        <div className="px-4 py-3 border-t border-border text-xs text-text-muted">
          A2A Playground v1.0
        </div>
      </aside>

      {/* Main */}
      <main className="flex-1 min-w-0 overflow-auto bg-bg">
        <Outlet />
      </main>
    </div>
  );
}
