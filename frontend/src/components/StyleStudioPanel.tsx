import React, { useEffect, useRef, useState } from "react";
import { api } from "../api/client";
import { ClipItem, EditingTemplate, EffectsProfile } from "../types";

export interface StyleDraftState {
  templateId: string;
  subtitleStyle: string;
  fontFamily: string;
  secondaryFontFamily: string;
  fontWeight: number;
  letterSpacing: number;
  lineSpacing: number;
  subtitleAnimation: string;
  primaryColor: string;
  highlightColor: string;
  positionYPct: number;
  hookText: string;
  hookStyle: string;
  hookDurationSec: number;
  effects: EffectsProfile;
}

export const EMPTY_EFFECTS: EffectsProfile = {
  film_grain_style: "none",
  film_grain_intensity: 0,
  halation_intensity: 0,
  bloom_intensity: 0,
  light_leak_intensity: 0,
  film_burn_intensity: 0,
  vignette_intensity: 0,
  gate_weave_intensity: 0,
  chromatic_aberration_intensity: 0,
  exposure_ramp_intensity: 0,
  motion_blur_intensity: 0,
  fade_transition_sec: 0,
  color_grade_preset: "none",
  preserve_original_edit: false,
};

interface PresetCardSpec {
  key: string;
  label: string;
  templateName: string;
  bg: string;
  textColor: string;
  renderSample: () => React.ReactNode;
}

const PRESET_CARDS: PresetCardSpec[] = [
  {
    key: "modern_podcast",
    label: "Modern Podcast",
    templateName: "Modern Podcast",
    bg: "#1b1c1f",
    textColor: "#f8fafc",
    renderSample: () => (
      <div style={{ fontFamily: "'Inter', sans-serif" }}>
        <div style={{ fontSize: 12, fontWeight: 500 }}>Nobody tells you</div>
        <div style={{ fontSize: 15, fontWeight: 800, color: "#D4F44B" }}>THIS PART.</div>
      </div>
    ),
  },
  {
    key: "cinematic_editorial",
    label: "Cinematic Editorial",
    templateName: "Cinematic Editorial",
    bg: "#161618",
    textColor: "#f8fafc",
    renderSample: () => (
      <div>
        <div style={{ fontFamily: "'Inter', sans-serif", fontSize: 10, opacity: 0.78 }}>I never thought</div>
        <div style={{ fontFamily: "'Cormorant Garamond', serif", fontStyle: "italic", fontSize: 16 }}>
          it would change
        </div>
        <div style={{ fontFamily: "'Inter', sans-serif", fontSize: 12, fontWeight: 700, letterSpacing: "0.06em" }}>
          EVERYTHING.
        </div>
      </div>
    ),
  },
  {
    key: "luxury_editorial",
    label: "Luxury Editorial",
    templateName: "Luxury Editorial",
    bg: "#EAE6DD",
    textColor: "#1F1F1D",
    renderSample: () => (
      <div>
        <div style={{ fontFamily: "'Montserrat', sans-serif", fontSize: 9, letterSpacing: "0.14em", opacity: 0.72 }}>
          THE ART OF
        </div>
        <div style={{ fontFamily: "'Playfair Display', serif", fontStyle: "italic", fontSize: 15, fontWeight: 600 }}>
          being different.
        </div>
        <div
          style={{
            height: 2,
            width: 84,
            margin: "4px auto 0",
            background: "linear-gradient(90deg, transparent, #C24136, transparent)",
            borderRadius: 99,
          }}
        />
      </div>
    ),
  },
  {
    key: "vintage_film",
    label: "Vintage Film",
    templateName: "Vintage Film",
    bg: "#1B1917",
    textColor: "#D6C6A5",
    renderSample: () => (
      <div>
        <div style={{ fontFamily: "'DM Sans', sans-serif", fontSize: 9, letterSpacing: "0.12em", color: "#D6C6A5" }}>
          YOU HAVE TO
        </div>
        <div style={{ fontFamily: "'Cormorant Garamond', serif", fontStyle: "italic", fontSize: 16, color: "#FAF3E3" }}>
          trust yourself.
        </div>
      </div>
    ),
  },
  {
    key: "documentary",
    label: "Documentary",
    templateName: "Documentary",
    bg: "#151922",
    textColor: "#f1f5f9",
    renderSample: () => (
      <div style={{ fontFamily: "'DM Sans', sans-serif", fontSize: 13, fontWeight: 500, lineHeight: 1.35 }}>
        <div>And that&apos;s when</div>
        <div>everything changed.</div>
      </div>
    ),
  },
  {
    key: "streamer_reaction",
    label: "Streamer Reaction",
    templateName: "Streamer Reaction",
    bg: "#261c1a",
    textColor: "#ffffff",
    renderSample: () => (
      <div style={{ fontFamily: "'Montserrat', sans-serif", fontWeight: 800, lineHeight: 1.15 }}>
        <div style={{ fontSize: 13 }}>BRO DID</div>
        <div style={{ fontSize: 16, color: "#FF6B4A" }}>WHAT?!</div>
      </div>
    ),
  },
  {
    key: "gaming",
    label: "Gaming VOD",
    templateName: "Gaming VOD Split",
    bg: "#101824",
    textColor: "#f8fafc",
    renderSample: () => (
      <div style={{ fontFamily: "'Manrope', sans-serif", fontWeight: 800 }}>
        <span style={{ background: "rgba(0,0,0,0.55)", padding: "2px 6px", borderRadius: 4, fontSize: 12 }}>
          1V4 <span style={{ color: "#22D3EE" }}>CLUTCH</span>
        </span>
      </div>
    ),
  },
  {
    key: "kinetic_typography",
    label: "Kinetic Type",
    templateName: "Kinetic Typography",
    bg: "#19191c",
    textColor: "#ffffff",
    renderSample: () => (
      <div style={{ fontFamily: "'Bebas Neue', sans-serif", fontSize: 17, letterSpacing: "0.06em" }}>
        WATCH <span style={{ color: "#EAB308" }}>THIS SHIFT</span>
      </div>
    ),
  },
  {
    key: "emotional_storytelling",
    label: "Emotional Story",
    templateName: "Emotional Storytelling",
    bg: "#1d1817",
    textColor: "#faf5eb",
    renderSample: () => (
      <div style={{ fontFamily: "'Cormorant Garamond', serif", fontStyle: "italic", fontSize: 16 }}>
        Moments that <span style={{ color: "#FDE68A" }}>stay.</span>
      </div>
    ),
  },
  {
    key: "minimalist",
    label: "Minimalist",
    templateName: "Minimalist",
    bg: "#111317",
    textColor: "#f8fafc",
    renderSample: () => (
      <div style={{ fontFamily: "'Inter', sans-serif", fontSize: 12, fontWeight: 400, opacity: 0.9 }}>
        The simplest ideas win.
      </div>
    ),
  },
];

const MOOD_BUNDLES: { id: string; label: string; apply: Partial<EffectsProfile> }[] = [
  { id: "clean", label: "Clean Studio", apply: { ...EMPTY_EFFECTS, color_grade_preset: "clean_commercial", vignette_intensity: 0.1 } },
  {
    id: "film_35",
    label: "Warm 35mm Cinema",
    apply: {
      ...EMPTY_EFFECTS,
      film_grain_style: "35mm",
      film_grain_intensity: 0.22,
      halation_intensity: 0.18,
      bloom_intensity: 0.12,
      film_burn_intensity: 0.35,
      vignette_intensity: 0.22,
      fade_transition_sec: 0.22,
      color_grade_preset: "kodak_warm",
    },
  },
  {
    id: "vintage_16",
    label: "16mm Vintage + Leaks",
    apply: {
      ...EMPTY_EFFECTS,
      film_grain_style: "16mm",
      film_grain_intensity: 0.38,
      halation_intensity: 0.28,
      light_leak_intensity: 0.16,
      film_burn_intensity: 0.45,
      gate_weave_intensity: 0.14,
      vignette_intensity: 0.3,
      fade_transition_sec: 0.25,
      color_grade_preset: "vintage_70s",
    },
  },
  {
    id: "moody_doc",
    label: "Moody Documentary",
    apply: {
      ...EMPTY_EFFECTS,
      film_grain_style: "35mm",
      film_grain_intensity: 0.14,
      vignette_intensity: 0.18,
      color_grade_preset: "moody_doc",
    },
  },
  { id: "preserve", label: "Preserve Original Footage", apply: { ...EMPTY_EFFECTS, preserve_original_edit: true } },
];

interface StyleStudioPanelProps {
  clip: ClipItem;
  templates: EditingTemplate[];
  state: StyleDraftState;
  onChange: (next: StyleDraftState) => void;
  onPreviewReady: (objectUrl: string) => void;
  onPresetSaved: () => Promise<void>;
}

export function StyleStudioPanel({
  clip,
  templates,
  state,
  onChange,
  onPreviewReady,
  onPresetSaved,
}: StyleStudioPanelProps) {
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [previewTime, setPreviewTime] = useState(0.6);
  const [previewing, setPreviewing] = useState(false);
  const [presetName, setPresetName] = useState("");
  const [savingPreset, setSavingPreset] = useState(false);
  const [studioMsg, setStudioMsg] = useState<string | null>(null);

  const clipDur = Math.max(1.0, clip.trim_end_sec - clip.trim_start_sec);

  const activePreview = useRef<AbortController | null>(null);

  async function refreshPreviewFrame(targetState: StyleDraftState, timeSec: number) {
    activePreview.current?.abort();
    const request = new AbortController();
    activePreview.current = request;
    setPreviewing(true);
    try {
      const url = await api.previewClipFrame(clip.id, {
        time_sec: timeSec,
        template_id: targetState.templateId ? Number(targetState.templateId) : undefined,
        subtitle_style: targetState.subtitleStyle,
        font_family: targetState.fontFamily,
        secondary_font_family: targetState.secondaryFontFamily,
        font_weight: targetState.fontWeight,
        letter_spacing: targetState.letterSpacing,
        line_spacing: targetState.lineSpacing,
        subtitle_animation: targetState.subtitleAnimation,
        subtitle_primary_color: targetState.primaryColor,
        subtitle_highlight_color: targetState.highlightColor,
        subtitle_position_y_pct: targetState.positionYPct,
        hook_text: targetState.hookText,
        hook_style: targetState.hookStyle,
        hook_duration_sec: targetState.hookDurationSec,
        effects: targetState.effects,
      }, request.signal);
      if (request.signal.aborted) URL.revokeObjectURL(url);
      else onPreviewReady(url);
    } catch (err: any) {
      if (!request.signal.aborted) setStudioMsg(err.message);
    } finally {
      if (!request.signal.aborted) setPreviewing(false);
    }
  }

  useEffect(() => {
    const timer = setTimeout(() => {
      refreshPreviewFrame(state, previewTime);
    }, 240);
    return () => { clearTimeout(timer); activePreview.current?.abort(); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    clip.id,
    previewTime,
    state.templateId,
    state.subtitleStyle,
    state.fontFamily,
    state.secondaryFontFamily,
    state.fontWeight,
    state.letterSpacing,
    state.lineSpacing,
    state.subtitleAnimation,
    state.primaryColor,
    state.highlightColor,
    state.positionYPct,
    state.hookText,
    state.hookStyle,
    state.hookDurationSec,
    JSON.stringify(state.effects),
  ]);

  function selectPreset(card: PresetCardSpec) {
    const tpl = templates.find((t) => t.subtitle_style === card.key || t.name === card.templateName);
    const nextEffects: EffectsProfile = tpl?.effects ? { ...EMPTY_EFFECTS, ...tpl.effects } : { ...state.effects };
    onChange({
      ...state,
      templateId: tpl ? String(tpl.id) : state.templateId,
      subtitleStyle: card.key,
      fontFamily: tpl?.font_family || state.fontFamily,
      secondaryFontFamily: tpl?.secondary_font_family || state.secondaryFontFamily,
      fontWeight: tpl?.font_weight || state.fontWeight,
      letterSpacing: tpl?.letter_spacing ?? state.letterSpacing,
      lineSpacing: tpl?.line_spacing ?? state.lineSpacing,
      subtitleAnimation: tpl?.subtitle_animation || state.subtitleAnimation,
      primaryColor: tpl?.subtitle_primary_color || state.primaryColor,
      highlightColor: tpl?.subtitle_highlight_color || state.highlightColor,
      positionYPct: tpl?.subtitle_position_y_pct ?? state.positionYPct,
      hookStyle: tpl?.hook_style_default || state.hookStyle,
      hookDurationSec: tpl?.hook_duration_default_sec ?? state.hookDurationSec,
      effects: nextEffects,
    });
  }

  async function handleSaveCustomPreset() {
    const cleanName = presetName.trim();
    if (!cleanName) {
      setStudioMsg("Enter a name before saving custom preset.");
      return;
    }
    setSavingPreset(true);
    setStudioMsg(null);
    try {
      const created = await api.createTemplate({
        name: cleanName,
        description: `Custom aesthetic preset (${state.subtitleStyle}) saved from Style Studio`,
        preset_category: "custom",
        subtitle_style: state.subtitleStyle,
        font_family: state.fontFamily,
        secondary_font_family: state.secondaryFontFamily,
        font_weight: state.fontWeight,
        letter_spacing: state.letterSpacing,
        line_spacing: state.lineSpacing,
        subtitle_animation: state.subtitleAnimation,
        subtitle_primary_color: state.primaryColor,
        subtitle_highlight_color: state.highlightColor,
        subtitle_position_y_pct: state.positionYPct,
        hook_style_default: state.hookStyle,
        hook_duration_default_sec: state.hookDurationSec,
        effects: state.effects,
      });
      onChange({ ...state, templateId: String(created.id) });
      setPresetName("");
      setStudioMsg(`Saved custom preset "${created.name}".`);
      await onPresetSaved();
    } catch (err: any) {
      setStudioMsg(err.message);
    } finally {
      setSavingPreset(false);
    }
  }

  function setEff<K extends keyof EffectsProfile>(key: K, val: EffectsProfile[K]) {
    onChange({
      ...state,
      effects: { ...state.effects, [key]: val },
    });
  }

  return (
    <div className="card">
      <div className="card-title">
        <span>Style Studio &amp; Opening Hook Designer</span>
        <div className="row-flex">
          <button type="button" className="btn btn-sm" onClick={() => refreshPreviewFrame(state, previewTime)} disabled={previewing}>
            {previewing ? "Rendering Frame..." : "Refresh Instant Frame"}
          </button>
          <button type="button" className="btn btn-sm" onClick={() => setShowAdvanced((v) => !v)}>
            {showAdvanced ? "Hide Advanced FX" : "Advanced FX & Type"}
          </button>
        </div>
      </div>

      {studioMsg && <div className="alert alert-info">{studioMsg}</div>}

      <div className="style-preset-grid">
        {PRESET_CARDS.map((card) => (
          <button
            type="button"
            key={card.key}
            className={`style-preset-card ${state.subtitleStyle === card.key ? "active" : ""}`}
            style={{ background: card.bg, color: card.textColor }}
            onClick={() => selectPreset(card)}
          >
            <div className="style-preset-sample">{card.renderSample()}</div>
            <div className="style-preset-meta" style={{ color: card.key === "luxury_editorial" ? "#4b4b45" : "#94a3b8" }}>
              {card.label}
            </div>
          </button>
        ))}
      </div>

      <div className="form-grid">
        <div className="field">
          <label>On-Screen Opening Hook (0 – {state.hookDurationSec.toFixed(1)}s)</label>
          <input
            value={state.hookText}
            onChange={(e) => onChange({ ...state, hookText: e.target.value })}
            placeholder="e.g. Nobody talks about THIS mistake"
          />
        </div>
        <div className="field">
          <label>Hook Presentation &amp; Duration</label>
          <div className="row-flex">
            <select
              value={state.hookStyle}
              onChange={(e) => onChange({ ...state, hookStyle: e.target.value })}
              style={{ flex: 1 }}
            >
              <option value="animated_headline">Animated Headline</option>
              <option value="title_card">Cinematic Title Card</option>
              <option value="none">Off</option>
            </select>
            <input
              type="number"
              step="0.2"
              min="0"
              max="6"
              value={state.hookDurationSec}
              onChange={(e) => onChange({ ...state, hookDurationSec: Number(e.target.value) || 0 })}
              style={{ width: 72 }}
            />
          </div>
        </div>
        <div className="field">
          <label>Visual Effect Mood</label>
          <select
            value=""
            onChange={(e) => {
              const found = MOOD_BUNDLES.find((m) => m.id === e.target.value);
              if (found) onChange({ ...state, effects: { ...EMPTY_EFFECTS, ...found.apply } });
            }}
          >
            <option value="">Apply Quick Look Preset...</option>
            {MOOD_BUNDLES.map((m) => (
              <option key={m.id} value={m.id}>
                {m.label}
              </option>
            ))}
          </select>
        </div>
        <div className="field">
          <label>Live Frame Timestamp ({previewTime.toFixed(1)}s / {clipDur.toFixed(1)}s)</label>
          <input
            type="range"
            min="0"
            max={clipDur.toFixed(1)}
            step="0.2"
            value={previewTime}
            onChange={(e) => setPreviewTime(Number(e.target.value))}
          />
        </div>
        <div className="field">
          <label>Primary Font &amp; Emphasis Color</label>
          <div className="row-flex">
            <select
              value={state.fontFamily}
              onChange={(e) => onChange({ ...state, fontFamily: e.target.value })}
              style={{ flex: 1 }}
            >
              <option value="Inter">Inter</option>
              <option value="Manrope">Manrope</option>
              <option value="Montserrat">Montserrat</option>
              <option value="DM Sans">DM Sans</option>
              <option value="Playfair Display">Playfair Display (Serif)</option>
              <option value="Cormorant Garamond">Cormorant Garamond (Serif)</option>
              <option value="Bebas Neue">Bebas Neue (Display)</option>
            </select>
            <input
              type="color"
              aria-label="Primary Caption Color"
              value={state.primaryColor}
              onChange={(e) => onChange({ ...state, primaryColor: e.target.value })}
              style={{ width: 42, padding: 2 }}
            />
            <input
              type="color"
              aria-label="Accent Highlight Color"
              value={state.highlightColor}
              onChange={(e) => onChange({ ...state, highlightColor: e.target.value })}
              style={{ width: 42, padding: 2 }}
            />
          </div>
        </div>
        <div className="field">
          <label>Caption Position ({Math.round(state.positionYPct * 100)}% down)</label>
          <input
            type="range"
            min="0.52"
            max="0.82"
            step="0.02"
            value={state.positionYPct}
            onChange={(e) => onChange({ ...state, positionYPct: Number(e.target.value) })}
          />
        </div>
      </div>

      {showAdvanced && (
        <div className="advanced-drawer">
          <div className="form-grid">
            <div className="field">
              <label>Secondary Serif / Accent Font</label>
              <select
                value={state.secondaryFontFamily}
                onChange={(e) => onChange({ ...state, secondaryFontFamily: e.target.value })}
              >
                <option value="Playfair Display">Playfair Display</option>
                <option value="Cormorant Garamond">Cormorant Garamond</option>
                <option value="Inter">Inter</option>
                <option value="Bebas Neue">Bebas Neue</option>
              </select>
            </div>
            <div className="field">
              <label>Caption Entrance Animation</label>
              <select
                value={state.subtitleAnimation}
                onChange={(e) => onChange({ ...state, subtitleAnimation: e.target.value })}
              >
                <option value="fade_rise">Fade + Gentle Rise</option>
                <option value="underline_swipe">Animated Brush Underline</option>
                <option value="pop_in">Scale Ease In</option>
                <option value="kinetic_slide">Kinetic Slide</option>
                <option value="none">Static Clean</option>
              </select>
            </div>
            <div className="field">
              <label>Font Weight / Letter Tracking / Line Spacing</label>
              <div className="row-flex">
                <input
                  type="number"
                  step="100"
                  min="300"
                  max="900"
                  value={state.fontWeight}
                  onChange={(e) => onChange({ ...state, fontWeight: Number(e.target.value) || 600 })}
                  style={{ width: 68 }}
                />
                <input
                  type="number"
                  step="0.2"
                  min="-2"
                  max="6"
                  value={state.letterSpacing}
                  onChange={(e) => onChange({ ...state, letterSpacing: Number(e.target.value) || 0 })}
                  style={{ width: 64 }}
                />
                <input
                  type="number"
                  step="0.04"
                  min="1.0"
                  max="1.6"
                  value={state.lineSpacing}
                  onChange={(e) => onChange({ ...state, lineSpacing: Number(e.target.value) || 1.22 })}
                  style={{ width: 64 }}
                />
              </div>
            </div>
            <div className="field">
              <label>Film Grain Stock &amp; Grade Preset</label>
              <div className="row-flex">
                <select
                  value={state.effects.film_grain_style}
                  onChange={(e) => setEff("film_grain_style", e.target.value)}
                  style={{ flex: 1 }}
                >
                  <option value="none">No Film Grain</option>
                  <option value="35mm">35mm Fine Grain</option>
                  <option value="16mm">16mm Organic Grain</option>
                </select>
                <select
                  value={state.effects.color_grade_preset}
                  onChange={(e) => setEff("color_grade_preset", e.target.value)}
                  style={{ flex: 1 }}
                >
                  <option value="none">Natural Color</option>
                  <option value="kodak_warm">Kodak Warm Film</option>
                  <option value="vintage_70s">Vintage 70s Matte</option>
                  <option value="moody_doc">Moody Documentary</option>
                  <option value="teal_orange">Teal &amp; Orange</option>
                  <option value="clean_commercial">Clean Commercial</option>
                  <option value="bw_noir">Silver Halide B&amp;W</option>
                </select>
              </div>
            </div>
          </div>

          <div className="form-grid" style={{ marginTop: 8 }}>
            {(
              [
                ["film_grain_intensity", "Film Grain"],
                ["halation_intensity", "Optical Halation"],
                ["bloom_intensity", "Highlight Bloom"],
                ["light_leak_intensity", "Analog Light Leak"],
                ["film_burn_intensity", "Beat Film Burns"],
                ["vignette_intensity", "Vignette"],
                ["gate_weave_intensity", "16mm Gate Weave"],
                ["chromatic_aberration_intensity", "Chromatic Aberr."],
                ["motion_blur_intensity", "Motion Blur"],
              ] as [keyof EffectsProfile, string][]
            ).map(([k, lbl]) => (
              <div className="field" key={k}>
                <label>
                  {lbl}: {Math.round(Number(state.effects[k] || 0) * 100)}%
                </label>
                <input
                  type="range"
                  min="0"
                  max="1"
                  step="0.05"
                  value={Number(state.effects[k] || 0)}
                  onChange={(e) => setEff(k, Number(e.target.value))}
                />
              </div>
            ))}
          </div>

          <label className="row-flex" style={{ marginTop: 8, fontSize: 12 }}>
            <input
              type="checkbox"
              checked={Boolean(state.effects.preserve_original_edit)}
              onChange={(e) => setEff("preserve_original_edit", e.target.checked)}
            />
            Preserve already-edited promotional source (disable all automatic grading, grain, burns, and zooms)
          </label>
        </div>
      )}

      <div className="row-flex" style={{ marginTop: 10 }}>
        <input
          value={presetName}
          onChange={(e) => setPresetName(e.target.value)}
          placeholder="Save current look as custom preset..."
          style={{
            flex: 1,
            background: "#0d131f",
            border: "1px solid var(--border)",
            color: "var(--text)",
            padding: "6px 9px",
            borderRadius: 6,
            fontSize: 13,
          }}
        />
        <button type="button" className="btn btn-sm" onClick={handleSaveCustomPreset} disabled={savingPreset}>
          Save Custom Preset
        </button>
      </div>
    </div>
  );
}
