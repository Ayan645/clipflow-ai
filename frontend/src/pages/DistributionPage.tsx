import React, { useEffect, useState } from "react";
import { api } from "../api/client";
import { Campaign, CampaignSubmission, ClipItem, DistributionJob } from "../types";

interface DistributionPageProps {
  clips: ClipItem[];
  campaigns: Campaign[];
  distributionJobs: DistributionJob[];
  submissions: CampaignSubmission[];
  onRefresh: () => Promise<void>;
}

export function DistributionPage({
  clips,
  campaigns,
  distributionJobs,
  submissions,
  onRefresh,
}: DistributionPageProps) {
  const approvedClips = clips.filter((c) => c.review_status === "approved");
  const [clipId, setClipId] = useState<string>(approvedClips[0]?.id?.toString() || "");
  const [platform, setPlatform] = useState("youtube_shorts");
  const [mode, setMode] = useState("manual_export");
  const [privacyStatus, setPrivacyStatus] = useState("public");
  const [hostedUrl, setHostedUrl] = useState("");
  const [scheduledFor, setScheduledFor] = useState("");
  const [urlInputs, setUrlInputs] = useState<Record<number, string>>({});
  const [subInputs, setSubInputs] = useState<Record<number, { extId: string; notes: string }>>({});
  const [accountStatus, setAccountStatus] = useState<any[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [info, setInfo] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api
      .getAccountStatus()
      .then((res) => setAccountStatus(res?.platforms || []))
      .catch(() => setAccountStatus([]));
  }, []);

  async function handleCreateDistribution(e: React.FormEvent) {
    e.preventDefault();
    if (!clipId) return;
    setError(null);
    setInfo(null);
    setBusy(true);
    try {
      const res = await api.createDistributionJob({
        clip_id: Number(clipId),
        platform,
        mode,
        privacy_status: privacyStatus,
        public_video_url: hostedUrl || null,
        scheduled_for: scheduledFor ? new Date(scheduledFor).toISOString() : null,
      });
      setInfo(
        `Distribution job #${res.id} created (status=${res.status}).${
          res.error_message ? ` API notice: ${res.error_message}` : ""
        }`
      );
      await onRefresh();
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
          <h2>Module 6: Distribution &amp; Campaign Submission Queue</h2>
          <p>
            Only explicitly approved clips appear here. Supports official social APIs, scheduled queuing,
            manual export bundles, published URL tracking, and campaign portal submission tracking.
          </p>
        </div>
      </div>

      {error && <div className="alert alert-error">{error}</div>}
      {info && <div className="alert alert-info">{info}</div>}

      {accountStatus.length > 0 && (
        <div className="card" style={{ marginBottom: 14 }}>
          <div className="card-title">
            <span>Verified Social Account &amp; Export Readiness</span>
            <span className="badge">Honest Credential Check</span>
          </div>
          <div className="grid-3">
            {accountStatus.map((p) => (
              <div
                key={p.platform}
                style={{
                  padding: "10px 12px",
                  borderRadius: 8,
                  background: "rgba(15,23,42,0.7)",
                  border: "1px solid var(--border)",
                }}
              >
                <div className="row-flex" style={{ justifyContent: "space-between" }}>
                  <strong>{p.platform}</strong>
                  <span className={`badge ${p.connected ? "badge-green" : "badge-yellow"}`}>
                    {p.connected ? "API Configured" : "Manual Export Only"}
                  </span>
                </div>
                <div style={{ fontSize: 11, color: "var(--muted)", marginTop: 4 }}>
                  {p.connected
                    ? "Credentials present in encrypted vault."
                    : `Missing: ${(p.missing_keys || []).join(", ")} (Add in Advanced -> System & Vault)`}
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      <form className="card" onSubmit={handleCreateDistribution}>
        <div className="card-title">Schedule / Publish / Export Approved Clip</div>
        {approvedClips.length === 0 ? (
          <p style={{ color: "var(--muted)", margin: 0 }}>
            No approved clips yet. Approve a rendered clip in Editor &amp; Review first.
          </p>
        ) : (
          <div className="form-grid">
            <div className="field">
              <label>Approved Clip</label>
              <select value={clipId} onChange={(e) => setClipId(e.target.value)}>
                <option value="">Select clip...</option>
                {approvedClips.map((c) => (
                  <option key={c.id} value={c.id}>
                    #{c.id} {c.title}
                  </option>
                ))}
              </select>
            </div>
            <div className="field">
              <label>Platform</label>
              <select value={platform} onChange={(e) => setPlatform(e.target.value)}>
                <option value="youtube_shorts">YouTube Shorts (Data API v3)</option>
                <option value="tiktok">TikTok (Content Posting API v2)</option>
                <option value="instagram_reels">Instagram Reels (Graph API)</option>
                <option value="manual_export">Manual Export Package</option>
              </select>
            </div>
            <div className="field">
              <label>Delivery Mode</label>
              <select value={mode} onChange={(e) => setMode(e.target.value)}>
                <option value="manual_export">Manual Export Bundle (ZIP + SRT + Copy)</option>
                <option value="official_api">Official Social API Upload</option>
              </select>
            </div>
            {mode === "official_api" && platform === "instagram_reels" && (
              <label>Hosted video URL (HTTPS)
                <input type="url" required value={hostedUrl} onChange={e => setHostedUrl(e.target.value)} />
              </label>
            )}
            <div className="field">
              <label>Visibility</label>
              <select value={privacyStatus} onChange={(e) => setPrivacyStatus(e.target.value)}>
                <option value="public">Public</option>
                <option value="unlisted">Unlisted</option>
                <option value="private">Private</option>
              </select>
            </div>
            <div className="field">
              <label>Schedule (optional local time)</label>
              <input
                type="datetime-local"
                value={scheduledFor}
                onChange={(e) => setScheduledFor(e.target.value)}
              />
            </div>
            <div className="field" style={{ justifyContent: "flex-end" }}>
              <button className="btn btn-primary" disabled={busy || !clipId}>
                Create Distribution Job
              </button>
            </div>
          </div>
        )}
      </form>

      <div className="card">
        <div className="card-title">Distribution Queue &amp; Published URLs ({distributionJobs.length})</div>
        {distributionJobs.length === 0 ? (
          <p style={{ color: "var(--muted)", margin: 0 }}>No distribution jobs yet.</p>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Job</th>
                  <th>Platform / Mode</th>
                  <th>Status</th>
                  <th>Published URL / Export Bundle</th>
                  <th>Record Live Post URL</th>
                </tr>
              </thead>
              <tbody>
                {distributionJobs.map((j) => (
                  <tr key={j.id}>
                    <td>
                      <strong>#{j.id}</strong> Clip #{j.clip_id}
                    </td>
                    <td>
                      {j.platform} <span className="badge">{j.mode}</span>
                      {j.scheduled_for && (
                        <div style={{ fontSize: 11, color: "var(--muted)" }}>
                          Sched: {new Date(j.scheduled_for).toLocaleString()}
                        </div>
                      )}
                    </td>
                    <td>
                      <span
                        className={`badge ${
                          j.status === "published"
                            ? "badge-green"
                            : j.status === "failed"
                            ? "badge-red"
                            : "badge-blue"
                        }`}
                      >
                        {j.status}
                      </span>
                      {j.error_message && (
                        <div style={{ fontSize: 11, color: "#fca5a5", maxWidth: 260, marginTop: 4 }}>
                          {j.error_message}
                        </div>
                      )}
                    </td>
                    <td>
                      {j.published_url && (
                        <div>
                          <a href={j.published_url} target="_blank" rel="noreferrer">
                            {j.published_url}
                          </a>
                        </div>
                      )}
                      {j.export_bundle_path && (
                        <a
                          className="btn btn-sm"
                          style={{ marginTop: 4 }}
                          href={`/api/clips/${j.clip_id}/export/clip_${j.clip_id}_bundle.zip`}
                          download
                        >
                          Download Export ZIP
                        </a>
                      )}
                    </td>
                    <td>
                      <div className="row-flex">
                        <input
                          style={{
                            background: "#0d131f",
                            border: "1px solid var(--border)",
                            color: "var(--text)",
                            padding: "5px 7px",
                            borderRadius: 6,
                            width: 210,
                          }}
                          placeholder="https://youtube.com/shorts/..."
                          value={urlInputs[j.id] ?? j.published_url ?? ""}
                          onChange={(e) => setUrlInputs({ ...urlInputs, [j.id]: e.target.value })}
                        />
                        <button
                          className="btn btn-sm"
                          onClick={async () => {
                            setError(null);
                            try {
                              await api.recordPublishedUrl(j.id, urlInputs[j.id] || "");
                              setInfo(`Saved published URL for distribution job #${j.id} and synced submission queue.`);
                              await onRefresh();
                            } catch (err: any) {
                              setError(err.message);
                            }
                          }}
                        >
                          Save URL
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

      <div className="card">
        <div className="card-title">Manual Campaign Submission Queue ({submissions.length})</div>
        {submissions.length === 0 ? (
          <p style={{ color: "var(--muted)", margin: 0 }}>
            Recording a published URL on a campaign clip automatically creates a campaign submission checklist item here.
          </p>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Clip / Campaign</th>
                  <th>Published URL &amp; Portal</th>
                  <th>Status</th>
                  <th>Submission Ref &amp; Notes</th>
                  <th>Update</th>
                </tr>
              </thead>
              <tbody>
                {submissions.map((s) => {
                  const camp = campaigns.find((c) => c.id === s.campaign_id);
                  const cur = subInputs[s.id] || {
                    extId: s.external_submission_id || "",
                    notes: s.submission_notes || "",
                  };
                  return (
                    <tr key={s.id}>
                      <td>
                        <strong>Clip #{s.clip_id}</strong>
                        <div style={{ fontSize: 12, color: "var(--muted)" }}>
                          {camp ? camp.title : `Campaign #${s.campaign_id}`}
                        </div>
                      </td>
                      <td>
                        {s.published_url && (
                          <div>
                            <a href={s.published_url} target="_blank" rel="noreferrer">
                              {s.published_url}
                            </a>
                          </div>
                        )}
                        {s.submission_portal_url && (
                          <a href={s.submission_portal_url} target="_blank" rel="noreferrer" style={{ fontSize: 12 }}>
                            Open Campaign Portal →
                          </a>
                        )}
                      </td>
                      <td>
                        <select
                          value={s.status}
                          style={{ background: "#0d131f", border: "1px solid var(--border)", color: "var(--text)", padding: "5px", borderRadius: 6 }}
                          onChange={async (e) => {
                            await api.updateSubmission(s.id, { status: e.target.value });
                            await onRefresh();
                          }}
                        >
                          <option value="pending_manual_submit">pending_manual_submit</option>
                          <option value="submitted_awaiting_review">submitted_awaiting_review</option>
                          <option value="approved_by_campaign">approved_by_campaign</option>
                          <option value="rejected">rejected</option>
                          <option value="paid">paid</option>
                        </select>
                      </td>
                      <td>
                        <input
                          style={{ background: "#0d131f", border: "1px solid var(--border)", color: "var(--text)", padding: "4px 6px", borderRadius: 6, marginBottom: 4, width: 160 }}
                          placeholder="Portal Submission ID"
                          value={cur.extId}
                          onChange={(e) =>
                            setSubInputs({ ...subInputs, [s.id]: { ...cur, extId: e.target.value } })
                          }
                        />
                        <input
                          style={{ background: "#0d131f", border: "1px solid var(--border)", color: "var(--text)", padding: "4px 6px", borderRadius: 6, width: 160 }}
                          placeholder="Notes"
                          value={cur.notes}
                          onChange={(e) =>
                            setSubInputs({ ...subInputs, [s.id]: { ...cur, notes: e.target.value } })
                          }
                        />
                      </td>
                      <td>
                        <button
                          className="btn btn-sm"
                          onClick={async () => {
                            await api.updateSubmission(s.id, {
                              external_submission_id: cur.extId,
                              submission_notes: cur.notes,
                            });
                            await onRefresh();
                          }}
                        >
                          Save
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}
