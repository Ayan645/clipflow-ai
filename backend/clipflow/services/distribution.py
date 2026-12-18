from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
import time
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import select

from clipflow.config import Settings
from clipflow.core.secrets import SecretStore
from clipflow.db.database import DatabaseManager
from clipflow.db.models import Campaign, CampaignSubmission, Clip, DistributionJob
from clipflow.services.review import ReviewService

logger = logging.getLogger("clipflow.distribution")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _ensure_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


class DistributionService:
    """Module 6: Official social APIs (YouTube, TikTok, Instagram), scheduling, manual exports & campaign submissions."""

    def __init__(
        self,
        db: DatabaseManager,
        settings: Settings,
        secrets: SecretStore,
        review_service: ReviewService,
    ) -> None:
        self.db = db
        self.settings = settings
        self.secrets = secrets
        self.review_service = review_service

    @staticmethod
    def serialize_distribution_job(job: DistributionJob) -> dict[str, Any]:
        return {
            "id": job.id,
            "clip_id": job.clip_id,
            "campaign_id": job.campaign_id,
            "platform": job.platform,
            "mode": job.mode,
            "scheduled_for": job.scheduled_for.isoformat() if job.scheduled_for else None,
            "status": job.status,
            "published_url": job.published_url,
            "external_post_id": job.external_post_id,
            "export_bundle_path": job.export_bundle_path,
            "privacy_status": job.privacy_status,
            "error_message": job.error_message,
            "published_at": job.published_at.isoformat() if job.published_at else None,
            "created_at": job.created_at.isoformat(),
            "updated_at": job.updated_at.isoformat(),
        }

    @staticmethod
    def serialize_submission(sub: CampaignSubmission) -> dict[str, Any]:
        return {
            "id": sub.id,
            "clip_id": sub.clip_id,
            "campaign_id": sub.campaign_id,
            "distribution_job_id": sub.distribution_job_id,
            "published_url": sub.published_url,
            "submission_portal_url": sub.submission_portal_url,
            "checklist": json.loads(sub.checklist_json or "[]"),
            "status": sub.status,
            "external_submission_id": sub.external_submission_id,
            "submission_notes": sub.submission_notes,
            "rejection_reason": getattr(sub, "rejection_reason", None),
            "submitted_at": sub.submitted_at.isoformat() if sub.submitted_at else None,
            "created_at": sub.created_at.isoformat(),
            "updated_at": sub.updated_at.isoformat(),
        }

    def list_distribution_jobs(self, clip_id: int | None = None) -> list[dict[str, Any]]:
        with self.db.session() as session:
            stmt = select(DistributionJob).order_by(DistributionJob.id.desc())
            if clip_id is not None:
                stmt = stmt.where(DistributionJob.clip_id == clip_id)
            return [self.serialize_distribution_job(j) for j in session.scalars(stmt).all()]

    def list_submissions(self, campaign_id: int | None = None, status: str | None = None) -> list[dict[str, Any]]:
        with self.db.session() as session:
            stmt = select(CampaignSubmission).order_by(CampaignSubmission.id.desc())
            if campaign_id is not None:
                stmt = stmt.where(CampaignSubmission.campaign_id == campaign_id)
            if status:
                stmt = stmt.where(CampaignSubmission.status == status)
            return [self.serialize_submission(s) for s in session.scalars(stmt).all()]

    def _assert_clip_publish_ready(
        self,
        session,
        clip_id: int,
        expected_campaign_id: int | None = None,
    ) -> Clip:
        clip = session.get(Clip, clip_id)
        if not clip:
            raise KeyError(f"Clip {clip_id} not found.")
        if clip.review_status != "approved":
            raise ValueError(
                f"Clip #{clip_id} must be explicitly approved in Human Review before scheduling, submitting, or distributing."
            )
        render_quality = getattr(clip, "render_quality", "final")
        if clip.render_status != "rendered" or render_quality == "draft":
            raise ValueError(
                f"Clip #{clip_id} must have a fresh final (1080x1920) render; draft or invalidated clips cannot be submitted."
            )
        if not clip.output_video_path or not Path(clip.output_video_path).exists():
            raise ValueError("Clip does not have a rendered MP4 file on disk.")
        if expected_campaign_id is not None and clip.campaign_id != expected_campaign_id:
            raise ValueError(
                f"Clip #{clip_id} belongs to campaign #{clip.campaign_id}, not campaign #{expected_campaign_id}."
            )
        validation = self.review_service.validate_compliance(
            clip.id,
            self.settings.effective_creator_country(),
            creator_country=self.settings.effective_creator_country(),
            audience_country=self.settings.audience_country,
            transaction=session,
        )
        if not validation["passed"]:
            errors = [c["message"] for c in validation["checks"] if c["severity"] == "error"]
            raise ValueError(
                f"Clip #{clip_id} failed compliance checks and cannot be submitted or distributed: {'; '.join(errors)}"
            )
        return clip

    def create_distribution_job(
        self,
        *,
        clip_id: int,
        platform: str,
        mode: str = "manual_export",
        scheduled_for: datetime | None = None,
        privacy_status: str = "public",
        public_video_url: str | None = None,
    ) -> dict[str, Any]:
        with self.db.session(immediate=True) as session:
            clip = self._assert_clip_publish_ready(session, clip_id)
            campaign = session.get(Campaign, clip.campaign_id) if clip.campaign_id else None
            if campaign and platform != "manual_export" and campaign.platform not in {"multi", platform}:
                raise ValueError(f"This campaign requires {campaign.platform}. Choose the matching platform.")

            if platform == "instagram_reels" and mode == "official_api":
                if not public_video_url or not public_video_url.startswith("https://"):
                    raise ValueError("Instagram needs a publicly reachable HTTPS video URL.")

            job = DistributionJob(
                clip_id=clip_id,
                campaign_id=clip.campaign_id,
                platform=platform,
                mode=mode,
                scheduled_for=_ensure_utc(scheduled_for),
                status="scheduled",
                privacy_status=privacy_status,
                public_video_url=public_video_url,
            )
            session.add(job)
            session.flush()
            job_id = job.id

        if scheduled_for is None:
            return self.execute_distribution_job(job_id, public_video_url=public_video_url)

        with self.db.session() as session:
            job = session.get(DistributionJob, job_id)
            assert job is not None
            return self.serialize_distribution_job(job)

    def _get_youtube_access_token(self, *, refresh_only: bool = False) -> str | None:
        access = self.secrets.get_secret("youtube_oauth_access_token")
        if access and not refresh_only:
            return access
        refresh = self.secrets.get_secret("youtube_oauth_refresh_token")
        cid = self.secrets.get_secret("youtube_client_id")
        csec = self.secrets.get_secret("youtube_client_secret")
        if refresh and cid and csec:
            with httpx.Client(timeout=15.0) as client:
                resp = client.post(
                    "https://oauth2.googleapis.com/token",
                    data={
                        "client_id": cid,
                        "client_secret": csec,
                        "refresh_token": refresh,
                        "grant_type": "refresh_token",
                    },
                )
                resp.raise_for_status()
                token = resp.json().get("access_token")
                if token:
                    self.secrets.set_secret("youtube_oauth_access_token", token)
                    return token
        return None

    def _upload_youtube_shorts(self, clip: Clip, privacy_status: str) -> tuple[str, str]:
        token = self._get_youtube_access_token()
        if not token:
            raise RuntimeError(
                "YouTube OAuth credentials not configured in Vault. Use manual export fallback or add OAuth tokens in System Settings."
            )
        video_path = Path(clip.output_video_path or "")
        if not video_path.exists():
            raise FileNotFoundError(f"Rendered video missing: {video_path}")

        tags = [h.lstrip("#") for h in json.loads(clip.hashtags_json or "[]")]
        if "Shorts" not in tags:
            tags.append("Shorts")
        title = clip.title[:95]
        if "#shorts" not in title.lower():
            title = f"{title} #Shorts"[:100]

        metadata = {
            "snippet": {
                "title": title,
                "description": clip.description[:4900],
                "tags": tags[:25],
                "categoryId": "22",
            },
            "status": {
                "privacyStatus": privacy_status if privacy_status in ("public", "unlisted", "private") else "private",
                "selfDeclaredMadeForKids": False,
            },
        }
        file_size = video_path.stat().st_size

        with httpx.Client(timeout=120.0) as client:
            for attempt in range(2):
                init_resp = client.post(
                    "https://www.googleapis.com/upload/youtube/v3/videos",
                    params={"uploadType": "resumable", "part": "snippet,status"},
                    headers={
                        "Authorization": f"Bearer {token}",
                        "Content-Type": "application/json; charset=UTF-8",
                        "X-Upload-Content-Length": str(file_size),
                        "X-Upload-Content-Type": "video/mp4",
                    },
                    json=metadata,
                )
                if init_resp.status_code != 401 or attempt:
                    break
                token = self._get_youtube_access_token(refresh_only=True)
                if not token:
                    raise PermissionError("YouTube token expired. Reconnect OAuth or export manually.")
            init_resp.raise_for_status()
            upload_url = init_resp.headers.get("Location")
            if not upload_url:
                raise RuntimeError("YouTube resumable upload initialization did not return a Location header.")

            with open(video_path, "rb") as fh:
                up_resp = client.put(
                    upload_url,
                    headers={"Content-Type": "video/mp4", "Content-Length": str(file_size)},
                    content=iter(lambda: fh.read(1024 * 1024), b""),
                )
            up_resp.raise_for_status()
            data = up_resp.json()
            video_id = str(data.get("id") or "")
            if not video_id:
                raise RuntimeError("YouTube upload succeeded without returning a video id.")
            return video_id, f"https://www.youtube.com/shorts/{video_id}"

    def _upload_tiktok_v2(self, clip: Clip, privacy_status: str) -> tuple[str, str | None]:
        token = self.secrets.get_secret("tiktok_access_token")
        if not token:
            raise RuntimeError(
                "TikTok Content Posting API access token not configured in Vault. Use manual export fallback."
            )
        video_path = Path(clip.output_video_path or "")
        file_size = video_path.stat().st_size
        if not file_size:
            raise ValueError("Cannot upload an empty video.")
        chunk_size = min(file_size, 16 * 1024 * 1024)
        chunk_count = file_size // chunk_size
        if chunk_count > 1000:
            raise ValueError("Video exceeds the supported chunk count. Use manual export.")
        privacy_map = {
            "public": "PUBLIC_TO_EVERYONE",
            "private": "SELF_ONLY",
            "unlisted": "MUTUAL_FOLLOW_FRIENDS",
        }
        init_payload = {
            "post_info": {
                "title": f"{clip.title} {clip.description}".strip()[:2200],
                "privacy_level": privacy_map.get(privacy_status, "SELF_ONLY"),
                "disable_duet": False,
                "disable_comment": False,
                "disable_stitch": False,
            },
            "source_info": {
                "source": "FILE_UPLOAD",
                "video_size": file_size,
                "chunk_size": chunk_size,
                "total_chunk_count": chunk_count,
            },
        }
        with httpx.Client(timeout=120.0) as client:
            init_resp = client.post(
                "https://open.tiktokapis.com/v2/post/publish/video/init/",
                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json; charset=UTF-8"},
                json=init_payload,
            )
            init_resp.raise_for_status()
            body = init_resp.json()
            data = body.get("data") or {}
            upload_url = data.get("upload_url")
            publish_id = str(data.get("publish_id") or "")
            if not upload_url or not publish_id:
                raise RuntimeError("TikTok did not provide an upload URL and publish ID. Check posting permission and video limits.")

            with open(video_path, "rb") as fh:
                for index in range(chunk_count):
                    start = index * chunk_size
                    size = file_size - start if index == chunk_count - 1 else chunk_size
                    put_resp = client.put(
                        upload_url,
                        headers={
                            "Content-Type": "video/mp4", "Content-Length": str(size),
                            "Content-Range": f"bytes {start}-{start + size - 1}/{file_size}",
                        },
                        content=fh.read(size),
                    )
                    put_resp.raise_for_status()
            # TikTok Content Posting API returns publish_id asynchronously; never fabricate a share URL.
            return publish_id, None

    def _upload_instagram_reels(self, clip: Clip, public_video_url: str | None) -> tuple[str, str | None]:
        token = self.secrets.get_secret("instagram_access_token")
        ig_user_id = self.secrets.get_secret("instagram_user_id")
        if not token or not ig_user_id:
            raise RuntimeError(
                "Instagram Graph API credentials (access token + IG user id) not configured in Vault. Use manual export fallback."
            )
        if not public_video_url:
            raise RuntimeError(
                "Instagram Graph API requires a publicly reachable HTTPS video_url for Reels ingestion. "
                "Export the bundle manually or provide a hosted asset URL."
            )
        caption = f"{clip.title}\n\n{clip.description}".strip()[:2200]
        with httpx.Client(timeout=60.0) as client:
            c_resp = client.post(
                f"https://graph.facebook.com/v21.0/{ig_user_id}/media",
                data={
                    "media_type": "REELS",
                    "video_url": public_video_url,
                    "caption": caption,
                    "access_token": token,
                },
            )
            c_resp.raise_for_status()
            creation_id = c_resp.json().get("id")
            if not creation_id:
                raise RuntimeError("Instagram did not return a container ID. Check publishing permission and the hosted URL.")
            for attempt in range(6):
                state = client.get(
                    f"https://graph.facebook.com/v21.0/{creation_id}",
                    params={"fields": "status_code"}, headers={"Authorization": f"Bearer {token}"},
                )
                state.raise_for_status()
                status = state.json().get("status_code")
                if status == "FINISHED":
                    break
                if status != "IN_PROGRESS" or attempt == 5:
                    raise RuntimeError(f"Instagram container is {status}. Check the hosted MP4 before retrying.")
                time.sleep(60)
            p_resp = client.post(
                f"https://graph.facebook.com/v21.0/{ig_user_id}/media_publish",
                data={"creation_id": creation_id, "access_token": token},
            )
            p_resp.raise_for_status()
            media_id = str(p_resp.json().get("id") or "")
            if not media_id:
                raise RuntimeError("Instagram did not confirm publication. Check the provider before retrying.")
            return media_id, None

    def execute_distribution_job(self, dist_job_id: int, public_video_url: str | None = None) -> dict[str, Any]:
        with self.db.session(immediate=True) as session:
            job = session.get(DistributionJob, dist_job_id)
            if not job:
                raise KeyError(f"DistributionJob {dist_job_id} not found.")
            if job.status in {"published", "processing", "export_ready"}:
                return self.serialize_distribution_job(job)
            if job.status != "scheduled":
                raise ValueError("Check this job's outcome before creating another distribution. Automatic replay is blocked.")
            clip = session.get(Clip, job.clip_id)
            if not clip or clip.review_status != "approved":
                raise ValueError("Clip must remain approved before publishing.")
            validation = self.review_service.validate_compliance(
                clip.id,
                self.settings.effective_creator_country(),
                creator_country=self.settings.effective_creator_country(),
                audience_country=self.settings.audience_country,
                transaction=session,
            )
            if not validation["passed"] or job.campaign_id != clip.campaign_id:
                raise ValueError("Campaign or source permissions changed. Review the clip again.")
            campaign = session.get(Campaign, clip.campaign_id) if clip.campaign_id else None
            if campaign and job.platform != "manual_export" and campaign.platform not in {"multi", job.platform}:
                raise ValueError(f"This campaign requires {campaign.platform}. Choose the matching platform.")
            job.status = "publishing"
            session.flush()
            platform = job.platform
            mode = job.mode
            public_video_url = public_video_url or job.public_video_url
            privacy_status = job.privacy_status
            clip_id = clip.id

        # Always prepare export bundle so manual fallback is immediately available
        try:
            bundle = self.review_service.export_metadata_bundle(clip_id)
        except Exception:
            with self.db.session() as session:
                job = session.get(DistributionJob, dist_job_id)
                job.status = "failed"
                job.error_message = "Could not prepare the export. Check storage and render the clip again."
            raise

        if mode == "manual_export" or platform == "manual_export":
            with self.db.session() as session:
                job = session.get(DistributionJob, dist_job_id)
                assert job is not None
                job.status = "export_ready"
                job.export_bundle_path = bundle["bundle_zip_path"]
                job.error_message = None
                session.flush()
                return self.serialize_distribution_job(job)

        try:
            with self.db.session() as session:
                clip = session.get(Clip, clip_id)
                assert clip is not None
                if platform == "youtube_shorts":
                    ext_id, pub_url = self._upload_youtube_shorts(clip, privacy_status)
                elif platform == "tiktok":
                    ext_id, pub_url = self._upload_tiktok_v2(clip, privacy_status)
                elif platform == "instagram_reels":
                    ext_id, pub_url = self._upload_instagram_reels(clip, public_video_url)
                else:
                    raise ValueError(f"Unsupported official API platform: {platform}")
        except Exception as exc:
            if isinstance(exc, httpx.HTTPStatusError):
                message = f"{platform} returned HTTP {exc.response.status_code}. Check credentials and provider status."
            elif isinstance(exc, httpx.RequestError):
                message = f"Network error contacting {platform}. Check remote status before another upload."
            else:
                message = str(exc)
            logger.warning("Official API publish failed for dist_job #%d (%s): %s", dist_job_id, platform, message)
            with self.db.session() as session:
                job = session.get(DistributionJob, dist_job_id)
                assert job is not None
                job.status = "failed"
                job.export_bundle_path = bundle["bundle_zip_path"]
                job.error_message = message
                session.flush()
                return self.serialize_distribution_job(job)

        with self.db.session() as session:
            job = session.get(DistributionJob, dist_job_id)
            assert job is not None
            job.status = "processing" if platform == "tiktok" else "published"
            job.external_post_id = ext_id
            job.published_url = pub_url
            job.export_bundle_path = bundle["bundle_zip_path"]
            job.error_message = None
            job.published_at = _utcnow() if job.status == "published" else None
            session.flush()
            if job.campaign_id and job.status == "published":
                self._ensure_submission_item(session, job.clip_id, job.campaign_id, job.id, pub_url or "")
            return self.serialize_distribution_job(job)

    def record_manual_published_url(self, dist_job_id: int, published_url: str) -> dict[str, Any]:
        clean_url = published_url.strip()
        if not clean_url.startswith(("http://", "https://")):
            raise ValueError("Published URL must be a valid http:// or https:// URL.")
        with self.db.session(immediate=True) as session:
            job = session.get(DistributionJob, dist_job_id)
            if not job:
                raise KeyError(f"DistributionJob {dist_job_id} not found.")
            if job.status in {"blocked", "cancelled"}:
                raise ValueError(
                    f"Cannot mark a '{job.status}' distribution job as published. Re-review and schedule a fresh job."
                )
            self._assert_clip_publish_ready(session, job.clip_id, expected_campaign_id=job.campaign_id)
            job.published_url = clean_url
            job.status = "published"
            job.published_at = job.published_at or _utcnow()
            job.error_message = None
            if job.campaign_id:
                self._ensure_submission_item(session, job.clip_id, job.campaign_id, job.id, clean_url)
            session.flush()
            return self.serialize_distribution_job(job)

    def _ensure_submission_item(
        self, session, clip_id: int, campaign_id: int, dist_job_id: int | None, published_url: str
    ) -> CampaignSubmission:
        existing = session.scalar(
            select(CampaignSubmission).where(
                CampaignSubmission.clip_id == clip_id,
                CampaignSubmission.campaign_id == campaign_id,
            )
        )
        if existing is not None:
            if published_url and not existing.published_url:
                existing.published_url = published_url
            return existing
        campaign = session.get(Campaign, campaign_id)
        checklist = [
            {"item": "Paid partnership / #ad disclosure present", "done": False},
            {"item": "Required campaign hashtags & mentions added", "done": False},
            {"item": "Published URL live and public", "done": False},
            {"item": "Submitted to campaign portal/form", "done": False},
        ]
        sub = CampaignSubmission(
            clip_id=clip_id,
            campaign_id=campaign_id,
            distribution_job_id=dist_job_id,
            published_url=published_url,
            submission_portal_url=campaign.campaign_url if campaign else None,
            checklist_json=json.dumps(checklist),
            status="pending_manual_submit",
        )
        session.add(sub)
        session.flush()
        return sub

    def create_or_update_submission(
        self,
        *,
        submission_id: int | None = None,
        clip_id: int | None = None,
        campaign_id: int | None = None,
        published_url: str | None = None,
        status: str | None = None,
        external_submission_id: str | None = None,
        submission_notes: str | None = None,
        rejection_reason: str | None = None,
        checklist: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        clean_url = published_url.strip() if published_url is not None else None
        if clean_url:
            if not clean_url.startswith(("http://", "https://")):
                raise ValueError("Published URL must be a valid http:// or https:// URL.")
        with self.db.session(immediate=True) as session:
            if submission_id is not None:
                sub = session.get(CampaignSubmission, submission_id)
                if not sub:
                    raise KeyError(f"Submission {submission_id} not found.")
                if status not in {"rejected", "withdrawn"}:
                    self._assert_clip_publish_ready(session, sub.clip_id, expected_campaign_id=sub.campaign_id)
            else:
                if clip_id is None or campaign_id is None:
                    raise ValueError("clip_id and campaign_id are required to create a submission.")
                self._assert_clip_publish_ready(session, clip_id, expected_campaign_id=campaign_id)
                sub = self._ensure_submission_item(session, clip_id, campaign_id, None, clean_url or "")

            if clean_url is not None:
                sub.published_url = clean_url
            if status is not None:
                sub.status = status
                if status == "submitted_awaiting_review" and sub.submitted_at is None:
                    sub.submitted_at = _utcnow()
            if external_submission_id is not None:
                sub.external_submission_id = external_submission_id.strip()
            if submission_notes is not None:
                sub.submission_notes = submission_notes
            if rejection_reason is not None:
                sub.rejection_reason = rejection_reason
            if checklist is not None:
                sub.checklist_json = json.dumps(checklist)
            session.flush()
            session.refresh(sub)
            return self.serialize_submission(sub)

    def process_due_scheduled_jobs(self) -> int:
        now = _utcnow()
        due_ids: list[int] = []
        with self.db.session() as session:
            rows = session.scalars(
                select(DistributionJob).where(
                    DistributionJob.status == "scheduled",
                    DistributionJob.scheduled_for.is_not(None),
                )
            ).all()
            for r in rows:
                sched = _ensure_utc(r.scheduled_for)
                if sched and sched <= now:
                    due_ids.append(r.id)
        for jid in due_ids:
            try:
                self.execute_distribution_job(jid)
            except Exception as exc:
                with self.db.session(immediate=True) as session:
                    job = session.get(DistributionJob, jid)
                    if job and job.status == "scheduled":
                        job.status = "blocked"
                        job.error_message = str(exc)
                logger.warning("Scheduled distribution #%d requires attention: %s", jid, exc)
        return len(due_ids)
