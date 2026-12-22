"""Shortened addresses: the address a wrapper such as t.co leads to.

A shortened address is not a page: it redirects to one. The crawl asks the
shortener where it leads, hop by hop and without following the redirection
itself, so that the page takes the address of its destination
(`core.follow_short_address`). t.co answers a client without a browser with a
redirection and a browser with a page that redirects by a script; both are
read. youtu.be is rewritten without a request: its redirection adds a
`feature=youtu.be` that would keep the video apart from its own address.
"""
from __future__ import annotations

import asyncio
import html as html_lib
import re
from typing import Optional
from urllib.parse import urljoin, urlsplit

import aiohttp
from bs4 import BeautifulSoup

import settings

from mwi.fetcher import read_text
from mwi.redaction import redact_text, redact_url

SHORTENERS = frozenset({
    'amzn.to', 'bit.ly', 'bitly.com', 'buff.ly', 'cutt.ly', 'dlvr.it', 'fb.me',
    'frama.link', 'goo.gl', 'ift.tt', 'is.gd', 'lnkd.in', 'ow.ly', 'rebrand.ly',
    'shorturl.at', 't.co', 'tinyurl.com', 'trib.al', 'urlz.fr', 'youtu.be',
})
MAX_HOPS = 5
_REDIRECTIONS = frozenset({301, 302, 303, 307, 308})
_SCRIPT_TARGET = re.compile(r"location\.replace\(\s*[\"']([^\"']+)[\"']\s*\)")
_REFRESH_URL = re.compile(r"url\s*=\s*['\"]?([^'\"\s>]+)", re.IGNORECASE)


def host(url: str) -> str:
    """The lowercased host of `url`, without a leading 'www.'."""
    host = (urlsplit(url).hostname or '').lower()
    return host[4:] if host.startswith('www.') else host


def is_short(url: str) -> bool:
    """True when the host of `url` is a known shortener."""
    return host(url) in SHORTENERS


def rewrite(url: str) -> Optional[str]:
    """The destination of a shortened address that needs no request, or None.

    Only youtu.be: `youtu.be/ID` is the video `youtube.com/watch?v=ID`.
    """
    if host(url) != 'youtu.be':
        return None
    video = urlsplit(url).path.strip('/').split('/')[0]
    return f'https://www.youtube.com/watch?v={video}' if video else None


def refresh_target(page: str) -> Optional[str]:
    """The address a redirection page sends to: its meta refresh, else the
    `location.replace(...)` of its script; None when it has neither."""
    soup = BeautifulSoup(page, 'html.parser')
    for meta in soup.find_all('meta'):
        if str(meta.get('http-equiv', '')).lower() != 'refresh':
            continue
        found = _REFRESH_URL.search(str(meta.get('content', '')))
        if found:
            return html_lib.unescape(found.group(1))
    found = _SCRIPT_TARGET.search(page)
    if found:
        return found.group(1).replace('\\/', '/')
    return None


async def _next_hop(url: str, session: aiohttp.ClientSession,
                    timeout: float) -> Optional[str]:
    """Where one shortener sends `url`, read without following it."""
    headers = {'User-Agent': getattr(settings, 'user_agent', '')}
    async with session.get(url, allow_redirects=False, headers=headers,
                           timeout=aiohttp.ClientTimeout(total=timeout)) as response:
        location = response.headers.get('Location')
        if response.status in _REDIRECTIONS and location:
            return urljoin(url, location)
        if response.status == 200 and 'html' in response.headers.get('content-type', ''):
            target = refresh_target(await read_text(response))
            return urljoin(url, target) if target else None
    return None


async def resolve(url: str, session: aiohttp.ClientSession, *,
                  hops: int = MAX_HOPS, timeout: float = 10.0) -> Optional[str]:
    """The address `url` leads to once no shortener is left, or None.

    None when a shortener does not answer, answers with an error or without
    a destination, or when `hops` redirections end on a shortener still.
    """
    current = url
    for hop in range(hops + 1):
        current = rewrite(current) or current
        if not is_short(current):
            return current
        if hop == hops:
            break
        try:
            following = await _next_hop(current, session, timeout)
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as exc:
            print(f'Shortened address {redact_url(current)} not resolved: {redact_text(exc)}')
            return None
        if not following:
            print(f'Shortened address {redact_url(current)} gives no destination')
            return None
        current = following
    print(f'Shortened address {redact_url(url)} still short after {hops} redirections')
    return None
