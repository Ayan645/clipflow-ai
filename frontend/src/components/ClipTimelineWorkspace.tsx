import React, { useEffect, useMemo, useState } from "react";
import { Redo2, ShieldCheck, Sparkles, Undo2, Wand2 } from "lucide-react";
import { api } from "../api/client";
import { ClipItem, WordToken } from "../types";

interface ClipTimelineWorkspaceProps {
  clip: ClipItem;
  currentTime: number;
  words: WordToken[];
  onSeekTime: (t: number) => void;
  onUpdateWordText: (idx: number, text: string) => void;
  onClipUpdated: () => Promise<void>;
  onNotify: (msg: string) => void;
  onError: (msg: string) => void;
}

const NL_STARTER_PROMPTS = [
  "Make the subtitles more cinematic",
  "Add a film burn before the punchline",
  "Remove the first 3 seconds",
  "Make the captions smaller",
  "Use elegant serif typography",
  "Reduce the zooms",
  "Keep both podcast speakers visible",
  "Make this look like a professional Instagram edit",
];

export function ClipTimelineWorkspace({
  clip,
  currentTime,
  words,
  onSeekTime,
  onUpdateWordText,
  onClipUpdated,
  onNotify,
  onError,
}: ClipTimelineWorkspaceProps) {
  const [waveform, setWaveform] = useState<{
    duration_sec: number;
    peaks: number[];
    sfx_events: { kind: string; time_sec: number; gain_db?: number }[];
  } | null>(null);
  const [qcReport, setQcReport] = useState<any>(null);
  const [qcBusy, setQcBusy] = useState(false);

  const [nlInput, setNlInput] = useState("");
  const [nlPreview, setNlPreview] = useState<any>(null);
  const [nlBusy, setNlBusy] = useState(false);
  const [activePhraseIdx, setActivePhraseIdx] = useState<number | null>(null);

  useEffect(() => {
    let active = true;
    setQcReport(null);
    setNlPreview(null);
    api
      .getClipWaveform(clip.id, 96)
      .then((res) => {
        if (active) setWaveform(res);
      })
      .catch(() => {
        if (active) setWaveform(null);
      });
    return () => {
      active = false;
    };
  }, [clip.id, clip.updated_at]);

  const durationSec = Math.max(
    1,
    waveform?.duration_sec || clip.rendered_duration_sec || clip.trim_end_sec - clip.trim_start_sec
  );

  // Group word tokens into editable phrase blocks on the timeline track
  const phraseBlocks = useMemo(() => {
    const blocks: { start: number; end: number; indices: number[]; text: string }[] = [];
    let curIndices: number[] = [];
    words.forEach((w, idx) => {
      curIndices.push(idx);
      const token = (w.word || "").trim();
      const flush =
        curIndices.length >= 4 ||
        /[.!?।,]$/.test(token) ||
        (idx + 1 < words.length && words[idx + 1].start - w.end > 0.45);
      if (flush) {
        blocks.push({
          start: words[curIndices[0]].start,
          end: words[curIndices[curIndices.length - 1]].end,
          indices: [...curIndices],
          text: curIndices.map((i) => words[i].word).join(" "),
        });
        curIndices = [];
      }
    });
    if (curIndices.length > 0) {
      blocks.push({
        start: words[curIndices[0]].start,
        end: words[curIndices[curIndices.length - 1]].end,
        indices: curIndices,
        text: curIndices.map((i) => words[i].word).join(" "),
      });
    }
    return blocks;
  }, [words]);

  async function handleUndo() {
    setNlBusy(true);
    try {
      await api.undoClip(clip.id);
      setNlPreview(null);
      onNotify("Undid last clip timeline/style edit.");
      await onClipUpdated();
    } catch (err: any) {
      onError(err.message);
    } finally {
      setNlBusy(false);
    }
  }

  async function handleRedo() {
    setNlBusy(true);
    try {
      await api.redoClip(clip.id);
      setNlPreview(null);
      onNotify("Redid clip timeline/style edit.");
      await onClipUpdated();
    } catch (err: any) {
      onError(err.message);
    } finally {
      setNlBusy(false);
    }
  }

  async function handleNLCommand(apply: boolean, overrideText?: string) {
    const cmd = (overrideText ?? nlInput).trim();
    if (!cmd) return;
    setNlBusy(true);
    try {
      const res = await api.nlEditClip(clip.id, cmd, apply);
      setNlPreview(res);
      if (apply && res.applied) {
        setNlInput("");
        onNotify(`Applied: ${res.summary}`);
        await onClipUpdated();
      } else if (apply && !res.supported) {
        onError(res.summary);
      }
    } catch (err: any) {
      onError(err.message);
    } finally {
      setNlBusy(false);
    }
  }

  async function handleRunQC() {
    setQcBusy(true);
    try {
      const res = await api.runClipQC(clip.id);
      setQcReport(res);
    } catch (err: any) {
      onError(err.message);
    } finally {
      setQcBusy(false);
    }
  }

  function handleTimelineClick(e: React.MouseEvent<HTMLDivElement>) {
    const rect = e.currentTarget.getBoundingClientRect();
    const frac = Math.max(0, Math.min(1, (e.clientX - rect.left) / Math.max(1, rect.width)));
    onSeekTime(Number((frac * durationSec).toFixed(2)));
  }

  const playheadPct = Math.max(0, Math.min(100, (currentTime / durationSec) * 100));
  const hookDur = Math.min(durationSec, Math.max(0, clip.hook_duration_sec || 0));

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
      {/* Multi-Track CapCut-style Timeline & Waveform Card */}
      <div className="card">
        <div className="card-title">
          <span>Non-Destructive Timeline &amp; Multi-Track Workspace</span>
          <div className="row-flex">
            <span className="mono" style={{ fontSize: 12, color: "var(--muted)" }}>
              {currentTime.toFixed(2)}s / {durationSec.toFixed(2)}s
            </span>
            <button
              type="button"
              className="btn btn-sm"
              disabled={nlBusy || !clip.can_undo}
              onClick={handleUndo}
              title="Undo last timeline/style edit"
            >
              <Undo2 size={13} /> Undo {clip.undo_count ? `(${clip.undo_count})` : ""}
            </button>
            <button
              type="button"
              className="btn btn-sm"
              disabled={nlBusy || !clip.can_redo}
              onClick={handleRedo}
              title="Redo edit"
            >
              <Redo2 size={13} /> Redo {clip.redo_count ? `(${clip.redo_count})` : ""}
            </button>
            <button type="button" className="btn btn-sm" disabled={qcBusy} onClick={handleRunQC}>
              <ShieldCheck size={13} /> {qcBusy ? "Inspecting..." : "Run Visual QC"}
            </button>
          </div>
        </div>

        {/* Interactive Scrub Timeline */}
        <div
          onClick={handleTimelineClick}
          style={{
            position: "relative",
            background: "#0b1120",
            border: "1px solid var(--border)",
            borderRadius: 8,
            padding: "8px 10px",
            cursor: "pointer",
            userSelect: "none",
          }}
        >
          {/* Playhead line */}
          <div
            style={{
              position: "absolute",
              top: 0,
              bottom: 0,
              left: `${playheadPct}%`,
              width: 2,
              background: "#38bdf8",
              pointerEvents: "none",
              zIndex: 5,
            }}
          />

          {/* Track 1: Audio Waveform + SFX Beats */}
          <div style={{ marginBottom: 8 }}>
            <div style={{ fontSize: 10, color: "var(--muted)", marginBottom: 3 }}>
              AUDIO WAVEFORM &amp; SFX BEATS ({waveform?.sfx_events?.length || 0} cues)
            </div>
            <div style={{ display: "flex", alignItems: "flex-end", height: 36, gap: 2, position: "relative" }}>
              {(waveform?.peaks || Array.from({ length: 48 }, () => 0.12)).map((p, idx) => (
                <div
                  key={idx}
                  style={{
                    flex: 1,
                    height: `${Math.max(8, Math.round(p * 100))}%`,
                    background: "rgba(56, 189, 248, 0.55)",
                    borderRadius: 2,
                  }}
                />
              ))}
              {(waveform?.sfx_events || []).map((ev, idx) => (
                <div
                  key={idx}
                  title={`${ev.kind} @ ${ev.time_sec}s`}
                  style={{
                    position: "absolute",
                    left: `${Math.min(98, (ev.time_sec / durationSec) * 100)}%`,
                    top: 0,
                    padding: "1px 4px",
                    borderRadius: 3,
                    background: "#f59e0b",
                    color: "#111827",
                    fontSize: 9,
                    fontWeight: 700,
                  }}
                >
                  {ev.kind === "film_burn" ? "burn" : ev.kind}
                </div>
              ))}
            </div>
          </div>

          {/* Track 2: Opening Hook */}
          <div style={{ marginBottom: 8 }}>
            <div style={{ fontSize: 10, color: "var(--muted)", marginBottom: 3 }}>OPENING HOOK TRACK</div>
            <div style={{ position: "relative", height: 22, background: "rgba(30,41,59,0.5)", borderRadius: 4 }}>
              {clip.hook_text && hookDur > 0 ? (
                <div
                  style={{
                    position: "absolute",
                    left: 0,
                    width: `${Math.min(100, (hookDur / durationSec) * 100)}%`,
                    height: "100%",
                    background: "rgba(168, 85, 247, 0.4)",
                    border: "1px solid #a855f7",
                    borderRadius: 4,
                    padding: "2px 6px",
                    fontSize: 11,
                    whiteSpace: "nowrap",
                    overflow: "hidden",
                    textOverflow: "ellipsis",
                  }}
                >
                  Hook ({hookDur.toFixed(1)}s): {clip.hook_text}
                </div>
              ) : (
                <span style={{ fontSize: 11, color: "var(--muted)", paddingLeft: 6 }}>No opening hook active</span>
              )}
            </div>
          </div>

          {/* Track 3: Clickable Caption Phrases */}
          <div>
            <div style={{ fontSize: 10, color: "var(--muted)", marginBottom: 3 }}>
              CAPTION PHRASE TRACK (click phrase to jump &amp; edit inline without re-transcribing)
            </div>
            <div style={{ position: "relative", height: 26, background: "rgba(30,41,59,0.5)", borderRadius: 4 }}>
              {phraseBlocks.map((b, idx) => {
                const leftPct = Math.max(0, Math.min(98, (b.start / durationSec) * 100));
                const widthPct = Math.max(4, Math.min(100 - leftPct, ((b.end - b.start) / durationSec) * 100));
                const active = activePhraseIdx === idx;
                return (
                  <button
                    type="button"
                    key={idx}
                    onClick={(ev) => {
                      ev.stopPropagation();
                      setActivePhraseIdx(idx);
                      onSeekTime(b.start);
                    }}
                    title={b.text}
                    style={{
                      position: "absolute",
                      left: `${leftPct}%`,
                      width: `${widthPct}%`,
                      height: "100%",
                      background: active ? "rgba(234, 179, 8, 0.45)" : "rgba(34, 197, 94, 0.25)",
                      border: `1px solid ${active ? "#eab308" : "#22c55e"}`,
                      color: "#f8fafc",
                      fontSize: 10,
                      borderRadius: 4,
                      padding: "0 4px",
                      overflow: "hidden",
                      whiteSpace: "nowrap",
                      textOverflow: "ellipsis",
                      cursor: "pointer",
                    }}
                  >
                    {b.text}
                  </button>
                );
              })}
            </div>
          </div>
        </div>

        {/* Inline Selected Phrase Word Editor */}
        {activePhraseIdx !== null && phraseBlocks[activePhraseIdx] && (
          <div
            style={{
              marginTop: 10,
              padding: 10,
              borderRadius: 8,
              background: "rgba(15, 23, 42, 0.75)",
              border: "1px solid var(--border)",
            }}
          >
            <div className="row-flex" style={{ justifyContent: "space-between", marginBottom: 6 }}>
              <span style={{ fontSize: 12, fontWeight: 600 }}>
                Edit Phrase ({phraseBlocks[activePhraseIdx].start.toFixed(2)}s –{" "}
                {phraseBlocks[activePhraseIdx].end.toFixed(2)}s)
              </span>
              <button type="button" className="btn btn-sm" onClick={() => setActivePhraseIdx(null)}>
                Close
              </button>
            </div>
            <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
              {phraseBlocks[activePhraseIdx].indices.map((wIdx) => (
                <input
                  key={wIdx}
                  value={words[wIdx].word}
                  onChange={(e) => onUpdateWordText(wIdx, e.target.value)}
                  style={{
                    width: Math.max(54, words[wIdx].word.length * 9 + 14),
                    background: "#0d131f",
                    border: "1px solid var(--border)",
                    color: "#f8fafc",
                    padding: "4px 6px",
                    borderRadius: 5,
                    fontSize: 13,
                  }}
                />
              ))}
            </div>
          </div>
        )}
      </div>

      {/* Natural-Language Editing Assistant */}
      <div className="card">
        <div className="card-title">
          <span style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
            <Wand2 size={15} color="#38bdf8" /> Natural-Language Editing Assistant ($0 Local Engine)
          </span>
          <span className="badge">Preview → Confirm → Undo</span>
        </div>
        <div className="row-flex" style={{ gap: 8 }}>
          <input
            value={nlInput}
            onChange={(e) => setNlInput(e.target.value)}
            placeholder='e.g. "Make the subtitles more cinematic" or "Remove the first 3 seconds"'
            onKeyDown={(e) => {
              if (e.key === "Enter") {
                e.preventDefault();
                handleNLCommand(false);
              }
            }}
            style={{
              flex: 1,
              background: "#0d131f",
              border: "1px solid var(--border)",
              color: "var(--text)",
              padding: "8px 10px",
              borderRadius: 6,
            }}
          />
          <button
            type="button"
            className="btn"
            disabled={nlBusy || !nlInput.trim()}
            onClick={() => handleNLCommand(false)}
          >
            Preview Change
          </button>
          <button
            type="button"
            className="btn btn-primary"
            disabled={nlBusy || !nlInput.trim()}
            onClick={() => handleNLCommand(true)}
          >
            Apply Directly
          </button>
        </div>

        <div style={{ display: "flex", flexWrap: "wrap", gap: 6, marginTop: 8 }}>
          {NL_STARTER_PROMPTS.map((p) => (
            <button
              key={p}
              type="button"
              className="btn btn-sm"
              style={{ fontSize: 11 }}
              onClick={() => {
                setNlInput(p);
                handleNLCommand(false, p);
              }}
            >
              <Sparkles size={11} /> {p}
            </button>
          ))}
        </div>

        {nlPreview && (
          <div
            className={`alert ${nlPreview.supported ? "alert-info" : "alert-error"}`}
            style={{ marginTop: 10, marginBottom: 0 }}
          >
            <div style={{ fontWeight: 600 }}>{nlPreview.summary}</div>
            {Array.isArray(nlPreview.warnings) && nlPreview.warnings.length > 0 && (
              <div style={{ fontSize: 12, marginTop: 4 }}>
                Campaign Guardrails: {nlPreview.warnings.join(" • ")}
              </div>
            )}
            {nlPreview.supported && !nlPreview.applied && (
              <div className="row-flex" style={{ marginTop: 8 }}>
                <button
                  type="button"
                  className="btn btn-sm btn-primary"
                  disabled={nlBusy}
                  onClick={() => handleNLCommand(true)}
                >
                  Confirm &amp; Apply Change
                </button>
                <button type="button" className="btn btn-sm" onClick={() => setNlPreview(null)}>
                  Cancel
                </button>
              </div>
            )}
          </div>
        )}
      </div>

      {/* Automated Visual & Audio Quality Control Report */}
      {qcReport && (
        <div className="card">
          <div className="card-title">
            <span>Automated Visual &amp; Audio QC Report</span>
            <span
              className={`badge ${
                qcReport.status === "pass"
                  ? "badge-green"
                  : qcReport.status === "warnings"
                  ? "badge-yellow"
                  : "badge-red"
              }`}
            >
              {qcReport.status.toUpperCase()}
            </span>
          </div>
          <p style={{ margin: "0 0 8px", fontSize: 13 }}>{qcReport.summary}</p>
          {qcReport.metrics && (
            <div className="row-flex" style={{ gap: 12, fontSize: 12, color: "var(--muted)", marginBottom: 8 }}>
              {qcReport.metrics.width && (
                <span>
                  Output: {qcReport.metrics.width}×{qcReport.metrics.height} @ {qcReport.metrics.fps}fps
                </span>
              )}
              {qcReport.metrics.av_endpoint_skew_sec != null && (
                <span>A/V skew: {qcReport.metrics.av_endpoint_skew_sec}s</span>
              )}
              {qcReport.metrics.audio_rms != null && <span>Audio RMS: {qcReport.metrics.audio_rms}</span>}
              {qcReport.metrics.min_caption_region_contrast != null && (
                <span>Caption contrast: {qcReport.metrics.min_caption_region_contrast}x</span>
              )}
            </div>
          )}
          {Array.isArray(qcReport.issues) && qcReport.issues.length > 0 && (
            <ul style={{ margin: 0, paddingLeft: 18, fontSize: 12 }}>
              {qcReport.issues.map((it: any, idx: number) => (
                <li key={idx} style={{ color: it.severity === "error" ? "#fca5a5" : "#fde68a" }}>
                  [{it.code}] {it.message}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}
