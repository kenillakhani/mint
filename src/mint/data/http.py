"""Polite HTTP client shared by providers: browser-like headers, rate limiting, bounded retries, and an
optional on-disk cache of raw responses (data/raw) so re-runs don't re-download immutable files."""

from __future__ import annotations

import gzip
import hashlib
import time
from pathlib import Path

import httpx

from mint.config import DATA_DIR

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/130.0 Safari/537.36"
)


class FetchError(RuntimeError):
    def __init__(self, url: str, status: int | None, detail: str):
        super().__init__(f"{url}: {status or ''} {detail}".strip())
        self.url, self.status = url, status


class PoliteClient:
    def __init__(self, min_interval: float = 1.0, timeout: float = 30.0, retries: int = 2,
                 cache_dir: Path | None = None, headers: dict[str, str] | None = None):
        self.min_interval, self.retries = min_interval, retries
        self.cache_dir = cache_dir
        self._last = 0.0
        self._client = httpx.Client(
            timeout=timeout, follow_redirects=True,
            headers={"User-Agent": USER_AGENT, "Accept": "*/*", "Accept-Language": "en-US,en;q=0.9", **(headers or {})},
        )

    def _wait(self) -> None:
        delta = time.monotonic() - self._last
        if delta < self.min_interval:
            time.sleep(self.min_interval - delta)
        self._last = time.monotonic()

    def get(self, url: str, params: dict | None = None, cache: bool = False, headers: dict | None = None,
            compress: bool = False) -> bytes:
        """compress=True stores the cached copy gzip-compressed (XBRL/XML compresses about 10x)."""
        key = None
        if cache and self.cache_dir is not None:
            key = self.cache_dir / (hashlib.sha256((url + repr(sorted((params or {}).items()))).encode()).hexdigest()
                                    + (".gz" if compress else ""))
            if key.exists():
                data = key.read_bytes()
                return gzip.decompress(data) if compress else data
        last_err: FetchError | None = None
        for attempt in range(self.retries + 1):
            self._wait()
            try:
                r = self._client.get(url, params=params, headers=headers)
            except httpx.HTTPError as e:
                last_err = FetchError(url, None, f"{type(e).__name__}: {e}")
            else:
                if r.status_code == 200:
                    if key is not None:
                        key.parent.mkdir(parents=True, exist_ok=True)
                        key.write_bytes(gzip.compress(r.content) if compress else r.content)
                    return r.content
                last_err = FetchError(url, r.status_code, r.reason_phrase)
                if r.status_code in (403, 404):  # blocked or absent: retrying will not help
                    break
            time.sleep(min(2 ** attempt * 2, 10))
        assert last_err is not None
        raise last_err

    def close(self) -> None:
        self._client.close()


def raw_cache_dir(provider: str) -> Path:
    return DATA_DIR / "raw" / provider
