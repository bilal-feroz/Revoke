"""Machine-readable domain errors shared by MCP and REST."""
from __future__ import annotations

# code -> (default message, what the caller should do next)
ERRORS: dict[str, tuple[str, str]] = {
    "SCOPE_MISMATCH": (
        "The record's patient or encounter could not be verified against the run scope.",
        "Do not use this record. Start a run for the correct patient or report the source fault.",
    ),
    "RESOURCE_NOT_FOUND": ("The source has no such record.", "Check the resource type and id."),
    "UNSUPPORTED_RESOURCE": (
        "This resource type or query parameter is not on the gateway allowlist.",
        "Use Observation, DiagnosticReport or AllergyIntolerance.",
    ),
    "SOURCE_UNAVAILABLE": (
        "The clinical source could not be reached, so evidence is unverified.",
        "Retry later. Do not draft from memory or from a cached copy.",
    ),
    "WITHDRAWN_SOURCE": (
        "The source marks this record entered-in-error or cancelled.",
        "Do not use this record as evidence.",
    ),
    "INVALID_EVIDENCE": (
        "An evidence or query handle was not issued by this gateway for this workspace.",
        "Only use handles returned by revoke_read_evidence or revoke_search_evidence.",
    ),
    "MISSING_DEPENDENCIES": (
        "The run captured no evidence, so the artifact has nothing to be validated against.",
        "Read the records the draft relies on through the gateway before registering.",
    ),
    "CROSS_SCOPE_DEPENDENCY": (
        "A dependency belongs to a different patient or encounter than the artifact.",
        "Remove the dependency. Artifacts may only depend on evidence in their own scope.",
    ),
    "CYCLE": (
        "The declared upstream artifacts would make the artifact depend on itself.",
        "Remove the upstream reference that leads back to this artifact.",
    ),
    "CONFLICT": (
        "The request conflicts with existing state.",
        "Re-read the current state and retry with a new idempotency key if appropriate.",
    ),
    "RUN_NOT_FOUND": ("No such run in this workspace.", "Call revoke_begin_run first."),
    "RUN_CLOSED": (
        "The run is closed. A run ends when its artifact is registered.",
        "Begin a new run so that fresh evidence is captured.",
    ),
    "ARTIFACT_NOT_FOUND": ("No such artifact in this workspace.", "Check the artifact id."),
    "WORKSPACE_NOT_FOUND": ("No such workspace.", "Use the workspace id shown in the console."),
    "INVALID_INPUT": ("The input failed validation.", "Fix the reported field and retry."),
    "DELIVERY_DENIED": (
        "The validation gate refused delivery.",
        "Inspect reason_codes. Stale or unverified work needs a fresh revision and human review.",
    ),
    "STALE_EVIDENCE_CANNOT_BE_APPROVED": (
        "Approval was refused because the artifact's evidence is not current.",
        "Regenerate the artifact from fresh evidence and review that revision instead.",
    ),
    "REVIEW_NOT_FOUND": ("No such review.", "Refresh the review queue."),
    "NOT_AUTHORIZED": ("This action needs a console session with the right role.", "Sign in as the demo reviewer."),
    "RATE_LIMITED": ("Too many requests.", "Wait a moment and retry."),
}


class DomainError(Exception):
    """A refusal the caller can act on.

    ``persist=True`` means the transaction that raised it must still commit,
    because the gateway learned something real (for example that a source is
    now withdrawn) even though the caller's request is refused.
    """

    def __init__(self, code: str, message: str | None = None, *, detail: dict | None = None, persist: bool = False):
        default_message, remediation = ERRORS.get(code, ("Request refused.", "See detail."))
        self.code = code
        self.message = message or default_message
        self.remediation = remediation
        self.detail = detail or {}
        self.persist = persist
        super().__init__(f"{code}: {self.message}")

    def to_dict(self) -> dict:
        return {
            "code": self.code,
            "message": self.message,
            "remediation": self.remediation,
            "detail": self.detail,
        }
