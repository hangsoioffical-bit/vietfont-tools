"""Shield error types. Every error a caller can act on is a ShieldError subclass with a stable `code`."""
from __future__ import annotations


class ShieldError(Exception):
    """Base class. `code` is a stable machine-readable identifier; `details` a JSON-able dict."""

    code = 'shield_error'

    def __init__(self, message: str, **details):
        super().__init__(message)
        self.details = details

    def to_dict(self) -> dict:
        return {'code': self.code, 'message': str(self), 'details': self.details}


class InputRejected(ShieldError):
    """A font or document failed the intake checks (malformed, hostile, too large, unsupported)."""
    code = 'input_rejected'


class LimitExceeded(InputRejected):
    """Input exceeds a configured size or time limit."""
    code = 'limit_exceeded'


class UnsupportedFont(InputRejected):
    """A font feature Shield does not handle (e.g. CFF2 that cannot be converted, colour fonts)."""
    code = 'unsupported_font'


class LicenceRefused(ShieldError):
    """The font's embedding/licence permissions forbid the requested transformation."""
    code = 'licence_refused'


class MissingGlyphs(ShieldError):
    """The text uses characters the font cannot draw and the missing-glyph policy is 'error'."""
    code = 'missing_glyphs'


class FidelityFailure(ShieldError):
    """The fidelity gate found a visible difference between the original and the shielded rendering."""
    code = 'fidelity_failure'


class TraceError(ShieldError):
    """Problems in fingerprint issue/detect/verify (unknown document, bad key, corrupt registry...)."""
    code = 'trace_error'


class RegistryConflict(TraceError):
    """A registry write would reuse an identifier that must be unique (document id, copy record)."""
    code = 'registry_conflict'


class InvalidParameter(TraceError, InputRejected):
    """A safety-relevant parameter is out of its documented range (e.g. verify alpha)."""
    code = 'invalid_parameter'


class KeyMismatch(TraceError, InputRejected):
    """The issuer key given does not belong to the document's issuer in this registry."""
    code = 'key_mismatch'


class MalformedEvidence(TraceError, InputRejected):
    """Evidence that does not fit the document (wrong length, not numbers) or names an unknown document."""
    code = 'malformed_evidence'


class KeyNotFound(TraceError, InputRejected):
    """No issuer key file at the given path (read-only commands never create one)."""
    code = 'key_not_found'


class UnsupportedStyle(InputRejected):
    """Partial protection: a protected element's computed style needs something the protected text cannot
    reproduce (another face of the family, case mapping, letter spacing, hyphenation ...)."""
    code = 'unsupported_style'
