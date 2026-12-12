import React, { useEffect, useRef, useState } from "react";
import { api } from "../api/client";
import { ClipTimelineWorkspace } from "../components/ClipTimelineWorkspace";
import {
  DEFAULT_SOUND_DRAFT,
  EMPTY_EFFECTS,
  StyleDraftState,
  StyleStudioPanel,
} from "../components/StyleStudioPanel";
import { Campaign, ClipItem, EditingTemplate, SourceMedia, WordToken } from "../types";

interface EditorReviewPageProps {
  clips: ClipItem[];
  sources: SourceMedia[];
  campaigns: Campaign[];
  templates: EditingTemplate[];
  selectedClipId: number | null;
  onSelectClip: (id: number | null) => void;
  onRefresh: () => Promise<void>;
  simpleMode?: boolean;
}

export function EditorReviewPage({
  clips,
  sources,
  campaigns,
  templates,
  selectedClipId,
  onSelectClip,
  onRefresh,
  simpleMode = false,
}: EditorReviewPageProps) {
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const [detail, setDetail] = useState<ClipItem | null>(null);
  const [currentTime, setCurrentTime] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [info, setInfo] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  // Quick new clip creation form
  const [newSourceId, setNewSourceId] = useState<string>(sources[0]?.id?.toString() || "");
  const [newCampaignId, setNewCampaignId] = useState<string>("");
  const [newTemplateId, setNewTemplateId] = useState<string>(templates[0]?.id?.toString() || "");
  const [newStart, setNewStart] = useState("0");
  const [newEnd, setNewEnd] = useState("25");
  const [newTitle, setNewTitle] = useState("");

  // Edit form state for selected clip
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [hashtagsText, setHashtagsText] = useState("");
  const [trimStart, setTrimStart] = useState("0");
  const [trimEnd, setTrimEnd] = useState("30");
  const [cropMode, setCropMode] = useState("auto_active_speaker");
  const [cropBias, setCropBias] = useState("0");
  const [removeSilence, setRemoveSilence] = useState(true);
  const [disclosureText, setDisclosureText] = useState("");
  const [templateId, setTemplateId] = useState("");
  const [campaignId, setCampaignId] = useState("");
  const [platformTarget, setPlatformTarget] = useState("universal_vertical");
  const [attestations, setAttestations] = useState<Record<string, boolean>>({});
  const [brollPath, setBrollPath] = useState("");
  const [brollStart, setBrollStart] = useState("2");
  const [brollEnd, setBrollEnd] = useState("5");
  const [creatorMinutes, setCreatorMinutes] = useState("10");
  const [words, setWords] = useState<WordToken[]>([]);
  const [reviewNotes, setReviewNotes] = useState("");
  const [approvedBy, setApprovedBy] = useState("creator");
  const [socialAccountLabel, setSocialAccountLabel] = useState("primary_account");
  const [checkedClipIds, setCheckedClipIds] = useState<number[]>([]);
  const [batchPresetId, setBatchPresetId] = useState<string>("");
  const [exportRes, setExportRes] = useState<any>(null);
  const [liveFrame, setLiveFrame] = useState<{ clipId: number; url: string } | null>(null);
  const liveFrameUrl = liveFrame && liveFrame.clipId === detail?.id ? liveFrame.url : null;
  useEffect(() => () => {
    if (liveFrame) URL.revokeObjectURL(liveFrame.url);
  }, [liveFrame]);
  const [previewMode, setPreviewMode] = useState<"video" | "live_frame" | "compare_original">("live_frame");
  const [showTechDetails, setShowTechDetails] = useState(false);
  const [styleDraft, setStyleDraft] = useState<StyleDraftState>({
    templateId: "",
    subtitleStyle: "modern_podcast",
    fontFamily: "Inter",
    secondaryFontFamily: "Playfair Display",
    fontWeight: 600,
    letterSpacing: 0,
    lineSpacing: 1.22,
    subtitleAnimation: "fade_rise",
    primaryColor: "#F8FAFC",
    highlightColor: "#D4F44B",
    positionYPct: 0.74,
    hookText: "",
    hookStyle: "animated_headline",
    hookDurationSec: 2.5,
    effects: { ...EMPTY_EFFECTS },
    graphicsRenderer: "editorial",
    soundDesign: { ...DEFAULT_SOUND_DRAFT },
  });

  useEffect(() => {
    if (!batchPresetId && templates[0]) {
      setBatchPresetId(String(templates[0].id));
    }
  }, [templates, batchPresetId]);

  useEffect(() => {
    if (!selectedClipId && clips[0]) {
      onSelectClip(clips[0].id);
    }
  }, [clips, selectedClipId, onSelectClip]);

  const selectedVersion = clips.find(c => c.id === selectedClipId)?.updated_at;
  useEffect(() => {
    let current = true;
    setExportRes(null);
    if (!selectedClipId) {
      setDetail(null);
      return;
    }
    api
      .getClip(selectedClipId)
      .then((c: ClipItem) => {
        if (!current) return;
        setDetail(c);
        setTitle(c.title);
        setDescription(c.description);
        setHashtagsText((c.hashtags || []).join(", "));
        setTrimStart(String(c.trim_start_sec));
        setTrimEnd(String(c.trim_end_sec));
        setCropMode(c.crop_mode);
        setCropBias(String(c.crop_x_bias));
        setRemoveSilence(c.remove_silence);
        setDisclosureText(c.disclosure_text_override || "");
        setTemplateId(c.template_id ? String(c.template_id) : "");
        setCampaignId(c.campaign_id ? String(c.campaign_id) : "");
        setPlatformTarget(c.platform_target || "universal_vertical");
        setAttestations(c.compliance_attestations || {});
        setBrollPath(c.broll_path || "");
        setBrollStart(c.broll_start_sec != null ? String(c.broll_start_sec) : "2");
        setBrollEnd(c.broll_end_sec != null ? String(c.broll_end_sec) : "5");
        setCreatorMinutes(String(c.creator_minutes_spent || 10));
        setSocialAccountLabel(c.social_account_label || "primary_account");
        setWords(c.captions_override || []);
        setReviewNotes(c.review_notes || "");
        const matchedTpl = templates.find((t) => t.id === c.template_id) || templates.find((t) => t.is_default) || templates[0];
        const ov = (c.style_overrides || {}) as Record<string, any>;
        setStyleDraft({
          templateId: c.template_id ? String(c.template_id) : (matchedTpl ? String(matchedTpl.id) : ""),
          subtitleStyle: String(ov.subtitle_style || matchedTpl?.subtitle_style || "modern_podcast"),
          fontFamily: String(ov.font_family || matchedTpl?.font_family || "Inter"),
          secondaryFontFamily: String(ov.secondary_font_family || matchedTpl?.secondary_font_family || "Playfair Display"),
          fontWeight: Number(ov.font_weight || matchedTpl?.font_weight || 600),
          letterSpacing: Number(ov.letter_spacing ?? matchedTpl?.letter_spacing ?? 0),
          lineSpacing: Number(ov.line_spacing ?? matchedTpl?.line_spacing ?? 1.22),
          subtitleAnimation: String(ov.subtitle_animation || matchedTpl?.subtitle_animation || "fade_rise"),
          primaryColor: String(ov.subtitle_primary_color || matchedTpl?.subtitle_primary_color || "#F8FAFC"),
          highlightColor: String(ov.subtitle_highlight_color || matchedTpl?.subtitle_highlight_color || "#D4F44B"),
          positionYPct: Number(ov.subtitle_position_y_pct ?? matchedTpl?.subtitle_position_y_pct ?? 0.74),
          hookText: c.hook_text || "",
          hookStyle: c.hook_style || matchedTpl?.hook_style_default || "animated_headline",
          hookDurationSec: c.hook_duration_sec ?? matchedTpl?.hook_duration_default_sec ?? 2.5,
          effects: {
            ...EMPTY_EFFECTS,
            ...(matchedTpl?.effects || {}),
            ...(ov.effects || {}),
          },
          graphicsRenderer: ov.graphics_renderer === "browser" ? "browser" : "editorial",
          soundDesign: {
            ...DEFAULT_SOUND_DRAFT,
            ...(ov.sound_design || {}),
          },
        });
        setPreviewMode(c.render_status === "rendered" ? "video" : "live_frame");
      })
      .catch((err) => setError(err.message));
    return () => { current = false; };
  }, [selectedClipId, selectedVersion, templates]);

  async function handleQuickCreate(e: React.FormEvent) {
    e.preventDefault();
    if (!newSourceId) return;
    setError(null);
    setBusy(true);
    try {
      const created = await api.createClip({
        source_id: Number(newSourceId),
        campaign_id: newCampaignId ? Number(newCampaignId) : null,
        template_id: newTemplateId ? Number(newTemplateId) : null,
        title: newTitle.trim() || null,
        trim_start_sec: Number(newStart),
        trim_end_sec: Number(newEnd),
        auto_render: true,
      });
      await onRefresh();
      onSelectClip(created.id);
      setInfo(`Created Clip #${created.id} and queued hardware-accelerated render.`);
    } catch (err: any) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  async function handleSaveEdits(andRerender = false, quality: "draft" | "final" = "final") {
    if (!detail) return;
    setError(null);
    setInfo(null);
    setBusy(true);
    try {
      await api.updateClip(detail.id, {
        title,
        description,
        hashtags: hashtagsText
          .split(",")
          .map((s) => s.trim())
          .filter(Boolean),
        campaign_id: campaignId ? Number(campaignId) : null,
        template_id: styleDraft.templateId ? Number(styleDraft.templateId) : (templateId ? Number(templateId) : null),
        platform_target: platformTarget,
        hook_text: styleDraft.hookText.trim() || null,
        hook_style: styleDraft.hookStyle,
        hook_duration_sec: styleDraft.hookDurationSec,
        style_overrides: {
          subtitle_style: styleDraft.subtitleStyle,
          font_family: styleDraft.fontFamily,
          secondary_font_family: styleDraft.secondaryFontFamily,
          font_weight: styleDraft.fontWeight,
          letter_spacing: styleDraft.letterSpacing,
          line_spacing: styleDraft.lineSpacing,
          subtitle_animation: styleDraft.subtitleAnimation,
          subtitle_primary_color: styleDraft.primaryColor,
          subtitle_highlight_color: styleDraft.highlightColor,
          subtitle_position_y_pct: styleDraft.positionYPct,
          effects: styleDraft.effects,
          graphics_renderer: styleDraft.graphicsRenderer || "editorial",
          sound_design: styleDraft.soundDesign || DEFAULT_SOUND_DRAFT,
        },
        broll_path: brollPath.trim() || null,
        broll_start_sec: brollPath.trim() ? Number(brollStart) : null,
        broll_end_sec: brollPath.trim() ? Number(brollEnd) : null,
        compliance_attestations: attestations,
        trim_start_sec: Number(trimStart),
        trim_end_sec: Number(trimEnd),
        crop_mode: cropMode,
        crop_x_bias: Number(cropBias),
        remove_silence: removeSilence,
        disclosure_text_override: disclosureText.trim() || null,
        captions_override: words.length > 0 ? words : null,
        creator_minutes_spent: Number(creatorMinutes),
        social_account_label: socialAccountLabel.trim() || "primary_account",
        review_notes: reviewNotes,
      });
      if (andRerender) {
        const r = await api.renderClip(detail.id, quality);
        setInfo(`Saved edits & queued ${quality.toUpperCase()} render (Job #${r.job_id}).`);
      } else {
        setInfo("Saved clip edits.");
      }
      await onRefresh();
    } catch (err: any) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  async function handleValidate() {
    if (!detail) return;
    setError(null);
    try {
      const v = await api.validateClip(detail.id);
      setInfo(v.passed ? "All campaign compliance checks passed!" : "Compliance issues detected — review errors below.");
      await onRefresh();
    } catch (err: any) {
      setError(err.message);
    }
  }

  async function handleApprove() {
    if (!detail) return;
    setError(null);
    setBusy(true);
    try {
      await api.approveClip(detail.id, {
        approved_by: approvedBy,
        review_notes: reviewNotes,
        attestations,
      });
      setInfo(`Clip #${detail.id} explicitly approved for distribution.`);
      await onRefresh();
    } catch (err: any) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  async function handleReject() {
    if (!detail) return;
    setError(null);
    try {
      await api.rejectClip(detail.id, reviewNotes);
      setInfo(`Clip #${detail.id} marked rejected.`);
      await onRefresh();
    } catch (err: any) {
      setError(err.message);
    }
  }

  async function handleBatchAction(
    action: "render_final" | "validate" | "approve" | "reject" | "prepare_submissions" | "apply_template"
  ) {
    if (checkedClipIds.length === 0) return;
    setError(null);
    setInfo(null);
    setBusy(true);
    try {
      const res = await api.batchClipAction({
        clip_ids: checkedClipIds,
        action,
        template_id: action === "apply_template" && batchPresetId ? Number(batchPresetId) : undefined,
        approved_by: approvedBy,
        review_notes: reviewNotes,
        attestations,
      });
      setInfo(`Batch "${action}": ${res.succeeded}/${res.requested} succeeded` + (res.failed ? `, ${res.failed} flagged/failed.` : "."));
      await onRefresh();
    } catch (err: any) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  // Review Inbox keyboard shortcuts (J/K next-prev, V validate, R render final, A approve, X reject)
  useEffect(() => {
    function onKeyDown(e: KeyboardEvent) {
      const tag = (e.target as HTMLElement | null)?.tagName?.toLowerCase();
      if (tag && ["input", "textarea", "select", "button"].includes(tag)) return;
      if (clips.length === 0) return;
      const curIdx = clips.findIndex((c) => c.id === selectedClipId);
      if (e.key === "j" || e.key === "ArrowDown") {
        e.preventDefault();
        const next = clips[(curIdx + 1 + clips.length) % clips.length];
        onSelectClip(next.id);
      } else if (e.key === "k" || e.key === "ArrowUp") {
        e.preventDefault();
        const prev = clips[(curIdx - 1 + clips.length) % clips.length];
        onSelectClip(prev.id);
      } else if (e.key === "v" && detail) {
        e.preventDefault();
        handleValidate();
      } else if (e.key === "r" && detail) {
        e.preventDefault();
        handleSaveEdits(true, "final");
      } else if (e.key === "a" && detail) {
        e.preventDefault();
        handleApprove();
      } else if (e.key === "x" && detail) {
        e.preventDefault();
        handleReject();
      } else if (e.key === " " && videoRef.current) {
        e.preventDefault();
        if (videoRef.current.paused) videoRef.current.play().catch(() => {});
        else videoRef.current.pause();
      }
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  });

  async function handleExport() {
    if (!detail) return;
    setError(null);
    try {
      const res = await api.exportClipBundle(detail.id);
      setExportRes(res);
      setInfo("Exported SRT, VTT, metadata JSON, and ZIP publish bundle.");
    } catch (err: any) {
      setError(err.message);
    }
  }

  function updateWordText(idx: number, newText: string) {
    setWords((prev) => prev.map((w, i) => (i === idx ? { ...w, word: newText } : w)));
  }

  return (
    <div>
      <div className="page-header">
        <div>
          <h2>Modules 4 &amp; 5: Automated Editor &amp; Human Review</h2>
          <p>
            1080×1920 vertical rendering with active-speaker tracking, animated captions, rule validation, and
            explicit human approval gate.
          </p>
        </div>
      </div>

      {error && <div className="alert alert-error">{error}</div>}
      {info && <div className="alert alert-info">{info}</div>}

      <div className="studio-split">
        <div>
          <form className="card" onSubmit={handleQuickCreate}>
            <div className="card-title">Create Manual Clip</div>
            <div className="field">
              <label>Source</label>
              <select value={newSourceId} onChange={(e) => setNewSourceId(e.target.value)}>
                <option value="">Select source...</option>
                {sources.map((s) => (
                  <option key={s.id} value={s.id}>
                    #{s.id} {s.title} ({s.duration_sec.toFixed(1)}s)
                  </option>
                ))}
              </select>
            </div>
            <div className="field">
              <label>Campaign</label>
              <select value={newCampaignId} onChange={(e) => setNewCampaignId(e.target.value)}>
                <option value="">Standalone</option>
                {campaigns.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.title}
                  </option>
                ))}
              </select>
            </div>
            <div className="field">
              <label>Editing Template</label>
              <select value={newTemplateId} onChange={(e) => setNewTemplateId(e.target.value)}>
                {templates.map((t) => (
                  <option key={t.id} value={t.id}>
                    {t.name}
                  </option>
                ))}
              </select>
            </div>
            <div className="field">
              <label>Title</label>
              <input value={newTitle} onChange={(e) => setNewTitle(e.target.value)} placeholder="Hook clip title" />
            </div>
            <div className="row-flex">
              <div className="field" style={{ flex: 1 }}>
                <label>Start (s)</label>
                <input type="number" step="0.5" value={newStart} onChange={(e) => setNewStart(e.target.value)} />
              </div>
              <div className="field" style={{ flex: 1 }}>
                <label>End (s)</label>
                <input type="number" step="0.5" value={newEnd} onChange={(e) => setNewEnd(e.target.value)} />
              </div>
            </div>
            <button className="btn btn-primary" disabled={busy || !newSourceId} style={{ width: "100%" }}>
              Create &amp; Render Vertical Clip
            </button>
          </form>

          <div className="card">
            <div className="card-title">
              <span>Review Inbox ({clips.length})</span>
              {clips.length > 0 && (
                <button
                  className="btn btn-sm"
                  onClick={() =>
                    setCheckedClipIds(
                      checkedClipIds.length === clips.length ? [] : clips.map((c) => c.id)
                    )
                  }
                >
                  {checkedClipIds.length === clips.length ? "Clear" : "Select All"}
                </button>
              )}
            </div>
            <div style={{ fontSize: 11, color: "var(--muted)", marginBottom: 8 }}>
              Shortcuts: J/K navigate • Space play/pause • V validate • R render 1080p • A approve • X reject
            </div>
            {checkedClipIds.length > 0 && (
              <div style={{ marginBottom: 10, display: "flex", flexDirection: "column", gap: 6 }}>
                <div className="row-flex" style={{ gap: 6, flexWrap: "wrap" }}>
                  <button className="btn btn-sm" disabled={busy} onClick={() => handleBatchAction("render_final")}>
                    Render Final ({checkedClipIds.length})
                  </button>
                  <button className="btn btn-sm" disabled={busy} onClick={() => handleBatchAction("validate")}>
                    Validate
                  </button>
                  <button className="btn btn-sm btn-success" disabled={busy} onClick={() => handleBatchAction("approve")}>
                    Approve
                  </button>
                  <button className="btn btn-sm btn-primary" disabled={busy} onClick={() => handleBatchAction("prepare_submissions")}>
                    Prepare ZIP/Submit
                  </button>
                </div>
                <div className="row-flex" style={{ gap: 6 }}>
                  <select
                    value={batchPresetId}
                    onChange={(e) => setBatchPresetId(e.target.value)}
                    style={{
                      flex: 1,
                      background: "#0d131f",
                      border: "1px solid var(--border)",
                      color: "var(--text)",
                      padding: "4px 6px",
                      borderRadius: 6,
                      fontSize: 12,
                    }}
                  >
                    {templates.map((t) => (
                      <option key={t.id} value={t.id}>
                        Preset: {t.name}
                      </option>
                    ))}
                  </select>
                  <button
                    className="btn btn-sm"
                    disabled={busy || !batchPresetId}
                    onClick={() => handleBatchAction("apply_template")}
                  >
                    Apply to Selected
                  </button>
                </div>
              </div>
            )}
            {clips.length === 0 ? (
              <p style={{ color: "var(--muted)", margin: 0 }}>No clips yet.</p>
            ) : (
              <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                {clips.map((c) => (
                  <div
                    key={c.id}
                    style={{
                      display: "flex",
                      alignItems: "flex-start",
                      gap: 8,
                      padding: 10,
                      borderRadius: 8,
                      border:
                        c.id === selectedClipId
                          ? "1px solid var(--accent)"
                          : "1px solid var(--border)",
                      background: c.id === selectedClipId ? "rgba(56,189,248,0.1)" : "#0d131f",
                    }}
                  >
                    <input
                      type="checkbox"
                      aria-label={`Select clip ${c.id}`}
                      checked={checkedClipIds.includes(c.id)}
                      onChange={(e) =>
                        setCheckedClipIds(
                          e.target.checked
                            ? [...checkedClipIds, c.id]
                            : checkedClipIds.filter((id) => id !== c.id)
                        )
                      }
                      style={{ marginTop: 4 }}
                    />
                    <button
                      onClick={() => onSelectClip(c.id)}
                      style={{
                        flex: 1,
                        textAlign: "left",
                        background: "transparent",
                        border: "none",
                        padding: 0,
                        color: "var(--text)",
                        cursor: "pointer",
                      }}
                    >
                      <div style={{ fontWeight: 600 }}>
                        #{c.id} {c.title}
                      </div>
                      <div className="row-flex" style={{ marginTop: 5 }}>
                        <span
                          className={`badge ${
                            c.render_status === "rendered"
                              ? "badge-green"
                              : c.render_status === "failed"
                              ? "badge-red"
                              : "badge-blue"
                          }`}
                        >
                          {c.render_status} ({c.render_quality || "final"})
                        </span>
                        <span
                          className={`badge ${
                            c.review_status === "approved"
                              ? "badge-green"
                              : c.review_status === "rejected"
                              ? "badge-red"
                              : "badge-amber"
                          }`}
                        >
                          {c.review_status}
                        </span>
                      </div>
                    </button>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>

        <div>
          {!detail ? (
            <div className="card">
              <p style={{ color: "var(--muted)", margin: 0 }}>
                Select a clip on the left or create one from an AI Moment candidate to preview, adjust, validate,
                and approve.
              </p>
            </div>
          ) : (
            <>
              <div className="card">
                <div className="card-title">
                  <span>
                    Clip #{detail.id}: {detail.title}
                  </span>
                  <div className="row-flex">
                    <span className="badge">{detail.encoder_used || "unrendered"}</span>
                    {detail.rendered_width && (
                      <span className="badge badge-blue">
                        {detail.rendered_width}×{detail.rendered_height} • {detail.rendered_duration_sec}s
                      </span>
                    )}
                  </div>
                </div>

                {detail.render_error && <div className="alert alert-error">{detail.render_error}</div>}

                <div className="grid-2" style={{ alignItems: "start" }}>
                  <div>
                    <div className="row-flex" style={{ marginBottom: 8 }}>
                      <button
                        type="button"
                        className={`btn btn-sm ${previewMode === "live_frame" ? "btn-primary" : ""}`}
                        onClick={() => setPreviewMode("live_frame")}
                      >
                        Instant Studio Frame
                      </button>
                      <button
                        type="button"
                        className={`btn btn-sm ${previewMode === "video" ? "btn-primary" : ""}`}
                        disabled={detail.render_status !== "rendered"}
                        onClick={() => setPreviewMode("video")}
                      >
                        Rendered MP4
                      </button>
                      <button
                        type="button"
                        className={`btn btn-sm ${previewMode === "compare_original" ? "btn-primary" : ""}`}
                        onClick={() => setPreviewMode("compare_original")}
                      >
                        Original vs Edited
                      </button>
                    </div>
                    {previewMode === "compare_original" ? (
                      <div className="grid-2" style={{ gap: 8 }}>
                        <div>
                          <div style={{ fontSize: 11, color: "var(--muted)", marginBottom: 4 }}>Original Source</div>
                          <video
                            controls
                            muted
                            style={{ width: "100%", borderRadius: 8, background: "#000", maxHeight: 360 }}
                            src={`/api/sources/${detail.source_id}/video#t=${detail.trim_start_sec},${detail.trim_end_sec}`}
                          />
                        </div>
                        <div>
                          <div style={{ fontSize: 11, color: "#38bdf8", marginBottom: 4 }}>Edited Vertical Clip</div>
                          {detail.render_status === "rendered" ? (
                            <video
                              controls
                              style={{ width: "100%", borderRadius: 8, background: "#000", maxHeight: 360 }}
                              src={`/api/clips/${detail.id}/video?t=${encodeURIComponent(detail.updated_at)}`}
                            />
                          ) : (
                            <div style={{ padding: 16, fontSize: 12, color: "var(--muted)", border: "1px solid var(--border)", borderRadius: 8 }}>
                              Render Draft or Final MP4 to compare side-by-side.
                            </div>
                          )}
                        </div>
                      </div>
                    ) : previewMode === "video" && detail.render_status === "rendered" ? (
                      <div className="video-vertical-frame">
                        <video
                          ref={videoRef}
                          key={`${detail.id}-${detail.updated_at}`}
                          controls
                          src={`/api/clips/${detail.id}/video?t=${encodeURIComponent(detail.updated_at)}`}
                          onTimeUpdate={(e) => setCurrentTime(e.currentTarget.currentTime)}
                        />
                      </div>
                    ) : liveFrameUrl ? (
                      <div className="video-vertical-frame">
                        <img src={liveFrameUrl} alt={`Live studio preview for Clip #${detail.id}`} />
                      </div>
                    ) : (
                      <div
                        className="video-vertical-frame"
                        style={{
                          display: "flex",
                          alignItems: "center",
                          justifyContent: "center",
                          color: "var(--muted)",
                          padding: 16,
                          textAlign: "center",
                        }}
                      >
                        Render status: {detail.render_status}. Click "Refresh Instant Frame" or render MP4.
                      </div>
                    )}
                  </div>

                  <div>
                    <div className="field">
                      <label>Clip Title</label>
                      <input value={title} onChange={(e) => setTitle(e.target.value)} />
                    </div>
                    <div className="field">
                      <label>Description</label>
                      <textarea rows={3} value={description} onChange={(e) => setDescription(e.target.value)} />
                    </div>
                    <div className="field">
                      <label>Hashtags (comma separated)</label>
                      <input value={hashtagsText} onChange={(e) => setHashtagsText(e.target.value)} />
                    </div>
                    <div className="form-grid">
                      <div className="field">
                        <label>Trim Start (s)</label>
                        <input type="number" step="0.1" value={trimStart} onChange={(e) => setTrimStart(e.target.value)} />
                      </div>
                      <div className="field">
                        <label>Trim End (s)</label>
                        <input type="number" step="0.1" value={trimEnd} onChange={(e) => setTrimEnd(e.target.value)} />
                      </div>
                      <div className="field">
                        <label>Crop Tracking Mode</label>
                        <select value={cropMode} onChange={(e) => setCropMode(e.target.value)}>
                          <option value="auto_podcast_director">Smart Podcast Director (Active / Reaction / Wide)</option>
                          <option value="auto_layout">Auto Layout (Active / Podcast / Gaming)</option>
                          <option value="auto_active_speaker">Auto Active Speaker (MediaPipe)</option>
                          <option value="gaming_facecam_top">Gaming Facecam Top + Gameplay</option>
                          <option value="split_screen">Dual-Speaker Split Screen</option>
                          <option value="center">Center</option>
                          <option value="left">Left Speaker</option>
                          <option value="right">Right Speaker</option>
                          <option value="custom">Custom X-Bias</option>
                        </select>
                      </div>
                      <div className="field">
                        <label>Crop X-Bias (-1.0 to +1.0)</label>
                        <input type="number" step="0.05" min="-1" max="1" value={cropBias} onChange={(e) => setCropBias(e.target.value)} />
                      </div>
                    </div>

                    {(!simpleMode || showTechDetails) && (
                      <div className="form-grid" style={{ marginTop: 8 }}>
                        <div className="field">
                          <label>Preset Template</label>
                          <select value={templateId} onChange={(e) => setTemplateId(e.target.value)}>
                            {templates.map((t) => (
                              <option key={t.id} value={t.id}>
                                [{t.preset_category || "preset"}] {t.name}
                              </option>
                            ))}
                          </select>
                        </div>
                        <div className="field">
                          <label>Campaign</label>
                          <select value={campaignId} onChange={(e) => setCampaignId(e.target.value)}>
                            <option value="">Standalone</option>
                            {campaigns.map((c) => (
                              <option key={c.id} value={c.id}>
                                {c.title}
                              </option>
                            ))}
                          </select>
                        </div>
                        <div className="field">
                          <label>Safe Zone Target</label>
                          <select value={platformTarget} onChange={(e) => setPlatformTarget(e.target.value)}>
                            <option value="universal_vertical">Universal Vertical</option>
                            <option value="youtube_shorts">YouTube Shorts</option>
                            <option value="instagram_reels">Instagram Reels</option>
                            <option value="tiktok">TikTok</option>
                          </select>
                        </div>
                        <div className="field">
                          <label>Disclosure Overlay Text</label>
                          <input value={disclosureText} onChange={(e) => setDisclosureText(e.target.value)} placeholder="Paid Partnership • #ad" />
                        </div>
                        <div className="field">
                          <label>Creator Minutes Spent</label>
                          <input type="number" step="1" value={creatorMinutes} onChange={(e) => setCreatorMinutes(e.target.value)} />
                        </div>
                        <div className="field">
                          <label>Social Account Handle / Label</label>
                          <input value={socialAccountLabel} onChange={(e) => setSocialAccountLabel(e.target.value)} placeholder="@my_clips_channel" />
                        </div>
                        <div className="field">
                          <label>Licensed B-Roll Local Path (optional)</label>
                          <input value={brollPath} onChange={(e) => setBrollPath(e.target.value)} placeholder="/path/to/licensed_broll.mp4" />
                        </div>
                        <div className="field">
                          <label>B-Roll Cutaway Window (s)</label>
                          <div className="row-flex">
                            <input type="number" step="0.1" min="0" value={brollStart} onChange={(e) => setBrollStart(e.target.value)} />
                            <input type="number" step="0.1" min="0" value={brollEnd} onChange={(e) => setBrollEnd(e.target.value)} />
                          </div>
                        </div>
                      </div>
                    )}

                    {simpleMode && (
                      <button
                        type="button"
                        className="btn btn-sm"
                        style={{ marginTop: 8, marginBottom: 8 }}
                        onClick={() => setShowTechDetails((v) => !v)}
                      >
                        {showTechDetails ? "Hide Technical Settings" : "Show Safe Zone, Disclosure & B-Roll Settings"}
                      </button>
                    )}

                    <label className="row-flex" style={{ marginBottom: 10 }}>
                      <input type="checkbox" checked={removeSilence} onChange={(e) => setRemoveSilence(e.target.checked)} />
                      Conservative silence removal • Quality:{" "}
                      <span className="badge badge-blue">{detail.render_quality || "final"}</span>
                    </label>

                    <div className="row-flex">
                      <button className="btn" disabled={busy} onClick={() => handleSaveEdits(false)}>
                        Save Metadata
                      </button>
                      <button className="btn" disabled={busy} onClick={() => handleSaveEdits(true, "draft")}>
                        Fast Draft (540p)
                      </button>
                      <button className="btn btn-primary" disabled={busy} onClick={() => handleSaveEdits(true, "final")}>
                        Render Final (1080p)
                      </button>
                    </div>
                  </div>
                </div>
              </div>

              <ClipTimelineWorkspace
                clip={detail}
                currentTime={currentTime}
                words={words}
                onSeekTime={(t) => {
                  setCurrentTime(t);
                  if (videoRef.current && previewMode === "video") {
                    videoRef.current.currentTime = t;
                  }
                }}
                onUpdateWordText={updateWordText}
                onClipUpdated={onRefresh}
                onNotify={(msg) => setInfo(msg)}
                onError={(msg) => setError(msg)}
              />

              <StyleStudioPanel
                clip={detail}
                templates={templates}
                state={styleDraft}
                simpleMode={simpleMode}
                recommendedStyle={
                  campaigns.find((c) => c.id === detail.campaign_id)?.content_category === "gaming"
                    ? "gaming"
                    : "studio_podcast"
                }
                onChange={(next) => {
                  setStyleDraft(next);
                  setTemplateId(next.templateId);
                  const pickedTpl = templates.find((t) => String(t.id) === next.templateId);
                  if (pickedTpl?.framing_mode === "auto_podcast_director" || next.subtitleStyle === "studio_podcast") {
                    setCropMode("auto_podcast_director");
                  }
                }}
                onPreviewReady={(url) => setLiveFrame({ clipId: detail.id, url })}
                onPresetSaved={onRefresh}
              />

              <div className="card">
                <div className="card-title">
                  <span>Interactive Word Captions (Click timestamp to seek, edit words before re-render)</span>
                </div>
                {words.length === 0 ? (
                  <p style={{ color: "var(--muted)", margin: 0 }}>
                    No word-level captions loaded yet. Render the clip to populate synced word timings.
                  </p>
                ) : (
                  <div style={{ display: "flex", flexWrap: "wrap", gap: 6, maxHeight: 200, overflowY: "auto" }}>
                    {words.map((w, idx) => {
                      const isActive = currentTime >= w.start && currentTime <= w.end;
                      return (
                        <div
                          key={idx}
                          className={`word-chip ${isActive ? "active" : ""}`}
                          onClick={() => {
                            if (videoRef.current) {
                              videoRef.current.currentTime = w.start;
                              videoRef.current.play().catch(() => {});
                            }
                          }}
                        >
                          <span className="mono" style={{ fontSize: 10, color: "var(--muted)", marginRight: 4 }}>
                            {w.start.toFixed(1)}s
                          </span>
                          <input
                            value={w.word}
                            onClick={(e) => e.stopPropagation()}
                            onChange={(e) => updateWordText(idx, e.target.value)}
                            style={{
                              width: Math.max(36, w.word.length * 8 + 10),
                              background: "transparent",
                              border: "none",
                              color: "inherit",
                              fontSize: 12,
                              padding: 0,
                            }}
                          />
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>

              <div className="card">
                <div className="card-title">
                  <span>Module 5: Compliance Gate, Approval &amp; Export</span>
                  <button className="btn btn-sm" onClick={handleValidate}>
                    Run Rule Validator
                  </button>
                </div>

                {detail.compliance_results.length > 0 && (
                  <div style={{ marginBottom: 12 }}>
                    {detail.compliance_results.map((chk, idx) => (
                      <div key={idx} className="row-flex" style={{ marginBottom: 5 }}>
                        <span
                          className={`badge ${
                            chk.severity === "pass"
                              ? "badge-green"
                              : chk.severity === "warning"
                              ? "badge-amber"
                              : "badge-red"
                          }`}
                        >
                          {chk.severity}
                        </span>
                        <span style={{ fontSize: 13 }}>{chk.message}</span>
                      </div>
                    ))}
                  </div>
                )}

                <div style={{ display: "flex", gap: 14, flexWrap: "wrap", marginBottom: 10, fontSize: 12 }}>
                  {[
                    ["music_policy", "Music policy verified"],
                    ["no_watermarks", "No third-party watermarks"],
                    ["footage_rules", "Footage rules checked"],
                    ["editing_rules", "Editing rules checked"],
                    ["eligibility_requirements", "Eligibility checked"],
                  ].map(([k, label]) => (
                    <label key={k} className="row-flex">
                      <input
                        type="checkbox"
                        checked={Boolean(attestations[k])}
                        onChange={(e) => setAttestations({ ...attestations, [k]: e.target.checked })}
                      />
                      {label}
                    </label>
                  ))}
                </div>

                <div className="form-grid">
                  <div className="field">
                    <label>Reviewer Name</label>
                    <input value={approvedBy} onChange={(e) => setApprovedBy(e.target.value)} />
                  </div>
                  <div className="field">
                    <label>Review Notes</label>
                    <input value={reviewNotes} onChange={(e) => setReviewNotes(e.target.value)} placeholder="Verified captions & disclosure" />
                  </div>
                </div>

                <div className="row-flex">
                  <button className="btn btn-success" disabled={busy} onClick={handleApprove}>
                    Explicitly Approve Clip
                  </button>
                  <button className="btn btn-danger" disabled={busy} onClick={handleReject}>
                    Reject Clip
                  </button>
                  <button className="btn" onClick={handleExport}>
                    Export Captions &amp; Publish ZIP
                  </button>
                  {exportRes && (
                    <a
                      className="btn btn-sm"
                      href={`/api/clips/${detail.id}/export/clip_${detail.id}_bundle.zip`}
                      download
                    >
                      Download ZIP Bundle
                    </a>
                  )}
                </div>
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
