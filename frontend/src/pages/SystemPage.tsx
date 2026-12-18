import React, { useEffect, useState } from "react";
import { api } from "../api/client";
import { BackgroundJob, SystemStatus } from "../types";

interface SystemPageProps {
  system: SystemStatus | null;
  jobs: BackgroundJob[];
  onRefresh: () => Promise<void>;
}

export function SystemPage({ system, jobs, onRefresh }: SystemPageProps) {
  const [secretInputs, setSecretInputs] = useState<Record<string, string>>({});
  const [logs, setLogs] = useState<any[]>([]);
  const [country, setCountry] = useState(system?.settings.creator_country || system?.settings.user_country || "IN");
  const [audienceCountry, setAudienceCountry] = useState(system?.settings.audience_country || "GLOBAL");
  const [profile, setProfile] = useState(system?.settings.hardware_profile || "auto");
  const [whisperModel, setWhisperModel] = useState(system?.settings.whisper_model || "");
  const [transcriptionLanguage, setTranscriptionLanguage] = useState(system?.settings.transcription_language || "auto");
  const [geminiModel, setGeminiModel] = useState(system?.settings.gemini_model || "gemini-2.5-flash");
  const [allowPaidGemini, setAllowPaidGemini] = useState(Boolean(system?.settings.allow_paid_gemini));
  const [dailySpendLimit, setDailySpendLimit] = useState(String(system?.settings.daily_api_spend_limit_usd ?? 2.0));
  const [maxGeminiCalls, setMaxGeminiCalls] = useState(String(system?.settings.max_gemini_calls_per_source ?? 8));
  const [cacheMaxGb, setCacheMaxGb] = useState(String(system?.settings.cache_max_gb ?? 6.0));
  const [info, setInfo] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (system) {
      setCountry(system.settings.creator_country || system.settings.user_country);
      setAudienceCountry(system.settings.audience_country || "GLOBAL");
      setProfile(system.settings.hardware_profile);
      setWhisperModel(system.settings.whisper_model);
      setTranscriptionLanguage(system.settings.transcription_language || "auto");
      setAllowPaidGemini(Boolean(system.settings.allow_paid_gemini));
      setGeminiModel(system.settings.gemini_model);
      setDailySpendLimit(String(system.settings.daily_api_spend_limit_usd ?? 2.0));
      setMaxGeminiCalls(String(system.settings.max_gemini_calls_per_source ?? 8));
      setCacheMaxGb(String(system.settings.cache_max_gb ?? 6.0));
    }
    api
      .getLogs()
      .then((res) => setLogs(res.entries || []))
      .catch(() => {});
  }, [system]);

  async function handleSaveSettings(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setInfo(null);
    try {
      await api.updateRuntimeSettings({
        creator_country: country,
        audience_country: audienceCountry,
        user_country: country,
        hardware_profile: profile,
        whisper_model: whisperModel,
        transcription_language: transcriptionLanguage,
        allow_paid_gemini: allowPaidGemini,
        gemini_model: geminiModel,
        daily_api_spend_limit_usd: Number(dailySpendLimit),
        max_gemini_calls_per_source: Number(maxGeminiCalls),
        cache_max_gb: Number(cacheMaxGb),
      });
      setInfo("Updated runtime settings.");
      await onRefresh();
    } catch (err: any) {
      setError(err.message);
    }
  }

  return (
    <div>
      <div className="page-header">
        <div>
          <h2>Module 8: Hardware, Reliability Queue, Credential Vault &amp; Logs</h2>
          <p>
            Monitors Apple Silicon / NVIDIA hardware acceleration, encrypted credentials, cache footprint,
            retries, and operational logs.
          </p>
        </div>
        <button className="btn" onClick={onRefresh}>
          Refresh Status
        </button>
      </div>

      {error && <div className="alert alert-error">{error}</div>}
      {info && <div className="alert alert-info">{info}</div>}

      {system && (
        <div className="grid-2">
          <div className="card">
            <div className="card-title">Hardware &amp; Acceleration Diagnostics</div>
            <table>
              <tbody>
                <tr>
                  <td>Host Platform</td>
                  <td className="mono">
                    {system.hardware.os_name} / {system.hardware.arch} ({system.hardware.cpu_count} CPUs,{" "}
                    {system.hardware.total_ram_gb} GB RAM)
                  </td>
                </tr>
                <tr>
                  <td>Active Profile</td>
                  <td>
                    <span className="badge badge-blue">{system.hardware.active_profile}</span>
                  </td>
                </tr>
                <tr>
                  <td>Video Encoder</td>
                  <td className="mono">
                    {system.hardware.video_encoder} (verified:{" "}
                    {(system.hardware.verified_encoders || []).join(", ") || "none"})
                  </td>
                </tr>
                <tr>
                  <td>Whisper Backend</td>
                  <td className="mono">{system.hardware.whisper_backend}</td>
                </tr>
                <tr>
                  <td>Daily Gemini API Spend</td>
                  <td className="mono">
                    ${(system.settings.today_api_spend_usd ?? 0).toFixed(4)} / $
                    {(system.settings.daily_api_spend_limit_usd ?? 2).toFixed(2)} cap (
                    {system.settings.allow_paid_gemini ? "Opted In" : "Disabled by default"})
                  </td>
                </tr>
                <tr>
                  <td>CV / Scene Engines</td>
                  <td className="mono">
                    MediaPipe={String(system.hardware.has_mediapipe)} • PySceneDetect=
                    {String(system.hardware.has_scenedetect)}
                  </td>
                </tr>
              </tbody>
            </table>

            <form onSubmit={handleSaveSettings} style={{ marginTop: 14 }}>
              <div className="form-grid">
                <div className="field">
                  <label>Creator Country (Domicile)</label>
                  <input value={country} onChange={(e) => setCountry(e.target.value)} placeholder="IN" />
                </div>
                <div className="field">
                  <label>Target Audience Geo</label>
                  <input value={audienceCountry} onChange={(e) => setAudienceCountry(e.target.value)} placeholder="GLOBAL" />
                </div>
                <div className="field">
                  <label>Hardware Profile</label>
                  <select value={profile} onChange={(e) => setProfile(e.target.value)}>
                    <option value="auto">Auto Detect</option>
                    <option value="apple_silicon">Apple Silicon (VideoToolbox + MLX)</option>
                    <option value="nvidia">Windows/Linux NVIDIA (NVENC)</option>
                    <option value="cpu">CPU Safe Mode</option>
                  </select>
                </div>
                <div className="field">
                  <label>Default Transcription Language</label>
                  <select value={transcriptionLanguage} onChange={(e) => setTranscriptionLanguage(e.target.value)}>
                    <option value="auto">Auto Detect (Multilingual)</option>
                    <option value="en">English (Fast .en)</option>
                    <option value="hi">Hindi (hi)</option>
                    <option value="hinglish">Hinglish (Multilingual)</option>
                  </select>
                </div>
                <div className="field">
                  <label>MLX Whisper Model</label>
                  <input value={whisperModel} onChange={(e) => setWhisperModel(e.target.value)} />
                </div>
                <div className="field">
                  <label>Gemini Model</label>
                  <input value={geminiModel} onChange={(e) => setGeminiModel(e.target.value)} />
                </div>
                <div className="field">
                  <label>Daily API Spend Limit (USD)</label>
                  <input type="number" step="0.1" min="0" value={dailySpendLimit} onChange={(e) => setDailySpendLimit(e.target.value)} />
                </div>
                <div className="field">
                  <label>Max Gemini Windows / Source</label>
                  <input type="number" min="1" max="50" value={maxGeminiCalls} onChange={(e) => setMaxGeminiCalls(e.target.value)} />
                </div>
                <div className="field">
                  <label>Cache Quota Limit (GB)</label>
                  <input type="number" step="0.5" min="0.5" value={cacheMaxGb} onChange={(e) => setCacheMaxGb(e.target.value)} />
                </div>
              </div>
              <label className="row-flex" style={{ marginBottom: 12, fontSize: 13 }}>
                <input
                  type="checkbox"
                  checked={allowPaidGemini}
                  onChange={(e) => setAllowPaidGemini(e.target.checked)}
                />
                Allow Paid Gemini API Calls (Explicit Opt-In; disabled by default so workflows run free/local)
              </label>
              <button className="btn btn-primary" type="submit">
                Save Runtime Settings
              </button>
            </form>
          </div>

          <div className="card">
            <div className="card-title">
              <span>Disk Cache Management ({system.settings.cache_max_gb} GB cap)</span>
              <div className="row-flex">
                <button
                  className="btn btn-sm"
                  onClick={async () => {
                    const res = await api.enforceCacheQuota();
                    setInfo(`Quota check freed ${res.quota.freed_mb} MB (Usage: ${res.quota.after_mb} MB / ${res.quota.quota_mb} MB).`);
                    await onRefresh();
                  }}
                >
                  Enforce Quota
                </button>
                <button
                  className="btn btn-sm"
                  onClick={async () => {
                    const res = await api.cleanupCache({
                      clear_audio: true,
                      clear_scenes: true,
                      clear_exports: false,
                    });
                    setInfo(`Cleaned up ${res.freed_mb} MB of intermediate audio/scene cache.`);
                    await onRefresh();
                  }}
                >
                  Clean Audio/Scene Cache
                </button>
              </div>
            </div>
            <table>
              <tbody>
                {Object.entries(system.disk_mb).map(([k, v]) => (
                  <tr key={k}>
                    <td>{k.replace(/_/g, " ")}</td>
                    <td className="mono">{v.toFixed(2)} MB</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      <div className="card">
        <div className="card-title">Encrypted Credential Vault (OS Keyring + AES/Fernet)</div>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Credential</th>
                <th>Status</th>
                <th>Update Secret (Write-Only)</th>
              </tr>
            </thead>
            <tbody>
              {(system?.secrets || []).map((s) => (
                <tr key={s.key}>
                  <td>
                    <strong>{s.key}</strong>
                    <div style={{ fontSize: 12, color: "var(--muted)" }}>{s.description}</div>
                  </td>
                  <td>
                    <span className={`badge ${s.configured ? "badge-green" : "badge-amber"}`}>
                      {s.configured ? `Configured (${s.masked_preview})` : "Not set"}
                    </span>
                  </td>
                  <td>
                    <div className="row-flex">
                      <input
                        type="password"
                        placeholder="Paste secret..."
                        style={{ background: "#0d131f", border: "1px solid var(--border)", color: "var(--text)", padding: "5px 8px", borderRadius: 6 }}
                        value={secretInputs[s.key] || ""}
                        onChange={(e) => setSecretInputs({ ...secretInputs, [s.key]: e.target.value })}
                      />
                      <button
                        className="btn btn-sm btn-primary"
                        onClick={async () => {
                          if (!secretInputs[s.key]) return;
                          await api.setSecret(s.key, secretInputs[s.key]);
                          setSecretInputs({ ...secretInputs, [s.key]: "" });
                          setInfo(`Stored '${s.key}' securely.`);
                          await onRefresh();
                        }}
                      >
                        Save
                      </button>
                      {s.configured && (
                        <button
                          className="btn btn-sm btn-danger"
                          onClick={async () => {
                            await api.deleteSecret(s.key);
                            await onRefresh();
                          }}
                        >
                          Clear
                        </button>
                      )}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      <div className="card">
        <div className="card-title">Background Job Queue &amp; Retries ({jobs.length})</div>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>ID</th>
                <th>Type / Target</th>
                <th>Status</th>
                <th>Attempts</th>
                <th>Progress &amp; Error</th>
                <th>Action</th>
              </tr>
            </thead>
            <tbody>
              {jobs.map((j) => (
                <tr key={j.id}>
                  <td>#{j.id}</td>
                  <td>
                    {j.job_type} ({j.target_type} #{j.target_id})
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
                  <td>
                    {j.attempts}/{j.max_attempts}
                  </td>
                  <td style={{ fontSize: 12 }}>
                    {j.stage} ({j.progress_pct.toFixed(0)}%)
                    {j.error_message && <div style={{ color: "#fca5a5" }}>{j.error_message}</div>}
                  </td>
                  <td>
                    <div className="row-flex">
                      {(j.status === "failed" || j.status === "dead_letter" || j.status === "cancelled") && (
                        <button
                          className="btn btn-sm"
                          onClick={async () => {
                            await api.retryJob(j.id);
                            await onRefresh();
                          }}
                        >
                          Retry
                        </button>
                      )}
                      {j.status === "queued" && (
                        <button
                          className="btn btn-sm btn-danger"
                          onClick={async () => {
                            await api.cancelJob(j.id);
                            await onRefresh();
                          }}
                        >
                          Cancel
                        </button>
                      )}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      <div className="card">
        <div className="card-title">Recent System Logs</div>
        <div
          className="mono"
          style={{
            maxHeight: 220,
            overflowY: "auto",
            background: "#0d131f",
            border: "1px solid var(--border)",
            borderRadius: 6,
            padding: 10,
          }}
        >
          {logs.length === 0 ? (
            <span style={{ color: "var(--muted)" }}>No log entries captured yet.</span>
          ) : (
            logs.map((entry, idx) => (
              <div key={idx} style={{ marginBottom: 4 }}>
                {entry.message}
              </div>
            ))
          )}
        </div>
      </div>
    </div>
  );
}
