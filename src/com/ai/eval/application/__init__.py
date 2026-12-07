"""Application use cases: evaluation platform and notifications."""

from .notifications import WebhookSender, default_webhook_sender, notify_webhook
from .outcome import RunOutcome
from .platform import EvalPlatform
from .run_ids import generate_run_id

__all__ = [
    "EvalPlatform",
    "RunOutcome",
    "WebhookSender",
    "default_webhook_sender",
    "generate_run_id",
    "notify_webhook",
]
