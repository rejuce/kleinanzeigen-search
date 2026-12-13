"""HTTP fetch layer for kleinanzeigen.de.

Anti-bot notes (empirically verified 2026-12-13):
- kleinanzeigen.de sits behind Akamai Bot Manager / WAF, but plain GET requests
  with a browser-like User-Agent and German Accept-Language headers succeed
  without any JS challenge when the client IP has good reputation (e.g. a
  residential connection). No cookies, no TLS fingerprint workarounds needed.
- 18 result pages returned fine; a full crawl (search pages + detail pages +
  seller pages) with 2-4s delays and <1 req/s overall did not trigger any block.
- Rules baked in here to stay under the radar:
    * realistic browser UA (no python/curl markers)
    * German Accept-Language header
    * gzip/br decoding (--compressed equivalent)
    * polite delay between requests (default 3s, jittered)
    * retry with exponential backoff on 403/429/5xx, max 2 retries
    * one Session per process, connection reuse
- If Akamai ever starts blocking, do NOT hammer: add longer delays, rotate the
  UA within the same browser family, or fall back to the browser tool.
"""

from __future__ import annotations

import random
import time
from typing import Optional

import requests

UA_POOL = [
    # Chrome on Windows
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
    # Chrome on Linux
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    # Firefox on Windows
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:133.0) Gecko/20100101 Firefox/133.0",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:132.0) Gecko/20100101 Firefox/132.0",
]

# Mobile UA: serves a stable, lightweight (~90KB) page variant with a clean
# JSON-LD Product block. The desktop UA alternates between a full SSR page
# (~215KB, with seller 'Aktiv seit' block) and a heavy React variant (~1.5MB,
# seller block rendered with <!-- --> comment nodes, no JSON-LD description).
# For reliable crawling use the mobile variant everywhere; fetch seller account
# age separately via /s-bestandsliste.html?userId=<id> (also mobile-served).
MOBILE_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1"
)

BASE_HEADERS = {
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "de-DE,de;q=0.9,en;q=0.8",
    "Accept-Encoding": "gzip, deflate, br",
    "Upgrade-Insecure-Requests": "1",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-User": "?1",
}

BLOCK_MARKERS = ("access denied", "reference #", "akamai", "captcha", "bot detection")


class FetchError(RuntimeError):
    pass


class Fetcher:
    """Polite, session-reusing fetcher with delays, backoff and block detection."""

    def __init__(
        self,
        min_delay: float = 3.0,
        max_delay: float = 5.0,
        timeout: float = 25.0,
        max_retries: int = 2,
        verbose: bool = True,
        mobile: bool = True,
    ) -> None:
        self.min_delay = min_delay
        self.max_delay = max_delay
        self.timeout = timeout
        self.max_retries = max_retries
        self.verbose = verbose
        self.mobile = mobile
        self.session = requests.Session()
        self.session.headers.update(BASE_HEADERS)
        self.session.headers["User-Agent"] = MOBILE_UA if mobile else random.choice(UA_POOL)
        self._last_request = 0.0
        self.n_requests = 0

    def _throttle(self) -> None:
        elapsed = time.monotonic() - self._last_request
        wait = random.uniform(self.min_delay, self.max_delay) - elapsed
        if wait > 0:
            time.sleep(wait)
        self._last_request = time.monotonic()

    def get(self, url: str) -> str:
        last_exc: Optional[Exception] = None
        for attempt in range(self.max_retries + 1):
            self._throttle()
            try:
                resp = self.session.get(url, timeout=self.timeout)
                self.n_requests += 1
                if resp.status_code == 200:
                    text = resp.text
                    low = text[:3000].lower()
                    if any(mk in low for mk in BLOCK_MARKERS):
                        raise FetchError(
                            f"Akamai block suspected for {url} (marker in first 3KB). "
                            "Stop crawling, wait, or switch IP/method."
                        )
                    if self.verbose:
                        print(f"[fetch] {resp.status_code} {len(text):>7} chars  {url}", flush=True)
                    return text
                if resp.status_code in (403, 429, 500, 502, 503, 504):
                    backoff = 5.0 * (attempt + 1) + random.uniform(0, 3)
                    if self.verbose:
                        print(
                            f"[fetch] {resp.status_code} for {url}; retry in {backoff:.0f}s "
                            f"(attempt {attempt + 1}/{self.max_retries})",
                            flush=True,
                        )
                    time.sleep(backoff)
                    continue
                resp.raise_for_status()
            except requests.RequestException as exc:  # network errors
                last_exc = exc
                time.sleep(3.0 * (attempt + 1))
        if last_exc:
            raise FetchError(f"giving up on {url}: {last_exc}") from last_exc
        raise FetchError(f"giving up on {url} after {self.max_retries} retries (HTTP status)")

    def close(self) -> None:
        self.session.close()
