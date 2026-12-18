"""Optional loader for the compiled Rust `clipflow_native` PyO3 extension."""

from __future__ import annotations

from functools import lru_cache
import importlib
import importlib.util
from pathlib import Path
from types import ModuleType
import os


def _candidate_binaries() -> list[Path]:
    repo_root = Path(__file__).resolve().parents[3]
    out: list[Path] = []
    env_path = os.environ.get("CLIPFLOW_NATIVE_LIB")
    if env_path:
        out.append(Path(env_path))
    rel = repo_root / "rust" / "target" / "release"
    out.extend([
        rel / "clipflow_native.so",
        rel / "libclipflow_native.dylib",
        rel / "clipflow_native.pyd",
    ])
    return out


@lru_cache(maxsize=1)
def get_native() -> ModuleType | None:
    """Return compiled `clipflow_native` module if installed/built, else None."""
    if os.environ.get("CLIPFLOW_DISABLE_RUST", "").strip().lower() in {"1", "true", "yes"}:
        return None
    try:
        return importlib.import_module("clipflow_native")
    except Exception:
        pass
    for path in _candidate_binaries():
        if not path.is_file():
            continue
        try:
            spec = importlib.util.spec_from_file_location("clipflow_native", str(path))
            if spec and spec.loader:
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                return mod
        except Exception:
            continue
    return None
