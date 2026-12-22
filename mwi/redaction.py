"""What the terminal and the logs do not show: the credentials of an address, the
value of its sensitive parameters, the keys of the settings.

For the display only. The base, the exports and the files written keep their
addresses whole: never store what these functions return.
"""
from __future__ import annotations

import logging
import os
import re
import sys
import traceback
from types import TracebackType
from typing import Any, List, Optional, Type
from urllib.parse import quote

import settings

MASK = '***'

# Below this length a value is no key: it would mask every word that holds it.
_MIN_KEY_LENGTH = 8

# A letter, a digit or a sign of a name, as such or encoded once or more.
_LETTER = (r'(?:[\w.\[\]-]'
           r'|%(?:25)*(?:2[de]|3\d|4[1-9a-f]|5[0-9abdf]|6[1-9a-f]|7[0-9a]))')
_ENCODED = re.compile(r'%(?:25)*([2-7][0-9a-f])', re.IGNORECASE)

# A name of a parameter, and the sign that follows it. In an address carried by
# another one both are encoded, once or more: `?u=https%3A%2F%2Fa%3Ftoken%3Db`.
_NAMED = re.compile(rf'(?:[?&;#]|%(?:25)*(?:3f|26|3b|23))({_LETTER}+)(=|%(?:25)*3d)',
                    re.IGNORECASE)

# The words of a name: `X-Amz-Signature`, `accessToken`, `user[password]`.
_WORDS = re.compile(r'[A-Z]+(?![a-z])|[A-Z]?[a-z]+')

# A whole word: `key` and `apikey` are sensitive, `keyword` and `author` are not.
_SENSITIVE = re.compile(
    r'.*(?:token|secret|passw(?:or)?d|passphrase|motdepasse|signature|credentials?|sess(?:ion)?id)'
    r'|(?:api|app|access|auth|secret|private|client|user)*(?:key|o?auth|pass|pwd|mdp|sig|jwt)'
    r'|authori[sz]ation|authentication|bearer')

# What ends an address quoted by a text, besides what ends its parts.
_IN_A_TEXT = r'\s"<>'

# `user:password@`, after `://`. The second form is that of an address carried by
# another one as such, which ends where the next parameter begins:
# `?url=https://a.org&via=@b`. The third one is encoded, up to six times.
_CREDENTIALS = {ends: re.compile(
    rf'((?<![=\w])\w*://)[^/?#\s\\{ends}]+(?=@)'
    rf'|(=\w*://)(?:(?!&{_LETTER}+=)[^/?#\s\\{ends}])+(?=@)'
    rf'|(%(?P<level>(?:25){{0,5}})3a%(?P=level)2f%(?P=level)2f)'
    rf'(?:(?!%(?P=level)(?:2f|3f|23|26{_LETTER}+%(?P=level)3d))[^/?#&@\s{ends}])+'
    rf'(?=%(?P=level)40)', re.IGNORECASE) for ends in ('', _IN_A_TEXT)}


def _is_sensitive(name: str) -> bool:
    name = _ENCODED.sub(lambda letter: chr(int(letter[1], 16)), name)
    words = [word.lower() for word in _WORDS.findall(name)]
    return any(map(_SENSITIVE.fullmatch, [*words, ''.join(words)]))


def _keys() -> List[str]:
    """The keys and the tokens given to the engine, the longest first."""
    found = {value.strip()
             for source in (vars(settings), os.environ)
             for name, value in source.items()
             if name.lower().endswith(('api_key', 'token')) and isinstance(value, str)}
    found |= {quote(key, safe='') for key in found}
    return sorted((key for key in found if len(key) >= _MIN_KEY_LENGTH),
                  key=lambda key: (-len(key), key))


def _redact(text: str, ends: str) -> str:
    """`text` masked; `ends` is the set of characters that end an address."""
    for key in _keys():
        text = text.replace(key, MASK)
    text = _CREDENTIALS[ends].sub(lambda found: (found[1] or found[2] or found[3]) + MASK, text)
    shown: List[str] = []
    position = 0
    for named in _NAMED.finditer(text):
        if named.start() < position or not _is_sensitive(named[1]):
            continue
        # The value goes on to the next `&` or `#` written at the same level.
        end = re.compile(f'[&#{ends}]|{named[2][:-2]}(?:26|23)' if named[2] != '='
                         else f'[&#{ends}]', re.IGNORECASE).search(text, named.end())
        value = text[named.end():end.start() if end else len(text)]
        if ends:
            value = value.rstrip('.,:;)]}\'')
        if value:
            shown += [text[position:named.end()], MASK]
            position = named.end() + len(value)
    return ''.join([*shown, text[position:]])


def redact_url(url: Any) -> str:
    """One address as it may be shown, the whole of `url` being the address."""
    return _redact(str(url), '')


def redact_domain(name: Any) -> str:
    """The name of a domain as it may be shown: it is what an address puts after
    `://`, the `user:password@` included."""
    return redact_url(f'https://{name}')[len('https://'):]


def redact_text(text: Any) -> str:
    """A text as it may be shown, an exception for example: the addresses it
    quotes end at a blank, a double quote or an angle bracket."""
    return _redact(str(text), _IN_A_TEXT)


class _RedactRecords(logging.Filter):
    """Mask the records of a logger."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg, record.args = redact_text(record.getMessage()), ()
        return True


LOG_FILTER = _RedactRecords()

# The libraries that name in their log the address they ask.
for _library in ('trafilatura.core', 'trafilatura.downloads', 'trafilatura.external',
                 'trafilatura.utils', 'urllib3.connection', 'urllib3.connectionpool',
                 'urllib3.poolmanager', 'urllib3.util.retry'):
    logging.getLogger(_library).addFilter(LOG_FILTER)


def print_exception(kind: Type[BaseException], error: BaseException,
                    trace: Optional[TracebackType]) -> None:
    """`sys.excepthook` of the command line: the usual trace, masked."""
    sys.stderr.write(redact_text(''.join(traceback.format_exception(kind, error, trace))))
