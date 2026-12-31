"""Public licensing configuration shared by the packaged GUI and the CLI."""
from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID

from src.shared.errors import SNILeak
from src.shared.network_policy import require_https

from .crypto import LicenseError

LICENSE_ORIGIN = "https://licenses.pornfetch.to"


def account_endpoint(base_url: str, account_id: str) -> str:
    try:
        require_https(base_url)
        endpoint = urlsplit(base_url)
        if (endpoint.path not in ("", "/") or "?" in base_url or "#" in base_url
                or not base_url.isprintable() or any(c.isspace() for c in base_url)):
            raise ValueError
        return f"{base_url.rstrip('/')}/v1/accounts/{UUID(account_id)}/"
    except (ValueError, AttributeError, TypeError, SNILeak):
        raise LicenseError("Invalid licensing endpoint or account") from None


def load_production_config(raw: bytes | None = None) -> dict[str, str]:
    """Accept the same public fields in Qt resources and the packaged JSON file."""
    if raw is None:
        raw = Path(__file__).with_name("production.json").read_bytes()
    try:
        data = json.loads(raw)
        fields = {"public_key", "account_id", "product_id", "policy_id", "base_url", "emergency_public_key"}
        if (not isinstance(data, dict) or set(data) != fields
                or not all(isinstance(value, str) and value for value in data.values())
                or data["base_url"] != LICENSE_ORIGIN):
            raise ValueError
        for field in ("account_id", "product_id", "policy_id"):
            if str(UUID(data[field])) != data[field]:
                raise ValueError
        for field in ("public_key", "emergency_public_key"):
            if len(bytes.fromhex(data[field])) != 32:
                raise ValueError
        return data
    except (ValueError, RecursionError):
        raise LicenseError("Invalid bundled licensing configuration") from None
