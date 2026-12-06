"""Application-level domain exceptions mapped cleanly to HTTP errors."""


class VoiceGuardError(Exception):
    """Base domain exception."""


class ResourceNotFoundError(VoiceGuardError):
    """Raised when a requested entity does not exist."""


class DuplicateResourceError(VoiceGuardError):
    """Raised when attempting to create a duplicate unique resource."""


class ValidationDomainError(VoiceGuardError):
    """Raised when domain invariants or payload limits are violated."""
