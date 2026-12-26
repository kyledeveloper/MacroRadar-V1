"""Bounded HTTPS reads. Credentials never follow redirects."""
import os
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen


_MAX_BYTES = 32 * 1024 * 1024
_open = urlopen


def alpaca_headers():
    key = os.getenv("APCA_API_KEY_ID")
    secret = os.getenv("APCA_API_SECRET_KEY")
    if key and secret:
        return {"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret}
    return None


def get(url: str, headers: dict | None = None) -> bytes:
    if urlsplit(url).scheme != "https":
        raise ValueError("HTTPS is required")
    # FRED CSV accepts urllib's native agent. Keep the other feeds unchanged.
    fred = urlsplit(url).hostname == "fred.stlouisfed.org"
    request = Request(url, headers={} if fred else {"User-Agent": "Mozilla/5.0 MacroRadar/1.0"})
    for key, value in (headers or {}).items():
        request.add_unredirected_header(key, value)
    for attempt in range(3):
        try:
            with _open(request, timeout=10) as response:
                body = response.read(_MAX_BYTES + 1)
                if len(body) > _MAX_BYTES:
                    raise ValueError("Market data response too large")
                return body
        except HTTPError as exc:
            exc.close()
            if exc.code not in (408, 429, 500, 502, 503, 504) or attempt == 2:
                raise
        except (URLError, TimeoutError, ConnectionError):
            if attempt == 2:
                raise
        time.sleep(2**attempt)
    raise RuntimeError("Unreachable")

