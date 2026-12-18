from __future__ import annotations

from datetime import datetime
from typing import Any, Literal, Optional
from pydantic import BaseModel, Field, model_validator


class CampaignCreateRequest(BaseModel):
    external_id: Optional[str] = None
    title: str = Field(min_length=1, max_length=255)
    brand_name: str = ""
    source_type: str = "manual"
    campaign_url: Optional[str] = None
    platform: str = "multi"
    marketplace_name: str = "manual"
    advertised_cpm_usd: Optional[float] = Field(default=None, ge=0.0)
    cpm_usd: float = Field(default=0.0, ge=0.0)
    fixed_pay_usd: float = Field(default=0.0, ge=0.0)
    total_budget_usd: float = Field(default=0.0, ge=0.0)
    remaining_budget_usd: Optional[float] = Field(default=None, ge=0.0)
    payout_cap_usd: Optional[float] = Field(default=None, ge=0.0)
    max_payout_per_clip_usd: Optional[float] = Field(default=None, ge=0.0)
    min_views_for_payout: int = Field(default=1000, ge=0)
    platform_fee_pct: float = Field(default=0.0, ge=0.0, le=95.0)
    eligibility_requirements: str = ""
    social_account_requirements: str = ""
    approved_source_urls: list[str] = Field(default_factory=list)
    payout_approval_requirements: str = ""
    allowed_countries: list[str] = Field(default_factory=lambda: ["GLOBAL"])
    restricted_countries: list[str] = Field(default_factory=list)
    creator_allowed_countries: list[str] = Field(default_factory=lambda: ["GLOBAL"])
    creator_restricted_countries: list[str] = Field(default_factory=list)
    audience_allowed_countries: list[str] = Field(default_factory=lambda: ["GLOBAL"])
    audience_restricted_countries: list[str] = Field(default_factory=list)
    unverified_fields: list[str] = Field(default_factory=list)
    min_clip_duration_sec: int = Field(default=20, ge=3, le=180)
    max_clip_duration_sec: int = Field(default=60, ge=5, le=300)
    aspect_ratio: str = "9:16"
    disclosure_required: bool = True
    disclosure_text: str = "Paid Partnership • #ad"
    required_hashtags: list[str] = Field(default_factory=list)
    required_mentions: list[str] = Field(default_factory=list)
    watermark_allowed: bool = False
    overlay_logo_allowed: bool = True
    music_policy: str = "original_only"
    forbidden_words: list[str] = Field(default_factory=list)
    footage_rules: str = ""
    editing_rules: str = ""
    estimated_avg_views_per_clip: int = Field(default=5000, ge=0)
    estimated_minutes_per_clip: float = Field(default=15.0, ge=1.0)
    approval_probability: float = Field(default=1.0, ge=0.05, le=1.0)
    production_difficulty: Literal["low", "medium", "high"] = "medium"
    content_category: str = "podcast"
    starts_at: Optional[datetime] = None
    submission_deadline: Optional[datetime] = None
    expires_at: Optional[datetime] = None
    last_verified_at: Optional[datetime] = None
    status: str = "active"


class CampaignUpdateRequest(BaseModel):
    title: Optional[str] = None
    brand_name: Optional[str] = None
    campaign_url: Optional[str] = None
    platform: Optional[str] = None
    marketplace_name: Optional[str] = None
    advertised_cpm_usd: Optional[float] = Field(default=None, ge=0)
    cpm_usd: Optional[float] = Field(default=None, ge=0)
    fixed_pay_usd: Optional[float] = Field(default=None, ge=0)
    total_budget_usd: Optional[float] = Field(default=None, ge=0)
    remaining_budget_usd: Optional[float] = Field(default=None, ge=0)
    payout_cap_usd: Optional[float] = Field(default=None, ge=0)
    max_payout_per_clip_usd: Optional[float] = Field(default=None, ge=0)
    min_views_for_payout: Optional[int] = Field(default=None, ge=0)
    platform_fee_pct: Optional[float] = Field(default=None, ge=0, le=95)
    eligibility_requirements: Optional[str] = None
    social_account_requirements: Optional[str] = None
    approved_source_urls: Optional[list[str]] = None
    payout_approval_requirements: Optional[str] = None
    allowed_countries: Optional[list[str]] = None
    restricted_countries: Optional[list[str]] = None
    creator_allowed_countries: Optional[list[str]] = None
    creator_restricted_countries: Optional[list[str]] = None
    audience_allowed_countries: Optional[list[str]] = None
    audience_restricted_countries: Optional[list[str]] = None
    unverified_fields: Optional[list[str]] = None
    min_clip_duration_sec: Optional[int] = Field(default=None, ge=3, le=180)
    max_clip_duration_sec: Optional[int] = Field(default=None, ge=5, le=300)
    disclosure_required: Optional[bool] = None
    disclosure_text: Optional[str] = None
    required_hashtags: Optional[list[str]] = None
    required_mentions: Optional[list[str]] = None
    watermark_allowed: Optional[bool] = None
    overlay_logo_allowed: Optional[bool] = None
    music_policy: Optional[str] = None
    forbidden_words: Optional[list[str]] = None
    footage_rules: Optional[str] = None
    editing_rules: Optional[str] = None
    estimated_avg_views_per_clip: Optional[int] = Field(default=None, ge=0)
    estimated_minutes_per_clip: Optional[float] = Field(default=None, ge=1)
    approval_probability: Optional[float] = Field(default=None, ge=0.05, le=1.0)
    production_difficulty: Optional[Literal["low", "medium", "high"]] = None
    content_category: Optional[str] = None
    submission_deadline: Optional[datetime] = None
    expires_at: Optional[datetime] = None
    last_verified_at: Optional[datetime] = None
    status: Optional[str] = None


class CampaignUrlImportRequest(BaseModel):
    url: str
    overrides: Optional[dict[str, Any]] = None


class CampaignAssistedImportRequest(BaseModel):
    marketplace_name: str = "manual"
    campaign_url: Optional[str] = None
    brief_text: str = Field(min_length=10)
    title: Optional[str] = None
    brand_name: Optional[str] = None
    overrides: Optional[dict[str, Any]] = None


class OpenMarketIndexSyncRequest(BaseModel):
    index_url: Optional[str] = None
    items: Optional[list[dict[str, Any]]] = None
    marketplace_filter: Optional[str] = None
    max_items: int = Field(default=15, ge=1, le=50)
    hydrate_official_pages: bool = True


class CampaignFeedSyncRequest(BaseModel):
    feed_url: Optional[str] = None
    items: Optional[list[dict[str, Any]]] = None
    async_job: bool = False


class LocalSourceIngestRequest(BaseModel):
    file_path: str
    title: Optional[str] = None
    ownership_type: str = "owned_creator"
    rights_holder: str = ""
    license_reference: str = ""
    permission_verified: bool = False
    allowed_campaign_ids: list[int] = Field(default_factory=list)
    permission_notes: str = ""
    copy_to_managed: bool = False
    auto_transcribe: bool = True
    language_hint: Optional[str] = None


class UrlSourceIngestRequest(BaseModel):
    url: str
    title: Optional[str] = None
    ownership_type: str = "campaign_asset"
    rights_holder: str = ""
    license_reference: str = ""
    permission_verified: bool = False
    allowed_campaign_ids: list[int] = Field(default_factory=list)
    permission_notes: str = ""
    auto_transcribe: bool = True
    language_hint: Optional[str] = None


class SourcePermissionUpdateRequest(BaseModel):
    ownership_type: Optional[str] = None
    rights_holder: Optional[str] = None
    license_reference: Optional[str] = None
    permission_verified: Optional[bool] = None
    allowed_campaign_ids: Optional[list[int]] = None
    permission_notes: Optional[str] = None


class TranscribeRequest(BaseModel):
    force: bool = False
    async_job: bool = True
    language_hint: Optional[str] = None


class DetectMomentsRequest(BaseModel):
    campaign_id: Optional[int] = None
    min_duration_sec: Optional[int] = Field(default=None, ge=3, le=120)
    max_duration_sec: Optional[int] = Field(default=None, ge=5, le=180)
    max_candidates: int = Field(default=8, ge=1, le=25)
    use_gemini: bool = False
    async_job: bool = True


class EffectsProfileSchema(BaseModel):
    film_grain_style: Literal["none", "16mm", "35mm"] = "none"
    film_grain_intensity: float = Field(default=0.0, ge=0.0, le=1.0)
    halation_intensity: float = Field(default=0.0, ge=0.0, le=1.0)
    bloom_intensity: float = Field(default=0.0, ge=0.0, le=1.0)
    light_leak_intensity: float = Field(default=0.0, ge=0.0, le=1.0)
    film_burn_intensity: float = Field(default=0.0, ge=0.0, le=1.0)
    vignette_intensity: float = Field(default=0.0, ge=0.0, le=1.0)
    gate_weave_intensity: float = Field(default=0.0, ge=0.0, le=1.0)
    chromatic_aberration_intensity: float = Field(default=0.0, ge=0.0, le=1.0)
    exposure_ramp_intensity: float = Field(default=0.0, ge=0.0, le=1.0)
    motion_blur_intensity: float = Field(default=0.0, ge=0.0, le=1.0)
    fade_transition_sec: float = Field(default=0.0, ge=0.0, le=1.0)
    color_grade_preset: str = "none"
    color_lut_path: Optional[str] = None
    preserve_original_edit: bool = False


class TemplateCreateRequest(BaseModel):
    name: str
    description: str = ""
    preset_category: str = "podcast"
    framing_mode: str = "active_speaker"
    smoothing_alpha: float = Field(default=0.14, ge=0.02, le=0.8)
    punch_in_zoom: bool = True
    split_screen_enabled: bool = True
    remove_silence: bool = True
    min_silence_ms: int = Field(default=750, ge=300, le=3000)
    silence_threshold_db: float = Field(default=-38.0, ge=-60.0, le=-18.0)
    silence_pad_ms: int = Field(default=160, ge=50, le=500)
    subtitle_enabled: bool = True
    subtitle_style: str = "modern_podcast"
    subtitle_font_size: int = Field(default=56, ge=28, le=96)
    subtitle_primary_color: str = "#F8FAFC"
    subtitle_highlight_color: str = "#EAB308"
    subtitle_position_y_pct: float = Field(default=0.74, ge=0.2, le=0.9)
    max_words_per_line: int = Field(default=4, ge=1, le=8)
    font_family: str = "Inter"
    secondary_font_family: str = "Playfair Display"
    font_weight: int = Field(default=600, ge=300, le=800)
    letter_spacing: float = Field(default=0.0, ge=-2.0, le=12.0)
    line_spacing: float = Field(default=1.22, ge=0.95, le=1.8)
    subtitle_animation: str = "fade_rise"
    caption_auto_contrast: bool = True
    effects: dict[str, Any] = Field(default_factory=dict)
    hook_style_default: str = "animated_headline"
    hook_duration_default_sec: float = Field(default=2.6, ge=0.5, le=8.0)
    show_disclosure_overlay: bool = True
    disclosure_position: str = "top_left"
    brand_badge_text: Optional[str] = None
    loudnorm_enabled: bool = True
    is_default: bool = False


class TemplateUpdateRequest(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    preset_category: Optional[str] = None
    framing_mode: Optional[str] = None
    smoothing_alpha: Optional[float] = None
    punch_in_zoom: Optional[bool] = None
    split_screen_enabled: Optional[bool] = None
    remove_silence: Optional[bool] = None
    min_silence_ms: Optional[int] = None
    silence_threshold_db: Optional[float] = None
    silence_pad_ms: Optional[int] = None
    subtitle_enabled: Optional[bool] = None
    subtitle_style: Optional[str] = None
    subtitle_font_size: Optional[int] = None
    subtitle_primary_color: Optional[str] = None
    subtitle_highlight_color: Optional[str] = None
    subtitle_position_y_pct: Optional[float] = None
    max_words_per_line: Optional[int] = None
    font_family: Optional[str] = None
    secondary_font_family: Optional[str] = None
    font_weight: Optional[int] = Field(default=None, ge=300, le=800)
    letter_spacing: Optional[float] = Field(default=None, ge=-2.0, le=12.0)
    line_spacing: Optional[float] = Field(default=None, ge=0.95, le=1.8)
    subtitle_animation: Optional[str] = None
    caption_auto_contrast: Optional[bool] = None
    effects: Optional[dict[str, Any]] = None
    hook_style_default: Optional[str] = None
    hook_duration_default_sec: Optional[float] = Field(default=None, ge=0.5, le=8.0)
    show_disclosure_overlay: Optional[bool] = None
    disclosure_position: Optional[str] = None
    brand_badge_text: Optional[str] = None
    loudnorm_enabled: Optional[bool] = None
    is_default: Optional[bool] = None


class ClipCreateRequest(BaseModel):
    source_id: int
    moment_id: Optional[int] = None
    campaign_id: Optional[int] = None
    template_id: Optional[int] = None
    title: Optional[str] = None
    hook_text: Optional[str] = None
    hook_style: str = "animated_headline"
    hook_duration_sec: float = Field(default=2.6, ge=0.5, le=8.0)
    trim_start_sec: Optional[float] = None
    trim_end_sec: Optional[float] = None
    platform_target: Optional[str] = None
    render_quality: Literal["draft", "final"] = "final"
    broll_path: Optional[str] = None
    broll_start_sec: Optional[float] = Field(default=None, ge=0.0)
    broll_end_sec: Optional[float] = Field(default=None, ge=0.0)
    style_overrides: dict[str, Any] = Field(default_factory=dict)
    social_account_label: str = "primary_account"
    auto_render: bool = True


class CaptionWord(BaseModel):
    word: str = Field(min_length=1)
    start: float = Field(ge=0.0, allow_inf_nan=False)
    end: float = Field(gt=0.0, allow_inf_nan=False)

    @model_validator(mode="after")
    def valid_interval(self):
        if self.end <= self.start:
            raise ValueError("Caption end must follow its start.")
        return self


class ClipUpdateRequest(BaseModel):
    title: Optional[str] = None
    description: Optional[str] = None
    hashtags: Optional[list[str]] = None
    campaign_id: Optional[int] = None
    template_id: Optional[int] = None
    trim_start_sec: Optional[float] = None
    trim_end_sec: Optional[float] = None
    crop_mode: Optional[str] = None
    crop_x_bias: Optional[float] = Field(default=None, ge=-1.0, le=1.0)
    remove_silence: Optional[bool] = None
    disclosure_text_override: Optional[str] = None
    captions_override: Optional[list[CaptionWord]] = None
    creator_minutes_spent: Optional[float] = Field(default=None, ge=0.5)
    platform_target: Optional[str] = None
    render_quality: Optional[Literal["draft", "final"]] = None
    broll_path: Optional[str] = None
    broll_start_sec: Optional[float] = Field(default=None, ge=0.0)
    broll_end_sec: Optional[float] = Field(default=None, ge=0.0)
    hook_text: Optional[str] = None
    hook_style: Optional[str] = None
    hook_duration_sec: Optional[float] = Field(default=None, ge=0.0, le=8.0)
    style_overrides: Optional[dict[str, Any]] = None
    social_account_label: Optional[str] = None
    compliance_attestations: Optional[dict[str, bool]] = None
    review_notes: Optional[str] = None
    rejection_reason: Optional[str] = None


class ClipPreviewFrameRequest(BaseModel):
    time_sec: float = Field(default=0.8, ge=0.0)
    template_id: Optional[int] = None
    subtitle_style: Optional[str] = None
    subtitle_font_size: Optional[int] = Field(default=None, ge=28, le=96)
    subtitle_primary_color: Optional[str] = None
    subtitle_highlight_color: Optional[str] = None
    subtitle_position_y_pct: Optional[float] = Field(default=None, ge=0.2, le=0.9)
    font_family: Optional[str] = None
    secondary_font_family: Optional[str] = None
    font_weight: Optional[int] = Field(default=None, ge=300, le=800)
    letter_spacing: Optional[float] = Field(default=None, ge=-2.0, le=12.0)
    line_spacing: Optional[float] = Field(default=None, ge=0.95, le=1.8)
    subtitle_animation: Optional[str] = None
    hook_text: Optional[str] = None
    hook_style: Optional[str] = None
    hook_duration_sec: Optional[float] = Field(default=None, ge=0.0, le=8.0)
    effects: Optional[dict[str, Any]] = None
    preview_text: Optional[str] = None


class ClipApproveRequest(BaseModel):
    approved_by: str = "creator"
    review_notes: str = ""
    attestations: Optional[dict[str, bool]] = None


class ClipRejectRequest(BaseModel):
    review_notes: str = ""
    rejection_reason: str = ""


class ClipBatchRequest(BaseModel):
    clip_ids: list[int] = Field(min_length=1, max_length=50)
    action: Literal["render_final", "validate", "approve", "reject", "prepare_submissions", "apply_template"]
    template_id: Optional[int] = None
    approved_by: str = "creator"
    review_notes: str = ""
    rejection_reason: str = ""
    attestations: Optional[dict[str, bool]] = None


class AutopilotProduceRequest(BaseModel):
    campaign_id: Optional[int] = None
    source_id: Optional[int] = None
    file_path: Optional[str] = None
    source_url: Optional[str] = None
    permission_verified: bool = False
    rights_holder: str = ""
    license_reference: str = ""
    language_hint: Optional[str] = None
    template_id: Optional[int] = None
    top_n: int = Field(default=3, ge=1, le=8)
    preview_quality: Literal["draft", "final"] = "draft"
    use_gemini: bool = False
    social_account_label: str = "primary_account"
    async_job: bool = True


class DistributionCreateRequest(BaseModel):
    clip_id: int
    platform: Literal["youtube_shorts", "tiktok", "instagram_reels", "manual_export"]
    mode: Literal["official_api", "manual_export"] = "manual_export"
    scheduled_for: Optional[datetime] = None
    privacy_status: Literal["public", "unlisted", "private"] = "public"
    public_video_url: Optional[str] = None


class DistributionRecordUrlRequest(BaseModel):
    published_url: str


class SubmissionUpsertRequest(BaseModel):
    clip_id: Optional[int] = None
    campaign_id: Optional[int] = None
    published_url: Optional[str] = None
    status: Optional[str] = None
    external_submission_id: Optional[str] = None
    submission_notes: Optional[str] = None
    rejection_reason: Optional[str] = None
    checklist: Optional[list[dict[str, Any]]] = None


class PerformanceRecordRequest(BaseModel):
    clip_id: int
    platform: str = "youtube_shorts"
    raw_views: int = Field(ge=0)
    eligible_views: int = Field(ge=0)
    likes: int = Field(default=0, ge=0)
    comments: int = Field(default=0, ge=0)
    shares: int = Field(default=0, ge=0)
    avg_watch_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    avg_watch_duration_sec: float = Field(default=0.0, ge=0.0)
    social_account_label: str = "primary_account"
    source_method: str = "manual"
    notes: str = ""
    creator_hours_override: Optional[float] = Field(default=None, gt=0.0)


class EarningsUpdateRequest(BaseModel):
    approved_usd: Optional[float] = Field(default=None, ge=0.0)
    paid_usd: Optional[float] = Field(default=None, ge=0.0)
    payout_status: Optional[str] = None
    creator_hours_spent: Optional[float] = Field(default=None, gt=0.0)
    notes: Optional[str] = None


class NLCommandRequest(BaseModel):
    instruction: str = Field(min_length=1, max_length=400)
    apply: bool = False


class ReferenceAnalyzeRequest(BaseModel):
    source_id: Optional[int] = None
    file_path: Optional[str] = None
    save_as_template_name: Optional[str] = Field(default=None, max_length=100)


class SecretSetRequest(BaseModel):
    value: str = Field(min_length=1)


class RuntimeSettingsUpdateRequest(BaseModel):
    user_country: Optional[str] = Field(default=None, min_length=2, max_length=8)
    creator_country: Optional[str] = Field(default=None, min_length=2, max_length=8)
    audience_country: Optional[str] = Field(default=None, min_length=2, max_length=16)
    hardware_profile: Optional[Literal["auto", "apple_silicon", "nvidia", "cpu"]] = None
    whisper_model: Optional[str] = None
    transcription_language: Optional[str] = Field(default=None, min_length=2, max_length=16)
    allow_paid_gemini: Optional[bool] = None
    gemini_model: Optional[str] = None
    daily_api_spend_limit_usd: Optional[float] = Field(default=None, ge=0.0, le=100.0)
    max_gemini_calls_per_source: Optional[int] = Field(default=None, ge=1, le=50)
    cache_max_gb: Optional[float] = Field(default=None, gt=0.0, le=500.0)
