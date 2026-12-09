from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import threading
from typing import Dict

from cryptography.fernet import Fernet, InvalidToken

logger = logging.getLogger("clipflow.secrets")

SERVICE_NAME = "ClipFlowAI"

# Known credential slots supported by ClipFlow AI
SUPPORTED_SECRET_KEYS: dict[str, str] = {
    "gemini_api_key": "Gemini API Key (Highlight Analysis)",
    "youtube_oauth_access_token": "YouTube Data API v3 Access Token",
    "youtube_oauth_refresh_token": "YouTube Data API v3 Refresh Token",
    "youtube_client_id": "YouTube OAuth Client ID",
    "youtube_client_secret": "YouTube OAuth Client Secret",
    "tiktok_access_token": "TikTok Content Posting API v2 Access Token",
    "instagram_access_token": "Instagram Graph API Access Token",
    "instagram_user_id": "Instagram Business/Creator Account ID",
    "campaign_feed_api_key": "Campaign Discovery Feed Bearer Token",
}


class SecretStore:
    """Secure credential storage using OS Keyring when available, backed by a Fernet-encrypted local vault."""

    def __init__(self, vault_file: Path, key_file: Path, use_keyring: bool = True) -> None:
        self._vault_file = vault_file
        self._key_file = key_file
        self._use_keyring = use_keyring
        self._lock = threading.Lock()

    def _keyring_available(self) -> bool:
        if not self._use_keyring:
            return False
        try:
            import keyring
            backend = keyring.get_keyring()
            # Avoid fail/null keyring backends silently acting as no-ops
            backend_name = type(backend).__name__.lower()
            if "fail" in backend_name or "null" in backend_name:
                return False
            return True
        except Exception:
            return False

    def _get_or_create_master_key(self) -> bytes:
        env_key = os.environ.get("CLIPFLOW_VAULT_KEY")
        if env_key:
            return env_key.encode("utf-8")

        if self._keyring_available():
            try:
                import keyring
                existing = keyring.get_password(SERVICE_NAME, "__vault_master_key__")
                if existing:
                    return existing.encode("utf-8")
                generated = Fernet.generate_key().decode("utf-8")
                keyring.set_password(SERVICE_NAME, "__vault_master_key__", generated)
                return generated.encode("utf-8")
            except Exception as exc:
                logger.warning("Keyring unavailable for master key, falling back to restricted keyfile: %s", exc)

        self._key_file.parent.mkdir(parents=True, exist_ok=True)
        if self._key_file.exists():
            return self._key_file.read_bytes().strip()

        generated_bytes = Fernet.generate_key()
        self._key_file.write_bytes(generated_bytes)
        try:
            os.chmod(self._key_file, 0o600)
        except OSError:
            pass
        return generated_bytes

    def _load_vault(self) -> Dict[str, str]:
        if not self._vault_file.exists():
            return {}
        raw = self._vault_file.read_bytes()
        if not raw:
            return {}
        fernet = Fernet(self._get_or_create_master_key())
        try:
            decrypted = fernet.decrypt(raw)
        except InvalidToken as exc:
            raise RuntimeError("Encrypted credential vault could not be decrypted with the current key.") from exc
        data = json.loads(decrypted.decode("utf-8"))
        return {str(k): str(v) for k, v in data.items()}

    def _save_vault(self, data: Dict[str, str]) -> None:
        self._vault_file.parent.mkdir(parents=True, exist_ok=True)
        fernet = Fernet(self._get_or_create_master_key())
        encrypted = fernet.encrypt(json.dumps(data).encode("utf-8"))
        self._vault_file.write_bytes(encrypted)
        try:
            os.chmod(self._vault_file, 0o600)
        except OSError:
            pass

    def set_secret(self, name: str, value: str) -> None:
        clean = value.strip()
        if not clean:
            raise ValueError(f"Secret '{name}' cannot be empty.")
        with self._lock:
            if self._keyring_available():
                try:
                    import keyring
                    keyring.set_password(SERVICE_NAME, name, clean)
                except Exception as exc:
                    logger.warning("Failed storing '%s' in OS keyring (%s); saving in encrypted vault.", name, exc)
            vault = self._load_vault()
            vault[name] = clean
            self._save_vault(vault)

    def get_secret(self, name: str) -> str | None:
        with self._lock:
            # Allow explicit environment override for headless CI/automation
            env_val = os.environ.get(f"CLIPFLOW_SECRET_{name.upper()}") or os.environ.get(name.upper())
            if env_val:
                return env_val.strip()

            vault = self._load_vault()
            if name in vault and vault[name]:
                return vault[name]

            if self._keyring_available():
                try:
                    import keyring
                    val = keyring.get_password(SERVICE_NAME, name)
                    if val:
                        return val
                except Exception:
                    pass
        return None

    def delete_secret(self, name: str) -> None:
        with self._lock:
            if self._keyring_available():
                try:
                    import keyring
                    keyring.delete_password(SERVICE_NAME, name)
                except Exception:
                    pass
            vault = self._load_vault()
            if name in vault:
                del vault[name]
                self._save_vault(vault)

    @staticmethod
    def mask_secret(value: str | None) -> str | None:
        if not value:
            return None
        if len(value) <= 8:
            return "•" * len(value)
        return f"{value[:4]}•••{value[-4:]}"

    def list_status(self) -> list[dict[str, object]]:
        backend = "os_keyring+fernet_vault" if self._keyring_available() else "fernet_vault"
        rows: list[dict[str, object]] = []
        for key, description in SUPPORTED_SECRET_KEYS.items():
            val = self.get_secret(key)
            rows.append(
                {
                    "key": key,
                    "description": description,
                    "configured": bool(val),
                    "masked_preview": self.mask_secret(val),
                    "storage_backend": backend,
                }
            )
        return rows
