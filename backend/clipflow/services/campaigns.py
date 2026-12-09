from __future__ import annotations

from datetime import datetime, timedelta, timezone
import csv
from html.parser import HTMLParser
import io
import json
import logging
import re
from typing import Any
from urllib.parse import urlparse

import httpx
from sqlalchemy import select

from clipflow.db.database import DatabaseManager
from clipflow.db.models import Campaign
from clipflow.services.director import HIGH_AUTOMATION_CATEGORIES, infer_content_category

logger = logging.getLogger("clipflow.campaigns")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _ensure_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _parse_json_list(raw: str | None) -> list[str]:
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, list):
            return [str(x).strip() for x in parsed if str(x).strip()]
    except Exception:
        pass
    return []


class _MetaHTMLParser(HTMLParser):
    """Minimal standard-library HTML parser for public campaign metadata extraction."""

    def __init__(self) -> None:
        super().__init__()
        self.in_title = False
        self.in_jsonld = False
        self.in_script_or_style = False
        self.title = ""
        self.meta: dict[str, str] = {}
        self.jsonld_blocks: list[str] = []
        self.text_chunks: list[str] = []
        self._current_jsonld: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        if t == "title":
            self.in_title = True
        elif t == "meta":
            key = (attr_map.get("property") or attr_map.get("name") or "").lower()
            content = attr_map.get("content", "").strip()
            if key and content:
                self.meta[key] = content
        elif t == "script":
            self.in_script_or_style = True
            if attr_map.get("type", "").lower() == "application/ld+json":
                self.in_jsonld = True
                self._current_jsonld = []
        elif t == "style":
            self.in_script_or_style = True

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t == "title":
            self.in_title = False
        elif t == "script":
            if self.in_jsonld:
                self.jsonld_blocks.append("".join(self._current_jsonld))
            self.in_jsonld = False
            self.in_script_or_style = False
        elif t == "style":
            self.in_script_or_style = False

    def handle_data(self, data: str) -> None:
        if self.in_title:
            self.title += data
        if self.in_jsonld:
            self._current_jsonld.append(data)
        elif not self.in_script_or_style:
            stripped = data.strip()
            if stripped:
                self.text_chunks.append(stripped)


def _country_blocked(
    target_country: str,
    allowed: list[str],
    restricted: list[str],
) -> bool:
    code = (target_country or "").upper().strip()
    if not code or code == "GLOBAL":
        # If targeting GLOBAL audience while campaign allows only specific countries, flag mismatch unless GLOBAL/*
        if allowed and ("GLOBAL" not in allowed and "*" not in allowed):
            return True
        return False
    if code in restricted:
        return True
    if allowed and ("GLOBAL" not in allowed and "*" not in allowed and code not in allowed):
        return True
    return False


def evaluate_campaign_metrics(
    campaign: Campaign,
    user_country: str | None = None,
    *,
    creator_country: str = "IN",
    audience_country: str = "GLOBAL",
) -> dict[str, Any]:
    """Evaluate creator vs audience geography, lifecycle flags, and estimated revenue/hour."""
    now = _utcnow()
    eff_creator = (user_country or creator_country or "IN").upper().strip()
    eff_audience = (audience_country or "GLOBAL").upper().strip()

    legacy_allowed = [c.upper() for c in _parse_json_list(campaign.allowed_countries_json)]
    legacy_restricted = [c.upper() for c in _parse_json_list(campaign.restricted_countries_json)]

    creator_allowed = [
        c.upper() for c in _parse_json_list(getattr(campaign, "creator_allowed_countries_json", None))
    ]
    creator_restricted = [
        c.upper() for c in _parse_json_list(getattr(campaign, "creator_restricted_countries_json", None))
    ]
    audience_allowed = [
        c.upper() for c in _parse_json_list(getattr(campaign, "audience_allowed_countries_json", None))
    ] or legacy_allowed
    audience_restricted = [
        c.upper() for c in _parse_json_list(getattr(campaign, "audience_restricted_countries_json", None))
    ] or legacy_restricted

    # Backward compatibility: if creator geo wasn't separately restricted, check legacy geo against creator too
    # unless audience_allowed was explicitly differentiated.
    eff_creator_allowed = creator_allowed if creator_allowed != ["GLOBAL"] else legacy_allowed
    eff_creator_restricted = creator_restricted or legacy_restricted

    flags: list[str] = []
    expires_at = _ensure_utc(campaign.expires_at)
    submission_deadline = _ensure_utc(getattr(campaign, "submission_deadline", None))
    is_deadline_passed = bool(submission_deadline and submission_deadline <= now)
    is_expired = bool(expires_at and expires_at <= now) or campaign.status == "expired" or is_deadline_passed
    is_depleted = campaign.remaining_budget_usd <= 0.0 or campaign.status == "depleted"
    is_paused = campaign.status == "paused"

    creator_geo_restricted = _country_blocked(eff_creator, eff_creator_allowed, eff_creator_restricted)
    if eff_audience == "GLOBAL":
        # Wait: a GLOBAL viewer setting does NOT make country-restricted or non-global-audience
        # campaigns eligible ("no assumption that every audience geography qualifies").
        if audience_allowed and ("GLOBAL" not in audience_allowed and "*" not in audience_allowed):
            audience_geo_restricted = True
        elif audience_restricted:
            audience_geo_restricted = True
        else:
            audience_geo_restricted = False
    else:
        audience_geo_restricted = _country_blocked(eff_audience, audience_allowed, audience_restricted)
    geo_restricted = creator_geo_restricted or audience_geo_restricted

    if is_expired:
        flags.append("expired")
    if is_deadline_passed:
        flags.append("deadline_passed")
    if is_depleted:
        flags.append("depleted")
    if is_paused:
        flags.append("paused")
    if creator_geo_restricted:
        flags.append("creator_geo_restricted")
    if audience_geo_restricted:
        flags.append("audience_geo_restricted")
    if geo_restricted:
        flags.append("geo_restricted")

    effective_status = campaign.status
    if is_expired:
        effective_status = "expired"
    elif is_depleted:
        effective_status = "depleted"

    starts_at = _ensure_utc(campaign.starts_at)
    if starts_at and starts_at > now:
        flags.append("not_started")
    if campaign.status not in {"active", "expired", "paused", "depleted"}:
        flags.append("inactive")
    eligible = not flags

    avg_views = max(0, int(campaign.estimated_avg_views_per_clip))
    min_views = max(0, int(campaign.min_views_for_payout))
    fixed_pay = float(getattr(campaign, "fixed_pay_usd", 0.0) or 0.0)
    if avg_views < min_views and fixed_pay <= 0:
        flags.append("below_min_views_assumption")

    unverified_fields = _parse_json_list(getattr(campaign, "unverified_fields_json", "[]"))
    if unverified_fields:
        flags.append("has_unverified_terms")

    advertised_cpm = float(
        getattr(campaign, "advertised_cpm_usd", None)
        if getattr(campaign, "advertised_cpm_usd", None) is not None
        else campaign.cpm_usd
    )
    fee_multiplier = max(0.0, 1.0 - (float(campaign.platform_fee_pct) / 100.0))
    net_cpm = round(float(campaign.cpm_usd) * fee_multiplier, 4)

    if not eligible or (campaign.cpm_usd <= 0 and fixed_pay <= 0) or (avg_views < min_views and fixed_pay <= 0):
        expected_gross = 0.0
    else:
        views_gross = ((avg_views / 1000.0) * float(campaign.cpm_usd)) if (campaign.cpm_usd > 0 and avg_views >= min_views) else 0.0
        expected_gross = views_gross + fixed_pay
        if campaign.max_payout_per_clip_usd is not None:
            expected_gross = min(expected_gross, float(campaign.max_payout_per_clip_usd))
        if campaign.payout_cap_usd is not None:
            expected_gross = min(expected_gross, float(campaign.payout_cap_usd))
        expected_gross = min(expected_gross, max(0.0, float(campaign.remaining_budget_usd)))

    expected_net_per_clip = round(expected_gross * fee_multiplier, 4)
    hours_per_clip = max(1.0, float(campaign.estimated_minutes_per_clip)) / 60.0
    est_revenue_per_hour = round(expected_net_per_clip / hours_per_clip, 2) if eligible else 0.0

    # Multi-factor risk-adjusted ranking (approval probability, budget runway, difficulty, view margin, unverified terms)
    approval_prob = min(1.0, max(0.05, float(getattr(campaign, "approval_probability", 1.0) or 1.0)))
    if expected_net_per_clip > 0:
        budget_ratio = float(campaign.remaining_budget_usd) / max(1.0, expected_net_per_clip * 3.0)
    else:
        budget_ratio = 1.0 if campaign.remaining_budget_usd > 0 else 0.0
    budget_health_factor = min(1.0, max(0.25, budget_ratio)) if eligible else 0.0
    budget_health = "depleted" if is_depleted else ("low_budget" if budget_ratio < 1.0 else "healthy")
    diff_key = (getattr(campaign, "production_difficulty", "medium") or "medium").lower()
    diff_mult = {"low": 0.85, "medium": 1.0, "high": 1.45}.get(diff_key, 1.0)
    eff_hours = max(1.0, float(campaign.estimated_minutes_per_clip) * diff_mult) / 60.0
    unverified_penalty = 0.75 if unverified_fields else 1.0
    views_margin_factor = 0.85 if (min_views > 0 and avg_views < min_views * 1.5 and fixed_pay <= 0) else 1.0

    risk_adjusted_net = round(
        expected_net_per_clip * approval_prob * budget_health_factor * unverified_penalty * views_margin_factor,
        2,
    )
    risk_adjusted_rev_per_hour = round(risk_adjusted_net / eff_hours, 2) if eligible else 0.0

    return {
        "effective_status": effective_status,
        "eligible_for_user": eligible,
        "creator_geo_restricted": creator_geo_restricted,
        "audience_geo_restricted": audience_geo_restricted,
        "geo_restricted": geo_restricted,
        "is_expired": is_expired,
        "is_deadline_passed": is_deadline_passed,
        "is_depleted": is_depleted,
        "flags": flags,
        "advertised_cpm_usd": round(advertised_cpm, 2),
        "net_cpm_usd": round(net_cpm, 2),
        "fixed_pay_usd": round(fixed_pay, 2),
        "approval_probability": round(approval_prob, 2),
        "production_difficulty": diff_key,
        "budget_health": budget_health,
        "expected_net_per_clip_usd": round(expected_net_per_clip, 2),
        "est_revenue_per_hour_usd": est_revenue_per_hour,
        "risk_adjusted_net_per_clip_usd": risk_adjusted_net,
        "risk_adjusted_rev_per_hour_usd": risk_adjusted_rev_per_hour,
    }


def serialize_campaign(
    campaign: Campaign,
    user_country: str | None = None,
    *,
    creator_country: str = "IN",
    audience_country: str = "GLOBAL",
) -> dict[str, Any]:
    metrics = evaluate_campaign_metrics(
        campaign,
        user_country=user_country,
        creator_country=creator_country,
        audience_country=audience_country,
    )
    allowed_legacy = _parse_json_list(campaign.allowed_countries_json)
    restricted_legacy = _parse_json_list(campaign.restricted_countries_json)
    creator_allowed = _parse_json_list(getattr(campaign, "creator_allowed_countries_json", None)) or ["GLOBAL"]
    creator_restricted = _parse_json_list(getattr(campaign, "creator_restricted_countries_json", None))
    audience_allowed = _parse_json_list(getattr(campaign, "audience_allowed_countries_json", None)) or allowed_legacy
    audience_restricted = _parse_json_list(getattr(campaign, "audience_restricted_countries_json", None)) or restricted_legacy
    try:
        raw_meta = json.loads(getattr(campaign, "raw_metadata_json", "{}") or "{}")
        if not isinstance(raw_meta, dict):
            raw_meta = {}
    except Exception:
        raw_meta = {}
    data_attribution = raw_meta.get("attribution_text")
    data_attribution_url = raw_meta.get("attribution_url")
    if not data_attribution and (
        getattr(campaign, "marketplace_name", "") == "clippingalpha"
        or "clippingalpha" in str(campaign.campaign_url or "").lower()
        or str(campaign.external_id or "").startswith("clippingalpha")
    ):
        data_attribution = "Data: ClippingAlpha (clippingalpha.com) — CC BY 4.0"
        data_attribution_url = "https://clippingalpha.com/data"
    return {
        "id": campaign.id,
        "external_id": campaign.external_id,
        "title": campaign.title,
        "brand_name": campaign.brand_name,
        "source_type": campaign.source_type,
        "marketplace_name": getattr(campaign, "marketplace_name", "manual"),
        "campaign_url": campaign.campaign_url,
        "data_attribution": data_attribution,
        "data_attribution_url": data_attribution_url,
        "platform": campaign.platform,
        "content_category": infer_content_category(
            campaign.title,
            campaign.brand_name,
            f"{campaign.footage_rules} {campaign.editing_rules}",
            getattr(campaign, "content_category", None),
        ),
        "automation_fit": (
            "high"
            if infer_content_category(
                campaign.title,
                campaign.brand_name,
                f"{campaign.footage_rules} {campaign.editing_rules}",
                getattr(campaign, "content_category", None),
            )
            in HIGH_AUTOMATION_CATEGORIES
            else "standard"
        ),
        "cpm_usd": campaign.cpm_usd,
        "total_budget_usd": campaign.total_budget_usd,
        "remaining_budget_usd": campaign.remaining_budget_usd,
        "payout_cap_usd": campaign.payout_cap_usd,
        "max_payout_per_clip_usd": campaign.max_payout_per_clip_usd,
        "min_views_for_payout": campaign.min_views_for_payout,
        "platform_fee_pct": campaign.platform_fee_pct,
        "eligibility_requirements": campaign.eligibility_requirements,
        "social_account_requirements": getattr(campaign, "social_account_requirements", ""),
        "approved_source_urls": _parse_json_list(getattr(campaign, "approved_source_urls_json", "[]")),
        "payout_approval_requirements": getattr(campaign, "payout_approval_requirements", ""),
        "allowed_countries": allowed_legacy,
        "restricted_countries": restricted_legacy,
        "creator_allowed_countries": creator_allowed,
        "creator_restricted_countries": creator_restricted,
        "audience_allowed_countries": audience_allowed,
        "audience_restricted_countries": audience_restricted,
        "unverified_fields": _parse_json_list(getattr(campaign, "unverified_fields_json", "[]")),
        "min_clip_duration_sec": campaign.min_clip_duration_sec,
        "max_clip_duration_sec": campaign.max_clip_duration_sec,
        "aspect_ratio": campaign.aspect_ratio,
        "disclosure_required": campaign.disclosure_required,
        "disclosure_text": campaign.disclosure_text,
        "required_hashtags": _parse_json_list(campaign.required_hashtags_json),
        "required_mentions": _parse_json_list(campaign.required_mentions_json),
        "watermark_allowed": campaign.watermark_allowed,
        "overlay_logo_allowed": campaign.overlay_logo_allowed,
        "music_policy": campaign.music_policy,
        "forbidden_words": _parse_json_list(campaign.forbidden_words_json),
        "footage_rules": campaign.footage_rules,
        "editing_rules": campaign.editing_rules,
        "estimated_avg_views_per_clip": campaign.estimated_avg_views_per_clip,
        "estimated_minutes_per_clip": campaign.estimated_minutes_per_clip,
        "starts_at": campaign.starts_at.isoformat() if campaign.starts_at else None,
        "submission_deadline": campaign.submission_deadline.isoformat() if getattr(campaign, "submission_deadline", None) else None,
        "expires_at": campaign.expires_at.isoformat() if campaign.expires_at else None,
        "last_verified_at": campaign.last_verified_at.isoformat() if getattr(campaign, "last_verified_at", None) else None,
        "status": campaign.status,
        "created_at": campaign.created_at.isoformat(),
        "updated_at": campaign.updated_at.isoformat(),
        **metrics,
    }


_COUNTRY_NAME_TO_CODE = {
    "united states": "US",
    "usa": "US",
    "us": "US",
    "india": "IN",
    "united kingdom": "GB",
    "uk": "GB",
    "great britain": "GB",
    "canada": "CA",
    "australia": "AU",
    "new zealand": "NZ",
    "south africa": "ZA",
    "germany": "DE",
    "france": "FR",
    "spain": "ES",
    "brazil": "BR",
    "mexico": "MX",
    "indonesia": "ID",
    "philippines": "PH",
    "singapore": "SG",
    "united arab emirates": "AE",
    "uae": "AE",
    "worldwide": "GLOBAL",
    "global": "GLOBAL",
}


def _extract_country_codes_from_phrase(phrase: str) -> list[str]:
    clean = phrase.lower()
    found: list[str] = []
    # Match longer multi-word names first without matching substrings inside longer country names
    scrubbed = clean
    for name in sorted(_COUNTRY_NAME_TO_CODE, key=len, reverse=True):
        code = _COUNTRY_NAME_TO_CODE[name]
        pattern = rf"\b{re.escape(name)}\b"
        if re.search(pattern, scrubbed):
            scrubbed = re.sub(pattern, " ", scrubbed)
            if code not in found:
                found.append(code)
    return sorted(found)


def extract_campaign_fields_from_html(url: str, html: str) -> dict[str, Any]:
    """Extract honest public metadata hints from a campaign web page or markdown brief."""
    host = urlparse(url).netloc.lower()
    is_html = "<" in html and ">" in html
    if is_html:
        parser = _MetaHTMLParser()
        parser.feed(html)
        body_text = " ".join(parser.text_chunks)[:16000]
        title = (
            parser.meta.get("og:title")
            or parser.meta.get("twitter:title")
            or parser.title.strip()
            or host
        )[:250]
        description = (
            parser.meta.get("og:description")
            or parser.meta.get("description")
            or body_text[:400]
        ).strip()
        brand_name = (parser.meta.get("og:site_name") or host).strip()[:120]
        meta_dump = parser.meta
        jsonld_count = len(parser.jsonld_blocks)
    else:
        body_text = re.sub(r"\s+", " ", html)[:16000]
        h1 = re.search(r"^#\s+(.+)$", html, re.MULTILINE)
        title = (h1.group(1).strip() if h1 else host)[:250]
        description = body_text[:400]
        brand_m = re.search(r"-\s*Brand:\s*(.+)$", html, re.MULTILINE | re.IGNORECASE)
        brand_name = (brand_m.group(1).strip() if brand_m else host)[:120]
        meta_dump = {}
        jsonld_count = 0

    # ClippingAlpha pages render unrelated suggested cards under "Live alternatives"; strip them
    # so ended/empty campaigns never inherit rates or budgets from unrelated recommendations.
    if "clippingalpha.com" in host:
        body_text = re.split(r"\bLive\s+alternatives\b", body_text, maxsplit=1)[0]
        description = re.split(r"\bLive\s+alternatives\b", description, maxsplit=1)[0].strip()

    combined_text = f"{title} {description} {body_text}"
    lower_text = combined_text.lower()

    is_ended_campaign = bool(
        re.search(r"\bENDED\b", combined_text)
        and re.search(r"(?:budget\s+used|campaign\s+ended|ended\s+\d{1,2}\s+[A-Za-z]+)", combined_text, re.IGNORECASE)
    )

    cpm_match = (
        re.search(r"\$\s*(\d+(?:\.\d{1,2})?)\s*(?:/|per\s*)(?:1k|1,000|cpm)\b", combined_text, re.IGNORECASE)
        or re.search(r"\bCPM\s*[:\-]?\s*\$\s*(\d+(?:\.\d{1,2})?)", combined_text, re.IGNORECASE)
    )
    cpm_usd = float(cpm_match.group(1)) if cpm_match else 0.0

    rem_of_tot = re.search(
        r"\$\s*([\d,]+(?:\.\d{1,2})?)\s+of\s+(?:a\s+)?\$\s*([\d,]+(?:\.\d{1,2})?)\s*(?:budget\s+)?left\b",
        combined_text,
        re.IGNORECASE,
    )
    if is_ended_campaign:
        total_budget = float(rem_of_tot.group(2).replace(",", "")) if rem_of_tot else 0.0
        remaining_budget = 0.0
    elif rem_of_tot:
        remaining_budget = float(rem_of_tot.group(1).replace(",", ""))
        total_budget = float(rem_of_tot.group(2).replace(",", ""))
    else:
        budget_match = re.search(
            r"(?:budget(?:\s*left)?|pool|prize|remaining)\s*[:\-]?\s*\$\s*([\d,]+(?:\.\d{1,2})?)",
            combined_text,
            re.IGNORECASE,
        )
        total_budget = float(budget_match.group(1).replace(",", "")) if budget_match else 0.0
        remaining_budget = total_budget

    fee_match = re.search(
        r"(?:after|platform\s*fee(?:\s*of)?)\s*[:\-]?\s*(\d+(?:\.\d{1,2})?)\s*%\s*(?:fee)?",
        combined_text,
        re.IGNORECASE,
    )
    platform_fee_pct = float(fee_match.group(1)) if fee_match else 0.0

    cap_match = re.search(
        r"(?:at\s+most\s+\$\s*([\d,]+(?:\.\d{1,2})?)\s+a\s+clip|\$\s*([\d,]+(?:\.\d{1,2})?)\s+CAP\b|max(?:imum)?\s*payout\s*[:\-]?\s*\$\s*([\d,]+(?:\.\d{1,2})?))",
        combined_text,
        re.IGNORECASE,
    )
    max_per_clip = None
    if cap_match:
        cap_raw = next((g for g in cap_match.groups() if g), None)
        if cap_raw:
            max_per_clip = float(cap_raw.replace(",", ""))

    min_views_match = re.search(r"(?:min(?:imum)?\s*views?)\s*[:\-]?\s*([\d,]+)", combined_text, re.IGNORECASE)
    min_payout_match = re.search(
        r"(?:MIN\s*PAYOUT|Paid\s+out\s+from|earned\s+at\s+least)\s*\$\s*(\d+(?:\.\d{1,2})?)",
        combined_text,
        re.IGNORECASE,
    )
    min_views_verified = False
    if min_views_match:
        min_views = int(min_views_match.group(1).replace(",", ""))
        min_views_verified = True
    elif min_payout_match and cpm_usd > 0:
        min_views = max(100, round((float(min_payout_match.group(1)) / cpm_usd) * 1000.0))
    else:
        min_views = 1000

    hashtags = sorted(set(re.findall(r"(#[A-Za-z0-9_]{2,40})", combined_text)))[:10]

    has_yt = "youtube" in lower_text or "shorts" in lower_text
    has_tt = "tiktok" in lower_text
    has_ig = "instagram" in lower_text or "reels" in lower_text
    plat_count = sum([has_yt, has_tt, has_ig])
    if plat_count > 1:
        platform = "multi"
    elif has_tt:
        platform = "tiktok"
    elif has_yt:
        platform = "youtube_shorts"
    elif has_ig:
        platform = "instagram_reels"
    else:
        platform = "multi"

    audience_allowed = ["GLOBAL"]
    audience_verified = False
    aud_phrase = re.search(
        r"(?:at\s+least\s+\d+%\s+of\s+viewers\s+in|views\s+count\s+from|audience(?:\s+countries)?\s*[:\-]|viewers?\s+(?:in|from))\s+([^.\n;|]{2,140}?)(?=\s+(?:CPM|AFTER|\$|Open|Join|Why|Pay)|[.;\n]|$)",
        combined_text,
        re.IGNORECASE,
    )
    if aud_phrase:
        codes = _extract_country_codes_from_phrase(aud_phrase.group(1))
        if codes:
            audience_allowed = codes
            audience_verified = True

    creator_allowed = ["GLOBAL"]
    creator_verified = False
    creator_phrase = re.search(
        r"(?:creators?\s+(?:must\s+be\s+)?(?:from|in)|creator\s+countr(?:y|ies)\s*[:\-])\s+([^.\n;|]{2,90}?)(?=\s+(?:CPM|AFTER|\$)|[.;\n]|$)",
        combined_text,
        re.IGNORECASE,
    )
    if creator_phrase:
        c_codes = _extract_country_codes_from_phrase(creator_phrase.group(1))
        if c_codes:
            creator_allowed = c_codes
            creator_verified = True

    lasts_m = re.search(r"\bLASTS\s+(?:About\s+)?(\d+)\s*d\b", combined_text, re.IGNORECASE)
    submission_deadline = (_utcnow() + timedelta(days=int(lasts_m.group(1)))) if lasts_m else None

    disclosure_required = (
        "#ad" in lower_text
        or "paid partnership" in lower_text
        or ("disclosure" in lower_text and "no ad disclosure" not in lower_text)
    )
    disclosure_verified = disclosure_required or ("no ad disclosure" in lower_text)

    marketplace_name = "manual"
    if "clippingalpha.com" in host:
        mp_m = re.search(r"(?:Clipping\s+platform|Platform)\s*[:\-]\s*(Content\s*Rewards|Clipster|Vyro|Promote\.fun|Clipstake|Musubi|ClipGrow)", combined_text, re.IGNORECASE)
        if mp_m:
            marketplace_name = mp_m.group(1).strip().lower().replace(" ", "_").replace(".", "_")
        else:
            marketplace_name = "clippingalpha"
    elif "whop.com" in host:
        marketplace_name = "content_rewards"
    elif "clipster.com" in host:
        marketplace_name = "clipster"
    elif "vyro.com" in host:
        marketplace_name = "vyro"
    elif "musubiclip.com" in host:
        marketplace_name = "musubi"
    elif "clipgrow.in" in host:
        marketplace_name = "clipgrow"

    unverified: list[str] = []
    if cpm_usd <= 0:
        unverified.append("cpm_usd")
    if total_budget <= 0 and remaining_budget <= 0 and not is_ended_campaign:
        unverified.append("remaining_budget_usd")
    if not min_views_verified:
        unverified.append("min_views_for_payout")
    if not creator_verified:
        unverified.append("creator_country_eligibility")
    if not audience_verified:
        unverified.append("audience_country_eligibility")
    unverified.append("music_policy")
    if not disclosure_verified:
        unverified.append("disclosure_required")

    raw_meta: dict[str, Any] = {
        "meta": meta_dump,
        "jsonld_count": jsonld_count,
        "imported_at": _utcnow().isoformat(),
        "ended_on_official_page": is_ended_campaign,
    }
    if "clippingalpha.com" in host:
        raw_meta["attribution_text"] = "Data: ClippingAlpha (clippingalpha.com) — CC BY 4.0"
        raw_meta["attribution_url"] = "https://clippingalpha.com/data"
        raw_meta["license"] = "CC BY 4.0"
        raw_meta["license_url"] = "https://creativecommons.org/licenses/by/4.0/"

    return {
        "title": title,
        "brand_name": brand_name,
        "source_type": "url_import",
        "marketplace_name": marketplace_name,
        "campaign_url": url,
        "platform": platform,
        "advertised_cpm_usd": cpm_usd,
        "cpm_usd": cpm_usd,
        "platform_fee_pct": platform_fee_pct,
        "max_payout_per_clip_usd": max_per_clip,
        "total_budget_usd": total_budget,
        "remaining_budget_usd": remaining_budget,
        "min_views_for_payout": min_views,
        "required_hashtags": hashtags,
        "creator_allowed_countries": creator_allowed,
        "audience_allowed_countries": audience_allowed,
        "disclosure_required": disclosure_required,
        "unverified_fields": unverified,
        "eligibility_requirements": description[:1000],
        "submission_deadline": submission_deadline,
        "last_verified_at": _utcnow(),
        "status": "depleted" if is_ended_campaign else "active",
        "raw_metadata_json": json.dumps(raw_meta),
    }


def parse_assisted_brief(
    brief_text: str,
    *,
    marketplace_name: str = "manual",
    campaign_url: str | None = None,
    title: str | None = None,
    brand_name: str | None = None,
) -> dict[str, Any]:
    """
    Parse pasted marketplace brief text (Content Rewards / Clipster / Vyro / Musubi / ClipGrow / ClippingAlpha).
    Marks every missing or uncertain term explicitly in `unverified_fields`.
    """
    text = brief_text.strip()
    lower = text.lower()
    cpm_usd_m = (
        re.search(r"(?:cpm|rate(?:\s*per\s*1k)?)\s*[:\-]?\s*\$\s*(\d+(?:\.\d{1,2})?)", text, re.IGNORECASE)
        or re.search(r"\$\s*(\d+(?:\.\d{1,2})?)\s*(?:/|per\s*)?(?:1k|1,000|cpm)\b", text, re.IGNORECASE)
    )
    cpm_inr_m = (
        re.search(r"(?:cpm|rate(?:\s*per\s*1k)?)\s*[:\-]?\s*(?:₹|rs\.?|inr)\s*(\d+(?:\.\d{1,2})?)", text, re.IGNORECASE)
        or re.search(r"(?:₹|rs\.?|inr)\s*(\d+(?:\.\d{1,2})?)\s*(?:/|per\s*)?(?:1k|1,000|cpm)\b", text, re.IGNORECASE)
    )
    fixed_m = (
        re.search(r"(?:fixed(?:\s*pay)?|flat(?:\s*pay)?|per\s*clip)\s*[:\-]?\s*\$\s*(\d+(?:\.\d{1,2})?)", text, re.IGNORECASE)
        or re.search(r"\$\s*(\d+(?:\.\d{1,2})?)\s*(?:fixed|per clip|flat)\b", text, re.IGNORECASE)
    )
    budget_m = re.search(r"(?:budget|pool|prize|remaining)\s*[:\-]?\s*\$\s*([\d,]+(?:\.\d{1,2})?)", text, re.IGNORECASE)
    min_views_m = re.search(r"(?:min(?:imum)?\s*views?)\s*[:\-]?\s*([\d,]+)", text, re.IGNORECASE)
    max_clip_m = re.search(r"(?:max(?:imum)?\s*payout|cap(?:\s*per\s*clip)?)\s*[:\-]?\s*\$\s*([\d,]+(?:\.\d{1,2})?)", text, re.IGNORECASE)
    dur_m = re.search(r"(\d{1,2})\s*[-–to]+\s*(\d{2,3})\s*(?:s|sec|seconds)\b", text, re.IGNORECASE)

    unverified: list[str] = []
    cpm_usd = 0.0
    if cpm_usd_m:
        cpm_usd = float(cpm_usd_m.group(1))
    elif cpm_inr_m:
        cpm_usd = round(float(cpm_inr_m.group(1)) / 84.0, 2)
        unverified.append("inr_to_usd_exchange_rate")
    else:
        unverified.append("cpm_usd")

    fixed_pay = float(fixed_m.group(1)) if fixed_m else 0.0
    total_budget = float(budget_m.group(1).replace(",", "")) if budget_m else 0.0
    if total_budget <= 0:
        unverified.append("remaining_budget_usd")
    min_views = int(min_views_m.group(1).replace(",", "")) if min_views_m else 1000
    max_per_clip = float(max_clip_m.group(1).replace(",", "")) if max_clip_m else None
    min_dur = int(dur_m.group(1)) if dur_m else 20
    max_dur = int(dur_m.group(2)) if dur_m else 60

    hashtags = sorted(set(re.findall(r"(#[A-Za-z0-9_]{2,40})", text)))[:12]
    mentions = sorted({m.rstrip(".,;:)") for m in re.findall(r"(@[A-Za-z0-9_.]{2,40})", text) if m.rstrip(".,;:)")})[:8]
    urls = sorted({u.rstrip(".,;:)>]") for u in re.findall(r"https?://[^\s)\]>]+", text) if u.rstrip(".,;:)>]")})[:6]

    if "tiktok" in lower and "youtube" not in lower and "instagram" not in lower:
        platform = "tiktok"
    elif ("youtube" in lower or "shorts" in lower) and "reels" not in lower:
        platform = "youtube_shorts"
    elif ("instagram" in lower or "reels" in lower) and "shorts" not in lower:
        platform = "instagram_reels"
    else:
        platform = "multi"

    def _parse_geo_codes(raw_geo: str) -> list[str]:
        alias = {"INDIA": "IN", "USA": "US", "UK": "GB", "GLOBAL": "GLOBAL", "WORLDWIDE": "GLOBAL"}
        codes: list[str] = []
        for tok in re.split(r"[\s,/]+", raw_geo.upper().strip()):
            tok = tok.strip()
            if not tok:
                continue
            mapped = alias.get(tok, tok)
            if mapped == "GLOBAL" or (len(mapped) == 2 and mapped.isalpha()):
                if mapped not in codes:
                    codes.append(mapped)
        return codes

    creator_label_m = re.search(
        r"(?:^|[|\n])\s*creator(?:\s+countr(?:y|ies)|\s+geo)?\s*[:\-]\s*([^|\n]+)",
        text,
        re.IGNORECASE,
    )
    creator_allowed = ["GLOBAL"]
    creator_restricted: list[str] = []
    if creator_label_m and _parse_geo_codes(creator_label_m.group(1)):
        creator_allowed = _parse_geo_codes(creator_label_m.group(1))
    elif "us creators only" in lower or "usa creators only" in lower:
        creator_allowed = ["US"]
        creator_restricted = ["IN"]
    elif "india only" in lower or "indian creators" in lower or "upi" in lower:
        creator_allowed = ["IN"]
    else:
        unverified.append("creator_country_eligibility")

    audience_label_m = re.search(
        r"(?:^|[|\n])\s*audience(?:\s+countr(?:y|ies)|\s+geo)?\s*[:\-]\s*([^|\n]+)",
        text,
        re.IGNORECASE,
    )
    audience_allowed = ["GLOBAL"]
    if audience_label_m and _parse_geo_codes(audience_label_m.group(1)):
        audience_allowed = _parse_geo_codes(audience_label_m.group(1))
    elif "us audience" in lower or "tier 1 audience" in lower or "usa viewers" in lower:
        audience_allowed = ["US", "CA", "GB", "AU"]
    else:
        unverified.append("audience_country_eligibility")

    music_policy = "original_only" if "no background music" in lower or "original audio only" in lower else "unknown"
    if music_policy == "unknown":
        unverified.append("music_policy")

    disclosure_required = ("#ad" in lower or "paid partnership" in lower or "disclosure" in lower)
    if not disclosure_required:
        unverified.append("disclosure_required")

    mkt_label_m = re.search(r"(?:^|[|\n])\s*marketplace\s*[:\-]\s*([^|\n]+)", text, re.IGNORECASE)
    resolved_marketplace = marketplace_name
    if mkt_label_m:
        raw_mkt = mkt_label_m.group(1).strip().lower().replace(" ", "_")
        if "musubi" in raw_mkt:
            resolved_marketplace = "musubi"
        elif "vyro" in raw_mkt:
            resolved_marketplace = "vyro"
        elif "clipster" in raw_mkt:
            resolved_marketplace = "clipster"
        elif "clipgrow" in raw_mkt:
            resolved_marketplace = "clipgrow"
        elif "clippingalpha" in raw_mkt or "alpha" in raw_mkt:
            resolved_marketplace = "clippingalpha"
        elif "whop" in raw_mkt or "content_rewards" in raw_mkt:
            resolved_marketplace = "content_rewards"
        elif raw_mkt:
            resolved_marketplace = raw_mkt[:64]

    title_label_m = re.search(r"(?:^|[|\n])\s*(?:title|campaign(?:\s+name)?)\s*[:\-]\s*([^|\n]+)", text, re.IGNORECASE)
    first_line = next((ln.strip() for ln in text.splitlines() if ln.strip()), "Imported Campaign")
    if title_label_m:
        parsed_title = title_label_m.group(1).strip()
    elif "|" in first_line:
        parsed_title = first_line.split("|", 1)[0].strip() or first_line
    else:
        parsed_title = first_line
    return {
        "title": (title or parsed_title)[:250],
        "brand_name": (brand_name or resolved_marketplace.replace("_", " ").title())[:120],
        "source_type": "assisted_import",
        "marketplace_name": resolved_marketplace,
        "campaign_url": campaign_url or (urls[0] if urls else None),
        "platform": platform,
        "advertised_cpm_usd": cpm_usd,
        "cpm_usd": cpm_usd,
        "fixed_pay_usd": fixed_pay,
        "total_budget_usd": total_budget,
        "remaining_budget_usd": total_budget,
        "max_payout_per_clip_usd": max_per_clip,
        "min_views_for_payout": min_views,
        "min_clip_duration_sec": max(3, min(180, min_dur)),
        "max_clip_duration_sec": max(5, min(300, max(min_dur + 5, max_dur))),
        "required_hashtags": hashtags,
        "required_mentions": mentions,
        "approved_source_urls": urls,
        "creator_allowed_countries": creator_allowed,
        "creator_restricted_countries": creator_restricted,
        "audience_allowed_countries": audience_allowed,
        "music_policy": music_policy,
        "disclosure_required": disclosure_required,
        "unverified_fields": unverified,
        "eligibility_requirements": text[:1500],
        "last_verified_at": _utcnow(),
    }


class CampaignService:
    """Module 1: Campaign Intelligence discovery, rule modeling, and ranking."""

    def __init__(self, db: DatabaseManager, authenticated_feed_url: str = "") -> None:
        self.authenticated_feed_url = authenticated_feed_url
        self.db = db

    def list_campaigns(
        self,
        user_country: str | None = None,
        include_inactive: bool = True,
        *,
        creator_country: str = "IN",
        audience_country: str = "GLOBAL",
    ) -> list[dict[str, Any]]:
        with self.db.session() as session:
            rows = session.scalars(select(Campaign)).all()
            serialized = [
                serialize_campaign(
                    row,
                    user_country=user_country,
                    creator_country=creator_country,
                    audience_country=audience_country,
                )
                for row in rows
            ]

        if not include_inactive:
            serialized = [c for c in serialized if c["eligible_for_user"]]

        serialized.sort(
            key=lambda c: (
                1 if c["eligible_for_user"] else 0,
                c["risk_adjusted_rev_per_hour_usd"],
                c["est_revenue_per_hour_usd"],
                c["remaining_budget_usd"],
            ),
            reverse=True,
        )
        return serialized

    def get_campaign(
        self,
        campaign_id: int,
        user_country: str | None = None,
        *,
        creator_country: str = "IN",
        audience_country: str = "GLOBAL",
    ) -> dict[str, Any] | None:
        with self.db.session() as session:
            row = session.get(Campaign, campaign_id)
            if not row:
                return None
            return serialize_campaign(
                row,
                user_country=user_country,
                creator_country=creator_country,
                audience_country=audience_country,
            )

    def create_campaign(
        self,
        data: dict[str, Any],
        user_country: str | None = None,
        *,
        creator_country: str = "IN",
        audience_country: str = "GLOBAL",
    ) -> dict[str, Any]:
        allowed_legacy = data.get("allowed_countries", ["GLOBAL"])
        restricted_legacy = data.get("restricted_countries", [])
        creator_allowed = data.get("creator_allowed_countries", ["GLOBAL"])
        creator_restricted = data.get("creator_restricted_countries", [])
        audience_allowed = data.get("audience_allowed_countries", allowed_legacy)
        audience_restricted = data.get("audience_restricted_countries", restricted_legacy)
        with self.db.session() as session:
            campaign = Campaign(
                external_id=data.get("external_id"),
                title=data["title"].strip(),
                brand_name=data.get("brand_name", "").strip(),
                source_type=data.get("source_type", "manual"),
                marketplace_name=data.get("marketplace_name", "manual"),
                campaign_url=data.get("campaign_url"),
                platform=data.get("platform", "multi"),
                content_category=infer_content_category(
                    data.get("title", ""),
                    data.get("brand_name", ""),
                    f"{data.get('footage_rules', '')} {data.get('editing_rules', '')}",
                    data.get("content_category"),
                ),
                advertised_cpm_usd=data.get("advertised_cpm_usd"),
                cpm_usd=float(data.get("cpm_usd", 0.0)),
                fixed_pay_usd=float(data.get("fixed_pay_usd", 0.0)),
                total_budget_usd=float(data.get("total_budget_usd", 0.0)),
                remaining_budget_usd=float(
                    data["remaining_budget_usd"] if data.get("remaining_budget_usd") is not None else data.get("total_budget_usd", 0.0)
                ),
                payout_cap_usd=data.get("payout_cap_usd"),
                max_payout_per_clip_usd=data.get("max_payout_per_clip_usd"),
                min_views_for_payout=int(data.get("min_views_for_payout", 1000)),
                platform_fee_pct=float(data.get("platform_fee_pct", 0.0)),
                eligibility_requirements=data.get("eligibility_requirements", ""),
                social_account_requirements=data.get("social_account_requirements", ""),
                approved_source_urls_json=json.dumps(data.get("approved_source_urls", [])),
                payout_approval_requirements=data.get("payout_approval_requirements", ""),
                allowed_countries_json=json.dumps(allowed_legacy),
                restricted_countries_json=json.dumps(restricted_legacy),
                creator_allowed_countries_json=json.dumps(creator_allowed),
                creator_restricted_countries_json=json.dumps(creator_restricted),
                audience_allowed_countries_json=json.dumps(audience_allowed),
                audience_restricted_countries_json=json.dumps(audience_restricted),
                unverified_fields_json=json.dumps(data.get("unverified_fields", [])),
                min_clip_duration_sec=int(data.get("min_clip_duration_sec", 20)),
                max_clip_duration_sec=int(data.get("max_clip_duration_sec", 60)),
                aspect_ratio=data.get("aspect_ratio", "9:16"),
                disclosure_required=bool(data.get("disclosure_required", True)),
                disclosure_text=data.get("disclosure_text", "Paid Partnership • #ad"),
                required_hashtags_json=json.dumps(data.get("required_hashtags", [])),
                required_mentions_json=json.dumps(data.get("required_mentions", [])),
                watermark_allowed=bool(data.get("watermark_allowed", False)),
                overlay_logo_allowed=bool(data.get("overlay_logo_allowed", True)),
                music_policy=data.get("music_policy", "original_only"),
                forbidden_words_json=json.dumps(data.get("forbidden_words", [])),
                footage_rules=data.get("footage_rules", ""),
                editing_rules=data.get("editing_rules", ""),
                raw_metadata_json=data.get("raw_metadata_json", "{}"),
                estimated_avg_views_per_clip=int(data.get("estimated_avg_views_per_clip", 5000)),
                estimated_minutes_per_clip=float(data.get("estimated_minutes_per_clip", 15.0)),
                approval_probability=float(data.get("approval_probability", 1.0)),
                production_difficulty=str(data.get("production_difficulty", "medium")),
                starts_at=data.get("starts_at"),
                submission_deadline=data.get("submission_deadline"),
                expires_at=data.get("expires_at"),
                last_verified_at=data.get("last_verified_at") or _utcnow(),
                status=data.get("status", "active"),
            )
            session.add(campaign)
            session.flush()
            session.refresh(campaign)
            return serialize_campaign(
                campaign,
                user_country=user_country,
                creator_country=creator_country,
                audience_country=audience_country,
            )

    def update_campaign(
        self,
        campaign_id: int,
        updates: dict[str, Any],
        user_country: str | None = None,
        *,
        creator_country: str = "IN",
        audience_country: str = "GLOBAL",
    ) -> dict[str, Any]:
        json_field_map = {
            "allowed_countries": "allowed_countries_json",
            "restricted_countries": "restricted_countries_json",
            "creator_allowed_countries": "creator_allowed_countries_json",
            "creator_restricted_countries": "creator_restricted_countries_json",
            "audience_allowed_countries": "audience_allowed_countries_json",
            "audience_restricted_countries": "audience_restricted_countries_json",
            "unverified_fields": "unverified_fields_json",
            "required_hashtags": "required_hashtags_json",
            "required_mentions": "required_mentions_json",
            "forbidden_words": "forbidden_words_json",
            "approved_source_urls": "approved_source_urls_json",
        }
        with self.db.session() as session:
            campaign = session.get(Campaign, campaign_id)
            if campaign is None:
                raise KeyError(f"Campaign {campaign_id} not found.")
            for key, value in updates.items():
                if value is None and key not in ("payout_cap_usd", "max_payout_per_clip_usd", "expires_at", "submission_deadline", "starts_at", "campaign_url", "advertised_cpm_usd"):
                    continue
                if key in json_field_map:
                    setattr(campaign, json_field_map[key], json.dumps(value))
                elif hasattr(campaign, key):
                    setattr(campaign, key, value)
            session.flush()
            session.refresh(campaign)
            return serialize_campaign(
                campaign,
                user_country=user_country,
                creator_country=creator_country,
                audience_country=audience_country,
            )

    def delete_campaign(self, campaign_id: int) -> None:
        with self.db.session() as session:
            campaign = session.get(Campaign, campaign_id)
            if campaign is None:
                raise KeyError(f"Campaign {campaign_id} not found.")
            session.delete(campaign)

    def import_from_url(
        self,
        url: str,
        user_country: str | None = None,
        overrides: dict[str, Any] | None = None,
        *,
        creator_country: str = "IN",
        audience_country: str = "GLOBAL",
    ) -> dict[str, Any]:
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError("Only valid http:// or https:// public URLs are supported.")

        with httpx.Client(
            timeout=15.0,
            follow_redirects=True,
            headers={"User-Agent": "ClipFlowAI/0.1 (Local Creator Workstation)"},
        ) as client:
            resp = client.get(url)

        if resp.status_code in (401, 403, 407):
            raise PermissionError(
                f"Target URL returned HTTP {resp.status_code}. Authentication or access permission is required; "
                "ClipFlow AI never bypasses authentication or access controls. Please enter campaign terms manually."
            )
        if resp.status_code >= 400:
            raise RuntimeError(f"Failed to fetch public campaign URL (HTTP {resp.status_code}).")

        lower_body = resp.text[:6000].lower()
        if any(marker in lower_body for marker in ("cf-turnstile", "g-recaptcha", "hcaptcha", "verify you are human")):
            raise PermissionError(
                "Target page is protected by an anti-bot/CAPTCHA gate. ClipFlow AI refuses to bypass bot checks; "
                "please open it in your browser and import details manually."
            )

        fields = extract_campaign_fields_from_html(str(resp.url), resp.text)
        if overrides:
            fields.update({k: v for k, v in overrides.items() if v is not None})
        return self.create_campaign(
            fields,
            user_country=user_country,
            creator_country=creator_country,
            audience_country=audience_country,
        )

    def sync_from_feed(
        self,
        items: list[dict[str, Any]] | None = None,
        feed_url: str | None = None,
        api_key: str | None = None,
        user_country: str | None = None,
        *,
        creator_country: str = "IN",
        audience_country: str = "GLOBAL",
    ) -> dict[str, Any]:
        if items is None:
            if not feed_url:
                raise ValueError("Provide either feed_url or JSON items list.")
            parsed = urlparse(feed_url)
            if parsed.scheme not in ("http", "https"):
                raise ValueError("Feed URL must be http:// or https://.")
            headers = {"User-Agent": "ClipFlowAI/0.1"}
            if api_key:
                if feed_url != self.authenticated_feed_url or parsed.scheme != "https":
                    raise ValueError("Set CLIPFLOW_AUTHENTICATED_FEED_URL to this exact HTTPS feed before using the stored bearer token.")
                headers["Authorization"] = f"Bearer {api_key}"
            with httpx.Client(timeout=20.0, follow_redirects=not bool(api_key), headers=headers) as client:
                resp = client.get(feed_url)
            if resp.status_code in (401, 403):
                raise PermissionError(f"Campaign feed rejected credentials (HTTP {resp.status_code}).")
            resp.raise_for_status()
            payload = resp.json()
            if isinstance(payload, dict):
                items = payload.get("campaigns") or payload.get("items") or payload.get("data") or []
            elif isinstance(payload, list):
                items = payload
            else:
                raise ValueError("Unexpected JSON feed format.")

        created_count = 0
        updated_count = 0
        synced_ids: list[int] = []

        with self.db.session() as session:
            for raw in items:
                ext_id = str(raw.get("external_id") or raw.get("id") or "").strip() or None
                existing = None
                if ext_id:
                    existing = session.scalar(select(Campaign).where(Campaign.external_id == ext_id))

                if existing is None:
                    campaign = Campaign(
                        external_id=ext_id,
                        title=str(raw.get("title") or "Untitled Campaign")[:255],
                        brand_name=str(raw.get("brand_name") or raw.get("brand") or "")[:255],
                        source_type="api_feed",
                        marketplace_name=str(raw.get("marketplace_name") or "api_feed"),
                        campaign_url=raw.get("campaign_url") or raw.get("url"),
                        platform=str(raw.get("platform") or "multi"),
                        advertised_cpm_usd=raw.get("advertised_cpm_usd"),
                        cpm_usd=float(raw.get("cpm_usd") or raw.get("cpm") or 0.0),
                        fixed_pay_usd=float(raw.get("fixed_pay_usd") or 0.0),
                        total_budget_usd=float(raw.get("total_budget_usd") or raw.get("budget") or 0.0),
                        remaining_budget_usd=float(
                            raw.get("remaining_budget_usd")
                            if raw.get("remaining_budget_usd") is not None
                            else (raw.get("total_budget_usd") or raw.get("budget") or 0.0)
                        ),
                        payout_cap_usd=raw.get("payout_cap_usd"),
                        max_payout_per_clip_usd=raw.get("max_payout_per_clip_usd"),
                        min_views_for_payout=int(raw.get("min_views_for_payout") or 1000),
                        platform_fee_pct=float(raw.get("platform_fee_pct") or 0.0),
                        eligibility_requirements=str(raw.get("eligibility_requirements") or ""),
                        social_account_requirements=str(raw.get("social_account_requirements") or ""),
                        approved_source_urls_json=json.dumps(raw.get("approved_source_urls") or []),
                        payout_approval_requirements=str(raw.get("payout_approval_requirements") or ""),
                        allowed_countries_json=json.dumps(raw.get("allowed_countries") or ["GLOBAL"]),
                        restricted_countries_json=json.dumps(raw.get("restricted_countries") or []),
                        creator_allowed_countries_json=json.dumps(raw.get("creator_allowed_countries") or ["GLOBAL"]),
                        creator_restricted_countries_json=json.dumps(raw.get("creator_restricted_countries") or []),
                        audience_allowed_countries_json=json.dumps(
                            raw.get("audience_allowed_countries") or raw.get("allowed_countries") or ["GLOBAL"]
                        ),
                        audience_restricted_countries_json=json.dumps(
                            raw.get("audience_restricted_countries") or raw.get("restricted_countries") or []
                        ),
                        unverified_fields_json=json.dumps(raw.get("unverified_fields") or []),
                        min_clip_duration_sec=int(raw.get("min_clip_duration_sec") or 20),
                        max_clip_duration_sec=int(raw.get("max_clip_duration_sec") or 60),
                        disclosure_required=bool(raw.get("disclosure_required", True)),
                        disclosure_text=str(raw.get("disclosure_text") or "Paid Partnership • #ad"),
                        required_hashtags_json=json.dumps(raw.get("required_hashtags") or []),
                        required_mentions_json=json.dumps(raw.get("required_mentions") or []),
                        watermark_allowed=bool(raw.get("watermark_allowed", False)),
                        overlay_logo_allowed=bool(raw.get("overlay_logo_allowed", True)),
                        music_policy=str(raw.get("music_policy") or "original_only"),
                        forbidden_words_json=json.dumps(raw.get("forbidden_words") or []),
                        footage_rules=str(raw.get("footage_rules") or ""),
                        editing_rules=str(raw.get("editing_rules") or ""),
                        raw_metadata_json=raw.get("raw_metadata_json") if isinstance(raw.get("raw_metadata_json"), str) else json.dumps(raw.get("raw_metadata") or {}),
                        estimated_avg_views_per_clip=int(raw.get("estimated_avg_views_per_clip") or 5000),
                        estimated_minutes_per_clip=float(raw.get("estimated_minutes_per_clip") or 15.0),
                        approval_probability=float(raw.get("approval_probability") or 1.0),
                        production_difficulty=str(raw.get("production_difficulty") or "medium"),
                        submission_deadline=raw.get("submission_deadline"),
                        last_verified_at=_utcnow(),
                        status=str(raw.get("status") or "active"),
                    )
                    if raw.get("starts_at"):
                        campaign.starts_at = datetime.fromisoformat(str(raw["starts_at"]).replace("Z", "+00:00"))
                    if raw.get("expires_at"):
                        try:
                            campaign.expires_at = datetime.fromisoformat(str(raw["expires_at"]).replace("Z", "+00:00"))
                        except ValueError:
                            pass
                    session.add(campaign)
                    session.flush()
                    synced_ids.append(campaign.id)
                    created_count += 1
                else:
                    existing.title = str(raw.get("title") or existing.title)[:255]
                    if raw.get("advertised_cpm_usd") is not None:
                        existing.advertised_cpm_usd = float(raw["advertised_cpm_usd"])
                    if raw.get("cpm_usd") is not None or raw.get("cpm") is not None:
                        existing.cpm_usd = float(raw["cpm_usd"] if raw.get("cpm_usd") is not None else raw["cpm"])
                    if raw.get("fixed_pay_usd") is not None:
                        existing.fixed_pay_usd = float(raw["fixed_pay_usd"])
                    if raw.get("platform_fee_pct") is not None:
                        existing.platform_fee_pct = float(raw["platform_fee_pct"])
                    if raw.get("max_payout_per_clip_usd") is not None:
                        existing.max_payout_per_clip_usd = float(raw["max_payout_per_clip_usd"])
                    if raw.get("total_budget_usd") is not None:
                        existing.total_budget_usd = float(raw["total_budget_usd"])
                    if raw.get("remaining_budget_usd") is not None:
                        existing.remaining_budget_usd = float(raw["remaining_budget_usd"])
                    if raw.get("creator_allowed_countries"):
                        existing.creator_allowed_countries_json = json.dumps(raw["creator_allowed_countries"])
                    if raw.get("audience_allowed_countries"):
                        existing.audience_allowed_countries_json = json.dumps(raw["audience_allowed_countries"])
                    if raw.get("unverified_fields") is not None:
                        existing.unverified_fields_json = json.dumps(raw["unverified_fields"])
                    if raw.get("raw_metadata_json") is not None or raw.get("raw_metadata") is not None:
                        existing.raw_metadata_json = (
                            raw["raw_metadata_json"]
                            if isinstance(raw.get("raw_metadata_json"), str)
                            else json.dumps(raw.get("raw_metadata") or {})
                        )
                    if raw.get("campaign_url"):
                        existing.campaign_url = raw["campaign_url"]
                    if raw.get("platform"):
                        existing.platform = str(raw["platform"])
                    existing.last_verified_at = _utcnow()
                    if raw.get("status"):
                        existing.status = str(raw["status"])
                    if raw.get("starts_at"):
                        existing.starts_at = datetime.fromisoformat(str(raw["starts_at"]).replace("Z", "+00:00"))
                    if raw.get("expires_at"):
                        try:
                            existing.expires_at = datetime.fromisoformat(str(raw["expires_at"]).replace("Z", "+00:00"))
                        except ValueError:
                            pass
                    session.flush()
                    synced_ids.append(existing.id)
                    updated_count += 1

        return {
            "created": created_count,
            "updated": updated_count,
            "synced_ids": synced_ids,
            "user_country": user_country or creator_country,
            "creator_country": user_country or creator_country,
            "audience_country": audience_country,
        }

    def import_assisted(
        self,
        brief_text: str,
        *,
        marketplace_name: str = "manual",
        campaign_url: str | None = None,
        title: str | None = None,
        brand_name: str | None = None,
        overrides: dict[str, Any] | None = None,
        user_country: str | None = None,
        creator_country: str = "IN",
        audience_country: str = "GLOBAL",
    ) -> dict[str, Any]:
        fields = parse_assisted_brief(
            brief_text,
            marketplace_name=marketplace_name,
            campaign_url=campaign_url,
            title=title,
            brand_name=brand_name,
        )
        if overrides:
            fields.update({k: v for k, v in overrides.items() if v is not None})
        return self.create_campaign(
            fields,
            user_country=user_country,
            creator_country=creator_country,
            audience_country=audience_country,
        )

    def sync_open_market_index(
        self,
        *,
        items: list[dict[str, Any]] | None = None,
        index_url: str | None = None,
        marketplace_filter: str | None = None,
        max_items: int = 15,
        hydrate_official_pages: bool = True,
        include_regulated: bool = False,
        user_country: str | None = None,
        creator_country: str = "IN",
        audience_country: str = "GLOBAL",
    ) -> dict[str, Any]:
        """
        Import permitted public CC BY 4.0 open market data (ClippingAlpha/clipping-market-data).
        Supports live monthly campaign CSVs (`data/csv/campaigns-YYYY-MM.csv`), official ClippingAlpha
        campaign page hydration, and structured JSON payloads. Never fabricates missing compliance
        terms, budgets, or geography rules.
        """
        attribution = "Data: ClippingAlpha (clippingalpha.com)"
        attribution_url = "https://clippingalpha.com/data"
        license_name = "CC BY 4.0"
        license_url = "https://creativecommons.org/licenses/by/4.0/"
        resolved_source_url = index_url or ""
        checked_at = _utcnow().isoformat()

        raw_items = items
        if raw_items is None:
            now_utc = _utcnow()
            cur_ym = now_utc.strftime("%Y-%m")
            prev_dt = now_utc.replace(day=1) - timedelta(days=1)
            prev_ym = prev_dt.strftime("%Y-%m")
            candidate_urls = (
                [index_url]
                if index_url
                else [
                    f"https://raw.githubusercontent.com/ClippingAlpha/clipping-market-data/main/data/csv/campaigns-{cur_ym}.csv",
                    f"https://raw.githubusercontent.com/ClippingAlpha/clipping-market-data/main/data/csv/campaigns-{prev_ym}.csv",
                ]
            )
            for u in candidate_urls:
                parsed = urlparse(u)
                if parsed.scheme != "https" or not parsed.netloc:
                    raise ValueError("Open market index URL must be valid https:// URL.")

            raw_items = []
            with httpx.Client(
                timeout=20.0,
                follow_redirects=True,
                headers={"User-Agent": "ClipFlowAI/0.2 (+https://github.com/Ayan645/clipflow-ai)"},
            ) as client:
                # Best-effort read of ClippingAlpha CC BY 4.0 metadata & attribution
                try:
                    daily_resp = client.get("https://clippingalpha.com/data/market/daily.json")
                    if daily_resp.status_code < 400:
                        daily_meta = daily_resp.json()
                        attribution = str(daily_meta.get("attribution") or attribution)
                        attribution_url = str(daily_meta.get("documentation") or attribution_url)
                        license_name = str(daily_meta.get("license") or license_name)
                        license_url = str(daily_meta.get("license_url") or license_url)
                        checked_at = str(daily_meta.get("checked_at") or checked_at)
                except Exception:
                    pass

                resp = None
                for u in candidate_urls:
                    candidate_resp = client.get(u)
                    if candidate_resp.status_code < 400:
                        resp = candidate_resp
                        resolved_source_url = str(candidate_resp.url)
                        break
                    resp = candidate_resp
                if resp is None or resp.status_code >= 400:
                    code = resp.status_code if resp is not None else 502
                    raise RuntimeError(f"Failed to fetch public open index ({code}).")

                body_text = resp.text.lstrip()
                if body_text.startswith("{") or body_text.startswith("["):
                    data = resp.json()
                    if isinstance(data, dict):
                        attribution = str(data.get("attribution") or attribution)
                        license_name = str(data.get("license") or license_name)
                        license_url = str(data.get("license_url") or license_url)
                    raw_items = data if isinstance(data, list) else (data.get("campaigns") or data.get("items") or data.get("data") or [])
                else:
                    # ClippingAlpha official monthly CSV schema:
                    # checked_at,month,campaign_url,brand,campaign,round,campaign_type,board,pay_model,platforms,first_seen_at,ended_at,regulated
                    csv_rows = list(csv.DictReader(io.StringIO(resp.text)))
                    active_rows = []
                    for r in csv_rows:
                        if (r.get("ended_at") or "").strip():
                            continue
                        if not include_regulated and str(r.get("regulated") or "").lower() == "true":
                            continue
                        board_name = str(r.get("board") or "ClippingAlpha").strip()
                        mp_slug = board_name.lower().replace(" ", "_").replace(".", "_")
                        if marketplace_filter and marketplace_filter.lower() not in mp_slug and marketplace_filter.lower() not in board_name.lower():
                            continue
                        active_rows.append(r)

                    # Prioritize pure clipping/UGC campaigns before logo/music campaigns
                    type_priority = {"clipping": 0, "ugc": 1, "logo": 2, "music": 3}
                    active_rows.sort(
                        key=lambda r: (
                            type_priority.get(str(r.get("campaign_type") or "").lower(), 9),
                            str(r.get("first_seen_at") or ""),
                        )
                    )
                    selected_csv = active_rows[: max(1, min(50, int(max_items)))]

                    for r in selected_csv:
                        c_url = (r.get("campaign_url") or "").strip()
                        slug = c_url.rstrip("/").split("clippingalpha.com/campaigns/")[-1] if "clippingalpha.com/campaigns/" in c_url else c_url
                        ext_id = f"clippingalpha:{slug}".replace("/", ":")[:240]
                        plats_raw = [p.strip().lower() for p in (r.get("platforms") or "").split() if p.strip()]
                        if len(plats_raw) > 1:
                            plat = "multi"
                        elif plats_raw == ["youtube"]:
                            plat = "youtube_shorts"
                        elif plats_raw == ["instagram"]:
                            plat = "instagram_reels"
                        elif plats_raw == ["tiktok"]:
                            plat = "tiktok"
                        else:
                            plat = "multi"

                        board_name = str(r.get("board") or "ClippingAlpha").strip()
                        mp_slug = board_name.lower().replace(" ", "_").replace(".", "_")
                        title_str = str(r.get("campaign") or r.get("brand") or "Open Campaign").strip()

                        row_dict: dict[str, Any] = {
                            "external_id": ext_id,
                            "title": title_str,
                            "brand_name": str(r.get("brand") or board_name).strip(),
                            "marketplace_name": mp_slug,
                            "campaign_url": c_url,
                            "platform": plat,
                            "cpm_usd": 0.0,
                            "total_budget_usd": 0.0,
                            "remaining_budget_usd": 0.0,
                            "min_views_for_payout": 1000,
                            "music_policy": "unknown",
                            "disclosure_required": True,
                            "pay_model": str(r.get("pay_model") or "cpm"),
                            "campaign_type": str(r.get("campaign_type") or "clipping"),
                            "checked_at": str(r.get("checked_at") or checked_at),
                            "unverified_fields": [
                                "cpm_usd",
                                "remaining_budget_usd",
                                "creator_country_eligibility",
                                "audience_country_eligibility",
                                "music_policy",
                                "disclosure_required",
                            ],
                        }
                        if hydrate_official_pages and c_url.startswith("https://clippingalpha.com/"):
                            try:
                                page_resp = client.get(c_url)
                                if page_resp.status_code < 400:
                                    parsed_page = extract_campaign_fields_from_html(str(page_resp.url), page_resp.text)
                                    for k in (
                                        "cpm_usd",
                                        "advertised_cpm_usd",
                                        "platform_fee_pct",
                                        "max_payout_per_clip_usd",
                                        "total_budget_usd",
                                        "remaining_budget_usd",
                                        "min_views_for_payout",
                                        "creator_allowed_countries",
                                        "audience_allowed_countries",
                                        "disclosure_required",
                                        "unverified_fields",
                                        "eligibility_requirements",
                                        "submission_deadline",
                                        "status",
                                    ):
                                        if parsed_page.get(k) is not None:
                                            row_dict[k] = parsed_page[k]
                            except Exception:
                                pass
                        raw_items.append(row_dict)

        normalized: list[dict[str, Any]] = []
        for idx, row in enumerate(raw_items):
            mp = str(row.get("marketplace") or row.get("platform_name") or row.get("marketplace_name") or "clippingalpha").lower()
            if marketplace_filter and marketplace_filter.lower() not in mp:
                continue
            unverified = list(row.get("unverified_fields") or [])
            cpm_val = float(row.get("cpm_usd") or row.get("cpm") or 0.0)
            budget_rem = float(
                row.get("remaining_budget_usd")
                if row.get("remaining_budget_usd") is not None
                else (row.get("total_budget_usd") or row.get("budget_usd") or row.get("budget") or 0.0)
            )
            if cpm_val <= 0 and "cpm_usd" not in unverified:
                unverified.append("cpm_usd")
            if budget_rem <= 0 and "remaining_budget_usd" not in unverified:
                unverified.append("remaining_budget_usd")
            if not row.get("creator_allowed_countries") and "creator_country_eligibility" not in unverified:
                unverified.append("creator_country_eligibility")
            if not row.get("audience_allowed_countries") and "audience_country_eligibility" not in unverified:
                unverified.append("audience_country_eligibility")
            if not row.get("music_policy") and "music_policy" not in unverified:
                unverified.append("music_policy")
            meta_payload = {
                "attribution_text": f"{attribution} — {license_name}",
                "attribution_url": attribution_url,
                "license": license_name,
                "license_url": license_url,
                "source_index_url": resolved_source_url,
                "checked_at": row.get("checked_at") or checked_at,
                "campaign_type": row.get("campaign_type"),
                "pay_model": row.get("pay_model"),
            }
            normalized.append(
                {
                    "external_id": str(row.get("external_id") or row.get("id") or f"openidx_{mp}_{idx}"),
                    "title": str(row.get("title") or row.get("name") or f"Open Campaign #{idx + 1}")[:255],
                    "brand_name": str(row.get("brand_name") or row.get("creator") or row.get("brand") or mp)[:255],
                    "marketplace_name": mp,
                    "campaign_url": row.get("campaign_url") or row.get("url"),
                    "platform": str(row.get("platform") or "multi").lower(),
                    "advertised_cpm_usd": float(row.get("advertised_cpm_usd") or cpm_val),
                    "cpm_usd": cpm_val,
                    "fixed_pay_usd": float(row.get("fixed_pay_usd") or 0.0),
                    "platform_fee_pct": float(row.get("platform_fee_pct") or 0.0),
                    "max_payout_per_clip_usd": row.get("max_payout_per_clip_usd"),
                    "total_budget_usd": float(row.get("total_budget_usd") or row.get("budget_usd") or row.get("budget") or 0.0),
                    "remaining_budget_usd": budget_rem,
                    "min_views_for_payout": int(row.get("min_views_for_payout") or row.get("min_views") or 1000),
                    "creator_allowed_countries": row.get("creator_allowed_countries") or ["GLOBAL"],
                    "audience_allowed_countries": row.get("audience_allowed_countries") or ["GLOBAL"],
                    "disclosure_required": bool(row.get("disclosure_required", True)),
                    "eligibility_requirements": str(row.get("eligibility_requirements") or ""),
                    "unverified_fields": sorted(set(unverified)),
                    "music_policy": str(row.get("music_policy") or "unknown"),
                    "submission_deadline": row.get("submission_deadline"),
                    "status": str(row.get("status") or "active"),
                    "raw_metadata": meta_payload,
                }
            )
        sync_res = self.sync_from_feed(
            items=normalized,
            user_country=user_country,
            creator_country=creator_country,
            audience_country=audience_country,
        )
        sync_res["attribution"] = attribution
        sync_res["attribution_url"] = attribution_url
        sync_res["license"] = license_name
        sync_res["license_url"] = license_url
        sync_res["source_url"] = resolved_source_url
        sync_res["checked_at"] = checked_at
        return sync_res

    def get_daily_opportunities(
        self,
        *,
        creator_country: str = "IN",
        audience_country: str = "GLOBAL",
        eligible_only: bool = True,
        min_rev_per_hour: float = 0.0,
        platform: str | None = None,
        marketplace: str | None = None,
        max_difficulty: str | None = None,
        content_category: str | None = None,
        hide_unverified: bool = False,
        search: str | None = None,
    ) -> list[dict[str, Any]]:
        diff_rank = {"low": 1, "medium": 2, "high": 3}
        campaigns = self.list_campaigns(
            user_country=creator_country,
            include_inactive=not eligible_only,
            creator_country=creator_country,
            audience_country=audience_country,
        )
        out: list[dict[str, Any]] = []
        q = (search or "").strip().lower()
        cat_filter = (content_category or "").strip().lower()
        max_diff_val = diff_rank.get((max_difficulty or "").lower(), 99)

        for c in campaigns:
            if c["risk_adjusted_rev_per_hour_usd"] < min_rev_per_hour:
                continue
            if platform and platform != "all" and c["platform"] not in {platform, "multi"}:
                continue
            if marketplace and marketplace != "all" and c.get("marketplace_name", "manual").lower() != marketplace.lower():
                continue
            if cat_filter and cat_filter != "all":
                if cat_filter == "longform_priority":
                    if c.get("content_category") not in HIGH_AUTOMATION_CATEGORIES:
                        continue
                elif c.get("content_category") != cat_filter:
                    continue
            if diff_rank.get(c.get("production_difficulty", "medium"), 2) > max_diff_val:
                continue
            if hide_unverified and c.get("unverified_fields"):
                continue
            if q and q not in f"{c['title']} {c['brand_name']} {c.get('marketplace_name', '')}".lower():
                continue

            actions: list[str] = []
            if not c["eligible_for_user"]:
                actions.append(f"Blocked: {', '.join(c['flags'])}")
            else:
                if "audience_country_eligibility" in (c.get("unverified_fields") or []):
                    actions.append("Verify audience geo rules — not all viewer countries qualify")
                if c.get("unverified_fields"):
                    actions.append(f"Verify terms: {', '.join(c['unverified_fields'])}")
                if c.get("budget_health") == "low_budget":
                    actions.append("Low remaining pool — prioritize fast turnarounds")
                if not c.get("unverified_fields") and c.get("budget_health") == "healthy":
                    actions.append("High-confidence fit — launch Autopilot production")

            reason = (
                f"${c['risk_adjusted_rev_per_hour_usd']:.2f}/hr risk-adj (${c['net_cpm_usd']:.2f} net CPM"
                + (f" + ${c['fixed_pay_usd']:.2f} fixed" if c["fixed_pay_usd"] > 0 else "")
                + f", {int(c['approval_probability'] * 100)}% est. approval, {c['production_difficulty']} effort)"
            )
            c["recommendation_reason"] = reason
            c["action_items"] = actions
            out.append(c)
        return out
