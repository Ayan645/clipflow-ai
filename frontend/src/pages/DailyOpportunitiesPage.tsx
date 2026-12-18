import React, { useCallback, useEffect, useState } from "react";
import { api } from "../api/client";
import { Campaign } from "../types";

interface DailyOpportunitiesPageProps {
  creatorCountry: string;
  audienceCountry: string;
  onRefresh: () => Promise<void>;
  onSelectForProduction: () => void;
}

export function DailyOpportunitiesPage({
  creatorCountry,
  audienceCountry,
  onRefresh,
  onSelectForProduction,
}: DailyOpportunitiesPageProps) {
  const [items, setItems] = useState<Campaign[]>([]);
  const [eligibleOnly, setEligibleOnly] = useState(true);
  const [hideUnverified, setHideUnverified] = useState(false);
  const [platform, setPlatform] = useState("all");
  const [marketplace, setMarketplace] = useState("all");
  const [contentCategory, setContentCategory] = useState("all");
  const [maxDifficulty, setMaxDifficulty] = useState("high");
  const [minRevHr, setMinRevHr] = useState("0");
  const [search, setSearch] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [info, setInfo] = useState<string | null>(null);

  // Assisted marketplace brief import
  const [assistMp, setAssistMp] = useState("content_rewards");
  const [assistUrl, setAssistUrl] = useState("");
  const [assistTitle, setAssistTitle] = useState("");
  const [assistBrief, setAssistBrief] = useState("");
  const [indexUrl, setIndexUrl] = useState("");

  const load = useCallback(async () => {
    try {
      const data = await api.getDailyOpportunities({
        eligible_only: eligibleOnly,
        hide_unverified: hideUnverified,
        platform,
        marketplace,
        max_difficulty: maxDifficulty,
        content_category: contentCategory,
        min_rev_per_hour: Number(minRevHr) || 0,
        search,
      });
      setItems(data);
    } catch (err: any) {
      setError(err.message);
    }
  }, [eligibleOnly, hideUnverified, platform, marketplace, maxDifficulty, contentCategory, minRevHr, search]);

  useEffect(() => {
    load();
  }, [load]);

  async function handleAssistedImport(e: React.FormEvent) {
    e.preventDefault();
    if (!assistBrief.trim()) return;
    setError(null);
    setInfo(null);
    setBusy(true);
    try {
      const created = await api.importCampaignAssisted({
        marketplace_name: assistMp,
        campaign_url: assistUrl.trim() || undefined,
        title: assistTitle.trim() || undefined,
        brief_text: assistBrief,
      });
      setAssistBrief("");
      setAssistTitle("");
      setAssistUrl("");
      const unv = (created.unverified_fields || []).join(", ");
      setInfo(
        `Imported "${created.title}" ($${(created.risk_adjusted_rev_per_hour_usd ?? 0).toFixed(2)}/hr risk-adj).` +
          (unv ? ` Flagged unverified fields: ${unv}.` : " All extracted terms verified.")
      );
      await Promise.all([load(), onRefresh()]);
    } catch (err: any) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  async function handleSyncOpenIndex(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setInfo(null);
    setBusy(true);
    try {
      const res = await api.syncOpenMarketIndex({
        index_url: indexUrl.trim() || undefined,
      });
      const attr = res.attribution ? ` (${res.attribution} — ${res.license || "CC BY 4.0"})` : "";
      setInfo(`Open Market Index synced: ${res.created} created, ${res.updated} updated.${attr}`);
      await Promise.all([load(), onRefresh()]);
    } catch (err: any) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div>
      <div className="page-header">
        <div>
          <h2>Daily Opportunities Autopilot ({creatorCountry} Creator → {audienceCountry} Audience)</h2>
          <p>
            Multi-factor ranking by risk-adjusted revenue per active human hour (net CPM, fixed pay,
            approval probability, budget runway, and production difficulty).
          </p>
        </div>
        <button className="btn" onClick={load}>
          Refresh Recommendations
        </button>
      </div>

      {error && <div className="alert alert-error">{error}</div>}
      {info && <div className="alert alert-info">{info}</div>}

      <div className="card">
        <div className="card-title">Opportunity Filters</div>
        <div className="form-grid">
          <div className="field">
            <label>Platform</label>
            <select value={platform} onChange={(e) => setPlatform(e.target.value)}>
              <option value="all">All Platforms</option>
              <option value="youtube_shorts">YouTube Shorts</option>
              <option value="instagram_reels">Instagram Reels</option>
              <option value="tiktok">TikTok</option>
            </select>
          </div>
          <div className="field">
            <label>Marketplace</label>
            <select value={marketplace} onChange={(e) => setMarketplace(e.target.value)}>
              <option value="all">All Sources</option>
              <option value="content_rewards">Content Rewards (Whop)</option>
              <option value="musubi">Musubi (India UPI)</option>
              <option value="vyro">Vyro</option>
              <option value="clipster">Clipster</option>
              <option value="clipgrow">ClipGrow</option>
              <option value="clippingalpha">ClippingAlpha</option>
              <option value="manual">Manual / Direct</option>
            </select>
          </div>
          <div className="field">
            <label>Content Focus (Long-Form)</label>
            <select value={contentCategory} onChange={(e) => setContentCategory(e.target.value)}>
              <option value="all">All Categories</option>
              <option value="longform_priority">All Long-Form Specialty</option>
              <option value="podcast">Long-Form Podcasts</option>
              <option value="streamer_vod">Streamer VODs &amp; Reactions</option>
              <option value="interview">Interviews &amp; Debates</option>
              <option value="gaming">Gaming Livestreams</option>
              <option value="youtube_longform">Long-Form YouTube</option>
              <option value="storytelling">Emotional &amp; Cinematic Storytelling</option>
            </select>
          </div>
          <div className="field">
            <label>Max Production Difficulty</label>
            <select value={maxDifficulty} onChange={(e) => setMaxDifficulty(e.target.value)}>
              <option value="low">Low effort only</option>
              <option value="medium">Up to Medium</option>
              <option value="high">Include High effort</option>
            </select>
          </div>
          <div className="field">
            <label>Min Risk-Adj $/hr</label>
            <input type="number" step="1" min="0" value={minRevHr} onChange={(e) => setMinRevHr(e.target.value)} />
          </div>
          <div className="field">
            <label>Target Audience Geo</label>
            <select
              value={audienceCountry}
              onChange={async (e) => {
                await api.updateRuntimeSettings({ audience_country: e.target.value });
                await Promise.all([load(), onRefresh()]);
              }}
            >
              <option value="GLOBAL">GLOBAL (Any unrestricted viewers)</option>
              <option value="IN">IN (India audience)</option>
              <option value="US">US (United States audience)</option>
              <option value="GB">GB (United Kingdom audience)</option>
              <option value="AU">AU (Australia audience)</option>
              <option value="CA">CA (Canada audience)</option>
            </select>
          </div>
          <div className="field">
            <label>Search Campaign / Brand</label>
            <input value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Podcast, Tech, UPI..." />
          </div>
          <div className="field" style={{ justifyContent: "flex-end" }}>
            <label className="row-flex" style={{ marginTop: 18 }}>
              <input type="checkbox" checked={eligibleOnly} onChange={(e) => setEligibleOnly(e.target.checked)} />
              {creatorCountry} creator eligible only
            </label>
            <label className="row-flex">
              <input type="checkbox" checked={hideUnverified} onChange={(e) => setHideUnverified(e.target.checked)} />
              Hide unverified terms
            </label>
          </div>
        </div>
      </div>

      <div className="grid-2">
        <form className="card" onSubmit={handleAssistedImport}>
          <div className="card-title">Assisted Marketplace Brief Import (No Auth/Bot Bypass)</div>
          <div className="form-grid">
            <div className="field">
              <label>Marketplace</label>
              <select value={assistMp} onChange={(e) => setAssistMp(e.target.value)}>
                <option value="content_rewards">Whop Content Rewards</option>
                <option value="musubi">Musubi (India UPI)</option>
                <option value="vyro">Vyro</option>
                <option value="clipster">Clipster</option>
                <option value="clipgrow">ClipGrow</option>
                <option value="clippingalpha">ClippingAlpha</option>
                <option value="manual">Other / Direct Deal</option>
              </select>
            </div>
            <div className="field">
              <label>Campaign URL (optional)</label>
              <input value={assistUrl} onChange={(e) => setAssistUrl(e.target.value)} placeholder="https://whop.com/..." />
            </div>
            <div className="field">
              <label>Override Title (optional)</label>
              <input value={assistTitle} onChange={(e) => setAssistTitle(e.target.value)} placeholder="Podcast Clipping Bounty" />
            </div>
          </div>
          <div className="field">
            <label>Paste Campaign Brief / Terms Text *</label>
            <textarea
              rows={3}
              required
              value={assistBrief}
              onChange={(e) => setAssistBrief(e.target.value)}
              placeholder="Paste public campaign rules: e.g. $2.50 / 1k views on YouTube Shorts. Pool: $4,000. Min views: 5,000. Use #PodcastClips..."
            />
          </div>
          <button className="btn btn-primary" disabled={busy}>
            Parse &amp; Rank Brief
          </button>
        </form>

        <form className="card" onSubmit={handleSyncOpenIndex}>
          <div className="card-title">Permitted Public Open Index Sync (ClippingAlpha CC BY 4.0)</div>
          <p style={{ fontSize: 12, color: "var(--muted)", marginTop: 0 }}>
            Imports active public campaigns from{" "}
            <a href="https://clippingalpha.com/data" target="_blank" rel="noreferrer">
              Data: ClippingAlpha (clippingalpha.com)
            </a>{" "}
            licensed under{" "}
            <a href="https://creativecommons.org/licenses/by/4.0/" target="_blank" rel="noreferrer">
              CC BY 4.0
            </a>{" "}
            and verifies official campaign pages without scraping gated logins. Leave URL blank to fetch the live
            monthly open dataset.
          </p>
          <div className="field">
            <label>Open Index CSV or JSON URL (optional)</label>
            <input
              value={indexUrl}
              onChange={(e) => setIndexUrl(e.target.value)}
              placeholder="Leave blank for live monthly ClippingAlpha CSV + official page check"
            />
          </div>
          <button className="btn" disabled={busy}>
            Sync Open Index
          </button>
        </form>
      </div>

      <div className="card">
        <div className="card-title">Ranked Daily Recommendations ({items.length})</div>
        {items.length === 0 ? (
          <p style={{ color: "var(--muted)", margin: 0 }}>
            No matching opportunities under current filters. Relax filters or import a campaign brief above.
          </p>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Opportunity</th>
                  <th>Payout Structure</th>
                  <th>Risk Factors &amp; Actions</th>
                  <th>Risk-Adj $/Hour</th>
                  <th>Next Step</th>
                </tr>
              </thead>
              <tbody>
                {items.map((c) => (
                  <tr key={c.id}>
                    <td>
                      <strong>{c.title}</strong>
                      <div style={{ fontSize: 12, color: "var(--muted)" }}>
                        {c.marketplace_name || "manual"} • {c.brand_name || "—"} • {c.platform}
                        {c.content_category && (
                          <span className="badge badge-blue" style={{ marginLeft: 6 }}>
                            {c.content_category.replace("_", " ")}
                          </span>
                        )}
                        {c.automation_fit === "high" && (
                          <span className="badge badge-green" style={{ marginLeft: 4 }}>
                            high automation fit
                          </span>
                        )}
                      </div>
                      <div style={{ fontSize: 11, color: "var(--muted)" }}>
                        Creator: {(c.creator_allowed_countries || ["GLOBAL"]).join(", ")} • Audience:{" "}
                        {(c.audience_allowed_countries || ["GLOBAL"]).join(", ")}
                      </div>
                      {c.data_attribution && (
                        <div style={{ fontSize: 11, color: "var(--muted)" }}>
                          <a href={c.data_attribution_url || "https://clippingalpha.com/data"} target="_blank" rel="noreferrer">
                            {c.data_attribution}
                          </a>
                        </div>
                      )}
                      {c.last_verified_at && (
                        <div style={{ fontSize: 11, color: "var(--muted)" }}>
                          Verified: {new Date(c.last_verified_at).toLocaleDateString()}
                        </div>
                      )}
                    </td>
                    <td style={{ fontSize: 12 }}>
                      <div>
                        Net ${(c.net_cpm_usd ?? c.cpm_usd).toFixed(2)} CPM{" "}
                        {c.fixed_pay_usd ? `+ $${c.fixed_pay_usd.toFixed(2)} fixed` : ""}
                      </div>
                      <div style={{ color: "var(--muted)" }}>
                        Rem: ${c.remaining_budget_usd.toLocaleString()} ({c.budget_health || "healthy"}) • Min:{" "}
                        {c.min_views_for_payout.toLocaleString()}
                      </div>
                    </td>
                    <td style={{ fontSize: 12 }}>
                      <div>{c.recommendation_reason}</div>
                      <div className="row-flex" style={{ marginTop: 4 }}>
                        {(c.action_items || []).map((a, idx) => (
                          <span
                            key={idx}
                            className={`badge ${
                              a.startsWith("Blocked")
                                ? "badge-red"
                                : a.startsWith("Verify") || a.startsWith("Low")
                                ? "badge-amber"
                                : "badge-green"
                            }`}
                          >
                            {a}
                          </span>
                        ))}
                      </div>
                    </td>
                    <td>
                      <strong style={{ color: c.eligible_for_user ? "#4ade80" : "var(--muted)", fontSize: 15 }}>
                        ${(c.risk_adjusted_rev_per_hour_usd ?? c.est_revenue_per_hour_usd).toFixed(2)}/hr
                      </strong>
                      <div style={{ fontSize: 11, color: "var(--muted)" }}>
                        Est. ${(c.risk_adjusted_net_per_clip_usd ?? c.expected_net_per_clip_usd).toFixed(2)}/clip
                      </div>
                    </td>
                    <td>
                      <button className="btn btn-sm btn-primary" onClick={onSelectForProduction}>
                        Produce Clips
                      </button>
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
