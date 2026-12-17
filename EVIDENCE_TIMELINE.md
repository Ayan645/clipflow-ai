# Source evidence timeline V1

`clipflow.core.evidence.EvidenceTimeline` stores observations on the source presentation clock. It carries the selected video stream, display dimensions, frame coverage, and per-layer method, sample count and status. Events can represent points or half-open intervals. Regions use normalized coordinates in display orientation before editorial cropping. `score` describes the named measurement. Optional confidence and track references can be populated by later analyzers.

## Internal interface

```python
from clipflow.services.evidence import AnalysisProfile, EvidenceService

service = EvidenceService(settings.cache_dir / "evidence")
profile = AnalysisProfile(scene_threshold=27.0)
timeline = service.ensure(source_path, profile)
cuts = timeline.events_in("scenes", start_sec, end_sec)

# Safe for a preview or QC caller that cannot wait for analysis.
cached = service.get(source_path, profile)
```

Check the layer's status and time window before acting on observations. A complete layer with no events means the analyzer ran without observing a match. Unavailable layers include a reason. The timeline can return partial observations after a decoder interruption. `get()` reads valid persistent results without starting analysis and returns `None` on a miss. Source changes, an unwritable cache, or lock contention may raise an I/O or lock timeout exception.

FFmpeg maps the playable stream selected by ingestion and reports each proxy frame's presentation timestamp relative to the input start. Rotation is applied before analysis. PySceneDetect still inspects every proxy frame so sparse sampling does not skip hard cuts. The existing minimum scene length remains frame-based. OpenCV samples motion more often near cuts and larger changes. Motion is a frame difference signal. It cannot identify camera movement or estimate a camera transform. Letterbox bounds summarize sampled windows and should be confirmed on individual frames before cropping. The face layer uses the bundled frontal Haar cascade and has no identities, tracks, or calibrated confidence.

The cache key includes source filesystem identity and metadata, schema and analyzer versions, OpenCV and PySceneDetect versions, and the analysis profile. A shared path to the same file reuses evidence. Replacing the source conservatively invalidates it, including byte-identical copies. A per-key file lock deduplicates concurrent builds. The cache validates its schema and checksum, and publishes complete decode results by atomic replacement. Failed decodes and partial visual layers are retried on subsequent requests.

Moment selection reads the shared scene layer and mirrors rounded timestamps into the legacy cache format used by the renderer. The previous detector and scene cache remain available as a fallback when shared analysis is unavailable. The recommended next consumer is preview and render letterbox analysis, after adding parity tests that confirm mixed-aspect shots still use per-frame crop guards.

Audio stream presence is recorded. Audio activity, speech, tracking, OCR, HUD, other protected regions, saliency and semantic evidence are reserved for future analyzers. V1 adds no database migration, API endpoint or model dependency.
