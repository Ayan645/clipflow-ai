export interface Campaign {
  id: number;
  external_id: string | null;
  title: string;
  brand_name: string;
  source_type: string;
  marketplace_name?: string;
  campaign_url: string | null;
  data_attribution?: string | null;
  data_attribution_url?: string | null;
  platform: string;
  content_category?: string;
  automation_fit?: string;
  advertised_cpm_usd?: number;
  cpm_usd: number;
  net_cpm_usd?: number;
  fixed_pay_usd?: number;
  total_budget_usd: number;
  remaining_budget_usd: number;
  payout_cap_usd: number | null;
  max_payout_per_clip_usd: number | null;
  min_views_for_payout: number;
  platform_fee_pct: number;
  eligibility_requirements: string;
  social_account_requirements?: string;
  approved_source_urls?: string[];
  payout_approval_requirements?: string;
  allowed_countries: string[];
  restricted_countries: string[];
  creator_allowed_countries?: string[];
  creator_restricted_countries?: string[];
  audience_allowed_countries?: string[];
  audience_restricted_countries?: string[];
  unverified_fields?: string[];
  min_clip_duration_sec: number;
  max_clip_duration_sec: number;
  aspect_ratio: string;
  disclosure_required: boolean;
  disclosure_text: string;
  required_hashtags: string[];
  required_mentions: string[];
  watermark_allowed: boolean;
  overlay_logo_allowed: boolean;
  music_policy: string;
  forbidden_words: string[];
  footage_rules: string;
  editing_rules: string;
  estimated_avg_views_per_clip: number;
  estimated_minutes_per_clip: number;
  approval_probability?: number;
  production_difficulty?: string;
  budget_health?: string;
  submission_deadline?: string | null;
  expires_at: string | null;
  last_verified_at?: string | null;
  status: string;
  effective_status: string;
  eligible_for_user: boolean;
  creator_geo_restricted?: boolean;
  audience_geo_restricted?: boolean;
  geo_restricted: boolean;
  is_expired: boolean;
  is_depleted: boolean;
  flags: string[];
  expected_net_per_clip_usd: number;
  est_revenue_per_hour_usd: number;
  risk_adjusted_net_per_clip_usd?: number;
  risk_adjusted_rev_per_hour_usd?: number;
  recommendation_reason?: string;
  action_items?: string[];
}

export interface SourceMedia {
  id: number;
  title: string;
  source_type: string;
  original_path: string | null;
  managed_path: string;
  source_url: string | null;
  file_sha256: string;
  file_size_bytes: number;
  duration_sec: number;
  width: number;
  height: number;
  fps: number;
  video_codec: string;
  audio_codec: string;
  has_audio: boolean;
  is_hdr?: boolean;
  language_hint?: string | null;
  ownership_type: string;
  rights_holder: string;
  license_reference: string;
  permission_verified: boolean;
  allowed_campaign_ids: number[];
  permission_notes: string;
  transcription_status: string;
  whisper_model_used: string | null;
  language: string | null;
  segments_count: number;
  created_at: string;
}

export interface WordToken {
  word: string;
  start: number;
  end: number;
  probability?: number;
}

export interface TranscriptSegment {
  id: number;
  segment_index: number;
  start_sec: number;
  end_sec: number;
  text: string;
  words: WordToken[];
}

export interface MomentCandidate {
  id: number;
  source_id: number;
  campaign_id: number | null;
  start_sec: number;
  end_sec: number;
  duration_sec: number;
  category: string;
  hook_line: string;
  suggested_title: string;
  suggested_description?: string;
  why_it_works: string;
  verbatim_transcript: string;
  standalone_score: number;
  retention_score: number;
  campaign_relevance_score: number;
  composite_score: number;
  score_is_estimate?: boolean;
  score_note?: string;
  analysis_method: string;
  grounding_verified: boolean;
  scene_boundaries: number[];
  status: string;
}

export interface EffectsProfile {
  film_grain_style: string;
  film_grain_intensity: number;
  halation_intensity: number;
  bloom_intensity: number;
  light_leak_intensity: number;
  film_burn_intensity: number;
  vignette_intensity: number;
  gate_weave_intensity: number;
  chromatic_aberration_intensity: number;
  exposure_ramp_intensity: number;
  motion_blur_intensity: number;
  fade_transition_sec: number;
  color_grade_preset: string;
  color_lut_path?: string | null;
  preserve_original_edit: boolean;
}

export interface EditingTemplate {
  id: number;
  name: string;
  description: string;
  preset_category?: string;
  framing_mode: string;
  smoothing_alpha: number;
  punch_in_zoom?: boolean;
  split_screen_enabled?: boolean;
  remove_silence: boolean;
  min_silence_ms: number;
  silence_threshold_db: number;
  silence_pad_ms: number;
  subtitle_enabled: boolean;
  subtitle_style: string;
  subtitle_font_size: number;
  subtitle_primary_color: string;
  subtitle_highlight_color: string;
  subtitle_position_y_pct: number;
  max_words_per_line: number;
  font_family?: string;
  secondary_font_family?: string;
  font_weight?: number;
  letter_spacing?: number;
  line_spacing?: number;
  subtitle_animation?: string;
  caption_auto_contrast?: boolean;
  effects?: EffectsProfile;
  hook_style_default?: string;
  hook_duration_default_sec?: number;
  show_disclosure_overlay: boolean;
  disclosure_position: string;
  brand_badge_text: string | null;
  loudnorm_enabled: boolean;
  is_default: boolean;
}

export interface ComplianceCheck {
  rule_id: string;
  severity: "pass" | "warning" | "error";
  message: string;
}

export interface ClipItem {
  id: number;
  source_id: number;
  campaign_id: number | null;
  moment_id: number | null;
  template_id: number | null;
  title: string;
  description: string;
  hashtags: string[];
  trim_start_sec: number;
  trim_end_sec: number;
  crop_mode: string;
  crop_x_bias: number;
  remove_silence: boolean;
  disclosure_text_override: string | null;
  captions_override: WordToken[] | null;
  hook_text?: string | null;
  hook_style?: string;
  hook_duration_sec?: number;
  style_overrides?: Record<string, any> | null;
  can_undo?: boolean;
  can_redo?: boolean;
  undo_count?: number;
  redo_count?: number;
  creator_minutes_spent: number;
  platform_target?: string;
  compliance_attestations?: Record<string, boolean>;
  render_status: string;
  render_quality?: string;
  processing_time_sec?: number;
  social_account_label?: string;
  rejection_reason?: string | null;
  output_video_path: string | null;
  thumbnail_path: string | null;
  broll_path?: string | null;
  broll_start_sec?: number | null;
  broll_end_sec?: number | null;
  rendered_duration_sec: number | null;
  rendered_width: number | null;
  rendered_height: number | null;
  encoder_used: string | null;
  render_error: string | null;
  compliance_status: string;
  compliance_results: ComplianceCheck[];
  review_status: string;
  approved_by: string | null;
  approved_at: string | null;
  review_notes: string;
  expected_payout_snapshot_usd: number;
  source_title?: string;
  source_duration_sec?: number;
  source_words?: WordToken[];
  created_at: string;
  updated_at: string;
}

export interface DistributionJob {
  id: number;
  clip_id: number;
  campaign_id: number | null;
  platform: string;
  mode: string;
  scheduled_for: string | null;
  status: string;
  published_url: string | null;
  external_post_id: string | null;
  export_bundle_path: string | null;
  privacy_status: string;
  error_message: string | null;
  published_at: string | null;
}

export interface CampaignSubmission {
  id: number;
  clip_id: number;
  campaign_id: number;
  distribution_job_id: number | null;
  published_url: string;
  submission_portal_url: string | null;
  checklist: { item: string; done: boolean }[];
  status: string;
  external_submission_id: string | null;
  submission_notes: string;
  rejection_reason?: string | null;
  submitted_at: string | null;
}

export interface BackgroundJob {
  id: number;
  job_type: string;
  target_type: string;
  target_id: number | null;
  status: string;
  attempts: number;
  max_attempts: number;
  retry_after: string | null;
  progress_pct: number;
  stage: string;
  error_message: string | null;
  created_at: string;
  completed_at: string | null;
}

export interface SystemStatus {
  settings: {
    user_country: string;
    creator_country?: string;
    audience_country?: string;
    hardware_profile: string;
    whisper_model: string;
    fallback_whisper_model: string;
    transcription_language?: string;
    allow_paid_gemini?: boolean;
    gemini_model: string;
    daily_api_spend_limit_usd?: number;
    max_gemini_calls_per_source?: number;
    today_api_spend_usd?: number;
    max_concurrent_jobs: number;
    cache_max_gb: number;
  };
  hardware: {
    os_name: string;
    arch: string;
    cpu_count: number;
    total_ram_gb: number;
    has_videotoolbox: boolean;
    has_nvenc: boolean;
    verified_encoders?: string[];
    encoder_probe_errors?: Record<string, string>;
    has_mlx_whisper: boolean;
    has_faster_whisper: boolean;
    has_mediapipe: boolean;
    has_scenedetect: boolean;
    nvidia_gpu_name: string | null;
    active_profile: string;
    video_encoder: string;
    whisper_backend: string;
  };
  queue: Record<string, number>;
  disk_mb: Record<string, number>;
  secrets: {
    key: string;
    description: string;
    configured: boolean;
    masked_preview: string | null;
    storage_backend: string;
  }[];
}
