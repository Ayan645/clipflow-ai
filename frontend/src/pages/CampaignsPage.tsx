import React, { useState } from "react";
import { api } from "../api/client";
import { Campaign } from "../types";

interface CampaignsPageProps {
  campaigns: Campaign[];
  userCountry: string;
  onRefresh: () => Promise<void>;
}

export function CampaignsPage({ campaigns, userCountry, onRefresh }: CampaignsPageProps) {
  const [error, setError] = useState<string | null>(null);
  const [info, setInfo] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [showForm, setShowForm] = useState(false);

  const [importUrl, setImportUrl] = useState("");
  const [feedUrl, setFeedUrl] = useState("");

  const [form, setForm] = useState({
    title: "",
    brand_name: "",
    platform: "youtube_shorts",
    content_category: "podcast",
    campaign_url: "",
    cpm_usd: "2.0",
    total_budget_usd: "2500",
    remaining_budget_usd: "2500",
    max_payout_per_clip_usd: "250",
    min_views_for_payout: "2000",
    platform_fee_pct: "10",
    allowed_countries: "GLOBAL",
    restricted_countries: "",
    creator_allowed_countries: "GLOBAL",
    creator_restricted_countries: "",
    audience_allowed_countries: "GLOBAL",
    audience_restricted_countries: "",
    min_clip_duration_sec: "20",
    max_clip_duration_sec: "60",
    disclosure_required: true,
    disclosure_text: "Paid Partnership • #ad",
    required_hashtags: "#ad",
    forbidden_words: "",
    footage_rules: "",
    editing_rules: "",
    estimated_avg_views_per_clip: "8000",
    estimated_minutes_per_clip: "12",
  });

  async function handleImportUrl(e: React.FormEvent) {
    e.preventDefault();
    if (!importUrl.trim()) return;
    setError(null);
    setInfo(null);
    setBusy(true);
    try {
      const created = await api.importCampaignUrl(importUrl.trim());
      setImportUrl("");
      setInfo(`Imported public campaign metadata for "${created.title}". Review financial/rule fields below.`);
      await onRefresh();
    } catch (err: any) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  async function handleSyncFeed(e: React.FormEvent) {
    e.preventDefault();
    if (!feedUrl.trim()) return;
    setError(null);
    setInfo(null);
    setBusy(true);
    try {
      const res = await api.syncCampaignFeed({ feed_url: feedUrl.trim() });
      setFeedUrl("");
      setInfo(`Feed synced: ${res.created} created, ${res.updated} updated.`);
      await onRefresh();
    } catch (err: any) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  async function handleCreateCampaign(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setInfo(null);
    setBusy(true);
    try {
      await api.createCampaign({
        title: form.title,
        brand_name: form.brand_name,
        platform: form.platform,
        content_category: form.content_category,
        campaign_url: form.campaign_url || null,
        cpm_usd: Number(form.cpm_usd),
        total_budget_usd: Number(form.total_budget_usd),
        remaining_budget_usd: Number(form.remaining_budget_usd),
        max_payout_per_clip_usd: form.max_payout_per_clip_usd ? Number(form.max_payout_per_clip_usd) : null,
        min_views_for_payout: Number(form.min_views_for_payout),
        platform_fee_pct: Number(form.platform_fee_pct),
        allowed_countries: form.audience_allowed_countries
          .split(",")
          .map((s) => s.trim().toUpperCase())
          .filter(Boolean),
        restricted_countries: form.audience_restricted_countries
          .split(",")
          .map((s) => s.trim().toUpperCase())
          .filter(Boolean),
        creator_allowed_countries: form.creator_allowed_countries
          .split(",")
          .map((s) => s.trim().toUpperCase())
          .filter(Boolean),
        creator_restricted_countries: form.creator_restricted_countries
          .split(",")
          .map((s) => s.trim().toUpperCase())
          .filter(Boolean),
        audience_allowed_countries: form.audience_allowed_countries
          .split(",")
          .map((s) => s.trim().toUpperCase())
          .filter(Boolean),
        audience_restricted_countries: form.audience_restricted_countries
          .split(",")
          .map((s) => s.trim().toUpperCase())
          .filter(Boolean),
        min_clip_duration_sec: Number(form.min_clip_duration_sec),
        max_clip_duration_sec: Number(form.max_clip_duration_sec),
        disclosure_required: form.disclosure_required,
        disclosure_text: form.disclosure_text,
        required_hashtags: form.required_hashtags
          .split(",")
          .map((s) => s.trim())
          .filter(Boolean),
        forbidden_words: form.forbidden_words
          .split(",")
          .map((s) => s.trim())
          .filter(Boolean),
        footage_rules: form.footage_rules,
        editing_rules: form.editing_rules,
        estimated_avg_views_per_clip: Number(form.estimated_avg_views_per_clip),
        estimated_minutes_per_clip: Number(form.estimated_minutes_per_clip),
      });
      setShowForm(false);
      setForm({ ...form, title: "", brand_name: "" });
      setInfo("Campaign saved and ranked by estimated revenue/hour.");
      await onRefresh();
    } catch (err: any) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  async function handleStatusToggle(c: Campaign) {
    setError(null);
    try {
      const next = c.status === "active" ? "paused" : "active";
      await api.updateCampaign(c.id, { status: next });
      await onRefresh();
    } catch (err: any) {
      setError(err.message);
    }
  }

  return (
    <div>
      <div className="page-header">
        <div>
          <h2>Module 1: Campaign Intelligence</h2>
          <p>
            Ranked by estimated net revenue per hour for region <strong>{userCountry}</strong>. Expired,
            depleted, or geo-restricted campaigns are automatically flagged.
          </p>
        </div>
        <button className="btn btn-primary" onClick={() => setShowForm((s) => !s)}>
          {showForm ? "Close Form" : "+ New Campaign"}
        </button>
      </div>

      {error && <div className="alert alert-error">{error}</div>}
      {info && <div className="alert alert-info">{info}</div>}

      <div className="grid-2">
        <form className="card" onSubmit={handleImportUrl}>
          <div className="card-title">Import Public Campaign URL</div>
          <div className="row-flex">
            <input
              style={{ flex: 1, background: "#0d131f", border: "1px solid var(--border)", color: "var(--text)", padding: "7px 9px", borderRadius: 6 }}
              placeholder="https://example.com/creator-clipping-campaign"
              value={importUrl}
              onChange={(e) => setImportUrl(e.target.value)}
            />
            <button className="btn" disabled={busy}>
              Import URL
            </button>
          </div>
          <p style={{ fontSize: 11, color: "var(--muted)", margin: "6px 0 0" }}>
            Reads public OpenGraph/page metadata honestly. Refuses auth/CAPTCHA bypass.
          </p>
        </form>

        <form className="card" onSubmit={handleSyncFeed}>
          <div className="card-title">Sync Official JSON Campaign Feed</div>
          <div className="row-flex">
            <input
              style={{ flex: 1, background: "#0d131f", border: "1px solid var(--border)", color: "var(--text)", padding: "7px 9px", borderRadius: 6 }}
              placeholder="https://api.partner.com/campaigns.json"
              value={feedUrl}
              onChange={(e) => setFeedUrl(e.target.value)}
            />
            <button className="btn" disabled={busy}>
              Sync Feed
            </button>
          </div>
          <p style={{ fontSize: 11, color: "var(--muted)", margin: "6px 0 0" }}>
            Uses optional Campaign Feed Bearer Token from System Vault if required.
          </p>
        </form>
      </div>

      {showForm && (
        <form className="card" onSubmit={handleCreateCampaign}>
          <div className="card-title">Create Paid Clipping Campaign</div>
          <div className="form-grid">
            <div className="field">
              <label>Campaign Title *</label>
              <input required value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} />
            </div>
            <div className="field">
              <label>Brand / Creator Name</label>
              <input value={form.brand_name} onChange={(e) => setForm({ ...form, brand_name: e.target.value })} />
            </div>
            <div className="field">
              <label>Target Platform</label>
              <select value={form.platform} onChange={(e) => setForm({ ...form, platform: e.target.value })}>
                <option value="youtube_shorts">YouTube Shorts</option>
                <option value="tiktok">TikTok</option>
                <option value="instagram_reels">Instagram Reels</option>
                <option value="multi">Multi-Platform</option>
              </select>
            </div>
            <div className="field">
              <label>Content Specialty</label>
              <select value={form.content_category} onChange={(e) => setForm({ ...form, content_category: e.target.value })}>
                <option value="podcast">Long-Form Podcast</option>
                <option value="streamer_vod">Streamer VOD</option>
                <option value="interview">Interview</option>
                <option value="gaming">Gaming Livestream</option>
                <option value="youtube_longform">Long-Form YouTube</option>
                <option value="storytelling">Emotional / Cinematic Storytelling</option>
                <option value="general">General</option>
              </select>
            </div>
            <div className="field">
              <label>CPM (USD per 1k eligible views)</label>
              <input type="number" step="0.01" value={form.cpm_usd} onChange={(e) => setForm({ ...form, cpm_usd: e.target.value })} />
            </div>
            <div className="field">
              <label>Remaining Budget (USD)</label>
              <input type="number" step="1" value={form.remaining_budget_usd} onChange={(e) => setForm({ ...form, remaining_budget_usd: e.target.value })} />
            </div>
            <div className="field">
              <label>Max Payout / Clip (USD)</label>
              <input type="number" step="1" value={form.max_payout_per_clip_usd} onChange={(e) => setForm({ ...form, max_payout_per_clip_usd: e.target.value })} />
            </div>
            <div className="field">
              <label>Min Views for Payout</label>
              <input type="number" value={form.min_views_for_payout} onChange={(e) => setForm({ ...form, min_views_for_payout: e.target.value })} />
            </div>
            <div className="field">
              <label>Platform Fee %</label>
              <input type="number" step="0.5" value={form.platform_fee_pct} onChange={(e) => setForm({ ...form, platform_fee_pct: e.target.value })} />
            </div>
            <div className="field">
              <label>Creator Allowed Countries (ISO)</label>
              <input value={form.creator_allowed_countries} onChange={(e) => setForm({ ...form, creator_allowed_countries: e.target.value })} placeholder="GLOBAL or IN,US" />
            </div>
            <div className="field">
              <label>Creator Restricted Countries</label>
              <input value={form.creator_restricted_countries} onChange={(e) => setForm({ ...form, creator_restricted_countries: e.target.value })} />
            </div>
            <div className="field">
              <label>Audience Allowed Countries (ISO)</label>
              <input value={form.audience_allowed_countries} onChange={(e) => setForm({ ...form, audience_allowed_countries: e.target.value })} placeholder="GLOBAL or US,GB,CA" />
            </div>
            <div className="field">
              <label>Audience Restricted Countries</label>
              <input value={form.audience_restricted_countries} onChange={(e) => setForm({ ...form, audience_restricted_countries: e.target.value })} />
            </div>
            <div className="field">
              <label>Min / Max Duration (s)</label>
              <div className="row-flex">
                <input type="number" value={form.min_clip_duration_sec} onChange={(e) => setForm({ ...form, min_clip_duration_sec: e.target.value })} />
                <input type="number" value={form.max_clip_duration_sec} onChange={(e) => setForm({ ...form, max_clip_duration_sec: e.target.value })} />
              </div>
            </div>
            <div className="field">
              <label>Est. Avg Views / Est. Minutes</label>
              <div className="row-flex">
                <input type="number" value={form.estimated_avg_views_per_clip} onChange={(e) => setForm({ ...form, estimated_avg_views_per_clip: e.target.value })} />
                <input type="number" step="1" value={form.estimated_minutes_per_clip} onChange={(e) => setForm({ ...form, estimated_minutes_per_clip: e.target.value })} />
              </div>
            </div>
            <div className="field">
              <label>Required Hashtags (comma)</label>
              <input value={form.required_hashtags} onChange={(e) => setForm({ ...form, required_hashtags: e.target.value })} />
            </div>
            <div className="field">
              <label>Forbidden Words (comma)</label>
              <input value={form.forbidden_words} onChange={(e) => setForm({ ...form, forbidden_words: e.target.value })} />
            </div>
            <div className="field">
              <label>Disclosure Text</label>
              <input value={form.disclosure_text} onChange={(e) => setForm({ ...form, disclosure_text: e.target.value })} />
            </div>
            <div className="field">
              <label>Campaign Portal URL</label>
              <input value={form.campaign_url} onChange={(e) => setForm({ ...form, campaign_url: e.target.value })} />
            </div>
          </div>
          <div className="form-grid">
            <div className="field">
              <label>Footage Rules</label>
              <textarea rows={2} value={form.footage_rules} onChange={(e) => setForm({ ...form, footage_rules: e.target.value })} />
            </div>
            <div className="field">
              <label>Editing &amp; Compliance Rules</label>
              <textarea rows={2} value={form.editing_rules} onChange={(e) => setForm({ ...form, editing_rules: e.target.value })} />
            </div>
          </div>
          <div className="row-flex">
            <label className="row-flex" style={{ fontSize: 13 }}>
              <input type="checkbox" checked={form.disclosure_required} onChange={(e) => setForm({ ...form, disclosure_required: e.target.checked })} />
              Require disclosure overlay/caption
            </label>
            <button className="btn btn-primary" type="submit" disabled={busy}>
              Save Campaign
            </button>
          </div>
        </form>
      )}

      <div className="card">
        <div className="card-title">Ranked Campaign Board ({campaigns.length})</div>
        {campaigns.length === 0 ? (
          <p style={{ color: "var(--muted)", margin: 0 }}>No campaigns recorded yet.</p>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Campaign</th>
                  <th>Terms</th>
                  <th>Rules &amp; Geo</th>
                  <th>Est. $/Clip</th>
                  <th>Est. $/Hour</th>
                  <th>Flags</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {campaigns.map((c) => (
                  <tr key={c.id}>
                    <td>
                      <strong>{c.title}</strong>
                      <div style={{ fontSize: 12, color: "var(--muted)" }}>
                        {c.brand_name || "—"} • {c.platform}
                      </div>
                      {c.data_attribution && (
                        <div style={{ fontSize: 11, color: "var(--muted)" }}>
                          <a href={c.data_attribution_url || "https://clippingalpha.com/data"} target="_blank" rel="noreferrer">
                            {c.data_attribution}
                          </a>
                        </div>
                      )}
                    </td>
                    <td>
                      <div>${c.cpm_usd.toFixed(2)} CPM</div>
                      <div style={{ fontSize: 11, color: "var(--muted)" }}>
                        Rem: ${c.remaining_budget_usd.toLocaleString()} • Min: {c.min_views_for_payout.toLocaleString()}
                      </div>
                    </td>
                    <td style={{ fontSize: 12 }}>
                      <div>
                        {c.min_clip_duration_sec}-{c.max_clip_duration_sec}s • {c.aspect_ratio}
                      </div>
                      <div style={{ color: "var(--muted)" }}>
                        Creator: {(c.creator_allowed_countries || ["GLOBAL"]).join(",")} • Aud:{" "}
                        {(c.audience_allowed_countries || c.allowed_countries).join(",")}
                      </div>
                    </td>
                    <td>${c.expected_net_per_clip_usd.toFixed(2)}</td>
                    <td>
                      <strong style={{ color: c.eligible_for_user ? "#4ade80" : "var(--muted)" }}>
                        ${c.est_revenue_per_hour_usd.toFixed(2)}/hr
                      </strong>
                    </td>
                    <td>
                      <div className="row-flex">
                        <span className={`badge ${c.eligible_for_user ? "badge-green" : "badge-red"}`}>
                          {c.effective_status}
                        </span>
                        {c.flags.map((f) => (
                          <span key={f} className="badge badge-amber">
                            {f}
                          </span>
                        ))}
                      </div>
                    </td>
                    <td>
                      <div className="row-flex">
                        <button className="btn btn-sm" onClick={() => handleStatusToggle(c)}>
                          {c.status === "active" ? "Pause" : "Activate"}
                        </button>
                        <button
                          className="btn btn-sm btn-danger"
                          onClick={async () => {
                            await api.deleteCampaign(c.id);
                            await onRefresh();
                          }}
                        >
                          Del
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}
