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
  const [country, setCountry] = useState(system?.settings.user_country || "US");
  const [profile, setProfile] = useState(system?.settings.hardware_profile || "auto");
  const [whisperModel, setWhisperModel] = useState(system?.settings.whisper_model || "");
  const [geminiModel, setGeminiModel] = useState(system?.settings.gemini_model || "gemini-2.5-flash");
  const [info, setInfo] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (system) {
      setCountry(system.settings.user_country);
      setProfile(system.settings.hardware_profile);
      setWhisperModel(system.settings.whisper_model);
      setGeminiModel(system.settings.gemini_model);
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
        user_country: country,
        hardware_profile: profile,
        whisper_model: whisperModel,
        gemini_model: geminiModel,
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
                    {system.hardware.video_encoder} (VT: {String(system.hardware.has_videotoolbox)}, NVENC:{" "}
                    {String(system.hardware.has_nvenc)})
                  </td>
                </tr>
                <tr>
                  <td>Whisper Backend</td>
                  <td className="mono">{system.hardware.whisper_backend}</td>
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
                  <label>Creator Country (Geo Filter)</label>
                  <input value={country} onChange={(e) => setCountry(e.target.value)} />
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
                  <label>MLX Whisper Model</label>
                  <input value={whisperModel} onChange={(e) => setWhisperModel(e.target.value)} />
                </div>
                <div className="field">
                  <label>Gemini Model</label>
                  <input value={geminiModel} onChange={(e) => setGeminiModel(e.target.value)} />
                </div>
              </div>
              <button className="btn btn-primary" type="submit">
                Save Runtime Settings
              </button>
            </form>
          </div>

          <div className="card">
            <div className="card-title">
              <span>Disk Cache Management</span>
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
