"""Application use cases: evaluation platform and notifications."""

from .notifications import WebhookSender, default_webhook_sender, notify_webhook
from .outcome import RunOutcome
from .platform import EvalPlatform
from .run_ids import generate_run_id
from .validation import (
    SuiteValidationOutcome,
    TaskValidationResult,
    validate_suite,
)

__all__ = [
    "EvalPlatform",
    "RunOutcome",
    "SuiteValidationOutcome",
    "TaskValidationResult",
    "WebhookSender",
    "default_webhook_sender",
    "generate_run_id",
    "notify_webhook",
    "validate_suite",
]
