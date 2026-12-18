import React from "react";
import {
  Activity,
  BarChart3,
  Film,
  FolderInput,
  LayoutDashboard,
  Send,
  Settings,
  SlidersHorizontal,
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
  simpleMode: boolean;
  onToggleSimpleMode: () => void;
  children: React.ReactNode;
}

interface NavItemSpec {
  id: NavTab;
  label: string;
  step?: string;
  icon: React.ReactNode;
}

const SIMPLE_NAV_ITEMS: NavItemSpec[] = [
  { id: "overview", label: "Daily Home", icon: <LayoutDashboard size={16} /> },
  { id: "opportunities", label: "Find Campaign", step: "1", icon: <Sparkles size={16} /> },
  { id: "ingestion", label: "Import & Generate", step: "2-4", icon: <FolderInput size={16} /> },
  { id: "studio", label: "Style, Review & Edit", step: "3 & 5", icon: <Film size={16} /> },
  { id: "distribution", label: "Publish & Submit", step: "6", icon: <Send size={16} /> },
  { id: "analytics", label: "Earnings", icon: <BarChart3 size={16} /> },
];

const ADVANCED_NAV_ITEMS: NavItemSpec[] = [
  { id: "overview", label: "Overview", icon: <LayoutDashboard size={16} /> },
  { id: "opportunities", label: "Daily Opportunities", icon: <Sparkles size={16} /> },
  { id: "campaigns", label: "All Campaigns & Rules", icon: <Target size={16} /> },
  { id: "ingestion", label: "Ingest & Moments", icon: <FolderInput size={16} /> },
  { id: "studio", label: "Editor & Review", icon: <Film size={16} /> },
  { id: "distribution", label: "Distribution & Queue", icon: <Send size={16} /> },
  { id: "analytics", label: "Earnings Analytics", icon: <BarChart3 size={16} /> },
  { id: "system", label: "System & Vault", icon: <Settings size={16} /> },
];

const WORKFLOW_STEPS: { num: number; label: string; tab: NavTab }[] = [
  { num: 1, label: "Find Campaign", tab: "opportunities" },
  { num: 2, label: "Import Video", tab: "ingestion" },
  { num: 3, label: "Choose Style", tab: "studio" },
  { num: 4, label: "Generate Clips", tab: "ingestion" },
  { num: 5, label: "Review & Edit", tab: "studio" },
  { num: 6, label: "Publish & Earn", tab: "distribution" },
];

export function Layout({
  activeTab,
  onSelectTab,
  activeJobsCount,
  hardwareLabel,
  simpleMode,
  onToggleSimpleMode,
  children,
}: LayoutProps) {
  const navItems = simpleMode ? SIMPLE_NAV_ITEMS : ADVANCED_NAV_ITEMS;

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

        <div style={{ padding: "0 10px 10px" }}>
          <button
            type="button"
            className={`btn btn-sm ${simpleMode ? "btn-primary" : ""}`}
            style={{ width: "100%", justifyContent: "space-between", display: "flex", alignItems: "center" }}
            onClick={onToggleSimpleMode}
            title="Switch between Simple Mode (guided 6-step workflow) and Advanced Mode (all settings & diagnostics)"
          >
            <span style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
              <SlidersHorizontal size={13} />
              {simpleMode ? "Simple Mode" : "Advanced Mode"}
            </span>
            <span style={{ fontSize: 10, opacity: 0.8 }}>Switch</span>
          </button>
        </div>

        <nav className="nav-list">
          {navItems.map((item) => (
            <button
              key={item.id}
              className={`nav-btn ${activeTab === item.id ? "active" : ""}`}
              onClick={() => onSelectTab(item.id)}
            >
              <span className="nav-btn-left">
                {item.icon}
                <span>{item.label}</span>
              </span>
              {item.step ? (
                <span className="badge" style={{ fontSize: 10 }}>{item.step}</span>
              ) : null}
              {item.id === "system" && activeJobsCount > 0 && (
                <span className="badge badge-blue">{activeJobsCount}</span>
              )}
            </button>
          ))}
        </nav>

        <div style={{ marginTop: "auto", padding: "10px", fontSize: 11, color: "var(--muted)" }}>
          Local SQLite • No Fake Uploads • Human Approval Gate
        </div>
      </aside>
      <main className="main-area">
        <div
          style={{
            display: "flex",
            flexWrap: "wrap",
            alignItems: "center",
            gap: 6,
            padding: "8px 12px",
            marginBottom: 14,
            background: "rgba(15, 23, 42, 0.65)",
            border: "1px solid var(--border)",
            borderRadius: 10,
            fontSize: 12,
          }}
        >
          <span style={{ color: "var(--muted)", fontWeight: 600, marginRight: 4 }}>Workflow:</span>
          {WORKFLOW_STEPS.map((st, idx) => {
            const isCurrent = activeTab === st.tab;
            return (
              <React.Fragment key={st.num}>
                <button
                  type="button"
                  className={`btn btn-sm ${isCurrent ? "btn-primary" : ""}`}
                  style={{ padding: "3px 8px", fontSize: 11 }}
                  onClick={() => onSelectTab(st.tab)}
                >
                  {st.num}. {st.label}
                </button>
                {idx < WORKFLOW_STEPS.length - 1 && <span style={{ color: "var(--muted)" }}>→</span>}
              </React.Fragment>
            );
          })}
          {activeJobsCount > 0 && (
            <span className="badge badge-blue" style={{ marginLeft: "auto" }}>
              {activeJobsCount} job(s) running
            </span>
          )}
        </div>
        {children}
      </main>
    </div>
  );
}
