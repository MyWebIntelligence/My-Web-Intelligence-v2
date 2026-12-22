"""The crawl asks nothing of the local network.

A page, a link, a media or a redirection may name an address inside the network
of the machine that crawls: a router, another service, the metadata of a cloud
host. What they answer would enter the corpus. Every reading of an address found
on the web goes through this module; the services named in the settings (Ollama,
SearXNG) do not. ``settings.crawl_allow_local_addresses = True`` turns it off.

Two readings are only checked at both ends, the library that makes them giving
no hold on each step: a redirection followed by Mercury Parser is not seen, and
one followed by Trafilatura (`domain crawl`) or Chromium is asked, its answer
then dropped. Outside aiohttp, a name is looked up just before the library looks
it up again: one that changes its address in between is not seen.
"""
from __future__ import annotations

import asyncio
import errno
import ipaddress
import socket
from typing import Any, List, Optional, Union
from urllib.parse import urljoin, urlsplit

import aiohttp
import requests
import settings

REFUSED = 'address of the local network, refused'

# IPv6 blocks whose last 32 bits are the IPv4 address reached, which the
# standard library takes for public whatever they carry.
_IPV4_CARRIERS = tuple(ipaddress.IPv6Network(block) for block in (
    '::/96', '::ffff:0:0:0/96', '64:ff9b::/96'))


def allowed() -> bool:
    """True when the settings let the crawl read the local network."""
    return bool(getattr(settings, 'crawl_allow_local_addresses', False))


def is_local_address(address: str) -> bool:
    """True unless `address`, an IP address, is one of the public internet."""
    ip: Union[ipaddress.IPv4Address, ipaddress.IPv6Address] = ipaddress.ip_address(
        address.split('%', 1)[0])
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        elif any(ip in block for block in _IPV4_CARRIERS):
            ip = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    return ip.is_multicast or not ip.is_global


def refused_host(host: Optional[str]) -> bool:
    """True when `host` is written as a local address; no name is looked up."""
    if not host or allowed():
        return False
    host = host.strip('[]').rstrip('.').lower()
    if host == 'localhost' or host.endswith('.localhost'):
        return True
    try:
        return is_local_address(host)
    except ValueError:
        pass
    try:
        # The short forms a browser reads too: 127.1, 2130706433, 0x7f000001.
        return is_local_address(socket.inet_ntoa(socket.inet_aton(host)))
    except (OSError, ValueError):
        return False


def _addresses(host: str) -> List[str]:
    """The addresses of a name, none when it does not resolve."""
    try:
        found = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError):
        return []
    return [str(info[4][0]) for info in found]


def refused(url: str) -> bool:
    """True when the host of `url` is a local address, or a name that has one.

    Looks the name up: blocking. A name that does not resolve is not refused,
    the request says so better.
    """
    try:
        host = urlsplit(url).hostname
    except ValueError:
        return False
    if not host or allowed():
        return False
    return refused_host(host) or any(is_local_address(a) for a in _addresses(host))


# ------------------------------------------------------------------- aiohttp

def _socket(info: Any) -> socket.socket:
    """The socket of one connection, refused on the address it would reach."""
    family, kind, proto, _name, address = info
    if not allowed() and is_local_address(address[0]):
        raise PermissionError(errno.EACCES, REFUSED)
    return socket.socket(family=family, type=kind, proto=proto)


def connector(**options: Any) -> aiohttp.TCPConnector:
    """A connector that opens no connection to a local address, whatever the
    name that led there and at each redirection."""
    return aiohttp.TCPConnector(socket_factory=_socket, **options)


# ------------------------------------------------------------------ requests

def _stop_redirection(response: requests.Response, **_options: Any) -> None:
    if response.is_redirect and refused(
            urljoin(response.url, response.headers['location'])):
        raise requests.exceptions.InvalidURL(REFUSED)


# `hooks=` of a request: called before each redirection is followed.
REQUESTS_HOOKS = {'response': _stop_redirection}


# ------------------------------------------------------------------ Chromium

async def guard_route(route: Any) -> None:
    """Let a request of a page go, or stop it (`BrowserContext.route`)."""
    if await asyncio.to_thread(refused, route.request.url):
        await route.abort('blockedbyclient')
    else:
        await route.continue_()
