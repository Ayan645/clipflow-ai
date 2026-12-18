from __future__ import annotations

import logging
from pathlib import Path
import time
from typing import Any

from clipflow.config import Settings

logger = logging.getLogger("clipflow.maintenance")


def cleanup_stale_staging_files(settings: Settings, max_age_sec: float = 0.0) -> dict[str, Any]:
    """Remove orphaned `.clipflow-*` temporary files left behind by interrupted tasks."""
    now = time.time()
    removed = 0
    freed_bytes = 0
    dirs = (
        settings.renders_dir,
        settings.audio_cache_dir,
        settings.sources_dir,
        settings.transcript_cache_dir,
        settings.scene_cache_dir,
        settings.models_dir,
        settings.exports_dir,
    )
    for directory in dirs:
        if not directory.exists():
            continue
        for staged in directory.glob(".clipflow-*"):
            if not staged.is_file():
                continue
            try:
                stat = staged.stat()
                if max_age_sec > 0 and (now - stat.st_mtime) < max_age_sec:
                    continue
                size = stat.st_size
                staged.unlink(missing_ok=True)
                removed += 1
                freed_bytes += size
            except OSError:
                pass
    return {"removed_files": removed, "freed_mb": round(freed_bytes / (1024 * 1024), 2)}


def _collect_evictable_cache_files(settings: Settings) -> list[tuple[int, float, int, Path]]:
    """
    Collect expendable cache files ordered by eviction priority (0=draft renders, 1=audio wav, 2=scene cache)
    then oldest modification timestamp. Never deletes final renders or transcript JSONs.
    """
    candidates: list[tuple[int, float, int, Path]] = []
    specs = [
        (0, settings.renders_dir, "*_draft.mp4"),
        (1, settings.audio_cache_dir, "*.wav"),
        (2, settings.scene_cache_dir, "*"),
        (3, settings.transcript_cache_dir, "*.blocks/*.json"),
    ]
    for priority, directory, pattern in specs:
        if not directory.exists():
            continue
        for path in directory.glob(pattern):
            if not path.is_file() or path.name.startswith(".clipflow-"):
                continue
            try:
                st = path.stat()
                candidates.append((priority, st.st_mtime, st.st_size, path))
            except OSError:
                continue
    candidates.sort(key=lambda item: (item[0], item[1]))
    return candidates


def enforce_cache_quota(settings: Settings) -> dict[str, Any]:
    """Enforce `settings.cache_max_gb` automatically by pruning oldest intermediate cache & draft files."""
    max_bytes = max(1024, int(float(settings.cache_max_gb) * (1024 ** 3)))
    tracked_dirs = (
        settings.audio_cache_dir,
        settings.scene_cache_dir,
        settings.transcript_cache_dir,
        settings.renders_dir,
        settings.exports_dir,
    )

    def _current_bytes() -> int:
        total = 0
        for d in tracked_dirs:
            if d.exists():
                for p in d.rglob("*"):
                    if p.is_file():
                        try:
                            total += p.stat().st_size
                        except OSError:
                            pass
        return total

    before_bytes = _current_bytes()
    freed_bytes = 0
    deleted_files = 0

    if before_bytes > max_bytes:
        for _prio, _mtime, size, path in _collect_evictable_cache_files(settings):
            if (before_bytes - freed_bytes) <= max_bytes:
                break
            try:
                path.unlink(missing_ok=True)
                freed_bytes += size
                deleted_files += 1
            except OSError:
                continue

    after_bytes = _current_bytes()
    if deleted_files > 0:
        logger.info(
            "Cache quota enforcement freed %.2f MB (%d files); usage %.2f/%.2f MB",
            freed_bytes / (1024 * 1024),
            deleted_files,
            after_bytes / (1024 * 1024),
            max_bytes / (1024 * 1024),
        )
    return {
        "quota_mb": round(max_bytes / (1024 * 1024), 2),
        "before_mb": round(before_bytes / (1024 * 1024), 2),
        "after_mb": round(after_bytes / (1024 * 1024), 2),
        "freed_mb": round(freed_bytes / (1024 * 1024), 2),
        "deleted_files": deleted_files,
    }
