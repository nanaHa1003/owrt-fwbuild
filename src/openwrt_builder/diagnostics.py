"""Stable error categories for public build diagnostics."""

from enum import Enum


class Diagnostic(Enum):
    MANIFEST_ENTRY = "Invalid manifest entry."
    MANIFEST_DUPLICATE = "Duplicate manifest package."
    REQUIRED_PACKAGE = "Missing required package."
    FORBIDDEN_PACKAGE = "Forbidden package present."
    CAPABILITIES = "Missing image capabilities."
    COMMAND = "Missing installed command."
    OVERLAY = "Installed overlay verification failed."
    DISABLED_SERVICE = "Missing or unexpectedly enabled service."
    FIT_PROPERTY = "Malformed FIT or missing node or property."
    FIT_REFERENCE = "Invalid FIT reference."
    FIT_IMAGE_TYPE = "Invalid FIT image type."
    FIT_DEFAULT = "Unexpected default FIT configuration."
    GPT_BOUNDS = "Invalid SD GPT header or bounds."
    GPT_TABLE = "Truncated or corrupt GPT partition table."


class ValidationFailure(ValueError):
    def __init__(self, diagnostic: Diagnostic, detail: str):
        super().__init__(detail)
        self.diagnostic = diagnostic


class BuildRequestError(ValueError):
    """An invalid build request with a fixed, public diagnostic."""


class PublicDiagnosticNote(str):
    """A note already reduced to public metadata by its producer."""
