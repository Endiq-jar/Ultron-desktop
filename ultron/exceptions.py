"""Typed exception hierarchy for ULTRON AI providers, config, and security."""

from __future__ import annotations


class UltronError(Exception):
    """Base error for all ULTRON application exceptions."""


class ConfigError(UltronError):
    """Raised when configuration values fail validation or persistence."""


class CredentialError(UltronError):
    """Raised when reading or writing secure credentials fails."""


class ProviderError(UltronError):
    """Base error raised by an AI provider backend."""

    def __init__(
        self,
        message: str,
        *,
        provider: str = "",
        status_code: int | None = None,
        recoverable: bool = True,
    ) -> None:
        super().__init__(message)
        self.provider = provider
        self.status_code = status_code
        self.recoverable = recoverable


class ProviderNotConfiguredError(ProviderError):
    """Raised when a provider lacks required credentials or model selection."""

    def __init__(self, message: str, *, provider: str = "") -> None:
        super().__init__(message, provider=provider, recoverable=True)


class AuthenticationError(ProviderError):
    """Raised when API authentication fails (e.g., invalid or unauthorized key)."""

    def __init__(
        self,
        message: str,
        *,
        provider: str = "",
        status_code: int | None = 401,
    ) -> None:
        super().__init__(message, provider=provider, status_code=status_code, recoverable=True)


class RateLimitError(ProviderError):
    """Raised when a provider rate limit or quota is exceeded."""

    def __init__(
        self,
        message: str,
        *,
        provider: str = "",
        status_code: int | None = 429,
    ) -> None:
        super().__init__(message, provider=provider, status_code=status_code, recoverable=True)


class ModelUnavailableError(ProviderError):
    """Raised when the requested model does not exist or is not available."""

    def __init__(
        self,
        message: str,
        *,
        provider: str = "",
        status_code: int | None = 404,
    ) -> None:
        super().__init__(message, provider=provider, status_code=status_code, recoverable=True)


class ProviderConnectionError(ProviderError):
    """Raised when the network or local provider service cannot be reached."""

    def __init__(self, message: str, *, provider: str = "") -> None:
        super().__init__(message, provider=provider, recoverable=True)


class ProviderTimeoutError(ProviderError):
    """Raised when a provider request times out."""

    def __init__(self, message: str, *, provider: str = "") -> None:
        super().__init__(message, provider=provider, recoverable=True)


class UserCancelledError(ProviderError):
    """Raised when the user explicitly cancels an in-flight request.

    Never triggers provider fallback in Hybrid mode.
    """

    def __init__(self, message: str = "Request cancelled by user.", *, provider: str = "") -> None:
        super().__init__(message, provider=provider, recoverable=False)


class SecurityRefusalError(ProviderError):
    """Raised when a request is refused due to safety or security policies.

    Never triggers provider fallback in Hybrid mode.
    """

    def __init__(self, message: str, *, provider: str = "") -> None:
        super().__init__(message, provider=provider, recoverable=False)


class ActionSecurityError(UltronError):
    """Raised when a requested PC action is denied by ULTRON's security policy."""
