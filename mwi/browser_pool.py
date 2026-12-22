"""Shared headless-browser pool for MyWebIntelligence.

Runs **one** Chromium instance per process and lends pages on demand,
bounded by a semaphore. Used by ``mwi.fetcher.PlaywrightStrategy``, the
last-resort HTML fetch when aiohttp and curl_cffi both lose to a JavaScript
challenge.

Design notes:

  * Lazy: nothing happens until the first ``page()`` call.
  * Single browser, multiple pages: avoids the ~1 s launch cost per
    expression. Each crawled URL gets a fresh, isolated context.
  * Semaphore-bounded: ``settings.crawl_fallback_playwright_max_concurrent``
    caps the number of pages alive at the same time so memory stays
    predictable on long crawls.
  * Process-wide singleton: tests can swap it via
    ``BrowserPool._instance = ...`` for injection.
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from typing import Any, Optional

import settings

from mwi import local_network

try:
    from playwright.async_api import async_playwright
    PLAYWRIGHT_AVAILABLE = True
except ImportError:
    async_playwright = None  # type: ignore
    PLAYWRIGHT_AVAILABLE = False


class BrowserPool:
    """Lazy singleton wrapping a single Chromium instance + page semaphore."""

    _instance: Optional["BrowserPool"] = None

    def __init__(self, max_concurrent: Optional[int] = None,
                 user_agent: Optional[str] = None):
        # Optional[Any]: Playwright objects, only after _ensure_started().
        self._playwright: Optional[Any] = None
        self._browser: Optional[Any] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._lock = asyncio.Lock()
        self._max_concurrent = max_concurrent if max_concurrent is not None else int(
            getattr(settings, 'crawl_fallback_playwright_max_concurrent', 4)
        )
        self._semaphore = asyncio.Semaphore(self._max_concurrent)
        self._user_agent = user_agent or getattr(settings, 'user_agent', '') or ''

    # ----- Singleton accessor -------------------------------------------------

    @classmethod
    def get(cls) -> "BrowserPool":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    @classmethod
    def reset(cls) -> None:
        """Drop the singleton (used by tests)."""
        cls._instance = None

    # ----- Lifecycle ----------------------------------------------------------

    async def _ensure_started(self) -> None:
        """Lazily launch Playwright + Chromium under the lock."""
        if not PLAYWRIGHT_AVAILABLE:
            raise RuntimeError("Playwright not installed; cannot start BrowserPool")
        if self._browser is not None:
            return
        async with self._lock:
            if self._browser is not None:
                return
            self._playwright = await async_playwright().start()
            assert self._playwright is not None
            self._browser = await self._playwright.chromium.launch(headless=True)
            self._loop = asyncio.get_running_loop()

    async def shutdown(self) -> None:
        """Close the browser and Playwright cleanly. Idempotent.

        Cross-loop guard: Playwright objects are bound to the event loop
        that launched them. Awaiting their close() from another loop (e.g.
        a later asyncio.run / test loop) blocks forever because the owning
        loop is no longer running. In that case we drop the references
        instead of deadlocking — the OS reclaims the Chromium process at
        exit.
        """
        if self._loop is not None and self._loop is not asyncio.get_running_loop():
            print("BrowserPool shutdown: pool was started on another event loop — "
                  "dropping references without awaiting close()")
            self._browser = None
            self._playwright = None
            self._loop = None
            return
        async with self._lock:
            if self._browser is not None:
                try:
                    await self._browser.close()
                except Exception:
                    pass
                self._browser = None
            if self._playwright is not None:
                try:
                    await self._playwright.stop()
                except Exception:
                    pass
                self._playwright = None
            self._loop = None

    # ----- Page borrow --------------------------------------------------------

    @asynccontextmanager
    async def page(self):
        """Borrow a fresh page, bounded by the concurrency semaphore.

        Yields a ``playwright.async_api.Page``. The semaphore is released
        and the page is closed when the context exits, even on error.
        """
        await self._ensure_started()
        # _ensure_started() guarantees it; the assert is what tells the type
        # checker so, instead of an ignore marker.
        assert self._browser is not None
        async with self._semaphore:
            context = await self._browser.new_context(
                user_agent=self._user_agent or None,
            )
            if not local_network.allowed():
                await context.route('**/*', local_network.guard_route)
            page = await context.new_page()
            try:
                yield page
            finally:
                try:
                    await page.close()
                finally:
                    await context.close()
