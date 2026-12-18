import React, { useEffect, useState } from "react";
import { api } from "../api/client";
import { Campaign, EditingTemplate, MomentCandidate, SourceMedia, TranscriptSegment } from "../types";

interface IngestionMomentsPageProps {
  sources: SourceMedia[];
  campaigns: Campaign[];
  templates: EditingTemplate[];
  moments: MomentCandidate[];
  onRefresh: () => Promise<void>;
  onOpenClipInStudio: (clipId: number) => void;
}

export function IngestionMomentsPage({
  sources,
  campaigns,
  templates,
  moments,
  onRefresh,
  onOpenClipInStudio,
}: IngestionMomentsPageProps) {
  const [selectedSourceId, setSelectedSourceId] = useState<number | null>(sources[0]?.id ?? null);
  const [segments, setSegments] = useState<TranscriptSegment[]>([]);
  const [targetCampaignId, setTargetCampaignId] = useState<string>("");
  const [selectedTemplateId, setSelectedTemplateId] = useState<string>(
    templates.find((t) => t.is_default)?.id?.toString() || templates[0]?.id?.toString() || ""
  );
  const [useGemini, setUseGemini] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [info, setInfo] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const [localPath, setLocalPath] = useState("");
  const [assetUrl, setAssetUrl] = useState("");
  const [title, setTitle] = useState("");
  const [ownershipType, setOwnershipType] = useState("owned_creator");
  const [rightsHolder, setRightsHolder] = useState("");
  const [licenseRef, setLicenseRef] = useState("");
  const [permissionVerified, setPermissionVerified] = useState(false);
  const [languageHint, setLanguageHint] = useState("auto");

  useEffect(() => {
    if (!selectedSourceId && sources[0]) {
      setSelectedSourceId(sources[0].id);
    }
  }, [sources, selectedSourceId]);

  useEffect(() => {
    if (!selectedSourceId) {
      setSegments([]);
      return;
    }
    api
      .getTranscript(selectedSourceId)
      .then((res) => setSegments(res.segments || []))
      .catch(() => setSegments([]));
  }, [selectedSourceId, sources]);

  const selectedSource = sources.find((s) => s.id === selectedSourceId) || null;
  const sourceMoments = moments.filter((m) => !selectedSourceId || m.source_id === selectedSourceId);

  async function handleIngestLocal(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setInfo(null);
    setBusy(true);
    try {
      const res = await api.ingestLocalSource({
        file_path: localPath.trim(),
        title: title.trim() || null,
        ownership_type: ownershipType,
        rights_holder: rightsHolder,
        license_reference: licenseRef,
        permission_verified: permissionVerified,
        language_hint: languageHint,
        auto_transcribe: true,
      });
      setSelectedSourceId(res.source.id);
      setLocalPath("");
      setTitle("");
      setInfo(
        res.deduplicated
          ? `Deduplicated: file matches existing SHA-256 source #${res.source.id}.`
          : `Ingested source #${res.source.id}. Local transcription job queued.`
      );
      await onRefresh();
    } catch (err: any) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  async function handleIngestUrl(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setInfo(null);
    setBusy(true);
    try {
      const res = await api.ingestUrlSource({
        url: assetUrl.trim(),
        title: title.trim() || null,
        ownership_type: ownershipType,
        rights_holder: rightsHolder,
        license_reference: licenseRef,
        permission_verified: permissionVerified,
        language_hint: languageHint,
        auto_transcribe: true,
      });
      setSelectedSourceId(res.source.id);
      setAssetUrl("");
      setInfo(`Downloaded campaign asset #${res.source.id} and queued transcription.`);
      await onRefresh();
    } catch (err: any) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  async function handleUploadFile(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    if (!file) return;
    setError(null);
    setInfo(null);
    setBusy(true);
    try {
      const fd = new FormData();
      fd.append("file", file);
      fd.append("title", title.trim() || file.name);
      fd.append("ownership_type", ownershipType);
      fd.append("rights_holder", rightsHolder);
      fd.append("license_reference", licenseRef);
      fd.append("permission_verified", String(permissionVerified));
      fd.append("language_hint", languageHint);
      fd.append("auto_transcribe", "true");
      const res = await api.uploadSource(fd);
      setSelectedSourceId(res.source.id);
      setInfo(`Uploaded "${res.source.title}" (#${res.source.id}) and queued transcription.`);
      await onRefresh();
    } catch (err: any) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  async function handleDetectMoments() {
    if (!selectedSourceId) return;
    setError(null);
    setInfo(null);
    setBusy(true);
    try {
      const res = await api.detectMoments(selectedSourceId, {
        campaign_id: targetCampaignId ? Number(targetCampaignId) : null,
        use_gemini: useGemini,
      });
      setInfo(`Moment detection queued (Job #${res.job_id}). Check System Queue or wait a moment.`);
      await onRefresh();
    } catch (err: any) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  async function handleRunAutopilot() {
    if (!selectedSourceId) return;
    setError(null);
    setInfo(null);
    setBusy(true);
    try {
      const res = await api.runAutopilotProduction({
        source_id: selectedSourceId,
        campaign_id: targetCampaignId ? Number(targetCampaignId) : null,
        template_id: selectedTemplateId ? Number(selectedTemplateId) : null,
        language_hint: languageHint,
        top_n: 3,
        preview_quality: "draft",
        use_gemini: useGemini,
        async_job: true,
      });
      setInfo(`Queued 14-step Autopilot Production Pipeline (Job #${res.job_id}). Top 3 draft clips will appear in Editor & Review Inbox.`);
      await onRefresh();
    } catch (err: any) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  async function handleCreateClipFromMoment(m: MomentCandidate) {
    setError(null);
    setBusy(true);
    try {
      const clip = await api.createClip({
        source_id: m.source_id,
        moment_id: m.id,
        campaign_id: targetCampaignId ? Number(targetCampaignId) : m.campaign_id,
        template_id: selectedTemplateId ? Number(selectedTemplateId) : null,
        title: m.suggested_title,
        auto_render: true,
      });
      await onRefresh();
      onOpenClipInStudio(clip.id);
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
          <h2>Modules 2 &amp; 3: Source Ingestion &amp; AI Moment Detection</h2>
          <p>
            SHA-256 deduplicated ingest, permission tracking, local Whisper transcription, PySceneDetect cuts,
            and verbatim-grounded 20–60s highlight detection.
          </p>
        </div>
      </div>

      {error && <div className="alert alert-error">{error}</div>}
      {info && <div className="alert alert-info">{info}</div>}

      <div className="card">
        <div className="card-title">Ingest Authorized Video Source</div>
        <div className="form-grid">
          <div className="field">
            <label>Title (optional)</label>
            <input value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Podcast Ep 42" />
          </div>
          <div className="field">
            <label>Ownership Type</label>
            <select value={ownershipType} onChange={(e) => setOwnershipType(e.target.value)}>
              <option value="owned_creator">Owned Creator Content</option>
              <option value="campaign_asset">Campaign-Provided Asset</option>
              <option value="licensed_partner">Licensed Partner Footage</option>
              <option value="creative_commons">Creative Commons</option>
            </select>
          </div>
          <div className="field">
            <label>Rights Holder / License Reference</label>
            <input
              value={rightsHolder}
              onChange={(e) => setRightsHolder(e.target.value)}
              placeholder="Creator / Brand LLC"
            />
          </div>
          <div className="field">
            <label>License / Permission URL or Ref</label>
            <input
              value={licenseRef}
              onChange={(e) => setLicenseRef(e.target.value)}
              placeholder="Campaign brief / written consent"
            />
          </div>
          <div className="field">
            <label>Spoken Language</label>
            <select value={languageHint} onChange={(e) => setLanguageHint(e.target.value)}>
              <option value="auto">Auto Detect (Multilingual)</option>
              <option value="en">English</option>
              <option value="hi">Hindi (Devanagari)</option>
              <option value="hinglish">Hinglish (Mixed Hindi + English)</option>
            </select>
          </div>
        </div>
        <label className="row-flex" style={{ marginBottom: 12, fontSize: 13 }}>
          <input
            type="checkbox"
            checked={permissionVerified}
            onChange={(e) => setPermissionVerified(e.target.checked)}
          />
          I confirm authorized clipping permission for this source footage
        </label>

        <div className="grid-2" style={{ marginBottom: 0 }}>
          <form onSubmit={handleIngestLocal} className="row-flex">
            <input
              style={{ flex: 1, background: "#0d131f", border: "1px solid var(--border)", color: "var(--text)", padding: "7px 9px", borderRadius: 6 }}
              placeholder="/Users/.../episode.mp4 (zero-copy local path)"
              value={localPath}
              onChange={(e) => setLocalPath(e.target.value)}
            />
            <button className="btn btn-primary" disabled={busy}>
              Ingest Local Path
            </button>
          </form>

          <form onSubmit={handleIngestUrl} className="row-flex">
            <input
              style={{ flex: 1, background: "#0d131f", border: "1px solid var(--border)", color: "var(--text)", padding: "7px 9px", borderRadius: 6 }}
              placeholder="https://cdn.campaign.com/raw-footage.mp4"
              value={assetUrl}
              onChange={(e) => setAssetUrl(e.target.value)}
            />
            <button className="btn" disabled={busy}>
              Download Asset
            </button>
            <label className="btn" style={{ cursor: "pointer" }}>
              Upload File
              <input type="file" accept="video/*" hidden onChange={handleUploadFile} />
            </label>
          </form>
        </div>
      </div>

      <div className="grid-2">
        <div className="card">
          <div className="card-title">Ingested Sources ({sources.length})</div>
          {sources.length === 0 ? (
            <p style={{ color: "var(--muted)", margin: 0 }}>No sources ingested yet.</p>
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Source</th>
                    <th>Media</th>
                    <th>Rights</th>
                    <th>Transcript</th>
                  </tr>
                </thead>
                <tbody>
                  {sources.map((s) => (
                    <tr
                      key={s.id}
                      onClick={() => setSelectedSourceId(s.id)}
                      style={{
                        cursor: "pointer",
                        background: s.id === selectedSourceId ? "rgba(56,189,248,0.08)" : undefined,
                      }}
                    >
                      <td>
                        <strong>#{s.id} {s.title}</strong>
                        <div className="mono" style={{ color: "var(--muted)" }}>
                          {s.file_sha256.slice(0, 12)}…
                        </div>
                      </td>
                      <td style={{ fontSize: 12 }}>
                        {s.duration_sec.toFixed(1)}s • {s.width}x{s.height} {s.is_hdr ? "• HDR→SDR" : ""}
                      </td>
                      <td>
                        <span className={`badge ${s.permission_verified ? "badge-green" : "badge-red"}`}>
                          {s.permission_verified ? s.ownership_type : "unverified"}
                        </span>
                      </td>
                      <td>
                        <div className="row-flex">
                          <span
                            className={`badge ${
                              s.transcription_status === "completed" ? "badge-green" : "badge-amber"
                            }`}
                          >
                            {s.transcription_status} ({s.segments_count})
                          </span>
                          {s.transcription_status !== "completed" && (
                            <button
                              className="btn btn-sm"
                              onClick={async (e) => {
                                e.stopPropagation();
                                await api.transcribeSource(s.id, true, languageHint);
                                await onRefresh();
                              }}
                            >
                              Transcribe
                            </button>
                          )}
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
          <div className="card-title">
            <span>
              Transcript &amp; Moment Trigger {selectedSource ? `— ${selectedSource.title}` : ""}
            </span>
            {selectedSource && (
              <button
                className="btn btn-sm"
                onClick={async () => {
                  await api.updateSourcePermissions(selectedSource.id, {
                    permission_verified: !selectedSource.permission_verified,
                  });
                  await onRefresh();
                }}
              >
                Toggle Permission
              </button>
            )}
          </div>

          <div className="form-grid" style={{ marginBottom: 10 }}>
            <div className="field">
              <label>Target Campaign Context</label>
              <select value={targetCampaignId} onChange={(e) => setTargetCampaignId(e.target.value)}>
                <option value="">General High-Retention</option>
                {campaigns.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.title} (${c.est_revenue_per_hour_usd.toFixed(2)}/hr)
                  </option>
                ))}
              </select>
            </div>
            <div className="field">
              <label>Default Studio Template</label>
              <select value={selectedTemplateId} onChange={(e) => setSelectedTemplateId(e.target.value)}>
                {templates.map((t) => (
                  <option key={t.id} value={t.id}>
                    {t.name}
                  </option>
                ))}
              </select>
            </div>
          </div>

          <div className="row-flex" style={{ marginBottom: 12 }}>
            <label className="row-flex" style={{ fontSize: 13 }}>
              <input type="checkbox" checked={useGemini} onChange={(e) => setUseGemini(e.target.checked)} />
              Use Paid Gemini API (requires opt-in in System &amp; Vault; unchecked = $0 local heuristic)
            </label>
            <button
              className="btn btn-primary"
              disabled={!selectedSource || busy || selectedSource.transcription_status !== "completed"}
              onClick={handleDetectMoments}
            >
              Detect 20–60s Moments
            </button>
            <button
              className="btn btn-success"
              disabled={!selectedSource || busy || !selectedSource.permission_verified}
              onClick={handleRunAutopilot}
            >
              Launch 1-Click Autopilot (Top 3)
            </button>
          </div>

          <div
            style={{
              maxHeight: 210,
              overflowY: "auto",
              background: "#0d131f",
              border: "1px solid var(--border)",
              borderRadius: 6,
              padding: 10,
            }}
          >
            {segments.length === 0 ? (
              <span style={{ color: "var(--muted)" }}>
                No transcript segments yet for selected source.
              </span>
            ) : (
              segments.map((seg) => (
                <div key={seg.id} style={{ marginBottom: 6 }}>
                  <span className="mono" style={{ color: "var(--accent)", marginRight: 8 }}>
                    [{seg.start_sec.toFixed(1)}s]
                  </span>
                  <span>{seg.text}</span>
                </div>
              ))
            )}
          </div>
        </div>
      </div>

      <div className="card">
        <div className="card-title">Detected Moment Candidates ({sourceMoments.length})</div>
        {sourceMoments.length === 0 ? (
          <p style={{ color: "var(--muted)", margin: 0 }}>
            Run Moment Detection on a transcribed source to generate ranked 20–60s clip candidates.
          </p>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Window</th>
                  <th>Category &amp; Hook</th>
                  <th>Verbatim Transcript</th>
                  <th>Scores (Standalone / Retention / Campaign)</th>
                  <th>Action</th>
                </tr>
              </thead>
              <tbody>
                {sourceMoments.map((m) => (
                  <tr key={m.id}>
                    <td className="mono">
                      {m.start_sec.toFixed(1)}s – {m.end_sec.toFixed(1)}s
                      <div style={{ color: "var(--muted)" }}>{m.duration_sec.toFixed(1)}s</div>
                    </td>
                    <td>
                      <div className="row-flex">
                        <span className="badge badge-blue">{m.category}</span>
                        <span className="badge">{m.analysis_method}</span>
                        {m.grounding_verified && <span className="badge badge-green">verbatim</span>}
                      </div>
                      <div style={{ marginTop: 4 }}>
                        <strong>{m.suggested_title}</strong>
                      </div>
                      {m.suggested_description && (
                        <div style={{ fontSize: 12, color: "#cbd5e1", marginTop: 2 }}>{m.suggested_description}</div>
                      )}
                      <div style={{ fontSize: 12, color: "var(--muted)" }}>{m.why_it_works}</div>
                    </td>
                    <td style={{ maxWidth: 360, fontSize: 12 }}>{m.verbatim_transcript}</td>
                    <td>
                      <strong>{m.composite_score.toFixed(1)}</strong>{" "}
                      <span style={{ fontSize: 10, color: "var(--muted)" }} title={m.score_note || "Estimated score only"}>
                        (est.)
                      </span>
                      <div style={{ fontSize: 11, color: "var(--muted)" }}>
                        S:{m.standalone_score} • R:{m.retention_score} • C:{m.campaign_relevance_score}
                      </div>
                    </td>
                    <td>
                      <button
                        className="btn btn-sm btn-primary"
                        disabled={busy}
                        onClick={() => handleCreateClipFromMoment(m)}
                      >
                        Create &amp; Render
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
