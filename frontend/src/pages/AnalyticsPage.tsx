import React, { useState } from "react";
import { api } from "../api/client";
import { ClipItem } from "../types";

interface AnalyticsPageProps {
  clips: ClipItem[];
  analytics: any;
  onRefresh: () => Promise<void>;
}

export function AnalyticsPage({ clips, analytics, onRefresh }: AnalyticsPageProps) {
  const [clipId, setClipId] = useState<string>(clips[0]?.id?.toString() || "");
  const [platform, setPlatform] = useState("youtube_shorts");
  const [rawViews, setRawViews] = useState("0");
  const [eligibleViews, setEligibleViews] = useState("0");
  const [hoursOverride, setHoursOverride] = useState("");
  const [approvedUsd, setApprovedUsd] = useState("");
  const [paidUsd, setPaidUsd] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [info, setInfo] = useState<string | null>(null);

  const totals = analytics?.totals || {};

  async function handleRecordPerformance(e: React.FormEvent) {
    e.preventDefault();
    if (!clipId) return;
    setError(null);
    setInfo(null);
    try {
      await api.recordPerformance({
        clip_id: Number(clipId),
        platform,
        raw_views: Number(rawViews),
        eligible_views: Number(eligibleViews),
        creator_hours_override: hoursOverride ? Number(hoursOverride) : null,
      });
      setInfo("Recorded performance snapshot and recalculated fee/cap earnings.");
      await onRefresh();
    } catch (err: any) {
      setError(err.message);
    }
  }

  async function handleUpdatePayout(e: React.FormEvent) {
    e.preventDefault();
    if (!clipId) return;
    setError(null);
    setInfo(null);
    try {
      await api.updateEarnings(Number(clipId), {
        approved_usd: approvedUsd !== "" ? Number(approvedUsd) : null,
        paid_usd: paidUsd !== "" ? Number(paidUsd) : null,
      });
      setInfo("Updated approved/paid payout figures.");
      await onRefresh();
    } catch (err: any) {
      setError(err.message);
    }
  }

  return (
    <div>
      <div className="page-header">
        <div>
          <h2>Module 7: Financial &amp; Performance Analytics</h2>
          <p>
            Separates raw vs eligible views, models platform fees/caps/minimums, and compares expected vs actual
            net revenue per clip and per hour.
          </p>
        </div>
      </div>

      {error && <div className="alert alert-error">{error}</div>}
      {info && <div className="alert alert-info">{info}</div>}

      <div className="grid-4">
        <div className="card">
          <div className="stat-label">Raw vs Eligible Views</div>
          <div className="stat-value">
            {Number(totals.eligible_views || 0).toLocaleString()} /{" "}
            {Number(totals.raw_views || 0).toLocaleString()}
          </div>
          <div className="stat-sub">Eligibility rate: {totals.eligibility_rate_pct || 0}%</div>
        </div>
        <div className="card">
          <div className="stat-label">Estimated / Approved / Paid</div>
          <div className="stat-value">${Number(totals.paid_usd || 0).toFixed(2)} paid</div>
          <div className="stat-sub">
            Est: ${Number(totals.estimated_net_usd || 0).toFixed(2)} • Appr: $
            {Number(totals.approved_usd || 0).toFixed(2)}
          </div>
        </div>
        <div className="card">
          <div className="stat-label">Paid Revenue / Hour</div>
          <div className="stat-value">
            ${Number(totals.net_revenue_per_hour_realized_usd || 0).toFixed(2)}/hr
          </div>
          <div className="stat-sub">
            {Number(totals.creator_hours_spent || 0).toFixed(2)} hrs • $
            {Number(totals.net_revenue_per_clip_realized_usd || 0).toFixed(2)}/clip
          </div>
        </div>
        <div className="card">
          <div className="stat-label">Expected vs Actual Delta</div>
          <div className="stat-value">
            {Number(totals.expected_vs_actual_delta_usd || 0) >= 0 ? "+" : ""}$
            {Number(totals.expected_vs_actual_delta_usd || 0).toFixed(2)}
          </div>
          <div className="stat-sub">
            Fees: ${Number(totals.platform_fees_usd || 0).toFixed(2)} • Cap cuts: $
            {Number(totals.cap_deductions_usd || 0).toFixed(2)}
          </div>
        </div>
      </div>

      <div className="grid-2">
        <form className="card" onSubmit={handleRecordPerformance}>
          <div className="card-title">Log Views &amp; Engagement (Raw vs Eligible)</div>
          <div className="form-grid">
            <div className="field">
              <label>Clip</label>
              <select value={clipId} onChange={(e) => setClipId(e.target.value)}>
                <option value="">Select clip...</option>
                {clips.map((c) => (
                  <option key={c.id} value={c.id}>
                    #{c.id} {c.title}
                  </option>
                ))}
              </select>
            </div>
            <div className="field">
              <label>Platform</label>
              <select value={platform} onChange={(e) => setPlatform(e.target.value)}>
                <option value="youtube_shorts">YouTube Shorts</option>
                <option value="tiktok">TikTok</option>
                <option value="instagram_reels">Instagram Reels</option>
              </select>
            </div>
            <div className="field">
              <label>Raw Views</label>
              <input type="number" min="0" value={rawViews} onChange={(e) => setRawViews(e.target.value)} />
            </div>
            <div className="field">
              <label>Eligible Views (campaign-qualified)</label>
              <input type="number" min="0" value={eligibleViews} onChange={(e) => setEligibleViews(e.target.value)} />
            </div>
            <div className="field">
              <label>Hours Spent (optional override)</label>
              <input type="number" step="0.05" value={hoursOverride} onChange={(e) => setHoursOverride(e.target.value)} />
            </div>
          </div>
          <div className="row-flex">
            <button className="btn btn-primary" type="submit" disabled={!clipId}>
              Save Metrics &amp; Recalculate
            </button>
            <button
              type="button"
              className="btn"
              disabled={!clipId}
              onClick={async () => {
                setError(null);
                try {
                  await api.syncYoutubeStats(Number(clipId));
                  setInfo("Synced live viewCount from YouTube Data API v3.");
                  await onRefresh();
                } catch (err: any) {
                  setError(err.message);
                }
              }}
            >
              Sync YouTube Stats
            </button>
          </div>
        </form>

        <form className="card" onSubmit={handleUpdatePayout}>
          <div className="card-title">Record Approved &amp; Paid Payouts</div>
          <div className="form-grid">
            <div className="field">
              <label>Approved Amount (USD)</label>
              <input type="number" step="0.01" value={approvedUsd} onChange={(e) => setApprovedUsd(e.target.value)} />
            </div>
            <div className="field">
              <label>Paid Amount (USD)</label>
              <input type="number" step="0.01" value={paidUsd} onChange={(e) => setPaidUsd(e.target.value)} />
            </div>
          </div>
          <button className="btn btn-success" type="submit" disabled={!clipId}>
            Update Payout Ledger
          </button>
        </form>
      </div>

      <div className="grid-2">
        <div className="card">
          <div className="card-title">Profitability by Campaign</div>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Campaign</th>
                  <th>Eligible / Raw</th>
                  <th>Est / Appr / Paid</th>
                  <th>Expected vs Actual</th>
                  <th>$/Hour</th>
                </tr>
              </thead>
              <tbody>
                {(analytics?.by_campaign || []).map((row: any) => (
                  <tr key={row.campaign_id}>
                    <td>
                      <strong>{row.campaign_title}</strong> ({row.clips} clips)
                    </td>
                    <td>
                      {row.eligible_views.toLocaleString()} / {row.raw_views.toLocaleString()}
                    </td>
                    <td>
                      ${row.estimated_net_usd} / ${row.approved_usd} / ${row.paid_usd}
                    </td>
                    <td>
                      {row.expected_vs_actual_usd >= 0 ? "+" : ""}${row.expected_vs_actual_usd}
                    </td>
                    <td>
                      <strong>${row.net_revenue_per_hour_usd}/hr</strong>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>

        <div className="card">
          <div className="card-title">Profitability by Format &amp; Moment Hook</div>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Format / Category</th>
                  <th>Clips</th>
                  <th>Eligible Views</th>
                  <th>$/Hour</th>
                </tr>
              </thead>
              <tbody>
                {(analytics?.by_format_template || []).map((f: any) => (
                  <tr key={`fmt-${f.format_name}`}>
                    <td>Template: {f.format_name}</td>
                    <td>{f.clips}</td>
                    <td>{f.eligible_views.toLocaleString()}</td>
                    <td>${f.net_revenue_per_hour_usd}/hr</td>
                  </tr>
                ))}
                {(analytics?.by_moment_category || []).map((c: any) => (
                  <tr key={`cat-${c.category}`}>
                    <td>Category: {c.category}</td>
                    <td>{c.clips}</td>
                    <td>{c.eligible_views.toLocaleString()}</td>
                    <td>${c.net_revenue_per_hour_usd}/hr</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </div>
    </div>
  );
}
