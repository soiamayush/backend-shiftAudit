"""Strip secrets from error strings before storing or returning to clients."""

from __future__ import annotations

import re


def redact_secrets_for_client(message: str) -> str:
    if not message:
        return message
    s = str(message)
    s = re.sub(r"key=[A-Za-z0-9._-]+", "key=***", s, flags=re.IGNORECASE)
    return s
