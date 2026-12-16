from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from clipflow.db.database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Campaign(Base):
    __tablename__ = "campaigns"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    external_id: Mapped[Optional[str]] = mapped_column(String(255), unique=True, nullable=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    brand_name: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    source_type: Mapped[str] = mapped_column(String(32), default="manual", nullable=False)
    campaign_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    platform: Mapped[str] = mapped_column(String(32), default="multi", nullable=False)

    # Financial structure
    marketplace_name: Mapped[str] = mapped_column(String(64), default="manual", nullable=False)
    content_category: Mapped[str] = mapped_column(String(32), default="podcast", nullable=False)
    advertised_cpm_usd: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    cpm_usd: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    fixed_pay_usd: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    total_budget_usd: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    remaining_budget_usd: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    payout_cap_usd: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    max_payout_per_clip_usd: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    min_views_for_payout: Mapped[int] = mapped_column(Integer, default=1000, nullable=False)
    platform_fee_pct: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)

    # Eligibility, requirements & Geo
    eligibility_requirements: Mapped[str] = mapped_column(Text, default="", nullable=False)
    social_account_requirements: Mapped[str] = mapped_column(Text, default="", nullable=False)
    approved_source_urls_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    payout_approval_requirements: Mapped[str] = mapped_column(Text, default="", nullable=False)
    allowed_countries_json: Mapped[str] = mapped_column(Text, default='["GLOBAL"]', nullable=False)
    restricted_countries_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    creator_allowed_countries_json: Mapped[str] = mapped_column(Text, default='["GLOBAL"]', nullable=False)
    creator_restricted_countries_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    audience_allowed_countries_json: Mapped[str] = mapped_column(Text, default='["GLOBAL"]', nullable=False)
    audience_restricted_countries_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    unverified_fields_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)

    # Footage & Editing rules
    min_clip_duration_sec: Mapped[int] = mapped_column(Integer, default=20, nullable=False)
    max_clip_duration_sec: Mapped[int] = mapped_column(Integer, default=60, nullable=False)
    aspect_ratio: Mapped[str] = mapped_column(String(16), default="9:16", nullable=False)
    disclosure_required: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    disclosure_text: Mapped[str] = mapped_column(String(128), default="Paid Partnership • #ad", nullable=False)
    required_hashtags_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    required_mentions_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    watermark_allowed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    overlay_logo_allowed: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    music_policy: Mapped[str] = mapped_column(String(64), default="original_only", nullable=False)
    forbidden_words_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    footage_rules: Mapped[str] = mapped_column(Text, default="", nullable=False)
    editing_rules: Mapped[str] = mapped_column(Text, default="", nullable=False)
    raw_metadata_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)

    # Ranking inputs & lifecycle
    estimated_avg_views_per_clip: Mapped[int] = mapped_column(Integer, default=5000, nullable=False)
    estimated_minutes_per_clip: Mapped[float] = mapped_column(Float, default=15.0, nullable=False)
    approval_probability: Mapped[float] = mapped_column(Float, default=1.0, nullable=False)
    production_difficulty: Mapped[str] = mapped_column(String(16), default="medium", nullable=False)
    starts_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    submission_deadline: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    last_verified_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="active", nullable=False)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


class SourceMedia(Base):
    __tablename__ = "sources"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    source_type: Mapped[str] = mapped_column(String(32), default="local_file", nullable=False)
    original_path: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    managed_path: Mapped[str] = mapped_column(Text, nullable=False)
    source_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    file_sha256: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    file_size_bytes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    duration_sec: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    width: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    height: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    fps: Mapped[float] = mapped_column(Float, default=30.0, nullable=False)
    video_codec: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    audio_codec: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    has_audio: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    color_space: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    color_transfer: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    color_primaries: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    pix_fmt: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    is_hdr: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    language_hint: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    container_language_hint: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)

    # Ownership and usage permission ledger
    ownership_type: Mapped[str] = mapped_column(String(64), default="campaign_asset", nullable=False)
    rights_holder: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    license_reference: Mapped[str] = mapped_column(Text, default="", nullable=False)
    permission_verified: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    allowed_campaign_ids_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    permission_notes: Mapped[str] = mapped_column(Text, default="", nullable=False)

    # Cached derived artifacts
    audio_wav_path: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    transcript_cache_path: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    scene_cache_path: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    transcription_status: Mapped[str] = mapped_column(String(32), default="pending", nullable=False)
    whisper_model_used: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    language: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    transcription_reliability: Mapped[str] = mapped_column(String(32), default="unknown", nullable=False)
    transcription_diagnostics_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)

    segments: Mapped[list["TranscriptSegment"]] = relationship(
        back_populates="source", cascade="all, delete-orphan", order_by="TranscriptSegment.segment_index"
    )


class TranscriptSegment(Base):
    __tablename__ = "transcript_segments"
    __table_args__ = (UniqueConstraint("source_id", "segment_index", name="uq_source_segment"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"), index=True, nullable=False)
    segment_index: Mapped[int] = mapped_column(Integer, nullable=False)
    start_sec: Mapped[float] = mapped_column(Float, nullable=False)
    end_sec: Mapped[float] = mapped_column(Float, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    words_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)

    source: Mapped[SourceMedia] = relationship(back_populates="segments")


class MomentCandidate(Base):
    __tablename__ = "moment_candidates"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"), index=True, nullable=False)
    campaign_id: Mapped[Optional[int]] = mapped_column(ForeignKey("campaigns.id", ondelete="SET NULL"), nullable=True)

    start_sec: Mapped[float] = mapped_column(Float, nullable=False)
    end_sec: Mapped[float] = mapped_column(Float, nullable=False)
    duration_sec: Mapped[float] = mapped_column(Float, nullable=False)

    category: Mapped[str] = mapped_column(String(64), default="hook", nullable=False)
    hook_line: Mapped[str] = mapped_column(Text, default="", nullable=False)
    suggested_title: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    suggested_description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    why_it_works: Mapped[str] = mapped_column(Text, default="", nullable=False)
    verbatim_transcript: Mapped[str] = mapped_column(Text, default="", nullable=False)

    standalone_score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    retention_score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    campaign_relevance_score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    composite_score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)

    analysis_method: Mapped[str] = mapped_column(String(64), default="local_heuristic", nullable=False)
    grounding_verified: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    scene_boundaries_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="candidate", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class EditingTemplate(Base):
    __tablename__ = "editing_templates"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    preset_category: Mapped[str] = mapped_column(String(32), default="podcast", nullable=False)
    aspect_ratio: Mapped[str] = mapped_column(String(16), default="9:16", nullable=False)
    target_width: Mapped[int] = mapped_column(Integer, default=1080, nullable=False)
    target_height: Mapped[int] = mapped_column(Integer, default=1920, nullable=False)

    framing_mode: Mapped[str] = mapped_column(String(32), default="active_speaker", nullable=False)
    smoothing_alpha: Mapped[float] = mapped_column(Float, default=0.14, nullable=False)
    punch_in_zoom: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    split_screen_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    remove_silence: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    min_silence_ms: Mapped[int] = mapped_column(Integer, default=750, nullable=False)
    silence_threshold_db: Mapped[float] = mapped_column(Float, default=-38.0, nullable=False)
    silence_pad_ms: Mapped[int] = mapped_column(Integer, default=160, nullable=False)

    subtitle_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    subtitle_style: Mapped[str] = mapped_column(String(32), default="modern_podcast", nullable=False)
    subtitle_font_size: Mapped[int] = mapped_column(Integer, default=56, nullable=False)
    subtitle_primary_color: Mapped[str] = mapped_column(String(16), default="#F8FAFC", nullable=False)
    subtitle_highlight_color: Mapped[str] = mapped_column(String(16), default="#EAB308", nullable=False)
    subtitle_position_y_pct: Mapped[float] = mapped_column(Float, default=0.74, nullable=False)
    max_words_per_line: Mapped[int] = mapped_column(Integer, default=4, nullable=False)

    font_family: Mapped[str] = mapped_column(String(64), default="Inter", nullable=False)
    secondary_font_family: Mapped[str] = mapped_column(String(64), default="Playfair Display", nullable=False)
    font_weight: Mapped[int] = mapped_column(Integer, default=600, nullable=False)
    letter_spacing: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    line_spacing: Mapped[float] = mapped_column(Float, default=1.22, nullable=False)
    subtitle_animation: Mapped[str] = mapped_column(String(32), default="fade_rise", nullable=False)
    caption_auto_contrast: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    effects_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    hook_style_default: Mapped[str] = mapped_column(String(32), default="animated_headline", nullable=False)
    hook_duration_default_sec: Mapped[float] = mapped_column(Float, default=2.6, nullable=False)

    show_disclosure_overlay: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    disclosure_position: Mapped[str] = mapped_column(String(32), default="top_left", nullable=False)
    brand_badge_text: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    loudnorm_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class Clip(Base):
    __tablename__ = "clips"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"), index=True, nullable=False)
    campaign_id: Mapped[Optional[int]] = mapped_column(ForeignKey("campaigns.id", ondelete="SET NULL"), nullable=True)
    moment_id: Mapped[Optional[int]] = mapped_column(ForeignKey("moment_candidates.id", ondelete="SET NULL"), nullable=True)
    template_id: Mapped[Optional[int]] = mapped_column(ForeignKey("editing_templates.id", ondelete="SET NULL"), nullable=True)

    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    hashtags_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)

    trim_start_sec: Mapped[float] = mapped_column(Float, nullable=False)
    trim_end_sec: Mapped[float] = mapped_column(Float, nullable=False)
    crop_mode: Mapped[str] = mapped_column(String(32), default="auto_active_speaker", nullable=False)
    crop_x_bias: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    remove_silence: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    disclosure_text_override: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    captions_override_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    creator_minutes_spent: Mapped[float] = mapped_column(Float, default=10.0, nullable=False)

    render_status: Mapped[str] = mapped_column(String(32), default="draft", nullable=False)
    render_quality: Mapped[str] = mapped_column(String(16), default="final", nullable=False)
    output_video_path: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    thumbnail_path: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    broll_path: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    broll_start_sec: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    broll_end_sec: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    hook_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    hook_style: Mapped[str] = mapped_column(String(32), default="animated_headline", nullable=False)
    hook_duration_sec: Mapped[float] = mapped_column(Float, default=2.6, nullable=False)
    style_overrides_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    rendered_duration_sec: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    rendered_width: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    rendered_height: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    encoder_used: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    render_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    processing_time_sec: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    social_account_label: Mapped[str] = mapped_column(String(128), default="primary_account", nullable=False)
    rejection_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    compliance_status: Mapped[str] = mapped_column(String(32), default="unchecked", nullable=False)
    compliance_results_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    compliance_attestations_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    platform_target: Mapped[str] = mapped_column(String(32), default="universal_vertical", nullable=False)
    review_status: Mapped[str] = mapped_column(String(32), default="pending_review", nullable=False)
    approved_by: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    approved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    review_notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    expected_payout_snapshot_usd: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


class DistributionJob(Base):
    __tablename__ = "distribution_jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    clip_id: Mapped[int] = mapped_column(ForeignKey("clips.id", ondelete="CASCADE"), index=True, nullable=False)
    campaign_id: Mapped[Optional[int]] = mapped_column(ForeignKey("campaigns.id", ondelete="SET NULL"), nullable=True)
    platform: Mapped[str] = mapped_column(String(32), nullable=False)
    mode: Mapped[str] = mapped_column(String(32), default="manual_export", nullable=False)
    scheduled_for: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="scheduled", nullable=False)

    published_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    external_post_id: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    export_bundle_path: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    public_video_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    privacy_status: Mapped[str] = mapped_column(String(32), default="public", nullable=False)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    published_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


class CampaignSubmission(Base):
    __tablename__ = "campaign_submissions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    clip_id: Mapped[int] = mapped_column(ForeignKey("clips.id", ondelete="CASCADE"), index=True, nullable=False)
    campaign_id: Mapped[int] = mapped_column(ForeignKey("campaigns.id", ondelete="CASCADE"), index=True, nullable=False)
    distribution_job_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("distribution_jobs.id", ondelete="SET NULL"), nullable=True
    )

    published_url: Mapped[str] = mapped_column(Text, default="", nullable=False)
    submission_portal_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    checklist_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="pending_manual_submit", nullable=False)
    external_submission_id: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    submission_notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    rejection_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    submitted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


class PerformanceMetric(Base):
    __tablename__ = "performance_metrics"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    clip_id: Mapped[int] = mapped_column(ForeignKey("clips.id", ondelete="CASCADE"), index=True, nullable=False)
    campaign_id: Mapped[Optional[int]] = mapped_column(ForeignKey("campaigns.id", ondelete="SET NULL"), nullable=True)
    distribution_job_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("distribution_jobs.id", ondelete="SET NULL"), nullable=True
    )
    platform: Mapped[str] = mapped_column(String(32), nullable=False)
    raw_views: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    eligible_views: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    likes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    comments: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    shares: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    avg_watch_pct: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    avg_watch_duration_sec: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    social_account_label: Mapped[str] = mapped_column(String(128), default="primary_account", nullable=False)
    source_method: Mapped[str] = mapped_column(String(32), default="manual", nullable=False)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class EarningsEntry(Base):
    __tablename__ = "earnings_entries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    clip_id: Mapped[int] = mapped_column(ForeignKey("clips.id", ondelete="CASCADE"), index=True, nullable=False)
    campaign_id: Mapped[Optional[int]] = mapped_column(ForeignKey("campaigns.id", ondelete="SET NULL"), nullable=True)
    raw_views_snapshot: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    eligible_views_snapshot: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    gross_estimated_usd: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    platform_fee_usd: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    cap_deduction_usd: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    net_estimated_usd: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    approved_usd: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    paid_usd: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    expected_usd_at_approval: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    creator_hours_spent: Mapped[float] = mapped_column(Float, default=0.2, nullable=False)

    payout_status: Mapped[str] = mapped_column(String(32), default="estimated", nullable=False)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


class BackgroundJob(Base):
    __tablename__ = "jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_type: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    target_type: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    target_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    payload_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)

    status: Mapped[str] = mapped_column(String(32), default="queued", index=True, nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    retry_after: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    progress_pct: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    stage: Mapped[str] = mapped_column(String(128), default="queued", nullable=False)
    result_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    error_traceback: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


class ApiUsageLog(Base):
    __tablename__ = "api_usage_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    provider: Mapped[str] = mapped_column(String(32), default="gemini", nullable=False)
    model: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    operation: Mapped[str] = mapped_column(String(64), default="moment_detection", nullable=False)
    source_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    estimated_cost_usd: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    cached: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
