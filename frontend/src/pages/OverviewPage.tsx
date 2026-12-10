import { BackgroundJob, Campaign, ClipItem, SystemStatus } from "../types";
import { NavTab } from "../components/Layout";

interface OverviewPageProps {
  campaigns: Campaign[];
  clips: ClipItem[];
  jobs: BackgroundJob[];
  analytics: any;
  system: SystemStatus | null;
  dailyBrief?: any;
  onNavigate: (tab: NavTab) => void;
}

export function OverviewPage({
  campaigns,
  clips,
  jobs,
  analytics,
  system,
  dailyBrief,
  onNavigate,
}: OverviewPageProps) {
  const topCampaigns = campaigns.filter((c) => c.eligible_for_user).slice(0, 5);
  const recentJobs = jobs.slice(0, 6);
  const totals = analytics?.totals || {};
  const approvedClips = clips.filter((c) => c.review_status === "approved").length;
  const pendingClips = clips.filter((c) => c.review_status === "pending_review").length;
  const rec = dailyBrief?.recommended_next;

  return (
    <div>
      <div className="page-header">
        <div>
          <h2>ClipFlow AI Operations Overview</h2>
          <p>
            Local-first short-form clipping workstation prioritized for Apple Silicon &amp; revenue per hour.
          </p>
        </div>
        <div className="row-flex">
          <button className="btn btn-primary" onClick={() => onNavigate("opportunities")}>
            1. Find Paid Campaign
          </button>
          <button className="btn" onClick={() => onNavigate("ingestion")}>
            2. Import Video &amp; Generate
          </button>
        </div>
      </div>

      {rec && (
        <div
          className="card"
          style={{
            marginBottom: 14,
            borderColor: "#0284c7",
            background: "linear-gradient(135deg, rgba(14,165,233,0.12), rgba(15,23,42,0.85))",
          }}
        >
          <div className="row-flex" style={{ justifyContent: "space-between", alignItems: "center" }}>
            <div>
              <div style={{ fontSize: 11, fontWeight: 700, color: "#38bdf8", textTransform: "uppercase" }}>
                Daily Recommended Next Step (Step {rec.step_number} of 6)
              </div>
              <div style={{ fontSize: 16, fontWeight: 700, marginTop: 2 }}>{rec.action_label}</div>
              <div style={{ fontSize: 12, color: "var(--muted)", marginTop: 2 }}>{rec.reason}</div>
            </div>
            <button
              className="btn btn-primary"
              onClick={() =>
                onNavigate(
                  rec.target_tab === "campaigns"
                    ? "opportunities"
                    : rec.target_tab === "autopilot"
                    ? "ingestion"
                    : rec.target_tab === "review"
                    ? "studio"
                    : rec.target_tab === "distribute"
                    ? "distribution"
                    : "ingestion"
                )
              }
            >
              Go Now →
            </button>
          </div>
        </div>
      )}

      <div className="grid-4">
        <div className="card">
          <div className="stat-label">Net Revenue / Hour</div>
          <div className="stat-value">
            ${Number(totals.net_revenue_per_hour_realized_usd || 0).toFixed(2)}/hr
          </div>
          <div className="stat-sub">
            Est. Pipeline: ${Number(totals.net_revenue_per_hour_estimated_usd || 0).toFixed(2)}/hr
          </div>
        </div>
        <div className="card">
          <div className="stat-label">Paid / Estimated Earnings</div>
          <div className="stat-value">${Number(totals.realized_usd || 0).toFixed(2)}</div>
          <div className="stat-sub">
            Est. Net: ${Number(totals.estimated_net_usd || 0).toFixed(2)} • Paid: $
            {Number(totals.paid_usd || 0).toFixed(2)}
          </div>
        </div>
        <div className="card">
          <div className="stat-label">Clips Pipeline</div>
          <div className="stat-value">{clips.length}</div>
          <div className="stat-sub">
            {approvedClips} approved • {pendingClips} pending review
          </div>
        </div>
        <div className="card">
          <div className="stat-label">Hardware Acceleration</div>
          <div className="stat-value" style={{ fontSize: 16 }}>
            {system ? system.hardware.video_encoder : "Detecting..."}
          </div>
          <div className="stat-sub">
            {system
              ? `${system.hardware.whisper_backend} • ${system.hardware.total_ram_gb} GB RAM`
              : ""}
          </div>
        </div>
      </div>

      <div className="grid-2">
        <div className="card">
          <div className="card-title">
            <span>Top Ranked Eligible Campaigns ($/hr)</span>
            <button className="btn btn-sm" onClick={() => onNavigate("campaigns")}>
              View All
            </button>
          </div>
          {topCampaigns.length === 0 ? (
            <p style={{ color: "var(--muted)", margin: 0 }}>
              No active eligible campaigns yet. Add one manually, import a public URL, or sync a JSON feed.
            </p>
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Campaign</th>
                    <th>CPM</th>
                    <th>Budget Left</th>
                    <th>Est. $/hr</th>
                  </tr>
                </thead>
                <tbody>
                  {topCampaigns.map((c) => (
                    <tr key={c.id}>
                      <td>
                        <strong>{c.title}</strong>
                        <div style={{ fontSize: 11, color: "var(--muted)" }}>
                          {c.platform} • min {c.min_views_for_payout.toLocaleString()} views
                        </div>
                      </td>
                      <td>${c.cpm_usd.toFixed(2)}</td>
                      <td>${c.remaining_budget_usd.toLocaleString()}</td>
                      <td>
                        <span className="badge badge-green">
                          ${c.est_revenue_per_hour_usd.toFixed(2)}/hr
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>

        <div className="card">
          <div className="card-title">
            <span>Recent Background Jobs</span>
            <button className="btn btn-sm" onClick={() => onNavigate("system")}>
              Manage Queue
            </button>
          </div>
          {recentJobs.length === 0 ? (
            <p style={{ color: "var(--muted)", margin: 0 }}>
              Background queue idle. Transcriptions, moment detections, and VideoToolbox renders run here.
            </p>
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Job</th>
                    <th>Stage</th>
                    <th>Status</th>
                  </tr>
                </thead>
                <tbody>
                  {recentJobs.map((j) => (
                    <tr key={j.id}>
                      <td>
                        <strong>#{j.id}</strong> {j.job_type}
                      </td>
                      <td style={{ color: "var(--muted)" }}>
                        {j.stage} ({j.progress_pct.toFixed(0)}%)
                      </td>
                      <td>
                        <span
                          className={`badge ${
                            j.status === "completed"
                              ? "badge-green"
                              : j.status === "running"
                              ? "badge-blue"
                              : j.status === "dead_letter"
                              ? "badge-red"
                              : "badge-amber"
                          }`}
                        >
                          {j.status}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
