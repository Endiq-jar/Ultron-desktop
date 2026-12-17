"""Secure credential storage separated from ordinary configuration.

Storage backend priority:
1. ``keyring`` package (uses Windows Credential Manager on Windows, Secret Service /
   Keychain on Linux/macOS when configured).
2. On Windows without ``keyring``: native Win32 Credential Manager via ``ctypes``
   (``advapi32.dll`` ``CredWriteW`` / ``CredReadW`` / ``CredDeleteW``).
3. Fallback: owner-only (``0600`` on POSIX) JSON secrets file in ``data/.secrets.json``
   (excluded from git via ``.gitignore``; never placed inside ``config.json``).

Environment variables ``ARENA_API_KEY``, ``GEMINI_API_KEY``, ``GROQ_API_KEY``, and ``OPENROUTER_API_KEY``
are honored as read fallbacks when no key is explicitly saved in the credential store.
"""

from __future__ import annotations

import json
import os
import stat
import sys
import tempfile
from pathlib import Path

from . import DATA_DIR
from .exceptions import CredentialError
from .logger import (
    get_logger,
    register_secret_for_redaction,
    unregister_secret_for_redaction,
)

logger = get_logger("credentials")

SERVICE_NAME = "ULTRON_Windows_Assistant"
KEY_GEMINI_API = "gemini_api_key"
ENV_GEMINI_API = "GEMINI_API_KEY"
KEY_OPENROUTER_API = "openrouter_api_key"
ENV_OPENROUTER_API = "OPENROUTER_API_KEY"
KEY_GROQ_API = "groq_api_key"
ENV_GROQ_API = "GROQ_API_KEY"
KEY_ARENA_API = "arena_api_key"
ENV_ARENA_API = "ARENA_API_KEY"


class _Win32CredentialBackend:
    """Zero-dependency Windows Credential Manager wrapper using advapi32.dll."""

    CRED_TYPE_GENERIC = 1
    CRED_PERSIST_LOCAL_MACHINE = 2

    def __init__(self) -> None:
        if sys.platform != "win32":
            raise RuntimeError("Win32 backend is Windows-only.")
        import ctypes
        from ctypes import wintypes

        self._ctypes = ctypes
        self._wintypes = wintypes
        self._advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)

        class FILETIME(ctypes.Structure):
            _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]

        class CREDENTIALW(ctypes.Structure):
            _fields_ = [
                ("Flags", wintypes.DWORD),
                ("Type", wintypes.DWORD),
                ("TargetName", wintypes.LPWSTR),
                ("Comment", wintypes.LPWSTR),
                ("LastWritten", FILETIME),
                ("CredentialBlobSize", wintypes.DWORD),
                ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
                ("Persist", wintypes.DWORD),
                ("AttributeCount", wintypes.DWORD),
                ("Attributes", ctypes.c_void_p),
                ("TargetAlias", wintypes.LPWSTR),
                ("UserName", wintypes.LPWSTR),
            ]

        self._CREDENTIALW = CREDENTIALW
        self._PCREDENTIALW = ctypes.POINTER(CREDENTIALW)

        self._advapi32.CredWriteW.argtypes = [ctypes.POINTER(CREDENTIALW), wintypes.DWORD]
        self._advapi32.CredWriteW.restype = wintypes.BOOL
        self._advapi32.CredReadW.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            ctypes.POINTER(self._PCREDENTIALW),
        ]
        self._advapi32.CredReadW.restype = wintypes.BOOL
        self._advapi32.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
        self._advapi32.CredDeleteW.restype = wintypes.BOOL
        self._advapi32.CredFree.argtypes = [ctypes.c_void_p]
        self._advapi32.CredFree.restype = None

    @staticmethod
    def _target(service: str, account: str) -> str:
        return f"{service}:{account}"

    def get(self, service: str, account: str) -> str | None:
        ctypes = self._ctypes
        cred_ptr = self._PCREDENTIALW()
        target = self._target(service, account)
        ok = self._advapi32.CredReadW(target, self.CRED_TYPE_GENERIC, 0, ctypes.byref(cred_ptr))
        if not ok:
            return None
        try:
            cred = cred_ptr.contents
            if not cred.CredentialBlob or cred.CredentialBlobSize == 0:
                return None
            raw = ctypes.string_at(cred.CredentialBlob, cred.CredentialBlobSize)
            return raw.decode("utf-16-le")
        finally:
            self._advapi32.CredFree(cred_ptr)

    def set(self, service: str, account: str, secret: str) -> None:
        ctypes = self._ctypes
        blob = secret.encode("utf-16-le")
        buf = (ctypes.c_ubyte * len(blob)).from_buffer_copy(blob)
        cred = self._CREDENTIALW()
        cred.Flags = 0
        cred.Type = self.CRED_TYPE_GENERIC
        cred.TargetName = self._target(service, account)
        cred.Comment = "ULTRON Assistant Credential"
        cred.CredentialBlobSize = len(blob)
        cred.CredentialBlob = ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte))
        cred.Persist = self.CRED_PERSIST_LOCAL_MACHINE
        cred.UserName = account
        ok = self._advapi32.CredWriteW(ctypes.byref(cred), 0)
        if not ok:
            err = ctypes.get_last_error()
            raise CredentialError(f"Windows Credential Manager write failed (WinError {err}).")

    def delete(self, service: str, account: str) -> None:
        target = self._target(service, account)
        self._advapi32.CredDeleteW(target, self.CRED_TYPE_GENERIC, 0)


class _KeyringBackend:
    """Wrapper around optional ``keyring`` package."""

    def __init__(self) -> None:
        import keyring  # type: ignore[import-not-found]
        from keyring.errors import KeyringError  # type: ignore[import-not-found]

        self._keyring = keyring
        self._KeyringError = KeyringError
        # Verify an actual usable backend is active (avoid headless Fail backend)
        backend_name = type(keyring.get_keyring()).__name__.lower()
        if "fail" in backend_name or "null" in backend_name:
            raise RuntimeError(f"No usable system keyring backend ({backend_name}).")
        self.backend_label = f"OS Credential Store ({type(keyring.get_keyring()).__name__})"

    def get(self, service: str, account: str) -> str | None:
        try:
            return self._keyring.get_password(service, account)
        except self._KeyringError:
            return None

    def set(self, service: str, account: str, secret: str) -> None:
        try:
            self._keyring.set_password(service, account, secret)
        except self._KeyringError as exc:
            raise CredentialError(f"System keyring write failed: {exc}") from exc

    def delete(self, service: str, account: str) -> None:
        try:
            self._keyring.delete_password(service, account)
        except Exception:
            pass


class _RestrictedFileBackend:
    """Owner-only local fallback secrets store (never merged into config.json)."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.backend_label = (
            "Local restricted secrets file (0600)"
            if os.name == "posix"
            else "Local secrets file (data/.secrets.json)"
        )

    def _read_all(self) -> dict[str, str]:
        if not self.path.exists():
            return {}
        try:
            raw = self.path.read_text(encoding="utf-8")
            data = json.loads(raw)
            if isinstance(data, dict):
                return {str(k): str(v) for k, v in data.items() if isinstance(v, str)}
        except (OSError, json.JSONDecodeError):
            logger.warning("Failed to parse local secrets store; ignoring unreadable contents.")
        return {}

    def _write_all(self, data: dict[str, str]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=".ultron_sec_", dir=str(self.path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(data, handle, indent=2)
            if os.name == "posix":
                os.chmod(tmp_name, stat.S_IRUSR | stat.S_IWUSR)
            os.replace(tmp_name, self.path)
            if os.name == "posix":
                os.chmod(self.path, stat.S_IRUSR | stat.S_IWUSR)
        except OSError as exc:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise CredentialError(f"Could not write local secrets store: {exc}") from exc

    def get(self, service: str, account: str) -> str | None:
        return self._read_all().get(f"{service}:{account}")

    def set(self, service: str, account: str, secret: str) -> None:
        data = self._read_all()
        data[f"{service}:{account}"] = secret
        self._write_all(data)

    def delete(self, service: str, account: str) -> None:
        data = self._read_all()
        key = f"{service}:{account}"
        if key in data:
            del data[key]
            self._write_all(data)


def sanitize_api_key(raw: str | None) -> str:
    """Trim whitespace, matching quotes, or accidental KEY= prefix from a pasted API key."""
    cleaned = (raw or "").strip()
    if not cleaned:
        return ""
    for prefix in ("GEMINI_API_KEY=", "GOOGLE_API_KEY=", "OPENROUTER_API_KEY=", "GROQ_API_KEY=", "ANTHROPIC_AUTH_TOKEN=", "API_KEY="):
        if cleaned.upper().startswith(prefix):
            cleaned = cleaned[len(prefix):].strip()
            break
    if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in ("'", '"'):
        cleaned = cleaned[1:-1].strip()
    return cleaned


class CredentialStore:
    """High-level interface for storing and retrieving ULTRON secrets."""

    def __init__(
        self,
        data_dir: Path | None = None,
        *,
        service_name: str = SERVICE_NAME,
        use_system_store: bool = True,
        fallback_path: Path | None = None,
    ) -> None:
        self.service_name = service_name
        self.data_dir = data_dir or DATA_DIR
        self._fallback = _RestrictedFileBackend(fallback_path or (self.data_dir / ".secrets.json"))
        self._backend: object | None = None
        self._session_cache: dict[str, str] = {}
        self.backend_name = self._fallback.backend_label

        if use_system_store:
            # Prefer keyring (cross-platform, uses Windows Credential Manager on Windows)
            try:
                kb = _KeyringBackend()
                self._backend = kb
                self.backend_name = kb.backend_label
            except Exception as exc:
                logger.info("keyring unavailable (%s); checking native platform backend.", exc)
                # On Windows fall back to direct Win32 Credential Manager via ctypes
                if sys.platform == "win32":
                    try:
                        wb = _Win32CredentialBackend()
                        self._backend = wb
                        self.backend_name = "Windows Credential Manager (Win32 API)"
                    except Exception as win_exc:
                        logger.warning("Win32 Credential Manager unavailable (%s); using local secrets file.", win_exc)
                        self._backend = None

    def get_secret(self, name: str, *, env_var: str | None = None) -> str:
        """Retrieve a secret string or '' if absent. Registers it for log redaction."""
        value: str | None = None
        if self._backend is not None:
            try:
                value = self._backend.get(self.service_name, name)  # type: ignore[attr-defined]
            except Exception as exc:
                logger.warning("System credential read failed for '%s' (%s); checking fallback.", name, exc)
                value = None
        if not value:
            value = self._fallback.get(self.service_name, name)
        if not value and env_var:
            value = os.environ.get(env_var)
        if not value:
            value = self._session_cache.get(name)

        cleaned = sanitize_api_key(value)
        if cleaned:
            self._session_cache[name] = cleaned
            register_secret_for_redaction(cleaned)
        return cleaned

    def set_secret(self, name: str, value: str) -> str:
        """Persist a secret securely, verify read-back, and return the active backend label."""
        cleaned = sanitize_api_key(value)
        if not cleaned:
            raise CredentialError("Refusing to overwrite stored credential with an empty value.")

        previous = self.get_secret(name)
        register_secret_for_redaction(cleaned)
        self._session_cache[name] = cleaned

        stored_backend = ""
        if self._backend is not None:
            try:
                self._backend.set(self.service_name, name, cleaned)  # type: ignore[attr-defined]
                # Immediately verify read-back so silent backend failures never lose a key
                read_back = sanitize_api_key(
                    self._backend.get(self.service_name, name)  # type: ignore[attr-defined]
                )
                if read_back == cleaned:
                    stored_backend = self.backend_name
                    # Clean up any leftover fallback copy when system store succeeds & verifies
                    self._fallback.delete(self.service_name, name)
                else:
                    logger.warning(
                        "System credential store '%s' did not return the saved secret on read-back; "
                        "falling back to local secrets file.",
                        self.backend_name,
                    )
            except Exception as exc:
                logger.warning(
                    "System credential store write failed (%s); using local fallback store.",
                    exc,
                )

        if not stored_backend:
            self._fallback.set(self.service_name, name, cleaned)
            verify_fb = sanitize_api_key(self._fallback.get(self.service_name, name))
            if verify_fb != cleaned:
                raise CredentialError("Failed to verify saved credential in local secrets store.")
            stored_backend = self._fallback.backend_label

        if previous and previous != cleaned:
            unregister_secret_for_redaction(previous)
        logger.info("Stored and verified credential '%s' using %s.", name, stored_backend)
        return stored_backend

    def delete_secret(self, name: str) -> None:
        """Remove a stored secret from all backends and session cache."""
        previous = self.get_secret(name)
        self._session_cache.pop(name, None)
        if self._backend is not None:
            try:
                self._backend.delete(self.service_name, name)  # type: ignore[attr-defined]
            except Exception:
                pass
        self._fallback.delete(self.service_name, name)
        if previous:
            unregister_secret_for_redaction(previous)
        logger.info("Cleared credential '%s'.", name)

    def get_arena_api_key(self) -> str:
        """Convenience accessor for the Arena.ai API key."""
        return self.get_secret(KEY_ARENA_API, env_var=ENV_ARENA_API)

    def set_arena_api_key(self, api_key: str) -> str:
        """Store Arena.ai key in OS credential storage or the protected fallback."""
        return self.set_secret(KEY_ARENA_API, api_key)

    def delete_arena_api_key(self) -> None:
        self.delete_secret(KEY_ARENA_API)

    def get_gemini_api_key(self) -> str:
        """Convenience accessor for the Gemini API key."""
        return self.get_secret(KEY_GEMINI_API, env_var=ENV_GEMINI_API)

    def set_gemini_api_key(self, api_key: str) -> str:
        """Convenience setter for the Gemini API key. Returns backend label used."""
        return self.set_secret(KEY_GEMINI_API, api_key)

    def delete_gemini_api_key(self) -> None:
        """Convenience deleter for the Gemini API key."""
        self.delete_secret(KEY_GEMINI_API)

    def has_gemini_api_key(self) -> bool:
        """Return True if a non-empty Gemini API key is available."""
        return bool(self.get_gemini_api_key())

    def get_gemini_key_source(self) -> str:
        """Describe where the active Gemini key comes from (without revealing the key)."""
        if self._backend is not None:
            try:
                if sanitize_api_key(self._backend.get(self.service_name, KEY_GEMINI_API)):  # type: ignore[attr-defined]
                    return self.backend_name
            except Exception:
                pass
        if sanitize_api_key(self._fallback.get(self.service_name, KEY_GEMINI_API)):
            return self._fallback.backend_label
        if sanitize_api_key(os.environ.get(ENV_GEMINI_API, "")):
            return f"Environment variable ({ENV_GEMINI_API})"
        if sanitize_api_key(self._session_cache.get(KEY_GEMINI_API, "")):
            return "Active session cache"
        return "Not configured"

    def get_openrouter_api_key(self) -> str:
        """Convenience accessor for the OpenRouter API key."""
        return self.get_secret(KEY_OPENROUTER_API, env_var=ENV_OPENROUTER_API)

    def set_openrouter_api_key(self, api_key: str) -> str:
        """Convenience setter for the OpenRouter API key. Returns backend label used."""
        return self.set_secret(KEY_OPENROUTER_API, api_key)

    def delete_openrouter_api_key(self) -> None:
        """Convenience deleter for the OpenRouter API key."""
        self.delete_secret(KEY_OPENROUTER_API)

    def has_openrouter_api_key(self) -> bool:
        """Return True if a non-empty OpenRouter API key is available."""
        return bool(self.get_openrouter_api_key())

    def get_openrouter_key_source(self) -> str:
        """Describe where the active OpenRouter key comes from (without revealing the key)."""
        if self._backend is not None:
            try:
                if sanitize_api_key(self._backend.get(self.service_name, KEY_OPENROUTER_API)):  # type: ignore[attr-defined]
                    return self.backend_name
            except Exception:
                pass
        if sanitize_api_key(self._fallback.get(self.service_name, KEY_OPENROUTER_API)):
            return self._fallback.backend_label
        if sanitize_api_key(os.environ.get(ENV_OPENROUTER_API, "")):
            return f"Environment variable ({ENV_OPENROUTER_API})"
        if sanitize_api_key(self._session_cache.get(KEY_OPENROUTER_API, "")):
            return "Active session cache"
        return "Not configured"

    def get_groq_api_key(self) -> str:
        """Convenience accessor for the Groq API key."""
        return self.get_secret(KEY_GROQ_API, env_var=ENV_GROQ_API)

    def set_groq_api_key(self, api_key: str) -> str:
        """Convenience setter for the Groq API key. Returns backend label used."""
        return self.set_secret(KEY_GROQ_API, api_key)

    def delete_groq_api_key(self) -> None:
        """Convenience deleter for the Groq API key."""
        self.delete_secret(KEY_GROQ_API)

    def has_groq_api_key(self) -> bool:
        """Return True if a non-empty Groq API key is available."""
        return bool(self.get_groq_api_key())

    def get_groq_key_source(self) -> str:
        """Describe where the active Groq key comes from without revealing it."""
        if self._backend is not None:
            try:
                if sanitize_api_key(self._backend.get(self.service_name, KEY_GROQ_API)):  # type: ignore[attr-defined]
                    return self.backend_name
            except Exception:
                pass
        if sanitize_api_key(self._fallback.get(self.service_name, KEY_GROQ_API)):
            return self._fallback.backend_label
        if sanitize_api_key(os.environ.get(ENV_GROQ_API, "")):
            return f"Environment variable ({ENV_GROQ_API})"
        if sanitize_api_key(self._session_cache.get(KEY_GROQ_API, "")):
            return "Active session cache"
        return "Not configured"
