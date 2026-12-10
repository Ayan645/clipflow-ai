from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
import logging
from typing import Any

import httpx
from sqlalchemy import func, select

from clipflow.core.secrets import SecretStore
from clipflow.db.database import DatabaseManager
from clipflow.db.models import (
    ApiUsageLog,
    Campaign,
    CampaignSubmission,
    Clip,
    DistributionJob,
    EarningsEntry,
    EditingTemplate,
    MomentCandidate,
    PerformanceMetric,
)

logger = logging.getLogger("clipflow.analytics")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def compute_payout_breakdown(
    *,
    eligible_views: int,
    cpm_usd: float,
    min_views_for_payout: int,
    platform_fee_pct: float,
    max_payout_per_clip_usd: float | None,
    payout_cap_usd: float | None,
    fixed_pay_usd: float = 0.0,
) -> dict[str, Any]:
    """Deterministic campaign payout calculation respecting minimums, caps, and fees."""
    ev = max(0, int(eligible_views))
    views_gross = ev / 1000 * max(0.0, cpm_usd) if ev >= min_views_for_payout else 0.0
    uncapped = max(0.0, fixed_pay_usd) + views_gross
    capped = uncapped
    if max_payout_per_clip_usd is not None:
        capped = min(capped, float(max_payout_per_clip_usd))
    if payout_cap_usd is not None:
        capped = min(capped, float(payout_cap_usd))

    cap_deduction = max(0.0, uncapped - capped)
    fee = capped * (max(0.0, float(platform_fee_pct)) / 100.0)
    net = max(0.0, capped - fee)
    return {
        "uncapped_gross_usd": round(uncapped, 4),
        "capped_gross_usd": round(capped, 4),
        "cap_deduction_usd": round(cap_deduction, 4),
        "platform_fee_usd": round(fee, 4),
        "net_estimated_usd": round(net, 4),
        "eligible_for_payout": capped > 0,
    }


class AnalyticsService:
    """Module 7: Views separation (raw vs eligible), earnings stages, fees/caps, and $/hr analytics."""

    def __init__(self, db: DatabaseManager, secrets: SecretStore) -> None:
        self.db = db
        self.secrets = secrets

    def record_performance(
        self,
        *,
        clip_id: int,
        platform: str,
        raw_views: int,
        eligible_views: int,
        likes: int = 0,
        comments: int = 0,
        shares: int = 0,
        avg_watch_pct: float = 0.0,
        avg_watch_duration_sec: float = 0.0,
        social_account_label: str = "primary_account",
        source_method: str = "manual",
        notes: str = "",
        distribution_job_id: int | None = None,
        creator_hours_override: float | None = None,
    ) -> dict[str, Any]:
        if raw_views < 0 or eligible_views < 0:
            raise ValueError("Views cannot be negative.")
        if eligible_views > raw_views:
            raise ValueError("eligible_views cannot exceed raw_views.")

        with self.db.session(immediate=True) as session:
            clip = session.get(Clip, clip_id)
            if not clip:
                raise KeyError(f"Clip {clip_id} not found.")
            campaign = session.get(Campaign, clip.campaign_id) if clip.campaign_id else None
            eff_account = (social_account_label or getattr(clip, "social_account_label", None) or "primary_account").strip() or "primary_account"
            if social_account_label and social_account_label != "primary_account":
                clip.social_account_label = eff_account

            metric = PerformanceMetric(
                clip_id=clip_id,
                campaign_id=clip.campaign_id,
                distribution_job_id=distribution_job_id,
                platform=platform,
                raw_views=int(raw_views),
                eligible_views=int(eligible_views),
                likes=int(likes),
                comments=int(comments),
                shares=int(shares),
                avg_watch_pct=float(avg_watch_pct),
                avg_watch_duration_sec=float(avg_watch_duration_sec),
                social_account_label=eff_account,
                source_method=source_method,
                notes=notes,
            )
            session.add(metric)
            session.flush()

            # Each manual/API reading is cumulative for one platform.
            latest_ids = select(func.max(PerformanceMetric.id)).where(
                PerformanceMetric.clip_id == clip_id,
            ).group_by(PerformanceMetric.platform)
            total_raw, total_eligible = session.execute(
                select(func.sum(PerformanceMetric.raw_views), func.sum(PerformanceMetric.eligible_views))
                .where(PerformanceMetric.id.in_(latest_ids))
            ).one()
            # Upsert latest EarningsEntry for this clip
            entry = session.scalar(select(EarningsEntry).where(EarningsEntry.clip_id == clip_id))
            hours = float(creator_hours_override) if creator_hours_override is not None else max(
                0.05, float(clip.creator_minutes_spent or 10.0) / 60.0
            )
            if campaign is not None:
                calc = compute_payout_breakdown(
                    eligible_views=total_eligible,
                    cpm_usd=campaign.cpm_usd,
                    fixed_pay_usd=campaign.fixed_pay_usd,
                    min_views_for_payout=campaign.min_views_for_payout,
                    platform_fee_pct=campaign.platform_fee_pct,
                    max_payout_per_clip_usd=campaign.max_payout_per_clip_usd,
                    payout_cap_usd=campaign.payout_cap_usd,
                )
            else:
                calc = {
                    "capped_gross_usd": 0.0,
                    "cap_deduction_usd": 0.0,
                    "platform_fee_usd": 0.0,
                    "net_estimated_usd": 0.0,
                    "eligible_for_payout": False,
                }

            if entry is None:
                entry = EarningsEntry(
                    clip_id=clip_id,
                    campaign_id=clip.campaign_id,
                    expected_usd_at_approval=float(clip.expected_payout_snapshot_usd or 0.0),
                    creator_hours_spent=round(hours, 4),
                )
                session.add(entry)

            entry.raw_views_snapshot = int(total_raw)
            entry.eligible_views_snapshot = int(total_eligible)
            entry.gross_estimated_usd = float(calc["capped_gross_usd"])
            entry.platform_fee_usd = float(calc["platform_fee_usd"])
            entry.cap_deduction_usd = float(calc["cap_deduction_usd"])
            entry.net_estimated_usd = float(calc["net_estimated_usd"])
            entry.expected_usd_at_approval = float(clip.expected_payout_snapshot_usd or entry.expected_usd_at_approval)
            if creator_hours_override is not None:
                entry.creator_hours_spent = round(hours, 4)
            if entry.payout_status not in ("approved", "paid"):
                entry.payout_status = "estimated" if calc["eligible_for_payout"] else "ineligible"
            session.flush()

            return {
                "metric_id": metric.id,
                "clip_id": clip_id,
                "raw_views": metric.raw_views,
                "eligible_views": metric.eligible_views,
                "earnings": self._serialize_earning(entry),
            }

    def update_earnings_payout(
        self,
        clip_id: int,
        *,
        approved_usd: float | None = None,
        paid_usd: float | None = None,
        payout_status: str | None = None,
        creator_hours_spent: float | None = None,
        notes: str | None = None,
    ) -> dict[str, Any]:
        with self.db.session(immediate=True) as session:
            clip = session.get(Clip, clip_id)
            if not clip:
                raise KeyError(f"Clip {clip_id} not found.")
            entry = session.scalar(select(EarningsEntry).where(EarningsEntry.clip_id == clip_id))
            if entry is None:
                entry = EarningsEntry(
                    clip_id=clip_id,
                    campaign_id=clip.campaign_id,
                    expected_usd_at_approval=float(clip.expected_payout_snapshot_usd or 0.0),
                    creator_hours_spent=round(max(0.05, float(clip.creator_minutes_spent or 10.0) / 60.0), 4),
                )
                session.add(entry)

            if approved_usd is not None:
                entry.approved_usd = max(0.0, float(approved_usd))
            if paid_usd is not None:
                entry.paid_usd = max(0.0, float(paid_usd))
            if payout_status is not None:
                entry.payout_status = payout_status
            elif paid_usd is not None and paid_usd > 0:
                entry.payout_status = "paid"
            elif approved_usd is not None and approved_usd > 0:
                entry.payout_status = "approved"
            if creator_hours_spent is not None:
                entry.creator_hours_spent = max(0.02, float(creator_hours_spent))
            if notes is not None:
                entry.notes = notes
            session.flush()
            session.refresh(entry)
            return self._serialize_earning(entry)

    def sync_youtube_stats(self, clip_id: int) -> dict[str, Any]:
        token = self.secrets.get_secret("youtube_oauth_access_token")
        if not token:
            raise RuntimeError("YouTube OAuth access token not configured in Vault.")
        with self.db.session() as session:
            job = session.scalar(
                select(DistributionJob).where(
                    DistributionJob.clip_id == clip_id,
                    DistributionJob.platform == "youtube_shorts",
                    DistributionJob.external_post_id.is_not(None),
                )
            )
            if not job or not job.external_post_id:
                raise ValueError("No published YouTube Shorts external_post_id found for this clip.")
            video_id = job.external_post_id
            dist_id = job.id

        with httpx.Client(timeout=15.0) as client:
            resp = client.get(
                "https://www.googleapis.com/youtube/v3/videos",
                params={"part": "statistics", "id": video_id},
                headers={"Authorization": f"Bearer {token}"},
            )
            resp.raise_for_status()
            items = resp.json().get("items") or []
            if not items:
                raise RuntimeError(f"YouTube video {video_id} not found or inaccessible.")
            stats = items[0].get("statistics") or {}

        raw_views = int(stats.get("viewCount") or 0)
        likes = int(stats.get("likeCount") or 0)
        comments = int(stats.get("commentCount") or 0)
        # Keep existing eligible_views ratio if previously set, else 0 until campaign verifies eligibility
        with self.db.session() as session:
            prev = session.scalar(
                select(PerformanceMetric).where(PerformanceMetric.clip_id == clip_id, PerformanceMetric.platform == "youtube_shorts").order_by(PerformanceMetric.id.desc()).limit(1)
            )
            prev_eligible = prev.eligible_views if prev else 0
        eligible_views = min(raw_views, prev_eligible)

        return self.record_performance(
            clip_id=clip_id,
            platform="youtube_shorts",
            raw_views=raw_views,
            eligible_views=eligible_views,
            likes=likes,
            comments=comments,
            source_method="youtube_api",
            distribution_job_id=dist_id,
            notes="Synced real viewCount from YouTube Data API v3; update eligible_views once campaign verifies.",
        )

    @staticmethod
    def _serialize_earning(e: EarningsEntry) -> dict[str, Any]:
        realized = e.paid_usd
        variance = round(realized - e.expected_usd_at_approval, 2)
        return {
            "id": e.id,
            "clip_id": e.clip_id,
            "campaign_id": e.campaign_id,
            "raw_views_snapshot": e.raw_views_snapshot,
            "eligible_views_snapshot": e.eligible_views_snapshot,
            "gross_estimated_usd": round(e.gross_estimated_usd, 2),
            "platform_fee_usd": round(e.platform_fee_usd, 2),
            "cap_deduction_usd": round(e.cap_deduction_usd, 2),
            "net_estimated_usd": round(e.net_estimated_usd, 2),
            "approved_usd": round(e.approved_usd, 2),
            "paid_usd": round(e.paid_usd, 2),
            "expected_usd_at_approval": round(e.expected_usd_at_approval, 2),
            "expected_vs_actual_delta_usd": variance,
            "creator_hours_spent": round(e.creator_hours_spent, 3),
            "payout_status": e.payout_status,
            "notes": e.notes,
            "updated_at": e.updated_at.isoformat(),
        }

    def get_summary(self) -> dict[str, Any]:
        with self.db.session() as session:
            clips = {c.id: c for c in session.scalars(select(Clip)).all()}
            campaigns = {c.id: c for c in session.scalars(select(Campaign)).all()}
            templates = {t.id: t for t in session.scalars(select(EditingTemplate)).all()}
            moments = {m.id: m for m in session.scalars(select(MomentCandidate)).all()}
            entries = session.scalars(select(EarningsEntry)).all()
            metrics = session.scalars(select(PerformanceMetric).order_by(PerformanceMetric.recorded_at.desc()).limit(100)).all()
            submissions = session.scalars(select(CampaignSubmission)).all()
            api_spend_total = float(
                session.scalar(select(func.coalesce(func.sum(ApiUsageLog.estimated_cost_usd), 0.0))) or 0.0
            )

        total_raw = sum(e.raw_views_snapshot for e in entries)
        total_eligible = sum(e.eligible_views_snapshot for e in entries)
        total_est_net = sum(e.net_estimated_usd for e in entries)
        total_approved = sum(e.approved_usd for e in entries)
        total_paid = sum(e.paid_usd for e in entries)
        total_fees = sum(e.platform_fee_usd for e in entries)
        total_cap_deductions = sum(e.cap_deduction_usd for e in entries)
        total_expected = sum(e.expected_usd_at_approval for e in entries)
        total_hours = sum(e.creator_hours_spent for e in entries)
        total_processing_sec = sum(float(getattr(c, "processing_time_sec", 0.0) or 0.0) for c in clips.values())

        tracked_ids = {entry.clip_id for entry in entries}
        total_hours += sum(c.creator_minutes_spent / 60.0 for c in clips.values() if c.id not in tracked_ids)
        realized_total = total_paid
        net_after_api = round(realized_total - api_spend_total, 4)
        clip_count = len(clips)

        watch_pcts = [float(m.avg_watch_pct) for m in metrics if m.avg_watch_pct > 0]
        watch_durs = [float(getattr(m, "avg_watch_duration_sec", 0.0) or 0.0) for m in metrics if getattr(m, "avg_watch_duration_sec", 0.0) > 0]

        approved_subs = sum(1 for s in submissions if s.status in {"approved", "paid"})
        rejected_subs = sum(1 for s in submissions if s.status == "rejected")
        decided_subs = approved_subs + rejected_subs
        rej_counts: dict[str, int] = defaultdict(int)
        for s in submissions:
            if s.status == "rejected":
                reason = (getattr(s, "rejection_reason", None) or s.submission_notes or "Unspecified campaign rejection").strip()
                rej_counts[reason] += 1
        for c in clips.values():
            if c.review_status == "rejected":
                reason = (getattr(c, "rejection_reason", None) or c.review_notes or "Internal QA rejection").strip()
                rej_counts[reason] += 1

        acct_agg: dict[str, dict[str, Any]] = defaultdict(
            lambda: {"account_label": "primary_account", "clips": 0, "raw_views": 0, "eligible_views": 0, "paid_usd": 0.0, "estimated_net_usd": 0.0, "hours": 0.0}
        )

        camp_agg: dict[int, dict[str, Any]] = defaultdict(
            lambda: {
                "campaign_id": 0,
                "campaign_title": "Unassigned",
                "platform": "multi",
                "clips": 0,
                "raw_views": 0,
                "eligible_views": 0,
                "estimated_net_usd": 0.0,
                "approved_usd": 0.0,
                "paid_usd": 0.0,
                "expected_usd": 0.0,
                "hours": 0.0,
            }
        )
        fmt_agg: dict[str, dict[str, Any]] = defaultdict(
            lambda: {"format_name": "", "clips": 0, "eligible_views": 0, "net_value_usd": 0.0, "hours": 0.0}
        )
        cat_agg: dict[str, dict[str, Any]] = defaultdict(
            lambda: {"category": "", "clips": 0, "eligible_views": 0, "net_value_usd": 0.0, "hours": 0.0}
        )

        for e in entries:
            clip = clips.get(e.clip_id)
            cid = e.campaign_id or 0
            c_obj = campaigns.get(cid)
            bucket = camp_agg[cid]
            bucket["campaign_id"] = cid
            bucket["campaign_title"] = c_obj.title if c_obj else "Standalone / Unassigned"
            bucket["platform"] = c_obj.platform if c_obj else "multi"
            bucket["clips"] += 1
            bucket["raw_views"] += e.raw_views_snapshot
            bucket["eligible_views"] += e.eligible_views_snapshot
            bucket["estimated_net_usd"] += e.net_estimated_usd
            bucket["approved_usd"] += e.approved_usd
            bucket["paid_usd"] += e.paid_usd
            bucket["expected_usd"] += e.expected_usd_at_approval
            bucket["hours"] += e.creator_hours_spent

            paid = e.paid_usd

            tpl_name = "Custom / Default"
            if clip and clip.template_id and clip.template_id in templates:
                tpl_name = templates[clip.template_id].name
            fb = fmt_agg[tpl_name]
            fb["format_name"] = tpl_name
            fb["clips"] += 1
            fb["eligible_views"] += e.eligible_views_snapshot
            fb["net_value_usd"] += paid
            fb["hours"] += e.creator_hours_spent

            cat_name = "manual_clip"
            if clip and clip.moment_id and clip.moment_id in moments:
                cat_name = moments[clip.moment_id].category
            cb = cat_agg[cat_name]
            cb["category"] = cat_name
            cb["clips"] += 1
            cb["eligible_views"] += e.eligible_views_snapshot
            cb["net_value_usd"] += paid
            cb["hours"] += e.creator_hours_spent

            acct_name = (getattr(clip, "social_account_label", None) or "primary_account") if clip else "primary_account"
            ab = acct_agg[acct_name]
            ab["account_label"] = acct_name
            ab["clips"] += 1
            ab["raw_views"] += e.raw_views_snapshot
            ab["eligible_views"] += e.eligible_views_snapshot
            ab["paid_usd"] += paid
            ab["estimated_net_usd"] += e.net_estimated_usd
            ab["hours"] += e.creator_hours_spent

        by_campaign = []
        for b in camp_agg.values():
            realized_c = b["paid_usd"]
            hrs = max(0.05, b["hours"])
            by_campaign.append({
                **b,
                "estimated_net_usd": round(b["estimated_net_usd"], 2),
                "approved_usd": round(b["approved_usd"], 2),
                "paid_usd": round(b["paid_usd"], 2),
                "expected_usd": round(b["expected_usd"], 2),
                "expected_vs_actual_usd": round(realized_c - b["expected_usd"], 2),
                "net_revenue_per_clip_usd": round(realized_c / max(1, b["clips"]), 2),
                "net_revenue_per_hour_usd": round(realized_c / hrs, 2),
                "hours": round(b["hours"], 2),
            })
        by_campaign.sort(key=lambda x: x["net_revenue_per_hour_usd"], reverse=True)

        by_format = [
            {
                **fb,
                "net_value_usd": round(fb["net_value_usd"], 2),
                "hours": round(fb["hours"], 2),
                "net_revenue_per_hour_usd": round(fb["net_value_usd"] / max(0.05, fb["hours"]), 2),
            }
            for fb in fmt_agg.values()
        ]
        by_format.sort(key=lambda x: x["net_revenue_per_hour_usd"], reverse=True)

        by_category = [
            {
                **cb,
                "net_value_usd": round(cb["net_value_usd"], 2),
                "hours": round(cb["hours"], 2),
                "net_revenue_per_hour_usd": round(cb["net_value_usd"] / max(0.05, cb["hours"]), 2),
            }
            for cb in cat_agg.values()
        ]
        by_category.sort(key=lambda x: x["net_revenue_per_hour_usd"], reverse=True)

        by_account = [
            {
                **ab,
                "paid_usd": round(ab["paid_usd"], 2),
                "estimated_net_usd": round(ab["estimated_net_usd"], 2),
                "hours": round(ab["hours"], 2),
                "net_revenue_per_hour_usd": round(ab["paid_usd"] / max(0.05, ab["hours"]), 2),
            }
            for ab in acct_agg.values()
        ]
        by_account.sort(key=lambda x: x["net_revenue_per_hour_usd"], reverse=True)

        submitted_clip_ids = {
            s.clip_id for s in submissions if s.status in {"pending", "submitted"}
        }
        submitted_usd = round(
            sum(
                e.net_estimated_usd
                for e in entries
                if e.clip_id in submitted_clip_ids and e.payout_status in {"estimated", "pending_approval"}
            ),
            2,
        )
        pending_potential_clips = round(
            sum(
                float(c.expected_payout_snapshot_usd or 0.0)
                for c in clips.values()
                if c.id not in tracked_ids and c.review_status != "rejected"
            ),
            2,
        )
        potential_usd = round(
            max(0.0, total_est_net - total_approved - total_paid) + pending_potential_clips,
            2,
        )

        return {
            "totals": {
                "tracked_clips": len(entries),
                "total_clips": len(clips),
                "raw_views": total_raw,
                "eligible_views": total_eligible,
                "eligibility_rate_pct": round((total_eligible / total_raw) * 100.0, 1) if total_raw > 0 else 0.0,
                "potential_usd": potential_usd,
                "submitted_usd": submitted_usd,
                "estimated_net_usd": round(total_est_net, 2),
                "approved_usd": round(total_approved, 2),
                "paid_usd": round(total_paid, 2),
                "realized_usd": round(realized_total, 2),
                "api_expenses_usd": round(api_spend_total, 4),
                "net_after_api_usd": round(net_after_api, 2),
                "platform_fees_usd": round(total_fees, 2),
                "cap_deductions_usd": round(total_cap_deductions, 2),
                "expected_at_approval_usd": round(total_expected, 2),
                "expected_vs_actual_delta_usd": round(realized_total - total_expected, 2),
                "creator_hours_spent": round(total_hours, 2),
                "processing_time_sec": round(total_processing_sec, 1),
                "avg_watch_pct": round(sum(watch_pcts) / len(watch_pcts), 1) if watch_pcts else 0.0,
                "avg_watch_duration_sec": round(sum(watch_durs) / len(watch_durs), 2) if watch_durs else 0.0,
                "submission_approval_rate_pct": round((approved_subs / decided_subs) * 100.0, 1) if decided_subs > 0 else None,
                "approved_submissions": approved_subs,
                "rejected_submissions": rejected_subs,
                "net_revenue_per_clip_realized_usd": round(realized_total / max(1, clip_count), 2),
                "net_revenue_per_hour_realized_usd": round(realized_total / max(0.05, total_hours), 2) if entries else 0.0,
                "net_revenue_per_hour_estimated_usd": round(total_est_net / max(0.05, total_hours), 2) if entries else 0.0,
            },
            "by_campaign": by_campaign,
            "by_format_template": by_format,
            "by_moment_category": by_category,
            "by_social_account": by_account,
            "rejection_reasons": [
                {"reason": reason, "count": count}
                for reason, count in sorted(rej_counts.items(), key=lambda kv: kv[1], reverse=True)
            ],
            "entries": [self._serialize_earning(e) for e in entries],
            "recent_metrics": [
                {
                    "id": m.id,
                    "clip_id": m.clip_id,
                    "campaign_id": m.campaign_id,
                    "platform": m.platform,
                    "raw_views": m.raw_views,
                    "eligible_views": m.eligible_views,
                    "likes": m.likes,
                    "comments": m.comments,
                    "shares": m.shares,
                    "avg_watch_pct": m.avg_watch_pct,
                    "avg_watch_duration_sec": getattr(m, "avg_watch_duration_sec", 0.0),
                    "social_account_label": getattr(m, "social_account_label", "primary_account"),
                    "source_method": m.source_method,
                    "notes": m.notes,
                    "recorded_at": m.recorded_at.isoformat(),
                }
                for m in metrics[:50]
            ],
        }

    def apply_observed_learning(self) -> dict[str, Any]:
        """
        Feed observed campaign approvals, rejections, and realized views back into campaign
        parameters so future campaign ranking reflects real historical performance.
        """
        updated_campaigns: list[dict[str, Any]] = []
        with self.db.session(immediate=True) as session:
            campaigns = session.scalars(select(Campaign)).all()
            submissions = session.scalars(select(CampaignSubmission)).all()
            entries = session.scalars(select(EarningsEntry)).all()

            subs_by_camp: dict[int, list[CampaignSubmission]] = defaultdict(list)
            for s in submissions:
                subs_by_camp[s.campaign_id].append(s)

            entries_by_camp: dict[int, list[EarningsEntry]] = defaultdict(list)
            for e in entries:
                if e.campaign_id is not None:
                    entries_by_camp[e.campaign_id].append(e)

            for camp in campaigns:
                c_subs = subs_by_camp.get(camp.id, [])
                decided = [s for s in c_subs if s.status in {"approved", "paid", "rejected"}]
                c_entries = entries_by_camp.get(camp.id, [])

                old_prob = float(getattr(camp, "approval_probability", 1.0) or 1.0)
                old_views = int(camp.estimated_avg_views_per_clip)
                changed = False

                if decided:
                    obs_app = sum(1 for s in decided if s.status in {"approved", "paid"}) / len(decided)
                    # Blend prior gently with real outcome evidence
                    weight = min(0.85, 0.4 + 0.15 * len(decided))
                    new_prob = round(min(1.0, max(0.05, (1.0 - weight) * old_prob + weight * obs_app)), 3)
                    if abs(new_prob - old_prob) >= 0.01:
                        camp.approval_probability = new_prob
                        changed = True

                if len(c_entries) >= 1:
                    obs_views = int(sum(e.eligible_views_snapshot for e in c_entries) / len(c_entries))
                    new_views = max(0, int(0.5 * old_views + 0.5 * obs_views))
                    if abs(new_views - old_views) >= 100:
                        camp.estimated_avg_views_per_clip = new_views
                        changed = True

                if changed:
                    updated_campaigns.append({
                        "campaign_id": camp.id,
                        "title": camp.title,
                        "old_approval_probability": old_prob,
                        "new_approval_probability": camp.approval_probability,
                        "old_est_views": old_views,
                        "new_est_views": camp.estimated_avg_views_per_clip,
                    })

        return {
            "campaigns_calibrated": len(updated_campaigns),
            "adjustments": updated_campaigns,
        }
