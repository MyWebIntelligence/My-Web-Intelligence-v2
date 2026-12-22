"""The crawl asks nothing of the local network.

A page, a link, a media or a redirection may name an address inside the network
of the machine that crawls: a router, another service, the metadata of a cloud
host. What they answer would enter the corpus. Every reading of an address found
on the web goes through this module; the services named in the settings (Ollama,
SearXNG) do not. ``settings.crawl_allow_local_addresses = True`` turns it off.

The host of an address is read as each client reads it: a backslash, `%31` or a
letter of Unicode may write a local one. Beyond the name, aiohttp, `get` and
trafilatura (the pools of urllib3 below) and Mercury Parser judge the address
each connection reaches, at every redirection, before anything is asked.

What it does not see. The addresses curl_cffi asks, those of the redirections
included, and the ones Chromium asks are judged on their name, looked up just
before the client looks it up again: one that changes its address in between is
asked, its answer dropped. Chromium follows a redirection without asking: here
too the answer alone is dropped. A script of a page may open there a WebSocket
to a local address, which nothing judges. Behind a proxy named in the
environment, which opens the connections itself, `get` and curl_cffi judge the
names alone, and Mercury Parser none of the redirections it follows.
"""
from __future__ import annotations

import asyncio
import errno
import ipaddress
import os
import re
import socket
import threading
import unicodedata
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Union
from urllib.parse import unquote, urljoin, urlsplit
from urllib.request import getproxies_environment

import aiohttp
import requests
import settings
import urllib3

from .redaction import redact_domain

REFUSED = 'address of the local network, refused'

# The blocks that are not of the public internet, those of `node_guard.js`:
# `is_global` of the standard library is not the same in every Python.
_LOCAL_BLOCKS = tuple(ipaddress.ip_network(block) for block in (
    '0.0.0.0/8', '10.0.0.0/8', '100.64.0.0/10', '127.0.0.0/8', '169.254.0.0/16',
    '172.16.0.0/12', '192.0.0.0/24', '192.0.2.0/24', '192.168.0.0/16', '198.18.0.0/15',
    '198.51.100.0/24', '203.0.113.0/24', '224.0.0.0/3',
    '2001::/23', '2001:db8::/32', '2002::/16', '3fff::/20'))

# The public internet of IPv6, and the blocks whose last 32 bits are the IPv4
# address reached.
_GLOBAL_IPV6 = ipaddress.IPv6Network('2000::/3')
_IPV4_CARRIERS = tuple(ipaddress.IPv6Network(block) for block in (
    '::/96', '::ffff:0:0/96', '::ffff:0:0:0/96', '64:ff9b::/96'))

# The longest name there is, a final dot aside. A letter written `%XX` counts
# for one, as it does in the name: it takes three to twelve signs.
_LONGEST_NAME = 253

# The slashes a browser reads between the scheme and the host, however many.
_SLASHES = re.compile(r'^\s*(https?):[/\\]*', re.IGNORECASE)

NODE_GUARD = Path(__file__).with_name('node_guard.js')


def allowed() -> bool:
    """True when the settings let the crawl read the local network."""
    return bool(getattr(settings, 'crawl_allow_local_addresses', False))


def is_local_address(address: str) -> bool:
    """True unless `address`, an IP address, is one of the public internet."""
    ip: Union[ipaddress.IPv4Address, ipaddress.IPv6Address] = ipaddress.ip_address(
        address.split('%', 1)[0])
    if any(ip in block for block in _IPV4_CARRIERS):
        ip = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    elif ip.version == 6 and ip not in _GLOBAL_IPV6:
        return True
    return any(ip in block for block in _LOCAL_BLOCKS)


def _too_long(host: str) -> bool:
    """True when `host` is no name: what reads it as one takes a time that grows
    with the square of its length."""
    return len(unquote(host).rstrip('.')) > _LONGEST_NAME


def refused_host(host: Optional[str]) -> bool:
    """True when `host` is written as a local address, or is too long to be a
    name; no name is looked up."""
    if not host or allowed():
        return False
    if _too_long(host):
        return True
    host = host.strip('[]').rstrip('.').lower()
    # `unix` is no name: Mercury Parser reads what follows as a socket file.
    if host in ('localhost', 'unix') or host.endswith('.localhost'):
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


def _hosts(url: str) -> List[str]:
    """The hosts `url` names: for the standard library, then for a browser,
    Node and urllib3, which read a backslash as a slash. `http://a\\@b/` is on
    `b` for the first and on `a` for the others. Each one as written, then as a
    client decodes it: `%31`, and the variants of the ASCII letters and dots."""
    found = []
    for reading in (url, _SLASHES.sub(r'\1://', url).replace('\\', '/')):
        try:
            host = urlsplit(reading).hostname or ''
        except ValueError:
            continue
        found.append(host)
        if not _too_long(host):
            found.append(unicodedata.normalize('NFKC', unquote(host)).replace('\u3002', '.'))
    return list(dict.fromkeys(filter(None, found)))


def names_local(url: str) -> bool:
    """True when `url` is written with a local address; no name is looked up."""
    return any(refused_host(host) for host in _hosts(url))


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
    if allowed():
        return False
    return names_local(url) or any(
        is_local_address(address) for host in _hosts(url) for address in _addresses(host))


def not_to_ask(url: str) -> bool:
    """True when `url` is `refused`, or is no http(s) address with a host: in
    `name:8080/p` the standard library reads a scheme and finds no host to judge,
    urllib3 and curl read a host and ask it."""
    if allowed():
        return False
    try:
        parts = urlsplit(url)
        whole = parts.scheme in ('http', 'https') and bool(parts.hostname)
    except ValueError:
        whole = False
    return not whole or refused(url)


def reaches_public(url: str) -> bool:
    """True when the host of `url` has a public address, whatever the settings
    allow to the crawl. Looks the name up: blocking."""
    return any(not is_local_address(address)
               for host in _hosts(url) for address in _addresses(host))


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


# ------------------------------------- urllib3, under requests and trafilatura

class _JudgedConnection:
    """A connection of urllib3 judged on the address it reached: closed before
    anything is sent when it is a local one, whatever the name that led there."""

    def _new_conn(self) -> socket.socket:
        connected: socket.socket = super()._new_conn()  # type: ignore[misc]
        if not allowed() and is_local_address(connected.getpeername()[0]):
            connected.close()
            raise urllib3.exceptions.NewConnectionError(self, REFUSED)  # type: ignore[arg-type]
        return connected


class _HTTPConnection(_JudgedConnection, urllib3.connection.HTTPConnection):
    pass


class _HTTPSConnection(_JudgedConnection, urllib3.connection.HTTPSConnection):
    pass


class _HTTPPool(urllib3.HTTPConnectionPool):
    ConnectionCls = _HTTPConnection


class _HTTPSPool(urllib3.HTTPSConnectionPool):
    ConnectionCls = _HTTPSConnection


# For the managers made here: the others of the process keep those of urllib3.
_POOLS = {'http': _HTTPPool, 'https': _HTTPSPool}


class _Adapter(requests.adapters.HTTPAdapter):
    """Behind a proxy, `requests` takes a manager of its own, not judged."""

    def init_poolmanager(self, *args: Any, **options: Any) -> None:
        super().init_poolmanager(*args, **options)
        self.poolmanager.pool_classes_by_scheme = _POOLS


def get(url: str, **options: Any) -> requests.Response:
    """`requests.get` for an address of the web, each connection judged."""
    with requests.Session() as session:
        for scheme in ('http://', 'https://'):
            session.mount(scheme, _Adapter())
        return session.get(url, **options)


_TRAFILATURA_LOCK = threading.Lock()


def guard_trafilatura() -> None:
    """Have trafilatura judge each address before it is asked, that of every
    redirection included, then each connection. To call before its downloads.

    Its two managers (the second one after an SSL error) are its own: the
    requests stay the same. urllib3 follows a redirection by calling `urlopen`
    again with the whole address, a relative one resolved.
    """
    # Lazy import to avoid pulling trafilatura in unrelated paths
    from trafilatura import downloads
    from trafilatura.settings import DEFAULT_CONFIG

    with _TRAFILATURA_LOCK:  # two threads would each make a manager, one left unguarded
        for no_ssl in (False, True):
            manager = downloads._initiate_pool(DEFAULT_CONFIG, no_ssl)
            if 'urlopen' in vars(manager):
                continue
            setattr(manager, 'urlopen', _judged(manager.urlopen))
            if type(manager) is urllib3.PoolManager:  # not that of a SOCKS proxy
                manager.pool_classes_by_scheme = _POOLS


def _judged(urlopen: Callable[..., Any]) -> Callable[..., Any]:
    def judged(method: str, url: str, *args: Any, **options: Any) -> Any:
        if not_to_ask(url):
            # Trafilatura says nothing of it on the screen. There may be no scheme.
            print(f"Address not asked, {redact_domain(url)}: {REFUSED}")
            raise requests.exceptions.InvalidURL(REFUSED)
        return urlopen(method, url, *args, **options)
    return judged


# ------------------------------------------------------------------ Chromium

async def guard_route(route: Any) -> None:
    """Let a request of a page go, or stop it (`BrowserContext.route`)."""
    if await asyncio.to_thread(refused, route.request.url):
        await route.abort('blockedbyclient')
    else:
        await route.continue_()


# --------------------------------------------------------------------- Node

def node_environment() -> Optional[Dict[str, str]]:
    """The environment in which Node loads `node_guard.js`, None for the current
    one. Behind a proxy it is not loaded: the proxy opens the connections, and
    its own address may be a local one."""
    proxies = getproxies_environment()
    if allowed() or 'http' in proxies or 'https' in proxies:
        return None
    options = f'{os.environ.get("NODE_OPTIONS", "")} --require "{NODE_GUARD.as_posix()}"'
    return {**os.environ, 'NODE_OPTIONS': options.strip()}
