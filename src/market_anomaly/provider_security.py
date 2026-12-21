"""Shared limits and safe diagnostics for outbound provider requests."""

import os
import re
import ssl
from datetime import datetime
from email.utils import parsedate_to_datetime
from http.client import HTTPException
from urllib.parse import quote, quote_plus
from urllib.request import HTTPRedirectHandler, HTTPSHandler, ProxyHandler, build_opener

ALPACA_KEYS = ("APCA_API_KEY_ID", "APCA_API_SECRET_KEY")
MASSIVE_KEY = "MASSIVE_API_KEY"
SEC_AGENT = "MARKETPULSE_SEC_USER_AGENT"
MAX_JSON_BYTES = 8_000_000
TRANSPORT_ERRORS = (OSError, HTTPException)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def provider_opener():
    # Avoid inheriting process proxy settings or the TLS debug key log path.
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_default_certs()
    return build_opener(ProxyHandler({}), HTTPSHandler(context=context), NoRedirect())


def valid_header_token(token: str) -> bool:
    return 1 <= len(token) <= 512 and all("!" <= char <= "~" for char in token)


def retry_delay(header: str | None, now: datetime, fallback: float) -> float:
    value = (header or "").strip()
    if value.isascii() and value.isdigit():
        return float(value) if len(value) <= 6 else float("inf")
    if 0 < len(value) <= 128:
        try:
            return max(0, (parsedate_to_datetime(value) - now).total_seconds())
        except (ValueError, TypeError, OverflowError):
            pass
    return fallback


def redacted_error(error: object) -> str:
    """Remove configured credential values and SEC operator identity from diagnostics."""
    names = (*ALPACA_KEYS, MASSIVE_KEY, SEC_AGENT)
    secrets = {value for name in names if (value := os.getenv(name))}
    contact = (os.getenv(SEC_AGENT) or "").rsplit(maxsplit=1)
    if contact and "@" in contact[-1]:
        secrets.add(contact[-1])
    variants = {
        text
        for value in secrets
        for text in (
            value,
            repr(value)[1:-1],
            quote(value, safe="", errors="surrogatepass"),
            quote_plus(value, errors="surrogatepass"),
        )
    }
    message = str(error)
    if variants:
        pattern = "|".join(re.escape(value) for value in sorted(variants, key=len, reverse=True))
        message = re.sub(pattern, "[redacted]", message)
    message = "".join(char if char.isprintable() else " " for char in message)
    return " ".join(message.split())[:1_000]
