"""Application use cases: evaluation platform and notifications."""

from .notifications import WebhookSender, default_webhook_sender, notify_webhook
from .outcome import RunOutcome
from .platform import EvalPlatform
from .resolved import ResolvedSuite, resolve_suite, resolve_suite_from_run
from .run_ids import generate_run_id
from .validation import (
    SuiteValidationOutcome,
    TaskValidationResult,
    validate_suite,
)

__all__ = [
    "EvalPlatform",
    "ResolvedSuite",
    "RunOutcome",
    "SuiteValidationOutcome",
    "TaskValidationResult",
    "WebhookSender",
    "default_webhook_sender",
    "generate_run_id",
    "notify_webhook",
    "resolve_suite",
    "resolve_suite_from_run",
    "validate_suite",
]
