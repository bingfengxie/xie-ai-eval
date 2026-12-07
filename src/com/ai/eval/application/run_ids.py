"""Run identifier generation."""

from __future__ import annotations

import re
import secrets
from datetime import datetime


def generate_run_id(task_name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", task_name.lower()).strip("-")[:32] or "task"
    timestamp = datetime.now().astimezone().strftime("%Y%m%d-%H%M%S")
    return f"{timestamp}-{slug}-{secrets.token_hex(2)}"
