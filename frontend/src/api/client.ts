async function apiFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    ...init,
    headers: {
      ...(init?.body instanceof FormData ? {} : { "Content-Type": "application/json" }),
      ...(init?.headers || {}),
    },
  });
  if (res.status === 204) {
    return undefined as T;
  }
  const text = await res.text();
  let data: any = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = text;
  }
  if (!res.ok) {
    const detail = typeof data === "object" && data?.detail ? data.detail : res.statusText;
    throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
  }
  return data as T;
}

export const api = {
  // Campaigns
  listCampaigns: (includeInactive = true) =>
    apiFetch<any[]>(`/api/campaigns?include_inactive=${includeInactive}`),
  createCampaign: (body: any) =>
    apiFetch<any>("/api/campaigns", { method: "POST", body: JSON.stringify(body) }),
  updateCampaign: (id: number, body: any) =>
    apiFetch<any>(`/api/campaigns/${id}`, { method: "PATCH", body: JSON.stringify(body) }),
  deleteCampaign: (id: number) =>
    apiFetch<void>(`/api/campaigns/${id}`, { method: "DELETE" }),
  importCampaignUrl: (url: string, overrides?: any) =>
    apiFetch<any>("/api/campaigns/import-url", {
      method: "POST",
      body: JSON.stringify({ url, overrides }),
    }),
  syncCampaignFeed: (body: { feed_url?: string; items?: any[] }) =>
    apiFetch<any>("/api/campaigns/sync-feed", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  getDailyOpportunities: (params?: {
    eligible_only?: boolean;
    min_rev_per_hour?: number;
    platform?: string;
    marketplace?: string;
    max_difficulty?: string;
    content_category?: string;
    hide_unverified?: boolean;
    search?: string;
  }) => {
    const q = new URLSearchParams();
    if (params?.eligible_only !== undefined) q.set("eligible_only", String(params.eligible_only));
    if (params?.min_rev_per_hour !== undefined) q.set("min_rev_per_hour", String(params.min_rev_per_hour));
    if (params?.platform) q.set("platform", params.platform);
    if (params?.marketplace) q.set("marketplace", params.marketplace);
    if (params?.max_difficulty) q.set("max_difficulty", params.max_difficulty);
    if (params?.content_category) q.set("content_category", params.content_category);
    if (params?.hide_unverified !== undefined) q.set("hide_unverified", String(params.hide_unverified));
    if (params?.search) q.set("search", params.search);
    return apiFetch<any[]>(`/api/campaigns/opportunities?${q.toString()}`);
  },
  importCampaignAssisted: (body: {
    marketplace_name: string;
    campaign_url?: string;
    brief_text: string;
    title?: string;
    brand_name?: string;
  }) =>
    apiFetch<any>("/api/campaigns/import-assisted", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  syncOpenMarketIndex: (body: { index_url?: string; marketplace_filter?: string; items?: any[] }) =>
    apiFetch<any>("/api/campaigns/sync-open-index", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  // Sources & Moments
  listSources: () => apiFetch<any[]>("/api/sources"),
  getTranscript: (sourceId: number) => apiFetch<any>(`/api/sources/${sourceId}/transcript`),
  ingestLocalSource: (body: any) =>
    apiFetch<any>("/api/sources/ingest-local", { method: "POST", body: JSON.stringify(body) }),
  ingestUrlSource: (body: any) =>
    apiFetch<any>("/api/sources/ingest-url", { method: "POST", body: JSON.stringify(body) }),
  uploadSource: (formData: FormData) =>
    apiFetch<any>("/api/sources/upload", { method: "POST", body: formData }),
  updateSourcePermissions: (sourceId: number, body: any) =>
    apiFetch<any>(`/api/sources/${sourceId}/permissions`, {
      method: "PATCH",
      body: JSON.stringify(body),
    }),
  transcribeSource: (sourceId: number, force = false, language_hint?: string) =>
    apiFetch<any>(`/api/sources/${sourceId}/transcribe`, {
      method: "POST",
      body: JSON.stringify({ force, language_hint: language_hint || null, async_job: true }),
    }),
  detectMoments: (sourceId: number, body: any) =>
    apiFetch<any>(`/api/sources/${sourceId}/detect-moments`, {
      method: "POST",
      body: JSON.stringify({ ...body, async_job: true }),
    }),
  listMoments: (sourceId?: number, campaignId?: number) => {
    const q = new URLSearchParams();
    if (sourceId) q.set("source_id", String(sourceId));
    if (campaignId) q.set("campaign_id", String(campaignId));
    return apiFetch<any[]>(`/api/moments?${q.toString()}`);
  },

  // Templates & Clips
  listTemplates: () => apiFetch<any[]>("/api/templates"),
  createTemplate: (body: any) =>
    apiFetch<any>("/api/templates", { method: "POST", body: JSON.stringify(body) }),
  analyzeReferenceStyle: (body: { source_id?: number; file_path?: string; save_as_template_name?: string }) =>
    apiFetch<any>("/api/templates/analyze-reference", { method: "POST", body: JSON.stringify(body) }),
  listClips: () => apiFetch<any[]>("/api/clips"),
  getClip: (clipId: number) => apiFetch<any>(`/api/clips/${clipId}`),
  createClip: (body: any) =>
    apiFetch<any>("/api/clips", { method: "POST", body: JSON.stringify(body) }),
  updateClip: (clipId: number, body: any) =>
    apiFetch<any>(`/api/clips/${clipId}`, { method: "PATCH", body: JSON.stringify(body) }),
  getClipWaveform: (clipId: number, bins = 120) =>
    apiFetch<any>(`/api/clips/${clipId}/waveform?bins=${bins}`),
  runClipQC: (clipId: number) =>
    apiFetch<any>(`/api/clips/${clipId}/qc`, { method: "POST" }),
  nlEditClip: (clipId: number, instruction: string, apply = false) =>
    apiFetch<any>(`/api/clips/${clipId}/nl-edit`, {
      method: "POST",
      body: JSON.stringify({ instruction, apply }),
    }),
  undoClip: (clipId: number) =>
    apiFetch<any>(`/api/clips/${clipId}/undo`, { method: "POST" }),
  redoClip: (clipId: number) =>
    apiFetch<any>(`/api/clips/${clipId}/redo`, { method: "POST" }),
  getDailyBrief: () => apiFetch<any>("/api/campaigns/daily-brief"),
  getAccountStatus: () => apiFetch<any>("/api/distribution/account-status"),
  renderClip: (clipId: number, quality: "draft" | "final" = "final") =>
    apiFetch<any>(`/api/clips/${clipId}/render?async_job=true&quality=${quality}`, { method: "POST" }),
  batchClipAction: (body: {
    clip_ids: number[];
    action: "render_final" | "validate" | "approve" | "reject" | "prepare_submissions" | "apply_template";
    template_id?: number;
    approved_by?: string;
    review_notes?: string;
    rejection_reason?: string;
    attestations?: Record<string, boolean>;
  }) => apiFetch<any>("/api/clips/batch", { method: "POST", body: JSON.stringify(body) }),
  previewClipFrame: async (clipId: number, body: Record<string, any>, signal?: AbortSignal): Promise<string> => {
    const res = await fetch(`/api/clips/${clipId}/preview-frame`, {
      signal,
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (!res.ok) {
      throw new Error(await res.text());
    }
    const blob = await res.blob();
    return URL.createObjectURL(blob);
  },
  runAutopilotProduction: (body: {
    campaign_id?: number | null;
    source_id?: number;
    file_path?: string;
    source_url?: string;
    permission_verified?: boolean;
    language_hint?: string;
    template_id?: number | null;
    top_n?: number;
    preview_quality?: "draft" | "final";
    use_gemini?: boolean;
    social_account_label?: string;
    async_job?: boolean;
  }) => apiFetch<any>("/api/autopilot/produce", { method: "POST", body: JSON.stringify(body) }),
  validateClip: (clipId: number) =>
    apiFetch<any>(`/api/clips/${clipId}/validate`, { method: "POST" }),
  approveClip: (clipId: number, body: { approved_by: string; review_notes: string; attestations?: Record<string, boolean> }) =>
    apiFetch<any>(`/api/clips/${clipId}/approve`, { method: "POST", body: JSON.stringify(body) }),
  rejectClip: (clipId: number, review_notes: string) =>
    apiFetch<any>(`/api/clips/${clipId}/reject`, {
      method: "POST",
      body: JSON.stringify({ review_notes }),
    }),
  exportClipBundle: (clipId: number) =>
    apiFetch<any>(`/api/clips/${clipId}/export`, { method: "POST" }),

  // Distribution & Submissions
  listDistributionJobs: () => apiFetch<any[]>("/api/distribution/jobs"),
  createDistributionJob: (body: any) =>
    apiFetch<any>("/api/distribution/jobs", { method: "POST", body: JSON.stringify(body) }),
  executeDistributionJob: (id: number, public_video_url?: string) =>
    apiFetch<any>(
      `/api/distribution/jobs/${id}/execute${public_video_url ? `?public_video_url=${encodeURIComponent(public_video_url)}` : ""}`,
      { method: "POST" }
    ),
  recordPublishedUrl: (id: number, published_url: string) =>
    apiFetch<any>(`/api/distribution/jobs/${id}/record-url`, {
      method: "POST",
      body: JSON.stringify({ published_url }),
    }),
  listSubmissions: () => apiFetch<any[]>("/api/distribution/submissions"),
  createSubmission: (body: any) =>
    apiFetch<any>("/api/distribution/submissions", { method: "POST", body: JSON.stringify(body) }),
  updateSubmission: (id: number, body: any) =>
    apiFetch<any>(`/api/distribution/submissions/${id}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    }),

  // Analytics
  getAnalyticsSummary: () => apiFetch<any>("/api/analytics/summary"),
  recordPerformance: (body: any) =>
    apiFetch<any>("/api/analytics/performance", { method: "POST", body: JSON.stringify(body) }),
  updateEarnings: (clipId: number, body: any) =>
    apiFetch<any>(`/api/analytics/earnings/${clipId}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    }),
  syncYoutubeStats: (clipId: number) =>
    apiFetch<any>(`/api/analytics/clips/${clipId}/sync-youtube`, { method: "POST" }),
  applyObservedFeedback: () =>
    apiFetch<any>("/api/analytics/apply-feedback", { method: "POST" }),

  // System & Jobs
  getSystemStatus: () => apiFetch<any>("/api/system/status"),
  updateRuntimeSettings: (body: any) =>
    apiFetch<any>("/api/system/settings", { method: "PUT", body: JSON.stringify(body) }),
  setSecret: (key: string, value: string) =>
    apiFetch<any>(`/api/system/secrets/${key}`, { method: "PUT", body: JSON.stringify({ value }) }),
  deleteSecret: (key: string) =>
    apiFetch<void>(`/api/system/secrets/${key}`, { method: "DELETE" }),
  cleanupCache: (opts: { clear_audio: boolean; clear_scenes: boolean; clear_exports: boolean }) =>
    apiFetch<any>(
      `/api/system/cache/cleanup?clear_audio=${opts.clear_audio}&clear_scenes=${opts.clear_scenes}&clear_exports=${opts.clear_exports}`,
      { method: "POST" }
    ),
  enforceCacheQuota: () => apiFetch<any>("/api/system/cache/enforce-quota", { method: "POST" }),
  getLogs: () => apiFetch<{ entries: any[] }>("/api/system/logs"),
  listJobs: () => apiFetch<any[]>("/api/jobs"),
  retryJob: (id: number) => apiFetch<any>(`/api/jobs/${id}/retry`, { method: "POST" }),
  cancelJob: (id: number) => apiFetch<any>(`/api/jobs/${id}/cancel`, { method: "POST" }),
};
