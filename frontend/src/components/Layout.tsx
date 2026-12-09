import React from "react";
import {
  Activity,
  BarChart3,
  Film,
  FolderInput,
  LayoutDashboard,
  Send,
  Settings,
  Sparkles,
  Target,
} from "lucide-react";

export type NavTab =
  | "overview"
  | "opportunities"
  | "campaigns"
  | "ingestion"
  | "studio"
  | "distribution"
  | "analytics"
  | "system";

interface LayoutProps {
  activeTab: NavTab;
  onSelectTab: (tab: NavTab) => void;
  activeJobsCount: number;
  hardwareLabel: string;
  children: React.ReactNode;
}

const NAV_ITEMS: { id: NavTab; label: string; icon: React.ReactNode }[] = [
  { id: "overview", label: "Overview", icon: <LayoutDashboard size={16} /> },
  { id: "opportunities", label: "Daily Opportunities", icon: <Sparkles size={16} /> },
  { id: "campaigns", label: "Campaigns", icon: <Target size={16} /> },
  { id: "ingestion", label: "Ingest & Moments", icon: <FolderInput size={16} /> },
  { id: "studio", label: "Editor & Review", icon: <Film size={16} /> },
  { id: "distribution", label: "Distribution", icon: <Send size={16} /> },
  { id: "analytics", label: "Analytics", icon: <BarChart3 size={16} /> },
  { id: "system", label: "System & Vault", icon: <Settings size={16} /> },
];

export function Layout({
  activeTab,
  onSelectTab,
  activeJobsCount,
  hardwareLabel,
  children,
}: LayoutProps) {
  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="brand">
          <h1>
            <Activity size={18} color="#38bdf8" />
            ClipFlow AI
          </h1>
          <p>{hardwareLabel || "Local-First Clipping Studio"}</p>
        </div>

        <nav className="nav-list">
          {NAV_ITEMS.map((item) => (
            <button
              key={item.id}
              className={`nav-btn ${activeTab === item.id ? "active" : ""}`}
              onClick={() => onSelectTab(item.id)}
            >
              <span className="nav-btn-left">
                {item.icon}
                <span>{item.label}</span>
              </span>
              {item.id === "system" && activeJobsCount > 0 && (
                <span className="badge badge-blue">{activeJobsCount}</span>
              )}
            </button>
          ))}
        </nav>

        <div style={{ marginTop: "auto", padding: "10px", fontSize: "11px", color: "var(--muted)" }}>
          Local SQLite • No Fake Uploads • Human Approval Gate
        </div>
      </aside>
      <main className="main-area">{children}</main>
    </div>
  );
}
