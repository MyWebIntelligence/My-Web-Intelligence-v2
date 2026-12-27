"""Trash of a land: `land remove`, `land restore`, `land purge`.

A removed page is archived in `removedexpression` with every row that
depends on it, by column name and with its raw bytes, then deleted, in one
transaction. Its links to pages still present wait in `removedlink`, keyed
by address, since a restored page may get another number. A restoration
puts the rows back under new numbers when theirs are taken, rewrites their
references, and puts back every link whose two ends are present. After the
retention (`trash_retention_days`, 30 by default) the archive is refused,
then purged; the row stays and keeps the address out of the land
(`core.add_expression`).

The perimeter is checked against the keys the file holds: a base without
the cascades, or with a key to a page that the archive does not cover, is
refused before anything is written. Tested on synthetic bases first
(prototype `c0/restauration.py` of the platform), then here.
"""
import base64
import contextlib
import datetime
import hashlib
import json
import os
import shutil
import sqlite3
import time
from collections.abc import Callable, Iterable, Iterator
from typing import Any

import settings

from . import core, model
from .redaction import redact_text
from .url_normalizer import normalize_url

Row = dict[str, Any]

# Rows deleted with a page, in an order that puts parents first.
OWNED = {
    'media': {'expression_id': 'expression'},
    'taggedcontent': {'expression_id': 'expression'},
    'paragraph': {'expression_id': 'expression'},
    'paragraph_embedding': {'paragraph_id': 'paragraph'},
    'expressionstate': {'expression_id': 'expression'},
    'expressiontext': {'expression_id': 'expression'},
    'expressionquery': {'expression_id': 'expression'},
}
# Rows between two pages: they wait for both ends.
EDGES = {
    'expressionlink': {'source_id': 'expression', 'target_id': 'expression'},
    'paragraph_similarity': {'source_paragraph_id': 'paragraph',
                             'target_paragraph_id': 'paragraph'},
}
# Rows that outlive the page, their key set to NULL.
LOG = {'searchresultlog': {'expression_id': 'expression'}}
REFERENCES = {**OWNED, **EDGES, **LOG}
REQUIRED = {
    '%s.%s' % (table, column): 'SET NULL' if table in LOG else 'CASCADE'
    for table, columns in REFERENCES.items() for column in columns
}
SCOPE = {
    'expression': '"{}" = ?',
    'paragraph': '"{}" IN (SELECT id FROM paragraph WHERE expression_id = ?)',
}
STAMP = '%Y-%m-%d %H:%M:%S.%f'
# A long removal or purge lets the other writers in (a correction, a tag), who
# wait 5 s at most. Its cost follows the links of the pages, not their number: 500
# pages held a real base for 16 s. A transaction thus takes pages by STEP
# until HOLD seconds went by; the pause outlasts the longest sleep of SQLite's
# busy handler (0.1 s), without which a waiting writer misses the gap.
STEP = 5
HOLD = 0.5
PAUSE = 0.12


class Refused(ValueError):
    """The reason why nothing was written."""


class RawText(bytes):
    """A TEXT value that is not valid UTF-8, kept as its bytes."""


def lossless(raw: bytes) -> Any:
    """Decode a TEXT value, or keep its bytes."""
    try:
        return raw.decode()
    except UnicodeDecodeError:
        return RawText(raw)


def encode(value: Any) -> bytes:
    """Serialize rows, tagging the bytes that JSON cannot carry."""
    def tag(raw: bytes) -> dict:
        kind = '$text' if isinstance(raw, RawText) else '$blob'
        return {kind: base64.b64encode(raw).decode()}
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'),
                      default=tag).encode()


def decode(data: bytes) -> Any:
    """Reverse `encode`."""
    def untag(item: Row) -> Any:
        if '$text' in item:
            raw = base64.b64decode(item['$text'])
            # PostgreSQL holds valid UTF-8 only: same rule as the copy of a base.
            return raw.decode('utf-8', 'replace') if model.on_postgresql() else RawText(raw)
        return base64.b64decode(item['$blob']) if '$blob' in item else item
    return json.loads(data, object_hook=untag)


def slot(value: Any) -> str:
    """Bind undecodable text as TEXT, not as a BLOB."""
    return 'CAST(? AS TEXT)' if isinstance(value, RawText) else '?'


def _waiting(url: Any) -> str:
    """Filter of the links that wait for an address, bound to (land, url) twice.

    One search per end: with an OR, SQLite reads every waiting link of the land
    while the table has no statistics.
    """
    return (' WHERE id IN (SELECT id FROM removedlink WHERE land_id = ? AND source_url = {0}'
            ' UNION ALL SELECT id FROM removedlink WHERE land_id = ? AND target_url = {0})'
            ).format(slot(url))


def stamp(moment: datetime.datetime) -> str:
    """A naive UTC datetime in the engine's text format (decision O2)."""
    return moment.strftime(STAMP)


def utc_now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)


def fingerprint(rows: Iterable[Row]) -> str:
    """Digest of what a removal takes, checked again when it runs.

    One line `id|url|excerpts|paragraphs|media|links` per page, by number;
    MyWebAPI computes the same value for its preview.
    """
    lines = ['%d|%s|%d|%d|%d|%d' % (r['id'], r['url'], r['excerpts'],
                                    r['paragraphs'], r['media'], r['links'])
             for r in sorted(rows, key=lambda r: r['id'])]
    return hashlib.sha256('\n'.join(lines).encode()).hexdigest()[:16]


def impact(con: sqlite3.Connection, land_id: int, ids: Iterable[int]) -> list:
    """Count what each page of the land would take; absent numbers are left out."""
    counts = {
        'excerpts': 'SELECT COUNT(*) FROM taggedcontent WHERE expression_id = ?',
        'paragraphs': 'SELECT COUNT(*) FROM paragraph WHERE expression_id = ?',
        'media': 'SELECT COUNT(*) FROM media WHERE expression_id = ?',
        'links': 'SELECT COUNT(*) FROM expressionlink'
                 ' WHERE source_id = ? OR target_id = ?',
    }
    found = []
    for ident in sorted(set(ids)):
        page = con.execute('SELECT id, url FROM expression'
                           ' WHERE id = ? AND land_id = ?',
                           (ident, land_id)).fetchone()
        if page is None:
            continue
        row = {'id': page[0], 'url': page[1]}
        for key, sql in counts.items():
            row[key] = con.execute(sql, (ident,) * sql.count('?')).fetchone()[0]
        found.append(row)
    return found


@contextlib.contextmanager
def transaction(con: sqlite3.Connection) -> Iterator[None]:
    """Commit everything or nothing; the write lock is taken at once."""
    con.execute('BEGIN IMMEDIATE')
    try:
        yield
    except BaseException:
        con.execute('ROLLBACK')
        raise
    con.execute('COMMIT')


@contextlib.contextmanager
def raw_text(con: sqlite3.Connection) -> Iterator[None]:
    """Read TEXT without losing an undecodable value, for this verb only."""
    previous = con.text_factory
    con.text_factory = lossless
    try:
        yield
    finally:
        con.text_factory = previous


def rows(con: sqlite3.Connection, table: str, where: str = 'TRUE',
         params: Iterable = ()) -> list:
    cursor = con.execute('SELECT * FROM "%s" WHERE %s' % (table, where),
                         tuple(params))
    names = [column[0] for column in cursor.description]
    return [dict(zip(names, row)) for row in cursor]


def belonging(con: sqlite3.Connection, table: str, ident: int) -> list:
    """The rows of a table that go, or lose their key, with one page."""
    tests = [SCOPE[parent].format(column)
             for column, parent in REFERENCES[table].items()]
    return rows(con, table, ' OR '.join(tests), [ident] * len(tests))


def check_keys(con: sqlite3.Connection) -> None:
    """Refuse a file whose keys to pages differ from what the archive covers."""
    if con.execute('PRAGMA foreign_keys').fetchone() != (1,):
        raise Refused('foreign keys are not enforced on this connection')
    tables = [name for (name,) in con.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()]
    found = {
        '%s.%s' % (table, key[3]): key[6].upper()
        for table in tables
        for key in con.execute('PRAGMA foreign_key_list("%s")' % table).fetchall()
        if key[2].lower() in ('expression', 'paragraph')
    }
    missing = sorted(k for k, action in REQUIRED.items()
                     if found.get(k) != action)
    unknown = sorted(found.keys() - REQUIRED.keys())
    if missing:
        raise Refused('this base lacks the cascades of %s' % ', '.join(missing))
    if unknown:
        raise Refused('keys to pages outside the archive: %s'
                      % ', '.join(unknown))


def locate(con: sqlite3.Connection, parent: str,
           ident: int) -> tuple:
    """One end of a link by what survives a change of number."""
    text_hash = None
    if parent == 'paragraph':
        ident, text_hash = con.execute(
            'SELECT expression_id, text_hash FROM paragraph WHERE id = ?',
            (ident,)).fetchone()
    url = con.execute('SELECT url FROM expression WHERE id = ?',
                      (ident,)).fetchone()[0]
    return url, text_hash


def resolve(con: sqlite3.Connection, land_id: int, url: Any,
            text_hash: Any = None, old: Any = None) -> Any:
    """The present number of a page or paragraph, None when it is absent."""
    if text_hash is None:
        sql, params = 'SELECT e.id FROM expression e WHERE ', [land_id, url]
    else:
        sql = ('SELECT p.id FROM paragraph p JOIN expression e'
               ' ON e.id = p.expression_id WHERE p.text_hash = ? AND ')
        params = [text_hash, land_id, url]
    found = [row[0] for row in con.execute(
        sql + 'e.land_id = ? AND e.url = %s' % slot(url), params)]
    if old in found:
        return old
    if len(found) > 1:
        raise Refused('several pages share the address %s' % url)
    return found[0] if found else None


def insert(con: sqlite3.Connection, table: str, row: Row) -> int | None:
    """Write a row by column names, under a new number when its own is taken.

    Returns its number, None when the table has none.
    """
    row = dict(row)
    numbered = 'id' in row
    if numbered and con.execute('SELECT 1 FROM "%s" WHERE id = ?' % table,
                                (row['id'],)).fetchone():
        del row['id']
    names = ','.join('"%s"' % name for name in row)
    slots = ','.join(slot(value) for value in row.values())
    statement = 'INSERT INTO "%s"(%s) VALUES(%s)' % (table, names, slots)
    if not numbered:
        con.execute(statement, tuple(row.values()))
        return None
    if not model.on_postgresql():
        return con.execute(statement, tuple(row.values())).lastrowid
    made = con.execute(statement + ' RETURNING id', tuple(row.values())).fetchone()[0]
    if 'id' in row:
        from .postgresql import reserve_number
        reserve_number(con, table, made)
    return made


def schema_level(con: sqlite3.Connection) -> str:
    """The last migration recorded in the file."""
    found = con.execute('SELECT MAX(version) FROM schema_migrations').fetchone()
    return found[0] or 'unknown'


def journal(con: sqlite3.Connection, args: core.Namespace, now: str,
            action: str, land_id: int, entity_id: int, label: Any,
            detail: Row, entity: str = 'expression') -> None:
    """Record the act in the history of the corpus, never the text."""
    con.execute(
        'INSERT INTO journal (at, actor_id, actor_name, origin, action, entity,'
        ' entity_id, entity_label, land_id, detail, correlation_id)'
        " VALUES (?, ?, ?, 'cli', ?, ?, ?, %s, ?, ?, ?)" % slot(label),
        (now, getattr(args, 'by', None), getattr(args, 'by_name', None) or 'cli',
         action, entity, entity_id, label, land_id,
         json.dumps(detail, sort_keys=True), os.environ.get('MWIAPI_REQUEST_ID')))


def parse_ids(text: Any) -> list:
    """`--ids 3,1,3` as [3, 1]; empty when absent or not numbers."""
    try:
        ids = [int(part) for part in str(text or '').split(',') if part.strip()]
    except ValueError:
        return []
    return list(dict.fromkeys(ident for ident in ids if ident > 0))


def _start(args: core.Namespace, need_ids: bool = True) -> tuple:
    """The land and the numbers of a command, or the reason of a refusal."""
    land = model.Land.get_or_none(model.Land.name == args.name)
    if land is None:
        raise Refused('land "%s" not found' % args.name)
    ids = parse_ids(getattr(args, 'ids', None))
    if need_ids and not ids:
        raise Refused('give the numbers with --ids, separated by commas')
    return land, ids


def remove(args: core.Namespace, now: datetime.datetime | None = None) -> int:
    """Archive then delete pages of a land, all or nothing.

    With `path`, a file of numbers, the removal goes by short transactions
    instead and spares the protected pages (`_remove_list`).

    Args:
        args: `name` (land), `ids` (page numbers, comma separated),
            `expect` (fingerprint of the preview), `by` and `by_name`.
        now: naive UTC time, for tests; the clock otherwise.

    Returns:
        int: 1 when every page went to the trash; 0, with the reason and
        nothing written, when the land or a number is unknown, the base
        lacks its cascades, or the pages changed since the preview.
    """
    now = now or utc_now()
    con = model.DB.connection()
    if getattr(args, 'path', None):
        return _remove_list(con, args, now)
    try:
        land, ids = _start(args)
        with transaction(con):
            pages = impact(con, land.id, ids)
            absent = sorted(set(ids) - {page['id'] for page in pages})
            if absent:
                raise Refused('no page %s in land "%s"'
                              % (', '.join(map(str, absent)), land.name))
            if getattr(args, 'expect', None) != fingerprint(pages):
                raise Refused('the pages changed since the preview'
                              ' (fingerprint %s): preview again'
                              % fingerprint(pages))
            archive_pages(con, args, land.id, pages, now)
    except Refused as exc:
        print('Refused: %s' % exc)
        return 0
    print('Removed: %d' % len(pages))
    return 1


def _remove_list(con: sqlite3.Connection, args: core.Namespace,
                 now: datetime.datetime) -> int:
    """Archive then delete the pages a file names, by short transactions.

    A page protected (`model.protected`) when its turn comes is spared, and
    so is one whose relevance is no longer at most `maxrel`, when given:
    what was chosen minutes ago may have been coded or scored since. A stop
    keeps what was committed and gives back the transaction under way.

    Args:
        con: the connection of the base.
        args: `name` (land), `path` (file of page numbers, one per line),
            `expect` (how many it names), `maxrel`, `by` and `by_name`.
        now: naive UTC time, the same for the whole removal.

    Returns:
        int: 1 once the whole list was read, with the pages removed, spared
        and already gone; 0 when nothing was written.
    """
    maxrel = getattr(args, 'maxrel', None)
    done = {'Removed': 0, 'Spared': 0, 'Already gone': 0}
    try:
        land, ids = _start(args, need_ids=False)
        if ids:
            raise Refused('give --ids or --path, not both')
        listed = core.read_ids_file(args.path)
        if listed is None:
            raise Refused('no list of pages')
        if str(getattr(args, 'expect', None)) != str(len(listed)):
            raise Refused('the file names %d pages, %s expected'
                          % (len(listed), getattr(args, 'expect', None)))

        def take(step: list) -> None:
            pages = impact(con, land.id, step)
            spared = _spared(step, maxrel)
            taken = [page for page in pages if page['id'] not in spared]
            archive_pages(con, args, land.id, taken, now)
            done['Removed'] += len(taken)
            done['Spared'] += len(pages) - len(taken)
            done['Already gone'] += len(step) - len(pages)

        _by_turns(con, listed, take, 'Removal progress: %d/%d pages')
    except Refused as exc:
        print('Refused: %s' % exc)
        return 0
    for name, count in done.items():
        print('%s: %d' % (name, count))
    return 1


def _by_turns(con: sqlite3.Connection, items: list,
              act: Callable[[list], None], progress: str) -> None:
    """Run `act` on a long list by short transactions, the other writers
    served in between (`STEP`, `HOLD`, `PAUSE`); `progress` is printed after
    each commit, with the items done and their number."""
    start = 0
    while start < len(items):
        if start:
            time.sleep(PAUSE)
        with transaction(con):
            limit = time.monotonic() + HOLD
            while True:
                step = items[start:start + STEP]
                act(step)
                start += len(step)
                if start == len(items) or time.monotonic() >= limit:
                    break
        print(progress % (start, len(items)), flush=True)


def _spared(ids: list, maxrel: int | None) -> set:
    """The pages among `ids` that a removal by list leaves in the land."""
    page = model.Expression
    kept = model.protected()
    if maxrel is not None:
        kept |= page.relevance.is_null() | (page.relevance > maxrel)
    return {found for (found,) in page.select(page.id).where(
        page.id.in_(ids) & kept).tuples()}


def archive_pages(con: sqlite3.Connection, args: core.Namespace,
                  land_id: int, pages: Iterable[Row],
                  now: datetime.datetime) -> None:
    """Archive then delete the pages `impact` counted, in the caller's
    transaction. Raises `Refused` when the base lacks its cascades."""
    with raw_text(con):
        check_keys(con)
        retention = getattr(settings, 'trash_retention_days', 30)
        level = schema_level(con)
        for page in pages:
            _archive(con, args, land_id, page, now, retention, level)


def _archive(con: sqlite3.Connection, args: core.Namespace, land_id: int,
             page: Row, now: datetime.datetime, retention: int,
             level: str) -> None:
    ident = page['id']
    content = {'expression': rows(con, 'expression', 'id = ?', (ident,))}
    for table in {**OWNED, **LOG}:
        content[table] = belonging(con, table, ident)
    tag_ids = sorted({row['tag_id'] for row in content['taggedcontent']})
    content['tags'] = [
        {'id': t['id'], 'land_id': t['land_id'], 'name': t['name']}
        for tag in tag_ids for t in rows(con, 'tag', 'id = ?', (tag,))
    ]
    for table, columns in EDGES.items():
        for row in belonging(con, table, ident):
            ends = [locate(con, parent, row[name])
                    for name, parent in columns.items()]
            con.execute(
                'INSERT INTO removedlink(land_id, kind, source_url, target_url,'
                ' payload) VALUES(?, ?, %s, %s, ?)'
                % (slot(ends[0][0]), slot(ends[1][0])),
                (land_id, table, ends[0][0], ends[1][0],
                 encode({'row': row, 'hashes': [end[1] for end in ends]})))
    original = content['expression'][0]
    con.execute(
        'INSERT INTO removedexpression(land_id, url, original_id, title,'
        ' removed_at, removed_by, removed_by_name, expires_at, schema_level,'
        ' payload) VALUES(?, %s, ?, %s, ?, ?, ?, ?, ?, ?)'
        % (slot(original['url']), slot(original['title'])),
        (land_id, original['url'], ident, original['title'], stamp(now),
         getattr(args, 'by', None), getattr(args, 'by_name', None),
         stamp(now + datetime.timedelta(days=retention)), level,
         encode(content)))
    journal(con, args, stamp(now), 'remove', land_id, ident, original['url'],
            {key: page[key] for key in ('excerpts', 'paragraphs', 'media',
                                        'links')})
    con.execute('DELETE FROM expression WHERE id = ?', (ident,))


def restore(args: core.Namespace, now: datetime.datetime | None = None) -> int:
    """Put archived pages back, each on its own, with their links.

    Args:
        args: `name` (land), `ids` (trash numbers), `by` and `by_name`.
        now: naive UTC time, for tests; the clock otherwise.

    Returns:
        int: 1 when at least one page came back, 0 when none did. A page
        refused (expired, purged, address present or come back since under
        its current form, tag gone or renamed, column unknown) keeps its
        archive; the counts are printed.
    """
    now = now or utc_now()
    con = model.DB.connection()
    report = {'restored': 0, 'refused': 0, 'links': 0, 'waiting': 0,
              'logs': 0}
    try:
        land, ids = _start(args)
        with raw_text(con):
            check_keys(con)
            for entry in ids:
                try:
                    with transaction(con):
                        _put_back(con, args, land.id, entry, now, report)
                    report['restored'] += 1
                except (Refused, sqlite3.IntegrityError) as exc:
                    report['refused'] += 1
                    print('Refused #%d: %s' % (entry, redact_text(exc)))
    except Refused as exc:
        print('Refused: %s' % exc)
        return 0
    print('Restored: %d' % report['restored'])
    print('Refused: %d' % report['refused'])
    print('Links restored: %d' % report['links'])
    print('Links waiting: %d' % report['waiting'])
    if report['logs']:
        print('Search logs not relinked: %d' % report['logs'])
    return 1 if report['restored'] else 0


def _put_back(con: sqlite3.Connection, args: core.Namespace, land_id: int,
              entry: int, now: datetime.datetime, report: Row) -> None:
    found = con.execute(
        'SELECT url, payload, expires_at, schema_level, original_id, removed_at'
        ' FROM removedexpression WHERE id = ? AND land_id = ?',
        (entry, land_id)).fetchone()
    if found is None:
        raise Refused('not in the trash of this land')
    url, payload, expires_at, level, original_id, removed_at = found
    if payload is None:
        raise Refused('purged')
    if now >= datetime.datetime.strptime(str(expires_at), STAMP):
        raise Refused('expired on %s UTC' % expires_at)
    if level > schema_level(con):
        raise Refused('archived under schema %s, newer than this base' % level)
    content = decode(payload)
    for table in ('expression', *OWNED):
        columns = {row[1] for row in con.execute(
            'PRAGMA table_info("%s")' % table)}
        for row in content[table]:
            unknown = sorted(set(row) - columns)
            if unknown:
                raise Refused('column %s.%s no longer exists'
                              % (table, ', '.join(unknown)))
    for tag in content['tags']:
        now_tag = con.execute('SELECT land_id, name FROM tag WHERE id = ?',
                              (tag['id'],)).fetchone()
        if now_tag != (tag['land_id'], tag['name']):
            raise Refused('tag "%s" is gone or renamed' % tag['name'])
    if resolve(con, land_id, url) is not None:
        raise Refused('the address is already in the land')
    _check_variant(con, land_id, url, removed_at)
    original = content['expression'][0]
    numbers = {'expression': {original['id']: insert(con, 'expression',
                                                     original)}}
    numbers['paragraph'] = {}
    for table, parents in OWNED.items():
        for row in content[table]:
            moved = {name: numbers[parent][row[name]]
                     for name, parent in parents.items()}
            made = insert(con, table, {**row, **moved})
            if table == 'paragraph':
                numbers['paragraph'][row['id']] = made
    ident = numbers['expression'][original['id']]
    for row in content['searchresultlog']:
        changed = con.execute(
            'UPDATE searchresultlog SET expression_id = ?'
            ' WHERE id = ? AND url = %s AND expression_id IS NULL'
            % slot(row['url']), (ident, row['id'], row['url'])).rowcount
        report['logs'] += not changed
    con.execute('DELETE FROM removedexpression WHERE id = ?', (entry,))
    links = waiting = 0
    for number, kind, source, target, data in con.execute(
            'SELECT id, kind, source_url, target_url, payload FROM removedlink'
            + _waiting(url) + ' ORDER BY id', (land_id, url) * 2).fetchall():
        edge = decode(data)
        names = list(EDGES[kind])
        ends = [resolve(con, land_id, end, text_hash, edge['row'][name])
                for end, text_hash, name in zip((source, target),
                                                edge['hashes'], names)]
        if None in ends:
            waiting += 1
            continue
        insert(con, kind, {**edge['row'], **dict(zip(names, ends))})
        con.execute('DELETE FROM removedlink WHERE id = ?', (number,))
        links += 1
    journal(con, args, stamp(now), 'restore', land_id, original_id, url,
            {'id': ident, 'links': links, 'waiting': waiting})
    report['links'] += links
    report['waiting'] += waiting


def _check_variant(con: sqlite3.Connection, land_id: int, url: Any,
                   removed_at: Any) -> None:
    """Refuse a restoration whose page came back, since its removal, under
    another form of its address: the land would hold it twice. Both are
    compared on the form the current rules give them.

    A page that was there before the removal does not refuse: the land held
    both, and a removal made by mistake must stay reversible.
    """
    form = normalize_url(url)
    since = datetime.datetime.strptime(str(removed_at), STAMP).replace(
        tzinfo=datetime.timezone.utc)
    # `expression.created_at` is in local time, the trash in UTC (O2).
    for (present,) in con.execute(
            'SELECT url FROM expression WHERE land_id = ? AND created_at > ?',
            (land_id, stamp(since.astimezone()))):
        if normalize_url(present) == form:
            raise Refused('the address is already in the land, as %s' % present)


def delete_query(args: core.Namespace, land_name: str, query_id: int,
                 now: datetime.datetime | None = None) -> int:
    """Delete a search query and keep the pages it brought.

    Its results and its provenance rows go with it. Each page it brought gets
    a journal entry that says which query that was, the pages in the trash
    included: their archive forgets the query, whose number SQLite may give
    to another one.

    Returns:
        int: 1, with the count printed; 0 when the land or the query is
        unknown, nothing written.
    """
    when = stamp(now or utc_now())
    con = model.DB.connection()
    land = model.Land.get_or_none(model.Land.name == land_name)
    if land is None:
        print('Refused: land "%s" not found' % land_name)
        return 0
    with transaction(con), raw_text(con):
        found = rows(con, 'searchquery', 'id = ? AND land_id = ?',
                     (query_id, land.id))
        if not found:
            query = None
        else:
            query = found[0]
            origin = {'query': str(query['query']), 'query_id': query_id,
                      'searched_at': str(query['created_at'])}
            pages = con.execute(
                'SELECT e.id, e.url, q.depth FROM expressionquery q'
                ' JOIN expression e ON e.id = q.expression_id'
                ' WHERE q.searchquery_id = ? ORDER BY e.id',
                (query_id,)).fetchall()
            pages += _forget_query(con, land.id, query_id)
            for ident, url, depth in pages:
                journal(con, args, when, 'origin.keep', land.id, ident, url,
                        {**origin, 'depth': depth})
            journal(con, args, when, 'query.remove', land.id, query_id,
                    query['query'], {**origin, 'pages': len(pages)},
                    entity='query')
            con.execute('DELETE FROM searchquery WHERE id = ?', (query_id,))
    if query is None:
        print('Search query %d not found in land "%s"' % (query_id, land_name))
        return 0
    print('Query deleted: %d' % query_id)
    print('Pages kept: %d' % len(pages))
    return 1


def _forget_query(con: sqlite3.Connection, land_id: int,
                  query_id: int) -> list:
    """Take a query out of the archives of a land; the pages concerned, as
    (original number, address, depth)."""
    pages = []
    for (entry, ident, url) in con.execute(
            'SELECT id, original_id, url FROM removedexpression'
            ' WHERE land_id = ? AND payload IS NOT NULL ORDER BY id',
            (land_id,)).fetchall():
        content = decode(con.execute(
            'SELECT payload FROM removedexpression WHERE id = ?',
            (entry,)).fetchone()[0])
        depths = [row['depth'] for row in content['expressionquery']
                  if row['searchquery_id'] == query_id]
        logs = [row for row in content['searchresultlog']
                if row['search_query_id'] != query_id]
        if not depths and len(logs) == len(content['searchresultlog']):
            continue
        content['searchresultlog'] = logs
        content['expressionquery'] = [
            row for row in content['expressionquery']
            if row['searchquery_id'] != query_id]
        con.execute('UPDATE removedexpression SET payload = ? WHERE id = ?',
                    (encode(content), entry))
        if depths:
            pages.append((ident, url, depths[0]))
    return pages


def purge(args: core.Namespace, now: datetime.datetime | None = None) -> int:
    """Empty archives: the expired ones, or those named by `--ids`.

    The row stays, without its payload, and keeps the address out of the
    land; the links waiting for the address are dropped. With `all`, every
    archive of the land goes (`_empty`).

    Returns:
        int: 1, with the count printed; 0 when the land is unknown or a
        named entry is not an archive of this land.
    """
    now = now or utc_now()
    con = model.DB.connection()
    if getattr(args, 'all', False):
        return _empty(con, args, now)
    try:
        land, ids = _start(args, need_ids=False)
        if ids:
            entries = []
            for entry in ids:
                found = con.execute(
                    'SELECT id, url, original_id FROM removedexpression WHERE id = ?'
                    ' AND land_id = ? AND payload IS NOT NULL',
                    (entry, land.id)).fetchone()
                if found is None:
                    raise Refused('#%d is not an archive of this land' % entry)
                entries.append(found)
        else:
            entries = con.execute(
                'SELECT id, url, original_id FROM removedexpression'
                ' WHERE land_id = ?'
                ' AND payload IS NOT NULL AND expires_at <= ? ORDER BY id',
                (land.id, stamp(now))).fetchall()
        with raw_text(con), transaction(con):
            for found in entries:
                _purge_one(con, args, land.id, found, now, bool(ids))
    except Refused as exc:
        print('Refused: %s' % exc)
        return 0
    print('Purged: %d' % len(entries))
    return 1


def _purge_one(con: sqlite3.Connection, args: core.Namespace, land_id: int,
               found: tuple, now: datetime.datetime, early: bool) -> None:
    entry, url, original_id = found
    con.execute('UPDATE removedexpression SET payload = NULL,'
                ' purged_at = ? WHERE id = ?', (stamp(now), entry))
    con.execute('DELETE FROM removedlink' + _waiting(url), (land_id, url) * 2)
    journal(con, args, stamp(now), 'purge', land_id, original_id, url,
            {'early': early, 'entry': entry})


def _empty(con: sqlite3.Connection, args: core.Namespace,
           now: datetime.datetime) -> int:
    """Purge every archive of a land, then give the room back to the disk.

    Args:
        con: the connection of the base.
        args: `name` (land), `all`, `expect` (how many archives the person
            saw), `vacuum` (compact the file afterwards), `by`, `by_name`.
        now: naive UTC time, the same for the whole purge.

    Returns:
        int: 1 once the trash is empty, and the file compacted when asked;
        0 with the reason, nothing purged, when the count is another one or
        the disk lacks the room to compact.
    """
    vacuum = getattr(args, 'vacuum', False)
    try:
        land, ids = _start(args, need_ids=False)
        if ids:
            raise Refused('give --ids or --all, not both')
        with raw_text(con):
            entries = con.execute(
                'SELECT id, url, original_id FROM removedexpression'
                ' WHERE land_id = ? AND payload IS NOT NULL ORDER BY id',
                (land.id,)).fetchall()
            if str(getattr(args, 'expect', None)) != str(len(entries)):
                raise Refused('the trash holds %d archives, %s expected'
                              % (len(entries), getattr(args, 'expect', None)))
            if vacuum and not model.on_postgresql():
                _check_room(con)

            def take(step: list) -> None:
                for found in step:
                    _purge_one(con, args, land.id, found, now, True)

            _by_turns(con, entries, take, 'Purge progress: %d/%d archives')
    except Refused as exc:
        print('Refused: %s' % exc)
        return 0
    print('Purged: %d' % len(entries))
    if vacuum:
        print('Size: %d -> %d' % _compact(con))
    return 1


def _file(con: sqlite3.Connection) -> str:
    """The path of the main file of a connection."""
    return str(con.execute('PRAGMA database_list').fetchone()[2])


def _check_room(con: sqlite3.Connection) -> None:
    """Refuse a compaction the disk cannot hold: SQLite writes the new file
    twice, in a temporary file then in the journal, beside the old one."""
    pages, unused, size = (con.execute('PRAGMA ' + name).fetchone()[0] for name
                           in ('page_count', 'freelist_count', 'page_size'))
    needed = 2 * (pages - unused) * size
    free = shutil.disk_usage(os.path.dirname(_file(con))).free
    if free < needed:
        raise Refused('compacting takes %d bytes on the disk, %d are free'
                      % (needed, free))


def _compact(con: sqlite3.Connection) -> tuple[int, int]:
    """Rewrite the file without its empty pages; its size before and after.

    The temporary file goes beside the base, where the room was checked: the
    default place (`/tmp`) is small in a container. Nothing else can write
    meanwhile. PostgreSQL does it table by table.
    """
    if model.on_postgresql():
        from .postgresql import compact
        print('Compacting: each table in turn can be neither read nor written', flush=True)
        return compact(con)
    print('Compacting: the base takes no writing until the end', flush=True)
    path = _file(con)
    # Counted in pages: the last ones written may still be in the journal, not in the file.
    pages, size = (con.execute('PRAGMA ' + name).fetchone()[0]
                   for name in ('page_count', 'page_size'))
    before = pages * size
    # The index keeps the words of the removed pages until its parts merge.
    if con.execute("SELECT 1 FROM sqlite_master WHERE name = 'expression_fts'").fetchone():
        with transaction(con):
            con.execute("INSERT INTO expression_fts(expression_fts) VALUES('optimize')")
    place = os.environ.get('SQLITE_TMPDIR')
    os.environ['SQLITE_TMPDIR'] = os.path.dirname(path)
    try:
        con.execute('VACUUM')
    finally:
        if place is None:
            del os.environ['SQLITE_TMPDIR']
        else:
            os.environ['SQLITE_TMPDIR'] = place
    # In WAL the file only shrinks once the journal is written back, which waits for
    # those who still read the former state.
    busy = con.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone()[0]
    after = os.path.getsize(path)
    if busy and after > con.execute('PRAGMA page_count').fetchone()[0] * size:
        print('The file keeps its size for now: another program reads the base')
    return before, after
