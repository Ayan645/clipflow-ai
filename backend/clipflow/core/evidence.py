"""Versioned, source-clock observations shared by editing and analysis consumers."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

EVIDENCE_SCHEMA_VERSION = 1


class EvidenceModel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class EvidenceRegion(EvidenceModel):
    """Normalized bounds in display orientation, before any editorial crop."""

    x: float = Field(ge=0, le=1)
    y: float = Field(ge=0, le=1)
    width: float = Field(gt=0, le=1)
    height: float = Field(gt=0, le=1)

    @model_validator(mode="after")
    def within_frame(self):
        if self.x + self.width > 1.000001 or self.y + self.height > 1.000001:
            raise ValueError("Evidence region extends outside the source frame")
        return self


class EvidenceEvent(EvidenceModel):
    kind: str
    start_sec: float = Field(ge=0)
    end_sec: float | None = Field(default=None, ge=0)
    score: float | None = Field(default=None, ge=0, le=1)
    confidence: float | None = Field(default=None, ge=0, le=1)
    region: EvidenceRegion | None = None
    track_ref: str | None = None

    @model_validator(mode="after")
    def forward_interval(self):
        if self.end_sec is not None and self.end_sec <= self.start_sec:
            raise ValueError("Evidence interval must have positive duration")
        return self


class EvidenceLayer(EvidenceModel):
    analyzer: str
    status: Literal["complete", "partial", "unavailable"]
    sample_count: int = Field(ge=0)
    reason: str | None = None
    events: list[EvidenceEvent] = Field(default_factory=list)

    @model_validator(mode="after")
    def valid_coverage(self):
        if self.status == "complete" and (self.sample_count == 0 or self.reason):
            raise ValueError("Complete evidence requires samples and no outstanding gap")
        if self.status != "complete" and not self.reason:
            raise ValueError("Incomplete evidence requires a reason")
        if self.status == "unavailable" and (self.sample_count or self.events):
            raise ValueError("Unavailable evidence cannot contain observations")
        if any(left.start_sec > right.start_sec for left, right in zip(self.events, self.events[1:])):
            raise ValueError("Evidence events must be ordered by source time")
        return self


class EvidenceTimeline(EvidenceModel):
    schema_version: Literal[1] = EVIDENCE_SCHEMA_VERSION
    analyzer_version: str
    cache_key: str
    duration_sec: float | None = Field(default=None, gt=0)
    has_audio: bool | None = None
    video_stream_index: int | None = Field(default=None, ge=0)
    display_size: tuple[int, int] | None = None
    first_frame_sec: float | None = Field(default=None, ge=0)
    last_frame_sec: float | None = Field(default=None, ge=0)
    layers: dict[str, EvidenceLayer]

    def events_in(self, layer: str, start_sec: float, end_sec: float) -> list[EvidenceEvent]:
        """Return intersecting observations in the half-open source window, with original times."""
        if not 0 <= start_sec < end_sec:
            raise ValueError("Evidence query requires a non-empty source window")
        evidence = self.layers.get(layer)
        if evidence is None:
            return []
        return [
            event for event in evidence.events
            if event.start_sec < end_sec and
            (event.end_sec > start_sec if event.end_sec is not None else event.start_sec >= start_sec)
        ]
